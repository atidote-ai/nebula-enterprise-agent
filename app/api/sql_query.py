"""NL2SQL 智能问数独立 API 路由模块（V0.3 ~ V1.0，全局强制 Bearer Token 鉴权）。

提供：
1. POST /api/v1/sql/query：执行完整安全受控的 NL2SQL 问数流程（严格按真实登录账号角色隔离）；
2. GET  /api/v1/sql/schema：查看当前登录角色允许查询的业务库表结构摘要；
3. POST /api/v1/sql/export：基于结构化查询结果无状态导出 Excel（.xlsx）或 CSV（.csv）文件流。
"""

import asyncio
import io
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pymysql.err import MySQLError

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import settings
from app.db.mysql_client import format_schema_summary, get_schema_metadata
from app.schemas.sql_query import (
    SQLExportRequest,
    SQLQueryRequest,
    SQLQueryResponse,
    SQLSchemaResponse,
)
from app.services.audit_service import record_audit_log
from app.services.export_service import build_export_file
from app.services.llm_service import (
    TokenUsageAccumulator,
    reset_token_tracker,
    set_token_tracker,
)
from app.services.nl2sql_service import execute_nl2sql_query

router = APIRouter(prefix="/api/v1/sql", tags=["智能问数"])


@router.post(
    "/query",
    response_model=SQLQueryResponse,
    status_code=status.HTTP_200_OK,
    summary="执行安全受控的 NL2SQL 业务数据查询",
)
async def query_business_data(
    request: SQLQueryRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> SQLQueryResponse:
    """接收自然语言业务提问，经真实登录角色 RBAC 鉴权与三道安全防线校验后查询 MySQL 并落库审计日志。"""
    role_profile = current_user.role_profile
    request_id = f"req-{uuid.uuid4().hex[:16]}"
    start_ts = time.perf_counter()
    token_tracker = TokenUsageAccumulator()
    tracker_token = set_token_tracker(token_tracker)
    try:
        response = await execute_nl2sql_query(
            question=request.question,
            max_rows=request.max_rows,
            role_profile=role_profile,
        )
        latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))
        await asyncio.to_thread(
            record_audit_log,
            request_id=request_id,
            session_id=f"api-sql-query:{current_user.username}",
            user_role=role_profile.role,
            question=request.question,
            chat_mode="sql",
            route="sql",
            sql_status=response.status,
            generated_sql=response.sql,
            retry_count=response.retry_count,
            is_blocked=(response.status == "rejected"),
            block_reason=response.reject_reason if response.status == "rejected" else None,
            latency_ms=latency_ms,
            prompt_tokens=token_tracker.prompt_tokens,
            completion_tokens=token_tracker.completion_tokens,
            total_tokens=token_tracker.total_tokens,
        )
        return response
    finally:
        reset_token_tracker(tracker_token)


@router.get(
    "/schema",
    response_model=SQLSchemaResponse,
    status_code=status.HTTP_200_OK,
    summary="获取当前登录角色可见的业务库只读表结构摘要",
)
async def get_business_schema(
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> SQLSchemaResponse:
    """按当前登录角色允许的表白名单读取 INFORMATION_SCHEMA 并返回表结构与中文注释摘要。"""
    try:
        tables = await asyncio.to_thread(
            get_schema_metadata,
            current_user.role_profile.allowed_tables,
        )
    except (MySQLError, OSError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"读取 MySQL 业务库表结构失败：{exc}",
        ) from exc

    return SQLSchemaResponse(
        database=settings.mysql_database,
        table_count=len(tables),
        schema_summary=format_schema_summary(tables),
        tables=tables,
    )


@router.post(
    "/export",
    status_code=status.HTTP_200_OK,
    summary="将结构化 SQL 查询结果无状态导出为 Excel 或 CSV 文件流",
)
async def export_sql_result(
    request: SQLExportRequest,
    _: AuthenticatedUser = Depends(get_current_user),
) -> StreamingResponse:
    """直接基于调用方传入的 title、columns、rows 生成 xlsx 或 utf-8-sig csv 下载文件流。"""
    try:
        file_bytes, media_type, content_disposition = await asyncio.to_thread(
            build_export_file,
            title=request.title,
            columns=request.columns,
            rows=request.rows,
            export_format=request.format,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    return StreamingResponse(
        io.BytesIO(file_bytes),
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition,
            "Content-Length": str(len(file_bytes)),
            "Cache-Control": "no-store",
        },
    )
