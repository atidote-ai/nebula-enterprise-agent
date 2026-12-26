import type {
  AuditLogListResponse,
  AuditMetricsResponse,
  AuthUserInfo,
  ChatHistoryResponse,
  ChatMode,
  ChatSessionListResponse,
  ChatStreamEvent,
  DeleteDocumentResponse,
  DocumentUploadResponse,
  FinanceSummaryResponse,
  IndexedDocumentListResponse,
  LoginResponse,
  LogoutResponse,
  PortalOverviewResponse,
  UploadedFileListResponse,
  WorkflowDraftUpdatePayload,
  WorkflowTicketItem,
  WorkflowTicketListResponse,
} from '../types/api';

const TOKEN_STORAGE_KEY = 'nebula_v2_access_token';

export class ApiError extends Error {
  status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
  }
}

type UnauthorizedHandler = () => void;

let unauthorizedHandler: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

export function getStoredToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // 忽略受限隐私模式存储异常
  }
}

export function clearStoredToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // 忽略受限隐私模式存储异常
  }
}

function handleUnauthorizedIfNeeded(skipAuthRedirect: boolean): void {
  if (!skipAuthRedirect) {
    clearStoredToken();
    if (unauthorizedHandler) {
      unauthorizedHandler();
    }
  }
}

async function parseErrorDetail(response: Response): Promise<string> {
  try {
    const errPayload = (await response.json()) as { detail?: unknown; message?: unknown };
    if (typeof errPayload?.detail === 'string') {
      return errPayload.detail;
    }
    if (typeof errPayload?.message === 'string') {
      return errPayload.message;
    }
  } catch {
    // 非 JSON 错误体
  }
  return '';
}

async function requestJson<T>(
  path: string,
  options: RequestInit & { skipAuthRedirect?: boolean; tokenOverride?: string | null } = {},
): Promise<T> {
  const { skipAuthRedirect = false, tokenOverride, headers, ...rest } = options;
  const activeToken = tokenOverride !== undefined ? tokenOverride : getStoredToken();

  const reqHeaders: Record<string, string> = {
    Accept: 'application/json',
    ...(headers as Record<string, string> | undefined),
  };

  const isFormData = typeof FormData !== 'undefined' && rest.body instanceof FormData;
  if (rest.body && !isFormData && !reqHeaders['Content-Type']) {
    reqHeaders['Content-Type'] = 'application/json';
  }

  if (activeToken) {
    reqHeaders.Authorization = `Bearer ${activeToken}`;
  }

  const response = await fetch(path, {
    ...rest,
    headers: reqHeaders,
    cache: 'no-store',
  });

  if (!response.ok) {
    const detailMessage = await parseErrorDetail(response);

    if (response.status === 401) {
      handleUnauthorizedIfNeeded(skipAuthRedirect);
      throw new ApiError(401, detailMessage || '登录状态已失效，请重新登录');
    }

    if (response.status === 403) {
      throw new ApiError(403, detailMessage || '当前身份无权执行该操作');
    }

    throw new ApiError(
      response.status,
      detailMessage || '服务请求暂时未能完成，请稍后重试',
    );
  }

  return (await response.json()) as T;
}

// ============================================================================
// 一、身份认证与第一阶段接口
// ============================================================================

export async function loginApi(username: string, password: string): Promise<LoginResponse> {
  return requestJson<LoginResponse>('/api/v1/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
    skipAuthRedirect: true,
    tokenOverride: null,
  });
}

export async function fetchMeApi(token?: string): Promise<AuthUserInfo> {
  return requestJson<AuthUserInfo>('/api/v1/auth/me', {
    method: 'GET',
    ...(token ? { tokenOverride: token } : {}),
  });
}

export async function logoutApi(token: string | null): Promise<LogoutResponse | null> {
  if (!token) {
    return null;
  }
  try {
    return await requestJson<LogoutResponse>('/api/v1/auth/logout', {
      method: 'POST',
      tokenOverride: token,
      skipAuthRedirect: true,
    });
  } catch {
    return null;
  }
}

export async function fetchPortalOverviewApi(): Promise<PortalOverviewResponse> {
  return requestJson<PortalOverviewResponse>('/api/v1/portal/overview', {
    method: 'GET',
  });
}

export async function fetchFinanceSummaryApi(): Promise<FinanceSummaryResponse> {
  return requestJson<FinanceSummaryResponse>('/api/v1/finance/summary', {
    method: 'GET',
  });
}

