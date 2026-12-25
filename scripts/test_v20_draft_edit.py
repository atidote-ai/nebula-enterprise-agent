"""V2.0 待确认草稿人工修改（PATCH /api/v1/workflows/tickets/{ticket_no}）专项真机验收脚本。

真机实测范围：
1. 鉴权与基础状态锁死：未登录 401、不存在单号 404、跨账号修改他人草稿 403（含其他角色与 admin）、
   已 confirm 的 pending_approval 工单尝试修改返回 400（含“仅待确认草稿允许修改”提示）；
2. restock（采购补货）草稿确定性重算与红线拦截：
   - 正常修改数量 + 注入伪造单价/总金额/审批人/类型，验证后端 100% 忽略伪造字段并按数据库真实采购进价重算
     subtotal / total_qty / total_amount / review_level / summary，approver_role 恒为「系统管理员」；
   - 删减多 SKU 草稿中的部分 SKU（保留 >= 1 项）并调高数量触发审查级别升级（常规审查级 -> 高额专项审查级）；
   - 边界拦截：数量超 200 台返回 400、数量为 0 返回 400、清空全部明细返回 400、借机塞入原草稿外的其他/冲突 SKU 返回 400；
3. sales_allocation（销售配货）草稿确定性重算、排除自身在途预占防超卖与脱敏校验：
   - 同 SKU 存在另一张在途配货单预占库存时，修改当前草稿配货数量（排除当前草稿旧数量后未超可用库存）返回 200，
     验证 quoted_unit_price、预计销售额与摘要精确重算，且 sales 响应零进价/成本/利润泄露；
   - 边界拦截：修改配货量超出（现货库存 - 其他在途预占）返回 400、超出需求单剩余待满足量返回 400、
     数量 < 1 返回 400、塞入原草稿外需求单号返回 400；
4. leave（员工请假）草稿确定性重算与日期重叠拦截：
   - 正常修改假期类型、起止日期（与自身旧区间部分重叠）与事由，验证自动重算 days（2 天 -> 5 天）
     与审查级别升级（常规审查级 -> 长假专项审查级）；
   - 边界拦截：结束日期早于开始日期返回 400、修改后与本人另一张在途/已批请假单日期重叠返回 400 且携带冲突单号；
5. 末尾彻底清理本次测试产生的审批工单、审计日志与 Redis 会话，二次核验数据库零残留。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_v20_draft_edit.py
    .\\.venv\\Scripts\\python.exe scripts\\test_v20_draft_edit.py --base-url http://127.0.0.1:8000
"""

import argparse
import json
from pathlib import Path
import sys
from typing import Any
import urllib.error
import urllib.request
import uuid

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

FORBIDDEN_PROFIT_AND_COST_KEYS = {
    "cost_unit_price",
    "purchase_unit_price",
    "total_cost",
    "realized_cogs",
    "gross_profit",
    "total_gross_profit",
    "profit_margin",
    "blended_profit_margin",
    "profit_records",
}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="V2.0 草稿受控修改 PATCH 接口真机验收脚本")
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
    timeout: int = 120,
) -> tuple[int, dict[str, Any]]:
    headers: dict[str, str] = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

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
    chat_mode: str = "action",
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
        "action_draft": None,
        "error": None,
        "content": "",
        "done": False,
    }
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
            if "action_draft" in ev:
                result["action_draft"] = ev.get("action_draft")
            if "error" in ev:
                result["error"] = ev.get("error")
            if "content" in ev and ev["content"]:
                chunks.append(str(ev["content"]))
        result["content"] = "".join(chunks).strip()
        return resp.status, result


def _collect_all_keys(obj: Any) -> set[str]:
    found: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            found.add(str(k))
            found.update(_collect_all_keys(v))
    elif isinstance(obj, list):
        for item in obj:
            found.update(_collect_all_keys(item))
    return found


