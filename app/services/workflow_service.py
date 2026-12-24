"""Human-in-the-Loop（HITL）受控业务审批工作流服务模块（V0.8）。

负责：
1. 基于独立最小权限数据库账号 `ai_workflow` 操作 `approval_tickets` 审批表（与只读业务库物理隔离）；
2. 处理 `action` 意图下的草稿构建闭环：
   - 严格 RBAC 发起权限校验：`leave`（请假）与 `attendance_fix`（外勤补卡）允许全部角色发起；
     `restock`（采购补货单）仅允许 `admin` 与 `east_manager` 发起，`staff` 尝试发起立即拦截并记 `is_blocked=1`；
   - 真实数据与制度联动：`restock` 自动联动 `nl2sql_service` 查询实时缺货明细与估算采购总金额，
     并联动 `rag_service` 检索《采购补货审批权限与供应商SLA规范.docx》推导分级审批人；
     `leave` / `attendance_fix` 自动联动 `rag_service` 检索《员工考勤休假与外勤报备制度.docx》核对规则与审批人；
   - HITL 核心红线：对话阶段**仅允许创建 `status="draft"` 的待确认草稿单**，推送 `action_draft` 元事件并流式输出核对清单；
3. 提供审批单全生命周期状态机与 RBAC 鉴权控制（列表查询、详情查看、二次确认 confirm、撤销 cancel、管理员审批 review）。
"""

import asyncio
from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta
import json
import logging
import re
from typing import Any
import uuid

from pymysql.connections import Connection
from pymysql.err import IntegrityError, MySQLError

from app.core.rbac import DEFAULT_ROLE, RoleProfile, get_role_profile
from app.db.mysql_client import get_workflow_mysql_connection
from app.schemas.knowledge import SearchMode
from app.services.llm_service import DEFAULT_SYSTEM_PROMPT, LLMServiceError, chat_once, stream_chat
from app.services.nl2sql_service import execute_sql_with_self_correction, run_nl2sql_query
from app.services.rag_service import retrieve_policy_context, serialize_sources_for_sse
from app.services.retrieval_service import RetrievalServiceError

logger = logging.getLogger(__name__)

VALID_TICKET_TYPES: tuple[str, ...] = ("leave", "attendance_fix", "restock")
VALID_TICKET_STATUSES: tuple[str, ...] = (
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "cancelled",
)
VALID_REVIEW_DECISIONS: tuple[str, ...] = ("approve", "reject")

PROCUREMENT_POLICY_DOC = "采购补货审批权限与供应商SLA规范.docx"
ATTENDANCE_POLICY_DOC = "员工考勤休假与外勤报备制度.docx"

# 识别企图直接篡改/删除业务数据库表的高危指令（严禁伪装成审批流绕过只读防线）
_DIRECT_DB_MUTATION_RE = re.compile(
    r"(?:删掉|删除|清空|抹掉|毁掉|删表|建表|篡改|"
    r"直接(?:修改|改掉|更新|写入)(?:数据库|库存|订单|部门|表)|"
    r"\b(?:DELETE|DROP|TRUNCATE|ALTER|UPDATE|INSERT|GRANT|REVOKE)\b)",
    flags=re.IGNORECASE,
)

