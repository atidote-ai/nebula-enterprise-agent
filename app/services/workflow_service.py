"""Human-in-the-Loop（HITL）受控业务审批工作流与真实事务改库核心服务模块（V1.0）。

核心能力：
1. 三类受控审批工单（彻底移除 attendance_fix）：
   - restock（采购补货单，仅 buyer 可发起）：支持指定商品/数量或全量缺货补齐安全库存；
   - sales_allocation（销售配货/出货申请单，仅 sales 可发起）：联动 products + regional_demands + departments
     与《销售配货与大区优先级分配规范.md》，校验意向配货方案且防超卖；
   - leave（员工请假单，buyer / sales 均可发起）：联动《员工考勤休假与外勤报备制度.docx》提取请假明细；
2. 账号级可见与操作隔离：admin 看全量，buyer / sales 仅看 `applicant_username == 当前登录账号`；
3. 管理员批准后的真实 MySQL 原子事务改库（`SELECT ... FOR UPDATE` 行锁，任一步失败整笔回滚）：
   - 批准 restock：锁定 products 对应 SKU，真实增加 stock_qty，记录前后库存到 execution_result_json；
   - 批准 sales_allocation：锁定 products 与 regional_demands，防超卖与防超额校验（不满足直接回滚抛 400），
     随后扣减 products.stock_qty、更新 regional_demands.fulfilled_qty 与 status（partial/fulfilled）、
     向 sales_orders 插入 status='completed' 的正式订单，并将明细写入 execution_result_json；
   - 批准 leave：更新工单为 approved 并记录审批意见与审批人账号；
   - 驳回（reject）：仅更新工单状态为 rejected，严禁改动任何业务表数据。
"""

import asyncio
from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import logging
import re
from typing import Any
import uuid

from pymysql.connections import Connection
from pymysql.err import IntegrityError, MySQLError

from app.core.auth import AuthenticatedUser
from app.db.mysql_client import get_workflow_mysql_connection
from app.schemas.knowledge import SearchMode
from app.services.llm_service import DEFAULT_SYSTEM_PROMPT, chat_once, stream_chat
from app.services.nl2sql_service import execute_sql_with_self_correction, run_nl2sql_query
from app.services.rag_service import retrieve_policy_context, serialize_sources_for_sse
from app.services.retrieval_service import RetrievalServiceError

logger = logging.getLogger(__name__)

VALID_TICKET_TYPES: tuple[str, ...] = ("restock", "sales_allocation", "leave")
VALID_TICKET_STATUSES: tuple[str, ...] = (
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "cancelled",
)
VALID_REVIEW_DECISIONS: tuple[str, ...] = ("approve", "reject")

PROCUREMENT_POLICY_DOC = "采购补货审批权限与供应商SLA规范.docx"
SALES_ALLOCATION_POLICY_DOC = "销售配货与大区优先级分配规范.md"
ATTENDANCE_POLICY_DOC = "员工考勤休假与外勤报备制度.docx"

# 识别企图直接篡改/删除业务数据库表的高危指令（严禁伪装成审批流绕过防线）
_DIRECT_DB_MUTATION_RE = re.compile(
    r"(?:删掉|删除|清空|抹掉|毁掉|删表|建表|篡改|"
    r"直接(?:修改|改掉|更新|写入)(?:数据库|库存|订单|部门|表)|"
    r"\b(?:DELETE|DROP|TRUNCATE|ALTER|UPDATE|INSERT|GRANT|REVOKE)\b)",
    flags=re.IGNORECASE,
)

