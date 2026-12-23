"""企业知识库文档上传、解析与中文智能切分验收脚本。

仅依赖 Python 标准库，依次完成以下验收动作：
1. 自动读取 data/sample_docs/ 下的 2 份模拟企业制度文档；
2. 通过 HTTP multipart/form-data 上传至 POST /api/v1/knowledge/upload；
3. 打印每份文档的元数据、切片总数，以及前 2 个切片的字符数与内容预览；
4. 调用 GET /api/v1/knowledge/files 核对 data/uploads/ 下的已上传文件清单及大小。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_doc_parse.py
"""

import json
import mimetypes
from pathlib import Path
import sys
import urllib.error
import urllib.request
import uuid

BASE_URL = "http://127.0.0.1:8000"
UPLOAD_URL = f"{BASE_URL}/api/v1/knowledge/upload"
FILES_URL = f"{BASE_URL}/api/v1/knowledge/files"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DOCS_DIR = PROJECT_ROOT / "data" / "sample_docs"
SAMPLE_FILENAMES = [
    "员工考勤与请假管理制度.md",
    "差旅费报销标准手册.txt",
]


def build_multipart_body(field_name: str, filename: str, file_bytes: bytes) -> tuple[bytes, str]:
    """构造标准 multipart/form-data 请求体及对应的 Content-Type 请求头。"""
    boundary = f"----EnterpriseKBFormBoundary{uuid.uuid4().hex}"
    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"

    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")

    return header + file_bytes + footer, f"multipart/form-data; boundary={boundary}"


def upload_document(file_path: Path) -> dict:
    """上传单个文档至知识库解析接口并返回 JSON 响应字典。"""
    file_bytes = file_path.read_bytes()
    body, content_type = build_multipart_body("file", file_path.name, file_bytes)

    request = urllib.request.Request(
        url=UPLOAD_URL,
        data=body,
        headers={
            "Content-Type": content_type,
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        resp_text = response.read().decode("utf-8", errors="replace")
        return json.loads(resp_text)


def fetch_uploaded_files() -> dict:
    """调用知识库文件列表接口获取已上传文档清单。"""
    request = urllib.request.Request(
        url=FILES_URL,
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=15) as response:
        resp_text = response.read().decode("utf-8", errors="replace")
        return json.loads(resp_text)


def format_preview(text: str, max_chars: int = 120) -> str:
    """将多行切片内容压缩为整洁的单行预览字符串。"""
    compact = " ↵ ".join(line.strip() for line in text.splitlines() if line.strip())
    if len(compact) <= max_chars:
        return compact
    return f"{compact[:max_chars]}..."


def main() -> None:
    """执行企业知识库文档上传、解析切片与文件列表核验。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    print("=== 开始企业知识库文档上传与智能切分验收 ===")

    for filename in SAMPLE_FILENAMES:
        doc_path = SAMPLE_DOCS_DIR / filename
        if not doc_path.exists():
            print(f"[错误] 缺少模拟企业制度文件：{doc_path}")
            sys.exit(1)

        try:
            result = upload_document(doc_path)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            print(f"\n[上传失败] {filename} -> HTTP {exc.code}: {err_body}")
            sys.exit(1)
        except urllib.error.URLError as exc:
            print(f"\n[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
            sys.exit(1)

        total_chunks = result.get("total_chunks", 0)
        chunks = result.get("chunks", [])
        print(f"\n------------------------------------------------------------")
        print(f"文档名称：{result.get('filename')} (doc_id={result.get('doc_id')})")
        print(
            f"文件大小：{result.get('file_size')} Bytes | "
            f"切分参数：chunk_size={result.get('chunk_size')}, chunk_overlap={result.get('chunk_overlap')}"
        )
        print(f"切片总数：{total_chunks}")

        preview_count = min(2, len(chunks))
        print(f"前 {preview_count} 个切片详情：")
        for chunk in chunks[:2]:
            print(
                f"  [Chunk #{chunk.get('chunk_index')}] "
                f"字符数={chunk.get('char_count')} | 页码={chunk.get('page')}"
            )
            print(f"    预览：{format_preview(chunk.get('content', ''))}")

    # 调用 GET /api/v1/knowledge/files 核验已上传文件列表
    print("\n============================================================")
    print("--- 查询已上传知识库文件清单 (GET /api/v1/knowledge/files) ---")
    try:
        files_data = fetch_uploaded_files()
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        print(f"[查询失败] HTTP {exc.code}: {err_body}")
        sys.exit(1)

    files_list = files_data.get("files", [])
    print(f"已上传文件总数：{files_data.get('total')}")
    for idx, item in enumerate(files_list, start=1):
        print(
            f"  [{idx}] {item.get('filename')} | "
            f"大小：{item.get('file_size')} Bytes ({item.get('size_kb')} KB) | "
            f"更新时间：{item.get('updated_at')}"
        )

    uploaded_names = {item.get("filename") for item in files_list}
    missing = [name for name in SAMPLE_FILENAMES if name not in uploaded_names]
    if missing:
        print(f"\n[验收异常] 以下样本文件未出现在已上传清单中：{missing}")
        sys.exit(1)

    print("\n=== 企业知识库文档解析与切片验收全部通过 ===")


if __name__ == "__main__":
    main()