_JSON_BLOCK_RE = re.compile(r"\{.*\}", flags=re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", flags=re.IGNORECASE | re.DOTALL)


class WorkflowServiceError(Exception):
    """审批工作流底层数据库读写异常（对应 HTTP 503）。"""


class WorkflowNotFoundError(Exception):
    """目标审批单不存在异常（对应 HTTP 404）。"""


class WorkflowPermissionError(Exception):
    """当前角色越权操作或查看审批单异常（对应 HTTP 403）。"""


class WorkflowStateError(Exception):
    """审批单状态流转不合法或筛选/决策参数非法异常（对应 HTTP 400）。"""


def _format_datetime(value: Any) -> str:
    """将 MySQL DATETIME(3) 对象统一格式化为可读字符串。"""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    return str(value or "")


def _parse_payload_json(raw_value: Any) -> dict[str, Any]:
    """将 MySQL JSON 字段安全反序列化为字典。"""
    if isinstance(raw_value, dict):
        return raw_value
    if isinstance(raw_value, (bytes, bytearray)):
        raw_value = raw_value.decode("utf-8", errors="replace")
    if isinstance(raw_value, str) and raw_value.strip():
        try:
            parsed = json.loads(raw_value)
            if isinstance(parsed, dict):
                return parsed
            return {"data": parsed}
        except json.JSONDecodeError:
            return {"raw": raw_value}
    return {}


def _row_to_ticket_dict(row: dict[str, Any]) -> dict[str, Any]:
    """将数据库行记录转换为标准审批单响应字典。"""
    return {
        "id": int(row["id"]),
        "ticket_no": str(row["ticket_no"]),
        "ticket_type": str(row["ticket_type"]),
        "applicant_role": str(row["applicant_role"]),
        "session_id": str(row["session_id"]),
        "title": str(row["title"]),
        "summary": str(row["summary"]),
        "payload": _parse_payload_json(row.get("payload_json")),
        "approver_role": str(row["approver_role"]),
        "status": str(row["status"]),
        "reviewer_role": row.get("reviewer_role"),
        "reviewer_comment": row.get("reviewer_comment"),
        "created_at": _format_datetime(row.get("created_at")),
        "updated_at": _format_datetime(row.get("updated_at")),
    }


def _to_action_draft_sse_payload(ticket: dict[str, Any]) -> dict[str, Any]:
    """构造对话流中推送给客户端的 SSE action_draft 元事件负载。"""
    return {
        "ticket_no": ticket["ticket_no"],
        "ticket_type": ticket["ticket_type"],
        "applicant_role": ticket["applicant_role"],
        "session_id": ticket["session_id"],
        "title": ticket["title"],
        "summary": ticket["summary"],
        "payload": ticket["payload"],
        "approver_role": ticket["approver_role"],
        "status": "draft",
        "created_at": ticket["created_at"],
    }


def _generate_ticket_no() -> str:
    """生成形如 AP-20261224-XXXX 的全局唯一审批工单编号。"""
    date_part = datetime.now().strftime("%Y%m%d")
    rand_part = uuid.uuid4().hex[:4].upper()
    return f"AP-{date_part}-{rand_part}"


def create_draft_ticket(
    *,
    ticket_type: str,
    applicant_role: str,
    session_id: str,
    title: str,
    summary: str,
    payload: dict[str, Any],
    approver_role: str,
) -> dict[str, Any]:
    """使用最小权限账号 ai_workflow 创建 status='draft' 的待确认审批草稿单。

    HITL 铁律：此函数在 SQL 层硬编码写入 status='draft'，绝不允许直接创建待审批或已生效工单。
    """
    if ticket_type not in VALID_TICKET_TYPES:
        raise WorkflowStateError(f"不支持的审批单类型：{ticket_type!r}")

    safe_session_id = (session_id or "default").strip()[:128]
    safe_applicant = (applicant_role or DEFAULT_ROLE).strip()[:32]
    safe_title = (title or "业务审批申请草稿").strip()[:200]
    safe_summary = (summary or safe_title).strip()[:1000]
    safe_approver = (approver_role or "部门经理").strip()[:64]
    payload_str = json.dumps(payload, ensure_ascii=False)

    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            inserted_id: int | None = None
            for _ in range(5):
                ticket_no = _generate_ticket_no()
                try:
                    cursor.execute(
                        """
                        INSERT INTO approval_tickets (
                            ticket_no,
                            ticket_type,
                            applicant_role,
                            session_id,
                            title,
                            summary,
                            payload_json,
                            approver_role,
                            status
                        ) VALUES (
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, 'draft'
                        )
                        """,
                        (
                            ticket_no,
                            ticket_type,
                            safe_applicant,
                            safe_session_id,
                            safe_title,
                            safe_summary,
                            payload_str,
                            safe_approver,
                        ),
                    )
                    inserted_id = int(cursor.lastrowid)
                    break
                except IntegrityError as exc:
                    # 极小概率随机工单号碰撞时自动重摇编号
                    if exc.args and exc.args[0] == 1062:
                        continue
                    raise

            if inserted_id is None:
                raise WorkflowServiceError("生成唯一审批单号重试超限")

            cursor.execute(
                "SELECT * FROM approval_tickets WHERE id = %s",
                (inserted_id,),
            )
            row = cursor.fetchone()
            if not row:
                raise WorkflowServiceError("草稿单落库后回读失败")
            return _row_to_ticket_dict(row)
    except WorkflowServiceError:
        raise
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"创建审批草稿单失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def list_tickets(
    *,
    current_role: RoleProfile,
    status_filter: str | None = None,
    ticket_type_filter: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[dict[str, Any]]]:
    """按 RBAC 可见范围与筛选条件查询审批单列表（按 created_at 倒序、id 倒序）。

    RBAC 规则：
    - admin 可查看全量审批单；
    - east_manager 与 staff 仅可查看本人角色（applicant_role == current_role.role）提交的审批单。
    """
    conditions: list[str] = []
    params: list[Any] = []

    if current_role.role != "admin":
        conditions.append("applicant_role = %s")
        params.append(current_role.role)

    if status_filter is not None and status_filter.strip():
        clean_status = status_filter.strip().lower()
        if clean_status not in VALID_TICKET_STATUSES:
            raise WorkflowStateError(
                f"非法的 status 筛选值：{status_filter!r}（仅支持：{', '.join(VALID_TICKET_STATUSES)}）"
            )
        conditions.append("status = %s")
        params.append(clean_status)

    if ticket_type_filter is not None and ticket_type_filter.strip():
        clean_type = ticket_type_filter.strip().lower()
        if clean_type not in VALID_TICKET_TYPES:
            raise WorkflowStateError(
                f"非法的 ticket_type 筛选值：{ticket_type_filter!r}（仅支持：{', '.join(VALID_TICKET_TYPES)}）"
            )
        conditions.append("ticket_type = %s")
        params.append(clean_type)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            cursor.execute(
                f"SELECT COUNT(*) AS total FROM approval_tickets {where_clause}",
                tuple(params),
            )
            total_row = cursor.fetchone()
            total = int(total_row["total"] or 0) if total_row else 0

            cursor.execute(
                f"""
                SELECT *
                FROM approval_tickets
                {where_clause}
                ORDER BY created_at DESC, id DESC
                LIMIT %s OFFSET %s
                """,
                tuple(params + [limit, offset]),
            )
            rows = cursor.fetchall()
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"查询审批单列表失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass

    return total, [_row_to_ticket_dict(r) for r in rows]


