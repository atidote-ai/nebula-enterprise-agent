"""MySQL 业务库、登录账号表、各地区需求表、审计表与受控审批工单表初始化脚本（V1.0）。

功能：
1. 显式按 UTF-8 读取并执行 `sql/init_mysql.sql`，完成 4 张业务表（departments / products / sales_orders / regional_demands）、
   3 张管控表（users / audit_logs / approval_tickets）幂等建表、业务模拟数据灌入与三账号最小权限物理隔离授权；
2. 对已存在旧版表结构的数据库执行幂等字段与索引迁移（补充 `approval_tickets` 的 `applicant_username`、
   `reviewer_username`、`execution_result_json` 字段与索引，兼容 V0.8 平滑升级至 V1.0）；
3. 使用 Python 标准库 PBKDF2-HMAC-SHA256 随机盐哈希幂等初始化 3 个企业内置账号（admin / buyer / sales，
   初始密码均为 123456），全程零明文密码落库。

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

# 将项目根目录加入模块搜索路径，确保直接运行脚本时可正常导入 app 模块
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.auth import hash_password, verify_password
from app.core.config import settings

DEFAULT_SQL_FILE = PROJECT_ROOT / "sql" / "init_mysql.sql"

# V1.0 内置企业账号清单（初始密码均为 123456，仅以 PBKDF2 加盐哈希入库）
BUILTIN_USERS: tuple[tuple[str, str, str, str], ...] = (
    ("admin", "123456", "admin", "系统管理员"),
    ("buyer", "123456", "buyer", "采购专员"),
    ("sales", "123456", "sales", "销售专员"),
)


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

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
                buffer.append(ch)
            idx += 1
            continue

        if in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                idx += 2
            else:
                idx += 1
            continue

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

        if in_backtick:
            buffer.append(ch)
            if ch == "`":
                in_backtick = False
            idx += 1
            continue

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

        if ch == ";":
            stmt = "".join(buffer).strip()
            if stmt:
                statements.append(stmt)
            buffer.clear()
            idx += 1
            continue

        buffer.append(ch)
        idx += 1

    tail = "".join(buffer).strip()
    if tail:
        statements.append(tail)
    return statements


def _ensure_v10_table_migrations(cursor: pymysql.cursors.Cursor, database: str) -> None:
    """对既有数据库执行 V1.0 幂等字段与索引升级（确保老版本库平滑升级不缺失列）。"""
    cursor.execute(f"USE `{database}`")

    # 1. 检查 approval_tickets 现有字段
    cursor.execute(
        """
        SELECT COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'approval_tickets'
        """,
        (database,),
    )
    existing_cols = {row[0].lower() for row in cursor.fetchall()}

    alter_actions: list[tuple[str, str]] = [
        (
            "applicant_username",
            "ALTER TABLE `approval_tickets` "
            "ADD COLUMN `applicant_username` VARCHAR(64) NOT NULL DEFAULT '' "
            "COMMENT '申请发起人登录账号（如 buyer / sales）' AFTER `ticket_type`",
        ),
        (
            "reviewer_username",
            "ALTER TABLE `approval_tickets` "
            "ADD COLUMN `reviewer_username` VARCHAR(64) NULL "
            "COMMENT '实际执行审批处理的管理员登录账号' AFTER `status`",
        ),
        (
            "execution_result_json",
            "ALTER TABLE `approval_tickets` "
            "ADD COLUMN `execution_result_json` JSON NULL "
            "COMMENT '管理员批准后实际执行的事务变更明细（如库存前后变化、需求更新状态与生成订单号）' "
            "AFTER `reviewer_comment`",
        ),
    ]
    for col_name, ddl in alter_actions:
        if col_name not in existing_cols:
            cursor.execute(ddl)
            print(f"  [迁移] approval_tickets 已补充字段：{col_name}")

    # 2. 检查 approval_tickets 索引
    cursor.execute(
        """
        SELECT DISTINCT INDEX_NAME
        FROM INFORMATION_SCHEMA.STATISTICS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'approval_tickets'
        """,
        (database,),
    )
    existing_indexes = {row[0].lower() for row in cursor.fetchall()}
    if "idx_approval_tickets_applicant_username" not in existing_indexes:
        cursor.execute(
            "ALTER TABLE `approval_tickets` "
            "ADD KEY `idx_approval_tickets_applicant_username` (`applicant_username`)"
        )
        print("  [迁移] approval_tickets 已补充索引：idx_approval_tickets_applicant_username")

    # 3. 同步更新关键字段注释，保持与 V1.0 角色及审批类型语义一致
    cursor.execute(
        "ALTER TABLE `approval_tickets` "
        "MODIFY COLUMN `ticket_type` VARCHAR(32) NOT NULL "
        "COMMENT '审批单类型（restock 采购补货 / sales_allocation 销售配货 / leave 员工请假）', "
        "MODIFY COLUMN `applicant_role` VARCHAR(32) NOT NULL "
        "COMMENT '申请发起人角色（admin / buyer / sales）'"
    )
    cursor.execute(
        "ALTER TABLE `sales_orders` "
        "MODIFY COLUMN `status` VARCHAR(16) NOT NULL "
        "COMMENT '订单状态：已完成 / completed（审批配货生成） / 待发货 / 已取消'"
    )
    cursor.execute(
        "ALTER TABLE `audit_logs` "
        "MODIFY COLUMN `user_role` VARCHAR(32) NOT NULL "
        "COMMENT '请求发起角色（admin / buyer / sales）'"
    )


def _seed_builtin_users(cursor: pymysql.cursors.Cursor, database: str) -> None:
    """幂等初始化 3 个企业内置登录账号（PBKDF2-HMAC-SHA256 随机盐哈希，零明文存储）。"""
    cursor.execute(f"USE `{database}`")
    print("\n--- 开始幂等初始化 V1.0 内置企业登录账号（PBKDF2-HMAC-SHA256 加盐哈希） ---")

    for username, initial_password, role, display_name in BUILTIN_USERS:
        cursor.execute(
            "SELECT id, password_hash FROM `users` WHERE `username` = %s LIMIT 1",
            (username,),
        )
        existing = cursor.fetchone()
        if existing and verify_password(initial_password, str(existing[1] or "")):
            # 密码哈希已匹配时仅同步角色、显示名与启用状态，避免无谓刷新盐值
            cursor.execute(
                """
                UPDATE `users`
                SET `role` = %s, `display_name` = %s, `is_active` = 1
                WHERE `username` = %s
                """,
                (role, display_name, username),
            )
            print(f"  [用户已就绪] {username:<6} | role={role:<5} | display_name={display_name}")
        else:
            pwd_hash = hash_password(initial_password)
            cursor.execute(
                """
                INSERT INTO `users` (`username`, `password_hash`, `role`, `display_name`, `is_active`)
                VALUES (%s, %s, %s, %s, 1)
                ON DUPLICATE KEY UPDATE
                    `password_hash` = VALUES(`password_hash`),
                    `role` = VALUES(`role`),
                    `display_name` = VALUES(`display_name`),
                    `is_active` = 1
                """,
                (username, pwd_hash, role, display_name),
            )
            print(f"  [已写入哈希] {username:<6} | role={role:<5} | display_name={display_name}")


def parse_args() -> argparse.Namespace:
    """解析命令行参数，支持通过参数或环境变量覆盖 root 连接信息。"""
    parser = argparse.ArgumentParser(
        description="以 UTF-8 安全执行 sql/init_mysql.sql，初始化 V1.0 业务库、需求表、账号表与物理隔离授权。"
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
    """执行 V1.0 MySQL 初始化 SQL、老表幂等迁移与三账号 PBKDF2 哈希入库。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    sql_path: Path = args.sql_file.resolve()
    if not sql_path.exists():
        print(f"[错误] 未找到 SQL 初始化文件：{sql_path}")
        sys.exit(1)

    sql_text = sql_path.read_text(encoding="utf-8")
    statements = split_sql_statements(sql_text)
    if not statements:
        print(f"[错误] SQL 文件内容为空：{sql_path}")
        sys.exit(1)

    print("=== 开始初始化 V1.0 MySQL 企业业务库与最小权限隔离账号 ===")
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

            for idx, stmt in enumerate(statements, start=1):
                first_line = stmt.splitlines()[0].strip()
                safe_line = re.sub(
                    r"(IDENTIFIED\s+BY\s+)'[^']*'",
                    r"\1'***'",
                    first_line,
                    flags=re.IGNORECASE,
                )
                preview = safe_line[:72] + ("..." if len(safe_line) > 72 else "")
                cursor.execute(stmt)
                print(f"  [{idx:02d}/{len(statements):02d}] OK -> {preview}")

            # 幂等补充历史版本升级缺失字段与索引
            _ensure_v10_table_migrations(cursor, settings.mysql_database)
            # 幂等写入 3 个内置企业账号的 PBKDF2 加盐密码哈希
            _seed_builtin_users(cursor, settings.mysql_database)

        conn.commit()
        print(
            "\n=== V1.0 MySQL 初始化全部完成"
            "（业务4表、users/audit_logs/approval_tickets、3个内置哈希账号及三账号物理隔离授权均已就绪） ==="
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
