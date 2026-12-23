"""企业知识库文档解析与中文智能递归切分服务模块。

负责：
1. 管理 data/uploads/ 上传文件落盘与文件清单读取；
2. 解析 .txt / .md（兼容 UTF-8 与 GBK/GB18030）及 .pdf（按页提取文本并保留页码）；
3. 按中文语义分隔符优先级递归切分文本，避免在句子中间生硬截断；
4. 为每个切片组装完整的原文溯源元数据。
"""

from collections import deque
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
import re
import uuid

from pypdf import PdfReader

from app.core.config import BASE_DIR
from app.schemas.knowledge import ChunkItem, UploadedFileInfo

# 用户上传文档的本地存储目录
UPLOAD_DIR: Path = BASE_DIR / "data" / "uploads"

# 允许上传的文档后缀集合與单文件最大字节限制（10MB）
ALLOWED_EXTENSIONS: set[str] = {".pdf", ".md", ".txt"}
MAX_UPLOAD_SIZE_BYTES: int = 10 * 1024 * 1024

# 中文友好的递归文本切分默认参数与分隔符优先级
DEFAULT_CHUNK_SIZE: int = 500
DEFAULT_CHUNK_OVERLAP: int = 80
DEFAULT_SEPARATORS: list[str] = ["\n\n", "\n", "。", "！", "？", "；", " ", ""]

# Windows / Linux 非法文件名字符过滤正则
_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


class DocumentServiceError(Exception):
    """文档校验、解析或切分过程中抛出的可预期业务异常。"""


@dataclass(frozen=True)
class ParsedSegment:
    """文档解析后的原始文本段（PDF 按页对应，非 PDF 整篇对应单段且 page=None）。"""

    text: str
    page: int | None = None


def sanitize_filename(raw_filename: str | None) -> tuple[str, str]:
    """清洗并校验上传文件名，防止路径穿越并检查后缀合法性。

    返回:
        (安全文件名, 小写文件后缀)
    """
    if not raw_filename or not raw_filename.strip():
        raise DocumentServiceError("上传文件名不能为空")

    # 仅提取纯文件名，剥离客户端可能携带的任意目录路径
    base_name = Path(raw_filename.strip()).name
    cleaned_name = _INVALID_FILENAME_CHARS.sub("_", base_name).strip(" .")
    if not cleaned_name:
        raise DocumentServiceError("上传文件名包含非法字符，无法保存")

    ext = Path(cleaned_name).suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        allowed_str = "、".join(sorted(ALLOWED_EXTENSIONS))
        raise DocumentServiceError(f"不支持的文件后缀 '{ext or '无'}'，仅允许上传 {allowed_str}")

    return cleaned_name, ext


def _normalize_text(text: str) -> str:
    """统一跨平台换行符并移除空字节，保证段落分隔符 '\\n\\n' 稳定生效。"""
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")


