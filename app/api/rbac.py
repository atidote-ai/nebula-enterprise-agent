"""RBAC 角色元数据只读查询 API 路由模块（V1.0，须登录后访问）。"""

from typing import Any

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel, Field

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.rbac import DEFAULT_ROLE, list_role_definitions

router = APIRouter(prefix="/api/v1/rbac", tags=["权限管理"])


class RolePermissionsInfo(BaseModel):
    """单个角色的功能权限矩阵。"""

    sql_query: bool = Field(..., description="是否允许发起业务数据问数")
    knowledge_search: bool = Field(..., description="是否允许检索企业知识库")
    knowledge_upload: bool = Field(..., description="是否允许上传企业知识库文档")
    knowledge_delete: bool = Field(..., description="是否允许删除企业知识库文档")
    audit_view: bool = Field(..., description="是否允许查看审计日志与监控指标")
    workflow_review: bool = Field(..., description="是否允许审批工单（批准/驳回）")
    finance_view: bool = Field(..., description="是否允许查看财务毛利与经营现金流汇总（仅 admin）")
    can_initiate_restock: bool = Field(..., description="是否允许发起采购补货申请单")
    can_initiate_sales_allocation: bool = Field(..., description="是否允许发起销售配货申请单")
    can_initiate_leave: bool = Field(..., description="是否允许发起员工请假申请单")


class RoleInfoItem(BaseModel):
    """单个角色的公开元数据说明。"""

    role: str = Field(..., description="角色唯一英文标识（admin / buyer / sales）")
    name: str = Field(..., description="角色中文名称")
    display_name: str = Field(..., description="角色中文展示名称")
    description: str = Field(..., description="角色功能与权限综合说明")
    data_scope: str = Field(..., description="业务数据库访问范围说明")
    department_scope: str | None = Field(default=None, description="绑定的行级隔离部门名称（不限制时为 null）")
    allowed_tables: list[str] = Field(default_factory=list, description="允许查询的业务表白名单")
    allowed_ticket_types: list[str] = Field(default_factory=list, description="允许发起的审批工单类型")
    permissions: RolePermissionsInfo = Field(..., description="功能权限明细")


class RBACRoleListResponse(BaseModel):
    """角色清单查询响应模型。"""

    default_role: str = Field(..., description="系统默认角色标识")
    total: int = Field(..., ge=0, description="系统内置角色总数")
    roles: list[RoleInfoItem] = Field(default_factory=list, description="全部内置角色详情列表")


@router.get(
    "/roles",
    response_model=RBACRoleListResponse,
    status_code=status.HTTP_200_OK,
    summary="获取全部企业内置角色及权限说明（须 Bearer Token 登录）",
)
async def get_rbac_roles(
    _: AuthenticatedUser = Depends(get_current_user),
) -> dict[str, Any]:
    """返回全部企业内置三角色（admin / buyer / sales）的标识、中文名、数据范围与权限说明。"""
    roles = list_role_definitions()
    return {
        "default_role": DEFAULT_ROLE,
        "total": len(roles),
        "roles": roles,
    }
