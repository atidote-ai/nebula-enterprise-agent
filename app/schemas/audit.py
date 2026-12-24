"""全链路审计日志与监控聚合指标数据模型定义（V0.7）。"""

from pydantic import BaseModel, Field


class AuditLogItem(BaseModel):
    """单条全链路问答审计日志明细。"""

    id: int = Field(..., description="审计日志自增主键 ID")
    request_id: str = Field(..., description="单次请求唯一追踪标识")
    session_id: str = Field(..., description="所属对话会话标识")
    user_role: str = Field(..., description="请求发起角色（admin / east_manager / staff）")
    question: str = Field(..., description="用户原始提问文本")
    chat_mode: str = Field(..., description="请求指定的对话模式")
    route: str = Field(..., description="实际命中的执行通道（chat / rag / sql / hybrid / action）")
    sql_status: str = Field(..., description="SQL 执行状态（success / rejected / error / none）")
    generated_sql: str | None = Field(default=None, description="实际执行的只读 SQL 语句")
    retry_count: int = Field(default=0, ge=0, description="SQL 自动纠错重试次数")
    is_blocked: bool = Field(default=False, description="是否命中安全防线或 RBAC 越权拦截")
    block_reason: str | None = Field(default=None, description="拦截原因中文说明")
    latency_ms: int = Field(default=0, ge=0, description="端到端总耗时（毫秒）")
    prompt_tokens: int = Field(default=0, ge=0, description="累计输入 Prompt Token 数")
    completion_tokens: int = Field(default=0, ge=0, description="累计输出 Completion Token 数")
    total_tokens: int = Field(default=0, ge=0, description="累计总 Token 数")
    created_at: str = Field(..., description="审计记录创建时间")


class AuditLogListResponse(BaseModel):
    """审计日志分页筛选响应模型。"""

    total: int = Field(..., ge=0, description="符合筛选条件的审计日志总条数")
    limit: int = Field(..., ge=1, description="本次分页大小")
    offset: int = Field(..., ge=0, description="本次分页偏移量")
    items: list[AuditLogItem] = Field(default_factory=list, description="按 created_at 倒序排列的审计日志列表")


class DistributionBucket(BaseModel):
    """单个维度分桶的次数与占比统计。"""

    count: int = Field(default=0, ge=0, description="该维度请求次数")
    ratio: float = Field(default=0.0, ge=0.0, le=1.0, description="占总请求数的比例（0~1）")


class AuditMetricsResponse(BaseModel):
    """企业级问答监控聚合指标响应模型。"""

    total_requests: int = Field(default=0, ge=0, description="累计问答总请求数")
    blocked_requests: int = Field(default=0, ge=0, description="累计触发安全或越权拦截的请求数")
    total_sql_retries: int = Field(default=0, ge=0, description="累计 SQL 报错自动纠错重试总次数")
    avg_latency_ms: float = Field(default=0.0, ge=0.0, description="平均端到端耗时（毫秒）")
    prompt_tokens: int = Field(default=0, ge=0, description="累计 Prompt Token 消耗总量")
    completion_tokens: int = Field(default=0, ge=0, description="累计 Completion Token 消耗总量")
    total_tokens: int = Field(default=0, ge=0, description="累计 Token 消耗总量")
    route_distribution: dict[str, DistributionBucket] = Field(
        default_factory=dict,
        description="各执行通道（chat / rag / sql / hybrid / action）的请求次数与占比",
    )
    role_distribution: dict[str, DistributionBucket] = Field(
        default_factory=dict,
        description="各企业角色（admin / east_manager / staff）的请求次数与占比",
    )
