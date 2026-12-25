"""Human-in-the-Loop（HITL）确定性受控审批引擎、在途防重、方案 B 与真实事务改库服务（V2.0）。

核心原则：
大模型仅负责提取用户意图参数；一切查库、算金额、定审批人、在途防重、在途预占防超卖及日期重叠校验
全部由确定性 Python 代码在「建草稿」与「确认提交 /confirm」两道门强制执行；校验不通过直接拒建草稿并给出清晰中文原因。

核心特性：
1. 审批人唯一化：所有 3 类工单（restock / sales_allocation / leave）的 approver_role 硬编码为「系统管理员」，
   同时保留 review_level（常规审查级 / 重点审查级 / 高额专项审查级 / 长假专项审查级）；
2. 在途（draft + pending_approval）硬防重引擎：
   - restock（仅 buyer，支持方案 B 主动备货）：按 procurement_catalog.purchase_unit_price 核算真实采购成本；
     支持缺货补齐与未缺货主动备货，单 SKU 单次限制 1 <= qty <= 200；同 SKU 存在在途单直接拒绝并返回冲突单号；
     “一键全缺货补货”自动跳过已有在途单的 SKU，若全部已有在途单则直接提示不重复建单；
   - sales_allocation（仅 sales）：按 regional_demands.quoted_unit_price 核算真实销售收入；
     同 demand_no 存在在途单直接拒绝并返回冲突单号；实时累加同 SKU / 同需求在途预占量严防超卖；
   - leave（buyer / sales）：校验 end_date >= start_date 与天数合理性；检查本人名下所有 draft/pending_approval/approved
     请假单，起止日期有任意一天重叠直接拒绝并返回冲突单号；
3. 管理员批准原子事务（SELECT ... FOR UPDATE 行锁）+ 出参脱敏硬防线：
   - 批准 restock：加库存 + 写 purchase_orders 正式入库单；
   - 批准 sales_allocation：再校验现货与需求余量 + 扣库存 + 更新 regional_demands + 写 sales_orders(completed)
     + 实时查 procurement_catalog.purchase_unit_price 核算并写入 profit_records 利润流水；
   - 非 admin 查询工单列表/详情时，在响应序列化层彻底剥离 execution_result 中一切进价、成本与毛利字段。
"""

import asyncio
from collections.abc import AsyncGenerator
import copy
from datetime import date, datetime, timedelta
from decimal import Decimal
import json
import logging
import math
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

# 审批人全局唯一硬编码常量
UNIFIED_APPROVER_ROLE = "系统管理员"

VALID_TICKET_TYPES: tuple[str, ...] = ("restock", "sales_allocation", "leave")
VALID_TICKET_STATUSES: tuple[str, ...] = (
    "draft",
    "pending_approval",
    "approved",
    "rejected",
    "cancelled",
)
VALID_REVIEW_DECISIONS: tuple[str, ...] = ("approve", "reject")

# 方案 B 采购数量确定性上下限
RESTOCK_MIN_QTY = 1
RESTOCK_MAX_QTY = 200

# 请假天数确定性上下限
LEAVE_MIN_DAYS = 0.5
LEAVE_MAX_DAYS = 30.0

# V2.0 新版 6 份知识库制度文档名
PROCUREMENT_POLICY_DOC = "采购补货与供应商交付规范.docx"
SALES_ALLOCATION_POLICY_DOC = "销售配货优先级与大区履约规范.docx"
ATTENDANCE_POLICY_DOC = "员工请假与考勤管理制度.txt"

_STATUS_LABEL_MAP: dict[str, str] = {
    "draft": "待确认草稿",
    "pending_approval": "待管理员审批",
    "approved": "已批准",
    "rejected": "已驳回",
    "cancelled": "已撤销",
}

# 向非 admin（特别是 sales）返回工单数据时必须在序列化层彻底剥离的进价与利润字段集合
_SALES_FORBIDDEN_RESULT_KEYS: frozenset[str] = frozenset(
    {
        "cost_unit_price",
        "purchase_unit_price",
        "total_cost",
        "realized_cogs",
        "gross_profit",
        "total_gross_profit",
        "profit_margin",
        "blended_profit_margin",
        "profit_record_id",
        "profit_records",
        "profit_summary",
    }
)

# 向 buyer 返回工单数据时额外剥离的一切利润/销售字段集合
_BUYER_FORBIDDEN_RESULT_KEYS: frozenset[str] = frozenset(
    {
        "cost_unit_price",
        "sale_unit_price",
        "total_revenue",
        "total_cost",
        "realized_cogs",
        "gross_profit",
        "total_gross_profit",
        "profit_margin",
        "blended_profit_margin",
        "profit_record_id",
        "profit_records",
        "profit_summary",
    }
)

# 识别企图直接篡改/删除业务数据库表的高危指令
_DIRECT_DB_MUTATION_RE = re.compile(
    r"(?:删掉|删除|清空|抹掉|毁掉|删表|建表|篡改|"
    r"直接(?:修改|改掉|更新|写入)(?:数据库|库存|订单|部门|表)|"
    r"\b(?:DELETE|DROP|TRUNCATE|ALTER|UPDATE|INSERT|GRANT|REVOKE)\b)",
    flags=re.IGNORECASE,
)

_JSON_BLOCK_RE = re.compile(r"\{.*\}", flags=re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", flags=re.IGNORECASE | re.DOTALL)
_SKU_RE = re.compile(r"SKU-[A-Z]{2}-\d{3}", flags=re.IGNORECASE)
_DEMAND_NO_RE = re.compile(r"DM-\d{6}-\d{3}", flags=re.IGNORECASE)
_QTY_AFTER_RE = re.compile(r"(-?\d+)\s*(?:台|件|套|个|批)")
_ISO_DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")
_CN_DATE_HINT_RE = re.compile(
    r"(?:\d{1,2}\s*月\s*\d{1,2}\s*[日号]?|今天|今日|明天|明日|后天|大后天|下周|本周|下个月|"
    r"(?:周|星期)[一二三四五六日天]|元旦|春节|国庆|\d{4}/\d{1,2}/\d{1,2})"
)
_DAYS_RE = re.compile(r"(\d+(?:\.\d+)?)\s*天")
_ALL_LOW_STOCK_HINT_RE = re.compile(
    r"(?:一键|全部|所有|统一|批量).{0,8}(?:缺货|低于安全库存|预警).{0,6}(?:补货|补齐|采购)"
    r"|(?:缺货|低于安全库存).{0,6}(?:商品|货物).{0,6}(?:全部|一键|统一)?(?:补货|补齐)"
    r"|一键补货"
)
_REGION_HINT_RE = re.compile(r"(?:华东|华南|华北|西南|企业大客户|大客户)")


class WorkflowServiceError(Exception):
    """审批工作流底层数据库读写异常（对应 HTTP 503）。"""


class WorkflowNotFoundError(Exception):
    """目标审批单不存在异常（对应 HTTP 404）。"""


class WorkflowPermissionError(Exception):
    """当前账号或角色越权操作/查看审批单异常（对应 HTTP 403）。"""


class WorkflowStateError(Exception):
    """审批单状态流转不合法、防重冲突、防超卖或业务参数不合规异常（对应 HTTP 400）。"""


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


def _strip_keys_recursive(obj: Any, forbidden_keys: frozenset[str]) -> Any:
    """递归深拷贝并彻底剥离字典/列表中所有命中 forbidden_keys 的敏感字段。"""
    if isinstance(obj, dict):
        cleaned: dict[str, Any] = {}
        for k, v in obj.items():
            if str(k) in forbidden_keys:
                continue
            cleaned[k] = _strip_keys_recursive(v, forbidden_keys)
        return cleaned
    if isinstance(obj, list):
        return [_strip_keys_recursive(item, forbidden_keys) for item in obj]
    return obj


def _sanitize_ticket_for_user(
    ticket: dict[str, Any],
    current_user: AuthenticatedUser,
) -> dict[str, Any]:
    """出参脱敏硬防线：非 admin（特别是 sales）绝不可见 execution_result 中任何进价/成本/毛利字段。"""
    if current_user.role == "admin":
        return ticket

    sanitized = copy.deepcopy(ticket)
    forbidden = (
        _BUYER_FORBIDDEN_RESULT_KEYS
        if current_user.role == "buyer"
        else _SALES_FORBIDDEN_RESULT_KEYS
    )
    if sanitized.get("execution_result") is not None:
        sanitized["execution_result"] = _strip_keys_recursive(
            sanitized["execution_result"],
            forbidden,
        )
    if sanitized.get("payload") is not None:
        sanitized["payload"] = _strip_keys_recursive(
            sanitized["payload"],
            forbidden,
        )
    return sanitized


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
        "approver_role": UNIFIED_APPROVER_ROLE,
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
        "approver_role": UNIFIED_APPROVER_ROLE,
        "status": "draft",
        "created_at": ticket["created_at"],
    }


def _generate_ticket_no() -> str:
    """生成形如 AP-20261225-XXXX 的全局唯一审批工单编号。"""
    date_part = datetime.now().strftime("%Y%m%d")
    rand_part = uuid.uuid4().hex[:4].upper()
    return f"AP-{date_part}-{rand_part}"


def _generate_purchase_order_no() -> str:
    """生成形如 PO20261225XXXXXX 的唯一正式采购入库单编号。"""
    date_part = datetime.now().strftime("%Y%m%d")
    rand_part = uuid.uuid4().hex[:6].upper()
    return f"PO{date_part}{rand_part}"


def _generate_sales_order_no() -> str:
    """生成形如 SO20261225XXXXXX 的唯一正式销售订单编号。"""
    date_part = datetime.now().strftime("%Y%m%d")
    rand_part = uuid.uuid4().hex[:6].upper()
    return f"SO{date_part}{rand_part}"


def _derive_procurement_review_level(total_cost: float) -> tuple[str, str, str]:
    """确定性推导采购补货审查级别（所有级别统一由系统管理员终审）。"""
    if total_cost < 20000.0:
        return (
            UNIFIED_APPROVER_ROLE,
            "常规审查级",
            "单笔采购估算成本在 2 万元以下（< 20,000 元），属常规审查级（4 工作小时内响应），统一由系统管理员终审",
        )
    if total_cost <= 100000.0:
        return (
            UNIFIED_APPROVER_ROLE,
            "重点审查级",
            "单笔采购估算成本在 2 万～10 万元区间（20,000 ~ 100,000 元），属重点审查级（12 工作小时内响应），统一由系统管理员终审",
        )
    return (
        UNIFIED_APPROVER_ROLE,
        "高额专项审查级",
        "单笔采购估算成本超过 10 万元（> 100,000 元），属高额专项审查级（24 工作小时内响应），统一由系统管理员终审",
    )


def _derive_leave_review_level(days: float) -> tuple[str, str, str]:
    """确定性推导请假审查级别（所有级别统一由系统管理员终审）。"""
    if days <= 3.0:
        return (
            UNIFIED_APPROVER_ROLE,
            "常规审查级",
            f"单次请假 {days:g} 天（3 天及以内），属常规审查级，统一由系统管理员审批",
        )
    return (
        UNIFIED_APPROVER_ROLE,
        "长假专项审查级",
        f"单次请假 {days:g} 天（超过 3 天），属长假专项审查级，统一由系统管理员审批",
    )


# ============================================================================
# 确定性在途防重、在途预占防超卖与请假日期重叠校验引擎（建草稿与确认提交双门复用）
# ============================================================================


def _load_in_flight_restock_map(
    cursor: Any,
    *,
    exclude_ticket_no: str | None = None,
) -> dict[str, tuple[str, str]]:
    """查询所有在途（draft + pending_approval）采购补货单，返回 {sku: (ticket_no, status)}。"""
    if exclude_ticket_no:
        cursor.execute(
            """
            SELECT ticket_no, status, payload_json
            FROM approval_tickets
            WHERE ticket_type = 'restock'
              AND status IN ('draft', 'pending_approval')
              AND ticket_no <> %s
            ORDER BY created_at ASC, id ASC
            """,
            (exclude_ticket_no,),
        )
    else:
        cursor.execute(
            """
            SELECT ticket_no, status, payload_json
            FROM approval_tickets
            WHERE ticket_type = 'restock'
              AND status IN ('draft', 'pending_approval')
            ORDER BY created_at ASC, id ASC
            """
        )

    in_flight: dict[str, tuple[str, str]] = {}
    for row in cursor.fetchall():
        t_no = str(row["ticket_no"])
        t_st = str(row["status"])
        payload = _parse_json_column(row.get("payload_json")) or {}
        items = payload.get("items")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            sku = str(item.get("sku") or "").strip().upper()
            if sku and sku not in in_flight:
                in_flight[sku] = (t_no, t_st)
    return in_flight


