"""Human-in-the-Loop 受控审批工单全生命周期 API 路由模块（V2.0，全局强制 Bearer Token 鉴权 + 利润出参脱敏）。

提供：
1. GET   /api/v1/workflows/tickets                     : 按登录账号可见范围查询审批单列表（非 admin 严禁泄露进价/利润）；
2. GET   /api/v1/workflows/tickets/{ticket_no}         : 查看单条审批单详情（越权返回 403，非 admin 脱敏）；
3. PATCH /api/v1/workflows/tickets/{ticket_no}         : 申请人修改待确认草稿参数（仅本人 + 仅 draft + 后端确定性重算与红线校验）；
4. POST  /api/v1/workflows/tickets/{ticket_no}/confirm : 人工二次确认提交（draft -> pending_approval，触发二次防重/防超卖门）；
5. POST  /api/v1/workflows/tickets/{ticket_no}/cancel  : 撤销审批单（draft / pending_approval -> cancelled）；
6. POST  /api/v1/workflows/tickets/{ticket_no}/review  : 管理员审批处理（批准时执行原子 MySQL 事务改库与利润入账，非 admin 返回 403）。
"""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.auth import AuthenticatedUser, get_current_user, require_workflow_review
from app.schemas.workflow import (
    WorkflowDraftUpdateRequest,
    WorkflowReviewRequest,
    WorkflowTicketItem,
    WorkflowTicketListResponse,
)
from app.services.workflow_service import (
    WorkflowNotFoundError,
    WorkflowPermissionError,
    WorkflowServiceError,
    WorkflowStateError,
    cancel_ticket,
    confirm_ticket,
    get_ticket_detail,
    list_tickets,
    review_ticket,
    update_draft_ticket,
)

router = APIRouter(prefix="/api/v1/workflows", tags=["受控审批流"])


def _raise_http_for_workflow_error(exc: Exception) -> None:
    """将工作流服务层领域异常统一映射为规范的 HTTP 状态码（400 / 403 / 404 / 503）。"""
    if isinstance(exc, WorkflowPermissionError):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    if isinstance(exc, WorkflowNotFoundError):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    if isinstance(exc, WorkflowStateError):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail=str(exc),
    ) from exc


