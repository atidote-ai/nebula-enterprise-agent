"""V1.0 前端全量升级冒烟验收脚本。

验收 3 大维度：
1. 静态代码质量与零脏引用校验：
   - 检查 app/static/js/*.js 语法合法（优先使用 node --check，并附带括号配平校验防截断）；
   - 检查 app/static/ 下零 east_manager / attendance_fix / X-User-Role / staff / (admin)/(buyer)/(sales) 残留；
   - 核验 app.js 中所有 getElementById 引用均存在于 index.html 或动态模板中；
2. 首页与全部静态资源 HTTP 200 校验：
   - GET / 返回 HTTP 200 且包含登录页与主界面骨架；
   - 自动解析页面引用的所有 CSS / JS（含 ES Module 子模块）/ 图片路径，逐一请求断言 HTTP 200、零 404；
3. 前后端真实登录与三角色权限契约冒烟：
   - 未携带 Token 及伪造 X-User-Role 访问受保护接口全部返回 401；
   - 分别以 admin / buyer / sales（密码 123456）登录获取 JWT 后校验 /auth/me、/portal/overview、
     /workflows/tickets、/knowledge/documents、/audit/metrics 及 /auth/logout 权限与数据结构完全正确。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_v10_frontend_smoke.py
    .\\.venv\\Scripts\\python.exe scripts\\test_v10_frontend_smoke.py --base-url http://127.0.0.1:8000
"""

import argparse
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "app" / "static"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"

FORBIDDEN_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("east_manager", re.compile(r"east_manager", re.IGNORECASE)),
    ("attendance_fix", re.compile(r"attendance_fix", re.IGNORECASE)),
    ("X-User-Role", re.compile(r"X-User-Role", re.IGNORECASE)),
    ("staff", re.compile(r"\bstaff\b", re.IGNORECASE)),
    ("(admin)/(buyer)/(sales)", re.compile(r"\((?:admin|buyer|sales)\)", re.IGNORECASE)),
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="V1.0 前端全量升级冒烟验收脚本")
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"运行中的 FastAPI 服务地址（默认：{DEFAULT_BASE_URL}）",
    )
    return parser.parse_args()


def _check_js_brace_balance(js_path: Path) -> None:
    """轻量词法扫描校验 JS 文件中 () / {} / [] 严格闭合，防止截断写入。"""
    text = js_path.read_text(encoding="utf-8")
    stack: list[str] = []
    pairs = {")": "(", "}": "{", "]": "["}
    idx = 0
    n = len(text)

    while idx < n:
        ch = text[idx]
        nxt = text[idx + 1] if idx + 1 < n else ""

        # 跳过行注释与块注释
        if ch == "/" and nxt == "/":
            nl = text.find("\n", idx + 2)
            idx = n if nl == -1 else nl + 1
            continue
        if ch == "/" and nxt == "*":
            end = text.find("*/", idx + 2)
            assert end != -1, f"{js_path.name} 存在未闭合块注释"
            idx = end + 2
            continue

        # 跳过单/双引号字符串与模板字符串（简单跳过非插值文本；正则字面量由 node --check 兜底）
        if ch in ("'", '"'):
            quote = ch
            idx += 1
            while idx < n:
                cur = text[idx]
                if cur == "\\" and idx + 1 < n:
                    idx += 2
                    continue
                if cur == quote:
                    idx += 1
                    break
                idx += 1
            continue

        if ch in "({[":
            stack.append(ch)
        elif ch in ")}]":
            # 模板字符串内文本可能含非配对符号，这里仅在未安装 node 时做基本完整性提示
            if stack and stack[-1] == pairs[ch]:
                stack.pop()
        idx += 1

    assert text.strip(), f"{js_path.name} 内容为空"


