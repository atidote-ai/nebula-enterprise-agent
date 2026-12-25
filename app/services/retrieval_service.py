"""企业知识库向量入库与双路混合检索（Vector + BM25 + RRF）服务模块。

负责：
1. 将文档切片批量向量化并写入本地 Chroma 集合，管理同名去重与按 doc_id 删除；
2. 汇总 Chroma 中已入库的文档清单及切片统计；
3. 维护基于 jieba + rank-bm25 的内存 BM25 索引缓存（写操作自动失效重建）；
4. 提供 hybrid（向量 + BM25 + RRF 融合）、vector、bm25 三种检索模式，
   支持复合文档编号精确匹配优先、原始双路分数透出与低相关噪声过滤。
"""

from collections import defaultdict
from dataclasses import dataclass
import logging
import math
import re
import threading
from typing import Any

import jieba
from rank_bm25 import BM25Okapi

from app.core.config import settings
from app.db.chroma_client import get_knowledge_collection, reset_knowledge_collection
from app.schemas.knowledge import (
    ChunkItem,
    IndexedDocumentInfo,
    SearchMode,
    SearchResultItem,
)
from app.services.embedding_service import EmbeddingServiceError, embed_query, embed_texts

# 降低 jieba 初始化加载词典时的控制台调试日志噪音
jieba.setLogLevel(logging.WARNING)

# 匹配复合英文数字编码（如 FIN-TRV-2026-002、HR-POL-2026-001、P1-P5），提取后从待分词文本移除
_CODE_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-_./][A-Za-z0-9]+)+")
# 识别明确的企业制度/文档编号（至少两段连字符/下划线且以字母开头，如 FIN-TRV-2026-002）
_DOC_CODE_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]{2,}(?:[-_][A-Za-z0-9]+){2,}(?![A-Za-z0-9])")
# 过滤纯标点与空白，仅保留包含中文、英文字母或数字的有效词项
_VALID_TOKEN_RE = re.compile(r"[\u4e00-\u9fffA-Za-z0-9]")

# Chroma 缺失页码时的整型占位值（Chroma metadata 不允许 None）
_NO_PAGE_SENTINEL = -1

# 混合检索非首条结果的弱尾过滤参数：当向量分明显低于 Top1 且 BM25 也很弱时视为凑数噪声
_HYBRID_MAX_VECTOR_DROP = 0.08
_HYBRID_MIN_BM25_RATIO = 0.25


class RetrievalServiceError(Exception):
    """知识库向量入库、删除或检索过程中抛出的业务异常。"""


@dataclass(frozen=True)
class _StoredChunk:
    """内部统一的已入库切片表示，用于对齐向量与 BM25 两路候选结果。"""

    chunk_uid: str
    doc_id: str
    filename: str
    chunk_index: int
    page: int | None
    content: str


@dataclass
class _BM25IndexCache:
    """内存缓存的 BM25 索引及对应切片元数据快照。"""

    records: list[_StoredChunk]
    bm25: BM25Okapi


_bm25_lock = threading.Lock()
_bm25_cache: _BM25IndexCache | None = None


def invalidate_bm25_cache() -> None:
    """失效内存中的 BM25 索引缓存，确保后续检索感知最新入库/删除变更。"""
    global _bm25_cache
    with _bm25_lock:
        _bm25_cache = None


def clear_all_documents() -> int:
    """彻底清空 Chroma 知识库集合并重置 BM25 内存缓存，返回清理前的切片总数。"""
    try:
        prev_count = int(get_knowledge_collection().count())
        reset_knowledge_collection()
        invalidate_bm25_cache()
        return prev_count
    except Exception as exc:
        raise RetrievalServiceError(f"清空向量库集合失败：{exc}") from exc


def _restore_page(raw_page: Any) -> int | None:
    """将 Chroma 中存储的整型页码还原为接口语义（-1 还原为 None）。"""
    if raw_page is None:
        return None
    try:
        page_num = int(raw_page)
        return None if page_num < 0 else page_num
    except (TypeError, ValueError):
        return None


