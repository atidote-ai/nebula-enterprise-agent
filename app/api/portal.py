"""企业门户轻量只读聚合 API 路由模块（V0.9 ~ V1.0）。

提供 GET /api/v1/portal/overview（全局强制 Bearer Token 鉴权）：
直接复用只读数据库账号 ai_reader 按当前登录用户的真实角色权限查询业务摘要（零大模型 Token 消耗）：
- buyer：仅返回 products 商品与缺货预警信息，绝不查询或暴露 regional_demands 地区需求详情；
- sales / admin：除商品与缺货预警外，额外返回待满足地区需求总数、待配货总件数及紧俏需求摘要。
"""

import asyncio
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pymysql.connections import Connection
from pymysql.err import MySQLError

from app.core.auth import AuthenticatedUser, get_current_user
from app.db.mysql_client import get_mysql_connection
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


def _fetch_portal_data_sync(
    *,
    include_regional_demands: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]] | None]:
    """使用只读账号 ai_reader 查询 products 及按角色可选查询 regional_demands。"""
    conn: Connection | None = None
    try:
        conn = get_mysql_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    id,
                    sku,
                    name,
                    category,
                    unit_price,
                    stock_qty,
                    safety_stock
                FROM products
                ORDER BY id ASC
                """
            )
            product_rows = cursor.fetchall()

            demand_rows: list[dict[str, Any]] | None = None
            if include_regional_demands:
                cursor.execute(
                    """
                    SELECT
                        rd.demand_no,
                        rd.department_id,
                        d.name AS department_name,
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
    for row in product_rows:
        unit_price = _to_float(row.get("unit_price"))
        stock_qty = int(row.get("stock_qty") or 0)
        safety_stock = int(row.get("safety_stock") or 0)
        shortage_qty = max(0, safety_stock - stock_qty)
        is_low_stock = stock_qty < safety_stock
        products.append(
            {
                "id": int(row["id"]),
                "sku": str(row["sku"]),
                "name": str(row["name"]),
                "category": str(row["category"]),
                "unit_price": unit_price,
                "stock_qty": stock_qty,
                "safety_stock": safety_stock,
                "is_low_stock": is_low_stock,
                "shortage_qty": shortage_qty,
                "estimated_restock_amount": round(shortage_qty * unit_price, 2) if is_low_stock else 0.0,
            }
        )

    if demand_rows is None:
        return products, None

    # 计算各商品所有未满足地区需求总量，用于标记供不应求（紧俏）商品
    unfulfilled_by_product: dict[int, int] = {}
    for row in demand_rows:
        pid = int(row["product_id"])
        rem = max(0, int(row["requested_qty"] or 0) - int(row["fulfilled_qty"] or 0))
        unfulfilled_by_product[pid] = unfulfilled_by_product.get(pid, 0) + rem

    demands: list[dict[str, Any]] = []
    for row in demand_rows:
        pid = int(row["product_id"])
        req_qty = int(row["requested_qty"] or 0)
        ful_qty = int(row["fulfilled_qty"] or 0)
        rem_qty = max(0, req_qty - ful_qty)
        cur_stock = int(row["current_stock"] or 0)
        is_tight = unfulfilled_by_product.get(pid, 0) > cur_stock
        demands.append(
            {
                "demand_no": str(row["demand_no"]),
                "department_id": int(row["department_id"]),
                "department_name": str(row["department_name"]),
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
                "remark": row.get("remark"),
            }
        )

    # 紧俏供不应求需求排在前面，其次保持高优先级、高报价顺序
    demands.sort(
        key=lambda item: (
            0 if item["is_supply_tight"] else 1,
            {"high": 0, "medium": 1, "low": 2}.get(item["priority"], 3),
            -item["quoted_unit_price"],
        )
    )
    return products, demands


@router.get(
    "/overview",
    response_model=PortalOverviewResponse,
    status_code=status.HTTP_200_OK,
    summary="获取企业门户实时库存预警、精选核心硬件及按权限分级的地区需求摘要",
)
async def get_portal_overview(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """按当前登录用户权限返回门户经营摘要：buyer 仅含商品库存，sales/admin 额外返回地区需求摘要。"""
    role_profile = current_user.role_profile
    if "products" not in role_profile.allowed_tables:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{role_profile.display_name}」无权访问商品库存摘要",
        )

    can_view_demands = "regional_demands" in role_profile.allowed_tables
    try:
        all_products, demand_summary = await asyncio.to_thread(
            _fetch_portal_data_sync,
            include_regional_demands=can_view_demands,
        )
    except (MySQLError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"读取门户业务摘要失败：{exc}",
        ) from exc

    low_stock_items = [item for item in all_products if item["is_low_stock"]]
    estimated_restock_total = round(
        sum(item["estimated_restock_amount"] for item in low_stock_items),
        2,
    )
    prioritized = sorted(all_products, key=_compute_featured_priority)
    featured_products = prioritized[:6]

    open_demand_count: int | None = None
    total_unfulfilled_qty: int | None = None
    if demand_summary is not None:
        open_demand_count = len(demand_summary)
        total_unfulfilled_qty = sum(item["remaining_qty"] for item in demand_summary)

    return {
        "username": current_user.username,
        "display_name": current_user.display_name,
        "role": current_user.role,
        "can_initiate_restock": "restock" in role_profile.allowed_ticket_types,
        "can_initiate_sales_allocation": "sales_allocation" in role_profile.allowed_ticket_types,
        "can_review_workflow": role_profile.can_review_workflow,
        "total_products": len(all_products),
        "low_stock_count": len(low_stock_items),
        "estimated_restock_total": estimated_restock_total,
        "low_stock_items": low_stock_items,
        "featured_products": featured_products,
        "products": all_products,
        "open_demand_count": open_demand_count,
        "total_unfulfilled_qty": total_unfulfilled_qty,
        "tight_demand_summary": demand_summary,
    }
