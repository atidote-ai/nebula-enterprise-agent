"""企业门户轻量只读聚合 API 路由模块（V2.0，四域隔离 + 全量商品与待满足需求前端只读契约）。

提供 GET /api/v1/portal/overview（全局强制 Bearer Token 鉴权）：
严格按当前登录角色返回四域隔离的业务摘要（零大模型 Token 消耗）：
- buyer：返回商品库存、缺货列表及按缺货优先排序的 all_products（附 purchase_unit_price、
  has_in_flight_restock 与 in_flight_ticket_no），响应中严禁出现 open_demands、销售价与利润；
- sales：返回商品库存及按缺货优先排序的 all_products（仅附 has_in_flight_allocation，
  严禁包含 purchase_unit_price 或任何采购字段），以及全部 status IN ('open','partial') 的 open_demands；
- admin：返回全局库存与 all_products、全部 open_demands、pending_ticket_count 及精简版 finance_summary。
"""

import asyncio
from decimal import Decimal
import json
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pymysql.connections import Connection
from pymysql.err import MySQLError

from app.api.finance import fetch_finance_summary_sync
from app.core.auth import AuthenticatedUser, get_current_user
from app.db.mysql_client import get_mysql_connection, get_workflow_mysql_connection
from app.schemas.portal import PortalOverviewResponse

router = APIRouter(prefix="/api/v1/portal", tags=["企业门户"])


def _to_float(val: Any) -> float:
    """将 Decimal 或数值字段安全转换为保留两位小数的浮点数。"""
    if isinstance(val, Decimal):
        return round(float(val), 2)
    try:
        return round(float(val or 0.0), 2)
    except (TypeError, ValueError):
        return 0.0


def _parse_payload_dict(raw_val: Any) -> dict[str, Any]:
    """安全解析 approval_tickets.payload_json。"""
    if isinstance(raw_val, dict):
        return raw_val
    if isinstance(raw_val, (bytes, bytearray)):
        raw_val = raw_val.decode("utf-8", errors="replace")
    if isinstance(raw_val, str) and raw_val.strip():
        try:
            parsed = json.loads(raw_val)
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            return {}
    return {}


def _compute_featured_priority(item: dict[str, Any]) -> tuple[int, int]:
    """计算门户核心硬件展示优先级：笔记本 / 边缘微服务器 / 会议一体机 / 缺货商品优先。"""
    name = item["name"]
    sku = item["sku"]
    is_low = item["is_low_stock"]

    if "笔记本" in name or sku.startswith("SKU-NB-"):
        rank = 0 if not is_low else 1
    elif "微服务器" in name or "Edge" in name or sku.startswith("SKU-SV-"):
        rank = 1
    elif "会议一体机" in name or sku == "SKU-MT-006":
        rank = 2
    elif is_low:
        rank = 3
    else:
        rank = 4
    return (rank, int(item["id"]))


def _fetch_in_flight_ticket_state_sync(
    *,
    need_restock_map: bool,
    need_allocation_map: bool,
    need_pending_count: bool,
) -> tuple[dict[str, str], dict[str, tuple[str, int]], set[str], int | None]:
    """使用 ai_workflow 只读查询 approval_tickets 中的在途补货/配货与待审批统计。"""
    in_flight_restock_by_sku: dict[str, str] = {}
    in_flight_alloc_by_demand: dict[str, tuple[str, int]] = {}
    in_flight_alloc_skus: set[str] = set()
    pending_ticket_count: int | None = None

    if not (need_restock_map or need_allocation_map or need_pending_count):
        return in_flight_restock_by_sku, in_flight_alloc_by_demand, in_flight_alloc_skus, pending_ticket_count

    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            if need_restock_map or need_allocation_map:
                cursor.execute(
                    """
                    SELECT ticket_no, ticket_type, status, payload_json
                    FROM approval_tickets
                    WHERE status IN ('draft', 'pending_approval')
                      AND ticket_type IN ('restock', 'sales_allocation')
                    ORDER BY created_at DESC, id DESC
                    """
                )
                for row in cursor.fetchall():
                    t_no = str(row["ticket_no"])
                    t_type = str(row["ticket_type"])
                    payload = _parse_payload_dict(row.get("payload_json"))
                    items = payload.get("items")
                    if not isinstance(items, list):
                        continue
                    if t_type == "restock" and need_restock_map:
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            sku = str(item.get("sku") or "").strip().upper()
                            if sku and sku not in in_flight_restock_by_sku:
                                in_flight_restock_by_sku[sku] = t_no
                    elif t_type == "sales_allocation" and need_allocation_map:
                        for item in items:
                            if not isinstance(item, dict):
                                continue
                            dno = str(item.get("demand_no") or "").strip().upper()
                            sku = str(item.get("sku") or "").strip().upper()
                            try:
                                qty = int(item.get("allocate_qty") or 0)
                            except (TypeError, ValueError):
                                qty = 0
                            if sku and qty > 0:
                                in_flight_alloc_skus.add(sku)
                            if dno and qty > 0:
                                prev_tno, prev_qty = in_flight_alloc_by_demand.get(dno, (t_no, 0))
                                in_flight_alloc_by_demand[dno] = (prev_tno, prev_qty + qty)

            if need_pending_count:
                cursor.execute(
                    "SELECT COUNT(*) AS cnt FROM approval_tickets WHERE status = 'pending_approval'"
                )
                cnt_row = cursor.fetchone() or {}
                pending_ticket_count = int(cnt_row.get("cnt") or 0)
    finally:
        if conn is not None:
            conn.close()

    return in_flight_restock_by_sku, in_flight_alloc_by_demand, in_flight_alloc_skus, pending_ticket_count


