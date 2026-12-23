"""企业知识库 RAG 提示词组装与溯源序列化服务模块。

负责：
1. 将混合检索命中的参考资料组装为简洁、防幻觉、自然易读的 system_prompt；
2. 将结构化溯源结果序列化为前端友好的 SSE sources 负载（与对话正文解耦）。
"""

from pathlib import Path
from typing import Any

from app.schemas.knowledge import SearchResultItem
from app.services.llm_service import DEFAULT_SYSTEM_PROMPT


def _format_doc_title(filename: str) -> str:
    """去除文件扩展名并返回自然书名号标题（如《差旅费报销标准手册》）。"""
    stem = Path(filename).stem.strip() or filename.strip()
    return f"《{stem}》"


def serialize_sources_for_sse(sources: list[SearchResultItem]) -> list[dict[str, Any]]:
    """将命中的检索结果序列化为 SSE sources 事件所需的字典列表。"""
    return [item.model_dump() for item in sources]


def build_rag_system_prompt(
    base_system_prompt: str | None,
    sources: list[SearchResultItem],
) -> str:
    """根据知识库检索结果组装防幻觉、简洁易读的 RAG 系统提示词。

    Args:
        base_system_prompt: 调用方可选传入的基础角色设定。
        sources: 本次知识库检索命中的相关资料列表（可能为空）。

    Returns:
        可直接传入 llm_service.stream_chat 的完整 system_prompt。
    """
    base_role = (base_system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT

    # 未检索到任何达标参考资料时，强制模型直接拒答，严禁凭常识猜测
    if not sources:
        return (
            f"{base_role}\n\n"
            "你当前处于企业知识库问答模式。系统已检索企业内部知识库，但未查到与该问题相关的制度或规定。\n"
            "请严格遵守以下要求：\n"
            "1. 直接回复：“当前知识库中未找到相关规定。”\n"
            "2. 严禁凭借常识、行业惯例或个人猜测编造任何金额、时间、流程或公司政策。\n"
            "3. 不要提及“检索”“切片”“Chunk”“得分”等技术细节，也不要做多余解释。"
        )

    # 整理去重后的可读来源标题列表，方便模型在末尾规范标注
    unique_titles: list[str] = []
    seen_titles: set[str] = set()
    material_blocks: list[str] = []

    for idx, item in enumerate(sources, start=1):
        title = _format_doc_title(item.filename)
        if title not in seen_titles:
            seen_titles.add(title)
            unique_titles.append(title)

        page_hint = f"（第 {item.page} 页）" if item.page is not None else ""
        material_blocks.append(f"[参考资料 {idx}] 来源：{title}{page_hint}\n{item.content.strip()}")

    materials_text = "\n\n".join(material_blocks)
    allowed_sources_str = "、".join(unique_titles)

    return (
        f"{base_role}\n\n"
        "你当前处于企业知识库问答模式。请严格基于下方【参考资料】回答用户问题，并遵守以下规范：\n"
        "1. 只依据参考资料作答，严禁编造资料中未出现的数字、金额、日期或条款。\n"
        "2. 回答必须简洁、直奔重点、说人话：直接提炼核心结论（必要时用简短要点列出），"
        "不要整段照抄制度原文，也不要堆砌多余符号或客套话。\n"
        "3. 严禁在正文中暴露“切片”“Chunk”“命中数”“得分”“向量”“BM25”等任何技术术语。\n"
        f"4. 在回答最后单独另起一行，自然注明实际引用的制度来源，格式例如：参考来源：{allowed_sources_str}\n"
        "5. 若参考资料不足以回答用户的问题，请直接回复：“当前知识库中未找到相关规定。”不要自行猜测补充。\n\n"
        f"【参考资料】\n{materials_text}"
    )
