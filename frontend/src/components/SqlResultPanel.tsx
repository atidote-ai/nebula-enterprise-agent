import { useEffect, useMemo, useState } from 'react';
import { BarChart3, Download, LineChart as LineChartIcon, Table2 } from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { exportSqlTableApi } from '../lib/api';
import {
  formatSqlCellValue,
  isCurrencyColumn,
  isPercentColumn,
  translateSqlColumnName,
} from '../lib/columnMap';
import { formatCompactCurrency, formatDateTime, formatInteger } from '../lib/format';
import type { SqlResultPayload } from '../types/api';

interface SqlResultPanelProps {
  sqlResult: SqlResultPayload;
}

type SqlViewMode = 'table' | 'bar' | 'line';

function toNumeric(value: unknown): number | null {
  if (typeof value === 'number' && Number.isFinite(value)) return value;
  if (typeof value === 'string' && /^-?\d+(\.\d+)?$/.test(value.trim())) {
    const n = Number(value.trim());
    return Number.isFinite(n) ? n : null;
  }
  return null;
}

function normalizeColKey(col: string): string {
  const lower = col.trim().toLowerCase();
  return lower.includes('.') ? lower.split('.').pop() || lower : lower;
}

function isIdentifierColumn(col: string): boolean {
  const key = normalizeColKey(col);
  return key === 'id' || key.endsWith('_id');
}

function isCodeLikeColumn(col: string): boolean {
  const key = normalizeColKey(col);
  return (
    key === 'po_no' ||
    key === 'order_no' ||
    key === 'demand_no' ||
    key === 'ticket_no' ||
    key === 'sku' ||
    key.endsWith('_no') ||
    key.endsWith('_code')
  );
}

function isDateLikeColumn(col: string): boolean {
  const key = normalizeColKey(col);
  return (
    key.includes('date') ||
    key.includes('month') ||
    key.endsWith('_at') ||
    key.includes('日期') ||
    key.includes('时间') ||
    key.includes('月份')
  );
}

/**
 * 维度轴业务语义优先级打分（分值越高越优先）：
 * 商品名称 > 大区/部门/供应商 > 品类 > 日期/时间 > 编码/单号（兜底）
 */
function scoreDimensionColumn(col: string, sampleText: string): number {
  const key = normalizeColKey(col);
  if (isIdentifierColumn(col)) return -100;

  // 第一梯队：真实商品名称
  if (
    key === 'product_name' ||
    key === 'name' ||
    key.includes('product_name') ||
    col.includes('商品名称') ||
    col.includes('商品名')
  ) {
    return 100;
  }
  // 第二梯队：真实大区 / 部门 / 区域 / 供应商
  if (
    key === 'department_name' ||
    key === 'dept_name' ||
    key === 'region' ||
    key === 'department_region' ||
    key === 'supplier_name' ||
    col.includes('大区') ||
    col.includes('部门') ||
    col.includes('供应商')
  ) {
    return 85;
  }
  // 第三梯队：品类 / 分类
  if (key === 'category' || col.includes('分类') || col.includes('品类')) {
    return 70;
  }
  // 第四梯队：日期 / 月份 / 时间
  if (isDateLikeColumn(col)) {
    return 55;
  }
  // 编码/单号列打入最低优先级，严禁在存在真实名称时抢占坐标轴
  if (isCodeLikeColumn(col) || /^(?:PO|SO|DM-|AP-|SKU-)/i.test(sampleText)) {
    return 5;
  }
  // 其他普通中文文本列（如 status/priority 等次于核心名称）
  if (key === 'status' || key === 'priority' || key === 'remark') {
    return 25;
  }
  return 40;
}

/**
 * 数值指标默认展示优先级：毛利/总收入/总成本/总金额 > 数量/库存 > 单价 > 其他
 */