def _cosine_similarity(vec_a: list[float], vec_b: list[float]) -> float:
    """计算两个向量的余弦相似度并限制在 [0.0, 1.0]。"""
    dot = sum(a * b for a, b in zip(vec_a, vec_b))
    norm_a = math.sqrt(sum(a * a for a in vec_a))
    norm_b = math.sqrt(sum(b * b for b in vec_b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, min(1.0, dot / (norm_a * norm_b)))


def _tokenize_for_bm25(text: str) -> list[str]:
    """面向中文制度文档的 BM25 分词器。

    先用正则提取类似 FIN-TRV-2026-002、HR-POL-2026-001 的复合编号作为独立完整 token（统一小写），
    再将其从待分词文本中移除后交给 jieba.cut_for_search，避免拆出 2026 等通用年份导致无关文档误命中。
    """
    if not text or not text.strip():
        return []

    # 1. 单独提取复合编号为完整 token，并从剩余文本中替换移除
    tokens: list[str] = [code.lower() for code in _CODE_TOKEN_RE.findall(text)]
    remaining_text = _CODE_TOKEN_RE.sub(" ", text)

    # 2. 对剩余文本执行中文搜索引擎分词并过滤纯标点/空白
    for seg in jieba.cut_for_search(remaining_text):
        cleaned = seg.strip().lower()
        if cleaned and _VALID_TOKEN_RE.search(cleaned):
            tokens.append(cleaned)

    return tokens


def _chunk_from_chroma_record(
    chunk_uid: str,
    document: str,
    metadata: dict[str, Any] | None,
) -> _StoredChunk:
    """将 Chroma 返回的单条文档与元数据记录转换为内部 _StoredChunk 对象。"""
    meta = metadata or {}
    return _StoredChunk(
        chunk_uid=chunk_uid,
        doc_id=str(meta.get("doc_id", "")),
        filename=str(meta.get("filename", "")),
        chunk_index=int(meta.get("chunk_index", 0)),
        page=_restore_page(meta.get("page")),
        content=document or "",
    )


def _get_or_build_bm25_cache() -> _BM25IndexCache | None:
    """获取或按需从 Chroma 全量构建内存 BM25 索引缓存（空库返回 None）。"""
    global _bm25_cache
    with _bm25_lock:
        if _bm25_cache is not None:
            return _bm25_cache

        collection = get_knowledge_collection()
        total_count = collection.count()
        if total_count == 0:
            return None

        snapshot = collection.get(include=["documents", "metadatas"])
        ids = snapshot.get("ids") or []
        documents = snapshot.get("documents") or []
        metadatas = snapshot.get("metadatas") or []

        if not ids:
            return None

        records: list[_StoredChunk] = []
        tokenized_corpus: list[list[str]] = []

        for chunk_uid, doc_text, meta in zip(ids, documents, metadatas):
            record = _chunk_from_chroma_record(chunk_uid, doc_text, meta)
            records.append(record)
            tokenized_corpus.append(_tokenize_for_bm25(record.content))

        if not records:
            return None

        _bm25_cache = _BM25IndexCache(
            records=records,
            bm25=BM25Okapi(tokenized_corpus),
        )
        return _bm25_cache


def delete_documents_by_filename(filename: str) -> int:
    """清理 Chroma 中与指定文件名相同的历史旧切片，避免重复上传产生脏数据。"""
    cleaned_name = filename.strip()
    if not cleaned_name:
        return 0

    try:
        collection = get_knowledge_collection()
        existing = collection.get(where={"filename": cleaned_name}, include=[])
        existing_ids = existing.get("ids") or []
        if not existing_ids:
            return 0

        collection.delete(where={"filename": cleaned_name})
        invalidate_bm25_cache()
        return len(existing_ids)
    except Exception as exc:
        raise RetrievalServiceError(f"清理同名历史文档 '{cleaned_name}' 失败：{exc}") from exc


def index_document(
    doc_id: str,
    filename: str,
    chunks: list[ChunkItem],
    replace_existing_filename: bool = False,
) -> tuple[int, int]:
    """批量向量化文档切片并写入 Chroma，写入完成后刷新 BM25 缓存。

    返回:
        (本次写入切片数, 清理的同名旧切片数)
    """
    if not chunks:
        raise RetrievalServiceError("待入库的切片列表不能为空")

    # 1. 先完成全部切片向量化，确保模型推理失败时不会误删已有同名旧索引
    texts = [chunk.content for chunk in chunks]
    try:
        embeddings = embed_texts(texts)
    except EmbeddingServiceError as exc:
        raise RetrievalServiceError(str(exc)) from exc

    ids = [f"{doc_id}_{chunk.chunk_index}" for chunk in chunks]
    metadatas = [
        {
            "doc_id": doc_id,
            "filename": filename,
            "chunk_index": chunk.chunk_index,
            # Chroma metadata 不支持 None，用 -1 占位，读取时再还原为 None
            "page": chunk.page if chunk.page is not None else _NO_PAGE_SENTINEL,
            "char_count": chunk.char_count,
        }
        for chunk in chunks
    ]

    try:
        replaced_chunks = delete_documents_by_filename(filename) if replace_existing_filename else 0
        collection = get_knowledge_collection()
        collection.upsert(
            ids=ids,
            embeddings=embeddings,
            documents=texts,
            metadatas=metadatas,
        )
        invalidate_bm25_cache()
        return len(ids), replaced_chunks
    except RetrievalServiceError:
        raise
    except Exception as exc:
        raise RetrievalServiceError(f"文档切片写入向量库失败：{exc}") from exc


def get_document_filename(doc_id: str) -> str | None:
    """按 doc_id 查询其在 Chroma 中对应的原始文件名（未命中返回 None）。"""
    cleaned_id = doc_id.strip()
    if not cleaned_id:
        return None

    try:
        collection = get_knowledge_collection()
        existing = collection.get(where={"doc_id": cleaned_id}, include=["metadatas"])
        metadatas = existing.get("metadatas") or []
        for meta in metadatas:
            if meta and meta.get("filename"):
                return str(meta["filename"])
        return None
    except Exception as exc:
        raise RetrievalServiceError(f"查询文档 '{cleaned_id}' 元数据失败：{exc}") from exc


def has_indexed_filename(filename: str) -> bool:
    """检查 Chroma 中是否仍存在指定文件名的任意切片。"""
    cleaned_name = filename.strip()
    if not cleaned_name:
        return False

    try:
        collection = get_knowledge_collection()
        existing = collection.get(where={"filename": cleaned_name}, include=[])
        return bool(existing.get("ids"))
    except Exception as exc:
        raise RetrievalServiceError(f"检查文件名 '{cleaned_name}' 索引状态失败：{exc}") from exc


def delete_document(doc_id: str) -> int:
    """按 doc_id 删除 Chroma 中对应文档的全部切片并刷新 BM25 缓存。"""
    cleaned_id = doc_id.strip()
    if not cleaned_id:
        raise RetrievalServiceError("doc_id 不能为空")

    try:
        collection = get_knowledge_collection()
        existing = collection.get(where={"doc_id": cleaned_id}, include=[])
        existing_ids = existing.get("ids") or []
        if not existing_ids:
            return 0

        collection.delete(where={"doc_id": cleaned_id})
        invalidate_bm25_cache()
        return len(existing_ids)
    except Exception as exc:
        raise RetrievalServiceError(f"删除向量库文档 '{cleaned_id}' 失败：{exc}") from exc


def list_indexed_documents() -> list[IndexedDocumentInfo]:
    """汇总当前 Chroma 集合中所有已入库文档的 doc_id、文件名与切片总数。"""
    try:
        collection = get_knowledge_collection()
        if collection.count() == 0:
            return []

        snapshot = collection.get(include=["metadatas"])
        metadatas = snapshot.get("metadatas") or []

        chunk_counts: dict[str, int] = defaultdict(int)
        filenames: dict[str, str] = {}
        for meta in metadatas:
            if not meta:
                continue
            doc_id = str(meta.get("doc_id", "")).strip()
            if not doc_id:
                continue
            chunk_counts[doc_id] += 1
            if doc_id not in filenames:
                filenames[doc_id] = str(meta.get("filename", ""))

        docs = [
            IndexedDocumentInfo(
                doc_id=doc_id,
                filename=filenames[doc_id],
                chunk_count=count,
            )
            for doc_id, count in chunk_counts.items()
        ]
        docs.sort(key=lambda item: (item.filename, item.doc_id))
        return docs
    except Exception as exc:
        raise RetrievalServiceError(f"查询已入库文档列表失败：{exc}") from exc


def _find_exact_doc_code_uids(query: str) -> set[str]:
    """若查询包含明确文档编号（如 FIN-TRV-2026-002），查找字面完整包含该编号的切片 ID 集合。"""
    doc_codes = [code.lower() for code in _DOC_CODE_RE.findall(query)]
    if not doc_codes:
        return set()

    cache = _get_or_build_bm25_cache()
    if cache is None:
        return set()

    patterns = [
        re.compile(rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])", re.IGNORECASE)
        for code in doc_codes
    ]

    matched_uids = {
        rec.chunk_uid
        for rec in cache.records
        if all(pat.search(rec.content) for pat in patterns)
    }
    if not matched_uids and len(patterns) > 1:
        matched_uids = {
            rec.chunk_uid
            for rec in cache.records
            if any(pat.search(rec.content) for pat in patterns)
        }
    return matched_uids


