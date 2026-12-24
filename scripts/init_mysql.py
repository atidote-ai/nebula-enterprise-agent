"""MySQL 业务库、审计表与受控审批工单表初始化脚本（V0.3 ~ V0.8）。

通过 Python 显式按 UTF-8 读取 sql/init_mysql.sql，并使用 PyMySQL（utf8mb4）
以 root 管理员身份依次执行业务表、audit_logs 审计表与 approval_tickets 审批工单表建表、
幂等灌入模拟业务数据，以及三账号最小权限物理隔离授权（ai_reader 仅业务三表只读，
ai_audit 仅 audit_logs 读写删，ai_workflow 仅 approval_tickets 读写改删），
避免 Windows PowerShell 管道导入 SQL 时出现中文注释与业务数据乱码。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\init_mysql.py
    .\\.venv\\Scripts\\python.exe scripts\\init_mysql.py --password root_dev_123
"""

import argparse
import os
from pathlib import Path
import re
import sys

import pymysql
from pymysql.err import MySQLError

# 将项目根目录加入模块搜索路径，确保直接运行脚本时可正常导入 app.core.config
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings

DEFAULT_SQL_FILE = PROJECT_ROOT / "sql" / "init_mysql.sql"


def split_sql_statements(sql_text: str) -> list[str]:
    """按分号拆分 SQL 脚本为可执行语句列表，安全忽略注释与字符串内部的分号。"""
    statements: list[str] = []
    buffer: list[str] = []

    in_single_quote = False
    in_double_quote = False
    in_backtick = False
    in_line_comment = False
    in_block_comment = False

    idx = 0
    length = len(sql_text)
    while idx < length:
        ch = sql_text[idx]
        nxt = sql_text[idx + 1] if idx + 1 < length else ""

        # 处理行注释结束
        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                buffer.append(ch)
            idx += 1
            continue

        # 处理块注释结束
        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                idx += 2
            else:
                idx += 1
            continue

        # 处理单引号字符串（兼容 \' 与 '' 转义）
        if in_single_quote:
            buffer.append(ch)
            if ch == "\\" and nxt:
                buffer.append(nxt)
                idx += 2
                continue
            if ch == "'" and nxt == "'":
                buffer.append(nxt)
                idx += 2
                continue
            if ch == "'":
                in_single_quote = False
            idx += 1
            continue

        # 处理双引号字符串
        if in_double_quote:
            buffer.append(ch)
            if ch == "\\" and nxt:
                buffer.append(nxt)
                idx += 2
                continue
            if ch == '"':
                in_double_quote = False
            idx += 1
            continue

        # 处理反引号标识符
        if in_backtick:
            buffer.append(ch)
            if ch == "`":
                in_backtick = False
            idx += 1
            continue

        # 识别注释起点（仅在引号外部生效）
        if ch == "-" and nxt == "-":
            third = sql_text[idx + 2] if idx + 2 < length else ""
            if third in ("", " ", "\t", "\r", "\n"):
                in_line_comment = True
                idx += 2
                continue
        if ch == "#":
            in_line_comment = True
            idx += 1
            continue
        if ch == "/" and nxt == "*":
            in_block_comment = True
            idx += 2
            continue

        # 识别引号与标识符起点
        if ch == "'":
            in_single_quote = True
            buffer.append(ch)
            idx += 1
            continue
        if ch == '"':
            in_double_quote = True
            buffer.append(ch)
            idx += 1
            continue
        if ch == "`":
            in_backtick = True
            buffer.append(ch)
            idx += 1
            continue

        # 遇到顶层分号时切分出一条完整 SQL 语句
        if ch == ";":
            stmt = "".join(buffer).strip()
            if stmt:
                statements.append(stmt)
            buffer.clear()
            idx += 1
            continue

        buffer.append(ch)
        idx += 1

    # 收尾处理末尾未带分号的语句
    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def parse_args() -> argparse.Namespace:
    """解析命令行参数，支持通过参数或环境变量覆盖 root 连接信息。"""
    parser = argparse.ArgumentParser(
        description="以 UTF-8 安全执行 sql/init_mysql.sql，初始化企业业务表与只读账号。"
    )
    parser.add_argument(
        "--host",
        default=settings.mysql_host,
        help=f"MySQL 主机地址（默认：{settings.mysql_host}）",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=settings.mysql_port,
        help=f"MySQL 端口（默认：{settings.mysql_port}）",
    )
    parser.add_argument(
        "--user",
        default=os.getenv("MYSQL_ROOT_USER", "root"),
        help="具备建表与授权权限的管理员账号（默认：root）",
    )
    parser.add_argument(
        "--password",
        default=os.getenv("MYSQL_ROOT_PASSWORD", "root_dev_123"),
        help="管理员账号密码（优先读取命令行参数，其次环境变量 MYSQL_ROOT_PASSWORD，默认 root_dev_123）",
    )
    parser.add_argument(
        "--sql-file",
        type=Path,
        default=DEFAULT_SQL_FILE,
        help=f"待执行的 SQL 文件路径（默认：{DEFAULT_SQL_FILE}）",
    )
    return parser.parse_args()


