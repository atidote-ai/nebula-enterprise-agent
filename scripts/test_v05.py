"""V0.5 纯后端办公底座升级端到端自动化验收脚本。

依次完成 4 项核心能力验收并自动清理全部测试数据（不污染知识库与 Redis）：
1. 知识库 Word（.docx）与 Excel（.xlsx）动态生成、上传入库、双路混合检索命中及删除清理；
2. 多会话 Redis 独立索引管理：首条提问自动清洗命名（<= 18 字、无换行与多余标点）、
   按 updated_at 倒序排列、二轮保留原标题且排名提前、DELETE sessions 与 DELETE history 同步清理；
3. POST /api/v1/sql/export 无状态导出验证：
   - .xlsx 校验 ZIP 魔数 PK、用 openpyxl 读回核对表头加粗/浅灰底色/自适应列宽及中文数据；
   - .csv  校验 UTF-8 BOM（0xEF 0xBB 0xBF）及中文无乱码；
4. POST /api/v1/chat/stream（chat_mode="sql"）校验 SSE sql_result 携带 columns 与 rows
   （受 SQL_MAX_ROWS 限制），核验 Redis 记忆未混入 rows/SQL，并联动导出校验闭环。

使用方式：
    # 先确保 Redis、MySQL 以及 FastAPI 服务（127.0.0.1:8000）已启动
    .\\.venv\\Scripts\\python.exe scripts\\test_v05.py
"""

import csv
import io
import json
import mimetypes
from pathlib import Path
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from docx import Document as DocxDocument
import openpyxl
from openpyxl.utils import get_column_letter

# 将项目根目录加入模块搜索路径，读取全局 SQL_MAX_ROWS 配置
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings

BASE_URL = "http://127.0.0.1:8000"
HEALTH_URL = f"{BASE_URL}/health"
UPLOAD_URL = f"{BASE_URL}/api/v1/knowledge/upload"
SEARCH_URL = f"{BASE_URL}/api/v1/knowledge/search"
DOCUMENTS_URL = f"{BASE_URL}/api/v1/knowledge/documents"
FILES_URL = f"{BASE_URL}/api/v1/knowledge/files"
STREAM_URL = f"{BASE_URL}/api/v1/chat/stream"
SESSIONS_URL = f"{BASE_URL}/api/v1/chat/sessions"
EXPORT_URL = f"{BASE_URL}/api/v1/sql/export"


def http_request(
    method: str,
    url: str,
    *,
    json_body: dict | None = None,
    raw_body: bytes | None = None,
    headers: dict[str, str] | None = None,
    timeout: int = 90,
) -> tuple[int, dict[str, str], bytes]:
    """统一标准库 HTTP 请求封装，返回 (状态码, 小写响应头字典, 原始响应字节)。"""
    req_headers = dict(headers or {})
    data = raw_body
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        req_headers.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url=url, data=data, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp_headers = {k.lower(): v for k, v in resp.headers.items()}
        return resp.status, resp_headers, resp.read()


def http_json(method: str, url: str, payload: dict | None = None, timeout: int = 60) -> dict:
    """发送 JSON HTTP 请求并反序列化响应体。"""
    _, _, body = http_request(
        method,
        url,
        json_body=payload,
        headers={"Accept": "application/json"},
        timeout=timeout,
    )
    return json.loads(body.decode("utf-8", errors="replace"))


def build_multipart_body(field_name: str, filename: str, file_bytes: bytes) -> tuple[bytes, str]:
    """构造 multipart/form-data 上传请求体。"""
    boundary = f"----EnterpriseV05Boundary{uuid.uuid4().hex}"
    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return header + file_bytes + footer, f"multipart/form-data; boundary={boundary}"


def upload_file(file_path: Path) -> dict:
    """调用知识库上传接口入库单个测试文档。"""
    body, content_type = build_multipart_body("file", file_path.name, file_path.read_bytes())
    _, _, resp_bytes = http_request(
        "POST",
        UPLOAD_URL,
        raw_body=body,
        headers={"Content-Type": content_type, "Accept": "application/json"},
        timeout=120,
    )
    return json.loads(resp_bytes.decode("utf-8", errors="replace"))


