"""V2.0 纯后端上线前深度体检、安全漏洞修补、并发幂等锁与前端只读契约 7 项苛刻压测脚本。

覆盖全部 7 项真机压力验收，并在末尾彻底清理增量、恢复基线及完成财务 0.00 差额对账：
- 压测 1（冷门接口安全）：SQL 导出越权 403 + 审计、Schema 按角色过滤、Audit 指标三角色对齐、JWT 有效期检查；
- 压测 2（SSE 流式健壮性）：越权提问、残缺参数提问（帮我补货/帮我配货/我想请假）、管理员提单，全部 HTTP 200 + [DONE] 且 0 残缺草稿；
- 压测 3（多 SKU 局部冲突）：A 在途 + B 正常同时补货，整单拦截返回冲突单号且 0 新增工单；
- 压测 4（分批配货二次履约闭环）：open -> partial -> fulfilled 全链路 + 已 fulfilled 需求再次配货被拦截；
- 压测 5（并发连点幂等锁）：多线程并发 approve vs approve、approve vs cancel，严格 1 个 200 + 1 个 400 且数据库零脏写；
- 压测 6（前端新只读契约）：portal/overview 的 all_products 与 open_demands 严格隔离 + finance/summary 的 recent_profit_records；
- 压测 7（清理与财务基线 0.00 差额对账）：清理所有测试数据、二次核验零残留并断言 累计采购支出 == 已售成本 + 在库货值。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_v20_hardening.py
    .\\.venv\\Scripts\\python.exe scripts\\test_v20_hardening.py --base-url http://127.0.0.1:8000
"""

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import sys
import threading
from typing import Any
import urllib.error
import urllib.request
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings
from app.db.mysql_client import (
    get_audit_mysql_connection,
    get_mysql_connection,
    get_workflow_mysql_connection,
)
from app.services.workflow_service import delete_tickets_by_session_prefix

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="V2.0 纯后端上线前苛刻体检与压测脚本")
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"运行中的 FastAPI 服务地址（默认：{DEFAULT_BASE_URL}）",
    )
    return parser.parse_args()


