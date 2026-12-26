import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUp,
  History,
  MessageSquare,
  Square,
  SquarePen,
  Trash2,
  X,
} from 'lucide-react';
import {
  ApiError,
  deleteChatSessionApi,
  fetchChatHistoryApi,
  fetchChatSessionsApi,
  streamChatApi,
} from '../lib/api';
import { getRouteChineseLabel } from '../lib/columnMap';
import { formatShortDateTime, getGreetingByBeijingHour } from '../lib/format';
import type {
  AssistantPrefill,
  AuthUserInfo,
  ChatMode,
  ChatSessionMeta,
  RagSourceItem,
  SqlResultPayload,
  WorkflowTicketItem,
} from '../types/api';
import { MarkdownRenderer } from './MarkdownRenderer';
import { RagSourcesBar } from './RagSourcesBar';
import { SqlResultPanel } from './SqlResultPanel';
import { TicketCard } from './TicketCard';

interface AssistantPageProps {
  user: AuthUserInfo;
  prefill: AssistantPrefill | null;
  onConsumePrefill: () => void;
  onGlobalDataMutated: () => void;
}

interface UiChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  route?: string;
  sqlResult?: SqlResultPayload;
  sources?: RagSourceItem[];
  actionDraft?: WorkflowTicketItem;
  error?: string;
  streaming?: boolean;
}

const MODE_OPTIONS: Array<{ key: ChatMode; label: string }> = [
  { key: 'auto', label: '智能路由' },
  { key: 'sql', label: '查业务数' },
  { key: 'rag', label: '查制度库' },
  { key: 'action', label: '办业务单' },
];

const QUICK_CHIPS_BY_ROLE: Record<'admin' | 'buyer' | 'sales', string[]> = {
  buyer: [
    '查询当前缺货商品及预计补货成本',
    '给缺货商品 SKU-NB-002 发起补货 8 台',
    '采购补货单次上限和审查级别怎么规定？',
  ],
  sales: [
    '查看待满足地区需求与现货对比',
    '给需求单 DM-202612-001 发起配货 4 台',
    '供不应求时各大区配货优先级规则是什么？',
  ],
  admin: [
    '汇总全公司累计营收、总毛利与毛利率',
    '各销售大区已完成订单的销售额排行',
    '目前哪些商品缺货？有哪些待满足大区需求？',
  ],
};

function createSessionId(username: string): string {
  const rand = Math.random().toString(36).slice(2, 10);
  return `${username}-${Date.now().toString(36)}-${rand}`;
}

