"""全链路审计日志查询与监控看板聚合指标 API 路由模块（V0.7，仅管理员可访问）。"""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.core.auth import AuthenticatedUser, require_audit_access
from app.core.rbac import ROLES
from app.schemas.audit import AuditLogListResponse, AuditMetricsResponse
from app.services.audit_service import (
    KNOWN_ROUTES,
    AuditServiceError,
    get_audit_metrics,
    query_audit_logs,
)

router = APIRouter(prefix="/api/v1/audit", tags=["审计监控"])


@router.get(
    "/logs",
    response_model=AuditLogListResponse,
    status_code=status.HTTP_200_OK,
    summary="分页与多条件查询全链路审计日志（仅管理员）",
)
async def list_audit_logs(
    limit: int = Query(default=20, ge=1, le=200, description="单页返回条数（1~200）"),
    offset: int = Query(default=0, ge=0, description="分页偏移量"),
    user_role: str | None = Query(
        default=None,
        description="按角色筛选（admin / buyer / sales）",
    ),
    route: str | None = Query(
        default=None,
        description="按实际路由筛选（chat / rag / sql / hybrid / action）",
    ),
    is_blocked: bool | None = Query(
        default=None,
        description="按是否命中安全/权限拦截筛选（true / false）",
    ),
    _: AuthenticatedUser = Depends(require_audit_access),
) -> dict[str, Any]:
    """返回按创建时间倒序排列的审计日志明细列表与命中总数。"""
    normalized_role = user_role.strip().lower() if isinstance(user_role, str) and user_role.strip() else None
    if normalized_role is not None and normalized_role not in ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"非法的 user_role 筛选值：{user_role!r}（仅支持：{', '.join(ROLES.keys())}）",
        )

    normalized_route = route.strip().lower() if isinstance(route, str) and route.strip() else None
    if normalized_route is not None and normalized_route not in KNOWN_ROUTES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"非法的 route 筛选值：{route!r}（仅支持：{', '.join(KNOWN_ROUTES)}）",
        )

    try:
        total, items = await asyncio.to_thread(
            query_audit_logs,
            limit=limit,
            offset=offset,
            user_role=normalized_role,
            route=normalized_route,
            is_blocked=is_blocked,
        )
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "items": items,
    }


@router.get(
    "/metrics",
    response_model=AuditMetricsResponse,
    status_code=status.HTTP_200_OK,
    summary="获取企业级问答耗时、Token 与路由/角色监控聚合指标（仅管理员）",
)
async def fetch_audit_metrics(
    _: AuthenticatedUser = Depends(require_audit_access),
) -> dict[str, Any]:
    """返回累计请求数、拦截数、SQL 重试次数、平均耗时、Token 消耗及路由/角色分布。"""
    try:
        return await asyncio.to_thread(get_audit_metrics)
    except AuditServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
