"""对话与会话记忆相关 API 路由模块（V1.0，全局强制 Bearer Token 鉴权与 Redis 账号级会话硬隔离）。

提供基于 SSE（Server-Sent Events）的统一多轮流式对话接口（支持普通对话、企业知识库 RAG、
NL2SQL 业务查库、SQL + RAG 复合多工具协同 hybrid、HITL 受控审批草稿生成 action 以及 auto 智能意图路由），
以及严格按登录账号隔离的会话历史与会话列表管理接口。
"""

import asyncio
from collections.abc import AsyncGenerator
import json
import logging
import time
from typing import Any
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import settings
from app.schemas.chat import (
    ChatHistoryClearResponse,
    ChatHistoryResponse,
    ChatMessage,
    ChatRequest,
    ChatSessionDeleteResponse,
    ChatSessionListResponse,
    ChatSessionMeta,
)
from app.services.agent_service import run_hybrid_agent_stream
from app.services.audit_service import record_audit_log
from app.services.llm_service import (
    LLMServiceError,
    TokenUsageAccumulator,
    reset_token_tracker,
    set_token_tracker,
    stream_chat,
)
from app.services.memory_service import (
    MemoryServiceError,
    SessionForbiddenError,
    append_round,
    clear_history,
    delete_session,
    get_history,
    list_sessions,
    verify_session_ownership,
)
from app.services.nl2sql_service import (
    NL2SQLExecutionResult,
    check_role_semantic_guard,
    run_nl2sql_query,
    stream_sql_answer,
)
from app.services.rag_service import build_rag_system_prompt, serialize_sources_for_sse
from app.services.retrieval_service import RetrievalServiceError, search as search_knowledge
from app.services.router_service import plan_hybrid_queries, route_intent
from app.services.workflow_service import run_action_workflow_stream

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


async def _resolve_chat_route(
    request: ChatRequest,
    history: list[dict[str, str]],
) -> tuple[str, str, dict[str, str] | None]:
    """按兼容优先级解析最终执行通道（chat / rag / sql / hybrid / action）、路由理由及可选子任务计划。"""
    if request.chat_mode is None:
        if request.use_rag:
            return "rag", "按兼容参数 use_rag=True 路由至企业知识库", None
        return "chat", "按默认对话模式（use_rag=False）路由至普通对话", None

    if request.chat_mode == "auto":
        route_result = await route_intent(question=request.message, history=history)
        return route_result["route"], route_result["reason"], route_result.get("plan")

    if request.chat_mode == "hybrid":
        plan = await plan_hybrid_queries(question=request.message, history=history)
        return "hybrid", "调用方显式指定 chat_mode=hybrid", plan

    return request.chat_mode, f"调用方显式指定 chat_mode={request.chat_mode}", None


