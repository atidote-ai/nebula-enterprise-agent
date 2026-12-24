"""对话与会话历史相关接口的数据模型定义。"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

ChatMode = Literal["auto", "chat", "rag", "sql", "hybrid", "action"]


class ChatRequest(BaseModel):
    """流式对话接口请求体。"""

    session_id: str = Field(
        default="default",
        min_length=1,
        description="会话唯一标识，用于按会话隔离多轮对话记忆",
        examples=["session-001"],
    )
    message: str = Field(
        ...,
        min_length=1,
        description="用户输入的问题或对话内容",
        examples=["请简述什么是 RAG？"],
    )
    system_prompt: str | None = Field(
        default=None,
        description="可选的系统提示词，用于自定义助手角色与回答风格",
        examples=["你是一名资深后端架构师，请用简洁要点作答。"],
    )
    use_rag: bool = Field(
        default=False,
        description="是否启用企业知识库检索增强（RAG），默认关闭以保持 V0.1 零回归",
    )
    chat_mode: ChatMode | None = Field(
        default=None,
        description=(
            "统一对话模式（优先级高于 use_rag）：auto（智能意图路由）、chat（普通对话）、"
            "rag（知识库问答）、sql（业务查库）、hybrid（业务库 + 知识库多工具协同）、"
            "action（HITL 受控业务审批草稿生成）；未传时沿用 use_rag 旧逻辑以保持零回归"
        ),
    )
    rag_top_k: int | None = Field(
        default=None,
        ge=1,
        le=10,
        description="RAG 检索最多返回的切片数（范围 1~10，未传时使用全局配置 RAG_TOP_K）",
    )
    retrieval_mode: Literal["hybrid", "vector", "bm25"] = Field(
        default="hybrid",
        description="RAG 检索模式：hybrid（双路混合）、vector（纯向量）、bm25（纯关键词）",
    )
    user_role: str | None = Field(
        default=None,
        description=(
            "可选用户角色标识（admin / east_manager / staff）；"
            "与请求头 X-User-Role 均未传时默认 admin，传入未定义角色将返回 400"
        ),
    )

    @field_validator("session_id")
    @classmethod
    def validate_session_id_not_blank(cls, value: str) -> str:
        """校验会话标识不能仅包含空白字符。"""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("session_id 不能为空白字符")
        return cleaned

    @field_validator("message")
    @classmethod
    def validate_message_not_blank(cls, value: str) -> str:
        """校验用户消息不能仅包含空白字符。"""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("提问内容不能为空白字符")
        return cleaned


class ChatMessage(BaseModel):
    """单条对话历史消息结构。"""

    role: Literal["user", "assistant"] = Field(..., description="消息角色")
    content: str = Field(..., description="消息文本内容")


class ChatHistoryResponse(BaseModel):
    """查询会话历史接口响应体。"""

    session_id: str = Field(..., description="会话唯一标识")
    count: int = Field(..., description="当前保存的历史消息总条数")
    messages: list[ChatMessage] = Field(default_factory=list, description="按时间正序排列的历史消息")


class ChatHistoryClearResponse(BaseModel):
    """清空会话历史接口响应体。"""

    session_id: str = Field(..., description="会话唯一标识")
    cleared: bool = Field(..., description="是否实际清理了已存在的会话记录")
    message: str = Field(..., description="操作结果中文提示")


class ChatSessionMeta(BaseModel):
    """单个活跃会话的元数据摘要模型。"""

    session_id: str = Field(..., description="会话唯一标识")
    title: str = Field(..., description="会话标题（首条提问自动清洗截断生成）")
    updated_at: str = Field(..., description="最近一次对话更新时间（ISO 8601 格式）")
    message_count: int = Field(..., ge=0, description="当前会话保存的消息总条数")


class ChatSessionListResponse(BaseModel):
    """查询活跃会话列表接口响应体。"""

    total: int = Field(..., ge=0, description="当前活跃会话总数")
    sessions: list[ChatSessionMeta] = Field(
        default_factory=list,
        description="按 updated_at 倒序排列的活跃会话元数据列表",
    )


class ChatSessionDeleteResponse(BaseModel):
    """删除单个会话及其元数据接口响应体。"""

    session_id: str = Field(..., description="会话唯一标识")
    deleted: bool = Field(..., description="是否实际删除了已存在的会话记录或元数据")
    message: str = Field(..., description="操作结果中文提示")
