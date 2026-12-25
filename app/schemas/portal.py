"""企业官网门户只读聚合摘要数据模型定义（V2.0，四域隔离 + 全量商品与待满足需求前端只读契约）。"""

from typing import Any

from pydantic import BaseModel, Field


class PortalProductItem(BaseModel):
    """门户展板单个商品与实时库存状态条目（兼容 V2.0 既有 products / low_stock_items / featured_products 契约）。"""

    id: int = Field(..., description="商品主键 ID")
    sku: str = Field(..., description="商品唯一 SKU 编码")
    name: str = Field(..., description="商品名称")
    category: str = Field(..., description="商品分类")
    stock_qty: int = Field(..., ge=0, description="当前可用库存数量（件）")
    safety_stock: int = Field(..., ge=0, description="安全库存预警阈值（件）")
    is_low_stock: bool = Field(default=False, description="是否低于安全库存阈值")
    shortage_qty: int = Field(default=0, ge=0, description="距安全库存缺口数量（件）")
    # 以下采购价格与在途补货字段仅向 buyer / admin 展示；sales 返回 null 且绝不查询采购目录
    purchase_unit_price: float | None = Field(
        default=None,
        ge=0.0,
        description="采购进货单价（人民币元，仅 buyer / admin 返回；sales 为 null）",
    )
    supplier_name: str | None = Field(
        default=None,
        description="签约供应商名称（仅 buyer / admin 返回；sales 为 null）",
    )
    lead_time_days: int | None = Field(
        default=None,
        ge=0,
        description="标准采购交付周期天（仅 buyer / admin 返回；sales 为 null）",
    )
    estimated_restock_amount: float | None = Field(
        default=None,
        ge=0.0,
        description="按采购进价与缺口估算的补货成本（仅 buyer / admin 返回；sales 为 null）",
    )
    has_in_flight_restock: bool | None = Field(
        default=None,
        description="当前是否存在在途（draft/pending_approval）采购补货单（仅 buyer / admin 返回）",
    )
    in_flight_restock_ticket_no: str | None = Field(
        default=None,
        description="若存在在途采购补货单，返回在途工单编号（仅 buyer / admin 返回）",
    )


class PortalDemandSummaryItem(BaseModel):
    """待满足地区需求明细条目（仅 sales / admin 可见；buyer 严禁返回）。"""

    demand_no: str = Field(..., description="地区需求唯一编号")
    department_id: int = Field(..., description="提报销售大区 ID")
    department_name: str = Field(..., description="提报销售大区名称")
    region: str = Field(..., description="所属地理区域（华东 / 华南 / 华北 / 西南 / 全国）")
    product_id: int = Field(..., description="需求商品 ID")
    sku: str = Field(..., description="商品 SKU 编码")
    product_name: str = Field(..., description="商品名称")
    current_stock: int = Field(..., ge=0, description="该商品当前现货库存")
    requested_qty: int = Field(..., ge=0, description="总需求数量")
    fulfilled_qty: int = Field(..., ge=0, description="已配货数量")
    remaining_qty: int = Field(..., ge=0, description="剩余待满足数量")
    quoted_unit_price: float = Field(..., ge=0.0, description="客户销售意向单价（人民币元）")
    priority: str = Field(..., description="优先级（high / medium / low）")
    status: str = Field(..., description="履约状态（open / partial / fulfilled）")
    is_supply_tight: bool = Field(
        default=False,
        description="该商品所有待满足地区总需求是否大于当前现货库存（供不应求）",
    )
    has_in_flight_allocation: bool = Field(
        default=False,
        description="该需求单当前是否存在在途（draft/pending_approval）配货申请单",
    )
    in_flight_ticket_no: str | None = Field(
        default=None,
        description="若存在在途销售配货单，返回在途工单编号",
    )
    in_flight_allocation_ticket_no: str | None = Field(
        default=None,
        description="兼容字段：若存在在途销售配货单，返回在途工单编号",
    )
    in_flight_allocated_qty: int = Field(
        default=0,
        ge=0,
        description="该需求单当前在途预占配货数量",
    )
    remark: str | None = Field(default=None, description="业务背景说明")