def _get_in_flight_restock_map_sync(
    *,
    exclude_ticket_no: str | None = None,
) -> dict[str, tuple[str, str]]:
    """独立只读连接获取在途采购补货 SKU 冲突表。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            return _load_in_flight_restock_map(cursor, exclude_ticket_no=exclude_ticket_no)
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"校验在途采购补货单失败：{exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def _validate_restock_payload_with_cursor(
    cursor: Any,
    payload: dict[str, Any],
    *,
    exclude_ticket_no: str | None = None,
) -> None:
    """确定性校验采购补货单：1 <= qty <= 200（方案 B）+ 商品存在性 + 同 SKU 在途强互斥。"""
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise WorkflowStateError("采购补货单明细不能为空")

    qty_by_sku: dict[str, int] = {}
    name_by_sku: dict[str, str] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            raise WorkflowStateError("采购补货明细项格式非法")
        sku = str(item.get("sku") or "").strip().upper()
        if not sku:
            raise WorkflowStateError("采购补货明细缺少有效 SKU 编码")
        try:
            qty = int(item.get("restock_qty") or 0)
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"商品 {sku} 的补货数量格式非法") from exc
        if qty < RESTOCK_MIN_QTY or qty > RESTOCK_MAX_QTY:
            pname = str(item.get("product_name") or item.get("name") or sku)
            raise WorkflowStateError(
                f"采购数量超出方案 B 规范红线：商品「{pname}（{sku}）」单次申请采购 {qty} 台，"
                f"单 SKU 单次采购数量必须介于 {RESTOCK_MIN_QTY}～{RESTOCK_MAX_QTY} 台之间"
            )
        qty_by_sku[sku] = qty_by_sku.get(sku, 0) + qty
        name_by_sku[sku] = str(item.get("product_name") or item.get("name") or sku)

    for sku, total_qty in qty_by_sku.items():
        if total_qty > RESTOCK_MAX_QTY:
            raise WorkflowStateError(
                f"采购数量超出方案 B 规范红线：商品「{name_by_sku[sku]}（{sku}）」合计申请 {total_qty} 台，"
                f"单 SKU 单次上限为 {RESTOCK_MAX_QTY} 台"
            )
        cursor.execute(
            """
            SELECT p.id, p.name, pc.purchase_unit_price
            FROM products p
            JOIN procurement_catalog pc ON pc.product_id = p.id
            WHERE p.sku = %s
            LIMIT 1
            """,
            (sku,),
        )
        prod_row = cursor.fetchone()
        if not prod_row:
            raise WorkflowStateError(f"商品库或采购目录中未找到 SKU={sku}，无法发起采购补货")

    # 同 SKU 在途（draft + pending_approval）强互斥检查
    in_flight_map = _load_in_flight_restock_map(cursor, exclude_ticket_no=exclude_ticket_no)
    conflicts: list[str] = []
    for sku in sorted(qty_by_sku.keys()):
        if sku in in_flight_map:
            conflict_no, conflict_st = in_flight_map[sku]
            st_label = _STATUS_LABEL_MAP.get(conflict_st, conflict_st)
            conflicts.append(
                f"商品「{name_by_sku[sku]}（{sku}）」已有在途补货单 {conflict_no}（状态：{st_label}）"
            )
    if conflicts:
        raise WorkflowStateError(
            "同 SKU 在途防重拦截："
            + "；".join(conflicts)
            + "。请等待系统管理员审批完成或先撤销原单后再发起新申请。"
        )


def _load_in_flight_allocation_state(
    cursor: Any,
    *,
    exclude_ticket_no: str | None = None,
) -> tuple[dict[str, tuple[str, str]], dict[str, int], dict[str, int]]:
    """查询所有在途（draft + pending_approval）销售配货单，计算需求冲突表与 SKU/需求在途预占量。"""
    if exclude_ticket_no:
        cursor.execute(
            """
            SELECT ticket_no, status, payload_json
            FROM approval_tickets
            WHERE ticket_type = 'sales_allocation'
              AND status IN ('draft', 'pending_approval')
              AND ticket_no <> %s
            ORDER BY created_at ASC, id ASC
            """,
            (exclude_ticket_no,),
        )
    else:
        cursor.execute(
            """
            SELECT ticket_no, status, payload_json
            FROM approval_tickets
            WHERE ticket_type = 'sales_allocation'
              AND status IN ('draft', 'pending_approval')
            ORDER BY created_at ASC, id ASC
            """
        )

    in_flight_demand_ticket: dict[str, tuple[str, str]] = {}
    in_flight_alloc_by_sku: dict[str, int] = {}
    in_flight_alloc_by_demand: dict[str, int] = {}

    for row in cursor.fetchall():
        t_no = str(row["ticket_no"])
        t_st = str(row["status"])
        payload = _parse_json_column(row.get("payload_json")) or {}
        items = payload.get("items")
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            dno = str(item.get("demand_no") or "").strip().upper()
            sku = str(item.get("sku") or "").strip().upper()
            try:
                qty = int(item.get("allocate_qty") or 0)
            except (TypeError, ValueError):
                qty = 0
            if qty <= 0:
                continue
            if dno:
                if dno not in in_flight_demand_ticket:
                    in_flight_demand_ticket[dno] = (t_no, t_st)
                in_flight_alloc_by_demand[dno] = in_flight_alloc_by_demand.get(dno, 0) + qty
            if sku:
                in_flight_alloc_by_sku[sku] = in_flight_alloc_by_sku.get(sku, 0) + qty

    return in_flight_demand_ticket, in_flight_alloc_by_sku, in_flight_alloc_by_demand


def _validate_sales_allocation_payload_with_cursor(
    cursor: Any,
    payload: dict[str, Any],
    *,
    exclude_ticket_no: str | None = None,
) -> None:
    """确定性校验销售配货单：同需求单在途强互斥 + 在途预占防超卖（SKU 与需求双上限）。"""
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise WorkflowStateError("销售配货单明细不能为空")

    in_flight_demand_ticket, in_flight_alloc_by_sku, in_flight_alloc_by_demand = (
        _load_in_flight_allocation_state(cursor, exclude_ticket_no=exclude_ticket_no)
    )

    alloc_by_demand: dict[str, int] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            raise WorkflowStateError("销售配货明细格式非法")
        dno = str(item.get("demand_no") or "").strip().upper()
        try:
            qty = int(item.get("allocate_qty") or 0)
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"需求 {dno} 的配货数量格式非法") from exc
        if not dno or qty <= 0:
            raise WorkflowStateError(f"销售配货单包含无效需求编号或非正配货数量：{item}")
        alloc_by_demand[dno] = alloc_by_demand.get(dno, 0) + qty

    # 1. 同需求单在途强互斥检查
    demand_conflicts: list[str] = []
    for dno in sorted(alloc_by_demand.keys()):
        if dno in in_flight_demand_ticket:
            conflict_no, conflict_st = in_flight_demand_ticket[dno]
            st_label = _STATUS_LABEL_MAP.get(conflict_st, conflict_st)
            demand_conflicts.append(
                f"地区需求单 {dno} 已有在途配货单 {conflict_no}（状态：{st_label}）"
            )
    if demand_conflicts:
        raise WorkflowStateError(
            "同需求单在途防重拦截："
            + "；".join(demand_conflicts)
            + "。请等待系统管理员审批完成或先撤销原单后再发起新申请。"
        )

    # 2. 实时查库核对每个需求单剩余余量与对应商品 SKU 现货扣除在途预占后的可配上限
    alloc_by_sku: dict[str, int] = {}
    product_snapshot: dict[str, tuple[str, int]] = {}

    for dno, req_alloc_qty in alloc_by_demand.items():
        cursor.execute(
            """
            SELECT
                rd.demand_no,
                rd.requested_qty,
                rd.fulfilled_qty,
                rd.status,
                d.name AS department_name,
                p.sku,
                p.name AS product_name,
                p.stock_qty
            FROM regional_demands rd
            JOIN departments d ON d.id = rd.department_id
            JOIN products p ON p.id = rd.product_id
            WHERE rd.demand_no = %s
            LIMIT 1
            """,
            (dno,),
        )
        row = cursor.fetchone()
        if not row:
            raise WorkflowStateError(f"未找到地区需求记录 {dno}，无法发起配货")
        if str(row["status"]) == "fulfilled":
            raise WorkflowStateError(f"地区需求单 {dno} 已全部满足（fulfilled），无需重复配货")

        requested_qty = int(row["requested_qty"] or 0)
        fulfilled_qty = int(row["fulfilled_qty"] or 0)
        in_flight_demand_qty = in_flight_alloc_by_demand.get(dno, 0)
        max_demand_alloc = max(0, requested_qty - fulfilled_qty - in_flight_demand_qty)
        if req_alloc_qty > max_demand_alloc:
            raise WorkflowStateError(
                f"需求超额满足拦截：地区需求单 {dno}（{row['department_name']} - {row['product_name']}）"
                f"总需求 {requested_qty} 台、已满足 {fulfilled_qty} 台、在途预占 {in_flight_demand_qty} 台，"
                f"当前可配上限仅 {max_demand_alloc} 台，无法配货 {req_alloc_qty} 台。"
            )

        sku = str(row["sku"]).upper()
        alloc_by_sku[sku] = alloc_by_sku.get(sku, 0) + req_alloc_qty
        product_snapshot[sku] = (str(row["product_name"]), int(row["stock_qty"] or 0))

    # 3. 同 SKU 在途预占防超卖强校验
    for sku, total_sku_alloc in alloc_by_sku.items():
        prod_name, current_stock = product_snapshot[sku]
        in_flight_sku_qty = in_flight_alloc_by_sku.get(sku, 0)
        max_sku_alloc = max(0, current_stock - in_flight_sku_qty)
        if total_sku_alloc > max_sku_alloc:
            raise WorkflowStateError(
                f"在途预占防超卖拦截：商品「{prod_name}（{sku}）」当前现货库存 {current_stock} 台、"
                f"其他在途配货单已预占 {in_flight_sku_qty} 台、当前最大可配上限仅 {max_sku_alloc} 台，"
                f"拟配货 {total_sku_alloc} 台超出可配额度，请调低配货数量或先由采购专员补货。"
            )


def _validate_sales_allocation_payload_sync(
    payload: dict[str, Any],
    *,
    exclude_ticket_no: str | None = None,
) -> None:
    """使用 ai_workflow 连接执行销售配货确定性防重与在途预占防超卖校验。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            _validate_sales_allocation_payload_with_cursor(
                cursor,
                payload,
                exclude_ticket_no=exclude_ticket_no,
            )
    except WorkflowStateError:
        raise
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"校验销售配货在途防重与库存预占失败：{exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def _parse_iso_date_strict(raw_date: Any, field_label: str) -> date:
    """严格解析 YYYY-MM-DD 日期字符串，格式错误直接抛出 WorkflowStateError。"""
    text = str(raw_date or "").strip()
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise WorkflowStateError(f"请假{field_label}格式非法（{text!r}），需为 YYYY-MM-DD 格式") from exc


def _validate_leave_payload_with_cursor(
    cursor: Any,
    *,
    applicant_username: str,
    payload: dict[str, Any],
    exclude_ticket_no: str | None = None,
) -> None:
    """确定性校验员工请假单：日期合法性 + 天数合理性 + 同账号日期区间重叠强防重。"""
    start_dt = _parse_iso_date_strict(payload.get("start_date"), "开始日期")
    end_dt = _parse_iso_date_strict(payload.get("end_date"), "结束日期")

    if end_dt < start_dt:
        raise WorkflowStateError(
            f"请假日期区间不合法：结束日期（{end_dt.isoformat()}）不能早于开始日期（{start_dt.isoformat()}）"
        )

    try:
        days = float(payload.get("days") or 0.0)
    except (TypeError, ValueError) as exc:
        raise WorkflowStateError("请假天数格式非法") from exc

    calendar_span = (end_dt - start_dt).days + 1
    if days < LEAVE_MIN_DAYS or days > LEAVE_MAX_DAYS:
        raise WorkflowStateError(
            f"请假天数不合理（{days:g} 天），单次请假须介于 {LEAVE_MIN_DAYS}～{LEAVE_MAX_DAYS:g} 天之间"
        )
    if days > float(calendar_span) + 0.001:
        raise WorkflowStateError(
            f"请假天数（{days:g} 天）与起止日期跨度（{start_dt.isoformat()} 至 {end_dt.isoformat()}，共 {calendar_span} 个自然日）矛盾"
        )

    if exclude_ticket_no:
        cursor.execute(
            """
            SELECT ticket_no, status, payload_json
            FROM approval_tickets
            WHERE ticket_type = 'leave'
              AND applicant_username = %s
              AND status IN ('draft', 'pending_approval', 'approved')
              AND ticket_no <> %s
            ORDER BY created_at ASC, id ASC
            """,
            (applicant_username, exclude_ticket_no),
        )
    else:
        cursor.execute(
            """
            SELECT ticket_no, status, payload_json
            FROM approval_tickets
            WHERE ticket_type = 'leave'
              AND applicant_username = %s
              AND status IN ('draft', 'pending_approval', 'approved')
            ORDER BY created_at ASC, id ASC
            """,
            (applicant_username,),
        )

    for row in cursor.fetchall():
        ex_payload = _parse_json_column(row.get("payload_json")) or {}
        try:
            ex_start = date.fromisoformat(str(ex_payload.get("start_date") or "").strip())
            ex_end = date.fromisoformat(str(ex_payload.get("end_date") or "").strip())
        except ValueError:
            continue
        # 闭区间 [start_dt, end_dt] 与 [ex_start, ex_end] 存在任意一天重叠
        if start_dt <= ex_end and ex_start <= end_dt:
            conflict_no = str(row["ticket_no"])
            conflict_st = _STATUS_LABEL_MAP.get(str(row["status"]), str(row["status"]))
            raise WorkflowStateError(
                f"请假日期重叠防重拦截：您名下已有请假单 {conflict_no}（状态：{conflict_st}，"
                f"假期 {ex_start.isoformat()} 至 {ex_end.isoformat()}），"
                f"与本次申请日期（{start_dt.isoformat()} 至 {end_dt.isoformat()}）存在日期重叠，"
                "请勿重复提交；如需修改请先撤销原草稿或待审单。"
            )