def _fetch_portal_data_sync(
    *,
    role: str,
    include_procurement_prices: bool,
    include_regional_demands: bool,
    include_finance_summary: bool,
    include_pending_tickets: bool,
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    list[dict[str, Any]] | None,
    int | None,
    dict[str, Any] | None,
]:
    """严格按角色权限隔离执行底层只读查询，杜绝对端价格或利润表越权读取。"""
    in_flight_restock_by_sku, in_flight_alloc_by_demand, in_flight_alloc_skus, pending_ticket_count = (
        _fetch_in_flight_ticket_state_sync(
            need_restock_map=include_procurement_prices,
            need_allocation_map=include_regional_demands,
            need_pending_count=include_pending_tickets,
        )
    )

    conn: Connection | None = None
    try:
        conn = get_mysql_connection()
        with conn.cursor() as cursor:
            if include_procurement_prices:
                cursor.execute(
                    """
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
                    LEFT JOIN procurement_catalog pc ON pc.product_id = p.id
                    ORDER BY p.id ASC
                    """
                )
            else:
                # 销售专员绝不关联 procurement_catalog，从 SQL 层物理隔离采购进价
                cursor.execute(
                    """
                    SELECT
                        id,
                        sku,
                        name,
                        category,
                        stock_qty,
                        safety_stock
                    FROM products
                    ORDER BY id ASC
                    """
                )
            product_rows = list(cursor.fetchall())

            demand_rows: list[dict[str, Any]] | None = None
            if include_regional_demands:
                cursor.execute(
                    """
                    SELECT
                        rd.demand_no,
                        rd.department_id,
                        d.name AS department_name,
                        d.region AS region,
                        rd.product_id,
                        p.sku,
                        p.name AS product_name,
                        p.stock_qty AS current_stock,
                        rd.requested_qty,
                        rd.fulfilled_qty,
                        rd.quoted_unit_price,
                        rd.priority,
                        rd.status,
                        rd.remark
                    FROM regional_demands rd
                    JOIN departments d ON rd.department_id = d.id
                    JOIN products p ON rd.product_id = p.id
                    WHERE rd.status IN ('open', 'partial')
                    ORDER BY
                        FIELD(rd.priority, 'high', 'medium', 'low'),
                        rd.quoted_unit_price DESC,
                        rd.id ASC
                    """
                )
                demand_rows = list(cursor.fetchall())
    finally:
        if conn is not None:
            conn.close()

    products: list[dict[str, Any]] = []
    all_products_unsorted: list[dict[str, Any]] = []

    for row in product_rows:
        sku = str(row["sku"]).upper()
        stock_qty = int(row.get("stock_qty") or 0)
        safety_stock = int(row.get("safety_stock") or 0)
        shortage_qty = max(0, safety_stock - stock_qty)
        is_low_stock = stock_qty < safety_stock

        # 兼容既有 products / low_stock_items / featured_products 契约
        compat_item: dict[str, Any] = {
            "id": int(row["id"]),
            "sku": sku,
            "name": str(row["name"]),
            "category": str(row["category"]),
            "stock_qty": stock_qty,
            "safety_stock": safety_stock,
            "is_low_stock": is_low_stock,
            "shortage_qty": shortage_qty,
            "purchase_unit_price": None,
            "supplier_name": None,
            "lead_time_days": None,
            "estimated_restock_amount": None,
            "has_in_flight_restock": None,
            "in_flight_restock_ticket_no": None,
        }

        # 全新前端契约 all_products：严格按角色裁剪键集合（sales 绝不包含任何采购字段）
        frontend_item: dict[str, Any] = {
            "id": int(row["id"]),
            "sku": sku,
            "name": str(row["name"]),
            "category": str(row["category"]),
            "stock_qty": stock_qty,
            "safety_stock": safety_stock,
            "is_low_stock": is_low_stock,
            "shortage_qty": shortage_qty,
        }

        if include_procurement_prices:
            purchase_price = _to_float(row.get("purchase_unit_price"))
            in_flight_tno = in_flight_restock_by_sku.get(sku)
            supplier_name = str(row.get("supplier_name") or "") or None
            lead_time_days = (
                int(row["lead_time_days"]) if row.get("lead_time_days") is not None else None
            )
            est_restock = round(shortage_qty * purchase_price, 2) if is_low_stock else 0.0

            compat_item["purchase_unit_price"] = purchase_price
            compat_item["supplier_name"] = supplier_name
            compat_item["lead_time_days"] = lead_time_days
            compat_item["estimated_restock_amount"] = est_restock
            compat_item["has_in_flight_restock"] = bool(in_flight_tno)
            compat_item["in_flight_restock_ticket_no"] = in_flight_tno

            frontend_item["purchase_unit_price"] = purchase_price
            frontend_item["supplier_name"] = supplier_name
            frontend_item["lead_time_days"] = lead_time_days
            frontend_item["estimated_restock_amount"] = est_restock
            frontend_item["has_in_flight_restock"] = bool(in_flight_tno)
            frontend_item["in_flight_ticket_no"] = in_flight_tno

        if role in ("sales", "admin"):
            frontend_item["has_in_flight_allocation"] = sku in in_flight_alloc_skus

        products.append(compat_item)
        all_products_unsorted.append(frontend_item)

    # all_products 按缺货优先、缺口降序、商品 ID 升序排列
    all_products_sorted = sorted(
        all_products_unsorted,
        key=lambda item: (0 if item["is_low_stock"] else 1, -int(item["shortage_qty"]), int(item["id"])),
    )

    demands: list[dict[str, Any]] | None = None
    if demand_rows is not None:
        unfulfilled_by_product: dict[int, int] = {}
        for row in demand_rows:
            pid = int(row["product_id"])
            rem = max(0, int(row["requested_qty"] or 0) - int(row["fulfilled_qty"] or 0))
            unfulfilled_by_product[pid] = unfulfilled_by_product.get(pid, 0) + rem

        demands = []
        for row in demand_rows:
            dno = str(row["demand_no"]).upper()
            pid = int(row["product_id"])
            req_qty = int(row["requested_qty"] or 0)
            ful_qty = int(row["fulfilled_qty"] or 0)
            rem_qty = max(0, req_qty - ful_qty)
            cur_stock = int(row["current_stock"] or 0)
            is_tight = unfulfilled_by_product.get(pid, 0) > cur_stock
            in_flight_pair = in_flight_alloc_by_demand.get(dno)
            in_flight_tno = in_flight_pair[0] if in_flight_pair else None
            demands.append(
                {
                    "demand_no": str(row["demand_no"]),
                    "department_id": int(row["department_id"]),
                    "department_name": str(row["department_name"]),
                    "region": str(row.get("region") or ""),
                    "product_id": pid,
                    "sku": str(row["sku"]),
                    "product_name": str(row["product_name"]),
                    "current_stock": cur_stock,
                    "requested_qty": req_qty,
                    "fulfilled_qty": ful_qty,
                    "remaining_qty": rem_qty,
                    "quoted_unit_price": _to_float(row.get("quoted_unit_price")),
                    "priority": str(row["priority"]),
                    "status": str(row["status"]),
                    "is_supply_tight": is_tight,
                    "has_in_flight_allocation": in_flight_pair is not None,
                    "in_flight_ticket_no": in_flight_tno,
                    "in_flight_allocation_ticket_no": in_flight_tno,
                    "in_flight_allocated_qty": in_flight_pair[1] if in_flight_pair else 0,
                    "remark": row.get("remark"),
                }
            )

        demands.sort(
            key=lambda item: (
                0 if item["is_supply_tight"] else 1,
                {"high": 0, "medium": 1, "low": 2}.get(item["priority"], 3),
                -item["quoted_unit_price"],
            )
        )

    finance_overview: dict[str, Any] | None = None
    if include_finance_summary:
        raw_fin = fetch_finance_summary_sync(include_by_product=False, include_recent_records=False)
        finance_overview = {
            "total_sales_revenue": raw_fin["total_sales_revenue"],
            "total_gross_profit": raw_fin["total_gross_profit"],
            "blended_profit_margin": raw_fin["blended_profit_margin"],
            "profit_order_count": raw_fin["profit_order_count"],
            "total_procurement_cost": raw_fin["total_procurement_cost"],
            "inventory_asset_value": raw_fin["inventory_asset_value"],
        }

    return products, all_products_sorted, demands, pending_ticket_count, finance_overview