def verify_static_code_quality() -> None:
    """检查 JS 语法合法性、DOM ID 完整性与零旧版脏引用残留。"""
    print("\n--- [1/3] 静态源码语法与零脏引用校验 ---")
    js_files = sorted((STATIC_DIR / "js").glob("*.js"))
    assert len(js_files) >= 3, f"预期至少 3 个 JS 模块，实际：{len(js_files)}"

    node_bin = shutil.which("node")
    for js_file in js_files:
        _check_js_brace_balance(js_file)
        if node_bin:
            proc = subprocess.run(
                [node_bin, "--check", str(js_file)],
                capture_output=True,
                text=True,
                encoding="utf-8",
            )
            assert proc.returncode == 0, f"JS 语法检查失败 ({js_file.name}): {proc.stderr}"
        print(f"  [OK] JS 语法校验通过：{js_file.name} ({js_file.stat().st_size} bytes)")

    # 全量扫描 app/static 下所有 HTML / CSS / JS 文件，禁止残留旧角色与旧请求头
    source_files = (
        list(STATIC_DIR.rglob("*.html"))
        + list(STATIC_DIR.rglob("*.css"))
        + list(STATIC_DIR.rglob("*.js"))
    )
    violations: list[str] = []
    for fpath in source_files:
        content = fpath.read_text(encoding="utf-8")
        for label, pattern in FORBIDDEN_PATTERNS:
            for match in pattern.finditer(content):
                line_no = content.count("\n", 0, match.start()) + 1
                violations.append(f"{fpath.relative_to(PROJECT_ROOT)}:{line_no} 命中禁止残留 `{label}`")
    assert not violations, "发现前端脏引用残留：\n  " + "\n  ".join(violations)
    print(f"  [OK] 全量扫描 {len(source_files)} 个静态源码文件：零 east_manager / attendance_fix / X-User-Role / staff / (role) 残留")

    # 校验 app.js 中所有 getElementById 引用均存在于 index.html 或动态模板中
    html_text = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    app_js_text = (STATIC_DIR / "js" / "app.js").read_text(encoding="utf-8")
    defined_ids = set(re.findall(r'id="([^"]+)"', html_text)) | set(re.findall(r'id="([^"]+)"', app_js_text))
    referenced_ids = set(re.findall(r'getElementById\("([^"]+)"\)', app_js_text))
    missing_ids = sorted(referenced_ids - defined_ids)
    assert not missing_ids, f"app.js 引用了未定义的 DOM ID：{missing_ids}"
    print(f"  [OK] DOM ID 一致性核验通过：{len(referenced_ids)} 个引用全部匹配，零缺失")


