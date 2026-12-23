"""本地文本向量化（Embedding）服务模块。

基于 FastEmbed 封装线程安全的懒初始化模型单例，对外提供批量文档向量化与单条查询向量化能力。
"""

import re
import threading

from fastembed import TextEmbedding

from app.core.config import settings

_embedding_lock = threading.Lock()
_embedding_model: TextEmbedding | None = None

# 合并连续空白字符，减少无意义换行与制表符对向量表征的干扰
_WHITESPACE_RE = re.compile(r"\s+")


class EmbeddingServiceError(Exception):
    """向量化模型加载或推理失败时抛出的业务异常。"""


def _clean_text(text: str) -> str:
    """对输入文本执行基础空白清洗，保持中文与标点语义完整。"""
    return _WHITESPACE_RE.sub(" ", text).strip()


def get_embedding_model() -> TextEmbedding:
    """获取或懒初始化 FastEmbed 文本向量模型单例。"""
    global _embedding_model
    if _embedding_model is None:
        with _embedding_lock:
            if _embedding_model is None:
                try:
                    _embedding_model = TextEmbedding(model_name=settings.EMBEDDING_MODEL_NAME)
                except Exception as exc:
                    raise EmbeddingServiceError(
                        f"初始化向量模型 '{settings.EMBEDDING_MODEL_NAME}' 失败：{exc}"
                    ) from exc
    return _embedding_model


def embed_texts(texts: list[str]) -> list[list[float]]:
    """将一批文档切片文本转换为浮点向量列表。"""
    if not texts:
        return []

    cleaned_texts = [_clean_text(item) for item in texts]
    if any(not item for item in cleaned_texts):
        raise EmbeddingServiceError("待向量化的文本列表中包含空字符串")

    model = get_embedding_model()
    try:
        # 优先使用 passage_embed（若支持）或标准 embed 对文档正文编码
        vectors = model.passage_embed(cleaned_texts) if hasattr(model, "passage_embed") else model.embed(cleaned_texts)
        return [vec.tolist() for vec in vectors]
    except Exception as exc:
        raise EmbeddingServiceError(f"批量文档向量化失败：{exc}") from exc


def embed_query(query: str) -> list[float]:
    """将单条检索问句清洗并转换为查询向量。"""
    cleaned_query = _clean_text(query)
    if not cleaned_query:
        raise EmbeddingServiceError("检索查询内容不能为空")

    model = get_embedding_model()
    try:
        # BGE 等非对称检索模型优先使用 query_embed，提升短查询与长切片的语义匹配度
        if hasattr(model, "query_embed"):
            vectors = list(model.query_embed([cleaned_query]))
        else:
            vectors = list(model.embed([cleaned_query]))
        if not vectors:
            raise EmbeddingServiceError("向量模型未返回有效的查询向量")
        return vectors[0].tolist()
    except EmbeddingServiceError:
        raise
    except Exception as exc:
        raise EmbeddingServiceError(f"查询文本向量化失败：{exc}") from exc
