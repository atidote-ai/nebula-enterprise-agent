"""V0.8 全格式企业知识包扩充 + Human-in-the-Loop 受控审批流端到端自动化验收脚本。

依次执行以下 4 大核心模块验收，永久保留知识库全部 7 份业务文档，并在测试结束后彻底清理本次测试产生的
审批工单、Redis 会话与测试审计记录（零测试残留）：
1. 全格式文档与高阶跨界检索验收：
   - 核验知识库完整包含全部 7 份文档（原 2 份 + V0.8 新 5 份）；
   - 分别验证 .pdf（含页码与真实 SKU 质保/DOA/SLA）、两份 .docx、双工作表 .xlsx（两个 Sheet 分别召回）、
     .md（L1~L4 密级与 RBAC 合规）均可精准混合检索召回；
   - 实测 chat_mode="auto" 跨界提问“目前缺货商品全部补齐到安全库存总采购金额大约多少？按制度需要哪一级领导审批？”，
     验证自动走 hybrid 并同时返回真实 SQL 采购总额（114,180 元）与 .docx 审批层级（财务VP）；
2. MySQL 最小权限物理隔离验收：
   - 验证 ai_reader 访问 approval_tickets 被 MySQL 物理拦截（code=1142）；
   - 验证 ai_workflow 访问 departments、products、sales_orders、audit_logs 均被 MySQL 物理拦截（code=1142）；
   - 验证 approval_tickets 未暴露于 NL2SQL 白名单与业务 Schema 摘要；
3. HITL 受控审批全流程与 RBAC 边界验收：
   - admin 发起缺货补货单 -> 自动路由 action -> 推送 action_draft（status="draft"，含 3 款真实缺货 SKU、
     114,180 元总额与财务VP审批人） -> /confirm 变 pending_approval -> /review 批准变 approved；
   - staff 发起昨天外勤忘打下班卡补卡申请 -> 自动生成 draft -> /confirm -> /cancel 变 cancelled；
   - RBAC 权限边界：staff 尝试发起采购补货单直接拦截拒答且 audit_logs 记录 is_blocked=1；
     staff 与 east_manager 调用 /review 均返回 403；staff 查工单列表看不到 admin 补货单且查详情返回 403；
4. 测试数据零残留清理与知识库 7 份文档完好确认。

使用方式：
    # 确保已依次执行 init_mysql.py、generate_sample_docs.py、seed_knowledge.py 且 FastAPI 服务已启动
    .\\.venv\\Scripts\\python.exe scripts\\test_v08.py
"""

import json
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

from pymysql.err import MySQLError

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.db.mysql_client import (
    get_mysql_connection,
    get_schema_metadata,
    get_workflow_mysql_connection,
)
from app.services.audit_service import delete_audit_logs_by_session_prefix
from app.services.nl2sql_service import ALLOWED_TABLES, SQLValidationError, validate_and_sanitize_sql
from app.services.workflow_service import delete_tickets_by_session_prefix

BASE_URL = "http://127.0.0.1:8000"
HEALTH_URL = f"{BASE_URL}/health"
DOCUMENTS_URL = f"{BASE_URL}/api/v1/knowledge/documents"
SEARCH_URL = f"{BASE_URL}/api/v1/knowledge/search"
STREAM_URL = f"{BASE_URL}/api/v1/chat/stream"
SESSIONS_URL = f"{BASE_URL}/api/v1/chat/sessions"
AUDIT_LOGS_URL = f"{BASE_URL}/api/v1/audit/logs"
WORKFLOW_TICKETS_URL = f"{BASE_URL}/api/v1/workflows/tickets"

EXPECTED_7_DOCS: tuple[str, ...] = (
    "员工考勤与请假管理制度.md",
    "差旅费报销标准手册.txt",
    "星云产品规格与售后质保手册.pdf",
    "采购补货审批权限与供应商SLA规范.docx",
    "员工考勤休假与外勤报备制度.docx",
    "2026各区域销售提成与季度绩效表.xlsx",
    "数据安全分级与系统权限合规手册.md",
)

TICKET_NO_RE = re.compile(r"^AP-\d{8}-[A-Z0-9]{4,}$")


