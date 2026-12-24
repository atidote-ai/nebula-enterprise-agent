"""基于 Redis 的多轮对话记忆与会话元数据索引服务层。

使用 Redis List（chat:history:{session_id}）按时间顺序保存每个会话的洁净问答消息，
并通过独立的 Redis Hash + ZSet 索引维护多会话元数据（session_id、title、updated_at、message_count），
做到不污染原有消息列表、不破坏历史查询契约，同时支持按最近更新时间倒序展示与同步清理。
"""

from datetime import datetime
import json
import re
from typing import Any

from redis.exceptions import RedisError

from app.core.config import settings
from app.db.redis_client import get_redis_client

# Redis Key 命名规范：单会话消息列表与独立会话元数据索引完全解耦
HISTORY_KEY_PREFIX = "chat:history:"
SESSION_META_KEY = "chat:sessions:meta"
SESSION_INDEX_KEY = "chat:sessions:index"

# 会话默认自动标题约束
DEFAULT_SESSION_TITLE = "新对话"
SESSION_TITLE_MAX_LENGTH = 18

# 匹配需要清理的冗余中英文标点（保留数字中的小数点，避免破坏版本号/金额等表达）
_TITLE_PUNCTUATION_RE = re.compile(
    r"[，。！？；：、,!?;:'\"“”‘’()（）【】\[\]{}《》<>~～…—·`]|(?<!\d)\.(?!\d)"
)


class MemoryServiceError(Exception):
    """对话记忆存储异常，用于向上层返回清晰的中文错误提示。"""


def _build_history_key(session_id: str) -> str:
    """构造指定会话对应的 Redis List Key。"""
    return f"{HISTORY_KEY_PREFIX}{session_id}"


def _max_message_count() -> int:
    """计算滑动窗口允许保留的最大消息条数（1 轮对话 = 2 条消息）。"""
    return settings.chat_max_history_rounds * 2


def build_session_title(
    first_user_message: str,
    max_length: int = SESSION_TITLE_MAX_LENGTH,
) -> str:
    """清洗并截断首条用户提问，生成简洁的默认会话标题（不超过 18 字、无换行与多余标点）。"""
    if not first_user_message:
        return DEFAULT_SESSION_TITLE

    # 去除换行符与制表符，清洗多余标点并合并连续空白
    no_breaks = first_user_message.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    no_punct = _TITLE_PUNCTUATION_RE.sub(" ", no_breaks)
    collapsed = re.sub(r"\s+", " ", no_punct).strip()
    if not collapsed:
        return DEFAULT_SESSION_TITLE

    if len(collapsed) > max_length:
        collapsed = collapsed[:max_length].strip()

    return collapsed or DEFAULT_SESSION_TITLE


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
    """追加一轮完整问答，执行滑动窗口裁剪、刷新 TTL，并同步更新独立会话元数据索引。"""
    key = _build_history_key(session_id)
    max_messages = _max_message_count()

    user_item = json.dumps({"role": "user", "content": user_message}, ensure_ascii=False)
    assistant_item = json.dumps(
        {"role": "assistant", "content": assistant_message},
        ensure_ascii=False,
    )

    try:
        client = get_redis_client()

        # 读取已有会话元数据与当前消息数，仅在新会话首次写入时按首条提问自动命名
        existing_meta_raw, current_len = await client.hget(SESSION_META_KEY, session_id), await client.llen(key)

        title: str | None = None
        if current_len > 0 and existing_meta_raw:
            try:
                existing_meta = json.loads(existing_meta_raw)
                existing_title = existing_meta.get("title")
                if isinstance(existing_title, str) and existing_title.strip():
                    title = existing_title.strip()
            except json.JSONDecodeError:
                title = None

        if not title:
            title = build_session_title(user_message)

        now_dt = datetime.now().astimezone()
        updated_at = now_dt.isoformat(timespec="milliseconds")
        updated_ts = now_dt.timestamp()
        new_message_count = min(int(current_len) + 2, max_messages)

        meta_payload = json.dumps(
            {
                "session_id": session_id,
                "title": title,
                "updated_at": updated_at,
                "message_count": new_message_count,
            },
            ensure_ascii=False,
        )

        # 使用事务管道将消息追加、窗口裁剪、TTL 续期及独立元数据索引更新打包原子执行
        async with client.pipeline(transaction=True) as pipe:
            pipe.rpush(key, user_item, assistant_item)
            pipe.ltrim(key, -max_messages, -1)
            pipe.expire(key, settings.chat_session_ttl)
            pipe.hset(SESSION_META_KEY, session_id, meta_payload)
            pipe.zadd(SESSION_INDEX_KEY, {session_id: updated_ts})
            await pipe.execute()
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 写入会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("保存会话历史失败，请检查 Redis 服务是否正常运行") from exc


