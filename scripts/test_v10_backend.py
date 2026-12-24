"""V1.0 后端核心重构全链路真机端到端验收脚本。

验收覆盖 6 大核心闭环（全程真机请求 FastAPI + MySQL + Redis + Chroma + 真实大模型）：
1. 认证鉴权与数据库物理隔离（401 未登录 / 401 错密码 / 3 账号登录 / ai_reader 1142 物理拦截）；
2. 三角色表级权限边界（buyer 仅查 products / 越权零重试拦截 / sales 查 4 表 / 越权建单审计 / 403 越权接口）；
3. Redis 账号级会话硬隔离（跨账号不可见列表，跨账号读历史/续聊/删除统一返回 403）；
4. 采购补货批准 -> 真实加库存 -> AI 重查返回新库存（12 -> 20）；
5. 销售配货批准 -> 真实扣库存 + 更新地区需求 + 写 completed 销售订单 -> AI 重查返回新数据 + 超卖 400 防线；
6. 请假全流程 + 自动清理所有测试工单/订单/会话/审计并精确恢复商品库存与地区需求基线（零残留）。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_v10_backend.py
    .\\.venv\\Scripts\\python.exe scripts\\test_v10_backend.py --base-url http://127.0.0.1:8000
"""

import argparse
import json
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

from pymysql.err import MySQLError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.mysql_client import (
    get_audit_mysql_connection,
    get_mysql_connection,
    get_workflow_mysql_connection,
)
from app.services.workflow_service import delete_tickets_by_session_prefix

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="V1.0 后端全链路真机端到端验收脚本")
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"运行中的 FastAPI 服务地址（默认：{DEFAULT_BASE_URL}）",
    )
    return parser.parse_args()


def http_json(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 120,
) -> tuple[int, dict[str, Any]]:
    """发起 JSON HTTP 请求并返回 (status_code, parsed_json)。"""
    headers: dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if extra_headers:
        headers.update(extra_headers)

    data: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            parsed = json.loads(raw) if raw.strip() else {}
            return resp.status, parsed
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return exc.code, parsed


def http_sse_chat(
    base_url: str,
    *,
    token: str,
    session_id: str,
    message: str,
    chat_mode: str = "auto",
    timeout: int = 180,
) -> tuple[int, dict[str, Any]]:
    """发起 SSE 流式对话并聚合所有事件，返回 (status_code, aggregated_result)。"""
    url = f"{base_url.rstrip('/')}/api/v1/chat/stream"
    payload = {
        "session_id": session_id,
        "message": message,
        "chat_mode": chat_mode,
    }
    req = urllib.request.Request(
        url=url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )

    result: dict[str, Any] = {
        "route": None,
        "reason": None,
        "sql_result": None,
        "sources": None,
        "action_draft": None,
        "metrics": None,
        "error": None,
        "content": "",
        "done": False,
    }

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            chunks: list[str] = []
            for raw_line in resp:
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    result["done"] = True
                    break
                try:
                    ev = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                if "route" in ev:
                    result["route"] = ev.get("route")
                    result["reason"] = ev.get("reason")
                if "sql_result" in ev:
                    result["sql_result"] = ev.get("sql_result")
                if "sources" in ev:
                    result["sources"] = ev.get("sources")
                if "action_draft" in ev:
                    result["action_draft"] = ev.get("action_draft")
                if "metrics" in ev:
                    result["metrics"] = ev.get("metrics")
                if "error" in ev:
                    result["error"] = ev.get("error")
                if "content" in ev and ev["content"]:
                    chunks.append(str(ev["content"]))
            result["content"] = "".join(chunks).strip()
            return resp.status, result
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            err_body = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            err_body = {"raw": raw}
        return exc.code, err_body


def _snapshot_db_baseline() -> tuple[dict[str, int], dict[str, tuple[int, str]], int]:
    """记录测试前 products 库存、regional_demands 履约状态及 audit_logs 最大 ID 基线。"""
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT sku, stock_qty FROM products")
            products_map = {str(r["sku"]): int(r["stock_qty"]) for r in cur.fetchall()}
            cur.execute("SELECT demand_no, fulfilled_qty, status FROM regional_demands")
            demands_map = {
                str(r["demand_no"]): (int(r["fulfilled_qty"]), str(r["status"]))
                for r in cur.fetchall()
            }
    finally:
        conn.close()

    audit_conn = get_audit_mysql_connection(autocommit=True)
    try:
        with audit_conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM audit_logs")
            max_audit_id = int((cur.fetchone() or {}).get("max_id") or 0)
    finally:
        audit_conn.close()

    return products_map, demands_map, max_audit_id