@router.get(
    "/tickets",
    response_model=WorkflowTicketListResponse,
    status_code=status.HTTP_200_OK,
    summary="查询受控审批工单列表（按登录账号范围隔离，支持状态与类型筛选）",
)
async def list_workflow_tickets(
    ticket_status: str | None = Query(
        default=None,
        alias="status",
        description="按审批单状态筛选（draft / pending_approval / approved / rejected / cancelled）",
    ),
    ticket_type: str | None = Query(
        default=None,
        description="按审批单类型筛选（restock / sales_allocation / leave）",
    ),
    limit: int = Query(default=50, ge=1, le=200, description="单页返回条数（1~200）"),
    offset: int = Query(default=0, ge=0, description="分页偏移量"),
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """按 created_at 倒序返回审批单列表：admin 可见全量，buyer 与 sales 仅可见本人账号提交的工单。"""
    try:
        total, items = await asyncio.to_thread(
            list_tickets,
            current_user=current_user,
            status_filter=ticket_status,
            ticket_type_filter=ticket_type,
            limit=limit,
            offset=offset,
        )
    except (WorkflowStateError, WorkflowServiceError) as exc:
        _raise_http_for_workflow_error(exc)

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


@router.get(
    "/tickets/{ticket_no}",
    response_model=WorkflowTicketItem,
    status_code=status.HTTP_200_OK,
    summary="查看单条审批工单详情（越权返回 403）",
)
async def get_workflow_ticket(
    ticket_no: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """查看指定 ticket_no 的完整审批单信息，严格校验登录账号可见范围。"""
    try:
        return await asyncio.to_thread(
            get_ticket_detail,
            ticket_no=ticket_no,
            current_user=current_user,
        )
    except (WorkflowNotFoundError, WorkflowPermissionError, WorkflowServiceError) as exc:
        _raise_http_for_workflow_error(exc)


@router.patch(
    "/tickets/{ticket_no}",
    response_model=WorkflowTicketItem,
    status_code=status.HTTP_200_OK,
    summary="申请人修改待确认草稿参数（仅限本人且 status='draft'，后端确定性重算金额/天数与红线校验）",
)
async def update_workflow_draft_ticket(
    ticket_no: str,
    body: WorkflowDraftUpdateRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """允许发起人修改本人待确认草稿（draft）参数；非本人返回 403，非 draft 状态或违反防重/防超卖/数量/日期红线返回 400。"""
    serialized_items = (
        [item.model_dump() for item in body.items] if body.items is not None else None
    )
    serialized_allocations = (
        [item.model_dump() for item in body.allocations]
        if body.allocations is not None
        else None
    )
    try:
        return await asyncio.to_thread(
            update_draft_ticket,
            ticket_no=ticket_no,
            current_user=current_user,
            items=serialized_items,
            allocations=serialized_allocations,
            leave_type=body.leave_type,
            start_date=body.start_date,
            end_date=body.end_date,
            reason=body.reason,
        )
    except (
        WorkflowNotFoundError,
        WorkflowPermissionError,
        WorkflowStateError,
        WorkflowServiceError,
    ) as exc:
        _raise_http_for_workflow_error(exc)


@router.post(
    "/tickets/{ticket_no}/confirm",
    response_model=WorkflowTicketItem,
    status_code=status.HTTP_200_OK,
    summary="人工二次确认提交审批单（draft -> pending_approval）",
)
async def confirm_workflow_ticket(
    ticket_no: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """仅允许发起账号本人或 admin 将 draft 草稿确认为 pending_approval 待审批状态。"""
    try:
        return await asyncio.to_thread(
            confirm_ticket,
            ticket_no=ticket_no,
            current_user=current_user,
        )
    except (
        WorkflowNotFoundError,
        WorkflowPermissionError,
        WorkflowStateError,
        WorkflowServiceError,
    ) as exc:
        _raise_http_for_workflow_error(exc)


@router.post(
    "/tickets/{ticket_no}/cancel",
    response_model=WorkflowTicketItem,
    status_code=status.HTTP_200_OK,
    summary="撤销审批单（draft 或 pending_approval -> cancelled）",
)
async def cancel_workflow_ticket(
    ticket_no: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """仅允许发起账号本人或 admin 将处于草稿或待审批状态的工单撤销为 cancelled。"""
    try:
        return await asyncio.to_thread(
            cancel_ticket,
            ticket_no=ticket_no,
            current_user=current_user,
        )
    except (
        WorkflowNotFoundError,
        WorkflowPermissionError,
        WorkflowStateError,
        WorkflowServiceError,
    ) as exc:
        _raise_http_for_workflow_error(exc)


@router.post(
    "/tickets/{ticket_no}/review",
    response_model=WorkflowTicketItem,
    status_code=status.HTTP_200_OK,
    summary="管理员审批处理工单（批准时在同一事务内行锁改库，仅限 admin）",
)
async def review_workflow_ticket(
    ticket_no: str,
    body: WorkflowReviewRequest,
    current_user: AuthenticatedUser = Depends(require_workflow_review),
) -> dict[str, Any]:
    """仅允许 admin 对待审批（pending_approval）工单执行批准或驳回；批准时触发真实业务表事务变更，非 admin 返回 403。"""
    try:
        return await asyncio.to_thread(
            review_ticket,
            ticket_no=ticket_no,
            current_user=current_user,
            decision=body.decision,
            comment=body.comment,
        )
    except (
        WorkflowNotFoundError,
        WorkflowPermissionError,
        WorkflowStateError,
        WorkflowServiceError,
    ) as exc:
        _raise_http_for_workflow_error(exc)
