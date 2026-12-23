"""应用全局配置模块。

负责从项目根目录的 .env 文件和系统环境变量中加载配置，
统一对外暴露只读的 settings 实例，避免在业务代码中散落 os.getenv 调用。
"""

from dataclasses import dataclass
import os
from pathlib import Path

from dotenv import load_dotenv

# 定位项目根目录下的 .env 文件，确保从任意工作目录启动都能正确加载
BASE_DIR = Path(__file__).resolve().parent.parent.parent
ENV_FILE = BASE_DIR / ".env"

# 若 .env 文件存在则加载到环境变量中，并强制覆盖同名系统环境变量，防止旧配置干扰
load_dotenv(dotenv_path=ENV_FILE, override=True)


@dataclass(frozen=True)
class Settings:
    """应用配置项集合（不可变对象，防止运行期被意外修改）。"""

    # 应用基础信息
    app_name: str = "企业级智能知识库与问数助手"
    app_version: str = "0.1.0"

    # 大模型基础配置
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""

    # Redis 与多轮对话记忆配置（提供合理默认值，未在 .env 显式配置时也能直接运行）
    redis_url: str = "redis://127.0.0.1:6379/0"
    chat_max_history_rounds: int = 10
    chat_session_ttl: int = 86400


def _get_positive_int_env(name: str, default: int) -> int:
    """读取正整数环境变量，缺失或格式非法时回退到默认值。"""
    raw_value = os.getenv(name, "").strip()
    if not raw_value:
        return default
    try:
        parsed = int(raw_value)
        return parsed if parsed > 0 else default
    except ValueError:
        return default


def load_settings() -> Settings:
    """从环境变量构建并返回全局配置对象（统一去除首尾空白）。"""
    return Settings(
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_base_url=os.getenv("LLM_BASE_URL", "").strip(),
        llm_model=os.getenv("LLM_MODEL", "").strip(),
        redis_url=os.getenv("REDIS_URL", "").strip() or "redis://127.0.0.1:6379/0",
        chat_max_history_rounds=_get_positive_int_env("CHAT_MAX_HISTORY_ROUNDS", 10),
        chat_session_ttl=_get_positive_int_env("CHAT_SESSION_TTL", 86400),
    )


# 全局单例配置，供其他模块直接导入使用
settings = load_settings()
