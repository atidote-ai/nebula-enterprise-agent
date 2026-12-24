"""企业知识库文档解析与中文智能递归切分服务模块。

负责：
1. 管理 data/uploads/ 上传文件落盘、清单读取与安全清理；
2. 解析 .txt / .md（兼容 UTF-8 与 GBK/GB18030）、.pdf（按页提取文本并保留页码）、
   .docx（按文档顺序提取非空段落与表格结构化文本）及 .xlsx（遍历所有非空工作表并保留表头映射）；
3. 按中文语义分隔符优先级递归切分文本，避免在句子中间生硬截断；
4. 为每个切片组装完整的原文溯源元数据。
"""

from collections import deque
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
import re
from typing import Any
import uuid

from docx import Document as DocxDocument
from docx.table import Table as DocxTable
from docx.text.paragraph import Paragraph as DocxParagraph
import openpyxl
from pypdf import PdfReader

from app.core.config import BASE_DIR
from app.schemas.knowledge import ChunkItem, UploadedFileInfo

# 用户上传文档的本地存储目录
UPLOAD_DIR: Path = BASE_DIR / "data" / "uploads"

# 允许上传的文档后缀集合与单文件最大字节限制（10MB）
ALLOWED_EXTENSIONS: set[str] = {".pdf", ".md", ".txt", ".docx", ".xlsx"}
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


def _clean_inline_cell_text(text: str) -> str:
    """清洗表格单元格内的换行与多余空白，保持单行字段值整洁。"""
    normalized = _normalize_text(text)
    return re.sub(r"\s+", " ", normalized).strip()


