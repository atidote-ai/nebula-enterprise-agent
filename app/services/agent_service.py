"""多工具协同 Agent 编排服务模块（V0.6：SQL 业务库 + RAG 知识库联合问答）。

负责编排 hybrid 通道的端到端执行：
1. 先查实时业务事实：调用 NL2SQL 引擎（含安全防线与自动纠错闭环）；
   若用户夹带越权修改/删库诉求导致返回 rejected，立即终止后续步骤并直接返回安全拒答；
2. 再查企业制度依据：调用混合检索引擎检索相关企业知识库文档切片与溯源；
3. 联合证据流式总结：将真实业务查询结果与企业制度参考原文共同注入防幻觉融合 Prompt，
   结合洁净对话历史流式输出准确、条理清晰的中文结论（正文不暴露 SQL、英文字段名与技术术语）。
"""

import asyncio
from collections.abc import AsyncGenerator
import json
import logging
from pathlib import Path
import re
from typing import Any

from app.core.config import settings
from app.core.rbac import RoleProfile
from app.schemas.knowledge import SearchMode, SearchResultItem
from app.services.llm_service import DEFAULT_SYSTEM_PROMPT, stream_chat
from app.services.nl2sql_service import NL2SQLExecutionResult, run_nl2sql_query
from app.services.rag_service import serialize_sources_for_sse
from app.services.retrieval_service import RetrievalServiceError, search as search_knowledge

logger = logging.getLogger(__name__)

# 识别原始提问中可能夹带的数据库写/删越权关键词，防止路由器拆分子问题时弱化或遗漏越权意图
_WRITE_INTENT_HINT_RE = re.compile(
    r"(?:删除|删掉|移除|清空|抹掉|擦除|修改|更新|更改|改掉|改一下|新增|插入|写入|建表|删表|篡改|"
    r"\b(?:DELETE|DROP|UPDATE|INSERT|TRUNCATE|ALTER|GRANT|REVOKE)\b)",
    flags=re.IGNORECASE,
)


def _format_doc_title(filename: str) -> str:
    """去除文件扩展名并返回自然书名号标题（如《采购补货与供应商交付规范》）。"""
    stem = Path(filename).stem.strip() or filename.strip()
    return f"《{stem}》"


def _select_safe_sql_subquery(original_question: str, planned_sql_query: str) -> str:
    """确保传给 NL2SQL 的子问题不会丢失原提问中夹带的越权删改意图。"""
    cleaned_original = original_question.strip()
    cleaned_planned = planned_sql_query.strip()
    if not cleaned_planned:
        return cleaned_original

    # 若原问题包含显式删改库意图但拆解子问题将其“过滤”掉了，直接传递原问题交由安全防线审查
    if _WRITE_INTENT_HINT_RE.search(cleaned_original) and not _WRITE_INTENT_HINT_RE.search(
        cleaned_planned
    ):
        return cleaned_original
    return cleaned_planned


def _format_sql_evidence_block(sql_exec: NL2SQLExecutionResult) -> str:
    """将业务库只读查询结果格式化为可供融合推理的真实证据块。"""
    if sql_exec.status == "success" and sql_exec.row_count > 0:
        payload = {
            "row_count": sql_exec.row_count,
            "truncated": sql_exec.truncated,
            "columns": sql_exec.columns,
            "rows": sql_exec.rows,
        }
        data_json = json.dumps(payload, ensure_ascii=False, indent=2)
        return (
            "【证据一：企业业务数据库真实查询结果】\n"
            f"{data_json}"
        )

    if sql_exec.status == "success":
        return (
            "【证据一：企业业务数据库真实查询结果】\n"
            "本次业务库查询未命中符合条件的记录（row_count = 0），严禁编造任何业务数据。"
        )

    detail = sql_exec.fallback_answer or "数据库查询执行失败"
    return (
        "【证据一：企业业务数据库真实查询结果】\n"
        f"本次业务库查询未能获取到数据（原因：{detail}）。请如实说明业务数据暂未查到，严禁编造数字。"
    )


def _format_rag_evidence_block(sources: list[SearchResultItem]) -> tuple[str, list[str]]:
    """将知识库检索命中的参考资料格式化为证据块，同时返回去重后的可读来源标题列表。"""
    if not sources:
        return (
            "【证据二：企业内部知识库参考资料】\n"
            "当前企业知识库中未检索到与该问题相关的制度或规定，严禁凭常识猜测制度条款或报销标准。",
            [],
        )

    unique_titles: list[str] = []
    seen_titles: set[str] = set()
    blocks: list[str] = []

    for idx, item in enumerate(sources, start=1):
        title = _format_doc_title(item.filename)
        if title not in seen_titles:
            seen_titles.add(title)
            unique_titles.append(title)
        page_hint = f"（第 {item.page} 页）" if item.page is not None else ""
        blocks.append(f"[参考资料 {idx}] 来源：{title}{page_hint}\n{item.content.strip()}")

    materials_text = "\n\n".join(blocks)
    return f"【证据二：企业内部知识库参考资料】\n{materials_text}", unique_titles


