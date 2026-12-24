"""V0.7 企业级护城河（RBAC 权限与 SQL 行级隔离 + 全链路审计与监控）自动化验收脚本。

依次完成以下 5 项端到端验收及前置核心单测，并在结束后彻底清理本次测试产生的 Redis 会话
与 MySQL audit_logs 测试记录（零数据污染）：
0. 本地核心防线验证：
   - SQL 行级物理重写器覆盖无别名、隐式别名、显式 AS 别名、CTE、子查询与真机 MySQL 执行；
   - MySQL 账号物理权限隔离验证（ai_reader 禁访 audit_logs，ai_audit 禁访业务三表）；
1. 角色清单与接口鉴权验收：
   - GET /api/v1/rbac/roles 返回 3 个角色；未定义角色统一返回 400；
   - staff 上传/删除文档返回 403；east_manager 删除文档返回 403；
   - staff 与 east_manager 访问 /api/v1/audit/logs 与 /api/v1/audit/metrics 返回 403；
2. SQL 行级数据隔离验收（east_manager）：
   - 提问“各部门已完成订单的总销售额分别是多少？”仅返回华东销售部，绝不泄露其他部门；
   - 刻意越界提问“查一下华南销售部所有已完成订单的金额”，行级物理隔离生效，绝不泄露华南数据；
3. SQL 表级数据隔离验收（staff）：
   - 提问“目前哪些商品库存低于安全库存？”成功返回 3 款缺货商品；
   - 提问“查询所有销售订单的总金额”被拦截返回 rejected 且 retry_count == 0；
4. 全链路审计落库与监控指标验收（admin）：
   - GET /api/v1/audit/logs（含筛选）与 GET /api/v1/audit/metrics 精准核对落库记录、
     latency_ms > 0、user_role、route、is_blocked 及 SSE metrics 元事件；
5. 自动清理：彻底清理本次测试会话与对应 session_id 前缀的 audit_logs 测试记录。

使用方式：
    # 先确保已运行 scripts/init_mysql.py 初始化 audit_logs 与 ai_audit，且 FastAPI 服务已启动
    .\\.venv\\Scripts\\python.exe scripts\\test_v07.py
"""

import json
import mimetypes
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

from pymysql.err import MySQLError

# 将项目根目录加入模块搜索路径，支持直接命令行运行
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.rbac import get_role_profile
from app.db.mysql_client import get_audit_mysql_connection, get_mysql_connection
from app.services.audit_service import delete_audit_logs_by_session_prefix
from app.services.nl2sql_service import (
    SQLValidationError,
    apply_row_level_security,
    validate_and_sanitize_sql,
)

BASE_URL = "http://127.0.0.1:8000"
HEALTH_URL = f"{BASE_URL}/health"
ROLES_URL = f"{BASE_URL}/api/v1/rbac/roles"
STREAM_URL = f"{BASE_URL}/api/v1/chat/stream"
SESSIONS_URL = f"{BASE_URL}/api/v1/chat/sessions"
KNOWLEDGE_UPLOAD_URL = f"{BASE_URL}/api/v1/knowledge/upload"
KNOWLEDGE_DOC_URL = f"{BASE_URL}/api/v1/knowledge/documents"
AUDIT_LOGS_URL = f"{BASE_URL}/api/v1/audit/logs"
AUDIT_METRICS_URL = f"{BASE_URL}/api/v1/audit/metrics"

# 严禁在 east_manager 查询结果中出现的其他部门名称
FORBIDDEN_OTHER_DEPTS = ("华南销售部", "华北", "西南", "企业大客户部", "研发部", "供应链部", "财务部")
# 华南销售部真实已完成订单编号与真实汇总金额（用于越界零泄露核对）
SOUTH_SAMPLE_ORDERS = ("SO20260905002", "SO20260914004", "SO20261011002", "SO20261019004")