// ============================================================================
// 二、受控审批流接口（含 PATCH 草稿受控修改）
// ============================================================================

export async function fetchWorkflowTicketsApi(params?: {
  status?: string;
  ticketType?: string;
  limit?: number;
  offset?: number;
}): Promise<WorkflowTicketListResponse> {
  const qs = new URLSearchParams();
  if (params?.status) qs.set('status', params.status);
  if (params?.ticketType) qs.set('ticket_type', params.ticketType);
  if (params?.limit) qs.set('limit', String(params.limit));
  if (typeof params?.offset === 'number') qs.set('offset', String(params.offset));
  const query = qs.toString();
  return requestJson<WorkflowTicketListResponse>(
    `/api/v1/workflows/tickets${query ? `?${query}` : ''}`,
    { method: 'GET' },
  );
}

export async function fetchWorkflowTicketDetailApi(ticketNo: string): Promise<WorkflowTicketItem> {
  return requestJson<WorkflowTicketItem>(
    `/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}`,
    { method: 'GET' },
  );
}

export async function updateWorkflowDraftApi(
  ticketNo: string,
  payload: WorkflowDraftUpdatePayload,
): Promise<WorkflowTicketItem> {
  return requestJson<WorkflowTicketItem>(
    `/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}`,
    {
      method: 'PATCH',
      body: JSON.stringify(payload),
    },
  );
}

export async function confirmWorkflowTicketApi(ticketNo: string): Promise<WorkflowTicketItem> {
  return requestJson<WorkflowTicketItem>(
    `/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}/confirm`,
    { method: 'POST' },
  );
}

export async function cancelWorkflowTicketApi(ticketNo: string): Promise<WorkflowTicketItem> {
  return requestJson<WorkflowTicketItem>(
    `/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}/cancel`,
    { method: 'POST' },
  );
}

export async function reviewWorkflowTicketApi(
  ticketNo: string,
  decision: 'approve' | 'reject',
  comment?: string,
): Promise<WorkflowTicketItem> {
  return requestJson<WorkflowTicketItem>(
    `/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}/review`,
    {
      method: 'POST',
      body: JSON.stringify({
        decision,
        comment: comment?.trim() || undefined,
      }),
    },
  );
}

// ============================================================================
// 三、智能助手多轮会话、SSE 流式对话与问数表格导出
// ============================================================================

export async function fetchChatSessionsApi(): Promise<ChatSessionListResponse> {
  return requestJson<ChatSessionListResponse>('/api/v1/chat/sessions', {
    method: 'GET',
  });
}

export async function fetchChatHistoryApi(sessionId: string): Promise<ChatHistoryResponse> {
  return requestJson<ChatHistoryResponse>(
    `/api/v1/chat/history/${encodeURIComponent(sessionId)}`,
    { method: 'GET' },
  );
}

export async function deleteChatSessionApi(sessionId: string): Promise<{ deleted: boolean }> {
  return requestJson<{ deleted: boolean }>(
    `/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`,
    { method: 'DELETE' },
  );
}

export async function streamChatApi(params: {
  sessionId: string;
  message: string;
  chatMode: ChatMode;
  signal?: AbortSignal;
  onEvent: (event: ChatStreamEvent) => void;
}): Promise<void> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: 'text/event-stream',
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const response = await fetch('/api/v1/chat/stream', {
    method: 'POST',
    headers,
    body: JSON.stringify({
      session_id: params.sessionId,
      message: params.message,
      chat_mode: params.chatMode,
    }),
    signal: params.signal,
    cache: 'no-store',
  });

  if (!response.ok) {
    const detailMessage = await parseErrorDetail(response);
    if (response.status === 401) {
      handleUnauthorizedIfNeeded(false);
      throw new ApiError(401, detailMessage || '登录状态已失效，请重新登录');
    }
    throw new ApiError(
      response.status,
      detailMessage || '智能助手暂时无法响应，请稍后重试',
    );
  }

  if (!response.body) {
    throw new ApiError(500, '未能建立流式数据通道');
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder('utf-8');
  let buffer = '';

  while (true) {
    const { done, value } = await reader.read();
    if (done) {
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split(/\r?\n/);
    buffer = lines.pop() ?? '';

    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line.startsWith('data:')) {
        continue;
      }
      const dataStr = line.slice(5).trim();
      if (!dataStr || dataStr === '[DONE]') {
        continue;
      }
      try {
        const parsed = JSON.parse(dataStr) as ChatStreamEvent;
        params.onEvent(parsed);
      } catch {
        // 忽略非 JSON 帧
      }
    }
  }
}

