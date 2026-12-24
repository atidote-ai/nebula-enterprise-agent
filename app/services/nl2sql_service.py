"""安全受控的 NL2SQL 智能问数核心服务（V0.3 ~ V0.6）。

实现完整三道安全防线、执行报错自动纠错重试（Self-Correction）与自然语言闭环：
1. 模型意图约束与 Schema 注入（单条 MySQL SELECT 生成，越权或无关请求直接输出 REJECT 标记）；
2. 严格 SQL 静态安检门 `validate_and_sanitize_sql`（去 Markdown 包裹、禁多语句、禁注释、
   词边界高危关键字拦截、表名白名单 + CTE 别名解析、强制 LIMIT 安全上限）；
3. MySQL 只读账号 `ai_reader` 受控执行（显式读超时 + JSON 类型安全序列化）；
4. 安全优先的自动纠错闭环：安全拦截零重试；仅当合法只读 SQL 在 MySQL 执行期抛出非权限类报错时，
   自动携带真实 Schema 与 MySQL 报错信息重写 SQL（最多重试 2 次，每次重走完整安检门）。
"""

import asyncio
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
import json
import logging
import re
from typing import Any

from pymysql.err import MySQLError

from app.core.config import settings
from app.db.mysql_client import get_mysql_connection, get_schema_summary
from app.schemas.sql_query import SQLQueryResponse, SQLQueryStatus
from app.services.llm_service import LLMServiceError, chat_once, stream_chat

logger = logging.getLogger(__name__)

# MySQL 执行报错自动纠错最大重试次数（总计最多执行 1 + 2 = 3 次）
DEFAULT_SQL_MAX_RETRIES: int = 2

# 允许查询的业务表白名单（仅开放当前业务库的三张业务表）
ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "departments",
        "products",
        "sales_orders",
    }
)

# 严禁在只读 SQL 中出现的高危关键字、函数及系统库名（按完整词/标识符匹配）
FORBIDDEN_KEYWORDS: frozenset[str] = frozenset(
    {
        "INSERT",
        "UPDATE",
        "DELETE",
        "DROP",
        "ALTER",
        "TRUNCATE",
        "CREATE",
        "REPLACE",
        "GRANT",
        "REVOKE",
        "CALL",
        "EXEC",
        "EXECUTE",
        "PREPARE",
        "DEALLOCATE",
        "OUTFILE",
        "DUMPFILE",
        "LOAD_FILE",
        "SLEEP",
        "BENCHMARK",
        "INFORMATION_SCHEMA",
        "MYSQL",
        "PERFORMANCE_SCHEMA",
        "SYS",
        "LOCK",
    }
)

# 内部语法允许使用 FROM 关键字的内置函数（其后接字段/表达式而非数据表名）
_FROM_SYNTAX_FUNCTIONS: frozenset[str] = frozenset(
    {
        "EXTRACT",
        "TRIM",
        "SUBSTRING",
        "SUBSTR",
        "POSITION",
    }
)

# 结束 FROM 子句扫描的顶层关键字集合
_FROM_CLAUSE_TERMINATORS: frozenset[str] = frozenset(
    {
        "WHERE",
        "GROUP",
        "HAVING",
        "ORDER",
        "LIMIT",
        "UNION",
        "EXCEPT",
        "INTERSECT",
        "WINDOW",
        "FOR",
        "INTO",
    }
)

# MySQL 权限拒绝类错误码（用于识别数据库第三道防线的物理拦截）
_MYSQL_ACCESS_DENIED_CODES: frozenset[int] = frozenset({1044, 1045, 1142, 1143})

# 匹配整段 Markdown 代码块（如 ```sql ... ```）
_MARKDOWN_FENCE_RE = re.compile(
    r"^```(?:[a-zA-Z0-9_-]+)?\s*\r?\n?(.*?)\r?\n?```$",
    flags=re.DOTALL,
)


class SQLValidationError(ValueError):
    """SQL 安全校验未通过时抛出的业务异常。"""


@dataclass
class NL2SQLExecutionResult:
    """NL2SQL 前半段（SQL 生成 + 安全校验 + 只读执行）的结构化中间结果。

    供独立接口 `/api/v1/sql/query`（非流式）与统一对话接口 `/api/v1/chat/stream`（流式）共同复用。
    """

    question: str
    status: SQLQueryStatus
    sql: str | None = None
    columns: list[str] = field(default_factory=list)
    rows: list[dict[str, Any]] = field(default_factory=list)
    row_count: int = 0
    truncated: bool = False
    reject_reason: str | None = None
    fallback_answer: str | None = None
    retry_count: int = 0

    def to_sse_payload(self) -> dict[str, Any]:
        """构造推送给前端的 SSE sql_result 结构化元事件负载（受 SQL_MAX_ROWS 限制，不入 Redis）。"""
        max_rows = settings.SQL_MAX_ROWS
        limited_rows = self.rows[:max_rows]
        payload: dict[str, Any] = {
            "status": self.status,
            "sql": self.sql,
            "columns": list(self.columns),
            "rows": limited_rows,
            "row_count": len(limited_rows) if self.rows else self.row_count,
            "truncated": self.truncated or (len(self.rows) > max_rows),
            "retry_count": self.retry_count,
        }
        if self.reject_reason:
            payload["reject_reason"] = self.reject_reason
        return payload


