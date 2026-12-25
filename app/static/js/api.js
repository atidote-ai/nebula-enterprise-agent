/**
 * 星云智控 V1.0 前端统一 API 通信模块（零外部依赖 ES Module）。
 *
 * 职责：
 * 1. 维护本地 JWT Bearer Token（全面废除可伪造的旧角色调试请求头）；
 * 2. 所有受保护接口（含 SSE 流式对话与文件导出）统一自动注入 Authorization: Bearer <token>；
 * 3. 任意受保护接口返回 HTTP 401 时自动清理本地 Token 并回调登录态重置逻辑；
 * 4. 封装身份认证、门户概览、多轮会话、表结构与导出、审批流、知识库及审计监控接口。
 */

const TOKEN_STORAGE_KEY = "nebula_access_token";

/** 结构化接口异常，保留 HTTP 状态码便于权限与防超卖校验提示 */
export class ApiError extends Error {
  constructor(message, status = 500, detail = null) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

let accessToken = (() => {
  try {
    return (localStorage.getItem(TOKEN_STORAGE_KEY) || "").trim();
  } catch {
    return "";
  }
})();

let unauthorizedHandler = null;

/** 注册全局 401 未认证回调（由主控制器绑定，自动清屏并跳转登录页） */
export function setUnauthorizedHandler(handler) {
  unauthorizedHandler = typeof handler === "function" ? handler : null;
}

/** 读取当前本地持有的 JWT 访问令牌 */
export function getAccessToken() {
  return accessToken;
}

/** 保存 JWT 访问令牌到内存与 localStorage */
export function setAccessToken(token) {
  accessToken = String(token || "").trim();
  try {
    if (accessToken) {
      localStorage.setItem(TOKEN_STORAGE_KEY, accessToken);
    } else {
      localStorage.removeItem(TOKEN_STORAGE_KEY);
    }
  } catch {
    // 忽略隐私模式存储限制
  }
  return accessToken;
}

/** 清理本地保存的 JWT 访问令牌 */
export function clearAccessToken() {
  accessToken = "";
  try {
    localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // ignore
  }
}

/** 触发全局 401 登出拦截 */
function notifyUnauthorized(reason) {
  clearAccessToken();
  if (unauthorizedHandler) {
    unauthorizedHandler(reason);
  }
}

/** 构造统一携带 Authorization: Bearer <token> 的请求头 */
function buildHeaders(extra = {}, includeJsonContentType = false, attachAuth = true) {
  const headers = { ...extra };
  if (attachAuth && accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  if (includeJsonContentType) {
    headers["Content-Type"] = "application/json";
  }
  return headers;
}

/** 通用 JSON 请求封装（内置 401 自动清理与登录态回退） */
async function requestJson(url, options = {}, { attachAuth = true, handle401 = true } = {}) {
  const hasJsonBody = options.body !== undefined && !(options.body instanceof FormData);
  const response = await fetch(url, {
    ...options,
    headers: buildHeaders(options.headers || {}, hasJsonBody, attachAuth),
  });

  let payload = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
  } else {
    const text = await response.text();
    payload = text ? { detail: text } : null;
  }

  if (!response.ok) {
    const detailMsg =
      (payload && (payload.detail || payload.message || payload.error)) ||
      `请求失败 (HTTP ${response.status})`;
    const normalizedMsg = typeof detailMsg === "string" ? detailMsg : JSON.stringify(detailMsg);

    if (response.status === 401 && handle401) {
      notifyUnauthorized(normalizedMsg);
    }
    throw new ApiError(normalizedMsg, response.status, payload);
  }
  return payload;
}

/* ==================== 身份认证接口 ==================== */

export async function loginWithPassword(username, password) {
  return requestJson(
    "/api/v1/auth/login",
    {
      method: "POST",
      body: JSON.stringify({
        username: String(username || "").trim(),
        password: String(password || ""),
      }),
    },
    { attachAuth: false, handle401: false }
  );
}

export async function fetchCurrentUser() {
  return requestJson("/api/v1/auth/me", {}, { attachAuth: true, handle401: false });
}

export async function logoutAccount() {
  if (!accessToken) {
    return { logged_out: true };
  }
  return requestJson(
    "/api/v1/auth/logout",
    { method: "POST" },
    { attachAuth: true, handle401: false }
  );
}

/* ==================== 基础探活、门户与角色元数据 ==================== */

export async function fetchHealth() {
  return requestJson("/health", {}, { attachAuth: false, handle401: false });
}

export async function fetchPortalOverview() {
  return requestJson("/api/v1/portal/overview");
}

export async function fetchRbacRoles() {
  return requestJson("/api/v1/rbac/roles");
}

/* ==================== 会话历史与 SSE 流式对话 ==================== */

export async function fetchChatSessions() {
  return requestJson("/api/v1/chat/sessions");
}

export async function fetchChatHistory(sessionId) {
  return requestJson(`/api/v1/chat/history/${encodeURIComponent(sessionId)}`);
}

export async function deleteChatSession(sessionId) {
  return requestJson(`/api/v1/chat/sessions/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

export async function clearChatHistory(sessionId) {
  return requestJson(`/api/v1/chat/history/${encodeURIComponent(sessionId)}`, {
    method: "DELETE",
  });
}

/**
 * 发起 SSE 多轮流式问答（POST /api/v1/chat/stream），携带 Bearer Token 并逐帧回调结构化元事件。
 */
export async function streamChatMessage({
  sessionId,
  message,
  chatMode = "auto",
  retrievalMode = "hybrid",
  signal,
  onEvent,
}) {
  const response = await fetch("/api/v1/chat/stream", {
    method: "POST",
    headers: buildHeaders({ Accept: "text/event-stream" }, true, true),
    body: JSON.stringify({
      session_id: sessionId,
      message,
      chat_mode: chatMode,
      retrieval_mode: retrievalMode,
    }),
    signal,
  });

  if (!response.ok) {
    let errMsg = `对话服务响应异常 (HTTP ${response.status})`;
    try {
      const errJson = await response.json();
      if (errJson && errJson.detail) {
        errMsg = typeof errJson.detail === "string" ? errJson.detail : JSON.stringify(errJson.detail);
      }
    } catch {
      // 保留默认状态错误描述
    }
    if (response.status === 401) {
      notifyUnauthorized(errMsg);
    }
    throw new ApiError(errMsg, response.status);
  }

  if (!response.body) {
    throw new ApiError("浏览器未返回可读流式响应体", 500);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";

  const processLine = (rawLine) => {
    const line = rawLine.trim();
    if (!line || !line.startsWith("data:")) {
      return false;
    }
    const dataStr = line.slice(5).trim();
    if (!dataStr) {
      return false;
    }
    if (dataStr === "[DONE]") {
      onEvent({ done: true });
      return true;
    }
    try {
      const parsed = JSON.parse(dataStr);
      onEvent(parsed);
    } catch {
      // 忽略残缺或非 JSON 注释帧
    }
    return false;
  };

  while (true) {
    const { value, done } = await reader.read();
    if (done) {
      buffer += decoder.decode();
      break;
    }
    buffer += decoder.decode(value, { stream: true });
    const lines = buffer.split("\n");
    buffer = lines.pop() || "";
    for (const line of lines) {
      const finished = processLine(line);
      if (finished) {
        return;
      }
    }
  }

  if (buffer.trim()) {
    processLine(buffer);
  }
}

/* ==================== 业务表结构与文件导出 ==================== */

export async function fetchSqlSchema() {
  return requestJson("/api/v1/sql/schema");
}

/** 从 Content-Disposition 响应头解析服务端生成的中文安全文件名 */
function extractDownloadFilename(disposition, fallbackName) {
  if (!disposition) {
    return fallbackName;
  }
  const utf8Match = disposition.match(/filename\*=UTF-8''([^;\r\n]+)/i);
  if (utf8Match && utf8Match[1]) {
    try {
      return decodeURIComponent(utf8Match[1].trim());
    } catch {
      return utf8Match[1].trim();
    }
  }
  const plainMatch = disposition.match(/filename="?([^";\r\n]+)"?/i);
  if (plainMatch && plainMatch[1]) {
    return plainMatch[1].trim();
  }
  return fallbackName;
}

/** 调用 POST /api/v1/sql/export（携带 Bearer Token）导出 .xlsx 或 .csv 并触发浏览器下载 */
export async function exportSqlResultFile({ title = "业务数据查询结果", columns = [], rows = [], format = "xlsx" }) {
  const cleanFmt = format === "csv" ? "csv" : "xlsx";
  const response = await fetch("/api/v1/sql/export", {
    method: "POST",
    headers: buildHeaders({}, true, true),
    body: JSON.stringify({
      title,
      columns,
      rows,
      format: cleanFmt,
    }),
  });

  if (!response.ok) {
    let detail = `导出文件失败 (HTTP ${response.status})`;
    try {
      const data = await response.json();
      if (data && data.detail) detail = data.detail;
    } catch {
      // ignore
    }
    if (response.status === 401) {
      notifyUnauthorized(detail);
    }
    throw new ApiError(detail, response.status);
  }

  const blob = await response.blob();
  const fallback = `${title}.${cleanFmt}`;
  const filename = extractDownloadFilename(response.headers.get("Content-Disposition"), fallback);

  const objectUrl = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = objectUrl;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
  return filename;
}

/* ==================== 受控审批工单接口 ==================== */

export async function fetchWorkflowTickets({ status = "", ticketType = "", limit = 50, offset = 0 } = {}) {
  const params = new URLSearchParams();
  params.set("limit", String(limit));
  params.set("offset", String(offset));
  if (status) params.set("status", status);
  if (ticketType) params.set("ticket_type", ticketType);
  return requestJson(`/api/v1/workflows/tickets?${params.toString()}`);
}

export async function fetchWorkflowTicketDetail(ticketNo) {
  return requestJson(`/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}`);
}

export async function confirmWorkflowTicket(ticketNo) {
  return requestJson(`/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}/confirm`, {
    method: "POST",
  });
}

export async function cancelWorkflowTicket(ticketNo) {
  return requestJson(`/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}/cancel`, {
    method: "POST",
  });
}

export async function reviewWorkflowTicket(ticketNo, { decision, comment = "" }) {
  return requestJson(`/api/v1/workflows/tickets/${encodeURIComponent(ticketNo)}/review`, {
    method: "POST",
    body: JSON.stringify({
      decision,
      comment: comment ? comment.trim() : null,
    }),
  });
}

/* ==================== 企业知识库管理接口 ==================== */

export async function fetchKnowledgeDocuments() {
  return requestJson("/api/v1/knowledge/documents");
}

export async function fetchKnowledgeUploadedFiles() {
  return requestJson("/api/v1/knowledge/files");
}

export async function uploadKnowledgeDocument(file) {
  const formData = new FormData();
  formData.append("file", file);
  return requestJson("/api/v1/knowledge/upload", {
    method: "POST",
    body: formData,
  });
}

export async function deleteKnowledgeDocument(docId) {
  return requestJson(`/api/v1/knowledge/documents/${encodeURIComponent(docId)}`, {
    method: "DELETE",
  });
}

/* ==================== 全链路审计与监控看板（仅系统管理员） ==================== */

export async function fetchAuditMetrics() {
  return requestJson("/api/v1/audit/metrics");
}

export async function fetchAuditLogs({
  limit = 15,
  offset = 0,
  userRole = "",
  route = "",
  isBlocked = "",
} = {}) {
  const params = new URLSearchParams();
  params.set("limit", String(limit));
  params.set("offset", String(offset));
  if (userRole) params.set("user_role", userRole);
  if (route) params.set("route", route);
  if (isBlocked === "true" || isBlocked === "false") {
    params.set("is_blocked", isBlocked);
  }
  return requestJson(`/api/v1/audit/logs?${params.toString()}`);
}
