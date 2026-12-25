"""真实账号密码认证与 JWT Bearer Token 全局鉴权核心模块（V1.0）。

安全设计：
1. 密码哈希完全基于 Python 标准库 `hashlib.pbkdf2_hmac("sha256", ...)` + 16 字节随机盐 + 常量时间比对，
   严禁明文存储，彻底规避 Windows 下 passlib/bcrypt 兼容性问题；
2. JWT 采用标准 RFC 7519 HS256（HMAC-SHA256）签发与校验，零原生编译依赖；
3. 通过最小权限账号 `ai_workflow`（仅具备 `users` 表 SELECT 权限）读取账号并核验启用状态；
4. 所有业务接口统一经 FastAPI 依赖项 `get_current_user` 校验 `Authorization: Bearer <token>`，
   未携带或无效/过期返回 HTTP 401，权限不足统一返回 HTTP 403。
"""

import asyncio
import base64
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
import time
from typing import Any

from fastapi import Depends, Header, HTTPException, status
from pymysql.connections import Connection
from pymysql.err import MySQLError

from app.core.config import settings
from app.core.rbac import ROLES, RoleProfile

PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 200_000
PBKDF2_PREFIX = "pbkdf2_sha256"


class AuthServiceError(Exception):
    """认证底层数据库连接或查询异常。"""


@dataclass(frozen=True)
class AuthenticatedUser:
    """经过真实 JWT 与数据库核验的当前登录用户上下文对象。"""

    id: int
    username: str
    display_name: str
    role: str
    role_profile: RoleProfile

    def to_public_dict(self) -> dict[str, Any]:
        """序列化为面向登录接口与 /auth/me 的公开用户结构。"""
        return {
            "username": self.username,
            "display_name": self.display_name,
            "role": self.role,
            "role_label": self.role_profile.display_name,
            "data_scope": self.role_profile.data_scope,
            "allowed_tables": sorted(self.role_profile.allowed_tables),
            "allowed_ticket_types": sorted(self.role_profile.allowed_ticket_types),
            "permissions": self.role_profile.permissions_dict(),
        }


def hash_password(plain_password: str, *, iterations: int = PBKDF2_ITERATIONS) -> str:
    """使用 PBKDF2-HMAC-SHA256 与 16 字节随机盐生成不可逆密码哈希字符串。"""
    if not isinstance(plain_password, str) or not plain_password:
        raise ValueError("密码不能为空")
    salt = os.urandom(16)
    derived = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        plain_password.encode("utf-8"),
        salt,
        iterations,
    )
    return f"{PBKDF2_PREFIX}${iterations}${salt.hex()}${derived.hex()}"


def verify_password(plain_password: str, stored_hash: str) -> bool:
    """使用常量时间比对校验明文密码与 PBKDF2-HMAC-SHA256 哈希是否匹配。"""
    if not isinstance(plain_password, str) or not plain_password:
        return False
    if not isinstance(stored_hash, str) or not stored_hash:
        return False

    parts = stored_hash.split("$")
    if len(parts) != 4 or parts[0] != PBKDF2_PREFIX:
        return False

    try:
        iterations = int(parts[1])
        if iterations <= 0:
            return False
        salt = bytes.fromhex(parts[2])
        expected_dk = bytes.fromhex(parts[3])
    except (ValueError, TypeError):
        return False

    computed_dk = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        plain_password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(computed_dk, expected_dk)


def _b64url_encode(data: bytes) -> str:
    """执行无填充 Base64URL 编码（RFC 7515）。"""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(segment: str) -> bytes:
    """执行 Base64URL 解码，自动补齐等号填充。"""
    padding = "=" * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode("ascii"))


