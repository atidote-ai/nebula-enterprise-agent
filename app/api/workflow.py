"""Human-in-the-Loop 受控审批工单全生命周期 API 路由模块（V0.8）。

提供：
1. GET  /api/v1/workflows/tickets                     : 按角色可见范围查询审批单列表（支持 status / ticket_type 筛选）；
2. GET  /api/v1/workflows/tickets/{ticket_no}         : 查看单条审批单详情（越权返回 403）；
3. POST /api/v1/workflows/tickets/{ticket_no}/confirm : 人工二次确认提交（draft -> pending_approval）；
4. POST /api/v1/workflows/tickets/{ticket_no}/cancel  : 撤销审批单（draft / pending_approval -> cancelled）；
5. POST /api/v1/workflows/tickets/{ticket_no}/review  : 管理员审批处理（pending_approval -> approved / rejected，非 admin 返回 403）。
"""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.rbac import RoleProfile, get_current_role
from app.schemas.workflow import (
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
    summary="查询受控审批工单列表（按角色范围隔离，支持状态与类型筛选）",
)
async def list_workflow_tickets(
    ticket_status: str | None = Query(
        default=None,
        alias="status",
        description="按审批单状态筛选（draft / pending_approval / approved / rejected / cancelled）",
    ),
    ticket_type: str | None = Query(
        default=None,
        description="按审批单类型筛选（leave / attendance_fix / restock）",
    ),
    limit: int = Query(default=50, ge=1, le=200, description="单页返回条数（1~200）"),
    offset: int = Query(default=0, ge=0, description="分页偏移量"),
    role: RoleProfile = Depends(get_current_role),
) -> dict[str, Any]:
    """按 created_at 倒序返回审批单列表：admin 可见全量，east_manager 与 staff 仅可见本人角色提交的工单。"""
    try:
        total, items = await asyncio.to_thread(
            list_tickets,
            current_role=role,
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
    role: RoleProfile = Depends(get_current_role),
) -> dict[str, Any]:
    """查看指定 ticket_no 的完整审批单信息，严格校验角色可见范围。"""
    try:
        return await asyncio.to_thread(
            get_ticket_detail,
            ticket_no=ticket_no,
            current_role=role,
        )
    except (WorkflowNotFoundError, WorkflowPermissionError, WorkflowServiceError) as exc:
        _raise_http_for_workflow_error(exc)


@router.post(
    "/tickets/{ticket_no}/confirm",
    response_model=WorkflowTicketItem,
    status_code=status.HTTP_200_OK,
    summary="人工二次确认提交审批单（draft -> pending_approval）",
)
async def confirm_workflow_ticket(
    ticket_no: str,
    role: RoleProfile = Depends(get_current_role),
) -> dict[str, Any]:
    """仅允许发起角色本人或 admin 将 draft 草稿确认为 pending_approval 待审批状态。"""
    try:
        return await asyncio.to_thread(
            confirm_ticket,
            ticket_no=ticket_no,
            current_role=role,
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
    role: RoleProfile = Depends(get_current_role),
) -> dict[str, Any]:
    """仅允许发起角色本人或 admin 将处于草稿或待审批状态的工单撤销为 cancelled。"""
    try:
        return await asyncio.to_thread(
            cancel_ticket,
            ticket_no=ticket_no,
            current_role=role,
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
    summary="管理员审批处理工单（pending_approval -> approved / rejected，仅限 admin）",
)
async def review_workflow_ticket(
    ticket_no: str,
    body: WorkflowReviewRequest,
    role: RoleProfile = Depends(get_current_role),
) -> dict[str, Any]:
    """仅允许 admin 对已确认待审批（pending_approval）的工单做出批准或驳回决策，其他角色统一返回 403。"""
    try:
        return await asyncio.to_thread(
            review_ticket,
            ticket_no=ticket_no,
            current_role=role,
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