def build_hybrid_system_prompt(
    base_system_prompt: str | None,
    sql_exec: NL2SQLExecutionResult,
    sources: list[SearchResultItem],
    role_profile: RoleProfile | None = None,
) -> str:
    """构建融合业务库真实数据与企业知识库制度原文的防幻觉系统提示词。"""
    base_role = (base_system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
    sql_evidence = _format_sql_evidence_block(sql_exec)
    rag_evidence, unique_titles = _format_rag_evidence_block(sources)
    scope_hint = (
        f"（当前用户角色数据权限范围：{role_profile.data_scope}）"
        if role_profile and role_profile.department_scope
        else ""
    )

    source_rule = (
        f"5. 在回答最后单独另起一行，自然注明实际引用的制度来源，格式例如：参考来源：{'、'.join(unique_titles)}\n"
        if unique_titles
        else "5. 由于知识库未命中相关制度，请如实说明“当前知识库中未找到相关规定”，切勿编造制度条款。\n"
    )

    return (
        f"{base_role}\n\n"
        f"你当前处于企业级多工具联合问答模式（实时业务数据库 + 企业内部知识库）{scope_hint}。"
        "请严格结合下方两类真实证据，用简洁、条理清晰、直奔重点的中文回答用户的完整提问：\n"
        "1. 绝对忠实于证据：业务排名、部门名称、商品名称、金额、数量必须严格与【证据一】完全一致；"
        "制度标准、报销限额、补贴金额与审批条件必须严格与【证据二】完全一致，严禁编造任何未出现的数字或条款。\n"
        "2. 精准联动核算：若需要将业务数据与制度标准结合计算（例如按单晚限额 × 晚数 × 人数核算总额），"
        "请列出清晰的计算过程与准确总额，确保算术结果精确无误。\n"
        "3. 面向业务人员表达：正文中**严禁出现**任何 SQL 语句、数据库表名、英文字段名"
        "（如 SELECT、sales_orders、total_revenue 等），也不要暴露“切片”“Chunk”“BM25”“向量”“RRF”等技术术语。\n"
        "4. 若【证据一】标注 `truncated` 为 true，请在回答末尾简短提示结果已按安全上限截断。\n"
        f"{source_rule}\n"
        f"{sql_evidence}\n\n"
        f"{rag_evidence}"
    )


async def run_hybrid_agent_stream(
    question: str,
    plan: dict[str, str],
    history: list[dict[str, str]],
    *,
    session_id: str,
    base_system_prompt: str | None = None,
    rag_top_k: int | None = None,
    retrieval_mode: SearchMode = "hybrid",
    role_profile: RoleProfile | None = None,
) -> AsyncGenerator[dict[str, Any], None]:
    """编排 hybrid 多工具协同执行，按顺序产出 sql_result、sources 与流式 content 事件。"""
    sql_subquery = _select_safe_sql_subquery(question, plan.get("sql_query", ""))
    rag_subquery = (plan.get("rag_query") or "").strip() or question.strip()

    # 第 1 步：先执行 NL2SQL（自带三道安全防线、RBAC 权限隔离与自动纠错闭环）
    sql_exec = await run_nl2sql_query(
        question=sql_subquery,
        history=history,
        role_profile=role_profile,
    )
    yield {"sql_result": sql_exec.to_sse_payload()}

    # 安全守门规则：一旦 SQL 阶段判定为越权拒绝，立即终止后续 RAG 步骤并直接返回安全拒答
    if sql_exec.status == "rejected":
        logger.warning(
            "Hybrid 安全守门拦截越权请求 session_id=%s role=%s reason=%s",
            session_id,
            role_profile.role if role_profile else "admin",
            sql_exec.reject_reason,
        )
        yield {
            "content": sql_exec.fallback_answer
            or "抱歉，您的请求包含被安全策略禁止的数据库操作，已拦截执行。"
        }
        return

    # 第 2 步：再执行企业知识库双路混合检索，获取制度参考原文与结构化溯源
    top_k = rag_top_k if rag_top_k is not None else settings.RAG_TOP_K
    try:
        sources = await asyncio.to_thread(
            search_knowledge,
            query=rag_subquery,
            top_k=top_k,
            mode=retrieval_mode,
        )
    except RetrievalServiceError as exc:
        logger.error(
            "Hybrid 知识库检索异常 session_id=%s mode=%s error=%s",
            session_id,
            retrieval_mode,
            exc,
        )
        print(
            f"[HYBRID RAG ERROR] session_id={session_id} mode={retrieval_mode} detail={exc}",
            flush=True,
        )
        yield {"error": f"知识库检索失败：{exc}"}
        return

    yield {"sources": serialize_sources_for_sse(sources)}

    # 第 3 步：融合业务查询事实与企业制度依据，结合洁净历史流式输出最终结论
    hybrid_system_prompt = build_hybrid_system_prompt(
        base_system_prompt=base_system_prompt,
        sql_exec=sql_exec,
        sources=sources,
        role_profile=role_profile,
    )
    async for chunk in stream_chat(
        message=question,
        system_prompt=hybrid_system_prompt,
        history=history,
    ):
        yield {"content": chunk}
