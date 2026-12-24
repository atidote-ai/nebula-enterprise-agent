"""Redis 异步连接管理与账号级会话隔离 Key 规范模块（V1.0）。

基于 redis.asyncio 维护进程级连接池客户端，并统一定义账号级会话硬隔离的 Redis Key 构造规范：
- chat:history:{session_id}        : 单会话问答消息列表（Redis List）
- chat:sessions:meta               : 会话元数据哈希表（含 owner_username 归属账号、title、updated_at、message_count）
- chat:user_sessions:{username}    : 账号专属会话倒序索引（Redis ZSet，彻底按登录账号隔离会话列表）
"""

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from app.core.config import settings

# Redis 账号级会话隔离 Key 常量规范
HISTORY_KEY_PREFIX = "chat:history:"
SESSION_META_KEY = "chat:sessions:meta"
USER_SESSIONS_INDEX_PREFIX = "chat:user_sessions:"

# 全局单例异步 Redis 客户端（内部自带连接池，适合 FastAPI 异步并发复用）
_redis_client: aioredis.Redis | None = None


def build_history_key(session_id: str) -> str:
    """构造单会话消息列表对应的 Redis List Key。"""
    return f"{HISTORY_KEY_PREFIX}{session_id}"


def build_user_sessions_key(username: str) -> str:
    """构造指定登录账号专属会话索引对应的 Redis ZSet Key。"""
    cleaned = (username or "").strip()
    if not cleaned:
        raise ValueError("username 不能为空")
    return f"{USER_SESSIONS_INDEX_PREFIX}{cleaned}"


def get_redis_client() -> aioredis.Redis:
    """获取异步 Redis 客户端实例，首次调用时按配置懒初始化。"""
    global _redis_client
    if _redis_client is None:
        _redis_client = aioredis.from_url(
            settings.redis_url,
            encoding="utf-8",
            decode_responses=True,  # 自动解码为 str，避免业务层反复 decode
            socket_connect_timeout=3,
            socket_timeout=5,
        )
    return _redis_client


async def ping_redis() -> bool:
    """检查 Redis 服务是否连通，异常时返回 False 而不抛出未捕获错误。"""
    try:
        client = get_redis_client()
        return bool(await client.ping())
    except (RedisError, OSError):
        return False


async def close_redis() -> None:
    """关闭全局 Redis 客户端并释放底层连接池资源。"""
    global _redis_client
    if _redis_client is not None:
        await _redis_client.aclose()
        _redis_client = None
