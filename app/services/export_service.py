"""结构化表格导出服务模块（支持规范 Excel 与 Windows 友好的 UTF-8 BOM CSV）。

供 POST /api/v1/sql/export 无状态导出接口调用，直接基于传入的 title、columns、rows
生成可下载的文件字节流及兼容中英文文件名的 Content-Disposition 响应头。
"""

import csv
import io
import json
import re
from typing import Any
from urllib.parse import quote

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

# Windows / HTTP 非法文件名字符正则
_INVALID_FILENAME_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
# Excel 工作表名称禁用字符正则（最长 31 字符）
_INVALID_SHEET_NAME_RE = re.compile(r"[\[\]:*?/\\]+")
# ASCII 兜底文件名允许字符
_ASCII_SAFE_RE = re.compile(r"[^A-Za-z0-9._-]+")

# Excel 表格视觉样式配置
_HEADER_FONT = Font(name="Microsoft YaHei", size=11, bold=True, color="1F2937")
_BODY_FONT = Font(name="Microsoft YaHei", size=10, bold=False, color="111827")
_HEADER_FILL = PatternFill(fill_type="solid", start_color="F2F4F7", end_color="F2F4F7")
_HEADER_ALIGNMENT = Alignment(horizontal="center", vertical="center", wrap_text=True)
_BODY_ALIGNMENT = Alignment(vertical="center")
_THIN_SIDE = Side(style="thin", color="D0D7DE")
_CELL_BORDER = Border(left=_THIN_SIDE, right=_THIN_SIDE, top=_THIN_SIDE, bottom=_THIN_SIDE)

_MIN_COL_WIDTH = 10
_MAX_COL_WIDTH = 50


def _sanitize_export_stem(title: str, max_length: int = 60) -> str:
    """清洗导出文件主名，移除系统非法字符并限制长度。"""
    cleaned = _INVALID_FILENAME_RE.sub("_", (title or "").strip())
    cleaned = re.sub(r"\s+", "_", cleaned).strip(" ._")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].strip(" ._")
    return cleaned or "查询结果"


def _sanitize_sheet_title(title: str) -> str:
    """清洗 Excel 工作表名称，遵守不含禁用符号且不超过 31 字符的规范。"""
    cleaned = _INVALID_SHEET_NAME_RE.sub("_", (title or "").strip()).strip()
    if len(cleaned) > 31:
        cleaned = cleaned[:31].strip()
    return cleaned or "查询结果"


def _build_content_disposition(title: str, ext: str) -> str:
    """构造兼顾旧客户端与现代浏览器的 RFC 5987 中文下载头。"""
    utf8_stem = _sanitize_export_stem(title)
    utf8_filename = f"{utf8_stem}.{ext}"

    ascii_stem = _ASCII_SAFE_RE.sub("_", utf8_stem).strip(" ._")
    ascii_filename = f"{ascii_stem or 'sql_export'}.{ext}"
    quoted_utf8 = quote(utf8_filename, safe="")
    return f'attachment; filename="{ascii_filename}"; filename*=UTF-8\'\'{quoted_utf8}'


def _normalize_cell_value(value: Any, *, for_csv: bool) -> Any:
    """将单元格值转为适合写入 Excel 或 CSV 的安全格式。"""
    if value is None:
        return "" if for_csv else None
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False)
    if for_csv:
        return str(value)
    if isinstance(value, (bool, int, float, str)):
        return value
    return str(value)


def _estimate_display_width(value: Any) -> int:
    """估算单元格文本在 Excel 中的显示宽度（中文/全角字符按 2 格计，ASCII 按 1 格计）。"""
    if value is None:
        return 0
    text = str(value)
    if not text:
        return 0

    max_line_width = 0
    for line in text.splitlines() or [text]:
        width = 0
        for ch in line:
            width += 2 if ord(ch) > 127 else 1
        if width > max_line_width:
            max_line_width = width
    return max_line_width


def export_to_xlsx(
    title: str,
    columns: list[str],
    rows: list[dict[str, Any]],
) -> bytes:
    """使用 openpyxl 生成带加粗浅灰表头、细边框、首行冻结与自适应列宽的规范 Excel 字节流。"""
    wb = openpyxl.Workbook()
    try:
        ws = wb.active
        ws.title = _sanitize_sheet_title(title)

        # 记录每列最大显示宽度（初始按表头宽度计算）
        col_widths = [_estimate_display_width(col) for col in columns]

        # 1. 写入表头并应用加粗与浅灰底色样式
        ws.append(columns)
        ws.row_dimensions[1].height = 24
        for col_idx in range(1, len(columns) + 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = _HEADER_FONT
            cell.fill = _HEADER_FILL
            cell.alignment = _HEADER_ALIGNMENT
            cell.border = _CELL_BORDER

        # 2. 按列顺序逐行写入明细数据并更新列宽统计
        for row_idx, row_dict in enumerate(rows, start=2):
            row_values = [
                _normalize_cell_value(row_dict.get(col), for_csv=False)
                for col in columns
            ]
            ws.append(row_values)
            for col_idx, val in enumerate(row_values, start=1):
                cell = ws.cell(row=row_idx, column=col_idx)
                cell.font = _BODY_FONT
                cell.alignment = _BODY_ALIGNMENT
                cell.border = _CELL_BORDER

                val_width = _estimate_display_width(val)
                if val_width > col_widths[col_idx - 1]:
                    col_widths[col_idx - 1] = val_width

        # 3. 设置自适应列宽并冻结表头首行，提升大表浏览体验
        for col_idx, max_width in enumerate(col_widths, start=1):
            adjusted = max(_MIN_COL_WIDTH, min(_MAX_COL_WIDTH, max_width + 4))
            ws.column_dimensions[get_column_letter(col_idx)].width = adjusted
        ws.freeze_panes = "A2"

        buffer = io.BytesIO()
        wb.save(buffer)
        return buffer.getvalue()
    finally:
        wb.close()


def export_to_csv(
    columns: list[str],
    rows: list[dict[str, Any]],
) -> bytes:
    """使用 utf-8-sig（含 UTF-8 BOM）生成 CSV 字节流，确保 Windows Excel 直接双击打开无乱码。"""
    text_buffer = io.StringIO(newline="")
    writer = csv.writer(text_buffer, lineterminator="\r\n")
    writer.writerow(columns)
    for row_dict in rows:
        writer.writerow(
            [_normalize_cell_value(row_dict.get(col), for_csv=True) for col in columns]
        )
    return text_buffer.getvalue().encode("utf-8-sig")


def build_export_file(
    title: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    export_format: str,
) -> tuple[bytes, str, str]:
    """根据格式生成导出文件字节流、MIME 类型与 Content-Disposition 响应头。"""
    fmt = export_format.lower()
    if fmt == "xlsx":
        content_bytes = export_to_xlsx(title=title, columns=columns, rows=rows)
        media_type = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        content_disposition = _build_content_disposition(title, "xlsx")
        return content_bytes, media_type, content_disposition

    if fmt == "csv":
        content_bytes = export_to_csv(columns=columns, rows=rows)
        media_type = "text/csv; charset=utf-8"
        content_disposition = _build_content_disposition(title, "csv")
        return content_bytes, media_type, content_disposition

    raise ValueError(f"不支持的导出格式：{export_format}，仅支持 xlsx 或 csv")
