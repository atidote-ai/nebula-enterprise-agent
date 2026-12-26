/**
 * 统一中文金额、整数、百分比与北京时间（UTC+8）格式化工具。
 */

const currencyFormatter = new Intl.NumberFormat('zh-CN', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const integerFormatter = new Intl.NumberFormat('zh-CN', {
  maximumFractionDigits: 0,
});

const beijingDateTimeFormatter = new Intl.DateTimeFormat('zh-CN', {
  timeZone: 'Asia/Shanghai',
  year: 'numeric',
  month: '2-digit',
  day: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  second: '2-digit',
  hour12: false,
});

export function formatCurrency(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  if (value < 0) {
    return `-¥${currencyFormatter.format(Math.abs(value))}`;
  }
  return `¥${currencyFormatter.format(value)}`;
}

export function formatCompactCurrency(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '—';
  }
  const abs = Math.abs(value);
  const sign = value < 0 ? '-' : '';
  if (abs >= 10000) {
    return `${sign}¥${(abs / 10000).toFixed(2)}万`;
  }
  return `${sign}¥${currencyFormatter.format(abs)}`;
}

export function formatInteger(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '0';
  }
  return integerFormatter.format(value);
}

export function formatPercent(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return '0.00%';
  }
  return `${value.toFixed(2)}%`;
}

export function formatPriorityLabel(priority: string): string {
  switch (priority) {
    case 'high':
      return '高优';
    case 'medium':
      return '常规';
    case 'low':
      return '普通';
    default:
      return '常规';
  }
}

export function formatDemandStatusLabel(status: string): string {
  switch (status) {
    case 'open':
      return '待配货';
    case 'partial':
      return '部分配货';
    case 'fulfilled':
      return '已完成';
    default:
      return '待处理';
  }
}

export function shortenProductName(name: string): string {
  const cleaned = name.replace(/^星云\s*/, '').trim();
  if (cleaned.length <= 12) {
    return cleaned;
  }
  return `${cleaned.slice(0, 11)}…`;
}

/**
 * 统一将后端返回的各类时间字符串标准化为北京时间（UTC+8）：YYYY-MM-DD HH:mm:ss。
 * - 若带明确时区标识（如 Z 或 +08:00），按 Asia/Shanghai 换算；
 * - 若为数据库已按 UTC+8 输出的无时区串（YYYY-MM-DD HH:mm:ss(.fff)），统一裁去毫秒。
 */
export function formatDateTime(raw: string | null | undefined): string {
  if (!raw) return '—';
  const trimmed = raw.trim();
  if (!trimmed) return '—';

  const hasExplicitTz = /(?:Z|[+-]\d{2}:?\d{2})$/i.test(trimmed);
  if (hasExplicitTz) {
    const parsed = new Date(trimmed);
    if (!Number.isNaN(parsed.getTime())) {
      const parts = beijingDateTimeFormatter.formatToParts(parsed);
      const get = (type: string) => parts.find((p) => p.type === type)?.value || '00';
      return `${get('year')}-${get('month')}-${get('day')} ${get('hour')}:${get('minute')}:${get('second')}`;
    }
  }

  const normalized = trimmed.replace('T', ' ');
  const plainMatch = normalized.match(/^(\d{4}-\d{2}-\d{2})\s+(\d{2}:\d{2}:\d{2})/);
  if (plainMatch) {
    return `${plainMatch[1]} ${plainMatch[2]}`;
  }
  return normalized.slice(0, 19);
}

/**
 * 紧凑北京时间展示（用于左侧收件箱列表与历史会话抽屉）：MM-DD HH:mm。
 */
export function formatShortDateTime(raw: string | null | undefined): string {
  const full = formatDateTime(raw);
  if (full === '—') return '—';
  if (full.length >= 16) {
    return full.slice(5, 16);
  }
  return full;
}

export function getGreetingByBeijingHour(): string {
  const now = new Date();
  const hourStr = new Intl.DateTimeFormat('zh-CN', {
    timeZone: 'Asia/Shanghai',
    hour: '2-digit',
    hour12: false,
  }).format(now);
  const hour = Number.parseInt(hourStr, 10);
  if (hour < 6) return '夜深了';
  if (hour < 12) return '上午好';
  if (hour < 14) return '中午好';
  if (hour < 18) return '下午好';
  return '晚上好';
}