def send_sse_chat(
    session_id: str,
    message: str,
    *,
    chat_mode: str = "chat",
    timeout: int = 120,
) -> dict:
    """调用 POST /api/v1/chat/stream 并解析所有 SSE 事件。"""
    payload = json.dumps(
        {
            "session_id": session_id,
            "message": message,
            "chat_mode": chat_mode,
        },
        ensure_ascii=False,
    ).encode("utf-8")
    req = urllib.request.Request(
        url=STREAM_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "text/event-stream",
        },
        method="POST",
    )

    route_event: dict | None = None
    sql_result_event: dict | None = None
    sources_event: list[dict] | None = None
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
                raise RuntimeError(f"SSE 服务端错误：{event['error']}")
            if "route" in event:
                route_event = event
            elif "sql_result" in event:
                sql_result_event = event["sql_result"]
            elif "sources" in event:
                sources_event = event["sources"]
            elif "content" in event and event["content"]:
                chunks.append(event["content"])

    return {
        "route": route_event,
        "sql_result": sql_result_event,
        "sources": sources_event,
        "reply": "".join(chunks).strip(),
        "saw_done": saw_done,
    }


def create_sample_docx(path: Path, unique_code: str) -> None:
    """动态生成包含段落与带表头结构化表格的测试 Word 文档。"""
    doc = DocxDocument()
    doc.add_heading("星河园区班车与夜间打车保障细则", level=1)
    doc.add_paragraph(
        f"制度编号：{unique_code}。本细则适用于星河科技园全体正式员工的通勤班车与夜间加班打车报销。"
    )

    table = doc.add_table(rows=4, cols=4)
    rows_data = [
        ["路线名称", "末班发车时间", "上车站点", "夜间打车报销上限"],
        ["星河快线一号", "20:30", "东门北广场", "晚于21点实报实销上限85元"],
        ["星河快线二号", "21:00", "南区地下通道", "晚于21点30分实报实销上限95元"],
        ["高铁接驳专线", "19:45", "西门访客中心", "需凭高铁票据实报实销上限120元"],
    ]
    for r_idx, row_vals in enumerate(rows_data):
        for c_idx, val in enumerate(row_vals):
            table.cell(r_idx, c_idx).text = val

    doc.add_paragraph(
        "补充说明：所有夜间打车凭证须在次月 5 个工作日内提交行政部审核，逾期不再补报。"
    )
    doc.save(path)


def create_sample_xlsx(path: Path, unique_sku: str) -> None:
    """动态生成包含 2 个非空工作表与 1 个空工作表的测试 Excel 文档。"""
    wb = openpyxl.Workbook()
    try:
        ws1 = wb.active
        ws1.title = "华东耗材备货表"
        ws1.append(["耗材编码", "耗材名称", "采购单价元", "安全备货量"])
        ws1.append([unique_sku, "星耀静音无线鼠标Pro", 168, 35])
        ws1.append(["MAT-HD-902", "星耀机械键盘TKL", 329, 20])

        ws2 = wb.create_sheet(title="年度培训预算表")
        ws2.append(["归属部门", "培训专题", "年度预算万元", "项目负责人"])
        ws2.append(["云平台研发部", "分布式高可用实战营", 48, "林晓峰"])
        ws2.append(["供应链中心", "精益仓储与智能排产", 26, "周明远"])

        # 刻意创建一个空工作表，验证解析器能安全跳过
        wb.create_sheet(title="空白备用页")
        wb.save(path)
    finally:
        wb.close()


