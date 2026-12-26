import { useCallback, useEffect, useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ApiError, fetchFinanceSummaryApi } from '../lib/api';
import {
  formatCompactCurrency,
  formatCurrency,
  formatDateTime,
  formatInteger,
  formatPercent,
} from '../lib/format';
import type {
  FinanceProductProfitItem,
  FinanceProfitRecordItem,
  FinanceSummaryResponse,
} from '../types/api';
import { UnderlineTabs } from './UnderlineTabs';

type ChartViewMode = 'ranking' | 'compare' | 'trend';
type DetailTabKey = 'by_product' | 'recent_records';

interface FinancePageProps {
  refreshSignal?: number;
}

export function FinancePage({ refreshSignal = 0 }: FinancePageProps) {
  const [data, setData] = useState<FinanceSummaryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  // 默认采用横向条形图，完整展示所有真实中文商品名称，零省略号截断
  const [chartMode, setChartMode] = useState<ChartViewMode>('ranking');
  const [detailTab, setDetailTab] = useState<DetailTabKey>('by_product');

  const loadFinance = useCallback(async (isManualRefresh = false) => {
    if (isManualRefresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setErrorMsg(null);
    try {
      const res = await fetchFinanceSummaryApi();
      setData(res);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : '加载财务数据失败');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadFinance(refreshSignal > 0);
  }, [loadFinance, refreshSignal]);

  const productChartData = useMemo(() => {
    if (!data) return [];
    return data.by_product.map((item) => ({
      ...item,
      displayName: item.product_name,
    }));
  }, [data]);

  const recentTrendData = useMemo(() => {
    if (!data) return [];
    return [...data.recent_profit_records].reverse().map((rec) => {
      const formatted = formatDateTime(rec.created_at);
      return {
        ...rec,
        dateLabel: formatted.slice(5, 10),
        formattedTime: formatted,
      };
    });
  }, [data]);

  const horizontalHeight = Math.max(320, productChartData.length * 36 + 32);

  return (
    <div className="mx-auto max-w-[1200px] px-8 py-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-baseline gap-3">
          <h1 className="text-[20px] font-semibold tracking-[-0.015em] text-[#18181B]">
            财务毛利
          </h1>
          <span className="text-[13px] text-[#71717A]">营收、毛利与现金流</span>
        </div>

        <button
          type="button"
          onClick={() => void loadFinance(true)}
          disabled={loading || refreshing}
          className="inline-flex h-[32px] items-center gap-1.5 rounded-md border border-[#E4E4E7] bg-white px-3 text-[13px] font-normal text-[#52525B] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B] disabled:opacity-50"
        >
          <RefreshCw
            size={13}
            strokeWidth={1.7}
            className={refreshing ? 'animate-spin text-[#18181B]' : 'text-[#71717A]'}
          />
          <span>{refreshing ? '刷新中' : '刷新'}</span>
        </button>
      </div>

      {errorMsg && (
        <div className="mt-5 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 text-[13px] text-[#B91C1C]">
          {errorMsg}
        </div>
      )}

      {loading && !data ? (
        <div className="mt-6 space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {[1, 2, 3, 4, 5].map((i) => (
              <div
                key={i}
                className="h-[100px] animate-pulse rounded-xl border border-[#E4E4E7] bg-[#FAFAFA]"
              />
            ))}
          </div>
          <div className="h-[400px] animate-pulse rounded-xl border border-[#E4E4E7] bg-[#FAFAFA]" />
        </div>
      ) : data ? (
        <>
          {/* 双账本五大核心指标 */}
          <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <FinanceMetricCard
              label="累计销售收入"
              value={formatCurrency(data.total_sales_revenue)}
              subtext={`已售成本 ${formatCurrency(data.realized_cogs)}`}
            />
            <FinanceMetricCard
              label="已实现总毛利"
              value={formatCurrency(data.total_gross_profit)}
              subtext={`共 ${formatInteger(data.profit_order_count)} 笔订单`}
              dotColor="#10B981"
            />
            <FinanceMetricCard
              label="综合毛利率"
              value={formatPercent(data.blended_profit_margin)}
              subtext="毛利占销售收入比"
            />
            <FinanceMetricCard
              label="经营现金流净额"
              value={formatCurrency(data.operating_cashflow_net)}
              subtext={`采购支出 ${formatCurrency(data.total_procurement_cost)}`}
              dotColor={data.operating_cashflow_net < 0 ? '#D97706' : '#10B981'}
            />
            <FinanceMetricCard
              label="当前在库货值"
              value={formatCurrency(data.inventory_asset_value)}
              subtext="在库按进价折算"
            />
          </div>

          {/* 极简图表卡片 */}
          <div className="mt-7 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
            <div className="flex flex-col justify-between border-b border-[#E4E4E7] lg:flex-row lg:items-stretch">
              <div className="flex flex-1 flex-col justify-center px-6 py-4">
                <h2 className="text-[14.5px] font-medium text-[#18181B]">
                  {chartMode === 'ranking' && '分商品毛利排行'}
                  {chartMode === 'compare' && '分商品收入与毛利对比'}
                  {chartMode === 'trend' && '近期逐单收入与毛利走势'}
                </h2>
              </div>

              <div className="grid grid-cols-3 border-t border-[#E4E4E7] lg:border-l lg:border-t-0">
                <button
                  type="button"
                  onClick={() => setChartMode('ranking')}
                  className={`flex flex-col justify-center px-5 py-3.5 text-left transition-colors focus:outline-none ${
                    chartMode === 'ranking' ? 'bg-[#F4F4F5]/80' : 'bg-white hover:bg-[#FAFAFA]'
                  }`}
                >
                  <span className="flex items-center gap-1.5 text-[12px] text-[#71717A]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#2563EB]" />
                    <span>毛利排行</span>
                  </span>
                  <span className="mt-1 text-[17px] font-semibold tracking-tight text-[#18181B] tabular-nums">
                    {formatCompactCurrency(data.total_gross_profit)}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setChartMode('compare')}
                  className={`flex flex-col justify-center border-l border-[#E4E4E7] px-5 py-3.5 text-left transition-colors focus:outline-none ${
                    chartMode === 'compare' ? 'bg-[#F4F4F5]/80' : 'bg-white hover:bg-[#FAFAFA]'
                  }`}
                >
                  <span className="flex items-center gap-1.5 text-[12px] text-[#71717A]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#93C5FD]" />
                    <span>收入对比</span>
                  </span>
                  <span className="mt-1 text-[17px] font-semibold tracking-tight text-[#18181B] tabular-nums">
                    {formatCompactCurrency(data.total_sales_revenue)}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setChartMode('trend')}
                  className={`flex flex-col justify-center border-l border-[#E4E4E7] px-5 py-3.5 text-left transition-colors focus:outline-none ${
                    chartMode === 'trend' ? 'bg-[#F4F4F5]/80' : 'bg-white hover:bg-[#FAFAFA]'
                  }`}
                >
                  <span className="flex items-center gap-1.5 text-[12px] text-[#71717A]">
                    <span className="h-1.5 w-1.5 rounded-full bg-[#60A5FA]" />
                    <span>近期逐单</span>
                  </span>
                  <span className="mt-1 text-[17px] font-semibold tracking-tight text-[#18181B] tabular-nums">
                    {formatInteger(data.recent_profit_records.length)} 笔
                  </span>
                </button>
              </div>
            </div>

            <div className="px-6 py-5">
              {chartMode === 'ranking' && (
                <div style={{ height: horizontalHeight }} className="w-full">
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={productChartData}
                      layout="vertical"
                      margin={{ top: 4, right: 86, left: 8, bottom: 4 }}
                    >
                      <CartesianGrid stroke="#F4F4F5" horizontal={false} />
                      <XAxis
                        type="number"
                        axisLine={false}
                        tickLine={false}
                        tick={{ fill: '#71717A', fontSize: 12 }}
                        tickFormatter={(val: number) =>
                          val >= 10000 ? `¥${(val / 10000).toFixed(1)}万` : `¥${val}`
                        }
                      />
                      <YAxis
                        type="category"
                        dataKey="displayName"
                        axisLine={false}
                        tickLine={false}
                        width={200}
                        tick={{ fill: '#18181B', fontSize: 12.5 }}
                      />
                      <Tooltip cursor={{ fill: '#FAFAFA' }} content={<ProductChartTooltip />} />
                      <Bar
                        dataKey="gross_profit"
                        name="已实现毛利"
                        fill="#3B82F6"
                        radius={[0, 4, 4, 0]}
                        barSize={18}
                      >
                        <LabelList
                          dataKey="gross_profit"
                          position="right"
                          formatter={(val: number) => formatCompactCurrency(val)}
                          style={{ fill: '#52525B', fontSize: 12 }}
                        />
                      </Bar>
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              )}

              {chartMode === 'compare' && (
                <>
                  <div style={{ height: horizontalHeight + 40 }} className="w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={productChartData}
                        layout="vertical"
                        margin={{ top: 4, right: 72, left: 8, bottom: 4 }}
                        barGap={3}
                      >
                        <CartesianGrid stroke="#F4F4F5" horizontal={false} />
                        <XAxis
                          type="number"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#71717A', fontSize: 12 }}
                          tickFormatter={(val: number) =>
                            val >= 10000 ? `¥${(val / 10000).toFixed(0)}万` : `¥${val}`
                          }
                        />
                        <YAxis
                          type="category"
                          dataKey="displayName"
                          axisLine={false}
                          tickLine={false}
                          width={200}
                          tick={{ fill: '#18181B', fontSize: 12.5 }}
                        />
                        <Tooltip cursor={{ fill: '#FAFAFA' }} content={<ProductChartTooltip />} />
                        <Bar
                          dataKey="total_revenue"
                          name="累计销售收入"
                          fill="#93C5FD"
                          radius={[0, 4, 4, 0]}
                          barSize={10}
                        />
                        <Bar
                          dataKey="gross_profit"
                          name="已实现毛利"
                          fill="#2563EB"
                          radius={[0, 4, 4, 0]}
                          barSize={10}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="mt-3 flex items-center justify-center gap-6 text-[12px] text-[#52525B]">
                    <span className="flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-[2px] bg-[#93C5FD]" />
                      累计销售收入
                    </span>
                    <span className="flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-[2px] bg-[#2563EB]" />
                      已实现毛利
                    </span>
                  </div>
                </>
              )}

              {chartMode === 'trend' && (
                <>
                  <div className="h-[310px] w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={recentTrendData}
                        margin={{ top: 8, right: 16, left: 4, bottom: 8 }}
                      >
                        <defs>
                          <linearGradient id="finRevFill" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="#93C5FD" stopOpacity={0.35} />
                            <stop offset="95%" stopColor="#93C5FD" stopOpacity={0.02} />
                          </linearGradient>
                          <linearGradient id="finGpFill" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="#2563EB" stopOpacity={0.25} />
                            <stop offset="95%" stopColor="#2563EB" stopOpacity={0.02} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid stroke="#F4F4F5" vertical={false} />
                        <XAxis
                          dataKey="dateLabel"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#71717A', fontSize: 12 }}
                          dy={8}
                        />
                        <YAxis
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#71717A', fontSize: 12 }}
                          width={70}
                          tickFormatter={(val: number) =>
                            val >= 10000 ? `¥${(val / 10000).toFixed(1)}万` : `¥${val}`
                          }
                        />
                        <Tooltip content={<RecentRecordTooltip />} />
                        <Area
                          type="monotone"
                          dataKey="total_revenue"
                          name="销售收入"
                          stroke="#60A5FA"
                          strokeWidth={1.75}
                          fill="url(#finRevFill)"
                        />
                        <Area
                          type="monotone"
                          dataKey="gross_profit"
                          name="已实现毛利"
                          stroke="#2563EB"
                          strokeWidth={1.85}
                          fill="url(#finGpFill)"
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="mt-3 flex items-center justify-center gap-6 text-[12px] text-[#52525B]">
                    <span className="flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-[2px] bg-[#93C5FD]" />
                      单笔销售收入
                    </span>
                    <span className="flex items-center gap-1.5">
                      <span className="h-2 w-2 rounded-[2px] bg-[#2563EB]" />
                      单笔已实现毛利
                    </span>
                  </div>
                </>
              )}
            </div>
          </div>

          {/* 底部明细切换 */}
          <div className="mt-7 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
            <div className="px-6 pt-4">
              <UnderlineTabs<DetailTabKey>
                activeKey={detailTab}
                onChange={setDetailTab}
                items={[
                  { key: 'by_product', label: '分商品毛利明细', count: data.by_product.length },
                  {
                    key: 'recent_records',
                    label: '最近 20 条逐单流水',
                    count: data.recent_profit_records.length,
                  },
                ]}
              />
            </div>

            {detailTab === 'by_product' ? (
              <ByProductProfitTable items={data.by_product} />
            ) : (
              <RecentProfitRecordsTable records={data.recent_profit_records} />
            )}
          </div>
        </>
      ) : null}
    </div>
  );
}

