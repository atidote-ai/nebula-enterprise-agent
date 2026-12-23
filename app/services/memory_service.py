"""基于 Redis 的多轮对话记忆服务层。

使用 Redis List 按时间顺序保存每个会话的问答消息，并通过滑动窗口（LTRIM）
控制上下文长度、通过 TTL（EXPIRE）自动清理长期不活跃的会话。
"""

import json

from redis.exceptions import RedisError

from app.core.config import settings
from app.db.redis_client import get_redis_client

# Redis Key 命名规范：chat:history:{session_id}
HISTORY_KEY_PREFIX = "chat:history:"


class MemoryServiceError(Exception):
    """对话记忆存储异常，用于向上层返回清晰的中文错误提示。"""


def _build_history_key(session_id: str) -> str:
    """构造指定会话对应的 Redis List Key。"""
    return f"{HISTORY_KEY_PREFIX}{session_id}"


def _max_message_count() -> int:
    """计算滑动窗口允许保留的最大消息条数（1 轮对话 = 2 条消息）。"""
    return settings.chat_max_history_rounds * 2


async def get_history(session_id: str) -> list[dict[str, str]]:
    """读取指定会话的最近历史消息列表（按从旧到新顺序返回）。"""
    key = _build_history_key(session_id)
    max_messages = _max_message_count()

    try:
        client = get_redis_client()
        # 负索引切片仅拉取尾部最近 max_messages 条，保证上下文不会超长
        raw_items = await client.lrange(key, -max_messages, -1)
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 读取会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("读取会话历史失败，请检查 Redis 服务是否正常运行") from exc

    messages: list[dict[str, str]] = []
    for raw in raw_items:
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
            # 容错跳过异常脏数据，避免单条损坏导致整段会话不可用
            continue

        role = item.get("role")
        content = item.get("content")
        if role in ("user", "assistant") and isinstance(content, str):
            messages.append({"role": role, "content": content})

    return messages


async def append_round(
    session_id: str,
    user_message: str,
    assistant_message: str,
) -> None:
    """追加一轮完整问答，执行滑动窗口裁剪并刷新会话过期时间。"""
    key = _build_history_key(session_id)
    max_messages = _max_message_count()

    user_item = json.dumps({"role": "user", "content": user_message}, ensure_ascii=False)
    assistant_item = json.dumps(
        {"role": "assistant", "content": assistant_message},
        ensure_ascii=False,
    )

    try:
        client = get_redis_client()
        # 使用事务管道将追加、裁剪与续期打包执行，保证原子性并减少网络往返
        async with client.pipeline(transaction=True) as pipe:
            pipe.rpush(key, user_item, assistant_item)
            pipe.ltrim(key, -max_messages, -1)
            pipe.expire(key, settings.chat_session_ttl)
            await pipe.execute()
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 写入会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("保存会话历史失败，请检查 Redis 服务是否正常运行") from exc


async def clear_history(session_id: str) -> bool:
    """清空指定会话的历史记录，返回是否实际删除了已有会话。"""
    key = _build_history_key(session_id)
    try:
        client = get_redis_client()
        deleted = await client.delete(key)
        return bool(deleted)
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 清空会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("清空会话历史失败，请检查 Redis 服务是否正常运行") from exc