def verify_part1_office_docs() -> None:
    """验收项 1：动态生成 .docx / .xlsx，验证上传入库、双路检索命中与彻底清理。"""
    print("\n============================================================")
    print("[验收 1] 知识库 Word（.docx）与 Excel（.xlsx）解析、入库、检索与清理")
    tag = uuid.uuid4().hex[:8]
    docx_code = f"OPS-V05-{tag.upper()}"
    xlsx_sku = f"MAT-V05-{tag.upper()}"

    uploaded_doc_ids: list[str] = []
    uploaded_filenames: list[str] = []

    try:
        with tempfile.TemporaryDirectory(prefix="v05_office_test_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            docx_path = tmp_path / f"星河园区班车细则_{tag}.docx"
            xlsx_path = tmp_path / f"华东耗材与培训预算_{tag}.xlsx"

            create_sample_docx(docx_path, docx_code)
            create_sample_xlsx(xlsx_path, xlsx_sku)

            # 1.1 上传 .docx
            docx_res = upload_file(docx_path)
            docx_doc_id = docx_res["doc_id"]
            uploaded_doc_ids.append(docx_doc_id)
            uploaded_filenames.append(docx_res["filename"])

            assert docx_res["file_type"] == ".docx", f"期望 .docx，实际 {docx_res['file_type']}"
            assert docx_res["indexed_count"] >= 1, "Word 文档未成功写入向量库"
            docx_full_text = "\n".join(c["content"] for c in docx_res.get("chunks", []))
            assert docx_code in docx_full_text, "Word 段落文本未提取"
            assert "路线名称：星河快线一号" in docx_full_text, "Word 表格表头映射未保留"
            assert docx_full_text.index(docx_code) < docx_full_text.index("路线名称：星河快线一号"), (
                "Word 段落与表格未按文档原始顺序提取"
            )
            assert docx_full_text.index("路线名称：星河快线一号") < docx_full_text.index("补充说明"), (
                "Word 表格后段落未按文档原始顺序提取"
            )
            print(
                f"  [OK] .docx 上传解析通过：{docx_res['filename']} | "
                f"doc_id={docx_doc_id} | 切片={docx_res['total_chunks']}"
            )

            # 1.2 上传 .xlsx
            xlsx_res = upload_file(xlsx_path)
            xlsx_doc_id = xlsx_res["doc_id"]
            uploaded_doc_ids.append(xlsx_doc_id)
            uploaded_filenames.append(xlsx_res["filename"])

            assert xlsx_res["file_type"] == ".xlsx", f"期望 .xlsx，实际 {xlsx_res['file_type']}"
            assert xlsx_res["indexed_count"] >= 2, "Excel 两个非空工作表应至少生成 2 个切片"
            xlsx_full_text = "\n".join(c["content"] for c in xlsx_res.get("chunks", []))
            assert "华东耗材备货表" in xlsx_full_text and "年度培训预算表" in xlsx_full_text, (
                "Excel 非空工作表名未保留"
            )
            assert "空白备用页" not in xlsx_full_text, "Excel 空工作表不应生成切片"
            assert "耗材名称：星耀静音无线鼠标Pro" in xlsx_full_text, "Excel 表头映射未保留"
            print(
                f"  [OK] .xlsx 上传解析通过：{xlsx_res['filename']} | "
                f"doc_id={xlsx_doc_id} | 切片={xlsx_res['total_chunks']}"
            )

            # 1.3 验证 .docx 段落编号与表格内容均能被检索命中
            res_docx_code = http_json(
                "POST",
                SEARCH_URL,
                {"query": docx_code, "top_k": 3, "mode": "hybrid"},
            )
            assert any(item["doc_id"] == docx_doc_id for item in res_docx_code.get("results", [])), (
                f"Word 文档编号 {docx_code} 检索未命中"
            )

            res_docx_table = http_json(
                "POST",
                SEARCH_URL,
                {"query": "星河快线二号夜间打车报销上限是多少元？", "top_k": 3, "mode": "hybrid"},
            )
            assert any(
                item["doc_id"] == docx_doc_id and "95元" in item["content"]
                for item in res_docx_table.get("results", [])
            ), "Word 表格语义检索未命中预期行内容"
            print("  [OK] .docx 混合检索命中通过（制度编号 + 表格字段）")

            # 1.4 验证 .xlsx 两个工作表分别可被 hybrid / bm25 检索命中
            res_xlsx_s1 = http_json(
                "POST",
                SEARCH_URL,
                {"query": f"华东耗材备货表 {xlsx_sku} 静音无线鼠标单价", "top_k": 3, "mode": "hybrid"},
            )
            assert any(
                item["doc_id"] == xlsx_doc_id and "168" in item["content"]
                for item in res_xlsx_s1.get("results", [])
            ), "Excel 工作表 1（华东耗材备货表）检索未命中"

            res_xlsx_s2 = http_json(
                "POST",
                SEARCH_URL,
                {"query": "年度培训预算表 云平台研发部 林晓峰 预算", "top_k": 3, "mode": "hybrid"},
            )
            assert any(
                item["doc_id"] == xlsx_doc_id and "林晓峰" in item["content"] and "48" in item["content"]
                for item in res_xlsx_s2.get("results", [])
            ), "Excel 工作表 2（年度培训预算表）检索未命中"
            print("  [OK] .xlsx 双工作表混合检索命中通过（工作表名 + 表头值精准召回）")
    finally:
        # 1.5 删除清理测试文档并确认不污染原知识库
        for doc_id in uploaded_doc_ids:
            del_url = f"{DOCUMENTS_URL}/{urllib.parse.quote(doc_id, safe='')}"
            del_res = http_json("DELETE", del_url)
            assert del_res.get("deleted") is True, f"删除测试文档失败：{del_res}"
            print(f"  [清理] 已删除测试文档 doc_id={doc_id}（删除切片={del_res.get('deleted_chunks')}）")

        docs_after = http_json("GET", DOCUMENTS_URL)
        remaining_ids = {d["doc_id"] for d in docs_after.get("documents", [])}
        for doc_id in uploaded_doc_ids:
            assert doc_id not in remaining_ids, f"清理后向量库仍残留 doc_id={doc_id}"

        files_after = http_json("GET", FILES_URL)
        remaining_files = {f["filename"] for f in files_after.get("files", [])}
        for fname in uploaded_filenames:
            assert fname not in remaining_files, f"清理后上传目录仍残留文件 {fname}"
        print("  [OK] 测试文档已从向量库与上传目录彻底清理，原知识库零污染")


def verify_part2_sessions() -> None:
    """验收项 2：验证多会话自动命名、倒序排列、保留原标题与同步删除。"""
    print("\n============================================================")
    print("[验收 2] 多会话 Redis 独立索引、自动命名、倒序排列与同步清理")
    tag = uuid.uuid4().hex[:8]
    sid_a = f"test-v05-sess-a-{tag}"
    sid_b = f"test-v05-sess-b-{tag}"

    first_question_a = "  请问！！！\n企业级知识库RAG系统如何提升召回精度？？？只回复收到即可。 "
    first_question_b = "帮我记住代号V05-Beta，\n只需简短回复收到即可！！！"

    try:
        # 2.1 先后在两个会话发送首轮对话
        res_a1 = send_sse_chat(sid_a, first_question_a, chat_mode="chat")
        assert res_a1["saw_done"] and res_a1["reply"], "会话 A 第 1 轮对话未正常完成"
        time.sleep(0.05)

        res_b1 = send_sse_chat(sid_b, first_question_b, chat_mode="chat")
        assert res_b1["saw_done"] and res_b1["reply"], "会话 B 第 1 轮对话未正常完成"

        # 2.2 检查会话列表：均存在、自动标题合规、按 updated_at 倒序（B 在 A 之前）
        sess_res_1 = http_json("GET", SESSIONS_URL)
        sessions_1 = sess_res_1.get("sessions", [])
        idx_map_1 = {item["session_id"]: idx for idx, item in enumerate(sessions_1)}
        meta_map_1 = {item["session_id"]: item for item in sessions_1}

        assert sid_a in meta_map_1 and sid_b in meta_map_1, "新建的两个会话未出现在会话列表中"
        assert idx_map_1[sid_b] < idx_map_1[sid_a], (
            f"会话列表未按 updated_at 倒序：期望 {sid_b} 排在 {sid_a} 前面"
        )

        title_a = meta_map_1[sid_a]["title"]
        title_b = meta_map_1[sid_b]["title"]
        for label, title, meta in [("会话 A", title_a, meta_map_1[sid_a]), ("会话 B", title_b, meta_map_1[sid_b])]:
            assert 1 <= len(title) <= 18, f"{label} 标题超长或为空：{title!r}"
            assert "\n" not in title and "\r" not in title, f"{label} 标题含换行：{title!r}"
            assert not any(ch in title for ch in "！？?!，。"), f"{label} 标题含多余标点：{title!r}"
            assert meta["message_count"] == 2, f"{label} 首轮后 message_count 应为 2，实际 {meta['message_count']}"
            assert meta["updated_at"], f"{label} 缺少 updated_at"

        print(f"  [OK] 首轮自动命名与倒序校验通过：")
        print(f"       会话 B（更晚）：title={title_b!r} | count={meta_map_1[sid_b]['message_count']} | updated_at={meta_map_1[sid_b]['updated_at']}")
        print(f"       会话 A（更早）：title={title_a!r} | count={meta_map_1[sid_a]['message_count']} | updated_at={meta_map_1[sid_a]['updated_at']}")

        # 2.3 给会话 A 发第 2 轮对话，验证原标题不变、message_count 变为 4、排序跃升至 B 之前
        time.sleep(0.05)
        res_a2 = send_sse_chat(sid_a, "第二轮追问：只回复确认即可", chat_mode="chat")
        assert res_a2["saw_done"] and res_a2["reply"], "会话 A 第 2 轮对话未正常完成"

        sess_res_2 = http_json("GET", SESSIONS_URL)
        sessions_2 = sess_res_2.get("sessions", [])
        idx_map_2 = {item["session_id"]: idx for idx, item in enumerate(sessions_2)}
        meta_map_2 = {item["session_id"]: item for item in sessions_2}

        assert idx_map_2[sid_a] < idx_map_2[sid_b], "会话 A 更新后应排在会话 B 之前"
        assert meta_map_2[sid_a]["title"] == title_a, "多轮对话不应覆盖首轮自动生成的标题"
        assert meta_map_2[sid_a]["message_count"] == 4, (
            f"会话 A 二轮后 message_count 应为 4，实际 {meta_map_2[sid_a]['message_count']}"
        )
        print(f"  [OK] 二轮更新校验通过：会话 A 标题保持 {title_a!r}，count=4，排序跃升至首位")

        # 2.4 核验 get_history 返回结构洁净无改动
        hist_a = http_json("GET", f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(sid_a, safe='')}")
        assert hist_a["count"] == 4 and len(hist_a["messages"]) == 4
        assert hist_a["messages"][0]["role"] == "user"
        assert hist_a["messages"][0]["content"] == first_question_a.strip()

        # 2.5 验证 DELETE /api/v1/chat/sessions/{sid_a} 同步删除消息与元数据
        del_a = http_json("DELETE", f"{SESSIONS_URL}/{urllib.parse.quote(sid_a, safe='')}")
        assert del_a.get("deleted") is True, f"删除会话 A 失败：{del_a}"

        sess_ids_after_a = {item["session_id"] for item in http_json("GET", SESSIONS_URL).get("sessions", [])}
        assert sid_a not in sess_ids_after_a, "删除会话 A 后仍出现在会话列表中"
        hist_a_after = http_json("GET", f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(sid_a, safe='')}")
        assert hist_a_after["count"] == 0, "删除会话 A 后历史消息未清空"
        print("  [OK] DELETE /api/v1/chat/sessions/{session_id} 同步清理消息与索引通过")

        # 2.6 验证原有 DELETE /api/v1/chat/history/{sid_b} 也同步清理元数据索引，不留空壳
        clear_b = http_json("DELETE", f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(sid_b, safe='')}")
        assert clear_b.get("cleared") is True, f"清空会话 B 历史失败：{clear_b}"

        sess_ids_after_b = {item["session_id"] for item in http_json("GET", SESSIONS_URL).get("sessions", [])}
        assert sid_b not in sess_ids_after_b, "清空历史后仍残留空壳会话索引"
        print("  [OK] DELETE /api/v1/chat/history/{session_id} 同步清理元数据索引通过")
    finally:
        for sid in (sid_a, sid_b):
            try:
                http_json("DELETE", f"{SESSIONS_URL}/{urllib.parse.quote(sid, safe='')}")
            except Exception:
                pass


def verify_part3_sql_export() -> None:
    """验收项 3：验证 POST /api/v1/sql/export 导出 .xlsx 与 .csv 的格式、样式与中文无乱码。"""
    print("\n============================================================")
    print("[验收 3] SQL 无状态表格导出接口（POST /api/v1/sql/export）")

    sample_title = "2026年12月各部门销售汇总"
    sample_columns = ["部门名称", "主打商品", "订单数", "销售总额元"]
    sample_rows = [
        {"部门名称": "华东销售部", "主打商品": "企业级固态硬盘 2TB", "订单数": 12, "销售总额元": 28640.5},
        {"部门名称": "华南销售部", "主打商品": "千兆工业交换机", "订单数": 8, "销售总额元": 19400},
        {"部门名称": "大客户部", "主打商品": "机架式服务器 R750", "订单数": 3, "销售总额元": 85200.75},
    ]

    # 3.1 导出并检验 .xlsx
    status_code, headers, xlsx_bytes = http_request(
        "POST",
        EXPORT_URL,
        json_body={
            "title": sample_title,
            "columns": sample_columns,
            "rows": sample_rows,
            "format": "xlsx",
        },
        timeout=30,
    )
    assert status_code == 200, f"xlsx 导出状态码异常：{status_code}"
    assert xlsx_bytes[:2] == b"PK", f"xlsx 响应魔数不是 PK：{xlsx_bytes[:8]!r}"
    assert "attachment" in headers.get("content-disposition", "").lower(), "缺少 attachment 下载头"

    wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
    try:
        ws = wb.active
        read_headers = [ws.cell(row=1, column=idx).value for idx in range(1, len(sample_columns) + 1)]
        assert read_headers == sample_columns, f"xlsx 表头不一致：{read_headers}"

        # 核验表头加粗、浅灰底色与自适应列宽
        for idx in range(1, len(sample_columns) + 1):
            header_cell = ws.cell(row=1, column=idx)
            assert header_cell.font.bold is True, f"第 {idx} 列表头未加粗"
            assert header_cell.fill.fill_type == "solid", f"第 {idx} 列表头未设置背景填充"
            col_width = ws.column_dimensions[get_column_letter(idx)].width
            assert col_width is not None and col_width >= 10, f"第 {idx} 列未设置合理列宽：{col_width}"

        # 核验中文及数值数据行完全一致
        for row_offset, expected_row in enumerate(sample_rows, start=2):
            actual_vals = [ws.cell(row=row_offset, column=c).value for c in range(1, len(sample_columns) + 1)]
            expected_vals = [expected_row[col] for col in sample_columns]
            assert actual_vals == expected_vals, f"xlsx 第 {row_offset} 行数据不一致：{actual_vals} != {expected_vals}"
    finally:
        wb.close()
    print(
        f"  [OK] .xlsx 导出通过：{len(xlsx_bytes)} Bytes | 魔数=PK | 表头加粗浅灰+自适应列宽+中文数据核对无误"
    )

    # 3.2 导出并检验 .csv（UTF-8 BOM + 中文无乱码）
    status_code, headers, csv_bytes = http_request(
        "POST",
        EXPORT_URL,
        json_body={
            "title": sample_title,
            "columns": sample_columns,
            "rows": sample_rows,
            "format": "csv",
        },
        timeout=30,
    )
    assert status_code == 200, f"csv 导出状态码异常：{status_code}"
    assert csv_bytes.startswith(b"\xef\xbb\xbf"), f"csv 缺少 UTF-8 BOM：{csv_bytes[:8]!r}"
    assert "attachment" in headers.get("content-disposition", "").lower(), "缺少 attachment 下载头"

    decoded_csv = csv_bytes.decode("utf-8-sig")
    parsed_rows = list(csv.reader(io.StringIO(decoded_csv)))
    assert parsed_rows[0] == sample_columns, f"csv 表头不一致：{parsed_rows[0]}"
    assert len(parsed_rows) == len(sample_rows) + 1, "csv 行数不一致"
    for row_idx, expected_row in enumerate(sample_rows, start=1):
        expected_strs = [str(expected_row[col]) for col in sample_columns]
        assert parsed_rows[row_idx] == expected_strs, (
            f"csv 第 {row_idx} 行中文/数据不一致：{parsed_rows[row_idx]} != {expected_strs}"
        )
    print(f"  [OK] .csv 导出通过：{len(csv_bytes)} Bytes | UTF-8 BOM 存在 | 中文解码核对无乱码")


def verify_part4_sql_stream_payload() -> None:
    """验收项 4：验证 chat_mode='sql' SSE sql_result 携带 columns/rows 且绝不写入 Redis。"""
    print("\n============================================================")
    print("[验收 4] SQL 流式 SSE sql_result 结构增强与 Redis 记忆洁净度校验")

    sql_session = f"test-v05-sql-{uuid.uuid4().hex[:8]}"
    question = "现在有哪些商品库存低于安全库存？分别差多少件？"

    try:
        stream_res = send_sse_chat(sql_session, question, chat_mode="sql")
        assert stream_res["saw_done"], "SSE 流未以 [DONE] 正常结束"
        assert stream_res["route"] and stream_res["route"].get("route") == "sql", (
            f"路由异常：{stream_res['route']}"
        )

        sql_result = stream_res["sql_result"]
        assert isinstance(sql_result, dict), "未收到 SSE sql_result 元事件"
        assert sql_result.get("status") == "success", f"期望 status=success，实际 {sql_result}"
        assert sql_result.get("sql"), "sql_result 缺少 sql 字段"
        assert isinstance(sql_result.get("row_count"), int) and sql_result["row_count"] > 0, (
            f"row_count 异常：{sql_result}"
        )
        assert isinstance(sql_result.get("truncated"), bool), "truncated 应为布尔值"

        columns = sql_result.get("columns")
        rows = sql_result.get("rows")
        assert isinstance(columns, list) and len(columns) > 0, f"sql_result.columns 非法：{columns}"
        assert all(isinstance(col, str) for col in columns), "columns 必须全为字符串"
        assert isinstance(rows, list) and len(rows) > 0, f"sql_result.rows 非法：{rows}"
        assert len(rows) == sql_result["row_count"], (
            f"rows 长度 ({len(rows)}) 与 row_count ({sql_result['row_count']}) 不一致"
        )
        assert len(rows) <= settings.SQL_MAX_ROWS, (
            f"rows 行数超出 SQL_MAX_ROWS ({settings.SQL_MAX_ROWS}) 限制"
        )
        assert all(isinstance(row, dict) for row in rows), "rows 元素必须全为字典"
        assert stream_res["reply"], "未收到 AI 自然语言总结正文"

        print(f"  [OK] sql_result 校验通过：status={sql_result['status']} | row_count={sql_result['row_count']}")
        print(f"       columns={columns}")
        print(f"       rows[0]={rows[0]}")

        # 联动验证：直接把流式拿到的 columns 和 rows 交给导出接口生成 Excel
        status_code, _, exported_xlsx = http_request(
            "POST",
            EXPORT_URL,
            json_body={
                "title": "缺货预警商品明细",
                "columns": columns,
                "rows": rows,
                "format": "xlsx",
            },
            timeout=30,
        )
        assert status_code == 200 and exported_xlsx[:2] == b"PK", "流式结果联动导出 Excel 失败"
        wb = openpyxl.load_workbook(io.BytesIO(exported_xlsx))
        try:
            ws = wb.active
            assert ws.max_row == len(rows) + 1, "联动导出 Excel 行数不匹配"
        finally:
            wb.close()
        print(f"  [OK] 流式 sql_result -> /api/v1/sql/export 闭环联动导出通过（{len(exported_xlsx)} Bytes）")

        # 核验 Redis 记忆中绝未写入 rows 或 SQL 语句
        hist = http_json("GET", f"{BASE_URL}/api/v1/chat/history/{urllib.parse.quote(sql_session, safe='')}")
        assert hist["count"] == 2, f"期望 2 条历史消息，实际 {hist['count']}"
        user_msg = hist["messages"][0]["content"]
        assistant_msg = hist["messages"][1]["content"]
        assert user_msg == question, "Redis 中 user 消息与原提问不一致"
        assert '"rows":' not in assistant_msg and "SELECT " not in assistant_msg.upper(), (
            f"Redis assistant 记忆疑似混入 rows 或 SQL：{assistant_msg[:120]}"
        )
        print("  [OK] Redis 记忆洁净度校验通过（绝未写入 rows 明细或 SQL 语句）")
    finally:
        try:
            http_json("DELETE", f"{SESSIONS_URL}/{urllib.parse.quote(sql_session, safe='')}")
            print(f"  [清理] 已清理 SQL 测试会话 {sql_session}")
        except Exception:
            pass


def main() -> None:
    """运行 V0.5 全部 4 项后端端到端验收。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    print("=== 开始 V0.5 纯后端办公底座升级自动化验收 ===")
    try:
        health = http_json("GET", HEALTH_URL, timeout=15)
        print(
            f"[服务健康检查] status={health.get('status')} | "
            f"redis={health.get('redis')} | mysql={health.get('mysql')}"
        )
        if health.get("status") != "ok":
            raise RuntimeError(f"基础设施未全部就绪：{health}")

        verify_part1_office_docs()
        verify_part2_sessions()
        verify_part3_sql_export()
        verify_part4_sql_stream_payload()
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        print(f"\n[HTTP 请求失败] HTTP {exc.code}: {body}")
        sys.exit(1)
    except urllib.error.URLError as exc:
        print(f"\n[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
        sys.exit(1)
    except (AssertionError, RuntimeError) as exc:
        print(f"\n[V0.5 验收失败] {exc}")
        sys.exit(1)

    print("\n============================================================")
    print("=== V0.5 纯后端办公底座升级 4 项端到端验收全部通过 ===")


if __name__ == "__main__":
    main()
