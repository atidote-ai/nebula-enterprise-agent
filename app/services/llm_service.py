"""大模型调用服务层。

封装基于 OpenAI 兼容协议的异步流式对话能力，统一处理配置校验与常见异常，
使路由层无需直接耦合底层 SDK 细节。
"""

from collections.abc import AsyncGenerator

from openai import (
    APIConnectionError,
    APIError,
    AsyncOpenAI,
    AuthenticationError,
    RateLimitError,
)

from app.core.config import settings

# 当调用方未传 system_prompt 时使用的默认角色设定
DEFAULT_SYSTEM_PROMPT = "你是一个专业、严谨、回答简洁清晰的企业级智能助手。"


class LLMServiceError(Exception):
    """大模型服务业务异常，统一携带面向调用方的清晰中文提示。"""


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


async def stream_chat(
    message: str,
    system_prompt: str | None = None,
    history: list[dict[str, str]] | None = None,
) -> AsyncGenerator[str, None]:
    """调用大模型接口并以异步生成器方式逐块产出文本内容。

    Args:
        message: 用户当前输入的提问文本。
        system_prompt: 可选的系统提示词，不传或为空时使用默认提示词。
        history: 可选的多轮对话历史列表，元素格式为 {"role": "user"|"assistant", "content": "..."}。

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

    try:
        # 使用异步上下文管理器，确保流结束或中断时自动释放底层 HTTP 连接
        async with AsyncOpenAI(
            api_key=settings.llm_api_key,
            base_url=base_url,
        ) as client:
            stream = await client.chat.completions.create(
                model=settings.llm_model,
                messages=messages,
                stream=True,
            )

            async for chunk in stream:
                # 兼容部分厂商在流尾返回的统计分片（choices 可能为空）
                if not chunk.choices:
                    continue

                content = chunk.choices[0].delta.content
                if content:
                    yield content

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
) -> str:
    """非流式调用大模型并返回完整回复文本，供 NL2SQL 生成与结果总结等任务复用。

    Args:
        messages: 符合 OpenAI 协议的消息列表，元素格式为 {"role": "...", "content": "..."}。
        temperature: 采样温度，默认 0.0 以保证 SQL 生成与数值汇总稳定确定。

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

        content = response.choices[0].message.content
        return (content or "").strip()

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