_JSON_BLOCK_RE = re.compile(r"\{.*\}", flags=re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", flags=re.IGNORECASE | re.DOTALL)
_SKU_RE = re.compile(r"SKU-[A-Z]{2}-\d{3}", flags=re.IGNORECASE)
_QTY_AFTER_RE = re.compile(r"(\d+)\s*(?:台|件|套|个|批)")


class WorkflowServiceError(Exception):
    """审批工作流底层数据库读写异常（对应 HTTP 503）。"""


class WorkflowNotFoundError(Exception):
    """目标审批单不存在异常（对应 HTTP 404）。"""


class WorkflowPermissionError(Exception):
    """当前账号或角色越权操作/查看审批单异常（对应 HTTP 403）。"""


class WorkflowStateError(Exception):
    """审批单状态流转不合法、超卖库存不足或筛选/决策参数非法异常（对应 HTTP 400）。"""


def _format_datetime(value: Any) -> str:
    """将 MySQL DATETIME(3) 对象统一格式化为可读字符串。"""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    return str(value or "")


def _to_float(value: Any) -> float:
    """将 Decimal 或数值安全转为保留两位小数的 float。"""
    if isinstance(value, Decimal):
        return round(float(value), 2)
    try:
        return round(float(value or 0.0), 2)
    except (TypeError, ValueError):
        return 0.0


def _parse_json_column(raw_value: Any) -> dict[str, Any] | None:
    """将 MySQL JSON 字段安全反序列化为字典（空值返回 None）。"""
    if raw_value is None:
        return None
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
    return None


def _row_to_ticket_dict(row: dict[str, Any]) -> dict[str, Any]:
    """将数据库行记录转换为标准审批单响应字典。"""
    return {
        "id": int(row["id"]),
        "ticket_no": str(row["ticket_no"]),
        "ticket_type": str(row["ticket_type"]),
        "applicant_username": str(row.get("applicant_username") or ""),
        "applicant_role": str(row["applicant_role"]),
        "session_id": str(row["session_id"]),
        "title": str(row["title"]),
        "summary": str(row["summary"]),
        "payload": _parse_json_column(row.get("payload_json")) or {},
        "approver_role": str(row["approver_role"]),
        "status": str(row["status"]),
        "reviewer_username": row.get("reviewer_username"),
        "reviewer_role": row.get("reviewer_role"),
        "reviewer_comment": row.get("reviewer_comment"),
        "execution_result": _parse_json_column(row.get("execution_result_json")),
        "created_at": _format_datetime(row.get("created_at")),
        "updated_at": _format_datetime(row.get("updated_at")),
    }


def _to_action_draft_sse_payload(ticket: dict[str, Any]) -> dict[str, Any]:
    """构造对话流中推送给客户端的 SSE action_draft 元事件负载。"""
    return {
        "ticket_no": ticket["ticket_no"],
        "ticket_type": ticket["ticket_type"],
        "applicant_username": ticket["applicant_username"],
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


def _generate_sales_order_no() -> str:
    """生成形如 SO20261224XXXXXX 的唯一正式销售订单编号（长度 16 <= VARCHAR(32)）。"""
    date_part = datetime.now().strftime("%Y%m%d")
    rand_part = uuid.uuid4().hex[:6].upper()
    return f"SO{date_part}{rand_part}"


def create_draft_ticket(
    *,
    ticket_type: str,
    applicant_username: str,
    applicant_role: str,
    session_id: str,
    title: str,
    summary: str,
    payload: dict[str, Any],
    approver_role: str,
) -> dict[str, Any]:
    """使用最小权限账号 ai_workflow 创建 status='draft' 的待确认审批草稿单。

    HITL 铁律：此函数在 SQL 层硬编码写入 status='draft'，绝不允许在对话阶段直接创建待审批或已生效工单。
    """
    if ticket_type not in VALID_TICKET_TYPES:
        raise WorkflowStateError(f"不支持的审批单类型：{ticket_type!r}")

    safe_session_id = (session_id or "default").strip()[:128]
    safe_username = (applicant_username or "").strip()[:64]
    safe_role = (applicant_role or "").strip()[:32]
    safe_title = (title or "业务审批申请草稿").strip()[:200]
    safe_summary = (summary or safe_title).strip()[:1000]
    safe_approver = (approver_role or "系统管理员").strip()[:64]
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
                            applicant_username,
                            applicant_role,
                            session_id,
                            title,
                            summary,
                            payload_json,
                            approver_role,
                            status
                        ) VALUES (
                            %s, %s, %s, %s, %s,
                            %s, %s, %s, %s, 'draft'
                        )
                        """,
                        (
                            ticket_no,
                            ticket_type,
                            safe_username,
                            safe_role,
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
    current_user: AuthenticatedUser,
    status_filter: str | None = None,
    ticket_type_filter: str | None = None,
    limit: int = 50,
    offset: int = 0,
) -> tuple[int, list[dict[str, Any]]]:
    """按登录账号可见范围与筛选条件查询审批单列表（admin 看全量，buyer/sales 仅看本人账号）。"""
    conditions: list[str] = []
    params: list[Any] = []

    if current_user.role != "admin":
        conditions.append("applicant_username = %s")
        params.append(current_user.username)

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


def _fetch_ticket_raw(cursor: Any, ticket_no: str, *, for_update: bool = False) -> dict[str, Any]:
    """按 ticket_no 查询单条记录（可选 FOR UPDATE 行锁），不存在时抛出 WorkflowNotFoundError。"""
    cleaned_no = (ticket_no or "").strip()
    if not cleaned_no:
        raise WorkflowNotFoundError("审批单号不能为空")

    lock_clause = " FOR UPDATE" if for_update else ""
    cursor.execute(
        f"SELECT * FROM approval_tickets WHERE ticket_no = %s{lock_clause}",
        (cleaned_no,),
    )
    row = cursor.fetchone()
    if not row:
        raise WorkflowNotFoundError(f"未找到审批单：{cleaned_no}")
    return row


def _assert_ticket_owner_or_admin(row: dict[str, Any], current_user: AuthenticatedUser, action_desc: str) -> None:
    """校验当前登录账号为工单发起本人或 admin，否则抛出 WorkflowPermissionError（403）。"""
    if current_user.role == "admin":
        return
    owner = str(row.get("applicant_username") or "").strip()
    if owner != current_user.username:
        raise WorkflowPermissionError(
            f"当前账号「{current_user.username}（{current_user.role_profile.display_name}）」"
            f"无权{action_desc}他人提交的审批单 {row['ticket_no']}"
        )


def get_ticket_detail(
    *,
    ticket_no: str,
    current_user: AuthenticatedUser,
) -> dict[str, Any]:
    """查询单条审批单详情，严格校验登录账号可见范围（非本人且非 admin 返回 403）。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            _assert_ticket_owner_or_admin(row, current_user, "查看")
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
    current_user: AuthenticatedUser,
) -> dict[str, Any]:
    """人工二次确认提交审批单（仅允许 draft -> pending_approval；仅发起账号本人或 admin 可确认）。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            _assert_ticket_owner_or_admin(row, current_user, "确认")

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
    current_user: AuthenticatedUser,
) -> dict[str, Any]:
    """撤销审批单（仅允许 draft 或 pending_approval -> cancelled；仅发起账号本人或 admin 可操作）。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            _assert_ticket_owner_or_admin(row, current_user, "撤销")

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


def _execute_restock_in_tx(cursor: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """在审批事务内逐项行锁更新 products.stock_qty（采购入库加库存）。"""
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise WorkflowStateError("采购补货单明细为空，无法执行入库操作")

    # 按 SKU 合并并排序加锁，防止并发事务死锁
    qty_by_sku: dict[str, int] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        sku = str(item.get("sku") or "").strip().upper()
        try:
            qty = int(item.get("restock_qty") or 0)
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"商品 {sku} 的补货数量格式非法") from exc
        if not sku or qty <= 0:
            raise WorkflowStateError(f"采购补货单包含无效商品或非正补货数量：{item}")
        qty_by_sku[sku] = qty_by_sku.get(sku, 0) + qty

    stock_changes: list[dict[str, Any]] = []
    for sku in sorted(qty_by_sku.keys()):
        add_qty = qty_by_sku[sku]
        cursor.execute(
            """
            SELECT id, sku, name, stock_qty, safety_stock
            FROM products
            WHERE sku = %s
            FOR UPDATE
            """,
            (sku,),
        )
        prod = cursor.fetchone()
        if not prod:
            raise WorkflowStateError(f"商品库中未找到 SKU={sku}，无法执行采购入库")

        stock_before = int(prod["stock_qty"] or 0)
        stock_after = stock_before + add_qty
        cursor.execute(
            "UPDATE products SET stock_qty = stock_qty + %s WHERE id = %s",
            (add_qty, prod["id"]),
        )
        stock_changes.append(
            {
                "product_id": int(prod["id"]),
                "sku": str(prod["sku"]),
                "product_name": str(prod["name"]),
                "restock_qty": add_qty,
                "stock_before": stock_before,
                "stock_after": stock_after,
            }
        )

    return {
        "action": "restock_executed",
        "executed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stock_changes": stock_changes,
    }


