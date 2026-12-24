"""NL2SQL 智能问数独立 API 路由模块（V0.3 ~ V0.5）。

提供：
1. POST /api/v1/sql/query：执行完整安全受控的 NL2SQL 问数流程；
2. GET  /api/v1/sql/schema：查看当前只读业务库表结构摘要（便于联调核查）；
3. POST /api/v1/sql/export：基于结构化查询结果无状态导出 Excel（.xlsx）或 CSV（.csv）文件流。
"""

import asyncio
import io

from fastapi import APIRouter, HTTPException, status
from fastapi.responses import StreamingResponse
from pymysql.err import MySQLError

from app.core.config import settings
from app.db.mysql_client import format_schema_summary, get_schema_metadata
from app.schemas.sql_query import (
    SQLExportRequest,
    SQLQueryRequest,
    SQLQueryResponse,
    SQLSchemaResponse,
)
from app.services.export_service import build_export_file
from app.services.nl2sql_service import execute_nl2sql_query

router = APIRouter(prefix="/api/v1/sql", tags=["智能问数"])


@router.post(
    "/query",
    response_model=SQLQueryResponse,
    status_code=status.HTTP_200_OK,
    summary="执行安全受控的 NL2SQL 业务数据查询",
)
async def query_business_data(request: SQLQueryRequest) -> SQLQueryResponse:
    """接收自然语言业务提问，经三道安全防线校验后查询 MySQL 并返回中文结论与明细数据。"""
    return await execute_nl2sql_query(
        question=request.question,
        max_rows=request.max_rows,
    )


@router.get(
    "/schema",
    response_model=SQLSchemaResponse,
    status_code=status.HTTP_200_OK,
    summary="获取当前业务库只读表结构摘要",
)
async def get_business_schema() -> SQLSchemaResponse:
    """读取 INFORMATION_SCHEMA 并返回当前业务库的表结构、字段类型与中文注释摘要。"""
    try:
        tables = await asyncio.to_thread(get_schema_metadata)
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
async def export_sql_result(request: SQLExportRequest) -> StreamingResponse:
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
