"""企业知识库 V2.0 全量推倒重建与切片洁净度断言入库脚本。

支持 `--reset` 洁净重建模式：
1. 调用 `generate_sample_docs.py` 先清空 `data/sample_docs/` 并从零生成 6 份新版纯净企业文档；
2. 彻底清空 Chroma 向量库集合（及 `data/uploads/` 历史旧上传文件），杜绝旧 8 份文档残留；
3. 将 6 份新文档全量切片并向量化入库（支持在线 HTTP 与离线直写两种通道）；
4. 入库完成后严格断言：
   - 知识库总文档数精确等于 6 且文件名 100% 匹配 V2.0 6 份清单；
   - 遍历 Chroma 中全部切片正文，严格断言 0 处出现 9 个禁用旧词
     （财务VP / 财务副总裁 / 供应链总监 / 部门经理 / 分管副总裁 / 外勤补卡 / 漏打卡 / 普通员工 / 华东销售经理）。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\seed_knowledge.py --reset
    .\\.venv\\Scripts\\python.exe scripts\\seed_knowledge.py --force
"""

import argparse
import json
import mimetypes
import os
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts.generate_sample_docs import (
    FORBIDDEN_LEGACY_TERMS,
    SAMPLE_DOCS_DIR,
    V20_SAMPLE_FILENAMES,
    generate_all_sample_docs,
)

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="V2.0 企业知识库 6 份纯净文档入库脚本（支持 --reset 彻底清空 Chroma 集合并推倒重建）。"
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="彻底清空 Chroma 集合与 data/uploads/，重新生成并入库 6 份新版纯净企业文档",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="强制替换同名已入库文档（不删非目标文档，完全洁净请使用 --reset）",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"可选运行中的 FastAPI 服务地址（默认：{DEFAULT_BASE_URL}）",
    )
    parser.add_argument(
        "--admin-user",
        default=os.getenv("SEED_ADMIN_USER", "admin"),
        help="在线 HTTP 入库使用的管理员账号（默认：admin）",
    )
    parser.add_argument(
        "--admin-password",
        default=os.getenv("SEED_ADMIN_PASSWORD", "123456"),
        help="在线 HTTP 入库使用的管理员密码（默认：123456）",
    )
    return parser.parse_args()


def _is_server_alive(base_url: str) -> bool:
    req = urllib.request.Request(
        url=f"{base_url.rstrip('/')}/health",
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=3) as resp:
            return resp.status == 200
    except Exception:
        return False


