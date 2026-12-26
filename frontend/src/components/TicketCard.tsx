import { useEffect, useState } from 'react';
import {
  AlertCircle,
  Check,
  Pencil,
  Trash2,
  X,
} from 'lucide-react';
import {
  ApiError,
  cancelWorkflowTicketApi,
  confirmWorkflowTicketApi,
  reviewWorkflowTicketApi,
  updateWorkflowDraftApi,
} from '../lib/api';
import {
  getRoleChineseLabel,
  getTicketStatusChineseLabel,
  getTicketTypeChineseLabel,
} from '../lib/columnMap';
import {
  formatCurrency,
  formatDateTime,
  formatDemandStatusLabel,
  formatInteger,
  formatPercent,
  formatPriorityLabel,
} from '../lib/format';
import type {
  AuthUserInfo,
  WorkflowDraftUpdatePayload,
  WorkflowTicketItem,
} from '../types/api';

interface TicketCardProps {
  ticket: WorkflowTicketItem;
  currentUser: AuthUserInfo;
  onTicketUpdated?: (updated: WorkflowTicketItem) => void;
  onGlobalDataMutated?: () => void;
  variant?: 'detail' | 'embedded';
}

interface RestockItemRow {
  sku: string;
  product_name: string;
  current_stock: number;
  safety_stock: number;
  restock_qty: number;
  purchase_unit_price: number;
  subtotal: number;
}

interface AllocationItemRow {
  demand_no: string;
  department_name: string;
  sku: string;
  product_name: string;
  priority: string;
  remaining_qty: number;
  current_stock: number;
  allocate_qty: number;
  sale_unit_price: number;
  subtotal: number;
}

const LEAVE_TYPE_OPTIONS = [
  '年假',
  '病假',
  '事假',
  '婚假',
  '丧假',
  '调休假',
  '陪产假',
  '育儿假',
];

function asNumber(val: unknown, fallback = 0): number {
  const num = Number(val);
  return Number.isFinite(num) ? num : fallback;
}

function asString(val: unknown, fallback = ''): string {
  if (val === null || val === undefined) return fallback;
  return String(val);
}

function extractRestockItems(payload: Record<string, unknown>): RestockItemRow[] {
  const raw = Array.isArray(payload.items) ? payload.items : [];
  return raw
    .filter((it): it is Record<string, unknown> => Boolean(it && typeof it === 'object'))
    .map((it) => ({
      sku: asString(it.sku),
      product_name: asString(it.product_name || it.name || it.sku),
      current_stock: asNumber(it.current_stock ?? it.stock_qty),
      safety_stock: asNumber(it.safety_stock),
      restock_qty: asNumber(it.restock_qty),
      purchase_unit_price: asNumber(it.purchase_unit_price),
      subtotal: asNumber(it.subtotal ?? it.estimated_procurement_cost),
    }));
}

function extractAllocationItems(payload: Record<string, unknown>): AllocationItemRow[] {
  const raw = Array.isArray(payload.items) ? payload.items : [];
  return raw
    .filter((it): it is Record<string, unknown> => Boolean(it && typeof it === 'object'))
    .map((it) => ({
      demand_no: asString(it.demand_no),
      department_name: asString(it.department_name),
      sku: asString(it.sku),
      product_name: asString(it.product_name || it.sku),
      priority: asString(it.priority, 'medium'),
      remaining_qty: asNumber(it.remaining_qty),
      current_stock: asNumber(it.current_stock),
      allocate_qty: asNumber(it.allocate_qty),
      sale_unit_price: asNumber(it.sale_unit_price ?? it.quoted_unit_price),
      subtotal: asNumber(it.subtotal),
    }));
}

export function getTicketStatusDotColor(status: string): string {
  switch (status) {
    case 'draft':
      return '#2563EB';
    case 'pending_approval':
      return '#D97706';
    case 'approved':
      return '#10B981';
    case 'rejected':
      return '#DC2626';
    default:
      return '#A1A1AA';
  }
}

