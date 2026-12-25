/**
 * 统一中文金额、整数与百分比格式化工具。
 * 全站所有数值配合 tabular-nums 等宽数字特性渲染。
 */

const currencyFormatter = new Intl.NumberFormat('zh-CN', {
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

const integerFormatter = new Intl.NumberFormat('zh-CN', {
  maximumFractionDigits: 0,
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
  if (cleaned.length <= 9) {
    return cleaned;
  }
  return `${cleaned.slice(0, 8)}…`;
}