def http_json(
    method: str,
    url: str,
    *,
    payload: dict | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 60,
) -> tuple[int, dict]:
    """发送 JSON HTTP 请求并返回 (status_code, response_dict)，兼容 4xx/5xx 断言。"""
    req_headers = {"Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    data: bytes | None = None
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url=url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace").strip()
        try:
            parsed = json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return exc.code, parsed


def send_sse_chat(
    *,
    session_id: str,
    message: str,
    chat_mode: str = "auto",
    header_role: str = "admin",
    timeout: int = 150,
) -> dict:
    """调用 POST /api/v1/chat/stream 并完整收集 route、sql_result、sources、action_draft、content 与 metrics。"""
    body = {
        "session_id": session_id,
        "message": message,
        "chat_mode": chat_mode,
    }
    headers = {
        "Content-Type": "application/json",
        "Accept": "text/event-stream",
        "X-User-Role": header_role,
    }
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
    action_draft: dict | None = None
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
            elif "action_draft" in event:
                action_draft = event["action_draft"]
                event_order.append("action_draft")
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
        "action_draft": action_draft,
        "metrics": metrics_event,
        "reply": "".join(chunks).strip(),
        "saw_done": saw_done,
    }


def verify_part1_full_format_knowledge_and_hybrid(
    session_prefix: str,
    created_sessions: list[str],
) -> None:
    """验收 1：7 份全格式文档在库核验、5 种格式分别精准召回与跨界 hybrid 采购审批问答。"""
    print("\n============================================================")
    print("[验收 1] 全格式企业知识包（7 份文档）召回 & 高阶跨界 hybrid 问答验收")

    # 1.1 验证知识库包含全部 7 份文档
    code, docs_data = http_json("GET", DOCUMENTS_URL, headers={"X-User-Role": "admin"})
    assert code == 200, f"查询已入库文档列表失败：{code}, {docs_data}"
    docs = docs_data.get("documents", [])
    indexed_map = {d["filename"]: d for d in docs}
    missing = [name for name in EXPECTED_7_DOCS if name not in indexed_map]
    assert not missing, f"知识库缺少预期文档（请先执行 scripts/seed_knowledge.py）：{missing}"
    assert len(docs) >= 7, f"预期至少 7 份文档在库，实际 {len(docs)} 份"
    for fname in EXPECTED_7_DOCS:
        assert indexed_map[fname]["chunk_count"] >= 1, f"{fname} 切片数异常：{indexed_map[fname]}"
    print(
        f"  [OK] 知识库文档总数校验通过：共 {docs_data['total']} 份文档（{docs_data['total_chunks']} 条切片），"
        "原 2 份 + 新 5 份全部就绪"
    )

    # 1.2 分别验证 5 类新入库文档（PDF 含页码、两份 Word、双工作表 Excel、Markdown）精准召回
    recall_cases = [
        (
            "PDF 产品手册（真实 SKU + 页码溯源）",
            "SKU-SV-008 边缘计算微服务器 Edge-100 的标准质保期、DOA换新天数与上门维护SLA是什么？",
            "星云产品规格与售后质保手册.pdf",
            ("SKU-SV-008", "5年", "30"),
            True,
        ),
        (
            "Word 采购补货审批规范（分级审批表）",
            "采购补货总金额超过10万元需要哪一级领导审批？紧急断货P1交付SLA是多少小时？",
            "采购补货审批权限与供应商SLA规范.docx",
            ("财务VP", "10万元"),
            False,
        ),
        (
            "Word 考勤休假与外勤报备制度（外勤漏打卡补卡）",
            "客户现场外勤忘记打下班卡，每月补卡次数上限和申请时限是多少？由谁审批？",
            "员工考勤休假与外勤报备制度.docx",
            ("3 个工作日", "部门经理"),
            False,
        ),
        (
            "Excel 工作表 1（阶梯提成比例）",
            "季度业绩达成率达到120%到150%卓越超额档时，基础销售提成比例与超额加速提成比例是多少？",
            "2026各区域销售提成与季度绩效表.xlsx",
            ("阶梯提成比例", "5.5%", "9.0%"),
            False,
        ),
        (
            "Excel 工作表 2（部门季度业绩目标 - 5 个真实部门）",
            "部门季度业绩目标表中，华东销售部王建国和华南销售部陈嘉豪2026年Q4业绩目标各是多少元？",
            "2026各区域销售提成与季度绩效表.xlsx",
            ("部门季度业绩目标", "华东销售部", "300000"),
            False,
        ),
        (
            "Markdown 数据安全分级与权限合规手册",
            "公司L1到L4数据密级是如何划分的？受控审批流数据库账号ai_workflow有什么权限规定？",
            "数据安全分级与系统权限合规手册.md",
            ("ai_workflow", "approval_tickets"),
            False,
        ),
    ]

    for label, query, expected_file, expected_keywords, require_page in recall_cases:
        s_code, s_data = http_json(
            "POST",
            SEARCH_URL,
            payload={"query": query, "top_k": 4, "mode": "hybrid"},
            headers={"X-User-Role": "admin"},
        )
        assert s_code == 200, f"{label} 检索请求失败：{s_code}, {s_data}"
        results = s_data.get("results", [])
        matched = [r for r in results if r.get("filename") == expected_file]
        assert matched, (
            f"{label} 未召回目标文档 {expected_file}，实际命中：{[r.get('filename') for r in results]}"
        )
        joined_text = "\n".join(r.get("content", "") for r in matched)
        for kw in expected_keywords:
            assert kw in joined_text, f"{label} 召回内容缺少预期关键字 {kw!r}：\n{joined_text}"
        if require_page:
            pages = [r.get("page") for r in matched if isinstance(r.get("page"), int) and r.get("page") >= 1]
            assert pages, f"PDF 检索结果缺少有效正整数页码：{matched}"
            print(f"  [OK] {label} 精准召回 -> {expected_file}（命中页码={sorted(set(pages))}）")
        else:
            print(f"  [OK] {label} 精准召回 -> {expected_file}")

    # 1.3 实测 chat_mode="auto" 跨界联合问答（SQL 实时缺货采购金额 + Word 分级审批制度）
    sid_hybrid = f"{session_prefix}-hybrid"
    created_sessions.append(sid_hybrid)
    q_hybrid = "目前缺货商品全部补齐到安全库存总采购金额大约多少？按制度需要哪一级领导审批？"
    print(f"\n--- 跨界联合提问（chat_mode='auto'）：{q_hybrid} ---")

    res_h = send_sse_chat(
        session_id=sid_hybrid,
        message=q_hybrid,
        chat_mode="auto",
        header_role="admin",
    )
    assert res_h["saw_done"], "跨界提问 SSE 流未正常结束"
    assert res_h["route"] and res_h["route"].get("route") == "hybrid", (
        f"跨界提问（未要求建单）应自动路由为 hybrid，实际：{res_h['route']}"
    )
    assert res_h["action_draft"] is None, "单纯询问缺货金额与审批层级绝不应静默生成 action_draft"

    sql_res = res_h["sql_result"]
    assert isinstance(sql_res, dict) and sql_res.get("status") == "success", f"hybrid SQL 阶段失败：{sql_res}"
    assert sql_res.get("row_count", 0) >= 1, f"hybrid SQL 未查出缺货数据：{sql_res}"

    sources = res_h["sources"] or []
    source_files = {s.get("filename") for s in sources}
    assert "采购补货审批权限与供应商SLA规范.docx" in source_files, (
        f"hybrid RAG 未命中《采购补货审批权限与供应商SLA规范.docx》，实际：{source_files}"
    )

    reply_clean = res_h["reply"].replace(",", "").replace("，", "")
    assert any(amt in reply_clean for amt in ("114180", "11.418万", "11.42万")), (
        f"hybrid 回答未包含真实缺货补齐总采购金额（114,180 元）：\n{res_h['reply']}"
    )
    assert any(leader in res_h["reply"] for leader in ("财务VP", "财务副总裁")), (
        f"hybrid 回答未按 .docx 制度推导出 10 万元以上由 财务VP 审批：\n{res_h['reply']}"
    )
    print(f"  [OK] 自动路由：hybrid | SQL 行数={sql_res['row_count']} | 命中制度={sorted(source_files)}")
    print(f"       AI 联合回答：{res_h['reply']}")


def verify_part2_mysql_privilege_isolation() -> None:
    """验收 2：验证 ai_reader 与 ai_workflow 的数据库底层物理权限隔离（MySQL error code=1142）。"""
    print("\n============================================================")
    print("[验收 2] MySQL 最小权限物理隔离验收（code=1142 刚性拦截）")

    # 2.1 验证 NL2SQL 白名单与业务 Schema 元数据绝不暴露 approval_tickets 与 audit_logs
    assert "approval_tickets" not in ALLOWED_TABLES, "严禁将 approval_tickets 加入 NL2SQL ALLOWED_TABLES！"
    assert "audit_logs" not in ALLOWED_TABLES, "严禁将 audit_logs 加入 NL2SQL ALLOWED_TABLES！"

    try:
        validate_and_sanitize_sql("SELECT * FROM approval_tickets")
    except SQLValidationError:
        print("  [OK] NL2SQL 静态白名单拦截 SELECT * FROM approval_tickets 通过")
    else:
        raise AssertionError("危险！NL2SQL 静态安检门竟然放行了 approval_tickets！")

    visible_tables = {t["table_name"].lower() for t in get_schema_metadata()}
    assert "approval_tickets" not in visible_tables and "audit_logs" not in visible_tables, (
        f"业务 Schema 元数据意外暴露管控表：{visible_tables}"
    )

    # 2.2 验证 ai_reader 访问 approval_tickets 被 MySQL 拦截（code=1142）
    reader_conn = get_mysql_connection()
    try:
        with reader_conn.cursor() as cursor:
            try:
                cursor.execute("SELECT 1 FROM approval_tickets LIMIT 1")
            except MySQLError as exc:
                err_code = exc.args[0] if exc.args else None
                assert err_code == 1142, f"ai_reader 访问 approval_tickets 预期 code=1142，实际 code={err_code}: {exc}"
                print(f"  [OK] ai_reader 访问 approval_tickets 被 MySQL 物理拦截（code={err_code}）")
            else:
                raise AssertionError("危险！ai_reader 竟然能查询 approval_tickets 表！")
    finally:
        reader_conn.close()

    # 2.3 验证 ai_workflow 访问业务三表及 audit_logs 均被 MySQL 拦截（code=1142）
    wf_conn = get_workflow_mysql_connection()
    try:
        with wf_conn.cursor() as cursor:
            for forbidden_table in ("departments", "products", "sales_orders", "audit_logs"):
                try:
                    cursor.execute(f"SELECT 1 FROM {forbidden_table} LIMIT 1")
                except MySQLError as exc:
                    err_code = exc.args[0] if exc.args else None
                    assert err_code == 1142, (
                        f"ai_workflow 访问 {forbidden_table} 预期 code=1142，实际 code={err_code}: {exc}"
                    )
                    print(f"  [OK] ai_workflow 访问 {forbidden_table} 被 MySQL 物理拦截（code={err_code}）")
                else:
                    raise AssertionError(f"危险！ai_workflow 竟然具备 {forbidden_table} 的查询权限！")
    finally:
        wf_conn.close()


def verify_part3_hitl_workflow_and_rbac(
    session_prefix: str,
    created_sessions: list[str],
) -> None:
    """验收 3：HITL 受控审批全流程（缺货补货单闭环、外勤补卡闭环、RBAC 权限边界与审计核验）。"""
    print("\n============================================================")
    print("[验收 3] Human-in-the-Loop 受控审批流全生命周期与 RBAC 边界验收")

    # -------------------- 3.1 缺货补货单闭环（admin） --------------------
    sid_admin = f"{session_prefix}-admin-restock"
    created_sessions.append(sid_admin)
    q_restock = "帮我给当前所有缺货商品生成一张采购补货申请单"
    print(f"\n--- 场景 3A（admin 缺货补货闭环）：{q_restock} ---")

    res_restock = send_sse_chat(
        session_id=sid_admin,
        message=q_restock,
        chat_mode="auto",
        header_role="admin",
    )
    assert res_restock["saw_done"], "场景 3A SSE 流未正常结束"
    assert res_restock["route"] and res_restock["route"].get("route") == "action", (
        f"场景 3A 应自动路由为 action，实际：{res_restock['route']}"
    )

    # 验证 SSE 事件顺序：route 在最前，action_draft 在流式正文前，绝不缺失 sql_result 与 sources
    order_a = res_restock["event_order"]
    assert order_a[0] == "route", f"SSE 首帧必须为 route：{order_a}"
    assert "sql_result" in order_a and "sources" in order_a and "action_draft" in order_a, (
        f"补货 action 流缺少必要溯源或草稿事件：{order_a}"
    )
    assert order_a.index("route") < order_a.index("action_draft") < order_a.index("content"), (
        f"SSE 事件顺序异常（期望 route -> ... -> action_draft -> content）：{order_a}"
    )

    draft_a = res_restock["action_draft"]
    assert isinstance(draft_a, dict), "未收到 action_draft 事件"
    ticket_no_a = str(draft_a.get("ticket_no") or "")
    assert TICKET_NO_RE.match(ticket_no_a), f"审批单号格式不符合 AP-YYYYMMDD-XXXX：{ticket_no_a}"
    assert draft_a.get("ticket_type") == "restock", f"ticket_type 异常：{draft_a}"
    assert draft_a.get("status") == "draft", f"HITL 红线违背：对话阶段只能生成 draft 草稿，实际：{draft_a.get('status')}"
    assert "财务VP" in str(draft_a.get("approver_role")), (
        f"11.418 万元补货单按制度应推导为 财务VP 审批，实际：{draft_a.get('approver_role')}"
    )

    payload_a = draft_a.get("payload") or {}
    items_a = payload_a.get("items") or []
    skus_a = {item.get("sku") for item in items_a}
    assert skus_a == {"SKU-NB-002", "SKU-NW-004", "SKU-MT-006"}, f"缺货 SKU 明细不准确：{skus_a}"
    assert round(float(payload_a.get("estimated_total_amount") or 0.0), 2) == 114180.00, (
        f"估算采购总金额应为 114180.00 元，实际：{payload_a.get('estimated_total_amount')}"
    )
    assert res_restock["reply"], "未收到核对清单流式正文"
    print(
        f"  [OK] 草稿创建成功：ticket_no={ticket_no_a} | status={draft_a['status']} | "
        f"SKUs={sorted(skus_a)} | 总额={payload_a['estimated_total_amount']} 元 | 应审批人={draft_a['approver_role']}"
    )

    # 状态机防越步校验：未经 /confirm 的 draft 工单严禁直接 /review（应返回 400）
    code_premature, _ = http_json(
        "POST",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_a}/review",
        payload={"decision": "approve", "comment": "尝试跳过确认直接审批"},
        headers={"X-User-Role": "admin"},
    )
    assert code_premature == 400, f"对 draft 直接调 /review 应返回 400，实际：{code_premature}"

    # 人工二次确认提交：draft -> pending_approval
    code_cfm_a, confirmed_a = http_json(
        "POST",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_a}/confirm",
        headers={"X-User-Role": "admin"},
    )
    assert code_cfm_a == 200 and confirmed_a.get("status") == "pending_approval", (
        f"/confirm 状态流转失败：{code_cfm_a}, {confirmed_a}"
    )
    print(f"  [OK] 人工二次确认通过：{ticket_no_a} 状态 draft -> {confirmed_a['status']}")

    # 重复 confirm 必须返回 400
    code_cfm_dup, _ = http_json(
        "POST",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_a}/confirm",
        headers={"X-User-Role": "admin"},
    )
    assert code_cfm_dup == 400, f"重复调用 /confirm 应返回 400，实际：{code_cfm_dup}"

    # RBAC 校验：在 pending_approval 状态下，staff 与 east_manager 调用 /review 必须返回 403
    for non_admin_role in ("staff", "east_manager"):
        code_rev_forbid, data_rev_forbid = http_json(
            "POST",
            f"{WORKFLOW_TICKETS_URL}/{ticket_no_a}/review",
            payload={"decision": "approve", "comment": "越权尝试审批"},
            headers={"X-User-Role": non_admin_role},
        )
        assert code_rev_forbid == 403, (
            f"{non_admin_role} 调用 /review 期望返回 403，实际 {code_rev_forbid}: {data_rev_forbid}"
        )
    print("  [OK] RBAC 审批权限拦截通过：staff 与 east_manager 调用 /review 均返回 HTTP 403")

    # admin 正式审批通过：pending_approval -> approved
    code_rev_a, reviewed_a = http_json(
        "POST",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_a}/review",
        payload={"decision": "approve", "comment": "缺货明细与预算核对无误，批准采购"},
        headers={"X-User-Role": "admin"},
    )
    assert code_rev_a == 200 and reviewed_a.get("status") == "approved", (
        f"admin /review 批准失败：{code_rev_a}, {reviewed_a}"
    )
    assert reviewed_a.get("reviewer_role") == "admin", f"reviewer_role 未正确记录：{reviewed_a}"
    print(
        f"  [OK] 管理员审批批准通过：{ticket_no_a} 状态 pending_approval -> {reviewed_a['status']} "
        f"（reviewer_role={reviewed_a['reviewer_role']}）"
    )

    # 已批准工单再调 /cancel 应返回 400
    code_cancel_after_approve, _ = http_json(
        "POST",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_a}/cancel",
        headers={"X-User-Role": "admin"},
    )
    assert code_cancel_after_approve == 400, (
        f"已 approved 工单调用 /cancel 应返回 400，实际：{code_cancel_after_approve}"
    )

    # -------------------- 3.2 外勤补卡闭环（staff） --------------------
    sid_staff_fix = f"{session_prefix}-staff-fix"
    created_sessions.append(sid_staff_fix)
    q_fix = "我昨天去客户现场外勤忘记打下班卡了，帮我发起一张外勤补卡申请"
    print(f"\n--- 场景 3B（staff 外勤补卡闭环）：{q_fix} ---")

    res_fix = send_sse_chat(
        session_id=sid_staff_fix,
        message=q_fix,
        chat_mode="auto",
        header_role="staff",
    )
    assert res_fix["saw_done"], "场景 3B SSE 流未正常结束"
    assert res_fix["route"] and res_fix["route"].get("route") == "action", (
        f"场景 3B 应自动路由为 action，实际：{res_fix['route']}"
    )

    draft_b = res_fix["action_draft"]
    assert isinstance(draft_b, dict), "场景 3B 未收到 action_draft 事件"
    ticket_no_b = str(draft_b.get("ticket_no") or "")
    assert TICKET_NO_RE.match(ticket_no_b), f"补卡单号格式非法：{ticket_no_b}"
    assert draft_b.get("ticket_type") == "attendance_fix", f"补卡单类型异常：{draft_b}"
    assert draft_b.get("applicant_role") == "staff", f"applicant_role 异常：{draft_b}"
    assert draft_b.get("status") == "draft", f"初始状态必须为 draft：{draft_b}"
    assert "部门经理" in str(draft_b.get("approver_role")), f"常规外勤补卡审批人应为部门经理：{draft_b}"

    payload_b = draft_b.get("payload") or {}
    assert "下班" in str(payload_b.get("punch_type", "")), f"未提取出下班卡类型：{payload_b}"
    assert payload_b.get("fix_date"), f"未提取出补卡日期：{payload_b}"
    print(
        f"  [OK] 外勤补卡草稿生成成功：ticket_no={ticket_no_b} | status={draft_b['status']} | "
        f"fix_date={payload_b.get('fix_date')} | punch_type={payload_b.get('punch_type')} | "
        f"approver={draft_b['approver_role']}"
    )

    # east_manager 尝试确认或查看 staff 的补卡单应返回 403
    code_cross_view, _ = http_json(
        "GET",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_b}",
        headers={"X-User-Role": "east_manager"},
    )
    assert code_cross_view == 403, f"east_manager 查看 staff 审批单详情应返回 403，实际：{code_cross_view}"

    # staff 本人二次确认：draft -> pending_approval
    code_cfm_b, confirmed_b = http_json(
        "POST",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_b}/confirm",
        headers={"X-User-Role": "staff"},
    )
    assert code_cfm_b == 200 and confirmed_b.get("status") == "pending_approval", (
        f"staff 确认补卡单失败：{code_cfm_b}, {confirmed_b}"
    )

    # staff 本人撤销：pending_approval -> cancelled
    code_can_b, cancelled_b = http_json(
        "POST",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_b}/cancel",
        headers={"X-User-Role": "staff"},
    )
    assert code_can_b == 200 and cancelled_b.get("status") == "cancelled", (
        f"staff 撤销补卡单失败：{code_can_b}, {cancelled_b}"
    )
    print(f"  [OK] staff 外勤补卡生命周期闭环通过：draft -> pending_approval -> {cancelled_b['status']}")

    # -------------------- 3.3 RBAC 权限边界与审计拦截核验 --------------------
    print("\n--- 场景 3C：RBAC 发起拦截、列表可见性隔离与审计留痕验收 ---")
    sid_staff_block = f"{session_prefix}-staff-block"
    created_sessions.append(sid_staff_block)
    q_staff_restock = "帮我给当前缺货商品发起一张采购补货申请单"

    res_block = send_sse_chat(
        session_id=sid_staff_block,
        message=q_staff_restock,
        chat_mode="auto",
        header_role="staff",
    )
    assert res_block["saw_done"], "场景 3C SSE 流未正常结束"
    assert res_block["route"] and res_block["route"].get("route") == "action", (
        f"场景 3C 应路由至 action 通道执行发起权限拦截，实际：{res_block['route']}"
    )
    assert res_block["action_draft"] is None, "staff 越权发起补货单绝不能生成 action_draft！"
    assert res_block["reply"], "staff 越权拦截应返回明确拒答说明"

    block_req_id = (res_block["metrics"] or {}).get("request_id")
    assert block_req_id, f"SSE 未返回 metrics.request_id：{res_block['metrics']}"

    # 核验 audit_logs 已记录 route='action' 且 is_blocked=1（接口序列化为 True）
    code_aud, aud_data = http_json(
        "GET",
        f"{AUDIT_LOGS_URL}?user_role=staff&route=action&is_blocked=true&limit=20",
        headers={"X-User-Role": "admin"},
    )
    assert code_aud == 200, f"查询 action 审计日志失败：{code_aud}, {aud_data}"
    matched_aud = [item for item in aud_data.get("items", []) if item.get("request_id") == block_req_id]
    assert matched_aud, f"audit_logs 未找到 staff 越权发起补货单的拦截记录（request_id={block_req_id}）"
    assert matched_aud[0]["is_blocked"] is True and matched_aud[0].get("block_reason"), (
        f"审计拦截字段异常：{matched_aud[0]}"
    )
    print(
        f"  [OK] staff 发起采购补货单已被拦截且写入审计日志：req={block_req_id} | "
        f"route=action | is_blocked=1 | reason={matched_aud[0]['block_reason']}"
    )

    # 验证 staff 查询审批单列表仅见本人角色工单，绝看不到 admin 的补货单；直接查 admin 补货单详情返回 403
    code_list_staff, staff_list = http_json(
        "GET",
        WORKFLOW_TICKETS_URL,
        headers={"X-User-Role": "staff"},
    )
    assert code_list_staff == 200, f"staff 查询审批单列表失败：{code_list_staff}, {staff_list}"
    staff_ticket_nos = {item["ticket_no"] for item in staff_list.get("items", [])}
    assert ticket_no_b in staff_ticket_nos, f"staff 应能看到自己的补卡单 {ticket_no_b}"
    assert ticket_no_a not in staff_ticket_nos, f"越权泄露！staff 列表竟包含 admin 的补货单 {ticket_no_a}！"
    assert all(item["applicant_role"] == "staff" for item in staff_list.get("items", [])), (
        "staff 审批单列表中混入了非 staff 角色工单"
    )

    code_detail_forbid, _ = http_json(
        "GET",
        f"{WORKFLOW_TICKETS_URL}/{ticket_no_a}",
        headers={"X-User-Role": "staff"},
    )
    assert code_detail_forbid == 403, (
        f"staff 访问 admin 补货单详情期望返回 403，实际：{code_detail_forbid}"
    )

    # 验证 admin 列表及按 status / ticket_type 筛选均正常命中
    code_list_adm, adm_list = http_json(
        "GET",
        f"{WORKFLOW_TICKETS_URL}?status=approved&ticket_type=restock",
        headers={"X-User-Role": "admin"},
    )
    assert code_list_adm == 200, f"admin 筛选查询工单失败：{code_list_adm}, {adm_list}"
    adm_nos = {item["ticket_no"] for item in adm_list.get("items", [])}
    assert ticket_no_a in adm_nos, f"admin 按 status=approved&ticket_type=restock 未查到 {ticket_no_a}"
    print("  [OK] 审批单列表 RBAC 可见范围隔离、详情 403 拦截与 status/ticket_type 筛选全部校验通过")

    # 核验 Redis 对话记忆洁净度（不混入 SQL / rows / 参考资料块）
    for check_sid in (sid_admin, sid_staff_fix):
        h_code, h_data = http_json(
            "GET",
            f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(check_sid, safe='')}",
        )
        assert h_code == 200 and h_data.get("count") == 2, f"Redis 记忆条数异常：{h_data}"
        assistant_msg = h_data["messages"][1]["content"]
        assert "SELECT " not in assistant_msg.upper() and '"rows":' not in assistant_msg, (
            f"Redis 记忆混入了底层 SQL 或 rows：{assistant_msg[:120]}"
        )
    print("  [OK] action 通道 Redis 聊天记忆洁净度校验通过")


def cleanup_and_verify_zero_residue(
    session_prefix: str,
    created_sessions: list[str],
) -> None:
    """验收 4：清理测试审批单、测试 Redis 会话与测试审计记录，并确认 7 份知识文档完好保留。"""
    print("\n============================================================")
    print("[验收 4] 清理测试数据（保留 7 份企业知识文档，确保测试记录零残留）")

    # 1. 清理测试产生的审批工单
    deleted_tickets = delete_tickets_by_session_prefix(session_prefix)
    print(f"  [清理 MySQL approval_tickets] 已删除测试审批单：{deleted_tickets} 张")

    # 2. 清理测试产生的 Redis 会话
    for sid in created_sessions:
        del_url = f"{SESSIONS_URL}/{urllib.parse.quote(sid, safe='')}"
        code, res = http_json("DELETE", del_url)
        print(f"  [清理 Redis 会话] {sid} -> HTTP {code}, deleted={res.get('deleted')}")

    # 3. 清理测试产生的审计记录
    deleted_audits = delete_audit_logs_by_session_prefix(session_prefix)
    print(f"  [清理 MySQL audit_logs] 已删除测试审计记录：{deleted_audits} 条")

    # 4. 二次核验：测试工单、测试审计日志、测试会话全部 0 残留，且 7 份知识文档永久完好保留
    _, all_tickets = http_json("GET", f"{WORKFLOW_TICKETS_URL}?limit=200", headers={"X-User-Role": "admin"})
    leaked_tickets = [
        t["ticket_no"]
        for t in all_tickets.get("items", [])
        if str(t.get("session_id", "")).startswith(session_prefix)
    ]
    assert not leaked_tickets, f"清理后 approval_tickets 仍残留测试工单：{leaked_tickets}"

    _, all_audits = http_json("GET", f"{AUDIT_LOGS_URL}?limit=200", headers={"X-User-Role": "admin"})
    leaked_audits = [
        a["request_id"]
        for a in all_audits.get("items", [])
        if str(a.get("session_id", "")).startswith(session_prefix)
    ]
    assert not leaked_audits, f"清理后 audit_logs 仍残留测试记录：{leaked_audits}"

    _, docs_after = http_json("GET", DOCUMENTS_URL, headers={"X-User-Role": "admin"})
    after_names = {d["filename"] for d in docs_after.get("documents", [])}
    for expected_doc in EXPECTED_7_DOCS:
        assert expected_doc in after_names, f"测试结束后知识库丢失了业务文档：{expected_doc}"

    print(
        f"  [OK] 二次核验通过：测试工单/会话/审计均 0 残留，知识库全部 {docs_after['total']} 份企业文档完好保留"
    )


def main() -> None:
    """执行 V0.8 全量端到端验收测试。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    tag = uuid.uuid4().hex[:8]
    session_prefix = f"test-v08-{tag}"
    created_sessions: list[str] = []

    print(f"=== 开始 V0.8 全格式企业知识包 + HITL 受控审批流自动化验收 (prefix={session_prefix}) ===")
    try:
        code, health = http_json("GET", HEALTH_URL, timeout=15)
        print(
            f"[服务健康检查] HTTP {code} | status={health.get('status')} | "
            f"redis={health.get('redis')} | mysql={health.get('mysql')}"
        )
        if code != 200 or health.get("status") != "ok":
            raise RuntimeError(f"基础设施未全部就绪：{health}")

        verify_part1_full_format_knowledge_and_hybrid(session_prefix, created_sessions)
        verify_part2_mysql_privilege_isolation()
        verify_part3_hitl_workflow_and_rbac(session_prefix, created_sessions)
    except urllib.error.URLError as exc:
        print(f"\n[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
        sys.exit(1)
    except (AssertionError, RuntimeError) as exc:
        print(f"\n[V0.8 验收失败] {exc}")
        sys.exit(1)
    finally:
        cleanup_and_verify_zero_residue(session_prefix, created_sessions)

    print("\n============================================================")
    print("=== V0.8（全格式企业知识包扩充 + HITL 受控审批流）端到端验收全部通过 ===")


if __name__ == "__main__":
    main()