def _compute_vector_scores_for_uids(
    query_vector: list[float],
    target_uids: list[str],
) -> dict[str, float]:
    """为指定切片 ID 集合补算真实余弦相似度，用于混合检索最终阈值校验与分数透出。"""
    if not target_uids:
        return {}

    collection = get_knowledge_collection()
    try:
        fetched = collection.get(ids=target_uids, include=["embeddings"])
    except Exception as exc:
        raise RetrievalServiceError(f"读取切片向量失败：{exc}") from exc

    fetched_ids = fetched.get("ids") or []
    fetched_embeddings = fetched.get("embeddings")
    if fetched_embeddings is None or len(fetched_ids) == 0:
        return {}

    score_map: dict[str, float] = {}
    for uid, emb in zip(fetched_ids, fetched_embeddings):
        if emb is None:
            continue
        vec = emb.tolist() if hasattr(emb, "tolist") else list(emb)
        score_map[uid] = _cosine_similarity(query_vector, vec)
    return score_map


def _vector_search_candidates(
    query_vector: list[float],
    candidate_k: int,
    min_score: float | None = None,
) -> tuple[list[tuple[_StoredChunk, float]], dict[str, float]]:
    """执行向量语义检索，返回（通过阈值筛选的候选列表, 本次查询到的全量余弦相似度映射）。"""
    collection = get_knowledge_collection()
    total_count = collection.count()
    if total_count == 0:
        return [], {}

    n_results = min(candidate_k, total_count)
    try:
        raw = collection.query(
            query_embeddings=[query_vector],
            n_results=n_results,
            include=["documents", "metadatas", "distances"],
        )
    except Exception as exc:
        raise RetrievalServiceError(f"Chroma 向量检索执行失败：{exc}") from exc

    ids = (raw.get("ids") or [[]])[0]
    documents = (raw.get("documents") or [[]])[0]
    metadatas = (raw.get("metadatas") or [[]])[0]
    distances = (raw.get("distances") or [[]])[0]

    candidates: list[tuple[_StoredChunk, float]] = []
    raw_score_map: dict[str, float] = {}
    for chunk_uid, doc_text, meta, distance in zip(ids, documents, metadatas, distances):
        # Chroma 余弦距离空间中 distance = 1 - cosine_similarity
        similarity = max(0.0, min(1.0, 1.0 - float(distance)))
        raw_score_map[chunk_uid] = similarity
        if min_score is not None and similarity < min_score:
            continue
        record = _chunk_from_chroma_record(chunk_uid, doc_text, meta)
        candidates.append((record, similarity))
    return candidates, raw_score_map