@router.get(
    "/overview",
    response_model=PortalOverviewResponse,
    status_code=status.HTTP_200_OK,
    summary="获取企业门户实时库存、全量商品清单、待满足地区需求及按角色隔离的经营摘要",
)
async def get_portal_overview(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> JSONResponse:
    """严格按当前登录用户角色返回四域隔离的门户经营摘要（buyer 响应绝不出现 open_demands，sales 绝不出现采购进价）。"""
    role_profile = current_user.role_profile
    if "products" not in role_profile.allowed_tables:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{role_profile.display_name}」无权访问商品库存摘要",
        )

    can_view_procurement = "procurement_catalog" in role_profile.allowed_tables
    can_view_demands = "regional_demands" in role_profile.allowed_tables
    can_view_finance = role_profile.can_view_finance
    can_view_pending = role_profile.can_review_workflow

    try:
        (
            all_products_compat,
            all_products_sorted,
            demand_summary,
            pending_ticket_count,
            finance_overview,
        ) = await asyncio.to_thread(
            _fetch_portal_data_sync,
            role=current_user.role,
            include_procurement_prices=can_view_procurement,
            include_regional_demands=can_view_demands,
            include_finance_summary=can_view_finance,
            include_pending_tickets=can_view_pending,
        )
    except (MySQLError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"读取门户业务摘要失败：{exc}",
        ) from exc

    low_stock_items = [item for item in all_products_compat if item["is_low_stock"]]
    estimated_restock_total: float | None = None
    if can_view_procurement:
        estimated_restock_total = round(
            sum(float(item["estimated_restock_amount"] or 0.0) for item in low_stock_items),
            2,
        )

    prioritized = sorted(all_products_compat, key=_compute_featured_priority)
    featured_products = prioritized[:6]

    open_demand_count: int | None = None
    total_unfulfilled_qty: int | None = None
    if demand_summary is not None:
        open_demand_count = len(demand_summary)
        total_unfulfilled_qty = sum(item["remaining_qty"] for item in demand_summary)

    raw_payload: dict[str, Any] = {
        "username": current_user.username,
        "display_name": current_user.display_name,
        "role": current_user.role,
        "can_initiate_restock": "restock" in role_profile.allowed_ticket_types,
        "can_initiate_sales_allocation": "sales_allocation" in role_profile.allowed_ticket_types,
        "can_review_workflow": role_profile.can_review_workflow,
        "can_view_finance": role_profile.can_view_finance,
        "total_products": len(all_products_compat),
        "low_stock_count": len(low_stock_items),
        "estimated_restock_total": estimated_restock_total,
        "low_stock_items": low_stock_items,
        "featured_products": featured_products,
        "products": all_products_compat,
        "all_products": all_products_sorted,
        "open_demand_count": open_demand_count,
        "total_unfulfilled_qty": total_unfulfilled_qty,
        "tight_demand_summary": demand_summary,
        "open_demands": demand_summary,
        "pending_ticket_count": pending_ticket_count,
        "finance_summary": finance_overview,
    }

    # 先经 Pydantic 模型强校验，再对 buyer 彻底移除 open_demands 键（杜绝任何地区需求字段暴露）
    validated = PortalOverviewResponse.model_validate(raw_payload).model_dump()
    if not can_view_demands:
        validated.pop("open_demands", None)

    return JSONResponse(content=validated, status_code=status.HTTP_200_OK)
