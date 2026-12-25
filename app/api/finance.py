"""系统管理员专属财务毛利与经营现金流汇总 API 路由模块（V2.0，含最近逐单毛利流水）。

提供 GET /api/v1/finance/summary（仅 admin 可访问，buyer / sales 访问一律返回 HTTP 403）：
使用只读数据库账号 ai_reader 实时聚合返回两笔账、分商品毛利明细与最近 20 条逐单毛利流水：
1. 已实现销售毛利账：total_sales_revenue / realized_cogs / total_gross_profit /
   blended_profit_margin / profit_order_count；
2. 经营现金流与库存资产账：total_procurement_cost / operating_cashflow_net / inventory_asset_value；
3. 分商品毛利明细（by_product）：按毛利倒序展示各 SKU 销量、收入、成本、毛利与毛利率；
4. 最近逐单利润流水（recent_profit_records）：按 created_at DESC, id DESC 返回最近 20 条逐单记录。
"""

import asyncio
from datetime import datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pymysql.connections import Connection
from pymysql.err import MySQLError

from app.core.auth import AuthenticatedUser, require_finance_access
from app.db.mysql_client import get_mysql_connection
from app.schemas.finance import FinanceSummaryResponse

router = APIRouter(prefix="/api/v1/finance", tags=["财务毛利"])


def _to_float(val: Any) -> float:
    """将 Decimal 或数值字段安全转换为保留两位小数的浮点数。"""
    if isinstance(val, Decimal):
        return round(float(val), 2)
    try:
        return round(float(val or 0.0), 2)
    except (TypeError, ValueError):
        return 0.0


def _format_dt(val: Any) -> str:
    """将 MySQL DATETIME 对象统一格式化为可读字符串。"""
    if isinstance(val, datetime):
        return val.strftime("%Y-%m-%d %H:%M:%S")
    return str(val or "")


