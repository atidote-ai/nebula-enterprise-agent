"""企业官网门户只读聚合摘要数据模型定义（V0.9 ~ V1.0）。"""

from pydantic import BaseModel, Field


class PortalProductItem(BaseModel):
    """门户展板单个商品与实时库存状态条目。"""

    id: int = Field(..., description="商品主键 ID")
    sku: str = Field(..., description="商品唯一 SKU 编码")
    name: str = Field(..., description="商品名称")
    category: str = Field(..., description="商品分类")
    unit_price: float = Field(..., ge=0.0, description="商品销售单价（人民币元）")
    stock_qty: int = Field(..., ge=0, description="当前可用库存数量（件）")
    safety_stock: int = Field(..., ge=0, description="安全库存预警阈值（件）")
    is_low_stock: bool = Field(default=False, description="是否低于安全库存阈值")
    shortage_qty: int = Field(default=0, ge=0, description="距安全库存缺口数量（件）")
    estimated_restock_amount: float = Field(
        default=0.0,
        ge=0.0,
        description="按安全库存缺口估算的补货金额（人民币元）",
    )


class PortalDemandSummaryItem(BaseModel):
    """紧俏商品及待满足地区需求摘要条目（仅 sales / admin 可见）。"""

    demand_no: str = Field(..., description="地区需求唯一编号")
    department_id: int = Field(..., description="提报部门 ID")
    department_name: str = Field(..., description="提报部门名称")
    product_id: int = Field(..., description="需求商品 ID")
    sku: str = Field(..., description="商品 SKU 编码")
    product_name: str = Field(..., description="商品名称")
    current_stock: int = Field(..., ge=0, description="该商品当前现货库存")
    requested_qty: int = Field(..., ge=0, description="总需求数量")
    fulfilled_qty: int = Field(..., ge=0, description="已配货数量")
    remaining_qty: int = Field(..., ge=0, description="剩余待满足数量")
    quoted_unit_price: float = Field(..., ge=0.0, description="客户意向单价（人民币元）")
    priority: str = Field(..., description="优先级（high / medium / low）")
    status: str = Field(..., description="履约状态（open / partial / fulfilled）")
    is_supply_tight: bool = Field(
        default=False,
        description="该商品所有待满足地区总需求是否大于当前现货库存（供不应求）",
    )
    remark: str | None = Field(default=None, description="业务背景说明")


class PortalOverviewResponse(BaseModel):
    """企业门户首屏实时库存、精选硬件与按角色分级的地区需求只读摘要响应模型。"""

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
    total_products: int = Field(..., ge=0, description="在库管理商品 SKU 总数")
    low_stock_count: int = Field(..., ge=0, description="当前低于安全库存阈值的缺货商品数")
    estimated_restock_total: float = Field(
        default=0.0,
        ge=0.0,
        description="全部缺货商品补齐至安全库存的估算采购总金额（人民币元）",
    )
    low_stock_items: list[PortalProductItem] = Field(
        default_factory=list,
        description="低于安全库存的缺货商品明细列表",
    )
    featured_products: list[PortalProductItem] = Field(
        default_factory=list,
        description="精选核心硬件列表（优先展示笔记本、边缘微服务器、会议一体机及缺货商品）",
    )
    products: list[PortalProductItem] = Field(
        default_factory=list,
        description="全部商品实时库存清单",
    )
    open_demand_count: int | None = Field(
        default=None,
        ge=0,
        description="待满足地区需求条数（仅 sales / admin 返回；buyer 返回 null）",
    )
    total_unfulfilled_qty: int | None = Field(
        default=None,
        ge=0,
        description="全公司待满足地区需求总件数（仅 sales / admin 返回；buyer 返回 null）",
    )
    tight_demand_summary: list[PortalDemandSummaryItem] | None = Field(
        default=None,
        description="待满足与紧俏地区需求摘要明细（仅 sales / admin 返回；buyer 返回 null）",
    )
