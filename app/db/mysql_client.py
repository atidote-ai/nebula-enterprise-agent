"""MySQL 只读业务数据库连接与元数据探查模块。

严格使用配置中的只读账号（默认 ai_reader）访问业务库，统一采用 DictCursor、
utf8mb4 字符集与显式超时参数，提供连接获取、健康探活及 Schema 摘要提取能力，
为后续 V0.3 NL2SQL 问数提供安全、结构化的数据库基础设施。
"""

from typing import Any

import pymysql
from pymysql.connections import Connection
from pymysql.cursors import DictCursor
from pymysql.err import MySQLError

from app.core.config import settings


def get_mysql_connection(
    connect_timeout: int | None = None,
    read_timeout: int | None = None,
) -> Connection:
    """获取基于只读账号（ai_reader）的 MySQL 连接对象。

    Args:
        connect_timeout: 可选建连超时秒数；未指定时使用全局配置 MYSQL_CONNECT_TIMEOUT。
        read_timeout: 可选查询读取超时秒数；未指定时沿用建连超时秒数。

    Returns:
        已配置 DictCursor 与 utf8mb4 编码的 PyMySQL Connection 实例。
    """
    conn_timeout = (
        connect_timeout
        if connect_timeout and connect_timeout > 0
        else settings.mysql_connect_timeout
    )
    query_read_timeout = (
        read_timeout
        if read_timeout and read_timeout > 0
        else conn_timeout
    )
    return pymysql.connect(
        host=settings.mysql_host,
        port=settings.mysql_port,
        user=settings.mysql_user,
        password=settings.mysql_password,
        database=settings.mysql_database,
        charset="utf8mb4",
        cursorclass=DictCursor,
        connect_timeout=conn_timeout,
        read_timeout=query_read_timeout,
        write_timeout=conn_timeout,
        autocommit=True,  # 只读查询启用自动提交，避免长事务持有陈旧快照
    )


def ping_mysql() -> bool:
    """探活 MySQL 业务库连接状态，异常时安全返回 False 而不向上抛出崩溃。"""
    conn: Connection | None = None
    try:
        conn = get_mysql_connection()
        with conn.cursor() as cursor:
            cursor.execute("SELECT 1 AS ok")
            row = cursor.fetchone()
            return bool(row and row.get("ok") == 1)
    except (MySQLError, OSError):
        return False
    finally:
        if conn is not None:
            try:
                conn.close()
            except MySQLError:
                pass


def get_schema_metadata() -> list[dict[str, Any]]:
    """从 INFORMATION_SCHEMA 读取当前业务库全部数据表的结构、注释与外键关系。"""
    conn: Connection | None = None
    try:
        conn = get_mysql_connection()
        with conn.cursor() as cursor:
            # 1. 查询当前库所有基础表的表名与中文表注释
            cursor.execute(
                """
                SELECT
                    TABLE_NAME AS table_name,
                    TABLE_COMMENT AS table_comment
                FROM INFORMATION_SCHEMA.TABLES
                WHERE TABLE_SCHEMA = %s
                  AND TABLE_TYPE = 'BASE TABLE'
                ORDER BY TABLE_NAME
                """,
                (settings.mysql_database,),
            )
            table_rows = cursor.fetchall()

            # 2. 查询全部字段的名称、类型、主键/唯一索引标识、可空性与中文注释
            cursor.execute(
                """
                SELECT
                    TABLE_NAME AS table_name,
                    COLUMN_NAME AS column_name,
                    COLUMN_TYPE AS column_type,
                    IS_NULLABLE AS is_nullable,
                    COLUMN_KEY AS column_key,
                    COLUMN_COMMENT AS column_comment
                FROM INFORMATION_SCHEMA.COLUMNS
                WHERE TABLE_SCHEMA = %s
                ORDER BY TABLE_NAME, ORDINAL_POSITION
                """,
                (settings.mysql_database,),
            )
            column_rows = cursor.fetchall()

            # 3. 查询外键引用关系，便于后续 NL2SQL 准确构造多表 JOIN
            cursor.execute(
                """
                SELECT
                    TABLE_NAME AS table_name,
                    COLUMN_NAME AS column_name,
                    REFERENCED_TABLE_NAME AS referenced_table,
                    REFERENCED_COLUMN_NAME AS referenced_column
                FROM INFORMATION_SCHEMA.KEY_COLUMN_USAGE
                WHERE TABLE_SCHEMA = %s
                  AND REFERENCED_TABLE_NAME IS NOT NULL
                ORDER BY TABLE_NAME, ORDINAL_POSITION
                """,
                (settings.mysql_database,),
            )
            fk_rows = cursor.fetchall()
    finally:
        if conn is not None:
            conn.close()

    fk_map: dict[tuple[str, str], str] = {
        (row["table_name"], row["column_name"]): f"{row['referenced_table']}.{row['referenced_column']}"
        for row in fk_rows
    }

    columns_by_table: dict[str, list[dict[str, Any]]] = {}
    for col in column_rows:
        t_name = col["table_name"]
        c_name = col["column_name"]
        columns_by_table.setdefault(t_name, []).append(
            {
                "column_name": c_name,
                "column_type": col["column_type"],
                "is_nullable": col["is_nullable"],
                "column_key": col["column_key"] or "",
                "column_comment": (col["column_comment"] or "").strip(),
                "foreign_key": fk_map.get((t_name, c_name)),
            }
        )

    schema_metadata: list[dict[str, Any]] = []
    for tbl in table_rows:
        t_name = tbl["table_name"]
        schema_metadata.append(
            {
                "table_name": t_name,
                "table_comment": (tbl["table_comment"] or "").strip(),
                "columns": columns_by_table.get(t_name, []),
            }
        )
    return schema_metadata


def format_schema_summary(tables: list[dict[str, Any]]) -> str:
    """将结构化表元数据格式化为人类可读且便于 NL2SQL 注入的摘要文本。"""
    if not tables:
        return f"数据库 `{settings.mysql_database}` 中暂未查询到任何数据表。"

    lines: list[str] = [f"数据库：{settings.mysql_database}（共 {len(tables)} 张表）"]
    for table in tables:
        table_comment = table["table_comment"] or "无表注释"
        lines.append(f"\n表名：{table['table_name']} —— {table_comment}")
        for col in table["columns"]:
            tags: list[str] = []
            if col["column_key"] == "PRI":
                tags.append("PK")
            elif col["column_key"] == "UNI":
                tags.append("UNIQUE")
            if col["foreign_key"]:
                tags.append(f"FK -> {col['foreign_key']}")

            tag_text = f" [{', '.join(tags)}]" if tags else ""
            comment_text = col["column_comment"] or "无注释"
            lines.append(
                f"  - {col['column_name']} ({col['column_type']}){tag_text}: {comment_text}"
            )
    return "\n".join(lines)


def get_schema_summary() -> str:
    """读取 INFORMATION_SCHEMA 并返回人类可读且便于 NL2SQL 注入的表结构摘要文本。"""
    return format_schema_summary(get_schema_metadata())