@router.post(
    "/stream",
    summary="大模型统一多轮 SSE 流式对话（全局 Bearer 鉴权 + 账号级会话隔离）",
)
async def chat_stream(
    request: ChatRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> StreamingResponse:
    """先校验会话归属权（跨账号访问立即返回 HTTP 403），再按真实登录角色权限执行对应通道并流式推送事件。"""
    role_profile = current_user.role_profile

    # 在开启 SSE 流式响应前强校验会话归属权，确保跨账号续聊他人 session_id 时直接返回 HTTP 403
    try:
        await verify_session_ownership(request.session_id, current_user.username)
    except SessionForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except MemoryServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    requested_chat_mode = (
        request.chat_mode
        if request.chat_mode is not None
        else ("rag" if request.use_rag else "chat")
    )

    async def event_generator() -> AsyncGenerator[str, None]:
        reply_chunks: list[str] = []
        request_id = f"req-{uuid.uuid4().hex[:16]}"
        start_ts = time.perf_counter()
        token_tracker = TokenUsageAccumulator()
        tracker_token = set_token_tracker(token_tracker)

        resolved_route = "chat"
        sql_status = "none"
        generated_sql: str | None = None
        retry_count = 0
        is_blocked = False
        block_reason: str | None = None
        audit_written = False

        async def _persist_audit_safe(latency_ms: int) -> None:
            nonlocal audit_written
            if audit_written:
                return
            audit_written = True
            await asyncio.to_thread(
                record_audit_log,
                request_id=request_id,
                session_id=request.session_id,
                user_role=role_profile.role,
                question=request.message,
                chat_mode=requested_chat_mode,
                route=resolved_route,
                sql_status=sql_status,
                generated_sql=generated_sql,
                retry_count=retry_count,
                is_blocked=is_blocked,
                block_reason=block_reason,
                latency_ms=latency_ms,
                prompt_tokens=token_tracker.prompt_tokens,
                completion_tokens=token_tracker.completion_tokens,
                total_tokens=token_tracker.total_tokens,
            )

        try:
            history = await get_history(request.session_id, current_user.username)

            # 前置语义防越权守卫：在路由与大模型生成之前直接零重试拦截跨角色利润/对端价格查询
            # （保留明确请求发起受控审批单给 action 通道审计拦截，以及显式纯文档合规查询）
            if requested_chat_mode in ("auto", "sql", "hybrid"):
                semantic_block_reason = check_role_semantic_guard(request.message, role_profile)
                if semantic_block_reason is not None:
                    resolved_route = "sql"
                    sql_status = "rejected"
                    retry_count = 0
                    is_blocked = True
                    block_reason = semantic_block_reason

                    rejected_exec = NL2SQLExecutionResult(
                        question=request.message.strip(),
                        status="rejected",
                        sql=None,
                        reject_reason=semantic_block_reason,
                        fallback_answer=f"抱歉，越权数据查询已被安全防线拦截：{semantic_block_reason}",
                        retry_count=0,
                        data_scope=role_profile.data_scope,
                    )
                    yield _format_sse_data(
                        {
                            "route": "sql",
                            "reason": "触发角色数据权限语义防越权前置拦截",
                        }
                    )
                    yield _format_sse_data({"sql_result": rejected_exec.to_sse_payload()})
                    reply_chunks.append(rejected_exec.fallback_answer or "")
                    yield _format_sse_data({"content": rejected_exec.fallback_answer or ""})

                    full_reply = "".join(reply_chunks).strip()
                    if full_reply:
                        await append_round(
                            session_id=request.session_id,
                            user_message=request.message,
                            assistant_message=full_reply,
                            owner_username=current_user.username,
                        )
                    latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))
                    await _persist_audit_safe(latency_ms)
                    yield _format_sse_data(
                        {
                            "metrics": {
                                "request_id": request_id,
                                "username": current_user.username,
                                "user_role": role_profile.role,
                                "latency_ms": latency_ms,
                                "prompt_tokens": token_tracker.prompt_tokens,
                                "completion_tokens": token_tracker.completion_tokens,
                                "total_tokens": token_tracker.total_tokens,
                            }
                        }
                    )
                    yield "data: [DONE]\n\n"
                    return

            resolved_route, route_reason, route_plan = await _resolve_chat_route(request, history)

            route_event: dict[str, Any] = {"route": resolved_route, "reason": route_reason}
            if resolved_route == "hybrid" and route_plan:
                route_event["plan"] = route_plan
            yield _format_sse_data(route_event)

            if resolved_route == "hybrid":
                effective_plan = route_plan or {
                    "sql_query": request.message,
                    "rag_query": request.message,
                }
                async for event_payload in run_hybrid_agent_stream(
                    question=request.message,
                    plan=effective_plan,
                    history=history,
                    session_id=request.session_id,
                    base_system_prompt=request.system_prompt,
                    rag_top_k=request.rag_top_k,
                    retrieval_mode=request.retrieval_mode,
                    role_profile=role_profile,
                ):
                    if "error" in event_payload:
                        err_latency = max(1, int((time.perf_counter() - start_ts) * 1000))
                        await _persist_audit_safe(err_latency)
                        yield _format_sse_data(event_payload)
                        return
                    if "sql_result" in event_payload and isinstance(event_payload["sql_result"], dict):
                        sql_meta = event_payload["sql_result"]
                        sql_status = str(sql_meta.get("status") or "none")
                        generated_sql = sql_meta.get("sql")
                        retry_count = int(sql_meta.get("retry_count") or 0)
                        if sql_status == "rejected":
                            is_blocked = True
                            block_reason = sql_meta.get("reject_reason")
                    if "content" in event_payload and event_payload["content"]:
                        reply_chunks.append(event_payload["content"])
                    yield _format_sse_data(event_payload)

            elif resolved_route == "action":
                planned_ticket_type = (
                    route_plan.get("ticket_type") if isinstance(route_plan, dict) else None
                )
                async for event_payload in run_action_workflow_stream(
                    question=request.message,
                    session_id=request.session_id,
                    current_user=current_user,
                    history=history,
                    planned_ticket_type=planned_ticket_type,
                    base_system_prompt=request.system_prompt,
                    retrieval_mode=request.retrieval_mode,
                ):
                    if "_audit_block" in event_payload:
                        block_meta = event_payload["_audit_block"]
                        is_blocked = bool(block_meta.get("is_blocked", True))
                        block_reason = block_meta.get("block_reason")
                        continue
                    if "error" in event_payload:
                        err_latency = max(1, int((time.perf_counter() - start_ts) * 1000))
                        await _persist_audit_safe(err_latency)
                        yield _format_sse_data(event_payload)
                        return
                    if "sql_result" in event_payload and isinstance(event_payload["sql_result"], dict):
                        sql_meta = event_payload["sql_result"]
                        sql_status = str(sql_meta.get("status") or "none")
                        generated_sql = sql_meta.get("sql")
                        retry_count = int(sql_meta.get("retry_count") or 0)
                        if sql_status == "rejected":
                            is_blocked = True
                            block_reason = sql_meta.get("reject_reason")
                    if "content" in event_payload and event_payload["content"]:
                        reply_chunks.append(event_payload["content"])
                    yield _format_sse_data(event_payload)

            elif resolved_route == "sql":
                sql_exec = await run_nl2sql_query(
                    question=request.message,
                    history=history,
                    role_profile=role_profile,
                )
                sql_status = sql_exec.status
                generated_sql = sql_exec.sql
                retry_count = sql_exec.retry_count
                if sql_exec.status == "rejected":
                    is_blocked = True
                    block_reason = sql_exec.reject_reason
                yield _format_sse_data({"sql_result": sql_exec.to_sse_payload()})

                async for chunk in stream_sql_answer(
                    sql_exec,
                    base_system_prompt=request.system_prompt,
                ):
                    reply_chunks.append(chunk)
                    yield _format_sse_data({"content": chunk})

            elif resolved_route == "rag":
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
                    err_latency = max(1, int((time.perf_counter() - start_ts) * 1000))
                    await _persist_audit_safe(err_latency)
                    yield _format_sse_data({"error": f"知识库检索失败：{exc}"})
                    return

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

            else:
                async for chunk in stream_chat(
                    message=request.message,
                    system_prompt=request.system_prompt,
                    history=history,
                ):
                    reply_chunks.append(chunk)
                    yield _format_sse_data({"content": chunk})

            full_reply = "".join(reply_chunks).strip()
            if full_reply:
                await append_round(
                    session_id=request.session_id,
                    user_message=request.message,
                    assistant_message=full_reply,
                    owner_username=current_user.username,
                )

            latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))
            await _persist_audit_safe(latency_ms)
            yield _format_sse_data(
                {
                    "metrics": {
                        "request_id": request_id,
                        "username": current_user.username,
                        "user_role": role_profile.role,
                        "latency_ms": latency_ms,
                        "prompt_tokens": token_tracker.prompt_tokens,
                        "completion_tokens": token_tracker.completion_tokens,
                        "total_tokens": token_tracker.total_tokens,
                    }
                }
            )

            yield "data: [DONE]\n\n"
        except (LLMServiceError, MemoryServiceError, SessionForbiddenError) as exc:
            err_latency = max(1, int((time.perf_counter() - start_ts) * 1000))
            await _persist_audit_safe(err_latency)
            yield _format_sse_data({"error": str(exc)})
        except Exception as exc:
            logger.exception("流式对话服务端异常 session_id=%s", request.session_id)
            err_latency = max(1, int((time.perf_counter() - start_ts) * 1000))
            await _persist_audit_safe(err_latency)
            yield _format_sse_data({"error": f"服务端内部异常：{exc}"})
        finally:
            reset_token_tracker(tracker_token)

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@router.get(
    "/history/{session_id}",
    response_model=ChatHistoryResponse,
    summary="查询本人会话历史记忆（跨账号访问返回 403）",
)
async def get_chat_history(
    session_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> ChatHistoryResponse:
    """校验会话归属权后返回当前登录账号的多轮对话历史。"""
    normalized_id = _normalize_session_id(session_id)
    try:
        raw_messages = await get_history(normalized_id, current_user.username)
    except SessionForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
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
    summary="清空本人会话历史记忆（跨账号访问返回 403）",
)
async def delete_chat_history(
    session_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> ChatHistoryClearResponse:
    """校验会话归属权后清空指定会话在 Redis 中的历史记录并同步清理索引。"""
    normalized_id = _normalize_session_id(session_id)
    try:
        cleared = await clear_history(normalized_id, current_user.username)
    except SessionForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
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


@router.get(
    "/sessions",
    response_model=ChatSessionListResponse,
    summary="获取当前登录账号专属的活跃会话列表",
)
async def get_chat_sessions(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> ChatSessionListResponse:
    """按最近更新时间（updated_at）倒序仅返回当前登录账号自己的活跃会话列表。"""
    try:
        raw_sessions = await list_sessions(current_user.username)
    except MemoryServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    sessions = [ChatSessionMeta(**item) for item in raw_sessions]
    return ChatSessionListResponse(
        total=len(sessions),
        sessions=sessions,
    )


@router.delete(
    "/sessions/{session_id}",
    response_model=ChatSessionDeleteResponse,
    summary="删除本人指定会话及其元数据（跨账号访问返回 403）",
)
async def delete_chat_session(
    session_id: str,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> ChatSessionDeleteResponse:
    """校验会话归属权后同步删除指定会话的消息记录与 Redis 账号专属索引。"""
    normalized_id = _normalize_session_id(session_id)
    try:
        deleted = await delete_session(normalized_id, current_user.username)
    except SessionForbiddenError as exc:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except MemoryServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return ChatSessionDeleteResponse(
        session_id=normalized_id,
        deleted=deleted,
        message="已删除该会话及其元数据" if deleted else "未找到可删除的会话记录",
    )