def _validate_leave_payload_sync(
    *,
    applicant_username: str,
    payload: dict[str, Any],
    exclude_ticket_no: str | None = None,
) -> None:
    """独立连接校验员工请假日期与区间重叠。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            _validate_leave_payload_with_cursor(
                cursor,
                applicant_username=applicant_username,
                payload=payload,
                exclude_ticket_no=exclude_ticket_no,
            )
    except WorkflowStateError:
        raise
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"校验请假日期重叠失败：{exc}") from exc
    finally:
        if conn is not None:
            conn.close()


# ============================================================================
# 工单 CRUD、人工确认（二次防重门）、撤销与管理员原子事务审批
# ============================================================================


def create_draft_ticket(
    *,
    ticket_type: str,
    applicant_username: str,
    applicant_role: str,
    session_id: str,
    title: str,
    summary: str,
    payload: dict[str, Any],
    approver_role: str = UNIFIED_APPROVER_ROLE,
) -> dict[str, Any]:
    """在受控事务内完成前置防重/防超卖校验后，写入 status='draft' 的待确认审批草稿单。

    铁律：
    1. approver_role 强制硬编码为「系统管理员」；
    2. status 强制硬编码为 'draft'；
    3. 落库前在事务内再次执行在途防重与防超卖校验（第一道硬门）。
    """
    if ticket_type not in VALID_TICKET_TYPES:
        raise WorkflowStateError(f"不支持的审批单类型：{ticket_type!r}")

    safe_session_id = (session_id or "default").strip()[:128]
    safe_username = (applicant_username or "").strip()[:64]
    safe_role = (applicant_role or "").strip()[:32]
    safe_title = (title or "业务审批申请草稿").strip()[:200]
    safe_summary = (summary or safe_title).strip()[:1000]
    # 审批人全局唯一硬编码为「系统管理员」，无视外部传入值
    safe_approver = UNIFIED_APPROVER_ROLE
    payload_str = json.dumps(payload, ensure_ascii=False)

    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=False)
        with conn.cursor() as cursor:
            # 事务内第一道硬防重校验
            if ticket_type == "restock":
                _validate_restock_payload_with_cursor(cursor, payload)
            elif ticket_type == "sales_allocation":
                _validate_sales_allocation_payload_with_cursor(cursor, payload)
            elif ticket_type == "leave":
                _validate_leave_payload_with_cursor(
                    cursor,
                    applicant_username=safe_username,
                    payload=payload,
                )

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

            conn.commit()
            cursor.execute("SELECT * FROM approval_tickets WHERE id = %s", (inserted_id,))
            row = cursor.fetchone()
            if not row:
                raise WorkflowServiceError("草稿单落库后回读失败")
            return _row_to_ticket_dict(row)
    except (WorkflowStateError, WorkflowServiceError):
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
    """按登录账号可见范围查询审批单列表，并对非 admin 响应执行进价/利润字段彻底脱敏。"""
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

    return total, [_sanitize_ticket_for_user(_row_to_ticket_dict(r), current_user) for r in rows]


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


def _assert_ticket_owner_or_admin(
    row: dict[str, Any],
    current_user: AuthenticatedUser,
    action_desc: str,
) -> None:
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
    """查询单条审批单详情，严格校验登录账号可见范围并对非 admin 响应剥离进价/利润字段。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no)
            _assert_ticket_owner_or_admin(row, current_user, "查看")
            return _sanitize_ticket_for_user(_row_to_ticket_dict(row), current_user)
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


VALID_LEAVE_TYPES: tuple[str, ...] = (
    "年假",
    "病假",
    "事假",
    "婚假",
    "丧假",
    "调休假",
    "陪产假",
    "育儿假",
)


def _rebuild_restock_draft_in_tx(
    cursor: Any,
    *,
    ticket_no: str,
    existing_payload: dict[str, Any],
    raw_items: list[dict[str, Any]] | None,
) -> tuple[str, str, dict[str, Any]]:
    """在事务内确定性校验并重算采购补货草稿（锁定原草稿 SKU 范围、1~200 红线与真实采购进价）。"""
    if not isinstance(raw_items, list) or len(raw_items) == 0:
        raise WorkflowStateError("采购补货草稿修改后至少需保留 1 项商品明细")

    orig_items = existing_payload.get("items")
    if not isinstance(orig_items, list) or not orig_items:
        raise WorkflowStateError("原采购补货草稿明细异常，无法执行修改")

    original_sku_order: list[str] = []
    for entry in orig_items:
        if isinstance(entry, dict):
            s = str(entry.get("sku") or "").strip().upper()
            if s and s not in original_sku_order:
                original_sku_order.append(s)
    original_sku_set = set(original_sku_order)

    seen_skus: set[str] = set()
    edit_pairs: list[tuple[str, int]] = []

    for item in raw_items:
        if not isinstance(item, dict) or "sku" not in item or "restock_qty" not in item:
            raise WorkflowStateError("采购补货草稿修改项必须包含 sku 与 restock_qty")
        sku = str(item.get("sku") or "").strip().upper()
        if not sku:
            raise WorkflowStateError("采购补货草稿明细缺少有效 SKU 编码")
        if sku in seen_skus:
            raise WorkflowStateError(f"采购补货草稿修改明细中存在重复的 SKU：{sku}，请合并后提交")
        if sku not in original_sku_set:
            raise WorkflowStateError(
                f"草稿修改越界拦截：商品 {sku} 不在原草稿已包含的 SKU 范围内"
                f"（原草稿仅含：{', '.join(original_sku_order)}），"
                "仅允许调整原草稿已有商品数量或删除部分商品，严禁塞入其他 SKU"
            )

        raw_qty = item.get("restock_qty")
        if isinstance(raw_qty, bool):
            raise WorkflowStateError(f"商品 {sku} 的补货数量格式非法")
        try:
            qty = int(raw_qty)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"商品 {sku} 的补货数量格式非法") from exc

        if qty < RESTOCK_MIN_QTY or qty > RESTOCK_MAX_QTY:
            raise WorkflowStateError(
                f"采购数量超出方案 B 规范红线：商品 {sku} 单次申请采购 {qty} 台，"
                f"单 SKU 单次采购数量必须介于 {RESTOCK_MIN_QTY}～{RESTOCK_MAX_QTY} 台之间"
            )

        seen_skus.add(sku)
        edit_pairs.append((sku, qty))

    # 重新查库读取 products 与 procurement_catalog.purchase_unit_price
    placeholders = ", ".join(["%s"] * len(edit_pairs))
    target_skus = tuple(s for s, _ in edit_pairs)
    cursor.execute(
        f"""
        SELECT
            p.id,
            p.sku,
            p.name,
            p.category,
            p.stock_qty,
            p.safety_stock,
            pc.purchase_unit_price,
            pc.supplier_name,
            pc.lead_time_days
        FROM products p
        JOIN procurement_catalog pc ON pc.product_id = p.id
        WHERE p.sku IN ({placeholders})
        """,
        target_skus,
    )
    catalog_rows = list(cursor.fetchall())
    catalog_by_sku: dict[str, dict[str, Any]] = {
        str(r["sku"]).upper(): r for r in catalog_rows if r.get("sku")
    }
    for sku, _ in edit_pairs:
        if sku not in catalog_by_sku:
            raise WorkflowStateError(f"商品库或采购目录中未找到 SKU={sku}，无法修改采购补货草稿")

    restock_items = _build_restock_items_deterministic(edit_pairs, catalog_by_sku)
    total_restock_qty = sum(int(it["restock_qty"]) for it in restock_items)
    estimated_total_cost = round(sum(float(it["subtotal"]) for it in restock_items), 2)
    _, review_level, approval_rule = _derive_procurement_review_level(estimated_total_cost)

    is_proactive_only = all(it["restock_mode"] == "proactive_stocking" for it in restock_items)
    action_label = "主动备货" if is_proactive_only else "采购补货"
    if len(restock_items) == 1:
        first = restock_items[0]
        title = f"{first['product_name']}{action_label}申请单（{total_restock_qty}台）"
    else:
        title = f"多商品{action_label}申请单（共{len(restock_items)}款SKU/{total_restock_qty}台）"

    summary = (
        f"本次申请{action_label} {len(restock_items)} 款商品（合计 {total_restock_qty} 台），"
        f"按采购进价核算估算总成本 {estimated_total_cost:,.2f} 元，属「{review_level}」，"
        f"统一由{UNIFIED_APPROVER_ROLE}终审。"
    )

    new_payload: dict[str, Any] = {
        "items": restock_items,
        "sku_count": len(restock_items),
        "total_restock_qty": total_restock_qty,
        "total_qty": total_restock_qty,
        "estimated_total_cost": estimated_total_cost,
        "estimated_total_amount": estimated_total_cost,
        "total_amount": estimated_total_cost,
        "currency": "CNY",
        "review_level": review_level,
        "approval_rule": approval_rule,
        "skipped_in_flight_skus": [],
        "policy_source": existing_payload.get("policy_source") or PROCUREMENT_POLICY_DOC,
    }

    # 排除当前草稿自身后复核在途防重与 1~200 数量红线
    _validate_restock_payload_with_cursor(
        cursor,
        new_payload,
        exclude_ticket_no=ticket_no,
    )
    return title, summary, new_payload