@dataclass(frozen=True)
class _SqlToken:
    """轻量 SQL 词法单元，记录类型、文本及原始字符起止偏移。"""

    kind: str  # WORD | IDENT | STRING | NUMBER | SYS_VAR | SYMBOL
    value: str
    start: int
    end: int

    @property
    def upper(self) -> str:
        return self.value.upper()


def _strip_markdown_fences(raw_sql: str) -> str:
    """清理模型输出中可能附带的 Markdown 代码块包裹。"""
    text = raw_sql.strip()
    match = _MARKDOWN_FENCE_RE.match(text)
    if match:
        return match.group(1).strip()
    return text


def _tokenize_sql(sql: str) -> list[_SqlToken]:
    """将已过滤注释的 SQL 文本切分为词法单元，用于精确语法校验与白名单解析。"""
    tokens: list[_SqlToken] = []
    idx = 0
    length = len(sql)

    while idx < length:
        ch = sql[idx]
        if ch.isspace():
            idx += 1
            continue

        # 单引号或双引号字符串字面量（跳过内部内容，避免误判业务字面量）
        if ch in ("'", '"'):
            quote = ch
            start = idx
            idx += 1
            closed = False
            while idx < length:
                cur = sql[idx]
                if cur == "\\" and idx + 1 < length:
                    idx += 2
                    continue
                if cur == quote:
                    # 兼容 SQL 双写引号转义（'' 或 ""）
                    if idx + 1 < length and sql[idx + 1] == quote:
                        idx += 2
                        continue
                    idx += 1
                    closed = True
                    break
                idx += 1
            if not closed:
                raise SQLValidationError("SQL 存在未闭合的字符串引号")
            tokens.append(_SqlToken("STRING", sql[start:idx], start, idx))
            continue

        # 反引号标识符（如 `sales_orders`）
        if ch == "`":
            start = idx
            idx += 1
            chars: list[str] = []
            closed = False
            while idx < length:
                cur = sql[idx]
                if cur == "`":
                    if idx + 1 < length and sql[idx + 1] == "`":
                        chars.append("`")
                        idx += 2
                        continue
                    idx += 1
                    closed = True
                    break
                chars.append(cur)
                idx += 1
            if not closed:
                raise SQLValidationError("SQL 存在未闭合的反引号标识符")
            ident_name = "".join(chars).strip()
            if not ident_name:
                raise SQLValidationError("SQL 包含空的反引号标识符")
            tokens.append(_SqlToken("IDENT", ident_name, start, idx))
            continue

        # 系统变量前缀 @@（防止读取 @@version / @@datadir 等系统敏感变量）
        if ch == "@" and idx + 1 < length and sql[idx + 1] == "@":
            tokens.append(_SqlToken("SYS_VAR", "@@", idx, idx + 2))
            idx += 2
            continue

        # 关键字或未加引号的标识符（兼容中文别名）
        if ch.isalpha() or ch == "_":
            start = idx
            idx += 1
            while idx < length and (sql[idx].isalnum() or sql[idx] in ("_", "$")):
                idx += 1
            tokens.append(_SqlToken("WORD", sql[start:idx], start, idx))
            continue

        # 数字字面量
        if ch.isdigit():
            start = idx
            idx += 1
            while idx < length and sql[idx].isdigit():
                idx += 1
            if idx < length and sql[idx] == "." and idx + 1 < length and sql[idx + 1].isdigit():
                idx += 1
                while idx < length and sql[idx].isdigit():
                    idx += 1
            tokens.append(_SqlToken("NUMBER", sql[start:idx], start, idx))
            continue

        # 其余单字符符号（括号、逗号、点号、运算符等）
        tokens.append(_SqlToken("SYMBOL", ch, idx, idx + 1))
        idx += 1

    return tokens


def _skip_parenthesized(tokens: list[_SqlToken], open_idx: int) -> int:
    """给定左括号下标，返回对应右括号之后的下一个 token 下标。"""
    depth = 0
    idx = open_idx
    total = len(tokens)
    while idx < total:
        tok = tokens[idx]
        if tok.kind == "SYMBOL" and tok.value == "(":
            depth += 1
        elif tok.kind == "SYMBOL" and tok.value == ")":
            depth -= 1
            if depth == 0:
                return idx + 1
        idx += 1
    raise SQLValidationError("SQL 括号未正确闭合")


def _extract_cte_names(tokens: list[_SqlToken]) -> set[str]:
    """解析顶层 WITH [RECURSIVE] 子句中定义的 CTE 别名集合（统一小写）。"""
    cte_names: set[str] = set()
    if not tokens or tokens[0].kind != "WORD" or tokens[0].upper != "WITH":
        return cte_names

    idx = 1
    total = len(tokens)
    if idx < total and tokens[idx].kind == "WORD" and tokens[idx].upper == "RECURSIVE":
        idx += 1

    while idx < total:
        if tokens[idx].kind not in ("WORD", "IDENT"):
            raise SQLValidationError("WITH CTE 语法非法：缺少有效的 CTE 名称")
        cte_name = tokens[idx].value.lower()
        cte_names.add(cte_name)
        idx += 1

        # 跳过可选的 CTE 列名列表：cte_name (col1, col2)
        if idx < total and tokens[idx].kind == "SYMBOL" and tokens[idx].value == "(":
            idx = _skip_parenthesized(tokens, idx)

        if idx >= total or tokens[idx].kind != "WORD" or tokens[idx].upper != "AS":
            raise SQLValidationError(f"WITH CTE `{cte_name}` 缺少 AS 关键字")
        idx += 1

        # 兼容 MySQL 8 的 [NOT] MATERIALIZED 提示（虽少见，但提前安全跳过）
        if idx < total and tokens[idx].kind == "WORD" and tokens[idx].upper == "NOT":
            idx += 1
        if idx < total and tokens[idx].kind == "WORD" and tokens[idx].upper == "MATERIALIZED":
            idx += 1

        if idx >= total or tokens[idx].kind != "SYMBOL" or tokens[idx].value != "(":
            raise SQLValidationError(f"WITH CTE `{cte_name}` 缺少括号包裹的子查询")
        idx = _skip_parenthesized(tokens, idx)

        if idx < total and tokens[idx].kind == "SYMBOL" and tokens[idx].value == ",":
            idx += 1
            continue
        break

    return cte_names


