"""Human-in-the-Loop 受控审批工单接口的数据模型定义（V0.8 ~ V1.0）。"""

from typing import Any

from pydantic import BaseModel, Field


class WorkflowTicketItem(BaseModel):
    """单张受控审批工单完整信息模型。"""

    id: int = Field(..., description="审批工单自增主键 ID")
    ticket_no: str = Field(..., description="审批工单唯一编号（如 AP-20261224-XXXX）")
    ticket_type: str = Field(
        ...,
        description="审批单类型（restock 采购补货 / sales_allocation 销售配货 / leave 员工请假）",
    )
    applicant_username: str = Field(..., description="申请发起人登录账号（如 buyer / sales）")
    applicant_role: str = Field(..., description="申请发起角色（admin / buyer / sales）")
    session_id: str = Field(..., description="发起草稿所属对话会话标识")
    title: str = Field(..., description="审批单标题")
    summary: str = Field(..., description="审批单核心业务摘要")
    payload: dict[str, Any] = Field(default_factory=dict, description="结构化业务参数 JSON 对象")
    approver_role: str = Field(..., description="依据企业制度推导的应审批人角色")
    status: str = Field(
        ...,
        description="工单状态（draft / pending_approval / approved / rejected / cancelled）",
    )
    reviewer_username: str | None = Field(default=None, description="实际执行审批处理的管理员账号")
    reviewer_role: str | None = Field(default=None, description="实际执行审批处理的角色（admin）")
    reviewer_comment: str | None = Field(default=None, description="审批意见或驳回说明")
    execution_result: dict[str, Any] | None = Field(
        default=None,
        description="管理员批准后实际执行的事务变更明细（库存前后对比、需求更新状态及生成订单号等）",
    )
    created_at: str = Field(..., description="草稿创建时间")
    updated_at: str = Field(..., description="状态最后更新时间")


class WorkflowTicketListResponse(BaseModel):
    """审批工单列表分页筛选响应模型。"""

    total: int = Field(..., ge=0, description="当前账号可见范围内符合筛选条件的工单总数")
    limit: int = Field(..., ge=1, description="本次分页返回上限")
    offset: int = Field(..., ge=0, description="本次分页偏移量")
    items: list[WorkflowTicketItem] = Field(
        default_factory=list,
        description="按 created_at 倒序排列的审批工单列表",
    )


class WorkflowReviewRequest(BaseModel):
    """管理员审批决策请求体。"""

    decision: str = Field(
        ...,
        min_length=1,
        description="审批动作：'approve'（批准并执行事务改库）或 'reject'（驳回且不改动业务表）",
        examples=["approve"],
    )
    comment: str | None = Field(
        default=None,
        max_length=512,
        description="可选的审批处理意见或驳回原因",
        examples=["明细核对无误，批准执行入库/配货"],
    )


class WorkflowDraftRestockItemInput(BaseModel):
    """采购补货草稿明细修改入参（仅接收 SKU 与数量，忽略前端传入的任何单价或金额字段）。"""

    sku: str = Field(..., description="原草稿已包含的商品 SKU 编码")
    restock_qty: int = Field(..., description="修改后的采购补货数量（由后端校验 1～200 台红线）")


class WorkflowDraftAllocationItemInput(BaseModel):
    """销售配货草稿明细修改入参（仅接收需求单号与配货数量，忽略前端传入的任何单价或金额字段）。"""

    demand_no: str = Field(..., description="原草稿已包含的地区需求单编号")
    allocate_qty: int = Field(..., description="修改后的拟配货数量（由后端校验 >= 1 及在途预占防超卖）")


class WorkflowDraftUpdateRequest(BaseModel):
    """申请人修改待确认草稿（status='draft'）业务参数请求体。

    安全约束：
    - 不接收单价、总金额、审批人、工单类型或请假天数，所有派生金额、天数与审查级别均由后端重新查库核算；
    - 采购补货（restock）使用 `items`；
    - 销售配货（sales_allocation）支持 `allocations` 或 `items`；
    - 员工请假（leave）支持 `leave_type`、`start_date`、`end_date`、`reason`。
    """

    items: list[WorkflowDraftRestockItemInput | WorkflowDraftAllocationItemInput] | None = Field(
        default=None,
        description="修改后的采购补货明细（sku + restock_qty）或销售配货明细（demand_no + allocate_qty）",
    )
    allocations: list[WorkflowDraftAllocationItemInput] | None = Field(
        default=None,
        description="修改后的销售配货明细（demand_no + allocate_qty，与 items 等价兼容）",
    )
    leave_type: str | None = Field(
        default=None,
        description="修改后的假期类型（年假 / 病假 / 事假 / 婚假 / 丧假 / 调休假等，仅 leave 草稿有效）",
    )
    start_date: str | None = Field(
        default=None,
        description="修改后的请假开始日期（YYYY-MM-DD，仅 leave 草稿有效）",
    )
    end_date: str | None = Field(
        default=None,
        description="修改后的请假结束日期（YYYY-MM-DD，仅 leave 草稿有效）",
    )
    reason: str | None = Field(
        default=None,
        description="修改后的请假事由（仅 leave 草稿有效）",
    )
