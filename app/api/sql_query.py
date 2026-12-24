"""NL2SQL 智能问数独立 API 路由模块（V0.3 第 2 步）。

提供：
1. POST /api/v1/sql/query：执行完整安全受控的 NL2SQL 问数流程；
2. GET  /api/v1/sql/schema：查看当前只读业务库表结构摘要（便于联调核查）。
"""

import asyncio

from fastapi import APIRouter, HTTPException, status
from pymysql.err import MySQLError

from app.core.config import settings
from app.db.mysql_client import format_schema_summary, get_schema_metadata
from app.schemas.sql_query import SQLQueryRequest, SQLQueryResponse, SQLSchemaResponse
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
