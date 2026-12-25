"""企业级三角色 RBAC 权限与四域数据物理隔离策略定义模块（V2.0）。

严格实现四域物理拆表后的三角色最小权限边界：
- buyer（采购专员）：仅放行公共库存与采购域 3 表（products / procurement_catalog / purchase_orders），
  严禁查询 departments / regional_demands / sales_orders / profit_records，严禁查看财务毛利与销售售价；
  可发起采购补货单（restock，支持方案 B 主动备货）与员工请假单（leave）。
- sales（销售专员）：仅放行公共库存与销售域 4 表（products / departments / regional_demands / sales_orders），
  严禁查询 procurement_catalog / purchase_orders / profit_records，严禁查看采购进价与财务毛利；
  可发起销售配货单（sales_allocation）与员工请假单（leave）。
- admin（系统管理员）：放行全部 7 张业务表只读（唯一可查询 profit_records 与调用 /api/v1/finance/summary），
  唯一具备工单审批（approve/reject）、知识库上传/删除与全链路审计监控权限；专职终审管理，不发起业务补货/配货单。
"""

from dataclasses import dataclass
from typing import Any

DEFAULT_ROLE = "admin"


@dataclass(frozen=True)
class RoleProfile:
    """单个企业角色的权限与四域数据访问范围配置（不可变对象）。"""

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
    can_view_finance: bool = False

    def permissions_dict(self) -> dict[str, bool]:
        """返回面向鉴权接口与前端权限控制的功能权限布尔矩阵。"""
        return {
            "sql_query": True,
            "knowledge_search": True,
            "knowledge_upload": self.can_upload_knowledge,
            "knowledge_delete": self.can_delete_knowledge,
            "audit_view": self.can_view_audit,
            "workflow_review": self.can_review_workflow,
            "finance_view": self.can_view_finance,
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
        description=(
            "全公司四域 7 张业务表只读问数（唯一可查询财务毛利表 profit_records 与财务汇总接口），"
            "唯一有权审批工单、上传/删除企业知识库文档及查看全链路审计监控；专职终审管理，不发起业务补货/配货单。"
        ),
        data_scope=(
            "全公司四域业务数据只读（products / procurement_catalog / purchase_orders / "
            "departments / regional_demands / sales_orders / profit_records）"
        ),
        allowed_tables=frozenset(
            {
                "products",
                "procurement_catalog",
                "purchase_orders",
                "departments",
                "regional_demands",
                "sales_orders",
                "profit_records",
            }
        ),
        allowed_ticket_types=frozenset(),
        department_scope=None,
        can_upload_knowledge=True,
        can_delete_knowledge=True,
        can_view_audit=True,
        can_review_workflow=True,
        can_view_finance=True,
    ),
    "buyer": RoleProfile(
        role="buyer",
        display_name="采购专员",
        description=(
            "仅允许查询公共库存与采购域 3 表（products / procurement_catalog / purchase_orders）及只读检索知识库，"
            "可发起采购补货单（restock，支持方案 B 主动备货）与请假单（leave）；"
            "严禁查询销售大区、各地区需求、销售订单、客户售价及财务毛利。"
        ),
        data_scope=(
            "仅库存与采购域 3 表只读（products / procurement_catalog / purchase_orders），"
            "严禁访问销售大区、地区需求、销售订单及财务毛利"
        ),
        allowed_tables=frozenset({"products", "procurement_catalog", "purchase_orders"}),
        allowed_ticket_types=frozenset({"restock", "leave"}),
        department_scope=None,
        can_upload_knowledge=False,
        can_delete_knowledge=False,
        can_view_audit=False,
        can_review_workflow=False,
        can_view_finance=False,
    ),
    "sales": RoleProfile(
        role="sales",
        display_name="销售专员",
        description=(
            "仅允许查询公共库存与销售域 4 表（products / departments / regional_demands / sales_orders）及只读检索知识库，"
            "可发起销售配货单（sales_allocation）与请假单（leave）；"
            "严禁查询采购进价目录、采购入库单及财务毛利，严禁发起采购补货单或审批工单。"
        ),
        data_scope=(
            "仅库存与销售域 4 表只读（products / departments / regional_demands / sales_orders），"
            "严禁访问采购进价、采购入库单及财务毛利"
        ),
        allowed_tables=frozenset({"products", "departments", "regional_demands", "sales_orders"}),
        allowed_ticket_types=frozenset({"sales_allocation", "leave"}),
        department_scope=None,
        can_upload_knowledge=False,
        can_delete_knowledge=False,
        can_view_audit=False,
        can_review_workflow=False,
        can_view_finance=False,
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
