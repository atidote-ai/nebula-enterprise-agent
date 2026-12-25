"""NL2SQL 智能问数与受控导出独立 API 路由模块（V2.0，全局强制 Bearer Token 鉴权 + 导出越权防线）。

提供：
1. POST /api/v1/sql/query  : 执行完整安全受控的 NL2SQL 问数流程（严格按真实登录账号角色隔离）；
2. GET  /api/v1/sql/schema : 查看当前登录角色允许查询的业务库表结构摘要（buyer 3表 / sales 4表 / admin 7表）；
3. POST /api/v1/sql/export : 强制复用当前 JWT 角色表级白名单、SQL 安全安检门与列/标题敏感域防线导出 Excel/CSV，
                             越权或非只读语句一律硬拦截返回 HTTP 403，并全程写入 audit_logs 审计日志。
"""

import asyncio
import io
import re
import time
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pymysql.err import MySQLError

from app.core.auth import AuthenticatedUser, get_current_user
from app.core.config import settings
from app.core.rbac import RoleProfile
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
from app.services.nl2sql_service import (
    SQLValidationError,
    check_role_semantic_guard,
    execute_nl2sql_query,
    execute_sql_with_self_correction,
    validate_and_sanitize_sql,
)

router = APIRouter(prefix="/api/v1/sql", tags=["智能问数"])

# 任意角色导出列头/标题均严禁出现的系统凭据与管控表词
_SYSTEM_FORBIDDEN_EXPORT_RE = re.compile(
    r"(?:\b(?:password_hash|users|audit_logs|approval_tickets)\b|密码哈希)",
    flags=re.IGNORECASE,
)

# 非 admin 角色导出无 SQL 传入时，按角色禁查列名硬拦截
_BUYER_FORBIDDEN_EXPORT_COLS: frozenset[str] = frozenset(
    {
        "sale_unit_price",
        "total_revenue",
        "quoted_unit_price",
        "cost_unit_price",
        "gross_profit",
        "total_gross_profit",
        "profit_margin",
        "blended_profit_margin",
        "profit_record_id",
        "demand_no",
        "requested_qty",
        "fulfilled_qty",
        "order_no",
        "department_name",
    }
)

_SALES_FORBIDDEN_EXPORT_COLS: frozenset[str] = frozenset(
    {
        "purchase_unit_price",
        "cost_unit_price",
        "total_cost",
        "realized_cogs",
        "gross_profit",
        "total_gross_profit",
        "profit_margin",
        "blended_profit_margin",
        "profit_record_id",
        "supplier_name",
        "lead_time_days",
        "po_no",
        "total_procurement_cost",
        "inventory_asset_value",
    }
)