export function TicketCard({
  ticket: initialTicket,
  currentUser,
  onTicketUpdated,
  onGlobalDataMutated,
  variant = 'embedded',
}: TicketCardProps) {
  const [ticket, setTicket] = useState<WorkflowTicketItem>(initialTicket);
  const [isEditing, setIsEditing] = useState(false);
  const [busyAction, setBusyAction] = useState<
    null | 'save' | 'confirm' | 'cancel' | 'approve' | 'reject'
  >(null);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);
  const [reviewComment, setReviewComment] = useState('');

  const [editRestockRows, setEditRestockRows] = useState<
    Array<{ sku: string; restock_qty: string; meta: RestockItemRow }>
  >([]);
  const [editAllocRows, setEditAllocRows] = useState<
    Array<{ demand_no: string; allocate_qty: string; meta: AllocationItemRow }>
  >([]);
  const [editLeaveType, setEditLeaveType] = useState('年假');
  const [editStartDate, setEditStartDate] = useState('');
  const [editEndDate, setEditEndDate] = useState('');
  const [editReason, setEditReason] = useState('');

  useEffect(() => {
    setTicket(initialTicket);
    setIsEditing(false);
    setErrorMsg(null);
    setSuccessMsg(null);
    setReviewComment('');
  }, [initialTicket]);

  const payload = (ticket.payload || {}) as Record<string, unknown>;
  const restockItems = ticket.ticket_type === 'restock' ? extractRestockItems(payload) : [];
  const allocItems =
    ticket.ticket_type === 'sales_allocation' ? extractAllocationItems(payload) : [];

  const isOwner = ticket.applicant_username === currentUser.username;
  const canEditDraft = ticket.status === 'draft' && isOwner;
  const canApplicantCancelPending =
    ticket.status === 'pending_approval' && isOwner && currentUser.role !== 'admin';
  const canAdminReview = ticket.status === 'pending_approval' && currentUser.role === 'admin';

  const enterEditMode = () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    if (ticket.ticket_type === 'restock') {
      setEditRestockRows(
        restockItems.map((it) => ({
          sku: it.sku,
          restock_qty: String(it.restock_qty),
          meta: it,
        })),
      );
    } else if (ticket.ticket_type === 'sales_allocation') {
      setEditAllocRows(
        allocItems.map((it) => ({
          demand_no: it.demand_no,
          allocate_qty: String(it.allocate_qty),
          meta: it,
        })),
      );
    } else if (ticket.ticket_type === 'leave') {
      setEditLeaveType(asString(payload.leave_type, '年假'));
      setEditStartDate(asString(payload.start_date));
      setEditEndDate(asString(payload.end_date));
      setEditReason(asString(payload.reason));
    }
    setIsEditing(true);
  };

  const applyUpdatedTicket = (updated: WorkflowTicketItem, hint?: string) => {
    setTicket(updated);
    setErrorMsg(null);
    if (hint) {
      setSuccessMsg(hint);
    }
    onTicketUpdated?.(updated);
    onGlobalDataMutated?.();
  };

  const handleSaveDraft = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    const body: WorkflowDraftUpdatePayload = {};

    if (ticket.ticket_type === 'restock') {
      if (editRestockRows.length === 0) {
        setErrorMsg('采购补货草稿至少需保留 1 项商品');
        return;
      }
      const parsedItems: Array<{ sku: string; restock_qty: number }> = [];
      for (const row of editRestockRows) {
        const qty = Number.parseInt(row.restock_qty.trim(), 10);
        if (!Number.isFinite(qty) || String(qty) !== row.restock_qty.trim()) {
          setErrorMsg(`商品「${row.meta.product_name}」请输入整数数量`);
          return;
        }
        parsedItems.push({ sku: row.sku, restock_qty: qty });
      }
      body.items = parsedItems;
    } else if (ticket.ticket_type === 'sales_allocation') {
      if (editAllocRows.length === 0) {
        setErrorMsg('销售配货草稿至少需保留 1 项需求');
        return;
      }
      const parsedAllocs: Array<{ demand_no: string; allocate_qty: number }> = [];
      for (const row of editAllocRows) {
        const qty = Number.parseInt(row.allocate_qty.trim(), 10);
        if (!Number.isFinite(qty) || String(qty) !== row.allocate_qty.trim()) {
          setErrorMsg(`需求单 ${row.demand_no} 请输入整数数量`);
          return;
        }
        parsedAllocs.push({ demand_no: row.demand_no, allocate_qty: qty });
      }
      body.allocations = parsedAllocs;
    } else if (ticket.ticket_type === 'leave') {
      if (!editStartDate || !editEndDate) {
        setErrorMsg('请完整填写起止日期');
        return;
      }
      if (!editReason.trim()) {
        setErrorMsg('请填写请假事由');
        return;
      }
      body.leave_type = editLeaveType;
      body.start_date = editStartDate;
      body.end_date = editEndDate;
      body.reason = editReason.trim();
    }

    setBusyAction('save');
    try {
      const updated = await updateWorkflowDraftApi(ticket.ticket_no, body);
      setIsEditing(false);
      applyUpdatedTicket(updated, '草稿已更新并重新核算');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setErrorMsg(err instanceof Error ? err.message : '保存修改失败');
    } finally {
      setBusyAction(null);
    }
  };

  const handleConfirm = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyAction('confirm');
    try {
      const updated = await confirmWorkflowTicketApi(ticket.ticket_no);
      setIsEditing(false);
      applyUpdatedTicket(updated, '已提交审批');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setErrorMsg(err instanceof Error ? err.message : '提交审批失败');
    } finally {
      setBusyAction(null);
    }
  };

  const handleCancel = async () => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyAction('cancel');
    try {
      const updated = await cancelWorkflowTicketApi(ticket.ticket_no);
      setIsEditing(false);
      applyUpdatedTicket(updated, '已撤销');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setErrorMsg(err instanceof Error ? err.message : '撤销失败');
    } finally {
      setBusyAction(null);
    }
  };

  const handleReview = async (decision: 'approve' | 'reject') => {
    setErrorMsg(null);
    setSuccessMsg(null);
    setBusyAction(decision);
    try {
      const updated = await reviewWorkflowTicketApi(ticket.ticket_no, decision, reviewComment);
      setReviewComment('');
      applyUpdatedTicket(updated, decision === 'approve' ? '已批准生效' : '已驳回');
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setErrorMsg(err instanceof Error ? err.message : '审批失败');
    } finally {
      setBusyAction(null);
    }
  };

  const dotColor = getTicketStatusDotColor(ticket.status);
  const reviewLevel = asString(payload.review_level);
  const restockTotalQty = asNumber(
    payload.total_qty ?? payload.total_restock_qty,
    restockItems.reduce((acc, it) => acc + it.restock_qty, 0),
  );
  const restockTotalAmount = asNumber(
    payload.total_amount ?? payload.estimated_total_cost ?? payload.estimated_total_amount,
    restockItems.reduce((acc, it) => acc + it.subtotal, 0),
  );
  const allocTotalQty = asNumber(
    payload.total_qty ?? payload.total_allocate_qty,
    allocItems.reduce((acc, it) => acc + it.allocate_qty, 0),
  );
  const allocTotalRevenue = asNumber(
    payload.total_revenue ?? payload.total_amount,
    allocItems.reduce((acc, it) => acc + it.subtotal, 0),
  );

  const leaveTypeOptions = LEAVE_TYPE_OPTIONS.includes(editLeaveType)
    ? LEAVE_TYPE_OPTIONS
    : [editLeaveType, ...LEAVE_TYPE_OPTIONS];

  const isDetail = variant === 'detail';
  const containerClass = isDetail
    ? 'space-y-6'
    : 'overflow-hidden rounded-xl border border-[#E4E4E7] bg-white';
  const sectionPad = isDetail ? '' : 'px-5';

  return (
    <div className={containerClass}>
      {/* 头部标题与精简元信息 */}
      <div
        className={
          isDetail
            ? 'border-b border-[#E4E4E7] pb-5'
            : 'border-b border-[#F4F4F5] bg-[#FAFAFA]/70 px-5 py-3.5'
        }
      >
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex flex-wrap items-center gap-2.5">
            <span
              className="h-2 w-2 shrink-0 rounded-full"
              style={{ backgroundColor: dotColor }}
            />
            <span className="text-[13px] font-medium text-[#18181B]">
              {getTicketStatusChineseLabel(ticket.status)}
            </span>
            <span className="text-[#D4D4D8]">·</span>
            <span className="text-[13px] text-[#52525B]">
              {getTicketTypeChineseLabel(ticket.ticket_type)}
            </span>
            <span className="text-[12.5px] text-[#A1A1AA] tabular-nums">{ticket.ticket_no}</span>
          </div>

          <span className="text-[12px] text-[#71717A] tabular-nums">
            创建于 {formatDateTime(ticket.created_at)}
          </span>
        </div>

        <h2
          className={`mt-2.5 font-semibold tracking-[-0.01em] text-[#18181B] ${
            isDetail ? 'text-[18px]' : 'text-[14.5px]'
          }`}
        >
          {ticket.title}
        </h2>

        <div className="mt-3 flex flex-wrap items-center gap-x-6 gap-y-1.5 text-[12.5px] text-[#71717A]">
          <span>
            发起人：<strong className="font-normal text-[#18181B]">{getRoleChineseLabel(ticket.applicant_role)}</strong>
          </span>
          <span>
            审批人：<strong className="font-normal text-[#18181B]">{ticket.approver_role || '系统管理员'}</strong>
          </span>
          {reviewLevel && (
            <span>
              审查级别：<strong className="font-normal text-[#18181B]">{reviewLevel}</strong>
            </span>
          )}
          {ticket.updated_at && ticket.updated_at !== ticket.created_at && (
            <span className="tabular-nums">
              更新于 {formatDateTime(ticket.updated_at)}
            </span>
          )}
        </div>
      </div>

      {/* 业务明细主体 */}
      <div className={isDetail ? 'overflow-hidden rounded-xl border border-[#E4E4E7]' : ''}>
        {ticket.ticket_type === 'restock' && (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[13px] font-normal">
                <thead>
                  <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
                    <th className={`py-2.5 ${isDetail ? 'px-5' : 'px-5'}`}>商品名称</th>
                    <th className="px-3 py-2.5 text-right">当前 / 安全库存</th>
                    <th className="px-3 py-2.5 text-right">补货数量</th>
                    <th className="px-3 py-2.5 text-right">采购进价</th>
                    <th className={`py-2.5 text-right ${isDetail ? 'px-5' : 'px-5'}`}>小计</th>
                    {isEditing && <th className="w-[56px] pr-4 text-right">删除</th>}
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
                  {(isEditing ? editRestockRows : restockItems).map((entry) => {
                    const row = isEditing
                      ? (entry as { sku: string; restock_qty: string; meta: RestockItemRow }).meta
                      : (entry as RestockItemRow);
                    const editEntry = isEditing
                      ? (entry as { sku: string; restock_qty: string; meta: RestockItemRow })
                      : null;
                    return (
                      <tr key={row.sku} className="hover:bg-[#FAFAFA]">
                        <td className="px-5 py-3">
                          <div className="font-medium text-[#18181B]">{row.product_name}</div>
                          <div className="text-[11.5px] text-[#A1A1AA] tabular-nums">{row.sku}</div>
                        </td>
                        <td className="px-3 py-3 text-right tabular-nums">
                          <span
                            className={
                              row.current_stock < row.safety_stock
                                ? 'text-[#B45309]'
                                : 'text-[#18181B]'
                            }
                          >
                            {formatInteger(row.current_stock)}
                          </span>
                          <span className="text-[#A1A1AA]">
                            {' '}
                            / {formatInteger(row.safety_stock)}
                          </span>
                        </td>
                        <td className="px-3 py-3 text-right tabular-nums">
                          {isEditing && editEntry ? (
                            <input
                              type="number"
                              min={1}
                              max={200}
                              value={editEntry.restock_qty}
                              onChange={(e) => {
                                const val = e.target.value;
                                setEditRestockRows((prev) =>
                                  prev.map((r) =>
                                    r.sku === row.sku ? { ...r, restock_qty: val } : r,
                                  ),
                                );
                              }}
                              aria-label={`${row.product_name} 补货数量`}
                              className="h-[30px] w-[80px] rounded-md border border-[#D4D4D8] bg-white px-2 text-right text-[13px] text-[#18181B] tabular-nums focus:border-[#18181B] focus:outline-none"
                            />
                          ) : (
                            <span className="font-medium text-[#18181B]">
                              {formatInteger(row.restock_qty)} 台
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right text-[#52525B] tabular-nums">
                          {formatCurrency(row.purchase_unit_price)}
                        </td>
                        <td className="px-5 py-3 text-right font-medium text-[#18181B] tabular-nums">
                          {formatCurrency(row.subtotal)}
                        </td>
                        {isEditing && (
                          <td className="pr-4 text-right">
                            {editRestockRows.length > 1 ? (
                              <button
                                type="button"
                                onClick={() =>
                                  setEditRestockRows((prev) =>
                                    prev.filter((r) => r.sku !== row.sku),
                                  )
                                }
                                title="移除该商品"
                                className="inline-flex h-[26px] w-[26px] items-center justify-center rounded text-[#A1A1AA] transition-colors hover:bg-[#FEF2F2] hover:text-[#DC2626]"
                              >
                                <Trash2 size={13.5} strokeWidth={1.65} />
                              </button>
                            ) : (
                              <span className="text-[11px] text-[#D4D4D8]">—</span>
                            )}
                          </td>
                        )}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#F4F4F5] bg-[#FAFAFA]/60 px-5 py-2.5 text-[12.5px] text-[#71717A] tabular-nums">
              <span>
                {isEditing
                  ? '单品范围 1～200 台，保存后自动重算'
                  : `共 ${restockItems.length} 款 · 合计 ${formatInteger(restockTotalQty)} 台`}
              </span>
              <span>
                采购总额{' '}
                <strong className="font-semibold text-[#18181B]">
                  {formatCurrency(restockTotalAmount)}
                </strong>
              </span>
            </div>
          </div>
        )}

        {ticket.ticket_type === 'sales_allocation' && (
          <div>
            <div className="overflow-x-auto">
              <table className="w-full border-collapse text-left text-[13px] font-normal">
                <thead>
                  <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
                    <th className="px-5 py-2.5">需求单与大区</th>
                    <th className="px-3 py-2.5">商品名称</th>
                    <th className="px-3 py-2.5">优先级</th>
                    <th className="px-3 py-2.5 text-right">配货数量</th>
                    <th className="px-3 py-2.5 text-right">意向单价</th>
                    <th className="px-5 py-2.5 text-right">预计销售额</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
                  {(isEditing ? editAllocRows : allocItems).map((entry) => {
                    const row = isEditing
                      ? (
                          entry as {
                            demand_no: string;
                            allocate_qty: string;
                            meta: AllocationItemRow;
                          }
                        ).meta
                      : (entry as AllocationItemRow);
                    const editEntry = isEditing
                      ? (entry as {
                          demand_no: string;
                          allocate_qty: string;
                          meta: AllocationItemRow;
                        })
                      : null;
                    return (
                      <tr key={row.demand_no} className="hover:bg-[#FAFAFA]">
                        <td className="px-5 py-3">
                          <div className="font-medium text-[#18181B] tabular-nums">
                            {row.demand_no}
                          </div>
                          <div className="text-[11.5px] text-[#71717A]">{row.department_name}</div>
                        </td>
                        <td className="px-3 py-3">
                          <div className="text-[#18181B]">{row.product_name}</div>
                          <div className="text-[11.5px] text-[#A1A1AA] tabular-nums">{row.sku}</div>
                        </td>
                        <td className="px-3 py-3 text-[#52525B]">
                          {formatPriorityLabel(row.priority)}
                        </td>
                        <td className="px-3 py-3 text-right tabular-nums">
                          {isEditing && editEntry ? (
                            <input
                              type="number"
                              min={1}
                              value={editEntry.allocate_qty}
                              onChange={(e) => {
                                const val = e.target.value;
                                setEditAllocRows((prev) =>
                                  prev.map((r) =>
                                    r.demand_no === row.demand_no
                                      ? { ...r, allocate_qty: val }
                                      : r,
                                  ),
                                );
                              }}
                              aria-label={`${row.demand_no} 配货数量`}
                              className="h-[30px] w-[80px] rounded-md border border-[#D4D4D8] bg-white px-2 text-right text-[13px] text-[#18181B] tabular-nums focus:border-[#18181B] focus:outline-none"
                            />
                          ) : (
                            <span className="font-medium text-[#18181B]">
                              {formatInteger(row.allocate_qty)} 台
                            </span>
                          )}
                        </td>
                        <td className="px-3 py-3 text-right text-[#52525B] tabular-nums">
                          {formatCurrency(row.sale_unit_price)}
                        </td>
                        <td className="px-5 py-3 text-right font-medium text-[#18181B] tabular-nums">
                          {formatCurrency(row.subtotal)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[#F4F4F5] bg-[#FAFAFA]/60 px-5 py-2.5 text-[12.5px] text-[#71717A] tabular-nums">
              <span>
                {isEditing
                  ? '保存时自动校验可用现货与剩余需求'
                  : `共 ${allocItems.length} 项 · 合计 ${formatInteger(allocTotalQty)} 台`}
              </span>
              <span>
                预计销售额{' '}
                <strong className="font-semibold text-[#18181B]">
                  {formatCurrency(allocTotalRevenue)}
                </strong>
              </span>
            </div>
          </div>
        )}

        {ticket.ticket_type === 'leave' && (
          <div className="p-5">
            {isEditing ? (
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <div>
                  <label className="mb-1 block text-[12px] font-medium text-[#71717A]">
                    请假类型
                  </label>
                  <select
                    value={editLeaveType}
                    onChange={(e) => setEditLeaveType(e.target.value)}
                    className="h-[34px] w-full rounded-md border border-[#D4D4D8] bg-white px-2.5 text-[13px] text-[#18181B] focus:border-[#18181B] focus:outline-none"
                  >
                    {leaveTypeOptions.map((opt) => (
                      <option key={opt} value={opt}>
                        {opt}
                      </option>
                    ))}
                  </select>
                </div>
                <div>
                  <label className="mb-1 block text-[12px] font-medium text-[#71717A]">
                    开始日期
                  </label>
                  <input
                    type="date"
                    value={editStartDate}
                    onChange={(e) => setEditStartDate(e.target.value)}
                    className="h-[34px] w-full rounded-md border border-[#D4D4D8] bg-white px-2.5 text-[13px] text-[#18181B] tabular-nums focus:border-[#18181B] focus:outline-none"
                  />
                </div>
                <div>
                  <label className="mb-1 block text-[12px] font-medium text-[#71717A]">
                    结束日期
                  </label>
                  <input
                    type="date"
                    value={editEndDate}
                    onChange={(e) => setEditEndDate(e.target.value)}
                    className="h-[34px] w-full rounded-md border border-[#D4D4D8] bg-white px-2.5 text-[13px] text-[#18181B] tabular-nums focus:border-[#18181B] focus:outline-none"
                  />
                </div>
                <div className="sm:col-span-3">
                  <label className="mb-1 block text-[12px] font-medium text-[#71717A]">
                    请假事由
                  </label>
                  <textarea
                    rows={2}
                    value={editReason}
                    onChange={(e) => setEditReason(e.target.value)}
                    placeholder="请输入请假事由"
                    className="w-full rounded-md border border-[#D4D4D8] bg-white px-3 py-2 text-[13px] text-[#18181B] focus:border-[#18181B] focus:outline-none"
                  />
                </div>
              </div>
            ) : (
              <div className="grid grid-cols-2 gap-x-6 gap-y-4 text-[13.5px] sm:grid-cols-4">
                <div>
                  <div className="text-[12px] text-[#71717A]">请假类型</div>
                  <div className="mt-1 font-medium text-[#18181B]">
                    {asString(payload.leave_type, '—')}
                  </div>
                </div>
                <div>
                  <div className="text-[12px] text-[#71717A]">起止日期</div>
                  <div className="mt-1 text-[#18181B] tabular-nums">
                    {asString(payload.start_date)} 至 {asString(payload.end_date)}
                  </div>
                </div>
                <div>
                  <div className="text-[12px] text-[#71717A]">请假天数</div>
                  <div className="mt-1 font-medium text-[#18181B] tabular-nums">
                    {asNumber(payload.days)} 天
                  </div>
                </div>
                <div>
                  <div className="text-[12px] text-[#71717A]">审查级别</div>
                  <div className="mt-1 text-[#18181B]">{reviewLevel || '常规审查级'}</div>
                </div>
                <div className="col-span-2 sm:col-span-4">
                  <div className="text-[12px] text-[#71717A]">请假事由</div>
                  <div className="mt-1 text-[#18181B]">{asString(payload.reason, '—')}</div>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {/* 温和错误 / 操作成功提示 */}
      {errorMsg && (
        <div
          role="alert"
          className={`flex items-start gap-2 rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-3.5 py-2.5 text-[12.5px] leading-5 text-[#B91C1C] ${
            isDetail ? '' : 'mx-5 my-3'
          }`}
        >
          <AlertCircle size={14.5} strokeWidth={1.75} className="mt-0.5 shrink-0 text-[#DC2626]" />
          <span>{errorMsg}</span>
        </div>
      )}

      {successMsg && !errorMsg && (
        <div
          className={`flex items-center gap-2 rounded-lg border border-[#E4E4E7] bg-[#FAFAFA] px-3.5 py-2 text-[12.5px] text-[#52525B] ${
            isDetail ? '' : 'mx-5 my-3'
          }`}
        >
          <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
          <span>{successMsg}</span>
        </div>
      )}

      {/* 已批准工单：极简克制的细边框摘要条（彻底去除医院绿大块背景） */}
      {ticket.status === 'approved' && ticket.execution_result && (
        <div className={isDetail ? '' : 'px-5 pb-4 pt-3'}>
          <ApprovedExecutionSummary ticket={ticket} />
        </div>
      )}

      {/* 已驳回意见 */}
      {ticket.status === 'rejected' && ticket.reviewer_comment && (
        <div className={isDetail ? '' : 'px-5 pb-4 pt-3'}>
          <div className="rounded-lg border border-[#E4E4E7] border-l-2 border-l-[#DC2626] bg-[#FAFAFA] px-4 py-3 text-[13px] text-[#52525B]">
            <span className="font-medium text-[#18181B]">驳回原因：</span>
            {ticket.reviewer_comment}
          </div>
        </div>
      )}

      {/* 交互操作区 */}
      {(canEditDraft || canApplicantCancelPending || canAdminReview) && (
        <div
          className={
            isDetail
              ? 'flex flex-wrap items-center justify-between gap-3 border-t border-[#E4E4E7] pt-5'
              : `flex flex-wrap items-center justify-between gap-3 border-t border-[#F4F4F5] bg-white py-3 ${sectionPad}`
          }
        >
          {canEditDraft && (
            <>
              <span className="text-[12px] text-[#71717A]">
                {isEditing ? '修改后点击保存即可重算' : '核对无误后可提交审批'}
              </span>
              <div className="flex flex-wrap items-center gap-2">
                {isEditing ? (
                  <>
                    <button
                      type="button"
                      onClick={() => {
                        setIsEditing(false);
                        setErrorMsg(null);
                      }}
                      disabled={busyAction !== null}
                      className="inline-flex h-[32px] items-center gap-1 rounded-md border border-[#E4E4E7] bg-white px-3 text-[12.5px] text-[#52525B] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B] disabled:opacity-50"
                    >
                      <X size={13.5} strokeWidth={1.7} />
                      <span>取消</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleSaveDraft()}
                      disabled={busyAction !== null}
                      className="inline-flex h-[32px] items-center gap-1 rounded-md bg-[#18181B] px-3.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#27272A] disabled:opacity-50"
                    >
                      <Check size={13.5} strokeWidth={1.8} />
                      <span>{busyAction === 'save' ? '保存中…' : '保存修改'}</span>
                    </button>
                  </>
                ) : (
                  <>
                    <button
                      type="button"
                      onClick={enterEditMode}
                      disabled={busyAction !== null}
                      className="inline-flex h-[32px] items-center gap-1 rounded-md border border-[#E4E4E7] bg-white px-3 text-[12.5px] text-[#18181B] transition-colors hover:bg-[#F4F4F5] disabled:opacity-50"
                    >
                      <Pencil size={12.5} strokeWidth={1.65} />
                      <span>修改草稿</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleCancel()}
                      disabled={busyAction !== null}
                      className="inline-flex h-[32px] items-center rounded-md border border-[#E4E4E7] bg-white px-3 text-[12.5px] text-[#71717A] transition-colors hover:border-[#FECACA] hover:bg-[#FEF2F2] hover:text-[#DC2626] disabled:opacity-50"
                    >
                      {busyAction === 'cancel' ? '撤销中…' : '撤销草稿'}
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleConfirm()}
                      disabled={busyAction !== null}
                      className="inline-flex h-[32px] items-center rounded-md bg-[#18181B] px-3.5 text-[12.5px] font-medium text-white transition-colors hover:bg-[#27272A] disabled:opacity-50"
                    >
                      {busyAction === 'confirm' ? '提交中…' : '确认提交审批'}
                    </button>
                  </>
                )}
              </div>
            </>
          )}

          {canApplicantCancelPending && (
            <>
              <span className="text-[12px] text-[#71717A]">待管理员审批，审核前可撤销</span>
              <button
                type="button"
                onClick={() => void handleCancel()}
                disabled={busyAction !== null}
                className="inline-flex h-[32px] items-center rounded-md border border-[#E4E4E7] bg-white px-3 text-[12.5px] text-[#71717A] transition-colors hover:border-[#FECACA] hover:bg-[#FEF2F2] hover:text-[#DC2626] disabled:opacity-50"
              >
                {busyAction === 'cancel' ? '撤销中…' : '撤销申请'}
              </button>
            </>
          )}

          {canAdminReview && (
            <div className="flex w-full flex-wrap items-center gap-2.5">
              <input
                type="text"
                value={reviewComment}
                onChange={(e) => setReviewComment(e.target.value)}
                placeholder="填写审批意见（选填）"
                className="h-[34px] min-w-[200px] flex-1 rounded-md border border-[#E4E4E7] bg-white px-3 text-[13px] text-[#18181B] placeholder:text-[#A1A1AA] focus:border-[#18181B] focus:outline-none"
              />
              <button
                type="button"
                onClick={() => void handleReview('reject')}
                disabled={busyAction !== null}
                className="inline-flex h-[34px] items-center rounded-md border border-[#E4E4E7] bg-white px-3.5 text-[13px] text-[#52525B] transition-colors hover:border-[#FECACA] hover:bg-[#FEF2F2] hover:text-[#DC2626] disabled:opacity-50"
              >
                {busyAction === 'reject' ? '驳回中…' : '驳回'}
              </button>
              <button
                type="button"
                onClick={() => void handleReview('approve')}
                disabled={busyAction !== null}
                className="inline-flex h-[34px] items-center rounded-md bg-[#18181B] px-4 text-[13px] font-medium text-white transition-colors hover:bg-[#27272A] disabled:opacity-50"
              >
                {busyAction === 'approve' ? '执行中…' : '批准'}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ApprovedExecutionSummary({ ticket }: { ticket: WorkflowTicketItem }) {
  const exec = (ticket.execution_result || {}) as Record<string, unknown>;
  const stockChanges = Array.isArray(exec.stock_changes)
    ? (exec.stock_changes as Array<Record<string, unknown>>)
    : [];
  const demandUpdates = Array.isArray(exec.demand_updates)
    ? (exec.demand_updates as Array<Record<string, unknown>>)
    : [];
  const createdOrders = Array.isArray(exec.created_orders)
    ? (exec.created_orders as Array<Record<string, unknown>>)
    : [];
  const hasAdminProfit =
    typeof exec.total_gross_profit === 'number' && typeof exec.blended_profit_margin === 'number';

  return (
    <div className="rounded-lg border border-[#E4E4E7] border-l-2 border-l-[#10B981] bg-[#FAFAFA] px-4 py-3 text-[12.5px] leading-6 text-[#52525B]">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 font-medium text-[#18181B]">
          <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
          <span>履约已生效</span>
          {ticket.reviewer_comment && (
            <span className="font-normal text-[#71717A]">· {ticket.reviewer_comment}</span>
          )}
        </div>
        {typeof exec.executed_at === 'string' && (
          <span className="text-[12px] text-[#71717A] tabular-nums">
            {formatDateTime(exec.executed_at)}
          </span>
        )}
      </div>

      {ticket.ticket_type === 'restock' && (
        <div className="mt-1.5 space-y-0.5 tabular-nums">
          {stockChanges.map((sc, idx) => (
            <div key={idx}>
              {asString(sc.product_name || sc.sku)}：库存 {asNumber(sc.stock_before)} →{' '}
              <span className="font-medium text-[#18181B]">{asNumber(sc.stock_after)}</span> 件（入库单{' '}
              {asString(sc.po_no)}）
            </div>
          ))}
          {typeof exec.total_procurement_cost === 'number' && (
            <div>
              采购支出{' '}
              <span className="font-medium text-[#18181B]">
                {formatCurrency(exec.total_procurement_cost)}
              </span>
            </div>
          )}
        </div>
      )}

      {ticket.ticket_type === 'sales_allocation' && (
        <div className="mt-1.5 space-y-0.5 tabular-nums">
          {stockChanges.map((sc, idx) => (
            <div key={`st-${idx}`}>
              {asString(sc.product_name || sc.sku)}：现货 {asNumber(sc.stock_before)} →{' '}
              <span className="font-medium text-[#18181B]">{asNumber(sc.stock_after)}</span> 件
            </div>
          ))}
          {demandUpdates.map((du, idx) => (
            <div key={`dm-${idx}`}>
              {asString(du.demand_no)}（{asString(du.department_name)}）：已配{' '}
              {asNumber(du.fulfilled_before)} → {asNumber(du.fulfilled_after)} /{' '}
              {asNumber(du.requested_qty)}（{formatDemandStatusLabel(asString(du.status_after))}）
            </div>
          ))}
          {createdOrders.length > 0 && (
            <div>
              销售订单 {createdOrders.map((o) => asString(o.order_no)).join('、')}
              {typeof exec.total_revenue === 'number'
                ? ` · 成交收入 ${formatCurrency(exec.total_revenue)}`
                : ''}
            </div>
          )}
          {hasAdminProfit && (
            <div className="mt-2 inline-flex flex-wrap items-center gap-3 rounded-md border border-[#E4E4E7] bg-white px-3 py-1 text-[#18181B]">
              <span className="flex items-center gap-1.5">
                <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
                <span>实收毛利</span>
                <strong className="font-semibold text-[#059669]">
                  {formatCurrency(exec.total_gross_profit as number)}
                </strong>
              </span>
              <span className="text-[#E4E4E7]">|</span>
              <span>
                毛利率{' '}
                <strong className="font-semibold text-[#059669]">
                  {formatPercent(exec.blended_profit_margin as number)}
                </strong>
              </span>
            </div>
          )}
        </div>
      )}

      {ticket.ticket_type === 'leave' && (
        <div className="mt-1 text-[#52525B]">请假申请已批准生效</div>
      )}
    </div>
  );
}
