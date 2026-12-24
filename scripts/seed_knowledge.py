"""企业知识库全格式知识包幂等批量入库脚本（V1.0）。

将 data/sample_docs/ 下包含《销售配货与大区优先级分配规范.md》在内的全部标准企业知识文档
（同时确保原有 2 份基础制度文档在库）幂等入库到 Chroma 向量库与 data/uploads/：
- 默认模式：自动跳过已入库的同名文档，避免重复向量化；
- `--force` 模式：对目标文档先删旧索引再重新解析切片并入库；
- 自动适配：若本地 FastAPI 服务（默认 127.0.0.1:8000）正在运行，自动通过 `/api/v1/auth/login`
  获取管理员 JWT Bearer Token 并经 HTTP 管理接口入库，确保在线服务内存 BM25 缓存即时刷新；
  若服务未启动或尚未升级认证接口，则安全走本地离线直写入库；
- 完成后清晰打印每份文档的 doc_id、切片数及当前知识库总文档数（预期共 8 份）。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\seed_knowledge.py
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

from scripts.generate_sample_docs import NEW_SAMPLE_FILENAMES, SAMPLE_DOCS_DIR, generate_all_sample_docs

# 原有 2 份基础制度文档（若新环境尚未入库则自动补齐，默认不改动已入库记录）
LEGACY_SAMPLE_FILENAMES: tuple[str, ...] = (
    "员工考勤与请假管理制度.md",
    "差旅费报销标准手册.txt",
)

DEFAULT_BASE_URL = "http://127.0.0.1:8000"


def parse_args() -> argparse.Namespace:
    """解析命令行参数。"""
    parser = argparse.ArgumentParser(
        description="幂等批量入库 V1.0 全格式企业知识包（含销售配货规范，默认跳过同名已入库文档，支持 --force 删旧重传）。"
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="强制删旧重传：若目标文档已存在同名入库记录，先删除旧切片再重新上传入库",
    )
    parser.add_argument(
        "--base-url",
        default=DEFAULT_BASE_URL,
        help=f"可选运行中的 FastAPI 服务地址（默认：{DEFAULT_BASE_URL}；未启动时自动走本地离线直写入库）",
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
    """探测本地 FastAPI 服务是否在线可用。"""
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
    """调用 POST /api/v1/auth/login 获取管理员 JWT Bearer Token；若失败返回 None。"""
    payload = json.dumps({"username": username, "password": password}).encode("utf-8")
    req = urllib.request.Request(
        url=f"{base_url.rstrip('/')}/api/v1/auth/login",
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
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
    """携带管理员 Bearer Token 调用知识库管理 JSON 接口。"""
    req = urllib.request.Request(
        url=url,
        headers={
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method=method,
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_upload_doc(base_url: str, file_path: Path, token: str) -> dict:
    """通过运行中的 POST /api/v1/knowledge/upload 接口上传入库单个文档（同步刷新服务内存 BM25）。"""
    boundary = f"----EnterpriseV10SeedBoundary{uuid.uuid4().hex}"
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


def _seed_via_http(base_url: str, token: str, target_files: list[tuple[Path, bool]]) -> list[dict]:
    """通过在线 FastAPI 接口完成幂等查重、可选删旧与上传入库。"""
    docs_url = f"{base_url.rstrip('/')}/api/v1/knowledge/documents"
    existing_resp = _http_json("GET", docs_url, token)
    by_filename: dict[str, list[dict]] = {}
    for item in existing_resp.get("documents", []):
        by_filename.setdefault(item["filename"], []).append(item)

    for file_path, allow_force in target_files:
        fname = file_path.name
        matched = by_filename.get(fname, [])
        if matched and not allow_force:
            first = matched[0]
            print(
                f"  [跳过-已存在] {fname} | doc_id={first['doc_id']} | 切片数={first['chunk_count']}"
            )
            continue

        if matched and allow_force:
            for old_doc in matched:
                old_id = old_doc["doc_id"]
                del_url = f"{docs_url}/{urllib.parse.quote(old_id, safe='')}"
                del_res = _http_json("DELETE", del_url, token)
                print(
                    f"  [清理旧索引] {fname} | old_doc_id={old_id} | 删除切片={del_res.get('deleted_chunks', 0)}"
                )

        up_res = _http_upload_doc(base_url, file_path, token)
        tag = "重传成功" if (matched and allow_force) else "新增入库"
        print(
            f"  [{tag}] {up_res['filename']} | doc_id={up_res['doc_id']} | 切片数={up_res['indexed_count']}"
        )

    final_resp = _http_json("GET", docs_url, token)
    return final_resp.get("documents", [])


def _seed_via_local_service(target_files: list[tuple[Path, bool]]) -> list[dict]:
    """当 FastAPI 未启动时，直接调用本地 document_service 与 retrieval_service 完成离线入库。"""
    from app.services.document_service import remove_uploaded_file, save_and_process_document
    from app.services.retrieval_service import (
        delete_document,
        has_indexed_filename,
        index_document,
        list_indexed_documents,
    )

    existing_docs = list_indexed_documents()
    by_filename: dict[str, list] = {}
    for item in existing_docs:
        by_filename.setdefault(item.filename, []).append(item)

    for file_path, allow_force in target_files:
        fname = file_path.name
        matched = by_filename.get(fname, [])
        if matched and not allow_force:
            first = matched[0]
            print(
                f"  [跳过-已存在] {fname} | doc_id={first.doc_id} | 切片数={first.chunk_count}"
            )
            continue

        if matched and allow_force:
            for old_doc in matched:
                deleted_cnt = delete_document(old_doc.doc_id)
                if not has_indexed_filename(fname):
                    remove_uploaded_file(fname)
                print(
                    f"  [清理旧索引] {fname} | old_doc_id={old_doc.doc_id} | 删除切片={deleted_cnt}"
                )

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
        tag = "重传成功" if (matched and allow_force) else "新增入库"
        print(f"  [{tag}] {safe_name} | doc_id={doc_id} | 切片数={indexed_cnt}")

    return [doc.model_dump() for doc in list_indexed_documents()]


def main() -> None:
    """执行 V1.0 全格式知识包幂等入库并输出完整文档与切片清单。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    args = parse_args()

    # 若包含《销售配货与大区优先级分配规范.md》在内的样本文档尚未生成，自动先行生成
    missing_new = [
        name for name in NEW_SAMPLE_FILENAMES if not (SAMPLE_DOCS_DIR / name).exists()
    ]
    if missing_new:
        print(f"[提示] 检测到尚未生成的样本文档 {missing_new}，正在自动调用生成脚本...")
        generate_all_sample_docs()

    # 组装待检查入库队列：原有 2 份若缺失自动补齐，标准管理文档遵循 --force 参数
    target_files: list[tuple[Path, bool]] = []
    for legacy_name in LEGACY_SAMPLE_FILENAMES:
        legacy_path = SAMPLE_DOCS_DIR / legacy_name
        if legacy_path.exists():
            target_files.append((legacy_path, False))

    for new_name in NEW_SAMPLE_FILENAMES:
        new_path = SAMPLE_DOCS_DIR / new_name
        if not new_path.exists():
            print(f"[错误] 缺少待入库文档：{new_path}")
            sys.exit(1)
        target_files.append((new_path, bool(args.force)))

    admin_token: str | None = None
    if _is_server_alive(args.base_url):
        admin_token = _http_login(args.base_url, args.admin_user, args.admin_password)

    use_http = bool(admin_token)
    mode_desc = f"在线 HTTP 接口（{args.base_url}，Bearer Token 鉴权）" if use_http else "本地离线直写 Chroma"
    print(f"=== 开始执行 V1.0 企业知识包幂等批量入库（force={args.force}，通道：{mode_desc}） ===")

    try:
        if use_http and admin_token:
            final_docs = _seed_via_http(args.base_url, admin_token, target_files)
        else:
            final_docs = _seed_via_local_service(target_files)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        print(f"\n[入库失败] HTTP {exc.code}: {detail}")
        sys.exit(1)
    except Exception as exc:
        print(f"\n[入库失败] {exc}")
        sys.exit(1)

    total_chunks = sum(int(d["chunk_count"]) for d in final_docs)
    print("\n--- 当前知识库全量已入库文档清单 ---")
    for idx, doc in enumerate(final_docs, start=1):
        print(
            f"  [{idx:02d}] {doc['filename']} | doc_id={doc['doc_id']} | 切片数={doc['chunk_count']}"
        )
    print(f"\n=== 知识包入库完成：当前总文档数 = {len(final_docs)} 份 | 总向量切片数 = {total_chunks} 条 ===")


if __name__ == "__main__":
    main()
