"""MySQL V2.0 四域物理拆表业务库初始化与洁净重建脚本。

功能：
1. 支持 `--reset` 洁净重建模式：
   - 按依赖顺序彻底删除 `enterprise_biz` 下所有历史旧表，彻底清空历史残留的 `attendance_fix`、
     旧审批角色僵尸工单与脏审计记录；
   - 同步清理 Redis 中的旧版测试会话、无归属会话键及残留会话索引；
2. 显式按 UTF-8 读取并执行 `sql/init_mysql.sql`，完成四域物理拆分的 7 张业务表
   （products / procurement_catalog / purchase_orders / departments / regional_demands /
   sales_orders / profit_records）、3 张系统管控表（users / approval_tickets / audit_logs）、
   自洽闭环基线数据与三账号最小权限物理隔离授权；
3. 使用 Python 标准库 PBKDF2-HMAC-SHA256 随机盐哈希幂等初始化 3 个企业内置账号
   （admin / buyer / sales，初始密码均为 123456），全程零明文密码落库；
4. 初始化后自动核验四域表结构合规性（断言 products 表不含 unit_price、财务账目 100% 闭环自洽）。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\init_mysql.py --reset
    .\\.venv\\Scripts\\python.exe scripts\\init_mysql.py --password root_dev_123 --reset
"""

import argparse
import os
from pathlib import Path
import re
import sys

import pymysql
from pymysql.err import MySQLError
import redis

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.auth import hash_password, verify_password
from app.core.config import settings

DEFAULT_SQL_FILE = PROJECT_ROOT / "sql" / "init_mysql.sql"

# V2.0 内置三角色登录账号（初始密码均为 123456，仅以 PBKDF2-SHA256 随机盐哈希入库）
BUILTIN_USERS: tuple[tuple[str, str, str, str], ...] = (
    ("admin", "123456", "admin", "系统管理员"),
    ("buyer", "123456", "buyer", "采购专员"),
    ("sales", "123456", "sales", "销售专员"),
)

# 全量待重建业务表与系统表清单（按外键依赖从子表到父表排序）
ALL_TABLES_DROP_ORDER: tuple[str, ...] = (
    "profit_records",
    "sales_orders",
    "regional_demands",
    "purchase_orders",
    "procurement_catalog",
    "products",
    "departments",
    "approval_tickets",
    "audit_logs",
    "users",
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


def _reset_mysql_tables(cursor: pymysql.cursors.Cursor, database: str) -> None:
    """在 --reset 模式下彻底清空旧版全部数据表，杜绝历史脏字段与僵尸工单残留。"""
    print(f"\n--- [--reset] 正在清空数据库 `{database}` 下全部历史表 ---")
    cursor.execute(
        f"CREATE DATABASE IF NOT EXISTS `{database}` "
        "DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
    )
    cursor.execute(f"USE `{database}`")
    cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
    try:
        for tbl in ALL_TABLES_DROP_ORDER:
            cursor.execute(f"DROP TABLE IF EXISTS `{tbl}`")
            print(f"  [DROP] {tbl}")
    finally:
        cursor.execute("SET FOREIGN_KEY_CHECKS = 1")


def _cleanup_redis_stale_sessions() -> None:
    """在 --reset 模式下同步清理 Redis 旧版测试会话、无归属会话及残留索引键。"""
    print(f"\n--- [--reset] 正在清理 Redis 旧版/测试/无归属会话键（{settings.redis_url}） ---")
    client: redis.Redis | None = None
    try:
        client = redis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,
            socket_connect_timeout=3,
            socket_timeout=5,
        )
        client.ping()
        deleted_keys = 0
        for pattern in (
            "chat:history:*",
            "chat:user_sessions:*",
            "chat:sessions:*",
        ):
            keys = list(client.scan_iter(match=pattern, count=500))
            if keys:
                deleted_keys += int(client.delete(*keys) or 0)
        print(f"  [Redis 清理完成] 共删除会话相关旧键 {deleted_keys} 个")
    except Exception as exc:
        print(f"  [Redis 警告] 清理旧会话键失败（请确认 Redis 服务可用）：{exc}")
    finally:
        if client is not None:
            try:
                client.close()
            except Exception:
                pass


def _seed_builtin_users(cursor: pymysql.cursors.Cursor, database: str) -> None:
    """幂等初始化 3 个企业内置登录账号（PBKDF2-HMAC-SHA256 随机盐哈希，零明文存储）。"""
    cursor.execute(f"USE `{database}`")
    print("\n--- 开始幂等初始化 V2.0 内置企业登录账号（PBKDF2-HMAC-SHA256 加盐哈希） ---")

    for username, initial_password, role, display_name in BUILTIN_USERS:
        cursor.execute(
            "SELECT id, password_hash FROM `users` WHERE `username` = %s LIMIT 1",
            (username,),
        )
        existing = cursor.fetchone()
        if existing and verify_password(initial_password, str(existing[1] or "")):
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