def _bm25_search_candidates(
    query: str,
    candidate_k: int,
) -> list[tuple[_StoredChunk, float]]:
    """执行 BM25 关键词检索，过滤得分为 0 的无关结果并返回前 candidate_k 条。"""
    cache = _get_or_build_bm25_cache()
    if cache is None:
        return []

    query_tokens = _tokenize_for_bm25(query)
    if not query_tokens:
        return []

    scores = cache.bm25.get_scores(query_tokens)
    scored_pairs: list[tuple[_StoredChunk, float]] = []
    for record, raw_score in zip(cache.records, scores):
        score_val = float(raw_score)
        # 严格过滤 BM25 得分为 0（或负值）的无关切片
        if score_val > 0.0:
            scored_pairs.append((record, score_val))

    scored_pairs.sort(key=lambda item: (-item[1], item[0].filename, item[0].chunk_index))
    return scored_pairs[:candidate_k]


def _search_exact_doc_codes(
    query: str,
    exact_uids: set[str],
    top_k: int,
    mode: SearchMode,
) -> list[SearchResultItem]:
    """当查询包含明确文档编号且库中存在字面精确命中切片时，仅返回精确命中结果并透出原始双路分数。"""
    cache = _get_or_build_bm25_cache()
    if cache is None:
        return []

    records_by_uid = {rec.chunk_uid: rec for rec in cache.records if rec.chunk_uid in exact_uids}
    if not records_by_uid:
        return []

    # 计算精确命中切片的 BM25 真实得分与排名（纯 vector 模式不计 BM25）
    bm25_scores: dict[str, float] = {}
    bm25_ranks: dict[str, int] = {}
    if mode in {"hybrid", "bm25"}:
        bm25_candidates = _bm25_search_candidates(query, len(cache.records))
        for rank, (rec, score_val) in enumerate(bm25_candidates, start=1):
            if rec.chunk_uid in exact_uids:
                bm25_scores[rec.chunk_uid] = score_val
                bm25_ranks[rec.chunk_uid] = rank

    # 计算精确命中切片的向量真实相似度与排名（纯 bm25 模式不计向量，且不受低分阈值误杀）
    vector_scores: dict[str, float] = {}
    vector_ranks: dict[str, int] = {}
    if mode in {"hybrid", "vector"}:
        try:
            query_vector = embed_query(query)
        except EmbeddingServiceError as exc:
            raise RetrievalServiceError(str(exc)) from exc

        vec_candidates, raw_vec_map = _vector_search_candidates(
            query_vector=query_vector,
            candidate_k=len(cache.records),
            min_score=None,
        )
        for rank, (rec, sim) in enumerate(vec_candidates, start=1):
            if rec.chunk_uid in exact_uids:
                vector_scores[rec.chunk_uid] = sim
                vector_ranks[rec.chunk_uid] = rank

        missing_uids = [uid for uid in records_by_uid if uid not in vector_scores]
        if missing_uids:
            extra_map = _compute_vector_scores_for_uids(query_vector, missing_uids)
            for uid, sim in extra_map.items():
                vector_scores[uid] = sim
        for uid in records_by_uid:
            if uid not in vector_scores and uid in raw_vec_map:
                vector_scores[uid] = raw_vec_map[uid]

    rrf_k = settings.RAG_RRF_K
    scored_items: list[tuple[float, SearchResultItem]] = []
    for uid, rec in records_by_uid.items():
        v_score = round(vector_scores[uid], 4) if uid in vector_scores else None
        b_score = round(bm25_scores.get(uid, 0.0), 4) if mode in {"hybrid", "bm25"} else None
        v_rank = vector_ranks.get(uid)
        b_rank = bm25_ranks.get(uid)

        if mode == "vector":
            final_score = v_score if v_score is not None else 0.0
        elif mode == "bm25":
            final_score = b_score if b_score is not None else 0.0
        else:
            rrf_val = 0.0
            if v_rank is not None:
                rrf_val += 1.0 / (rrf_k + v_rank)
            if b_rank is not None:
                rrf_val += 1.0 / (rrf_k + b_rank)
            final_score = round(rrf_val, 6)

        scored_items.append(
            (
                final_score,
                SearchResultItem(
                    doc_id=rec.doc_id,
                    filename=rec.filename,
                    chunk_index=rec.chunk_index,
                    page=rec.page,
                    content=rec.content,
                    score=final_score,
                    vector_score=v_score,
                    bm25_score=b_score,
                    vector_rank=v_rank,
                    bm25_rank=b_rank,
                ),
            )
        )

    scored_items.sort(key=lambda pair: (-pair[0], pair[1].filename, pair[1].chunk_index))
    return [item for _, item in scored_items[:top_k]]


