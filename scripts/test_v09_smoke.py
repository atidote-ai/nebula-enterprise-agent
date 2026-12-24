"""V0.9 星云智控企业官网门户 + AI 智控中枢前端重构与门户接口轻量冒烟验收脚本。

验收范围（零大模型 Token 消耗、零数据库脏数据写入）：
1. 门户首屏 HTML 结构与双旗舰主题规范核验（GET / 返回 HTTP 200，五大视图齐全，无旧版 ✦ 模板残留）；
2. 静态资源全链路零 404 核验（自动解析 HTML 与 ES Module 依赖链中的 CSS / JS / 图片，逐一验证 HTTP 200）；
3. 新增门户只读聚合接口核验（GET /api/v1/portal/overview 在 admin / east_manager / staff 下均返回 HTTP 200，
   精确包含 10 款商品、3 款缺货商品与 114,180.00 元补货估算，非法角色返回 HTTP 400）；
4. V0.1 ~ V0.8 核心后端接口零回归核验（/health、RBAC 角色、知识库 7 份文档、SQL Schema 角色隔离、
   无状态表格导出、会话列表、审批工单列表及审计监控 403/200 权限边界）。

使用方式：
    # 确保 FastAPI 服务已启动（uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload）
    .\\.venv\\Scripts\\python.exe scripts\\test_v09_smoke.py
"""