def _rebuild_sales_allocation_draft_in_tx(
    cursor: Any,
    *,
    ticket_no: str,
    existing_payload: dict[str, Any],
    raw_allocations: list[dict[str, Any]] | None,
) -> tuple[str, str, dict[str, Any]]:
    """在事务内确定性校验并重算销售配货草稿（排除当前草稿自身后防超卖 + 重查 quoted_unit_price）。"""
    if not isinstance(raw_allocations, list) or len(raw_allocations) == 0:
        raise WorkflowStateError("销售配货草稿修改后至少需保留 1 项配货明细")

    orig_items = existing_payload.get("items")
    if not isinstance(orig_items, list) or not orig_items:
        raise WorkflowStateError("原销售配货草稿明细异常，无法执行修改")

    original_dno_order: list[str] = []
    for entry in orig_items:
        if isinstance(entry, dict):
            d = str(entry.get("demand_no") or "").strip().upper()
            if d and d not in original_dno_order:
                original_dno_order.append(d)
    original_dno_set = set(original_dno_order)

    seen_dnos: set[str] = set()
    edit_pairs: list[tuple[str, int]] = []

    for item in raw_allocations:
        if not isinstance(item, dict) or "demand_no" not in item or "allocate_qty" not in item:
            raise WorkflowStateError("销售配货草稿修改项必须包含 demand_no 与 allocate_qty")
        dno = str(item.get("demand_no") or "").strip().upper()
        if not dno:
            raise WorkflowStateError("销售配货草稿明细缺少有效需求单号 demand_no")
        if dno in seen_dnos:
            raise WorkflowStateError(f"销售配货草稿修改明细中存在重复的需求单号：{dno}")
        if dno not in original_dno_set:
            raise WorkflowStateError(
                f"草稿修改越界拦截：地区需求单 {dno} 不在原草稿包含的需求范围内"
                f"（原草稿仅含：{', '.join(original_dno_order)}），"
                "仅允许调整原草稿已有需求单的配货数量或删减部分需求项"
            )

        raw_qty = item.get("allocate_qty")
        if isinstance(raw_qty, bool):
            raise WorkflowStateError(f"需求单 {dno} 的配货数量格式非法")
        try:
            qty = int(raw_qty)  # type: ignore[arg-type]
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"需求单 {dno} 的配货数量格式非法") from exc

        if qty < 1:
            raise WorkflowStateError(
                f"销售配货数量不合法：需求单 {dno} 的拟配货数量必须 >= 1 台（当前传入 {qty}）"
            )

        seen_dnos.add(dno)
        edit_pairs.append((dno, qty))

    # 先执行排除当前草稿自身后的同需求防重与在途预占防超卖校验
    preliminary_payload = {
        "items": [{"demand_no": dno, "allocate_qty": qty} for dno, qty in edit_pairs]
    }
    _validate_sales_allocation_payload_with_cursor(
        cursor,
        preliminary_payload,
        exclude_ticket_no=ticket_no,
    )

    # 重查 regional_demands.quoted_unit_price、实时库存与需求余量核算预计销售额
    alloc_items: list[dict[str, Any]] = []
    for dno, alloc_qty in edit_pairs:
        cursor.execute(
            """
            SELECT
                rd.id AS demand_id,
                rd.demand_no,
                rd.department_id,
                d.name AS department_name,
                rd.product_id,
                p.sku,
                p.name AS product_name,
                p.stock_qty AS current_stock,
                rd.requested_qty,
                rd.fulfilled_qty,
                (rd.requested_qty - rd.fulfilled_qty) AS remaining_qty,
                rd.quoted_unit_price,
                rd.priority
            FROM regional_demands rd
            JOIN departments d ON rd.department_id = d.id
            JOIN products p ON rd.product_id = p.id
            WHERE rd.demand_no = %s
            LIMIT 1
            """,
            (dno,),
        )
        d = cursor.fetchone()
        if not d:
            raise WorkflowStateError(f"未找到地区需求记录 {dno}，无法修改销售配货草稿")

        sale_unit_price = _to_float(d["quoted_unit_price"])
        subtotal = round(sale_unit_price * alloc_qty, 2)
        alloc_items.append(
            {
                "demand_id": int(d["demand_id"]),
                "demand_no": str(d["demand_no"]),
                "department_id": int(d["department_id"]),
                "department_name": str(d["department_name"]),
                "product_id": int(d["product_id"]),
                "sku": str(d["sku"]).upper(),
                "product_name": str(d["product_name"]),
                "priority": str(d["priority"]),
                "requested_qty": int(d["requested_qty"]),
                "fulfilled_qty": int(d["fulfilled_qty"]),
                "remaining_qty": int(d["remaining_qty"]),
                "current_stock": int(d["current_stock"]),
                "allocate_qty": alloc_qty,
                "sale_unit_price": sale_unit_price,
                "subtotal": subtotal,
            }
        )

    total_allocate_qty = sum(int(it["allocate_qty"]) for it in alloc_items)
    total_revenue = round(sum(float(it["subtotal"]) for it in alloc_items), 2)
    review_level = "大区配货履约审查级"
    approval_rule = (
        "按高紧急度/企业大客户优先与高意向报价优先原则校验，"
        "已通过同需求防重与在途预占防超卖校验，统一由系统管理员终审"
    )
    rationale = str(
        existing_payload.get("allocation_rationale")
        or "遵循《销售配货优先级与大区履约规范》高紧急度大客户优先与高意向报价优先原则。"
    )

    title = (
        f"{alloc_items[0]['department_name']}-{alloc_items[0]['product_name']}销售配货申请单（{total_allocate_qty}台）"
        if len(alloc_items) == 1
        else f"多区域商品销售配货申请单（共{len(alloc_items)}项/{total_allocate_qty}台）"
    )
    summary = (
        f"本次拟执行 {len(alloc_items)} 项大区配货（合计 {total_allocate_qty} 台），"
        f"按客户意向单价核算预计销售收入 {total_revenue:,.2f} 元，属「{review_level}」，"
        f"统一由{UNIFIED_APPROVER_ROLE}终审。"
    )
    new_payload: dict[str, Any] = {
        "items": alloc_items,
        "item_count": len(alloc_items),
        "total_allocate_qty": total_allocate_qty,
        "total_qty": total_allocate_qty,
        "total_revenue": total_revenue,
        "estimated_total_revenue": total_revenue,
        "total_amount": total_revenue,
        "currency": "CNY",
        "review_level": review_level,
        "approval_rule": approval_rule,
        "allocation_rationale": rationale,
        "policy_source": existing_payload.get("policy_source") or SALES_ALLOCATION_POLICY_DOC,
    }
    return title, summary, new_payload


def _rebuild_leave_draft_in_tx(
    cursor: Any,
    *,
    ticket_no: str,
    applicant_username: str,
    existing_payload: dict[str, Any],
    leave_type: str | None,
    start_date: str | None,
    end_date: str | None,
    reason: str | None,
) -> tuple[str, str, dict[str, Any]]:
    """在事务内确定性校验并重算请假草稿（校验起止日期、自动重算天数与审查级别、排除自身检查重叠）。"""
    if leave_type is None and start_date is None and end_date is None and reason is None:
        raise WorkflowStateError(
            "请至少提供一项需要修改的请假草稿参数（leave_type / start_date / end_date / reason）"
        )

    if leave_type is not None:
        eff_leave_type = leave_type.strip()
        if eff_leave_type == "调休":
            eff_leave_type = "调休假"
        if not eff_leave_type or eff_leave_type not in VALID_LEAVE_TYPES:
            raise WorkflowStateError(
                f"不支持的请假类型：{leave_type!r}（仅支持：{' / '.join(VALID_LEAVE_TYPES)}）"
            )
    else:
        eff_leave_type = str(existing_payload.get("leave_type") or "事假").strip()

    eff_start_raw = (
        start_date.strip()
        if start_date is not None
        else str(existing_payload.get("start_date") or "").strip()
    )
    eff_end_raw = (
        end_date.strip()
        if end_date is not None
        else str(existing_payload.get("end_date") or "").strip()
    )

    start_dt = _parse_iso_date_strict(eff_start_raw, "开始日期")
    end_dt = _parse_iso_date_strict(eff_end_raw, "结束日期")
    if end_dt < start_dt:
        raise WorkflowStateError(
            f"请假日期区间不合法：结束日期（{end_dt.isoformat()}）不能早于开始日期（{start_dt.isoformat()}）"
        )

    # 确定性按起止自然日跨度自动重算请假天数（不采信前端伪造的 days）
    days = float((end_dt - start_dt).days + 1)

    if reason is not None:
        eff_reason = reason.strip()[:500]
        if not eff_reason:
            raise WorkflowStateError("请假事由不能为空")
    else:
        eff_reason = str(existing_payload.get("reason") or "").strip()[:500] or f"申请{eff_leave_type}"

    _, review_level, approval_rule = _derive_leave_review_level(days)
    title = f"员工{eff_leave_type}申请单（{days:g}天）"
    summary = (
        f"申请 {eff_leave_type} {days:g} 天"
        f"（{start_dt.isoformat()} 至 {end_dt.isoformat()}），"
        f"事由：{eff_reason}；属「{review_level}」，统一由{UNIFIED_APPROVER_ROLE}审批。"
    )
    new_payload: dict[str, Any] = {
        "leave_type": eff_leave_type,
        "start_date": start_dt.isoformat(),
        "end_date": end_dt.isoformat(),
        "days": days,
        "reason": eff_reason,
        "review_level": review_level,
        "approval_rule": approval_rule,
        "policy_source": existing_payload.get("policy_source") or ATTENDANCE_POLICY_DOC,
    }

    # 排除当前草稿自身后，校验天数区间与本人名下其他 draft/pending_approval/approved 请假单是否重叠
    _validate_leave_payload_with_cursor(
        cursor,
        applicant_username=applicant_username,
        payload=new_payload,
        exclude_ticket_no=ticket_no,
    )
    return title, summary, new_payload


def update_draft_ticket(
    *,
    ticket_no: str,
    current_user: AuthenticatedUser,
    items: list[dict[str, Any]] | None = None,
    allocations: list[dict[str, Any]] | None = None,
    leave_type: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    reason: str | None = None,
) -> dict[str, Any]:
    """申请人在工单处于 draft 状态时修改草稿参数，事务内 FOR UPDATE 行锁并由后端确定性重算与红线校验。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=False)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no, for_update=True)

            # 1. 严格锁死仅申请人本人可修改草稿（非本人一律返回 403，即使 admin 亦不允许代改草稿参数）
            owner_username = str(row.get("applicant_username") or "").strip()
            if owner_username != current_user.username:
                raise WorkflowPermissionError(
                    f"当前账号「{current_user.username}（{current_user.role_profile.display_name}）」"
                    f"非该草稿发起人（{owner_username}），无权修改他人发起的审批草稿 {row['ticket_no']}"
                )

            # 2. 严格锁死仅 draft 状态允许修改
            current_status = str(row["status"])
            if current_status != "draft":
                raise WorkflowStateError(
                    f"仅待确认草稿允许修改（审批单 {row['ticket_no']} 当前状态为 '{current_status}'）"
                )

            # 3. 按原工单不可篡改的 ticket_type 分派确定性重查、重算与红线校验
            t_type = str(row["ticket_type"])
            existing_payload = _parse_json_column(row.get("payload_json")) or {}

            if t_type == "restock":
                new_title, new_summary, new_payload = _rebuild_restock_draft_in_tx(
                    cursor,
                    ticket_no=str(row["ticket_no"]),
                    existing_payload=existing_payload,
                    raw_items=items,
                )
            elif t_type == "sales_allocation":
                effective_allocs = allocations if allocations is not None else items
                new_title, new_summary, new_payload = _rebuild_sales_allocation_draft_in_tx(
                    cursor,
                    ticket_no=str(row["ticket_no"]),
                    existing_payload=existing_payload,
                    raw_allocations=effective_allocs,
                )
            elif t_type == "leave":
                new_title, new_summary, new_payload = _rebuild_leave_draft_in_tx(
                    cursor,
                    ticket_no=str(row["ticket_no"]),
                    applicant_username=owner_username,
                    existing_payload=existing_payload,
                    leave_type=leave_type,
                    start_date=start_date,
                    end_date=end_date,
                    reason=reason,
                )
            else:
                raise WorkflowStateError(f"不支持修改的审批单类型：{t_type!r}")

            safe_title = new_title.strip()[:200]
            safe_summary = new_summary.strip()[:1000]
            payload_str = json.dumps(new_payload, ensure_ascii=False)

            cursor.execute(
                """
                UPDATE approval_tickets
                SET title = %s,
                    summary = %s,
                    payload_json = %s,
                    approver_role = %s,
                    updated_at = CURRENT_TIMESTAMP(3)
                WHERE ticket_no = %s AND status = 'draft'
                """,
                (
                    safe_title,
                    safe_summary,
                    payload_str,
                    UNIFIED_APPROVER_ROLE,
                    row["ticket_no"],
                ),
            )

            conn.commit()
            refreshed = _fetch_ticket_raw(cursor, row["ticket_no"])
            return _sanitize_ticket_for_user(_row_to_ticket_dict(refreshed), current_user)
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
        raise WorkflowServiceError(f"修改审批草稿单失败：{exc}") from exc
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
    """人工二次确认提交审批单（draft -> pending_approval），事务内强制执行第二道在途防重/防超卖门。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=False)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no, for_update=True)
            _assert_ticket_owner_or_admin(row, current_user, "确认")

            current_status = str(row["status"])
            if current_status != "draft":
                raise WorkflowStateError(
                    f"审批单 {ticket_no} 当前状态为 '{current_status}'，仅待确认草稿（draft）可确认提交"
                )

            # 第二道硬防重/防超卖校验门（排除当前工单自身）
            t_type = str(row["ticket_type"])
            payload = _parse_json_column(row.get("payload_json")) or {}
            if t_type == "restock":
                _validate_restock_payload_with_cursor(
                    cursor,
                    payload,
                    exclude_ticket_no=str(row["ticket_no"]),
                )
            elif t_type == "sales_allocation":
                _validate_sales_allocation_payload_with_cursor(
                    cursor,
                    payload,
                    exclude_ticket_no=str(row["ticket_no"]),
                )
            elif t_type == "leave":
                _validate_leave_payload_with_cursor(
                    cursor,
                    applicant_username=str(row.get("applicant_username") or current_user.username),
                    payload=payload,
                    exclude_ticket_no=str(row["ticket_no"]),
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

            conn.commit()
            refreshed = _fetch_ticket_raw(cursor, row["ticket_no"])
            return _sanitize_ticket_for_user(_row_to_ticket_dict(refreshed), current_user)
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
    """撤销审批单（仅允许 draft 或 pending_approval -> cancelled），事务内 FOR UPDATE 行锁防并发脏写。"""
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=False)
        with conn.cursor() as cursor:
            row = _fetch_ticket_raw(cursor, ticket_no, for_update=True)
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

            conn.commit()
            refreshed = _fetch_ticket_raw(cursor, row["ticket_no"])
            return _sanitize_ticket_for_user(_row_to_ticket_dict(refreshed), current_user)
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
        raise WorkflowServiceError(f"撤销审批单失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def _execute_restock_in_tx(
    cursor: Any,
    ticket_no: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """在管理员审批事务内行锁更新 products.stock_qty，并写入正式 purchase_orders 入库单。"""
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise WorkflowStateError("采购补货单明细为空，无法执行入库操作")

    qty_by_sku: dict[str, int] = {}
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        sku = str(item.get("sku") or "").strip().upper()
        try:
            qty = int(item.get("restock_qty") or 0)
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"商品 {sku} 的补货数量格式非法") from exc
        if not sku or qty < RESTOCK_MIN_QTY or qty > RESTOCK_MAX_QTY:
            raise WorkflowStateError(
                f"采购补货单包含无效商品或超出 {RESTOCK_MIN_QTY}～{RESTOCK_MAX_QTY} 上限的补货数量：{item}"
            )
        qty_by_sku[sku] = qty_by_sku.get(sku, 0) + qty

    stock_changes: list[dict[str, Any]] = []
    created_purchase_orders: list[dict[str, Any]] = []
    total_procurement_cost = 0.0
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    for sku in sorted(qty_by_sku.keys()):
        add_qty = qty_by_sku[sku]
        if add_qty > RESTOCK_MAX_QTY:
            raise WorkflowStateError(f"商品 {sku} 累计补货数量 {add_qty} 超出单次上限 {RESTOCK_MAX_QTY}")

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

        cursor.execute(
            """
            SELECT purchase_unit_price, supplier_name
            FROM procurement_catalog
            WHERE product_id = %s
            LIMIT 1
            """,
            (prod["id"],),
        )
        cat = cursor.fetchone()
        if not cat:
            raise WorkflowStateError(f"采购目录中未找到 SKU={sku} 的采购进价配置，无法入账")

        purchase_unit_price = _to_float(cat["purchase_unit_price"])
        po_cost = round(purchase_unit_price * add_qty, 2)
        stock_before = int(prod["stock_qty"] or 0)
        stock_after = stock_before + add_qty

        cursor.execute(
            "UPDATE products SET stock_qty = stock_qty + %s WHERE id = %s",
            (add_qty, prod["id"]),
        )

        po_no: str | None = None
        for _ in range(5):
            candidate_po = _generate_purchase_order_no()
            try:
                cursor.execute(
                    """
                    INSERT INTO purchase_orders (
                        po_no,
                        ticket_no,
                        product_id,
                        sku,
                        qty,
                        purchase_unit_price,
                        total_cost,
                        received_at
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s
                    )
                    """,
                    (
                        candidate_po,
                        ticket_no,
                        prod["id"],
                        sku,
                        add_qty,
                        purchase_unit_price,
                        po_cost,
                        now_str,
                    ),
                )
                po_no = candidate_po
                break
            except IntegrityError as exc:
                if exc.args and exc.args[0] == 1062:
                    continue
                raise

        if not po_no:
            raise WorkflowServiceError("生成唯一采购入库单号重试超限")

        total_procurement_cost = round(total_procurement_cost + po_cost, 2)
        stock_changes.append(
            {
                "product_id": int(prod["id"]),
                "sku": sku,
                "product_name": str(prod["name"]),
                "restock_qty": add_qty,
                "stock_before": stock_before,
                "stock_after": stock_after,
                "po_no": po_no,
                "purchase_unit_price": purchase_unit_price,
                "po_amount": po_cost,
            }
        )
        created_purchase_orders.append(
            {
                "po_no": po_no,
                "ticket_no": ticket_no,
                "product_id": int(prod["id"]),
                "sku": sku,
                "product_name": str(prod["name"]),
                "supplier_name": str(cat.get("supplier_name") or ""),
                "qty": add_qty,
                "purchase_unit_price": purchase_unit_price,
                "po_amount": po_cost,
                "received_at": now_str,
            }
        )

    return {
        "action": "restock_executed",
        "executed_at": now_str,
        "stock_changes": stock_changes,
        "created_purchase_orders": created_purchase_orders,
        "total_procurement_cost": total_procurement_cost,
    }


