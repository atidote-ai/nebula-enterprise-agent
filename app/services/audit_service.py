"""全链路审计日志落库、条件查询与监控聚合服务模块（V0.7）。

严格使用最小权限审计账号（ai_audit）访问 enterprise_biz.audit_logs 表，
与业务查询只读账号 ai_reader 物理隔离；审计写入均带异常隔离保护，
确保偶发数据库异常只打日志，绝不影响主对话或问数链路。
"""

from datetime import datetime
import logging
from typing import Any

from pymysql.connections import Connection
from pymysql.err import MySQLError

from app.core.rbac import ROLES
from app.db.mysql_client import get_audit_mysql_connection

logger = logging.getLogger(__name__)

KNOWN_ROUTES: tuple[str, ...] = ("chat", "rag", "sql", "hybrid", "action")


class AuditServiceError(Exception):
    """审计查询或监控聚合发生数据库异常时抛出的业务异常。"""


def _format_datetime(value: Any) -> str:
    """将 MySQL DATETIME(3) 对象统一格式化为人类可读的精确时间字符串。"""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]
    return str(value or "")


def record_audit_log(
    *,
    request_id: str,
    session_id: str,
    user_role: str,
    question: str,
    chat_mode: str,
    route: str,
    sql_status: str = "none",
    generated_sql: str | None = None,
    retry_count: int = 0,
    is_blocked: bool = False,
    block_reason: str | None = None,
    latency_ms: int = 0,
    prompt_tokens: int = 0,
    completion_tokens: int = 0,
    total_tokens: int = 0,
) -> int | None:
    """将单轮问答的全链路审计信息安全写入 audit_logs（异常完全隔离，绝不向上抛出）。"""
    safe_block_reason = block_reason[:512] if block_reason else None
    safe_session_id = (session_id or "default")[:128]
    safe_request_id = (request_id or "")[:64]
    safe_user_role = (user_role or "admin")[:32]
    safe_chat_mode = (chat_mode or "chat")[:32]
    safe_route = (route or "chat")[:32]
    safe_sql_status = (sql_status or "none")[:16]

    conn: Connection | None = None
    try:
        conn = get_audit_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO audit_logs (
                    request_id,
                    session_id,
                    user_role,
                    question,
                    chat_mode,
                    route,
                    sql_status,
                    generated_sql,
                    retry_count,
                    is_blocked,
                    block_reason,
                    latency_ms,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens
                ) VALUES (
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s,
                    %s, %s, %s, %s, %s
                )
                """,
                (
                    safe_request_id,
                    safe_session_id,
                    safe_user_role,
                    question,
                    safe_chat_mode,
                    safe_route,
                    safe_sql_status,
                    generated_sql,
                    max(0, int(retry_count or 0)),
                    1 if is_blocked else 0,
                    safe_block_reason,
                    max(0, int(latency_ms or 0)),
                    max(0, int(prompt_tokens or 0)),
                    max(0, int(completion_tokens or 0)),
                    max(0, int(total_tokens or 0)),
                ),
            )
            return int(cursor.lastrowid or 0)
    except Exception as exc:
        logger.warning(
            "审计日志落库失败（已降级忽略，不影响主响应）request_id=%s role=%s error=%s",
            safe_request_id,
            safe_user_role,
            exc,
        )
        return None
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def query_audit_logs(
    *,
    limit: int = 20,
    offset: int = 0,
    user_role: str | None = None,
    route: str | None = None,
    is_blocked: bool | None = None,
) -> tuple[int, list[dict[str, Any]]]:
    """按多条件筛选并分页查询审计日志（按 created_at 倒序、id 倒序排列）。"""
    conditions: list[str] = []
    params: list[Any] = []

    if user_role:
        conditions.append("user_role = %s")
        params.append(user_role)
    if route:
        conditions.append("route = %s")
        params.append(route)
    if is_blocked is not None:
        conditions.append("is_blocked = %s")
        params.append(1 if is_blocked else 0)

    where_clause = f"WHERE {' AND '.join(conditions)}" if conditions else ""

    conn: Connection | None = None
    try:
        conn = get_audit_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            cursor.execute(
                f"SELECT COUNT(*) AS total FROM audit_logs {where_clause}",
                tuple(params),
            )
            total_row = cursor.fetchone()
            total = int(total_row["total"] or 0) if total_row else 0

            cursor.execute(
                f"""
                SELECT
                    id,
                    request_id,
                    session_id,
                    user_role,
                    question,
                    chat_mode,
                    route,
                    sql_status,
                    generated_sql,
                    retry_count,
                    is_blocked,
                    block_reason,
                    latency_ms,
                    prompt_tokens,
                    completion_tokens,
                    total_tokens,
                    created_at
                FROM audit_logs
                {where_clause}
                ORDER BY created_at DESC, id DESC
                LIMIT %s OFFSET %s
                """,
                tuple(params + [limit, offset]),
            )
            rows = cursor.fetchall()
    except (MySQLError, OSError) as exc:
        raise AuditServiceError(f"查询审计日志失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass

    items: list[dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "id": int(row["id"]),
                "request_id": str(row["request_id"]),
                "session_id": str(row["session_id"]),
                "user_role": str(row["user_role"]),
                "question": str(row["question"]),
                "chat_mode": str(row["chat_mode"]),
                "route": str(row["route"]),
                "sql_status": str(row["sql_status"]),
                "generated_sql": row["generated_sql"],
                "retry_count": int(row["retry_count"] or 0),
                "is_blocked": bool(row["is_blocked"]),
                "block_reason": row["block_reason"],
                "latency_ms": int(row["latency_ms"] or 0),
                "prompt_tokens": int(row["prompt_tokens"] or 0),
                "completion_tokens": int(row["completion_tokens"] or 0),
                "total_tokens": int(row["total_tokens"] or 0),
                "created_at": _format_datetime(row["created_at"]),
            }
        )
    return total, items


def get_audit_metrics() -> dict[str, Any]:
    """聚合查询全链路审计监控看板核心指标（总量、拦截、重试、平均耗时、Token 与路由/角色分布）。"""
    conn: Connection | None = None
    try:
        conn = get_audit_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) AS total_requests,
                    COALESCE(SUM(CASE WHEN is_blocked = 1 THEN 1 ELSE 0 END), 0) AS blocked_requests,
                    COALESCE(SUM(retry_count), 0) AS total_sql_retries,
                    COALESCE(AVG(latency_ms), 0) AS avg_latency_ms,
                    COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                    COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                    COALESCE(SUM(total_tokens), 0) AS total_tokens
                FROM audit_logs
                """
            )
            summary = cursor.fetchone() or {}

            cursor.execute(
                """
                SELECT route, COUNT(*) AS cnt
                FROM audit_logs
                GROUP BY route
                """
            )
            route_rows = cursor.fetchall()

            cursor.execute(
                """
                SELECT user_role, COUNT(*) AS cnt
                FROM audit_logs
                GROUP BY user_role
                """
            )
            role_rows = cursor.fetchall()
    except (MySQLError, OSError) as exc:
        raise AuditServiceError(f"查询审计监控指标失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass

    total_requests = int(summary.get("total_requests") or 0)
    blocked_requests = int(summary.get("blocked_requests") or 0)
    total_sql_retries = int(summary.get("total_sql_retries") or 0)
    avg_latency_ms = round(float(summary.get("avg_latency_ms") or 0.0), 2)
    prompt_tokens = int(summary.get("prompt_tokens") or 0)
    completion_tokens = int(summary.get("completion_tokens") or 0)
    total_tokens = int(summary.get("total_tokens") or 0)

    def _ratio(cnt: int) -> float:
        return round(cnt / total_requests, 4) if total_requests > 0 else 0.0

    # 预置所有已知路由与角色分桶，保证看板前端展示结构稳定一致
    route_counts: dict[str, int] = {r: 0 for r in KNOWN_ROUTES}
    for row in route_rows:
        key = str(row["route"])
        route_counts[key] = int(row["cnt"] or 0)

    role_counts: dict[str, int] = {r: 0 for r in ROLES.keys()}
    for row in role_rows:
        key = str(row["user_role"])
        role_counts[key] = int(row["cnt"] or 0)

    return {
        "total_requests": total_requests,
        "blocked_requests": blocked_requests,
        "total_sql_retries": total_sql_retries,
        "avg_latency_ms": avg_latency_ms,
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "route_distribution": {
            key: {"count": cnt, "ratio": _ratio(cnt)}
            for key, cnt in route_counts.items()
        },
        "role_distribution": {
            key: {"count": cnt, "ratio": _ratio(cnt)}
            for key, cnt in role_counts.items()
        },
    }


def delete_audit_logs_by_session_prefix(session_prefix: str) -> int:
    """按 session_id 前缀安全删除审计测试记录（仅操作 audit_logs，用于自动化测试零污染清理）。"""
    cleaned_prefix = (session_prefix or "").strip()
    if not cleaned_prefix:
        raise ValueError("session_prefix 不能为空")

    # 转义 LIKE 通配符，防止误删其他会话审计记录
    escaped = (
        cleaned_prefix.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )
    pattern = f"{escaped}%"

    conn: Connection | None = None
    try:
        conn = get_audit_mysql_connection(autocommit=True)
        with conn.cursor() as cursor:
            deleted = cursor.execute(
                "DELETE FROM audit_logs WHERE session_id LIKE %s ESCAPE '\\\\'",
                (pattern,),
            )
            return int(deleted or 0)
    except (MySQLError, OSError) as exc:
        raise AuditServiceError(f"清理审计测试记录失败：{exc}") from exc
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass
