"""本地 Chroma 向量数据库客户端与集合管理模块。

采用线程安全的懒初始化单例模式管理 PersistentClient 与知识库集合，
避免应用启动阶段提前产生磁盘 IO 或反复建立连接。
"""

from pathlib import Path
import threading

import chromadb
from chromadb.api import ClientAPI
from chromadb.api.models.Collection import Collection

from app.core.config import BASE_DIR, settings

# 使用可重入锁，避免 get_knowledge_collection 内部调用 get_chroma_client 时发生同线程重入死锁
_chroma_lock = threading.RLock()
_chroma_client: ClientAPI | None = None
_knowledge_collection: Collection | None = None


def _resolve_persist_dir() -> Path:
    """将配置中的持久化目录解析为绝对路径并确保目录存在。"""
    raw_dir = Path(settings.CHROMA_PERSIST_DIR)
    persist_dir = raw_dir if raw_dir.is_absolute() else (BASE_DIR / raw_dir).resolve()
    persist_dir.mkdir(parents=True, exist_ok=True)
    return persist_dir


def get_chroma_client() -> ClientAPI:
    """获取或懒初始化本地持久化 Chroma 客户端单例。"""
    global _chroma_client
    if _chroma_client is None:
        with _chroma_lock:
            if _chroma_client is None:
                persist_path = _resolve_persist_dir()
                _chroma_client = chromadb.PersistentClient(path=str(persist_path))
    return _chroma_client


def get_knowledge_collection() -> Collection:
    """获取或创建企业知识库向量集合（显式指定余弦距离空间）。"""
    global _knowledge_collection
    if _knowledge_collection is None:
        with _chroma_lock:
            if _knowledge_collection is None:
                client = get_chroma_client()
                _knowledge_collection = client.get_or_create_collection(
                    name=settings.CHROMA_COLLECTION_NAME,
                    metadata={"hnsw:space": "cosine"},
                )
    return _knowledge_collection


def reset_knowledge_collection() -> Collection:
    """彻底删除并重建企业知识库 Chroma 集合（供 V2.0 --reset 洁净推倒重建使用）。"""
    global _knowledge_collection
    with _chroma_lock:
        client = get_chroma_client()
        try:
            client.delete_collection(name=settings.CHROMA_COLLECTION_NAME)
        except Exception:
            pass
        _knowledge_collection = client.get_or_create_collection(
            name=settings.CHROMA_COLLECTION_NAME,
            metadata={"hnsw:space": "cosine"},
        )
        return _knowledge_collection
