"""轻量级大模型意图路由服务模块（V0.3 第 3 步）。

负责在 chat_mode="auto" 模式下，结合用户当前提问与最近最多 2 轮对话历史，
通过低温非流式调用判定最合适的处理通道（chat / rag / sql）：
- sql  : 实时业务库查询/统计/预警/排名，或企图修改/删除业务数据的越权请求；
- rag  : 企业内部规章制度、考勤请假、差旅报销标准等知识库文档问答；
- chat : 通用问答、日常交流，或仅需总结/提炼已有对话历史无需重新查库的问题。

发生任何解析或上游异常时安全降级为 "chat" 并留痕，确保不阻断主对话流程。
"""

import json
import logging
import re
from typing import Literal

from app.services.llm_service import LLMServiceError, chat_once

logger = logging.getLogger(__name__)

RouteTarget = Literal["chat", "rag", "sql"]
_VALID_ROUTES: frozenset[str] = frozenset({"chat", "rag", "sql"})

# 路由辅助理解指代时最多读取的最近对话轮数（2 轮 = 4 条消息）
_MAX_ROUTER_HISTORY_ROUNDS = 2
_MAX_HISTORY_ITEM_CHARS = 400

_DEFAULT_REASONS: dict[str, str] = {
    "sql": "涉及企业业务数据库查询或数据操作",
    "rag": "涉及企业内部制度与规章文档查询",
    "chat": "通用对话或基于已有上下文直接作答",
}

_JSON_BLOCK_RE = re.compile(r"\{.*\}", flags=re.DOTALL)
_FENCE_RE = re.compile(r"^```(?:json)?\s*\r?\n?(.*?)\r?\n?```$", flags=re.IGNORECASE | re.DOTALL)

_ROUTER_SYSTEM_PROMPT = """你是企业级 AI 助手的轻量意图路由器。请根据用户当前问题（以及可选的最近对话历史），在以下 3 个通道中选择唯一最合适的一个：

1. "sql"（业务数据库通道，包含 departments 部门表、products 商品与库存表、sales_orders 销售订单表）：
   - 需要**新发起**业务数据查询、统计、排名、筛选、库存/缺货预警、订单明细、部门销售额/业绩等；
   - 或用户**企图修改、更新、新增、删除、清空业务数据库记录或表结构**（必须路由至 "sql"，交由 NL2SQL 安全防线统一拦截并拒答）。

2. "rag"（企业内部知识库通道）：
   - 涉及公司内部规章制度、员工考勤与弹性打卡、请假审批流程、差旅费与酒店住宿报销标准、制度编号或企业手册条款的问答。

3. "chat"（普通对话通道）：
   - 通用知识问答、文案撰写、代码辅助、日常寒暄或与公司内部制度/业务数据库无关的问题；
   - **重要**：若用户明确要求对“上面已经查到/刚刚回答过的内容”进行总结、提炼、对比或改写，且最近对话历史中已经包含完整答案、无需重新查库或检索文档，也应选择 "chat"。

【输出格式要求】
严格仅输出一个合法 JSON 对象，不要包含任何额外文字或 Markdown 代码块：
{"route": "chat" | "rag" | "sql", "reason": "不超过25字的简洁中文判定理由"}"""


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


def _parse_route_json(raw_output: str) -> dict[str, str]:
    """解析大模型返回的路由 JSON，校验 route 取值合法性并规范化 reason。"""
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

    route = str(parsed.get("route") or "").strip().lower()
    if route not in _VALID_ROUTES:
        raise ValueError(f"非法路由目标：{route!r}")

    reason = str(parsed.get("reason") or "").strip() or _DEFAULT_REASONS[route]
    return {"route": route, "reason": reason}


async def route_intent(
    question: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, str]:
    """判定用户当前提问应走 chat、rag 还是 sql 通道。

    Args:
        question: 用户当前原始提问文本。
        history: 可选的会话历史消息列表，内部仅取最近最多 2 轮辅助理解上下文指代。

    Returns:
        形如 {"route": "chat" | "rag" | "sql", "reason": "..."} 的结构化路由结果。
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
        return _parse_route_json(raw_reply)
    except (LLMServiceError, ValueError, json.JSONDecodeError) as exc:
        logger.warning("意图路由判定失败，已安全降级为 chat：%s", exc)
        print(f"[ROUTER FALLBACK] question={cleaned_question!r} detail={exc}", flush=True)
        return {"route": "chat", "reason": "意图判定异常，已安全降级为普通对话"}
    except Exception as exc:
        logger.exception("意图路由发生未知异常，已安全降级为 chat")
        print(f"[ROUTER FALLBACK] question={cleaned_question!r} detail={exc}", flush=True)
        return {"route": "chat", "reason": "意图判定异常，已安全降级为普通对话"}
