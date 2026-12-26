import { useCallback, useEffect, useMemo, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { ApiError, fetchWorkflowTicketsApi } from '../lib/api';
import {
  getRoleChineseLabel,
  getTicketStatusChineseLabel,
  getTicketTypeChineseLabel,
} from '../lib/columnMap';
import { formatCurrency, formatShortDateTime } from '../lib/format';
import type {
  AuthUserInfo,
  WorkflowTicketItem,
  WorkflowTicketStatus,
  WorkflowTicketType,
} from '../types/api';
import { getTicketStatusDotColor, TicketCard } from './TicketCard';
import { UnderlineTabs } from './UnderlineTabs';

interface WorkflowPageProps {
  user: AuthUserInfo;
  initialStatusFilter?: StatusFilterKey;
  onGlobalDataMutated: () => void;
}

export type StatusFilterKey = 'all' | WorkflowTicketStatus;
type TypeFilterKey = 'all' | WorkflowTicketType;

function getTicketHeadlineMetric(ticket: WorkflowTicketItem): string {
  const payload = (ticket.payload || {}) as Record<string, unknown>;
  if (ticket.ticket_type === 'restock') {
    const amt = Number(
      payload.total_amount ?? payload.estimated_total_cost ?? payload.estimated_total_amount ?? 0,
    );
    return Number.isFinite(amt) && amt > 0 ? formatCurrency(amt) : '采购补货';
  }
  if (ticket.ticket_type === 'sales_allocation') {
    const rev = Number(payload.total_revenue ?? payload.total_amount ?? 0);
    return Number.isFinite(rev) && rev > 0 ? formatCurrency(rev) : '销售配货';
  }
  if (ticket.ticket_type === 'leave') {
    const days = Number(payload.days ?? 0);
    const ltype = String(payload.leave_type || '请假');
    return `${ltype} ${days > 0 ? `${days} 天` : ''}`.trim();
  }
  return '';
}

export function WorkflowPage({
  user,
  initialStatusFilter = 'all',
  onGlobalDataMutated,
}: WorkflowPageProps) {
  const [tickets, setTickets] = useState<WorkflowTicketItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [statusFilter, setStatusFilter] = useState<StatusFilterKey>(initialStatusFilter);
  const [typeFilter, setTypeFilter] = useState<TypeFilterKey>('all');
  const [selectedTicketNo, setSelectedTicketNo] = useState<string | null>(null);

  // 严格按角色隐藏无关的单据类型筛选项
  const allowedTypeFilters = useMemo<Array<{ key: TypeFilterKey; label: string }>>(() => {
    if (user.role === 'buyer') {
      return [
        { key: 'all', label: '全部类型' },
        { key: 'restock', label: '采购补货' },
        { key: 'leave', label: '员工请假' },
      ];
    }
    if (user.role === 'sales') {
      return [
        { key: 'all', label: '全部类型' },
        { key: 'sales_allocation', label: '销售配货' },
        { key: 'leave', label: '员工请假' },
      ];
    }
    return [
      { key: 'all', label: '全部类型' },
      { key: 'restock', label: '采购补货' },
      { key: 'sales_allocation', label: '销售配货' },
      { key: 'leave', label: '员工请假' },
    ];
  }, [user.role]);

  useEffect(() => {
    setStatusFilter(initialStatusFilter);
  }, [initialStatusFilter]);

  const loadTickets = useCallback(async (isManualRefresh = false) => {
    if (isManualRefresh) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setErrorMsg(null);
    try {
      const res = await fetchWorkflowTicketsApi({ limit: 200, offset: 0 });
      setTickets(res.items);
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setErrorMsg(err instanceof Error ? err.message : '加载审批列表失败');
    } finally {
      setLoading(false);
      setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    void loadTickets(false);
  }, [loadTickets]);

  const typeScopedTickets = useMemo(() => {
    if (typeFilter === 'all') return tickets;
    return tickets.filter((t) => t.ticket_type === typeFilter);
  }, [tickets, typeFilter]);

  const statusCounts = useMemo(() => {
    const counts: Record<StatusFilterKey, number> = {
      all: typeScopedTickets.length,
      draft: 0,
      pending_approval: 0,
      approved: 0,
      rejected: 0,
      cancelled: 0,
    };
    for (const item of typeScopedTickets) {
      const st = item.status as WorkflowTicketStatus;
      if (st in counts) {
        counts[st] += 1;
      }
    }
    return counts;
  }, [typeScopedTickets]);

  const displayedTickets = useMemo(() => {
    if (statusFilter === 'all') return typeScopedTickets;
    return typeScopedTickets.filter((t) => t.status === statusFilter);
  }, [typeScopedTickets, statusFilter]);

  // 自动选中当前列表第一条（若已选中条目被筛出则自动切至首条）
  useEffect(() => {
    if (displayedTickets.length === 0) {
      setSelectedTicketNo(null);
      return;
    }
    const stillExists = displayedTickets.some((t) => t.ticket_no === selectedTicketNo);
    if (!stillExists) {
      setSelectedTicketNo(displayedTickets[0].ticket_no);
    }
  }, [displayedTickets, selectedTicketNo]);

  const selectedTicket = useMemo(
    () => displayedTickets.find((t) => t.ticket_no === selectedTicketNo) ?? null,
    [displayedTickets, selectedTicketNo],
  );

  const handleTicketUpdated = (updated: WorkflowTicketItem) => {
    setTickets((prev) =>
      prev.map((item) => (item.ticket_no === updated.ticket_no ? updated : item)),
    );
  };

  return (
    <div className="flex h-screen flex-col overflow-hidden bg-white">
      {/* 顶部紧凑工具栏 */}
      <div className="shrink-0 border-b border-[#E4E4E7] bg-white px-7 pt-6">
        <div className="mb-4 flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-baseline gap-3">
            <h1 className="text-[20px] font-semibold tracking-[-0.015em] text-[#18181B]">
              审批中心
            </h1>
            <span className="text-[13px] text-[#71717A]">单据审核与进度跟踪</span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <div className="flex items-center gap-0.5 rounded-lg border border-[#E4E4E7] bg-[#FAFAFA] p-0.5">
              {allowedTypeFilters.map((tf) => {
                const active = typeFilter === tf.key;
                return (
                  <button
                    key={tf.key}
                    type="button"
                    onClick={() => setTypeFilter(tf.key)}
                    className={`rounded-md px-2.5 py-1 text-[12.5px] transition-colors ${
                      active
                        ? 'bg-white font-medium text-[#18181B] shadow-[0_1px_2px_rgba(0,0,0,0.05)]'
                        : 'font-normal text-[#71717A] hover:text-[#18181B]'
                    }`}
                  >
                    {tf.label}
                  </button>
                );
              })}
            </div>

            <button
              type="button"
              onClick={() => void loadTickets(true)}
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

        <UnderlineTabs<StatusFilterKey>
          activeKey={statusFilter}
          onChange={setStatusFilter}
          items={[
            { key: 'all', label: '全部', count: statusCounts.all },
            { key: 'draft', label: '待本人确认', count: statusCounts.draft },
            { key: 'pending_approval', label: '待审批', count: statusCounts.pending_approval },
            { key: 'approved', label: '已批准', count: statusCounts.approved },
            { key: 'rejected', label: '已驳回', count: statusCounts.rejected },
            { key: 'cancelled', label: '已撤销', count: statusCounts.cancelled },
          ]}
        />
      </div>

      {errorMsg && (
        <div className="mx-7 mt-4 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-4 py-2.5 text-[13px] text-[#B91C1C]">
          {errorMsg}
        </div>
      )}

      {/* 左列表（360px）+ 右详情（自适应）分栏收件箱 */}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        {/* 左侧紧凑工单列表 */}
        <div className="w-[360px] shrink-0 overflow-y-auto border-r border-[#E4E4E7] bg-[#FAFAFA]/40">
          {loading ? (
            <div className="space-y-2 p-4">
              {[1, 2, 3, 4].map((idx) => (
                <div
                  key={idx}
                  className="h-[78px] animate-pulse rounded-lg border border-[#F4F4F5] bg-white"
                />
              ))}
            </div>
          ) : displayedTickets.length === 0 ? (
            <div className="px-6 py-16 text-center text-[13px] text-[#A1A1AA]">
              暂无符合条件的工单
            </div>
          ) : (
            <div className="divide-y divide-[#F4F4F5]">
              {displayedTickets.map((item) => {
                const isSelected = item.ticket_no === selectedTicketNo;
                const dotColor = getTicketStatusDotColor(item.status);
                const headlineMetric = getTicketHeadlineMetric(item);
                return (
                  <button
                    key={item.ticket_no}
                    type="button"
                    onClick={() => setSelectedTicketNo(item.ticket_no)}
                    className={`relative flex w-full flex-col gap-1.5 px-5 py-3.5 text-left transition-colors focus:outline-none ${
                      isSelected
                        ? 'bg-[#F4F4F5]'
                        : 'bg-transparent hover:bg-[#F4F4F5]/50'
                    }`}
                  >
                    {isSelected && (
                      <span
                        className="absolute inset-y-0 left-0 w-[2px] bg-[#18181B]"
                        aria-hidden="true"
                      />
                    )}

                    {/* 第一行：状态圆点 + 标题 */}
                    <div className="flex items-center justify-between gap-2">
                      <div className="flex min-w-0 items-center gap-2">
                        <span
                          className="h-1.5 w-1.5 shrink-0 rounded-full"
                          style={{ backgroundColor: dotColor }}
                        />
                        <span className="truncate text-[13.5px] font-medium text-[#18181B]">
                          {item.title}
                        </span>
                      </div>
                      <span className="shrink-0 text-[11.5px] text-[#A1A1AA] tabular-nums">
                        {formatShortDateTime(item.created_at)}
                      </span>
                    </div>

                    {/* 第二行：核心金额/天数 + 状态 */}
                    <div className="flex items-center justify-between gap-2 pl-3.5 text-[12.5px]">
                      <span className="font-medium text-[#18181B] tabular-nums">
                        {headlineMetric}
                      </span>
                      <span className="text-[#71717A]">
                        {getTicketStatusChineseLabel(item.status)}
                      </span>
                    </div>

                    {/* 第三行：单据类型 · 发起岗位 · 单号 */}
                    <div className="flex items-center justify-between gap-2 pl-3.5 text-[11.5px] text-[#A1A1AA]">
                      <span>
                        {getTicketTypeChineseLabel(item.ticket_type)} ·{' '}
                        {getRoleChineseLabel(item.applicant_role)}
                      </span>
                      <span className="tabular-nums">{item.ticket_no}</span>
                    </div>
                  </button>
                );
              })}
            </div>
          )}
        </div>

        {/* 右侧自适应详情面板 */}
        <div className="min-w-0 flex-1 overflow-y-auto bg-white px-8 py-6">
          {selectedTicket ? (
            <div className="mx-auto max-w-[820px]">
              <TicketCard
                key={selectedTicket.ticket_no}
                ticket={selectedTicket}
                currentUser={user}
                variant="detail"
                onTicketUpdated={handleTicketUpdated}
                onGlobalDataMutated={onGlobalDataMutated}
              />
            </div>
          ) : (
            <div className="flex h-full items-center justify-center text-[13.5px] text-[#A1A1AA]">
              {loading ? '正在加载工单详情…' : '选择左侧工单查看详情'}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