export async function exportSqlTableApi(params: {
  title: string;
  sql?: string | null;
  columns: string[];
  rows: Record<string, unknown>[];
  format?: 'xlsx' | 'csv';
}): Promise<void> {
  const token = getStoredToken();
  const headers: Record<string, string> = {
    'Content-Type': 'application/json',
    Accept: '*/*',
  };
  if (token) {
    headers.Authorization = `Bearer ${token}`;
  }

  const response = await fetch('/api/v1/sql/export', {
    method: 'POST',
    headers,
    body: JSON.stringify({
      title: params.title,
      sql: params.sql || undefined,
      columns: params.columns,
      rows: params.rows,
      format: params.format || 'xlsx',
    }),
    cache: 'no-store',
  });

  if (!response.ok) {
    const detailMessage = await parseErrorDetail(response);
    if (response.status === 401) {
      handleUnauthorizedIfNeeded(false);
      throw new ApiError(401, detailMessage || '登录状态已失效，请重新登录');
    }
    throw new ApiError(response.status, detailMessage || '导出表格失败，请稍后重试');
  }

  const blob = await response.blob();
  const disposition = response.headers.get('Content-Disposition') || '';
  let filename = `${params.title || '业务查询结果'}.${params.format || 'xlsx'}`;
  const utf8Match = disposition.match(/filename\*=UTF-8''([^;]+)/i);
  if (utf8Match && utf8Match[1]) {
    try {
      filename = decodeURIComponent(utf8Match[1]);
    } catch {
      // 回退默认文件名
    }
  } else {
    const plainMatch = disposition.match(/filename="?([^"]+)"?/i);
    if (plainMatch && plainMatch[1]) {
      filename = plainMatch[1];
    }
  }

  const blobUrl = window.URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = blobUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  document.body.removeChild(link);
  window.setTimeout(() => window.URL.revokeObjectURL(blobUrl), 1000);
}

// ============================================================================
// 四、企业知识库接口
// ============================================================================

export async function fetchKnowledgeDocumentsApi(): Promise<IndexedDocumentListResponse> {
  return requestJson<IndexedDocumentListResponse>('/api/v1/knowledge/documents', {
    method: 'GET',
  });
}

export async function fetchKnowledgeFilesApi(): Promise<UploadedFileListResponse> {
  return requestJson<UploadedFileListResponse>('/api/v1/knowledge/files', {
    method: 'GET',
  });
}

export async function uploadKnowledgeDocumentApi(file: File): Promise<DocumentUploadResponse> {
  const formData = new FormData();
  formData.append('file', file);
  return requestJson<DocumentUploadResponse>('/api/v1/knowledge/upload', {
    method: 'POST',
    body: formData,
  });
}

export async function deleteKnowledgeDocumentApi(docId: string): Promise<DeleteDocumentResponse> {
  return requestJson<DeleteDocumentResponse>(
    `/api/v1/knowledge/documents/${encodeURIComponent(docId)}`,
    { method: 'DELETE' },
  );
}

// ============================================================================
// 五、审计监控接口（仅系统管理员）
// ============================================================================

export async function fetchAuditMetricsApi(): Promise<AuditMetricsResponse> {
  return requestJson<AuditMetricsResponse>('/api/v1/audit/metrics', {
    method: 'GET',
  });
}

export async function fetchAuditLogsApi(params?: {
  limit?: number;
  offset?: number;
  userRole?: string;
  route?: string;
  isBlocked?: boolean;
}): Promise<AuditLogListResponse> {
  const qs = new URLSearchParams();
  if (params?.limit) qs.set('limit', String(params.limit));
  if (typeof params?.offset === 'number') qs.set('offset', String(params.offset));
  if (params?.userRole) qs.set('user_role', params.userRole);
  if (params?.route) qs.set('route', params.route);
  if (typeof params?.isBlocked === 'boolean') {
    qs.set('is_blocked', params.isBlocked ? 'true' : 'false');
  }
  const query = qs.toString();
  return requestJson<AuditLogListResponse>(
    `/api/v1/audit/logs${query ? `?${query}` : ''}`,
    { method: 'GET' },
  );
}
