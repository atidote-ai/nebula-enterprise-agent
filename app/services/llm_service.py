"""大模型调用服务层（V0.1 ~ V0.7）。

封装基于 OpenAI 兼容协议的异步流式与非流式对话能力，统一处理配置校验、常见异常，
以及单次/全链路 Token 用量采集（支持流式 include_usage 与上游不支持时的优雅降级）。
"""

from collections.abc import AsyncGenerator
from contextvars import ContextVar, Token
from dataclasses import dataclass
import logging
from typing import Any

from openai import (
    APIConnectionError,
    APIError,
    APIStatusError,
    AsyncOpenAI,
    AuthenticationError,
    BadRequestError,
    RateLimitError,
    UnprocessableEntityError,
)

from app.core.config import settings

logger = logging.getLogger(__name__)

# 当调用方未传 system_prompt 时使用的默认角色设定
DEFAULT_SYSTEM_PROMPT = "你是一个专业、严谨、回答简洁清晰的企业级智能助手。"


class LLMServiceError(Exception):
    """大模型服务业务异常，统一携带面向调用方的清晰中文提示。"""


@dataclass
class TokenUsageAccumulator:
    """单次请求生命周期内的累计 Token 消耗统计器（串联路由、NL2SQL 生成/纠错与最终回答）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0

    def add(self, prompt_tokens: int, completion_tokens: int, total_tokens: int | None = None) -> None:
        """累加单次模型调用的 Token 消耗（防御负数与异常类型）。"""
        p = max(0, int(prompt_tokens or 0))
        c = max(0, int(completion_tokens or 0))
        t = max(0, int(total_tokens)) if total_tokens is not None else (p + c)
        if t == 0 and (p > 0 or c > 0):
            t = p + c
        self.prompt_tokens += p
        self.completion_tokens += c
        self.total_tokens += t

    def to_dict(self) -> dict[str, int]:
        """导出为字典便于审计落库或 SSE 指标推送。"""
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "total_tokens": self.total_tokens,
        }


# 当前协程任务上下文绑定的 Token 统计器，避免污染所有中间层函数签名
_active_token_tracker: ContextVar[TokenUsageAccumulator | None] = ContextVar(
    "active_token_tracker",
    default=None,
)


def set_token_tracker(tracker: TokenUsageAccumulator | None) -> Token[TokenUsageAccumulator | None]:
    """为当前异步请求上下文绑定 Token 累加器。"""
    return _active_token_tracker.set(tracker)


def reset_token_tracker(token: Token[TokenUsageAccumulator | None]) -> None:
    """安全恢复上下文变量（兼容异步生成器跨上下文关闭场景，不抛出 ValueError）。"""
    try:
        _active_token_tracker.reset(token)
    except ValueError:
        pass


def get_current_token_tracker() -> TokenUsageAccumulator | None:
    """获取当前请求上下文绑定的 Token 累加器。"""
    return _active_token_tracker.get()


def _extract_usage_counts(usage: Any) -> tuple[int, int, int] | None:
    """从 OpenAI 响应对象或流尾分片中提取 (prompt_tokens, completion_tokens, total_tokens)。"""
    if usage is None:
        return None
    try:
        if isinstance(usage, dict):
            raw_prompt = usage.get("prompt_tokens")
            raw_completion = usage.get("completion_tokens")
            raw_total = usage.get("total_tokens")
        else:
            raw_prompt = getattr(usage, "prompt_tokens", None)
            raw_completion = getattr(usage, "completion_tokens", None)
            raw_total = getattr(usage, "total_tokens", None)

        if raw_prompt is None and raw_completion is None and raw_total is None:
            return None

        p = max(0, int(raw_prompt or 0))
        c = max(0, int(raw_completion or 0))
        t = max(0, int(raw_total or 0))
        if t == 0 and (p > 0 or c > 0):
            t = p + c
        if p == 0 and c == 0 and t == 0:
            return None
        return p, c, t
    except (TypeError, ValueError):
        return None


def _estimate_text_tokens(text: str) -> int:
    """当上游网关未返回 usage 时的轻量 Token 估算器（纯本地计算，绝不抛出异常）。"""
    if not text:
        return 0
    cjk_chars = 0
    other_chars = 0
    for ch in text:
        code = ord(ch)
        if 0x4E00 <= code <= 0x9FFF or 0x3400 <= code <= 0x4DBF or 0x3000 <= code <= 0x303F:
            cjk_chars += 1
        elif not ch.isspace():
            other_chars += 1
    estimated = cjk_chars + (other_chars + 3) // 4
    return max(1, estimated) if (cjk_chars + other_chars) > 0 else 0


def _estimate_messages_tokens(messages: list[dict[str, str]]) -> int:
    """估算输入消息列表的 Prompt Token 数量。"""
    total = 0
    for item in messages:
        content = item.get("content") or ""
        total += _estimate_text_tokens(str(content)) + 4
    return total


def _record_usage(
    usage_tracker: TokenUsageAccumulator | None,
    usage_obj: Any,
    messages: list[dict[str, str]],
    output_text: str,
) -> None:
    """将精确 usage（或优雅降级估算值）记录到目标/当前上下文累加器中。"""
    tracker = usage_tracker if usage_tracker is not None else _active_token_tracker.get()
    if tracker is None:
        return

    try:
        parsed = _extract_usage_counts(usage_obj)
        if parsed is not None:
            tracker.add(*parsed)
            return

        # 上游网关未返回 usage 时优雅降级为轻量估算（无文本则记 0），绝不影响业务主流程
        if output_text or messages:
            est_prompt = _estimate_messages_tokens(messages)
            est_completion = _estimate_text_tokens(output_text)
            tracker.add(est_prompt, est_completion, est_prompt + est_completion)
    except Exception:
        logger.debug("Token 统计降级记录失败，已忽略", exc_info=True)


def _log_llm_exception(exc: Exception) -> None:
    """在后端终端打印原始异常类型与详细报错，便于排错留痕（严禁输出密钥）。"""
    exc_type = type(exc).__name__
    status_code = getattr(exc, "status_code", None)
    body = getattr(exc, "body", None)
    detail = str(exc)

    # 兜底脱敏：防止上游错误原文意外包含真实 API Key
    api_key = settings.llm_api_key
    if api_key:
        detail = detail.replace(api_key, "***")
        if body is not None:
            body = str(body).replace(api_key, "***")

    print(
        f"[LLM ERROR] type={exc_type} status_code={status_code} "
        f"base_url={settings.llm_base_url or '<default>'} model={settings.llm_model} "
        f"detail={detail} body={body}",
        flush=True,
    )


def _validate_llm_config() -> None:
    """校验大模型基础配置是否齐全，避免无效调用。"""
    api_key = settings.llm_api_key
    if not api_key or api_key == "your_api_key_here":
        raise LLMServiceError("大模型 API Key 未配置，请在项目根目录 .env 中设置 LLM_API_KEY")

    if not settings.llm_model:
        raise LLMServiceError("大模型名称未配置，请在项目根目录 .env 中设置 LLM_MODEL")


async def _create_chat_stream_with_usage_fallback(
    client: AsyncOpenAI,
    messages: list[dict[str, str]],
) -> Any:
    """创建流式响应并尝试请求 usage；若上游网关不支持 stream_options 则静默降级重试。"""
    try:
        return await client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            stream=True,
            stream_options={"include_usage": True},
        )
    except (BadRequestError, UnprocessableEntityError, TypeError) as exc:
        logger.warning("上游模型接口不支持 stream_options.include_usage，自动降级为标准流式：%s", exc)
        return await client.chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            stream=True,
        )
    except APIStatusError as exc:
        if getattr(exc, "status_code", None) in (400, 422):
            logger.warning("上游接口返回 %s，自动去除 stream_options 降级重试：%s", exc.status_code, exc)
            return await client.chat.completions.create(
                model=settings.llm_model,
                messages=messages,
                stream=True,
            )
        raise


async def stream_chat(
    message: str,
    system_prompt: str | None = None,
    history: list[dict[str, str]] | None = None,
    usage_tracker: TokenUsageAccumulator | None = None,
) -> AsyncGenerator[str, None]:
    """调用大模型接口并以异步生成器方式逐块产出文本内容，同时采集 Token 用量。

    Args:
        message: 用户当前输入的提问文本。
        system_prompt: 可选的系统提示词，不传或为空时使用默认提示词。
        history: 可选的多轮对话历史列表，元素格式为 {"role": "user"|"assistant", "content": "..."}。
        usage_tracker: 可选的显式 Token 统计器；未传时自动写入当前请求上下文统计器。

    Yields:
        str: 大模型实时生成的增量文本片段。

    Raises:
        LLMServiceError: 配置缺失或上游大模型调用异常时抛出。
    """
    _validate_llm_config()

    # 按 [system_prompt] + history + current_message 顺序组装多轮对话上下文
    effective_system_prompt = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
    messages: list[dict[str, str]] = [
        {"role": "system", "content": effective_system_prompt},
    ]
    if history:
        messages.extend(history)
    messages.append({"role": "user", "content": message})

    # 仅在配置了自定义地址时传入 base_url，否则使用 SDK 默认地址
    base_url = settings.llm_base_url or None
    latest_usage: Any = None
    output_chunks: list[str] = []

    try:
        # 使用异步上下文管理器，确保流结束或中断时自动释放底层 HTTP 连接
        async with AsyncOpenAI(
            api_key=settings.llm_api_key,
            base_url=base_url,
        ) as client:
            stream = await _create_chat_stream_with_usage_fallback(client, messages)

            async for chunk in stream:
                # 先捕获流尾（或分片）可能携带的 usage，避免因 choices 为空被跳过
                chunk_usage = getattr(chunk, "usage", None)
                if _extract_usage_counts(chunk_usage) is not None:
                    latest_usage = chunk_usage

                # 兼容部分厂商在流尾返回的统计分片（choices 可能为空）
                if not chunk.choices:
                    continue

                content = chunk.choices[0].delta.content
                if content:
                    output_chunks.append(content)
                    yield content

        # 流式正常结束后记入本次用量（上游未返回 usage 时优雅降级为估算值，绝不中断）
        _record_usage(
            usage_tracker=usage_tracker,
            usage_obj=latest_usage,
            messages=messages,
            output_text="".join(output_chunks),
        )

    except LLMServiceError:
        raise
    except AuthenticationError as exc:
        _log_llm_exception(exc)
        raise LLMServiceError("大模型鉴权失败，请检查 .env 中的 LLM_API_KEY 是否正确") from exc
    except RateLimitError as exc:
        _log_llm_exception(exc)
        raise LLMServiceError("大模型请求频率受限或账户额度不足，请稍后重试") from exc
    except APIConnectionError as exc:
        _log_llm_exception(exc)
        raise LLMServiceError("无法连接到大模型服务，请检查网络或 LLM_BASE_URL 配置") from exc
    except APIError as exc:
        _log_llm_exception(exc)
        detail = getattr(exc, "message", None) or str(exc)
        raise LLMServiceError(f"大模型接口返回异常：{detail}") from exc
    except Exception as exc:
        _log_llm_exception(exc)
        raise LLMServiceError(f"大模型流式生成发生未知错误：{exc}") from exc


async def chat_once(
    messages: list[dict[str, str]],
    temperature: float = 0.0,
    usage_tracker: TokenUsageAccumulator | None = None,
) -> str:
    """非流式调用大模型并返回完整回复文本，同时自动累加本次 Token 用量。

    Args:
        messages: 符合 OpenAI 协议的消息列表，元素格式为 {"role": "...", "content": "..."}。
        temperature: 采样温度，默认 0.0 以保证 SQL 生成与数值汇总稳定确定。
        usage_tracker: 可选的显式 Token 统计器；未传时自动写入当前请求上下文统计器。

    Returns:
        str: 大模型返回的完整文本内容（去除首尾空白）。

    Raises:
        LLMServiceError: 配置缺失、消息为空或上游大模型调用异常时抛出。
    """
    _validate_llm_config()
    if not messages:
        raise LLMServiceError("调用大模型失败：messages 不能为空")

    base_url = settings.llm_base_url or None

    try:
        async with AsyncOpenAI(
            api_key=settings.llm_api_key,
            base_url=base_url,
        ) as client:
            response = await client.chat.completions.create(
                model=settings.llm_model,
                messages=messages,
                temperature=temperature,
                stream=False,
            )

        if not response.choices:
            raise LLMServiceError("大模型未返回任何有效回复内容")

        content = (response.choices[0].message.content or "").strip()
        _record_usage(
            usage_tracker=usage_tracker,
            usage_obj=getattr(response, "usage", None),
            messages=messages,
            output_text=content,
        )
        return content

    except LLMServiceError:
        raise
    except AuthenticationError as exc:
        _log_llm_exception(exc)
        raise LLMServiceError("大模型鉴权失败，请检查 .env 中的 LLM_API_KEY 是否正确") from exc
    except RateLimitError as exc:
        _log_llm_exception(exc)
        raise LLMServiceError("大模型请求频率受限或账户额度不足，请稍后重试") from exc
    except APIConnectionError as exc:
        _log_llm_exception(exc)
        raise LLMServiceError("无法连接到大模型服务，请检查网络或 LLM_BASE_URL 配置") from exc
    except APIError as exc:
        _log_llm_exception(exc)
        detail = getattr(exc, "message", None) or str(exc)
        raise LLMServiceError(f"大模型接口返回异常：{detail}") from exc
    except Exception as exc:
        _log_llm_exception(exc)
        raise LLMServiceError(f"大模型非流式生成发生未知错误：{exc}") from exc