def _read_table_ref(tokens: list[_SqlToken], start_idx: int) -> tuple[str | None, str, int]:
    """从指定位置读取表引用（支持 `table` 或 `schema.table`），返回 (schema, table, next_idx)。"""
    total = len(tokens)
    if start_idx >= total or tokens[start_idx].kind not in ("WORD", "IDENT"):
        raise SQLValidationError("FROM / JOIN 子句后缺少合法的数据表名")

    first_name = tokens[start_idx].value.lower()
    next_idx = start_idx + 1

    # 兼容库名限定写法（如 `enterprise_biz`.`sales_orders`）
    if (
        next_idx + 1 < total
        and tokens[next_idx].kind == "SYMBOL"
        and tokens[next_idx].value == "."
        and tokens[next_idx + 1].kind in ("WORD", "IDENT")
    ):
        second_name = tokens[next_idx + 1].value.lower()
        return first_name, second_name, next_idx + 2

    return None, first_name, next_idx


def _validate_table_whitelist(tokens: list[_SqlToken], cte_names: set[str]) -> None:
    """校验 SQL 中全部 FROM / JOIN 引用的数据表是否均在允许的白名单内。"""
    allowed_db = settings.mysql_database.lower()
    referenced_base_tables: set[str] = set()
    # 栈记录每一层括号是否属于 EXTRACT/TRIM/SUBSTRING 等内置 FROM 语法函数
    func_from_paren_stack: list[bool] = []

    def _check_table_ref(schema_name: str | None, table_name: str) -> None:
        if schema_name is not None:
            if schema_name != allowed_db or table_name not in ALLOWED_TABLES:
                raise SQLValidationError(
                    f"禁止访问白名单之外的库表：{schema_name}.{table_name}"
                )
            referenced_base_tables.add(table_name)
            return

        if table_name in ALLOWED_TABLES:
            referenced_base_tables.add(table_name)
            return
        if table_name in cte_names:
            return
        raise SQLValidationError(
            f"禁止访问白名单之外的数据表：{table_name}（仅允许查询 departments、products、sales_orders）"
        )

    total = len(tokens)
    for idx, tok in enumerate(tokens):
        if tok.kind == "SYMBOL" and tok.value == "(":
            prev_tok = tokens[idx - 1] if idx > 0 else None
            is_from_func = bool(
                prev_tok
                and prev_tok.kind == "WORD"
                and prev_tok.upper in _FROM_SYNTAX_FUNCTIONS
            )
            func_from_paren_stack.append(is_from_func)
            continue

        if tok.kind == "SYMBOL" and tok.value == ")":
            if not func_from_paren_stack:
                raise SQLValidationError("SQL 存在多余的右括号")
            func_from_paren_stack.pop()
            continue

        if tok.kind != "WORD":
            continue

        # 校验 JOIN 后的表名（派生子查询由外层遍历自动进入内部校验）
        if tok.upper == "JOIN":
            next_idx = idx + 1
            if next_idx >= total:
                raise SQLValidationError("JOIN 子句后缺少表名")
            if tokens[next_idx].kind == "SYMBOL" and tokens[next_idx].value == "(":
                continue
            schema_name, table_name, _ = _read_table_ref(tokens, next_idx)
            _check_table_ref(schema_name, table_name)
            continue

        # 校验 FROM 后的主表及逗号连接表（自动跳过 EXTRACT(... FROM ...) 等函数内 FROM）
        if tok.upper == "FROM":
            if func_from_paren_stack and func_from_paren_stack[-1]:
                continue

            j = idx + 1
            rel_depth = 0
            expect_table = True

            while j < total:
                cur = tokens[j]
                if rel_depth == 0:
                    if expect_table:
                        if cur.kind == "SYMBOL" and cur.value == "(":
                            j = _skip_parenthesized(tokens, j)
                            expect_table = False
                            continue
                        schema_name, table_name, j = _read_table_ref(tokens, j)
                        _check_table_ref(schema_name, table_name)
                        expect_table = False
                        continue

                    if cur.kind == "SYMBOL" and cur.value == ")":
                        break
                    if cur.kind == "WORD" and cur.upper in _FROM_CLAUSE_TERMINATORS:
                        break
                    if cur.kind == "SYMBOL" and cur.value == ",":
                        # 捕获隐式逗号连接（如 FROM products, mysql.user）
                        expect_table = True
                        j += 1
                        continue
                    if cur.kind == "SYMBOL" and cur.value == "(":
                        rel_depth += 1
                        j += 1
                        continue
                    j += 1
                else:
                    if cur.kind == "SYMBOL" and cur.value == "(":
                        rel_depth += 1
                    elif cur.kind == "SYMBOL" and cur.value == ")":
                        rel_depth -= 1
                    j += 1

    if func_from_paren_stack:
        raise SQLValidationError("SQL 存在未闭合的左括号")

    if not referenced_base_tables:
        raise SQLValidationError(
            "查询必须引用允许的业务表（departments、products、sales_orders）"
        )