def _decode_text_bytes(raw_bytes: bytes) -> str:
    """兼容 UTF-8（含 BOM）与 GBK / GB18030 编码解码纯文本内容。"""
    for encoding in ("utf-8-sig", "gbk", "gb18030"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentServiceError("无法识别文本文件编码，请将文件转换为 UTF-8 或 GBK 编码后重试")


def parse_document(file_path: Path) -> list[ParsedSegment]:
    """根据文件后缀解析本地文档，提取文本内容及页码信息。"""
    if not file_path.exists() or not file_path.is_file():
        raise DocumentServiceError(f"待解析文件不存在：{file_path.name}")

    ext = file_path.suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise DocumentServiceError(f"不支持解析的文件类型：{ext}")

    if ext in {".txt", ".md"}:
        raw_bytes = file_path.read_bytes()
        decoded = _normalize_text(_decode_text_bytes(raw_bytes))
        if not decoded.strip():
            raise DocumentServiceError("文档内容为空，未提取到任何有效文本")
        return [ParsedSegment(text=decoded, page=None)]

    # PDF 按页提取文本，使用 with 确保文件句柄在 Windows 下及时关闭释放
    segments: list[ParsedSegment] = []
    try:
        with file_path.open("rb") as fp:
            reader = PdfReader(fp)
            if reader.is_encrypted:
                # 兼容仅限制编辑权限（空打开密码）的常见企业 PDF
                if not reader.decrypt(""):
                    raise DocumentServiceError("暂不支持解析设有打开密码的加密 PDF 文档")

            for page_num, pdf_page in enumerate(reader.pages, start=1):
                page_text = _normalize_text(pdf_page.extract_text() or "")
                if page_text.strip():
                    segments.append(ParsedSegment(text=page_text, page=page_num))
    except DocumentServiceError:
        raise
    except Exception as exc:
        raise DocumentServiceError(f"PDF 文档解析失败，文件可能已损坏：{exc}") from exc

    if not segments:
        raise DocumentServiceError("未能从 PDF 中提取到有效文本（纯图片扫描件暂不支持 OCR）")

    return segments


def _split_keep_separator(text: str, separator: str) -> list[str]:
    """按指定分隔符切分文本，并将分隔符保留在前一子串末尾以无损还原中文标点与换行。"""
    if separator == "":
        return list(text)

    parts = text.split(separator)
    pieces: list[str] = []
    last_idx = len(parts) - 1
    for idx, part in enumerate(parts):
        piece = f"{part}{separator}" if idx < last_idx else part
        if piece:
            pieces.append(piece)
    return pieces


def _split_to_atomic_units(
    text: str,
    separators: list[str],
    chunk_size: int,
) -> list[str]:
    """按分隔符优先级将文本递归拆解为均不超过 chunk_size 的最小完整语义单元。"""
    if not text or not text.strip():
        return []

    if len(text.strip()) <= chunk_size:
        return [text]

    # 按优先级选取当前文本中首个命中的分隔符
    chosen_sep = ""
    next_separators: list[str] = []
    for idx, sep in enumerate(separators):
        if sep == "" or sep in text:
            chosen_sep = sep
            next_separators = separators[idx + 1 :]
            break

    # 已降级至单字符兜底分隔符，直接拆为单字符交由合并器按窗口组装
    if chosen_sep == "":
        return list(text.strip())

    units: list[str] = []
    for piece in _split_keep_separator(text, chosen_sep):
        if not piece.strip():
            continue
        if len(piece.strip()) <= chunk_size:
            units.append(piece)
        elif next_separators:
            units.extend(_split_to_atomic_units(piece, next_separators, chunk_size))
        else:
            units.extend(list(piece.strip()))
    return units


def split_text_recursively(
    text: str,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
    separators: list[str] | None = None,
) -> list[str]:
    """中文友好的递归文本切分器。

    优先沿段落、换行与中文句末标点切分，尽量不在句子中间硬截断，并按 chunk_overlap 保留上下文重叠。
    """
    if chunk_size <= 0:
        raise DocumentServiceError("chunk_size 必须为正整数")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise DocumentServiceError("chunk_overlap 必须大于等于 0 且严格小于 chunk_size")

    cleaned = _normalize_text(text).strip()
    if not cleaned:
        return []

    active_separators = separators if separators is not None else DEFAULT_SEPARATORS
    units = _split_to_atomic_units(cleaned, active_separators, chunk_size)
    if not units:
        return []

    chunks: list[str] = []
    window: deque[str] = deque()
    raw_len = 0

    for unit in units:
        if not window:
            window.append(unit)
            raw_len = len(unit)
            continue

        # 先用 O(1) 的原始总长度快速判断；超限时再精确检查去除首尾空白后的实际字符数
        can_append = (raw_len + len(unit)) <= chunk_size
        if not can_append:
            candidate = ("".join(window) + unit).strip()
            can_append = len(candidate) <= chunk_size

        if can_append:
            window.append(unit)
            raw_len += len(unit)
            continue

        # 当前窗口已满，输出一个完整切片
        chunk_text = "".join(window).strip()
        if chunk_text:
            chunks.append(chunk_text)

        # 从窗口左侧弹出旧语义单元，保留不超过 chunk_overlap 的尾部上下文，同时确保新单元能放入
        while window:
            remaining_text = "".join(window).strip()
            merged_with_next = ("".join(window) + unit).strip()
            if len(remaining_text) <= chunk_overlap and len(merged_with_next) <= chunk_size:
                break
            popped = window.popleft()
            raw_len -= len(popped)

        window.append(unit)
        raw_len += len(unit)

    # 收尾输出最后一个窗口的切片
    if window:
        tail_text = "".join(window).strip()
        if tail_text:
            chunks.append(tail_text)

    return chunks


def parse_and_split_file(
    file_path: Path,
    filename: str,
    doc_id: str | None = None,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> tuple[str, list[ChunkItem]]:
    """解析本地文档并执行智能切分，生成带完整溯源元数据的 ChunkItem 列表。"""
    resolved_doc_id = doc_id or uuid.uuid4().hex
    segments = parse_document(file_path)

    chunk_items: list[ChunkItem] = []
    chunk_index = 0

    for segment in segments:
        piece_texts = split_text_recursively(
            text=segment.text,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        for content in piece_texts:
            chunk_items.append(
                ChunkItem(
                    doc_id=resolved_doc_id,
                    filename=filename,
                    chunk_index=chunk_index,
                    page=segment.page,
                    content=content,
                    char_count=len(content),
                )
            )
            chunk_index += 1

    if not chunk_items:
        raise DocumentServiceError("文档解析后未生成任何有效文本切片")

    return resolved_doc_id, chunk_items


def save_and_process_document(
    raw_filename: str | None,
    content_bytes: bytes,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    chunk_overlap: int = DEFAULT_CHUNK_OVERLAP,
) -> tuple[str, str, str, list[ChunkItem]]:
    """校验上传字节流、安全落盘至 data/uploads/ 并完成解析与切分。

    采用临时文件解析成功后原子替换目标文件的方式，避免坏文件污染上传目录。

    返回:
        (doc_id, safe_filename, file_ext, chunks)
    """
    safe_filename, file_ext = sanitize_filename(raw_filename)

    if not content_bytes:
        raise DocumentServiceError("上传文件内容不能为空（0 字节）")
    if len(content_bytes) > MAX_UPLOAD_SIZE_BYTES:
        raise DocumentServiceError("上传文件大小超过 10MB 限制")
    if chunk_size <= 0:
        raise DocumentServiceError("chunk_size 必须为正整数")
    if chunk_overlap < 0 or chunk_overlap >= chunk_size:
        raise DocumentServiceError("chunk_overlap 必须大于等于 0 且严格小于 chunk_size")

    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    target_path = (UPLOAD_DIR / safe_filename).resolve()
    if target_path.parent != UPLOAD_DIR.resolve():
        raise DocumentServiceError("检测到非法文件路径")

    doc_id = uuid.uuid4().hex
    temp_path = UPLOAD_DIR / f".tmp_{doc_id}{file_ext}"

    try:
        temp_path.write_bytes(content_bytes)
        _, chunks = parse_and_split_file(
            file_path=temp_path,
            filename=safe_filename,
            doc_id=doc_id,
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
        )
        temp_path.replace(target_path)
    finally:
        if temp_path.exists():
            temp_path.unlink(missing_ok=True)

    return doc_id, safe_filename, file_ext, chunks


def list_uploaded_files() -> list[UploadedFileInfo]:
    """列出 data/uploads/ 目录下所有已上传的知识库文件及其大小信息。"""
    if not UPLOAD_DIR.exists():
        return []

    file_infos: list[UploadedFileInfo] = []
    for item in UPLOAD_DIR.iterdir():
        # 跳过子目录及临时/隐藏文件
        if not item.is_file() or item.name.startswith("."):
            continue
        ext = item.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            continue

        stat = item.stat()
        modified_iso = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
        file_infos.append(
            UploadedFileInfo(
                filename=item.name,
                file_type=ext,
                file_size=stat.st_size,
                size_kb=round(stat.st_size / 1024, 2),
                updated_at=modified_iso,
            )
        )

    # 按最后修改时间倒序、文件名正序排列，方便查看最新上传的文档
    file_infos.sort(key=lambda info: info.filename)
    return file_infos