def _format_excel_cell(value: Any) -> str:
    """将 Excel 单元格值规范化为适合检索与切分的清晰文本。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, datetime):
        if value.hour == 0 and value.minute == 0 and value.second == 0 and value.microsecond == 0:
            return value.strftime("%Y-%m-%d")
        return value.strftime("%Y-%m-%d %H:%M:%S")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _clean_inline_cell_text(str(value))


def _format_docx_table(table: DocxTable) -> str:
    """将 Word 表格转为带表头映射的结构化文本，保留行列语义并兼容合并单元格。"""
    # 记录每一有效行的 (全部列文本列表, 去重合并单元格后的非空文本列表, 原始单元格 _tc 标识列表)
    parsed_rows: list[tuple[list[str], list[str], list[int]]] = []
    for row in table.rows:
        col_texts: list[str] = []
        tc_ids: list[int] = []
        unique_non_empty: list[str] = []
        seen_tc: set[int] = set()

        for cell in row.cells:
            text = _clean_inline_cell_text(cell.text)
            tc_id = id(cell._tc)
            col_texts.append(text)
            tc_ids.append(tc_id)
            if tc_id not in seen_tc:
                seen_tc.add(tc_id)
                if text:
                    unique_non_empty.append(text)

        if unique_non_empty:
            parsed_rows.append((col_texts, unique_non_empty, tc_ids))

    if not parsed_rows:
        return ""

    lines: list[str] = []
    start_idx = 0

    # 若首行仅为跨列合并的表格大标题（去重后仅 1 个单元格且后续行含多列），单独作为标题保留
    if (
        len(parsed_rows) >= 3
        and len(parsed_rows[0][1]) == 1
        and len(parsed_rows[1][1]) >= 2
    ):
        lines.append(f"【表格：{parsed_rows[0][1][0]}】")
        start_idx = 1

    remaining = parsed_rows[start_idx:]
    if len(remaining) == 1:
        lines.append(" | ".join(remaining[0][1]))
        return "\n".join(lines)

    raw_headers = remaining[0][0]
    headers = [
        text if text else f"第{col_idx + 1}列"
        for col_idx, text in enumerate(raw_headers)
    ]

    for col_texts, unique_non_empty, tc_ids in remaining[1:]:
        # 跳过跨页 Word 表格重复出现的表头行
        if col_texts == raw_headers:
            continue

        # 若整行横向合并为单条说明/备注，直接保留原文，避免硬套全部表头
        if len(set(tc_ids)) == 1 and len(unique_non_empty) == 1 and len(headers) > 1:
            lines.append(unique_non_empty[0])
            continue

        pairs: list[str] = []
        seen_row_tc: set[int] = set()
        for col_idx, val in enumerate(col_texts):
            tc_id = tc_ids[col_idx]
            # 同一行横向合并单元格仅输出一次，防止同一内容被重复拼接多次
            if tc_id in seen_row_tc:
                continue
            seen_row_tc.add(tc_id)
            if not val:
                continue
            header = headers[col_idx] if col_idx < len(headers) else f"第{col_idx + 1}列"
            pairs.append(f"{header}：{val}")

        if pairs:
            lines.append("；".join(pairs))

    # 若除表头外没有有效数据行，退化保留表头行本身
    if not lines or (start_idx == 1 and len(lines) == 1):
        lines.append(" | ".join(remaining[0][1]))

    return "\n".join(lines)


def _parse_docx(file_path: Path) -> list[ParsedSegment]:
    """按文档阅读顺序提取 .docx 中的非空段落与表格结构化文本。"""
    blocks: list[str] = []
    try:
        with file_path.open("rb") as fp:
            doc = DocxDocument(fp)
            # 使用 iter_inner_content 按文档原始出现顺序交替遍历段落与表格
            for item in doc.iter_inner_content():
                if isinstance(item, DocxParagraph):
                    para_text = _normalize_text(item.text).strip()
                    if para_text:
                        blocks.append(para_text)
                elif isinstance(item, DocxTable):
                    table_text = _format_docx_table(item)
                    if table_text:
                        blocks.append(table_text)
    except DocumentServiceError:
        raise
    except Exception as exc:
        raise DocumentServiceError(f"Word 文档解析失败，文件可能已损坏：{exc}") from exc

    if not blocks:
        raise DocumentServiceError("未能从 Word 文档中提取到有效文本或表格内容")

    return [ParsedSegment(text="\n\n".join(blocks), page=None)]


def _parse_xlsx(file_path: Path) -> list[ParsedSegment]:
    """使用 openpyxl(data_only=True) 遍历所有非空工作表，按表头映射组织行文本。"""
    segments: list[ParsedSegment] = []
    wb = None
    try:
        with file_path.open("rb") as fp:
            wb = openpyxl.load_workbook(fp, data_only=True)
            for sheet_name in wb.sheetnames:
                ws = wb[sheet_name]
                cleaned_rows: list[list[str]] = []
                for raw_row in ws.iter_rows(values_only=True):
                    cells = [_format_excel_cell(val) for val in raw_row]
                    # 裁剪行尾连续空单元格，跳过整行为空的行
                    while cells and not cells[-1]:
                        cells.pop()
                    if any(cells):
                        cleaned_rows.append(cells)

                if not cleaned_rows:
                    continue

                # 识别首行单格大标题（如合并居中表名），将第 2 行作为真正列头
                sheet_label = sheet_name.strip() or "未命名工作表"
                start_idx = 0
                first_non_empty = [c for c in cleaned_rows[0] if c]
                if (
                    len(cleaned_rows) >= 3
                    and len(first_non_empty) == 1
                    and len([c for c in cleaned_rows[1] if c]) >= 2
                ):
                    sheet_label = f"{sheet_label} - {first_non_empty[0]}"
                    start_idx = 1

                table_rows = cleaned_rows[start_idx:]
                row_lines: list[str] = []

                if len(table_rows) == 1:
                    single_values = [c for c in table_rows[0] if c]
                    if single_values:
                        row_lines.append(f"【工作表：{sheet_label}】" + "；".join(single_values))
                else:
                    raw_headers = table_rows[0]
                    headers = [
                        val if val else f"第{col_idx + 1}列"
                        for col_idx, val in enumerate(raw_headers)
                    ]
                    for data_row in table_rows[1:]:
                        pairs: list[str] = []
                        for col_idx, val in enumerate(data_row):
                            if not val:
                                continue
                            header = (
                                headers[col_idx]
                                if col_idx < len(headers)
                                else f"第{col_idx + 1}列"
                            )
                            pairs.append(f"{header}：{val}")
                        if pairs:
                            # 每行附带工作表名与完整表头映射，切分后仍保留上下文便于 BM25 与向量召回
                            row_lines.append(f"【工作表：{sheet_label}】" + "；".join(pairs))

                    if not row_lines:
                        header_vals = [c for c in raw_headers if c]
                        if header_vals:
                            row_lines.append(f"【工作表：{sheet_label}】" + "；".join(header_vals))

                if row_lines:
                    segments.append(ParsedSegment(text="\n".join(row_lines), page=None))
    except DocumentServiceError:
        raise
    except Exception as exc:
        raise DocumentServiceError(f"Excel 文档解析失败，文件可能已损坏：{exc}") from exc
    finally:
        if wb is not None:
            wb.close()

    if not segments:
        raise DocumentServiceError("未能从 Excel 文件中提取到任何非空工作表数据")

    return segments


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

    if ext == ".docx":
        return _parse_docx(file_path)

    if ext == ".xlsx":
        return _parse_xlsx(file_path)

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


def remove_uploaded_file(filename: str) -> bool:
    """安全删除 data/uploads/ 下的指定原始上传文件，避免删除索引后残留孤立文件。"""
    cleaned = Path(filename.strip()).name if filename else ""
    if not cleaned or not UPLOAD_DIR.exists():
        return False

    target_path = (UPLOAD_DIR / cleaned).resolve()
    if target_path.parent != UPLOAD_DIR.resolve() or not target_path.is_file():
        return False

    target_path.unlink(missing_ok=True)
    return True