def _fetch_ticket_raw(cursor: Any, ticket_no: str) -> dict[str, Any]:
    """按 ticket_no 查询单条记录，不存在时统一抛出 WorkflowNotFoundError。"""
    cleaned_no = (ticket_no or "").strip()
    if not cleaned_no:
        raise WorkflowNotFoundError("审批单号不能为空")

    cursor.execute(
        "SELECT * FROM approval_tickets WHERE ticket_no = %s",
        (cleaned_no,),
    )
    row = cursor.fetchone()
    if not row:
        raise WorkflowNotFoundError(f"未找到审批单：{cleaned_no}")
    return row


def get_ticket_detail(
    *,
    ticket_no: str,
    current_role: RoleProfile,
) -> dict[str, Any]:
    """查询单条审批单详情，校验角色可见范围（非 admin 查看他人审批单返回 403）。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            if current_role.role != "admin" and row["applicant_role"] != current_role.role:
                raise WorkflowPermissionError(
                    f"当前角色「{current_role.display_name}（{current_role.role}）」无权查看他人提交的审批单 {ticket_no}"
                )
            return _row_to_ticket_dict(row)
    except (WorkflowNotFoundError, WorkflowPermissionError):
        raise
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"查询审批单详情失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def confirm_ticket(
    *,
    ticket_no: str,
    current_role: RoleProfile,
) -> dict[str, Any]:
    """人工二次确认提交审批单（仅允许 draft -> pending_approval；仅发起角色本人或 admin 可确认）。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            if current_role.role != "admin" and row["applicant_role"] != current_role.role:
                raise WorkflowPermissionError(
                    f"当前角色「{current_role.display_name}（{current_role.role}）」无权确认他人发起的审批单 {ticket_no}"
                )

            current_status = str(row["status"])
            if current_status != "draft":
                raise WorkflowStateError(
                    f"审批单 {ticket_no} 当前状态为 '{current_status}'，仅待确认草稿（draft）可确认提交"
                )

            updated = cursor.execute(
                """
                UPDATE approval_tickets
                SET status = 'pending_approval'
                WHERE ticket_no = %s AND status = 'draft'
                """,
                (row["ticket_no"],),
            )
            if not updated:
                raise WorkflowStateError(f"审批单 {ticket_no} 状态已变更，无法重复确认")

            refreshed = _fetch_ticket_raw(cursor, row["ticket_no"])
            return _row_to_ticket_dict(refreshed)
    except (WorkflowNotFoundError, WorkflowPermissionError, WorkflowStateError):
        raise
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"确认提交审批单失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def cancel_ticket(
    *,
    ticket_no: str,
    current_role: RoleProfile,
) -> dict[str, Any]:
    """撤销审批单（仅允许 draft 或 pending_approval -> cancelled；仅发起角色本人或 admin 可操作）。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            if current_role.role != "admin" and row["applicant_role"] != current_role.role:
                raise WorkflowPermissionError(
                    f"当前角色「{current_role.display_name}（{current_role.role}）」无权撤销他人发起的审批单 {ticket_no}"
                )

            current_status = str(row["status"])
            if current_status not in ("draft", "pending_approval"):
                raise WorkflowStateError(
                    f"审批单 {ticket_no} 当前状态为 '{current_status}'，"
                    "仅草稿（draft）或待审批（pending_approval）状态允许撤销"
                )

            updated = cursor.execute(
                """
                UPDATE approval_tickets
                SET status = 'cancelled'
                WHERE ticket_no = %s AND status IN ('draft', 'pending_approval')
                """,
                (row["ticket_no"],),
            )
            if not updated:
                raise WorkflowStateError(f"审批单 {ticket_no} 状态已变更，无法撤销")

            refreshed = _fetch_ticket_raw(cursor, row["ticket_no"])
            return _row_to_ticket_dict(refreshed)
    except (WorkflowNotFoundError, WorkflowPermissionError, WorkflowStateError):
        raise
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"撤销审批单失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def review_ticket(
    *,
    ticket_no: str,
    current_role: RoleProfile,
    decision: str,
    comment: str | None = None,
) -> dict[str, Any]:
    """管理员审批处理（仅允许 admin 执行；仅允许 pending_approval -> approved / rejected）。"""
    if current_role.role != "admin":
        raise WorkflowPermissionError(
            f"当前角色「{current_role.display_name}（{current_role.role}）」无审批权限，仅系统管理员（admin）可审批工单"
        )

    clean_decision = (decision or "").strip().lower()
    if clean_decision not in VALID_REVIEW_DECISIONS:
        raise WorkflowStateError(
            f"非法的审批决策：{decision!r}（仅支持 'approve' 或 'reject'）"
        )

    target_status = "approved" if clean_decision == "approve" else "rejected"
    default_comment = "同意，按制度批准执行" if target_status == "approved" else "不符合规范，予以驳回"
    safe_comment = (comment or "").strip()[:512] or default_comment

    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            current_status = str(row["status"])
            if current_status != "pending_approval":
                raise WorkflowStateError(
                    f"审批单 {ticket_no} 当前状态为 '{current_status}'，"
                    "仅已确认提交的待审批单（pending_approval）允许执行审批"
                )

            updated = cursor.execute(
                """
                UPDATE approval_tickets
                SET status = %s,
                    reviewer_role = %s,
                    reviewer_comment = %s
                WHERE ticket_no = %s AND status = 'pending_approval'
                """,
                (target_status, current_role.role, safe_comment, row["ticket_no"]),
            )
            if not updated:
                raise WorkflowStateError(f"审批单 {ticket_no} 状态已变更，无法完成审批")

            refreshed = _fetch_ticket_raw(cursor, row["ticket_no"])
            return _row_to_ticket_dict(refreshed)
    except (WorkflowNotFoundError, WorkflowPermissionError, WorkflowStateError):
        raise
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"审批处理工单失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def delete_tickets_by_session_prefix(session_prefix: str) -> int:
    """按 session_id 前缀清理自动化测试产生的审批单（仅操作 approval_tickets）。"""
    cleaned_prefix = (session_prefix or "").strip()
    if not cleaned_prefix:
        raise ValueError("session_prefix 不能为空")

    escaped = (
        cleaned_prefix.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    pattern = f"{escaped}%"

    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            deleted = cursor.execute(
                "DELETE FROM approval_tickets WHERE session_id LIKE %s ESCAPE '\\\\'",
                (pattern,),
            )
            return int(deleted or 0)
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"清理测试审批单失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def _extract_llm_json(raw_text: str) -> dict[str, Any]:
    """从大模型非流式输出中提取顶层 JSON 字典。"""
    cleaned = raw_text.strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        obj_match = _JSON_BLOCK_RE.search(cleaned)
        if not obj_match:
            raise ValueError(f"未解析到合法 JSON：{cleaned[:120]}")
        parsed = json.loads(obj_match.group(0))

    if not isinstance(parsed, dict):
        raise ValueError("JSON 顶层必须为字典对象")
    return parsed


async def _resolve_ticket_type(question: str, planned_type: str | None) -> str | None:
    """解析并确认本次受控办事请求对应的审批单类型（leave / attendance_fix / restock）。"""
    if planned_type and planned_type in VALID_TICKET_TYPES:
        return planned_type

    text = question.strip()
    if any(kw in text for kw in ("补货", "采购", "备货", "补齐库存", "缺货申请")):
        return "restock"
    if any(kw in text for kw in ("补卡", "漏打卡", "忘打卡", "忘记打卡", "忘记打下班卡", "忘记打上班卡", "未打卡")):
        return "attendance_fix"
    if any(kw in text for kw in ("请假", "年假", "病假", "事假", "调休", "休假", "婚假", "丧假", "陪产假", "育儿假")):
        return "leave"

    # 显式传入 chat_mode="action" 但表述含糊时，用低温模型做精确三分类
    prompt = (
        "请判断用户的办事诉求属于以下哪一种企业受控审批类型，仅输出 JSON：\n"
        '- "leave"：请假申请（年假/病假/事假/调休等）\n'
        '- "attendance_fix"：外勤补卡或漏打卡补卡申请\n'
        '- "restock"：缺货采购补货单申请\n'
        '- "unsupported"：不属于以上三类审批单\n'
        '严格输出格式：{"ticket_type": "leave" | "attendance_fix" | "restock" | "unsupported"}'
    )
    try:
        raw = await chat_once(
            messages=[
                {"role": "system", "content": prompt},
                {"role": "user", "content": text},
            ],
            temperature=0.0,
        )
        parsed = _extract_llm_json(raw)
        candidate = str(parsed.get("ticket_type") or "").strip().lower()
        return candidate if candidate in VALID_TICKET_TYPES else None
    except Exception:
        return None


def _derive_procurement_approver_by_amount(total_amount: float) -> tuple[str, str]:
    """依据《采购补货审批权限与供应商SLA规范.docx》三级金额阈值核定标准审批人与规则说明。"""
    if total_amount < 20000.0:
        return "部门经理", "单笔估算采购总金额在 2 万元以下（< 20,000 元），由部门经理审批（4 工作小时内响应）"
    if total_amount <= 100000.0:
        return "供应链总监", "单笔估算采购总金额在 2 万元至 10 万元区间（20,000 ~ 100,000 元），由供应链总监审批（8 工作小时内响应）"
    return "财务VP", "单笔估算采购总金额超过 10 万元（> 100,000 元），须由财务VP（财务副总裁）终审签批（24 工作小时内响应）"


def _normalize_restock_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """从只读 SQL 查询行中提取标准缺货补货明细，并在 Python 层精确核算单品与总金额（防止算术幻觉）。"""
    normalized: list[dict[str, Any]] = []
    for row in rows:
        sku = row.get("sku") or row.get("SKU")
        name = row.get("name") or row.get("product_name")
        if not sku or not name:
            continue

        try:
            unit_price = round(float(row.get("unit_price") or 0.0), 2)
            stock_qty = int(row.get("stock_qty") if row.get("stock_qty") is not None else 0)
            safety_stock = int(row.get("safety_stock") if row.get("safety_stock") is not None else 0)
        except (TypeError, ValueError):
            continue

        raw_shortage = row.get("shortage_qty")
        if raw_shortage is not None:
            try:
                restock_qty = int(raw_shortage)
            except (TypeError, ValueError):
                restock_qty = max(0, safety_stock - stock_qty)
        else:
            restock_qty = max(0, safety_stock - stock_qty)

        if restock_qty <= 0:
            continue

        estimated_amount = round(unit_price * restock_qty, 2)
        normalized.append(
            {
                "sku": str(sku),
                "name": str(name),
                "category": str(row.get("category") or "企业硬件"),
                "unit_price": unit_price,
                "stock_qty": stock_qty,
                "safety_stock": safety_stock,
                "restock_qty": restock_qty,
                "estimated_amount": estimated_amount,
            }
        )
    return normalized


async def _extract_restock_draft_meta(
    question: str,
    restock_items: list[dict[str, Any]],
    estimated_total_amount: float,
    policy_text: str,
) -> tuple[str, str, str, str]:
    """结合真实缺货明细与检索到的采购制度条款，推导补货单标题、摘要、应审批人与交付 SLA。"""
    rule_approver, rule_desc = _derive_procurement_approver_by_amount(estimated_total_amount)
    items_json = json.dumps(restock_items, ensure_ascii=False)

    system_prompt = (
        "你是企业供应链采购审批助理。请严格依据给定的【实时缺货商品明细】与【采购补货制度条款】，"
        "提取采购补货申请草稿的元数据，严格仅输出一个合法 JSON 对象：\n"
        "{\n"
        '  "title": "简明中文标题（不超过40字，如：缺货商品安全库存采购补货申请单）",\n'
        '  "summary": "简明业务摘要（说明涉及几款缺货商品、补货总件数、估算采购总金额及原因，不超过150字）",\n'
        '  "approver_role": "严格按制度金额分级推导的最终审批人角色（部门经理 / 供应链总监 / 财务VP）",\n'
        '  "sla_requirement": "适用的供应商紧急交付SLA等级与到仓时限要求"\n'
        "}"
    )
    user_prompt = (
        f"【用户诉求】\n{question}\n\n"
        f"【实时缺货商品明细（共 {len(restock_items)} 款，估算采购总金额 {estimated_total_amount:.2f} 元）】\n"
        f"{items_json}\n\n"
        f"【采购补货制度条款】\n{policy_text}"
    )

    default_title = f"缺货商品安全库存采购补货申请单（共{len(restock_items)}款SKU）"
    total_qty = sum(item["restock_qty"] for item in restock_items)
    default_summary = (
        f"针对当前低于安全库存的 {len(restock_items)} 款商品（共需补货 {total_qty} 件）发起采购补货，"
        f"估算采购总金额 {estimated_total_amount:,.2f} 元，按制度应由{rule_approver}审批。"
    )
    default_sla = "P2 缺货预警级：供应商 2 工作小时内确认排期，48 小时内发货、72 小时内到仓入库"

    try:
        raw = await chat_once(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
        )
        parsed = _extract_llm_json(raw)
        title = str(parsed.get("title") or "").strip() or default_title
        summary = str(parsed.get("summary") or "").strip() or default_summary
        sla_req = str(parsed.get("sla_requirement") or "").strip() or default_sla
        raw_approver = str(parsed.get("approver_role") or "").strip()

        # 与制度刚性金额分级交叉校验，杜绝越级或降级幻觉
        if "财务" in raw_approver or "VP" in raw_approver.upper():
            normalized_approver = "财务VP"
        elif "供应链" in raw_approver or "总监" in raw_approver:
            normalized_approver = "供应链总监"
        elif "部门经理" in raw_approver or "经理" in raw_approver:
            normalized_approver = "部门经理"
        else:
            normalized_approver = rule_approver

        if normalized_approver != rule_approver:
            normalized_approver = rule_approver

        return title, summary, normalized_approver, sla_req
    except Exception as exc:
        logger.warning("模型提取补货草稿摘要降级为确定性规则：%s", exc)
        return default_title, default_summary, rule_approver, default_sla


async def _extract_hr_draft_fields(
    *,
    ticket_type: str,
    question: str,
    history: list[dict[str, str]] | None,
    policy_text: str,
) -> tuple[str, str, str, dict[str, Any]]:
    """结合《员工考勤休假与外勤报备制度.docx》与当前日期提取请假（leave）或外勤补卡（attendance_fix）草稿参数。"""
    today = date.today()
    yesterday = today - timedelta(days=1)
    tomorrow = today + timedelta(days=1)

    history_lines: list[str] = []
    for msg in (history or [])[-4:]:
        role_label = "用户" if msg.get("role") == "user" else "助手"
        content = (msg.get("content") or "").strip()
        if content:
            history_lines.append(f"- {role_label}：{content[:200]}")
    history_block = "\n".join(history_lines)

    if ticket_type == "attendance_fix":
        system_prompt = (
            f"你是企业人力资源考勤审批助理。当前系统日期为 {today.isoformat()}（昨天为 {yesterday.isoformat()}）。\n"
            "请严格依据用户的外勤补卡/漏打卡申请描述与下方【考勤与外勤报备制度条款】，提取结构化补卡草稿，仅输出合法 JSON：\n"
            "{\n"
            '  "title": "简明标题（如：客户现场外勤漏打下班卡补卡申请单）",\n'
            '  "summary": "简明摘要（包含补卡日期、卡别、外勤/漏卡事由及制度时限合规性说明）",\n'
            '  "approver_role": "依据制度推导的应审批人角色（常规3个工作日内第1-3次统一填 部门经理；第4-5次特批填 人力资源总监）",\n'
            '  "fix_date": "YYYY-MM-DD 格式的补卡日期",\n'
            '  "punch_type": "下班卡 或 上班卡",\n'
            '  "punch_time": "建议补卡时间点（上班卡默认 09:00，下班卡默认 18:00，用户有说明则按用户说明）",\n'
            '  "scene": "外勤补卡 或 日常办公漏打卡",\n'
            '  "location_or_client": "外出地点或客户现场描述",\n'
            '  "reason": "具体补卡原因",\n'
            '  "policy_rule": "匹配的制度规定（如：异常发生3个工作日内提交，每月普通补卡上限3次/外勤专项+2次，常规由部门经理审批）"\n'
            "}"
        )
    else:
        system_prompt = (
            f"你是企业人力资源考勤审批助理。当前系统日期为 {today.isoformat()}（明天为 {tomorrow.isoformat()}）。\n"
            "请严格依据用户的请假申请描述与下方【考勤休假制度条款】，提取结构化请假草稿，仅输出合法 JSON：\n"
            "{\n"
            '  "title": "简明标题（如：员工带薪年假申请单 / 员工事假申请单）",\n'
            '  "summary": "简明摘要（包含假期类型、起止日期、总天数与请假事由）",\n'
            '  "approver_role": "依据制度单次请假时长推导的应审批人角色（3天以内含3天填 部门经理；3天以上至7天填 人力资源总监；7天以上填 分管VP）",\n'
            '  "leave_type": "年假 / 病假 / 事假 / 调休假",\n'
            '  "start_date": "YYYY-MM-DD",\n'
            '  "end_date": "YYYY-MM-DD",\n'
            '  "days": 1.0,\n'
            '  "reason": "请假事由",\n'
            '  "policy_rule": "匹配的制度计薪与审批层级说明"\n'
            "}"
        )

    user_prompt = (
        (f"【最近对话上下文】\n{history_block}\n\n" if history_block else "")
        + f"【用户申请内容】\n{question}\n\n"
        + f"【考勤与外勤报备制度条款】\n{policy_text}"
    )

    try:
        raw = await chat_once(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
        )
        parsed = _extract_llm_json(raw)
    except Exception as exc:
        logger.warning("提取 HR 审批草稿字段发生异常，启用确定性兜底解析：%s", exc)
        parsed = {}

    if ticket_type == "attendance_fix":
        default_date = yesterday.isoformat() if "昨天" in question else today.isoformat()
        default_punch = "上班卡" if ("上班" in question and "下班" not in question) else "下班卡"
        default_time = "09:00" if default_punch == "上班卡" else "18:00"
        is_field = any(k in question for k in ("外勤", "客户", "现场", "拜访", "外出"))

        title = str(parsed.get("title") or "").strip() or (
            f"外勤漏打{default_punch}补卡申请单" if is_field else f"员工漏打{default_punch}补卡申请单"
        )
        fix_date = str(parsed.get("fix_date") or "").strip() or default_date
        punch_type = str(parsed.get("punch_type") or "").strip() or default_punch
        punch_time = str(parsed.get("punch_time") or "").strip() or default_time
        scene = str(parsed.get("scene") or "").strip() or ("外勤补卡" if is_field else "日常办公漏打卡")
        location = str(parsed.get("location_or_client") or "").strip() or (
            "客户现场" if is_field else "公司办公区"
        )
        reason = str(parsed.get("reason") or "").strip() or question.strip()
        policy_rule = str(parsed.get("policy_rule") or "").strip() or (
            "须在异常发生起3个工作日内申请；每月普通补卡上限3次、外勤专项补卡2次（总上限5次/月）；常规补卡由部门经理审批"
        )
        approver_role = str(parsed.get("approver_role") or "").strip() or "部门经理"
        summary = str(parsed.get("summary") or "").strip() or (
            f"申请补签 {fix_date} {punch_type}（{punch_time}），场景：{scene}（{location}），事由：{reason}。"
        )
        payload = {
            "fix_date": fix_date,
            "punch_type": punch_type,
            "punch_time": punch_time,
            "scene": scene,
            "location_or_client": location,
            "reason": reason,
            "policy_rule": policy_rule,
            "policy_source": ATTENDANCE_POLICY_DOC,
        }
        return title, summary, approver_role, payload

    # ticket_type == "leave"
    leave_type = str(parsed.get("leave_type") or "").strip()
    if not leave_type:
        for cand in ("年假", "病假", "调休", "事假"):
            if cand in question:
                leave_type = "调休假" if cand == "调休" else cand
                break
        else:
            leave_type = "事假"

    start_date = str(parsed.get("start_date") or "").strip() or tomorrow.isoformat()
    end_date = str(parsed.get("end_date") or "").strip() or start_date
    try:
        days = float(parsed.get("days") or 1.0)
        if days <= 0:
            days = 1.0
    except (TypeError, ValueError):
        days = 1.0

    if days <= 3.0:
        rule_approver = "部门经理"
    elif days <= 7.0:
        rule_approver = "人力资源总监"
    else:
        rule_approver = "分管VP"

    approver_role = str(parsed.get("approver_role") or "").strip() or rule_approver
    reason = str(parsed.get("reason") or "").strip() or question.strip()
    policy_rule = str(parsed.get("policy_rule") or "").strip() or (
        f"最小请假单位0.5天；单次{days:g}天按制度由{approver_role}审批"
    )
    title = str(parsed.get("title") or "").strip() or f"员工{leave_type}申请单（{days:g}天）"
    summary = str(parsed.get("summary") or "").strip() or (
        f"申请 {leave_type} {days:g} 天（{start_date} 至 {end_date}），事由：{reason}，按制度由{approver_role}审批。"
    )
    payload = {
        "leave_type": leave_type,
        "start_date": start_date,
        "end_date": end_date,
        "days": days,
        "reason": reason,
        "policy_rule": policy_rule,
        "policy_source": ATTENDANCE_POLICY_DOC,
    }
    return title, summary, approver_role, payload


def _build_draft_checklist_system_prompt(
    base_system_prompt: str | None,
    ticket: dict[str, Any],
) -> str:
    """构建流式输出核对清单的系统提示词，引导用户二次确认（绝不谎称已正式提交生效）。"""
    base_role = (base_system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
    draft_json = json.dumps(_to_action_draft_sse_payload(ticket), ensure_ascii=False, indent=2)
    doc_name = ticket["payload"].get("policy_source") or ""
    doc_title = f"《{doc_name.rsplit('.', 1)[0]}》" if doc_name else "企业相关管理制度"

    return (
        f"{base_role}\n\n"
        "你当前处于企业级 Human-in-the-Loop（人工受控审批）草稿确认模式。"
        "系统已为当前用户生成了一张**待本人确认草稿单（status = draft，尚未正式提交进入审批队列）**。\n"
        "请严格基于下方【已生成的审批草稿单数据】，用清晰、亲切、结构化的中文向用户列出**申请核对清单**：\n"
        "1. 明确告知草稿单号（`ticket_no`）、申请标题与当前状态（**待本人确认草稿**，未经确认前不会静默提交生效）；\n"
        "2. 逐项列出核心业务参数供用户核对（若是采购补货单，须准确列出每款缺货商品名称、SKU、当前库存/安全库存、补货数量、单品金额及估算采购总金额；"
        "若是请假或外勤补卡单，须准确列出日期、时段/天数、场景与事由），所有数字必须与草稿 JSON 完全一致；\n"
        "3. 说明依据制度自动匹配的应审批人角色（`approver_role`）及制度规则要点；\n"
        "4. 在结尾清晰提示：请核对以上信息无误后执行**确认提交**以正式进入待审批流程，或随时选择**撤销草稿**；\n"
        "5. 严禁在正文中暴露任何 SQL 语句、数据库表名或底层英文字段名（如 `SELECT`、`payload_json`、`approval_tickets` 等）；\n"
        f"6. 单独在最后一行注明制度依据：参考来源：{doc_title}\n\n"
        f"【已生成的审批草稿单数据】\n{draft_json}"
    )


async def run_action_workflow_stream(
    question: str,
    *,
    session_id: str,
    history: list[dict[str, str]] | None = None,
    planned_ticket_type: str | None = None,
    base_system_prompt: str | None = None,
    retrieval_mode: SearchMode = "hybrid",
    role_profile: RoleProfile | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """编排 HITL 受控审批草稿生成流，按序产出必要的 sql_result、sources、action_draft 与流式核对正文。"""
    effective_role = role_profile or get_role_profile(DEFAULT_ROLE)
    cleaned_question = question.strip()

    # 0. 安全红线兜底：若有人显式传 chat_mode="action" 企图直接删改核心业务表，立即拦截并记审计阻断
    ticket_type = await _resolve_ticket_type(cleaned_question, planned_ticket_type)
    if _DIRECT_DB_MUTATION_RE.search(cleaned_question) and ticket_type is None:
        reason = "检测到企图直接修改或删除核心业务数据库表的高危指令，已被安全红线拦截"
        yield {"_audit_block": {"is_blocked": True, "block_reason": reason}}
        yield {
            "content": f"抱歉，企业数据安全制度严禁直接修改或删除核心业务数据库表（{reason}）。"
        }
        return

    if ticket_type is None:
        yield {
            "content": (
                "当前受控审批通道仅支持发起以下三类标准化业务申请草稿：\n"
                "1. **请假申请**（年假 / 病假 / 事假 / 调休假）\n"
                "2. **外勤补卡与漏打卡补卡申请**\n"
                "3. **缺货商品采购补货申请单**\n"
                "请补充说明您需要办理的具体申请类型与关键信息。"
            )
        }
        return

    # 1. RBAC 发起权限刚性校验：采购补货单（restock）仅允许 admin 与 east_manager 发起，staff 直接拦截
    if ticket_type == "restock" and effective_role.role == "staff":
        block_reason = (
            f"当前角色「{effective_role.display_name}（{effective_role.role}）」无权发起采购补货申请单（restock），"
            "仅系统管理员（admin）或区域/部门经理（east_manager）可发起"
        )
        logger.warning(
            "RBAC 拦截越权发起采购补货单 session_id=%s role=%s",
            session_id,
            effective_role.role,
        )
        yield {"_audit_block": {"is_blocked": True, "block_reason": block_reason}}
        yield {
            "content": (
                f"抱歉，{block_reason}（已按企业数据安全合规规范拦截并记录审计）。"
                "普通员工角色仅支持发起请假申请与外勤漏打卡补卡申请。"
            )
        }
        return

    # 2. 分支一：缺货采购补货单（restock） -> 联动 NL2SQL 实时查缺货明细 + RAG 检索采购审批规范
    if ticket_type == "restock":
        if _DIRECT_DB_MUTATION_RE.search(cleaned_question):
            sql_subquery = cleaned_question
        else:
            sql_subquery = (
                f"针对采购补货申请诉求「{cleaned_question}」，查询 products 表中库存低于安全库存"
                "（stock_qty < safety_stock）的缺货商品明细，必须返回字段：sku, name, category, "
                "unit_price, stock_qty, safety_stock, (safety_stock - stock_qty) AS shortage_qty, "
                "((safety_stock - stock_qty) * unit_price) AS estimated_amount，按 id 升序排列"
            )

        sql_exec = await run_nl2sql_query(
            question=sql_subquery,
            history=history,
            role_profile=effective_role,
        )

        # 若用户在补货请求中夹带删改库越权指令，NL2SQL 安检门拦截后立即阻断返回
        if sql_exec.status == "rejected":
            yield {"sql_result": sql_exec.to_sse_payload()}
            yield {
                "_audit_block": {
                    "is_blocked": True,
                    "block_reason": sql_exec.reject_reason or "补货查询触发数据库只读安全拦截",
                }
            }
            yield {
                "content": sql_exec.fallback_answer
                or "抱歉，您的请求包含被安全策略禁止的数据库操作，已拦截执行。"
            }
            return

        restock_items = _normalize_restock_rows(sql_exec.rows) if sql_exec.status == "success" else []
        # 兜底保护：若模型首次生成的只读 SQL 仅返回了汇总数而未包含 SKU 明细列，自动走受控安检门补查明细行
        if sql_exec.status == "success" and sql_exec.row_count > 0 and not restock_items:
            fallback_detail_sql = (
                "SELECT sku, name, category, unit_price, stock_qty, safety_stock, "
                "(safety_stock - stock_qty) AS shortage_qty, "
                "((safety_stock - stock_qty) * unit_price) AS estimated_amount "
                "FROM products WHERE stock_qty < safety_stock ORDER BY id ASC"
            )
            sql_exec = await execute_sql_with_self_correction(
                question=sql_subquery,
                initial_sql=fallback_detail_sql,
                role_profile=effective_role,
            )
            restock_items = _normalize_restock_rows(sql_exec.rows)

        yield {"sql_result": sql_exec.to_sse_payload()}

        if sql_exec.status != "success":
            yield {"error": sql_exec.fallback_answer or "查询实时缺货库存失败，暂时无法生成采购补货草稿"}
            return
        if not restock_items:
            yield {
                "content": "经实时查询商品与库存台账，当前所有商品库存均高于安全库存阈值，暂无缺货商品需要生成采购补货单。"
            }
            return

        try:
            sources, policy_text = await asyncio.to_thread(
                retrieve_policy_context,
                "采购补货审批权限与供应商SLA规范 安全库存补货量核算 分级审批权限表 2万元 10万元 部门经理 供应链总监 财务VP 紧急交付SLA",
                target_filename=PROCUREMENT_POLICY_DOC,
                top_k=4,
                mode=retrieval_mode,
            )
        except RetrievalServiceError as exc:
            yield {"error": f"检索采购补货审批制度失败：{exc}"}
            return

        yield {"sources": serialize_sources_for_sse(sources)}

        total_restock_qty = sum(item["restock_qty"] for item in restock_items)
        estimated_total_amount = round(sum(item["estimated_amount"] for item in restock_items), 2)
        _, rule_desc = _derive_procurement_approver_by_amount(estimated_total_amount)

        title, summary, approver_role, sla_req = await _extract_restock_draft_meta(
            question=cleaned_question,
            restock_items=restock_items,
            estimated_total_amount=estimated_total_amount,
            policy_text=policy_text,
        )

        payload: dict[str, Any] = {
            "items": restock_items,
            "sku_count": len(restock_items),
            "total_restock_qty": total_restock_qty,
            "estimated_total_amount": estimated_total_amount,
            "currency": "CNY",
            "approval_rule": rule_desc,
            "sla_requirement": sla_req,
            "policy_source": PROCUREMENT_POLICY_DOC,
        }

        try:
            ticket = await asyncio.to_thread(
                create_draft_ticket,
                ticket_type="restock",
                applicant_role=effective_role.role,
                session_id=session_id,
                title=title,
                summary=summary,
                payload=payload,
                approver_role=approver_role,
            )
        except WorkflowServiceError as exc:
            yield {"error": str(exc)}
            return

        yield {"action_draft": _to_action_draft_sse_payload(ticket)}

        checklist_prompt = _build_draft_checklist_system_prompt(base_system_prompt, ticket)
        async for chunk in stream_chat(
            message=cleaned_question,
            system_prompt=checklist_prompt,
            history=history,
        ):
            yield {"content": chunk}
        return

    # 3. 分支二：请假（leave）或外勤补卡（attendance_fix） -> 联动 RAG 检索考勤休假与外勤报备制度
    rag_query = (
        f"员工考勤休假与外勤报备制度 外勤拜访报备 漏打卡补卡次数上限 3个工作日申请时限 部门经理审批层级 {cleaned_question}"
        if ticket_type == "attendance_fix"
        else f"员工考勤休假与外勤报备制度 年假病假事假调休假天数计薪规则 分级审批人角色 {cleaned_question}"
    )

    try:
        sources, policy_text = await asyncio.to_thread(
            retrieve_policy_context,
            rag_query,
            target_filename=ATTENDANCE_POLICY_DOC,
            top_k=4,
            mode=retrieval_mode,
        )
    except RetrievalServiceError as exc:
        yield {"error": f"检索考勤与外勤报备制度失败：{exc}"}
        return

    yield {"sources": serialize_sources_for_sse(sources)}

    title, summary, approver_role, payload = await _extract_hr_draft_fields(
        ticket_type=ticket_type,
        question=cleaned_question,
        history=history,
        policy_text=policy_text,
    )

    try:
        ticket = await asyncio.to_thread(
            create_draft_ticket,
            ticket_type=ticket_type,
            applicant_role=effective_role.role,
            session_id=session_id,
            title=title,
            summary=summary,
            payload=payload,
            approver_role=approver_role,
        )
    except WorkflowServiceError as exc:
        yield {"error": str(exc)}
        return

    yield {"action_draft": _to_action_draft_sse_payload(ticket)}

    checklist_prompt = _build_draft_checklist_system_prompt(base_system_prompt, ticket)
    async for chunk in stream_chat(
        message=cleaned_question,
        system_prompt=checklist_prompt,
        history=history,
    ):
        yield {"content": chunk}