export function AssistantPage({
  user,
  prefill,
  onConsumePrefill,
  onGlobalDataMutated,
}: AssistantPageProps) {
  const [sessions, setSessions] = useState<ChatSessionMeta[]>([]);
  const [historyDrawerOpen, setHistoryDrawerOpen] = useState(false);
  const [activeSessionId, setActiveSessionId] = useState<string>(() =>
    createSessionId(user.username),
  );
  const [messages, setMessages] = useState<UiChatMessage[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);

  const [inputText, setInputText] = useState('');
  const [chatMode, setChatMode] = useState<ChatMode>('auto');
  const [isStreaming, setIsStreaming] = useState(false);
  const [prefillBanner, setPrefillBanner] = useState<{ title?: string; summary?: string } | null>(
    null,
  );
  const [deletingSessionId, setDeletingSessionId] = useState<string | null>(null);

  const abortRef = useRef<AbortController | null>(null);
  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);

  const loadSessions = useCallback(async () => {
    try {
      const res = await fetchChatSessionsApi();
      setSessions(res.sessions);
    } catch {
      // 忽略首次静默失败
    }
  }, []);

  useEffect(() => {
    void loadSessions();
    return () => {
      abortRef.current?.abort();
    };
  }, [loadSessions]);

  // 工作台「去补货 / 去配货」跳转预填：填入输入框并自动聚焦，由用户修改后再发送
  useEffect(() => {
    if (!prefill) return;
    abortRef.current?.abort();
    setIsStreaming(false);
    setHistoryDrawerOpen(false);
    setActiveSessionId(createSessionId(user.username));
    setMessages([]);
    setInputText(prefill.prompt);
    setChatMode(prefill.mode || 'action');
    setPrefillBanner({ title: prefill.title, summary: prefill.summary });
    onConsumePrefill();

    window.setTimeout(() => {
      const el = textareaRef.current;
      if (el) {
        el.focus();
        const len = el.value.length;
        el.setSelectionRange(len, len);
      }
    }, 60);
  }, [prefill, onConsumePrefill, user.username]);

  useEffect(() => {
    const el = scrollContainerRef.current;
    if (el) {
      el.scrollTop = el.scrollHeight;
    }
  }, [messages]);

  const handleNewChat = () => {
    abortRef.current?.abort();
    setIsStreaming(false);
    setHistoryDrawerOpen(false);
    setActiveSessionId(createSessionId(user.username));
    setMessages([]);
    setPrefillBanner(null);
    window.setTimeout(() => textareaRef.current?.focus(), 30);
  };

  const handleSelectSession = async (sessionId: string) => {
    setHistoryDrawerOpen(false);
    if (sessionId === activeSessionId && messages.length > 0) return;
    abortRef.current?.abort();
    setIsStreaming(false);
    setActiveSessionId(sessionId);
    setPrefillBanner(null);
    setHistoryLoading(true);
    try {
      const res = await fetchChatHistoryApi(sessionId);
      setMessages(
        res.messages.map((m, idx) => ({
          id: `${sessionId}-${idx}`,
          role: m.role,
          content: m.content,
        })),
      );
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setMessages([
        {
          id: `err-${Date.now()}`,
          role: 'assistant',
          content: '',
          error: err instanceof Error ? err.message : '加载历史会话失败',
        },
      ]);
    } finally {
      setHistoryLoading(false);
    }
  };

  const handleDeleteSession = async (e: React.MouseEvent, sessionId: string) => {
    e.stopPropagation();
    setDeletingSessionId(sessionId);
    try {
      await deleteChatSessionApi(sessionId);
      setSessions((prev) => prev.filter((s) => s.session_id !== sessionId));
      if (sessionId === activeSessionId) {
        handleNewChat();
      }
    } catch {
      // 忽略异常
    } finally {
      setDeletingSessionId(null);
    }
  };

  const handleStopStreaming = () => {
    abortRef.current?.abort();
    abortRef.current = null;
    setIsStreaming(false);
    setMessages((prev) => prev.map((m) => (m.streaming ? { ...m, streaming: false } : m)));
  };

  const sendMessage = async (rawText: string, overrideMode?: ChatMode) => {
    const trimmed = rawText.trim();
    if (!trimmed || isStreaming) return;

    const effectiveMode = overrideMode || chatMode;
    const userMsgId = `u-${Date.now()}`;
    const assistantMsgId = `a-${Date.now() + 1}`;

    setInputText('');
    setPrefillBanner(null);
    setMessages((prev) => [
      ...prev,
      { id: userMsgId, role: 'user', content: trimmed },
      { id: assistantMsgId, role: 'assistant', content: '', streaming: true },
    ]);

    const controller = new AbortController();
    abortRef.current = controller;
    setIsStreaming(true);

    try {
      await streamChatApi({
        sessionId: activeSessionId,
        message: trimmed,
        chatMode: effectiveMode,
        signal: controller.signal,
        onEvent: (ev) => {
          setMessages((prev) =>
            prev.map((msg) => {
              if (msg.id !== assistantMsgId) return msg;
              const next: UiChatMessage = { ...msg };
              if (ev.route) next.route = ev.route;
              if (ev.sql_result) next.sqlResult = ev.sql_result;
              if (ev.sources) next.sources = ev.sources;
              if (ev.action_draft) next.actionDraft = ev.action_draft;
              if (ev.content) next.content = `${next.content}${ev.content}`;
              if (ev.error) next.error = ev.error;
              return next;
            }),
          );
          if (ev.action_draft) {
            onGlobalDataMutated();
          }
        },
      });
    } catch (err) {
      if ((err as { name?: string })?.name === 'AbortError') {
        // 用户主动停止
      } else if (err instanceof ApiError && err.status === 401) {
        return;
      } else {
        const msgText = err instanceof Error ? err.message : '请求未能完成，请稍后重试';
        setMessages((prev) =>
          prev.map((m) =>
            m.id === assistantMsgId ? { ...m, error: msgText, streaming: false } : m,
          ),
        );
      }
    } finally {
      abortRef.current = null;
      setIsStreaming(false);
      setMessages((prev) =>
        prev.map((m) => (m.id === assistantMsgId ? { ...m, streaming: false } : m)),
      );
      void loadSessions();
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      void sendMessage(inputText);
    }
  };

  const activeSessionMeta = useMemo(
    () => sessions.find((s) => s.session_id === activeSessionId),
    [sessions, activeSessionId],
  );

  const isEmptyState = messages.length === 0 && !historyLoading;
  const quickChips = QUICK_CHIPS_BY_ROLE[user.role];
  const greeting = `${getGreetingByBeijingHour()}，${user.role_label}`;

  const renderComposer = (maxWidthClass: string) => (
    <div className={`mx-auto w-full ${maxWidthClass}`}>
      {prefillBanner && (
        <div className="mb-2.5 flex items-center justify-between gap-3 rounded-lg border border-[#E4E4E7] bg-[#FAFAFA] px-3.5 py-2 text-[12.5px] text-[#52525B]">
          <div className="min-w-0 truncate">
            <span className="font-medium text-[#18181B]">
              {prefillBanner.title || '已预填指令'}
            </span>
            {prefillBanner.summary && (
              <span className="ml-2 text-[#71717A]">{prefillBanner.summary}</span>
            )}
          </div>
          <button
            type="button"
            onClick={() => setPrefillBanner(null)}
            className="shrink-0 text-[#A1A1AA] hover:text-[#18181B]"
            aria-label="关闭提示"
          >
            <X size={13.5} strokeWidth={1.7} />
          </button>
        </div>
      )}

      <div className="rounded-[16px] border border-[#E4E4E7] bg-white shadow-[0_2px_12px_rgba(0,0,0,0.04)] transition-all focus-within:border-[#A1A1AA] focus-within:shadow-[0_4px_20px_rgba(0,0,0,0.06)]">
        <textarea
          ref={textareaRef}
          rows={isEmptyState ? 3 : 2}
          value={inputText}
          onChange={(e) => setInputText(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder="输入业务提问、制度查询或单据申请（Enter 发送，Shift + Enter 换行）…"
          className="w-full resize-none bg-transparent px-4 pt-3.5 pb-2 text-[14px] font-normal leading-6 text-[#18181B] placeholder:text-[#A1A1AA] focus:outline-none"
        />

        <div className="flex flex-wrap items-center justify-between gap-2 px-3 pb-2.5 pt-1">
          <div className="flex flex-wrap items-center gap-1" role="group" aria-label="对话模式">
            {MODE_OPTIONS.map((opt) => {
              const active = chatMode === opt.key;
              return (
                <button
                  key={opt.key}
                  type="button"
                  onClick={() => setChatMode(opt.key)}
                  className={`rounded-md px-2.5 py-1 text-[12px] transition-colors ${
                    active
                      ? 'bg-[#F4F4F5] font-medium text-[#18181B]'
                      : 'font-normal text-[#71717A] hover:bg-[#FAFAFA] hover:text-[#18181B]'
                  }`}
                >
                  {opt.label}
                </button>
              );
            })}
          </div>

          <div>
            {isStreaming ? (
              <button
                type="button"
                onClick={handleStopStreaming}
                className="inline-flex h-[32px] items-center gap-1.5 rounded-lg border border-[#E4E4E7] bg-white px-3 text-[12.5px] text-[#18181B] transition-colors hover:bg-[#F4F4F5]"
              >
                <Square size={11} strokeWidth={1.8} className="fill-current" />
                <span>停止</span>
              </button>
            ) : (
              <button
                type="button"
                onClick={() => void sendMessage(inputText)}
                disabled={!inputText.trim()}
                aria-label="发送消息"
                className="inline-flex h-[32px] w-[32px] items-center justify-center rounded-lg bg-[#18181B] text-white transition-colors hover:bg-[#27272A] disabled:cursor-not-allowed disabled:bg-[#E4E4E7] disabled:text-[#A1A1AA]"
              >
                <ArrowUp size={15} strokeWidth={2} />
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );

  return (
    <div className="relative flex h-screen flex-col overflow-hidden bg-white">
      {/* 极简顶栏：仅保留会话标题与右上角「历史记录 / 新对话」 */}
      <div className="flex h-[52px] shrink-0 items-center justify-between px-6">
        <div className="min-w-0 truncate text-[13.5px] font-medium text-[#52525B]">
          {!isEmptyState ? activeSessionMeta?.title || '当前对话' : ''}
        </div>

        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={() => setHistoryDrawerOpen(true)}
            className="inline-flex h-[32px] items-center gap-1.5 rounded-md px-2.5 text-[13px] font-normal text-[#52525B] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B]"
          >
            <History size={14.5} strokeWidth={1.65} />
            <span>历史记录</span>
            {sessions.length > 0 && (
              <span className="text-[11.5px] text-[#A1A1AA] tabular-nums">{sessions.length}</span>
            )}
          </button>

          <button
            type="button"
            onClick={handleNewChat}
            className="inline-flex h-[32px] items-center gap-1.5 rounded-md px-2.5 text-[13px] font-normal text-[#52525B] transition-colors hover:bg-[#F4F4F5] hover:text-[#18181B]"
          >
            <SquarePen size={14} strokeWidth={1.65} />
            <span>新对话</span>
          </button>
        </div>
      </div>

      {/* 空会话态：Claude 式纯白垂直居中沉浸入口 */}
      {isEmptyState ? (
        <div className="flex flex-1 flex-col items-center justify-center px-6 pb-20">
          <h1 className="text-[26px] font-semibold tracking-[-0.02em] text-[#18181B]">
            {greeting}
          </h1>
          <p className="mt-1.5 text-[14px] text-[#71717A]">有什么可以帮您处理？</p>

          <div className="mt-7 w-full">{renderComposer('max-w-[720px]')}</div>

          <div className="mt-4 flex max-w-[720px] flex-wrap items-center justify-center gap-2">
            {quickChips.map((chip) => (
              <button
                key={chip}
                type="button"
                onClick={() => void sendMessage(chip)}
                className="rounded-full bg-[#F4F4F5]/90 px-3.5 py-1.5 text-[12.5px] font-normal text-[#52525B] transition-colors hover:bg-[#E4E4E7]/70 hover:text-[#18181B]"
              >
                {chip}
              </button>
            ))}
          </div>
        </div>
      ) : (
        <>
          {/* 对话进行态：居中阅读流 */}
          <div ref={scrollContainerRef} className="flex-1 overflow-y-auto px-6 py-4">
            <div className="mx-auto max-w-[780px] space-y-6 pb-6">
              {historyLoading ? (
                <div className="py-20 text-center text-[13px] text-[#A1A1AA]">
                  正在加载会话…
                </div>
              ) : (
                messages.map((msg) => {
                  if (msg.role === 'user') {
                    return (
                      <div key={msg.id} className="flex justify-end">
                        <div className="max-w-[80%] whitespace-pre-wrap rounded-2xl bg-[#F4F4F5] px-4 py-2.5 text-[14px] font-normal leading-6 text-[#18181B]">
                          {msg.content}
                        </div>
                      </div>
                    );
                  }

                  return (
                    <div key={msg.id} className="space-y-2">
                      <div className="flex items-center gap-2 text-[12px] text-[#A1A1AA]">
                        <span className="font-medium text-[#18181B]">星云智控</span>
                        {msg.route && <span>· {getRouteChineseLabel(msg.route)}</span>}
                        {msg.streaming && <span className="text-[#71717A]">· 思考中…</span>}
                      </div>

                      <div className="text-[14px] leading-[1.65] text-[#18181B]">
                        {msg.content ? (
                          <MarkdownRenderer content={msg.content} />
                        ) : msg.streaming ? (
                          <div className="py-1 text-[13.5px] text-[#A1A1AA]">正在整理数据…</div>
                        ) : null}
                      </div>

                      {msg.error && (
                        <div className="rounded-lg border border-[#FECACA] bg-[#FEF2F2] px-3.5 py-2.5 text-[13px] text-[#B91C1C]">
                          {msg.error}
                        </div>
                      )}

                      {msg.sqlResult && <SqlResultPanel sqlResult={msg.sqlResult} />}

                      {msg.sources && msg.sources.length > 0 && (
                        <RagSourcesBar sources={msg.sources} />
                      )}

                      {msg.actionDraft && (
                        <div className="pt-1">
                          <TicketCard
                            ticket={msg.actionDraft}
                            currentUser={user}
                            variant="embedded"
                            onTicketUpdated={(updated) => {
                              setMessages((prev) =>
                                prev.map((m) =>
                                  m.id === msg.id ? { ...m, actionDraft: updated } : m,
                                ),
                              );
                            }}
                            onGlobalDataMutated={onGlobalDataMutated}
                          />
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>
          </div>

          {/* 底部自然停靠输入盒（柔和渐变承接，无死板全宽硬线） */}
          <div className="shrink-0 bg-gradient-to-t from-white via-white to-white/0 px-6 pb-5 pt-2">
            {renderComposer('max-w-[780px]')}
          </div>
        </>
      )}

      {/* 右侧轻量历史会话抽屉 */}
      {historyDrawerOpen && (
        <div className="fixed inset-0 z-40 flex justify-end bg-black/15 backdrop-blur-[1px]">
          <div
            className="flex-1"
            onClick={() => setHistoryDrawerOpen(false)}
            aria-hidden="true"
          />
          <div className="flex h-full w-[310px] flex-col border-l border-[#E4E4E7] bg-white shadow-[0_12px_36px_rgba(0,0,0,0.08)]">
            <div className="flex h-[52px] shrink-0 items-center justify-between border-b border-[#F4F4F5] px-4">
              <span className="text-[14px] font-medium text-[#18181B]">历史记录</span>
              <button
                type="button"
                onClick={() => setHistoryDrawerOpen(false)}
                className="inline-flex h-[28px] w-[28px] items-center justify-center rounded-md text-[#71717A] hover:bg-[#F4F4F5] hover:text-[#18181B]"
                aria-label="关闭抽屉"
              >
                <X size={15} strokeWidth={1.7} />
              </button>
            </div>

            <div className="flex-1 overflow-y-auto p-2.5">
              {sessions.length === 0 ? (
                <div className="py-14 text-center text-[13px] text-[#A1A1AA]">暂无历史会话</div>
              ) : (
                <div className="space-y-1">
                  {sessions.map((sess) => {
                    const isActive = sess.session_id === activeSessionId;
                    return (
                      <div
                        key={sess.session_id}
                        onClick={() => void handleSelectSession(sess.session_id)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') void handleSelectSession(sess.session_id);
                        }}
                        className={`group flex cursor-pointer items-center justify-between gap-2 rounded-lg px-3 py-2.5 transition-colors ${
                          isActive
                            ? 'bg-[#F4F4F5] text-[#18181B]'
                            : 'text-[#52525B] hover:bg-[#FAFAFA] hover:text-[#18181B]'
                        }`}
                      >
                        <div className="min-w-0 flex-1">
                          <div className="flex items-center gap-2">
                            <MessageSquare
                              size={13}
                              strokeWidth={1.6}
                              className="shrink-0 text-[#A1A1AA]"
                            />
                            <span className="truncate text-[13px] font-medium">
                              {sess.title || '新对话'}
                            </span>
                          </div>
                          <div className="mt-0.5 pl-5 text-[11.5px] text-[#A1A1AA] tabular-nums">
                            {formatShortDateTime(sess.updated_at)} · {sess.message_count} 条
                          </div>
                        </div>

                        <button
                          type="button"
                          onClick={(e) => void handleDeleteSession(e, sess.session_id)}
                          disabled={deletingSessionId === sess.session_id}
                          title="删除"
                          aria-label="删除会话"
                          className="inline-flex h-[24px] w-[24px] shrink-0 items-center justify-center rounded text-[#A1A1AA] opacity-0 transition-opacity hover:bg-[#FEF2F2] hover:text-[#DC2626] group-hover:opacity-100"
                        >
                          <Trash2 size={13} strokeWidth={1.65} />
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
