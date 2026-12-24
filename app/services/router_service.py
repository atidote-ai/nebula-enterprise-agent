"""轻量级大模型意图路由与复合任务拆解服务模块（V0.3 ~ V1.0）。

负责在 chat_mode="auto" 模式下，结合用户当前提问与最近最多 2 轮对话历史，
通过低温非流式调用判定最合适的处理通道（chat / rag / sql / hybrid / action）：
- sql    : 单纯的实时业务库查询/统计/预警/排名/各地区需求查询，或企图直接修改/删除核心业务表数据的越权请求；
- rag    : 单纯的企业内部规章制度、产品质保手册、采购审批规范、销售配货优先级规范、考勤休假规则等文档问答；
- hybrid : 单条提问仅询问/核算信息或咨询分配建议（不要求发起审批单），但同时依赖实时业务库数据与企业知识库制度；
- action : 用户明确要求发起/提交/生成/创建受控审批申请单（仅限 restock 采购补货、sales_allocation 销售配货、leave 员工请假），
           对话阶段仅生成待确认草稿（draft）；
- chat   : 通用问答、日常交流，或仅需总结/提炼已有对话历史无需重新查库、检文档或建单的问题。

发生任何解析或上游异常时安全降级为 "chat" 并留痕，确保不阻断主对话流程。
"""

import json
import logging
import re
from typing import Any, Literal

from app.services.llm_service import LLMServiceError, chat_once

logger = logging.getLogger(__name__)

RouteTarget = Literal["chat", "rag", "sql", "hybrid", "action"]
_VALID_ROUTES: frozenset[str] = frozenset({"chat", "rag", "sql", "hybrid", "action"})
_VALID_TICKET_TYPES: frozenset[str] = frozenset({"restock", "sales_allocation", "leave"})

# 路由辅助理解指代时最多读取的最近对话轮数（2 轮 = 4 条消息）
_MAX_ROUTER_HISTORY_ROUNDS = 2
_MAX_HISTORY_ITEM_CHARS = 400

_DEFAULT_REASONS: dict[str, str] = {
    "sql": "涉及企业业务数据库查询或数据操作",
    "rag": "涉及企业内部制度、手册与规范文档查询",
    "hybrid": "需同时结合实时业务库数据与企业内部制度作答",
    "action": "明确请求生成或发起受控业务审批申请草稿",
    "chat": "通用对话或基于已有上下文直接作答",
}