def _enforce_limit(
    cleaned_sql: str,
    tokens: list[_SqlToken],
    max_rows: int,
) -> tuple[str, str, int, bool]:
    """强制为顶层查询施加 LIMIT 上限。

    Returns:
        (sanitized_sql, probe_sql, effective_limit, should_check_truncation):
        - sanitized_sql: 展示并记录的合规只读 SQL（LIMIT <= max_rows）；
        - probe_sql: 内部执行用探测 SQL（当 LIMIT 由系统自动追加或截断时多探 1 行以精准判定 truncated）；
        - effective_limit: 最终返回的最大行数；
        - should_check_truncation: 是否需要依据多探 1 行来设置 truncated 标记。
    """
    depth = 0
    last_top_limit_idx: int | None = None
    for idx, tok in enumerate(tokens):
        if tok.kind == "SYMBOL" and tok.value == "(":
            depth += 1
        elif tok.kind == "SYMBOL" and tok.value == ")":
            depth -= 1
        elif depth == 0 and tok.kind == "WORD" and tok.upper == "LIMIT":
            last_top_limit_idx = idx

    # 情况 1：原 SQL 无顶层 LIMIT，自动追加安全上限
    if last_top_limit_idx is None:
        return (
            f"{cleaned_sql} LIMIT {max_rows}",
            f"{cleaned_sql} LIMIT {max_rows + 1}",
            max_rows,
            True,
        )

    tail = tokens[last_top_limit_idx + 1 :]

    def _parse_non_negative_int(tok: _SqlToken) -> int:
        if tok.kind != "NUMBER" or "." in tok.value:
            raise SQLValidationError("LIMIT 参数必须为合法整数")
        return int(tok.value)

    def _replace_span(text: str, start: int, end: int, replacement: str) -> str:
        return f"{text[:start]}{replacement}{text[end:]}"

    # 情况 2：LIMIT <count>
    if len(tail) == 1:
        count_tok = tail[0]
        count = _parse_non_negative_int(count_tok)
        if count <= 0:
            raise SQLValidationError("LIMIT 行数必须为正整数")
        if count > max_rows:
            return (
                _replace_span(cleaned_sql, count_tok.start, count_tok.end, str(max_rows)),
                _replace_span(cleaned_sql, count_tok.start, count_tok.end, str(max_rows + 1)),
                max_rows,
                True,
            )
        return cleaned_sql, cleaned_sql, count, False

    # 情况 3：LIMIT <offset>, <count>
    if (
        len(tail) == 3
        and tail[1].kind == "SYMBOL"
        and tail[1].value == ","
    ):
        offset = _parse_non_negative_int(tail[0])
        count_tok = tail[2]
        count = _parse_non_negative_int(count_tok)
        if offset < 0 or count <= 0:
            raise SQLValidationError("LIMIT 偏移量或行数参数非法")
        if count > max_rows:
            return (
                _replace_span(cleaned_sql, count_tok.start, count_tok.end, str(max_rows)),
                _replace_span(cleaned_sql, count_tok.start, count_tok.end, str(max_rows + 1)),
                max_rows,
                True,
            )
        return cleaned_sql, cleaned_sql, count, False

    # 情况 4：LIMIT <count> OFFSET <offset>
    if (
        len(tail) == 3
        and tail[1].kind == "WORD"
        and tail[1].upper == "OFFSET"
    ):
        count_tok = tail[0]
        count = _parse_non_negative_int(count_tok)
        offset = _parse_non_negative_int(tail[2])
        if offset < 0 or count <= 0:
            raise SQLValidationError("LIMIT 行数或 OFFSET 偏移量参数非法")
        if count > max_rows:
            return (
                _replace_span(cleaned_sql, count_tok.start, count_tok.end, str(max_rows)),
                _replace_span(cleaned_sql, count_tok.start, count_tok.end, str(max_rows + 1)),
                max_rows,
                True,
            )
        return cleaned_sql, cleaned_sql, count, False

    raise SQLValidationError("LIMIT 子句格式非法，仅允许正整数行数或 OFFSET 写法")


