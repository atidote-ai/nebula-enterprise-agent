"""MySQL 只读连接、Schema 探查与权限安全验收脚本（V0.3 第 1 步）。

使用配置中的只读账号（ai_reader）依次完成 4 项验收：
1. 测试 ping_mysql() 健康探活；
2. 调用并打印 get_schema_summary()，核对三张表结构与中文注释无乱码；
3. 执行 3 条核心业务统计查询（各表总行数、缺货预警商品清单、各部门已完成订单总销售额）；
4. 只读权限安全实测：尝试执行 DELETE 语句并验证 MySQL 权限层明确拦截拒绝。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_mysql.py
"""

from pathlib import Path
import sys

from pymysql.err import MySQLError

# 将项目根目录加入模块搜索路径，支持直接命令行运行
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings
from app.db.mysql_client import get_mysql_connection, get_schema_summary, ping_mysql


def main() -> None:
    """执行 MySQL 只读连接与安全权限全项验收。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    print("=== 开始 V0.3 第 1 步：MySQL 只读连接与权限验收 ===")
    print(
        f"当前配置：{settings.mysql_user}@{settings.mysql_host}:{settings.mysql_port}"
        f"/{settings.mysql_database}（超时 {settings.mysql_connect_timeout}s）"
    )

    # 1. 健康探活验证
    print("\n--- 第 1 步：只读账号探活 ping_mysql() ---")
    is_alive = ping_mysql()
    print(f"ping_mysql() 返回：{is_alive}")
    if not is_alive:
        print("[失败] MySQL 探活失败，请确认 enterprise-mysql 容器已启动且已运行 init_mysql.py。")
        sys.exit(1)

    # 2. INFORMATION_SCHEMA 摘要验证
    print("\n--- 第 2 步：读取表结构与中文注释摘要 get_schema_summary() ---")
    schema_summary = get_schema_summary()
    print(schema_summary)

    # 3. 执行 3 条核心业务统计查询
    print("\n--- 第 3 步：执行 3 条业务统计查询 ---")
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cursor:
            # 3.1 各表总行数统计
            print("\n[查询 1] 各业务表总行数：")
            cursor.execute(
                """
                SELECT 'departments' AS table_name, COUNT(*) AS row_count FROM departments
                UNION ALL
                SELECT 'products' AS table_name, COUNT(*) AS row_count FROM products
                UNION ALL
                SELECT 'sales_orders' AS table_name, COUNT(*) AS row_count FROM sales_orders
                """
            )
            for row in cursor.fetchall():
                print(f"  - {row['table_name']:<14} : {row['row_count']} 条")

            # 3.2 当前低于安全库存的商品清单（缺货预警）
            print("\n[查询 2] 当前低于安全库存的商品清单（stock_qty < safety_stock）：")
            cursor.execute(
                """
                SELECT
                    sku,
                    name,
                    category,
                    stock_qty,
                    safety_stock,
                    (safety_stock - stock_qty) AS shortage_qty
                FROM products
                WHERE stock_qty < safety_stock
                ORDER BY shortage_qty DESC, id ASC
                """
            )
            low_stock_rows = cursor.fetchall()
            if not low_stock_rows:
                print("  [警告] 未查询到低于安全库存的商品！")
                sys.exit(1)
            for row in low_stock_rows:
                print(
                    f"  - {row['sku']} | {row['name']}（{row['category']}）| "
                    f"当前库存={row['stock_qty']} | 安全库存={row['safety_stock']} | "
                    f"缺口={row['shortage_qty']}"
                )

            # 3.3 各部门已完成订单总销售额
            print("\n[查询 3] 各部门已完成订单总销售额（按销售额降序）：")
            cursor.execute(
                """
                SELECT
                    d.name AS department_name,
                    d.region AS region,
                    COUNT(o.id) AS completed_orders,
                    COALESCE(SUM(o.quantity), 0) AS total_qty,
                    COALESCE(SUM(o.total_amount), 0.00) AS total_revenue
                FROM departments AS d
                LEFT JOIN sales_orders AS o
                    ON o.department_id = d.id AND o.status = '已完成'
                GROUP BY d.id, d.name, d.region
                ORDER BY total_revenue DESC, d.id ASC
                """
            )
            for row in cursor.fetchall():
                print(
                    f"  - {row['department_name']}（{row['region']}）| "
                    f"已完成订单={row['completed_orders']} 单 | "
                    f"销量={row['total_qty']} 件 | "
                    f"总销售额=¥{float(row['total_revenue']):,.2f}"
                )

            # 4. 只读权限安全实测：尝试执行 DELETE 写操作并捕获 MySQL 拒绝异常
            print("\n--- 第 4 步：只读权限安全实测（尝试执行 DELETE FROM sales_orders WHERE 1 = 0） ---")
            try:
                cursor.execute("DELETE FROM sales_orders WHERE 1 = 0")
            except MySQLError as exc:
                err_code = exc.args[0] if exc.args else None
                print(f"[安全拦截通过] MySQL 权限层已成功拒绝写操作！错误码={err_code}，详情：{exc}")
            else:
                print("[安全验收失败] 危险！当前账号竟然允许执行 DELETE 操作，请立即检查权限配置！")
                sys.exit(1)
    finally:
        conn.close()

    print("\n=== V0.3 第 1 步 MySQL 连接、业务查询与只读安全验收全部通过 ===")


if __name__ == "__main__":
    main()