def _verify_v20_integrity(cursor: pymysql.cursors.Cursor, database: str) -> None:
    """校验 V2.0 四域拆表结构纯净度及采购/库存/销售/毛利数学闭环自洽性。"""
    cursor.execute(f"USE `{database}`")
    print("\n--- 执行 V2.0 四域拆表结构与账目闭环自洽校验 ---")

    # 1. 断言 products 表严禁存在 unit_price 字段
    cursor.execute(
        """
        SELECT COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS
        WHERE TABLE_SCHEMA = %s AND TABLE_NAME = 'products'
        """,
        (database,),
    )
    prod_cols = {str(r[0]).lower() for r in cursor.fetchall()}
    if "unit_price" in prod_cols:
        raise RuntimeError("结构校验失败：products 表仍残留禁止字段 unit_price！请使用 --reset 重建。")

    # 2. 打印全部 10 表行数
    for tbl in (
        "products",
        "procurement_catalog",
        "purchase_orders",
        "departments",
        "regional_demands",
        "sales_orders",
        "profit_records",
        "users",
        "approval_tickets",
        "audit_logs",
    ):
        cursor.execute(f"SELECT COUNT(*) FROM `{tbl}`")
        cnt = int((cursor.fetchone() or (0,))[0])
        print(f"  [表行数] {tbl:<20} = {cnt}")

    # 3. 核对财务账目自洽闭环：
    #    累计采购总支出 == 已售成本(COGS) + 当前在库货值
    cursor.execute("SELECT COALESCE(SUM(total_cost), 0) FROM purchase_orders")
    total_po_cost = float((cursor.fetchone() or (0,))[0])

    cursor.execute(
        "SELECT COALESCE(SUM(total_revenue), 0), COALESCE(SUM(total_cost), 0), COALESCE(SUM(gross_profit), 0) "
        "FROM profit_records"
    )
    rev, cogs, gp = [float(x) for x in (cursor.fetchone() or (0, 0, 0))]

    cursor.execute(
        "SELECT COALESCE(SUM(p.stock_qty * pc.purchase_unit_price), 0) "
        "FROM products p JOIN procurement_catalog pc ON pc.product_id = p.id"
    )
    inv_val = float((cursor.fetchone() or (0,))[0])

    diff = abs(total_po_cost - (cogs + inv_val))
    print(
        f"  [财务闭环] 累计销售收入={rev:,.2f} | 已售成本={cogs:,.2f} | 已实现毛利={gp:,.2f} "
        f"| 综合毛利率={(gp / rev * 100 if rev > 0 else 0):.2f}%"
    )
    print(
        f"  [资产对账] 累计采购支出={total_po_cost:,.2f} | 已售成本+在库货值={(cogs + inv_val):,.2f} "
        f"(在库货值={inv_val:,.2f}，差额={diff:.2f})"
    )
    if diff > 0.01:
        raise RuntimeError(f"财务闭环对账失败：累计采购支出与（已售成本+在库货值）差额 {diff:.2f}")


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="执行 V2.0 四域拆表 MySQL 初始化（支持 --reset 洁净推倒重建与同步清理 Redis 旧会话）。"
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="洁净重建模式：先 DROP 全部旧表彻底清除历史脏结构/脏工单/脏审计，并同步清理 Redis 旧会话键",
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
        help="管理员账号密码（默认 root_dev_123）",
    )
    parser.add_argument(
        "--sql-file",
        type=Path,
        default=DEFAULT_SQL_FILE,
        help=f"待执行的 SQL 文件路径（默认：{DEFAULT_SQL_FILE}）",
    )
    return parser.parse_args()


def main() -> None:
    """执行 V2.0 四域拆表初始化、三账号 PBKDF2 哈希入库与闭环校验。"""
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

    print(
        f"=== 开始初始化 V2.0 MySQL 四域物理拆表业务库（reset={args.reset}） ==="
    )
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

            if args.reset:
                _reset_mysql_tables(cursor, settings.mysql_database)

            for idx, stmt in enumerate(statements, start=1):
                first_line = stmt.splitlines()[0].strip()
                safe_line = re.sub(
                    r"(IDENTIFIED\s+BY\s+)'[^']*'",
                    r"\1'***'",
                    first_line,
                    flags=re.IGNORECASE,
                )
                preview = safe_line[:74] + ("..." if len(safe_line) > 74 else "")
                cursor.execute(stmt)
                print(f"  [{idx:02d}/{len(statements):02d}] OK -> {preview}")

            _seed_builtin_users(cursor, settings.mysql_database)
            _verify_v20_integrity(cursor, settings.mysql_database)

        conn.commit()

        if args.reset:
            _cleanup_redis_stale_sessions()

        print(
            "\n=== V2.0 MySQL 四域拆表初始化全部完成"
            "（业务 7 表、管控 3 表、3 个 PBKDF2 账号与三账号物理隔离授权均已就绪） ==="
        )
    except (MySQLError, RuntimeError) as exc:
        if conn is not None:
            conn.rollback()
        print(f"\n[初始化失败] {exc}")
        sys.exit(1)
    except OSError as exc:
        print(f"\n[连接失败] 无法连接到 MySQL 服务（{args.host}:{args.port}）：{exc}")
        sys.exit(1)
    finally:
        if conn is not None:
            conn.close()


if __name__ == "__main__":
    main()