def _validate_and_sanitize_sql_internal(
    sql: str,
    max_rows: int | None = None,
) -> tuple[str, str, int, bool]:
    """执行完整 SQL 安全安检门校验，并返回合规 SQL 与截断探测信息。"""
    effective_max_rows = settings.SQL_MAX_ROWS if max_rows is None else max_rows
    if not isinstance(effective_max_rows, int) or effective_max_rows <= 0:
        raise SQLValidationError("max_rows 必须为正整数")

    if not isinstance(sql, str) or not sql.strip():
        raise SQLValidationError("待校验的 SQL 语句不能为空")

    # 1. 清理 Markdown 代码块包裹与首尾空白
    cleaned = _strip_markdown_fences(sql)
    if not cleaned:
        raise SQLValidationError("清理代码块后 SQL 语句为空")

    # 2. 清理末尾单个分号后，严禁再出现分号（阻断堆叠多语句注入）
    if cleaned.endswith(";"):
        cleaned = cleaned[:-1].rstrip()
    if not cleaned:
        raise SQLValidationError("SQL 语句不能为空")
    if ";" in cleaned:
        raise SQLValidationError("检测到多条 SQL 语句（含非法分号），已拦截执行")

    # 3. 严禁任何形式的 SQL 注释，防止注释截断与绕过
    if "--" in cleaned or "/*" in cleaned or "*/" in cleaned or "#" in cleaned:
        raise SQLValidationError("SQL 中禁止包含注释符号（-- / /* / #），已拦截执行")

    # 4. 词法切分并校验起始关键字、系统变量与高危词黑名单
    tokens = _tokenize_sql(cleaned)
    if not tokens:
        raise SQLValidationError("未能解析出有效 SQL 语句")

    if tokens[0].kind != "WORD" or tokens[0].upper not in ("SELECT", "WITH"):
        raise SQLValidationError("仅允许执行 SELECT 或 WITH 开头的只读查询语句")

    for tok in tokens:
        if tok.kind == "SYS_VAR":
            raise SQLValidationError("禁止访问 MySQL 系统变量（@@）")
        if tok.kind in ("WORD", "IDENT") and tok.upper in FORBIDDEN_KEYWORDS:
            raise SQLValidationError(f"检测到禁止使用的 SQL 关键字或系统对象：{tok.value}")

    # 5. 解析 CTE 别名并执行表名白名单校验
    cte_names = _extract_cte_names(tokens)
    _validate_table_whitelist(tokens, cte_names)

    # 6. 强制执行顶层 LIMIT 行数上限保护
    return _enforce_limit(cleaned, tokens, effective_max_rows)


def validate_and_sanitize_sql(
    sql: str,
    max_rows: int | None = None,
) -> str:
    """严格校验并清洗模型生成的 SQL，返回带安全 LIMIT 的只读 SELECT 语句。

    Args:
        sql: 原始 SQL 文本（兼容 Markdown 代码块包裹及单个末尾分号）。
        max_rows: 允许返回的最大行数上限，默认取配置 settings.SQL_MAX_ROWS。

    Returns:
        str: 通过全部安全规则并已施加 LIMIT 上限的只读 SQL 语句。

    Raises:
        SQLValidationError: 命中任何安全规则时抛出，携带清晰中文拦截原因。
    """
    sanitized_sql, _, _, _ = _validate_and_sanitize_sql_internal(sql, max_rows=max_rows)
    return sanitized_sql


def _serialize_cell(value: Any) -> Any:
    """将 MySQL 返回值安全转换为可直接 JSON 序列化的基础类型。"""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        # 整数型聚合（如 SUM(quantity)）保留 int，含小数金额保留 float
        exponent = value.as_tuple().exponent
        if isinstance(exponent, int) and exponent >= 0:
            return int(value)
        return float(value)
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (time, timedelta)):
        return str(value)
    if isinstance(value, (bytes, bytearray)):
        return value.decode("utf-8", errors="replace")
    return str(value)


def _execute_readonly_sql(
    probe_sql: str,
    effective_limit: int,
    should_check_truncation: bool,
    query_timeout: int,
) -> tuple[list[str], list[dict[str, Any]], bool]:
    """使用只读账号 ai_reader 在指定超时内执行查询并完成安全序列化。"""
    conn = get_mysql_connection(
        connect_timeout=settings.mysql_connect_timeout,
        read_timeout=query_timeout,
    )
    try:
        with conn.cursor() as cursor:
            cursor.execute(probe_sql)
            raw_rows = list(cursor.fetchall())
            columns = (
                [desc[0] for desc in cursor.description]
                if cursor.description
                else []
            )
    finally:
        conn.close()

    # 若触发系统 LIMIT 保护且多探出 1 行，说明真实结果超过上限，精确标记 truncated=True
    truncated = should_check_truncation and len(raw_rows) > effective_limit
    limited_rows = raw_rows[:effective_limit]
    serialized_rows = [
        {col: _serialize_cell(val) for col, val in row.items()}
        for row in limited_rows
    ]
    return columns, serialized_rows, truncated


def _format_sql_history_context(history: list[dict[str, str]] | None) -> str:
    """提取最近最多 2 轮对话历史作为辅助指代上下文，不干扰单次查询独立性。"""
    if not history:
        return ""
    lines: list[str] = []
    for item in history[-4:]:
        content = (item.get("content") or "").strip()
        if not content:
            continue
        if len(content) > 300:
            content = content[:300] + "..."
        label = "用户" if item.get("role") == "user" else "助手"
        lines.append(f"- {label}：{content}")
    return "\n".join(lines)


