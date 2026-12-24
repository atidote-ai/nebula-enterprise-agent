"""基于 Redis 的账号级硬隔离多轮对话记忆与会话元数据索引服务层（V1.0）。

安全隔离设计：
1. 每个会话在 `chat:sessions:meta` 中强制记录 `owner_username`；
2. 每个登录账号维护独立有序索引 `chat:user_sessions:{username}`，`list_sessions` 仅返回本人会话；
3. 读取历史、继续对话、清空或删除任意已有 `session_id` 前必须通过 `verify_session_ownership` 校验，
   一旦发现该会话归属其他账号，立即抛出 `SessionForbiddenError`（映射 HTTP 403），彻底根治跨账号串会话。
"""

from datetime import datetime
import json
import re
from typing import Any

from redis.exceptions import RedisError

from app.core.config import settings
from app.db.redis_client import (
    HISTORY_KEY_PREFIX,
    SESSION_META_KEY,
    USER_SESSIONS_INDEX_PREFIX,
    build_history_key,
    build_user_sessions_key,
    get_redis_client,
)

# 会话默认自动标题约束
DEFAULT_SESSION_TITLE = "新对话"
SESSION_TITLE_MAX_LENGTH = 18

# 匹配需要清理的冗余中英文标点（保留数字中的小数点，避免破坏版本号/金额等表达）
_TITLE_PUNCTUATION_RE = re.compile(
    r"[，。！？；：、,!?;:'\"“”‘’()（）【】\[\]{}《》<>~～…—·`]|(?<!\d)\.(?!\d)"
)


class MemoryServiceError(Exception):
    """对话记忆存储异常（对应 HTTP 503）。"""


class SessionForbiddenError(Exception):
    """跨账号访问他人会话时抛出的越权拦截异常（对应 HTTP 403）。"""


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

    no_breaks = first_user_message.replace("\r", " ").replace("\n", " ").replace("\t", " ")
    no_punct = _TITLE_PUNCTUATION_RE.sub(" ", no_breaks)
    collapsed = re.sub(r"\s+", " ", no_punct).strip()
    if not collapsed:
        return DEFAULT_SESSION_TITLE

    if len(collapsed) > max_length:
        collapsed = collapsed[:max_length].strip()

    return collapsed or DEFAULT_SESSION_TITLE


async def verify_session_ownership(
    session_id: str,
    owner_username: str,
) -> dict[str, Any] | None:
    """强校验会话归属权：若会话已存在且不属于当前登录账号，抛出 SessionForbiddenError（403）。

    Returns:
        - 若会话存在且归属当前用户，返回解析后的元数据字典；
        - 若会话尚不存在或消息已过期失效（并自动清理残留元数据），返回 None。
    """
    cleaned_user = (owner_username or "").strip()
    if not cleaned_user:
        raise SessionForbiddenError("缺少有效的当前登录账号，拒绝访问会话")

    key = build_history_key(session_id)
    try:
        client = get_redis_client()
        async with client.pipeline(transaction=False) as pipe:
            pipe.hget(SESSION_META_KEY, session_id)
            pipe.llen(key)
            meta_raw, msg_len = await pipe.execute()
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 校验会话归属失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("校验会话权限失败，请检查 Redis 服务是否正常运行") from exc

    active_len = int(msg_len or 0)
    meta_obj: dict[str, Any] | None = None
    if meta_raw:
        try:
            parsed = json.loads(meta_raw)
            if isinstance(parsed, dict):
                meta_obj = parsed
        except json.JSONDecodeError:
            meta_obj = None

    # 消息已因 TTL 过期或被删空：清理僵尸元数据，允许重新创建
    if active_len <= 0:
        if meta_raw is not None:
            try:
                old_owner = str((meta_obj or {}).get("owner_username") or "").strip()
                async with client.pipeline(transaction=False) as cleanup_pipe:
                    cleanup_pipe.hdel(SESSION_META_KEY, session_id)
                    if old_owner:
                        cleanup_pipe.zrem(build_user_sessions_key(old_owner), session_id)
                    await cleanup_pipe.execute()
            except (RedisError, OSError):
                pass
        return None

    # 活跃会话必须存在明确归属且严格等于当前登录账号（同时阻断旧版无主会话越权读取）
    meta_owner = str((meta_obj or {}).get("owner_username") or "").strip()
    if meta_owner != cleaned_user:
        raise SessionForbiddenError(
            f"无权访问会话 {session_id}：该会话归属其他账号，已按账号级隔离策略拦截"
        )

    return meta_obj


