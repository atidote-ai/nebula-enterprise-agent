"""真实账号密码登录与 JWT 会话认证 API 路由模块（V1.0）。

提供：
1. POST /api/v1/auth/login  : 校验用户名与 PBKDF2 哈希密码，签发 HS256 JWT Bearer Token；
2. GET  /api/v1/auth/me     : 校验 Authorization: Bearer <token>，返回当前真实登录用户信息与权限矩阵；
3. POST /api/v1/auth/logout : 校验登录后返回退出确认，供前端清理本地凭据与会话态。
"""

import asyncio
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field

from app.core.auth import (
    AuthServiceError,
    AuthenticatedUser,
    authenticate_user,
    create_access_token,
    get_current_user,
)
from app.core.config import settings

router = APIRouter(prefix="/api/v1/auth", tags=["身份认证"])


class LoginRequest(BaseModel):
    """账号密码登录请求体。"""

    username: str = Field(..., min_length=1, max_length=64, description="企业登录账号（admin / buyer / sales）")
    password: str = Field(..., min_length=1, max_length=128, description="登录密码")


class AuthUserInfo(BaseModel):
    """当前登录用户的公开身份与权限信息。"""

    username: str = Field(..., description="登录账号")
    display_name: str = Field(..., description="用户中文展示名称")
    role: str = Field(..., description="角色标识（admin / buyer / sales）")
    role_label: str = Field(..., description="角色中文名称")
    data_scope: str = Field(..., description="业务数据库访问权限范围说明")
    allowed_tables: list[str] = Field(default_factory=list, description="允许查询的业务表白名单")
    allowed_ticket_types: list[str] = Field(default_factory=list, description="允许发起的审批工单类型")
    permissions: dict[str, bool] = Field(default_factory=dict, description="功能权限布尔矩阵")


class LoginResponse(BaseModel):
    """登录成功响应体（包含 JWT Token 与用户信息）。"""

    access_token: str = Field(..., description="JWT 访问令牌（后续请求置于 Authorization: Bearer <token>）")
    token_type: str = Field(default="bearer", description="令牌类型（固定为 bearer）")
    expires_in: int = Field(..., ge=60, description="令牌有效时长（秒）")
    user: AuthUserInfo = Field(..., description="当前登录用户身份与权限信息")


class LogoutResponse(BaseModel):
    """退出登录确认响应体。"""

    logged_out: bool = Field(default=True, description="是否已确认退出")
    username: str = Field(..., description="退出的登录账号")
    message: str = Field(..., description="退出确认中文提示")


@router.post(
    "/login",
    response_model=LoginResponse,
    status_code=status.HTTP_200_OK,
    summary="企业账号密码登录并获取 JWT Bearer Token",
)
async def login(request: LoginRequest) -> dict[str, Any]:
    """核验 users 表 PBKDF2 加盐密码哈希，失败返回 401，成功签发 JWT Token 与用户信息。"""
    username = request.username.strip()
    password = request.password
    if not username or not password:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="账号或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    try:
        user = await asyncio.to_thread(authenticate_user, username, password)
    except AuthServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"认证服务暂不可用：{exc}",
        ) from exc

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="账号或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )

    token = create_access_token(
        username=user.username,
        role=user.role,
        display_name=user.display_name,
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expires_in": settings.jwt_expire_minutes * 60,
        "user": user.to_public_dict(),
    }


@router.get(
    "/me",
    response_model=AuthUserInfo,
    status_code=status.HTTP_200_OK,
    summary="校验当前登录令牌并返回登录用户信息",
)
async def get_me(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """解析 Authorization: Bearer <token> 并返回当前真实登录用户的身份与权限矩阵。"""
    return current_user.to_public_dict()


@router.post(
    "/logout",
    response_model=LogoutResponse,
    status_code=status.HTTP_200_OK,
    summary="退出当前账号登录",
)
async def logout(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """返回退出确认消息，供前端清除本地保存的 JWT 令牌与会话缓存。"""
    return {
        "logged_out": True,
        "username": current_user.username,
        "message": f"账号 {current_user.username} 已安全退出登录",
    }