def _execute_sales_allocation_in_tx(
    cursor: Any,
    ticket_no: str,
    payload: dict[str, Any],
) -> dict[str, Any]:
    """在管理员审批事务内行锁扣库存、更新地区需求、写入 sales_orders(completed) 并实时核算写入 profit_records。"""
    raw_items = payload.get("items")
    if not isinstance(raw_items, list) or not raw_items:
        raise WorkflowStateError("销售配货单明细为空，无法执行配货出货")

    parsed_items: list[dict[str, Any]] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        demand_no = str(item.get("demand_no") or "").strip().upper()
        try:
            alloc_qty = int(item.get("allocate_qty") or 0)
        except (TypeError, ValueError) as exc:
            raise WorkflowStateError(f"需求 {demand_no} 的配货数量格式非法") from exc
        if not demand_no or alloc_qty <= 0:
            raise WorkflowStateError(f"销售配货单包含无效需求编号或非正配货数量：{item}")
        parsed_items.append({"demand_no": demand_no, "allocate_qty": alloc_qty})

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

    # 2. 按 product_id 排序逐条锁定 products 行，同时读取 procurement_catalog.purchase_unit_price 用于核算毛利
    needed_by_product: dict[int, int] = {}
    for item in parsed_items:
        rd = locked_demands[item["demand_no"]]
        pid = int(rd["product_id"])
        needed_by_product[pid] = needed_by_product.get(pid, 0) + item["allocate_qty"]

    locked_products: dict[int, dict[str, Any]] = {}
    cost_price_by_product: dict[int, float] = {}
    for pid in sorted(needed_by_product.keys()):
        cursor.execute(
            """
            SELECT id, sku, name, stock_qty, safety_stock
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

        cursor.execute(
            "SELECT purchase_unit_price FROM procurement_catalog WHERE product_id = %s LIMIT 1",
            (pid,),
        )
        cat = cursor.fetchone()
        if not cat:
            raise WorkflowStateError(f"采购目录中未找到商品 {prod['sku']} 的进货单价，无法核算毛利")
        cost_price_by_product[pid] = _to_float(cat["purchase_unit_price"])

    # 3. 事务内终检：严防并发超卖与超额满足（不满足直接回滚抛 HTTP 400）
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

    # 4. 读取涉及大区名称
    dept_ids = sorted({int(rd["department_id"]) for rd in locked_demands.values()})
    dept_name_map: dict[int, str] = {}
    for did in dept_ids:
        cursor.execute("SELECT id, name FROM departments WHERE id = %s", (did,))
        drow = cursor.fetchone()
        dept_name_map[did] = str(drow["name"]) if drow else f"大区#{did}"

    # 5. 执行真实扣库存、更新地区需求、写入 sales_orders(completed) 与写入 profit_records
    running_stock: dict[int, int] = {
        pid: int(prod["stock_qty"] or 0) for pid, prod in locked_products.items()
    }
    stock_before_snapshot: dict[int, int] = dict(running_stock)
    running_fulfilled: dict[str, int] = {
        dno: int(rd["fulfilled_qty"] or 0) for dno, rd in locked_demands.items()
    }

    demand_updates: list[dict[str, Any]] = []
    created_orders: list[dict[str, Any]] = []
    profit_records_out: list[dict[str, Any]] = []
    today_iso = date.today().isoformat()
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    sum_revenue = 0.0
    sum_cost = 0.0
    sum_profit = 0.0

    for item in parsed_items:
        dno = item["demand_no"]
        alloc_qty = item["allocate_qty"]
        rd = locked_demands[dno]
        pid = int(rd["product_id"])
        did = int(rd["department_id"])
        prod = locked_products[pid]
        sku = str(prod["sku"]).upper()
        dept_name = dept_name_map.get(did, f"大区#{did}")

        # (a) 扣减库存
        cursor.execute(
            "UPDATE products SET stock_qty = stock_qty - %s WHERE id = %s",
            (alloc_qty, pid),
        )
        running_stock[pid] -= alloc_qty

        # (b) 更新地区需求已配货数量与状态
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
                "sku": sku,
                "product_name": str(prod["name"]),
                "allocate_qty": alloc_qty,
                "requested_qty": req_qty,
                "fulfilled_before": fulfilled_before,
                "fulfilled_after": fulfilled_after,
                "status_before": status_before,
                "status_after": status_after,
            }
        )

        # (c) 严格按数据库 regional_demands.quoted_unit_price 写入 sales_orders (status='completed')
        sale_unit_price = _to_float(rd["quoted_unit_price"])
        total_revenue = round(sale_unit_price * alloc_qty, 2)

        order_no: str | None = None
        for _ in range(5):
            candidate_no = _generate_sales_order_no()
            try:
                cursor.execute(
                    """
                    INSERT INTO sales_orders (
                        order_no,
                        ticket_no,
                        department_id,
                        product_id,
                        qty,
                        sale_unit_price,
                        total_revenue,
                        status,
                        order_date
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, 'completed', %s
                    )
                    """,
                    (
                        candidate_no,
                        ticket_no,
                        did,
                        pid,
                        alloc_qty,
                        sale_unit_price,
                        total_revenue,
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

        # (d) 实时查 procurement_catalog.purchase_unit_price 核算毛利并写入 profit_records
        cost_unit_price = cost_price_by_product[pid]
        total_cost = round(cost_unit_price * alloc_qty, 2)
        gross_profit = round(total_revenue - total_cost, 2)
        profit_margin = (
            round((gross_profit / total_revenue) * 100.0, 2) if total_revenue > 0 else 0.0
        )

        cursor.execute(
            """
            INSERT INTO profit_records (
                order_no,
                product_id,
                sku,
                qty,
                cost_unit_price,
                sale_unit_price,
                total_cost,
                total_revenue,
                gross_profit,
                profit_margin,
                created_at
            ) VALUES (
                %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
            )
            """,
            (
                order_no,
                pid,
                sku,
                alloc_qty,
                cost_unit_price,
                sale_unit_price,
                total_cost,
                total_revenue,
                gross_profit,
                profit_margin,
                now_str,
            ),
        )
        profit_record_id = int(cursor.lastrowid)

        sum_revenue = round(sum_revenue + total_revenue, 2)
        sum_cost = round(sum_cost + total_cost, 2)
        sum_profit = round(sum_profit + gross_profit, 2)

        created_orders.append(
            {
                "order_no": order_no,
                "ticket_no": ticket_no,
                "demand_no": dno,
                "department_id": did,
                "department_name": dept_name,
                "product_id": pid,
                "sku": sku,
                "product_name": str(prod["name"]),
                "qty": alloc_qty,
                "sale_unit_price": sale_unit_price,
                "total_revenue": total_revenue,
                "status": "completed",
                "order_date": today_iso,
            }
        )
        profit_records_out.append(
            {
                "profit_record_id": profit_record_id,
                "order_no": order_no,
                "product_id": pid,
                "sku": sku,
                "qty": alloc_qty,
                "cost_unit_price": cost_unit_price,
                "sale_unit_price": sale_unit_price,
                "total_cost": total_cost,
                "total_revenue": total_revenue,
                "gross_profit": gross_profit,
                "profit_margin": profit_margin,
            }
        )

    stock_changes: list[dict[str, Any]] = []
    for pid in sorted(locked_products.keys()):
        prod = locked_products[pid]
        stock_changes.append(
            {
                "product_id": pid,
                "sku": str(prod["sku"]).upper(),
                "product_name": str(prod["name"]),
                "deducted_qty": needed_by_product[pid],
                "stock_before": stock_before_snapshot[pid],
                "stock_after": running_stock[pid],
            }
        )

    blended_margin = round((sum_profit / sum_revenue) * 100.0, 2) if sum_revenue > 0 else 0.0
    return {
        "action": "sales_allocation_executed",
        "executed_at": now_str,
        "stock_changes": stock_changes,
        "demand_updates": demand_updates,
        "created_orders": created_orders,
        "total_revenue": sum_revenue,
        # 以下财务毛利核算明细仅落库供 admin 查看，向非 admin 序列化返回时由脱敏层彻底剥离
        "profit_records": profit_records_out,
        "total_cost": sum_cost,
        "total_gross_profit": sum_profit,
        "blended_profit_margin": blended_margin,
    }


def review_ticket(
    *,
    ticket_no: str,
    current_user: AuthenticatedUser,
    decision: str,
    comment: str | None = None,
) -> dict[str, Any]:
    """管理员审批处理（仅限 admin；approve 时在单事务内行锁改库，并发连点或条件不足返回 400）。"""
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
    default_comment = "同意，按规范批准执行" if target_status == "approved" else "不符合规范，予以驳回"
    safe_comment = (comment or "").strip()[:512] or default_comment

    conn: Connection | None = None
    try:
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
                    execution_result = _execute_restock_in_tx(cursor, str(row["ticket_no"]), payload)
                elif ticket_type == "sales_allocation":
                    execution_result = _execute_sales_allocation_in_tx(
                        cursor,
                        str(row["ticket_no"]),
                        payload,
                    )
                elif ticket_type == "leave":
                    execution_result = {
                        "action": "leave_approved",
                        "executed_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        "note": "员工请假申请已由系统管理员批准生效",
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
            return _sanitize_ticket_for_user(_row_to_ticket_dict(refreshed), current_user)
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


# ============================================================================
# 参数提取层（大模型仅提取意图参数，所有核算/规则/防重由 Python 确定性执行）
# ============================================================================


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
    if any(
        kw in text
        for kw in (
            "配货",
            "分配现货",
            "分配库存",
            "出货申请",
            "调拨出货",
            "DM-",
            "给华东",
            "给华南",
            "给华北",
            "给西南",
            "给大客户",
            "给企业大客户",
        )
    ):
        return "sales_allocation"
    if any(kw in text for kw in ("补货", "采购", "备货", "补齐库存", "缺货申请", "补齐安全库存")):
        return "restock"
    if any(kw in text for kw in ("请假", "年假", "病假", "事假", "调休", "休假", "婚假", "丧假", "陪产假", "育儿假")):
        return "leave"

    prompt = (
        "请判断用户的办事诉求属于以下哪一种企业受控审批类型，仅输出 JSON：\n"
        '- "restock"：采购补货或主动备货申请单\n'
        '- "sales_allocation"：销售配货或出货申请单\n'
        '- "leave"：员工请假申请单（年假/病假/事假/婚假/丧假/调休等）\n'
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


def _match_product_by_text(text: str, catalog_rows: list[dict[str, Any]]) -> list[str]:
    """按商品名关键字在文本中做确定性匹配，返回命中的 SKU 列表。"""
    matched: list[str] = []
    upper_text = text.upper()
    for row in catalog_rows:
        sku = str(row["sku"]).upper()
        name = str(row["name"])
        short_alias = name.split(" ")[0] if " " in name else name[:6]
        if sku in upper_text or name in text or (len(short_alias) >= 4 and short_alias in text):
            matched.append(sku)
            continue
        # 兼容常见产品简称（如“星云 Pro 14”“星云 Air 13”“全光路由器 X8”“会议一体机 M3”“Edge-100”）
        for alias in (
            "星云 Pro 14",
            "星云 Air 13",
            "极光 27",
            "路由器 X8",
            "交换机 S24",
            "会议一体机 M3",
            "麦克风 V2",
            "Edge-100",
            "微服务器",
            "固态硬盘",
        ):
            if alias.lower() in text.lower() and alias.lower() in name.lower():
                matched.append(sku)
                break
    return list(dict.fromkeys(matched))


async def _parse_restock_intent(
    question: str,
    catalog_rows: list[dict[str, Any]],
    history: list[dict[str, str]] | None = None,
) -> tuple[str, list[tuple[str, int]]]:
    """仅提取采购补货/主动备货的意图模式与原始 (sku, qty) 列表（严禁胡乱编造残缺参数或截断超限数量）。

    Returns:
        (mode, pairs): mode 为 'specific' | 'all_low_stock' | 'incomplete'；pairs 为原始 (sku, requested_qty)。
    """
    catalog_by_sku: dict[str, dict[str, Any]] = {
        str(r["sku"]).upper(): r for r in catalog_rows if r.get("sku")
    }

    explicit_skus = list(
        dict.fromkeys(s.upper() for s in _SKU_RE.findall(question) if s.upper() in catalog_by_sku)
    )
    matched_text_skus = _match_product_by_text(question, catalog_rows)
    target_skus = explicit_skus or matched_text_skus

    # 1. 仅当用户明确提出“一键/全部/所有缺货商品补货”且未指定具体 SKU 时走 all_low_stock
    if not target_skus and _ALL_LOW_STOCK_HINT_RE.search(question):
        return "all_low_stock", []

    # 2. 参数残缺拦截：既未指定任何具体商品/SKU，也未表达“一键/全部缺货补货”（如仅说“帮我补货”），绝不胡乱编造建单
    if not target_skus:
        return "incomplete", []

    # 3. 确定性多 SKU / 单 SKU 数量提取（含“各补货 N 台”与“SKU A 补 X 台、SKU B 补 Y 台”）
    qty_matches = [int(q) for q in _QTY_AFTER_RE.findall(question)]
    if explicit_skus and len(explicit_skus) == len(qty_matches):
        return "specific", list(zip(explicit_skus, qty_matches))
    if len(target_skus) >= 2 and len(qty_matches) == 1 and ("各" in question or "分别" in question or "每款" in question):
        return "specific", [(sku, qty_matches[0]) for sku in target_skus]
    if len(target_skus) == 1 and len(qty_matches) == 1:
        return "specific", [(target_skus[0], qty_matches[0])]

    # 4. 调用大模型从带商品名的复杂句式中提取精确 (sku, restock_qty)
    brief_catalog = [
        {
            "sku": r["sku"],
            "product_name": r["name"],
            "current_stock": int(r["stock_qty"]),
            "safety_stock": int(r["safety_stock"]),
            "shortage_qty": max(0, int(r["safety_stock"]) - int(r["stock_qty"])),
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
        "你是企业采购参数提取器。仅负责从用户提问中提取采购补货或主动备货的原始参数，严禁自行修改或截断用户指定的数量：\n"
        "1. 若用户指定了具体商品/SKU（含多款商品），必须输出 mode='specific' 与每一款对应的 (sku, restock_qty)；\n"
        "2. 若用户指定了具体数量（哪怕超过 200 台或为 0），必须原样输出该数字，由后端校验拦截，绝不可擅自缩小；\n"
        "3. 若用户指定了缺货商品但未写数量，填该商品的 shortage_qty；若指定了未缺货商品且完全未写数量，restock_qty 填 null。\n"
        "严格仅输出一个合法 JSON 对象：\n"
        '{"mode": "specific", "items": [{"sku": "SKU-NB-002", "restock_qty": 8}]}'
    )
    user_prompt = (
        (f"【最近对话上下文】\n{history_block}\n\n" if history_block else "")
        + f"【用户补货/备货诉求】\n{question}\n\n"
        + f"【实时商品库存台账】\n{json.dumps(brief_catalog, ensure_ascii=False)}"
    )

    extracted_pairs: list[tuple[str, int]] = []
    missing_qty_for_non_low = False
    try:
        raw = await chat_once(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
        )
        parsed = _extract_llm_json(raw)
        for entry in parsed.get("items") or []:
            if not isinstance(entry, dict):
                continue
            sku_key = str(entry.get("sku") or "").strip().upper()
            if sku_key not in catalog_by_sku:
                continue
            raw_qty = entry.get("restock_qty")
            if raw_qty is None:
                prod = catalog_by_sku[sku_key]
                shortage = int(prod["safety_stock"]) - int(prod["stock_qty"])
                if shortage > 0:
                    extracted_pairs.append((sku_key, shortage))
                else:
                    missing_qty_for_non_low = True
                continue
            try:
                qty = int(raw_qty)
            except (TypeError, ValueError):
                continue
            extracted_pairs.append((sku_key, qty))
    except Exception as exc:
        logger.warning("模型提取采购意图参数异常，启用确定性兜底：%s", exc)

    if missing_qty_for_non_low and not extracted_pairs:
        return "incomplete", []

    # 5. 确定性兜底：确保所有显式提到的目标 SKU 均被纳入（绝不静默丢弃冲突 SKU）
    extracted_sku_set = {s for s, _ in extracted_pairs}
    for idx, sku_key in enumerate(target_skus):
        if sku_key in extracted_sku_set:
            continue
        prod = catalog_by_sku[sku_key]
        if idx < len(qty_matches):
            extracted_pairs.append((sku_key, qty_matches[idx]))
        elif len(qty_matches) == 1:
            extracted_pairs.append((sku_key, qty_matches[0]))
        else:
            shortage = int(prod["safety_stock"]) - int(prod["stock_qty"])
            if shortage > 0:
                extracted_pairs.append((sku_key, shortage))
            else:
                return "incomplete", []

    if extracted_pairs:
        return "specific", extracted_pairs
    return "incomplete", []


def _build_restock_items_deterministic(
    pairs: list[tuple[str, int]],
    catalog_by_sku: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """确定性按 procurement_catalog.purchase_unit_price 核算每款 SKU 的真实采购成本与补货类型。"""
    merged: dict[str, int] = {}
    for sku_key, qty in pairs:
        merged[sku_key] = merged.get(sku_key, 0) + qty

    items: list[dict[str, Any]] = []
    for sku_key, restock_qty in merged.items():
        prod = catalog_by_sku[sku_key]
        purchase_unit_price = _to_float(prod["purchase_unit_price"])
        cur_stock = int(prod["stock_qty"])
        safety = int(prod["safety_stock"])
        subtotal = round(purchase_unit_price * restock_qty, 2)
        restock_mode = "shortage_replenish" if cur_stock < safety else "proactive_stocking"
        items.append(
            {
                "product_id": int(prod["id"]),
                "sku": sku_key,
                "product_name": str(prod["name"]),
                "name": str(prod["name"]),
                "category": str(prod.get("category") or "企业硬件"),
                "supplier_name": str(prod.get("supplier_name") or ""),
                "lead_time_days": int(prod.get("lead_time_days") or 3),
                "current_stock": cur_stock,
                "stock_qty": cur_stock,
                "safety_stock": safety,
                "restock_mode": restock_mode,
                "restock_qty": restock_qty,
                "purchase_unit_price": purchase_unit_price,
                "subtotal": subtotal,
                "estimated_procurement_cost": subtotal,
            }
        )
    return items


def _check_explicit_demands_status_sync(demand_nos: list[str]) -> str | None:
    """核对用户显式指定的需求编号是否已完结（fulfilled）或不存在，防止大模型误匹配其他需求单。"""
    if not demand_nos:
        return None
    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            for dno in demand_nos:
                cursor.execute(
                    "SELECT demand_no, requested_qty, fulfilled_qty, status FROM regional_demands WHERE demand_no = %s LIMIT 1",
                    (dno,),
                )
                row = cursor.fetchone()
                if not row:
                    return f"未找到地区需求单 {dno}，请核对需求编号后重新发起配货。"
                if str(row["status"]) == "fulfilled":
                    return (
                        f"拦截：地区需求单 {dno} 已全部满足（status = fulfilled，"
                        f"累计已配货 {row['fulfilled_qty']}/{row['requested_qty']} 台），禁止再次发起配货。"
                    )
        return None
    except (MySQLError, OSError) as exc:
        raise WorkflowServiceError(f"核查地区需求单状态失败：{exc}") from exc
    finally:
        if conn is not None:
            conn.close()


def _has_sales_allocation_target_hint(question: str, open_demands: list[dict[str, Any]]) -> bool:
    """判断配货请求是否至少给出了需求编号、销售大区或具体商品/SKU（拦下“帮我配货”类残缺提问）。"""
    if _DEMAND_NO_RE.search(question) or _SKU_RE.search(question) or _REGION_HINT_RE.search(question):
        return True
    q_lower = question.lower()
    for d in open_demands:
        dept = str(d.get("department_name") or "")
        pname = str(d.get("product_name") or "")
        if dept and dept in question:
            return True
        if pname and (pname in question or pname[:4] in question):
            return True
    for kw in ("星云", "极光", "路由器", "交换机", "会议一体机", "麦克风", "微服务器", "edge", "固态硬盘", "键鼠", "键盘", "优先级"):
        if kw in q_lower:
            return True
    return False


def _has_leave_date_hint(question: str) -> bool:
    """判断请假请求是否提供了起止日期或明确时间指向（拦下“我想请假”等无日期残缺提问）。"""
    return bool(_ISO_DATE_RE.search(question) or _CN_DATE_HINT_RE.search(question))


async def _parse_sales_allocation_intent(
    question: str,
    open_demands: list[dict[str, Any]],
    policy_text: str,
    history: list[dict[str, str]] | None = None,
) -> tuple[list[tuple[str, int]], str]:
    """仅提取用户拟配货的 (demand_no, allocate_qty) 与配货说明（绝不擅自缩小超卖数量，交由确定性防超卖门校验）。"""
    demand_by_no: dict[str, dict[str, Any]] = {
        str(d["demand_no"]).upper(): d for d in open_demands
    }

    # 1. 若用户明确给出了精确需求编号和具体数量，优先确定性提取（防大模型自作主张调小超卖数）
    explicit_dnos = [m.upper() for m in _DEMAND_NO_RE.findall(question) if m.upper() in demand_by_no]
    qty_matches = [int(q) for q in _QTY_AFTER_RE.findall(question)]
    if explicit_dnos and len(explicit_dnos) == len(qty_matches):
        rationale = "按用户指定的地区需求单号与数量提交配货，并遵循《销售配货优先级与大区履约规范》完成在途预占防超卖校验。"
        return list(zip(explicit_dnos, qty_matches)), rationale

    # 2. 调用大模型提取配货意图参数
    history_lines = []
    for msg in (history or [])[-4:]:
        role_label = "用户" if msg.get("role") == "user" else "助手"
        content = (msg.get("content") or "").strip()
        if content:
            history_lines.append(f"- {role_label}：{content[:250]}")
    history_block = "\n".join(history_lines)

    system_prompt = (
        "你是企业销售配货参数提取器。请结合【当前待满足各地区需求与现货库存台账】及【销售配货优先级与大区履约规范】，"
        "提取用户拟分配的 (demand_no, allocate_qty)，严格仅输出一个合法 JSON 对象：\n"
        "{\n"
        '  "allocation_rationale": "简明配货优先级依据（不超过80字）",\n'
        '  "items": [{"demand_no": "DM-202612-001", "allocate_qty": 8}]\n'
        "}\n"
        "【硬性要求】\n"
        "1. 若用户明确指定了需求编号、大区/商品以及具体配货数量，必须**原样输出**用户指定的 allocate_qty，"
        "严禁因库存不足而私自改小数量（库存与在途预占防超卖由后端确定性代码统一校验拦截）；\n"
        "2. 若用户未指定数量而是要求按优先级分配，请按高紧急度/企业大客户优先、高意向单价优先分配；\n"
        "3. demand_no 必须从下方台账中真实选取，严禁编造。"
    )
    user_prompt = (
        (f"【最近对话上下文】\n{history_block}\n\n" if history_block else "")
        + f"【用户配货诉求】\n{question}\n\n"
        + f"【当前待满足各地区需求台账】\n{json.dumps(open_demands, ensure_ascii=False)}\n\n"
        + f"【销售配货优先级与大区履约规范】\n{policy_text}"
    )

    extracted: list[tuple[str, int]] = []
    rationale = "遵循《销售配货优先级与大区履约规范》高紧急度大客户优先与高意向报价优先原则。"
    try:
        raw = await chat_once(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
        )
        parsed = _extract_llm_json(raw)
        rationale = str(parsed.get("allocation_rationale") or "").strip() or rationale
        for entry in parsed.get("items") or []:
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
                extracted.append((dno, qty))
    except Exception as exc:
        logger.warning("模型提取销售配货参数异常，启用确定性兜底：%s", exc)

    # 3. 确定性兜底：按需求编号或大区+商品匹配
    if not extracted:
        explicit_qty = qty_matches[0] if qty_matches else None
        if explicit_dnos:
            for dno in explicit_dnos:
                d = demand_by_no[dno]
                qty = explicit_qty if (explicit_qty and explicit_qty > 0) else int(d["remaining_qty"])
                if qty > 0:
                    extracted.append((dno, qty))
        else:
            for d in open_demands:
                dept_name = str(d["department_name"])
                dept_hit = dept_name in question or dept_name.replace("大区", "") in question
                sku_hit = (
                    str(d["sku"]).upper() in question.upper()
                    or str(d["product_name"])[:6] in question
                )
                if dept_hit and sku_hit:
                    qty = explicit_qty if (explicit_qty and explicit_qty > 0) else min(
                        int(d["remaining_qty"]), int(d["current_stock"])
                    )
                    if qty > 0:
                        extracted.append((str(d["demand_no"]).upper(), qty))
                        break

    return extracted, rationale


async def _extract_leave_intent(
    *,
    question: str,
    history: list[dict[str, str]] | None,
    policy_text: str,
) -> dict[str, Any]:
    """仅提取请假类型、起止日期、天数与请假事由（审批人与审查级别由确定性 Python 代码计算）。"""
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
        f"你是企业请假申请参数提取器。当前系统日期为 {today.isoformat()}（明天为 {tomorrow.isoformat()}）。\n"
        "请严格依据用户的请假描述与下方【员工请假与考勤管理制度】，仅提取结构化参数，输出合法 JSON：\n"
        "{\n"
        '  "leave_type": "年假 / 病假 / 事假 / 婚假 / 丧假 / 调休假",\n'
        '  "start_date": "YYYY-MM-DD",\n'
        '  "end_date": "YYYY-MM-DD",\n'
        '  "days": 2.0,\n'
        '  "reason": "请假事由"\n'
        "}\n"
        "注意：若用户给出了明确的起止日期（如 2026-12-28 至 2026-12-30），必须原样输出；"
        "若仅给出开始日期与天数 N（如从明天开始请 2 天），则 end_date = start_date + ceil(N) - 1 天。"
    )
    user_prompt = (
        (f"【最近对话上下文】\n{history_block}\n\n" if history_block else "")
        + f"【用户请假诉求】\n{question}\n\n"
        + f"【员工请假与考勤管理制度】\n{policy_text}"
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
        logger.warning("提取请假参数发生异常，启用确定性兜底解析：%s", exc)

    # 确定性解析补充与校正
    leave_type = str(parsed.get("leave_type") or "").strip()
    if not leave_type:
        for cand in ("年假", "病假", "婚假", "丧假", "调休", "事假"):
            if cand in question:
                leave_type = "调休假" if cand == "调休" else cand
                break
        else:
            leave_type = "事假"

    explicit_dates = _ISO_DATE_RE.findall(question)
    days_match = _DAYS_RE.search(question)

    if len(explicit_dates) >= 2:
        start_str = explicit_dates[0]
        end_str = explicit_dates[1]
    elif len(explicit_dates) == 1:
        start_str = explicit_dates[0]
        end_str = str(parsed.get("end_date") or "").strip()
    else:
        start_str = str(parsed.get("start_date") or "").strip() or tomorrow.isoformat()
        end_str = str(parsed.get("end_date") or "").strip()

    try:
        days = float(parsed.get("days") or 0.0)
    except (TypeError, ValueError):
        days = 0.0
    if days <= 0 and days_match:
        days = float(days_match.group(1))

    # 若起止日期合法但未明确给出天数，按自然日跨度确定性计算
    try:
        s_dt = date.fromisoformat(start_str)
        if not end_str:
            eff_days = days if days > 0 else 1.0
            e_dt = s_dt + timedelta(days=max(0, math.ceil(eff_days) - 1))
            end_str = e_dt.isoformat()
        else:
            e_dt = date.fromisoformat(end_str)
        if days <= 0:
            days = float(max(1, (e_dt - s_dt).days + 1))
    except ValueError:
        if days <= 0:
            days = 1.0
        if not end_str:
            end_str = start_str

    reason = str(parsed.get("reason") or "").strip() or question.strip()
    return {
        "leave_type": leave_type,
        "start_date": start_str,
        "end_date": end_str,
        "days": round(days, 1),
        "reason": reason,
    }


def _build_draft_checklist_system_prompt(
    base_system_prompt: str | None,
    ticket: dict[str, Any],
) -> str:
    """构建流式输出核对清单的系统提示词，引导用户二次确认。"""
    base_role = (base_system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
    draft_json = json.dumps(_to_action_draft_sse_payload(ticket), ensure_ascii=False, indent=2)
    doc_name = ticket["payload"].get("policy_source") or ""
    doc_title = f"《{doc_name.rsplit('.', 1)[0]}》" if doc_name else "企业相关管理规范"

    return (
        f"{base_role}\n\n"
        "你当前处于企业级 Human-in-the-Loop（人工受控审批）草稿确认模式。"
        "系统已通过确定性防重与业务校验，为当前登录用户生成了一张**待本人确认草稿单（status = draft，尚未正式提交进入审批队列，也未发生任何库存或订单变更）**。\n"
        "请严格基于下方【已生成的审批草稿单数据】，用清晰、结构化的中文向用户列出**申请核对清单**：\n"
        "1. 明确告知草稿单号（`ticket_no`）、申请标题与当前状态（**待本人确认草稿**）；\n"
        "2. 逐项列出核心业务参数供用户核对（若是采购补货/备货单，列出商品名称、SKU、当前库存、采购数量、采购进价及估算采购总成本；"
        "若是销售配货单，列出需求编号、目标销售大区、商品名称、SKU、配货数量、客户意向单价及配货总收入；"
        "若是请假单，列出假期类型、起止日期、天数与事由），所有数字必须与草稿 JSON 完全一致；\n"
        "3. 明确告知审查级别（`review_level`）与唯一终审审批人：**系统管理员**；\n"
        "4. 结尾提示用户核对无误后点击**确认提交**进入待审批流程（经系统管理员批准后才正式生效），或随时选择**撤销草稿**；\n"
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
    """编排 V2.0 三类 HITL 确定性受控审批草稿生成流（含四域隔离、在途防重与方案 B）。"""
    role_profile = current_user.role_profile
    cleaned_question = question.strip()

    # 0. 解析工单类型并拦截直接篡改数据库的高危指令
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
                "1. **采购补货/主动备货申请单（restock）**（仅采购专员可发起，支持方案 B 主动备货，单 SKU 单次限 1～200 台）\n"
                "2. **销售配货/出货申请单（sales_allocation）**（仅销售专员可发起）\n"
                "3. **员工请假申请单（leave）**（采购专员与销售专员均可发起）\n"
                "所有工单统一由「系统管理员」终审。请补充说明您需要办理的具体申请类型与关键信息。"
            )
        }
        return

    # 1. 严格三角色 RBAC 发起权限校验
    # (a) 系统管理员专职审批与全局管控，严禁直接发起任何业务申请单（含 restock / sales_allocation / leave）
    if current_user.role == "admin":
        yield {
            "content": (
                "提示：系统管理员专职审批与全局管控，不直接发起业务申请单（包括采购补货、销售配货及员工请假申请）。"
                "请由采购专员（buyer）或销售专员（sales）发起申请草稿并确认提交后，再由系统管理员统一终审。"
            )
        }
        return

    if current_user.role == "buyer" and ticket_type == "sales_allocation":
        block_reason = (
            "当前角色「采购专员（buyer）」无权发起销售配货申请单（sales_allocation），"
            "仅允许发起采购补货单（restock）与员工请假单（leave）"
        )
        logger.warning("RBAC 拦截越权发起销售配货单 user=%s session_id=%s", current_user.username, session_id)
        yield {"_audit_block": {"is_blocked": True, "block_reason": block_reason}}
        yield {"content": f"抱歉，{block_reason}（已按企业权限规范拦截并记入安全审计日志）。"}
        return

    if current_user.role == "sales" and ticket_type == "restock":
        block_reason = (
            "当前角色「销售专员（sales）」无权发起采购补货申请单（restock），"
            "仅允许发起销售配货单（sales_allocation）与员工请假单（leave）"
        )
        logger.warning("RBAC 拦截越权发起采购补货单 user=%s session_id=%s", current_user.username, session_id)
        yield {"_audit_block": {"is_blocked": True, "block_reason": block_reason}}
        yield {"content": f"抱歉，{block_reason}（已按企业权限规范拦截并记入安全审计日志）。"}
        return

    # ==================== 分支一：采购补货/主动备货单（restock，仅 buyer，落实方案 B） ====================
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

        # 严格关联 products 与 procurement_catalog 获取真实采购进价
        catalog_sql = (
            "SELECT "
            "p.id, p.sku, p.name, p.category, p.stock_qty, p.safety_stock, "
            "pc.purchase_unit_price, pc.supplier_name, pc.lead_time_days "
            "FROM products p "
            "JOIN procurement_catalog pc ON pc.product_id = p.id "
            "ORDER BY p.id ASC"
        )
        sql_exec = await execute_sql_with_self_correction(
            question=cleaned_question,
            initial_sql=catalog_sql,
            role_profile=role_profile,
        )
        yield {"sql_result": sql_exec.to_sse_payload()}

        if sql_exec.status != "success" or not sql_exec.rows:
            yield {"error": sql_exec.fallback_answer or "查询商品库存与采购目录失败，暂时无法生成采购补货草稿"}
            return

        catalog_by_sku: dict[str, dict[str, Any]] = {
            str(r["sku"]).upper(): r for r in sql_exec.rows if r.get("sku")
        }

        # 1) 提取用户意图参数
        mode, raw_pairs = await _parse_restock_intent(
            question=cleaned_question,
            catalog_rows=sql_exec.rows,
            history=history,
        )
        if mode == "incomplete":
            yield {
                "content": (
                    "请补充采购补货的具体信息，以便为您生成草稿：\n"
                    "- 指定单品或多品补货/主动备货：请提供 **商品名称或 SKU 编码** 及 **采购数量（1～200 台）**（例如：“给 SKU-NB-002 补货 8 台”或“给 SKU-NB-001 主动备货 10 台”）；\n"
                    "- 批量缺货补齐：可直接说明“一键给当前所有缺货商品补货”。"
                )
            }
            return

        # 2) 读取当前所有在途（draft + pending_approval）补货单映射，用于确定性防重与自动过滤
        try:
            in_flight_map = await asyncio.to_thread(_get_in_flight_restock_map_sync)
        except WorkflowServiceError as exc:
            yield {"error": str(exc)}
            return

        skipped_in_flight: list[dict[str, str]] = []
        if mode == "all_low_stock":
            low_stock_rows = [
                r for r in sql_exec.rows if int(r["stock_qty"]) < int(r["safety_stock"])
            ]
            if not low_stock_rows:
                yield {
                    "content": "经实时查询库存台账，当前所有商品库存均高于或等于安全库存阈值，暂无缺货商品；如需对未缺货商品发起主动备货（方案 B），请指定具体商品 SKU 与采购数量（1～200 台）。"
                }
                return

            filtered_pairs: list[tuple[str, int]] = []
            for r in low_stock_rows:
                sku = str(r["sku"]).upper()
                shortage = int(r["safety_stock"]) - int(r["stock_qty"])
                if sku in in_flight_map:
                    c_no, c_st = in_flight_map[sku]
                    skipped_in_flight.append(
                        {
                            "sku": sku,
                            "product_name": str(r["name"]),
                            "conflict_ticket_no": c_no,
                            "status": c_st,
                        }
                    )
                    continue
                filtered_pairs.append((sku, shortage))

            if not filtered_pairs:
                conflict_desc = "、".join(
                    f"{s['product_name']}（{s['sku']}，在途单号：{s['conflict_ticket_no']}）"
                    for s in skipped_in_flight
                )
                yield {
                    "content": (
                        f"当前所有缺货商品均已在补货审批中（{conflict_desc}），无需重复提交；"
                        "请等待系统管理员审批完成或先撤销原单后再发起新申请。"
                    )
                }
                return
            effective_pairs = filtered_pairs
        else:
            effective_pairs = raw_pairs

        # 3) 确定性按 procurement_catalog.purchase_unit_price 计算明细
        restock_items = _build_restock_items_deterministic(effective_pairs, catalog_by_sku)
        if not restock_items:
            yield {"content": "未能识别需要采购补货的商品与数量，请明确提供商品名称或 SKU 及采购数量（1～200 台）。"}
            return

        # 4) 确定性整单校验（1 <= qty <= 200 及同 SKU 在途强互斥；多 SKU 局部冲突必须整单清晰拦截）
        try:
            in_flight_conflicts: list[str] = []
            for item in restock_items:
                qty = int(item["restock_qty"])
                sku = item["sku"]
                if qty < RESTOCK_MIN_QTY or qty > RESTOCK_MAX_QTY:
                    raise WorkflowStateError(
                        f"采购数量超出方案 B 规范红线：商品「{item['product_name']}（{sku}）」申请采购 {qty} 台，"
                        f"单 SKU 单次采购数量必须限制在 {RESTOCK_MIN_QTY}～{RESTOCK_MAX_QTY} 台以内，已拒绝建单。"
                    )
                if sku in in_flight_map:
                    c_no, c_st = in_flight_map[sku]
                    st_label = _STATUS_LABEL_MAP.get(c_st, c_st)
                    in_flight_conflicts.append(
                        f"商品「{item['product_name']}（{sku}）」已有未完结在途补货单（冲突单号：{c_no}，状态：{st_label}）"
                    )
            if in_flight_conflicts:
                raise WorkflowStateError(
                    "同 SKU 在途防重整单拦截："
                    + "；".join(in_flight_conflicts)
                    + "。已整单拒绝建单，请等待系统管理员审批完成或先撤销原单后再发起。"
                )
        except WorkflowStateError as exc:
            yield {"content": str(exc)}
            return

        # 5) 检索新版采购制度溯源（仅用于展示参考来源，不改变确定性金额与审批人）
        try:
            sources, _ = await asyncio.to_thread(
                retrieve_policy_context,
                "采购补货与供应商交付规范 方案B 主动备货 单次上限200台 在途互斥 审查级别 系统管理员",
                target_filename=PROCUREMENT_POLICY_DOC,
                top_k=4,
                mode=retrieval_mode,
            )
            yield {"sources": serialize_sources_for_sse(sources)}
        except RetrievalServiceError as exc:
            logger.warning("检索采购制度溯源失败（不阻断确定性建单）：%s", exc)

        # 6) 确定性组装总成本、审查级别、标题与摘要（审批人硬编码为「系统管理员」）
        total_restock_qty = sum(item["restock_qty"] for item in restock_items)
        estimated_total_cost = round(sum(item["subtotal"] for item in restock_items), 2)
        approver_role, review_level, approval_rule = _derive_procurement_review_level(
            estimated_total_cost
        )

        is_proactive_only = all(item["restock_mode"] == "proactive_stocking" for item in restock_items)
        action_label = "主动备货" if is_proactive_only else "采购补货"
        if len(restock_items) == 1:
            first = restock_items[0]
            title = f"{first['product_name']}{action_label}申请单（{total_restock_qty}台）"
        else:
            title = f"多商品{action_label}申请单（共{len(restock_items)}款SKU/{total_restock_qty}台）"

        skipped_note = (
            "（已自动跳过已有在途单的 SKU："
            + "、".join(f"{s['sku']}({s['conflict_ticket_no']})" for s in skipped_in_flight)
            + "）"
            if skipped_in_flight
            else ""
        )
        summary = (
            f"本次申请{action_label} {len(restock_items)} 款商品（合计 {total_restock_qty} 台），"
            f"按采购进价核算估算总成本 {estimated_total_cost:,.2f} 元，属「{review_level}」，"
            f"统一由{approver_role}终审。{skipped_note}"
        )

        payload: dict[str, Any] = {
            "items": restock_items,
            "sku_count": len(restock_items),
            "total_restock_qty": total_restock_qty,
            "estimated_total_cost": estimated_total_cost,
            "estimated_total_amount": estimated_total_cost,
            "currency": "CNY",
            "review_level": review_level,
            "approval_rule": approval_rule,
            "skipped_in_flight_skus": skipped_in_flight,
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
                approver_role=UNIFIED_APPROVER_ROLE,
            )
        except WorkflowStateError as exc:
            yield {"content": str(exc)}
            return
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

        # 严格按 V2.0 四域表结构查询（单价严格取 regional_demands.quoted_unit_price）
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
        # 0.5) 若用户显式指定了 demand_no，先确定性校验是否已 fulfilled 或不存在，严禁大模型代换其他需求单
        explicit_mentioned_dnos = list(dict.fromkeys(m.upper() for m in _DEMAND_NO_RE.findall(cleaned_question)))
        if explicit_mentioned_dnos:
            try:
                explicit_err = await asyncio.to_thread(
                    _check_explicit_demands_status_sync,
                    explicit_mentioned_dnos,
                )
            except WorkflowServiceError as exc:
                yield {"error": str(exc)}
                return
            if explicit_err is not None:
                yield {"content": explicit_err}
                return

        if not sql_exec.rows:
            yield {"content": "经实时查询各地区需求台账，当前所有地区商品需求均已满足，暂无待配货需求。"}
            return

        # 0.6) 参数残缺拦截：未提供需求编号、销售大区或商品名称时温和引导，绝不盲目猜测建单
        if not _has_sales_allocation_target_hint(cleaned_question, sql_exec.rows):
            yield {
                "content": (
                    "请补充销售配货的具体信息，以便为您校验现货与在途预占并生成配货草稿：\n"
                    "- 目标 **地区需求编号**（例如 `DM-202612-001`）或 **目标销售大区 + 商品名称/SKU**；\n"
                    "- 拟 **配货数量**（例如：“给华东大区 DM-202612-001 配货 6 台 SKU-NB-002”）。"
                )
            }
            return

        policy_text = ""
        try:
            sources, policy_text = await asyncio.to_thread(
                retrieve_policy_context,
                "销售配货优先级与大区履约规范 供不应求 优先级 企业大客户 高意向报价 在途互斥 在途预占防超卖",
                target_filename=SALES_ALLOCATION_POLICY_DOC,
                top_k=4,
                mode=retrieval_mode,
            )
            yield {"sources": serialize_sources_for_sse(sources)}
        except RetrievalServiceError as exc:
            logger.warning("检索销售配货规范溯源失败（不阻断确定性校验）：%s", exc)

        # 1) 提取用户拟配货的 (demand_no, allocate_qty)
        raw_pairs, rationale = await _parse_sales_allocation_intent(
            question=cleaned_question,
            open_demands=sql_exec.rows,
            policy_text=policy_text,
            history=history,
        )
        if not raw_pairs:
            yield {
                "content": "未能从您的描述中匹配到明确的待满足地区需求编号或商品，请说明目标需求编号（如 DM-202612-001）或大区、商品及配货数量。"
            }
            return

        # 2) 确定性按 regional_demands.quoted_unit_price 组装明细
        demand_by_no = {str(d["demand_no"]).upper(): d for d in sql_exec.rows}
        merged_alloc: dict[str, int] = {}
        for dno, qty in raw_pairs:
            merged_alloc[dno] = merged_alloc.get(dno, 0) + qty

        alloc_items: list[dict[str, Any]] = []
        for dno, alloc_qty in merged_alloc.items():
            d = demand_by_no[dno]
            sale_unit_price = _to_float(d["quoted_unit_price"])
            subtotal = round(sale_unit_price * alloc_qty, 2)
            alloc_items.append(
                {
                    "demand_id": int(d["demand_id"]),
                    "demand_no": str(d["demand_no"]),
                    "department_id": int(d["department_id"]),
                    "department_name": str(d["department_name"]),
                    "product_id": int(d["product_id"]),
                    "sku": str(d["sku"]).upper(),
                    "product_name": str(d["product_name"]),
                    "priority": str(d["priority"]),
                    "requested_qty": int(d["requested_qty"]),
                    "fulfilled_qty": int(d["fulfilled_qty"]),
                    "remaining_qty": int(d["remaining_qty"]),
                    "current_stock": int(d["current_stock"]),
                    "allocate_qty": alloc_qty,
                    "sale_unit_price": sale_unit_price,
                    "subtotal": subtotal,
                }
            )

        total_allocate_qty = sum(item["allocate_qty"] for item in alloc_items)
        total_revenue = round(sum(item["subtotal"] for item in alloc_items), 2)
        review_level = "大区配货履约审查级"
        approval_rule = "按高紧急度/企业大客户优先与高意向报价优先原则校验，已通过同需求防重与在途预占防超卖校验，统一由系统管理员终审"

        title = (
            f"{alloc_items[0]['department_name']}-{alloc_items[0]['product_name']}销售配货申请单（{total_allocate_qty}台）"
            if len(alloc_items) == 1
            else f"多区域商品销售配货申请单（共{len(alloc_items)}项/{total_allocate_qty}台）"
        )
        summary = (
            f"本次拟执行 {len(alloc_items)} 项大区配货（合计 {total_allocate_qty} 台），"
            f"按客户意向单价核算预计销售收入 {total_revenue:,.2f} 元，属「{review_level}」，"
            f"统一由{UNIFIED_APPROVER_ROLE}终审。"
        )
        payload = {
            "items": alloc_items,
            "item_count": len(alloc_items),
            "total_allocate_qty": total_allocate_qty,
            "total_revenue": total_revenue,
            "total_amount": total_revenue,
            "currency": "CNY",
            "review_level": review_level,
            "approval_rule": approval_rule,
            "allocation_rationale": rationale,
            "policy_source": SALES_ALLOCATION_POLICY_DOC,
        }

        # 3) 第一道确定性防重与在途预占防超卖门校验并建草稿（不通过直接拒建并给出清晰中文原因）
        try:
            await asyncio.to_thread(_validate_sales_allocation_payload_sync, payload)
            ticket = await asyncio.to_thread(
                create_draft_ticket,
                ticket_type="sales_allocation",
                applicant_username=current_user.username,
                applicant_role=current_user.role,
                session_id=session_id,
                title=title,
                summary=summary,
                payload=payload,
                approver_role=UNIFIED_APPROVER_ROLE,
            )
        except WorkflowStateError as exc:
            yield {"content": str(exc)}
            return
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
    # 参数残缺拦截：未提供起止日期或明确时间指向（如仅说“我想请假”）时温和引导，绝不擅自编造日期建草稿
    if not _has_leave_date_hint(cleaned_question):
        yield {
            "content": (
                "请补充您的请假申请信息，以便为您校验日期重叠并生成请假草稿：\n"
                "- **假期类型**（年假 / 病假 / 事假 / 婚假 / 丧假 / 调休假）；\n"
                "- **起止日期**（例如 `2026-12-28 至 2026-12-29`）与 **请假天数**；\n"
                "- **请假事由**。"
            )
        }
        return

    policy_text = ""
    try:
        sources, policy_text = await asyncio.to_thread(
            retrieve_policy_context,
            f"员工请假与考勤管理制度 年假病假事假婚假丧假 严禁日期重叠 常规审查级 长假专项审查级 系统管理员 {cleaned_question}",
            target_filename=ATTENDANCE_POLICY_DOC,
            top_k=4,
            mode=retrieval_mode,
        )
        yield {"sources": serialize_sources_for_sse(sources)}
    except RetrievalServiceError as exc:
        logger.warning("检索请假制度溯源失败（不阻断确定性建单）：%s", exc)

    # 1) 提取请假意图参数
    leave_params = await _extract_leave_intent(
        question=cleaned_question,
        history=history,
        policy_text=policy_text,
    )
    approver_role, review_level, approval_rule = _derive_leave_review_level(
        float(leave_params["days"])
    )
    title = f"员工{leave_params['leave_type']}申请单（{leave_params['days']:g}天）"
    summary = (
        f"申请 {leave_params['leave_type']} {leave_params['days']:g} 天"
        f"（{leave_params['start_date']} 至 {leave_params['end_date']}），"
        f"事由：{leave_params['reason']}；属「{review_level}」，统一由{approver_role}审批。"
    )
    payload = {
        "leave_type": leave_params["leave_type"],
        "start_date": leave_params["start_date"],
        "end_date": leave_params["end_date"],
        "days": leave_params["days"],
        "reason": leave_params["reason"],
        "review_level": review_level,
        "approval_rule": approval_rule,
        "policy_source": ATTENDANCE_POLICY_DOC,
    }

    # 2) 第一道确定性日期合法性与区间重叠防重门校验并建草稿
    try:
        await asyncio.to_thread(
            _validate_leave_payload_sync,
            applicant_username=current_user.username,
            payload=payload,
        )
        ticket = await asyncio.to_thread(
            create_draft_ticket,
            ticket_type="leave",
            applicant_username=current_user.username,
            applicant_role=current_user.role,
            session_id=session_id,
            title=title,
            summary=summary,
            payload=payload,
            approver_role=UNIFIED_APPROVER_ROLE,
        )
    except WorkflowStateError as exc:
        yield {"content": str(exc)}
        return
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
