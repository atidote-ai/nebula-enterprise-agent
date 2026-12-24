"""Human-in-the-Loop 受控审批工单接口的数据模型定义（V0.8）。"""

from typing import Any

from pydantic import BaseModel, Field


class WorkflowTicketItem(BaseModel):
    """单张受控审批工单完整信息模型。"""

    id: int = Field(..., description="审批工单自增主键 ID")
    ticket_no: str = Field(..., description="审批工单唯一编号（如 AP-20261224-XXXX）")
    ticket_type: str = Field(
        ...,
        description="审批单类型（leave 请假 / attendance_fix 外勤补卡 / restock 缺货补货）",
    )
    applicant_role: str = Field(..., description="申请发起角色（admin / east_manager / staff）")
    session_id: str = Field(..., description="发起草稿所属对话会话标识")
    title: str = Field(..., description="审批单标题")
    summary: str = Field(..., description="审批单核心业务摘要")
    payload: dict[str, Any] = Field(default_factory=dict, description="结构化业务参数 JSON 对象")
    approver_role: str = Field(..., description="依据企业制度推导的应审批人角色")
    status: str = Field(
        ...,
        description="工单状态（draft / pending_approval / approved / rejected / cancelled）",
    )
    reviewer_role: str | None = Field(default=None, description="实际执行审批处理的角色（admin）")
    reviewer_comment: str | None = Field(default=None, description="审批意见或驳回说明")
    created_at: str = Field(..., description="草稿创建时间")
    updated_at: str = Field(..., description="状态最后更新时间")


class WorkflowTicketListResponse(BaseModel):
    """审批工单列表分页筛选响应模型。"""

    total: int = Field(..., ge=0, description="当前角色可见范围内符合筛选条件的工单总数")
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
        description="审批动作：'approve'（批准）或 'reject'（驳回）",
        examples=["approve"],
    )
    comment: str | None = Field(
        default=None,
        max_length=512,
        description="可选的审批处理意见或驳回原因",
        examples=["缺货明细与安全库存核对无误，同意采购补货"],
    )