class PortalFinanceOverview(BaseModel):
    """管理员门户精简版财务毛利概览（仅 admin 返回，buyer / sales 严禁返回）。"""

    total_sales_revenue: float = Field(..., description="累计已实现销售总收入（人民币元）")
    total_gross_profit: float = Field(..., description="已实现总毛利（人民币元）")
    blended_profit_margin: float = Field(..., description="综合毛利率（%）")
    profit_order_count: int = Field(..., ge=0, description="已核算利润订单数")
    total_procurement_cost: float = Field(..., description="累计采购总支出（人民币元）")
    inventory_asset_value: float = Field(..., description="当前在库货值（人民币元）")


class PortalOverviewResponse(BaseModel):
    """企业门户首屏实时库存、全量商品、待满足需求与财务概览只读聚合响应模型。"""

    username: str = Field(..., description="当前登录账号")
    display_name: str = Field(..., description="当前登录用户中文展示名")
    role: str = Field(..., description="当前登录用户的真实 RBAC 角色标识（admin / buyer / sales）")
    can_initiate_restock: bool = Field(
        ...,
        description="当前角色是否具备发起采购补货单权限（仅 buyer 为 True）",
    )
    can_initiate_sales_allocation: bool = Field(
        ...,
        description="当前角色是否具备发起销售配货单权限（仅 sales 为 True）",
    )
    can_review_workflow: bool = Field(
        ...,
        description="当前角色是否具备管理员审批工单权限（仅 admin 为 True）",
    )
    can_view_finance: bool = Field(
        ...,
        description="当前角色是否具备财务毛利查看权限（仅 admin 为 True）",
    )
    total_products: int = Field(..., ge=0, description="在库管理商品 SKU 总数")
    low_stock_count: int = Field(..., ge=0, description="当前低于安全库存阈值的缺货商品数")
    estimated_restock_total: float | None = Field(
        default=None,
        ge=0.0,
        description="全部缺货商品按采购进价估算的补货总成本（仅 buyer / admin 返回；sales 为 null）",
    )
    low_stock_items: list[PortalProductItem] = Field(
        default_factory=list,
        description="低于安全库存的缺货商品明细列表",
    )
    featured_products: list[PortalProductItem] = Field(
        default_factory=list,
        description="精选核心硬件列表",
    )
    products: list[PortalProductItem] = Field(
        default_factory=list,
        description="全部商品实时库存清单（兼容既有字段）",
    )
    all_products: list[dict[str, Any]] = Field(
        default_factory=list,
        description=(
            "全量 10 款商品实时库存列表（按缺货优先排序；"
            "buyer/admin 含 purchase_unit_price、has_in_flight_restock 与 in_flight_ticket_no；"
            "sales 仅含 has_in_flight_allocation 且严禁包含任何采购字段）"
        ),
    )
    open_demand_count: int | None = Field(
        default=None,
        ge=0,
        description="待满足地区需求条数（仅 sales / admin 返回；buyer 为 null）",
    )
    total_unfulfilled_qty: int | None = Field(
        default=None,
        ge=0,
        description="全公司待满足地区需求总件数（仅 sales / admin 返回；buyer 为 null）",
    )
    tight_demand_summary: list[PortalDemandSummaryItem] | None = Field(
        default=None,
        description="待满足与紧俏地区需求摘要明细（仅 sales / admin 返回；buyer 为 null）",
    )
    open_demands: list[PortalDemandSummaryItem] | None = Field(
        default=None,
        description="全部 status IN ('open','partial') 待满足地区需求完整列表（仅 sales / admin 返回；buyer 响应中不出现该键）",
    )
    pending_ticket_count: int | None = Field(
        default=None,
        ge=0,
        description="待管理员审批工单总数（仅 admin 返回；buyer / sales 为 null）",
    )
    finance_summary: PortalFinanceOverview | None = Field(
        default=None,
        description="精简版财务毛利概览（仅 admin 独享；buyer / sales 为 null）",
    )
