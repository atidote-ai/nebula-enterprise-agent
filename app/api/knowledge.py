"""企业知识库管理与混合检索 API 路由模块。

提供：
1. 文档上传、解析切片并自动持久化写入 Chroma 向量库；
2. 本地已上传原始文件列表查询；
3. Chroma 已入库文档清单查询与按 doc_id 删除；
4. 向量 + BM25 + RRF 双路混合检索接口。
"""

import asyncio
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile, status

from app.core.auth import (
    AuthenticatedUser,
    get_current_user,
    require_knowledge_delete,
    require_knowledge_upload,
)

from app.schemas.knowledge import (
    DeleteDocumentResponse,
    DocumentUploadResponse,
    IndexedDocumentListResponse,
    KnowledgeSearchRequest,
    KnowledgeSearchResponse,
    UploadedFileListResponse,
)
from app.services.document_service import (
    DEFAULT_CHUNK_OVERLAP,
    DEFAULT_CHUNK_SIZE,
    MAX_UPLOAD_SIZE_BYTES,
    DocumentServiceError,
    list_uploaded_files,
    remove_uploaded_file,
    sanitize_filename,
    save_and_process_document,
)
from app.services.retrieval_service import (
    RetrievalServiceError,
    delete_document,
    get_document_filename,
    has_indexed_filename,
    index_document,
    list_indexed_documents,
    search as search_knowledge,
)

router = APIRouter(prefix="/api/v1/knowledge", tags=["知识库"])


@router.post(
    "/upload",
    response_model=DocumentUploadResponse,
    status_code=status.HTTP_200_OK,
    summary="上传企业知识库文档、解析切片并向量入库",
)
async def upload_knowledge_document(
    file: UploadFile = File(
        ...,
        description="待上传的知识库文档（支持 .pdf / .md / .txt / .docx / .xlsx，单文件不超过 10MB）",
    ),
    chunk_size: int = Query(
        default=DEFAULT_CHUNK_SIZE,
        ge=50,
        le=5000,
        description="单个切片最大字符数",
    ),
    chunk_overlap: int = Query(
        default=DEFAULT_CHUNK_OVERLAP,
        ge=0,
        le=2000,
        description="相邻切片重叠字符数（须小于 chunk_size）",
    ),
    _: AuthenticatedUser = Depends(require_knowledge_upload),
) -> DocumentUploadResponse:
    """接收上传文档，保存到 data/uploads/，完成解析切片并自动写入 Chroma 向量库。"""
    if chunk_overlap >= chunk_size:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"chunk_overlap ({chunk_overlap}) 必须严格小于 chunk_size ({chunk_size})",
        )

    # 先校验文件名与后缀，避免不合法格式继续读取大文件流
    try:
        sanitize_filename(file.filename)
    except DocumentServiceError as exc:
        await file.close()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # 最多读取 10MB + 1 字节，超限立即拦截，防止超大文件耗尽内存
    try:
        content_bytes = await file.read(MAX_UPLOAD_SIZE_BYTES + 1)
    finally:
        await file.close()

    file_size = len(content_bytes)
    if file_size == 0:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="上传文件内容不能为空（0 字节）",
        )
    if file_size > MAX_UPLOAD_SIZE_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="上传文件大小超过 10MB 上限",
        )

    # 1. 在工作线程执行磁盘落盘、文档解析与中文智能切分
    try:
        doc_id, safe_filename, file_ext, chunks = await asyncio.to_thread(
            save_and_process_document,
            raw_filename=file.filename,
            content_bytes=content_bytes,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
    except DocumentServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    # 2. 自动向量化并持久化写入 Chroma（若上传同名文档则先自动替换旧索引，避免脏数据堆积）
    try:
        indexed_count, replaced_chunks = await asyncio.to_thread(
            index_document,
            doc_id=doc_id,
            filename=safe_filename,
            chunks=chunks,
            replace_existing_filename=True,
        )
    except RetrievalServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"文档解析成功，但写入向量库失败：{exc}",
        ) from exc

    return DocumentUploadResponse(
        doc_id=doc_id,
        filename=safe_filename,
        file_type=file_ext or Path(safe_filename).suffix.lower(),
        file_size=file_size,
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        total_chunks=len(chunks),
        indexed_count=indexed_count,
        replaced_chunks=replaced_chunks,
        chunks=chunks,
    )