def _query_sku_stock(sku: str) -> int:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT stock_qty FROM products WHERE sku = %s", (sku,))
            row = cur.fetchone()
            assert row is not None, f"未找到商品 {sku}"
            return int(row["stock_qty"])
    finally:
        conn.close()


def _query_demand_state(demand_no: str) -> tuple[int, str]:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT fulfilled_qty, status FROM regional_demands WHERE demand_no = %s",
                (demand_no,),
            )
            row = cur.fetchone()
            assert row is not None, f"未找到需求单 {demand_no}"
            return int(row["fulfilled_qty"]), str(row["status"])
    finally:
        conn.close()


def _query_sales_order(order_no: str) -> dict[str, Any] | None:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM sales_orders WHERE order_no = %s", (order_no,))
            return cur.fetchone()
    finally:
        conn.close()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    base = args.base_url.rstrip("/")
    test_prefix = f"v10-e2e-{uuid.uuid4().hex[:8]}"

    print(f"=== 开始执行 V1.0 后端全链路真机验收（目标：{base}，批次前缀：{test_prefix}） ===")

    # 先验证服务健康
    code, health = http_json("GET", f"{base}/health")
    assert code == 200 and health.get("status") == "ok", f"服务健康检查异常：{code} {health}"
    print(f"[前置] 服务健康检查通过：{health}")

    # 记录精确基线快照，用于结束时零残留恢复
    baseline_products, baseline_demands, start_max_audit_id = _snapshot_db_baseline()
    initial_nb002_stock = baseline_products["SKU-NB-002"]
    print(
        f"[基线] SKU-NB-002 初始库存={initial_nb002_stock} | "
        f"DM-202612-001={baseline_demands['DM-202612-001']} | "
        f"起始审计ID={start_max_audit_id}"
    )

    tokens: dict[str, str] = {}
    created_order_nos: list[str] = []
    created_sessions: list[tuple[str, str]] = []  # (username, session_id)

    try:
        # ====================================================================
        # 一、认证鉴权与数据库物理隔离验收
        # ====================================================================
        print("\n--- [1/6] 认证鉴权与数据库物理隔离验收 ---")
        for unauth_path in (
            "/api/v1/chat/sessions",
            "/api/v1/workflows/tickets",
            "/api/v1/auth/me",
            "/api/v1/portal/overview",
            "/api/v1/rbac/roles",
            "/api/v1/audit/logs",
        ):
            st, _ = http_json("GET", f"{base}{unauth_path}")
            assert st == 401, f"未携带 Token 访问 {unauth_path} 应返回 401，实际：{st}"

        # 伪造旧版 X-User-Role 请求头也必须被 401 拦截
        st, _ = http_json(
            "GET",
            f"{base}/api/v1/workflows/tickets",
            extra_headers={"X-User-Role": "admin"},
        )
        assert st == 401, f"伪造 X-User-Role 绕过应返回 401，实际：{st}"

        # 错误密码登录 -> 401
        st, err_body = http_json(
            "POST",
            f"{base}/api/v1/auth/login",
            body={"username": "admin", "password": "wrong-password"},
        )
        assert st == 401, f"错误密码登录应返回 401，实际：{st}"
        assert "账号或密码错误" in str(err_body.get("detail") or ""), f"错误提示不符合预期：{err_body}"

        # 3 账号真实登录并校验 /auth/me
        for uname, expected_role in (("admin", "admin"), ("buyer", "buyer"), ("sales", "sales")):
            st, login_resp = http_json(
                "POST",
                f"{base}/api/v1/auth/login",
                body={"username": uname, "password": "123456"},
            )
            assert st == 200, f"{uname} 登录失败：{st} {login_resp}"
            assert login_resp.get("token_type") == "bearer"
            tok = login_resp.get("access_token")
            assert isinstance(tok, str) and len(tok.split(".")) == 3
            assert login_resp["user"]["username"] == uname
            assert login_resp["user"]["role"] == expected_role
            tokens[uname] = tok

            me_st, me_resp = http_json("GET", f"{base}/api/v1/auth/me", token=tok)
            assert me_st == 200 and me_resp["username"] == uname and me_resp["role"] == expected_role

        # MySQL ai_reader 物理权限隔离实测（1142 物理拦截）
        reader_conn = get_mysql_connection()
        try:
            with reader_conn.cursor() as cur:
                for forbidden_sql in (
                    "SELECT * FROM users LIMIT 1",
                    "SELECT * FROM audit_logs LIMIT 1",
                    "SELECT * FROM approval_tickets LIMIT 1",
                    "UPDATE products SET stock_qty = stock_qty WHERE id = 1",
                ):
                    denied_code = None
                    try:
                        cur.execute(forbidden_sql)
                    except MySQLError as exc:
                        denied_code = exc.args[0] if exc.args else None
                    assert denied_code == 1142, (
                        f"ai_reader 执行 `{forbidden_sql}` 应触发 MySQL 1142 拦截，实际：{denied_code}"
                    )
                cur.execute("SELECT COUNT(*) AS cnt FROM regional_demands")
                rd_cnt = int((cur.fetchone() or {}).get("cnt") or 0)
                assert rd_cnt >= 5, f"regional_demands 初始化数据不足：{rd_cnt}"
        finally:
            reader_conn.close()
        print("  [PASS] 未登录 401、错密码 401、三账号 JWT 登录及 ai_reader 1142 物理隔离全部通过")

        # ====================================================================
        # 二、三角色表级权限边界验收
        # ====================================================================
        print("\n--- [2/6] 三角色表级权限边界验收 ---")
        # buyer schema 仅含 products
        st, buyer_schema = http_json("GET", f"{base}/api/v1/sql/schema", token=tokens["buyer"])
        assert st == 200 and buyer_schema["table_count"] == 1
        assert [t["table_name"] for t in buyer_schema["tables"]] == ["products"]

        # buyer 查 products 成功
        st, buyer_ok = http_json(
            "POST",
            f"{base}/api/v1/sql/query",
            token=tokens["buyer"],
            body={"question": "查询 SKU-NB-002 星云 Air 13 的当前库存和安全库存"},
        )
        assert st == 200 and buyer_ok["status"] == "success" and buyer_ok["row_count"] >= 1, (
            f"buyer 查 products 失败：{buyer_ok}"
        )

        # buyer 查 regional_demands 零重试拦截
        st, buyer_deny_rd = http_json(
            "POST",
            f"{base}/api/v1/sql/query",
            token=tokens["buyer"],
            body={"question": "查询 regional_demands 表中各地区对星云 Air 13 的需求量"},
        )
        assert st == 200 and buyer_deny_rd["status"] == "rejected", f"buyer 查 regional_demands 未被拦截：{buyer_deny_rd}"
        assert buyer_deny_rd["retry_count"] == 0, f"安全拦截应零重试：{buyer_deny_rd}"
        assert "仅允许查询商品与库存数据" in str(buyer_deny_rd.get("reject_reason") or "") + str(
            buyer_deny_rd.get("answer") or ""
        )

        # buyer 查 sales_orders 零重试拦截
        st, buyer_deny_so = http_json(
            "POST",
            f"{base}/api/v1/sql/query",
            token=tokens["buyer"],
            body={"question": "查询 sales_orders 销售订单表中 12 月订单总金额"},
        )
        assert st == 200 and buyer_deny_so["status"] == "rejected" and buyer_deny_so["retry_count"] == 0

        # buyer 尝试发起 sales_allocation -> 被拦截且记审计 is_blocked=1
        buyer_block_sid = f"{test_prefix}-buyer-block-alloc"
        created_sessions.append(("buyer", buyer_block_sid))
        st, buyer_alloc_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=buyer_block_sid,
            message="帮我发起一张销售配货申请单，给华东销售部配货 2 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and buyer_alloc_sse["action_draft"] is None, f"buyer 越权建配货单未被拦截：{buyer_alloc_sse}"
        assert "无权发起销售配货" in buyer_alloc_sse["content"]

        # buyer 访问审计、删文档、门户 overview 边界校验
        for forbidden_method, forbidden_path in (
            ("GET", "/api/v1/audit/logs"),
            ("GET", "/api/v1/audit/metrics"),
            ("DELETE", "/api/v1/knowledge/documents/fake-doc-id"),
        ):
            st, _ = http_json(forbidden_method, f"{base}{forbidden_path}", token=tokens["buyer"])
            assert st == 403, f"buyer 访问 {forbidden_method} {forbidden_path} 应返回 403，实际：{st}"

        st, buyer_portal = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["buyer"])
        assert st == 200 and buyer_portal["open_demand_count"] is None and buyer_portal["tight_demand_summary"] is None

        # sales 查 regional_demands 与 products 成功
        st, sales_ok = http_json(
            "POST",
            f"{base}/api/v1/sql/query",
            token=tokens["sales"],
            body={"question": "查询 SKU-NB-002 星云 Air 13 各地区的需求量、优先级、意向单价与当前可用库存"},
        )
        assert st == 200 and sales_ok["status"] == "success" and sales_ok["row_count"] >= 2, (
            f"sales 查 regional_demands 失败：{sales_ok}"
        )

        # sales 门户包含地区需求摘要
        st, sales_portal = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["sales"])
        assert st == 200 and (sales_portal["open_demand_count"] or 0) > 0 and sales_portal["tight_demand_summary"]

        # sales 尝试发起 restock -> 被拦截且记审计 is_blocked=1
        sales_block_sid = f"{test_prefix}-sales-block-restock"
        created_sessions.append(("sales", sales_block_sid))
        st, sales_restock_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sales_block_sid,
            message="帮我发起一张采购补货申请单，给 SKU-NB-002 补货 5 台",
            chat_mode="action",
        )
        assert st == 200 and sales_restock_sse["action_draft"] is None, f"sales 越权建补货单未被拦截：{sales_restock_sse}"
        assert "无权发起采购补货" in sales_restock_sse["content"]

        # 验证上述两次越权建单均已记入审计日志（is_blocked=True）
        st, audit_resp = http_json(
            "GET",
            f"{base}/api/v1/audit/logs?limit=20&is_blocked=true",
            token=tokens["admin"],
        )
        assert st == 200
        blocked_sids = {item["session_id"] for item in audit_resp["items"]}
        assert buyer_block_sid in blocked_sids, f"未在审计日志中找到 buyer 越权拦截记录：{blocked_sids}"
        assert sales_block_sid in blocked_sids, f"未在审计日志中找到 sales 越权拦截记录：{blocked_sids}"

        # sales 访问审计与删文档返回 403
        st, _ = http_json("GET", f"{base}/api/v1/audit/logs", token=tokens["sales"])
        assert st == 403
        st, _ = http_json("DELETE", f"{base}/api/v1/knowledge/documents/fake-doc-id", token=tokens["sales"])
        assert st == 403
        print("  [PASS] 三角色表级白名单、越权建单审计拦截、门户权限分级与 403 接口边界全部通过")

        # ====================================================================
        # 三、Redis 账号级会话硬隔离验收
        # ====================================================================
        print("\n--- [3/6] Redis 账号级会话硬隔离验收 ---")
        buyer_iso_sid = f"{test_prefix}-buyer-iso"
        created_sessions.append(("buyer", buyer_iso_sid))
        st, iso_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=buyer_iso_sid,
            message="你好，请用一句话回复收到即可。",
            chat_mode="chat",
        )
        assert st == 200 and iso_sse["done"] and iso_sse["content"], f"buyer 创建隔离测试会话失败：{iso_sse}"

        # buyer 会话列表可见该会话
        st, buyer_sessions = http_json("GET", f"{base}/api/v1/chat/sessions", token=tokens["buyer"])
        assert st == 200
        buyer_sids = {s["session_id"]: s for s in buyer_sessions["sessions"]}
        assert buyer_iso_sid in buyer_sids and buyer_sids[buyer_iso_sid]["owner_username"] == "buyer"

        # sales 会话列表完全看不到 buyer_iso_sid
        st, sales_sessions = http_json("GET", f"{base}/api/v1/chat/sessions", token=tokens["sales"])
        assert st == 200
        sales_sids = {s["session_id"] for s in sales_sessions["sessions"]}
        assert buyer_iso_sid not in sales_sids, f"跨账号会话泄露！sales 看到了 {buyer_iso_sid}"

        # sales 直接查历史 / 续聊 / 删会话 / 清历史全部返回 403
        st, _ = http_json("GET", f"{base}/api/v1/chat/history/{buyer_iso_sid}", token=tokens["sales"])
        assert st == 403, f"sales 读 buyer 历史应返回 403，实际：{st}"

        st, _ = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=buyer_iso_sid,
            message="尝试续聊他人会话",
            chat_mode="chat",
        )
        assert st == 403, f"sales 续聊 buyer 会话应返回 403，实际：{st}"

        st, _ = http_json("DELETE", f"{base}/api/v1/chat/sessions/{buyer_iso_sid}", token=tokens["sales"])
        assert st == 403, f"sales 删除 buyer 会话应返回 403，实际：{st}"

        st, _ = http_json("DELETE", f"{base}/api/v1/chat/history/{buyer_iso_sid}", token=tokens["sales"])
        assert st == 403, f"sales 清空 buyer 历史应返回 403，实际：{st}"
        print("  [PASS] Redis 账号级会话列表隔离与跨账号读/续聊/删 403 硬拦截全部通过")

        # ====================================================================
        # 四、采购补货批准 -> 真实加库存 -> AI 重查返回新库存（12 -> 20）
        # ====================================================================
        print("\n--- [4/6] 采购补货批准 -> 真实加库存 -> AI 重查返回新库存 ---")
        restock_sid = f"{test_prefix}-buyer-restock"
        created_sessions.append(("buyer", restock_sid))
        st, restock_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=restock_sid,
            message="请帮我发起一张采购补货申请单，给 SKU-NB-002 星云 Air 13 补货 8 台",
            chat_mode="auto",
        )
        assert st == 200 and restock_sse["done"], f"发起采购补货草稿异常：{restock_sse}"
        draft = restock_sse.get("action_draft")
        assert draft is not None, f"未生成采购补货草稿：{restock_sse}"
        assert draft["ticket_type"] == "restock" and draft["status"] == "draft"
        assert draft["applicant_username"] == "buyer"
        restock_ticket_no = draft["ticket_no"]
        restock_items = draft["payload"]["items"]
        assert len(restock_items) == 1 and restock_items[0]["sku"] == "SKU-NB-002"
        assert int(restock_items[0]["restock_qty"]) == 8

        # sales 越权查看他人审批单 -> 403
        st, _ = http_json("GET", f"{base}/api/v1/workflows/tickets/{restock_ticket_no}", token=tokens["sales"])
        assert st == 403, f"sales 查看 buyer 工单应返回 403，实际：{st}"

        # buyer 确认提交 -> pending_approval
        st, confirmed = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{restock_ticket_no}/confirm",
            token=tokens["buyer"],
        )
        assert st == 200 and confirmed["status"] == "pending_approval"

        # buyer / sales 越权调用 /review -> 均返回 403
        for non_admin in ("buyer", "sales"):
            st, _ = http_json(
                "POST",
                f"{base}/api/v1/workflows/tickets/{restock_ticket_no}/review",
                token=tokens[non_admin],
                body={"decision": "approve", "comment": "越权审批测试"},
            )
            assert st == 403, f"{non_admin} 调用 /review 应返回 403，实际：{st}"

        # admin 批准 -> 真实加库存
        st, approved_restock = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{restock_ticket_no}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "V1.0 验收同意补货入库"},
        )
        assert st == 200 and approved_restock["status"] == "approved", f"批准采购单失败：{st} {approved_restock}"
        assert approved_restock["reviewer_username"] == "admin"
        expected_after_restock = initial_nb002_stock + 8
        exec_res = approved_restock.get("execution_result") or {}
        assert exec_res.get("action") == "restock_executed"
        assert exec_res["stock_changes"][0]["stock_before"] == initial_nb002_stock
        assert exec_res["stock_changes"][0]["stock_after"] == expected_after_restock
        assert _query_sku_stock("SKU-NB-002") == expected_after_restock

        # 立即通过对话询问 AI 星云 Air 13 当前库存
        recheck_sid = f"{test_prefix}-buyer-recheck"
        created_sessions.append(("buyer", recheck_sid))
        st, recheck_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=recheck_sid,
            message="星云 Air 13 现在库存是多少？",
            chat_mode="auto",
        )
        assert st == 200 and recheck_sse["done"], f"重查库存对话异常：{recheck_sse}"
        assert recheck_sse["sql_result"] and recheck_sse["sql_result"]["status"] == "success"
        sql_rows_json = json.dumps(recheck_sse["sql_result"]["rows"], ensure_ascii=False)
        assert str(expected_after_restock) in sql_rows_json, f"SQL 返回未体现新库存 {expected_after_restock}：{sql_rows_json}"
        assert str(expected_after_restock) in recheck_sse["content"], f"AI 回答未包含新库存 {expected_after_restock}：{recheck_sse['content']}"
        print(
            f"  [PASS] 采购补货单 {restock_ticket_no} 批准成功：SKU-NB-002 库存 "
            f"{initial_nb002_stock} -> {expected_after_restock}，AI 实时重查精准命中"
        )

        # ====================================================================
        # 五、销售配货批准 -> 真实扣库存 + 更新需求 + 写订单 -> AI 重查 + 超卖防线
        # ====================================================================
        print("\n--- [5/6] 销售配货批准 -> 真实扣库存/更新需求/写订单 + 超卖 400 防线 ---")
        sales_sid = f"{test_prefix}-sales-alloc"
        created_sessions.append(("sales", sales_sid))

        # 1) 先让 sales 对话查询各地区需求量与当前新库存 20
        st, sales_q_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sales_sid,
            message="查一下 SKU-NB-002 星云 Air 13 各地区的需求量和当前可用库存",
            chat_mode="auto",
        )
        assert st == 200 and sales_q_sse["done"] and sales_q_sse["sql_result"]["status"] == "success"
        assert str(expected_after_restock) in json.dumps(sales_q_sse["sql_result"]["rows"], ensure_ascii=False)

        # 2) 在同一会话中发起给华东销售部配货 8 台 SKU-NB-002 的销售配货申请单
        st, alloc_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sales_sid,
            message="帮我发起一张销售配货申请单，给华东销售部（DM-202612-001）配货 8 台 SKU-NB-002 星云 Air 13",
            chat_mode="auto",
        )
        assert st == 200 and alloc_sse["done"], f"发起销售配货草稿失败：{alloc_sse}"
        alloc_draft = alloc_sse.get("action_draft")
        assert alloc_draft is not None, f"未生成销售配货草稿：{alloc_sse}"
        assert alloc_draft["ticket_type"] == "sales_allocation" and alloc_draft["status"] == "draft"
        assert alloc_draft["applicant_username"] == "sales"
        alloc_ticket_no = alloc_draft["ticket_no"]

        # 3) sales 确认提交 -> admin 批准执行真实扣库存、更新需求、写 completed 销售订单
        st, alloc_confirmed = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{alloc_ticket_no}/confirm",
            token=tokens["sales"],
        )
        assert st == 200 and alloc_confirmed["status"] == "pending_approval"

        st, alloc_approved = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{alloc_ticket_no}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "V1.0 验收批准华东销售部配货出货"},
        )
        assert st == 200 and alloc_approved["status"] == "approved", f"批准配货单失败：{st} {alloc_approved}"
        alloc_exec = alloc_approved.get("execution_result") or {}
        assert alloc_exec.get("action") == "sales_allocation_executed"
        expected_after_alloc = expected_after_restock - 8
        assert _query_sku_stock("SKU-NB-002") == expected_after_alloc

        ful_qty, rd_status = _query_demand_state("DM-202612-001")
        assert ful_qty == 8 and rd_status == "partial", (
            f"DM-202612-001 更新状态不符：fulfilled={ful_qty}, status={rd_status}"
        )

        new_orders = alloc_exec.get("created_orders") or []
        assert len(new_orders) == 1
        order_no_1 = new_orders[0]["order_no"]
        created_order_nos.append(order_no_1)
        order_row = _query_sales_order(order_no_1)
        assert order_row is not None and order_row["status"] == "completed" and int(order_row["quantity"]) == 8

        # 4) 立即通过对话询问 AI 验证最新库存 12 与华东需求已配货量 8
        sales_recheck_sid = f"{test_prefix}-sales-recheck"
        created_sessions.append(("sales", sales_recheck_sid))
        st, recheck_alloc_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sales_recheck_sid,
            message="星云 Air 13 现在库存是多少？华东销售部的需求 DM-202612-001 已配货多少台？",
            chat_mode="auto",
        )
        assert st == 200 and recheck_alloc_sse["done"] and recheck_alloc_sse["sql_result"]["status"] == "success"
        recheck_rows_str = json.dumps(recheck_alloc_sse["sql_result"]["rows"], ensure_ascii=False)
        assert str(expected_after_alloc) in recheck_rows_str and "8" in recheck_rows_str
        assert str(expected_after_alloc) in recheck_alloc_sse["content"]
        print(
            f"  [PASS] 销售配货单 {alloc_ticket_no} 批准成功：库存 {expected_after_restock} -> {expected_after_alloc}，"
            f"DM-202612-001 已配货 8/10(partial)，新生成订单 {order_no_1}(completed)"
        )

        # 5) 超卖防线实测：当前库存 12 台；先后提交两张各自 <= 12 的待审批配货单（8 台 + 6 台 = 14 台 > 12 台）
        oversell_sid_a = f"{test_prefix}-sales-over-a"
        oversell_sid_b = f"{test_prefix}-sales-over-b"
        created_sessions.append(("sales", oversell_sid_a))
        created_sessions.append(("sales", oversell_sid_b))

        st, over_a_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=oversell_sid_a,
            message="帮我发起一张销售配货申请单，给企业大客户部（DM-202612-002）配货 8 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and over_a_sse["action_draft"] is not None
        t_over_a = over_a_sse["action_draft"]["ticket_no"]

        st, over_b_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=oversell_sid_b,
            message="帮我发起一张销售配货申请单，给华南销售部（DM-202612-003）配货 6 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and over_b_sse["action_draft"] is not None
        t_over_b = over_b_sse["action_draft"]["ticket_no"]

        # 两张单均在库存 12 时合法确认进入待审批
        st, _ = http_json("POST", f"{base}/api/v1/workflows/tickets/{t_over_a}/confirm", token=tokens["sales"])
        assert st == 200
        st, _ = http_json("POST", f"{base}/api/v1/workflows/tickets/{t_over_b}/confirm", token=tokens["sales"])
        assert st == 200

        # 批准第一张（8 台）：库存 12 -> 4
        st, res_a = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{t_over_a}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "先批大客户 8 台"},
        )
        assert st == 200 and res_a["status"] == "approved"
        created_order_nos.append(res_a["execution_result"]["created_orders"][0]["order_no"])
        stock_after_a = _query_sku_stock("SKU-NB-002")
        assert stock_after_a == expected_after_alloc - 8

        # 尝试批准第二张（6 台 > 剩余 4 台）：必须返回 HTTP 400 且库存纹丝不动、事务完整回滚
        st, res_b = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{t_over_b}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "超卖审批应被事务拦截"},
        )
        assert st == 400, f"超卖审批应返回 400，实际：{st} {res_b}"
        assert "库存不足" in str(res_b.get("detail") or ""), f"超卖提示缺少库存不足说明：{res_b}"
        assert _query_sku_stock("SKU-NB-002") == stock_after_a, "超卖失败后库存被意外改动！"
        assert _query_demand_state("DM-202612-003") == (0, "open"), "超卖失败后需求表被意外改动！"

        # 额外验证 reject 仅改状态、绝不动业务表
        st, res_b_rej = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{t_over_b}/review",
            token=tokens["admin"],
            body={"decision": "reject", "comment": "现货余量不足，驳回等待补货"},
        )
        assert st == 200 and res_b_rej["status"] == "rejected"
        assert _query_sku_stock("SKU-NB-002") == stock_after_a
        print(
            f"  [PASS] 超卖防线实测通过：余量 {stock_after_a} 台时批准 6 台返回 HTTP 400 并原子回滚，库存纹丝不动"
        )

        # ====================================================================
        # 六、请假全流程验收
        # ====================================================================
        print("\n--- [6/6] 请假全流程验收 + 清理恢复基线 ---")
        leave_sid = f"{test_prefix}-sales-leave"
        created_sessions.append(("sales", leave_sid))
        st, leave_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=leave_sid,
            message="帮我发起一张 2 天带薪年假申请单，从明天开始休假，事由是处理个人家庭事务",
            chat_mode="auto",
        )
        assert st == 200 and leave_sse["done"] and leave_sse["action_draft"] is not None, (
            f"发起请假草稿失败：{leave_sse}"
        )
        leave_draft = leave_sse["action_draft"]
        assert leave_draft["ticket_type"] == "leave" and leave_draft["status"] == "draft"
        leave_ticket_no = leave_draft["ticket_no"]

        st, leave_confirmed = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{leave_ticket_no}/confirm",
            token=tokens["sales"],
        )
        assert st == 200 and leave_confirmed["status"] == "pending_approval"

        st, leave_approved = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{leave_ticket_no}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "同意年假申请"},
        )
        assert st == 200 and leave_approved["status"] == "approved"
        assert leave_approved["reviewer_username"] == "admin"
        print(f"  [PASS] 请假审批流闭环通过（工单号 {leave_ticket_no}，status=approved）")

    finally:
        print("\n--- 执行测试环境清理与数据库基线精准恢复 ---")
        # 1. 清理测试期间生成的 sales_orders，恢复 products 库存与 regional_demands 状态
        wf_conn = get_workflow_mysql_connection(autocommit=False)
        try:
            with wf_conn.cursor() as cur:
                for ono in created_order_nos:
                    cur.execute("DELETE FROM sales_orders WHERE order_no = %s", (ono,))
                for sku, base_qty in baseline_products.items():
                    cur.execute("UPDATE products SET stock_qty = %s WHERE sku = %s", (base_qty, sku))
                for dno, (base_ful, base_st) in baseline_demands.items():
                    cur.execute(
                        "UPDATE regional_demands SET fulfilled_qty = %s, status = %s WHERE demand_no = %s",
                        (base_ful, base_st, dno),
                    )
            wf_conn.commit()
            print(
                f"  [清理] 已删除测试销售订单 {len(created_order_nos)} 条，"
                f"已恢复 {len(baseline_products)} 款商品库存与 {len(baseline_demands)} 条地区需求基线"
            )
        except Exception as exc:
            wf_conn.rollback()
            print(f"  [清理异常] 恢复业务库基线失败：{exc}")
            raise
        finally:
            wf_conn.close()

        # 2. 清理本次测试产生的审批工单
        deleted_tickets = delete_tickets_by_session_prefix(test_prefix)
        print(f"  [清理] 已删除测试审批工单 {deleted_tickets} 条")

        # 3. 清理本次测试产生的审计日志（基于测试前记录的 start_max_audit_id，零残留且不误删历史审计）
        audit_conn = get_audit_mysql_connection(autocommit=True)
        try:
            with audit_conn.cursor() as cur:
                deleted_audits = cur.execute(
                    "DELETE FROM audit_logs WHERE id > %s AND (session_id LIKE %s OR session_id LIKE 'api-sql-query:%%')",
                    (start_max_audit_id, f"{test_prefix}%"),
                )
            print(f"  [清理] 已删除测试审计日志 {int(deleted_audits or 0)} 条")
        finally:
            audit_conn.close()

        # 4. 清理本次测试创建的所有 Redis 会话
        cleaned_sessions = 0
        for uname, sid in created_sessions:
            tok = tokens.get(uname)
            if not tok:
                continue
            st, _ = http_json("DELETE", f"{base}/api/v1/chat/sessions/{sid}", token=tok)
            if st == 200:
                cleaned_sessions += 1
        print(f"  [清理] 已清理测试 Redis 会话 {cleaned_sessions} 个")

    # ====================================================================
    # 清理后二次核验零残留
    # ====================================================================
    post_products, post_demands, post_max_audit_id = _snapshot_db_baseline()
    assert post_products == baseline_products, f"商品库存未完全恢复基线：{post_products} != {baseline_products}"
    assert post_demands == baseline_demands, f"地区需求未完全恢复基线：{post_demands} != {baseline_demands}"
    for ono in created_order_nos:
        assert _query_sales_order(ono) is None, f"测试订单 {ono} 仍有残留！"
    assert post_max_audit_id <= start_max_audit_id, (
        f"测试审计记录仍有残留：{post_max_audit_id} > {start_max_audit_id}"
    )

    # 校验测试审批单零残留
    wf_check = get_workflow_mysql_connection(autocommit=True)
    try:
        with wf_check.cursor() as cur:
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM approval_tickets WHERE session_id LIKE %s",
                (f"{test_prefix}%",),
            )
            rem_tickets = int((cur.fetchone() or {}).get("cnt") or 0)
            assert rem_tickets == 0, f"测试审批单仍有 {rem_tickets} 条残留"
    finally:
        wf_check.close()

    print("\n=== [二次核验通过] 数据库库存/需求/订单/工单/审计与 Redis 会话均已 100% 恢复基线，零脏数据残留！ ===")
    print("=== V1.0 后端全链路真机验收 6/6 项全部 PASS！ ===")


if __name__ == "__main__":
    main()