def _http_login(base_url: str, username: str, password: str) -> str | None:
    payload = json.dumps({"username": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        url=f"{base_url.rstrip('/')}/api/v1/auth/login",
        data=payload,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
            token = data.get("access_token")
            return str(token) if token else None
    except Exception:
        return None


def _http_json(method: str, url: str, token: str, timeout: int = 60) -> dict:
    req = urllib.request.Request(
        url=url,
        headers={"Accept": "application/json", "Authorization": f"Bearer {token}"},
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_upload_doc(base_url: str, file_path: Path, token: str) -> dict:
    boundary = f"----EnterpriseV20SeedBoundary{uuid.uuid4().hex}"
    mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    header = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="{file_path.name}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n"
    ).encode("utf-8")
    footer = f"\r\n--{boundary}--\r\n".encode("utf-8")
    body = header + file_path.read_bytes() + footer

    req = urllib.request.Request(
        url=f"{base_url.rstrip('/')}/api/v1/knowledge/upload",
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _clear_uploads_dir() -> int:
    from app.services.document_service import UPLOAD_DIR

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    removed = 0
    for item in UPLOAD_DIR.iterdir():
        if item.is_file():
            item.unlink(missing_ok=True)
            removed += 1
    return removed


def _seed_via_http(
    base_url: str,
    token: str,
    target_files: list[Path],
    *,
    reset: bool,
    force: bool,
) -> list[dict]:
    docs_url = f"{base_url.rstrip('/')}/api/v1/knowledge/documents"
    existing_resp = _http_json("GET", docs_url, token)
    existing_docs = existing_resp.get("documents", [])

    if reset:
        print(f"  [--reset] 正在通过在线接口清空全部旧索引文档（共 {len(existing_docs)} 份）...")
        for old_doc in existing_docs:
            old_id = old_doc["doc_id"]
            del_url = f"{docs_url}/{urllib.parse.quote(old_id, safe='')}"
            del_res = _http_json("DELETE", del_url, token)
            print(
                f"    [已删除旧文档] {old_doc['filename']} | doc_id={old_id} | 删除切片={del_res.get('deleted_chunks', 0)}"
            )
        _clear_uploads_dir()
        existing_by_name: dict[str, list[dict]] = {}
    else:
        existing_by_name = {}
        for item in existing_docs:
            existing_by_name.setdefault(item["filename"], []).append(item)

    for file_path in target_files:
        fname = file_path.name
        matched = existing_by_name.get(fname, [])
        if matched and not force and not reset:
            first = matched[0]
            print(f"  [跳过-已存在] {fname} | doc_id={first['doc_id']} | 切片数={first['chunk_count']}")
            continue

        if matched and force and not reset:
            for old_doc in matched:
                del_url = f"{docs_url}/{urllib.parse.quote(old_doc['doc_id'], safe='')}"
                _http_json("DELETE", del_url, token)

        up_res = _http_upload_doc(base_url, file_path, token)
        print(
            f"  [入库成功] {up_res['filename']} | doc_id={up_res['doc_id']} | 切片数={up_res['indexed_count']}"
        )

    final_resp = _http_json("GET", docs_url, token)
    return final_resp.get("documents", [])


def _seed_via_local_service(
    target_files: list[Path],
    *,
    reset: bool,
    force: bool,
) -> list[dict]:
    from app.services.document_service import remove_uploaded_file, save_and_process_document
    from app.services.retrieval_service import (
        clear_all_documents,
        delete_document,
        has_indexed_filename,
        index_document,
        list_indexed_documents,
    )

    if reset:
        cleared_chunks = clear_all_documents()
        cleared_files = _clear_uploads_dir()
        print(
            f"  [--reset] 已彻底清空 Chroma 向量库集合（清理旧切片 {cleared_chunks} 条）"
            f"及 data/uploads/（清理旧文件 {cleared_files} 份）"
        )
        by_filename: dict[str, list] = {}
    else:
        by_filename = {}
        for item in list_indexed_documents():
            by_filename.setdefault(item.filename, []).append(item)

    for file_path in target_files:
        fname = file_path.name
        matched = by_filename.get(fname, [])
        if matched and not force and not reset:
            first = matched[0]
            print(f"  [跳过-已存在] {fname} | doc_id={first.doc_id} | 切片数={first.chunk_count}")
            continue

        if matched and force and not reset:
            for old_doc in matched:
                delete_document(old_doc.doc_id)
                if not has_indexed_filename(fname):
                    remove_uploaded_file(fname)

        doc_id, safe_name, _, chunks = save_and_process_document(
            raw_filename=fname,
            content_bytes=file_path.read_bytes(),
        )
        indexed_cnt, _ = index_document(
            doc_id=doc_id,
            filename=safe_name,
            chunks=chunks,
            replace_existing_filename=True,
        )
        print(f"  [入库成功] {safe_name} | doc_id={doc_id} | 切片数={indexed_cnt}")

    return [doc.model_dump() for doc in list_indexed_documents()]


def _assert_chroma_purity(final_docs: list[dict]) -> None:
    """入库后强制校验：总文档数精确等于 6，且遍历 Chroma 全部切片正文断言 0 处命中禁用旧词。"""
    print("\n--- 开始执行 V2.0 知识库纯净度与禁用旧词零出现断言 ---")

    actual_names = sorted(str(d["filename"]) for d in final_docs)
    expected_names = sorted(V20_SAMPLE_FILENAMES)
    if len(final_docs) != 6 or actual_names != expected_names:
        raise RuntimeError(
            f"知识库文档数量或清单断言失败！预期恰好 6 份 {expected_names}，实际 {len(final_docs)} 份 {actual_names}"
        )

    from app.db.chroma_client import get_knowledge_collection

    collection = get_knowledge_collection()
    snapshot = collection.get(include=["documents", "metadatas"])
    documents = snapshot.get("documents") or []
    metadatas = snapshot.get("metadatas") or []

    if not documents:
        raise RuntimeError("Chroma 向量库切片为空！")

    chunk_doc_names = {str((m or {}).get("filename") or "") for m in metadatas}
    if chunk_doc_names != set(expected_names):
        raise RuntimeError(
            f"Chroma 切片来源文件名与预期 6 份文档不符：实际={sorted(chunk_doc_names)}"
        )

    violations: list[str] = []
    for idx, (doc_text, meta) in enumerate(zip(documents, metadatas)):
        text = str(doc_text or "")
        fname = str((meta or {}).get("filename") or "unknown")
        for term in FORBIDDEN_LEGACY_TERMS:
            if term in text:
                violations.append(f"切片 #{idx}（{fname}）命中禁用旧词：{term!r}")

    if violations:
        raise RuntimeError("知识库切片禁用旧词扫描未通过：\n  - " + "\n  - ".join(violations[:20]))

    print(
        f"  [断言通过] 总文档数精确等于 {len(final_docs)} 份 | "
        f"已全量扫描 {len(documents)} 条向量切片 | 9 个禁用旧词命中数 = 0"
    )


def main() -> None:
    """执行 V2.0 企业知识库 6 份新文档入库与洁净度断言。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()

    # --reset 或缺少任一新版文档时，先彻底清空并重新生成 6 份纯净文档
    missing_docs = [name for name in V20_SAMPLE_FILENAMES if not (SAMPLE_DOCS_DIR / name).exists()]
    if args.reset or missing_docs:
        generate_all_sample_docs()

    target_files = [SAMPLE_DOCS_DIR / name for name in V20_SAMPLE_FILENAMES]
    for fp in target_files:
        if not fp.exists():
            print(f"[错误] 缺少待入库文档：{fp}")
            sys.exit(1)

    admin_token: str | None = None
    if _is_server_alive(args.base_url):
        admin_token = _http_login(args.base_url, args.admin_user, args.admin_password)

    use_http = bool(admin_token)
    mode_desc = (
        f"在线 HTTP 接口（{args.base_url}，Bearer Token 鉴权）"
        if use_http
        else "本地离线直写 Chroma"
    )
    print(
        f"\n=== 开始执行 V2.0 企业知识库入库（reset={args.reset}，force={args.force}，通道：{mode_desc}） ==="
    )

    try:
        if use_http and admin_token:
            final_docs = _seed_via_http(
                args.base_url,
                admin_token,
                target_files,
                reset=bool(args.reset),
                force=bool(args.force),
            )
        else:
            final_docs = _seed_via_local_service(
                target_files,
                reset=bool(args.reset),
                force=bool(args.force),
            )
        _assert_chroma_purity(final_docs)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"\n[入库失败] HTTP {exc.code}: {detail}")
        sys.exit(1)
    except Exception as exc:
        print(f"\n[入库失败] {exc}")
        sys.exit(1)

    total_chunks = sum(int(d["chunk_count"]) for d in final_docs)
    print("\n--- V2.0 当前知识库全量已入库文档清单 ---")
    for idx, doc in enumerate(final_docs, start=1):
        print(f"  [{idx:02d}] {doc['filename']} | doc_id={doc['doc_id']} | 切片数={doc['chunk_count']}")
    print(f"\n=== V2.0 知识库重建完成：总文档数 = {len(final_docs)} 份 | 总向量切片数 = {total_chunks} 条 ===")


if __name__ == "__main__":
    main()