function FinanceMetricCard({
  label,
  value,
  subtext,
  dotColor,
}: {
  label: string;
  value: string;
  subtext: string;
  dotColor?: string;
}) {
  return (
    <div className="flex flex-col justify-between rounded-xl border border-[#E4E4E7] bg-white px-5 py-4">
      <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-[#71717A]">
        {dotColor && (
          <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: dotColor }} />
        )}
        <span>{label}</span>
      </div>
      <div className="mt-2.5 text-[20px] font-semibold tracking-[-0.02em] text-[#18181B] tabular-nums">
        {value}
      </div>
      <div className="mt-1.5 text-[12px] text-[#A1A1AA] tabular-nums">{subtext}</div>
    </div>
  );
}

function ProductChartTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: Array<{ payload: FinanceProductProfitItem }>;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const item = payload[0].payload;
  return (
    <div className="min-w-[230px] rounded-lg border border-[#E4E4E7] bg-white px-3.5 py-3 text-[12.5px] shadow-[0_8px_24px_rgba(0,0,0,0.08)]">
      <div className="font-medium text-[#18181B]">{item.product_name}</div>
      <div className="mt-0.5 text-[11.5px] text-[#A1A1AA] tabular-nums">
        {item.sku} · 销量 {formatInteger(item.sold_qty)} 件
      </div>
      <div className="mt-2.5 space-y-1.5 border-t border-[#F4F4F5] pt-2 tabular-nums">
        <div className="flex justify-between gap-4">
          <span className="text-[#71717A]">销售收入</span>
          <span className="text-[#18181B]">{formatCurrency(item.total_revenue)}</span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-[#71717A]">进货成本</span>
          <span className="text-[#52525B]">{formatCurrency(item.total_cost)}</span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-[#71717A]">已实现毛利</span>
          <span className="font-medium text-[#18181B]">{formatCurrency(item.gross_profit)}</span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-[#71717A]">综合毛利率</span>
          <span className="text-[#059669]">{formatPercent(item.profit_margin)}</span>
        </div>
      </div>
    </div>
  );
}

function RecentRecordTooltip({
  active,
  payload,
}: {
  active?: boolean;
  payload?: Array<{ payload: FinanceProfitRecordItem & { formattedTime?: string } }>;
}) {
  if (!active || !payload || payload.length === 0) return null;
  const rec = payload[0].payload;
  return (
    <div className="min-w-[240px] rounded-lg border border-[#E4E4E7] bg-white px-3.5 py-3 text-[12.5px] shadow-[0_8px_24px_rgba(0,0,0,0.08)]">
      <div className="font-medium text-[#18181B]">{rec.product_name}</div>
      <div className="mt-0.5 text-[11.5px] text-[#71717A] tabular-nums">
        {rec.department_name || '直属大区'} · {rec.order_no} · {formatInteger(rec.qty)} 件
      </div>
      <div className="mt-2.5 space-y-1.5 border-t border-[#F4F4F5] pt-2 tabular-nums">
        <div className="flex justify-between gap-4">
          <span className="text-[#71717A]">销售收入</span>
          <span className="text-[#18181B]">{formatCurrency(rec.total_revenue)}</span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-[#71717A]">已实现毛利</span>
          <span className="font-medium text-[#18181B]">{formatCurrency(rec.gross_profit)}</span>
        </div>
        <div className="flex justify-between gap-4">
          <span className="text-[#71717A]">毛利率</span>
          <span className="text-[#059669]">{formatPercent(rec.profit_margin)}</span>
        </div>
        <div className="pt-0.5 text-[11px] text-[#A1A1AA]">
          {rec.formattedTime || formatDateTime(rec.created_at)}
        </div>
      </div>
    </div>
  );
}

function ByProductProfitTable({ items }: { items: FinanceProductProfitItem[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
            <th className="px-6 py-3">#</th>
            <th className="px-4 py-3">商品名称</th>
            <th className="px-4 py-3">分类</th>
            <th className="px-4 py-3 text-right">销量</th>
            <th className="px-4 py-3 text-right">销售收入</th>
            <th className="px-4 py-3 text-right">进货成本</th>
            <th className="px-4 py-3 text-right">已实现毛利</th>
            <th className="px-6 py-3 text-right">毛利率</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
          {items.map((item, idx) => (
            <tr key={item.product_id} className="transition-colors hover:bg-[#FAFAFA]">
              <td className="px-6 py-3.5 text-[#A1A1AA] tabular-nums">{idx + 1}</td>
              <td className="px-4 py-3.5">
                <div className="font-medium text-[#18181B]">{item.product_name}</div>
                <div className="mt-0.5 text-[12px] text-[#A1A1AA] tabular-nums">{item.sku}</div>
              </td>
              <td className="px-4 py-3.5 text-[#52525B]">{item.category}</td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                {formatInteger(item.sold_qty)} 件
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                {formatCurrency(item.total_revenue)}
              </td>
              <td className="px-4 py-3.5 text-right text-[#71717A] tabular-nums">
                {formatCurrency(item.total_cost)}
              </td>
              <td className="px-4 py-3.5 text-right font-medium text-[#18181B] tabular-nums">
                {formatCurrency(item.gross_profit)}
              </td>
              <td className="px-6 py-3.5 text-right tabular-nums">
                <div className="inline-flex items-center justify-end gap-2.5">
                  <div className="hidden h-1.5 w-14 overflow-hidden rounded-full bg-[#F4F4F5] sm:block">
                    <div
                      className="h-full rounded-full bg-[#18181B]"
                      style={{ width: `${Math.max(0, Math.min(100, item.profit_margin))}%` }}
                    />
                  </div>
                  <span className="w-[52px] text-right text-[#52525B]">
                    {formatPercent(item.profit_margin)}
                  </span>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function RecentProfitRecordsTable({ records }: { records: FinanceProfitRecordItem[] }) {
  if (records.length === 0) {
    return (
      <div className="px-6 py-12 text-center text-[13.5px] text-[#71717A]">
        暂无逐单毛利流水记录
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
            <th className="px-6 py-3">入账时间</th>
            <th className="px-4 py-3">订单编号</th>
            <th className="px-4 py-3">成交大区</th>
            <th className="px-4 py-3">商品名称</th>
            <th className="px-4 py-3 text-right">数量</th>
            <th className="px-4 py-3 text-right">进价 / 售价</th>
            <th className="px-4 py-3 text-right">销售收入</th>
            <th className="px-4 py-3 text-right">已实现毛利</th>
            <th className="px-6 py-3 text-right">毛利率</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
          {records.map((rec) => (
            <tr key={rec.order_no} className="transition-colors hover:bg-[#FAFAFA]">
              <td className="whitespace-nowrap px-6 py-3.5 text-[#71717A] tabular-nums">
                {formatDateTime(rec.created_at)}
              </td>
              <td className="whitespace-nowrap px-4 py-3.5 text-[#52525B] tabular-nums">
                {rec.order_no}
              </td>
              <td className="whitespace-nowrap px-4 py-3.5 text-[#52525B]">
                {rec.department_name || '—'}
              </td>
              <td className="px-4 py-3.5">
                <div className="font-medium text-[#18181B]">{rec.product_name}</div>
                <div className="mt-0.5 text-[12px] text-[#A1A1AA] tabular-nums">{rec.sku}</div>
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">{formatInteger(rec.qty)}</td>
              <td className="px-4 py-3.5 text-right text-[#71717A] tabular-nums">
                {formatCurrency(rec.cost_unit_price)} / {formatCurrency(rec.sale_unit_price)}
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                {formatCurrency(rec.total_revenue)}
              </td>
              <td className="px-4 py-3.5 text-right font-medium text-[#18181B] tabular-nums">
                {formatCurrency(rec.gross_profit)}
              </td>
              <td className="px-6 py-3.5 text-right text-[#059669] tabular-nums">
                {formatPercent(rec.profit_margin)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
