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
    app_version: str = "1.0.0"

    # 大模型基础配置
    llm_api_key: str = ""
    llm_base_url: str = ""
    llm_model: str = ""

    # Redis 与多轮对话记忆配置（提供合理默认值，未在 .env 显式配置时也能直接运行）
    redis_url: str = "redis://127.0.0.1:6379/0"
    chat_max_history_rounds: int = 10
    chat_session_ttl: int = 86400

    # V0.2 RAG 本地向量库与双路混合检索配置（提供默认值，无需修改本地 .env 即可直接运行）
    chroma_persist_dir: str = "data/chroma_db"
    chroma_collection_name: str = "enterprise_knowledge"
    embedding_model_name: str = "BAAI/bge-small-zh-v1.5"
    rag_top_k: int = 3
    rag_rrf_k: int = 60
    rag_min_vector_score: float = 0.62

    # V0.3 MySQL 业务库只读连接配置（默认使用只读账号 ai_reader，不改本地 .env 也可直连）
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_database: str = "enterprise_biz"
    mysql_user: str = "ai_reader"
    mysql_password: str = "ai_reader_dev_123"
    mysql_connect_timeout: int = 5

    # V0.7 MySQL 审计日志最小权限连接配置（仅对 audit_logs 具备读写删权限，不改 .env 开箱可用）
    mysql_audit_user: str = "ai_audit"
    mysql_audit_password: str = "ai_audit_dev_123"

    # V0.8 MySQL 受控审批工作流最小权限连接配置（仅对 approval_tickets 具备读写改删权限，不改 .env 开箱可用）
    mysql_workflow_user: str = "ai_workflow"
    mysql_workflow_password: str = "ai_workflow_dev_123"

    # V0.3 NL2SQL 查询安全上限与超时配置（提供默认值，不改 .env 即可直接运行）
    sql_max_rows: int = 50
    sql_query_timeout: int = 5

    # V1.0 JWT 真实登录鉴权配置（提供默认本地密钥与有效期，开箱可用）
    jwt_secret_key: str = "enterprise-ai-assistant-local-jwt-secret-key-v10"
    jwt_expire_minutes: int = 1440

    @property
    def CHROMA_PERSIST_DIR(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.chroma_persist_dir

    @property
    def CHROMA_COLLECTION_NAME(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.chroma_collection_name

    @property
    def EMBEDDING_MODEL_NAME(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.embedding_model_name

    @property
    def RAG_TOP_K(self) -> int:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.rag_top_k

    @property
    def RAG_RRF_K(self) -> int:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.rag_rrf_k

    @property
    def RAG_MIN_VECTOR_SCORE(self) -> float:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.rag_min_vector_score

    @property
    def MYSQL_HOST(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_host

    @property
    def MYSQL_PORT(self) -> int:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_port

    @property
    def MYSQL_DATABASE(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_database

    @property
    def MYSQL_USER(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_user

    @property
    def MYSQL_PASSWORD(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_password

    @property
    def MYSQL_CONNECT_TIMEOUT(self) -> int:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_connect_timeout

    @property
    def MYSQL_AUDIT_USER(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_audit_user

    @property
    def MYSQL_AUDIT_PASSWORD(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_audit_password

    @property
    def MYSQL_WORKFLOW_USER(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_workflow_user

    @property
    def MYSQL_WORKFLOW_PASSWORD(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.mysql_workflow_password

    @property
    def SQL_MAX_ROWS(self) -> int:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.sql_max_rows

    @property
    def SQL_QUERY_TIMEOUT(self) -> int:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.sql_query_timeout

    @property
    def JWT_SECRET_KEY(self) -> str:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.jwt_secret_key

    @property
    def JWT_EXPIRE_MINUTES(self) -> int:
        """兼容环境变量风格的大写只读属性访问。"""
        return self.jwt_expire_minutes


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


def _get_float_env(
    name: str,
    default: float,
    min_value: float = 0.0,
    max_value: float = 1.0,
) -> float:
    """读取区间内浮点数环境变量，缺失或越界时回退到默认值。"""
    raw_value = os.getenv(name, "").strip()
    if not raw_value:
        return default
    try:
        parsed = float(raw_value)
        return parsed if min_value <= parsed <= max_value else default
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
        chroma_persist_dir=os.getenv("CHROMA_PERSIST_DIR", "").strip() or "data/chroma_db",
        chroma_collection_name=os.getenv("CHROMA_COLLECTION_NAME", "").strip()
        or "enterprise_knowledge",
        embedding_model_name=os.getenv("EMBEDDING_MODEL_NAME", "").strip()
        or "BAAI/bge-small-zh-v1.5",
        rag_top_k=_get_positive_int_env("RAG_TOP_K", 3),
        rag_rrf_k=_get_positive_int_env("RAG_RRF_K", 60),
        rag_min_vector_score=_get_float_env("RAG_MIN_VECTOR_SCORE", 0.62, 0.0, 1.0),
        mysql_host=os.getenv("MYSQL_HOST", "").strip() or "127.0.0.1",
        mysql_port=_get_positive_int_env("MYSQL_PORT", 3306),
        mysql_database=os.getenv("MYSQL_DATABASE", "").strip() or "enterprise_biz",
        mysql_user=os.getenv("MYSQL_USER", "").strip() or "ai_reader",
        mysql_password=os.getenv("MYSQL_PASSWORD", "").strip() or "ai_reader_dev_123",
        mysql_connect_timeout=_get_positive_int_env("MYSQL_CONNECT_TIMEOUT", 5),
        mysql_audit_user=os.getenv("MYSQL_AUDIT_USER", "").strip() or "ai_audit",
        mysql_audit_password=os.getenv("MYSQL_AUDIT_PASSWORD", "").strip() or "ai_audit_dev_123",
        mysql_workflow_user=os.getenv("MYSQL_WORKFLOW_USER", "").strip() or "ai_workflow",
        mysql_workflow_password=os.getenv("MYSQL_WORKFLOW_PASSWORD", "").strip()
        or "ai_workflow_dev_123",
        sql_max_rows=_get_positive_int_env("SQL_MAX_ROWS", 50),
        sql_query_timeout=_get_positive_int_env("SQL_QUERY_TIMEOUT", 5),
        jwt_secret_key=os.getenv("JWT_SECRET_KEY", "").strip()
        or "enterprise-ai-assistant-local-jwt-secret-key-v10",
        jwt_expire_minutes=_get_positive_int_env("JWT_EXPIRE_MINUTES", 1440),
    )


# 全局单例配置，供其他模块直接导入使用
settings = load_settings()