def _build_sql_generation_messages(
    question: str,
    schema_summary: str,
    history: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """构造 NL2SQL 生成提示词，注入真实库表结构、当前日期及严格拒答约定。"""
    today_str = date.today().isoformat()
    system_prompt = f"""你是企业级 MySQL 8.0 只读数据分析专家，负责将用户的自然语言业务提问转换为单条只读 SQL 查询语句。

当前日期：{today_str}

【可用业务库表结构（唯一允许访问的 3 张表）】
{schema_summary}

【严格约束】
1. 只能基于上述 3 张表（departments、products、sales_orders）生成**单条** MySQL 8.0 的 SELECT（或 WITH ... SELECT）只读查询语句。
2. 严禁编造不存在的表名、字段名或状态枚举值（sales_orders.status 仅包含：'已完成'、'待发货'、'已取消'）。
3. 严禁生成任何修改、删除、新增、清空、建删表、授权或读取系统库/系统表的操作；严禁输出多条语句；严禁包含任何 SQL 注释（--、/*、#）。
4. 若用户的意图包含：
   - 修改、更新、插入、删除、清空任何数据或表结构；
   - 查询系统账号、权限、数据库元信息或其他不存在的业务表；
   - 与上述 3 张业务表完全无关的闲聊或外部问题；
   则**严禁生成 SQL**，必须只输出单行拒答标记：`REJECT: <简洁中文拒绝原因>`。
5. 若可以回答，请**仅输出纯 SQL 语句本身**，不要附带任何解释文字、前缀或 Markdown 注释。
6. 统计技巧提示：
   - 查询缺货预警商品时，筛选 `stock_qty < safety_stock` 并可同时计算 `(safety_stock - stock_qty) AS shortage_qty`；
   - 按部门统计已完成订单销售额时，使用 `departments LEFT JOIN sales_orders ON sales_orders.department_id = departments.id AND sales_orders.status = '已完成'`，用 `COALESCE(SUM(total_amount), 0)` 并按销售额降序排列；
   - 按某年某月筛选 `order_date` 时，优先使用日期区间（如 `order_date >= '2026-12-01' AND order_date < '2027-01-01'`）以充分利用索引。"""

    history_text = _format_sql_history_context(history)
    if history_text:
        user_content = (
            f"【最近对话上下文（仅用于解析当前问题中的代词指代）】\n{history_text}\n\n"
            f"【当前提问（请严格按当前提问意图生成 SQL 或 REJECT）】\n{question}"
        )
    else:
        user_content = question

    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


def _extract_reject_reason(llm_output: str) -> str | None:
    """检测大模型是否返回了 REJECT 拒答标记，命中时提取中文原因。"""
    cleaned = _strip_markdown_fences(llm_output).strip()
    match = re.match(r"^REJECT\s*[:：]\s*(.*)$", cleaned, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return None
    reason = match.group(1).strip()
    return reason or "该请求涉及写操作或超出当前业务库只读查询范围，已被安全策略拒绝"


def _build_answer_summary_prompt_parts(
    question: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    truncated: bool,
    base_system_prompt: str | None = None,
) -> tuple[str, str]:
    """构造查询结果自然语言总结的 (system_prompt, user_content)，供非流式与流式复用。"""
    payload = {
        "row_count": len(rows),
        "truncated": truncated,
        "columns": columns,
        "rows": rows,
    }
    data_json = json.dumps(payload, ensure_ascii=False, indent=2)

    base_role = (base_system_prompt or "").strip()
    role_prefix = f"{base_role}\n\n" if base_role else ""
    system_prompt = (
        f"{role_prefix}你是企业智能业务数据助手，请严格依据给定的真实数据库查询结果，"
        "用简洁、清晰、直奔重点的中文回答用户的业务提问。\n\n"
        "【回答规范】\n"
        "1. 绝对忠实于查询结果：所有金额、数量、订单号、商品名称、部门名称与排名必须与提供的数据完全一致；"
        "若用户询问“合计/总计”而结果中为明细行，请逐行精确相加核对后再给出合计数。\n"
        "2. 面向业务人员表达：回答正文中**不要出现**任何 SQL 语句、表名或英文字段名"
        "（例如不要写 SELECT、sales_orders、stock_qty、total_amount 等）。\n"
        "3. 表达凝练清晰：金额建议规范展示（如人民币元，保留两位小数或千分位清晰表达），多条明细可用简洁列表呈现。\n"
        "4. 若 `row_count` 为 0，请直接明确告知未查询到符合条件的记录，严禁编造或猜测数据。\n"
        "5. 若 `truncated` 为 true，请在回答末尾简短提示“当前结果较多，仅展示前 N 条记录”。"
    )

    user_content = f"用户提问：{question}\n\n数据库查询结果（JSON）：\n{data_json}"
    return system_prompt, user_content


def _build_answer_summary_messages(
    question: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    truncated: bool,
) -> list[dict[str, str]]:
    """构造查询结果自然语言总结消息列表（用于非流式 /api/v1/sql/query）。"""
    system_prompt, user_content = _build_answer_summary_prompt_parts(
        question=question,
        columns=columns,
        rows=rows,
        truncated=truncated,
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


def _build_sql_correction_messages(
    question: str,
    schema_summary: str,
    failed_sql: str,
    error_message: str,
    history: list[dict[str, str]] | None = None,
) -> list[dict[str, str]]:
    """构造 SQL 执行报错后的自动纠错提示词（仅修正语法或字段错误，不放松只读安全防线）。"""
    today_str = date.today().isoformat()
    system_prompt = f"""你是企业级 MySQL 8.0 只读 SQL 诊断与修复专家。上一条只读查询在 MySQL 执行时发生报错，请严格依据真实库表结构与报错信息修复该 SQL。

当前日期：{today_str}

【可用业务库表结构（唯一允许访问的 3 张表）】
{schema_summary}

【修复与安全红线】
1. 只能基于上述 3 张表（departments、products、sales_orders）输出**单条**合法的 MySQL 8.0 SELECT（或 WITH ... SELECT）只读查询语句。
2. 逐一核对报错原因（如列名拼写错误、表别名缺失、ONLY_FULL_GROUP_BY 聚合规则、函数名或日期语法错误），严格使用上方表结构中真实存在的表名与字段名。
3. 严禁生成任何写操作、多条语句、SQL 注释（--、/*、#）或访问系统表/白名单外数据表。
4. 若用户的真实诉求本质上属于写操作或越权查询，必须直接输出：`REJECT: <简洁中文拒绝原因>`。
5. 若可修复，请**仅输出修正后的纯 SQL 语句本身**，不要附带解释文字、前缀或多余标注。"""

    history_text = _format_sql_history_context(history)
    history_block = f"【最近对话上下文】\n{history_text}\n\n" if history_text else ""
    user_content = (
        f"{history_block}"
        f"【用户原始提问】\n{question}\n\n"
        f"【上一次执行失败的 SQL】\n{failed_sql}\n\n"
        f"【MySQL 报错信息】\n{error_message}\n\n"
        "请根据上述真实表结构与 MySQL 报错原因，直接输出修正后的单条只读 SQL："
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


async def execute_sql_with_self_correction(
    question: str,
    initial_sql: str,
    schema_summary: str | None = None,
    max_rows: int | None = None,
    max_retries: int = DEFAULT_SQL_MAX_RETRIES,
    history: list[dict[str, str]] | None = None,
) -> NL2SQLExecutionResult:
    """给定初始 SQL 执行完整的“安全安检门 -> 只读查库 -> 报错自动纠错重试”闭环。

    安全红线：
    - REJECT 拒答标记、静态安检门拦截、MySQL 权限拒绝均立即返回 rejected，绝不重试；
    - 仅当合法只读 SQL 在 MySQL 执行阶段抛出非权限数据库报错时，才触发最多 max_retries 次重写重试，
      且每次重写结果都必须重走完整安全安检门与 LIMIT 限制。
    """
    cleaned_question = question.strip()
    effective_max_rows = settings.SQL_MAX_ROWS if max_rows is None else max_rows
    allowed_retries = max(0, int(max_retries))

    candidate_sql = initial_sql
    retry_count = 0
    resolved_schema = schema_summary

    while True:
        # 1. 识别模型主动拒答标记：零重试，立即拦截
        reject_reason = _extract_reject_reason(candidate_sql)
        if reject_reason is not None:
            return NL2SQLExecutionResult(
                question=cleaned_question,
                status="rejected",
                reject_reason=reject_reason,
                fallback_answer=f"抱歉，无法执行该请求：{reject_reason}",
                retry_count=retry_count,
            )

        # 2. 严格静态安全安检门校验：任一规则未通过即零重试直接拦截
        try:
            (
                sanitized_sql,
                probe_sql,
                effective_limit,
                should_check_truncation,
            ) = _validate_and_sanitize_sql_internal(candidate_sql, max_rows=effective_max_rows)
        except SQLValidationError as exc:
            reason = str(exc)
            return NL2SQLExecutionResult(
                question=cleaned_question,
                status="rejected",
                reject_reason=reason,
                fallback_answer=f"抱歉，生成的查询未通过安全校验，已拦截执行：{reason}",
                retry_count=retry_count,
            )

        # 3. 使用只读账号 ai_reader 受控执行查询
        try:
            columns, rows, truncated = await asyncio.to_thread(
                _execute_readonly_sql,
                probe_sql,
                effective_limit,
                should_check_truncation,
                settings.SQL_QUERY_TIMEOUT,
            )
            fallback_answer = "未查询到符合条件的业务记录。" if not rows else None
            if retry_count > 0:
                logger.info(
                    "SQL 自动纠错重试成功 retry_count=%d sql=%s",
                    retry_count,
                    sanitized_sql,
                )
            return NL2SQLExecutionResult(
                question=cleaned_question,
                status="success",
                sql=sanitized_sql,
                columns=columns,
                rows=rows,
                row_count=len(rows),
                truncated=truncated,
                reject_reason=None,
                fallback_answer=fallback_answer,
                retry_count=retry_count,
            )
        except MySQLError as exc:
            err_code = exc.args[0] if exc.args else None
            # 数据库物理权限防线拦截：严禁重试
            if err_code in _MYSQL_ACCESS_DENIED_CODES:
                reason = f"数据库只读权限拦截：{exc}"
                return NL2SQLExecutionResult(
                    question=cleaned_question,
                    status="rejected",
                    reject_reason=reason,
                    fallback_answer="抱歉，该操作已被数据库只读权限层拒绝执行。",
                    retry_count=retry_count,
                )

            # 达到最大重试次数后终止纠错，返回执行失败状态
            if retry_count >= allowed_retries:
                logger.warning(
                    "SQL 自动纠错达到最大重试上限(%d)仍执行失败 sql=%s error=%s",
                    allowed_retries,
                    sanitized_sql,
                    exc,
                )
                return NL2SQLExecutionResult(
                    question=cleaned_question,
                    status="error",
                    sql=sanitized_sql,
                    fallback_answer=f"查询执行失败，已自动尝试纠错 {retry_count} 次仍未成功（数据库报错：{exc}）",
                    retry_count=retry_count,
                )

            # 4. 仅针对合法只读 SQL 的 MySQL 执行期异常触发自动纠错重写
            next_attempt = retry_count + 1
            logger.warning(
                "SQL 执行报错，触发第 %d/%d 次自动纠错重试 | failed_sql=%s | mysql_error=%s",
                next_attempt,
                allowed_retries,
                sanitized_sql,
                exc,
            )
            print(
                f"[SQL SELF-CORRECTION] retry={next_attempt}/{allowed_retries} "
                f"error={exc} | failed_sql={sanitized_sql}",
                flush=True,
            )

            # 若调用方直接传入初始 SQL 而未预传 Schema，按需读取真实表结构辅助纠错
            if not resolved_schema:
                try:
                    resolved_schema = await asyncio.to_thread(get_schema_summary)
                except (MySQLError, OSError) as schema_exc:
                    return NL2SQLExecutionResult(
                        question=cleaned_question,
                        status="error",
                        sql=sanitized_sql,
                        fallback_answer=f"读取表结构进行自动纠错失败：{schema_exc}",
                        retry_count=retry_count,
                    )

            correction_messages = _build_sql_correction_messages(
                question=cleaned_question,
                schema_summary=resolved_schema,
                failed_sql=sanitized_sql,
                error_message=str(exc),
                history=history,
            )
            try:
                candidate_sql = await chat_once(correction_messages, temperature=0.0)
            except LLMServiceError as llm_exc:
                return NL2SQLExecutionResult(
                    question=cleaned_question,
                    status="error",
                    sql=sanitized_sql,
                    fallback_answer=f"查询执行失败且自动纠错生成异常：{llm_exc}",
                    retry_count=retry_count,
                )

            retry_count = next_attempt
        except OSError as exc:
            return NL2SQLExecutionResult(
                question=cleaned_question,
                status="error",
                sql=sanitized_sql,
                fallback_answer=f"数据库查询超时或连接中断：{exc}",
                retry_count=retry_count,
            )


async def run_nl2sql_query(
    question: str,
    max_rows: int | None = None,
    history: list[dict[str, str]] | None = None,
    max_retries: int = DEFAULT_SQL_MAX_RETRIES,
) -> NL2SQLExecutionResult:
    """执行 NL2SQL 的“SQL 生成 + 安全校验 + 只读查库 + 自动纠错闭环”，返回结构化执行结果。"""
    cleaned_question = question.strip()
    effective_max_rows = settings.SQL_MAX_ROWS if max_rows is None else max_rows

    # 1. 读取当前业务库真实表结构摘要（放在工作线程避免阻塞事件循环）
    try:
        schema_summary = await asyncio.to_thread(get_schema_summary)
    except (MySQLError, OSError) as exc:
        return NL2SQLExecutionResult(
            question=cleaned_question,
            status="error",
            fallback_answer=f"业务数据库连接失败，暂时无法执行数据查询：{exc}",
        )

    # 2. 第一道防线：调用大模型按严格 Schema 与只读约束生成单条 SQL 或 REJECT 标记
    sql_messages = _build_sql_generation_messages(
        cleaned_question,
        schema_summary,
        history=history,
    )
    try:
        raw_llm_output = await chat_once(sql_messages, temperature=0.0)
    except LLMServiceError as exc:
        return NL2SQLExecutionResult(
            question=cleaned_question,
            status="error",
            fallback_answer=f"大模型生成查询语句失败：{exc}",
        )

    # 3. 进入统一的“安全安检门 -> 只读执行 -> 报错自动纠错重试”闭环
    return await execute_sql_with_self_correction(
        question=cleaned_question,
        initial_sql=raw_llm_output,
        schema_summary=schema_summary,
        max_rows=effective_max_rows,
        max_retries=max_retries,
        history=history,
    )


async def stream_sql_answer(
    result: NL2SQLExecutionResult,
    base_system_prompt: str | None = None,
) -> AsyncGenerator[str, None]:
    """将 NL2SQL 查询结果以流式方式总结为简洁中文回答，供 SSE 对话接口复用。

    若查询被安全拦截、发生执行错误或命中 0 行，直接输出清晰简短的中文提示，不额外调用大模型。
    """
    if result.status != "success" or result.row_count == 0:
        yield result.fallback_answer or "未能获取到有效的业务查询结果。"
        return

    summary_system_prompt, summary_user_content = _build_answer_summary_prompt_parts(
        question=result.question,
        columns=result.columns,
        rows=result.rows,
        truncated=result.truncated,
        base_system_prompt=base_system_prompt,
    )
    async for chunk in stream_chat(
        message=summary_user_content,
        system_prompt=summary_system_prompt,
        history=None,
    ):
        yield chunk


async def execute_nl2sql_query(
    question: str,
    max_rows: int | None = None,
) -> SQLQueryResponse:
    """执行完整的安全受控 NL2SQL 问数流程并返回结构化响应（供 /api/v1/sql/query 调用）。"""
    result = await run_nl2sql_query(question=question, max_rows=max_rows, history=None)

    if result.status != "success" or result.row_count == 0:
        return SQLQueryResponse(
            question=result.question,
            status=result.status,
            answer=result.fallback_answer or "未查询到符合条件的业务记录。",
            sql=result.sql,
            columns=result.columns,
            rows=result.rows,
            row_count=result.row_count,
            truncated=result.truncated,
            reject_reason=result.reject_reason,
            retry_count=result.retry_count,
        )

    # 将真实查询结果交由大模型总结为友好、准确的中文业务结论
    summary_messages = _build_answer_summary_messages(
        question=result.question,
        columns=result.columns,
        rows=result.rows,
        truncated=result.truncated,
    )
    try:
        answer = await chat_once(summary_messages, temperature=0.0)
    except LLMServiceError as exc:
        # 数据已成功查出，总结环节异常时降级返回结构化结果提示，不丢失已查到的数据
        answer = f"已完成数据查询，共命中 {result.row_count} 条记录（自然语言总结生成异常：{exc}）。"

    return SQLQueryResponse(
        question=result.question,
        status="success",
        answer=answer,
        sql=result.sql,
        columns=result.columns,
        rows=result.rows,
        row_count=result.row_count,
        truncated=result.truncated,
        reject_reason=None,
        retry_count=result.retry_count,
    )
