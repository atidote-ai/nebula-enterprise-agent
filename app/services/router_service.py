"""轻量级大模型意图路由与复合任务拆解服务模块（V0.3 ~ V0.6）。

负责在 chat_mode="auto" 模式下，结合用户当前提问与最近最多 2 轮对话历史，
通过低温非流式调用判定最合适的处理通道（chat / rag / sql / hybrid）：
- sql    : 单纯的实时业务库查询/统计/预警/排名，或单纯企图修改/删除业务数据的越权请求；
- rag    : 单纯的企业内部规章制度、考勤请假、差旅报销标准等知识库文档问答；
- hybrid : 单条问题同时依赖实时业务库数据（含查库或夹带写库指令）与企业知识库文档，
           同步产出轻量子任务计划 plan={"sql_query": ..., "rag_query": ...}；
- chat   : 通用问答、日常交流，或仅需总结/提炼已有对话历史无需重新查库或检文档的问题。

发生任何解析或上游异常时安全降级为 "chat" 并留痕，确保不阻断主对话流程。
"""

import json
import logging
import re
from typing import Any, Literal

from app.services.llm_service import LLMServiceError, chat_once

logger = logging.getLogger(__name__)

RouteTarget = Literal["chat", "rag", "sql", "hybrid"]
_VALID_ROUTES: frozenset[str] = frozenset({"chat", "rag", "sql", "hybrid"})

# 路由辅助理解指代时最多读取的最近对话轮数（2 轮 = 4 条消息）
_MAX_ROUTER_HISTORY_ROUNDS = 2
_MAX_HISTORY_ITEM_CHARS = 400

_DEFAULT_REASONS: dict[str, str] = {
    "sql": "涉及企业业务数据库查询或数据操作",
    "rag": "涉及企业内部制度与规章文档查询",
    "hybrid": "需同时结合实时业务库数据与企业内部制度作答",
    "chat": "通用对话或基于已有上下文直接作答",
}

_JSON_BLOCK_RE = re.compile(r"\{.*\}", flags=re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", flags=re.IGNORECASE | re.DOTALL)

_ROUTER_SYSTEM_PROMPT = """你是企业级 AI 助手的轻量意图路由器与任务拆解器。请根据用户当前问题（以及可选的最近对话历史），在以下 4 个通道中选择唯一最合适的一个：

1. "sql"（业务数据库通道，包含 departments 部门表、products 商品与库存表、sales_orders 销售订单表）：
   - 仅需要**新发起**业务数据查询、统计、排名、筛选、库存/缺货预警、订单明细、部门销售额/业绩等，不涉及企业内部规章制度文档；
   - 或用户**单纯企图修改、更新、新增、删除、清空业务数据库记录或表结构**（必须路由至 "sql"，交由 NL2SQL 安全防线统一拦截并拒答）。

2. "rag"（企业内部知识库通道）：
   - 仅涉及公司内部规章制度、员工考勤与弹性打卡、请假审批流程、差旅费与酒店住宿报销标准、制度编号或企业手册条款的问答，不需要查询业务数据库。

3. "hybrid"（业务库 + 知识库复合多工具协同通道——严格界定，切勿过度路由）：
   - **仅当单条提问同时依赖实时业务数据库（查库统计或夹带删改库要求）与企业内部知识库制度文档两部分信息时**，才选择 "hybrid"；
   - 例如：“已完成订单销售额排第一的部门是哪个？如果该部门派普通员工去上海出差住 3 晚，按公司制度住宿费最多报销多少？”或“查一下上海出差住宿标准，顺便把已取消的订单从数据库删掉”；
   - 若只涉及其中一类，绝不能选 "hybrid"。
   - 选 "hybrid" 时，必须额外输出两个清晰子问题：
     * "sql_query"：拆分给 NL2SQL 引擎的业务库子问题（**安全红线：若原问题夹带任何删除、修改、清空数据库的要求，sql_query 必须如实完整保留该越权操作指令，严禁过滤或改写为只读查询**）；
     * "rag_query"：拆分给企业知识库检索引擎的制度子问题。

4. "chat"（普通对话通道）：
   - 通用知识问答、文案撰写、代码辅助、日常寒暄或与公司内部制度/业务数据库无关的问题；
   - **重要**：若用户明确要求对“上面已经查到/刚刚回答过的内容”进行总结、提炼、对比或改写，且最近对话历史中已经包含完整答案、无需重新查库或检索文档，也应选择 "chat"。

【输出格式要求】
严格仅输出一个合法 JSON 对象，不要包含任何额外文字或 Markdown 代码块：
- 当 route 为 "chat" / "rag" / "sql" 时：
  {"route": "chat" | "rag" | "sql", "reason": "不超过25字的简洁中文判定理由"}
- 当 route 为 "hybrid" 时：
  {"route": "hybrid", "reason": "不超过25字的简洁中文判定理由", "sql_query": "业务库子问题", "rag_query": "知识库制度子问题"}"""

_HYBRID_PLANNER_PROMPT = """你是企业级 AI 助手的子任务拆解器。用户显式启用了“业务库 + 知识库”联合问答模式，请将用户的提问拆解为两个互补的子问题：
1. "sql_query"：交给业务数据库（departments、products、sales_orders）查询或安全审查的子问题（若原提问夹带删除、修改、清空数据库的要求，必须完整保留，严禁过滤）；
2. "rag_query"：交给企业内部知识库检索规章制度、考勤请假、差旅报销标准等文档的子问题。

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
        # 容错提取被多余前后缀包裹的首段 JSON 对象
        obj_match = _JSON_BLOCK_RE.search(cleaned)
        if not obj_match:
            raise ValueError(f"路由器输出未包含合法 JSON：{cleaned[:120]}")
        parsed = json.loads(obj_match.group(0))

    if not isinstance(parsed, dict):
        raise ValueError("路由器输出 JSON 顶层必须为对象")
    return parsed


def _parse_route_json(raw_output: str, fallback_question: str) -> dict[str, Any]:
    """解析大模型返回的路由 JSON，校验 route 取值合法性并规范化 reason 与 hybrid 计划。"""
    parsed = _extract_json_dict(raw_output)

    route = str(parsed.get("route") or "").strip().lower()
    if route not in _VALID_ROUTES:
        raise ValueError(f"非法路由目标：{route!r}")

    reason = str(parsed.get("reason") or "").strip() or _DEFAULT_REASONS[route]
    result: dict[str, Any] = {"route": route, "reason": reason}

    if route == "hybrid":
        # 兼容顶层平铺或嵌套在 plan 字段中的子问题写法，缺失时安全回退原问题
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

    return result


async def route_intent(
    question: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """判定用户当前提问应走 chat、rag、sql 还是 hybrid 通道。

    Args:
        question: 用户当前原始提问文本。
        history: 可选的会话历史消息列表，内部仅取最近最多 2 轮辅助理解上下文指代。

    Returns:
        结构化路由结果：
        - 单工具/普通通道：{"route": "chat" | "rag" | "sql", "reason": "..."}
        - 复合协同通道：{"route": "hybrid", "reason": "...", "plan": {"sql_query": "...", "rag_query": "..."}}
        任何调用或解析异常均安全降级返回 {"route": "chat", "reason": ...}。
    """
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
