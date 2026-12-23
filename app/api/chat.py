"""对话与会话记忆相关 API 路由模块。

提供基于 SSE（Server-Sent Events）的多轮流式对话接口，以及会话历史查询与清理接口。
"""

from collections.abc import AsyncGenerator
import json

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse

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

router = APIRouter(prefix="/api/v1/chat", tags=["对话"])


def _format_sse_data(payload: dict[str, str]) -> str:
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


@router.post("/stream", summary="大模型多轮 SSE 流式对话")
async def chat_stream(request: ChatRequest) -> StreamingResponse:
    """读取会话历史并结合当前提问，以标准 SSE 格式实时推送大模型回复。"""

    async def event_generator() -> AsyncGenerator[str, None]:
        # 收集本次流式输出的所有文本块，待完整成功后统一落库到 Redis
        reply_chunks: list[str] = []

        try:
            history = await get_history(request.session_id)

            async for chunk in stream_chat(
                message=request.message,
                system_prompt=request.system_prompt,
                history=history,
            ):
                reply_chunks.append(chunk)
                yield _format_sse_data({"content": chunk})

            # 仅当流式回复完整成功且内容非空时写入 Redis，避免将半截回复或失败请求污染记忆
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