function scoreMetricColumn(col: string): number {
  const key = normalizeColKey(col);
  if (
    key.includes('gross_profit') ||
    key.includes('total_revenue') ||
    key.includes('total_cost') ||
    key.includes('total_amount') ||
    key.includes('total_sales') ||
    key.includes('estimated') ||
    key.includes('subtotal') ||
    col.includes('毛利') ||
    col.includes('总额') ||
    col.includes('收入') ||
    col.includes('成本')
  ) {
    return 100;
  }
  if (
    key.includes('qty') ||
    key.includes('stock') ||
    key.includes('count') ||
    key === 'cnt' ||
    col.includes('数量') ||
    col.includes('库存') ||
    col.includes('销量')
  ) {
    return 80;
  }
  if (key.includes('price') || col.includes('单价') || col.includes('进价')) {
    return 60;
  }
  if (key.includes('margin') || col.includes('毛利率')) {
    return 50;
  }
  return 30;
}

function formatCompactChartNumber(colKey: string, val: number): string {
  if (isPercentColumn(colKey)) {
    return `${val.toFixed(1)}%`;
  }
  if (isCurrencyColumn(colKey)) {
    return formatCompactCurrency(val);
  }
  return formatInteger(val);
}

interface ChartPoint {
  axisLabel: string;
  fullName: string;
  counterpartyLabel: string;
  counterpartyValue: string;
  metaSubtitle: string;
  value: number;
  rawRow: Record<string, unknown>;
}

