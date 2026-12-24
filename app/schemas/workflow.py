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