def create_access_token(
    *,
    username: str,
    role: str,
    display_name: str,
    expire_minutes: int | None = None,
) -> str:
    """签发标准 HS256 JWT 访问令牌。"""
    now_ts = int(time.time())
    ttl_minutes = (
        expire_minutes
        if expire_minutes is not None and expire_minutes > 0
        else settings.jwt_expire_minutes
    )
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {
        "sub": username,
        "role": role,
        "display_name": display_name,
        "iat": now_ts,
        "exp": now_ts + ttl_minutes * 60,
    }
    header_b64 = _b64url_encode(
        json.dumps(header, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    payload_b64 = _b64url_encode(
        json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    )
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    signature = hmac.new(
        settings.jwt_secret_key.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    return f"{header_b64}.{payload_b64}.{_b64url_encode(signature)}"


def decode_access_token(token: str) -> dict[str, Any]:
    """校验 HS256 签名与有效期，合法时返回 payload 字典，否则抛出 ValueError。"""
    if not isinstance(token, str) or not token.strip():
        raise ValueError("Token 不能为空")

    parts = token.strip().split(".")
    if len(parts) != 3:
        raise ValueError("Token 结构非法")

    header_b64, payload_b64, sig_b64 = parts
    signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
    expected_sig = hmac.new(
        settings.jwt_secret_key.encode("utf-8"),
        signing_input,
        hashlib.sha256,
    ).digest()
    expected_sig_b64 = _b64url_encode(expected_sig)

    if not hmac.compare_digest(sig_b64, expected_sig_b64):
        raise ValueError("Token 签名校验失败")

    try:
        header = json.loads(_b64url_decode(header_b64).decode("utf-8"))
        payload = json.loads(_b64url_decode(payload_b64).decode("utf-8"))
    except Exception as exc:
        raise ValueError("Token 载荷解码失败") from exc

    if not isinstance(header, dict) or header.get("alg") != "HS256":
        raise ValueError("不支持的 Token 签名算法")
    if not isinstance(payload, dict):
        raise ValueError("Token 载荷格式非法")

    exp = payload.get("exp")
    if not isinstance(exp, (int, float)) or int(time.time()) >= int(exp):
        raise ValueError("Token 已过期")

    sub = payload.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise ValueError("Token 缺少有效用户标识")

    return payload


def get_user_by_username(username: str) -> dict[str, Any] | None:
    """使用 ai_workflow 账号按用户名只读查询 users 表记录。"""
    from app.db.mysql_client import get_workflow_mysql_connection

    cleaned = (username or "").strip()
    if not cleaned:
        return None

    conn: Connection | None = None
    try:
        conn = get_workflow_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, username, password_hash, role, display_name, is_active
                FROM users
                WHERE username = %s
                LIMIT 1
                """,
                (cleaned,),
            )
            return cursor.fetchone()
    except (MySQLError, OSError) as exc:
        raise AuthServiceError(f"查询用户账号失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def _build_authenticated_user(row: dict[str, Any]) -> AuthenticatedUser | None:
    """将数据库用户行转换为 AuthenticatedUser（停用或角色非法时返回 None）。"""
    if not row or not bool(row.get("is_active", 0)):
        return None
    role_key = str(row.get("role") or "").strip().lower()
    profile = ROLES.get(role_key)
    if profile is None:
        return None
    return AuthenticatedUser(
        id=int(row["id"]),
        username=str(row["username"]),
        display_name=str(row["display_name"]),
        role=role_key,
        role_profile=profile,
    )


def authenticate_user(username: str, password: str) -> AuthenticatedUser | None:
    """校验用户名与明文密码，成功返回 AuthenticatedUser，失败返回 None。"""
    row = get_user_by_username(username)
    if not row:
        return None
    if not bool(row.get("is_active", 0)):
        return None
    if not verify_password(password, str(row.get("password_hash") or "")):
        return None
    return _build_authenticated_user(row)


def _unauthorized(detail: str) -> HTTPException:
    """构造标准 HTTP 401 认证失败异常。"""
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


async def get_current_user(
    authorization: str | None = Header(default=None, alias="Authorization"),
) -> AuthenticatedUser:
    """FastAPI 全局鉴权依赖：解析并核验 Authorization: Bearer <token>，未登录或失效返回 401。"""
    if not authorization or not isinstance(authorization, str):
        raise _unauthorized("未登录或缺少有效的认证凭据，请先登录")

    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise _unauthorized("认证请求头格式无效，需携带 Authorization: Bearer <token>")

    token = parts[1].strip()
    try:
        payload = decode_access_token(token)
    except ValueError as exc:
        raise _unauthorized(f"登录凭据无效或已过期：{exc}") from exc

    username = str(payload["sub"]).strip()
    try:
        row = await asyncio.to_thread(get_user_by_username, username)
    except AuthServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    user = _build_authenticated_user(row) if row else None
    if user is None:
        raise _unauthorized("账号不存在、已停用或角色配置无效，请重新登录")

    # 校验令牌内角色声明与数据库真实角色一致，防止角色变更后旧令牌继续沿用旧权限
    token_role = str(payload.get("role") or "").strip().lower()
    if token_role and token_role != user.role:
        raise _unauthorized("账号权限已变更，请重新登录")

    return user


def require_knowledge_upload(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """FastAPI 依赖：校验知识库上传权限（仅 admin，其他角色返回 403）。"""
    if not current_user.role_profile.can_upload_knowledge:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{current_user.role_profile.display_name}（{current_user.role}）」无权上传企业知识库文档",
        )
    return current_user


def require_knowledge_delete(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """FastAPI 依赖：校验知识库删除权限（仅 admin，其他角色返回 403）。"""
    if not current_user.role_profile.can_delete_knowledge:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{current_user.role_profile.display_name}（{current_user.role}）」无权删除企业知识库文档",
        )
    return current_user


def require_audit_access(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """FastAPI 依赖：校验全链路审计与监控看板访问权限（仅 admin，其他角色返回 403）。"""
    if not current_user.role_profile.can_view_audit:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{current_user.role_profile.display_name}（{current_user.role}）」无权访问审计日志与监控指标，仅系统管理员可查看",
        )
    return current_user


def require_workflow_review(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """FastAPI 依赖：校验审批工单批准/驳回权限（仅 admin，其他角色返回 403）。"""
    if not current_user.role_profile.can_review_workflow:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{current_user.role_profile.display_name}（{current_user.role}）」无权审批工单，仅系统管理员可操作",
        )
    return current_user


def require_finance_access(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> AuthenticatedUser:
    """FastAPI 依赖：校验财务毛利与经营现金流汇总访问权限（仅 admin 独享，buyer / sales 一律返回 403）。"""
    if not current_user.role_profile.can_view_finance:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{current_user.role_profile.display_name}（{current_user.role}）」无权查看企业财务毛利与经营现金流数据，仅系统管理员独享",
        )
    return current_user