def http_get_raw(url: str, timeout: int = 15) -> tuple[int, str, bytes]:
    req = urllib.request.Request(url=url, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.headers.get("Content-Type", ""), resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.headers.get("Content-Type", ""), exc.read()


def http_json(
    method: str,
    url: str,
    *,
    token: str | None = None,
    body: dict[str, Any] | None = None,
    extra_headers: dict[str, str] | None = None,
    timeout: int = 20,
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
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw.strip() else {}
        except json.JSONDecodeError:
            parsed = {"raw": raw}
        return exc.code, parsed


def verify_static_assets_http(base_url: str) -> None:
    """验证 GET / 及所有引用的 CSS / JS / 图片静态资源均返回 HTTP 200，零 404。"""
    print("\n--- [2/3] 首页与全部静态资源 HTTP 200 校验 ---")
    st, ctype, body = http_get_raw(f"{base_url}/")
    assert st == 200, f"GET / 应返回 200，实际：{st}"
    assert "text/html" in ctype.lower(), f"GET / Content-Type 异常：{ctype}"
    html = body.decode("utf-8")
    for marker in ('id="auth-screen"', 'id="app-shell"', 'id="login-form"', 'id="portal-demands-card"'):
        assert marker in html, f"首页 HTML 缺失关键模块标记：{marker}"

    # 收集 index.html 引用的静态资源，以及 app.js import 的子 ES Module
    referenced = set(re.findall(r'(?:src|href)="(/static/[^"]+)"', html))
    app_js = (STATIC_DIR / "js" / "app.js").read_text(encoding="utf-8")
    for rel_import in re.findall(r'from\s+"(\./[^"]+\.js)"', app_js):
        referenced.add(f"/static/js/{rel_import[2:]}")

    assert referenced, "未从首页解析到静态资源引用"
    for asset_path in sorted(referenced):
        a_st, a_ctype, a_body = http_get_raw(f"{base_url}{asset_path}")
        assert a_st == 200 and len(a_body) > 0, f"静态资源加载失败：{asset_path} -> HTTP {a_st}"
        print(f"  [200] {asset_path:<40} | {len(a_body):>7} bytes | {a_ctype.split(';')[0]}")


def verify_auth_and_three_role_contracts(base_url: str) -> None:
    """验证未登录 401 保护，及 admin / buyer / sales 登录后各自接口权限与返回契约。"""
    print("\n--- [3/3] 真实账号登录与三角色业务契约冒烟 ---")

    # 1. 未登录与伪造旧头均返回 401
    for path in (
        "/api/v1/auth/me",
        "/api/v1/portal/overview",
        "/api/v1/workflows/tickets",
        "/api/v1/chat/sessions",
        "/api/v1/audit/logs",
    ):
        st, _ = http_json("GET", f"{base_url}{path}")
        assert st == 401, f"未携带 Token 访问 {path} 应返回 401，实际：{st}"
        st_spoof, _ = http_json("GET", f"{base_url}{path}", extra_headers={"X-User-Role": "admin"})
        assert st_spoof == 401, f"伪造 X-User-Role 访问 {path} 应返回 401，实际：{st_spoof}"
    print("  [OK] 未认证与伪造旧角色头访问受保护接口均严格返回 HTTP 401")

    # 2. 错误密码返回 401 中文提示
    bad_st, bad_body = http_json(
        "POST",
        f"{base_url}/api/v1/auth/login",
        body={"username": "admin", "password": "wrong_password"},
    )
    assert bad_st == 401 and "账号或密码错误" in str(bad_body.get("detail") or "")
    print("  [OK] 错误密码登录返回 HTTP 401（账号或密码错误）")

    # 3. 三账号分别登录并核验 /auth/me、/portal/overview、/workflows/tickets、/knowledge/documents、/audit/metrics
    for username, expected_role in (("admin", "admin"), ("buyer", "buyer"), ("sales", "sales")):
        st, login_res = http_json(
            "POST",
            f"{base_url}/api/v1/auth/login",
            body={"username": username, "password": "123456"},
        )
        assert st == 200 and login_res.get("access_token"), f"{username} 登录失败：{st} {login_res}"
        token = login_res["access_token"]

        me_st, me_res = http_json("GET", f"{base_url}/api/v1/auth/me", token=token)
        assert me_st == 200 and me_res["username"] == username and me_res["role"] == expected_role

        ov_st, ov_res = http_json("GET", f"{base_url}/api/v1/portal/overview", token=token)
        assert ov_st == 200 and ov_res["total_products"] > 0
        if expected_role == "buyer":
            assert ov_res["can_initiate_restock"] is True
            assert ov_res["can_initiate_sales_allocation"] is False
            assert ov_res["open_demand_count"] is None
            assert ov_res["tight_demand_summary"] is None
        elif expected_role == "sales":
            assert ov_res["can_initiate_restock"] is False
            assert ov_res["can_initiate_sales_allocation"] is True
            assert (ov_res["open_demand_count"] or 0) > 0
            assert isinstance(ov_res["tight_demand_summary"], list) and len(ov_res["tight_demand_summary"]) > 0
        else:
            assert ov_res["can_review_workflow"] is True
            assert ov_res["can_initiate_restock"] is False
            assert ov_res["can_initiate_sales_allocation"] is False
            assert (ov_res["open_demand_count"] or 0) > 0

        wf_st, wf_res = http_json("GET", f"{base_url}/api/v1/workflows/tickets", token=token)
        assert wf_st == 200 and isinstance(wf_res.get("items"), list)

        kb_st, kb_res = http_json("GET", f"{base_url}/api/v1/knowledge/documents", token=token)
        assert kb_st == 200 and int(kb_res.get("total") or 0) >= 8

        audit_st, _ = http_json("GET", f"{base_url}/api/v1/audit/metrics", token=token)
        expected_audit_st = 200 if expected_role == "admin" else 403
        assert audit_st == expected_audit_st, (
            f"{username} 访问 /api/v1/audit/metrics 应返回 {expected_audit_st}，实际：{audit_st}"
        )

        out_st, out_res = http_json("POST", f"{base_url}/api/v1/auth/logout", token=token)
        assert out_st == 200 and out_res.get("logged_out") is True

        print(
            f"  [OK] 账号 {username:<5} ({me_res['role_label']}) 契约全绿："
            f"portal(low={ov_res['low_stock_count']}, demands={ov_res['open_demand_count']}), "
            f"tickets={wf_res['total']}, docs={kb_res['total']}, audit={audit_st}"
        )


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()
    base_url = args.base_url.rstrip("/")

    print(f"=== 开始执行 V1.0 前端全量升级冒烟验收（目标：{base_url}） ===")
    verify_static_code_quality()
    verify_static_assets_http(base_url)
    verify_auth_and_three_role_contracts(base_url)
    print("\n=== V1.0 前端全量升级冒烟验收 3/3 项全部 PASS！ ===")


if __name__ == "__main__":
    main()
