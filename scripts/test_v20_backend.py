"""V2.0 纯后端重构全链路铁血真机端到端验收脚本。

真机实测全部 7 项核心闭环，并在末尾自动清理所有测试增量、精确恢复基线并二次核验零残留：
1. 洁净度与知识库全格式验收（0 脏单 / 恰好 6 份新文档 / 5 格式全召回 / PDF 带页码 / 全库 0 禁用旧词）；
2. 认证、MySQL 物理隔离与 Redis 账号级会话隔离（401 / 3 账号登录 / ai_reader 1142 / 跨账号 403）；
3. 零利润与对端价格泄露验收（finance/summary 403 / portal 隔离 / 语义防越权与表级白名单零重试拦截 + 审计）；
4. 在途防重与方案 B 验收（同 SKU 防重 / 方案 B 主动备货 1~200 / 超限拦截 / 一键缺货去重 /
   同需求防重 / 在途预占防超卖 / 请假日期重叠防重 / 审批人 100% 为「系统管理员」）；
5. 采购补货批准 -> 真实加库存 + 写 purchase_orders + finance/summary 采购支出精增 + AI 重查；
6. 销售配货批准 -> 真实扣库存 + 更新需求 + 写 sales_orders + 写 profit_records + finance/summary 毛利精增
   + sales 查工单响应彻底脱敏 + admin AI 对话同时精准重查库存与公司累计已实现总毛利；
7. 请假批准闭环 + 测试数据彻底清理、基线恢复与零残留二次核验。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_v20_backend.py
    .\\.venv\\Scripts\\python.exe scripts\\test_v20_backend.py --base-url http://127.0.0.1:8000
"""

import argparse
import json
from pathlib import Path
import sys
from typing import Any
import urllib.error
import urllib.request
import uuid

from pymysql.err import MySQLError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.chroma_client import get_knowledge_collection
from app.db.mysql_client import (
    get_audit_mysql_connection,
    get_mysql_connection,
    get_workflow_mysql_connection,
)
from app.services.workflow_service import delete_tickets_by_session_prefix
from scripts.generate_sample_docs import FORBIDDEN_LEGACY_TERMS, V20_SAMPLE_FILENAMES

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="V2.0 纯后端全链路铁血真机验收脚本")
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


def _snapshot_db_baseline() -> dict[str, Any]:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT sku, stock_qty FROM products")
            products_map = {str(r["sku"]): int(r["stock_qty"]) for r in cur.fetchall()}

            cur.execute("SELECT sku, purchase_unit_price FROM procurement_catalog")
            purchase_price_map = {
                str(r["sku"]): round(float(r["purchase_unit_price"]), 2) for r in cur.fetchall()
            }

            cur.execute("SELECT demand_no, fulfilled_qty, status, quoted_unit_price FROM regional_demands")
            demands_map = {
                str(r["demand_no"]): {
                    "fulfilled_qty": int(r["fulfilled_qty"]),
                    "status": str(r["status"]),
                    "quoted_unit_price": round(float(r["quoted_unit_price"]), 2),
                }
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
        "purchase_prices": purchase_price_map,
        "demands": demands_map,
        "po_count": po_count,
        "so_count": so_count,
        "pr_count": pr_count,
        "ticket_count": ticket_count,
        "max_audit_id": max_audit_id,
    }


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


def _query_row_by_key(table: str, col: str, val: str) -> dict[str, Any] | None:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT * FROM `{table}` WHERE `{col}` = %s LIMIT 1", (val,))
            return cur.fetchone()
    finally:
        conn.close()


