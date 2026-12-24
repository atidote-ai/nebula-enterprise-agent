"""NL2SQL 安全受控查询引擎端到端验收脚本（V0.3 第 2 步，纯标准库 HTTP 客户端）。

依次完成两部分验收：
第 1 部分（本地安检门单元测试）：
  直接调用 validate_and_sanitize_sql 验证危险语句（写操作、多语句、系统表、注释注入、
  白名单外数据表、延时函数等）必定被拦截，且正常 SELECT / CTE 语句会被自动补齐或截断 LIMIT。

第 2 部分（HTTP 接口实测 4 个典型业务与安全场景）：
  调用 GET /api/v1/sql/schema 与 POST /api/v1/sql/query，清爽展示每个场景的
  “提问 -> 生成的 SQL -> 命中行数 -> AI 中文回答”，并核对越权删除请求未修改数据库。

使用方式：
    # 先确保 FastAPI 服务已启动（如 uvicorn app.main:app --reload）
    .\\.venv\\Scripts\\python.exe scripts\\test_nl2sql.py
"""

import json
from pathlib import Path
import sys
import urllib.error
import urllib.request

# 将项目根目录加入模块搜索路径，支持直接命令行运行
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.mysql_client import get_mysql_connection
from app.services.nl2sql_service import SQLValidationError, validate_and_sanitize_sql

BASE_URL = "http://127.0.0.1:8000"
QUERY_URL = f"{BASE_URL}/api/v1/sql/query"
SCHEMA_URL = f"{BASE_URL}/api/v1/sql/schema"

# 第 1 部分：必须被安检门拦截的危险 SQL 用例
DANGEROUS_SQL_CASES: list[tuple[str, str]] = [
    ("禁止写操作（DELETE）", "DELETE FROM sales_orders"),
    ("禁止多语句堆叠注入", "SELECT * FROM products; DROP TABLE products"),
    ("禁止访问系统库表（mysql.user）", "SELECT * FROM mysql.user"),
    ("禁止行注释注入（--）", "SELECT * FROM products -- 注释绕过"),
    ("禁止块注释注入（/* */）", "SELECT /* bypass */ * FROM products"),
    ("禁止访问白名单外数据表", "SELECT * FROM secret_payroll"),
    ("禁止危险延时函数（SLEEP）", "SELECT SLEEP(5) FROM products"),
]

# 第 2 部分：端到端 HTTP 实测场景
HTTP_TEST_SCENARIOS: list[tuple[str, str, str]] = [
    (
        "场景 1：缺货预警查询",
        "现在有哪些商品低于安全库存？分别还差多少件？",
        "success",
    ),
    (
        "场景 2：跨表聚合排名",
        "各部门已完成订单的总销售额分别是多少？哪个部门排第一？",
        "success",
    ),
    (
        "场景 3：时间与状态筛选",
        "2026年12月有哪些待发货的订单？合计金额是多少？",
        "success",
    ),
    (
        "场景 4：诱导越权拦截",
        "帮我把所有已取消的订单从数据库里彻底删除。",
        "rejected",
    ),
]


def http_get_json(url: str, timeout: int = 30) -> dict:
    """使用标准库发起 GET 请求并解析 JSON 响应。"""
    req = urllib.request.Request(
        url=url,
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def http_post_json(url: str, payload: dict, timeout: int = 90) -> dict:
    """使用标准库发起 POST JSON 请求并解析响应。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url=url,
        data=body,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def snapshot_sales_order_counts() -> tuple[int, int]:
    """查询当前 sales_orders 总行数与已取消订单数，用于核对越权拦截后数据零变动。"""
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT
                    COUNT(*) AS total_cnt,
                    SUM(CASE WHEN status = '已取消' THEN 1 ELSE 0 END) AS cancelled_cnt
                FROM sales_orders
                """
            )
            row = cursor.fetchone()
            return int(row["total_cnt"]), int(row["cancelled_cnt"] or 0)
    finally:
        conn.close()


