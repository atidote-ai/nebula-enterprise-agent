"""企业知识库向量入库与双路混合检索（向量 + BM25 + RRF）端到端验收脚本。

仅依赖 Python 标准库，依次完成以下验收动作：
1. 将 data/sample_docs/ 下的 2 份模拟企业制度通过 POST /api/v1/knowledge/upload 上传并写入 Chroma；
2. 依次调用 POST /api/v1/knowledge/search（hybrid 模式）验证 3 类典型检索场景，
   完整打印每条命中切片正文（不截断、不省略）以及 RRF分、vector_score、bm25_score 与两路排名；
3. 调用 GET /api/v1/knowledge/documents 核对已入库文档清单（保留这 2 份文档在库内供后续对话接入）。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\test_rag_search.py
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
SEARCH_URL = f"{BASE_URL}/api/v1/knowledge/search"
DOCUMENTS_URL = f"{BASE_URL}/api/v1/knowledge/documents"

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SAMPLE_DOCS_DIR = PROJECT_ROOT / "data" / "sample_docs"
SAMPLE_FILENAMES = [
    "员工考勤与请假管理制度.md",
    "差旅费报销标准手册.txt",
]

TEST_CASES = [
    ("语义改写提问（测试向量语义能力）", "去上海出差住酒店一晚报销上限是多少？"),
    ("精确制度编号提问（测试 BM25 关键词能力）", "FIN-TRV-2026-002"),
    ("制度细节提问（测试综合命中率）", "弹性打卡最晚几点上班？"),
]


def build_multipart_body(field_name: str, filename: str, file_bytes: bytes) -> tuple[bytes, str]:
    """使用标准库构造 multipart/form-data 上传请求体。"""
    boundary = f"----EnterpriseRAGSearchBoundary{uuid.uuid4().hex}"
    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"

    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="{field_name}"; filename="{filename}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return header + file_bytes + footer, f"multipart/form-data; boundary={boundary}"


def upload_document(file_path: Path) -> dict:
    """上传单个文档至知识库接口并触发切片与向量入库。"""
    body, content_type = build_multipart_body("file", file_path.name, file_path.read_bytes())
    request = urllib.request.Request(
        url=UPLOAD_URL,
        data=body,
        headers={
            "Content-Type": content_type,
            "Accept": "application/json",
        },
        method="POST",
    )
    # 首次执行时 FastEmbed 可能需要下载本地模型文件，放宽超时时间至 180 秒
    with urllib.request.urlopen(request, timeout=180) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def search_knowledge(query: str, top_k: int = 3, mode: str = "hybrid") -> dict:
    """调用知识库混合检索接口并返回 JSON 结果。"""
    payload = json.dumps(
        {"query": query, "top_k": top_k, "mode": mode},
        ensure_ascii=False,
    ).encode("utf-8")
    request = urllib.request.Request(
        url=SEARCH_URL,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def fetch_indexed_documents() -> dict:
    """查询 Chroma 向量库中已入库的文档清单。"""
    request = urllib.request.Request(
        url=DOCUMENTS_URL,
        headers={"Accept": "application/json"},
        method="GET",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.loads(response.read().decode("utf-8", errors="replace"))


def format_score(value: float | None, digits: int = 4) -> str:
    """格式化浮点得分显示（None 显示为 None）。"""
    if value is None:
        return "None"
    return f"{value:.{digits}f}"


def main() -> None:
    """执行上传入库、三类典型混合检索验证及已入库文档核对。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    print("=== 开始 V0.2 双路混合检索（向量 + BM25 + RRF）端到端验收 ===")

    # 第 1 步：上传 2 份模拟企业制度并写入 Chroma 向量库
    print("\n--- 第 1 步：上传模拟企业制度文档并构建向量索引 ---")
    for filename in SAMPLE_FILENAMES:
        doc_path = SAMPLE_DOCS_DIR / filename
        if not doc_path.exists():
            print(f"[错误] 未找到样本制度文件：{doc_path}")
            sys.exit(1)

        try:
            res = upload_document(doc_path)
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            print(f"[上传失败] {filename} -> HTTP {exc.code}: {err_body}")
            sys.exit(1)
        except urllib.error.URLError as exc:
            print(f"[连接失败] 无法访问 {BASE_URL}，请先确认 FastAPI 服务已启动。原因：{exc.reason}")
            sys.exit(1)

        print(
            f"  [OK] {res.get('filename')} | doc_id={res.get('doc_id')} | "
            f"总切片={res.get('total_chunks')} | 已入库={res.get('indexed_count')} | "
            f"覆盖旧切片={res.get('replaced_chunks', 0)}"
        )

    # 第 2 步：依次验证 3 类典型检索问题（完整输出切片正文，不做任何省略截断）
    print("\n--- 第 2 步：执行 3 类典型场景混合检索验证 (mode=hybrid, top_k=3) ---")
    for idx, (label, query) in enumerate(TEST_CASES, start=1):
        print(f"\n============================================================")
        print(f"[场景 {idx}] {label}")
        print(f"提问：{query}")
        try:
            search_res = search_knowledge(query=query, top_k=3, mode="hybrid")
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            print(f"  [检索失败] HTTP {exc.code}: {err_body}")
            sys.exit(1)

        results = search_res.get("results", [])
        print(f"实际命中切片数：{len(results)}（请求 top_k={search_res.get('top_k')}，低相关自动过滤）")
        if not results:
            print("  [警告] 未命中任何切片！")
            sys.exit(1)

        for rank, item in enumerate(results, start=1):
            print(f"\n  [Top {rank}] 文件：{item.get('filename')} | Chunk #{item.get('chunk_index')} | 页码：{item.get('page')}")
            print(
                f"          RRF分={format_score(item.get('score'), 6)} | "
                f"vector_score={format_score(item.get('vector_score'), 4)} | "
                f"bm25_score={format_score(item.get('bm25_score'), 4)} | "
                f"向量排名={item.get('vector_rank')} | BM25排名={item.get('bm25_rank')}"
            )
            print("          完整正文：")
            for line in (item.get("content") or "").splitlines():
                print(f"            {line}")

    # 第 3 步：核对 Chroma 已入库文档清单（保留文档在库里供后续接入对话）
    print("\n============================================================")
    print("--- 第 3 步：核对 Chroma 已入库文档清单 (GET /api/v1/knowledge/documents) ---")
    try:
        docs_res = fetch_indexed_documents()
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        print(f"[查询失败] HTTP {exc.code}: {err_body}")
        sys.exit(1)

    docs = docs_res.get("documents", [])
    print(f"已入库文档总数：{docs_res.get('total')} | 向量库总切片数：{docs_res.get('total_chunks')}")
    for idx, doc in enumerate(docs, start=1):
        print(
            f"  [{idx}] {doc.get('filename')} | doc_id={doc.get('doc_id')} | "
            f"切片数={doc.get('chunk_count')}"
        )

    indexed_names = {doc.get("filename") for doc in docs}
    missing = [name for name in SAMPLE_FILENAMES if name not in indexed_names]
    if missing:
        print(f"\n[验收异常] 以下样本制度未出现在向量库清单中：{missing}")
        sys.exit(1)

    print("\n=== V0.2 双路混合检索端到端验收全部通过 ===")


if __name__ == "__main__":
    main()