async def get_history(session_id: str, owner_username: str) -> list[dict[str, str]]:
    """校验归属权后，读取当前账号指定会话的最近历史消息列表（按从旧到新顺序返回）。"""
    await verify_session_ownership(session_id, owner_username)
    key = build_history_key(session_id)
    max_messages = _max_message_count()

    try:
        client = get_redis_client()
        raw_items = await client.lrange(key, -max_messages, -1)
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 读取会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("读取会话历史失败，请检查 Redis 服务是否正常运行") from exc

    messages: list[dict[str, str]] = []
    for raw in raw_items:
        try:
            item = json.loads(raw)
        except json.JSONDecodeError:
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
    owner_username: str,
) -> None:
    """校验归属权后追加一轮完整问答，刷新 TTL 并更新当前账号专属会话索引。"""
    cleaned_user = (owner_username or "").strip()
    existing_meta = await verify_session_ownership(session_id, cleaned_user)

    key = build_history_key(session_id)
    user_index_key = build_user_sessions_key(cleaned_user)
    max_messages = _max_message_count()

    user_item = json.dumps({"role": "user", "content": user_message}, ensure_ascii=False)
    assistant_item = json.dumps(
        {"role": "assistant", "content": assistant_message},
        ensure_ascii=False,
    )

    try:
        client = get_redis_client()
        current_len = int(await client.llen(key) or 0)

        title: str | None = None
        if current_len > 0 and existing_meta:
            existing_title = existing_meta.get("title")
            if isinstance(existing_title, str) and existing_title.strip():
                title = existing_title.strip()

        if not title:
            title = build_session_title(user_message)

        now_dt = datetime.now().astimezone()
        updated_at = now_dt.isoformat(timespec="milliseconds")
        updated_ts = now_dt.timestamp()
        new_message_count = min(current_len + 2, max_messages)

        meta_payload = json.dumps(
            {
                "session_id": session_id,
                "owner_username": cleaned_user,
                "title": title,
                "updated_at": updated_at,
                "message_count": new_message_count,
            },
            ensure_ascii=False,
        )

        # 使用事务管道将消息追加、窗口裁剪、TTL 续期及账号专属索引更新打包原子执行
        async with client.pipeline(transaction=True) as pipe:
            pipe.rpush(key, user_item, assistant_item)
            pipe.ltrim(key, -max_messages, -1)
            pipe.expire(key, settings.chat_session_ttl)
            pipe.hset(SESSION_META_KEY, session_id, meta_payload)
            pipe.zadd(user_index_key, {session_id: updated_ts})
            await pipe.execute()
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 写入会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("保存会话历史失败，请检查 Redis 服务是否正常运行") from exc