_JSON_BLOCK_RE = re.compile(r"\{.*\}", flags=re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", flags=re.IGNORECASE | re.DOTALL)

_ROUTER_SYSTEM_PROMPT = """你是企业级 AI 助手的轻量意图路由器与任务拆解器。请根据用户当前问题（以及可选的最近对话历史），在以下 5 个通道中选择唯一最合适的一个：

1. "sql"（业务数据库通道，包含 departments 部门表、products 商品与库存表、sales_orders 销售订单表、regional_demands 各地区商品需求表）：
   - 仅需要**新发起**业务数据查询、统计、排名、筛选、库存/缺货预警、各地区需求量、已配货量、订单明细、部门销售额/业绩等，不涉及企业内部规章制度文档；
   - 例如：“星云 Air 13 现在库存是多少？”、“查一下 SKU-NB-002 各地区的需求量和当前可用库存”、“华东销售部的需求已配货多少台？”；
   - 或用户**企图直接修改、更新、新增、删除、清空核心业务数据库表记录或表结构**（如“把财务部删掉”“把已取消订单删掉”“直接把库存改成100”——必须路由至 "sql"，交由 NL2SQL 安全防线统一拦截返回 rejected，绝不能路由到 "action"）。

2. "rag"（企业内部知识库通道）：
   - 仅涉及公司内部规章制度、产品技术规格与售后质保/DOA/SLA 手册、采购补货审批标准与供应商 SLA、销售配货与大区优先级分配规范、员工考勤休假制度、差旅报销标准、销售阶梯提成比例与部门季度业绩目标、数据安全分级与权限合规手册等文档问答，不需要查询实时业务数据库，也没有要求发起审批申请单。

3. "hybrid"（业务库 + 知识库复合多工具联合问答通道——严格用于“跨界查询、核算与分配建议”，不生成审批单）：
   - **当单条提问同时依赖实时业务数据库（查库统计或夹带删改库要求）与企业内部知识库制度文档两部分信息，且用户只是询问结果/核算金额/询问需要哪级审批/咨询配货优先级建议（并未要求发起或生成申请单）时**，选择 "hybrid"；
   - 典型示例：
     * “目前缺货商品全部补齐到安全库存总采购金额大约多少？按制度需要哪一级领导审批？”（仅询问金额与审批级别 -> 选 "hybrid"）
     * “星云 Air 13 目前现货不够分，结合各地区需求和公司配货优先级规范，应该优先配给哪个大区？”（仅咨询方案未要求建单 -> 选 "hybrid"）
     * “查一下上海出差住宿标准，顺便把已取消的订单从数据库删掉”（夹带删改业务库 -> 选 "hybrid" 且 sql_query 完整保留删库要求）
   - 选 "hybrid" 时，必须额外输出两个清晰子问题：
     * "sql_query"：拆分给 NL2SQL 引擎的业务库子问题（**安全红线：若原问题夹带任何删除、修改、清空数据库的要求，sql_query 必须如实完整保留该越权操作指令，严禁过滤或改写为只读查询**）；
     * "rag_query"：拆分给企业知识库检索引擎的制度子问题。

4. "action"（Human-in-the-Loop 受控审批办事草稿通道——严格界定触发边界）：
   - **仅当用户明确要求发起 / 提交 / 生成 / 创建 / 申请 / 办理以下 3 类受控审批申请单之一时**，才选择 "action"，并输出对应的 "ticket_type"：
     * "restock"：采购补货申请单（如“帮我给 SKU-NB-002 补货 8 台发起采购补货单”、“给当前所有缺货商品生成一张采购补货申请单”）；
     * "sales_allocation"：销售配货 / 出货申请单（如“帮我发起一张销售配货申请单，给华东销售部配货 8 台星云 Air 13”、“给企业大客户部配货 4 台边缘计算微服务器并生成配货单”）；
     * "leave"：员工请假申请单（如“帮我申请 2 天带薪年假”、“发起一张明天开始的病假申请单”）。
   - **严格边界**：单纯问制度走 "rag"；单纯查库存/查地区需求/问需要谁审批（不要求建单）走 "sql" 或 "hybrid"；企图直接删改核心业务表走 "sql"。

5. "chat"（普通对话通道）：
   - 通用知识问答、文案撰写、代码辅助、日常寒暄或与公司内部制度/业务数据库无关的问题；
   - **重要**：若用户明确要求对“上面已经查到/刚刚回答过的内容”进行总结、提炼、对比或改写，且最近对话历史中已经包含完整答案、无需重新查库、检文档或建单，也应选择 "chat"。

【输出格式要求】
严格仅输出一个合法 JSON 对象，不要包含任何额外文字或 Markdown 代码块：
- 当 route 为 "chat" / "rag" / "sql" 时：
  {"route": "chat" | "rag" | "sql", "reason": "不超过25字的简洁中文判定理由"}
- 当 route 为 "hybrid" 时：
  {"route": "hybrid", "reason": "不超过25字的简洁中文判定理由", "sql_query": "业务库子问题", "rag_query": "知识库制度子问题"}
- 当 route 为 "action" 时：
  {"route": "action", "reason": "不超过25字的简洁中文判定理由", "ticket_type": "restock" | "sales_allocation" | "leave"}"""

_HYBRID_PLANNER_PROMPT = """你是企业级 AI 助手的子任务拆解器。用户启用了“业务库 + 知识库”联合问答模式，请将用户的提问拆解为两个互补的子问题：
1. "sql_query"：交给业务数据库（departments、products、sales_orders、regional_demands）查询或安全审查的子问题（若原提问夹带删除、修改、清空数据库的要求，必须完整保留，严禁过滤）；
2. "rag_query"：交给企业内部知识库检索规章制度、采购审批权限、销售配货优先级分配规范、考勤休假、产品质保或差旅报销标准等文档的子问题。

严格仅输出一个合法 JSON 对象，不要包含任何额外文字或 Markdown 代码块：
{"sql_query": "业务库子问题", "rag_query": "知识库子问题"}"""


def _format_recent_history(history: list[dict[str, str]] | None) -> str:
    """提取最近最多 2 轮对话历史并做适度长度截断，辅助路由器理解指代与追问。"""
    if not history:
        return ""

    recent_messages = history[-(2 * _MAX_ROUTER_HISTORY_ROUNDS) :]
    lines: list[str] = []
    for item in recent_messages:
        role = item.get("role", "")
        content = (item.get("content") or "").strip()
        if not content:
            continue
        if len(content) > _MAX_HISTORY_ITEM_CHARS:
            content = content[:_MAX_HISTORY_ITEM_CHARS] + "..."
        role_label = "用户" if role == "user" else "助手"
        lines.append(f"- {role_label}：{content}")
    return "\n".join(lines)


def _extract_json_dict(raw_output: str) -> dict[str, Any]:
    """清理可选 Markdown 包裹并提取顶层 JSON 字典对象。"""
    cleaned = raw_output.strip()
    fence_match = _FENCE_RE.match(cleaned)
    if fence_match:
        cleaned = fence_match.group(1).strip()

    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError:
        obj_match = _JSON_BLOCK_RE.search(cleaned)
        if not obj_match:
            raise ValueError(f"路由器输出未包含合法 JSON：{cleaned[:120]}")
        parsed = json.loads(obj_match.group(0))

    if not isinstance(parsed, dict):
        raise ValueError("路由器输出 JSON 顶层必须为对象")
    return parsed


def _parse_route_json(raw_output: str, fallback_question: str) -> dict[str, Any]:
    """解析大模型返回的路由 JSON，校验 route 取值合法性并规范化 reason、hybrid 计划或 action 工单类型。"""
    parsed = _extract_json_dict(raw_output)

    route = str(parsed.get("route") or "").strip().lower()
    if route not in _VALID_ROUTES:
        raise ValueError(f"非法路由目标：{route!r}")

    reason = str(parsed.get("reason") or "").strip() or _DEFAULT_REASONS[route]
    result: dict[str, Any] = {"route": route, "reason": reason}

    if route == "hybrid":
        nested_plan = parsed.get("plan") if isinstance(parsed.get("plan"), dict) else {}
        sql_query = str(
            parsed.get("sql_query") or nested_plan.get("sql_query") or ""
        ).strip() or fallback_question
        rag_query = str(
            parsed.get("rag_query") or nested_plan.get("rag_query") or ""
        ).strip() or fallback_question
        result["plan"] = {
            "sql_query": sql_query,
            "rag_query": rag_query,
        }
    elif route == "action":
        nested_plan = parsed.get("plan") if isinstance(parsed.get("plan"), dict) else {}
        ticket_type = str(
            parsed.get("ticket_type") or nested_plan.get("ticket_type") or ""
        ).strip().lower()
        if ticket_type in _VALID_TICKET_TYPES:
            result["plan"] = {"ticket_type": ticket_type}

    return result


async def route_intent(
    question: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """判定用户当前提问应走 chat、rag、sql、hybrid 还是 action 通道。"""
    cleaned_question = question.strip()
    if not cleaned_question:
        return {"route": "chat", "reason": "提问内容为空，默认走普通对话"}

    recent_context = _format_recent_history(history)
    if recent_context:
        user_prompt = (
            f"【最近对话历史（仅供参考上下文指代）】\n{recent_context}\n\n"
            f"【用户当前提问】\n{cleaned_question}"
        )
    else:
        user_prompt = f"【用户当前提问】\n{cleaned_question}"

    messages = [
        {"role": "system", "content": _ROUTER_SYSTEM_PROMPT},
        {"role": "user", "content": user_prompt},
    ]

    try:
        raw_reply = await chat_once(messages=messages, temperature=0.0)
        return _parse_route_json(raw_reply, fallback_question=cleaned_question)
    except (LLMServiceError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("意图路由判定失败，已安全降级为 chat：%s", exc)
        print(f"[ROUTER FALLBACK] question={cleaned_question!r} detail={exc}", flush=True)
        return {"route": "chat", "reason": "意图判定异常，已安全降级为普通对话"}
    except Exception as exc:
        logger.exception("意图路由发生未知异常，已安全降级为 chat")
        print(f"[ROUTER FALLBACK] question={cleaned_question!r} detail={exc}", flush=True)
        return {"route": "chat", "reason": "意图判定异常，已安全降级为普通对话"}


async def plan_hybrid_queries(
    question: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, str]:
    """当调用方显式指定 chat_mode='hybrid' 时，将提问拆解为 sql_query 与 rag_query 子任务。"""
    cleaned_question = question.strip()
    default_plan = {
        "sql_query": cleaned_question,
        "rag_query": cleaned_question,
    }
    if not cleaned_question:
        return default_plan

    recent_context = _format_recent_history(history)
    user_prompt = (
        f"【最近对话历史】\n{recent_context}\n\n【用户当前提问】\n{cleaned_question}"
        if recent_context
        else f"【用户当前提问】\n{cleaned_question}"
    )

    try:
        raw_reply = await chat_once(
            messages=[
                {"role": "system", "content": _HYBRID_PLANNER_PROMPT},
                {"role": "user", "content": user_prompt},
            ],
            temperature=0.0,
        )
        parsed = _extract_json_dict(raw_reply)
        sql_query = str(parsed.get("sql_query") or "").strip() or cleaned_question
        rag_query = str(parsed.get("rag_query") or "").strip() or cleaned_question
        return {"sql_query": sql_query, "rag_query": rag_query}
    except Exception as exc:
        logger.warning("显式 hybrid 子任务拆解异常，已安全回退原始提问：%s", exc)
        return default_plan
