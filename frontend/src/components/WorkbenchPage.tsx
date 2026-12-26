import { useCallback, useEffect, useMemo, useState } from 'react';
import { ArrowUpRight, RefreshCw } from 'lucide-react';
import { ApiError, fetchPortalOverviewApi } from '../lib/api';
import {
  formatCompactCurrency,
  formatCurrency,
  formatDemandStatusLabel,
  formatInteger,
  formatPercent,
  formatPriorityLabel,
} from '../lib/format';
import type {
  AssistantPrefill,
  AuthUserInfo,
  NavKey,
  PortalAllProductItem,
  PortalDemandItem,
  PortalOverviewResponse,
} from '../types/api';
import { UnderlineTabs } from './UnderlineTabs';
import type { StatusFilterKey } from './WorkflowPage';

interface WorkbenchPageProps {
  user: AuthUserInfo;
  refreshSignal?: number;
  onNavigate: (
    nav: NavKey,
    options?: { prefill?: AssistantPrefill; workflowStatus?: StatusFilterKey },
  ) => void;
  onPendingCountSync?: (count: number) => void;
}

type BuyerFilterTab = 'all' | 'low_stock';
type SalesTab = 'demands' | 'inventory';
type AdminTab = 'inventory' | 'demands';

export function WorkbenchPage({
  user,
  refreshSignal = 0,
  onNavigate,
  onPendingCountSync,
}: WorkbenchPageProps) {
  const [data, setData] = useState<PortalOverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [buyerTab, setBuyerTab] = useState<BuyerFilterTab>('all');
  const [salesTab, setSalesTab] = useState<SalesTab>('demands');
  const [adminTab, setAdminTab] = useState<AdminTab>('inventory');

  const loadOverview = useCallback(
    async (isManualRefresh = false) => {
      if (isManualRefresh) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setErrorMsg(null);
      try {
        const res = await fetchPortalOverviewApi();
        setData(res);
        if (user.role === 'admin' && typeof res.pending_ticket_count === 'number') {
          onPendingCountSync?.(res.pending_ticket_count);
        }
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) {
          return;
        }
        setErrorMsg(err instanceof Error ? err.message : '加载工作台数据失败');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [user.role, onPendingCountSync],
  );

  useEffect(() => {
    void loadOverview(refreshSignal > 0);
  }, [loadOverview, refreshSignal]);

  const allProducts = useMemo(() => data?.all_products ?? [], [data]);
  const openDemands = useMemo(() => data?.open_demands ?? [], [data]);

  const inFlightRestockCount = useMemo(
    () => allProducts.filter((item) => Boolean(item.has_in_flight_restock)).length,
    [allProducts],
  );

  const tightDemandCount = useMemo(
    () => openDemands.filter((item) => item.is_supply_tight).length,
    [openDemands],
  );

  const buyerDisplayedProducts = useMemo(() => {
    if (buyerTab === 'low_stock') {
      return allProducts.filter((item) => item.is_low_stock);
    }
    return allProducts;
  }, [allProducts, buyerTab]);

  const headerMeta = useMemo(() => {
    if (user.role === 'buyer') {
      return { title: '采购工作台', subtitle: '库存水位与采购补货' };
    }
    if (user.role === 'sales') {
      return { title: '销售工作台', subtitle: '大区需求与现货配货' };
    }
    return { title: '经营工作台', subtitle: '库存、需求与经营概览' };
  }, [user.role]);

  const handleGoRestock = (item: PortalAllProductItem) => {
    const suggestedQty = item.shortage_qty > 0 ? item.shortage_qty : Math.max(5, item.safety_stock);
    onNavigate('assistant', {
      prefill: {
        title: `已预填补货指令：${item.name}`,
        summary: item.is_low_stock
          ? `当前库存 ${item.stock_qty} 件，缺口 ${item.shortage_qty} 件`
          : `当前库存 ${item.stock_qty} 件`,
        prompt: `请帮我给商品 ${item.sku}（${item.name}）发起采购补货申请，计划补货数量 ${suggestedQty} 台。`,
        mode: 'action',
      },
    });
  };

  const handleGoAllocation = (demand: PortalDemandItem) => {
    const suggestedQty = Math.max(
      1,
      Math.min(demand.remaining_qty, demand.current_stock || demand.remaining_qty),
    );
    onNavigate('assistant', {
      prefill: {
        title: `已预填配货指令：${demand.demand_no}`,
        summary: `${demand.department_name} · ${demand.product_name}，待满足 ${demand.remaining_qty} 件`,
        prompt: `请针对需求单 ${demand.demand_no}（${demand.department_name}，商品 ${demand.sku}）发起销售配货申请，配货数量 ${suggestedQty} 台。`,
        mode: 'action',
      },
    });
  };

  const handleViewTicket = () => {
    onNavigate('workflow', { workflowStatus: 'all' });
  };

  return (
    <div className="mx-auto max-w-[1200px] px-8 py-8">
      {/* 极简页头 */}
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-baseline gap-3">
          <h1 className="text-[20px] font-semibold tracking-[-0.015em] text-[#18181B]">
            {headerMeta.title}
          </h1>
          <span className="text-[13px] text-[#71717A]">{headerMeta.subtitle}</span>
        </div>

        <div className="flex items-center gap-2">
          {user.role === 'admin' && (
            <button
              type="button"
              onClick={() => onNavigate('finance')}
              className="inline-flex h-[32px] items-center gap-1 rounded-md border border-[#E4E4E7] bg-white px-3 text-[13px] font-normal text-[#18181B] transition-colors hover:bg-[#F4F4F5]"
            >
              <span>财务毛利</span>
              <ArrowUpRight size={13.5} strokeWidth={1.7} className="text-[#71717A]" />
            </button>
          )}
          <button
            type="button"
            onClick={() => void loadOverview(true)}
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
      </div>

      {errorMsg && (
        <div className="mt-5 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 text-[13px] text-[#B91C1C]">
          {errorMsg}
        </div>
      )}

      {loading && !data ? (
        <div className="mt-6 space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[1, 2, 3, 4].map((idx) => (
              <div
                key={idx}
                className="h-[98px] animate-pulse rounded-xl border border-[#E4E4E7] bg-[#FAFAFA]"
              />
            ))}
          </div>
          <div className="h-[360px] animate-pulse rounded-xl border border-[#E4E4E7] bg-[#FAFAFA]" />
        </div>
      ) : data ? (
        <>
          {/* 核心指标卡 */}
          {user.role === 'buyer' && (
            <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard
                label="在管商品"
                value={`${formatInteger(data.total_products)} 款`}
                subtext="全部在库硬件"
              />
              <MetricCard
                label="缺货预警"
                value={`${formatInteger(data.low_stock_count)} 款`}
                subtext="低于安全库存"
                dotColor={data.low_stock_count > 0 ? '#D97706' : '#10B981'}
              />
              <MetricCard
                label="缺口补货预算"
                value={formatCurrency(data.estimated_restock_total)}
                subtext="按采购进价测算"
              />
              <MetricCard
                label="补货在途"
                value={`${formatInteger(inFlightRestockCount)} 款`}
                subtext="草稿或待审中"
                dotColor={inFlightRestockCount > 0 ? '#2563EB' : '#A1A1AA'}
              />
            </div>
          )}

          {user.role === 'sales' && (
            <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard
                label="待满足需求"
                value={`${formatInteger(data.open_demand_count)} 单`}
                subtext="待配货或部分配货"
              />
              <MetricCard
                label="待交付总量"
                value={`${formatInteger(data.total_unfulfilled_qty)} 件`}
                subtext="各大区剩余需求"
              />
              <MetricCard
                label="供不应求"
                value={`${formatInteger(tightDemandCount)} 单`}
                subtext="总需求高于现货"
                dotColor={tightDemandCount > 0 ? '#D97706' : '#10B981'}
              />
              <MetricCard
                label="现货偏低"
                value={`${formatInteger(data.low_stock_count)} 款`}
                subtext={`在管共 ${formatInteger(data.total_products)} 款`}
              />
            </div>
          )}

          {user.role === 'admin' && (
            <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard
                label="已实现总毛利"
                value={formatCurrency(data.finance_summary?.total_gross_profit)}
                subtext={`销售收入 ${formatCurrency(data.finance_summary?.total_sales_revenue)}`}
                dotColor="#10B981"
                actionLabel="详情"
                onAction={() => onNavigate('finance')}
              />
              <MetricCard
                label="综合毛利率"
                value={formatPercent(data.finance_summary?.blended_profit_margin)}
                subtext={`在库货值 ${formatCompactCurrency(data.finance_summary?.inventory_asset_value)}`}
              />
              <MetricCard
                label="待审批工单"
                value={`${formatInteger(data.pending_ticket_count)} 单`}
                subtext="等待管理员审批"
                dotColor={(data.pending_ticket_count ?? 0) > 0 ? '#2563EB' : '#A1A1AA'}
                actionLabel="去审批"
                onAction={() => onNavigate('workflow', { workflowStatus: 'pending_approval' })}
              />
              <MetricCard
                label="缺货预警"
                value={`${formatInteger(data.low_stock_count)} 款`}
                subtext={`预计补货 ${formatCurrency(data.estimated_restock_total)}`}
                dotColor={data.low_stock_count > 0 ? '#D97706' : '#10B981'}
              />
            </div>
          )}

          {/* 主业务台账区 */}
          {user.role === 'buyer' && (
            <div className="mt-7 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
              <div className="px-6 pt-4">
                <UnderlineTabs<BuyerFilterTab>
                  activeKey={buyerTab}
                  onChange={setBuyerTab}
                  items={[
                    { key: 'all', label: '全部商品', count: allProducts.length },
                    { key: 'low_stock', label: '缺货预警', count: data.low_stock_count },
                  ]}
                />
              </div>

              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-[13.5px] font-normal">
                  <thead>
                    <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
                      <th className="px-6 py-3">商品名称</th>
                      <th className="px-4 py-3">分类</th>
                      <th className="px-4 py-3">供应商</th>
                      <th className="px-4 py-3 text-right">实时 / 安全库存</th>
                      <th className="px-4 py-3 text-right">采购进价</th>
                      <th className="px-4 py-3 text-right">缺口预算</th>
                      <th className="px-4 py-3">状态</th>
                      <th className="px-6 py-3 text-right">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
                    {buyerDisplayedProducts.map((item) => (
                      <tr key={item.id} className="transition-colors hover:bg-[#FAFAFA]">
                        <td className="px-6 py-3.5">
                          <div className="font-medium text-[#18181B]">{item.name}</div>
                          <div className="mt-0.5 text-[12px] text-[#A1A1AA] tabular-nums">
                            {item.sku}
                          </div>
                        </td>
                        <td className="px-4 py-3.5 text-[#52525B]">{item.category}</td>
                        <td className="px-4 py-3.5">
                          <div className="text-[#18181B]">{item.supplier_name || '—'}</div>
                          {item.lead_time_days !== null && item.lead_time_days !== undefined && (
                            <div className="mt-0.5 text-[12px] text-[#A1A1AA] tabular-nums">
                              交期 {item.lead_time_days} 天
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3.5 text-right tabular-nums">
                          <div>
                            <span
                              className={
                                item.is_low_stock
                                  ? 'font-medium text-[#B45309]'
                                  : 'font-medium text-[#18181B]'
                              }
                            >
                              {formatInteger(item.stock_qty)}
                            </span>
                            <span className="text-[#A1A1AA]">
                              {' '}
                              / {formatInteger(item.safety_stock)}
                            </span>
                          </div>
                          {item.is_low_stock && (
                            <div className="mt-0.5 text-[12px] text-[#B45309]">
                              缺 {formatInteger(item.shortage_qty)} 件
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3.5 text-right text-[#18181B] tabular-nums">
                          {formatCurrency(item.purchase_unit_price)}
                        </td>
                        <td className="px-4 py-3.5 text-right tabular-nums">
                          {item.is_low_stock ? (
                            <span className="text-[#18181B]">
                              {formatCurrency(item.estimated_restock_amount)}
                            </span>
                          ) : (
                            <span className="text-[#A1A1AA]">—</span>
                          )}
                        </td>
                        <td className="px-4 py-3.5">
                          <div className="space-y-1">
                            <StatusDot
                              color={item.is_low_stock ? '#D97706' : '#10B981'}
                              text={item.is_low_stock ? '库存偏低' : '库存正常'}
                            />
                            {item.has_in_flight_restock && (
                              <div className="flex items-center gap-1.5 text-[12px] text-[#2563EB] tabular-nums">
                                <span className="h-1.5 w-1.5 rounded-full bg-[#2563EB]" />
                                <span>在途 {item.in_flight_ticket_no}</span>
                              </div>
                            )}
                          </div>
                        </td>
                        <td className="px-6 py-3.5 text-right">
                          {item.has_in_flight_restock ? (
                            <button
                              type="button"
                              onClick={handleViewTicket}
                              className="inline-flex h-[28px] items-center rounded-md border border-[#E4E4E7] bg-white px-2.5 text-[12.5px] text-[#52525B] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B]"
                            >
                              查看在途
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => handleGoRestock(item)}
                              className="inline-flex h-[28px] items-center rounded-md bg-[#18181B] px-2.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#27272A]"
                            >
                              去补货
                            </button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}

          {user.role === 'sales' && (
            <div className="mt-7 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
              <div className="px-6 pt-4">
                <UnderlineTabs<SalesTab>
                  activeKey={salesTab}
                  onChange={setSalesTab}
                  items={[
                    { key: 'demands', label: '待满足地区需求', count: openDemands.length },
                    { key: 'inventory', label: '现货库存', count: allProducts.length },
                  ]}
                />
              </div>

              {salesTab === 'demands' ? (
                <SalesDemandsTable
                  demands={openDemands}
                  showActionColumn
                  onGoAllocation={handleGoAllocation}
                  onViewTicket={handleViewTicket}
                />
              ) : (
                <SalesInventoryTable products={allProducts} />
              )}
            </div>
          )}

          {user.role === 'admin' && (
            <div className="mt-7 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
              <div className="px-6 pt-4">
                <UnderlineTabs<AdminTab>
                  activeKey={adminTab}
                  onChange={setAdminTab}
                  items={[
                    { key: 'inventory', label: '商品库存与进价', count: allProducts.length },
                    { key: 'demands', label: '待满足大区需求', count: openDemands.length },
                  ]}
                />
              </div>

              {adminTab === 'inventory' ? (
                <AdminInventoryTable products={allProducts} onViewTicket={handleViewTicket} />
              ) : (
                <SalesDemandsTable
                  demands={openDemands}
                  showActionColumn={false}
                  onGoAllocation={handleGoAllocation}
                  onViewTicket={handleViewTicket}
                />
              )}
            </div>
          )}
        </>
      ) : null}
    </div>
  );
}

interface MetricCardProps {
  label: string;
  value: string;
  subtext: string;
  dotColor?: string;
  actionLabel?: string;
  onAction?: () => void;
}

function MetricCard({
  label,
  value,
  subtext,
  dotColor,
  actionLabel,
  onAction,
}: MetricCardProps) {
  return (
    <div className="flex flex-col justify-between rounded-xl border border-[#E4E4E7] bg-white px-5 py-4">
      <div className="flex items-center justify-between gap-2">
        <span className="flex items-center gap-1.5 text-[12.5px] font-medium text-[#71717A]">
          {dotColor && (
            <span className="h-1.5 w-1.5 rounded-full" style={{ backgroundColor: dotColor }} />
          )}
          <span>{label}</span>
        </span>
        {actionLabel && onAction && (
          <button
            type="button"
            onClick={onAction}
            className="inline-flex items-center gap-0.5 text-[12px] text-[#52525B] transition-colors hover:text-[#18181B]"
          >
            <span>{actionLabel}</span>
            <ArrowUpRight size={12} strokeWidth={1.75} />
          </button>
        )}
      </div>
      <div className="mt-2.5 text-[22px] font-semibold tracking-[-0.02em] text-[#18181B] tabular-nums">
        {value}
      </div>
      <div className="mt-1.5 text-[12px] text-[#A1A1AA] tabular-nums">{subtext}</div>
    </div>
  );
}

function StatusDot({ color, text }: { color: string; text: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 text-[12.5px] text-[#52525B]">
      <span className="h-1.5 w-1.5 shrink-0 rounded-full" style={{ backgroundColor: color }} />
      <span>{text}</span>
    </span>
  );
}

function SalesDemandsTable({
  demands,
  showActionColumn,
  onGoAllocation,
  onViewTicket,
}: {
  demands: PortalDemandItem[];
  showActionColumn: boolean;
  onGoAllocation: (demand: PortalDemandItem) => void;
  onViewTicket: () => void;
}) {
  if (demands.length === 0) {
    return (
      <div className="px-6 py-12 text-center text-[13.5px] text-[#71717A]">
        暂无待满足的地区需求
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
            <th className="px-6 py-3">需求单与大区</th>
            <th className="px-4 py-3">需求商品</th>
            <th className="px-4 py-3">优先级</th>
            <th className="px-4 py-3 text-right">待满足 / 总需</th>
            <th className="px-4 py-3 text-right">现货对比</th>
            <th className="px-4 py-3 text-right">意向单价</th>
            <th className="px-4 py-3">配货状态</th>
            {showActionColumn && <th className="px-6 py-3 text-right">操作</th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
          {demands.map((demand) => {
            const priorityColor =
              demand.priority === 'high'
                ? '#DC2626'
                : demand.priority === 'medium'
                  ? '#2563EB'
                  : '#A1A1AA';
            return (
              <tr key={demand.demand_no} className="transition-colors hover:bg-[#FAFAFA]">
                <td className="px-6 py-3.5">
                  <div className="font-medium text-[#18181B] tabular-nums">{demand.demand_no}</div>
                  <div className="mt-0.5 text-[12px] text-[#71717A]">
                    {demand.department_name} · {formatDemandStatusLabel(demand.status)}
                  </div>
                </td>
                <td className="px-4 py-3.5">
                  <div className="text-[#18181B]">{demand.product_name}</div>
                  <div className="mt-0.5 text-[12px] text-[#A1A1AA] tabular-nums">
                    {demand.sku}
                  </div>
                </td>
                <td className="px-4 py-3.5">
                  <StatusDot color={priorityColor} text={formatPriorityLabel(demand.priority)} />
                </td>
                <td className="px-4 py-3.5 text-right tabular-nums">
                  <div className="font-medium text-[#18181B]">
                    {formatInteger(demand.remaining_qty)} 件
                  </div>
                  <div className="mt-0.5 text-[12px] text-[#A1A1AA]">
                    已配 {formatInteger(demand.fulfilled_qty)} / {formatInteger(demand.requested_qty)}
                  </div>
                </td>
                <td className="px-4 py-3.5 text-right tabular-nums">
                  <div className="text-[#18181B]">现货 {formatInteger(demand.current_stock)}</div>
                  <div className="mt-0.5 flex justify-end">
                    <StatusDot
                      color={demand.is_supply_tight ? '#D97706' : '#10B981'}
                      text={demand.is_supply_tight ? '供不应求' : '可覆盖'}
                    />
                  </div>
                </td>
                <td className="px-4 py-3.5 text-right text-[#18181B] tabular-nums">
                  {formatCurrency(demand.quoted_unit_price)}
                </td>
                <td className="px-4 py-3.5">
                  {demand.has_in_flight_allocation ? (
                    <div className="space-y-0.5">
                      <button
                        type="button"
                        onClick={onViewTicket}
                        className="flex items-center gap-1.5 text-[12.5px] text-[#2563EB] hover:underline tabular-nums"
                      >
                        <span className="h-1.5 w-1.5 rounded-full bg-[#2563EB]" />
                        <span>{demand.in_flight_ticket_no}</span>
                      </button>
                      <div className="text-[12px] text-[#A1A1AA] tabular-nums">
                        在途 {formatInteger(demand.in_flight_allocated_qty)} 件
                      </div>
                    </div>
                  ) : (
                    <span className="text-[12.5px] text-[#A1A1AA]">未发起</span>
                  )}
                </td>
                {showActionColumn && (
                  <td className="px-6 py-3.5 text-right">
                    {demand.has_in_flight_allocation ? (
                      <button
                        type="button"
                        onClick={onViewTicket}
                        className="inline-flex h-[28px] items-center rounded-md border border-[#E4E4E7] bg-white px-2.5 text-[12.5px] text-[#52525B] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B]"
                      >
                        查看在途
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => onGoAllocation(demand)}
                        className="inline-flex h-[28px] items-center rounded-md bg-[#18181B] px-2.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#27272A]"
                      >
                        去配货
                      </button>
                    )}
                  </td>
                )}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

function SalesInventoryTable({ products }: { products: PortalAllProductItem[] }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
            <th className="px-6 py-3">商品名称</th>
            <th className="px-4 py-3">商品编码</th>
            <th className="px-4 py-3">分类</th>
            <th className="px-4 py-3 text-right">当前现货</th>
            <th className="px-4 py-3 text-right">安全库存</th>
            <th className="px-4 py-3">水位状态</th>
            <th className="px-6 py-3">配货动态</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
          {products.map((item) => (
            <tr key={item.id} className="transition-colors hover:bg-[#FAFAFA]">
              <td className="px-6 py-3.5 font-medium text-[#18181B]">{item.name}</td>
              <td className="px-4 py-3.5 text-[#71717A] tabular-nums">{item.sku}</td>
              <td className="px-4 py-3.5 text-[#52525B]">{item.category}</td>
              <td className="px-4 py-3.5 text-right font-medium text-[#18181B] tabular-nums">
                {formatInteger(item.stock_qty)}
              </td>
              <td className="px-4 py-3.5 text-right text-[#71717A] tabular-nums">
                {formatInteger(item.safety_stock)}
              </td>
              <td className="px-4 py-3.5">
                <StatusDot
                  color={item.is_low_stock ? '#D97706' : '#10B981'}
                  text={item.is_low_stock ? `偏低（缺 ${item.shortage_qty}）` : '现货充足'}
                />
              </td>
              <td className="px-6 py-3.5">
                {item.has_in_flight_allocation ? (
                  <StatusDot color="#2563EB" text="配货在途" />
                ) : (
                  <span className="text-[12.5px] text-[#A1A1AA]">无在途</span>
                )}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

function AdminInventoryTable({
  products,
  onViewTicket,
}: {
  products: PortalAllProductItem[];
  onViewTicket: () => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
            <th className="px-6 py-3">商品名称</th>
            <th className="px-4 py-3">分类</th>
            <th className="px-4 py-3">供应商</th>
            <th className="px-4 py-3 text-right">实时 / 安全库存</th>
            <th className="px-4 py-3 text-right">采购进价</th>
            <th className="px-4 py-3 text-right">缺口预算</th>
            <th className="px-6 py-3">状态与在途</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
          {products.map((item) => (
            <tr key={item.id} className="transition-colors hover:bg-[#FAFAFA]">
              <td className="px-6 py-3.5">
                <div className="font-medium text-[#18181B]">{item.name}</div>
                <div className="mt-0.5 text-[12px] text-[#A1A1AA] tabular-nums">{item.sku}</div>
              </td>
              <td className="px-4 py-3.5 text-[#52525B]">{item.category}</td>
              <td className="px-4 py-3.5">
                <div className="text-[#18181B]">{item.supplier_name || '—'}</div>
                {item.lead_time_days !== null && item.lead_time_days !== undefined && (
                  <div className="mt-0.5 text-[12px] text-[#A1A1AA] tabular-nums">
                    交期 {item.lead_time_days} 天
                  </div>
                )}
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                <span
                  className={
                    item.is_low_stock ? 'font-medium text-[#B45309]' : 'font-medium text-[#18181B]'
                  }
                >
                  {formatInteger(item.stock_qty)}
                </span>
                <span className="text-[#A1A1AA]"> / {formatInteger(item.safety_stock)}</span>
                {item.is_low_stock && (
                  <div className="mt-0.5 text-[12px] text-[#B45309]">
                    缺 {formatInteger(item.shortage_qty)} 件
                  </div>
                )}
              </td>
              <td className="px-4 py-3.5 text-right text-[#18181B] tabular-nums">
                {formatCurrency(item.purchase_unit_price)}
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                {item.is_low_stock ? (
                  <span className="text-[#18181B]">
                    {formatCurrency(item.estimated_restock_amount)}
                  </span>
                ) : (
                  <span className="text-[#A1A1AA]">—</span>
                )}
              </td>
              <td className="px-6 py-3.5">
                <div className="flex flex-wrap items-center gap-3">
                  <StatusDot
                    color={item.is_low_stock ? '#D97706' : '#10B981'}
                    text={item.is_low_stock ? '偏低' : '正常'}
                  />
                  {item.has_in_flight_restock && (
                    <button
                      type="button"
                      onClick={onViewTicket}
                      className="text-[12px] text-[#2563EB] hover:underline tabular-nums"
                    >
                      补货在途 {item.in_flight_ticket_no}
                    </button>
                  )}
                  {item.has_in_flight_allocation && (
                    <StatusDot color="#2563EB" text="配货在途" />
                  )}
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