async def list_sessions(owner_username: str) -> list[dict[str, Any]]:
    """按 updated_at 倒序仅返回当前登录账号自己的活跃会话元数据列表，并惰性清理僵尸索引。"""
    cleaned_user = (owner_username or "").strip()
    if not cleaned_user:
        return []

    user_index_key = build_user_sessions_key(cleaned_user)
    try:
        client = get_redis_client()
        ordered_ids: list[str] = await client.zrevrange(user_index_key, 0, -1)
        if not ordered_ids:
            return []

        async with client.pipeline(transaction=False) as pipe:
            pipe.hmget(SESSION_META_KEY, ordered_ids)
            for sid in ordered_ids:
                pipe.llen(build_history_key(sid))
            pipe_results = await pipe.execute()

        raw_metas: list[str | None] = pipe_results[0]
        lengths: list[int] = pipe_results[1:]

        active_sessions: list[dict[str, Any]] = []
        stale_index_ids: list[str] = []
        stale_meta_ids: list[str] = []

        for sid, raw_meta, msg_len in zip(ordered_ids, raw_metas, lengths):
            actual_count = int(msg_len or 0)
            meta_obj: dict[str, Any] = {}
            if raw_meta:
                try:
                    parsed = json.loads(raw_meta)
                    if isinstance(parsed, dict):
                        meta_obj = parsed
                except json.JSONDecodeError:
                    meta_obj = {}

            meta_owner = str(meta_obj.get("owner_username") or "").strip()
            if actual_count <= 0:
                stale_index_ids.append(sid)
                if not meta_owner or meta_owner == cleaned_user:
                    stale_meta_ids.append(sid)
                continue

            if meta_owner != cleaned_user:
                # 防御性隔离：若索引中混入非本人会话 ID，直接从本人索引移除且绝不返回
                stale_index_ids.append(sid)
                continue

            title = str(meta_obj.get("title") or "").strip() or DEFAULT_SESSION_TITLE
            updated_at = (
                str(meta_obj.get("updated_at") or "").strip()
                or datetime.now().astimezone().isoformat(timespec="milliseconds")
            )
            active_sessions.append(
                {
                    "session_id": sid,
                    "owner_username": cleaned_user,
                    "title": title,
                    "updated_at": updated_at,
                    "message_count": actual_count,
                }
            )

        if stale_index_ids or stale_meta_ids:
            async with client.pipeline(transaction=False) as cleanup_pipe:
                if stale_index_ids:
                    cleanup_pipe.zrem(user_index_key, *stale_index_ids)
                if stale_meta_ids:
                    cleanup_pipe.hdel(SESSION_META_KEY, *stale_meta_ids)
                await cleanup_pipe.execute()

        return active_sessions
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 查询会话列表失败 owner={cleaned_user}: {exc}", flush=True)
        raise MemoryServiceError("获取会话列表失败，请检查 Redis 服务是否正常运行") from exc


async def clear_history(session_id: str, owner_username: str) -> bool:
    """校验归属权后，清空指定会话的历史记录并同步清理元数据与账号专属索引。"""
    cleaned_user = (owner_username or "").strip()
    await verify_session_ownership(session_id, cleaned_user)

    key = build_history_key(session_id)
    user_index_key = build_user_sessions_key(cleaned_user)
    try:
        client = get_redis_client()
        async with client.pipeline(transaction=True) as pipe:
            pipe.delete(key)
            pipe.hdel(SESSION_META_KEY, session_id)
            pipe.zrem(user_index_key, session_id)
            results = await pipe.execute()
        return any(bool(item) for item in results)
    except (RedisError, OSError) as exc:
        print(f"[REDIS ERROR] 清空会话记忆失败 session_id={session_id}: {exc}", flush=True)
        raise MemoryServiceError("清空会话历史失败，请检查 Redis 服务是否正常运行") from exc


async def delete_session(session_id: str, owner_username: str) -> bool:
    """校验归属权后，同步删除指定会话的消息记录与账号级元数据索引。"""
    return await clear_history(session_id, owner_username)


__all__ = [
    "DEFAULT_SESSION_TITLE",
    "HISTORY_KEY_PREFIX",
    "MemoryServiceError",
    "SESSION_META_KEY",
    "SESSION_TITLE_MAX_LENGTH",
    "SessionForbiddenError",
    "USER_SESSIONS_INDEX_PREFIX",
    "append_round",
    "build_session_title",
    "clear_history",
    "delete_session",
    "get_history",
    "list_sessions",
    "verify_session_ownership",
]