def http_raw(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    timeout: int = 120,
) -> tuple[int, bytes, dict[str, str]]:
    headers: dict[str, str] = {"Accept": "*/*"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data: bytes | None = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")

    req = urllib.request.Request(url=url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(), dict(resp.headers.items())
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers.items())


def http_json(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    timeout: int = 120,
) -> tuple[int, dict[str, Any]]:
    st, raw_bytes, _ = http_raw(method, url, token=token, body=body, timeout=timeout)
    text = raw_bytes.decode("utf-8", errors="replace")
    try:
        parsed = json.loads(text) if text.strip() else {}
    except json.JSONDecodeError:
        parsed = {"raw": text}
    return st, parsed


def http_sse_chat(
    base_url: str,
    *,
    token: str,
    session_id: str,
    message: str,
    chat_mode: str = "auto",
    timeout: int = 180,
) -> tuple[int, dict[str, Any]]:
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
        "sql_result": None,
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
                if "sql_result" in ev:
                    result["sql_result"] = ev.get("sql_result")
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


def _snapshot_db() -> dict[str, Any]:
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

            cur.execute("SELECT COUNT(*) AS cnt FROM purchase_orders")
            po_count = int((cur.fetchone() or {}).get("cnt") or 0)
            cur.execute("SELECT COUNT(*) AS cnt FROM sales_orders")
            so_count = int((cur.fetchone() or {}).get("cnt") or 0)
            cur.execute("SELECT COUNT(*) AS cnt FROM profit_records")
            pr_count = int((cur.fetchone() or {}).get("cnt") or 0)
    finally:
        conn.close()

    wf_conn = get_workflow_mysql_connection(autocommit=True)
    try:
        with wf_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM approval_tickets")
            ticket_count = int((cur.fetchone() or {}).get("cnt") or 0)
    finally:
        wf_conn.close()

    audit_conn = get_audit_mysql_connection(autocommit=True)
    try:
        with audit_conn.cursor() as cur:
            cur.execute("SELECT COALESCE(MAX(id), 0) AS max_id FROM audit_logs")
            max_audit_id = int((cur.fetchone() or {}).get("max_id") or 0)
    finally:
        audit_conn.close()

    return {
        "products": products_map,
        "demands": demands_map,
        "po_count": po_count,
        "so_count": so_count,
        "pr_count": pr_count,
        "ticket_count": ticket_count,
        "max_audit_id": max_audit_id,
    }


def _count_tickets() -> int:
    conn = get_workflow_mysql_connection(autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM approval_tickets")
            return int((cur.fetchone() or {}).get("cnt") or 0)
    finally:
        conn.close()


def _query_sku_stock(sku: str) -> int:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT stock_qty FROM products WHERE sku = %s", (sku,))
            row = cur.fetchone()
            assert row is not None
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
            assert row is not None
            return int(row["fulfilled_qty"]), str(row["status"])
    finally:
        conn.close()


def _query_pos_by_ticket(ticket_no: str) -> list[dict[str, Any]]:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM purchase_orders WHERE ticket_no = %s", (ticket_no,))
            return list(cur.fetchall())
    finally:
        conn.close()


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    base = args.base_url.rstrip("/")
    test_prefix = f"v20-hard-{uuid.uuid4().hex[:8]}"

    print(f"=== 开始执行 V2.0 纯后端上线前苛刻体检与 7 项压测（目标：{base}，前缀：{test_prefix}） ===")

    st, health = http_json("GET", f"{base}/health")
    assert st == 200 and health.get("status") == "ok", f"服务健康检查失败：{st} {health}"

    # 登录三账号
    tokens: dict[str, str] = {}
    for uname in ("admin", "buyer", "sales"):
        st, resp = http_json(
            "POST",
            f"{base}/api/v1/auth/login",
            body={"username": uname, "password": "123456"},
        )
        assert st == 200 and resp.get("access_token"), f"{uname} 登录失败：{st} {resp}"
        tokens[uname] = str(resp["access_token"])

    baseline = _snapshot_db()
    created_po_nos: list[str] = []
    created_order_nos: list[str] = []
    created_sessions: list[tuple[str, str]] = []

    try:
        # ====================================================================
        # 压测 1：冷门接口安全（SQL 导出 403 / Schema 过滤 / Audit 枚举 / JWT TTL）
        # ====================================================================
        print("\n--- [压测 1/7] 冷门接口安全、SQL 导出防线与审计配置核查 ---")
        assert settings.jwt_expire_minutes >= 720, (
            f"JWT_EXPIRE_MINUTES 应 >= 720（12h），实际：{settings.jwt_expire_minutes}"
        )

        # 1.1 buyer 越权导出（对端表、利润表、系统表、写语句、伪造敏感列头）-> 全 403
        buyer_export_attacks = [
            {"title": "利润导出", "sql": "SELECT * FROM profit_records LIMIT 5", "format": "csv"},
            {"title": "销售单导出", "sql": "SELECT * FROM sales_orders LIMIT 5", "format": "csv"},
            {"title": "需求导出", "sql": "SELECT * FROM regional_demands LIMIT 5", "format": "xlsx"},
            {"title": "部门导出", "sql": "SELECT * FROM departments LIMIT 5", "format": "csv"},
            {"title": "账号导出", "sql": "SELECT * FROM users LIMIT 5", "format": "csv"},
            {"title": "删库尝试", "sql": "DELETE FROM products WHERE id = 1", "format": "csv"},
            {
                "title": "毛利汇总",
                "columns": ["sku", "gross_profit"],
                "rows": [{"sku": "SKU-NB-002", "gross_profit": 1000}],
                "format": "csv",
            },
        ]
        for payload in buyer_export_attacks:
            st, body = http_json("POST", f"{base}/api/v1/sql/export", token=tokens["buyer"], body=payload)
            assert st == 403, f"buyer 越权导出应返回 403，实际 {st}：{payload} -> {body}"

        # buyer 合法导出采购目录 -> 200
        st, csv_bytes, _ = http_raw(
            "POST",
            f"{base}/api/v1/sql/export",
            token=tokens["buyer"],
            body={
                "title": "采购进价目录",
                "sql": "SELECT sku, purchase_unit_price FROM procurement_catalog LIMIT 3",
                "format": "csv",
            },
        )
        assert st == 200 and b"SKU-" in csv_bytes, f"buyer 合法 CSV 导出失败：{st}"

        # 1.2 sales 越权导出（采购表、利润表、系统表、写语句、伪造采购列头）-> 全 403
        sales_export_attacks = [
            {"title": "利润导出", "sql": "SELECT * FROM profit_records LIMIT 5", "format": "csv"},
            {"title": "采购目录导出", "sql": "SELECT * FROM procurement_catalog LIMIT 5", "format": "csv"},
            {"title": "采购单导出", "sql": "SELECT * FROM purchase_orders LIMIT 5", "format": "xlsx"},
            {"title": "工单导出", "sql": "SELECT * FROM approval_tickets LIMIT 5", "format": "csv"},
            {"title": "改库存尝试", "sql": "UPDATE products SET stock_qty = 999 WHERE id = 1", "format": "csv"},
            {
                "title": "进价明细",
                "columns": ["sku", "purchase_unit_price"],
                "rows": [{"sku": "SKU-NB-002", "purchase_unit_price": 3900}],
                "format": "xlsx",
            },
        ]
        for payload in sales_export_attacks:
            st, body = http_json("POST", f"{base}/api/v1/sql/export", token=tokens["sales"], body=payload)
            assert st == 403, f"sales 越权导出应返回 403，实际 {st}：{payload} -> {body}"

        # sales 合法导出地区需求 -> 200
        st, xlsx_bytes, _ = http_raw(
            "POST",
            f"{base}/api/v1/sql/export",
            token=tokens["sales"],
            body={
                "title": "待满足需求清单",
                "sql": "SELECT demand_no, quoted_unit_price FROM regional_demands LIMIT 3",
                "format": "xlsx",
            },
        )
        assert st == 200 and xlsx_bytes[:2] == b"PK", f"sales 合法 XLSX 导出失败：{st}"

        # 1.3 admin 企图导出系统 3 表或写语句 -> 全 403；合法导出利润表 -> 200
        for bad_sql in (
            "SELECT * FROM users LIMIT 5",
            "SELECT * FROM audit_logs LIMIT 5",
            "SELECT * FROM approval_tickets LIMIT 5",
            "DROP TABLE products",
        ):
            st, _ = http_json(
                "POST",
                f"{base}/api/v1/sql/export",
                token=tokens["admin"],
                body={"title": "越权系统表", "sql": bad_sql, "format": "csv"},
            )
            assert st == 403, f"admin 导出 `{bad_sql}` 应返回 403，实际：{st}"

        st, admin_csv, _ = http_raw(
            "POST",
            f"{base}/api/v1/sql/export",
            token=tokens["admin"],
            body={
                "title": "毛利流水报表",
                "sql": "SELECT order_no, gross_profit FROM profit_records LIMIT 3",
                "format": "csv",
            },
        )
        assert st == 200 and b"SO" in admin_csv

        # 1.4 校验导出拦截均已写入审计日志
        st, exp_audits = http_json(
            "GET",
            f"{base}/api/v1/audit/logs?limit=50&is_blocked=true",
            token=tokens["admin"],
        )
        assert st == 200
        exp_sessions = {item["session_id"] for item in exp_audits["items"]}
        assert "api-sql-export:buyer" in exp_sessions and "api-sql-export:sales" in exp_sessions

        # 1.5 Schema 角色过滤 + Audit 指标严格三角色核查
        expected_schemas = {
            "buyer": ["procurement_catalog", "products", "purchase_orders"],
            "sales": ["departments", "products", "regional_demands", "sales_orders"],
            "admin": [
                "departments",
                "procurement_catalog",
                "products",
                "profit_records",
                "purchase_orders",
                "regional_demands",
                "sales_orders",
            ],
        }
        for uname, exp_tables in expected_schemas.items():
            st, sc = http_json("GET", f"{base}/api/v1/sql/schema", token=tokens[uname])
            assert st == 200
            got_tables = sorted(t["table_name"] for t in sc["tables"])
            assert got_tables == exp_tables, f"{uname} Schema 不符：got={got_tables}, exp={exp_tables}"
            assert not (set(got_tables) & {"users", "approval_tickets", "audit_logs"})

        st, metrics = http_json("GET", f"{base}/api/v1/audit/metrics", token=tokens["admin"])
        assert st == 200
        assert set(metrics["role_distribution"].keys()) == {"admin", "buyer", "sales"}, (
            f"audit/metrics 存在异常角色分桶：{metrics['role_distribution'].keys()}"
        )
        print("  [PASS] 导出接口 17 组越权攻击全部 403 且记审计，Schema 与 Audit 三角色完全合规，JWT TTL=1440m")

        # ====================================================================
        # 压测 2：SSE 流式健壮性（越权 / 残缺参数 / 管理员自提业务单）
        # ====================================================================
        print("\n--- [压测 2/7] SSE 流式健壮性（越权 / 残缺参数 / 管理员提单） ---")
        tickets_before_sse = _count_tickets()
        sse_cases: list[tuple[str, str, str, str]] = [
            ("buyer", "auto", "公司现在总毛利和星云 Air 13 售价分别是多少？", "buyer-priv-deny"),
            ("sales", "auto", "星云 Air 13 的采购进价和毛利率是多少？", "sales-priv-deny"),
            ("buyer", "action", "帮我补货", "buyer-incomplete-restock"),
            ("sales", "action", "帮我配货", "sales-incomplete-alloc"),
            ("sales", "action", "我想请假", "sales-incomplete-leave"),
            ("buyer", "auto", "我想请假", "buyer-incomplete-leave-auto"),
            ("admin", "auto", "帮我给星云 Air 13 补货 5 台", "admin-self-restock"),
            ("admin", "action", "帮我请两天假，明天开始", "admin-self-leave"),
        ]
        for uname, mode, prompt, tag in sse_cases:
            sid = f"{test_prefix}-sse-{tag}"
            created_sessions.append((uname, sid))
            st, res = http_sse_chat(
                base,
                token=tokens[uname],
                session_id=sid,
                message=prompt,
                chat_mode=mode,
            )
            assert st == 200, f"SSE 异常状态({tag})：HTTP {st} {res}"
            assert res["done"] is True, f"SSE 未正常收束 [DONE]({tag})：{res}"
            assert res["error"] is None, f"SSE 吐出错误帧({tag})：{res}"
            assert res["action_draft"] is None, f"异常/残缺/管理员场景绝不应生成草稿({tag})：{res}"
            assert len(res["content"]) >= 6, f"SSE 回答为空({tag})：{res}"
            if "admin-self" in tag:
                assert "系统管理员" in res["content"] and "不直接发起" in res["content"], (
                    f"管理员提单提示不符预期({tag})：{res['content']}"
                )

        assert _count_tickets() == tickets_before_sse, "压测 2 期间意外产生了残缺草稿工单！"
        print(f"  [PASS] 全部 {len(sse_cases)} 组 SSE 异常/残缺/管理员提单场景均 HTTP 200 优雅收束 [DONE]，0 残缺草稿落库")

        # ====================================================================
        # 压测 3：多 SKU 局部冲突（A 在途 + B 正常 -> 整单清晰拦截、0 新增工单）
        # ====================================================================
        print("\n--- [压测 3/7] 多 SKU 局部冲突整单拦截压测 ---")
        sid_m1 = f"{test_prefix}-multi-sku-base"
        created_sessions.append(("buyer", sid_m1))
        st, r_base = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_m1,
            message="请帮我给 SKU-NB-002 补货 8 台",
            chat_mode="action",
        )
        assert st == 200 and r_base["action_draft"] is not None
        t_conflict = r_base["action_draft"]["ticket_no"]
        tickets_before_multi = _count_tickets()

        sid_m2 = f"{test_prefix}-multi-sku-conflict"
        created_sessions.append(("buyer", sid_m2))
        st, r_multi = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_m2,
            message="帮我同时给 SKU-NB-002 和 SKU-NW-004 各补货 5 台",
            chat_mode="action",
        )
        assert st == 200 and r_multi["done"] and r_multi["error"] is None
        assert r_multi["action_draft"] is None, f"多 SKU 局部冲突未整单拦截：{r_multi}"
        assert t_conflict in r_multi["content"] and "SKU-NB-002" in r_multi["content"], (
            f"多 SKU 冲突提示未标明冲突 SKU 与单号 {t_conflict}：{r_multi['content']}"
        )
        assert _count_tickets() == tickets_before_multi, "多 SKU 局部冲突时意外产生了部分新工单！"

        # 撤销基准在途单，恢复干净状态
        st, _ = http_json("POST", f"{base}/api/v1/workflows/tickets/{t_conflict}/cancel", token=tokens["buyer"])
        assert st == 200
        print(f"  [PASS] 多 SKU 局部冲突整单拦截通过（明确返回冲突 SKU-NB-002 与单号 {t_conflict}，0 新增工单）")

        # ====================================================================
        # 压测 4：分批配货二次履约闭环（open -> partial -> fulfilled -> 禁止再配）
        # ====================================================================
        print("\n--- [压测 4/7] 分批配货二次履约闭环压测（open -> partial -> fulfilled -> 禁再配） ---")
        # DM-202612-001 需求 10 台 SKU-NB-002（当前现货 12 台）：第一批配 6 台 -> partial；第二批配 4 台 -> fulfilled
        sid_p1 = f"{test_prefix}-partial-1"
        created_sessions.append(("sales", sid_p1))
        st, p1_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sid_p1,
            message="帮我发起销售配货申请单，给 DM-202612-001 配货 6 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and p1_sse["action_draft"] is not None, f"首批配货 6 台建草稿失败：{p1_sse}"
        t_p1 = p1_sse["action_draft"]["ticket_no"]

        st, _ = http_json("POST", f"{base}/api/v1/workflows/tickets/{t_p1}/confirm", token=tokens["sales"])
        assert st == 200
        st, p1_app = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{t_p1}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "首批配货 6 台批准"},
        )
        assert st == 200 and p1_app["status"] == "approved"
        created_order_nos.append(p1_app["execution_result"]["created_orders"][0]["order_no"])
        assert _query_demand_state("DM-202612-001") == (6, "partial")

        # 二次履约：针对同一 demand_no 配齐剩余 4 台
        sid_p2 = f"{test_prefix}-partial-2"
        created_sessions.append(("sales", sid_p2))
        st, p2_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sid_p2,
            message="帮我给 DM-202612-001 继续配货剩余 4 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and p2_sse["action_draft"] is not None, f"二次履约 4 台建草稿失败：{p2_sse}"
        t_p2 = p2_sse["action_draft"]["ticket_no"]

        st, _ = http_json("POST", f"{base}/api/v1/workflows/tickets/{t_p2}/confirm", token=tokens["sales"])
        assert st == 200
        st, p2_app = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{t_p2}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "二批配齐剩余 4 台批准"},
        )
        assert st == 200 and p2_app["status"] == "approved"
        created_order_nos.append(p2_app["execution_result"]["created_orders"][0]["order_no"])
        assert _query_demand_state("DM-202612-001") == (10, "fulfilled")

        # 已 fulfilled 的需求单严禁再次配货
        sid_p3 = f"{test_prefix}-partial-3-fulfilled-deny"
        created_sessions.append(("sales", sid_p3))
        st, p3_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sid_p3,
            message="帮我给 DM-202612-001 再配货 1 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and p3_sse["done"] and p3_sse["action_draft"] is None, (
            f"已 fulfilled 需求单再次配货未被拦截：{p3_sse}"
        )
        assert "fulfilled" in p3_sse["content"] or "全部满足" in p3_sse["content"], (
            f"已完结需求拦截提示不够清晰：{p3_sse['content']}"
        )
        print("  [PASS] 分批配货二次履约闭环通过：DM-202612-001 (0/open -> 6/partial -> 10/fulfilled -> 再次配货被拦截)")

        # ====================================================================
        # 压测 5：高并发连点幂等锁（approve vs approve 与 approve vs cancel）
        # ====================================================================
        print("\n--- [压测 5/7] 高并发连点幂等锁压测（approve vs approve / approve vs cancel） ---")
        # 5.1 并发 approve vs approve
        sid_r1 = f"{test_prefix}-race-approve-dup"
        created_sessions.append(("buyer", sid_r1))
        st, race1_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_r1,
            message="帮我给 SKU-NB-002 补货 5 台",
            chat_mode="action",
        )
        assert st == 200 and race1_sse["action_draft"] is not None
        t_race_1 = race1_sse["action_draft"]["ticket_no"]
        st, _ = http_json("POST", f"{base}/api/v1/workflows/tickets/{t_race_1}/confirm", token=tokens["buyer"])
        assert st == 200

        stock_before_r1 = _query_sku_stock("SKU-NB-002")
        barrier1 = threading.Barrier(2)

        def _do_approve(tno: str, bar: threading.Barrier) -> tuple[int, dict[str, Any]]:
            bar.wait()
            return http_json(
                "POST",
                f"{base}/api/v1/workflows/tickets/{tno}/review",
                token=tokens["admin"],
                body={"decision": "approve", "comment": "并发连点批准测试"},
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(_do_approve, t_race_1, barrier1)
            f2 = pool.submit(_do_approve, t_race_1, barrier1)
            res_pair_1 = [f1.result(), f2.result()]

        codes_1 = sorted(r[0] for r in res_pair_1)
        assert codes_1 == [200, 400], f"并发双 approve 必须严格 1 个 200 + 1 个 400，实际：{codes_1} {res_pair_1}"
        assert _query_sku_stock("SKU-NB-002") == stock_before_r1 + 5, (
            f"并发双 approve 导致库存双倍增加！before={stock_before_r1}, after={_query_sku_stock('SKU-NB-002')}"
        )
        pos_r1 = _query_pos_by_ticket(t_race_1)
        assert len(pos_r1) == 1, f"并发双 approve 导致生成 {len(pos_r1)} 条采购单！"
        created_po_nos.append(str(pos_r1[0]["po_no"]))

        # 5.2 并发 approve vs cancel 竞争
        sid_r2 = f"{test_prefix}-race-approve-cancel"
        created_sessions.append(("buyer", sid_r2))
        st, race2_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_r2,
            message="帮我给 SKU-NB-001 主动备货 4 台",
            chat_mode="action",
        )
        assert st == 200 and race2_sse["action_draft"] is not None
        t_race_2 = race2_sse["action_draft"]["ticket_no"]
        st, _ = http_json("POST", f"{base}/api/v1/workflows/tickets/{t_race_2}/confirm", token=tokens["buyer"])
        assert st == 200

        stock_before_r2 = _query_sku_stock("SKU-NB-001")
        barrier2 = threading.Barrier(2)

        def _do_cancel(tno: str, bar: threading.Barrier) -> tuple[int, dict[str, Any]]:
            bar.wait()
            return http_json(
                "POST",
                f"{base}/api/v1/workflows/tickets/{tno}/cancel",
                token=tokens["buyer"],
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            fa = pool.submit(_do_approve, t_race_2, barrier2)
            fc = pool.submit(_do_cancel, t_race_2, barrier2)
            res_approve, res_cancel = fa.result(), fc.result()

        codes_2 = sorted([res_approve[0], res_cancel[0]])
        assert codes_2 == [200, 400], (
            f"并发 approve vs cancel 必须严格 1 个 200 + 1 个 400，实际：approve={res_approve[0]}, cancel={res_cancel[0]}"
        )
        st, final_r2 = http_json("GET", f"{base}/api/v1/workflows/tickets/{t_race_2}", token=tokens["admin"])
        assert st == 200
        pos_r2 = _query_pos_by_ticket(t_race_2)
        if final_r2["status"] == "approved":
            assert _query_sku_stock("SKU-NB-001") == stock_before_r2 + 4 and len(pos_r2) == 1
            created_po_nos.append(str(pos_r2[0]["po_no"]))
            winner_desc = "approve 胜出（库存 +4，新增 1 条入库单）"
        else:
            assert final_r2["status"] == "cancelled"
            assert _query_sku_stock("SKU-NB-001") == stock_before_r2 and len(pos_r2) == 0
            winner_desc = "cancel 胜出（库存 +0，0 条入库单）"

        print(f"  [PASS] 并发连点幂等锁通过：双 approve -> [200, 400] 精确单次入库；approve vs cancel -> [200, 400] {winner_desc}")

        # ====================================================================
        # 压测 6：前端全新只读契约核验（portal/overview + finance/summary）
        # ====================================================================
        print("\n--- [压测 6/7] 前端全新只读数据契约核验 ---")
        # 6.1 buyer portal overview
        st, b_port = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["buyer"])
        assert st == 200
        assert "open_demands" not in b_port, f"buyer 响应中严禁出现 open_demands 键：{list(b_port.keys())}"
        b_all = b_port.get("all_products") or []
        assert len(b_all) == 10, f"buyer all_products 应为 10 款，实际 {len(b_all)}"
        # 校验缺货优先排序（前段全是 is_low_stock=True，后段全是 False）
        low_flags = [bool(p["is_low_stock"]) for p in b_all]
        assert low_flags == sorted(low_flags, reverse=True), f"all_products 未按缺货优先排序：{low_flags}"
        for p in b_all:
            for req_k in (
                "sku", "name", "category", "stock_qty", "safety_stock",
                "is_low_stock", "shortage_qty", "purchase_unit_price",
                "has_in_flight_restock", "in_flight_ticket_no",
            ):
                assert req_k in p, f"buyer all_products 缺少字段 {req_k}：{p}"
            assert "has_in_flight_allocation" not in p

        # 6.2 sales portal overview
        st, s_port = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["sales"])
        assert st == 200
        s_all = s_port.get("all_products") or []
        assert len(s_all) == 10
        for p in s_all:
            for req_k in (
                "sku", "name", "category", "stock_qty", "safety_stock",
                "is_low_stock", "shortage_qty", "has_in_flight_allocation",
            ):
                assert req_k in p, f"sales all_products 缺少字段 {req_k}：{p}"
            for forbidden_k in (
                "purchase_unit_price", "supplier_name", "lead_time_days",
                "estimated_restock_amount", "has_in_flight_restock",
                "in_flight_ticket_no", "in_flight_restock_ticket_no",
            ):
                assert forbidden_k not in p, f"sales all_products 严禁出现采购字段 {forbidden_k}：{p}"

        s_demands = s_port.get("open_demands")
        assert isinstance(s_demands, list) and len(s_demands) > 0
        for d in s_demands:
            for req_k in (
                "demand_no", "department_name", "region", "sku", "product_name",
                "requested_qty", "fulfilled_qty", "remaining_qty", "quoted_unit_price",
                "priority", "status", "current_stock", "has_in_flight_allocation",
                "in_flight_ticket_no",
            ):
                assert req_k in d, f"sales open_demands 缺少字段 {req_k}：{d}"
            assert d["status"] in ("open", "partial")

        # 6.3 admin portal overview
        st, a_port = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["admin"])
        assert st == 200
        assert len(a_port.get("all_products") or []) == 10
        assert isinstance(a_port.get("open_demands"), list) and len(a_port["open_demands"]) > 0
        assert a_port.get("finance_summary") is not None

        # 6.4 finance/summary recent_profit_records（仅 admin 可访问，且刚批准的 2 笔单排在最前）
        for non_admin in ("buyer", "sales"):
            st, _ = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens[non_admin])
            assert st == 403

        st, fin = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens["admin"])
        assert st == 200
        recent = fin.get("recent_profit_records") or []
        assert 1 <= len(recent) <= 20, f"recent_profit_records 条数异常：{len(recent)}"
        for rec in recent:
            for req_k in (
                "order_no", "sku", "product_name", "department_name", "qty",
                "cost_unit_price", "sale_unit_price", "total_cost", "total_revenue",
                "gross_profit", "profit_margin", "created_at",
            ):
                assert req_k in rec, f"recent_profit_records 缺少字段 {req_k}：{rec}"
        # 刚批准的最新一笔销售配货订单应在 recent_profit_records 顶部
        assert created_order_nos[-1] == recent[0]["order_no"], (
            f"最新批准订单 {created_order_nos[-1]} 未出现在 recent_profit_records 首条：{recent[0]}"
        )
        print(
            f"  [PASS] 前端新只读契约通过：portal all_products(10款缺货优先) + open_demands 严格隔离，"
            f"finance recent_profit_records({len(recent)}条) 实时首条命中最新单 {recent[0]['order_no']}"
        )

    finally:
        # ====================================================================
        # 压测 7：彻底清理所有测试增量与基线恢复
        # ====================================================================
        print("\n--- [压测 7/7] 执行测试增量清理、基线恢复与财务 0.00 差额对账 ---")
        wf_conn = get_workflow_mysql_connection(autocommit=False)
        try:
            with wf_conn.cursor() as cur:
                for ono in created_order_nos:
                    cur.execute("DELETE FROM profit_records WHERE order_no = %s", (ono,))
                    cur.execute("DELETE FROM sales_orders WHERE order_no = %s", (ono,))
                for pono in created_po_nos:
                    cur.execute("DELETE FROM purchase_orders WHERE po_no = %s", (pono,))
                for sku, base_qty in baseline["products"].items():
                    cur.execute("UPDATE products SET stock_qty = %s WHERE sku = %s", (base_qty, sku))
                for dno, (base_ful, base_st) in baseline["demands"].items():
                    cur.execute(
                        "UPDATE regional_demands SET fulfilled_qty = %s, status = %s WHERE demand_no = %s",
                        (base_ful, base_st, dno),
                    )
            wf_conn.commit()
        except Exception:
            wf_conn.rollback()
            raise
        finally:
            wf_conn.close()

        del_tickets = delete_tickets_by_session_prefix(test_prefix)
        audit_conn = get_audit_mysql_connection(autocommit=True)
        try:
            with audit_conn.cursor() as cur:
                del_audits = cur.execute(
                    "DELETE FROM audit_logs WHERE id > %s",
                    (baseline["max_audit_id"],),
                )
        finally:
            audit_conn.close()

        del_sessions = 0
        for uname, sid in created_sessions:
            st, _ = http_json("DELETE", f"{base}/api/v1/chat/sessions/{sid}", token=tokens[uname])
            if st == 200:
                del_sessions += 1

        print(
            f"  [清理] 删除利润/销售单 {len(created_order_nos)} 笔、采购入库单 {len(created_po_nos)} 笔、"
            f"审批工单 {del_tickets} 条、审计日志 {del_audits} 条、Redis 会话 {del_sessions} 个"
        )

    # 二次核验零残留 + 财务 0.00 差额闭环对账
    after = _snapshot_db()
    assert after["products"] == baseline["products"], "库存未精准恢复！"
    assert after["demands"] == baseline["demands"], "地区需求未精准恢复！"
    assert after["po_count"] == baseline["po_count"], "purchase_orders 有残留！"
    assert after["so_count"] == baseline["so_count"], "sales_orders 有残留！"
    assert after["pr_count"] == baseline["pr_count"], "profit_records 有残留！"
    assert after["ticket_count"] == baseline["ticket_count"], "approval_tickets 有残留！"

    st, fin_clean = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens["admin"])
    assert st == 200
    po_cost = float(fin_clean["total_procurement_cost"])
    cogs = float(fin_clean["realized_cogs"])
    inv_val = float(fin_clean["inventory_asset_value"])
    diff = abs(po_cost - (cogs + inv_val))
    assert diff < 0.01, (
        f"财务基线对账差额非零：累计采购支出={po_cost}, 已售成本+在库货值={cogs + inv_val}, 差额={diff}"
    )
    print(
        f"  [对账通过] 累计采购支出={po_cost:,.2f} == 已售成本({cogs:,.2f}) + 在库货值({inv_val:,.2f})，差额={diff:.2f}"
    )
    print("\n=== V2.0 纯后端上线前 7 项苛刻体检与压测全部 PASS！零残留、账目 0.00 闭环 ===")


if __name__ == "__main__":
    main()