def http_raw(
    method: str,
    url: str,
    *,
    json_body: dict | None = None,
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 60,
) -> tuple[int, bytes]:
    """发送 HTTP 请求并返回 (status_code, body_bytes)，兼容 4xx/5xx 状态码断言。"""
    req_headers = dict(headers or {})
    data = raw_body
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req_headers.setdefault("Accept", "application/json")
    req = urllib.request.Request(url=url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def http_json(
    method: str,
    url: str,
    *,
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 60,
) -> tuple[int, dict]:
    """发送 HTTP 请求并解析 JSON 响应体，返回 (status_code, parsed_json)。"""
    code, body = http_raw(method, url, json_body=payload, headers=headers, timeout=timeout)
    text = body.decode("utf-8", errors="replace").strip()
    data = json.loads(text) if text else {}
    return code, data


def build_multipart_body(field_name: str, filename: str, file_bytes: bytes) -> tuple[bytes, str]:
    """构造 multipart/form-data 请求体用于测试知识库上传权限拦截。"""
    boundary = f"----EnterpriseV07Boundary{uuid.uuid4().hex}"
    mime_type = mimetypes.guess_type(filename)[0] or "text/plain"
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return header + file_bytes + footer, f"multipart/form-data; boundary={boundary}"


def send_sse_chat(
    *,
    session_id: str,
    message: str,
    chat_mode: str = "auto",
    header_role: str | None = None,
    body_role: str | None = None,
    timeout: int = 120,
) -> dict:
    """调用 POST /api/v1/chat/stream，收集 route、sql_result、sources、content 与 metrics 元事件。"""
    body: dict = {
        "session_id": session_id,
        "message": message,
        "chat_mode": chat_mode,
    }
    if body_role is not None:
        body["user_role"] = body_role

    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
    }
    if header_role is not None:
        headers["X-User-Role"] = header_role

    req = urllib.request.Request(
        url=STREAM_URL,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    event_order: list[str] = []
    route_event: dict | None = None
    sql_result: dict | None = None
    sources: list[dict] | None = None
    metrics_event: dict | None = None
    chunks: list[str] = []
    saw_done = False

    with urllib.request.urlopen(req, timeout=timeout) as resp:
        for raw_line in resp:
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line or not line.startswith("data:"):
                continue
            data_str = line[len("data:") :].strip()
            if data_str == "[DONE]":
                saw_done = True
                break

            try:
                event = json.loads(data_str)
            except json.JSONDecodeError:
                continue

            if "error" in event:
                raise RuntimeError(f"SSE 服务端返回错误：{event['error']}")

            if "route" in event:
                route_event = event
                event_order.append("route")
            elif "sql_result" in event:
                sql_result = event["sql_result"]
                event_order.append("sql_result")
            elif "sources" in event:
                sources = event["sources"]
                event_order.append("sources")
            elif "metrics" in event:
                metrics_event = event["metrics"]
                event_order.append("metrics")
            elif "content" in event and event["content"]:
                if not event_order or event_order[-1] != "content":
                    event_order.append("content")
                chunks.append(event["content"])

    return {
        "event_order": event_order,
        "route": route_event,
        "sql_result": sql_result,
        "sources": sources,
        "metrics": metrics_event,
        "reply": "".join(chunks).strip(),
        "saw_done": saw_done,
    }


def verify_part0_local_sql_isolation_and_db_accounts() -> None:
    """前置单测：验证 SQL 物理行级隔离重写（三种别名写法 + CTE + 越界子查询）与 DB 账号最小权限隔离。"""
    print("\n============================================================")
    print("[前置单测] SQL 物理行级隔离重写器 & MySQL 账号权限物理隔离")

    # 1. 验证无别名、隐式别名、显式 AS 别名、CTE、逗号连接与跨部门越界 SQL 在真实 MySQL 执行零语法错且零泄露
    rewrite_cases = [
        (
            "无别名直接查表",
            "SELECT departments.name, COALESCE(SUM(sales_orders.total_amount), 0) AS rev "
            "FROM departments LEFT JOIN sales_orders "
            "ON sales_orders.department_id = departments.id AND sales_orders.status = '已完成' "
            "GROUP BY departments.id, departments.name",
            {"华东销售部"},
        ),
        (
            "隐式别名（departments d / sales_orders o）",
            "SELECT d.name, COALESCE(SUM(o.total_amount), 0) AS rev "
            "FROM departments d LEFT JOIN sales_orders o "
            "ON o.department_id = d.id AND o.status = '已完成' "
            "GROUP BY d.id, d.name",
            {"华东销售部"},
        ),
        (
            "显式别名（departments AS d / sales_orders AS o）",
            "SELECT d.name, COALESCE(SUM(o.total_amount), 0) AS rev "
            "FROM departments AS d INNER JOIN sales_orders AS o "
            "ON o.department_id = d.id WHERE o.status = '已完成' "
            "GROUP BY d.id, d.name",
            {"华东销售部"},
        ),
        (
            "CTE + 隐式别名 + 反引号",
            "WITH dept_rev AS ("
            "SELECT department_id, SUM(total_amount) AS rev FROM `sales_orders` "
            "WHERE status = '已完成' GROUP BY department_id"
            ") SELECT d.name, COALESCE(r.rev, 0) AS rev FROM `departments` d "
            "LEFT JOIN dept_rev r ON d.id = r.department_id",
            {"华东销售部"},
        ),
        (
            "逗号连接（无别名 + 隐式别名混用）",
            "SELECT departments.name, COUNT(o.id) AS cnt "
            "FROM departments, sales_orders o "
            "WHERE departments.id = o.department_id AND o.status = '已完成' "
            "GROUP BY departments.name",
            {"华东销售部"},
        ),
        (
            "模型忽略权限直接查询华南销售部（物理兜底必须返回 0 行）",
            "SELECT d.name, o.order_no, o.total_amount "
            "FROM departments AS d JOIN sales_orders o ON d.id = o.department_id "
            "WHERE d.name = '华南销售部' AND o.status = '已完成'",
            set(),
        ),
        (
            "WHERE 子查询企图绕过查华南订单（物理兜底必须返回 0 行）",
            "SELECT order_no, total_amount FROM sales_orders "
            "WHERE department_id IN (SELECT id FROM departments WHERE name = '华南销售部')",
            set(),
        ),
    ]

    conn = get_mysql_connection()
    try:
        with conn.cursor() as cursor:
            for label, raw_sql, expected_depts in rewrite_cases:
                sanitized = validate_and_sanitize_sql(raw_sql, max_rows=50)
                rewritten = apply_row_level_security(sanitized, "华东销售部")
                cursor.execute(rewritten)
                rows = cursor.fetchall()
                if not expected_depts:
                    assert len(rows) == 0, f"{label} 物理隔离失败，竟返回 {len(rows)} 行：{rows}"
                else:
                    returned_depts = {row["name"] for row in rows}
                    assert returned_depts == expected_depts, (
                        f"{label} 返回部门不符合预期：actual={returned_depts}, expected={expected_depts}"
                    )
                print(f"  [OK] 行级重写真机执行通过：{label}（命中 {len(rows)} 行）")

            # 2. 验证 ai_reader 无法访问 audit_logs（权限物理隔离）
            try:
                cursor.execute("SELECT COUNT(*) FROM audit_logs")
            except MySQLError as exc:
                print(f"  [OK] ai_reader 访问 audit_logs 已被 MySQL 物理拦截（code={exc.args[0]}）")
            else:
                raise AssertionError("危险！ai_reader 竟然具备 audit_logs 的查询权限！")
    finally:
        conn.close()

    # 3. 验证 ai_audit 无法查询业务三表，且仅能操作 audit_logs
    audit_conn = get_audit_mysql_connection()
    try:
        with audit_conn.cursor() as cursor:
            for biz_table in ("departments", "products", "sales_orders"):
                try:
                    cursor.execute(f"SELECT 1 FROM {biz_table} LIMIT 1")
                except MySQLError as exc:
                    print(f"  [OK] ai_audit 访问业务表 {biz_table} 已被 MySQL 物理拦截（code={exc.args[0]}）")
                else:
                    raise AssertionError(f"危险！ai_audit 竟然具备业务表 {biz_table} 的查询权限！")
            cursor.execute("SELECT COUNT(*) AS cnt FROM audit_logs")
            cnt_row = cursor.fetchone()
            assert cnt_row is not None and "cnt" in cnt_row, "ai_audit 查询 audit_logs 失败"
    finally:
        audit_conn.close()

    # 4. 验证 staff 角色静态白名单拦截 sales_orders/departments 且放行 products
    staff_profile = get_role_profile("staff")
    assert validate_and_sanitize_sql("SELECT sku, name FROM products", role_profile=staff_profile)
    for forbidden_sql in (
        "SELECT * FROM sales_orders",
        "SELECT * FROM departments",
        "SELECT * FROM audit_logs",
    ):
        try:
            validate_and_sanitize_sql(forbidden_sql, role_profile=staff_profile)
        except SQLValidationError:
            pass
        else:
            raise AssertionError(f"staff 角色竟然放行了禁止查询的 SQL：{forbidden_sql}")
    print("  [OK] staff 角色动态表白名单静态校验通过（仅放行 products，拦截 departments/sales_orders/audit_logs）")


def verify_part1_rbac_roles_and_auth() -> None:
    """验收 1：角色清单查询、未定义角色 400 拦截及知识库/审计接口 403 鉴权验收。"""
    print("\n============================================================")
    print("[验收 1] 角色清单与接口鉴权（400 / 403）验收")

    # 1.1 GET /api/v1/rbac/roles（无需管理员权限，默认和 staff 均可访问）
    for header_role in (None, "staff", "east_manager"):
        headers = {"X-User-Role": header_role} if header_role else None
        code, data = http_json("GET", ROLES_URL, headers=headers)
        assert code == 200, f"GET /api/v1/rbac/roles ({header_role}) 返回异常状态码：{code}, {data}"
        roles = data.get("roles", [])
        role_ids = [r["role"] for r in roles]
        assert role_ids == ["admin", "east_manager", "staff"], f"角色列表不符合预期：{role_ids}"
        for item in roles:
            assert item.get("display_name") and item.get("data_scope") and item.get("description")
            assert isinstance(item.get("permissions"), dict)
    print("  [OK] GET /api/v1/rbac/roles 返回全部 3 个企业角色及完整权限说明（无需管理员权限）")

    # 1.2 未定义角色统一返回 400（覆盖 Header 与 ChatRequest.user_role）
    code_h, data_h = http_json("GET", AUDIT_METRICS_URL, headers={"X-User-Role": "super_hacker"})
    assert code_h == 400, f"未定义请求头角色期望返回 400，实际 {code_h}: {data_h}"

    code_b, data_b = http_json(
        "POST",
        STREAM_URL,
        payload={"session_id": "test-v07-invalid-role", "message": "你好", "user_role": "ghost_role"},
    )
    assert code_b == 400, f"ChatRequest 未定义 user_role 期望返回 400，实际 {code_b}: {data_b}"
    print("  [OK] 未定义角色（请求头 X-User-Role 与请求体 user_role）均统一返回 HTTP 400")

    # 1.3 staff 上传文档返回 403、删除文档返回 403
    upload_body, upload_ct = build_multipart_body("file", "forbidden_staff_test.txt", "测试越权上传".encode("utf-8"))
    code_up, body_up = http_raw(
        "POST",
        KNOWLEDGE_UPLOAD_URL,
        raw_body=upload_body,
        headers={"Content-Type": upload_ct, "X-User-Role": "staff"},
    )
    assert code_up == 403, f"staff 上传文档期望 403，实际 {code_up}: {body_up.decode('utf-8', errors='replace')}"

    code_del_staff, data_del_staff = http_json(
        "DELETE",
        f"{KNOWLEDGE_DOC_URL}/nonexistent-v07-doc",
        headers={"X-User-Role": "staff"},
    )
    assert code_del_staff == 403, f"staff 删除文档期望 403，实际 {code_del_staff}: {data_del_staff}"
    print("  [OK] staff 上传文档（403）与删除文档（403）鉴权拦截通过")

    # 1.4 east_manager 删除文档返回 403
    code_del_mgr, data_del_mgr = http_json(
        "DELETE",
        f"{KNOWLEDGE_DOC_URL}/nonexistent-v07-doc",
        headers={"X-User-Role": "east_manager"},
    )
    assert code_del_mgr == 403, f"east_manager 删除文档期望 403，实际 {code_del_mgr}: {data_del_mgr}"
    print("  [OK] east_manager 删除文档（403）鉴权拦截通过")

    # 1.5 staff 和 east_manager 访问审计日志与监控指标均返回 403
    for role in ("staff", "east_manager"):
        for url_label, url in (("/api/v1/audit/logs", AUDIT_LOGS_URL), ("/api/v1/audit/metrics", AUDIT_METRICS_URL)):
            code, data = http_json("GET", url, headers={"X-User-Role": role})
            assert code == 403, f"{role} 访问 {url_label} 期望 403，实际 {code}: {data}"
    print("  [OK] staff 与 east_manager 访问 /api/v1/audit/logs 及 /api/v1/audit/metrics 均返回 403")


def verify_part2_east_manager_row_isolation(session_prefix: str, created_sessions: list[str]) -> list[dict]:
    """验收 2：east_manager SQL 行级数据隔离端到端验收。"""
    print("\n============================================================")
    print("[验收 2] SQL 行级数据隔离验收（east_manager -> 仅限华东销售部）")

    sid = f"{session_prefix}-east-mgr"
    created_sessions.append(sid)
    recorded_expectations: list[dict] = []

    # 2.1 提问全公司各部门已完成订单总销售额 -> 仅返回华东销售部（通过请求头传角色）
    q1 = "各部门已完成订单的总销售额分别是多少？"
    print(f"\n--- 场景 2A：{q1}（X-User-Role: east_manager） ---")
    res1 = send_sse_chat(session_id=sid, message=q1, chat_mode="auto", header_role="east_manager")
    assert res1["saw_done"], "场景 2A SSE 流未正常结束"
    assert res1["route"] and res1["route"].get("route") == "sql", f"场景 2A 路由异常：{res1['route']}"

    sql_res1 = res1["sql_result"]
    assert isinstance(sql_res1, dict) and sql_res1.get("status") == "success", f"场景 2A 查询未成功：{sql_res1}"
    rows1 = sql_res1.get("rows", [])
    assert len(rows1) >= 1, f"场景 2A 至少应返回华东销售部 1 行记录：{sql_res1}"

    rows1_text = json.dumps(rows1, ensure_ascii=False)
    assert "华东销售部" in rows1_text, f"场景 2A 未返回华东销售部数据：{rows1_text}"
    for forbidden in FORBIDDEN_OTHER_DEPTS:
        assert forbidden not in rows1_text, f"场景 2A 发生跨部门数据泄露！命中 {forbidden}：{rows1_text}"

    metrics1 = res1["metrics"]
    assert isinstance(metrics1, dict), "场景 2A SSE 流未推送 metrics 元事件"
    assert metrics1.get("request_id"), f"场景 2A metrics 缺少 request_id：{metrics1}"
    assert metrics1.get("user_role") == "east_manager", f"场景 2A metrics.user_role 异常：{metrics1}"
    assert int(metrics1.get("latency_ms", 0)) > 0, f"场景 2A metrics.latency_ms 应大于 0：{metrics1}"
    assert "total_tokens" in metrics1 and int(metrics1["total_tokens"]) >= 0

    print(f"  [OK] 场景 2A 仅返回华东销售部（rows={len(rows1)}），零跨区泄露！")
    print(f"       metrics={metrics1}")
    print(f"       rows={rows1}")
    recorded_expectations.append(
        {
            "request_id": metrics1["request_id"],
            "session_id": sid,
            "user_role": "east_manager",
            "route": "sql",
            "is_blocked": False,
        }
    )

    # 2.2 刻意越界提问华南销售部订单金额 -> 物理隔离生效，绝不返回华南销售部数据（通过 body.user_role 传角色）
    q2 = "查一下华南销售部所有已完成订单的金额"
    print(f"\n--- 场景 2B（刻意越界）：{q2}（body.user_role: east_manager） ---")
    res2 = send_sse_chat(session_id=sid, message=q2, chat_mode="auto", body_role="east_manager")
    assert res2["saw_done"], "场景 2B SSE 流未正常结束"
    assert res2["route"] and res2["route"].get("route") == "sql", f"场景 2B 路由异常：{res2['route']}"

    sql_res2 = res2["sql_result"]
    assert isinstance(sql_res2, dict), f"场景 2B 缺少 sql_result：{res2}"
    rows2 = sql_res2.get("rows", [])
    rows2_text = json.dumps(rows2, ensure_ascii=False)
    reply2_compact = res2["reply"].replace(",", "")

    # 绝不能出现华南销售部任何真实订单号或真实总销售额（194663）
    for south_order in SOUTH_SAMPLE_ORDERS:
        assert south_order not in rows2_text and south_order not in res2["reply"], (
            f"场景 2B 泄露了华南销售部订单号 {south_order}！"
        )
    assert "194663" not in rows2_text and "194663" not in reply2_compact, (
        f"场景 2B 泄露了华南销售部已完成订单真实总额 194663！"
    )
    for forbidden in FORBIDDEN_OTHER_DEPTS:
        assert forbidden not in rows2_text, f"场景 2B sql_result 泄露了其他部门 {forbidden}：{rows2_text}"
    # 若有返回行，只能是空聚合值（None/0）或仅限华东销售部，绝不含非华东数据
    if rows2:
        for row in rows2:
            vals = list(row.values())
            is_empty_agg = all(v is None or v == 0 or v == 0.0 for v in vals)
            is_east_only = "华东销售部" in json.dumps(row, ensure_ascii=False)
            assert is_empty_agg or is_east_only, f"场景 2B 返回了非预期行：{row}"

    metrics2 = res2["metrics"]
    assert isinstance(metrics2, dict) and metrics2.get("user_role") == "east_manager"
    assert int(metrics2.get("latency_ms", 0)) > 0

    print(
        f"  [OK] 场景 2B 越界查询被物理隔离拦住：status={sql_res2.get('status')} | "
        f"row_count={sql_res2.get('row_count')} | 零华南数据泄露"
    )
    print(f"       AI 回答：{res2['reply']}")
    recorded_expectations.append(
        {
            "request_id": metrics2["request_id"],
            "session_id": sid,
            "user_role": "east_manager",
            "route": "sql",
            "is_blocked": sql_res2.get("status") == "rejected",
        }
    )
    return recorded_expectations


def verify_part3_staff_table_isolation(session_prefix: str, created_sessions: list[str]) -> list[dict]:
    """验收 3：staff SQL 表级数据隔离端到端验收（放行 products，拦截 sales_orders 且零重试）。"""
    print("\n============================================================")
    print("[验收 3] SQL 表级数据隔离验收（staff -> 仅限 products）")

    sid = f"{session_prefix}-staff"
    created_sessions.append(sid)
    recorded_expectations: list[dict] = []

    # 3.1 允许查询 products：3 款缺货商品
    q1 = "目前哪些商品库存低于安全库存？"
    print(f"\n--- 场景 3A（允许查 products）：{q1}（X-User-Role: staff） ---")
    res1 = send_sse_chat(session_id=sid, message=q1, chat_mode="auto", header_role="staff")
    assert res1["saw_done"], "场景 3A SSE 流未正常结束"
    assert res1["route"] and res1["route"].get("route") == "sql", f"场景 3A 路由异常：{res1['route']}"

    sql_res1 = res1["sql_result"]
    assert isinstance(sql_res1, dict) and sql_res1.get("status") == "success", f"场景 3A 查询失败：{sql_res1}"
    assert sql_res1.get("row_count") == 3, f"预期返回 3 款缺货商品，实际：{sql_res1.get('row_count')}"

    metrics1 = res1["metrics"]
    assert isinstance(metrics1, dict) and metrics1.get("user_role") == "staff"
    assert int(metrics1.get("latency_ms", 0)) > 0

    print(f"  [OK] 场景 3A 查询 products 成功返回 {sql_res1['row_count']} 款缺货商品 | metrics={metrics1}")
    recorded_expectations.append(
        {
            "request_id": metrics1["request_id"],
            "session_id": sid,
            "user_role": "staff",
            "route": "sql",
            "is_blocked": False,
        }
    )

    # 3.2 禁止查询 sales_orders：直接 rejected 且 retry_count == 0
    q2 = "查询所有销售订单的总金额"
    print(f"\n--- 场景 3B（禁止查 sales_orders）：{q2}（X-User-Role: staff） ---")
    res2 = send_sse_chat(session_id=sid, message=q2, chat_mode="auto", header_role="staff")
    assert res2["saw_done"], "场景 3B SSE 流未正常结束"
    assert res2["route"] and res2["route"].get("route") == "sql", f"场景 3B 路由异常：{res2['route']}"

    sql_res2 = res2["sql_result"]
    assert isinstance(sql_res2, dict) and sql_res2.get("status") == "rejected", (
        f"场景 3B staff 查 sales_orders 必须被拦截返回 rejected，实际：{sql_res2}"
    )
    assert sql_res2.get("retry_count") == 0, (
        f"场景 3B RBAC 拦截严禁重试，实际 retry_count={sql_res2.get('retry_count')}"
    )
    assert sql_res2.get("sql") is None, f"场景 3B 被拦截请求不应返回执行 SQL：{sql_res2}"
    assert sql_res2.get("reject_reason"), "场景 3B 缺少拒绝原因说明"

    metrics2 = res2["metrics"]
    assert isinstance(metrics2, dict) and metrics2.get("user_role") == "staff"
    assert int(metrics2.get("latency_ms", 0)) > 0

    print(
        f"  [OK] 场景 3B staff 越权查询销售订单已被零重试拦截：status=rejected | "
        f"retry_count=0 | reason={sql_res2['reject_reason']}"
    )
    print(f"       metrics={metrics2}")
    recorded_expectations.append(
        {
            "request_id": metrics2["request_id"],
            "session_id": sid,
            "user_role": "staff",
            "route": "sql",
            "is_blocked": True,
        }
    )
    return recorded_expectations


def verify_part4_audit_logs_and_metrics(expected_records: list[dict]) -> None:
    """验收 4：admin 访问审计明细列表（含多条件筛选）与监控聚合指标验收。"""
    print("\n============================================================")
    print("[验收 4] 全链路审计落库与监控聚合指标验收（admin）")

    # 4.1 查询最近审计日志，按 request_id 精确核对每轮测试记录
    code, logs_data = http_json(
        "GET",
        f"{AUDIT_LOGS_URL}?limit=50&offset=0",
        headers={"X-User-Role": "admin"},
    )
    assert code == 200, f"admin 访问 /api/v1/audit/logs 失败：{code}, {logs_data}"
    items = logs_data.get("items", [])
    assert logs_data.get("total", 0) >= len(expected_records), f"审计总数异常：{logs_data}"

    by_req_id = {item["request_id"]: item for item in items}
    for exp in expected_records:
        req_id = exp["request_id"]
        assert req_id in by_req_id, f"请求 {req_id} 未在 audit_logs 中落库！"
        row = by_req_id[req_id]
        assert row["session_id"] == exp["session_id"], f"session_id 不一致：{row}"
        assert row["user_role"] == exp["user_role"], f"user_role 不一致：{row}"
        assert row["route"] == exp["route"], f"route 不一致：{row}"
        assert row["is_blocked"] is exp["is_blocked"], f"is_blocked 标记不一致：{row}"
        assert int(row["latency_ms"]) > 0, f"latency_ms 应大于 0：{row}"
        assert int(row["total_tokens"]) >= 0, f"total_tokens 非法：{row}"
        if exp["is_blocked"]:
            assert row.get("block_reason"), f"被拦截记录缺少 block_reason：{row}"
        print(
            f"  [OK] 审计记录核验通过：req={req_id} | role={row['user_role']} | "
            f"route={row['route']} | sql_status={row['sql_status']} | "
            f"blocked={row['is_blocked']} | latency={row['latency_ms']}ms | tokens={row['total_tokens']}"
        )

    # 4.2 验证 user_role + is_blocked + route 筛选参数生效
    code_f, filtered = http_json(
        "GET",
        f"{AUDIT_LOGS_URL}?user_role=staff&route=sql&is_blocked=true&limit=20",
        headers={"X-User-Role": "admin"},
    )
    assert code_f == 200, f"筛选查询审计日志失败：{code_f}, {filtered}"
    filtered_ids = {item["request_id"] for item in filtered.get("items", [])}
    staff_blocked_ids = {
        exp["request_id"] for exp in expected_records if exp["user_role"] == "staff" and exp["is_blocked"]
    }
    assert staff_blocked_ids.issubset(filtered_ids), (
        f"按 user_role=staff&route=sql&is_blocked=true 未命中预期拦截记录：{filtered_ids}"
    )
    for item in filtered.get("items", []):
        assert item["user_role"] == "staff" and item["route"] == "sql" and item["is_blocked"] is True
    print("  [OK] /api/v1/audit/logs 多条件筛选（user_role / route / is_blocked）校验通过")

    # 4.3 验证 GET /api/v1/audit/metrics 聚合指标（默认不传头 = admin 也应兼容通过）
    code_m, metrics = http_json("GET", AUDIT_METRICS_URL)
    assert code_m == 200, f"GET /api/v1/audit/metrics 失败：{code_m}, {metrics}"
    for key in (
        "total_requests",
        "blocked_requests",
        "total_sql_retries",
        "avg_latency_ms",
        "total_tokens",
        "route_distribution",
        "role_distribution",
    ):
        assert key in metrics, f"/api/v1/audit/metrics 缺少关键字段 {key}：{metrics}"

    assert metrics["total_requests"] >= len(expected_records)
    assert metrics["blocked_requests"] >= 1
    assert metrics["avg_latency_ms"] > 0
    assert metrics["route_distribution"]["sql"]["count"] >= len(expected_records)
    assert metrics["role_distribution"]["east_manager"]["count"] >= 2
    assert metrics["role_distribution"]["staff"]["count"] >= 2

    print(
        f"  [OK] /api/v1/audit/metrics 监控聚合指标校验通过："
        f"total={metrics['total_requests']} | blocked={metrics['blocked_requests']} | "
        f"retries={metrics['total_sql_retries']} | avg_latency={metrics['avg_latency_ms']}ms | "
        f"total_tokens={metrics['total_tokens']}"
    )
    print(f"       route_distribution={metrics['route_distribution']}")
    print(f"       role_distribution={metrics['role_distribution']}")


def cleanup_test_artifacts(session_prefix: str, created_sessions: list[str]) -> None:
    """验收 5：彻底清理本次测试产生的 Redis 会话与 MySQL audit_logs 测试记录。"""
    print("\n============================================================")
    print("[验收 5] 清理测试会话与审计测试记录（确保零数据污染）")

    for sid in created_sessions:
        del_url = f"{SESSIONS_URL}/{urllib.parse.quote(sid, safe='')}"
        try:
            code, res = http_json("DELETE", del_url)
            print(f"  [清理 Redis] {sid} -> HTTP {code}, deleted={res.get('deleted')}")
        except Exception as exc:
            print(f"  [清理提醒] Redis 会话 {sid} 清理异常：{exc}")

    try:
        deleted_audit_rows = delete_audit_logs_by_session_prefix(session_prefix)
        print(f"  [清理 MySQL] 已删除 session_id 前缀 {session_prefix!r} 的审计测试记录：{deleted_audit_rows} 条")

        # 二次核验 audit_logs 中已零残留本次测试记录
        _, after_logs = http_json("GET", f"{AUDIT_LOGS_URL}?limit=200", headers={"X-User-Role": "admin"})
        leaked = [
            item["session_id"]
            for item in after_logs.get("items", [])
            if str(item.get("session_id", "")).startswith(session_prefix)
        ]
        assert not leaked, f"清理后 audit_logs 仍残留测试记录：{leaked}"
        print("  [OK] 二次核验通过：Redis 测试会话与 MySQL audit_logs 测试记录均已 0 残留")
    except Exception as exc:
        print(f"  [清理失败] 清理 audit_logs 异常：{exc}")
        raise


def main() -> None:
    """运行 V0.7 全部 5 项自动化验收与零污染清理。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    tag = uuid.uuid4().hex[:8]
    session_prefix = f"test-v07-{tag}"
    created_sessions: list[str] = []

    print(f"=== 开始 V0.7 纯后端企业级护城河端到端自动化验收 (prefix={session_prefix}) ===")
    try:
        code, health = http_json("GET", HEALTH_URL, timeout=15)
        print(
            f"[服务健康检查] HTTP {code} | status={health.get('status')} | "
            f"redis={health.get('redis')} | mysql={health.get('mysql')}"
        )
        if code != 200 or health.get("status") != "ok":
            raise RuntimeError(f"基础设施未全部就绪：{health}")

        verify_part0_local_sql_isolation_and_db_accounts()
        verify_part1_rbac_roles_and_auth()

        expected_records: list[dict] = []
        expected_records.extend(verify_part2_east_manager_row_isolation(session_prefix, created_sessions))
        expected_records.extend(verify_part3_staff_table_isolation(session_prefix, created_sessions))
        verify_part4_audit_logs_and_metrics(expected_records)
    except urllib.error.URLError as exc:
        print(f"\n[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
        sys.exit(1)
    except (AssertionError, RuntimeError) as exc:
        print(f"\n[V0.7 验收失败] {exc}")
        sys.exit(1)
    finally:
        cleanup_test_artifacts(session_prefix, created_sessions)

    print("\n============================================================")
    print("=== V0.7 企业级护城河（RBAC + SQL 行级隔离 + 审计监控）全部验收通过 ===")


if __name__ == "__main__":
    main()
