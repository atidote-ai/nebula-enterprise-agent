"""NL2SQL 智能问数接口请求与响应数据模型定义。"""

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

SQLQueryStatus = Literal["success", "rejected", "error"]


class SQLQueryRequest(BaseModel):
    """NL2SQL 自然语言问数请求模型。"""

    question: str = Field(
        ...,
        min_length=1,
        max_length=500,
        description="用户的自然语言业务数据提问（去除首尾空白后长度 1~500 字符）",
        examples=["现在有哪些商品低于安全库存？分别还差多少件？"],
    )
    max_rows: int | None = Field(
        default=None,
        ge=1,
        le=100,
        description="单次查询最多返回行数（范围 1~100，未传时默认使用配置 SQL_MAX_ROWS）",
    )

    @field_validator("question", mode="before")
    @classmethod
    def strip_question(cls, value: Any) -> Any:
        """在长度校验前自动去除问题首尾空白，拦截纯空白提问。"""
        if isinstance(value, str):
            return value.strip()
        return value


class SQLQueryResponse(BaseModel):
    """NL2SQL 自然语言问数统一响应模型。"""

    question: str = Field(..., description="标准化后的用户原始提问")
    status: SQLQueryStatus = Field(
        ...,
        description="查询执行状态：success（成功）、rejected（安全策略拦截）、error（执行异常）",
    )
    answer: str = Field(..., description="面向业务用户的简洁中文自然语言结论")
    sql: str | None = Field(
        default=None,
        description="通过安全校验后实际执行的只读 SQL 语句（被拒绝时为 None）",
    )
    columns: list[str] = Field(default_factory=list, description="查询结果列名列表")
    rows: list[dict[str, Any]] = Field(default_factory=list, description="JSON 安全的查询结果明细行")
    row_count: int = Field(default=0, ge=0, description="实际返回的结果行数")
    truncated: bool = Field(
        default=False,
        description="是否因超出单次返回行数上限而发生截断",
    )
    reject_reason: str | None = Field(
        default=None,
        description="当 status 为 rejected 时的安全拒绝原因说明",
    )


class SQLSchemaResponse(BaseModel):
    """当前业务库表结构摘要响应模型（用于联调核查）。"""

    database: str = Field(..., description="当前只读连接的业务数据库名称")
    table_count: int = Field(..., ge=0, description="当前库中可查询的基础表数量")
    schema_summary: str = Field(..., description="格式化后的表结构与中文注释摘要文本")
    tables: list[dict[str, Any]] = Field(
        default_factory=list,
        description="结构化表与字段元数据明细",
    )
