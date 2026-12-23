"""对话与会话记忆相关 API 路由模块。

提供基于 SSE（Server-Sent Events）的多轮流式对话接口（支持可选的企业知识库 RAG 增强），
以及会话历史查询与清理接口。
"""

import asyncio
from collections.abc import AsyncGenerator
import json
import logging
from typing import Any

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse

from app.core.config import settings
from app.schemas.chat import (
    ChatHistoryClearResponse,
    ChatHistoryResponse,
    ChatMessage,
    ChatRequest,
)
from app.services.llm_service import LLMServiceError, stream_chat
from app.services.memory_service import (
    MemoryServiceError,
    append_round,
    clear_history,
    get_history,
)
from app.services.rag_service import build_rag_system_prompt, serialize_sources_for_sse
from app.services.retrieval_service import RetrievalServiceError, search as search_knowledge

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/chat", tags=["对话"])


def _format_sse_data(payload: dict[str, Any]) -> str:
    """将字典序列化为标准 SSE data 事件帧（保留中文字符不转义）。"""
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n"


def _normalize_session_id(session_id: str) -> str:
    """校验路径参数中的 session_id 非空白并返回去除首尾空格后的值。"""
    cleaned = session_id.strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="session_id 不能为空白字符",
        )
    return cleaned


@router.post("/stream", summary="大模型多轮 SSE 流式对话（支持可选知识库 RAG）")
async def chat_stream(request: ChatRequest) -> StreamingResponse:
    """读取会话历史并结合当前提问，以标准 SSE 格式实时推送溯源数据（开启 RAG 时）与大模型回复。"""

    async def event_generator() -> AsyncGenerator[str, None]:
        # 收集本次流式输出的所有文本块，待完整成功后统一落库到 Redis
        reply_chunks: list[str] = []

        try:
            history = await get_history(request.session_id)
            effective_system_prompt = request.system_prompt

            # 仅当显式开启 use_rag=True 时执行知识库检索并推送结构化 sources；默认关闭以保持 V0.1 零回归
            if request.use_rag:
                top_k = request.rag_top_k if request.rag_top_k is not None else settings.RAG_TOP_K
                try:
                    sources = await asyncio.to_thread(
                        search_knowledge,
                        query=request.message,
                        top_k=top_k,
                        mode=request.retrieval_mode,
                    )
                except RetrievalServiceError as exc:
                    logger.error(
                        "知识库检索异常 session_id=%s mode=%s error=%s",
                        request.session_id,
                        request.retrieval_mode,
                        exc,
                    )
                    print(
                        f"[RAG ERROR] session_id={request.session_id} mode={request.retrieval_mode} detail={exc}",
                        flush=True,
                    )
                    yield _format_sse_data({"error": f"知识库检索失败：{exc}"})
                    return

                # 前后台数据分离：先单独推送结构化溯源列表供前端折叠展示，再流式输出简洁回答正文
                yield _format_sse_data({"sources": serialize_sources_for_sse(sources)})
                effective_system_prompt = build_rag_system_prompt(
                    base_system_prompt=request.system_prompt,
                    sources=sources,
                )

            async for chunk in stream_chat(
                message=request.message,
                system_prompt=effective_system_prompt,
                history=history,
            ):
                reply_chunks.append(chunk)
                yield _format_sse_data({"content": chunk})

            # 仅当流式回复完整成功且内容非空时写入 Redis，且 user 消息始终保存纯原始提问，不混入参考资料
            full_reply = "".join(reply_chunks).strip()
            if full_reply:
                await append_round(
                    session_id=request.session_id,
                    user_message=request.message,
                    assistant_message=full_reply,
                )

            # 在记忆落库后再发送 [DONE]，保证客户端收到结束标记后立即发起下一轮时能读到最新上下文
            yield "data: [DONE]\n\n"
        except (LLMServiceError, MemoryServiceError) as exc:
            # 流式响应头已发出时，通过 SSE 错误事件向调用方传达异常原因
            yield _format_sse_data({"error": str(exc)})
        except Exception as exc:
            logger.exception("流式对话服务端异常 session_id=%s", request.session_id)
            yield _format_sse_data({"error": f"服务端内部异常：{exc}"})

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            # 禁止客户端与代理缓存，确保流式数据逐块即时到达
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/history/{session_id}",
    response_model=ChatHistoryResponse,
    summary="查询会话历史记忆",
)
async def get_chat_history(session_id: str) -> ChatHistoryResponse:
    """查询指定会话当前保存在 Redis 中的多轮对话历史。"""
    normalized_id = _normalize_session_id(session_id)
    try:
        raw_messages = await get_history(normalized_id)
    except MemoryServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    messages = [ChatMessage(**item) for item in raw_messages]
    return ChatHistoryResponse(
        session_id=normalized_id,
        count=len(messages),
        messages=messages,
    )


@router.delete(
    "/history/{session_id}",
    response_model=ChatHistoryClearResponse,
    summary="清空会话历史记忆",
)
async def delete_chat_history(session_id: str) -> ChatHistoryClearResponse:
    """清空指定会话在 Redis 中保存的所有历史记录。"""
    normalized_id = _normalize_session_id(session_id)
    try:
        cleared = await clear_history(normalized_id)
    except MemoryServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return ChatHistoryClearResponse(
        session_id=normalized_id,
        cleared=cleared,
        message="已清空该会话的历史记录" if cleared else "该会话暂无可清空的历史记录",
    )
