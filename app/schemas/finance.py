"""系统管理员专属财务毛利与经营现金流汇总响应数据模型（V2.0，含最近逐单毛利流水）。"""

from pydantic import BaseModel, Field


class FinanceProductProfitItem(BaseModel):
    """分商品已实现销售毛利明细条目（按毛利倒序）。"""

    product_id: int = Field(..., description="商品主键 ID")
    sku: str = Field(..., description="商品唯一 SKU 编码")
    product_name: str = Field(..., description="商品名称")
    category: str = Field(..., description="商品分类")
    sold_qty: int = Field(default=0, ge=0, description="累计已实现销售数量（件）")
    total_revenue: float = Field(default=0.0, ge=0.0, description="累计销售收入（人民币元）")
    total_cost: float = Field(default=0.0, ge=0.0, description="累计已售商品进货成本（人民币元）")
    gross_profit: float = Field(default=0.0, description="累计已实现毛利（人民币元）")
    profit_margin: float = Field(default=0.0, description="该商品综合毛利率（%）")


class FinanceProfitRecordItem(BaseModel):
    """单笔已实现销售毛利流水明细（按入账时间倒序）。"""

    order_no: str = Field(..., description="关联已完成销售订单编号")
    sku: str = Field(..., description="商品 SKU 编码")
    product_name: str = Field(..., description="商品名称")
    department_name: str = Field(..., description="成交销售大区名称")
    qty: int = Field(..., ge=0, description="销售成交数量（件）")
    cost_unit_price: float = Field(..., ge=0.0, description="核算采购进货单价（人民币元）")
    sale_unit_price: float = Field(..., ge=0.0, description="实际销售成交单价（人民币元）")
    total_cost: float = Field(..., ge=0.0, description="该单进货总成本（人民币元）")
    total_revenue: float = Field(..., ge=0.0, description="该单销售总收入（人民币元）")
    gross_profit: float = Field(..., description="该单已实现毛利（人民币元）")
    profit_margin: float = Field(..., description="该单销售毛利率（%）")
    created_at: str = Field(..., description="利润核算入账时间")


class FinanceSummaryResponse(BaseModel):
    """管理员专属财务双账汇总响应模型（已实现销售毛利账 + 经营现金流与库存资产账 + 分商品明细 + 最近逐单流水）。"""

    # 一、已实现销售毛利账
    total_sales_revenue: float = Field(..., description="累计已实现销售总收入（人民币元，取自 profit_records）")
    realized_cogs: float = Field(..., description="已售商品进货总成本 COGS（人民币元，取自 profit_records）")
    total_gross_profit: float = Field(..., description="已实现总毛利（人民币元，= total_sales_revenue - realized_cogs）")
    blended_profit_margin: float = Field(..., description="综合毛利率（%，= total_gross_profit / total_sales_revenue * 100）")
    profit_order_count: int = Field(..., ge=0, description="已核算利润订单总数")

    # 二、经营现金流与库存资产账
    total_procurement_cost: float = Field(..., description="累计采购总支出（人民币元，取自 purchase_orders）")
    operating_cashflow_net: float = Field(
        ...,
        description="经营现金流净额（人民币元，= 累计销售总收入 - 累计采购总支出）",
    )
    inventory_asset_value: float = Field(
        ...,
        description="当前在库货值（人民币元，= SUM(products.stock_qty * procurement_catalog.purchase_unit_price)）",
    )

    # 三、分商品毛利明细（按毛利倒序）
    by_product: list[FinanceProductProfitItem] = Field(
        default_factory=list,
        description="按已实现毛利倒序排列的各 SKU 销量、收入、成本、毛利与毛利率明细",
    )

    # 四、最近 20 条真实逐单毛利流水（按 created_at DESC, id DESC）
    recent_profit_records: list[FinanceProfitRecordItem] = Field(
        default_factory=list,
        description="最近 20 条真实逐单毛利流水，供管理员批准销售单后第一时间核对最新入账毛利",
    )
