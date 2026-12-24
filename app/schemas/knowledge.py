"""企业知识库文档上传、切片、向量入库与混合检索相关的数据模型定义。"""

from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.core.config import settings


class ChunkItem(BaseModel):
    """单个文本切片及完整溯源元数据模型。"""

    doc_id: str = Field(..., description="文档唯一标识")
    filename: str = Field(..., description="原始文档名称")
    chunk_index: int = Field(..., ge=0, description="切片在文档中的全局序号（从 0 开始）")
    page: int | None = Field(
        default=None,
        description="所在 PDF 页码（从 1 开始，非 PDF 文档为 None）",
    )
    content: str = Field(..., description="切片原文内容")
    char_count: int = Field(..., ge=1, description="切片字符数")


class DocumentUploadResponse(BaseModel):
    """文档上传、解析、切分与向量入库接口响应模型。"""

    doc_id: str = Field(..., description="本次上传生成的文档唯一标识")
    filename: str = Field(..., description="保存后的文档文件名")
    file_type: str = Field(..., description="文档后缀类型（.pdf / .md / .txt / .docx / .xlsx）")
    file_size: int = Field(..., ge=1, description="文件大小（字节 Bytes）")
    chunk_size: int = Field(..., ge=1, description="本次切分的目标块字符上限")
    chunk_overlap: int = Field(..., ge=0, description="本次切分的相邻块重叠字符数")
    total_chunks: int = Field(..., ge=1, description="生成的总切片数量")
    indexed_count: int = Field(..., ge=0, description="成功写入 Chroma 向量库的切片数量")
    replaced_chunks: int = Field(
        default=0,
        ge=0,
        description="同名文档重新上传时自动清理的旧切片数量",
    )
    chunks: list[ChunkItem] = Field(default_factory=list, description="切片明细列表")


class UploadedFileInfo(BaseModel):
    """已上传至 data/uploads/ 目录的单个文件信息模型。"""

    filename: str = Field(..., description="文件名")
    file_type: str = Field(..., description="文件后缀类型")
    file_size: int = Field(..., ge=0, description="文件大小（字节 Bytes）")
    size_kb: float = Field(..., ge=0.0, description="文件大小（KB，保留两位小数）")
    updated_at: str = Field(..., description="最后修改时间（ISO 8601 格式）")


class UploadedFileListResponse(BaseModel):
    """查询已上传知识库文件清单接口响应模型。"""

    total: int = Field(..., ge=0, description="已上传文件总数")
    files: list[UploadedFileInfo] = Field(default_factory=list, description="已上传文件信息列表")


SearchMode = Literal["hybrid", "vector", "bm25"]


class KnowledgeSearchRequest(BaseModel):
    """知识库检索接口请求体。"""

    query: str = Field(
        ...,
        min_length=1,
        description="用户检索问题或关键词",
        examples=["去上海出差住酒店一晚报销上限是多少？"],
    )
    top_k: int = Field(
        default=settings.RAG_TOP_K,
        ge=1,
        le=20,
        description="返回的最相关切片数量",
    )
    mode: SearchMode = Field(
        default="hybrid",
        description="检索模式：hybrid（向量+BM25+RRF融合）、vector（纯向量）、bm25（纯关键词）",
    )

    @field_validator("query")
    @classmethod
    def validate_query_not_blank(cls, value: str) -> str:
        """校验检索问题不能仅包含空白字符。"""
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("检索 query 不能为空白字符")
        return cleaned


class SearchResultItem(BaseModel):
    """单条知识库检索命中切片及溯源评分模型。"""

    doc_id: str = Field(..., description="所属文档唯一标识")
    filename: str = Field(..., description="所属文档文件名")
    chunk_index: int = Field(..., ge=0, description="切片序号（从 0 开始）")
    page: int | None = Field(default=None, description="所在 PDF 页码（非 PDF 为 None）")
    content: str = Field(..., description="命中的切片原文内容")
    score: float = Field(..., description="综合相关度得分（hybrid 为 RRF 融合分，单路为对应路得分）")
    vector_score: float | None = Field(
        default=None,
        description="向量检索余弦相似度（1 - distance，保留 4 位小数，纯 BM25 模式为 None）",
    )
    bm25_score: float | None = Field(
        default=None,
        description="BM25 关键词检索原始得分（保留 4 位小数，纯向量模式为 None）",
    )
    vector_rank: int | None = Field(
        default=None,
        ge=1,
        description="向量检索排名（从 1 开始，未在向量候选集命中时为 None）",
    )
    bm25_rank: int | None = Field(
        default=None,
        ge=1,
        description="BM25 关键词检索排名（从 1 开始，未在 BM25 候选集命中时为 None）",
    )


class KnowledgeSearchResponse(BaseModel):
    """知识库检索接口响应体。"""

    query: str = Field(..., description="标准化后的检索 query")
    mode: SearchMode = Field(..., description="实际使用的检索模式")
    top_k: int = Field(..., ge=1, description="请求返回的最大结果条数")
    total: int = Field(..., ge=0, description="实际命中的切片条数")
    results: list[SearchResultItem] = Field(default_factory=list, description="按得分降序排列的命中切片")


class IndexedDocumentInfo(BaseModel):
    """Chroma 向量库中已入库的单个文档统计信息。"""

    doc_id: str = Field(..., description="文档唯一标识")
    filename: str = Field(..., description="文档文件名")
    chunk_count: int = Field(..., ge=1, description="该文档已入库的切片总数")


class IndexedDocumentListResponse(BaseModel):
    """查询 Chroma 中已入库文档列表的响应模型。"""

    total: int = Field(..., ge=0, description="已入库文档总数")
    total_chunks: int = Field(..., ge=0, description="向量库内所有文档的切片总数")
    documents: list[IndexedDocumentInfo] = Field(default_factory=list, description="已入库文档明细")


class DeleteDocumentResponse(BaseModel):
    """删除 Chroma 中指定文档切片的响应模型。"""

    doc_id: str = Field(..., description="目标文档唯一标识")
    deleted: bool = Field(..., description="是否实际删除了已存在的向量切片")
    deleted_chunks: int = Field(..., ge=0, description="本次删除的切片数量")
    message: str = Field(..., description="删除操作中文结果说明")
