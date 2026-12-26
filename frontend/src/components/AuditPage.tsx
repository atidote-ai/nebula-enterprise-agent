import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { ChevronDown, ChevronRight, RefreshCw } from 'lucide-react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { ApiError, fetchAuditLogsApi, fetchAuditMetricsApi } from '../lib/api';
import {
  getRoleChineseLabel,
  getRouteChineseLabel,
  getSqlStatusChineseLabel,
} from '../lib/columnMap';
import { formatDateTime, formatInteger, formatPercent } from '../lib/format';
import type { AuditLogItem, AuditMetricsResponse } from '../types/api';

type RoleFilter = '' | 'admin' | 'buyer' | 'sales';
type RouteFilter = '' | 'sql' | 'rag' | 'hybrid' | 'action' | 'chat';
type BlockFilter = 'all' | 'blocked' | 'allowed';

export function AuditPage() {
  const [metrics, setMetrics] = useState<AuditMetricsResponse | null>(null);
  const [logs, setLogs] = useState<AuditLogItem[]>([]);
  const [totalLogs, setTotalLogs] = useState(0);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  const [roleFilter, setRoleFilter] = useState<RoleFilter>('');
  const [routeFilter, setRouteFilter] = useState<RouteFilter>('');
  const [blockFilter, setBlockFilter] = useState<BlockFilter>('all');
  const [expandedIds, setExpandedIds] = useState<Record<number, boolean>>({});

  const loadAuditData = useCallback(
    async (isManual = false) => {
      if (isManual) {
        setRefreshing(true);
      } else {
        setLoading(true);
      }
      setErrorMsg(null);
      try {
        const [metricsRes, logsRes] = await Promise.all([
          fetchAuditMetricsApi(),
          fetchAuditLogsApi({
            limit: 60,
            offset: 0,
            userRole: roleFilter || undefined,
            route: routeFilter || undefined,
            isBlocked: blockFilter === 'all' ? undefined : blockFilter === 'blocked',
          }),
        ]);
        setMetrics(metricsRes);
        setLogs(logsRes.items);
        setTotalLogs(logsRes.total);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) return;
        setErrorMsg(err instanceof Error ? err.message : '加载审计数据失败');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [roleFilter, routeFilter, blockFilter],
  );

  useEffect(() => {
    void loadAuditData(false);
  }, [loadAuditData]);

  const roleChartData = useMemo(() => {
    const dist = metrics?.role_distribution || {};
    return (['admin', 'buyer', 'sales'] as const).map((roleKey) => {
      const bucket = dist[roleKey] || { count: 0, ratio: 0 };
      return {
        roleKey,
        roleName: getRoleChineseLabel(roleKey),
        count: bucket.count,
        ratioPercent: Number((bucket.ratio * 100).toFixed(1)),
      };
    });
  }, [metrics]);

  const routeRows = useMemo(() => {
    const dist = metrics?.route_distribution || {};
    return (['sql', 'rag', 'hybrid', 'action', 'chat'] as const).map((routeKey) => {
      const bucket = dist[routeKey] || { count: 0, ratio: 0 };
      return {
        routeKey,
        label: getRouteChineseLabel(routeKey),
        count: bucket.count,
        ratioPercent: Number((bucket.ratio * 100).toFixed(1)),
      };
    });
  }, [metrics]);

  const blockRate = useMemo(() => {
    if (!metrics || metrics.total_requests === 0) return 0;
    return (metrics.blocked_requests / metrics.total_requests) * 100;
  }, [metrics]);

  return (
    <div className="mx-auto max-w-[1200px] px-8 py-8">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div className="flex items-baseline gap-3">
          <h1 className="text-[20px] font-semibold tracking-[-0.015em] text-[#18181B]">
            审计监控
          </h1>
          <span className="text-[13px] text-[#71717A]">问答调用与安全记录</span>
        </div>

        <button
          type="button"
          onClick={() => void loadAuditData(true)}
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

      {/* 核心指标 */}
      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <div className="rounded-xl border border-[#E4E4E7] bg-white px-5 py-4">
          <div className="text-[12.5px] font-medium text-[#71717A]">累计调用</div>
          <div className="mt-2.5 text-[22px] font-semibold tracking-[-0.02em] text-[#18181B] tabular-nums">
            {formatInteger(metrics?.total_requests ?? 0)} 次
          </div>
          <div className="mt-1.5 text-[12px] text-[#A1A1AA]">全岗位问答合计</div>
        </div>

        <div className="rounded-xl border border-[#E4E4E7] bg-white px-5 py-4">
          <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-[#71717A]">
            <span
              className="h-1.5 w-1.5 rounded-full"
              style={{
                backgroundColor: (metrics?.blocked_requests ?? 0) > 0 ? '#D97706' : '#10B981',
              }}
            />
            <span>越权拦截</span>
          </div>
          <div className="mt-2.5 text-[22px] font-semibold tracking-[-0.02em] text-[#18181B] tabular-nums">
            {formatInteger(metrics?.blocked_requests ?? 0)} 次
          </div>
          <div className="mt-1.5 text-[12px] text-[#A1A1AA] tabular-nums">
            占比 {formatPercent(blockRate)}
          </div>
        </div>

        <div className="rounded-xl border border-[#E4E4E7] bg-white px-5 py-4">
          <div className="text-[12.5px] font-medium text-[#71717A]">平均耗时</div>
          <div className="mt-2.5 text-[22px] font-semibold tracking-[-0.02em] text-[#18181B] tabular-nums">
            {formatInteger(Math.round(metrics?.avg_latency_ms ?? 0))} 毫秒
          </div>
          <div className="mt-1.5 text-[12px] text-[#A1A1AA]">端到端响应均值</div>
        </div>

        <div className="rounded-xl border border-[#E4E4E7] bg-white px-5 py-4">
          <div className="flex items-center gap-1.5 text-[12.5px] font-medium text-[#71717A]">
            <span className="h-1.5 w-1.5 rounded-full bg-[#10B981]" />
            <span>运行状态</span>
          </div>
          <div className="mt-2.5 text-[20px] font-semibold tracking-[-0.015em] text-[#18181B]">
            正常防护中
          </div>
          <div className="mt-1.5 text-[12px] text-[#A1A1AA] tabular-nums">
            查询自愈 {formatInteger(metrics?.total_sql_retries ?? 0)} 次
          </div>
        </div>
      </div>

      {/* 图表分布 */}
      <div className="mt-6 grid grid-cols-1 gap-5 lg:grid-cols-12">
        <div className="overflow-hidden rounded-xl border border-[#E4E4E7] bg-white lg:col-span-7">
          <div className="border-b border-[#F4F4F5] px-6 py-4">
            <h2 className="text-[14.5px] font-medium text-[#18181B]">角色调用分布</h2>
          </div>
          <div className="px-6 py-5">
            <div className="h-[220px] w-full">
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={roleChartData} margin={{ top: 8, right: 16, left: 0, bottom: 4 }}>
                  <CartesianGrid stroke="#F4F4F5" vertical={false} />
                  <XAxis
                    dataKey="roleName"
                    axisLine={false}
                    tickLine={false}
                    tick={{ fill: '#18181B', fontSize: 12.5 }}
                    dy={6}
                  />
                  <YAxis
                    allowDecimals={false}
                    axisLine={false}
                    tickLine={false}
                    tick={{ fill: '#71717A', fontSize: 12 }}
                    width={40}
                  />
                  <Tooltip
                    cursor={{ fill: '#FAFAFA' }}
                    formatter={(val: number, _name, item) => [
                      `${formatInteger(val)} 次（${item?.payload?.ratioPercent ?? 0}%）`,
                      '调用次数',
                    ]}
                    contentStyle={{
                      borderRadius: 8,
                      border: '1px solid #E4E4E7',
                      fontSize: 12.5,
                      boxShadow: '0 8px 24px rgba(0,0,0,0.08)',
                    }}
                  />
                  <Bar
                    dataKey="count"
                    name="调用次数"
                    fill="#3B82F6"
                    radius={[4, 4, 0, 0]}
                    maxBarSize={44}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </div>
        </div>

        <div className="overflow-hidden rounded-xl border border-[#E4E4E7] bg-white lg:col-span-5">
          <div className="border-b border-[#F4F4F5] px-6 py-4">
            <h2 className="text-[14.5px] font-medium text-[#18181B]">通道分布</h2>
          </div>
          <div className="space-y-4 px-6 py-5">
            {routeRows.map((row) => (
              <div key={row.routeKey}>
                <div className="flex items-center justify-between text-[13px] tabular-nums">
                  <span className="text-[#52525B]">{row.label}</span>
                  <span className="text-[#71717A]">
                    <strong className="font-medium text-[#18181B]">
                      {formatInteger(row.count)}
                    </strong>{' '}
                    次（{row.ratioPercent.toFixed(1)}%）
                  </span>
                </div>
                <div className="mt-1.5 h-1.5 w-full overflow-hidden rounded-full bg-[#F4F4F5]">
                  <div
                    className="h-full rounded-full bg-[#18181B] transition-all"
                    style={{ width: `${Math.min(100, row.ratioPercent)}%` }}
                  />
                </div>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* 审计日志表 */}
      <div className="mt-6 overflow-hidden rounded-xl border border-[#E4E4E7] bg-white">
        <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#F4F4F5] px-6 py-4">
          <div className="flex items-baseline gap-2.5">
            <h2 className="text-[14.5px] font-medium text-[#18181B]">审计明细</h2>
            <span className="text-[12px] text-[#A1A1AA] tabular-nums">
              共 {formatInteger(totalLogs)} 条
            </span>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            <select
              value={roleFilter}
              onChange={(e) => setRoleFilter(e.target.value as RoleFilter)}
              aria-label="按角色筛选"
              className="h-[30px] rounded-md border border-[#E4E4E7] bg-white px-2.5 text-[12.5px] text-[#52525B] focus:border-[#18181B] focus:outline-none"
            >
              <option value="">全部角色</option>
              <option value="admin">系统管理员</option>
              <option value="buyer">采购专员</option>
              <option value="sales">销售专员</option>
            </select>

            <select
              value={routeFilter}
              onChange={(e) => setRouteFilter(e.target.value as RouteFilter)}
              aria-label="按通道筛选"
              className="h-[30px] rounded-md border border-[#E4E4E7] bg-white px-2.5 text-[12.5px] text-[#52525B] focus:border-[#18181B] focus:outline-none"
            >
              <option value="">全部通道</option>
              <option value="sql">业务问数</option>
              <option value="rag">制度检索</option>
              <option value="hybrid">综合协同</option>
              <option value="action">业务审批</option>
              <option value="chat">常规对话</option>
            </select>

            <select
              value={blockFilter}
              onChange={(e) => setBlockFilter(e.target.value as BlockFilter)}
              aria-label="按状态筛选"
              className="h-[30px] rounded-md border border-[#E4E4E7] bg-white px-2.5 text-[12.5px] text-[#52525B] focus:border-[#18181B] focus:outline-none"
            >
              <option value="all">全部状态</option>
              <option value="blocked">仅看拦截</option>
              <option value="allowed">仅看放行</option>
            </select>
          </div>
        </div>

        {loading ? (
          <div className="space-y-2.5 p-6">
            {[1, 2, 3, 4].map((i) => (
              <div key={i} className="h-[42px] animate-pulse rounded-lg bg-[#FAFAFA]" />
            ))}
          </div>
        ) : logs.length === 0 ? (
          <div className="px-6 py-14 text-center text-[13.5px] text-[#A1A1AA]">
            暂无审计记录
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full border-collapse text-left text-[13px] font-normal">
              <thead>
                <tr className="border-b border-[#F4F4F5] bg-[#FAFAFA] text-[12px] font-medium text-[#71717A]">
                  <th className="w-[34px] pl-5 pr-1 py-3" />
                  <th className="px-3 py-3">时间</th>
                  <th className="px-3 py-3">角色</th>
                  <th className="px-3 py-3">通道</th>
                  <th className="px-3 py-3">提问内容</th>
                  <th className="px-3 py-3">状态</th>
                  <th className="px-6 py-3 text-right">耗时</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#F4F4F5] text-[#18181B]">
                {logs.map((item) => {
                  const isOpen = Boolean(expandedIds[item.id]);
                  return (
                    <React.Fragment key={item.id}>
                      <tr
                        onClick={() =>
                          setExpandedIds((prev) => ({ ...prev, [item.id]: !prev[item.id] }))
                        }
                        className="cursor-pointer transition-colors hover:bg-[#FAFAFA]"
                      >
                        <td className="pl-5 pr-1 py-3 text-[#A1A1AA]">
                          {isOpen ? (
                            <ChevronDown size={14} strokeWidth={1.7} />
                          ) : (
                            <ChevronRight size={14} strokeWidth={1.7} />
                          )}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-[#71717A] tabular-nums">
                          {formatDateTime(item.created_at)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 font-medium text-[#18181B]">
                          {getRoleChineseLabel(item.user_role)}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3 text-[#52525B]">
                          {getRouteChineseLabel(item.route)}
                        </td>
                        <td className="max-w-[380px] truncate px-3 py-3 text-[#18181B]">
                          {item.question}
                        </td>
                        <td className="whitespace-nowrap px-3 py-3">
                          <span className="inline-flex items-center gap-1.5 text-[12.5px] text-[#52525B]">
                            <span
                              className="h-1.5 w-1.5 rounded-full"
                              style={{
                                backgroundColor: item.is_blocked ? '#DC2626' : '#10B981',
                              }}
                            />
                            <span className={item.is_blocked ? 'text-[#B91C1C]' : 'text-[#52525B]'}>
                              {item.is_blocked ? '已拦截' : '已放行'}
                            </span>
                          </span>
                        </td>
                        <td className="whitespace-nowrap px-6 py-3 text-right text-[#71717A] tabular-nums">
                          {formatInteger(item.latency_ms)} 毫秒
                        </td>
                      </tr>

                      {isOpen && (
                        <tr className="bg-[#FAFAFA]">
                          <td colSpan={7} className="px-6 py-4">
                            <div className="space-y-3 rounded-lg border border-[#E4E4E7] bg-white p-4 text-[13px]">
                              <div>
                                <div className="text-[12px] font-medium text-[#71717A]">
                                  完整提问
                                </div>
                                <div className="mt-1 whitespace-pre-wrap leading-6 text-[#18181B]">
                                  {item.question}
                                </div>
                              </div>

                              <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-[12px] text-[#71717A] tabular-nums">
                                <span>查询状态：{getSqlStatusChineseLabel(item.sql_status)}</span>
                                <span>纠错次数：{formatInteger(item.retry_count)} 次</span>
                                <span>请求号：{item.request_id}</span>
                              </div>

                              {item.is_blocked && item.block_reason && (
                                <div className="rounded-md border border-[#FECACA] bg-[#FEF2F2] px-3.5 py-2 text-[12.5px] leading-5 text-[#B91C1C]">
                                  拦截原因：{item.block_reason}
                                </div>
                              )}

                              {item.generated_sql && (
                                <div>
                                  <div className="text-[12px] font-medium text-[#71717A]">
                                    只读查询语句
                                  </div>
                                  <pre className="mt-1 overflow-x-auto rounded-md border border-[#E4E4E7] bg-[#FAFAFA] px-3.5 py-2.5 text-[12px] leading-5 text-[#18181B]">
                                    <code>{item.generated_sql}</code>
                                  </pre>
                                </div>
                              )}
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
