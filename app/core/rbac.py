"""企业级 RBAC 角色权限与数据范围上下文模块（V0.7）。

定义 3 个企业内置角色（admin / east_manager / staff），统一处理：
1. 轻量化身份解析（支持请求头 X-User-Role 与请求体 user_role，均未传时默认 admin 保证零回归，
   传入未定义角色时统一返回 HTTP 400）；
2. 接口级功能鉴权依赖（知识库上传、知识库删除、审计与监控查看，越权统一返回 HTTP 403）；
3. 数据级权限策略描述（表白名单 allowed_tables 与部门行级范围 department_scope）。
"""

from dataclasses import dataclass
from typing import Any

from fastapi import Depends, Header, HTTPException, status

DEFAULT_ROLE = "admin"


@dataclass(frozen=True)
class RoleProfile:
    """单个企业角色的权限与数据访问范围配置（不可变对象）。"""

    role: str
    display_name: str
    description: str
    data_scope: str
    allowed_tables: frozenset[str]
    department_scope: str | None = None
    can_upload_knowledge: bool = False
    can_delete_knowledge: bool = False
    can_view_audit: bool = False

    def to_public_dict(self) -> dict[str, Any]:
        """序列化为面向接口与前端角色切换器的只读描述结构。"""
        return {
            "role": self.role,
            "name": self.display_name,
            "display_name": self.display_name,
            "description": self.description,
            "data_scope": self.data_scope,
            "department_scope": self.department_scope,
            "allowed_tables": sorted(self.allowed_tables),
            "permissions": {
                "sql_query": True,
                "knowledge_search": True,
                "knowledge_upload": self.can_upload_knowledge,
                "knowledge_delete": self.can_delete_knowledge,
                "audit_view": self.can_view_audit,
            },
        }


# 企业内置角色注册表（保持固定顺序，便于角色切换列表稳定展示）
ROLES: dict[str, RoleProfile] = {
    "admin": RoleProfile(
        role="admin",
        display_name="系统管理员",
        description="全业务表只读问数、企业知识库上传与删除管理，以及全链路审计与监控看板访问权限。",
        data_scope="全公司业务数据（departments / products / sales_orders）",
        allowed_tables=frozenset({"departments", "products", "sales_orders"}),
        department_scope=None,
        can_upload_knowledge=True,
        can_delete_knowledge=True,
        can_view_audit=True,
    ),
    "east_manager": RoleProfile(
        role="east_manager",
        display_name="华东销售经理",
        description="可查询全部商品库存及华东销售部经营数据，允许检索和上传知识库文档，禁止删除文档与查看审计日志。",
        data_scope="商品库存全表（products）；部门与销售订单仅限「华东销售部」（行级物理隔离）",
        allowed_tables=frozenset({"departments", "products", "sales_orders"}),
        department_scope="华东销售部",
        can_upload_knowledge=True,
        can_delete_knowledge=False,
        can_view_audit=False,
    ),
    "staff": RoleProfile(
        role="staff",
        display_name="普通员工",
        description="仅允许查询商品与库存信息及检索企业知识库，禁止查询部门与销售经营数据、上传/删除文档及查看审计日志。",
        data_scope="仅商品与库存表（products），禁止访问部门（departments）与销售订单（sales_orders）表",
        allowed_tables=frozenset({"products"}),
        department_scope=None,
        can_upload_knowledge=False,
        can_delete_knowledge=False,
        can_view_audit=False,
    ),
}


def get_role_profile(role: str | None = None) -> RoleProfile:
    """按角色标识获取 RoleProfile（服务层调用；未传时默认返回 admin，非法值抛出 ValueError）。"""
    if role is None:
        return ROLES[DEFAULT_ROLE]
    cleaned = role.strip().lower()
    if not cleaned:
        return ROLES[DEFAULT_ROLE]
    profile = ROLES.get(cleaned)
    if profile is None:
        allowed_list = ", ".join(ROLES.keys())
        raise ValueError(f"未定义的用户角色：{role!r}（仅支持：{allowed_list}）")
    return profile


def resolve_role_profile(
    header_role: str | None = None,
    body_role: str | None = None,
) -> RoleProfile:
    """解析 HTTP 请求头 X-User-Role 与请求体 user_role，非法角色统一返回 HTTP 400。"""
    clean_header = header_role.strip().lower() if isinstance(header_role, str) else ""
    clean_body = body_role.strip().lower() if isinstance(body_role, str) else ""
    allowed_list = ", ".join(ROLES.keys())

    if clean_header and clean_header not in ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"未定义的用户角色：{header_role!r}（仅支持：{allowed_list}）",
        )
    if clean_body and clean_body not in ROLES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"未定义的用户角色：{body_role!r}（仅支持：{allowed_list}）",
        )
    if clean_header and clean_body and clean_header != clean_body:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"请求头 X-User-Role（{clean_header}）与请求体 user_role（{clean_body}）不一致",
        )

    effective_role = clean_header or clean_body or DEFAULT_ROLE
    return ROLES[effective_role]


def list_role_definitions() -> list[dict[str, Any]]:
    """返回全部内置角色的公开元数据列表。"""
    return [profile.to_public_dict() for profile in ROLES.values()]


def get_current_role(
    x_user_role: str | None = Header(default=None, alias="X-User-Role"),
) -> RoleProfile:
    """FastAPI 依赖：从请求头 X-User-Role 解析当前角色（未传默认 admin，非法返回 400）。"""
    return resolve_role_profile(header_role=x_user_role)


def require_knowledge_upload(
    role: RoleProfile = Depends(get_current_role),
) -> RoleProfile:
    """FastAPI 依赖：校验当前角色是否具备知识库上传权限（无权返回 403）。"""
    if not role.can_upload_knowledge:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{role.display_name}（{role.role}）」无权上传企业知识库文档",
        )
    return role


def require_knowledge_delete(
    role: RoleProfile = Depends(get_current_role),
) -> RoleProfile:
    """FastAPI 依赖：校验当前角色是否具备知识库文档删除权限（无权返回 403）。"""
    if not role.can_delete_knowledge:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{role.display_name}（{role.role}）」无权删除企业知识库文档",
        )
    return role


def require_audit_access(
    role: RoleProfile = Depends(get_current_role),
) -> RoleProfile:
    """FastAPI 依赖：校验当前角色是否具备审计日志与监控看板访问权限（仅 admin，其他返回 403）。"""
    if not role.can_view_audit:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"当前角色「{role.display_name}（{role.role}）」无权访问审计日志与监控指标，仅管理员可查看",
        )
    return role