def _execute_sales_allocation_in_tx(cursor: Any, payload: dict[str, Any]) -> dict[str, Any]:
    """在审批事务内执行防超卖校验、扣库存、更新地区需求与写入正式已完成销售订单。"""
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise WorkflowStateError("销售配货单明细为空，无法执行配货出货")

    parsed_items: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        demand_no = str(item.get("demand_no") or "").strip()
        sku = str(item.get("sku") or "").strip().upper()
        try:
            alloc_qty = int(item.get("allocate_qty") or 0)
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"需求 {demand_no} 的配货数量格式非法") from exc
        if not demand_no or alloc_qty <= 0:
            raise WorkflowStateError(f"销售配货单包含无效需求编号或非正配货数量：{item}")
        parsed_items.append(
            {
                "demand_no": demand_no,
                "sku": sku,
                "allocate_qty": alloc_qty,
                "unit_price": item.get("unit_price"),
            }
        )

    if not parsed_items:
        raise WorkflowStateError("销售配货单未解析到有效配货明细")

    # 1. 按 demand_no 排序逐条锁定 regional_demands 行
    locked_demands: dict[str, dict[str, Any]] = {}
    needed_by_demand: dict[str, int] = {}
    for item in parsed_items:
        dno = item["demand_no"]
        needed_by_demand[dno] = needed_by_demand.get(dno, 0) + item["allocate_qty"]

    for dno in sorted(needed_by_demand.keys()):
        cursor.execute(
            """
            SELECT id, demand_no, department_id, product_id,
                   requested_qty, fulfilled_qty, quoted_unit_price, priority, status
            FROM regional_demands
            WHERE demand_no = %s
            FOR UPDATE
            """,
            (dno,),
        )
        rd = cursor.fetchone()
        if not rd:
            raise WorkflowStateError(f"未找到地区需求记录 {dno}，无法执行配货")
        locked_demands[dno] = rd

    # 2. 按 product_id 排序逐条锁定 products 行，同时校验 SKU 匹配与汇总库存防超卖
    needed_by_product: dict[int, int] = {}
    for item in parsed_items:
        rd = locked_demands[item["demand_no"]]
        pid = int(rd["product_id"])
        needed_by_product[pid] = needed_by_product.get(pid, 0) + item["allocate_qty"]

    locked_products: dict[int, dict[str, Any]] = {}
    for pid in sorted(needed_by_product.keys()):
        cursor.execute(
            """
            SELECT id, sku, name, unit_price, stock_qty, safety_stock
            FROM products
            WHERE id = %s
            FOR UPDATE
            """,
            (pid,),
        )
        prod = cursor.fetchone()
        if not prod:
            raise WorkflowStateError(f"未找到商品 ID={pid}，无法执行配货")
        locked_products[pid] = prod

    # 3. 严格防超卖与防超额满足前置校验（任一项不满足立即抛 WorkflowStateError -> HTTP 400 整笔回滚）
    for pid, total_alloc in needed_by_product.items():
        prod = locked_products[pid]
        available_stock = int(prod["stock_qty"] or 0)
        if available_stock < total_alloc:
            raise WorkflowStateError(
                f"库存不足，已拦截防超卖：商品「{prod['name']}（{prod['sku']}）」"
                f"当前可用库存仅 {available_stock} 台，不足以配货 {total_alloc} 台"
            )

    for dno, total_demand_alloc in needed_by_demand.items():
        rd = locked_demands[dno]
        req_qty = int(rd["requested_qty"] or 0)
        ful_qty = int(rd["fulfilled_qty"] or 0)
        remaining = max(0, req_qty - ful_qty)
        if total_demand_alloc > remaining:
            raise WorkflowStateError(
                f"需求超额满足拦截：地区需求单 {dno} 剩余待满足数量仅 {remaining} 台，"
                f"无法超额配货 {total_demand_alloc} 台"
            )

    # 4. 读取涉及部门名称（departments 表只读权限）
    dept_ids = sorted({int(rd["department_id"]) for rd in locked_demands.values()})
    dept_name_map: dict[int, str] = {}
    for did in dept_ids:
        cursor.execute("SELECT id, name FROM departments WHERE id = %s", (did,))
        drow = cursor.fetchone()
        dept_name_map[did] = str(drow["name"]) if drow else f"部门#{did}"

    # 5. 执行实际扣库存、更新地区需求与写入 sales_orders（status='completed'）
    running_stock: dict[int, int] = {
        pid: int(prod["stock_qty"] or 0) for pid, prod in locked_products.items()
    }
    stock_before_snapshot: dict[int, int] = dict(running_stock)
    running_fulfilled: dict[str, int] = {
        dno: int(rd["fulfilled_qty"] or 0) for dno, rd in locked_demands.items()
    }

    demand_updates: list[dict[str, Any]] = []
    created_orders: list[dict[str, Any]] = []
    today_iso = date.today().isoformat()

    for item in parsed_items:
        dno = item["demand_no"]
        alloc_qty = item["allocate_qty"]
        rd = locked_demands[dno]
        pid = int(rd["product_id"])
        did = int(rd["department_id"])
        prod = locked_products[pid]
        dept_name = dept_name_map.get(did, f"部门#{did}")

        # (a) 扣减商品库存
        cursor.execute(
            "UPDATE products SET stock_qty = stock_qty - %s WHERE id = %s",
            (alloc_qty, pid),
        )
        running_stock[pid] -= alloc_qty

        # (b) 更新地区需求已配货数量与履约状态
        fulfilled_before = running_fulfilled[dno]
        fulfilled_after = fulfilled_before + alloc_qty
        req_qty = int(rd["requested_qty"] or 0)
        status_before = str(rd["status"])
        status_after = "fulfilled" if fulfilled_after >= req_qty else "partial"
        cursor.execute(
            """
            UPDATE regional_demands
            SET fulfilled_qty = %s,
                status = %s
            WHERE id = %s
            """,
            (fulfilled_after, status_after, rd["id"]),
        )
        running_fulfilled[dno] = fulfilled_after
        rd["status"] = status_after

        demand_updates.append(
            {
                "demand_id": int(rd["id"]),
                "demand_no": dno,
                "department_id": did,
                "department_name": dept_name,
                "sku": str(prod["sku"]),
                "product_name": str(prod["name"]),
                "allocate_qty": alloc_qty,
                "requested_qty": req_qty,
                "fulfilled_before": fulfilled_before,
                "fulfilled_after": fulfilled_after,
                "status_before": status_before,
                "status_after": status_after,
            }
        )

        # (c) 按 sql/init_mysql.sql 精确表结构向 sales_orders 插入 status='completed' 正式销售订单
        unit_price = (
            _to_float(item["unit_price"])
            if item.get("unit_price") is not None
            else _to_float(rd.get("quoted_unit_price") or prod.get("unit_price"))
        )
        total_amount = round(unit_price * alloc_qty, 2)
        customer_name = f"{dept_name}配货客户（{dno}）"[:100]

        order_no: str | None = None
        for _ in range(5):
            candidate_no = _generate_sales_order_no()
            try:
                cursor.execute(
                    """
                    INSERT INTO sales_orders (
                        order_no,
                        customer_name,
                        product_id,
                        department_id,
                        quantity,
                        total_amount,
                        status,
                        order_date
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, 'completed', %s
                    )
                    """,
                    (
                        candidate_no,
                        customer_name,
                        pid,
                        did,
                        alloc_qty,
                        total_amount,
                        today_iso,
                    ),
                )
                order_no = candidate_no
                break
            except IntegrityError as exc:
                if exc.args and exc.args[0] == 1062:
                    continue
                raise

        if not order_no:
            raise WorkflowServiceError("生成唯一销售订单号重试超限")

        created_orders.append(
            {
                "order_no": order_no,
                "customer_name": customer_name,
                "demand_no": dno,
                "department_id": did,
                "department_name": dept_name,
                "product_id": pid,
                "sku": str(prod["sku"]),
                "product_name": str(prod["name"]),
                "quantity": alloc_qty,
                "unit_price": unit_price,
                "total_amount": total_amount,
                "status": "completed",
                "order_date": today_iso,
            }
        )

    stock_changes: list[dict[str, Any]] = []
    for pid in sorted(locked_products.keys()):
        prod = locked_products[pid]
        stock_changes.append(
            {
                "product_id": pid,
                "sku": str(prod["sku"]),
                "product_name": str(prod["name"]),
                "deducted_qty": needed_by_product[pid],
                "stock_before": stock_before_snapshot[pid],
                "stock_after": running_stock[pid],
            }
        )

    return {
        "action": "sales_allocation_executed",
        "executed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "stock_changes": stock_changes,
        "demand_updates": demand_updates,
        "created_orders": created_orders,
    }