def main() -> None:
    """读取并执行初始化 SQL 文件，输出执行结果摘要。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    sql_path: Path = args.sql_file.resolve()
    if not sql_path.exists():
        print(f"[错误] 未找到 SQL 初始化文件：{sql_path}")
        sys.exit(1)

    # 显式使用 UTF-8 读取 SQL 源码，彻底规避 Windows 默认 GBK 编码导致的中文乱码
    sql_text = sql_path.read_text(encoding="utf-8")
    statements = split_sql_statements(sql_text)
    if not statements:
        print(f"[错误] SQL 文件内容为空：{sql_path}")
        sys.exit(1)

    print("=== 开始初始化 MySQL 企业模拟业务库 ===")
    print(f"目标实例：{args.host}:{args.port}（账号：{args.user}）")
    print(f"SQL 文件：{sql_path}（共解析 {len(statements)} 条语句）")

    conn: pymysql.connections.Connection | None = None
    try:
        conn = pymysql.connect(
            host=args.host,
            port=args.port,
            user=args.user,
            password=args.password,
            charset="utf8mb4",
            connect_timeout=settings.mysql_connect_timeout,
            read_timeout=30,
            write_timeout=30,
            autocommit=False,
        )

        with conn.cursor() as cursor:
            cursor.execute("SELECT VERSION()")
            version_row = cursor.fetchone()
            server_version = version_row[0] if version_row else "unknown"
            print(f"已连接 MySQL 服务，版本：{server_version}")

            # 逐条执行 SQL 语句，便于精确反馈进度与定位任何潜在报错
            for idx, stmt in enumerate(statements, start=1):
                first_line = stmt.splitlines()[0].strip()
                # 对日志中的账号密码字面量进行脱敏显示，避免凭据明文输出到控制台
                safe_line = re.sub(
                    r"(IDENTIFIED\s+BY\s+)'[^']*'",
                    r"\1'***'",
                    first_line,
                    flags=re.IGNORECASE,
                )
                preview = safe_line[:72] + ("..." if len(safe_line) > 72 else "")
                cursor.execute(stmt)
                print(f"  [{idx:02d}/{len(statements):02d}] OK -> {preview}")

        conn.commit()
        print(
            "\n=== MySQL 业务库、审计表与审批表初始化完成"
            "（业务三表、audit_logs、approval_tickets 及 ai_reader / ai_audit / ai_workflow 物理隔离授权均已就绪） ==="
        )
    except MySQLError as exc:
        if conn is not None:
            conn.rollback()
        print(f"\n[初始化失败] MySQL 执行异常：{exc}")
        sys.exit(1)
    except OSError as exc:
        print(f"\n[连接失败] 无法连接到 MySQL 服务（{args.host}:{args.port}）：{exc}")
        sys.exit(1)
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    main()