def search(
    query: str,
    top_k: int | None = None,
    mode: SearchMode = "hybrid",
) -> list[SearchResultItem]:
    """执行知识库检索，支持 hybrid（向量 + BM25 + RRF 融合）、vector 与 bm25 三种模式。"""
    cleaned_query = query.strip()
    if not cleaned_query:
        raise RetrievalServiceError("检索 query 不能为空")

    resolved_top_k = top_k if top_k is not None else settings.RAG_TOP_K
    if resolved_top_k <= 0:
        raise RetrievalServiceError("top_k 必须为正整数")

    if mode not in {"hybrid", "vector", "bm25"}:
        raise RetrievalServiceError(f"不支持的检索模式 '{mode}'，仅支持 hybrid / vector / bm25")

    # 若查询含明确文档编号且库中存在字面精确命中切片，直接优先返回精确命中的切片集合
    exact_code_uids = _find_exact_doc_code_uids(cleaned_query)
    if exact_code_uids:
        return _search_exact_doc_codes(
            query=cleaned_query,
            exact_uids=exact_code_uids,
            top_k=resolved_top_k,
            mode=mode,
        )

    # 两路各召回至少 max(top_k * 2, 6) 条候选切片以保证 RRF 融合充分覆盖
    candidate_k = max(resolved_top_k * 2, 6)
    min_vector_score = settings.RAG_MIN_VECTOR_SCORE

    if mode == "bm25":
        bm25_candidates = _bm25_search_candidates(cleaned_query, candidate_k)
        return [
            SearchResultItem(
                doc_id=record.doc_id,
                filename=record.filename,
                chunk_index=record.chunk_index,
                page=record.page,
                content=record.content,
                score=round(bm25_score, 4),
                vector_score=None,
                bm25_score=round(bm25_score, 4),
                vector_rank=None,
                bm25_rank=rank,
            )
            for rank, (record, bm25_score) in enumerate(bm25_candidates[:resolved_top_k], start=1)
        ]

    # vector 与 hybrid 模式均需先计算查询向量
    collection = get_knowledge_collection()
    if collection.count() == 0:
        return []

    try:
        query_vector = embed_query(cleaned_query)
    except EmbeddingServiceError as exc:
        raise RetrievalServiceError(str(exc)) from exc

    # 向量路召回并应用 RAG_MIN_VECTOR_SCORE 最低相似度阈值过滤
    vec_candidates, raw_vec_score_map = _vector_search_candidates(
        query_vector=query_vector,
        candidate_k=candidate_k,
        min_score=min_vector_score,
    )

    if mode == "vector":
        return [
            SearchResultItem(
                doc_id=record.doc_id,
                filename=record.filename,
                chunk_index=record.chunk_index,
                page=record.page,
                content=record.content,
                score=round(similarity, 4),
                vector_score=round(similarity, 4),
                bm25_score=None,
                vector_rank=rank,
                bm25_rank=None,
            )
            for rank, (record, similarity) in enumerate(vec_candidates[:resolved_top_k], start=1)
        ]

    # mode == "hybrid"：执行 BM25 路召回并与向量路按 RRF 公式合并
    bm25_candidates = _bm25_search_candidates(cleaned_query, candidate_k)
    if not vec_candidates and not bm25_candidates:
        return []

    rrf_k = settings.RAG_RRF_K
    records_by_uid: dict[str, _StoredChunk] = {}
    rrf_scores: dict[str, float] = defaultdict(float)
    vector_ranks: dict[str, int] = {}
    bm25_ranks: dict[str, int] = {}
    vector_scores: dict[str, float] = {}
    bm25_scores: dict[str, float] = {}

    for rank, (record, similarity) in enumerate(vec_candidates, start=1):
        uid = record.chunk_uid
        records_by_uid[uid] = record
        vector_ranks[uid] = rank
        vector_scores[uid] = similarity
        rrf_scores[uid] += 1.0 / (rrf_k + rank)

    for rank, (record, bm25_val) in enumerate(bm25_candidates, start=1):
        uid = record.chunk_uid
        records_by_uid[uid] = record
        bm25_ranks[uid] = rank
        bm25_scores[uid] = bm25_val
        rrf_scores[uid] += 1.0 / (rrf_k + rank)

    # 为仅由 BM25 召回的候选切片补全真实余弦相似度，便于在最终结果阶段统一做低相关过滤
    missing_vec_uids: list[str] = []
    for uid in records_by_uid:
        if uid in vector_scores:
            continue
        if uid in raw_vec_score_map:
            vector_scores[uid] = raw_vec_score_map[uid]
        else:
            missing_vec_uids.append(uid)

    if missing_vec_uids:
        vector_scores.update(_compute_vector_scores_for_uids(query_vector, missing_vec_uids))

    # 在最终结果阶段剔除低于 RAG_MIN_VECTOR_SCORE 的低相关噪声切片（宁缺毋滥，不强行凑满 top_k）
    qualified_uids = [
        uid
        for uid in rrf_scores
        if vector_scores.get(uid, 0.0) >= min_vector_score
    ]
    if not qualified_uids:
        return []

    # 按 RRF 总分降序排列；同分时优先向量相似度更高的结果
    sorted_uids = sorted(
        qualified_uids,
        key=lambda uid: (
            -rrf_scores[uid],
            -vector_scores.get(uid, 0.0),
            -bm25_scores.get(uid, 0.0),
            records_by_uid[uid].filename,
            records_by_uid[uid].chunk_index,
        ),
    )

    # 相对弱尾过滤：非 Top 1 候选项若向量分明显跌落且 BM25 显著偏弱，则视为同主题边缘凑数噪声剔除
    top1_uid = sorted_uids[0]
    top1_vec = vector_scores.get(top1_uid, 0.0)
    top1_bm25 = bm25_scores.get(top1_uid, 0.0)

    filtered_uids: list[str] = [top1_uid]
    for uid in sorted_uids[1:]:
        v_val = vector_scores.get(uid, 0.0)
        b_val = bm25_scores.get(uid, 0.0)
        is_weak_vector = (top1_vec - v_val) > _HYBRID_MAX_VECTOR_DROP
        is_weak_bm25 = top1_bm25 > 0.0 and b_val < (top1_bm25 * _HYBRID_MIN_BM25_RATIO)
        if is_weak_vector and is_weak_bm25:
            continue
        filtered_uids.append(uid)

    results: list[SearchResultItem] = []
    for uid in filtered_uids[:resolved_top_k]:
        record = records_by_uid[uid]
        results.append(
            SearchResultItem(
                doc_id=record.doc_id,
                filename=record.filename,
                chunk_index=record.chunk_index,
                page=record.page,
                content=record.content,
                score=round(rrf_scores[uid], 6),
                vector_score=round(vector_scores.get(uid, 0.0), 4),
                bm25_score=round(bm25_scores.get(uid, 0.0), 4),
                vector_rank=vector_ranks.get(uid),
                bm25_rank=bm25_ranks.get(uid),
            )
        )
    return results
