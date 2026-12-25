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
  AuthUserInfo,
  NavKey,
  PlaceholderContext,
  PortalAllProductItem,
  PortalDemandItem,
  PortalOverviewResponse,
} from '../types/api';
import { UnderlineTabs } from './UnderlineTabs';

interface WorkbenchPageProps {
  user: AuthUserInfo;
  onNavigate: (nav: NavKey, context?: PlaceholderContext) => void;
}

type BuyerFilterTab = 'all' | 'low_stock';
type SalesTab = 'demands' | 'inventory';
type AdminTab = 'inventory' | 'demands';

export function WorkbenchPage({ user, onNavigate }: WorkbenchPageProps) {
  const [data, setData] = useState<PortalOverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [buyerTab, setBuyerTab] = useState<BuyerFilterTab>('all');
  const [salesTab, setSalesTab] = useState<SalesTab>('demands');
  const [adminTab, setAdminTab] = useState<AdminTab>('inventory');

  const loadOverview = useCallback(async (isManualRefresh = false) => {
    if (isManualRefresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setErrorMsg(null);
    try {
      const res = await fetchPortalOverviewApi();
      setData(res);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) {
        return;
      }
      setErrorMsg(err instanceof Error ? err.message : '加载工作台业务数据失败');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadOverview(false);
  }, [loadOverview]);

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

  const pageHeaderMeta = useMemo(() => {
    if (user.role === 'buyer') {
      return {
        title: '采购供应链工作台',
        subtitle: '实时跟踪全量商品库存水位、签约供应商采购进价与在途补货工单进度',
      };
    }
    if (user.role === 'sales') {
      return {
        title: '销售配货工作台',
        subtitle: '实时掌握各大区待满足客户需求、现货库存覆盖度与在途配货申请状态',
      };
    }
    return {
      title: '全局经营工作台',
      subtitle: '跨库存、采购、大区销售与财务毛利四域实时汇总企业核心运营态势',
    };
  }, [user.role]);

  const handleGoRestock = (item: PortalAllProductItem) => {
    const suggestedQty = item.shortage_qty > 0 ? item.shortage_qty : Math.max(5, item.safety_stock);
    onNavigate('assistant', {
      title: `准备发起采购补货：${item.name}（${item.sku}）`,
      summary: item.is_low_stock
        ? `当前库存 ${item.stock_qty} 件，安全库存 ${item.safety_stock} 件，缺口 ${item.shortage_qty} 件。`
        : `当前库存 ${item.stock_qty} 件（库存充足，支持主动备货补仓）。`,
      suggestionPrompt: `请为商品 ${item.sku}（${item.name}）发起采购补货申请，计划补货数量 ${suggestedQty} 件。`,
    });
  };

  const handleGoAllocation = (demand: PortalDemandItem) => {
    onNavigate('assistant', {
      title: `准备发起销售配货：${demand.demand_no}（${demand.department_name}）`,
      summary: `${demand.product_name}（${demand.sku}）待满足 ${demand.remaining_qty} 件，当前现货库存 ${demand.current_stock} 件。`,
      suggestionPrompt: `请针对需求单 ${demand.demand_no}（${demand.department_name}，商品 ${demand.sku}）发起销售配货申请。`,
    });
  };

  const handleViewTicket = (ticketNo: string | null | undefined, label: string) => {
    onNavigate('workflow', {
      title: `查看在途审批工单：${ticketNo || '待审单据'}`,
      summary: `${label}已进入受控审批流转，可在审批中心跟进当前审核进度。`,
    });
  };

  return (
    <div className="mx-auto max-w-[1360px] px-6 py-7">
      {/* 页面标题栏 */}
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-[20px] font-medium tracking-tight text-[#111827]">
            {pageHeaderMeta.title}
          </h1>
          <p className="mt-1 text-[13.5px] font-normal text-[#64748B]">{pageHeaderMeta.subtitle}</p>
        </div>

        <div className="flex items-center gap-2.5">
          {user.role === 'admin' && (
            <button
              type="button"
              onClick={() => onNavigate('finance')}
              className="inline-flex h-[34px] items-center gap-1.5 rounded-lg border border-[#D5D9E2] bg-white px-3.5 text-[13px] font-normal text-[#1E293B] transition-colors hover:bg-[#F8FAFC]"
            >
              <span>查看财务毛利报表</span>
              <ArrowUpRight size={14} strokeWidth={1.7} className="text-[#2563EB]" />
            </button>
          )}
          <button
            type="button"
            onClick={() => void loadOverview(true)}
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
      </div>

      {/* 错误提示 */}
      {errorMsg && (
        <div className="mt-5 rounded-xl border border-[#FECACA] bg-[#FEF2F2] px-4 py-3 text-[13px] text-[#B91C1C]">
          {errorMsg}
        </div>
      )}

      {/* 初次加载骨架态 */}
      {loading && !data ? (
        <div className="mt-6 space-y-5">
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {[1, 2, 3, 4].map((idx) => (
              <div
                key={idx}
                className="h-[108px] animate-pulse rounded-xl border border-[#E6E8EF] bg-white p-5"
              >
                <div className="h-3.5 w-24 rounded bg-[#EEF0F5]" />
                <div className="mt-4 h-6 w-32 rounded bg-[#EEF0F5]" />
              </div>
            ))}
          </div>
          <div className="h-[380px] animate-pulse rounded-xl border border-[#E6E8EF] bg-white" />
        </div>
      ) : data ? (
        <>
          {/* 一、三角色差异化核心指标卡 */}
          {user.role === 'buyer' && (
            <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard
                label="在管商品总数"
                value={`${formatInteger(data.total_products)} 款`}
                subtext="覆盖企业全品类在库硬件设备"
              />
              <MetricCard
                label="缺货预警商品"
                value={`${formatInteger(data.low_stock_count)} 款`}
                subtext="实时库存低于安全库存预警线"
                highlight={data.low_stock_count > 0 ? 'warning' : 'normal'}
              />
              <MetricCard
                label="缺口补货预算"
                value={formatCurrency(data.estimated_restock_total)}
                subtext="按安全库存缺口与采购进价核算"
              />
              <MetricCard
                label="在途补货商品"
                value={`${formatInteger(inFlightRestockCount)} 款`}
                subtext="已生成补货草稿或待管理员审批"
                highlight={inFlightRestockCount > 0 ? 'blue' : 'normal'}
              />
            </div>
          )}

          {user.role === 'sales' && (
            <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard
                label="待满足地区需求"
                value={`${formatInteger(data.open_demand_count)} 单`}
                subtext="状态为待配货或部分配货的大区需求"
              />
              <MetricCard
                label="待交付商品总量"
                value={`${formatInteger(data.total_unfulfilled_qty)} 件`}
                subtext="各大区剩余待配货数量累计"
              />
              <MetricCard
                label="供不应求需求单"
                value={`${formatInteger(tightDemandCount)} 单`}
                subtext="单品全国总需求超出当前可用现货"
                highlight={tightDemandCount > 0 ? 'warning' : 'normal'}
              />
              <MetricCard
                label="现货偏低商品"
                value={`${formatInteger(data.low_stock_count)} 款`}
                subtext={`全平台共在管 ${formatInteger(data.total_products)} 款现货商品`}
              />
            </div>
          )}

          {user.role === 'admin' && (
            <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <MetricCard
                label="已实现总毛利"
                value={formatCurrency(data.finance_summary?.total_gross_profit)}
                subtext={`累计销售收入 ${formatCurrency(data.finance_summary?.total_sales_revenue)}`}
                highlight="blue"
                actionLabel="毛利明细"
                onAction={() => onNavigate('finance')}
              />
              <MetricCard
                label="综合毛利率"
                value={formatPercent(data.finance_summary?.blended_profit_margin)}
                subtext={`已核算 ${formatInteger(data.finance_summary?.profit_order_count)} 笔 · 在库货值 ${formatCompactCurrency(data.finance_summary?.inventory_asset_value)}`}
              />
              <MetricCard
                label="待审批工单"
                value={`${formatInteger(data.pending_ticket_count)} 单`}
                subtext="等待系统管理员终审的业务申请"
                highlight={(data.pending_ticket_count ?? 0) > 0 ? 'blue' : 'normal'}
                actionLabel="去审批"
                onAction={() => onNavigate('workflow')}
              />
              <MetricCard
                label="缺货预警商品"
                value={`${formatInteger(data.low_stock_count)} 款`}
                subtext={`共 ${formatInteger(data.total_products)} 款在管 · 缺口补货约 ${formatCurrency(data.estimated_restock_total)}`}
                highlight={data.low_stock_count > 0 ? 'warning' : 'normal'}
              />
            </div>
          )}

          {/* 二、三角色差异化主业务台账区 */}
          {user.role === 'buyer' && (
            <div className="mt-7 overflow-hidden rounded-xl border border-[#E6E8EF] bg-white">
              <div className="px-6 pt-5">
                <div className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
                  <div>
                    <h2 className="text-[15px] font-medium text-[#111827]">
                      实时库存与采购进价台账
                    </h2>
                    <p className="mt-0.5 text-[12.5px] text-[#64748B]">
                      按缺货优先级排序展示全量在管商品、签约供应商交付周期及在途补货单号
                    </p>
                  </div>
                </div>

                <UnderlineTabs<BuyerFilterTab>
                  activeKey={buyerTab}
                  onChange={setBuyerTab}
                  items={[
                    { key: 'all', label: '全部在管商品', count: allProducts.length },
                    {
                      key: 'low_stock',
                      label: '仅看缺货预警',
                      count: data.low_stock_count,
                    },
                  ]}
                />
              </div>

              <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-[13.5px] font-normal">
                  <thead>
                    <tr className="border-b border-[#EEF0F5] bg-[#FAFBFD] text-[12.5px] text-[#64748B]">
                      <th className="px-6 py-3 font-normal">商品名称与编码</th>
                      <th className="px-4 py-3 font-normal">商品分类</th>
                      <th className="px-4 py-3 font-normal">签约供应商与交期</th>
                      <th className="px-4 py-3 text-right font-normal">实时库存 / 安全库存</th>
                      <th className="px-4 py-3 text-right font-normal">采购进货单价</th>
                      <th className="px-4 py-3 text-right font-normal">缺口补货测算</th>
                      <th className="px-4 py-3 font-normal">库存与在途状态</th>
                      <th className="px-6 py-3 text-right font-normal">操作</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-[#F1F3F7] text-[#1F2937]">
                    {buyerDisplayedProducts.map((item) => (
                      <tr key={item.id} className="transition-colors hover:bg-[#FAFBFD]">
                        <td className="px-6 py-3.5">
                          <div className="text-[#111827]">{item.name}</div>
                          <div className="mt-0.5 text-[12px] text-[#64748B] tabular-nums">
                            商品编码：{item.sku}
                          </div>
                        </td>
                        <td className="px-4 py-3.5 text-[#475569]">{item.category}</td>
                        <td className="px-4 py-3.5">
                          <div className="text-[#1F2937]">{item.supplier_name || '—'}</div>
                          {item.lead_time_days !== null && item.lead_time_days !== undefined && (
                            <div className="mt-0.5 text-[12px] text-[#64748B] tabular-nums">
                              交付周期 {item.lead_time_days} 天
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3.5 text-right tabular-nums">
                          <div>
                            <span
                              className={
                                item.is_low_stock ? 'text-[#B45309]' : 'text-[#111827]'
                              }
                            >
                              {formatInteger(item.stock_qty)}
                            </span>
                            <span className="text-[#94A3B8]">
                              {' '}
                              / {formatInteger(item.safety_stock)} 件
                            </span>
                          </div>
                          {item.is_low_stock && (
                            <div className="mt-0.5 text-[12px] text-[#B45309]">
                              缺口 {formatInteger(item.shortage_qty)} 件
                            </div>
                          )}
                        </td>
                        <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                          {formatCurrency(item.purchase_unit_price)}
                        </td>
                        <td className="px-4 py-3.5 text-right tabular-nums">
                          {item.is_low_stock ? (
                            <span className="text-[#111827]">
                              {formatCurrency(item.estimated_restock_amount)}
                            </span>
                          ) : (
                            <span className="text-[#94A3B8]">—</span>
                          )}
                        </td>
                        <td className="px-4 py-3.5">
                          <div className="flex flex-col items-start gap-1">
                            {item.is_low_stock ? (
                              <StatusTag tone="amber" text="低于安全库存" />
                            ) : (
                              <StatusTag tone="slate" text="库存水位正常" />
                            )}
                            {item.has_in_flight_restock && (
                              <span className="inline-flex items-center gap-1 text-[12px] text-[#2563EB] tabular-nums">
                                <span>补货在途：{item.in_flight_ticket_no || '审批流转中'}</span>
                              </span>
                            )}
                          </div>
                        </td>
                        <td className="px-6 py-3.5 text-right">
                          {item.has_in_flight_restock ? (
                            <button
                              type="button"
                              onClick={() =>
                                handleViewTicket(item.in_flight_ticket_no, `${item.name} 采购补货单`)
                              }
                              className="inline-flex h-[30px] items-center rounded-md border border-[#DBEAFE] bg-[#EFF6FF]/70 px-2.5 text-[12.5px] text-[#1D4ED8] transition-colors hover:bg-[#DBEAFE]/70"
                            >
                              查看在途单
                            </button>
                          ) : (
                            <button
                              type="button"
                              onClick={() => handleGoRestock(item)}
                              className="inline-flex h-[30px] items-center rounded-md border border-[#D5D9E2] bg-white px-2.5 text-[12.5px] text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#F8FAFC] hover:text-[#1D4ED8]"
                            >
                              去发起补货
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
            <div className="mt-7 overflow-hidden rounded-xl border border-[#E6E8EF] bg-white">
              <div className="px-6 pt-5">
                <UnderlineTabs<SalesTab>
                  activeKey={salesTab}
                  onChange={setSalesTab}
                  items={[
                    {
                      key: 'demands',
                      label: '待满足地区需求台账',
                      count: openDemands.length,
                    },
                    {
                      key: 'inventory',
                      label: '现货库存台账',
                      count: allProducts.length,
                    },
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
            <div className="mt-7 overflow-hidden rounded-xl border border-[#E6E8EF] bg-white">
              <div className="px-6 pt-5">
                <UnderlineTabs<AdminTab>
                  activeKey={adminTab}
                  onChange={setAdminTab}
                  items={[
                    {
                      key: 'inventory',
                      label: '全量商品库存与采购台账',
                      count: allProducts.length,
                    },
                    {
                      key: 'demands',
                      label: '待满足大区需求台账',
                      count: openDemands.length,
                    },
                  ]}
                />
              </div>

              {adminTab === 'inventory' ? (
                <AdminInventoryTable
                  products={allProducts}
                  onViewTicket={handleViewTicket}
                />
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
  highlight?: 'normal' | 'blue' | 'warning';
  actionLabel?: string;
  onAction?: () => void;
}

function MetricCard({
  label,
  value,
  subtext,
  highlight = 'normal',
  actionLabel,
  onAction,
}: MetricCardProps) {
  const valueColor =
    highlight === 'blue'
      ? 'text-[#1D4ED8]'
      : highlight === 'warning'
        ? 'text-[#B45309]'
        : 'text-[#111827]';

  return (
    <div className="flex flex-col justify-between rounded-xl border border-[#E6E8EF] bg-white px-5 py-4">
      <div className="flex items-center justify-between gap-2">
        <span className="text-[13px] font-normal text-[#64748B]">{label}</span>
        {actionLabel && onAction && (
          <button
            type="button"
            onClick={onAction}
            className="inline-flex items-center gap-0.5 text-[12px] text-[#2563EB] transition-colors hover:text-[#1D4ED8]"
          >
            <span>{actionLabel}</span>
            <ArrowUpRight size={12.5} strokeWidth={1.75} />
          </button>
        )}
      </div>
      <div className={`mt-2.5 text-[23px] font-semibold tracking-tight tabular-nums ${valueColor}`}>
        {value}
      </div>
      <div className="mt-2 text-[12px] text-[#64748B] tabular-nums">{subtext}</div>
    </div>
  );
}

function StatusTag({
  tone,
  text,
}: {
  tone: 'amber' | 'blue' | 'slate' | 'rose';
  text: string;
}) {
  const styles: Record<typeof tone, string> = {
    amber: 'border-[#FDE68A] bg-[#FFFBEB] text-[#B45309]',
    blue: 'border-[#BFDBFE] bg-[#EFF6FF] text-[#1D4ED8]',
    slate: 'border-[#E2E8F0] bg-[#F8FAFC] text-[#475569]',
    rose: 'border-[#FECDD3] bg-[#FFF1F2] text-[#BE123C]',
  };
  return (
    <span
      className={`inline-flex items-center rounded border px-2 py-0.5 text-[12px] font-normal ${styles[tone]}`}
    >
      {text}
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
  onViewTicket: (ticketNo: string | null | undefined, label: string) => void;
}) {
  if (demands.length === 0) {
    return (
      <div className="px-6 py-12 text-center text-[13.5px] text-[#64748B]">
        当前暂无待满足的地区需求记录
      </div>
    );
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#EEF0F5] bg-[#FAFBFD] text-[12.5px] text-[#64748B]">
            <th className="px-6 py-3 font-normal">需求单号与提报大区</th>
            <th className="px-4 py-3 font-normal">需求商品</th>
            <th className="px-4 py-3 font-normal">优先级</th>
            <th className="px-4 py-3 text-right font-normal">履约与待满足数量</th>
            <th className="px-4 py-3 text-right font-normal">现货覆盖对比</th>
            <th className="px-4 py-3 text-right font-normal">意向销售单价</th>
            <th className="px-4 py-3 font-normal">在途配货状态</th>
            {showActionColumn && <th className="px-6 py-3 text-right font-normal">操作</th>}
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F1F3F7] text-[#1F2937]">
          {demands.map((demand) => {
            const priorityTone =
              demand.priority === 'high'
                ? 'rose'
                : demand.priority === 'medium'
                  ? 'blue'
                  : 'slate';
            return (
              <tr key={demand.demand_no} className="transition-colors hover:bg-[#FAFBFD]">
                <td className="px-6 py-3.5">
                  <div className="text-[#111827] tabular-nums">{demand.demand_no}</div>
                  <div className="mt-0.5 text-[12px] text-[#64748B]">
                    {demand.department_name}
                    {demand.region ? ` · ${demand.region}` : ''}（
                    {formatDemandStatusLabel(demand.status)}）
                  </div>
                </td>
                <td className="px-4 py-3.5">
                  <div className="text-[#111827]">{demand.product_name}</div>
                  <div className="mt-0.5 text-[12px] text-[#64748B] tabular-nums">
                    商品编码：{demand.sku}
                    {demand.remark ? ` · ${demand.remark}` : ''}
                  </div>
                </td>
                <td className="px-4 py-3.5">
                  <StatusTag tone={priorityTone} text={formatPriorityLabel(demand.priority)} />
                </td>
                <td className="px-4 py-3.5 text-right tabular-nums">
                  <div className="text-[#111827]">
                    待满足 {formatInteger(demand.remaining_qty)} 件
                  </div>
                  <div className="mt-0.5 text-[12px] text-[#64748B]">
                    已配 {formatInteger(demand.fulfilled_qty)} / 总需{' '}
                    {formatInteger(demand.requested_qty)} 件
                  </div>
                </td>
                <td className="px-4 py-3.5 text-right tabular-nums">
                  <div className="text-[#111827]">
                    现货 {formatInteger(demand.current_stock)} 件
                  </div>
                  <div className="mt-1 flex justify-end">
                    {demand.is_supply_tight ? (
                      <StatusTag tone="amber" text="供不应求" />
                    ) : (
                      <StatusTag tone="slate" text="现货可覆盖" />
                    )}
                  </div>
                </td>
                <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                  {formatCurrency(demand.quoted_unit_price)}
                </td>
                <td className="px-4 py-3.5">
                  {demand.has_in_flight_allocation ? (
                    <div className="space-y-0.5">
                      <button
                        type="button"
                        onClick={() =>
                          onViewTicket(
                            demand.in_flight_ticket_no,
                            `${demand.demand_no} 销售配货单`,
                          )
                        }
                        className="text-left text-[12.5px] text-[#2563EB] hover:underline tabular-nums"
                      >
                        在途：{demand.in_flight_ticket_no || '审批流转中'}
                      </button>
                      <div className="text-[12px] text-[#64748B] tabular-nums">
                        预占配货 {formatInteger(demand.in_flight_allocated_qty)} 件
                      </div>
                    </div>
                  ) : (
                    <span className="text-[12.5px] text-[#94A3B8]">暂无在途配货</span>
                  )}
                </td>
                {showActionColumn && (
                  <td className="px-6 py-3.5 text-right">
                    {demand.has_in_flight_allocation ? (
                      <button
                        type="button"
                        onClick={() =>
                          onViewTicket(
                            demand.in_flight_ticket_no,
                            `${demand.demand_no} 销售配货单`,
                          )
                        }
                        className="inline-flex h-[30px] items-center rounded-md border border-[#DBEAFE] bg-[#EFF6FF]/70 px-2.5 text-[12.5px] text-[#1D4ED8] transition-colors hover:bg-[#DBEAFE]/70"
                      >
                        查看在途单
                      </button>
                    ) : (
                      <button
                        type="button"
                        onClick={() => onGoAllocation(demand)}
                        className="inline-flex h-[30px] items-center rounded-md border border-[#D5D9E2] bg-white px-2.5 text-[12.5px] text-[#1E293B] transition-colors hover:border-[#93C5FD] hover:bg-[#F8FAFC] hover:text-[#1D4ED8]"
                      >
                        去发起配货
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
          <tr className="border-b border-[#EEF0F5] bg-[#FAFBFD] text-[12.5px] text-[#64748B]">
            <th className="px-6 py-3 font-normal">商品名称</th>
            <th className="px-4 py-3 font-normal">商品编码</th>
            <th className="px-4 py-3 font-normal">商品分类</th>
            <th className="px-4 py-3 text-right font-normal">当前现货库存</th>
            <th className="px-4 py-3 text-right font-normal">安全库存基准</th>
            <th className="px-4 py-3 font-normal">现货水位状态</th>
            <th className="px-6 py-3 font-normal">配货在途动态</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F1F3F7] text-[#1F2937]">
          {products.map((item) => (
            <tr key={item.id} className="transition-colors hover:bg-[#FAFBFD]">
              <td className="px-6 py-3.5 text-[#111827]">{item.name}</td>
              <td className="px-4 py-3.5 text-[#64748B] tabular-nums">{item.sku}</td>
              <td className="px-4 py-3.5 text-[#475569]">{item.category}</td>
              <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                {formatInteger(item.stock_qty)} 件
              </td>
              <td className="px-4 py-3.5 text-right text-[#64748B] tabular-nums">
                {formatInteger(item.safety_stock)} 件
              </td>
              <td className="px-4 py-3.5">
                {item.is_low_stock ? (
                  <StatusTag
                    tone="amber"
                    text={`库存偏低 · 差 ${formatInteger(item.shortage_qty)} 件`}
                  />
                ) : (
                  <StatusTag tone="slate" text="现货充足" />
                )}
              </td>
              <td className="px-6 py-3.5">
                {item.has_in_flight_allocation ? (
                  <StatusTag tone="blue" text="存在在途配货申请" />
                ) : (
                  <span className="text-[12.5px] text-[#94A3B8]">暂无在途配货</span>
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
  onViewTicket: (ticketNo: string | null | undefined, label: string) => void;
}) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse text-left text-[13.5px] font-normal">
        <thead>
          <tr className="border-b border-[#EEF0F5] bg-[#FAFBFD] text-[12.5px] text-[#64748B]">
            <th className="px-6 py-3 font-normal">商品名称与编码</th>
            <th className="px-4 py-3 font-normal">商品分类</th>
            <th className="px-4 py-3 font-normal">签约供应商与交期</th>
            <th className="px-4 py-3 text-right font-normal">实时库存 / 安全库存</th>
            <th className="px-4 py-3 text-right font-normal">采购进货单价</th>
            <th className="px-4 py-3 text-right font-normal">缺口补货测算</th>
            <th className="px-6 py-3 font-normal">全局库存与在途工单状态</th>
          </tr>
        </thead>
        <tbody className="divide-y divide-[#F1F3F7] text-[#1F2937]">
          {products.map((item) => (
            <tr key={item.id} className="transition-colors hover:bg-[#FAFBFD]">
              <td className="px-6 py-3.5">
                <div className="text-[#111827]">{item.name}</div>
                <div className="mt-0.5 text-[12px] text-[#64748B] tabular-nums">
                  商品编码：{item.sku}
                </div>
              </td>
              <td className="px-4 py-3.5 text-[#475569]">{item.category}</td>
              <td className="px-4 py-3.5">
                <div className="text-[#1F2937]">{item.supplier_name || '—'}</div>
                {item.lead_time_days !== null && item.lead_time_days !== undefined && (
                  <div className="mt-0.5 text-[12px] text-[#64748B] tabular-nums">
                    交付周期 {item.lead_time_days} 天
                  </div>
                )}
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                <div>
                  <span className={item.is_low_stock ? 'text-[#B45309]' : 'text-[#111827]'}>
                    {formatInteger(item.stock_qty)}
                  </span>
                  <span className="text-[#94A3B8]"> / {formatInteger(item.safety_stock)} 件</span>
                </div>
                {item.is_low_stock && (
                  <div className="mt-0.5 text-[12px] text-[#B45309]">
                    缺口 {formatInteger(item.shortage_qty)} 件
                  </div>
                )}
              </td>
              <td className="px-4 py-3.5 text-right text-[#111827] tabular-nums">
                {formatCurrency(item.purchase_unit_price)}
              </td>
              <td className="px-4 py-3.5 text-right tabular-nums">
                {item.is_low_stock ? (
                  <span className="text-[#111827]">
                    {formatCurrency(item.estimated_restock_amount)}
                  </span>
                ) : (
                  <span className="text-[#94A3B8]">—</span>
                )}
              </td>
              <td className="px-6 py-3.5">
                <div className="flex flex-wrap items-center gap-1.5">
                  {item.is_low_stock ? (
                    <StatusTag tone="amber" text="缺货预警" />
                  ) : (
                    <StatusTag tone="slate" text="库存正常" />
                  )}
                  {item.has_in_flight_restock && (
                    <button
                      type="button"
                      onClick={() =>
                        onViewTicket(item.in_flight_ticket_no, `${item.name} 采购补货单`)
                      }
                      className="inline-flex items-center rounded border border-[#BFDBFE] bg-[#EFF6FF] px-2 py-0.5 text-[12px] text-[#1D4ED8] hover:bg-[#DBEAFE]/70 tabular-nums"
                    >
                      补货在途：{item.in_flight_ticket_no}
                    </button>
                  )}
                  {item.has_in_flight_allocation && (
                    <StatusTag tone="blue" text="配货在途" />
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