@router.get(
    "/files",
    response_model=UploadedFileListResponse,
    status_code=status.HTTP_200_OK,
    summary="获取已上传知识库原始文件清单",
)
async def get_uploaded_knowledge_files(
    _: AuthenticatedUser = Depends(get_current_user),
) -> UploadedFileListResponse:
    """列出 data/uploads/ 目录下已上传的知识库文档清单及大小信息。"""
    files = await asyncio.to_thread(list_uploaded_files)
    return UploadedFileListResponse(
        total=len(files),
        files=files,
    )


@router.post(
    "/search",
    response_model=KnowledgeSearchResponse,
    status_code=status.HTTP_200_OK,
    summary="企业知识库双路混合检索",
)
async def search_knowledge_documents(
    request: KnowledgeSearchRequest,
    _: AuthenticatedUser = Depends(get_current_user),
) -> KnowledgeSearchResponse:
    """支持 hybrid（向量 + BM25 + RRF 融合）、vector 与 bm25 三种检索模式。"""
    try:
        results = await asyncio.to_thread(
            search_knowledge,
            query=request.query,
            top_k=request.top_k,
            mode=request.mode,
        )
    except RetrievalServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return KnowledgeSearchResponse(
        query=request.query,
        mode=request.mode,
        top_k=request.top_k,
        total=len(results),
        results=results,
    )


@router.get(
    "/documents",
    response_model=IndexedDocumentListResponse,
    status_code=status.HTTP_200_OK,
    summary="获取向量库中已入库文档列表",
)
async def get_indexed_knowledge_documents(
    _: AuthenticatedUser = Depends(get_current_user),
) -> IndexedDocumentListResponse:
    """汇总当前 Chroma 向量库中已入库的文档清单及对应切片数量。"""
    try:
        documents = await asyncio.to_thread(list_indexed_documents)
    except RetrievalServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    return IndexedDocumentListResponse(
        total=len(documents),
        total_chunks=sum(doc.chunk_count for doc in documents),
        documents=documents,
    )


@router.delete(
    "/documents/{doc_id}",
    response_model=DeleteDocumentResponse,
    status_code=status.HTTP_200_OK,
    summary="删除向量库中的指定文档切片",
)
async def delete_indexed_knowledge_document(
    doc_id: str,
    _: AuthenticatedUser = Depends(require_knowledge_delete),
) -> DeleteDocumentResponse:
    """按 doc_id 从 Chroma 向量库中移除该文档的全部切片并刷新 BM25 索引缓存。"""
    cleaned_id = doc_id.strip()
    if not cleaned_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="doc_id 不能为空白字符",
        )

    try:
        # 先查出关联文件名，待向量切片删除且不再被其他索引引用时同步清理本地上传文件
        target_filename = await asyncio.to_thread(get_document_filename, cleaned_id)
        deleted_chunks = await asyncio.to_thread(delete_document, cleaned_id)
        if deleted_chunks > 0 and target_filename:
            still_indexed = await asyncio.to_thread(has_indexed_filename, target_filename)
            if not still_indexed:
                await asyncio.to_thread(remove_uploaded_file, target_filename)
    except RetrievalServiceError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    deleted = deleted_chunks > 0
    return DeleteDocumentResponse(
        doc_id=cleaned_id,
        deleted=deleted,
        deleted_chunks=deleted_chunks,
        message=(
            f"已成功删除文档 {cleaned_id} 的 {deleted_chunks} 条向量切片"
            if deleted
            else f"未在向量库中找到文档 {cleaned_id}"
        ),
    )