def _check_export_columns_and_title_guard(
    *,
    title: str,
    columns: list[str],
    role_profile: RoleProfile,
) -> str | None:
    """对导出标题与列名执行角色越权守卫，阻断伪造表头或跨角色敏感列导出。"""
    joined_meta = " ".join([title] + list(columns))

    sys_match = _SYSTEM_FORBIDDEN_EXPORT_RE.search(joined_meta)
    if sys_match:
        return f"严禁导出系统管控表或凭据字段（命中：{sys_match.group(0)}）"

    if role_profile.role == "admin":
        return None

    lower_cols = {c.strip().lower() for c in columns if c and c.strip()}
    if role_profile.role == "buyer":
        bad_cols = sorted(lower_cols & _BUYER_FORBIDDEN_EXPORT_COLS)
        if bad_cols:
            return (
                f"当前角色「采购专员（buyer）」严禁导出销售/需求/利润字段：{', '.join(bad_cols)}"
            )
    elif role_profile.role == "sales":
        bad_cols = sorted(lower_cols & _SALES_FORBIDDEN_EXPORT_COLS)
        if bad_cols:
            return (
                f"当前角色「销售专员（sales）」严禁导出采购成本/进价/利润字段：{', '.join(bad_cols)}"
            )

    semantic_err = check_role_semantic_guard(joined_meta, role_profile)
    if semantic_err:
        return semantic_err
    return None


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
    """接收自然语言业务提问，经真实登录角色 RBAC 鉴权与四道安全防线校验后查询 MySQL 并落库审计日志。"""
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
    summary="受控导出 SQL 查询结果为 Excel 或 CSV 文件流（强制角色表白名单与审计留痕）",
)
async def export_sql_result(
    request: SQLExportRequest,
    current_user: AuthenticatedUser = Depends(get_current_user),
) -> StreamingResponse:
    """强制校验当前 JWT 登录角色的 SQL 表级白名单、只读安全安检门及列/标题权限，越权返回 403 并写入审计日志。"""
    role_profile = current_user.role_profile
    request_id = f"exp-{uuid.uuid4().hex[:16]}"
    start_ts = time.perf_counter()
    audit_question = f"[EXPORT:{request.format}] {request.title}"
    if request.sql:
        audit_question = f"{audit_question} | SQL: {request.sql[:300]}"

    async def _log_export_audit(
        *,
        sql_status: str,
        generated_sql: str | None,
        is_blocked: bool,
        block_reason: str | None,
    ) -> None:
        latency_ms = max(1, int((time.perf_counter() - start_ts) * 1000))
        await asyncio.to_thread(
            record_audit_log,
            request_id=request_id,
            session_id=f"api-sql-export:{current_user.username}",
            user_role=role_profile.role,
            question=audit_question,
            chat_mode="sql",
            route="sql",
            sql_status=sql_status,
            generated_sql=generated_sql,
            retry_count=0,
            is_blocked=is_blocked,
            block_reason=block_reason,
            latency_ms=latency_ms,
        )

    export_columns = list(request.columns)
    export_rows = list(request.rows)
    validated_sql: str | None = None

    # 1. 若请求携带 SQL：强制走严格静态安全安检门 + 角色表白名单（越权/非只读立即 403 + 记审计）
    if request.sql:
        try:
            validated_sql = validate_and_sanitize_sql(
                request.sql,
                allowed_tables=role_profile.allowed_tables,
                role_profile=role_profile,
            )
        except SQLValidationError as exc:
            reason = str(exc)
            await _log_export_audit(
                sql_status="rejected",
                generated_sql=None,
                is_blocked=True,
                block_reason=reason,
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"导出越权或非法 SQL 已拦截：{reason}",
            ) from exc

        # 若客户端未附带已查好的 rows/columns，则直接通过只读账号 ai_reader 实时执行受控 SQL（零重试）
        if not export_rows:
            exec_result = await execute_sql_with_self_correction(
                question=audit_question,
                initial_sql=validated_sql,
                max_retries=0,
                role_profile=role_profile,
            )
            if exec_result.status == "rejected":
                reason = exec_result.reject_reason or "导出查询未通过角色数据权限校验"
                await _log_export_audit(
                    sql_status="rejected",
                    generated_sql=None,
                    is_blocked=True,
                    block_reason=reason,
                )
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"导出越权已拦截：{reason}",
                )
            if exec_result.status != "success":
                err_msg = exec_result.fallback_answer or "导出查询执行失败"
                await _log_export_audit(
                    sql_status="error",
                    generated_sql=exec_result.sql,
                    is_blocked=False,
                    block_reason=err_msg,
                )
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=err_msg,
                )
            validated_sql = exec_result.sql
            export_columns = exec_result.columns or export_columns
            export_rows = exec_result.rows

    # 2. 对导出标题与列头二次执行角色敏感域守卫（防绕过 SQL 伪造列头导出对端数据/利润）
    col_block_reason = _check_export_columns_and_title_guard(
        title=request.title,
        columns=export_columns,
        role_profile=role_profile,
    )
    if col_block_reason is not None:
        await _log_export_audit(
            sql_status="rejected",
            generated_sql=validated_sql,
            is_blocked=True,
            block_reason=col_block_reason,
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"导出权限校验未通过：{col_block_reason}",
        )

    if not export_columns:
        await _log_export_audit(
            sql_status="error",
            generated_sql=validated_sql,
            is_blocked=False,
            block_reason="未获取到可导出的有效列头",
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="未获取到可导出的有效列头",
        )

    # 3. 生成文件流并记录合规审计日志
    try:
        file_bytes, media_type, content_disposition = await asyncio.to_thread(
            build_export_file,
            title=request.title,
            columns=export_columns,
            rows=export_rows,
            export_format=request.format,
        )
    except ValueError as exc:
        await _log_export_audit(
            sql_status="error",
            generated_sql=validated_sql,
            is_blocked=False,
            block_reason=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    await _log_export_audit(
        sql_status="success",
        generated_sql=validated_sql,
        is_blocked=False,
        block_reason=None,
    )

    return StreamingResponse(
        io.BytesIO(file_bytes),
        media_type=media_type,
        headers={
            "Content-Disposition": content_disposition,
            "Content-Length": str(len(file_bytes)),
            "Cache-Control": "no-store",
        },
    )