export function SqlResultPanel({ sqlResult }: SqlResultPanelProps) {
  const [viewMode, setViewMode] = useState<SqlViewMode>('table');
  const [selectedMetric, setSelectedMetric] = useState<string>('');
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState<string | null>(null);

  const columns = useMemo(() => {
    if (sqlResult.columns && sqlResult.columns.length > 0) {
      return sqlResult.columns;
    }
    if (sqlResult.rows && sqlResult.rows.length > 0) {
      return Object.keys(sqlResult.rows[0]);
    }
    return [];
  }, [sqlResult.columns, sqlResult.rows]);

  const chineseHeaders = useMemo(
    () => columns.map((col) => translateSqlColumnName(col)),
    [columns],
  );

  // 智能识别维度列与所有候选数值指标列
  const schemaAnalysis = useMemo(() => {
    const rows = sqlResult.rows || [];
    if (rows.length < 2 || columns.length < 2) {
      return null;
    }

    const numericCols: string[] = [];
    const dimCandidates: Array<{ col: string; score: number }> = [];
    let dateCol: string | null = null;
    const codeCols: string[] = [];

    for (const col of columns) {
      if (isIdentifierColumn(col)) continue;
      const samples = rows.slice(0, 10).map((r) => r[col]).filter((v) => v !== null && v !== undefined);
      const numericHits = samples.filter((v) => toNumeric(v) !== null).length;
      const isNumeric = samples.length > 0 && numericHits >= Math.ceil(samples.length * 0.75);

      if (isNumeric && !isDateLikeColumn(col) && !isCodeLikeColumn(col)) {
        numericCols.push(col);
      } else {
        const firstText = String(samples[0] ?? '');
        dimCandidates.push({ col, score: scoreDimensionColumn(col, firstText) });
        if (!dateCol && isDateLikeColumn(col)) {
          dateCol = col;
        }
        if (isCodeLikeColumn(col)) {
          codeCols.push(col);
        }
      }
    }

    if (dimCandidates.length === 0 || numericCols.length === 0) {
      return null;
    }

    dimCandidates.sort((a, b) => b.score - a.score);
    const dimensionCol = dimCandidates[0].col;
    // 识别交易对象维度列（销售去向/大区 或 供应商），供同名商品区分与悬停明细展示
    const counterpartyCol =
      dimCandidates.find(
        (d) =>
          d.col !== dimensionCol &&
          d.score >= 80 &&
          !isCodeLikeColumn(d.col) &&
          !isDateLikeColumn(d.col),
      )?.col || null;

    const sortedMetrics = [...numericCols].sort(
      (a, b) => scoreMetricColumn(b) - scoreMetricColumn(a),
    );

    return {
      dimensionCol,
      counterpartyCol,
      dateCol,
      codeCols,
      numericCols: sortedMetrics,
      defaultMetric: sortedMetrics[0],
    };
  }, [columns, sqlResult.rows]);

  useEffect(() => {
    if (schemaAnalysis) {
      setSelectedMetric((prev) =>
        prev && schemaAnalysis.numericCols.includes(prev) ? prev : schemaAnalysis.defaultMetric,
      );
    }
  }, [schemaAnalysis]);

  const activeMetric =
    schemaAnalysis && schemaAnalysis.numericCols.includes(selectedMetric)
      ? selectedMetric
      : schemaAnalysis?.defaultMetric || '';

  const chartSeries = useMemo(() => {
    if (!schemaAnalysis || !activeMetric) return null;
    const rows = (sqlResult.rows || []).slice(0, 20);
    const { dimensionCol, counterpartyCol, dateCol, codeCols } = schemaAnalysis;

    // 统计基础标签出现频次，优雅区分同名记录（如同一商品销往不同大区或多次入库）
    const baseLabels = rows.map((row) => {
      const raw = row[dimensionCol];
      if (isDateLikeColumn(dimensionCol) && raw) {
        return formatDateTime(String(raw)).slice(0, 10);
      }
      return String(raw ?? '—').trim() || '—';
    });

    const freqMap = new Map<string, number>();
    for (const lbl of baseLabels) {
      freqMap.set(lbl, (freqMap.get(lbl) || 0) + 1);
    }
    const hasAnyDuplicateBase = Array.from(freqMap.values()).some((cnt) => cnt > 1);
    const counterpartyHeader = counterpartyCol ? translateSqlColumnName(counterpartyCol) : '';

    const seenCombinedCounter = new Map<string, number>();
    const points: ChartPoint[] = rows.map((row, idx) => {
      const base = baseLabels[idx];
      const counterpartyVal =
        counterpartyCol && row[counterpartyCol] ? String(row[counterpartyCol]).trim() : '';

      // 当结果包含销售去向/供应商且存在同名商品（或同维多行），自动拼接「商品名称 · 销售去向」避免同名重复条
      let axisLabel = base;
      if (counterpartyVal && (hasAnyDuplicateBase || rows.length <= 12)) {
        axisLabel = `${base} · ${counterpartyVal}`;
      } else if ((freqMap.get(base) || 0) > 1) {
        const dateVal = dateCol && row[dateCol] ? formatDateTime(String(row[dateCol])) : '';
        if (dateVal && dateVal !== '—' && dateVal.length >= 10) {
          axisLabel = `${base} (${dateVal.slice(5, 10)})`;
        }
      }

      const combinedHits = (seenCombinedCounter.get(axisLabel) || 0) + 1;
      seenCombinedCounter.set(axisLabel, combinedHits);
      if (combinedHits > 1) {
        const dateVal = dateCol && row[dateCol] ? formatDateTime(String(row[dateCol])) : '';
        axisLabel =
          dateVal && dateVal !== '—' && dateVal.length >= 10
            ? `${axisLabel} (${dateVal.slice(5, 10)})`
            : `${axisLabel} (#${combinedHits})`;
      }

      // 构造悬停卡片附带元信息（单号 / 编码 / 日期）
      const metaParts: string[] = [];
      for (const cc of codeCols.slice(0, 2)) {
        if (row[cc]) metaParts.push(String(row[cc]));
      }
      if (dateCol && row[dateCol] && dateCol !== dimensionCol) {
        metaParts.push(formatDateTime(String(row[dateCol])));
      }

      return {
        axisLabel,
        fullName: base,
        counterpartyLabel: counterpartyHeader,
        counterpartyValue: counterpartyVal,
        metaSubtitle: metaParts.join(' · '),
        value: toNumeric(row[activeMetric]) ?? 0,
        rawRow: row,
      };
    });

    const maxLabelLen = points.reduce((acc, p) => Math.max(acc, p.axisLabel.length), 0);
    // 条数 >= 6 或存在较长中文名称/拼接大区标签时自动切换横向条形图，绝不截断横轴
    const useHorizontalBar = points.length >= 6 || maxLabelLen >= 7;
    const yAxisWidth = Math.min(280, Math.max(130, Math.round(maxLabelLen * 11.6)));
    const horizontalHeight = Math.max(240, points.length * 36 + 32);

    return {
      points,
      useHorizontalBar,
      yAxisWidth,
      horizontalHeight,
      metricLabel: translateSqlColumnName(activeMetric),
    };
  }, [schemaAnalysis, activeMetric, sqlResult.rows]);

  if (sqlResult.status === 'rejected') {
    return (
      <div className="mt-3 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-3.5 py-2.5 text-[12.5px] leading-5 text-[#B91C1C]">
        {sqlResult.reject_reason || '当前岗位无权查询该业务域数据'}
      </div>
    );
  }

  if (sqlResult.status !== 'success' || !sqlResult.rows || sqlResult.rows.length === 0) {
    return null;
  }

  const handleExport = async () => {
    setExporting(true);
    setExportError(null);
    try {
      const mappedRows = sqlResult.rows.map((row) => {
        const mapped: Record<string, unknown> = {};
        columns.forEach((col, idx) => {
          mapped[chineseHeaders[idx]] = row[col];
        });
        return mapped;
      });
      await exportSqlTableApi({
        title: '业务数据查询结果',
        sql: sqlResult.sql || undefined,
        columns: chineseHeaders,
        rows: mappedRows,
        format: 'xlsx',
      });
    } catch (err) {
      setExportError(err instanceof Error ? err.message : '导出失败');
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="mt-3 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
      {/* 卡片顶栏：记录数 + 视图切换 + 导出 */}
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-[#F4F4F5] bg-[#FAFAFA] px-4 py-2.5">
        <div className="flex items-center gap-2 text-[12.5px] text-[#52525B]">
          <span className="font-medium text-[#18181B]">查询结果</span>
          <span className="text-[#A1A1AA] tabular-nums">{sqlResult.rows.length} 条</span>
          {sqlResult.truncated && (
            <span className="text-[11.5px] text-[#B45309]">已截断</span>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-1.5">
          {schemaAnalysis && (
            <div className="inline-flex items-center rounded-md border border-[#E4E4E7] bg-white p-0.5">
              <button
                type="button"
                onClick={() => setViewMode('table')}
                className={`inline-flex h-[24px] items-center gap-1 rounded px-2 text-[12px] transition-colors ${
                  viewMode === 'table'
                    ? 'bg-[#18181B] font-medium text-white'
                    : 'text-[#71717A] hover:text-[#18181B]'
                }`}
              >
                <Table2 size={12} strokeWidth={1.7} />
                <span>表格</span>
              </button>
              <button
                type="button"
                onClick={() => setViewMode('bar')}
                className={`inline-flex h-[24px] items-center gap-1 rounded px-2 text-[12px] transition-colors ${
                  viewMode === 'bar'
                    ? 'bg-[#18181B] font-medium text-white'
                    : 'text-[#71717A] hover:text-[#18181B]'
                }`}
              >
                <BarChart3 size={12} strokeWidth={1.7} />
                <span>条形图</span>
              </button>
              <button
                type="button"
                onClick={() => setViewMode('line')}
                className={`inline-flex h-[24px] items-center gap-1 rounded px-2 text-[12px] transition-colors ${
                  viewMode === 'line'
                    ? 'bg-[#18181B] font-medium text-white'
                    : 'text-[#71717A] hover:text-[#18181B]'
                }`}
              >
                <LineChartIcon size={12} strokeWidth={1.7} />
                <span>折线图</span>
              </button>
            </div>
          )}

          <button
            type="button"
            onClick={() => void handleExport()}
            disabled={exporting}
            className="inline-flex h-[28px] items-center gap-1 rounded-md border border-[#E4E4E7] bg-white px-2.5 text-[12px] font-normal text-[#18181B] transition-colors hover:bg-[#F4F4F5] disabled:opacity-50"
          >
            <Download size={12} strokeWidth={1.7} className="text-[#52525B]" />
            <span>{exporting ? '导出中' : '导出表格'}</span>
          </button>
        </div>
      </div>

      {exportError && (
        <div className="border-b border-[#FECACA] bg-[#FEF2F2] px-4 py-2 text-[12px] text-[#B91C1C]">
          {exportError}
        </div>
      )}

      {viewMode === 'table' || !schemaAnalysis || !chartSeries ? (
        <div className="max-h-[320px] overflow-auto">
          <table className="w-full border-collapse text-left text-[12.5px] font-normal">
            <thead className="sticky top-0 z-10 bg-[#FAFAFA]">
              <tr className="border-b border-[#F4F4F5] text-[#71717A]">
                {columns.map((col, idx) => {
                  const isNum =
                    !isIdentifierColumn(col) &&
                    (isCurrencyColumn(col) ||
                      isPercentColumn(col) ||
                      toNumeric(sqlResult.rows[0]?.[col]) !== null);
                  return (
                    <th
                      key={`${col}-${idx}`}
                      className={`whitespace-nowrap px-3.5 py-2 font-medium ${
                        isNum ? 'text-right' : 'text-left'
                      }`}
                    >
                      {chineseHeaders[idx]}
                    </th>
                  );
                })}
              </tr>
            </thead>
            <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
              {sqlResult.rows.map((row, rIdx) => (
                <tr key={rIdx} className="hover:bg-[#FAFAFA]">
                  {columns.map((col, cIdx) => {
                    const isNum =
                      !isIdentifierColumn(col) &&
                      (isCurrencyColumn(col) ||
                        isPercentColumn(col) ||
                        toNumeric(row[col]) !== null);
                    const cellText = isDateLikeColumn(col) && row[col]
                      ? formatDateTime(String(row[col]))
                      : formatSqlCellValue(col, row[col]);
                    return (
                      <td
                        key={`${rIdx}-${cIdx}`}
                        className={`whitespace-nowrap px-3.5 py-2 tabular-nums ${
                          isNum ? 'text-right text-[#18181B]' : 'text-left text-[#52525B]'
                        }`}
                      >
                        {cellText}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (
        <div className="px-4 py-4">
          {/* 图表内部顶栏：当前维度说明 + 多数值列动态切换器 */}
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <span className="text-[12px] text-[#71717A]">
              当前指标：<strong className="font-medium text-[#18181B]">{chartSeries.metricLabel}</strong>
            </span>

            {schemaAnalysis.numericCols.length > 1 && (
              <div className="flex flex-wrap items-center gap-1 rounded-md border border-[#E4E4E7] bg-[#FAFAFA] p-0.5">
                {schemaAnalysis.numericCols.map((mCol) => {
                  const active = mCol === activeMetric;
                  return (
                    <button
                      key={mCol}
                      type="button"
                      onClick={() => setSelectedMetric(mCol)}
                      className={`rounded px-2 py-0.5 text-[11.5px] transition-colors ${
                        active
                          ? 'bg-white font-medium text-[#18181B] shadow-[0_1px_2px_rgba(0,0,0,0.05)]'
                          : 'text-[#71717A] hover:text-[#18181B]'
                      }`}
                    >
                      {translateSqlColumnName(mCol)}
                    </button>
                  );
                })}
              </div>
            )}
          </div>

          {viewMode === 'bar' && chartSeries.useHorizontalBar ? (
            <div style={{ height: chartSeries.horizontalHeight }} className="w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={chartSeries.points}
                  layout="vertical"
                  margin={{ top: 4, right: 78, left: 4, bottom: 4 }}
                >
                  <CartesianGrid stroke="#F4F4F5" horizontal={false} />
                  <XAxis
                    type="number"
                    axisLine={false}
                    tickLine={false}
                    tick={{ fill: '#71717A', fontSize: 11.5 }}
                    tickFormatter={(v: number) => formatCompactChartNumber(activeMetric, v)}
                  />
                  <YAxis
                    type="category"
                    dataKey="axisLabel"
                    axisLine={false}
                    tickLine={false}
                    width={chartSeries.yAxisWidth}
                    tick={{ fill: '#18181B', fontSize: 12 }}
                  />
                  <Tooltip
                    cursor={{ fill: '#FAFAFA' }}
                    content={
                      <SqlRichTooltip
                        numericCols={schemaAnalysis.numericCols}
                        activeMetric={activeMetric}
                      />
                    }
                  />
                  <Bar
                    dataKey="value"
                    fill="#3B82F6"
                    radius={[0, 4, 4, 0]}
                    barSize={18}
                  >
                    <LabelList
                      dataKey="value"
                      position="right"
                      formatter={(v: number) => formatCompactChartNumber(activeMetric, v)}
                      style={{ fill: '#52525B', fontSize: 11.5 }}
                    />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </div>
          ) : (
            <div className="h-[260px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                {viewMode === 'bar' ? (
                  <BarChart
                    data={chartSeries.points}
                    margin={{ top: 18, right: 16, left: 4, bottom: 8 }}
                  >
                    <CartesianGrid stroke="#F4F4F5" vertical={false} />
                    <XAxis
                      dataKey="axisLabel"
                      axisLine={false}
                      tickLine={false}
                      interval={0}
                      tick={{ fill: '#18181B', fontSize: 12 }}
                      dy={6}
                    />
                    <YAxis
                      axisLine={false}
                      tickLine={false}
                      tick={{ fill: '#71717A', fontSize: 11.5 }}
                      width={68}
                      tickFormatter={(v: number) => formatCompactChartNumber(activeMetric, v)}
                    />
                    <Tooltip
                      cursor={{ fill: '#FAFAFA' }}
                      content={
                        <SqlRichTooltip
                          numericCols={schemaAnalysis.numericCols}
                          activeMetric={activeMetric}
                        />
                      }
                    />
                    <Bar
                      dataKey="value"
                      fill="#3B82F6"
                      radius={[4, 4, 0, 0]}
                      maxBarSize={42}
                    >
                      <LabelList
                        dataKey="value"
                        position="top"
                        formatter={(v: number) => formatCompactChartNumber(activeMetric, v)}
                        style={{ fill: '#52525B', fontSize: 11.5 }}
                      />
                    </Bar>
                  </BarChart>
                ) : (
                  <LineChart
                    data={chartSeries.points}
                    margin={{ top: 10, right: 20, left: 4, bottom: 8 }}
                  >
                    <CartesianGrid stroke="#F4F4F5" vertical={false} />
                    <XAxis
                      dataKey="axisLabel"
                      axisLine={false}
                      tickLine={false}
                      tick={{ fill: '#71717A', fontSize: 11.5 }}
                      dy={6}
                    />
                    <YAxis
                      axisLine={false}
                      tickLine={false}
                      tick={{ fill: '#71717A', fontSize: 11.5 }}
                      width={68}
                      tickFormatter={(v: number) => formatCompactChartNumber(activeMetric, v)}
                    />
                    <Tooltip
                      content={
                        <SqlRichTooltip
                          numericCols={schemaAnalysis.numericCols}
                          activeMetric={activeMetric}
                        />
                      }
                    />
                    <Line
                      type="monotone"
                      dataKey="value"
                      stroke="#2563EB"
                      strokeWidth={2}
                      dot={{ r: 3.5, fill: '#2563EB' }}
                      activeDot={{ r: 5 }}
                    />
                  </LineChart>
                )}
              </ResponsiveContainer>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function SqlRichTooltip({
  active,
  payload,
  numericCols,
  activeMetric,
}: {
  active?: boolean;
  payload?: Array<{ payload: ChartPoint }>;
  numericCols: string[];
  activeMetric: string;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const pt = payload[0].payload;
  return (
    <div className="min-w-[230px] max-w-[320px] rounded-lg border border-[#E4E4E7] bg-white px-3.5 py-2.5 text-[12px] shadow-[0_8px_24px_rgba(0,0,0,0.08)]">
      <div className="font-medium text-[#18181B]">{pt.fullName}</div>
      {pt.counterpartyValue && (
        <div className="mt-1 text-[11.5px] text-[#52525B]">
          {pt.counterpartyLabel || '交易对象'}：{pt.counterpartyValue}
        </div>
      )}
      {pt.metaSubtitle && (
        <div className="mt-0.5 text-[11px] text-[#A1A1AA] tabular-nums">{pt.metaSubtitle}</div>
      )}
      <div className="mt-2 space-y-1 border-t border-[#F4F4F5] pt-2 tabular-nums">
        {numericCols.map((col) => {
          const isCurrent = col === activeMetric;
          return (
            <div key={col} className="flex items-center justify-between gap-4">
              <span className={isCurrent ? 'font-medium text-[#18181B]' : 'text-[#71717A]'}>
                {translateSqlColumnName(col)}
              </span>
              <span className={isCurrent ? 'font-semibold text-[#18181B]' : 'text-[#52525B]'}>
                {formatSqlCellValue(col, pt.rawRow[col])}
              </span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