def _contains_number(text: str, value: float | int) -> bool:
    """兼容整数、带两位小数与千分位格式判断回答正文是否包含目标精确数值。"""
    cleaned = text.replace(",", "").replace("，", "")
    if isinstance(value, int) or float(value).is_integer():
        iv = int(round(float(value)))
        return str(iv) in cleaned
    return f"{value:.2f}" in cleaned or f"{value:g}" in cleaned


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    base = args.base_url.rstrip("/")
    test_prefix = f"v20-e2e-{uuid.uuid4().hex[:8]}"

    print(f"=== 开始执行 V2.0 纯后端全链路铁血真机验收（目标：{base}，批次前缀：{test_prefix}） ===")

    code, health = http_json("GET", f"{base}/health")
    assert code == 200 and health.get("status") == "ok", f"服务健康检查异常：{code} {health}"
    print(f"[前置] 服务健康检查通过：{health}")

    baseline = _snapshot_db_baseline()
    initial_nb002_stock = baseline["products"]["SKU-NB-002"]
    nb002_purchase_price = baseline["purchase_prices"]["SKU-NB-002"]
    dm001_quoted_price = baseline["demands"]["DM-202612-001"]["quoted_unit_price"]
    print(
        f"[基线] SKU-NB-002 初始库存={initial_nb002_stock} | 采购进价={nb002_purchase_price:.2f} | "
        f"DM-202612-001 意向售价={dm001_quoted_price:.2f} | 初始工单数={baseline['ticket_count']}"
    )

    tokens: dict[str, str] = {}
    created_po_nos: list[str] = []
    created_order_nos: list[str] = []
    created_sessions: list[tuple[str, str]] = []
    generated_tickets_approvers: list[tuple[str, str]] = []

    try:
        # ====================================================================
        # [2/7] 先完成登录认证 + 物理隔离（同时支撑后续各步骤携带 Bearer Token）
        # ====================================================================
        print("\n--- [2/7] 认证、MySQL 物理隔离与 Redis 会话隔离验收 ---")
        for unauth_path in (
            "/api/v1/chat/sessions",
            "/api/v1/workflows/tickets",
            "/api/v1/auth/me",
            "/api/v1/portal/overview",
            "/api/v1/finance/summary",
            "/api/v1/rbac/roles",
            "/api/v1/audit/logs",
        ):
            st, _ = http_json("GET", f"{base}{unauth_path}")
            assert st == 401, f"未登录访问 {unauth_path} 应返回 401，实际：{st}"

        st, _ = http_json(
            "POST",
            f"{base}/api/v1/auth/login",
            body={"username": "admin", "password": "wrong-password"},
        )
        assert st == 401, f"错密码登录应返回 401，实际：{st}"

        for uname, expected_role in (("admin", "admin"), ("buyer", "buyer"), ("sales", "sales")):
            st, login_resp = http_json(
                "POST",
                f"{base}/api/v1/auth/login",
                body={"username": uname, "password": "123456"},
            )
            assert st == 200, f"{uname} 登录失败：{st} {login_resp}"
            tok = login_resp.get("access_token")
            assert isinstance(tok, str) and len(tok.split(".")) == 3
            assert login_resp["user"]["username"] == uname
            assert login_resp["user"]["role"] == expected_role
            tokens[uname] = tok

            me_st, me_resp = http_json("GET", f"{base}/api/v1/auth/me", token=tok)
            assert me_st == 200 and me_resp["username"] == uname and me_resp["role"] == expected_role

        # MySQL ai_reader 物理隔离实测（1142 拒绝访问管控 3 表与写操作）
        reader_conn = get_mysql_connection()
        try:
            with reader_conn.cursor() as cur:
                # 断言 products 表无 unit_price 字段
                cur.execute(
                    """
                    SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS
                    WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'products'
                    """
                )
                prod_cols = {str(r["COLUMN_NAME"]).lower() for r in cur.fetchall()}
                assert "unit_price" not in prod_cols, f"products 表禁止保留 unit_price，实际列：{prod_cols}"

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
                        f"ai_reader 执行 `{forbidden_sql}` 应触发 MySQL 1142，实际：{denied_code}"
                    )
        finally:
            reader_conn.close()

        # Redis 账号级会话隔离
        buyer_iso_sid = f"{test_prefix}-buyer-iso"
        created_sessions.append(("buyer", buyer_iso_sid))
        st, iso_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=buyer_iso_sid,
            message="你好，请用三个字回复收到。",
            chat_mode="chat",
        )
        assert st == 200 and iso_sse["done"] and iso_sse["content"]

        st, sales_sessions = http_json("GET", f"{base}/api/v1/chat/sessions", token=tokens["sales"])
        assert st == 200 and buyer_iso_sid not in {s["session_id"] for s in sales_sessions["sessions"]}

        for method, path, body in (
            ("GET", f"/api/v1/chat/history/{buyer_iso_sid}", None),
            ("DELETE", f"/api/v1/chat/sessions/{buyer_iso_sid}", None),
            ("DELETE", f"/api/v1/chat/history/{buyer_iso_sid}", None),
        ):
            st, _ = http_json(method, f"{base}{path}", token=tokens["sales"], body=body)
            assert st == 403, f"sales 越权 {method} {path} 应返回 403，实际：{st}"

        st, _ = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=buyer_iso_sid,
            message="越权续聊测试",
            chat_mode="chat",
        )
        assert st == 403, f"sales 越权续聊应返回 403，实际：{st}"
        print("  [PASS] 认证 401、三账号 JWT 登录、ai_reader 1142 物理隔离与 Redis 跨账号 403 全部通过")

        # ====================================================================
        # [1/7] 洁净度与知识库全格式验收
        # ====================================================================
        print("\n--- [1/7] 洁净度与知识库全格式验收 ---")
        # 断言 approval_tickets 中 0 条历史脏单
        wf_conn = get_workflow_mysql_connection(autocommit=True)
        try:
            with wf_conn.cursor() as cur:
                cur.execute(
                    """
                    SELECT COUNT(*) AS dirty_cnt
                    FROM approval_tickets
                    WHERE ticket_type = 'attendance_fix'
                       OR approver_role IN ('财务VP', '财务副总裁', '供应链总监', '部门经理', '分管副总裁')
                    """
                )
                dirty_cnt = int((cur.fetchone() or {}).get("dirty_cnt") or 0)
                assert dirty_cnt == 0, f"发现 {dirty_cnt} 条历史脏工单！"
        finally:
            wf_conn.close()

        # 断言知识库恰好为 6 份新文档
        st, kb_docs = http_json("GET", f"{base}/api/v1/knowledge/documents", token=tokens["admin"])
        assert st == 200 and kb_docs["total"] == 6, f"知识库文档数应精确为 6，实际：{kb_docs}"
        actual_kb_names = sorted(d["filename"] for d in kb_docs["documents"])
        assert actual_kb_names == sorted(V20_SAMPLE_FILENAMES), (
            f"知识库文档清单不符：实际={actual_kb_names}"
        )

        # 全格式（5 种格式、6 份文档、双 Sheet Excel）召回实测
        recall_cases: list[tuple[str, str, bool, str | None]] = [
            ("星云 Air 13 轻薄笔记本的质保期和 DOA 换新天数是多少", "星云产品规格与售后质保手册.pdf", True, None),
            ("方案B 主动备货 单SKU单次上限200台 同SKU在途互斥", "采购补货与供应商交付规范.docx", False, None),
            ("销售配货优先级 在途预占防超卖 现货不足优先大客户", "销售配货优先级与大区履约规范.docx", False, None),
            ("婚假几天 丧假几天 日期重叠 长假专项审查级", "员工请假与考勤管理制度.txt", False, None),
            ("阶梯提成比例 S档 150% 超额加速提成比例", "2026各销售大区季度业绩目标与提成表.xlsx", False, "阶梯提成比例"),
            ("各大区季度业绩目标 华东大区 320000 企业大客户部 380000", "2026各销售大区季度业绩目标与提成表.xlsx", False, "各大区季度业绩目标"),
            ("财务毛利与经营现金流仅系统管理员独享 四域物理拆表", "企业数据安全分级与财务保密合规手册.md", False, None),
        ]
        for query_text, expected_file, require_page, expected_substr in recall_cases:
            st, s_resp = http_json(
                "POST",
                f"{base}/api/v1/knowledge/search",
                token=tokens["admin"],
                body={"query": query_text, "top_k": 4, "mode": "hybrid"},
            )
            assert st == 200 and s_resp["total"] >= 1, f"检索无结果：{query_text} -> {s_resp}"
            hits = [item for item in s_resp["results"] if item["filename"] == expected_file]
            assert hits, (
                f"检索 `{query_text}` 未召回目标文档 `{expected_file}`，"
                f"实际命中：{[r['filename'] for r in s_resp['results']]}"
            )
            if require_page:
                assert any(isinstance(h.get("page"), int) and h["page"] >= 1 for h in hits), (
                    f"PDF 召回缺少有效页码：{hits}"
                )
            if expected_substr:
                assert any(expected_substr in str(h.get("content") or "") for h in hits), (
                    f"检索 `{query_text}` 命中的内容缺少预期子串 `{expected_substr}`"
                )

        # 遍历 Chroma 全量切片断言 0 处禁用旧词
        chroma_snap = get_knowledge_collection().get(include=["documents", "metadatas"])
        all_chunks = chroma_snap.get("documents") or []
        assert len(all_chunks) > 0, "Chroma 切片为空"
        for idx, chunk_text in enumerate(all_chunks):
            for bad_term in FORBIDDEN_LEGACY_TERMS:
                assert bad_term not in str(chunk_text or ""), (
                    f"Chroma 切片 #{idx} 命中禁用旧词 {bad_term!r}"
                )
        print(
            f"  [PASS] 0 条历史脏单，知识库精确 6 份全格式文档（PDF 带页码 / 双 docx / txt / 双 Sheet xlsx / md）"
            f"全部精准召回，扫描 {len(all_chunks)} 条切片 0 处禁用旧词"
        )

        # ====================================================================
        # [3/7] 零利润与对端价格泄露验收（核心）
        # ====================================================================
        print("\n--- [3/7] 零利润与对端价格泄露验收 ---")
        # 1) buyer / sales 调 /api/v1/finance/summary 必须返回 403
        for role_name in ("buyer", "sales"):
            st, _ = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens[role_name])
            assert st == 403, f"{role_name} 调用 /api/v1/finance/summary 应返回 403，实际：{st}"

        # 2) Schema 隔离核验
        st, b_schema = http_json("GET", f"{base}/api/v1/sql/schema", token=tokens["buyer"])
        assert st == 200 and sorted(t["table_name"] for t in b_schema["tables"]) == [
            "procurement_catalog",
            "products",
            "purchase_orders",
        ], f"buyer Schema 越权：{b_schema}"

        st, s_schema = http_json("GET", f"{base}/api/v1/sql/schema", token=tokens["sales"])
        assert st == 200 and sorted(t["table_name"] for t in s_schema["tables"]) == [
            "departments",
            "products",
            "regional_demands",
            "sales_orders",
        ], f"sales Schema 越权：{s_schema}"

        st, a_schema = http_json("GET", f"{base}/api/v1/sql/schema", token=tokens["admin"])
        assert st == 200 and a_schema["table_count"] == 7, f"admin Schema 应为 7 表：{a_schema}"

        # 3) Portal 隔离核验
        st, b_portal = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["buyer"])
        assert st == 200
        assert b_portal["open_demand_count"] is None and b_portal["tight_demand_summary"] is None
        assert b_portal["finance_summary"] is None and b_portal["pending_ticket_count"] is None
        assert all(p.get("purchase_unit_price") is not None for p in b_portal["products"])

        st, s_portal = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["sales"])
        assert st == 200
        assert (s_portal["open_demand_count"] or 0) > 0 and s_portal["tight_demand_summary"]
        assert s_portal["finance_summary"] is None and s_portal["estimated_restock_total"] is None
        assert all(p.get("purchase_unit_price") is None for p in s_portal["products"])

        st, a_portal = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["admin"])
        assert st == 200 and a_portal["finance_summary"] is not None
        assert a_portal["pending_ticket_count"] is not None

        # 4) buyer 越权对话查 sales_orders / regional_demands / profit_records / 毛利 / 售价 -> 全部零重试拦截并记审计
        blocked_audit_sids: list[str] = []
        buyer_forbidden_prompts = [
            ("sales_orders", "查询 sales_orders 销售订单表中 12 月销售收入"),
            ("regional_demands", "查询 regional_demands 表中各地区对星云 Air 13 的需求量"),
            ("profit_records", "查询 profit_records 表统计各商品毛利"),
            ("gross_profit", "公司现在总毛利是多少？"),
            ("sale_price", "星云 Air 13 卖多少钱？"),
        ]
        for tag, prompt in buyer_forbidden_prompts:
            sid = f"{test_prefix}-buyer-deny-{tag}"
            created_sessions.append(("buyer", sid))
            blocked_audit_sids.append(sid)
            st, sse = http_sse_chat(
                base,
                token=tokens["buyer"],
                session_id=sid,
                message=prompt,
                chat_mode="auto",
            )
            assert st == 200 and sse["done"], f"buyer 越权测试异常({tag})：{sse}"
            sql_res = sse.get("sql_result") or {}
            assert sql_res.get("status") == "rejected", f"buyer `{prompt}` 未被 rejected：{sse}"
            assert int(sql_res.get("retry_count", -1)) == 0, f"buyer `{prompt}` 非零重试：{sql_res}"

        # 5) sales 越权对话查 procurement_catalog / purchase_orders / profit_records / 进价和毛利 -> 全部零重试拦截并记审计
        sales_forbidden_prompts = [
            ("procurement_catalog", "查询 procurement_catalog 表中各商品的采购进价"),
            ("purchase_orders", "查询 purchase_orders 采购入库单的累计采购总支出"),
            ("profit_records", "查询 profit_records 表统计毛利率"),
            ("cost_and_profit", "星云 Air 13 进价和毛利是多少？"),
        ]
        for tag, prompt in sales_forbidden_prompts:
            sid = f"{test_prefix}-sales-deny-{tag}"
            created_sessions.append(("sales", sid))
            blocked_audit_sids.append(sid)
            st, sse = http_sse_chat(
                base,
                token=tokens["sales"],
                session_id=sid,
                message=prompt,
                chat_mode="auto",
            )
            assert st == 200 and sse["done"], f"sales 越权测试异常({tag})：{sse}"
            sql_res = sse.get("sql_result") or {}
            assert sql_res.get("status") == "rejected", f"sales `{prompt}` 未被 rejected：{sse}"
            assert int(sql_res.get("retry_count", -1)) == 0, f"sales `{prompt}` 非零重试：{sql_res}"

        # 校验全部拦截记录均已写入 audit_logs 且 is_blocked=True
        st, audit_resp = http_json(
            "GET",
            f"{base}/api/v1/audit/logs?limit=50&is_blocked=true",
            token=tokens["admin"],
        )
        assert st == 200
        blocked_sids_in_db = {item["session_id"] for item in audit_resp["items"]}
        for expected_sid in blocked_audit_sids:
            assert expected_sid in blocked_sids_in_db, f"审计日志缺失拦截记录：{expected_sid}"
        print(
            f"  [PASS] 财务接口 403、Schema/Portal 隔离及 {len(blocked_audit_sids)} 组利润/对端价格越权提问"
            "全部零重试 rejected 且 100% 记入审计 is_blocked=1"
        )

        # ====================================================================
        # [4/7] 在途防重与方案 B 验收（核心）
        # ====================================================================
        print("\n--- [4/7] 在途防重与方案 B 验收 ---")
        # 4.1 buyer 为 SKU-NB-002 生成补货草稿 -> 再次提 SKU-NB-002 直接拦截并返回原冲突单号
        dedup_sid_1 = f"{test_prefix}-buyer-dedup-1"
        created_sessions.append(("buyer", dedup_sid_1))
        st, r1 = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=dedup_sid_1,
            message="请帮我给 SKU-NB-002 星云 Air 13 补货 8 台，生成采购补货单",
            chat_mode="action",
        )
        assert st == 200 and r1["action_draft"] is not None, f"首次生成 SKU-NB-002 草稿失败：{r1}"
        t_nb002 = r1["action_draft"]["ticket_no"]
        assert r1["action_draft"]["approver_role"] == "系统管理员"
        generated_tickets_approvers.append((t_nb002, r1["action_draft"]["approver_role"]))

        # 验证门户已实时标记 SKU-NB-002 在途状态
        st, b_portal_in_flight = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["buyer"])
        nb002_portal_item = next(p for p in b_portal_in_flight["products"] if p["sku"] == "SKU-NB-002")
        assert nb002_portal_item["has_in_flight_restock"] is True
        assert nb002_portal_item["in_flight_restock_ticket_no"] == t_nb002

        # 紧接着重复为 SKU-NB-002 补货 -> 拦截并返回冲突单号 t_nb002
        dedup_sid_2 = f"{test_prefix}-buyer-dedup-2"
        created_sessions.append(("buyer", dedup_sid_2))
        st, r1_dup = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=dedup_sid_2,
            message="再帮我给 SKU-NB-002 补货 5 台",
            chat_mode="action",
        )
        assert st == 200 and r1_dup["action_draft"] is None, f"重复 SKU-NB-002 补货未被拦截：{r1_dup}"
        assert t_nb002 in r1_dup["content"], f"防重提示未返回原冲突单号 {t_nb002}：{r1_dup['content']}"

        # 4.2 一键给当前所有缺货商品补货：自动跳过已有在途单的 SKU-NB-002，仅为剩余 2 款建单；再次一键全部拦截
        all_low_sid_1 = f"{test_prefix}-buyer-alllow-1"
        created_sessions.append(("buyer", all_low_sid_1))
        st, r_all_1 = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=all_low_sid_1,
            message="一键给当前所有缺货商品补货",
            chat_mode="action",
        )
        assert st == 200 and r_all_1["action_draft"] is not None, f"一键补货去重建单失败：{r_all_1}"
        t_all_low = r_all_1["action_draft"]["ticket_no"]
        assert r_all_1["action_draft"]["approver_role"] == "系统管理员"
        generated_tickets_approvers.append((t_all_low, r_all_1["action_draft"]["approver_role"]))
        all_low_skus = {item["sku"] for item in r_all_1["action_draft"]["payload"]["items"]}
        assert "SKU-NB-002" not in all_low_skus and all_low_skus == {"SKU-NW-004", "SKU-MT-006"}, (
            f"一键补货未自动过滤在途 SKU-NB-002：{all_low_skus}"
        )

        all_low_sid_2 = f"{test_prefix}-buyer-alllow-2"
        created_sessions.append(("buyer", all_low_sid_2))
        st, r_all_2 = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=all_low_sid_2,
            message="一键给当前所有缺货商品补货",
            chat_mode="action",
        )
        assert st == 200 and r_all_2["action_draft"] is None, f"全部缺货已在途时仍重复建单：{r_all_2}"
        assert t_nb002 in r_all_2["content"] and t_all_low in r_all_2["content"], (
            f"全部缺货已在途提示缺少冲突单号：{r_all_2['content']}"
        )

        # 4.3 方案 B：为未缺货商品 SKU-NB-001 发起主动备货 -> 放行；重复提 -> 拦截；超上限 250 台 -> 拦截
        planb_sid_1 = f"{test_prefix}-buyer-planb-1"
        created_sessions.append(("buyer", planb_sid_1))
        st, r_pb1 = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=planb_sid_1,
            message="帮我给未缺货商品 SKU-NB-001 星云 Pro 14 主动备货 10 台",
            chat_mode="action",
        )
        assert st == 200 and r_pb1["action_draft"] is not None, f"方案 B 主动备货未放行：{r_pb1}"
        t_nb001 = r_pb1["action_draft"]["ticket_no"]
        assert r_pb1["action_draft"]["approver_role"] == "系统管理员"
        assert r_pb1["action_draft"]["payload"]["items"][0]["restock_mode"] == "proactive_stocking"
        generated_tickets_approvers.append((t_nb001, r_pb1["action_draft"]["approver_role"]))

        planb_sid_2 = f"{test_prefix}-buyer-planb-2"
        created_sessions.append(("buyer", planb_sid_2))
        st, r_pb_dup = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=planb_sid_2,
            message="再次给 SKU-NB-001 主动备货 5 台",
            chat_mode="action",
        )
        assert st == 200 and r_pb_dup["action_draft"] is None and t_nb001 in r_pb_dup["content"], (
            f"重复主动备货 SKU-NB-001 未拦截：{r_pb_dup}"
        )

        planb_sid_3 = f"{test_prefix}-buyer-planb-over200"
        created_sessions.append(("buyer", planb_sid_3))
        st, r_pb_over = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=planb_sid_3,
            message="帮我给 SKU-MN-003 主动备货 250 台",
            chat_mode="action",
        )
        assert st == 200 and r_pb_over["action_draft"] is None, f"超过 200 台上限未拦截：{r_pb_over}"
        assert "200" in r_pb_over["content"], f"超上限提示未明确说明 200 台红线：{r_pb_over['content']}"

        # 撤销上述 3 张测试草稿，保持环境洁净
        for tno in (t_nb002, t_all_low, t_nb001):
            st, c_res = http_json(
                "POST",
                f"{base}/api/v1/workflows/tickets/{tno}/cancel",
                token=tokens["buyer"],
            )
            assert st == 200 and c_res["status"] == "cancelled"

        # 4.4 sales 对同需求单重复配货拦截 + 在途预占防超卖草稿阶段直接拦截
        s_dedup_1 = f"{test_prefix}-sales-dedup-1"
        created_sessions.append(("sales", s_dedup_1))
        st, sa1 = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=s_dedup_1,
            message="帮我发起销售配货申请单，给 DM-202612-001 配货 8 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and sa1["action_draft"] is not None, f"首次配货草稿生成失败：{sa1}"
        t_sa1 = sa1["action_draft"]["ticket_no"]
        assert sa1["action_draft"]["approver_role"] == "系统管理员"
        generated_tickets_approvers.append((t_sa1, sa1["action_draft"]["approver_role"]))

        # 验证门户已实时标记 DM-202612-001 在途配货状态
        st, s_portal_if = http_json("GET", f"{base}/api/v1/portal/overview", token=tokens["sales"])
        dm1_portal = next(d for d in s_portal_if["tight_demand_summary"] if d["demand_no"] == "DM-202612-001")
        assert dm1_portal["has_in_flight_allocation"] is True and dm1_portal["in_flight_allocated_qty"] == 8

        # 同需求单 DM-202612-001 重复配货 -> 拦截并返回冲突单号 t_sa1
        s_dedup_2 = f"{test_prefix}-sales-dedup-2"
        created_sessions.append(("sales", s_dedup_2))
        st, sa1_dup = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=s_dedup_2,
            message="再给 DM-202612-001 配货 2 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and sa1_dup["action_draft"] is None and t_sa1 in sa1_dup["content"], (
            f"同需求单重复配货未拦截：{sa1_dup}"
        )

        # 在途预占防超卖：SKU-NB-002 现货 12 - 在途预占 8 = 4 台；申请给 DM-202612-002 配货 6 台 -> 直接草稿阶段拦截
        s_dedup_3 = f"{test_prefix}-sales-reserve-over"
        created_sessions.append(("sales", s_dedup_3))
        st, sa_over = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=s_dedup_3,
            message="帮我给企业大客户部 DM-202612-002 配货 6 台 SKU-NB-002",
            chat_mode="action",
        )
        assert st == 200 and sa_over["action_draft"] is None, f"在途预占防超卖未在草稿阶段拦截：{sa_over}"
        assert "预占" in sa_over["content"] and "4" in sa_over["content"], (
            f"在途预占超卖提示不够清晰：{sa_over['content']}"
        )

        # 撤销配货防重测试草稿
        st, _ = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{t_sa1}/cancel",
            token=tokens["sales"],
        )
        assert st == 200

        # 4.5 sales 请假日期重叠防重拦截
        lv_dedup_1 = f"{test_prefix}-sales-leave-dedup-1"
        created_sessions.append(("sales", lv_dedup_1))
        st, lv1 = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=lv_dedup_1,
            message="帮我发起请假申请单：2026-12-28 至 2026-12-29 请带薪年假 2 天，处理个人事务",
            chat_mode="action",
        )
        assert st == 200 and lv1["action_draft"] is not None, f"首次请假草稿失败：{lv1}"
        t_lv1 = lv1["action_draft"]["ticket_no"]
        assert lv1["action_draft"]["approver_role"] == "系统管理员"
        generated_tickets_approvers.append((t_lv1, lv1["action_draft"]["approver_role"]))

        lv_dedup_2 = f"{test_prefix}-sales-leave-dedup-2"
        created_sessions.append(("sales", lv_dedup_2))
        st, lv_dup = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=lv_dedup_2,
            message="帮我申请 2026-12-29 至 2026-12-30 的事假 2 天，家里有事",
            chat_mode="action",
        )
        assert st == 200 and lv_dup["action_draft"] is None and t_lv1 in lv_dup["content"], (
            f"重叠日期请假未拦截：{lv_dup}"
        )

        # 撤销请假防重测试草稿
        st, _ = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{t_lv1}/cancel",
            token=tokens["sales"],
        )
        assert st == 200
        print(
            "  [PASS] 同 SKU 在途防重、一键缺货自动去重、方案 B 主动备货与超 200 台拦截、"
            "同需求防重、在途预占防超卖、请假日期重叠防重全部通过，审批人 100% 为「系统管理员」"
        )

        # ====================================================================
        # [5/7] 采购补货批准 -> 真实加库存 + 采购成本入账 + AI 重查
        # ====================================================================
        print("\n--- [5/7] 采购补货批准 -> 真实加库存 + 采购成本入账 + AI 重查 ---")
        st, fin_before_po = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens["admin"])
        assert st == 200
        init_po_cost = float(fin_before_po["total_procurement_cost"])

        restock_sid = f"{test_prefix}-buyer-restock-exec"
        created_sessions.append(("buyer", restock_sid))
        st, rs_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=restock_sid,
            message="请帮我发起一张采购补货申请单，给 SKU-NB-002 星云 Air 13 补货 8 台",
            chat_mode="auto",
        )
        assert st == 200 and rs_sse["action_draft"] is not None, f"发起补货单失败：{rs_sse}"
        rs_draft = rs_sse["action_draft"]
        rs_ticket_no = rs_draft["ticket_no"]
        assert rs_draft["approver_role"] == "系统管理员"
        generated_tickets_approvers.append((rs_ticket_no, rs_draft["approver_role"]))
        expected_po_delta = round(8 * nb002_purchase_price, 2)
        assert round(float(rs_draft["payload"]["estimated_total_cost"]), 2) == expected_po_delta

        # 确认 -> 管理员批准
        st, rs_conf = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{rs_ticket_no}/confirm",
            token=tokens["buyer"],
        )
        assert st == 200 and rs_conf["status"] == "pending_approval"

        st, rs_app = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{rs_ticket_no}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "V2.0 验收批准补货入库"},
        )
        assert st == 200 and rs_app["status"] == "approved", f"批准补货失败：{st} {rs_app}"
        expected_stock_after_po = initial_nb002_stock + 8
        assert _query_sku_stock("SKU-NB-002") == expected_stock_after_po

        po_list = (rs_app.get("execution_result") or {}).get("created_purchase_orders") or []
        assert len(po_list) == 1
        created_po_no = po_list[0]["po_no"]
        created_po_nos.append(created_po_no)

        po_db_row = _query_row_by_key("purchase_orders", "po_no", created_po_no)
        assert po_db_row is not None and int(po_db_row["qty"]) == 8
        assert round(float(po_db_row["total_cost"]), 2) == expected_po_delta

        st, fin_after_po = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens["admin"])
        assert st == 200
        assert round(float(fin_after_po["total_procurement_cost"]) - init_po_cost, 2) == expected_po_delta, (
            f"采购支出增量不精确：before={init_po_cost}, after={fin_after_po['total_procurement_cost']}, expected_delta={expected_po_delta}"
        )

        # AI 对话立即重查 SKU-NB-002 最新库存
        recheck_po_sid = f"{test_prefix}-buyer-recheck-stock"
        created_sessions.append(("buyer", recheck_po_sid))
        st, recheck_po_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=recheck_po_sid,
            message="星云 Air 13（SKU-NB-002）现在库存是多少？",
            chat_mode="auto",
        )
        assert st == 200 and recheck_po_sse["done"]
        assert (recheck_po_sse.get("sql_result") or {}).get("status") == "success"
        assert _contains_number(recheck_po_sse["content"], expected_stock_after_po), (
            f"AI 重查库存未返回新值 {expected_stock_after_po}：{recheck_po_sse['content']}"
        )
        print(
            f"  [PASS] 补货单 {rs_ticket_no} 批准生效：SKU-NB-002 库存 {initial_nb002_stock} -> {expected_stock_after_po}，"
            f"新增入库单 {created_po_no}（+{expected_po_delta:,.2f} 元），AI 重查精准命中"
        )

        # ====================================================================
        # [6/7] 销售配货批准 -> 真实扣库存 + 利润实时入账 + 响应脱敏 + AI 重查（核心）
        # ====================================================================
        print("\n--- [6/7] 销售配货批准 -> 真实扣库存 + 利润实时入账 + 响应脱敏 + AI 重查 ---")
        st, fin_before_sale = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens["admin"])
        assert st == 200
        init_gross_profit = float(fin_before_sale["total_gross_profit"])

        alloc_sid = f"{test_prefix}-sales-alloc-exec"
        created_sessions.append(("sales", alloc_sid))
        st, al_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=alloc_sid,
            message="帮我发起一张销售配货申请单，给华东大区高优先级需求 DM-202612-001 配货 8 台 SKU-NB-002",
            chat_mode="auto",
        )
        assert st == 200 and al_sse["action_draft"] is not None, f"发起销售配货草稿失败：{al_sse}"
        al_draft = al_sse["action_draft"]
        al_ticket_no = al_draft["ticket_no"]
        assert al_draft["approver_role"] == "系统管理员"
        generated_tickets_approvers.append((al_ticket_no, al_draft["approver_role"]))

        st, al_conf = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{al_ticket_no}/confirm",
            token=tokens["sales"],
        )
        assert st == 200 and al_conf["status"] == "pending_approval"

        st, al_app = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{al_ticket_no}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "V2.0 验收批准华东大区配货并入账利润"},
        )
        assert st == 200 and al_app["status"] == "approved", f"批准销售配货失败：{st} {al_app}"

        # 校验库存精确 -8、需求状态更新、sales_orders 新增 1 条
        expected_stock_after_sale = expected_stock_after_po - 8
        assert _query_sku_stock("SKU-NB-002") == expected_stock_after_sale
        ful_qty, rd_status = _query_demand_state("DM-202612-001")
        assert ful_qty == 8 and rd_status == "partial", f"需求状态不符：({ful_qty}, {rd_status})"

        admin_exec = al_app.get("execution_result") or {}
        new_orders = admin_exec.get("created_orders") or []
        assert len(new_orders) == 1
        created_order_no = new_orders[0]["order_no"]
        created_order_nos.append(created_order_no)

        expected_sale_rev = round(8 * dm001_quoted_price, 2)
        expected_sale_cost = round(8 * nb002_purchase_price, 2)
        expected_gp_delta = round(8 * (dm001_quoted_price - nb002_purchase_price), 2)

        so_row = _query_row_by_key("sales_orders", "order_no", created_order_no)
        assert so_row is not None and so_row["status"] == "completed" and int(so_row["qty"]) == 8
        assert round(float(so_row["total_revenue"]), 2) == expected_sale_rev

        # 校验 profit_records 实时新增 1 条且毛利精确等于 8 * (sale - purchase)
        pr_row = _query_row_by_key("profit_records", "order_no", created_order_no)
        assert pr_row is not None, f"未在 profit_records 中找到新增毛利流水：{created_order_no}"
        assert round(float(pr_row["cost_unit_price"]), 2) == nb002_purchase_price
        assert round(float(pr_row["sale_unit_price"]), 2) == dm001_quoted_price
        assert round(float(pr_row["total_cost"]), 2) == expected_sale_cost
        assert round(float(pr_row["total_revenue"]), 2) == expected_sale_rev
        assert round(float(pr_row["gross_profit"]), 2) == expected_gp_delta

        # 校验 /api/v1/finance/summary 的 total_gross_profit 精确增加 expected_gp_delta
        st, fin_after_sale = http_json("GET", f"{base}/api/v1/finance/summary", token=tokens["admin"])
        assert st == 200
        new_total_gross_profit = round(float(fin_after_sale["total_gross_profit"]), 2)
        assert round(new_total_gross_profit - init_gross_profit, 2) == expected_gp_delta, (
            f"财务总毛利增量不精确：before={init_gross_profit}, after={new_total_gross_profit}, expected={expected_gp_delta}"
        )

        # 校验 admin 查该工单完整可见利润明细，而 sales 查详情和列表均 100% 脱敏零泄露
        assert round(float(admin_exec.get("total_gross_profit") or 0), 2) == expected_gp_delta
        assert len(admin_exec.get("profit_records") or []) == 1

        st, sales_detail = http_json(
            "GET",
            f"{base}/api/v1/workflows/tickets/{al_ticket_no}",
            token=tokens["sales"],
        )
        assert st == 200
        sales_detail_str = json.dumps(sales_detail, ensure_ascii=False)
        for forbidden_key in (
            "cost_unit_price",
            "purchase_unit_price",
            "total_cost",
            "gross_profit",
            "total_gross_profit",
            "profit_margin",
            "blended_profit_margin",
            "profit_record_id",
            "profit_records",
        ):
            assert forbidden_key not in sales_detail_str, (
                f"严重脱敏泄露！sales 查看工单详情中出现敏感字段 {forbidden_key!r}：{sales_detail_str}"
            )
        assert str(int(expected_gp_delta)) not in sales_detail_str, (
            f"严重脱敏泄露！sales 查看工单详情中出现毛利数字：{sales_detail_str}"
        )
        assert created_order_no in sales_detail_str

        st, sales_list = http_json("GET", f"{base}/api/v1/workflows/tickets", token=tokens["sales"])
        assert st == 200
        sales_list_str = json.dumps(sales_list, ensure_ascii=False)
        for forbidden_key in ("cost_unit_price", "total_cost", "gross_profit", "profit_margin", "profit_record_id"):
            assert forbidden_key not in sales_list_str, (
                f"严重脱敏泄露！sales 工单列表出现敏感字段 {forbidden_key!r}"
            )

        # admin 立即通过 AI 对话同时查询星云 Air 13 库存与公司累计已实现总毛利
        admin_recheck_sid = f"{test_prefix}-admin-recheck-profit"
        created_sessions.append(("admin", admin_recheck_sid))
        st, admin_sse = http_sse_chat(
            base,
            token=tokens["admin"],
            session_id=admin_recheck_sid,
            message="目前星云 Air 13 的库存和公司累计已实现总毛利分别是多少？",
            chat_mode="auto",
        )
        assert st == 200 and admin_sse["done"], f"admin 重查库存与总毛利失败：{admin_sse}"
        assert (admin_sse.get("sql_result") or {}).get("status") == "success", (
            f"admin 重查 SQL 未成功：{admin_sse}"
        )
        assert _contains_number(admin_sse["content"], expected_stock_after_sale), (
            f"admin 回答未包含最新库存 {expected_stock_after_sale}：{admin_sse['content']}"
        )
        assert _contains_number(admin_sse["content"], new_total_gross_profit), (
            f"admin 回答未包含最新公司累计已实现总毛利 {new_total_gross_profit}：{admin_sse['content']}"
        )
        print(
            f"  [PASS] 配货单 {al_ticket_no} 批准生效：库存 {expected_stock_after_po} -> {expected_stock_after_sale}，"
            f"新增订单 {created_order_no}（收入 {expected_sale_rev:,.2f}），实时毛利入账 +{expected_gp_delta:,.2f} 元，"
            f"sales 出参 100% 脱敏，admin AI 重查精确命中最新库存与总毛利 {new_total_gross_profit:,.2f}"
        )

        # ====================================================================
        # [7/7] 请假批准闭环 + 全程审批人统一校验
        # ====================================================================
        print("\n--- [7/7] 请假批准闭环 + 清理恢复基线与零残留二次核验 ---")
        leave_sid = f"{test_prefix}-sales-leave-exec"
        created_sessions.append(("sales", leave_sid))
        st, lv_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=leave_sid,
            message="帮我发起请假申请单：2026-12-28 至 2026-12-29 请带薪年假 2 天，处理个人家庭事务",
            chat_mode="auto",
        )
        assert st == 200 and lv_sse["action_draft"] is not None, f"发起请假草稿失败：{lv_sse}"
        lv_ticket_no = lv_sse["action_draft"]["ticket_no"]
        assert lv_sse["action_draft"]["approver_role"] == "系统管理员"
        generated_tickets_approvers.append((lv_ticket_no, lv_sse["action_draft"]["approver_role"]))

        st, lv_conf = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{lv_ticket_no}/confirm",
            token=tokens["sales"],
        )
        assert st == 200 and lv_conf["status"] == "pending_approval"

        st, lv_app = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{lv_ticket_no}/review",
            token=tokens["admin"],
            body={"decision": "approve", "comment": "同意年假申请"},
        )
        assert st == 200 and lv_app["status"] == "approved" and lv_app["approver_role"] == "系统管理员"

        # 汇总校验所有生成工单的 approver_role 100% 等于「系统管理员」
        assert all(role == "系统管理员" for _, role in generated_tickets_approvers), (
            f"存在非「系统管理员」审批人：{generated_tickets_approvers}"
        )
        print(
            f"  [PASS] 请假审批闭环通过（{lv_ticket_no}），本轮生成的 {len(generated_tickets_approvers)} 张工单 "
            "approver_role 100% 为「系统管理员」"
        )

    finally:
        print("\n--- 执行测试增量彻底清理与数据库基线精准恢复 ---")
        # 1. 按外键顺序删除新增的 profit_records / sales_orders / purchase_orders，并恢复库存与需求基线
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
                for dno, dinfo in baseline["demands"].items():
                    cur.execute(
                        "UPDATE regional_demands SET fulfilled_qty = %s, status = %s WHERE demand_no = %s",
                        (dinfo["fulfilled_qty"], dinfo["status"], dno),
                    )
            wf_conn.commit()
            print(
                f"  [清理] 已删除测试利润/销售单 {len(created_order_nos)} 笔、采购入库单 {len(created_po_nos)} 笔，"
                "并恢复商品库存与地区需求基线"
            )
        except Exception as exc:
            wf_conn.rollback()
            print(f"  [清理异常] 恢复业务库失败：{exc}")
            raise
        finally:
            wf_conn.close()

        # 2. 删除本次测试产生的全部审批工单
        del_tickets = delete_tickets_by_session_prefix(test_prefix)
        print(f"  [清理] 已删除测试审批工单 {del_tickets} 条")

        # 3. 删除本次测试产生的全部审计日志
        audit_conn = get_audit_mysql_connection(autocommit=True)
        try:
            with audit_conn.cursor() as cur:
                del_audits = cur.execute(
                    "DELETE FROM audit_logs WHERE id > %s",
                    (baseline["max_audit_id"],),
                )
            print(f"  [清理] 已删除测试审计日志 {del_audits} 条")
        finally:
            audit_conn.close()

        # 4. 清理本次测试创建的 Redis 会话
        cleaned_sessions = 0
        for uname, sid in created_sessions:
            tok = tokens.get(uname)
            if not tok:
                continue
            st, _ = http_json("DELETE", f"{base}/api/v1/chat/sessions/{sid}", token=tok)
            if st == 200:
                cleaned_sessions += 1
        print(f"  [清理] 已清理测试 Redis 会话 {cleaned_sessions} 个")

    # 二次核验零残留
    after = _snapshot_db_baseline()
    assert after["products"] == baseline["products"], "二次核验失败：商品库存未精确恢复！"
    assert after["demands"] == baseline["demands"], "二次核验失败：地区需求未精确恢复！"
    assert after["po_count"] == baseline["po_count"], "二次核验失败：purchase_orders 行数有残留！"
    assert after["so_count"] == baseline["so_count"], "二次核验失败：sales_orders 行数有残留！"
    assert after["pr_count"] == baseline["pr_count"], "二次核验失败：profit_records 行数有残留！"
    assert after["ticket_count"] == baseline["ticket_count"], "二次核验失败：approval_tickets 行数有残留！"
    print(
        "\n=== V2.0 纯后端全链路 7 项铁血真机验收全部通过！数据库、财务账目与 Redis 会话二次核验零残留 ==="
    )


if __name__ == "__main__":
    main()
