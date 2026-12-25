import { useCallback, useEffect, useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ApiError, fetchFinanceSummaryApi } from '../lib/api';
import {
  formatCompactCurrency,
  formatCurrency,
  formatInteger,
  formatPercent,
  shortenProductName,
} from '../lib/format';
import type {
  FinanceProductProfitItem,
  FinanceProfitRecordItem,
  FinanceSummaryResponse,
} from '../types/api';
import { UnderlineTabs } from './UnderlineTabs';

type ChartViewMode = 'compare' | 'ranking' | 'trend';
type DetailTabKey = 'by_product' | 'recent_records';

export function FinancePage() {
  const [data, setData] = useState<FinanceSummaryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [chartMode, setChartMode] = useState<ChartViewMode>('compare');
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
      setErrorMsg(err instanceof Error ? err.message : '加载财务毛利汇总数据失败');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadFinance(false);
  }, [loadFinance]);

  const productChartData = useMemo(() => {
    if (!data) return [];
    return data.by_product.map((item) => ({
      ...item,
      shortName: shortenProductName(item.product_name),
    }));
  }, [data]);

  const recentTrendData = useMemo(() => {
    if (!data) return [];
    // 按时间正序绘制近期逐单收入与毛利面积图
    return [...data.recent_profit_records].reverse().map((rec, index) => ({
      ...rec,
      seqLabel: rec.order_no.slice(-6) || `第${index + 1}单`,
    }));
  }, [data]);

  return (
    <div className="mx-auto max-w-[1360px] px-6 py-7">
      {/* 顶部标题与一键刷新 */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-medium tracking-tight text-[#111827]">
            财务毛利与经营现金流
          </h1>
          <p className="mt-1 text-[13.5px] font-normal text-[#64748B]">
            实时核算已实现销售毛利账、采购库存资金账及最近二十笔成交订单利润流水
          </p>
        </div>

        <button
          type="button"
          onClick={() => void loadFinance(true)}
          disabled={loading || refreshing}
          className="inline-flex h-[34px] items-center gap-1.5 rounded-lg border border-[#D5D9E2] bg-white px-3.5 text-[13px] font-normal text-[#334155] transition-colors hover:bg-[#F8FAFC] disabled:opacity-50"
        >
          <RefreshCw
            size={13.5}
            strokeWidth={1.7}
            className={refreshing ? 'animate-spin text-[#2563EB]' : 'text-[#64748B]'}
          />
          <span>{refreshing ? '刷新中…' : '刷新数据'}</span>
        </button>
      </div>

      {errorMsg && (
        <div className="mt-5 rounded-xl border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 text-[13px] text-[#B91C1C]">
          {errorMsg}
        </div>
      )}

      {loading && !data ? (
        <div className="mt-6 space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            {[1, 2, 3, 4, 5].map((i) => (
              <div
                key={i}
                className="h-[112px] animate-pulse rounded-xl border border-[#E6E8EF] bg-white p-5"
              />
            ))}
          </div>
          <div className="h-[420px] animate-pulse rounded-xl border border-[#E6E8EF] bg-white" />
        </div>
      ) : data ? (
        <>
          {/* 一、双账本五大核心财务指标 */}
          <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-5">
            <FinanceMetricCard
              ledgerTag="销售毛利账"
              label="累计销售收入"
              value={formatCurrency(data.total_sales_revenue)}
              subtext={`已售进货成本 ${formatCurrency(data.realized_cogs)}`}
            />
            <FinanceMetricCard
              ledgerTag="销售毛利账"
              label="已实现总毛利"
              value={formatCurrency(data.total_gross_profit)}
              subtext={`累计核算 ${formatInteger(data.profit_order_count)} 笔成交订单`}
              accent="blue"
            />
            <FinanceMetricCard
              ledgerTag="销售毛利账"
              label="综合毛利率"
              value={formatPercent(data.blended_profit_margin)}
              subtext="总毛利占累计已实现销售收入比"
            />
            <FinanceMetricCard
              ledgerTag="资金与库存账"
              label="经营现金流净额"
              value={formatCurrency(data.operating_cashflow_net)}
              subtext={`累计采购总支出 ${formatCurrency(data.total_procurement_cost)}`}
              accent={data.operating_cashflow_net < 0 ? 'amber' : 'normal'}
            />
            <FinanceMetricCard
              ledgerTag="资金与库存账"
              label="当前在库货值"
              value={formatCurrency(data.inventory_asset_value)}
              subtext="实时在库库存按采购进价折算"
            />
          </div>

          {/* 二、中部极简蓝系交互图表卡片（对齐参考图表头内嵌核心指标与纯白 1px 细边框质感） */}
          <div className="mt-7 overflow-hidden rounded-xl border border-[#E6E8EF] bg-white">
            {/* 卡片顶部：左侧标题说明 + 右侧分割线交互指标格 */}
            <div className="flex flex-col justify-between border-b border-[#E6E8EF] lg:flex-row lg:items-stretch">
              <div className="flex flex-1 flex-col justify-center px-6 py-5">
                <h2 className="text-[15px] font-medium text-[#111827]">
                  {chartMode === 'compare' && '各商品销售收入与已实现毛利对比'}
                  {chartMode === 'ranking' && '分商品已实现毛利贡献横向排行'}
                  {chartMode === 'trend' && '近期成交订单收入与毛利趋势'}
                </h2>
                <p className="mt-1 text-[13px] font-normal text-[#64748B]">
                  {chartMode === 'compare' &&
                    '直观对比全量在管商品的累计销售收入与已实现毛利，悬停柱体查看单品成本与毛利率'}
                  {chartMode === 'ranking' &&
                    '按单品累计毛利从高到低横向排列，快速定位核心利润贡献主力产品'}
                  {chartMode === 'trend' &&
                    '按入账先后顺序展示最近成交订单的销售收入与单笔毛利波动情况'}
                </p>
              </div>

              <div className="grid grid-cols-3 border-t border-[#E6E8EF] lg:border-l lg:border-t-0">
                <button
                  type="button"
                  onClick={() => setChartMode('compare')}
                  className={`flex flex-col justify-center px-5 py-4 text-left transition-colors focus:outline-none sm:px-6 ${
                    chartMode === 'compare' ? 'bg-[#F8FAFC]' : 'bg-white hover:bg-[#FAFBFD]'
                  }`}
                >
                  <span className="flex items-center gap-1.5 text-[12px] text-[#64748B]">
                    <span className="h-2 w-2 rounded-[2px] bg-[#93C5FD]" />
                    <span>收入与毛利对比</span>
                  </span>
                  <span className="mt-1.5 text-[18px] font-semibold tracking-tight text-[#111827] tabular-nums sm:text-[20px]">
                    {formatCompactCurrency(data.total_sales_revenue)}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setChartMode('ranking')}
                  className={`flex flex-col justify-center border-l border-[#E6E8EF] px-5 py-4 text-left transition-colors focus:outline-none sm:px-6 ${
                    chartMode === 'ranking' ? 'bg-[#F8FAFC]' : 'bg-white hover:bg-[#FAFBFD]'
                  }`}
                >
                  <span className="flex items-center gap-1.5 text-[12px] text-[#64748B]">
                    <span className="h-2 w-2 rounded-[2px] bg-[#2563EB]" />
                    <span>分商品毛利排行</span>
                  </span>
                  <span className="mt-1.5 text-[18px] font-semibold tracking-tight text-[#111827] tabular-nums sm:text-[20px]">
                    {formatCompactCurrency(data.total_gross_profit)}
                  </span>
                </button>

                <button
                  type="button"
                  onClick={() => setChartMode('trend')}
                  className={`flex flex-col justify-center border-l border-[#E6E8EF] px-5 py-4 text-left transition-colors focus:outline-none sm:px-6 ${
                    chartMode === 'trend' ? 'bg-[#F8FAFC]' : 'bg-white hover:bg-[#FAFBFD]'
                  }`}
                >
                  <span className="flex items-center gap-1.5 text-[12px] text-[#64748B]">
                    <span className="h-2 w-2 rounded-[2px] bg-[#60A5FA]" />
                    <span>近期逐单面积图</span>
                  </span>
                  <span className="mt-1.5 text-[18px] font-semibold tracking-tight text-[#111827] tabular-nums sm:text-[20px]">
                    {formatInteger(data.recent_profit_records.length)} 笔
                  </span>
                </button>
              </div>
            </div>

            {/* 图表画布区 */}
            <div className="px-6 pb-6 pt-6">
              {chartMode === 'compare' && (
                <>
                  <div className="h-[320px] w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={productChartData}
                        margin={{ top: 8, right: 12, left: 4, bottom: 8 }}
                        barGap={5}
                      >
                        <CartesianGrid stroke="#F1F5F9" vertical={false} />
                        <XAxis
                          dataKey="shortName"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#64748B', fontSize: 12 }}
                          dy={8}
                          interval={0}
                        />
                        <YAxis
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#64748B', fontSize: 12 }}
                          width={70}
                          tickFormatter={(val: number) =>
                            val >= 10000 ? `¥${(val / 10000).toFixed(0)}万` : `¥${val}`
                          }
                        />
                        <Tooltip
                          cursor={{ fill: '#F8FAFC' }}
                          content={<ProductChartTooltip />}
                        />
                        <Bar
                          dataKey="total_revenue"
                          name="累计销售收入"
                          fill="#93C5FD"
                          radius={[4, 4, 0, 0]}
                          maxBarSize={26}
                        />
                        <Bar
                          dataKey="gross_profit"
                          name="已实现毛利"
                          fill="#2563EB"
                          radius={[4, 4, 0, 0]}
                          maxBarSize={26}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <ChartLegend
                    items={[
                      { color: '#93C5FD', label: '累计销售收入' },
                      { color: '#2563EB', label: '已实现毛利' },
                    ]}
                  />
                </>
              )}

              {chartMode === 'ranking' && (
                <>
                  <div className="h-[340px] w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={productChartData}
                        layout="vertical"
                        margin={{ top: 4, right: 24, left: 16, bottom: 4 }}
                      >
                        <CartesianGrid stroke="#F1F5F9" horizontal={false} />
                        <XAxis
                          type="number"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#64748B', fontSize: 12 }}
                          tickFormatter={(val: number) =>
                            val >= 10000 ? `¥${(val / 10000).toFixed(1)}万` : `¥${val}`
                          }
                        />
                        <YAxis
                          type="category"
                          dataKey="shortName"
                          axisLine={false}
                          tickLine={false}
                          width={110}
                          tick={{ fill: '#475569', fontSize: 12.5 }}
                        />
                        <Tooltip
                          cursor={{ fill: '#F8FAFC' }}
                          content={<ProductChartTooltip />}
                        />
                        <Bar
                          dataKey="gross_profit"
                          name="已实现毛利"
                          fill="#60A5FA"
                          radius={[0, 5, 5, 0]}
                          barSize={18}
                        />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                  <ChartLegend items={[{ color: '#60A5FA', label: '单品累计已实现毛利' }]} />
                </>
              )}

              {chartMode === 'trend' && (
                <>
                  <div className="h-[320px] w-full">
                    <ResponsiveContainer width="100%" height="100%">
                      <AreaChart
                        data={recentTrendData}
                        margin={{ top: 8, right: 16, left: 4, bottom: 8 }}
                      >
                        <defs>
                          <linearGradient id="revAreaFill" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="#93C5FD" stopOpacity={0.42} />
                            <stop offset="95%" stopColor="#93C5FD" stopOpacity={0.03} />
                          </linearGradient>
                          <linearGradient id="gpAreaFill" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="5%" stopColor="#2563EB" stopOpacity={0.32} />
                            <stop offset="95%" stopColor="#2563EB" stopOpacity={0.03} />
                          </linearGradient>
                        </defs>
                        <CartesianGrid stroke="#F1F5F9" vertical={false} />
                        <XAxis
                          dataKey="seqLabel"
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#64748B', fontSize: 12 }}
                          dy={8}
                        />
                        <YAxis
                          axisLine={false}
                          tickLine={false}
                          tick={{ fill: '#64748B', fontSize: 12 }}
                          width={70}
                          tickFormatter={(val: number) =>
                            val >= 10000 ? `¥${(val / 10000).toFixed(1)}万` : `¥${val}`
                          }
                        />
                        <Tooltip content={<RecentRecordTooltip />} />
                        <Area
                          type="monotone"
                          dataKey="total_revenue"
                          name="单笔销售收入"
                          stroke="#60A5FA"
                          strokeWidth={1.75}
                          fill="url(#revAreaFill)"
                        />
                        <Area
                          type="monotone"
                          dataKey="gross_profit"
                          name="单笔已实现毛利"
                          stroke="#2563EB"
                          strokeWidth={1.85}
                          fill="url(#gpAreaFill)"
                        />
                      </AreaChart>
                    </ResponsiveContainer>
                  </div>
                  <ChartLegend
                    items={[
                      { color: '#93C5FD', label: '单笔销售收入' },
                      { color: '#2563EB', label: '单笔已实现毛利' },
                    ]}
                  />
                </>
              )}
            </div>
          </div>

          {/* 三、底部下划线切换明细台账：分商品毛利明细 vs 最近 20 条逐单毛利流水 */}
          <div className="mt-7 overflow-hidden rounded-xl border border-[#E6E8EF] bg-white">
            <div className="px-6 pt-5">
              <UnderlineTabs<DetailTabKey>
                activeKey={detailTab}
                onChange={setDetailTab}
                items={[
                  {
                    key: 'by_product',
                    label: '分商品毛利明细',
                    count: data.by_product.length,
                  },
                  {
                    key: 'recent_records',
                    label: '最近 20 条逐单毛利流水',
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
  ledgerTag,
  label,
  value,
  subtext,
  accent = 'normal',
}: {
  ledgerTag: string;
  label: string;
  value: string;
  subtext: string;
  accent?: 'normal' | 'blue' | 'amber';
}) {
  const valueClass =
    accent === 'blue'
      ? 'text-[#1D4ED8]'
      : accent === 'amber'
        ? 'text-[#B45309]'
        : 'text-[#111827]';

  return (
    <div className="flex flex-col justify-between rounded-xl border border-[#E6E8EF] bg-white px-5 py-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[13px] font-normal text-[#64748B]">{label}</span>
        <span className="rounded border border-[#EEF0F5] bg-[#FAFBFD] px-1.5 py-0.5 text-[11px] text-[#64748B]">
          {ledgerTag}
        </span>
      </div>
      <div className={`mt-2.5 text-[21px] font-semibold tracking-tight tabular-nums ${valueClass}`}>
        {value}
      </div>
      <div className="mt-2 text-[12px] text-[#64748B] tabular-nums">{subtext}</div>
    </div>
  );
}

function ChartLegend({ items }: { items: { color: string; label: string }[] }) {
  return (
    <div className="mt-3 flex items-center justify-center gap-6 text-[12.5px] text-[#475569]">
      {items.map((item) => (
        <div key={item.label} className="flex items-center gap-2">
          <span
            className="h-2.5 w-2.5 rounded-[2px]"
            style={{ backgroundColor: item.color }}
          />
          <span>{item.label}</span>
        </div>
      ))}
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
  if (!active || !payload || payload.length === 0) {
    return null;
  }
  const item = payload[0].payload;
  return (
    <div className="min-w-[230px] rounded-lg border border-[#E5E7EF] bg-white px-3.5 py-3 text-[12.5px] shadow-[0_6px_20px_rgba(15,23,42,0.08)]">
      <div className="font-medium text-[#111827]">{item.product_name}</div>
      <div className="mt-0.5 text-[11.5px] text-[#64748B] tabular-nums">
        商品编码：{item.sku} · 累计销量 {formatInteger(item.sold_qty)} 件
      </div>
      <div className="mt-2.5 space-y-1.5 border-t border-[#F1F5F9] pt-2 tabular-nums">
        <div className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-[#64748B]">
            <span className="h-2 w-2 rounded-[2px] bg-[#93C5FD]" />
            <span>累计销售收入</span>
          </span>
          <span className="text-[#111827]">{formatCurrency(item.total_revenue)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-[#64748B]">
            <span className="h-2 w-2 rounded-[2px] bg-[#CBD5E1]" />
            <span>累计进货成本</span>
          </span>
          <span className="text-[#475569]">{formatCurrency(item.total_cost)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-[#64748B]">
            <span className="h-2 w-2 rounded-[2px] bg-[#2563EB]" />
            <span>已实现毛利</span>
          </span>
          <span className="font-medium text-[#1D4ED8]">{formatCurrency(item.gross_profit)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="text-[#64748B]">单品毛利率</span>
          <span className="text-[#111827]">{formatPercent(item.profit_margin)}</span>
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
  payload?: Array<{ payload: FinanceProfitRecordItem }>;
}) {
  if (!active || !payload || payload.length === 0) {
    return null;
  }
  const rec = payload[0].payload;
  return (
    <div className="min-w-[240px] rounded-lg border border-[#E5E7EF] bg-white px-3.5 py-3 text-[12.5px] shadow-[0_6px_20px_rgba(15,23,42,0.08)]">
      <div className="font-medium text-[#111827] tabular-nums">订单号：{rec.order_no}</div>
      <div className="mt-0.5 text-[11.5px] text-[#64748B]">
        {rec.department_name || '直属大区'} · {rec.product_name}（{formatInteger(rec.qty)} 件）
      </div>
      <div className="mt-2.5 space-y-1.5 border-t border-[#F1F5F9] pt-2 tabular-nums">
        <div className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-[#64748B]">
            <span className="h-2 w-2 rounded-[2px] bg-[#93C5FD]" />
            <span>单笔销售收入</span>
          </span>
          <span className="text-[#111827]">{formatCurrency(rec.total_revenue)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="flex items-center gap-1.5 text-[#64748B]">
            <span className="h-2 w-2 rounded-[2px] bg-[#2563EB]" />
            <span>单笔已实现毛利</span>
          </span>
          <span className="font-medium text-[#1D4ED8]">{formatCurrency(rec.gross_profit)}</span>
        </div>
        <div className="flex items-center justify-between gap-4">
          <span className="text-[#64748B]">单笔毛利率</span>
          <span className="text-[#111827]">{formatPercent(rec.profit_margin)}</span>
        </div>
        <div className="pt-0.5 text-[11px] text-[#94A3B8]">入账时间：{rec.created_at}</div>
      </div>
    </div>
  );
}

function ByProductProfitTable({ items }: { items: FinanceProductProfitItem[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#EEF0F5] bg-[#FAFBFD] text-[12.5px] text-[#64748B]">
            <th className="px-6 py-3 font-normal">排名</th>
            <th className="px-4 py-3 font-normal">商品名称与编码</th>
            <th className="px-4 py-3 font-normal">商品分类</th>
            <th className="px-4 py-3 text-right font-normal">累计销量</th>
            <th className="px-4 py-3 text-right font-normal">累计销售收入</th>
            <th className="px-4 py-3 text-right font-normal">累计进货成本</th>
            <th className="px-4 py-3 text-right font-normal">已实现毛利</th>
            <th className="px-6 py-3 text-right font-normal">综合毛利率</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F1F3F7] text-[#1F2937]">
          {items.map((item, idx) => (
            <tr key={item.product_id} className="transition-colors hover:bg-[#FAFBFD]">
              <td className="px-6 py-3.5 text-[#64748B] tabular-nums">{idx + 1}</td>
              <td className="px-4 py-3.5">
                <div className="text-[#111827]">{item.product_name}</div>
                <div className="mt-0.5 text-[12px] text-[#64748B] tabular-nums">
                  商品编码：{item.sku}
                </div>
              </td>
              <td className="px-4 py-3.5 text-[#475569]">{item.category}</td>
              <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                {formatInteger(item.sold_qty)} 件
              </td>
              <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                {formatCurrency(item.total_revenue)}
              </td>
              <td className="px-4 py-3.5 text-right text-[#64748B] tabular-nums">
                {formatCurrency(item.total_cost)}
              </td>
              <td className="px-4 py-3.5 text-right text-[#1D4ED8] tabular-nums">
                {formatCurrency(item.gross_profit)}
              </td>
              <td className="px-6 py-3.5 text-right tabular-nums">
                <div className="inline-flex items-center justify-end gap-2.5">
                  <div className="hidden h-1.5 w-16 overflow-hidden rounded-full bg-[#EEF2F6] sm:block">
                    <div
                      className="h-full rounded-full bg-[#3B82F6]"
                      style={{
                        width: `${Math.max(0, Math.min(100, item.profit_margin))}%`,
                      }}
                    />
                  </div>
                  <span className="w-[54px] text-right text-[#111827]">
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
      <div className="px-6 py-12 text-center text-[13.5px] text-[#64748B]">
        暂无已核算的逐单毛利流水记录
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#EEF0F5] bg-[#FAFBFD] text-[12.5px] text-[#64748B]">
            <th className="px-6 py-3 font-normal">入账时间</th>
            <th className="px-4 py-3 font-normal">销售订单编号</th>
            <th className="px-4 py-3 font-normal">成交大区</th>
            <th className="px-4 py-3 font-normal">商品名称与编码</th>
            <th className="px-4 py-3 text-right font-normal">成交数量</th>
            <th className="px-4 py-3 text-right font-normal">核算进价</th>
            <th className="px-4 py-3 text-right font-normal">成交单价</th>
            <th className="px-4 py-3 text-right font-normal">销售总收入</th>
            <th className="px-4 py-3 text-right font-normal">已实现毛利</th>
            <th className="px-6 py-3 text-right font-normal">单笔毛利率</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F1F3F7] text-[#1F2937]">
          {records.map((rec) => (
            <tr key={rec.order_no} className="transition-colors hover:bg-[#FAFBFD]">
              <td className="whitespace-nowrap px-6 py-3.5 text-[#64748B] tabular-nums">
                {rec.created_at}
              </td>
              <td className="whitespace-nowrap px-4 py-3.5 text-[#111827] tabular-nums">
                {rec.order_no}
              </td>
              <td className="whitespace-nowrap px-4 py-3.5 text-[#475569]">
                {rec.department_name || '—'}
              </td>
              <td className="px-4 py-3.5">
                <div className="text-[#111827]">{rec.product_name}</div>
                <div className="mt-0.5 text-[12px] text-[#64748B] tabular-nums">
                  商品编码：{rec.sku}
                </div>
              </td>
              <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                {formatInteger(rec.qty)} 件
              </td>
              <td className="px-4 py-3.5 text-right text-[#64748B] tabular-nums">
                {formatCurrency(rec.cost_unit_price)}
              </td>
              <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                {formatCurrency(rec.sale_unit_price)}
              </td>
              <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                {formatCurrency(rec.total_revenue)}
              </td>
              <td className="px-4 py-3.5 text-right text-[#1D4ED8] tabular-nums">
                {formatCurrency(rec.gross_profit)}
              </td>
              <td className="px-6 py-3.5 text-right text-[#111827] tabular-nums">
                {formatPercent(rec.profit_margin)}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