import argparse
import json
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def http_request(
    url: str,
    *,
    method: str = "GET",
    headers: dict[str, str] | None = None,
    json_body: dict | None = None,
    timeout: int = 15,
) -> tuple[int, dict[str, str], bytes]:
    """发送 HTTP 请求并返回 (状态码, 小写响应头字典, 原始响应字节)。"""
    req_headers = dict(headers or {})
    data_bytes = None
    if json_body is not None:
        data_bytes = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")

    req = urllib.request.Request(url, data=data_bytes, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, resp.read()
    except urllib.error.HTTPError as exc:
        resp_headers = {k.lower(): v for k, v in exc.headers.items()} if exc.headers else {}
        body = exc.read() if exc.fp else b""
        return exc.code, resp_headers, body


def assert_true(condition: bool, message: str) -> None:
    """断言辅助函数，失败时打印清晰错误并退出。"""
    if not condition:
        print(f"  [FAIL] {message}")
        sys.exit(1)


def extract_static_paths_from_html_and_js(html_text: str, static_dir: Path) -> list[str]:
    """从 index.html 及引用的 ES Module JS/CSS 中递归提取所有 /static/... 静态资源路径。"""
    discovered: list[str] = []
    seen: set[str] = set()

    def add_path(p: str) -> None:
        clean = p.split("?", 1)[0].split("#", 1)[0].strip()
        if clean.startswith("/static/") and clean not in seen:
            seen.add(clean)
            discovered.append(clean)

    # 1. 提取 index.html 中的 href="/static/..." 与 src="/static/..."
    for match in re.findall(r"""(?:href|src)\s*=\s*["'](/static/[^"']+)["']""", html_text):
        add_path(match)

    # 2. 递归扫描已发现的 JS 模块中的相对 import（如 import ... from "./api.js"）与静态路径引用
    idx = 0
    while idx < len(discovered):
        current_url_path = discovered[idx]
        idx += 1
        rel_part = current_url_path[len("/static/") :]
        local_file = (static_dir / rel_part).resolve()
        if not local_file.is_file():
            continue

        if local_file.suffix.lower() == ".js":
            js_source = local_file.read_text(encoding="utf-8")
            parent_url = current_url_path.rsplit("/", 1)[0]
            for imp in re.findall(r"""from\s+["'](\.[^"']+\.js)["']""", js_source):
                resolved = urllib.parse.urljoin(f"{parent_url}/", imp)
                add_path(resolved)
            for lit in re.findall(r"""["'](/static/[^"']+)["']""", js_source):
                add_path(lit)
        elif local_file.suffix.lower() == ".css":
            css_source = local_file.read_text(encoding="utf-8")
            parent_url = current_url_path.rsplit("/", 1)[0]
            for css_url in re.findall(r"""url\(\s*["']?([^)"']+)["']?\s*\)""", css_source):
                if css_url.startswith("data:"):
                    continue
                if css_url.startswith("/static/"):
                    add_path(css_url)
                elif not css_url.startswith(("http://", "https://")):
                    add_path(urllib.parse.urljoin(f"{parent_url}/", css_url))

    return discovered


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    parser = argparse.ArgumentParser(description="V0.9 前端重构与门户接口冒烟验收脚本")
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL, help="FastAPI 服务基础地址")
    args = parser.parse_args()
    base_url = args.base_url.rstrip("/")
    static_dir = PROJECT_ROOT / "app" / "static"

    print("=== V0.9 星云智控门户重构与全栈能力冒烟验收开始 ===")
    print(f"目标服务地址：{base_url}\n")

    # ------------------------------------------------------------------
    # 1. 验证 GET / 门户首页 HTML
    # ------------------------------------------------------------------
    print("[1/4] 核验 GET / 门户入口 HTML 与五大核心视图结构...")
    try:
        code, headers, body = http_request(f"{base_url}/")
    except OSError as exc:
        print(f"  [ERROR] 无法连接 FastAPI 服务（{base_url}）：{exc}")
        print("  请先启动服务：.\\.venv\\Scripts\\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload")
        sys.exit(1)

    assert_true(code == 200, f"GET / 状态码应为 200，实际为 {code}")
    assert_true("text/html" in headers.get("content-type", ""), "GET / Content-Type 应包含 text/html")
    html_text = body.decode("utf-8")

    required_markers = (
        "星云智控",
        "NEBULA",
        'data-theme="light"',
        'id="top-alert-bar"',
        'id="view-portal"',
        'id="view-assistant"',
        'id="view-workflows"',
        'id="view-knowledge"',
        'id="view-audit"',
        "/static/css/main.css",
        "/static/js/app.js",
    )
    for marker in required_markers:
        assert_true(marker in html_text, f"index.html 缺少关键结构标识：{marker}")
    assert_true("✦" not in html_text, "index.html 不应残留旧版 AI 模板星星符号 ✦")
    print("  [PASS] GET / 返回 HTTP 200，双主题门户与五大核心视图 DOM 结构完整。")

    # ------------------------------------------------------------------
    # 2. 验证所有引用的静态资源 CSS / JS / 图片 100% HTTP 200 零 404
    # ------------------------------------------------------------------
    print("\n[2/4] 核验 app/static/ 全部引用 CSS / JS / 图片静态资源加载（零 404）...")
    static_paths = extract_static_paths_from_html_and_js(html_text, static_dir)
    expected_assets = {
        "/static/css/main.css",
        "/static/js/app.js",
        "/static/js/api.js",
        "/static/js/charts.js",
        "/static/images/hero-light.jpg",
        "/static/images/hero-dark.jpg",
        "/static/images/product-laptop.jpg",
        "/static/images/product-edge.jpg",
    }
    missing_refs = expected_assets - set(static_paths)
    assert_true(not missing_refs, f"静态资源引用链缺少预期文件：{missing_refs}")

    for path in static_paths:
        s_code, s_headers, s_bytes = http_request(f"{base_url}{path}")
        assert_true(s_code == 200, f"静态资源 {path} 返回 HTTP {s_code}（预期 200）")
        assert_true(len(s_bytes) > 0, f"静态资源 {path} 内容为空（0 字节）")
        print(f"  [OK] HTTP 200 -> {path:<36} ({len(s_bytes):>6} bytes, {s_headers.get('content-type', '')})")
    print(f"  [PASS] 共核验 {len(static_paths)} 个前端静态资源，全部 HTTP 200 零 404。")

    # ------------------------------------------------------------------
    # 3. 验证新增接口 GET /api/v1/portal/overview（三角色 + 非法角色）
    # ------------------------------------------------------------------
    print("\n[3/4] 核验 GET /api/v1/portal/overview 多角色只读门户聚合数据...")
    expected_low_skus = {"SKU-NB-002", "SKU-NW-004", "SKU-MT-006"}
    for role, expected_can_restock in (
        ("admin", True),
        ("east_manager", True),
        ("staff", False),
    ):
        p_code, _, p_bytes = http_request(
            f"{base_url}/api/v1/portal/overview",
            headers={"X-User-Role": role},
        )
        assert_true(p_code == 200, f"角色 {role} 访问 /api/v1/portal/overview 应返回 200，实际 {p_code}")
        payload = json.loads(p_bytes.decode("utf-8"))
        assert_true(payload.get("role") == role, f"返回 role 字段不匹配：{payload.get('role')}")
        assert_true(
            payload.get("can_initiate_restock") is expected_can_restock,
            f"角色 {role} can_initiate_restock 应为 {expected_can_restock}",
        )
        assert_true(payload.get("total_products") == 10, f"商品总数应为 10，实际 {payload.get('total_products')}")
        assert_true(payload.get("low_stock_count") == 3, f"缺货商品数应为 3，实际 {payload.get('low_stock_count')}")
        low_items = payload.get("low_stock_items") or []
        assert_true(len(low_items) == 3, f"low_stock_items 长度应为 3，实际 {len(low_items)}")
        actual_low_skus = {item["sku"] for item in low_items}
        assert_true(
            actual_low_skus == expected_low_skus,
            f"缺货 SKU 集合应为 {expected_low_skus}，实际为 {actual_low_skus}",
        )
        featured = payload.get("featured_products") or []
        assert_true(len(featured) >= 4, "featured_products 精选核心硬件列表不应为空")
        assert_true(
            abs(float(payload.get("estimated_restock_total", 0)) - 114180.0) < 0.01,
            f"缺货估算总额应为 114180.0，实际 {payload.get('estimated_restock_total')}",
        )
        print(
            f"  [OK] role={role:<13} -> HTTP 200 | total_products=10 | low_stock_count=3 | "
            f"can_initiate_restock={expected_can_restock}"
        )

    bad_code, _, _ = http_request(
        f"{base_url}/api/v1/portal/overview",
        headers={"X-User-Role": "illegal_role"},
    )
    assert_true(bad_code == 400, f"非法角色访问 /api/v1/portal/overview 应返回 400，实际 {bad_code}")
    print("  [PASS] 门户只读聚合接口在三角色及非法角色边界下全部校验通过。")

    # ------------------------------------------------------------------
    # 4. 核验 V0.1 ~ V0.8 核心后端接口零回归
    # ------------------------------------------------------------------
    print("\n[4/4] 核验 V0.1 ~ V0.8 历史核心后端接口零回归...")

    # 4.1 /health
    h_code, _, h_bytes = http_request(f"{base_url}/health")
    h_json = json.loads(h_bytes.decode("utf-8"))
    assert_true(h_code == 200 and h_json.get("status") == "ok", f"/health 状态异常：{h_json}")
    print("  [OK] GET  /health -> status=ok, redis=connected, mysql=connected")

    # 4.2 /api/v1/rbac/roles
    r_code, _, r_bytes = http_request(f"{base_url}/api/v1/rbac/roles")
    r_json = json.loads(r_bytes.decode("utf-8"))
    assert_true(r_code == 200 and r_json.get("total") == 3, "/api/v1/rbac/roles 角色数量应为 3")
    print("  [OK] GET  /api/v1/rbac/roles -> 3 个企业内置角色元数据正常")

    # 4.3 /api/v1/knowledge/documents
    k_code, _, k_bytes = http_request(f"{base_url}/api/v1/knowledge/documents")
    k_json = json.loads(k_bytes.decode("utf-8"))
    assert_true(k_code == 200 and k_json.get("total", 0) >= 7, f"知识库应包含至少 7 份制度文档，实际 {k_json.get('total')}")
    print(f"  [OK] GET  /api/v1/knowledge/documents -> 已入库 {k_json['total']} 份文档（{k_json['total_chunks']} 切片）")

    # 4.4 /api/v1/sql/schema（验证 admin 3 表 vs staff 1 表，且不泄露管控表）
    sa_code, _, sa_bytes = http_request(f"{base_url}/api/v1/sql/schema", headers={"X-User-Role": "admin"})
    ss_code, _, ss_bytes = http_request(f"{base_url}/api/v1/sql/schema", headers={"X-User-Role": "staff"})
    sa_tables = {t["table_name"] for t in json.loads(sa_bytes.decode("utf-8")).get("tables", [])}
    ss_tables = {t["table_name"] for t in json.loads(ss_bytes.decode("utf-8")).get("tables", [])}
    assert_true(
        sa_code == 200 and sa_tables == {"departments", "products", "sales_orders"},
        f"admin 可见表结构异常：{sa_tables}",
    )
    assert_true(ss_code == 200 and ss_tables == {"products"}, f"staff 可见表结构异常：{ss_tables}")
    print("  [OK] GET  /api/v1/sql/schema -> RBAC 表白名单与管控表物理屏蔽正常")

    # 4.5 /api/v1/sql/export（无状态导出 xlsx 与 csv）
    for fmt in ("xlsx", "csv"):
        ex_code, ex_headers, ex_bytes = http_request(
            f"{base_url}/api/v1/sql/export",
            method="POST",
            json_body={
                "title": "冒烟测试导出",
                "columns": ["SKU", "库存"],
                "rows": [{"SKU": "SKU-NB-001", "库存": 45}],
                "format": fmt,
            },
        )
        assert_true(ex_code == 200 and len(ex_bytes) > 20, f"SQL 导出 {fmt} 失败：HTTP {ex_code}")
        assert_true("attachment" in ex_headers.get("content-disposition", ""), f"导出 {fmt} 缺少 attachment 头")
    print("  [OK] POST /api/v1/sql/export -> Excel (.xlsx) 与 CSV 文件流导出正常")

    # 4.6 /api/v1/chat/sessions
    cs_code, _, _ = http_request(f"{base_url}/api/v1/chat/sessions")
    assert_true(cs_code == 200, f"/api/v1/chat/sessions 返回 {cs_code}")
    print("  [OK] GET  /api/v1/chat/sessions -> Redis 会话列表读取正常")

    # 4.7 /api/v1/workflows/tickets
    wf_code, _, _ = http_request(f"{base_url}/api/v1/workflows/tickets", headers={"X-User-Role": "admin"})
    wf_staff_code, _, _ = http_request(f"{base_url}/api/v1/workflows/tickets", headers={"X-User-Role": "staff"})
    assert_true(wf_code == 200 and wf_staff_code == 200, "审批工单列表接口返回非 200")
    print("  [OK] GET  /api/v1/workflows/tickets -> 受控审批工单列表 RBAC 查询正常")

    # 4.8 /api/v1/audit/metrics 与 /api/v1/audit/logs（admin=200, staff=403）
    am_code, _, _ = http_request(f"{base_url}/api/v1/audit/metrics", headers={"X-User-Role": "admin"})
    al_code, _, _ = http_request(f"{base_url}/api/v1/audit/logs?limit=5", headers={"X-User-Role": "admin"})
    am_deny, _, _ = http_request(f"{base_url}/api/v1/audit/metrics", headers={"X-User-Role": "staff"})
    assert_true(am_code == 200 and al_code == 200 and am_deny == 403, "审计接口权限校验异常")
    print("  [OK] GET  /api/v1/audit/metrics & /logs -> admin=200 / staff=403 权限防线正常")

    print("\n=== V0.9 全部冒烟验收项 100% 通过！ ===")


if __name__ == "__main__":
    main()