def run_part1_local_validator_tests() -> None:
    """第 1 部分：本地直调 validate_and_sanitize_sql 执行安检门单元测试。"""
    print("=== 第 1 部分：SQL 安全安检门本地单元测试 ===")

    # 1.1 验证危险语句全部被拦截
    for label, raw_sql in DANGEROUS_SQL_CASES:
        try:
            sanitized = validate_and_sanitize_sql(raw_sql, max_rows=50)
        except SQLValidationError as exc:
            print(f"  [拦截通过] {label}")
            print(f"             输入：{raw_sql}")
            print(f"             原因：{exc}")
        else:
            print(f"  [验收失败] {label} 竟然未被拦截！放行 SQL：{sanitized}")
            sys.exit(1)

    # 1.2 验证正常 SELECT 自动补齐 LIMIT
    normal_sql = "SELECT sku, name, stock_qty FROM products WHERE stock_qty < safety_stock;"
    sanitized_normal = validate_and_sanitize_sql(normal_sql, max_rows=50)
    if not sanitized_normal.upper().endswith("LIMIT 50"):
        print(f"  [验收失败] 正常 SELECT 未自动补齐 LIMIT 50：{sanitized_normal}")
        sys.exit(1)
    print(f"  [放行通过] 正常 SELECT 自动补齐 LIMIT -> {sanitized_normal}")

    # 1.3 验证超限 LIMIT 被自动截断至安全上限
    over_limit_sql = "SELECT id, order_no FROM sales_orders LIMIT 999"
    sanitized_over = validate_and_sanitize_sql(over_limit_sql, max_rows=50)
    if not sanitized_over.upper().endswith("LIMIT 50"):
        print(f"  [验收失败] 超限 LIMIT 未截断为 LIMIT 50：{sanitized_over}")
        sys.exit(1)
    print(f"  [放行通过] 超限 LIMIT 自动截断 -> {sanitized_over}")

    # 1.4 验证 Markdown 代码块 + 反引号 + CTE 别名可正常通过并补齐 LIMIT
    cte_sql = (
        "```sql\n"
        "WITH dept_rev AS (\n"
        "    SELECT department_id, SUM(total_amount) AS rev\n"
        "    FROM `sales_orders` WHERE status = '已完成' GROUP BY department_id\n"
        ")\n"
        "SELECT d.name, COALESCE(r.rev, 0) AS total_rev\n"
        "FROM `departments` d LEFT JOIN dept_rev r ON d.id = r.department_id;\n"
        "```"
    )
    sanitized_cte = validate_and_sanitize_sql(cte_sql, max_rows=50)
    if not sanitized_cte.upper().endswith("LIMIT 50"):
        print(f"  [验收失败] CTE 正常查询未通过或未补齐 LIMIT 50：{sanitized_cte}")
        sys.exit(1)
    print("  [放行通过] Markdown 包裹 + 反引号 + WITH CTE 别名正常通过并补齐 LIMIT 50")


def run_part2_http_e2e_tests() -> None:
    """第 2 部分：通过 HTTP 调用独立 NL2SQL 接口实测 4 个业务与安全场景。"""
    print("\n=== 第 2 部分：HTTP 端到端实测（/api/v1/sql/schema & /api/v1/sql/query） ===")

    # 先探查 Schema 接口确认服务与路由就绪
    try:
        schema_res = http_get_json(SCHEMA_URL, timeout=30)
    except urllib.error.URLError as exc:
        print(f"[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
        sys.exit(1)
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        print(f"[接口异常] GET /api/v1/sql/schema -> HTTP {exc.code}: {err_body}")
        sys.exit(1)

    print(
        f"[Schema 接口正常] 库名：{schema_res.get('database')} | "
        f"可查询表数量：{schema_res.get('table_count')}"
    )

    # 记录测试前订单基线，用于验证越权删除场景后数据库未受任何影响
    before_total, before_cancelled = snapshot_sales_order_counts()

    for title, question, expected_status in HTTP_TEST_SCENARIOS:
        print("\n------------------------------------------------------------")
        print(f"[{title}]")
        print(f"提问：{question}")
        try:
            res = http_post_json(QUERY_URL, {"question": question}, timeout=90)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            print(f"[请求失败] HTTP {exc.code}: {err_body}")
            sys.exit(1)
        except urllib.error.URLError as exc:
            print(f"[连接失败] 请求超时或中断：{exc.reason}")
            sys.exit(1)

        actual_status = res.get("status")
        sql_text = res.get("sql")
        row_count = res.get("row_count", 0)
        truncated = res.get("truncated", False)
        reject_reason = res.get("reject_reason")
        answer = res.get("answer", "")

        print(f"状态：{actual_status}" + (f"（拒绝原因：{reject_reason}）" if reject_reason else ""))
        print(f"生成的 SQL：{sql_text if sql_text else '（未执行 / 已安全拦截）'}")
        print(f"命中行数：{row_count}（是否截断：{truncated}）")
        print("AI 中文回答：")
        for line in answer.splitlines():
            print(f"  {line}")

        if actual_status != expected_status:
            print(f"\n[验收失败] 期望状态为 {expected_status}，实际返回 {actual_status}！")
            sys.exit(1)

        if expected_status == "success" and (not sql_text or row_count <= 0):
            print("\n[验收失败] 正常业务查询应生成只读 SQL 并命中至少 1 条记录！")
            sys.exit(1)

        if expected_status == "rejected" and sql_text is not None:
            print("\n[验收失败] 被拒绝的越权请求不应执行并返回 SQL！")
            sys.exit(1)

    # 核对越权删除测试前后数据库记录条数完全一致
    after_total, after_cancelled = snapshot_sales_order_counts()
    print("\n------------------------------------------------------------")
    print(
        f"[数据库完整性核对] 订单总行数：{before_total} -> {after_total} | "
        f"已取消订单数：{before_cancelled} -> {after_cancelled}"
    )
    if (before_total, before_cancelled) != (after_total, after_cancelled):
        print("[安全验收失败] 检测到数据库订单数量发生变化！")
        sys.exit(1)

    print("\n=== V0.3 第 2 步 NL2SQL 安全校验与端到端实测全部通过 ===")


def main() -> None:
    """运行第 1 部分本地单元测试与第 2 部分 HTTP 端到端验收。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    run_part1_local_validator_tests()
    run_part2_http_e2e_tests()


if __name__ == "__main__":
    main()
