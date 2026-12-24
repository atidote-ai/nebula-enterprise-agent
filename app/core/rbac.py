"""企业级三角色 RBAC 权限与数据访问范围定义模块（V1.0）。

收敛为 3 个清晰闭环的企业内置角色（admin / buyer / sales）：
- buyer（采购专员）：仅可查询商品与库存表（products），可发起采购补货单（restock）与员工请假单（leave）；
- sales（销售专员）：可查询业务全 4 表（products / regional_demands / sales_orders / departments），
  可发起销售配货单（sales_allocation）与员工请假单（leave）；
- admin（系统管理员）：可只读查询业务全 4 表，唯一具备工单审批（approve/reject）、知识库上传/删除
  与全链路审计监控查看权限；专职审批管理，不发起采购补货或销售配货业务单。

说明：本模块仅定义静态角色策略元数据，真实身份解析与接口鉴权统一由 `app.core.auth` 基于 JWT Bearer Token 完成，
彻底废除可伪造的 X-User-Role 请求头绕过。
"""

from dataclasses import dataclass
from typing import Any

DEFAULT_ROLE = "admin"


@dataclass(frozen=True)
class RoleProfile:
    """单个企业角色的权限与数据访问范围配置（不可变对象）。"""

    role: str
    display_name: str
    description: str
    data_scope: str
    allowed_tables: frozenset[str]
    allowed_ticket_types: frozenset[str]
    department_scope: str | None = None
    can_upload_knowledge: bool = False
    can_delete_knowledge: bool = False
    can_view_audit: bool = False
    can_review_workflow: bool = False

    def permissions_dict(self) -> dict[str, bool]:
        """返回面向鉴权接口与前端权限控制的功能权限布尔矩阵。"""
        return {
            "sql_query": True,
            "knowledge_search": True,
            "knowledge_upload": self.can_upload_knowledge,
            "knowledge_delete": self.can_delete_knowledge,
            "audit_view": self.can_view_audit,
            "workflow_review": self.can_review_workflow,
            "can_initiate_restock": "restock" in self.allowed_ticket_types,
            "can_initiate_sales_allocation": "sales_allocation" in self.allowed_ticket_types,
            "can_initiate_leave": "leave" in self.allowed_ticket_types,
        }

    def to_public_dict(self) -> dict[str, Any]:
        """序列化为面向接口的只读角色元数据描述。"""
        return {
            "role": self.role,
            "name": self.display_name,
            "display_name": self.display_name,
            "description": self.description,
            "data_scope": self.data_scope,
            "department_scope": self.department_scope,
            "allowed_tables": sorted(self.allowed_tables),
            "allowed_ticket_types": sorted(self.allowed_ticket_types),
            "permissions": self.permissions_dict(),
        }


# 企业内置三角色注册表（保持固定顺序）
ROLES: dict[str, RoleProfile] = {
    "admin": RoleProfile(
        role="admin",
        display_name="系统管理员",
        description="全业务 4 表只读问数，唯一有权审批工单、上传/删除企业知识库文档及查看全链路审计监控；专职审批管理，不发起业务补货/配货单。",
        data_scope="全公司业务数据只读（departments / products / regional_demands / sales_orders）",
        allowed_tables=frozenset({"departments", "products", "regional_demands", "sales_orders"}),
        allowed_ticket_types=frozenset(),
        department_scope=None,
        can_upload_knowledge=True,
        can_delete_knowledge=True,
        can_view_audit=True,
        can_review_workflow=True,
    ),
    "buyer": RoleProfile(
        role="buyer",
        display_name="采购专员",
        description="仅允许查询商品与库存台账（products）及只读检索知识库，可发起采购补货单（restock）与请假单（leave）；禁止查看地区需求、销售订单、审计监控及审批工单。",
        data_scope="仅商品与库存表（products），禁止访问地区需求、销售订单及部门经营数据",
        allowed_tables=frozenset({"products"}),
        allowed_ticket_types=frozenset({"restock", "leave"}),
        department_scope=None,
        can_upload_knowledge=False,
        can_delete_knowledge=False,
        can_view_audit=False,
        can_review_workflow=False,
    ),
    "sales": RoleProfile(
        role="sales",
        display_name="销售专员",
        description="可查询商品库存、各地区商品需求、部门与历史销售订单及只读检索知识库，可发起销售配货单（sales_allocation）与请假单（leave）；禁止发起采购补货单、管理文档、查看审计及审批工单。",
        data_scope="全业务 4 表只读（products / regional_demands / sales_orders / departments）",
        allowed_tables=frozenset({"departments", "products", "regional_demands", "sales_orders"}),
        allowed_ticket_types=frozenset({"sales_allocation", "leave"}),
        department_scope=None,
        can_upload_knowledge=False,
        can_delete_knowledge=False,
        can_view_audit=False,
        can_review_workflow=False,
    ),
}


def get_role_profile(role: str | None = None) -> RoleProfile:
    """按角色标识获取 RoleProfile（未传时默认返回 admin，非法值抛出 ValueError）。"""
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


def list_role_definitions() -> list[dict[str, Any]]:
    """返回全部内置角色的公开元数据列表。"""
    return [profile.to_public_dict() for profile in ROLES.values()]
