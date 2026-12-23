"""大模型配置脱敏诊断与连通性测试脚本。

用于排查本地 .env 读取、Key 格式异常以及上游大模型接口返回的具体错误。
严禁输出完整 API Key，仅打印严格脱敏后的格式检查信息。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\check_llm.py
"""

import os
from pathlib import Path
import sys

# 将项目根目录加入模块搜索路径，支持直接从根目录运行 scripts\check_llm.py
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from openai import APIError, OpenAI  # noqa: E402

from app.core.config import ENV_FILE, settings  # noqa: E402


def _sanitize_text(text: str, secret: str) -> str:
    """兜底脱敏：防止上游错误响应中回显真实密钥。"""
    if secret and text:
        return text.replace(secret, "***")
    return text


def _print_config_diagnostics() -> None:
    """打印实际生效配置及严格脱敏后的 Key 检查结果。"""
    raw_key = os.getenv("LLM_API_KEY", "")
    key = settings.llm_api_key

    key_len = len(key)
    prefix = key[:6] if key_len >= 10 else "<长度不足10位，已隐藏>"
    suffix = key[-4:] if key_len >= 10 else "<长度不足10位，已隐藏>"
    has_quotes = ('"' in key) or ("'" in key)
    has_spaces = any(ch.isspace() for ch in raw_key) or any(ch.isspace() for ch in key)

    print("=== 大模型配置脱敏诊断 ===")
    print(f".env 文件路径  : {ENV_FILE} (存在={ENV_FILE.exists()})")
    print(f"LLM_BASE_URL   : {settings.llm_base_url or '<未配置，将使用 SDK 默认地址>'}")
    print(f"LLM_MODEL      : {settings.llm_model or '<未配置>'}")
    print(f"API Key 总长度 : {key_len}")
    print(f"API Key 前 6 位: {prefix}")
    print(f"API Key 后 4 位: {suffix}")
    print(f"API Key 含引号 : {has_quotes}")
    print(f"API Key 含空格 : {has_spaces}")
    print()


def main() -> None:
    """执行脱敏检查并发起一次最简模型连通性测试。"""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    _print_config_diagnostics()

    if not settings.llm_api_key:
        print("[诊断中止] LLM_API_KEY 为空，请检查项目根目录下的 .env 文件。")
        sys.exit(1)
    if not settings.llm_model:
        print("[诊断中止] LLM_MODEL 为空，请检查项目根目录下的 .env 文件。")
        sys.exit(1)

    print("=== 发起最简连通性测试请求 ===")
    try:
        with OpenAI(
            api_key=settings.llm_api_key,
            base_url=settings.llm_base_url or None,
        ) as client:
            response = client.chat.completions.create(
                model=settings.llm_model,
                messages=[{"role": "user", "content": "请只回复：连接成功"}],
                max_tokens=20,
            )

        reply = response.choices[0].message.content if response.choices else "<空回复>"
        print(f"[测试成功] 模型回复：{reply}")
    except APIError as exc:
        status_code = getattr(exc, "status_code", None)
        response_obj = getattr(exc, "response", None)
        raw_text = response_obj.text if response_obj is not None else str(getattr(exc, "body", ""))
        print("[测试失败] 上游接口返回异常")
        print(f"异常类型  : {type(exc).__name__}")
        print(f"HTTP 状态码: {status_code}")
        print(f"报错原文  : {_sanitize_text(raw_text, settings.llm_api_key)}")
        sys.exit(1)
    except Exception as exc:
        print("[测试失败] 请求过程中发生异常")
        print(f"异常类型: {type(exc).__name__}")
        print(f"报错详情: {_sanitize_text(str(exc), settings.llm_api_key)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