def fetch_finance_summary_sync(
    *,
    include_by_product: bool = True,
    include_recent_records: bool = True,
) -> dict[str, Any]:
    """使用只读账号 ai_reader 实时聚合全公司财务毛利账、经营现金流、在库货值及最近逐单毛利流水。"""
    conn: Connection | None = None
    try:
        conn = get_mysql_connection()
        with conn.cursor() as cursor:
            # 1. 已实现销售毛利账（取自 profit_records）
            cursor.execute(
                """
                SELECT
                    COUNT(*) AS profit_order_count,
                    COALESCE(SUM(total_revenue), 0) AS total_sales_revenue,
                    COALESCE(SUM(total_cost), 0) AS realized_cogs,
                    COALESCE(SUM(gross_profit), 0) AS total_gross_profit
                FROM profit_records
                """
            )
            profit_row = cursor.fetchone() or {}

            # 2. 累计采购总支出（取自 purchase_orders）
            cursor.execute(
                """
                SELECT COALESCE(SUM(total_cost), 0) AS total_procurement_cost
                FROM purchase_orders
                """
            )
            po_row = cursor.fetchone() or {}

            # 3. 当前在库货值（products.stock_qty * procurement_catalog.purchase_unit_price）
            cursor.execute(
                """
                SELECT COALESCE(SUM(p.stock_qty * pc.purchase_unit_price), 0) AS inventory_asset_value
                FROM products p
                JOIN procurement_catalog pc ON pc.product_id = p.id
                """
            )
            inv_row = cursor.fetchone() or {}

            product_rows: list[dict[str, Any]] = []
            if include_by_product:
                cursor.execute(
                    """
                    SELECT
                        p.id AS product_id,
                        p.sku,
                        p.name AS product_name,
                        p.category,
                        COALESCE(SUM(pr.qty), 0) AS sold_qty,
                        COALESCE(SUM(pr.total_revenue), 0) AS total_revenue,
                        COALESCE(SUM(pr.total_cost), 0) AS total_cost,
                        COALESCE(SUM(pr.gross_profit), 0) AS gross_profit
                    FROM products p
                    LEFT JOIN profit_records pr ON pr.product_id = p.id
                    GROUP BY p.id, p.sku, p.name, p.category
                    ORDER BY gross_profit DESC, total_revenue DESC, p.id ASC
                    """
                )
                product_rows = list(cursor.fetchall())

            recent_rows: list[dict[str, Any]] = []
            if include_recent_records:
                cursor.execute(
                    """
                    SELECT
                        pr.order_no,
                        pr.sku,
                        p.name AS product_name,
                        COALESCE(d.name, '') AS department_name,
                        pr.qty,
                        pr.cost_unit_price,
                        pr.sale_unit_price,
                        pr.total_cost,
                        pr.total_revenue,
                        pr.gross_profit,
                        pr.profit_margin,
                        pr.created_at
                    FROM profit_records pr
                    JOIN products p ON p.id = pr.product_id
                    LEFT JOIN sales_orders so ON so.order_no = pr.order_no
                    LEFT JOIN departments d ON d.id = so.department_id
                    ORDER BY pr.created_at DESC, pr.id DESC
                    LIMIT 20
                    """
                )
                recent_rows = list(cursor.fetchall())
    finally:
        if conn is not None:
            conn.close()

    total_sales_revenue = _to_float(profit_row.get("total_sales_revenue"))
    realized_cogs = _to_float(profit_row.get("realized_cogs"))
    total_gross_profit = _to_float(profit_row.get("total_gross_profit"))
    blended_profit_margin = (
        round((total_gross_profit / total_sales_revenue) * 100.0, 2)
        if total_sales_revenue > 0
        else 0.0
    )
    profit_order_count = int(profit_row.get("profit_order_count") or 0)

    total_procurement_cost = _to_float(po_row.get("total_procurement_cost"))
    operating_cashflow_net = round(total_sales_revenue - total_procurement_cost, 2)
    inventory_asset_value = _to_float(inv_row.get("inventory_asset_value"))

    by_product: list[dict[str, Any]] = []
    for row in product_rows:
        rev = _to_float(row.get("total_revenue"))
        cost = _to_float(row.get("total_cost"))
        gp = _to_float(row.get("gross_profit"))
        margin = round((gp / rev) * 100.0, 2) if rev > 0 else 0.0
        by_product.append(
            {
                "product_id": int(row["product_id"]),
                "sku": str(row["sku"]),
                "product_name": str(row["product_name"]),
                "category": str(row["category"]),
                "sold_qty": int(row.get("sold_qty") or 0),
                "total_revenue": rev,
                "total_cost": cost,
                "gross_profit": gp,
                "profit_margin": margin,
            }
        )

    recent_profit_records: list[dict[str, Any]] = []
    for row in recent_rows:
        recent_profit_records.append(
            {
                "order_no": str(row["order_no"]),
                "sku": str(row["sku"]),
                "product_name": str(row["product_name"]),
                "department_name": str(row.get("department_name") or ""),
                "qty": int(row.get("qty") or 0),
                "cost_unit_price": _to_float(row.get("cost_unit_price")),
                "sale_unit_price": _to_float(row.get("sale_unit_price")),
                "total_cost": _to_float(row.get("total_cost")),
                "total_revenue": _to_float(row.get("total_revenue")),
                "gross_profit": _to_float(row.get("gross_profit")),
                "profit_margin": _to_float(row.get("profit_margin")),
                "created_at": _format_dt(row.get("created_at")),
            }
        )

    return {
        "total_sales_revenue": total_sales_revenue,
        "realized_cogs": realized_cogs,
        "total_gross_profit": total_gross_profit,
        "blended_profit_margin": blended_profit_margin,
        "profit_order_count": profit_order_count,
        "total_procurement_cost": total_procurement_cost,
        "operating_cashflow_net": operating_cashflow_net,
        "inventory_asset_value": inventory_asset_value,
        "by_product": by_product,
        "recent_profit_records": recent_profit_records,
    }


@router.get(
    "/summary",
    response_model=FinanceSummaryResponse,
    status_code=status.HTTP_200_OK,
    summary="获取企业财务毛利、经营现金流、分商品毛利明细及最近逐单毛利流水（仅系统管理员独享）",
)
async def get_finance_summary(
    _: AuthenticatedUser = Depends(require_finance_access),
) -> dict[str, Any]:
    """仅限系统管理员（admin）访问；buyer 与 sales 调用统一返回 HTTP 403。"""
    try:
        return await asyncio.to_thread(
            fetch_finance_summary_sync,
            include_by_product=True,
            include_recent_records=True,
        )
    except (MySQLError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"查询财务毛利汇总失败：{exc}",
        ) from exc
