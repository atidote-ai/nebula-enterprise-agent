"""RBAC 角色元数据只读查询 API 路由模块（V0.7）。"""

from typing import Any

from fastapi import APIRouter, status
from pydantic import BaseModel, Field

from app.core.rbac import DEFAULT_ROLE, list_role_definitions

router = APIRouter(prefix="/api/v1/rbac", tags=["权限管理"])


class RolePermissionsInfo(BaseModel):
    """单个角色的功能权限矩阵。"""

    sql_query: bool = Field(..., description="是否允许发起业务数据问数")
    knowledge_search: bool = Field(..., description="是否允许检索企业知识库")
    knowledge_upload: bool = Field(..., description="是否允许上传企业知识库文档")
    knowledge_delete: bool = Field(..., description="是否允许删除企业知识库文档")
    audit_view: bool = Field(..., description="是否允许查看审计日志与监控指标")


class RoleInfoItem(BaseModel):
    """单个角色的公开元数据说明（供前端角色切换器展示）。"""

    role: str = Field(..., description="角色唯一英文标识（admin / east_manager / staff）")
    name: str = Field(..., description="角色中文名称")
    display_name: str = Field(..., description="角色中文展示名称")
    description: str = Field(..., description="角色功能与权限综合说明")
    data_scope: str = Field(..., description="业务数据库访问与行/表级数据范围说明")
    department_scope: str | None = Field(default=None, description="绑定的行级隔离部门名称（不限制时为 null）")
    allowed_tables: list[str] = Field(default_factory=list, description="允许查询的业务表白名单")
    permissions: RolePermissionsInfo = Field(..., description="功能权限明细")


class RBACRoleListResponse(BaseModel):
    """角色清单查询响应模型。"""

    default_role: str = Field(..., description="未显式指定角色时的系统默认角色")
    total: int = Field(..., ge=0, description="系统内置角色总数")
    roles: list[RoleInfoItem] = Field(default_factory=list, description="全部内置角色详情列表")


@router.get(
    "/roles",
    response_model=RBACRoleListResponse,
    status_code=status.HTTP_200_OK,
    summary="获取全部企业内置角色及权限说明（无需管理员权限）",
)
async def get_rbac_roles() -> dict[str, Any]:
    """返回全部企业内置角色的标识、中文名、数据范围与权限说明。"""
    roles = list_role_definitions()
    return {
        "default_role": DEFAULT_ROLE,
        "total": len(roles),
        "roles": roles,
    }