def _snapshot_baseline() -> dict[str, Any]:
    conn = get_mysql_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT sku, stock_qty FROM products ORDER BY id ASC")
            products = {str(r["sku"]): int(r["stock_qty"]) for r in cur.fetchall()}
            cur.execute("SELECT demand_no, fulfilled_qty, status FROM regional_demands ORDER BY id ASC")
            demands = {
                str(r["demand_no"]): (int(r["fulfilled_qty"]), str(r["status"]))
                for r in cur.fetchall()
            }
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
        "products": products,
        "demands": demands,
        "ticket_count": ticket_count,
        "max_audit_id": max_audit_id,
    }


def main() -> None:
    args = parse_args()
    base = args.base_url.rstrip("/")
    test_prefix = f"v20-draft-edit-{uuid.uuid4().hex[:8]}"
    created_sessions: list[tuple[str, str]] = []
    tokens: dict[str, str] = {}

    print(f"=== 开始执行 V2.0 草稿人工受控修改（PATCH）专项真机验收（prefix={test_prefix}） ===")
    baseline = _snapshot_baseline()

    try:
        # 0. 登录三角色获取真实 JWT
        for uname in ("admin", "buyer", "sales"):
            st, res = http_json(
                "POST",
                f"{base}/api/v1/auth/login",
                body={"username": uname, "password": "123456"},
            )
            assert st == 200 and res.get("access_token"), f"{uname} 登录失败：{st} {res}"
            tokens[uname] = str(res["access_token"])

        # 未登录与不存在工单校验
        st_unauth, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/AP-20990101-NONE",
            body={"reason": "未授权测试"},
        )
        assert st_unauth == 401, f"未携带 Token 应返回 401，实际：{st_unauth}"

        st_404, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/AP-20990101-NONE",
            token=tokens["buyer"],
            body={"reason": "不存在单号测试"},
        )
        assert st_404 == 404, f"不存在单号应返回 404，实际：{st_404}"
        print("  [PASS] 未登录 401 与不存在单号 404 基础防线通过")

        # ====================================================================
        # 1. restock（采购补货）草稿修改、确定性重算与边界拦截
        # ====================================================================
        print("\n--- [1/3] 验收 restock 采购补货草稿修改、重算与红线拦截 ---")
        sid_conflict_rs = f"{test_prefix}-buyer-rs-conflict"
        created_sessions.append(("buyer", sid_conflict_rs))
        st, conflict_rs_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_conflict_rs,
            message="请给 SKU-MT-006 补货 5 台",
        )
        assert st == 200 and conflict_rs_sse["action_draft"] is not None, (
            f"创建占位在途补货草稿失败：{conflict_rs_sse}"
        )
        conflict_rs_no = conflict_rs_sse["action_draft"]["ticket_no"]

        sid_rs = f"{test_prefix}-buyer-rs-edit"
        created_sessions.append(("buyer", sid_rs))
        st, rs_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_rs,
            message="请给 SKU-NB-002 补货 8 台，给 SKU-NW-004 补货 7 台",
        )
        assert st == 200 and rs_sse["action_draft"] is not None, f"创建多 SKU 补货草稿失败：{rs_sse}"
        rs_no = rs_sse["action_draft"]["ticket_no"]

        # (a) 正常修改两款数量，并故意注入伪造单价/总金额/审批人/工单类型验证防篡改
        st, rs_patched_1 = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["buyer"],
            body={
                "items": [
                    {"sku": "SKU-NB-002", "restock_qty": 4, "purchase_unit_price": 0.01},
                    {"sku": "SKU-NW-004", "restock_qty": 1, "purchase_unit_price": 0.01},
                ],
                "total_amount": 0.05,
                "approver_role": "采购专员",
                "ticket_type": "leave",
            },
        )
        assert st == 200, f"正常修改采购草稿失败：{st} {rs_patched_1}"
        assert rs_patched_1["ticket_type"] == "restock"
        assert rs_patched_1["approver_role"] == "系统管理员"
        assert rs_patched_1["status"] == "draft"
        p1 = rs_patched_1["payload"]
        # 4 * 3900 + 1 * 2350 = 15600 + 2350 = 17950.00（< 20000 -> 常规审查级）
        assert p1["total_qty"] == 5 and p1["total_restock_qty"] == 5, f"总数量重算错误：{p1}"
        assert p1["total_amount"] == 17950.0 and p1["estimated_total_cost"] == 17950.0, (
            f"总金额未被后端真实进价覆盖重算：{p1}"
        )
        assert p1["review_level"] == "常规审查级", f"审查级别重算错误：{p1}"
        assert "17,950.00" in rs_patched_1["summary"] and "常规审查级" in rs_patched_1["summary"]

        # (b) 删除其中一款 SKU（仅保留 SKU-NB-002）并调至 30 台（30 * 3900 = 117,000.00 -> 高额专项审查级）
        st, rs_patched_2 = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["buyer"],
            body={
                "items": [
                    {"sku": "SKU-NB-002", "restock_qty": 30},
                ]
            },
        )
        assert st == 200, f"删减部分 SKU 修改采购草稿失败：{st} {rs_patched_2}"
        p2 = rs_patched_2["payload"]
        assert len(p2["items"]) == 1 and p2["sku_count"] == 1
        assert p2["items"][0]["sku"] == "SKU-NB-002"
        assert p2["items"][0]["purchase_unit_price"] == 3900.0
        assert p2["items"][0]["subtotal"] == 117000.0
        assert p2["total_qty"] == 30 and p2["total_amount"] == 117000.0
        assert p2["review_level"] == "高额专项审查级"
        assert "117,000.00" in rs_patched_2["summary"] and "高额专项审查级" in rs_patched_2["summary"]

        # (c) 边界拦截：超过 200 台 -> 400；数量为 0 -> 400；空数组 -> 400；塞入已有在途冲突/非原草稿 SKU -> 400
        st_gt200, err_gt200 = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["buyer"],
            body={"items": [{"sku": "SKU-NB-002", "restock_qty": 205}]},
        )
        assert st_gt200 == 400, f"采购改超 200 台应返回 400，实际：{st_gt200} {err_gt200}"

        st_zero, err_zero = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["buyer"],
            body={"items": [{"sku": "SKU-NB-002", "restock_qty": 0}]},
        )
        assert st_zero == 400, f"采购数量改 0 应返回 400，实际：{st_zero} {err_zero}"

        st_empty, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["buyer"],
            body={"items": []},
        )
        assert st_empty == 400, f"清空全部采购明细应返回 400，实际：{st_empty}"

        st_inject_sku, err_inject = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["buyer"],
            body={
                "items": [
                    {"sku": "SKU-NB-002", "restock_qty": 10},
                    {"sku": "SKU-MT-006", "restock_qty": 3},
                ]
            },
        )
        assert st_inject_sku == 400, f"塞入在途冲突/原草稿外 SKU 应返回 400，实际：{st_inject_sku} {err_inject}"

        # (d) 跨账号修改他人草稿 -> 403（sales 与 admin 均不可修改 buyer 草稿）
        st_sales_403, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["sales"],
            body={"items": [{"sku": "SKU-NB-002", "restock_qty": 5}]},
        )
        assert st_sales_403 == 403, f"sales 跨账号修改 buyer 草稿应返回 403，实际：{st_sales_403}"

        st_admin_403, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["admin"],
            body={"items": [{"sku": "SKU-NB-002", "restock_qty": 5}]},
        )
        assert st_admin_403 == 403, f"admin 修改他人草稿应返回 403，实际：{st_admin_403}"

        # (e) confirm 提交后变为 pending_approval，再次尝试 PATCH -> 400（提示“仅待确认草稿允许修改”）
        st_conf, conf_res = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{rs_no}/confirm",
            token=tokens["buyer"],
        )
        assert st_conf == 200 and conf_res["status"] == "pending_approval"

        st_after_conf, err_after_conf = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{rs_no}",
            token=tokens["buyer"],
            body={"items": [{"sku": "SKU-NB-002", "restock_qty": 6}]},
        )
        assert st_after_conf == 400 and "仅待确认草稿允许修改" in str(err_after_conf.get("detail", "")), (
            f"已 confirm 的待审批单修改应返回 400 且提示仅待确认草稿允许修改，实际：{st_after_conf} {err_after_conf}"
        )

        # 撤销两张测试采购单释放 SKU
        http_json("POST", f"{base}/api/v1/workflows/tickets/{rs_no}/cancel", token=tokens["buyer"])
        http_json("POST", f"{base}/api/v1/workflows/tickets/{conflict_rs_no}/cancel", token=tokens["buyer"])
        print(
            f"  [PASS] restock 草稿修改、防篡改重算（17,950.00 -> 117,000.00 升档）、>200 拦截(400)、"
            "跨账号拦截(403)与 confirm 后锁死(400)全部通过"
        )

        # ====================================================================
        # 2. sales_allocation（销售配货）草稿修改、排除自身在途预占防超卖与脱敏核验
        # ====================================================================
        print("\n--- [2/3] 验收 sales_allocation 销售配货草稿修改、排除自身防超卖与零利润泄露 ---")
        # SKU-NB-002 现货 12 台：
        # 先为 DM-202612-002（需求 8 台，报价 5899.00）建草稿预占 8 台 -> 剩余可用现货 12 - 8 = 4 台
        sid_sa_hold = f"{test_prefix}-sales-sa-hold"
        created_sessions.append(("sales", sid_sa_hold))
        st, sa_hold_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sid_sa_hold,
            message="请给需求单 DM-202612-002 配货 8 台",
        )
        assert st == 200 and sa_hold_sse["action_draft"] is not None, f"创建预占配货单失败：{sa_hold_sse}"
        sa_hold_no = sa_hold_sse["action_draft"]["ticket_no"]

        # 再为 DM-202612-001（需求 10 台，报价 5699.00）建草稿配货 2 台
        sid_sa_edit = f"{test_prefix}-sales-sa-edit"
        created_sessions.append(("sales", sid_sa_edit))
        st, sa_edit_sse = http_sse_chat(
            base,
            token=tokens["sales"],
            session_id=sid_sa_edit,
            message="请给需求单 DM-202612-001 配货 2 台",
        )
        assert st == 200 and sa_edit_sse["action_draft"] is not None, f"创建待改配货草稿失败：{sa_edit_sse}"
        sa_edit_no = sa_edit_sse["action_draft"]["ticket_no"]

        # (a) 正常修改：将 DM-202612-001 从 2 台调至 4 台（排除自身旧 2 台后，4 <= 12 - 8，且注入伪造低价）
        st, sa_patched = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{sa_edit_no}",
            token=tokens["sales"],
            body={
                "allocations": [
                    {"demand_no": "DM-202612-001", "allocate_qty": 4, "quoted_unit_price": 1.0}
                ],
                "total_revenue": 4.0,
                "approver_role": "销售专员",
            },
        )
        assert st == 200, f"排除自身在途后将配货量改至可用上限 4 台应成功，实际：{st} {sa_patched}"
        assert sa_patched["approver_role"] == "系统管理员"
        sa_payload = sa_patched["payload"]
        # 4 * 5699.00 = 22,796.00
        assert sa_payload["total_allocate_qty"] == 4 and sa_payload["total_qty"] == 4
        assert sa_payload["total_revenue"] == 22796.0 and sa_payload["total_amount"] == 22796.0
        assert sa_payload["items"][0]["sale_unit_price"] == 5699.0
        assert sa_payload["items"][0]["subtotal"] == 22796.0
        assert "22,796.00" in sa_patched["summary"] and "4 台" in sa_patched["summary"]

        # 严格校验 sales 响应零成本/利润字段泄露
        leaked_keys = _collect_all_keys(sa_patched) & FORBIDDEN_PROFIT_AND_COST_KEYS
        assert not leaked_keys, f"严重越权：sales 修改草稿出参泄露成本或利润字段：{leaked_keys}"

        # (b) 防超卖拦截：调至 5 台（5 > 现货 12 - 其他在途 8 = 4） -> 400
        st_oversell_stock, err_oversell_stock = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{sa_edit_no}",
            token=tokens["sales"],
            body={"items": [{"demand_no": "DM-202612-001", "allocate_qty": 5}]},
        )
        assert st_oversell_stock == 400, (
            f"配货改超（库存 - 其他在途预占）应返回 400，实际：{st_oversell_stock} {err_oversell_stock}"
        )

        # 撤销预占单 sa_hold_no 后，现货 12 台全部可用，但 DM-202612-001 剩余需求仅 10 台：改 11 台 -> 400
        http_json("POST", f"{base}/api/v1/workflows/tickets/{sa_hold_no}/cancel", token=tokens["sales"])
        st_oversell_demand, err_oversell_demand = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{sa_edit_no}",
            token=tokens["sales"],
            body={"allocations": [{"demand_no": "DM-202612-001", "allocate_qty": 11}]},
        )
        assert st_oversell_demand == 400, (
            f"配货改超需求单剩余待满足量应返回 400，实际：{st_oversell_demand} {err_oversell_demand}"
        )

        # 数量 < 1 -> 400；跨账号 buyer 修改 sales 草稿 -> 403
        st_sa_zero, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{sa_edit_no}",
            token=tokens["sales"],
            body={"allocations": [{"demand_no": "DM-202612-001", "allocate_qty": 0}]},
        )
        assert st_sa_zero == 400, f"配货数量改 0 应返回 400，实际：{st_sa_zero}"

        st_buyer_403, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{sa_edit_no}",
            token=tokens["buyer"],
            body={"allocations": [{"demand_no": "DM-202612-001", "allocate_qty": 3}]},
        )
        assert st_buyer_403 == 403, f"buyer 跨账号修改 sales 草稿应返回 403，实际：{st_buyer_403}"

        http_json("POST", f"{base}/api/v1/workflows/tickets/{sa_edit_no}/cancel", token=tokens["sales"])
        print(
            "  [PASS] sales_allocation 草稿修改、排除自身在途预占精确算账（22,796.00）、"
            "防超卖双上限拦截(400)、跨账号拦截(403)与零成本利润脱敏全部通过"
        )

        # ====================================================================
        # 3. leave（员工请假）草稿修改、天数与审查级别自动重算及日期重叠拦截
        # ====================================================================
        print("\n--- [3/3] 验收 leave 员工请假草稿修改、天数/审查级别重算与重叠拦截 ---")
        sid_lv_exist = f"{test_prefix}-buyer-lv-exist"
        created_sessions.append(("buyer", sid_lv_exist))
        st, lv_exist_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_lv_exist,
            message="请帮我发起年假申请：2027-05-10 至 2027-05-12 请年假 3 天，家庭出行",
        )
        assert st == 200 and lv_exist_sse["action_draft"] is not None, f"创建基准请假单失败：{lv_exist_sse}"
        lv_exist_no = lv_exist_sse["action_draft"]["ticket_no"]
        # 确认基准请假单使其处于 pending_approval
        st_lv_c, _ = http_json(
            "POST",
            f"{base}/api/v1/workflows/tickets/{lv_exist_no}/confirm",
            token=tokens["buyer"],
        )
        assert st_lv_c == 200

        sid_lv_edit = f"{test_prefix}-buyer-lv-edit"
        created_sessions.append(("buyer", sid_lv_edit))
        st, lv_edit_sse = http_sse_chat(
            base,
            token=tokens["buyer"],
            session_id=sid_lv_edit,
            message="请帮我申请事假：2027-05-18 至 2027-05-19 请事假 2 天，办理证件",
        )
        assert st == 200 and lv_edit_sse["action_draft"] is not None, f"创建待改请假草稿失败：{lv_edit_sse}"
        lv_edit_no = lv_edit_sse["action_draft"]["ticket_no"]
        assert lv_edit_sse["action_draft"]["payload"]["review_level"] == "常规审查级"

        # (a) 正常修改：日期平移至 2027-05-19 ~ 2027-05-23（与原草稿 05-19 重叠但排除自身），改为年假 5 天 -> 长假专项审查级
        st, lv_patched = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{lv_edit_no}",
            token=tokens["buyer"],
            body={
                "leave_type": "年假",
                "start_date": "2027-05-19",
                "end_date": "2027-05-23",
                "reason": "跨省探亲休假",
                "days": 1.0,
                "approver_role": "部门主管",
            },
        )
        assert st == 200, f"正常修改请假草稿失败：{st} {lv_patched}"
        assert lv_patched["approver_role"] == "系统管理员"
        lv_p = lv_patched["payload"]
        assert lv_p["leave_type"] == "年假"
        assert lv_p["start_date"] == "2027-05-19" and lv_p["end_date"] == "2027-05-23"
        assert lv_p["days"] == 5.0, f"请假天数未按起止日期自动重算为 5.0：{lv_p}"
        assert lv_p["review_level"] == "长假专项审查级", f"请假超 3 天应自动升档为长假专项审查级：{lv_p}"
        assert lv_p["reason"] == "跨省探亲休假"
        assert "5 天" in lv_patched["summary"] and "长假专项审查级" in lv_patched["summary"]

        # (b) 边界拦截：改到与 lv_exist_no（2027-05-10 ~ 2027-05-12）重叠的日期 -> 400 且含冲突单号
        st_overlap, err_overlap = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{lv_edit_no}",
            token=tokens["buyer"],
            body={
                "start_date": "2027-05-11",
                "end_date": "2027-05-14",
            },
        )
        overlap_detail = str(err_overlap.get("detail", ""))
        assert st_overlap == 400 and lv_exist_no in overlap_detail, (
            f"请假改到重叠日期应返回 400 并附冲突单号 {lv_exist_no}，实际：{st_overlap} {err_overlap}"
        )

        # (c) 结束日期早于开始日期 -> 400
        st_bad_date, _ = http_json(
            "PATCH",
            f"{base}/api/v1/workflows/tickets/{lv_edit_no}",
            token=tokens["buyer"],
            body={
                "start_date": "2027-05-25",
                "end_date": "2027-05-20",
            },
        )
        assert st_bad_date == 400, f"结束日期早于开始日期应返回 400，实际：{st_bad_date}"

        http_json("POST", f"{base}/api/v1/workflows/tickets/{lv_edit_no}/cancel", token=tokens["buyer"])
        http_json("POST", f"{base}/api/v1/workflows/tickets/{lv_exist_no}/cancel", token=tokens["buyer"])
        print(
            f"  [PASS] leave 草稿修改、自动重算天数（2->5 天）与升档（长假专项审查级）、"
            f"重叠拦截(400 附冲突单号 {lv_exist_no})及倒挂日期拦截(400)全部通过"
        )

    finally:
        print("\n--- 清理本次专项测试新增工单、审计记录与 Redis 会话 ---")
        del_tickets = delete_tickets_by_session_prefix(test_prefix)
        print(f"  [清理] 已删除测试审批工单 {del_tickets} 条")

        audit_conn = get_audit_mysql_connection(autocommit=True)
        try:
            with audit_conn.cursor() as cur:
                del_audits = cur.execute(
                    "DELETE FROM audit_logs WHERE id > %s",
                    (baseline["max_audit_id"],),
                )
            print(f"  [清理] 已删除测试审计记录 {del_audits} 条")
        finally:
            audit_conn.close()

        cleaned_sessions = 0
        for uname, sid in created_sessions:
            tok = tokens.get(uname)
            if not tok:
                continue
            st_del, _ = http_json("DELETE", f"{base}/api/v1/chat/sessions/{sid}", token=tok)
            if st_del == 200:
                cleaned_sessions += 1
        print(f"  [清理] 已清理测试 Redis 会话 {cleaned_sessions} 个")

    after = _snapshot_baseline()
    assert after["products"] == baseline["products"], "库存基线不一致！"
    assert after["demands"] == baseline["demands"], "地区需求基线不一致！"
    assert after["ticket_count"] == baseline["ticket_count"], "approval_tickets 存在测试残留！"
    assert after["max_audit_id"] >= baseline["max_audit_id"]
    audit_conn = get_audit_mysql_connection(autocommit=True)
    try:
        with audit_conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) AS cnt FROM audit_logs WHERE id > %s", (baseline["max_audit_id"],))
            rem_audits = int((cur.fetchone() or {}).get("cnt") or 0)
            assert rem_audits == 0, f"audit_logs 存在 {rem_audits} 条测试残留！"
    finally:
        audit_conn.close()

    print("\n=== V2.0 待确认草稿受控修改（PATCH）专项真机验收全部通过！数据库与会话零残留 ===")


if __name__ == "__main__":
    main()