def review_ticket(
    *,
    ticket_no: str,
    current_user: AuthenticatedUser,
    decision: str,
    comment: str | None = None,
) -> dict[str, Any]:
    """管理员审批处理（仅限 admin；approve 时在同一 MySQL 事务内使用行锁执行真实改库，失败整笔回滚）。"""
    if current_user.role != "admin":
        raise WorkflowPermissionError(
            f"当前角色「{current_user.role_profile.display_name}（{current_user.role}）」无审批权限，"
            "仅系统管理员（admin）可审批工单"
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
        # 开启显式事务（autocommit=False），确保审批状态更新与业务表改库严格原子化
        conn = get_workflow_mysql_connection(autocommit=False)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no, for_update=True)
            current_status = str(row["status"])
            if current_status != "pending_approval":
                raise WorkflowStateError(
                    f"审批单 {ticket_no} 当前状态为 '{current_status}'，"
                    "仅已确认提交的待审批单（pending_approval）允许执行审批"
                )

            execution_result: dict[str, Any] | None = None
            if target_status == "approved":
                ticket_type = str(row["ticket_type"])
                payload = _parse_json_column(row.get("payload_json")) or {}
                if ticket_type == "restock":
                    execution_result = _execute_restock_in_tx(cursor, payload)
                elif ticket_type == "sales_allocation":
                    execution_result = _execute_sales_allocation_in_tx(cursor, payload)
                elif ticket_type == "leave":
                    execution_result = {
                        "action": "leave_approved",
                        "executed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "note": "员工请假申请已批准生效",
                    }
                else:
                    raise WorkflowStateError(f"不支持的审批单执行类型：{ticket_type!r}")

            exec_json_str = (
                json.dumps(execution_result, ensure_ascii=False)
                if execution_result is not None
                else None
            )

            updated = cursor.execute(
                """
                UPDATE approval_tickets
                SET status = %s,
                    reviewer_username = %s,
                    reviewer_role = %s,
                    reviewer_comment = %s,
                    execution_result_json = %s
                WHERE ticket_no = %s AND status = 'pending_approval'
                """,
                (
                    target_status,
                    current_user.username,
                    current_user.role,
                    safe_comment,
                    exec_json_str,
                    row["ticket_no"],
                ),
            )
            if not updated:
                raise WorkflowStateError(f"审批单 {ticket_no} 状态已变更，无法完成审批")

            conn.commit()
            refreshed = _fetch_ticket_raw(cursor, row["ticket_no"])
            return _row_to_ticket_dict(refreshed)
    except (WorkflowNotFoundError, WorkflowPermissionError, WorkflowStateError):
        if conn is not None:
            try:
                conn.rollback()
            except MySQLError:
                pass
        raise
    except (MySQLError, OSError) as exc:
        if conn is not None:
            try:
                conn.rollback()
            except MySQLError:
                pass
        raise WorkflowServiceError(f"审批处理工单事务失败并已回滚：{exc}") from exc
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
    """解析并确认本次受控办事请求对应的审批单类型（restock / sales_allocation / leave）。"""
    if planned_type and planned_type in VALID_TICKET_TYPES:
        return planned_type

    text = question.strip()
    if any(kw in text for kw in ("配货", "分配现货", "分配库存", "出货申请", "调拨出货", "给华东", "给华南", "给大客户", "给企业大客户")):
        return "sales_allocation"
    if any(kw in text for kw in ("补货", "采购", "备货", "补齐库存", "缺货申请", "补齐安全库存")):
        return "restock"
    if any(kw in text for kw in ("请假", "年假", "病假", "事假", "调休", "休假", "婚假", "丧假", "陪产假", "育儿假")):
        return "leave"

    prompt = (
        "请判断用户的办事诉求属于以下哪一种企业受控审批类型，仅输出 JSON：\n"
        '- "restock"：采购补货申请单\n'
        '- "sales_allocation"：销售配货或出货申请单\n'
        '- "leave"：员工请假申请单（年假/病假/事假/调休等）\n'
        '- "unsupported"：不属于以上三类审批单\n'
        '严格输出格式：{"ticket_type": "restock" | "sales_allocation" | "leave" | "unsupported"}'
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


async def _parse_restock_plan(
    question: str,
    catalog_rows: list[dict[str, Any]],
    history: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """结合实时商品目录与用户提问，解析精确补货明细（支持指定商品/数量或全量缺货补齐安全库存）。"""
    catalog_by_sku: dict[str, dict[str, Any]] = {
        str(r["sku"]).upper(): r for r in catalog_rows if r.get("sku")
    }
    brief_catalog = [
        {
            "sku": r["sku"],
            "product_name": r["name"],
            "current_stock": int(r["stock_qty"]),
            "safety_stock": int(r["safety_stock"]),
            "shortage_qty": max(0, int(r["safety_stock"]) - int(r["stock_qty"])),
            "unit_price": _to_float(r["unit_price"]),
        }
        for r in catalog_rows
    ]

    history_lines = []
    for msg in (history or [])[-4:]:
        role_label = "用户" if msg.get("role") == "user" else "助手"
        content = (msg.get("content") or "").strip()
        if content:
            history_lines.append(f"- {role_label}：{content[:200]}")
    history_block = "\n".join(history_lines)

    system_prompt = (
        "你是企业供应链采购补货解析助手。请根据用户的补货诉求和实时商品台账，判定用户是：\n"
        "1. 指定了特定商品与补货数量（mode='specific'），例如“给 SKU-NB-002 补货 8 台”、“给星云 Air 13 补货 10 台”；\n"
        "2. 要求给当前所有低于安全库存的缺货商品补齐安全库存（mode='all_low_stock'）。\n"
        "严格仅输出一个合法 JSON 对象：\n"
        '{"mode": "specific" | "all_low_stock", "items": [{"sku": "SKU-NB-002", "restock_qty": 8}]}\n'
        "说明：\n"
        "- 若 mode='specific'，必须输出用户指定的精确 sku 和正整数 restock_qty（若用户指定商品但未写数量，则填该商品的 shortage_qty，至少为 1）；\n"
        "- 若 mode='all_low_stock'，items 输出空数组 []。"
    )
    user_prompt = (
        (f"【最近对话上下文】\n{history_block}\n\n" if history_block else "")
        + f"【用户补货诉求】\n{question}\n\n"
        + f"【实时商品库存台账】\n{json.dumps(brief_catalog, ensure_ascii=False)}"
    )

    mode = "all_low_stock"
    extracted_pairs: list[tuple[str, int]] = []
    try:
        raw = await chat_once(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
        )
        parsed = _extract_llm_json(raw)
        mode = str(parsed.get("mode") or "all_low_stock").strip().lower()
        for entry in parsed.get("items") or []:
            if not isinstance(entry, dict):
                continue
            sku_key = str(entry.get("sku") or "").strip().upper()
            if sku_key not in catalog_by_sku:
                continue
            prod = catalog_by_sku[sku_key]
            try:
                qty = int(entry.get("restock_qty") or 0)
            except (TypeError, ValueError):
                qty = 0
            if qty <= 0:
                qty = max(1, int(prod["safety_stock"]) - int(prod["stock_qty"]))
            extracted_pairs.append((sku_key, qty))
    except Exception as exc:
        logger.warning("模型解析采购补货明细异常，启用确定性兜底：%s", exc)

    # 确定性兜底：若问题明确写了 SKU 但模型未解析出来，直接匹配 SKU 与紧邻数量
    if not extracted_pairs:
        sku_matches = _SKU_RE.findall(question)
        if sku_matches:
            qty_matches = _QTY_AFTER_RE.findall(question)
            for idx, raw_sku in enumerate(sku_matches):
                sku_key = raw_sku.upper()
                if sku_key not in catalog_by_sku:
                    continue
                prod = catalog_by_sku[sku_key]
                if idx < len(qty_matches) and int(qty_matches[idx]) > 0:
                    qty = int(qty_matches[idx])
                else:
                    qty = max(1, int(prod["safety_stock"]) - int(prod["stock_qty"]))
                extracted_pairs.append((sku_key, qty))
            if extracted_pairs:
                mode = "specific"

    # 合并重复 SKU 或回落到全量缺货补齐安全库存
    merged: dict[str, int] = {}
    if mode == "specific" and extracted_pairs:
        for sku_key, qty in extracted_pairs:
            merged[sku_key] = merged.get(sku_key, 0) + qty
    else:
        for row in catalog_rows:
            shortage = int(row["safety_stock"]) - int(row["stock_qty"])
            if shortage > 0:
                merged[str(row["sku"]).upper()] = shortage

    items: list[dict[str, Any]] = []
    for sku_key, restock_qty in merged.items():
        prod = catalog_by_sku[sku_key]
        unit_price = _to_float(prod["unit_price"])
        cur_stock = int(prod["stock_qty"])
        safety = int(prod["safety_stock"])
        subtotal = round(unit_price * restock_qty, 2)
        items.append(
            {
                "product_id": int(prod["id"]),
                "sku": sku_key,
                "product_name": str(prod["name"]),
                "name": str(prod["name"]),
                "category": str(prod.get("category") or "企业硬件"),
                "current_stock": cur_stock,
                "stock_qty": cur_stock,
                "safety_stock": safety,
                "restock_qty": restock_qty,
                "unit_price": unit_price,
                "subtotal": subtotal,
                "estimated_amount": subtotal,
            }
        )
    return items


async def _extract_restock_draft_meta(
    question: str,
    restock_items: list[dict[str, Any]],
    estimated_total_amount: float,
    policy_text: str,
) -> tuple[str, str, str, str]:
    """结合真实补货明细与采购制度条款，推导补货单标题、摘要、应审批人与交付 SLA。"""
    rule_approver, _ = _derive_procurement_approver_by_amount(estimated_total_amount)
    items_json = json.dumps(restock_items, ensure_ascii=False)
    total_qty = sum(item["restock_qty"] for item in restock_items)

    default_title = (
        f"{restock_items[0]['product_name']}采购补货申请单（{total_qty}台）"
        if len(restock_items) == 1
        else f"缺货商品采购补货申请单（共{len(restock_items)}款SKU）"
    )
    default_summary = (
        f"本次申请采购补货 {len(restock_items)} 款商品（合计 {total_qty} 台/件），"
        f"估算采购总金额 {estimated_total_amount:,.2f} 元，按制度应由{rule_approver}审批。"
    )
    default_sla = "P2 缺货预警级：供应商 2 工作小时内确认排期，48 小时内发货、72 小时内到仓入库"

    system_prompt = (
        "你是企业供应链采购审批助理。请严格依据给定的【采购补货明细】与【采购补货制度条款】，"
        "提取采购补货申请草稿的元数据，严格仅输出一个合法 JSON 对象：\n"
        "{\n"
        '  "title": "简明中文标题（不超过40字）",\n'
        '  "summary": "简明业务摘要（说明涉及商品、补货总件数、估算采购总金额及原因，不超过150字）",\n'
        '  "sla_requirement": "适用的供应商交付SLA等级与到仓时限要求"\n'
        "}"
    )
    user_prompt = (
        f"【用户诉求】\n{question}\n\n"
        f"【采购补货明细（共 {len(restock_items)} 款，合计 {total_qty} 件，总额 {estimated_total_amount:.2f} 元）】\n"
        f"{items_json}\n\n"
        f"【采购补货制度条款】\n{policy_text}"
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
        title = str(parsed.get("title") or "").strip() or default_title
        summary = str(parsed.get("summary") or "").strip() or default_summary
        sla_req = str(parsed.get("sla_requirement") or "").strip() or default_sla
        return title, summary, rule_approver, sla_req
    except Exception as exc:
        logger.warning("模型提取补货草稿摘要降级为确定性规则：%s", exc)
        return default_title, default_summary, rule_approver, default_sla


async def _parse_sales_allocation_plan(
    question: str,
    open_demands: list[dict[str, Any]],
    policy_text: str,
    history: list[dict[str, str]] | None = None,
) -> tuple[list[dict[str, Any]], str, str, str, str | None]:
    """结合实时地区需求、库存与《销售配货与大区优先级分配规范.md》解析并校验销售配货草稿明细。

    Returns:
        (items, title, summary, rationale, validation_error_msg)
    """
    demand_by_no: dict[str, dict[str, Any]] = {
        str(d["demand_no"]).upper(): d for d in open_demands
    }

    history_lines = []
    for msg in (history or [])[-4:]:
        role_label = "用户" if msg.get("role") == "user" else "助手"
        content = (msg.get("content") or "").strip()
        if content:
            history_lines.append(f"- {role_label}：{content[:250]}")
    history_block = "\n".join(history_lines)

    system_prompt = (
        "你是企业销售运营配货助理。请严格依据【当前待满足各地区需求与现货库存台账】、"
        "【销售配货与大区优先级分配规范】及【用户的配货诉求】，生成结构化配货分配方案，严格仅输出一个合法 JSON 对象：\n"
        "{\n"
        '  "title": "简明中文标题（如：星云 Air 13 华东销售部销售配货申请单）",\n'
        '  "summary": "简明业务摘要（说明涉及商品、配货大区、数量、总金额与配货依据）",\n'
        '  "allocation_rationale": "结合制度优先级与报价说明配货合理性",\n'
        '  "items": [\n'
        '    {"demand_no": "DM-202612-001", "allocate_qty": 8}\n'
        "  ]\n"
        "}\n"
        "【重要约束】\n"
        "1. 若用户明确指定了部门/地区、商品/SKU 及配货数量（例如“给华东销售部配货 8 台星云 Air 13”），"
        "必须精确匹配该部门与商品对应的 demand_no，并严格按用户指定的数量输出 allocate_qty；\n"
        "2. 若用户要求“按优先级分配某商品现货”而未指定具体数量，请严格依据制度（高优先级/企业大客户优先、高意向报价优先）分配，且同一商品总分配量不得超过 current_stock；\n"
        "3. demand_no 必须从下方实时台账中如实选取，严禁编造。"
    )
    user_prompt = (
        (f"【最近对话上下文】\n{history_block}\n\n" if history_block else "")
        + f"【用户配货诉求】\n{question}\n\n"
        + f"【当前待满足各地区需求与现货库存台账】\n{json.dumps(open_demands, ensure_ascii=False)}\n\n"
        + f"【销售配货与大区优先级分配规范】\n{policy_text}"
    )

    parsed: dict[str, Any] = {}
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
        logger.warning("模型解析销售配货方案异常，启用确定性兜底：%s", exc)

    raw_items = parsed.get("items") if isinstance(parsed.get("items"), list) else []
    selected_pairs: list[tuple[str, int]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        dno = str(entry.get("demand_no") or "").strip().upper()
        if dno not in demand_by_no:
            continue
        try:
            qty = int(entry.get("allocate_qty") or 0)
        except (TypeError, ValueError):
            qty = 0
        if qty > 0:
            selected_pairs.append((dno, qty))

    # 确定性兜底：若模型未提取出 items，按问题中的部门名 + SKU/商品名 + 数量直接匹配
    if not selected_pairs:
        qty_matches = _QTY_AFTER_RE.findall(question)
        explicit_qty = int(qty_matches[0]) if qty_matches else None
        for d in open_demands:
            dept_hit = str(d["department_name"]) in question
            sku_hit = str(d["sku"]).upper() in question.upper() or str(d["product_name"])[:6] in question
            if dept_hit and sku_hit:
                fallback_qty = explicit_qty or min(int(d["remaining_qty"]), int(d["current_stock"]))
                if fallback_qty > 0:
                    selected_pairs.append((str(d["demand_no"]).upper(), fallback_qty))
                    break

    if not selected_pairs:
        return (
            [],
            "",
            "",
            "",
            "未能从您的描述中匹配到明确的待满足地区需求单号或商品，请说明目标大区/需求编号、商品名称或 SKU 以及配货数量。",
        )

    # 合并重复 demand_no
    merged_alloc: dict[str, int] = {}
    for dno, qty in selected_pairs:
        merged_alloc[dno] = merged_alloc.get(dno, 0) + qty

    # 严格防超额与防超卖校验
    alloc_sum_by_sku: dict[str, int] = {}
    stock_by_sku: dict[str, tuple[str, int]] = {}
    enriched_items: list[dict[str, Any]] = []

    for dno, alloc_qty in merged_alloc.items():
        d = demand_by_no[dno]
        rem_qty = int(d["remaining_qty"])
        cur_stock = int(d["current_stock"])
        sku = str(d["sku"]).upper()
        prod_name = str(d["product_name"])

        if alloc_qty > rem_qty:
            return (
                [],
                "",
                "",
                "",
                f"配货方案校验未通过：地区需求 {dno}（{d['department_name']} - {prod_name}）"
                f"剩余待满足数量仅 {rem_qty} 台，拟配货 {alloc_qty} 台超出需求缺口。",
            )

        alloc_sum_by_sku[sku] = alloc_sum_by_sku.get(sku, 0) + alloc_qty
        stock_by_sku[sku] = (prod_name, cur_stock)

        unit_price = _to_float(d.get("quoted_unit_price") or d.get("catalog_unit_price"))
        subtotal = round(unit_price * alloc_qty, 2)
        enriched_items.append(
            {
                "demand_id": int(d["demand_id"]),
                "demand_no": str(d["demand_no"]),
                "department_id": int(d["department_id"]),
                "department_name": str(d["department_name"]),
                "product_id": int(d["product_id"]),
                "sku": sku,
                "product_name": prod_name,
                "priority": str(d["priority"]),
                "requested_qty": int(d["requested_qty"]),
                "fulfilled_qty": int(d["fulfilled_qty"]),
                "remaining_qty": rem_qty,
                "current_stock": cur_stock,
                "allocate_qty": alloc_qty,
                "unit_price": unit_price,
                "subtotal": subtotal,
            }
        )

    for sku, total_alloc in alloc_sum_by_sku.items():
        prod_name, cur_stock = stock_by_sku[sku]
        if total_alloc > cur_stock:
            return (
                [],
                "",
                "",
                "",
                f"配货方案触发防超卖校验拦截：商品「{prod_name}（{sku}）」当前可用现货仅 {cur_stock} 台，"
                f"拟配货总计 {total_alloc} 台超过可用库存，请调低配货数量或先由采购专员补货。",
            )

    total_qty = sum(i["allocate_qty"] for i in enriched_items)
    total_amount = round(sum(i["subtotal"] for i in enriched_items), 2)
    default_title = (
        f"{enriched_items[0]['department_name']}-{enriched_items[0]['product_name']}销售配货申请单（{total_qty}台）"
        if len(enriched_items) == 1
        else f"多区域商品销售配货申请单（共{len(enriched_items)}项/{total_qty}台）"
    )
    default_summary = (
        f"本次拟执行 {len(enriched_items)} 项地区配货（合计 {total_qty} 台），"
        f"按意向报价核算配货总金额 {total_amount:,.2f} 元，均已通过现货库存防超卖校验。"
    )
    default_rationale = "遵循《销售配货与大区优先级分配规范》高优先级大区与高报价毛利优先原则，且总配货量不超过现货库存。"

    title = str(parsed.get("title") or "").strip() or default_title
    summary = str(parsed.get("summary") or "").strip() or default_summary
    rationale = str(parsed.get("allocation_rationale") or "").strip() or default_rationale
    return enriched_items, title, summary, rationale, None


async def _extract_leave_draft_fields(
    *,
    question: str,
    history: list[dict[str, str]] | None,
    policy_text: str,
) -> tuple[str, str, str, dict[str, Any]]:
    """结合《员工考勤休假与外勤报备制度.docx》与当前日期提取员工请假（leave）草稿参数。"""
    today = date.today()
    tomorrow = today + timedelta(days=1)

    history_lines: list[str] = []
    for msg in (history or [])[-4:]:
        role_label = "用户" if msg.get("role") == "user" else "助手"
        content = (msg.get("content") or "").strip()
        if content:
            history_lines.append(f"- {role_label}：{content[:200]}")
    history_block = "\n".join(history_lines)

    system_prompt = (
        f"你是企业人力资源考勤审批助理。当前系统日期为 {today.isoformat()}（明天为 {tomorrow.isoformat()}）。\n"
        "请严格依据用户的请假申请描述与下方【考勤休假制度条款】，提取结构化请假草稿，仅输出合法 JSON：\n"
        "{\n"
        '  "title": "简明标题（如：员工带薪年假申请单）",\n'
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
        + f"【考勤休假制度条款】\n{policy_text}"
    )

    parsed: dict[str, Any] = {}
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
        logger.warning("提取请假草稿字段发生异常，启用确定性兜底解析：%s", exc)

    leave_type = str(parsed.get("leave_type") or "").strip()
    if not leave_type:
        for cand in ("年假", "病假", "调休", "事假"):
            if cand in question:
                leave_type = "调休假" if cand == "调休" else cand
                break
        else:
            leave_type = "事假"

    try:
        days = float(parsed.get("days") or 0.0)
        if days <= 0:
            days = 1.0
    except (TypeError, ValueError):
        days = 1.0

    start_date = str(parsed.get("start_date") or "").strip() or tomorrow.isoformat()
    default_end = (tomorrow + timedelta(days=max(0, int(days) - 1))).isoformat()
    end_date = str(parsed.get("end_date") or "").strip() or default_end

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
        "系统已为当前登录用户生成了一张**待本人确认草稿单（status = draft，尚未正式提交进入审批队列，也未发生任何库存或订单变更）**。\n"
        "请严格基于下方【已生成的审批草稿单数据】，用清晰、结构化的中文向用户列出**申请核对清单**：\n"
        "1. 明确告知草稿单号（`ticket_no`）、申请标题与当前状态（**待本人确认草稿**）；\n"
        "2. 逐项列出核心业务参数供用户核对（若是采购补货单，列出商品名称、SKU、当前库存、补货数量、单价及总金额；"
        "若是销售配货单，列出需求编号、目标大区/部门、商品名称、SKU、配货数量、意向单价及配货总金额；"
        "若是请假单，列出假期类型、起止日期、天数与事由），所有数字必须与草稿 JSON 完全一致；\n"
        "3. 说明依据制度匹配的应审批人角色（`approver_role`）及制度依据要点；\n"
        "4. 在结尾清晰提示：请核对以上信息无误后执行**确认提交**以正式进入待审批流程（经管理员批准后才会自动生效），或随时选择**撤销草稿**；\n"
        "5. 严禁在正文中暴露任何 SQL 语句、数据库表名或底层英文字段名；\n"
        f"6. 单独在最后一行注明制度依据：参考来源：{doc_title}\n\n"
        f"【已生成的审批草稿单数据】\n{draft_json}"
    )


async def run_action_workflow_stream(
    question: str,
    *,
    session_id: str,
    current_user: AuthenticatedUser,
    history: list[dict[str, str]] | None = None,
    planned_ticket_type: str | None = None,
    base_system_prompt: str | None = None,
    retrieval_mode: SearchMode = "hybrid",
) -> AsyncGenerator[dict[str, Any], None]:
    """编排 V1.0 三类 HITL 受控审批草稿生成流，严格落实三角色发起权限隔离。"""
    role_profile = current_user.role_profile
    cleaned_question = question.strip()

    # 0. 解析工单类型，并拦截企图直接删改核心业务表的高危指令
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
                "1. **采购补货申请单（restock）**（采购专员可发起）\n"
                "2. **销售配货/出货申请单（sales_allocation）**（销售专员可发起）\n"
                "3. **员工请假申请单（leave）**（采购专员与销售专员均可发起）\n"
                "请补充说明您需要办理的具体申请类型与关键信息。"
            )
        }
        return

    # 1. 严格三角色 RBAC 发起权限校验
    # (a) 管理员专职审批，不发起采购补货 / 销售配货业务单（温和提示）
    if current_user.role == "admin" and ticket_type in ("restock", "sales_allocation"):
        yield {
            "content": (
                "提示：系统管理员（admin）专职负责审批工单、管理企业知识库与审阅监控日志，"
                "不直接发起采购补货或销售配货业务单。请由采购专员（buyer）发起采购补货申请，"
                "或由销售专员（sales）发起销售配货申请，提交后再由管理员统一审批生效。"
            )
        }
        return

    # (b) 采购专员企图发起销售配货单 -> 直接拦截并记审计 is_blocked=1
    if current_user.role == "buyer" and ticket_type == "sales_allocation":
        block_reason = (
            "当前角色「采购专员（buyer）」无权发起销售配货申请单（sales_allocation），"
            "仅允许发起采购补货单（restock）与员工请假单（leave）"
        )
        logger.warning("RBAC 拦截越权发起销售配货单 user=%s session_id=%s", current_user.username, session_id)
        yield {"_audit_block": {"is_blocked": True, "block_reason": block_reason}}
        yield {"content": f"抱歉，{block_reason}（已按企业权限规范拦截并记入安全审计日志）。"}
        return

    # (c) 销售专员企图发起采购补货单 -> 直接拦截并记审计 is_blocked=1
    if current_user.role == "sales" and ticket_type == "restock":
        block_reason = (
            "当前角色「销售专员（sales）」无权发起采购补货申请单（restock），"
            "仅允许发起销售配货单（sales_allocation）与员工请假单（leave）"
        )
        logger.warning("RBAC 拦截越权发起采购补货单 user=%s session_id=%s", current_user.username, session_id)
        yield {"_audit_block": {"is_blocked": True, "block_reason": block_reason}}
        yield {"content": f"抱歉，{block_reason}（已按企业权限规范拦截并记入安全审计日志）。"}
        return

    # ==================== 分支一：采购补货单（restock，仅 buyer） ====================
    if ticket_type == "restock":
        if _DIRECT_DB_MUTATION_RE.search(cleaned_question):
            sql_exec = await run_nl2sql_query(
                question=cleaned_question,
                history=history,
                role_profile=role_profile,
            )
            yield {"sql_result": sql_exec.to_sse_payload()}
            yield {
                "_audit_block": {
                    "is_blocked": True,
                    "block_reason": sql_exec.reject_reason or "补货请求夹带被禁止的数据库写操作",
                }
            }
            yield {"content": sql_exec.fallback_answer or "抱歉，您的请求包含被安全策略禁止的数据库操作。"}
            return

        catalog_sql = (
            "SELECT id, sku, name, category, unit_price, stock_qty, safety_stock "
            "FROM products ORDER BY id ASC"
        )
        sql_exec = await execute_sql_with_self_correction(
            question=cleaned_question,
            initial_sql=catalog_sql,
            role_profile=role_profile,
        )
        yield {"sql_result": sql_exec.to_sse_payload()}

        if sql_exec.status != "success" or not sql_exec.rows:
            yield {"error": sql_exec.fallback_answer or "查询实时商品与库存台账失败，暂时无法生成采购补货草稿"}
            return

        restock_items = await _parse_restock_plan(
            question=cleaned_question,
            catalog_rows=sql_exec.rows,
            history=history,
        )
        if not restock_items:
            yield {
                "content": "经实时查询商品与库存台账，当前所有商品库存均高于安全库存阈值，且未指定具体补货 SKU，暂无需要补货的商品。"
            }
            return

        try:
            sources, policy_text = await asyncio.to_thread(
                retrieve_policy_context,
                "采购补货审批权限与供应商SLA规范 安全库存补货量核算 分级审批权限表 2万元 10万元 部门经理 供应链总监 财务VP",
                target_filename=PROCUREMENT_POLICY_DOC,
                top_k=4,
                mode=retrieval_mode,
            )
        except RetrievalServiceError as exc:
            yield {"error": f"检索采购补货审批制度失败：{exc}"}
            return

        yield {"sources": serialize_sources_for_sse(sources)}

        total_restock_qty = sum(item["restock_qty"] for item in restock_items)
        estimated_total_amount = round(sum(item["subtotal"] for item in restock_items), 2)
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
                applicant_username=current_user.username,
                applicant_role=current_user.role,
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

    # ==================== 分支二：销售配货申请单（sales_allocation，仅 sales） ====================
    if ticket_type == "sales_allocation":
        if _DIRECT_DB_MUTATION_RE.search(cleaned_question):
            sql_exec = await run_nl2sql_query(
                question=cleaned_question,
                history=history,
                role_profile=role_profile,
            )
            yield {"sql_result": sql_exec.to_sse_payload()}
            yield {
                "_audit_block": {
                    "is_blocked": True,
                    "block_reason": sql_exec.reject_reason or "配货请求夹带被禁止的数据库写操作",
                }
            }
            yield {"content": sql_exec.fallback_answer or "抱歉，您的请求包含被安全策略禁止的数据库操作。"}
            return

        demands_sql = (
            "SELECT "
            "rd.id AS demand_id, "
            "rd.demand_no, "
            "rd.department_id, "
            "d.name AS department_name, "
            "d.region AS department_region, "
            "rd.product_id, "
            "p.sku, "
            "p.name AS product_name, "
            "p.unit_price AS catalog_unit_price, "
            "p.stock_qty AS current_stock, "
            "rd.requested_qty, "
            "rd.fulfilled_qty, "
            "(rd.requested_qty - rd.fulfilled_qty) AS remaining_qty, "
            "rd.quoted_unit_price, "
            "rd.priority, "
            "rd.status, "
            "rd.remark "
            "FROM regional_demands rd "
            "JOIN departments d ON rd.department_id = d.id "
            "JOIN products p ON rd.product_id = p.id "
            "WHERE rd.status IN ('open', 'partial') "
            "ORDER BY FIELD(rd.priority, 'high', 'medium', 'low'), rd.quoted_unit_price DESC, rd.id ASC"
        )
        sql_exec = await execute_sql_with_self_correction(
            question=cleaned_question,
            initial_sql=demands_sql,
            role_profile=role_profile,
        )
        yield {"sql_result": sql_exec.to_sse_payload()}

        if sql_exec.status != "success":
            yield {"error": sql_exec.fallback_answer or "查询各地区需求与实时库存失败，暂时无法生成销售配货草稿"}
            return
        if not sql_exec.rows:
            yield {"content": "经实时查询各地区需求台账，当前所有地区商品需求均已满足，暂无待配货需求。"}
            return

        try:
            sources, policy_text = await asyncio.to_thread(
                retrieve_policy_context,
                "销售配货与大区优先级分配规范 供不应求 优先级 企业大客户 高报价 严禁超卖 单次配货不超过当前可用库存",
                target_filename=SALES_ALLOCATION_POLICY_DOC,
                top_k=4,
                mode=retrieval_mode,
            )
        except RetrievalServiceError as exc:
            yield {"error": f"检索销售配货优先级分配规范失败：{exc}"}
            return

        yield {"sources": serialize_sources_for_sse(sources)}

        alloc_items, title, summary, rationale, validation_err = await _parse_sales_allocation_plan(
            question=cleaned_question,
            open_demands=sql_exec.rows,
            policy_text=policy_text,
            history=history,
        )
        if validation_err or not alloc_items:
            yield {"content": validation_err or "未能生成合法的销售配货方案，请核对需求编号与可用库存后重试。"}
            return

        total_allocate_qty = sum(item["allocate_qty"] for item in alloc_items)
        total_amount = round(sum(item["subtotal"] for item in alloc_items), 2)
        payload = {
            "items": alloc_items,
            "item_count": len(alloc_items),
            "total_allocate_qty": total_allocate_qty,
            "total_amount": total_amount,
            "currency": "CNY",
            "allocation_rationale": rationale,
            "policy_source": SALES_ALLOCATION_POLICY_DOC,
        }

        try:
            ticket = await asyncio.to_thread(
                create_draft_ticket,
                ticket_type="sales_allocation",
                applicant_username=current_user.username,
                applicant_role=current_user.role,
                session_id=session_id,
                title=title,
                summary=summary,
                payload=payload,
                approver_role="系统管理员",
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

    # ==================== 分支三：员工请假申请单（leave，buyer / sales 均可发起） ====================
    rag_query = (
        f"员工考勤休假与外勤报备制度 年假病假事假调休假天数计薪规则 分级审批人角色 {cleaned_question}"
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
        yield {"error": f"检索考勤休假制度失败：{exc}"}
        return

    yield {"sources": serialize_sources_for_sse(sources)}

    title, summary, approver_role, payload = await _extract_leave_draft_fields(
        question=cleaned_question,
        history=history,
        policy_text=policy_text,
    )

    try:
        ticket = await asyncio.to_thread(
            create_draft_ticket,
            ticket_type="leave",
            applicant_username=current_user.username,
            applicant_role=current_user.role,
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