async def list_sessions() -> list[dict[str, Any]]:
    """按 updated_at 倒序返回所有活跃会话元数据列表，并惰性清理已过期的僵尸索引。"""
    try:
        client = get_redis_client()
        ordered_ids: list[str] = await client.zrevrange(SESSION_INDEX_KEY, 0, -1)
        if not ordered_ids:
            return []

        # 批量读取各会话元数据与实际消息条数，减少 Redis 网络往返
        async with client.pipeline(transaction=False) as pipe:
            pipe.hmget(SESSION_META_KEY, ordered_ids)
            for sid in ordered_ids:
                pipe.llen(_build_history_key(sid))
            pipe_results = await pipe.execute()

        raw_metas: list[str | None] = pipe_results[0]
        lengths: list[int] = pipe_results[1:]

        active_sessions: list[dict[str, Any]] = []
        stale_session_ids: list[str] = []

        for sid, raw_meta, msg_len in zip(ordered_ids, raw_metas, lengths):
            actual_count = int(msg_len or 0)
            if actual_count <= 0:
                # 对应消息列表已因 TTL 过期或被外部删除，标记为僵尸索引以便清理
                stale_session_ids.append(sid)
                continue

            meta_obj: dict[str, Any] = {}
            if raw_meta:
                try:
                    parsed = json.loads(raw_meta)
                    if isinstance(parsed, dict):
                        meta_obj = parsed
                except json.JSONDecodeError:
                    meta_obj = {}

            title = str(meta_obj.get("title") or "").strip() or DEFAULT_SESSION_TITLE
            updated_at = (
                str(meta_obj.get("updated_at") or "").strip()
                or datetime.now().astimezone().isoformat(timespec="milliseconds")
            )
            active_sessions.append(
                {
                    "session_id": sid,
                    "title": title,
                    "updated_at": updated_at,
                    "message_count": actual_count,
                }
            )

        # 惰性清理已过期的元数据索引，避免残留空壳会话
        if stale_session_ids:
            async with client.pipeline(transaction=False) as cleanup_pipe:
                cleanup_pipe.zrem(SESSION_INDEX_KEY, *stale_session_ids)
                cleanup_pipe.hdel(SESSION_META_KEY, *stale_session_ids)
                await cleanup_pipe.execute()

        return active_sessions
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 查询会话列表失败: {exc}", flush=True)
        raise MemoryServiceError("获取会话列表失败，请检查 Redis 服务是否正常运行") from exc


async def clear_history(session_id: str) -> bool:
    """清空指定会话的历史记录并同步清理其元数据索引，返回是否实际删除了已有记录。"""
    key = _build_history_key(session_id)
    try:
        client = get_redis_client()
        async with client.pipeline(transaction=True) as pipe:
            pipe.delete(key)
            pipe.hdel(SESSION_META_KEY, session_id)
            pipe.zrem(SESSION_INDEX_KEY, session_id)
            results = await pipe.execute()
        return any(bool(item) for item in results)
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 清空会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("清空会话历史失败，请检查 Redis 服务是否正常运行") from exc


async def delete_session(session_id: str) -> bool:
    """同步删除指定会话的消息记录与元数据索引。"""
    return await clear_history(session_id)
