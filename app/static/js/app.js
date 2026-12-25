/**
 * 星云智控 V1.0 前端主控制器（真实 JWT 登录鉴权 + 三角色进销存闭环 + 账号级会话零残留清屏）。
 *
 * 核心职责：
 * 1. 真实账号登录门户（/api/v1/auth/login / /me / /logout），全站 Bearer Token 鉴权与 401 自动登出清屏；
 * 2. 彻底清理旧版角色下拉与外勤补卡，按 admin / buyer / sales 三角色精准控制门户、审批、知识库与审计视图；
 * 3. 企业门户按角色差异化展示顶部告警条、核心硬件库存卡与各地区紧俏需求速览卡；
 * 4. 审批中心与对话流共用三类结构化审批卡片（采购补货 / 销售配货 / 员工请假），
 *    管理员批准后以柔和翡翠绿提示条实时回显库存/需求/订单真实事务变更，并静默刷新门户库存与告警条；
 * 5. AI 智控支持一体式防遮挡输入盒、中文化业务表格与 SVG 图表、RAG 同文档去重聚合参考条。
 */

import {
  getAccessToken,
  setAccessToken,
  clearAccessToken,
  setUnauthorizedHandler,
  loginWithPassword,
  fetchCurrentUser,
  logoutAccount,
  fetchHealth,
  fetchPortalOverview,
  fetchChatSessions,
  fetchChatHistory,
  deleteChatSession,
  streamChatMessage,
  fetchSqlSchema,
  exportSqlResultFile,
  fetchWorkflowTickets,
  confirmWorkflowTicket,
  cancelWorkflowTicket,
  reviewWorkflowTicket,
  fetchKnowledgeDocuments,
  fetchKnowledgeUploadedFiles,
  uploadKnowledgeDocument,
  deleteKnowledgeDocument,
  fetchAuditMetrics,
  fetchAuditLogs,
} from "./api.js";

import {
  analyzeSqlChartModel,
  buildLocalizedColumns,
  translateColumnName,
  translateCellValue,
  renderSqlChart,
  exportSvgToPng,
} from "./charts.js";

/* ==================== 常量与全局状态 ==================== */

const THEME_STORAGE_KEY = "nebula_theme";
const SUPPORTED_UPLOAD_EXTS = [".pdf", ".docx", ".xlsx", ".md", ".txt"];
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

const ROLE_META_MAP = {
  admin: {
    role: "admin",
    display_name: "系统管理员",
    short_scope: "全公司业务只读 · 审批与管理",
    data_scope: "可查阅全公司部门、商品库存、地区需求与销售订单，负责工单终审、知识库管理与安全审计",
  },
  buyer: {
    role: "buyer",
    display_name: "采购专员",
    short_scope: "商品与库存台账",
    data_scope: "仅可查阅商品与库存台账，可发起采购补货申请与员工请假申请",
  },
  sales: {
    role: "sales",
    display_name: "销售专员",
    short_scope: "库存、各地区需求与销售订单",
    data_scope: "可查阅商品库存、各地区商品需求、部门与销售订单，可发起销售配货申请与员工请假申请",
  },
};

const ROUTE_LABELS = {
  chat: "通用对话",
  rag: "制度检索",
  sql: "业务问数",
  hybrid: "跨界协同",
  action: "审批草稿",
};

const AUDIT_ROUTE_LABELS = {
  chat: "通用对话",
  rag: "制度检索",
  sql: "业务问数",
  hybrid: "跨界协同",
  action: "业务审批",
};

const SQL_STATUS_LABELS = {
  success: "执行成功",
  rejected: "安全拦截",
  error: "执行异常",
  none: "未涉及查库",
};

const TABLE_NAME_CN_MAP = {
  departments: "企业部门信息表",
  products: "商品与库存台账表",
  regional_demands: "各地区商品需求台账表",
  sales_orders: "销售订单明细表",
};

const TICKET_TYPE_LABELS = {
  restock: "采购补货",
  sales_allocation: "销售配货",
  leave: "员工请假",
};

const TICKET_STATUS_LABELS = {
  draft: "待本人确认",
  pending_approval: "待审批",
  approved: "已批准",
  rejected: "已驳回",
  cancelled: "已撤销",
};

const TICKET_STATUS_DOT_CLASS = {
  draft: "is-warn",
  pending_approval: "is-accent",
  approved: "is-ok",
  rejected: "is-low",
  cancelled: "is-muted",
};

const PRIORITY_LABELS = {
  high: { text: "高优先", cls: "is-low" },
  medium: { text: "中优先", cls: "is-warn" },
  low: { text: "低优先", cls: "is-muted" },
};

const DEMAND_STATUS_LABELS = {
  open: "待配货",
  partial: "部分配货",
  fulfilled: "已满足",
};

const state = {
  authenticated: false,
  currentUser: null,
  activeView: "portal",
  theme: "light",
  alertDismissed: false,
  portalOverview: null,
  workflowCounts: { draft: 0, pending: 0 },
  knowledgeDocs: [],
  knowledgeFilesMap: new Map(),
  chatMode: "auto",
  currentSessionId: null,
  isStreaming: false,
  abortController: null,
  activeCharts: new Set(),
  workflowFilterStatus: "",
  workflowFilterType: "",
  auditLimit: 15,
  auditOffset: 0,
  auditTotal: 0,
};

/* ==================== 安全转义、纯中文化清洗与防 XSS Markdown ==================== */

function escapeHtml(raw) {
  return String(raw ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

/** 清理后端描述中可能夹带的底层英文表名、角色括号与技术术语，保持界面 100% 纯净中文 */
function formatPureChineseText(rawText) {
  return String(rawText ?? "")
    .replace(/[（(]\s*(?:admin|buyer|sales)\s*[)）]/gi, "")
    .replace(/[（(]\s*(?:departments|products|regional_demands|sales_orders)(?:\s*\/\s*(?:departments|products|regional_demands|sales_orders))*\s*[)）]/gi, "")
    .replace(/\b(?:RBAC|HITL)\b\s*/gi, "")
    .replace(/\bSLA\b/g, "交付时效")
    .replace(/\bSKU\b/g, "商品编码")
    .replace(/\btokens?\b/gi, "词元")
    .trim();
}

function getRoleDisplayName(roleCode) {
  return (ROLE_META_MAP[roleCode] && ROLE_META_MAP[roleCode].display_name) || "企业员工";
}

function getCurrentRoleCode() {
  return (state.currentUser && state.currentUser.role) || "";
}

function getCurrentPermissions() {
  return (state.currentUser && state.currentUser.permissions) || {};
}

function formatMoney(val) {
  const num = Number(val || 0);
  if (!Number.isFinite(num)) return "0.00";
  return num.toLocaleString("zh-CN", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
}

function formatInt(val) {
  const num = Number(val || 0);
  if (!Number.isFinite(num)) return "0";
  return Math.round(num).toLocaleString("zh-CN");
}

function formatShortTime(raw) {
  if (!raw) return "--";
  const str = String(raw).replace("T", " ");
  return str.length > 19 ? str.slice(0, 19) : str;
}

function generateSessionId() {
  const rand = Math.random().toString(36).slice(2, 8);
  const ts = Date.now().toString(36).slice(-5);
  const prefix = (state.currentUser && state.currentUser.username) || "user";
  return `nebula-${prefix}-${ts}-${rand}`;
}

function ensureSessionId() {
  if (!state.currentSessionId) {
    state.currentSessionId = generateSessionId();
  }
  return state.currentSessionId;
}

/** 行内 Markdown 安全转换（入参须已经过 escapeHtml 转义） */
function renderInlineSafeMarkdown(escapedText) {
  return escapedText
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
}

/** 严格防 XSS 的轻量级 Markdown + GFM 表格渲染器 */
function renderSafeMarkdown(rawMarkdown) {
  const source = String(rawMarkdown ?? "");
  if (!source.trim()) return "";

  const codeBlocks = [];
  const withoutFences = source.replace(/```([a-zA-Z0-9_-]*)\r?\n([\s\S]*?)```/g, (_, lang, code) => {
    const idx = codeBlocks.length;
    const safeLang = escapeHtml(lang || "");
    const safeCode = escapeHtml(code.replace(/\n$/, ""));
    codeBlocks.push(`<pre data-lang="${safeLang}"><code>${safeCode}</code></pre>`);
    return `\n@@NEBULA_CODE_${idx}@@\n`;
  });

  const escaped = escapeHtml(withoutFences);
  const lines = escaped.split(/\r?\n/);
  const htmlParts = [];

  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    const trimmed = line.trim();

    if (!trimmed) {
      i += 1;
      continue;
    }

    const codeMatch = trimmed.match(/^@@NEBULA_CODE_(\d+)@@$/);
    if (codeMatch) {
      htmlParts.push(codeBlocks[Number(codeMatch[1])] || "");
      i += 1;
      continue;
    }

    const headingMatch = trimmed.match(/^(#{1,4})\s+(.+)$/);
    if (headingMatch) {
      const level = headingMatch[1].length;
      htmlParts.push(`<h${level}>${renderInlineSafeMarkdown(headingMatch[2])}</h${level}>`);
      i += 1;
      continue;
    }

    if (
      trimmed.includes("|") &&
      i + 1 < lines.length &&
      /^\s*\|?[\s:-]+\|[\s|:-]*$/.test(lines[i + 1])
    ) {
      const parseCells = (rowStr) =>
        rowStr
          .trim()
          .replace(/^\|/, "")
          .replace(/\|$/, "")
          .split("|")
          .map((c) => renderInlineSafeMarkdown(c.trim()));

      const headers = parseCells(trimmed);
      i += 2;
      const bodyRows = [];
      while (i < lines.length && lines[i].trim().includes("|")) {
        bodyRows.push(parseCells(lines[i]));
        i += 1;
      }

      const thHtml = headers.map((h) => `<th>${h}</th>`).join("");
      const tbHtml = bodyRows
        .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
        .join("");
      htmlParts.push(
        `<div class="table-responsive"><table class="clean-table"><thead><tr>${thHtml}</tr></thead><tbody>${tbHtml}</tbody></table></div>`
      );
      continue;
    }

    if (trimmed.startsWith("&gt;")) {
      const quoteLines = [];
      while (i < lines.length && lines[i].trim().startsWith("&gt;")) {
        quoteLines.push(renderInlineSafeMarkdown(lines[i].trim().replace(/^&gt;\s?/, "")));
        i += 1;
      }
      htmlParts.push(`<blockquote>${quoteLines.join("<br/>")}</blockquote>`);
      continue;
    }

    if (/^[-*]\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^[-*]\s+/.test(lines[i].trim())) {
        items.push(`<li>${renderInlineSafeMarkdown(lines[i].trim().replace(/^[-*]\s+/, ""))}</li>`);
        i += 1;
      }
      htmlParts.push(`<ul>${items.join("")}</ul>`);
      continue;
    }

    if (/^\d+\.\s+/.test(trimmed)) {
      const items = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(`<li>${renderInlineSafeMarkdown(lines[i].trim().replace(/^\d+\.\s+/, ""))}</li>`);
        i += 1;
      }
      htmlParts.push(`<ol>${items.join("")}</ol>`);
      continue;
    }

    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !/^(#{1,4}\s+|[-*]\s+|\d+\.\s+|&gt;|@@NEBULA_CODE_\d+@@)/.test(lines[i].trim())
    ) {
      paraLines.push(renderInlineSafeMarkdown(lines[i].trim()));
      i += 1;
    }
    if (paraLines.length > 0) {
      htmlParts.push(`<p>${paraLines.join("<br/>")}</p>`);
    }
  }

  return htmlParts.join("");
}

/** 单遍词法高亮只读查询语句 */
function highlightSafeSql(rawSql) {
  const sql = String(rawSql ?? "");
  const tokenRe =
    /('(?:''|\\'|[^'])*')|\b(\d+(?:\.\d+)?)\b|\b(SELECT|FROM|WHERE|JOIN|LEFT|RIGHT|INNER|OUTER|ON|GROUP|BY|ORDER|HAVING|LIMIT|OFFSET|AS|AND|OR|NOT|IN|IS|NULL|COUNT|SUM|AVG|MIN|MAX|ROUND|COALESCE|CASE|WHEN|THEN|ELSE|END|ASC|DESC|DISTINCT|WITH|UNION|ALL|FIELD)\b/gi;

  let result = "";
  let lastIdx = 0;
  let match;
  while ((match = tokenRe.exec(sql)) !== null) {
    if (match.index > lastIdx) {
      result += escapeHtml(sql.slice(lastIdx, match.index));
    }
    if (match[1]) {
      result += `<span class="sql-str">${escapeHtml(match[1])}</span>`;
    } else if (match[2]) {
      result += `<span class="sql-num">${escapeHtml(match[2])}</span>`;
    } else if (match[3]) {
      result += `<span class="sql-kw">${escapeHtml(match[3].toUpperCase())}</span>`;
    }
    lastIdx = tokenRe.lastIndex;
  }
  if (lastIdx < sql.length) {
    result += escapeHtml(sql.slice(lastIdx));
  }
  return result;
}

/* ==================== 吐司、剪贴板与自定义轻量下拉组件 ==================== */

function showToast(message, durationMs = 2800) {
  const stack = document.getElementById("toast-stack");
  if (!stack) return;
  const item = document.createElement("div");
  item.className = "toast-item";
  item.textContent = message;
  stack.appendChild(item);
  setTimeout(() => {
    item.remove();
  }, durationMs);
}

async function copyTextToClipboard(text, okMsg = "已复制到剪贴板") {
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
    } else {
      const area = document.createElement("textarea");
      area.value = text;
      area.style.position = "fixed";
      area.style.opacity = "0";
      document.body.appendChild(area);
      area.select();
      document.execCommand("copy");
      area.remove();
    }
    showToast(okMsg);
  } catch {
    showToast("复制失败，请手动选中文本复制");
  }
}

/** 初始化自定义轻量下拉菜单（替代原生 select） */
function bindCustomDropdown(dropdownEl, onChange) {
  if (!dropdownEl) return;
  const triggerBtn = dropdownEl.querySelector(".custom-dropdown-btn");
  const textSpan = dropdownEl.querySelector(".custom-dropdown-text");
  const menu = dropdownEl.querySelector(".custom-dropdown-menu");

  triggerBtn?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    document.querySelectorAll(".custom-dropdown-menu").forEach((m) => {
      if (m !== menu) m.classList.add("hidden");
    });
    menu?.classList.toggle("hidden");
  });

  dropdownEl.querySelectorAll(".custom-dropdown-item").forEach((item) => {
    item.addEventListener("click", (ev) => {
      ev.stopPropagation();
      const nextVal = item.getAttribute("data-val") ?? "";
      dropdownEl.setAttribute("data-value", nextVal);
      if (textSpan) textSpan.textContent = item.textContent || "";
      dropdownEl.querySelectorAll(".custom-dropdown-item").forEach((it) => {
        it.classList.toggle("is-selected", it === item);
      });
      menu?.classList.add("hidden");
      if (typeof onChange === "function") {
        onChange(nextVal);
      }
    });
  });
}

function resetCustomDropdown(dropdownId) {
  const el = document.getElementById(dropdownId);
  if (!el) return;
  const firstItem = el.querySelector(".custom-dropdown-item");
  const textSpan = el.querySelector(".custom-dropdown-text");
  el.setAttribute("data-value", "");
  if (textSpan && firstItem) textSpan.textContent = firstItem.textContent || "";
  el.querySelectorAll(".custom-dropdown-item").forEach((it, idx) => {
    it.classList.toggle("is-selected", idx === 0);
  });
  el.querySelector(".custom-dropdown-menu")?.classList.add("hidden");
}

/* ==================== 主题切换、登录态管理与 100% 零残留清屏 ==================== */

function applyTheme(nextTheme) {
  const clean = nextTheme === "dark" ? "dark" : "light";
  state.theme = clean;
  document.documentElement.setAttribute("data-theme", clean);
  document.querySelectorAll("[data-theme-label]").forEach((el) => {
    el.textContent = clean === "dark" ? "浅色" : "黑金";
  });
  try {
    localStorage.setItem(THEME_STORAGE_KEY, clean);
  } catch {
    // ignore
  }
  for (const rerender of state.activeCharts) {
    try {
      rerender();
    } catch {
      // ignore
    }
  }
}

/** 退出登录、401 失效或新账号登录瞬间：100% 彻底清空所有前端状态与 DOM，杜绝串会话与脏数据残留 */
function resetAllClientState() {
  if (state.isStreaming && state.abortController) {
    try {
      state.abortController.abort();
    } catch {
      // ignore
    }
  }
  state.isStreaming = false;
  state.abortController = null;
  state.authenticated = false;
  state.currentUser = null;
  state.activeView = "portal";
  state.alertDismissed = false;
  state.portalOverview = null;
  state.workflowCounts = { draft: 0, pending: 0 };
  state.knowledgeDocs = [];
  state.knowledgeFilesMap.clear();
  state.chatMode = "auto";
  state.currentSessionId = null;
  state.activeCharts.clear();
  state.workflowFilterStatus = "";
  state.workflowFilterType = "";
  state.auditOffset = 0;
  state.auditTotal = 0;

  // 清除旧版本可能遗留在 localStorage 的会话与角色缓存
  try {
    localStorage.removeItem("nebula_active_session_id");
    localStorage.removeItem("nebula_rbac_role");
  } catch {
    // ignore
  }

  closeAllDrawers();
  setStreamingUIState(false);
  setChatMode("auto");

  // 清空所有业务视图 DOM
  const clearEl = (id, html = "") => {
    const node = document.getElementById(id);
    if (node) node.innerHTML = html;
  };
  clearEl("chat-messages", "");
  clearEl("sessions-drawer-list", "");
  clearEl("schema-drawer-body", "");
  clearEl("workflow-tickets-list", "");
  clearEl("kb-docs-grid", "");
  clearEl("audit-logs-tbody", "");
  clearEl("audit-route-bars", "");
  clearEl("audit-role-bars", "");
  clearEl("portal-products-tbody", "");
  clearEl("portal-demands-tbody", "");
  clearEl("portal-doc-preview-list", "");
  clearEl("portal-quick-scenarios", "");
  clearEl("chat-empty-prompts", "");

  document.getElementById("chat-empty-state")?.classList.remove("hidden");
  document.getElementById("top-alert-bar")?.classList.add("hidden");
  document.getElementById("portal-demands-card")?.classList.add("hidden");

  const chatInput = document.getElementById("chat-input");
  if (chatInput) {
    chatInput.value = "";
    chatInput.style.height = "auto";
  }

  const sessionPill = document.getElementById("session-count-pill");
  if (sessionPill) sessionPill.textContent = "0";

  const wfBadge = document.getElementById("nav-workflow-badge");
  if (wfBadge) {
    wfBadge.textContent = "0";
    wfBadge.classList.add("hidden");
  }

  const docBadge = document.getElementById("nav-doc-badge");
  if (docBadge) docBadge.textContent = "0";

  // 重置审批与审计筛选高亮
  document.querySelectorAll("#wf-status-filters .wf-tab").forEach((b, idx) => {
    b.classList.toggle("is-active", idx === 0);
  });
  document.querySelectorAll("#wf-type-filters .wf-seg-btn").forEach((b, idx) => {
    b.classList.toggle("is-active", idx === 0);
  });
  ["audit-role-dropdown", "audit-route-dropdown", "audit-blocked-dropdown"].forEach(resetCustomDropdown);
}

function showLoginScreen(errorText = "") {
  document.getElementById("app-shell")?.classList.add("hidden");
  document.getElementById("auth-screen")?.classList.remove("hidden");
  const errEl = document.getElementById("login-error-msg");
  if (errEl) {
    if (errorText) {
      errEl.textContent = errorText;
      errEl.classList.remove("hidden");
    } else {
      errEl.textContent = "";
      errEl.classList.add("hidden");
    }
  }
  setTimeout(() => document.getElementById("login-username")?.focus(), 40);
}

function showMainAppShell() {
  document.getElementById("auth-screen")?.classList.add("hidden");
  document.getElementById("app-shell")?.classList.remove("hidden");
}

function handleUnauthorizedSession(reason) {
  const wasLoggedIn = state.authenticated;
  resetAllClientState();
  showLoginScreen(wasLoggedIn ? "登录状态已失效，请重新登录" : "");
  if (wasLoggedIn && reason) {
    showToast("登录状态已过期，请重新登录");
  }
}

async function enterAuthenticatedApp(user) {
  // 切入新账号前先确保彻底重置状态并生成专属新会话 ID
  resetAllClientState();
  state.authenticated = true;
  state.currentUser = user;
  state.currentSessionId = generateSessionId();

  syncRoleBasedChromeAndMenus();
  showMainAppShell();
  switchView("portal");

  await Promise.allSettled([
    refreshHealthStatus(),
    refreshPortalData(),
    refreshChatSessionsCount(),
  ]);
}

async function handleLoginFormSubmit(ev) {
  ev.preventDefault();
  const usernameInput = document.getElementById("login-username");
  const passwordInput = document.getElementById("login-password");
  const submitBtn = document.getElementById("login-submit-btn");
  const errEl = document.getElementById("login-error-msg");

  const username = (usernameInput?.value || "").trim();
  const password = passwordInput?.value || "";

  if (!username || !password) {
    if (errEl) {
      errEl.textContent = "请输入企业账号与登录密码";
      errEl.classList.remove("hidden");
    }
    return;
  }

  if (errEl) {
    errEl.textContent = "";
    errEl.classList.add("hidden");
  }

  try {
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "正在验证登录...";
    }
    const res = await loginWithPassword(username, password);
    setAccessToken(res.access_token);
    if (passwordInput) passwordInput.value = "";
    await enterAuthenticatedApp(res.user);
    showToast(`欢迎回来，${res.user.display_name || getRoleDisplayName(res.user.role)}`);
  } catch (err) {
    if (errEl) {
      errEl.textContent = err.message || "账号或密码错误";
      errEl.classList.remove("hidden");
    }
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.textContent = "登录系统";
    }
  }
}

async function handleLogoutClick() {
  const btn = document.getElementById("logout-btn");
  if (btn) btn.disabled = true;
  try {
    await logoutAccount();
  } catch {
    // 即使后端已过期也照常执行本地清理
  } finally {
    clearAccessToken();
    resetAllClientState();
    showLoginScreen("");
    if (btn) btn.disabled = false;
    showToast("已安全退出登录");
  }
}

/* ==================== 三角色权限 UI 同步与视图导航 ==================== */

function syncRoleBasedChromeAndMenus() {
  const user = state.currentUser;
  if (!user) return;
  const role = user.role;
  const roleMeta = ROLE_META_MAP[role] || ROLE_META_MAP.admin;
  const perms = getCurrentPermissions();
  const displayTitle = user.display_name || roleMeta.display_name;

  // 右上角纯净中文身份显示
  const userLabelEl = document.getElementById("current-user-label");
  if (userLabelEl) userLabelEl.textContent = displayTitle;

  // 审计监控导航：仅系统管理员可见
  document.getElementById("nav-audit-btn")?.classList.toggle("hidden", !perms.audit_view);

  // 门户岗位信息与数据范围
  const portalScopeTag = document.getElementById("portal-role-scope-tag");
  if (portalScopeTag) {
    portalScopeTag.textContent = `当前岗位：${displayTitle} · ${roleMeta.short_scope}`;
  }
  const compRole = document.getElementById("portal-comp-role");
  if (compRole) {
    compRole.textContent = `${displayTitle} · ${roleMeta.short_scope}`;
  }
  const compDesc = document.getElementById("portal-comp-scope-desc");
  if (compDesc) {
    compDesc.textContent = formatPureChineseText(user.data_scope || roleMeta.data_scope);
  }

  // 门户硬件卡按钮：仅采购专员展示“发起采购补货”
  document.getElementById("portal-restock-action-wrap")?.classList.toggle("hidden", role !== "buyer");
  const stockHint = document.getElementById("portal-role-stock-hint");
  if (stockHint) {
    if (role === "sales") {
      stockHint.textContent = "销售专员可实时查看现货库存，并结合下方地区需求发起配货申请";
      stockHint.classList.remove("hidden");
    } else if (role === "admin") {
      stockHint.textContent = "采购补货与销售配货批准后将自动实时同步库存台账";
      stockHint.classList.remove("hidden");
    } else {
      stockHint.classList.add("hidden");
    }
  }

  // 各地区紧俏需求速览卡：仅销售专员与系统管理员可见，采购专员完全隐藏
  document.getElementById("portal-demands-card")?.classList.toggle("hidden", role === "buyer");
  document.getElementById("portal-alloc-action-wrap")?.classList.toggle("hidden", role !== "sales");

  // AI 智控工具栏岗位范围提示
  const scopeBadge = document.getElementById("assistant-scope-badge");
  if (scopeBadge) {
    scopeBadge.textContent = `${displayTitle} · ${roleMeta.short_scope}`;
    scopeBadge.title = formatPureChineseText(user.data_scope || roleMeta.data_scope);
  }

  // 审批中心顶部快捷按钮与角色说明
  renderWorkflowHeaderForRole();

  // 知识库上传面板权限（仅系统管理员开放）
  const canUpload = Boolean(perms.knowledge_upload);
  document.getElementById("kb-upload-enabled-ui")?.classList.toggle("hidden", !canUpload);
  document.getElementById("kb-upload-locked-ui")?.classList.toggle("hidden", canUpload);
  const lockedDesc = document.getElementById("kb-locked-desc");
  if (lockedDesc) {
    lockedDesc.textContent = `当前为${displayTitle}，可正常浏览与检索全部企业规章制度文档；文档上传与删除仅对系统管理员开放。`;
  }

  // 门户快捷场景卡片 + AI 智控空状态引导卡片（按三角色定制）
  renderPortalQuickScenariosForRole();
  renderAssistantEmptyPromptsForRole();
}

function renderPortalQuickScenariosForRole() {
  const grid = document.getElementById("portal-quick-scenarios");
  if (!grid) return;
  const role = getCurrentRoleCode();

  let cards = [];
  if (role === "buyer") {
    cards = [
      {
        title: "查看缺货商品库存",
        sub: "实时盘点低于安全库存的商品清单",
        mode: "sql",
        prompt: "请列出当前所有低于安全库存的商品名称、当前库存、安全库存与缺口数量",
      },
      {
        title: "生成采购补货单",
        sub: "按缺货缺口自动核算采购补货草稿",
        mode: "action",
        prompt: "请给当前所有低于安全库存的缺货商品生成一张采购补货申请单",
      },
      {
        title: "补货金额与审批层级",
        sub: "联动商品台账与采购制度核算总额",
        mode: "hybrid",
        prompt: "目前缺货商品全部补齐到安全库存总采购金额大约多少？按制度需要哪一级领导审批？",
      },
      {
        title: "申请两天年假",
        sub: "依据考勤制度生成请假申请草稿",
        mode: "action",
        prompt: "帮我申请明天开始的 2 天带薪年假，事由是处理个人家庭事务",
      },
    ];
  } else if (role === "sales") {
    cards = [
      {
        title: "紧俏品大区配货建议",
        sub: "结合现货与配货规范评估优先大区",
        mode: "hybrid",
        prompt: "查看星云 Air 13 各地区需求量与现货库存，结合销售配货优先级规范建议优先配给哪个大区？",
      },
      {
        title: "生成销售配货申请单",
        sub: "校验现货库存并发起出货配货草稿",
        mode: "action",
        prompt: "请按照销售配货与大区优先级分配规范，帮我发起一张星云 Air 13 的销售配货申请单",
      },
      {
        title: "各地区未满足需求明细",
        sub: "查询全公司待配货大区、报价与优先级",
        mode: "sql",
        prompt: "查询当前所有未满足的各地区商品需求单号、大区部门、商品名称、未满足数量、意向单价、优先级与当前现货库存",
      },
      {
        title: "申请两天年假",
        sub: "依据考勤制度生成请假申请草稿",
        mode: "action",
        prompt: "帮我申请明天开始的 2 天带薪年假，事由是处理个人家庭事务",
      },
    ];
  } else {
    cards = [
      {
        title: "前往审批中心",
        sub: "审核采购补货、销售配货与请假工单",
        nav: "workflows",
      },
      {
        title: "进入审计监控",
        sub: "查看全链路安全拦截、耗时与词元消耗",
        nav: "audit",
      },
      {
        title: "各部门销售额排名",
        sub: "实时统计已完成订单销售额与订单笔数",
        mode: "sql",
        prompt: "统计各部门已完成订单的总销售额与订单笔数，按销售额从高到低排列",
      },
      {
        title: "全公司供需紧缺概览",
        sub: "对比各地区未满足需求总量与当前现货",
        mode: "sql",
        prompt: "查询各商品的当前现货库存与各地区未满足总需求量对比，按供需缺口从大到小排列",
      },
    ];
  }

  grid.innerHTML = cards
    .map(
      (c, idx) => `
      <button type="button" class="scenario-chip" data-portal-scenario="${idx}">
        <span class="scenario-chip-title">${escapeHtml(c.title)}</span>
        <span class="scenario-chip-sub">${escapeHtml(c.sub)}</span>
      </button>
    `
    )
    .join("");

  grid.querySelectorAll("[data-portal-scenario]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const cfg = cards[Number(btn.getAttribute("data-portal-scenario"))];
      if (!cfg) return;
      if (cfg.nav) {
        switchView(cfg.nav);
      } else {
        jumpToAssistantAndAsk(cfg.prompt, cfg.mode || "auto");
      }
    });
  });
}

function renderAssistantEmptyPromptsForRole() {
  const container = document.getElementById("chat-empty-prompts");
  const descEl = document.getElementById("chat-empty-desc");
  if (!container) return;
  const role = getCurrentRoleCode();

  let prompts = [];
  if (role === "buyer") {
    if (descEl) {
      descEl.textContent = "面向采购专员：支持实时商品库存盘点、采购审批制度检索及采购补货/请假审批草稿发起。";
    }
    prompts = [
      {
        tag: "实时库存盘点 · 图表分析",
        text: "查询当前所有低于安全库存的商品库存与缺口数量",
        mode: "sql",
        prompt: "查询当前所有低于安全库存的商品名称、当前库存、安全库存与缺口数量",
      },
      {
        tag: "跨界协同 · 补货核算",
        text: "核算缺货补齐采购总额，并匹配采购分级审批人",
        mode: "hybrid",
        prompt: "目前缺货商品全部补齐到安全库存总采购金额大约多少？按制度需要哪一级领导审批？",
      },
      {
        tag: "采购规范 · 条款溯源",
        text: "查询供应商紧急断货与缺货预警交付时效标准",
        mode: "rag",
        prompt: "采购补货审批通过后，供应商对于 P1 紧急断货与 P2 缺货预警分别有哪些交付时效与违约规定？",
      },
      {
        tag: "采购审批流 · 待确认草稿",
        text: "给星云 Air 13 发起补货 8 台的采购补货申请单",
        mode: "action",
        prompt: "请帮我发起一张采购补货申请单，给 SKU-NB-002 星云 Air 13 补货 8 台",
      },
    ];
  } else if (role === "sales") {
    if (descEl) {
      descEl.textContent = "面向销售专员：支持现货库存与各地区需求统筹查询、配货优先级制度检索及销售配货/请假申请发起。";
    }
    prompts = [
      {
        tag: "各地区需求 · 现货对比",
        text: "查询星云 Air 13 各地区需求量、优先级与当前现货库存",
        mode: "sql",
        prompt: "查一下 SKU-NB-002 星云 Air 13 各地区的需求量、意向单价、优先级和当前可用库存",
      },
      {
        tag: "跨界协同 · 配货决策",
        text: "结合现货与配货规范，评估紧俏商品优先配货方案",
        mode: "hybrid",
        prompt: "星云 Air 13 目前各地区需求大于现货，结合销售配货与大区优先级分配规范，应优先配给哪些大区？",
      },
      {
        tag: "销售配货流 · 防超卖草稿",
        text: "为华东销售部发起星云 Air 13 销售配货申请草稿",
        mode: "action",
        prompt: "帮我发起一张销售配货申请单，给华东销售部（DM-202612-001）配货 6 台 SKU-NB-002 星云 Air 13",
      },
      {
        tag: "请假申请 · 考勤核对",
        text: "依据考勤制度发起 2 天带薪年假申请草稿",
        mode: "action",
        prompt: "帮我申请明天开始的 2 天带薪年假，事由是处理个人家庭事务",
      },
    ];
  } else {
    if (descEl) {
      descEl.textContent = "面向系统管理员：支持全公司经营数据图表分析、全格式制度精准溯源与经营全景核查。";
    }
    prompts = [
      {
        tag: "经营排行 · 图表分析",
        text: "统计各部门已完成订单的总销售额与订单笔数",
        mode: "sql",
        prompt: "统计各部门已完成订单的总销售额与订单笔数，按销售额从高到低排列",
      },
      {
        tag: "供需全景 · 地区需求",
        text: "查询所有待满足的各地区商品需求与当前现货对比",
        mode: "sql",
        prompt: "查询所有未满足的各地区商品需求单号、大区部门、商品名称、未满足数量、意向单价、优先级与当前库存",
      },
      {
        tag: "配货与采购规范 · 原文溯源",
        text: "查询紧俏商品销售配货优先级与防超卖核心规定",
        mode: "rag",
        prompt: "当商品供不应求时，公司《销售配货与大区优先级分配规范》规定的优先级排序与防超卖红线是什么？",
      },
      {
        tag: "产品手册 · 页码精准定位",
        text: "查询边缘计算微服务器质保期、换新期与上门维护时效",
        mode: "rag",
        prompt: "边缘计算微服务器 Edge-100 的质保期、到货故障换新期与上门维护时效分别是多少？",
      },
    ];
  }

  container.innerHTML = prompts
    .map(
      (p, idx) => `
      <button type="button" class="prompt-card" data-empty-prompt="${idx}">
        <span class="prompt-card-tag">${escapeHtml(p.tag)}</span>
        <span class="prompt-card-text">${escapeHtml(p.text)}</span>
      </button>
    `
    )
    .join("");

  container.querySelectorAll("[data-empty-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const item = prompts[Number(btn.getAttribute("data-empty-prompt"))];
      if (item) {
        jumpToAssistantAndAsk(item.prompt, item.mode || "auto");
      }
    });
  });
}

function renderWorkflowHeaderForRole() {
  const role = getCurrentRoleCode();
  const actionsWrap = document.getElementById("wf-header-actions");
  const hintEl = document.getElementById("workflow-role-hint");
  if (!actionsWrap) return;

  if (hintEl) {
    if (role === "admin") {
      hintEl.textContent =
        "当前为系统管理员：专职审批全公司提交的采购补货、销售配货与员工请假工单，批准后自动在单一事务内同步更新库存、地区需求与销售订单。";
    } else if (role === "buyer") {
      hintEl.textContent =
        "当前为采购专员：仅展示本人账号发起的采购补货与请假工单，核对草稿并确认提交后由系统管理员终审入库。";
    } else {
      hintEl.textContent =
        "当前为销售专员：仅展示本人账号发起的销售配货与请假工单，核对草稿并确认提交后由系统管理员终审出库成单。";
    }
  }

  if (role === "buyer") {
    actionsWrap.innerHTML = `
      <button type="button" class="btn-rect btn-primary" data-wf-quick-mode="action" data-wf-quick-prompt="请给当前所有低于安全库存的缺货商品生成一张采购补货申请单">+ 采购补货</button>
      <button type="button" class="btn-rect btn-subtle" data-wf-quick-mode="action" data-wf-quick-prompt="帮我申请明天开始的 2 天带薪年假，事由是处理个人家庭事务">+ 请假申请</button>
    `;
  } else if (role === "sales") {
    actionsWrap.innerHTML = `
      <button type="button" class="btn-rect btn-primary" data-wf-quick-mode="action" data-wf-quick-prompt="请按销售配货与大区优先级分配规范，帮我为高优先级待满足需求发起一张销售配货申请单">+ 销售配货</button>
      <button type="button" class="btn-rect btn-subtle" data-wf-quick-mode="action" data-wf-quick-prompt="帮我申请明天开始的 2 天带薪年假，事由是处理个人家庭事务">+ 请假申请</button>
    `;
  } else {
    // 管理员专职审批：不展示发起业务单按钮，仅展示待审批统计与刷新
    const pendingNum = state.workflowCounts.pending || 0;
    actionsWrap.innerHTML = `
      <span class="wf-admin-stat num">当前待审批 <strong id="wf-admin-pending-num">${escapeHtml(pendingNum)}</strong> 单</span>
      <button type="button" id="wf-admin-refresh-btn" class="btn-rect btn-subtle">刷新审批队列</button>
    `;
    actionsWrap.querySelector("#wf-admin-refresh-btn")?.addEventListener("click", () => {
      loadWorkflowTicketsView();
      refreshWorkflowCounters();
    });
  }

  actionsWrap.querySelectorAll("[data-wf-quick-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      jumpToAssistantAndAsk(
        btn.getAttribute("data-wf-quick-prompt"),
        btn.getAttribute("data-wf-quick-mode") || "action"
      );
    });
  });
}

function switchView(targetView) {
  if (!state.authenticated) return;
  const perms = getCurrentPermissions();
  let view = targetView;
  if (view === "audit" && !perms.audit_view) {
    showToast("仅系统管理员可访问安全审计与运行监控");
    view = "portal";
  }

  state.activeView = view;

  document.querySelectorAll(".view-section").forEach((sec) => {
    sec.classList.toggle("is-active", sec.id === `view-${view}`);
  });
  document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
    btn.classList.toggle("is-active", btn.dataset.view === view);
  });

  const fab = document.getElementById("floating-ai-fab");
  if (fab) {
    fab.classList.toggle("hidden", view === "assistant");
  }

  closeAllDrawers();
  window.scrollTo({ top: 0, behavior: "smooth" });

  if (view === "portal") {
    refreshPortalData();
  } else if (view === "workflows") {
    loadWorkflowTicketsView();
  } else if (view === "knowledge") {
    loadKnowledgeBaseView();
  } else if (view === "audit" && perms.audit_view) {
    loadAuditDashboardView();
  } else if (view === "assistant") {
    refreshChatSessionsCount();
    setTimeout(() => document.getElementById("chat-input")?.focus(), 80);
  }
}

function openDrawer(drawerId) {
  closeAllDrawers();
  const backdrop = document.getElementById("drawer-backdrop");
  const drawer = document.getElementById(drawerId);
  if (backdrop && drawer) {
    backdrop.classList.remove("hidden");
    drawer.classList.remove("hidden");
  }
}

function closeAllDrawers() {
  document.getElementById("drawer-backdrop")?.classList.add("hidden");
  document.getElementById("sessions-drawer")?.classList.add("hidden");
  document.getElementById("schema-drawer")?.classList.add("hidden");
}

/* ==================== 健康探针 ==================== */

async function refreshHealthStatus() {
  const dot = document.getElementById("health-dot");
  const label = document.getElementById("health-label");
  const pill = document.getElementById("health-indicator");
  if (!dot || !label || !pill) return;

  try {
    const res = await fetchHealth();
    dot.classList.remove("is-warn", "is-down");
    if (res.status === "ok") {
      label.textContent = "在线";
    } else {
      dot.classList.add("is-warn");
      label.textContent = "降级";
    }
    const dbState = res.mysql === "connected" ? "正常" : "异常";
    const cacheState = res.redis === "connected" ? "正常" : "异常";
    pill.title = `${res.message || "服务运行正常"}（业务库：${dbState} · 缓存库：${cacheState}）`;
  } catch {
    dot.classList.remove("is-warn");
    dot.classList.add("is-down");
    label.textContent = "离线";
    pill.title = "后端服务暂不可达";
  }
}

/* ==================== 顶部动态告警条与企业门户视图（三角色差异化） ==================== */

function updateTopAlertBanner(overview) {
  const bar = document.getElementById("top-alert-bar");
  const textEl = document.getElementById("top-alert-text");
  if (!bar || !textEl || !overview || state.alertDismissed) {
    bar?.classList.add("hidden");
    return;
  }

  const role = getCurrentRoleCode();
  const lowCount = Number(overview.low_stock_count || 0);
  const estStr = formatMoney(overview.estimated_restock_total || 0);
  const openDemands = Number(overview.open_demand_count || 0);
  const unfulfilledQty = Number(overview.total_unfulfilled_qty || 0);
  const tightCount = Array.isArray(overview.tight_demand_summary)
    ? overview.tight_demand_summary.filter((d) => d.is_supply_tight).length
    : 0;
  const pendingTickets = Number(state.workflowCounts.pending || 0);

  if (role === "buyer") {
    if (lowCount <= 0) {
      bar.classList.add("hidden");
      return;
    }
    textEl.textContent = `库存预警：当前 ${lowCount} 款商品低于安全库存（缺口补齐估算 ¥${estStr}） · 立即前往 AI 智控生成采购补货单 >`;
    bar.classList.remove("hidden");
    return;
  }

  if (role === "sales") {
    if (openDemands <= 0) {
      bar.classList.add("hidden");
      return;
    }
    textEl.textContent = `大区需求动态：当前 ${openDemands} 条待满足地区需求（待配货 ${unfulfilledQty} 台，其中 ${tightCount} 条供不应求） · 前往 AI 智控统筹配货 >`;
    bar.classList.remove("hidden");
    return;
  }

  // admin 全公司经营概览条
  if (lowCount <= 0 && openDemands <= 0 && pendingTickets <= 0) {
    bar.classList.add("hidden");
    return;
  }
  textEl.textContent = `全公司经营概览：${lowCount} 款商品低库存 · ${openDemands} 条待满足地区需求 · ${pendingTickets} 张工单待审批 · 前往审批中心处理 >`;
  bar.classList.remove("hidden");
}

function updatePortalCountersUI() {
  const role = getCurrentRoleCode();
  const c1Val = document.getElementById("portal-counter-1-val");
  const c1Lbl = document.getElementById("portal-counter-1-label");
  const c2Val = document.getElementById("portal-counter-2-val");
  const c2Lbl = document.getElementById("portal-counter-2-label");
  const c3Sep = document.getElementById("portal-counter-3-sep");
  const c3Wrap = document.getElementById("portal-counter-3-wrap");
  const c3Val = document.getElementById("portal-counter-3-val");
  const c3Lbl = document.getElementById("portal-counter-3-label");

  if (role === "admin") {
    const overview = state.portalOverview;
    if (c1Val) c1Val.textContent = String((overview && overview.low_stock_count) || 0);
    if (c1Lbl) c1Lbl.textContent = "缺货商品";
    if (c2Val) c2Val.textContent = String((overview && overview.open_demand_count) || 0);
    if (c2Lbl) c2Lbl.textContent = "待满足地区需求";
    if (c3Val) c3Val.textContent = String(state.workflowCounts.pending || 0);
    if (c3Lbl) c3Lbl.textContent = "待审批工单";
    c3Sep?.classList.remove("hidden");
    c3Wrap?.classList.remove("hidden");
  } else {
    if (c1Val) c1Val.textContent = String(state.workflowCounts.draft || 0);
    if (c1Lbl) c1Lbl.textContent = "待本人确认草稿";
    if (c2Val) c2Val.textContent = String(state.workflowCounts.pending || 0);
    if (c2Lbl) c2Lbl.textContent = "待管理员审批";
    c3Sep?.classList.add("hidden");
    c3Wrap?.classList.add("hidden");
  }
}

async function loadPortalOverviewAndBanner() {
  if (!state.authenticated) return;
  try {
    const overview = await fetchPortalOverview();
    state.portalOverview = overview;
    updateTopAlertBanner(overview);
    renderPortalHardwareCard(overview);
    renderPortalDemandsCard(overview);
    updatePortalCountersUI();
  } catch (err) {
    const tbody = document.getElementById("portal-products-tbody");
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">读取商品库存摘要失败：${escapeHtml(err.message)}</td></tr>`;
    }
  }
}

function renderPortalHardwareCard(overview) {
  if (!overview) return;
  const role = getCurrentRoleCode();
  const totalEl = document.getElementById("portal-total-sku");
  const lowEl = document.getElementById("portal-low-sku");
  const estEl = document.getElementById("portal-restock-est");

  if (totalEl) totalEl.textContent = `${overview.total_products} 款`;
  if (lowEl) lowEl.textContent = `${overview.low_stock_count} 款缺货`;
  if (estEl) estEl.textContent = `¥${formatMoney(overview.estimated_restock_total)}`;

  const allProducts =
    Array.isArray(overview.products) && overview.products.length > 0
      ? overview.products
      : overview.featured_products || [];

  const pro14 = allProducts.find((p) => p.sku === "SKU-NB-001");
  const air13 = allProducts.find((p) => p.sku === "SKU-NB-002");
  const edge100 = allProducts.find((p) => p.sku === "SKU-SV-008");

  const laptopLine = document.getElementById("showcase-laptop-stock");
  if (laptopLine) {
    const p1 = pro14 ? `星云 Pro 14 库存 ${pro14.stock_qty} 台` : "";
    const p2 = air13
      ? `星云 Air 13 库存 ${air13.stock_qty}/${air13.safety_stock} 台${air13.is_low_stock ? "（低库存）" : ""}`
      : "";
    laptopLine.textContent = [p1, p2].filter(Boolean).join(" · ") || "在库正常";
  }

  const edgeLine = document.getElementById("showcase-edge-stock");
  if (edgeLine && edge100) {
    edgeLine.textContent = `单价 ¥${formatMoney(edge100.unit_price)} · 当前库存 ${edge100.stock_qty} 台（安全库存 ${edge100.safety_stock} 台）`;
  }

  const displayList =
    Array.isArray(overview.featured_products) && overview.featured_products.length > 0
      ? overview.featured_products
      : allProducts.slice(0, 6);

  const tbody = document.getElementById("portal-products-tbody");
  if (!tbody) return;

  tbody.innerHTML = displayList
    .map((item) => {
      let statusHtml = "";
      if (item.is_low_stock) {
        const quickRestockBtn =
          role === "buyer"
            ? ` <button type="button" class="btn-text-arrow" data-row-restock-sku="${escapeHtml(item.sku)}" data-row-restock-name="${escapeHtml(item.name)}" data-row-restock-qty="${escapeHtml(item.shortage_qty)}">补货</button>`
            : "";
        statusHtml = `<span class="status-inline is-low">缺口 ${escapeHtml(item.shortage_qty)} 台</span>${quickRestockBtn}`;
      } else {
        statusHtml = `<span class="status-inline is-ok">库存充足</span>`;
      }
      return `
        <tr>
          <td class="code-mono">${escapeHtml(item.sku)}</td>
          <td>${escapeHtml(item.name)}</td>
          <td class="num">¥${escapeHtml(formatMoney(item.unit_price))}</td>
          <td class="num">${escapeHtml(item.stock_qty)} / ${escapeHtml(item.safety_stock)} 台</td>
          <td>${statusHtml}</td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll("[data-row-restock-sku]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const sku = btn.getAttribute("data-row-restock-sku");
      const name = btn.getAttribute("data-row-restock-name");
      const qty = btn.getAttribute("data-row-restock-qty") || "8";
      jumpToAssistantAndAsk(`请帮我发起一张采购补货申请单，给 ${sku} ${name} 补货 ${qty} 台`, "action");
    });
  });
}

function renderPortalDemandsCard(overview) {
  const cardEl = document.getElementById("portal-demands-card");
  if (!cardEl) return;
  const role = getCurrentRoleCode();

  // 采购专员严禁显示各地区需求卡片
  if (role === "buyer" || !overview || !Array.isArray(overview.tight_demand_summary)) {
    cardEl.classList.add("hidden");
    return;
  }

  cardEl.classList.remove("hidden");
  const list = overview.tight_demand_summary;
  const tightItems = list.filter((d) => d.is_supply_tight);

  const openEl = document.getElementById("portal-open-demand-count");
  const qtyEl = document.getElementById("portal-unfulfilled-qty");
  const tightEl = document.getElementById("portal-tight-demand-count");
  if (openEl) openEl.textContent = `${overview.open_demand_count ?? list.length} 条`;
  if (qtyEl) qtyEl.textContent = `${overview.total_unfulfilled_qty ?? 0} 台`;
  if (tightEl) tightEl.textContent = `${tightItems.length} 条紧俏`;

  const actionTh = document.getElementById("portal-demands-action-th");
  if (actionTh) {
    actionTh.textContent = role === "sales" ? "供需与操作" : "供需状态";
  }

  const tbody = document.getElementById("portal-demands-tbody");
  if (!tbody) return;

  if (list.length === 0) {
    tbody.innerHTML = `<tr><td colspan="7" class="empty-cell">当前所有地区需求均已全部满足</td></tr>`;
    return;
  }

  tbody.innerHTML = list
    .slice(0, 8)
    .map((d) => {
      const pri = PRIORITY_LABELS[d.priority] || PRIORITY_LABELS.medium;
      const tightLabel = d.is_supply_tight
        ? `<span class="status-inline is-low">供不应求</span>`
        : `<span class="status-inline is-ok">现货充足</span>`;
      const suggestQty = Math.max(1, Math.min(Number(d.remaining_qty || 1), Number(d.current_stock || 1)));
      const allocAction =
        role === "sales" && Number(d.current_stock || 0) > 0
          ? ` <button type="button" class="btn-text-arrow" data-row-alloc-no="${escapeHtml(d.demand_no)}" data-row-alloc-dept="${escapeHtml(d.department_name)}" data-row-alloc-sku="${escapeHtml(d.sku)}" data-row-alloc-name="${escapeHtml(d.product_name)}" data-row-alloc-qty="${escapeHtml(suggestQty)}">去配货</button>`
          : "";
      return `
        <tr>
          <td class="code-mono">${escapeHtml(d.demand_no)}</td>
          <td>${escapeHtml(d.department_name)}</td>
          <td>${escapeHtml(d.product_name)}</td>
          <td class="num">${escapeHtml(d.remaining_qty)} / 现货 ${escapeHtml(d.current_stock)} 台</td>
          <td class="num">¥${escapeHtml(formatMoney(d.quoted_unit_price))}</td>
          <td><span class="status-inline ${pri.cls}">${escapeHtml(pri.text)}</span></td>
          <td>${tightLabel}${allocAction}</td>
        </tr>
      `;
    })
    .join("");

  tbody.querySelectorAll("[data-row-alloc-no]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const dno = btn.getAttribute("data-row-alloc-no");
      const dept = btn.getAttribute("data-row-alloc-dept");
      const sku = btn.getAttribute("data-row-alloc-sku");
      const name = btn.getAttribute("data-row-alloc-name");
      const qty = btn.getAttribute("data-row-alloc-qty") || "4";
      jumpToAssistantAndAsk(
        `帮我发起一张销售配货申请单，给${dept}（${dno}）配货 ${qty} 台 ${sku} ${name}`,
        "action"
      );
    });
  });
}

async function refreshKnowledgeSummaryForPortal() {
  if (!state.authenticated) return;
  try {
    const res = await fetchKnowledgeDocuments();
    const docs = Array.isArray(res.documents) ? res.documents : [];
    state.knowledgeDocs = docs;

    const totalDocs = Number(res.total ?? docs.length);
    const totalChunks = Number(res.total_chunks ?? 0);

    const navBadge = document.getElementById("nav-doc-badge");
    if (navBadge) navBadge.textContent = String(totalDocs);

    const portalDocEl = document.getElementById("portal-doc-count");
    if (portalDocEl) portalDocEl.textContent = String(totalDocs);

    const portalChunkEl = document.getElementById("portal-chunk-count");
    if (portalChunkEl) portalChunkEl.textContent = String(totalChunks);

    const extLabelMap = {
      pdf: "PDF 手册",
      docx: "Word 制度",
      xlsx: "Excel 报表",
      md: "规范文档",
      txt: "文本标准",
    };
    const extCounts = { pdf: 0, docx: 0, xlsx: 0, md: 0, txt: 0 };
    docs.forEach((doc) => {
      const ext = (doc.filename.split(".").pop() || "").toLowerCase();
      if (ext in extCounts) extCounts[ext] += 1;
    });

    const tagsEl = document.getElementById("portal-format-tags");
    if (tagsEl) {
      const parts = Object.entries(extCounts)
        .filter(([, count]) => count > 0)
        .map(([ext, count]) => `${extLabelMap[ext]} ${count} 份`);
      tagsEl.innerHTML = parts
        .map((txt) => `<span class="num">${escapeHtml(txt)}</span>`)
        .join('<span aria-hidden="true">·</span>');
    }

    const previewEl = document.getElementById("portal-doc-preview-list");
    if (previewEl) {
      previewEl.innerHTML = docs
        .slice(0, 8)
        .map((d) => {
          const cleanTitle = d.filename.replace(/\.[^.]+$/, "");
          return `<li class="doc-preview-item" title="${escapeHtml(d.filename)}"><span class="doc-dot"></span><span>${escapeHtml(cleanTitle)}</span></li>`;
        })
        .join("");
    }
  } catch {
    // 静默容错
  }
}

async function refreshWorkflowCounters() {
  if (!state.authenticated) return;
  try {
    const res = await fetchWorkflowTickets({ limit: 100, offset: 0 });
    const items = Array.isArray(res.items) ? res.items : [];
    const draftCount = items.filter((t) => t.status === "draft").length;
    const pendingCount = items.filter((t) => t.status === "pending_approval").length;
    state.workflowCounts = { draft: draftCount, pending: pendingCount };

    const role = getCurrentRoleCode();
    const badgeCount = role === "admin" ? pendingCount : draftCount + pendingCount;

    const navBadge = document.getElementById("nav-workflow-badge");
    if (navBadge) {
      navBadge.textContent = String(badgeCount);
      navBadge.classList.toggle("hidden", badgeCount === 0);
    }

    const adminPendingNum = document.getElementById("wf-admin-pending-num");
    if (adminPendingNum) adminPendingNum.textContent = String(pendingCount);

    updatePortalCountersUI();
    if (state.portalOverview) {
      updateTopAlertBanner(state.portalOverview);
    }
  } catch {
    // ignore
  }
}

async function refreshPortalData() {
  await Promise.allSettled([
    loadPortalOverviewAndBanner(),
    refreshKnowledgeSummaryForPortal(),
    refreshWorkflowCounters(),
  ]);
}

/* ==================== 快捷提问与跨视图直达 AI 智控 ==================== */

function jumpToAssistantAndAsk(promptText, mode = "auto") {
  const cleaned = String(promptText || "").trim();
  if (!cleaned) {
    switchView("assistant");
    return;
  }
  setChatMode(mode);
  switchView("assistant");
  if (!state.isStreaming) {
    sendChatTurn(cleaned);
  } else {
    const input = document.getElementById("chat-input");
    if (input) {
      input.value = cleaned;
      input.focus();
    }
  }
}

/* ==================== AI 智控：模式、本人会话抽屉与表结构抽屉 ==================== */

function setChatMode(mode) {
  const validModes = ["auto", "rag", "sql", "hybrid", "action", "chat"];
  const next = validModes.includes(mode) ? mode : "auto";
  state.chatMode = next;
  document.querySelectorAll("#chat-mode-selector .mode-tab").forEach((tab) => {
    tab.classList.toggle("is-active", tab.dataset.mode === next);
  });
}

function startNewChatSession() {
  if (state.isStreaming && state.abortController) {
    state.abortController.abort();
  }
  state.currentSessionId = generateSessionId();
  state.activeCharts.clear();
  const listEl = document.getElementById("chat-messages");
  if (listEl) listEl.innerHTML = "";
  document.getElementById("chat-empty-state")?.classList.remove("hidden");
  closeAllDrawers();
  document.getElementById("chat-input")?.focus();
}

async function refreshChatSessionsCount() {
  if (!state.authenticated) return [];
  try {
    const res = await fetchChatSessions();
    const pill = document.getElementById("session-count-pill");
    if (pill) pill.textContent = String(res.total ?? 0);
    return res.sessions || [];
  } catch {
    return [];
  }
}

async function openSessionsDrawer() {
  openDrawer("sessions-drawer");
  const body = document.getElementById("sessions-drawer-list");
  if (!body) return;
  body.innerHTML = `<div class="empty-cell">正在同步本人历史会话...</div>`;

  const sessions = await refreshChatSessionsCount();
  if (sessions.length === 0) {
    body.innerHTML = `<div class="empty-cell">当前账号暂无历史对话记录</div>`;
    return;
  }

  body.innerHTML = sessions
    .map((s) => {
      const isCurrent = s.session_id === state.currentSessionId ? "is-current" : "";
      return `
        <div class="session-item ${isCurrent}" data-load-session="${escapeHtml(s.session_id)}">
          <div class="session-item-main">
            <div class="session-item-title">${escapeHtml(s.title || "未命名对话")}</div>
            <div class="session-item-meta num">${escapeHtml(s.message_count)} 条对话 · ${escapeHtml(formatShortTime(s.updated_at))}</div>
          </div>
          <button type="button" class="session-del-btn" data-del-session="${escapeHtml(s.session_id)}" title="删除该会话" aria-label="删除该会话">
            <svg width="13" height="13" viewBox="0 0 16 16" fill="none">
              <path d="M3.5 4.5H12.5M6 4.5V3H10V4.5M5 4.5V13H11V4.5" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round"/>
            </svg>
          </button>
        </div>
      `;
    })
    .join("");

  body.querySelectorAll("[data-load-session]").forEach((row) => {
    row.addEventListener("click", async (ev) => {
      if (ev.target.closest("[data-del-session]")) return;
      const targetId = row.getAttribute("data-load-session");
      if (targetId) {
        await loadHistoricalSession(targetId);
        closeAllDrawers();
      }
    });
  });

  body.querySelectorAll("[data-del-session]").forEach((delBtn) => {
    delBtn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      const targetId = delBtn.getAttribute("data-del-session");
      if (!targetId) return;
      try {
        await deleteChatSession(targetId);
        showToast("已删除会话记录");
        if (targetId === state.currentSessionId) {
          startNewChatSession();
        }
        await openSessionsDrawer();
      } catch (err) {
        showToast(`删除会话失败：${err.message}`);
      }
    });
  });
}

async function loadHistoricalSession(sessionId) {
  if (state.isStreaming && state.abortController) {
    state.abortController.abort();
  }
  try {
    const res = await fetchChatHistory(sessionId);
    state.currentSessionId = sessionId;
    state.activeCharts.clear();
    const container = document.getElementById("chat-messages");
    const emptyEl = document.getElementById("chat-empty-state");
    if (!container) return;

    container.innerHTML = "";
    const msgs = Array.isArray(res.messages) ? res.messages : [];
    if (msgs.length === 0) {
      emptyEl?.classList.remove("hidden");
      return;
    }

    emptyEl?.classList.add("hidden");
    msgs.forEach((m) => {
      if (m.role === "user") {
        appendUserTurnElement(m.content);
      } else {
        const turnEl = document.createElement("div");
        turnEl.className = "msg-turn-assistant";
        turnEl.innerHTML = `
          <div class="trace-summary-line"><span>历史对话记录</span></div>
          <div class="assistant-prose">${renderSafeMarkdown(m.content)}</div>
        `;
        container.appendChild(turnEl);
      }
    });
  } catch (err) {
    showToast(`加载历史会话失败：${err.message}`);
  }
}

async function openSchemaDrawer() {
  openDrawer("schema-drawer");
  const body = document.getElementById("schema-drawer-body");
  const sub = document.getElementById("schema-drawer-sub");
  if (!body) return;
  const displayName = (state.currentUser && state.currentUser.display_name) || getRoleDisplayName(getCurrentRoleCode());
  if (sub) sub.textContent = `${displayName} · 可见业务数据表`;
  body.innerHTML = `<div class="empty-cell">正在读取业务库表结构...</div>`;

  try {
    const res = await fetchSqlSchema();
    const tables = Array.isArray(res.tables) ? res.tables : [];
    if (tables.length === 0) {
      body.innerHTML = `<div class="empty-cell">当前岗位暂无可见业务表</div>`;
      return;
    }

    body.innerHTML = tables
      .map((tbl) => {
        const allColNames = (tbl.columns || []).map((c) => c.column_name);
        const tableTitleCn = TABLE_NAME_CN_MAP[tbl.table_name] || tbl.table_comment || "业务数据表";
        const colsHtml = (tbl.columns || [])
          .map((c) => {
            const keyTag = c.column_key === "PRI" ? " · 主键" : c.foreign_key ? " · 关联字段" : "";
            const cnName = translateColumnName(c.column_name, allColNames);
            return `
              <li class="schema-col-item">
                <span>${escapeHtml(cnName)}<span style="color:var(--text-tertiary);">${escapeHtml(keyTag)}</span></span>
                <span style="color:var(--text-tertiary);text-align:right;">${escapeHtml(c.column_comment || "")}</span>
              </li>
            `;
          })
          .join("");
        return `
          <div class="schema-table-card">
            <div class="schema-table-name">${escapeHtml(tableTitleCn)}</div>
            <div class="schema-table-comment">${escapeHtml(tbl.table_comment || "")}</div>
            <ul class="schema-col-list">${colsHtml}</ul>
          </div>
        `;
      })
      .join("");
  } catch (err) {
    body.innerHTML = `<div class="empty-cell">读取表结构失败：${escapeHtml(err.message)}</div>`;
  }
}

/* ==================== AI 智控：SQL 中文化数据表与 SVG 图表卡片 ==================== */

function createSqlResultElement(sqlResult, questionTitle = "业务查询结果") {
  const wrapper = document.createElement("div");

  if (sqlResult.status === "rejected") {
    wrapper.className = "hybrid-plan-box";
    wrapper.style.color = "var(--status-danger)";
    wrapper.textContent = `安全策略拦截：${formatPureChineseText(sqlResult.reject_reason || "请求超出当前岗位只读数据访问范围")}`;
    return wrapper;
  }

  if (sqlResult.status !== "success") {
    wrapper.className = "hybrid-plan-box";
    wrapper.textContent = "本次业务数据查询未返回有效结构化结果。";
    return wrapper;
  }

  const columns = Array.isArray(sqlResult.columns) ? sqlResult.columns : [];
  const rows = Array.isArray(sqlResult.rows) ? sqlResult.rows : [];
  const localizedCols = buildLocalizedColumns(columns);
  const chartModel = analyzeSqlChartModel(columns, rows);

  wrapper.className = "sql-data-card";

  if (rows.length > 0) {
    const header = document.createElement("div");
    header.className = "sql-card-header";

    header.innerHTML = `
      <div class="sql-view-tabs" role="tablist">
        <button type="button" class="sql-tab-btn is-active" data-tab="table">数据表格（${rows.length}）</button>
        <button type="button" class="sql-tab-btn" data-tab="bar" ${chartModel.canChart ? "" : 'disabled title="无数值指标列"'}>柱状图</button>
        <button type="button" class="sql-tab-btn" data-tab="line" ${chartModel.canChart ? "" : 'disabled title="无数值指标列"'}>折线图</button>
        <button type="button" class="sql-tab-btn" data-tab="pie" ${chartModel.canChart ? "" : 'disabled title="无数值指标列"'}>饼图</button>
      </div>
      <div class="sql-export-actions">
        <button type="button" class="sql-action-btn" data-export="xlsx">导出表格（Excel）</button>
        <button type="button" class="sql-action-btn" data-export="csv">导出 CSV</button>
        <button type="button" class="sql-action-btn" data-export="png" ${chartModel.canChart ? "" : "disabled"}>保存图片</button>
      </div>
    `;
    wrapper.appendChild(header);

    // 100% 中文化表头与枚举状态数据表格
    const tablePanel = document.createElement("div");
    tablePanel.className = "sql-table-panel";
    const ths = localizedCols.map((col) => `<th>${escapeHtml(col.label)}</th>`).join("");
    const trs = rows
      .map(
        (r) =>
          `<tr>${localizedCols
            .map((col) => {
              const formattedVal = translateCellValue(col.raw, r[col.raw]);
              return `<td>${escapeHtml(formattedVal)}</td>`;
            })
            .join("")}</tr>`
      )
      .join("");
    tablePanel.innerHTML = `<table class="clean-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`;
    wrapper.appendChild(tablePanel);

    // SVG 图表视图面板（自定义轻量中文指标切换）
    const chartPanel = document.createElement("div");
    chartPanel.className = "sql-chart-panel hidden";

    let currentMetric = chartModel.metricColumns[0] || null;
    let currentTab = "table";
    let currentSvgEl = null;

    const svgMount = document.createElement("div");
    svgMount.className = "sql-svg-mount";

    const drawActiveSvg = () => {
      if (!chartModel.canChart || currentTab === "table") return;
      currentSvgEl = renderSqlChart({
        mountEl: svgMount,
        chartType: currentTab,
        columns,
        rows,
        selectedMetric: currentMetric,
      });
    };

    if (chartModel.mode === "rows" && chartModel.metricColumns.length > 1) {
      const ctrl = document.createElement("div");
      ctrl.className = "sql-chart-controls";

      if (chartModel.metricColumns.length <= 4) {
        const segBtns = chartModel.metricColumns
          .map((m, idx) => {
            const cnLabel = translateColumnName(m, columns);
            return `<button type="button" class="metric-seg-btn ${idx === 0 ? "is-active" : ""}" data-metric-val="${escapeHtml(m)}">${escapeHtml(cnLabel)}</button>`;
          })
          .join("");
        ctrl.innerHTML = `
          <span>统计指标切换</span>
          <div class="metric-seg-group">${segBtns}</div>
        `;
        ctrl.querySelectorAll("[data-metric-val]").forEach((btn) => {
          btn.addEventListener("click", () => {
            currentMetric = btn.getAttribute("data-metric-val");
            ctrl.querySelectorAll("[data-metric-val]").forEach((b) => {
              b.classList.toggle("is-active", b === btn);
            });
            drawActiveSvg();
          });
        });
      } else {
        const firstCn = translateColumnName(chartModel.metricColumns[0], columns);
        const menuItems = chartModel.metricColumns
          .map((m, idx) => {
            const cnLabel = translateColumnName(m, columns);
            return `<button type="button" class="custom-dropdown-item ${idx === 0 ? "is-selected" : ""}" data-val="${escapeHtml(m)}">${escapeHtml(cnLabel)}</button>`;
          })
          .join("");
        ctrl.innerHTML = `
          <span>统计指标切换</span>
          <div class="custom-dropdown" data-value="${escapeHtml(chartModel.metricColumns[0])}">
            <button type="button" class="custom-dropdown-btn">
              <span class="custom-dropdown-text">${escapeHtml(firstCn)}</span>
              <svg width="11" height="11" viewBox="0 0 12 12" fill="none" aria-hidden="true">
                <path d="M2.5 4.5L6 8L9.5 4.5" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"/>
              </svg>
            </button>
            <div class="custom-dropdown-menu hidden">${menuItems}</div>
          </div>
        `;
        bindCustomDropdown(ctrl.querySelector(".custom-dropdown"), (val) => {
          currentMetric = val;
          drawActiveSvg();
        });
      }
      chartPanel.appendChild(ctrl);
    }

    chartPanel.appendChild(svgMount);
    wrapper.appendChild(chartPanel);
    state.activeCharts.add(drawActiveSvg);

    header.querySelectorAll(".sql-tab-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTab = btn.getAttribute("data-tab") || "table";
        currentTab = nextTab;
        header.querySelectorAll(".sql-tab-btn").forEach((b) => {
          b.classList.toggle("is-active", b === btn);
        });
        const isTable = nextTab === "table";
        tablePanel.classList.toggle("hidden", !isTable);
        chartPanel.classList.toggle("hidden", isTable);
        if (!isTable) {
          drawActiveSvg();
        }
      });
    });

    const cleanTitle =
      String(questionTitle || "业务数据查询结果")
        .replace(/[？?。！!\r\n]+/g, "")
        .trim()
        .slice(0, 32) || "业务数据查询结果";

    header.querySelectorAll("[data-export]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const fmt = btn.getAttribute("data-export");
        if (fmt === "xlsx" || fmt === "csv") {
          try {
            btn.disabled = true;
            const cnColumns = localizedCols.map((c) => c.label);
            const cnRows = rows.map((r) => {
              const mapped = {};
              localizedCols.forEach((c) => {
                mapped[c.label] = translateCellValue(c.raw, r[c.raw]);
              });
              return mapped;
            });
            const filename = await exportSqlResultFile({
              title: cleanTitle,
              columns: cnColumns,
              rows: cnRows,
              format: fmt,
            });
            showToast(`已导出 ${filename}`);
          } catch (err) {
            showToast(`导出失败：${err.message}`);
          } finally {
            btn.disabled = false;
          }
        } else if (fmt === "png") {
          try {
            if (currentTab === "table" && chartModel.canChart) {
              header.querySelector('.sql-tab-btn[data-tab="bar"]')?.click();
            }
            await exportSvgToPng(currentSvgEl, cleanTitle);
            showToast("已保存高清图表图片");
          } catch (err) {
            showToast(err.message || "图片保存失败");
          }
        }
      });
    });
  } else {
    const emptyNotice = document.createElement("div");
    emptyNotice.className = "empty-cell";
    emptyNotice.textContent = "查询执行完成，当前条件下暂无匹配业务记录。";
    wrapper.appendChild(emptyNotice);
  }

  if (sqlResult.sql) {
    const details = document.createElement("details");
    details.className = "sql-card-footer";
    const scopeText = sqlResult.data_scope
      ? ` · 权限范围：${formatPureChineseText(sqlResult.data_scope)}`
      : "";
    details.innerHTML = `
      <summary>
        <span>查看数据查询语句${escapeHtml(scopeText)}</span>
        <span>只读安全核验通过</span>
      </summary>
      <div class="sql-source-wrap">
        <pre class="sql-code-pre">${highlightSafeSql(sqlResult.sql)}</pre>
        <button type="button" class="sql-copy-btn">复制语句</button>
      </div>
    `;
    details.querySelector(".sql-copy-btn")?.addEventListener("click", () => {
      copyTextToClipboard(sqlResult.sql, "查询语句已复制");
    });
    wrapper.appendChild(details);
  }

  return wrapper;
}

/* ==================== AI 智控：RAG 溯源按文件名去重聚合参考条 ==================== */

function formatBookTitle(filename) {
  const stem = String(filename || "企业制度文档")
    .replace(/\.[^.]+$/, "")
    .replace(/^[《「]+|[》」]+$/g, "")
    .trim();
  return `《${stem || "企业制度文档"}》`;
}

function createRagSourcesElement(sources) {
  const list = Array.isArray(sources) ? sources : [];
  const wrapper = document.createElement("div");
  wrapper.className = "rag-sources-block";
  if (list.length === 0) return wrapper;

  const groupsMap = new Map();
  list.forEach((src, idx) => {
    const fname = String(src.filename || "企业规章制度");
    if (!groupsMap.has(fname)) {
      groupsMap.set(fname, { filename: fname, items: [] });
    }
    groupsMap.get(fname).items.push({ ...src, _idx: idx });
  });

  groupsMap.forEach((group) => {
    const groupEl = document.createElement("div");
    groupEl.className = "rag-doc-group";

    const bookTitle = formatBookTitle(group.filename);
    const pages = [
      ...new Set(
        group.items
          .map((it) => it.page)
          .filter((p) => p !== null && p !== undefined && p !== "")
          .map((p) => Number(p))
          .filter((n) => Number.isFinite(n))
      ),
    ].sort((a, b) => a - b);

    const hitSummary =
      pages.length > 0
        ? `第 ${pages.join("、")} 页 · 命中 ${group.items.length} 处`
        : `命中 ${group.items.length} 处`;

    const toggleBtn = document.createElement("button");
    toggleBtn.type = "button";
    toggleBtn.className = "rag-doc-toggle";
    toggleBtn.innerHTML = `
      <span class="num">参考依据：${escapeHtml(bookTitle)}（${escapeHtml(hitSummary)}）</span>
      <span class="rag-doc-caret" aria-hidden="true">▾</span>
    `;

    const excerptsList = document.createElement("div");
    excerptsList.className = "rag-excerpts-list hidden";
    excerptsList.innerHTML = group.items
      .map((item, i) => {
        const locText =
          item.page !== null && item.page !== undefined
            ? `第 ${item.page} 页 · 原文条款 ${i + 1}`
            : `命中条款片段 ${i + 1}`;
        return `
          <div class="rag-excerpt-item">
            <span class="rag-excerpt-loc num">${escapeHtml(locText)}</span>
            <div>${escapeHtml((item.content || "").trim())}</div>
          </div>
        `;
      })
      .join("");

    toggleBtn.addEventListener("click", () => {
      const isOpen = groupEl.classList.toggle("is-open");
      excerptsList.classList.toggle("hidden", !isOpen);
    });

    groupEl.appendChild(toggleBtn);
    groupEl.appendChild(excerptsList);
    wrapper.appendChild(groupEl);
  });

  return wrapper;
}

/* ==================== 三类审批工单卡片（采购补货 / 销售配货 / 员工请假 + 批准真实履约回显） ==================== */

function renderTicketPayloadHtml(ticket) {
  const payload = ticket.payload || {};
  const type = ticket.ticket_type;

  // 1. 采购补货单（restock）
  if (type === "restock" && Array.isArray(payload.items) && payload.items.length > 0) {
    const rowsHtml = payload.items
      .map((it) => {
        const pname = it.product_name || it.name || "--";
        const curStock = it.current_stock ?? it.stock_qty ?? 0;
        const safetyStock = it.safety_stock ?? 0;
        const subTotal = it.subtotal ?? it.estimated_amount ?? 0;
        return `
          <tr>
            <td class="code-mono">${escapeHtml(it.sku)}</td>
            <td>${escapeHtml(pname)}</td>
            <td class="num">${escapeHtml(curStock)} / ${escapeHtml(safetyStock)} 台</td>
            <td class="num">${escapeHtml(it.restock_qty)} 台</td>
            <td class="num">¥${escapeHtml(formatMoney(it.unit_price))}</td>
            <td class="num">¥${escapeHtml(formatMoney(subTotal))}</td>
          </tr>
        `;
      })
      .join("");

    return `
      <div class="hitl-restock-section">
        <div class="table-responsive">
          <table class="clean-table">
            <thead>
              <tr>
                <th>商品编码</th>
                <th>商品名称</th>
                <th>当前 / 安全库存</th>
                <th>建议补货量</th>
                <th>单价(元)</th>
                <th>估算小计(元)</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
        <div class="hitl-restock-total-bar num">
          <span>共 ${escapeHtml(payload.sku_count ?? payload.items.length)} 款商品 · 合计补货 ${escapeHtml(payload.total_restock_qty ?? 0)} 台</span>
          <span>估算采购总额：<span style="color:var(--accent);font-weight:600;">¥${escapeHtml(formatMoney(payload.estimated_total_amount))}</span></span>
        </div>
        <div class="hitl-kv-grid">
          <div class="hitl-kv-item is-full">
            <span class="hitl-kv-label">制度分级审批依据</span>
            <span class="hitl-kv-val">${escapeHtml(formatPureChineseText(payload.approval_rule || `按制度由 ${ticket.approver_role} 审批`))}</span>
          </div>
          <div class="hitl-kv-item is-full">
            <span class="hitl-kv-label">供应商交付时效要求</span>
            <span class="hitl-kv-val">${escapeHtml(formatPureChineseText(payload.sla_requirement || "按标准采购交付时效执行"))}</span>
          </div>
        </div>
      </div>
    `;
  }

  // 2. 销售配货单（sales_allocation）
  if (type === "sales_allocation" && Array.isArray(payload.items) && payload.items.length > 0) {
    const rowsHtml = payload.items
      .map((it) => {
        const pri = PRIORITY_LABELS[it.priority] || PRIORITY_LABELS.medium;
        return `
          <tr>
            <td class="code-mono">${escapeHtml(it.demand_no)}</td>
            <td>${escapeHtml(it.department_name || "--")}</td>
            <td>${escapeHtml(it.product_name || it.sku || "--")}</td>
            <td><span class="status-inline ${pri.cls}">${escapeHtml(pri.text)}</span></td>
            <td class="num">${escapeHtml(it.allocate_qty)} 台</td>
            <td class="num">¥${escapeHtml(formatMoney(it.unit_price))}</td>
            <td class="num">¥${escapeHtml(formatMoney(it.subtotal))}</td>
          </tr>
        `;
      })
      .join("");

    return `
      <div class="hitl-restock-section">
        <div class="table-responsive">
          <table class="clean-table">
            <thead>
              <tr>
                <th>需求单号</th>
                <th>大区/部门</th>
                <th>商品名称</th>
                <th>优先级</th>
                <th>拟配货数量</th>
                <th>意向单价(元)</th>
                <th>预计销售额(元)</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
        <div class="hitl-restock-total-bar num">
          <span>共 ${escapeHtml(payload.item_count ?? payload.items.length)} 项地区配货 · 合计出货 ${escapeHtml(payload.total_allocate_qty ?? 0)} 台</span>
          <span>预计销售总额：<span style="color:var(--accent);font-weight:600;">¥${escapeHtml(formatMoney(payload.total_amount))}</span></span>
        </div>
        <div class="hitl-kv-grid">
          <div class="hitl-kv-item is-full">
            <span class="hitl-kv-label">大区优先级与防超卖校验说明</span>
            <span class="hitl-kv-val">${escapeHtml(formatPureChineseText(payload.allocation_rationale || "遵循高紧急度/高报价优先原则，总配货量不超过当前现货库存"))}</span>
          </div>
        </div>
      </div>
    `;
  }

  // 3. 员工请假单（leave）
  return `
    <div class="hitl-kv-grid">
      <div class="hitl-kv-item">
        <span class="hitl-kv-label">假期类型</span>
        <span class="hitl-kv-val">${escapeHtml(payload.leave_type || "请假")}</span>
      </div>
      <div class="hitl-kv-item">
        <span class="hitl-kv-label">请假时长</span>
        <span class="hitl-kv-val num">${escapeHtml(payload.days ?? 1)} 天</span>
      </div>
      <div class="hitl-kv-item is-full">
        <span class="hitl-kv-label">起止日期</span>
        <span class="hitl-kv-val num">${escapeHtml(payload.start_date || "--")} 至 ${escapeHtml(payload.end_date || "--")}</span>
      </div>
      <div class="hitl-kv-item is-full">
        <span class="hitl-kv-label">请假事由</span>
        <span class="hitl-kv-val">${escapeHtml(payload.reason || ticket.summary)}</span>
      </div>
      ${
        payload.policy_rule
          ? `
        <div class="hitl-kv-item is-full">
          <span class="hitl-kv-label">考勤制度核对条款</span>
          <span class="hitl-kv-val">${escapeHtml(payload.policy_rule)}</span>
        </div>`
          : ""
      }
    </div>
  `;
}

/** 渲染管理员批准后的真实 MySQL 事务变更明细（柔和翡翠绿条幅） */
function renderExecutionResultHtml(ticket) {
  const exec = ticket.execution_result;
  if (ticket.status !== "approved" || !exec || typeof exec !== "object") {
    return "";
  }

  const lines = [];

  if (exec.action === "restock_executed" && Array.isArray(exec.stock_changes)) {
    exec.stock_changes.forEach((sc) => {
      lines.push(
        `已入库：${sc.product_name || sc.sku} 库存 ${sc.stock_before} → ${sc.stock_after} 台（入库 +${sc.restock_qty} 台）`
      );
    });
  } else if (exec.action === "sales_allocation_executed") {
    const stockParts = (exec.stock_changes || []).map(
      (sc) => `${sc.product_name || sc.sku} 库存 ${sc.stock_before} → ${sc.stock_after} 台`
    );
    const demandParts = (exec.demand_updates || []).map((du) => {
      const stCn = DEMAND_STATUS_LABELS[du.status_after] || du.status_after;
      return `需求单 ${du.demand_no} 已更新（已配货 ${du.fulfilled_after}/${du.requested_qty} 台，${stCn}）`;
    });
    const orderParts = (exec.created_orders || []).map(
      (ord) => `生成销售订单 ${ord.order_no}（¥${formatMoney(ord.total_amount)}）`
    );
    const combined = [
      stockParts.length ? `已出库：${stockParts.join("；")}` : "",
      ...demandParts,
      ...orderParts,
    ].filter(Boolean);
    if (combined.length > 0) {
      lines.push(combined.join(" · "));
    }
  } else if (exec.action === "leave_approved") {
    lines.push(`已生效：${exec.note || "员工请假申请已批准生效"}`);
  }

  if (lines.length === 0) return "";

  return `
    <div class="hitl-exec-result-bar num" role="status">
      <div class="hitl-exec-result-head">
        <span>事务履约结果已实时写入业务库</span>
        ${exec.executed_at ? `<span style="opacity:0.75;font-weight:400;">· ${escapeHtml(exec.executed_at)}</span>` : ""}
      </div>
      ${lines.map((line) => `<div>${escapeHtml(line)}</div>`).join("")}
    </div>
  `;
}

function createWorkflowTicketElement(ticket, { inChat = true, onUpdated = null } = {}) {
  const card = document.createElement("article");
  card.className = "hitl-draft-card";
  card.setAttribute("data-workflow-card-ticket", ticket.ticket_no);
  card.setAttribute("data-ticket-json", JSON.stringify(ticket));

  const role = getCurrentRoleCode();
  const currentUsername = (state.currentUser && state.currentUser.username) || "";
  const isAdmin = role === "admin";
  const isOwnerOrAdmin = isAdmin || (currentUsername && currentUsername === ticket.applicant_username);
  const status = ticket.status || "draft";
  const typeLabel = TICKET_TYPE_LABELS[ticket.ticket_type] || "业务审批申请";
  const statusLabel = TICKET_STATUS_LABELS[status] || "处理中";
  const statusDotCls = TICKET_STATUS_DOT_CLASS[status] || "is-muted";
  const applicantDisplay = getRoleDisplayName(ticket.applicant_role);

  let reviewNoteHtml = "";
  if (ticket.reviewer_comment || ticket.reviewer_role) {
    const reviewerName = getRoleDisplayName(ticket.reviewer_role || "admin");
    reviewNoteHtml = `
      <div class="hitl-review-note">
        审批意见（${escapeHtml(reviewerName)}）：${escapeHtml(ticket.reviewer_comment || "已处理")}
      </div>
    `;
  }

  const execResultHtml = renderExecutionResultHtml(ticket);

  let actionsHtml = "";
  if (status === "draft") {
    if (isOwnerOrAdmin) {
      actionsHtml = `
        <span style="font-size:12.5px;color:var(--text-tertiary);">当前为待确认草稿，核对无误后提交进入正式审批队列</span>
        <div class="hitl-btn-group">
          <button type="button" class="btn-rect btn-plain" data-wf-action="cancel">撤销草稿</button>
          <button type="button" class="btn-rect btn-primary" data-wf-action="confirm">确认提交审批</button>
        </div>
      `;
    } else {
      actionsHtml = `<span style="font-size:12.5px;color:var(--text-tertiary);">仅申请人（${escapeHtml(applicantDisplay)}）或系统管理员可确认该草稿</span>`;
    }
  } else if (status === "pending_approval") {
    if (!inChat && isAdmin) {
      actionsHtml = `
        <div class="hitl-btn-group">
          <button type="button" class="btn-rect btn-plain" data-wf-action="cancel">撤销工单</button>
        </div>
        <div class="admin-review-box">
          <input type="text" class="review-comment-input" data-review-comment placeholder="填写审批意见或驳回原因（选填）..." maxlength="300" />
          <button type="button" class="btn-rect btn-danger-soft" data-wf-action="reject">驳回</button>
          <button type="button" class="btn-rect btn-primary" data-wf-action="approve">批准</button>
        </div>
      `;
    } else {
      actionsHtml = `
        <span style="font-size:12.5px;color:var(--accent);">已提交至审批队列，等待系统管理员审批生效</span>
        <div class="hitl-btn-group">
          ${inChat ? '<button type="button" class="btn-rect btn-subtle" data-wf-goto-center>前往审批中心</button>' : ""}
          ${isOwnerOrAdmin ? '<button type="button" class="btn-rect btn-plain" data-wf-action="cancel">撤销申请</button>' : ""}
        </div>
      `;
    }
  } else {
    actionsHtml = `
      <span style="font-size:12.5px;color:var(--text-tertiary);">工单流程已办结（${escapeHtml(statusLabel)}）</span>
      ${inChat ? '<button type="button" class="btn-rect btn-plain" data-wf-goto-center>在审批中心查看</button>' : ""}
    `;
  }

  card.innerHTML = `
    <div class="hitl-card-top">
      <div class="hitl-id-group">
        <span class="ticket-no-text num">单号 ${escapeHtml(ticket.ticket_no)}</span>
        <span aria-hidden="true">·</span>
        <span>${escapeHtml(typeLabel)}</span>
      </div>
      <span class="status-inline ${statusDotCls}">${escapeHtml(statusLabel)}</span>
    </div>
    <h4 class="hitl-title">${escapeHtml(formatPureChineseText(ticket.title))}</h4>
    <div class="hitl-meta-row num">
      <span>发起岗位：${escapeHtml(applicantDisplay)}</span>
      <span>制度审批人：${escapeHtml(ticket.approver_role)}</span>
      <span>创建时间：${escapeHtml(formatShortTime(ticket.created_at))}</span>
    </div>
    <p class="hitl-summary-text">${escapeHtml(formatPureChineseText(ticket.summary))}</p>
    ${renderTicketPayloadHtml(ticket)}
    ${reviewNoteHtml}
    ${execResultHtml}
    <div class="hitl-inline-error hidden" data-wf-inline-error role="alert"></div>
    <div class="hitl-actions-row">${actionsHtml}</div>
  `;

  const applyUpdatedTicket = async (updatedTicket, toastText, shouldRefreshPortal = false) => {
    showToast(toastText);
    const freshCard = createWorkflowTicketElement(updatedTicket, { inChat, onUpdated });
    card.replaceWith(freshCard);
    document.querySelectorAll(`[data-workflow-card-ticket="${CSS.escape(updatedTicket.ticket_no)}"]`).forEach((el) => {
      if (el !== freshCard) {
        el.setAttribute("data-ticket-json", JSON.stringify(updatedTicket));
      }
    });
    const tasks = [refreshWorkflowCounters()];
    // 管理员批准成功后自动静默刷新门户库存、地区需求与顶部告警条，切回门户立即同步最新数字
    if (shouldRefreshPortal) {
      tasks.push(loadPortalOverviewAndBanner());
    }
    await Promise.allSettled(tasks);
    if (typeof onUpdated === "function") {
      onUpdated(updatedTicket);
    }
  };

  card.querySelectorAll("[data-wf-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const action = btn.getAttribute("data-wf-action");
      const errBanner = card.querySelector("[data-wf-inline-error]");
      if (errBanner) {
        errBanner.textContent = "";
        errBanner.classList.add("hidden");
      }

      try {
        btn.disabled = true;
        if (action === "confirm") {
          const updated = await confirmWorkflowTicket(ticket.ticket_no);
          await applyUpdatedTicket(updated, `审批单 ${ticket.ticket_no} 已确认提交`);
        } else if (action === "cancel") {
          const updated = await cancelWorkflowTicket(ticket.ticket_no);
          await applyUpdatedTicket(updated, `审批单 ${ticket.ticket_no} 已撤销`);
        } else if (action === "approve" || action === "reject") {
          const commentInput = card.querySelector("[data-review-comment]");
          const comment = commentInput ? commentInput.value : "";
          const updated = await reviewWorkflowTicket(ticket.ticket_no, {
            decision: action,
            comment,
          });
          await applyUpdatedTicket(
            updated,
            action === "approve"
              ? `审批单 ${ticket.ticket_no} 已批准，业务库存与台账已同步更新`
              : `审批单 ${ticket.ticket_no} 已驳回`,
            action === "approve"
          );
        }
      } catch (err) {
        btn.disabled = false;
        const msg = formatPureChineseText(err.message || "操作失败");
        if (errBanner) {
          errBanner.textContent = msg;
          errBanner.classList.remove("hidden");
        }
        showToast(msg, 4200);
      }
    });
  });

  card.querySelector("[data-wf-goto-center]")?.addEventListener("click", () => {
    switchView("workflows");
  });

  return card;
}

/* ==================== AI 智控：SSE 流式对话与单行无框状态摘要 ==================== */

function appendUserTurnElement(text) {
  const container = document.getElementById("chat-messages");
  if (!container) return;
  const wrap = document.createElement("div");
  wrap.className = "msg-turn-user";
  const block = document.createElement("div");
  block.className = "user-prompt-block";
  block.textContent = text;
  wrap.appendChild(block);
  container.appendChild(wrap);
}

function setStreamingUIState(streaming) {
  state.isStreaming = streaming;
  const sendBtn = document.getElementById("chat-send-btn");
  const stopBtn = document.getElementById("chat-stop-btn");
  if (sendBtn) sendBtn.classList.toggle("hidden", streaming);
  if (stopBtn) stopBtn.classList.toggle("hidden", !streaming);
}

async function sendChatTurn(rawInputText = null) {
  if (!state.authenticated || state.isStreaming) return;
  const textarea = document.getElementById("chat-input");
  const message = String(rawInputText !== null ? rawInputText : textarea?.value || "").trim();
  if (!message) return;

  if (textarea && rawInputText === null) {
    textarea.value = "";
    textarea.style.height = "auto";
  }

  const activeSessionId = ensureSessionId();
  document.getElementById("chat-empty-state")?.classList.add("hidden");
  appendUserTurnElement(message);

  const container = document.getElementById("chat-messages");
  const turnEl = document.createElement("div");
  turnEl.className = "msg-turn-assistant";

  const traceLine = document.createElement("div");
  traceLine.className = "trace-summary-line";
  const traceTextEl = document.createElement("span");
  traceTextEl.className = "trace-summary-text num";
  traceTextEl.textContent = "正在分析意图并调度执行...";
  traceLine.appendChild(traceTextEl);

  const planMount = document.createElement("div");
  const sqlMount = document.createElement("div");
  const workflowMount = document.createElement("div");
  const ragMount = document.createElement("div");

  const proseEl = document.createElement("div");
  proseEl.className = "assistant-prose";
  proseEl.innerHTML = `<span class="streaming-cursor"></span>`;

  const metricsMount = document.createElement("div");

  turnEl.append(traceLine, planMount, sqlMount, workflowMount, ragMount, proseEl, metricsMount);
  container?.appendChild(turnEl);
  turnEl.scrollIntoView({ behavior: "smooth", block: "end" });

  let accumulatedContent = "";
  let currentRoute = state.chatMode;
  const abortController = new AbortController();
  state.abortController = abortController;
  setStreamingUIState(true);

  const traceMeta = {
    routeLabel: "",
    ticketNo: "",
    rowCount: null,
    retryCount: 0,
    sourceCount: 0,
    isBlocked: false,
    extraNote: "",
  };

  const renderTraceSummary = () => {
    const segments = [];
    if (traceMeta.routeLabel) segments.push(traceMeta.routeLabel);
    if (traceMeta.ticketNo) segments.push(`单号 ${traceMeta.ticketNo}`);
    if (traceMeta.isBlocked) {
      segments.push("触发安全权限拦截");
    } else if (traceMeta.rowCount !== null) {
      segments.push(`已查询 ${traceMeta.rowCount} 条业务数据`);
    }
    if (traceMeta.retryCount > 0) {
      segments.push(`自动修正查询 ${traceMeta.retryCount} 次`);
    }
    if (traceMeta.sourceCount > 0) {
      segments.push(`已核对 ${traceMeta.sourceCount} 处制度条款`);
    }
    if (traceMeta.extraNote) {
      segments.push(traceMeta.extraNote);
    }
    traceTextEl.textContent = segments.join(" · ") || "已完成处理";
    traceTextEl.classList.toggle("is-blocked", traceMeta.isBlocked);
  };

  try {
    await streamChatMessage({
      sessionId: activeSessionId,
      message,
      chatMode: state.chatMode,
      signal: abortController.signal,
      onEvent: (evt) => {
        if (evt.done) return;

        if (evt.route) {
          currentRoute = evt.route;
          traceMeta.routeLabel = ROUTE_LABELS[evt.route] || "智能问答";
          renderTraceSummary();

          if (evt.plan && (evt.plan.sql_query || evt.plan.rag_query)) {
            const toggleBtn = document.createElement("button");
            toggleBtn.type = "button";
            toggleBtn.className = "plan-toggle-link";
            toggleBtn.textContent = "查看拆解步骤";
            const planBox = document.createElement("div");
            planBox.className = "hybrid-plan-box hidden";
            planBox.innerHTML = `
              <div>1. 业务数据查询：${escapeHtml(evt.plan.sql_query || "--")}</div>
              <div>2. 规章制度检索：${escapeHtml(evt.plan.rag_query || "--")}</div>
            `;
            toggleBtn.addEventListener("click", () => {
              const hidden = planBox.classList.toggle("hidden");
              toggleBtn.textContent = hidden ? "查看拆解步骤" : "收起拆解步骤";
            });
            traceLine.appendChild(toggleBtn);
            planMount.appendChild(planBox);
          }
        }

        if (evt.sql_result) {
          const sr = evt.sql_result;
          traceMeta.retryCount = Number(sr.retry_count || 0);
          if (sr.status === "rejected") {
            traceMeta.isBlocked = true;
          } else if (sr.status === "success") {
            traceMeta.rowCount = Number(sr.row_count ?? 0);
          }
          renderTraceSummary();
          sqlMount.innerHTML = "";
          sqlMount.appendChild(createSqlResultElement(sr, message));
        }

        if (Array.isArray(evt.sources)) {
          if (evt.sources.length > 0) {
            traceMeta.sourceCount = evt.sources.length;
            renderTraceSummary();
            ragMount.innerHTML = "";
            ragMount.appendChild(createRagSourcesElement(evt.sources));
          }
        }

        if (evt.action_draft) {
          traceMeta.ticketNo = evt.action_draft.ticket_no || "";
          renderTraceSummary();
          workflowMount.innerHTML = "";
          workflowMount.appendChild(createWorkflowTicketElement(evt.action_draft, { inChat: true }));
          refreshWorkflowCounters();
        }

        if (typeof evt.content === "string" && evt.content) {
          accumulatedContent += evt.content;
          proseEl.innerHTML = `${renderSafeMarkdown(accumulatedContent)}<span class="streaming-cursor"></span>`;
        }

        if (evt.metrics) {
          const m = evt.metrics;
          const sec = (Number(m.latency_ms || 0) / 1000).toFixed(1);
          const totalTokens = formatInt(m.total_tokens || 0);
          const promptTokens = formatInt(m.prompt_tokens || 0);
          const compTokens = formatInt(m.completion_tokens || 0);
          const bar = document.createElement("div");
          bar.className = "metrics-bar num";
          bar.title = `消耗 ${totalTokens} 词元（输入 ${promptTokens} / 输出 ${compTokens}）`;
          bar.innerHTML = `
            <span>耗时 ${escapeHtml(sec)} 秒</span>
            <span>·</span>
            <button type="button" class="metrics-copy-btn">复制全文</button>
          `;
          bar.querySelector(".metrics-copy-btn")?.addEventListener("click", () => {
            copyTextToClipboard(accumulatedContent, "回复全文已复制");
          });
          metricsMount.innerHTML = "";
          metricsMount.appendChild(bar);
        }

        if (evt.error) {
          traceMeta.isBlocked = true;
          traceMeta.extraNote = "服务执行异常";
          renderTraceSummary();
          accumulatedContent += `\n\n> 提示：${evt.error}`;
          proseEl.innerHTML = renderSafeMarkdown(accumulatedContent);
        }
      },
    });
  } catch (err) {
    if (err.name === "AbortError") {
      traceMeta.extraNote = "已手动停止";
      renderTraceSummary();
      if (!accumulatedContent) {
        accumulatedContent = "_已停止本次生成。_";
      }
    } else {
      traceMeta.isBlocked = true;
      traceMeta.extraNote = "请求异常";
      renderTraceSummary();
      accumulatedContent += `\n\n> 请求异常：${err.message}`;
    }
  } finally {
    proseEl.innerHTML = accumulatedContent
      ? renderSafeMarkdown(accumulatedContent)
      : `<span style="color:var(--text-tertiary);">（无文本输出）</span>`;
    setStreamingUIState(false);
    state.abortController = null;
    if (state.authenticated) {
      refreshChatSessionsCount();
      if (currentRoute === "action") {
        refreshWorkflowCounters();
      }
    }
  }
}

/* ==================== 视图 3：审批中心 ==================== */

async function loadWorkflowTicketsView() {
  if (!state.authenticated) return;
  const listEl = document.getElementById("workflow-tickets-list");
  const metaEl = document.getElementById("workflow-list-meta");
  if (!listEl) return;

  listEl.innerHTML = `<div class="bento-card empty-cell">正在同步审批工单列表...</div>`;

  try {
    const res = await fetchWorkflowTickets({
      status: state.workflowFilterStatus,
      ticketType: state.workflowFilterType,
      limit: 80,
      offset: 0,
    });
    const items = Array.isArray(res.items) ? res.items : [];
    if (metaEl) {
      metaEl.textContent = `当前共 ${res.total ?? items.length} 张审批工单`;
    }

    if (items.length === 0) {
      const emptyMsg =
        getCurrentRoleCode() === "admin"
          ? "当前筛选条件下暂无待处理或历史审批工单。"
          : "当前筛选条件下暂无本人提交的审批工单，可点击右上角按钮快速发起申请。";
      listEl.innerHTML = `<div class="bento-card empty-cell">${emptyMsg}</div>`;
      return;
    }

    listEl.innerHTML = "";
    items.forEach((ticket) => {
      const cardEl = createWorkflowTicketElement(ticket, {
        inChat: false,
        // 管理员在「待审批」标签页批准后原地保留卡片以展示翡翠绿真实履约结果，不瞬间清出视野
        onUpdated: (updated) => {
          if (state.workflowFilterStatus && updated && updated.status !== "approved") {
            loadWorkflowTicketsView();
          }
        },
      });
      listEl.appendChild(cardEl);
    });
  } catch (err) {
    listEl.innerHTML = `<div class="bento-card empty-cell">加载审批工单失败：${escapeHtml(err.message)}</div>`;
  }
}

/* ==================== 视图 4：企业知识库 ==================== */

function getExtBadgeInfo(filename) {
  const ext = (String(filename || "").split(".").pop() || "").toLowerCase();
  if (ext === "pdf") return { label: "PDF 文档", cls: "ext-pdf" };
  if (ext === "docx") return { label: "Word 文档", cls: "ext-docx" };
  if (ext === "xlsx") return { label: "Excel 表格", cls: "ext-xlsx" };
  if (ext === "md") return { label: "规范手册", cls: "ext-md" };
  return { label: "纯文本", cls: "ext-txt" };
}

async function loadKnowledgeBaseView() {
  if (!state.authenticated) return;
  const grid = document.getElementById("kb-docs-grid");
  if (!grid) return;
  grid.innerHTML = `<div class="bento-card empty-cell" style="grid-column:1/-1;">正在加载企业知识库资产...</div>`;

  try {
    const [docsRes, filesRes] = await Promise.all([
      fetchKnowledgeDocuments(),
      fetchKnowledgeUploadedFiles().catch(() => ({ files: [] })),
    ]);

    const docs = Array.isArray(docsRes.documents) ? docsRes.documents : [];
    const filesMap = new Map();
    (filesRes.files || []).forEach((f) => filesMap.set(f.filename, f));

    state.knowledgeDocs = docs;
    state.knowledgeFilesMap = filesMap;

    const totalDocsEl = document.getElementById("kb-total-docs");
    const totalChunksEl = document.getElementById("kb-total-chunks");
    const navDocBadge = document.getElementById("nav-doc-badge");
    if (totalDocsEl) totalDocsEl.textContent = String(docsRes.total ?? docs.length);
    if (totalChunksEl) totalChunksEl.textContent = String(docsRes.total_chunks ?? 0);
    if (navDocBadge) navDocBadge.textContent = String(docsRes.total ?? docs.length);

    if (docs.length === 0) {
      grid.innerHTML = `<div class="bento-card empty-cell" style="grid-column:1/-1;">知识库中暂无已入库文档</div>`;
      return;
    }

    const canDelete = Boolean(getCurrentPermissions().knowledge_delete);

    grid.innerHTML = docs
      .map((doc) => {
        const badge = getExtBadgeInfo(doc.filename);
        const fileInfo = filesMap.get(doc.filename);
        const timeStr = fileInfo ? formatShortTime(fileInfo.updated_at) : "预置标准制度";
        const sizeStr = fileInfo ? `${fileInfo.size_kb} KB · ` : "";
        const stem = doc.filename.replace(/\.[^.]+$/, "");

        const deleteBtnHtml = canDelete
          ? `<button type="button" class="btn-rect btn-plain" data-del-doc="${escapeHtml(doc.doc_id)}" data-del-name="${escapeHtml(doc.filename)}">删除</button>`
          : "";

        return `
          <article class="kb-doc-card">
            <div>
              <div class="kb-doc-top">
                <span class="ext-badge ${badge.cls}">${escapeHtml(badge.label)}</span>
                <span class="num" style="font-size:12px;color:var(--text-tertiary);">${escapeHtml(doc.chunk_count)} 条知识切片</span>
              </div>
              <h3 class="kb-doc-name">${escapeHtml(doc.filename)}</h3>
              <div class="kb-doc-meta num">
                <span>${escapeHtml(sizeStr)}入库时间：${escapeHtml(timeStr)}</span>
              </div>
            </div>
            <div class="kb-doc-actions">
              <button
                type="button"
                class="btn-text-arrow"
                data-ask-doc="${escapeHtml(`请梳理《${stem}》中的核心条款与关键标准`)}"
              >
                在 AI 智控中检索 &gt;
              </button>
              ${deleteBtnHtml}
            </div>
          </article>
        `;
      })
      .join("");

    grid.querySelectorAll("[data-ask-doc]").forEach((btn) => {
      btn.addEventListener("click", () => {
        jumpToAssistantAndAsk(btn.getAttribute("data-ask-doc"), "rag");
      });
    });

    grid.querySelectorAll("[data-del-doc]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const docId = btn.getAttribute("data-del-doc");
        const docName = btn.getAttribute("data-del-name");
        if (!docId) return;

        if (btn.getAttribute("data-confirming") !== "1") {
          btn.setAttribute("data-confirming", "1");
          btn.textContent = "确认删除？";
          btn.classList.add("btn-danger-soft");
          setTimeout(() => {
            if (btn.isConnected && btn.getAttribute("data-confirming") === "1") {
              btn.removeAttribute("data-confirming");
              btn.textContent = "删除";
              btn.classList.remove("btn-danger-soft");
            }
          }, 3200);
          return;
        }

        try {
          btn.disabled = true;
          btn.textContent = "删除中...";
          await deleteKnowledgeDocument(docId);
          showToast(`已移除文档「${docName}」`);
          await Promise.allSettled([loadKnowledgeBaseView(), refreshKnowledgeSummaryForPortal()]);
        } catch (err) {
          btn.disabled = false;
          btn.removeAttribute("data-confirming");
          btn.textContent = "删除";
          btn.classList.remove("btn-danger-soft");
          showToast(`删除失败：${err.message}`);
        }
      });
    });
  } catch (err) {
    grid.innerHTML = `<div class="bento-card empty-cell" style="grid-column:1/-1;">读取知识库列表失败：${escapeHtml(err.message)}</div>`;
  }
}

async function handleKnowledgeFileUpload(file) {
  if (!file) return;
  if (!getCurrentPermissions().knowledge_upload) {
    showToast("仅系统管理员具备知识库上传权限");
    return;
  }

  const lowerName = file.name.toLowerCase();
  const matchedExt = SUPPORTED_UPLOAD_EXTS.some((ext) => lowerName.endsWith(ext));
  if (!matchedExt) {
    showToast("仅支持上传 PDF、Word、Excel、Markdown、纯文本五种办公文档");
    return;
  }
  if (file.size > MAX_UPLOAD_BYTES) {
    showToast("文件大小超过 10MB 上限");
    return;
  }

  const selectBtn = document.getElementById("kb-select-file-btn");
  const origText = selectBtn?.textContent || "选择文件上传";
  try {
    if (selectBtn) {
      selectBtn.disabled = true;
      selectBtn.textContent = "正在解析并更新索引...";
    }
    const res = await uploadKnowledgeDocument(file);
    showToast(`上传成功：「${res.filename}」已生成 ${res.indexed_count} 条知识切片`);
    await Promise.allSettled([loadKnowledgeBaseView(), refreshKnowledgeSummaryForPortal()]);
  } catch (err) {
    showToast(`上传失败：${err.message}`);
  } finally {
    if (selectBtn) {
      selectBtn.disabled = false;
      selectBtn.textContent = origText;
    }
    const fileInput = document.getElementById("kb-file-input");
    if (fileInput) fileInput.value = "";
  }
}

/* ==================== 视图 5：安全审计与运行监控（仅系统管理员，三角色分布） ==================== */

function renderDistributionBars(containerId, distObj, labelMap) {
  const el = document.getElementById(containerId);
  if (!el) return;
  const keys = Object.keys(labelMap);
  el.innerHTML = keys
    .map((key) => {
      const bucket = (distObj && distObj[key]) || { count: 0, ratio: 0 };
      const pct = Math.min(100, Math.max(0, Number(bucket.ratio || 0) * 100));
      return `
        <div class="dist-row">
          <div class="dist-row-meta num">
            <span>${escapeHtml(labelMap[key])}</span>
            <span style="color:var(--text-secondary);">${escapeHtml(formatInt(bucket.count))} 次 · ${pct.toFixed(1)}%</span>
          </div>
          <div class="dist-track">
            <div class="dist-fill" style="width:${pct.toFixed(1)}%;"></div>
          </div>
        </div>
      `;
    })
    .join("");
}

async function loadAuditMetricsSummary() {
  const m = await fetchAuditMetrics();
  const totalReq = Number(m.total_requests || 0);
  const blockedReq = Number(m.blocked_requests || 0);
  const rate = totalReq > 0 ? ((blockedReq / totalReq) * 100).toFixed(1) : "0.0";

  const setTxt = (id, txt) => {
    const node = document.getElementById(id);
    if (node) node.textContent = txt;
  };

  setTxt("kpi-total-req", formatInt(totalReq));
  setTxt("kpi-blocked-req", formatInt(blockedReq));
  setTxt("kpi-blocked-rate", `拦截率 ${rate}%`);
  setTxt("kpi-sql-retries", formatInt(m.total_sql_retries || 0));
  setTxt("kpi-avg-latency", `${Math.round(Number(m.avg_latency_ms || 0)).toLocaleString("zh-CN")} 毫秒`);
  setTxt("kpi-total-tokens", formatInt(m.total_tokens || 0));
  setTxt(
    "kpi-token-split",
    `输入 ${formatInt(m.prompt_tokens || 0)} / 输出 ${formatInt(m.completion_tokens || 0)}`
  );

  renderDistributionBars("audit-route-bars", m.route_distribution, AUDIT_ROUTE_LABELS);
  renderDistributionBars("audit-role-bars", m.role_distribution, {
    admin: "系统管理员",
    buyer: "采购专员",
    sales: "销售专员",
  });
}

async function loadAuditLogsTable() {
  const tbody = document.getElementById("audit-logs-tbody");
  if (!tbody) return;

  const userRole = document.getElementById("audit-role-dropdown")?.getAttribute("data-value") || "";
  const route = document.getElementById("audit-route-dropdown")?.getAttribute("data-value") || "";
  const isBlocked = document.getElementById("audit-blocked-dropdown")?.getAttribute("data-value") || "";

  const res = await fetchAuditLogs({
    limit: state.auditLimit,
    offset: state.auditOffset,
    userRole,
    route,
    isBlocked,
  });

  state.auditTotal = Number(res.total || 0);
  const items = Array.isArray(res.items) ? res.items : [];
  const currentPage = Math.floor(state.auditOffset / state.auditLimit) + 1;
  const totalPages = Math.max(1, Math.ceil(state.auditTotal / state.auditLimit));

  const pageInfo = document.getElementById("audit-page-info");
  if (pageInfo) {
    pageInfo.textContent = `第 ${currentPage} / ${totalPages} 页 · 共 ${state.auditTotal} 条`;
  }
  const prevBtn = document.getElementById("audit-prev-btn");
  const nextBtn = document.getElementById("audit-next-btn");
  if (prevBtn) prevBtn.disabled = state.auditOffset <= 0;
  if (nextBtn) nextBtn.disabled = state.auditOffset + state.auditLimit >= state.auditTotal;

  if (items.length === 0) {
    tbody.innerHTML = `<tr><td colspan="8" class="empty-cell">当前筛选条件下暂无审计流水</td></tr>`;
    return;
  }

  tbody.innerHTML = "";
  items.forEach((log) => {
    const tr = document.createElement("tr");
    const statusHtml = log.is_blocked
      ? `<span class="status-inline is-low">已拦截</span>`
      : `<span class="status-inline is-ok">正常放行</span>`;
    const qPreview = log.question.length > 34 ? `${log.question.slice(0, 34)}…` : log.question;
    const routeCn = AUDIT_ROUTE_LABELS[log.route] || "智能问答";
    const sqlStatusCn = SQL_STATUS_LABELS[log.sql_status] || "未涉及查库";

    tr.innerHTML = `
      <td class="code-mono num">${escapeHtml(formatShortTime(log.created_at))}</td>
      <td>${escapeHtml(getRoleDisplayName(log.user_role))}</td>
      <td>${escapeHtml(routeCn)}</td>
      <td title="${escapeHtml(log.question)}">${escapeHtml(qPreview)}</td>
      <td>${statusHtml}</td>
      <td class="num">${escapeHtml(formatInt(log.latency_ms))} 毫秒</td>
      <td class="num">${escapeHtml(formatInt(log.total_tokens))}</td>
      <td><button type="button" class="btn-text-arrow" data-toggle-detail>详情</button></td>
    `;

    const detailTr = document.createElement("tr");
    detailTr.className = "audit-detail-row hidden";
    detailTr.innerHTML = `
      <td colspan="8">
        <div class="audit-detail-box">
          <div style="color:var(--text-tertiary);" class="num">请求编号：${escapeHtml(log.request_id)} · 会话编号：${escapeHtml(log.session_id)} · 查库状态：${escapeHtml(sqlStatusCn)} · 自动修正：${escapeHtml(log.retry_count)} 次</div>
          <div>完整提问内容：${escapeHtml(log.question)}</div>
          ${
            log.block_reason
              ? `<div style="color:var(--status-danger);">拦截原因说明：${escapeHtml(formatPureChineseText(log.block_reason))}</div>`
              : ""
          }
          ${
            log.generated_sql
              ? `<div class="sql-source-wrap" style="border-radius:8px;border:1px solid var(--border-hairline);"><pre class="sql-code-pre">${highlightSafeSql(log.generated_sql)}</pre></div>`
              : ""
          }
        </div>
      </td>
    `;

    tr.querySelector("[data-toggle-detail]")?.addEventListener("click", (ev) => {
      const btn = ev.currentTarget;
      const isHidden = detailTr.classList.toggle("hidden");
      btn.textContent = isHidden ? "详情" : "收起";
    });

    tbody.appendChild(tr);
    tbody.appendChild(detailTr);
  });
}

async function loadAuditDashboardView() {
  if (!getCurrentPermissions().audit_view) {
    switchView("portal");
    return;
  }
  try {
    await Promise.all([loadAuditMetricsSummary(), loadAuditLogsTable()]);
  } catch (err) {
    showToast(`加载审计监控数据失败：${err.message}`);
  }
}

/* ==================== 全局事件绑定与初始化入口 ==================== */

function bindGlobalEvents() {
  // 登录页表单提交与体验账号快速填充（不跳过手动登录按钮）
  document.getElementById("login-form")?.addEventListener("submit", handleLoginFormSubmit);
  document.querySelectorAll("[data-quick-user]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const uname = btn.getAttribute("data-quick-user") || "";
      const userInput = document.getElementById("login-username");
      const passInput = document.getElementById("login-password");
      const errEl = document.getElementById("login-error-msg");
      if (userInput) userInput.value = uname;
      if (passInput) passInput.value = "123456";
      if (errEl) {
        errEl.textContent = "";
        errEl.classList.add("hidden");
      }
      document.getElementById("login-submit-btn")?.focus();
    });
  });

  // 登录页与主导航双主题切换联动
  document.getElementById("auth-theme-toggle-btn")?.addEventListener("click", () => {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  });
  document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  });

  // 退出登录
  document.getElementById("logout-btn")?.addEventListener("click", handleLogoutClick);

  // 主导航与快捷跳转
  document.querySelectorAll(".nav-item[data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-view");
      if (target) switchView(target);
    });
  });

  document.querySelectorAll("[data-nav-target]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.getAttribute("data-nav-target");
      if (target) switchView(target);
    });
  });

  document.getElementById("floating-ai-fab")?.addEventListener("click", () => {
    switchView("assistant");
  });

  // 顶部动态告警条点击按三角色路由
  document.getElementById("top-alert-action")?.addEventListener("click", () => {
    const role = getCurrentRoleCode();
    if (role === "buyer") {
      jumpToAssistantAndAsk("请给当前所有低于安全库存的缺货商品生成一张采购补货申请单", "action");
    } else if (role === "sales") {
      jumpToAssistantAndAsk(
        "查看星云 Air 13 各地区需求量与现货库存，结合销售配货优先级规范建议优先配给哪个大区？",
        "hybrid"
      );
    } else {
      switchView("workflows");
    }
  });
  document.getElementById("top-alert-close")?.addEventListener("click", () => {
    state.alertDismissed = true;
    document.getElementById("top-alert-bar")?.classList.add("hidden");
  });

  // 门户一键发起采购补货 / 销售配货
  document.getElementById("portal-restock-btn")?.addEventListener("click", () => {
    jumpToAssistantAndAsk("请给当前所有低于安全库存的缺货商品生成一张采购补货申请单", "action");
  });
  document.getElementById("portal-alloc-btn")?.addEventListener("click", () => {
    jumpToAssistantAndAsk(
      "请按销售配货与大区优先级分配规范，帮我发起一张针对高优先级待满足需求的销售配货申请单",
      "action"
    );
  });

  // 门户 Hero 直达提问框
  document.getElementById("hero-spotlight-form")?.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const input = document.getElementById("hero-spotlight-input");
    const val = (input?.value || "").trim();
    if (!val) {
      switchView("assistant");
      return;
    }
    if (input) input.value = "";
    jumpToAssistantAndAsk(val, "auto");
  });

  // 空白处点击自动收起自定义下拉菜单
  document.addEventListener("click", (ev) => {
    if (!ev.target.closest(".custom-dropdown")) {
      document.querySelectorAll(".custom-dropdown-menu").forEach((m) => m.classList.add("hidden"));
    }
  });

  // AI 智控：模式切换、输入自适应、发送与停止
  document.querySelectorAll("#chat-mode-selector .mode-tab").forEach((tab) => {
    tab.addEventListener("click", () => {
      setChatMode(tab.dataset.mode || "auto");
    });
  });

  const chatInput = document.getElementById("chat-input");
  chatInput?.addEventListener("input", () => {
    chatInput.style.height = "auto";
    chatInput.style.height = `${Math.min(150, Math.max(44, chatInput.scrollHeight))}px`;
  });
  chatInput?.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" && !ev.shiftKey) {
      ev.preventDefault();
      sendChatTurn();
    }
  });

  document.getElementById("chat-send-btn")?.addEventListener("click", () => sendChatTurn());
  document.getElementById("chat-stop-btn")?.addEventListener("click", () => {
    state.abortController?.abort();
  });
  document.getElementById("new-chat-btn")?.addEventListener("click", startNewChatSession);
  document.getElementById("drawer-new-session-btn")?.addEventListener("click", startNewChatSession);
  document.getElementById("open-sessions-drawer-btn")?.addEventListener("click", openSessionsDrawer);
  document.getElementById("open-schema-drawer-btn")?.addEventListener("click", openSchemaDrawer);

  document.getElementById("drawer-backdrop")?.addEventListener("click", closeAllDrawers);
  document.querySelectorAll("[data-close-drawer]").forEach((btn) => {
    btn.addEventListener("click", closeAllDrawers);
  });

  // 审批中心无框底线 Tab 与三类业务分段筛选
  document.querySelectorAll("#wf-status-filters .wf-tab").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.workflowFilterStatus = btn.getAttribute("data-status") || "";
      document.querySelectorAll("#wf-status-filters .wf-tab").forEach((b) => {
        b.classList.toggle("is-active", b === btn);
      });
      loadWorkflowTicketsView();
    });
  });
  document.querySelectorAll("#wf-type-filters .wf-seg-btn").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.workflowFilterType = btn.getAttribute("data-type") || "";
      document.querySelectorAll("#wf-type-filters .wf-seg-btn").forEach((b) => {
        b.classList.toggle("is-active", b === btn);
      });
      loadWorkflowTicketsView();
    });
  });
  document.getElementById("wf-refresh-btn")?.addEventListener("click", () => {
    loadWorkflowTicketsView();
    refreshWorkflowCounters();
  });

  // 知识库上传（仅系统管理员可用）
  const fileInput = document.getElementById("kb-file-input");
  const uploadZone = document.getElementById("kb-upload-zone");
  document.getElementById("kb-select-file-btn")?.addEventListener("click", () => {
    fileInput?.click();
  });
  fileInput?.addEventListener("change", () => {
    if (fileInput.files && fileInput.files[0]) {
      handleKnowledgeFileUpload(fileInput.files[0]);
    }
  });
  uploadZone?.addEventListener("dragover", (ev) => {
    ev.preventDefault();
    if (getCurrentPermissions().knowledge_upload) {
      uploadZone.classList.add("is-dragover");
    }
  });
  uploadZone?.addEventListener("dragleave", () => {
    uploadZone.classList.remove("is-dragover");
  });
  uploadZone?.addEventListener("drop", (ev) => {
    ev.preventDefault();
    uploadZone.classList.remove("is-dragover");
    const droppedFile = ev.dataTransfer?.files?.[0];
    if (droppedFile) {
      handleKnowledgeFileUpload(droppedFile);
    }
  });

  // 审计监控自定义轻量中文下拉筛选与分页
  ["audit-role-dropdown", "audit-route-dropdown", "audit-blocked-dropdown"].forEach((id) => {
    bindCustomDropdown(document.getElementById(id), () => {
      state.auditOffset = 0;
      loadAuditLogsTable().catch((e) => showToast(e.message));
    });
  });

  document.getElementById("audit-prev-btn")?.addEventListener("click", () => {
    state.auditOffset = Math.max(0, state.auditOffset - state.auditLimit);
    loadAuditLogsTable().catch((e) => showToast(e.message));
  });
  document.getElementById("audit-next-btn")?.addEventListener("click", () => {
    if (state.auditOffset + state.auditLimit < state.auditTotal) {
      state.auditOffset += state.auditLimit;
      loadAuditLogsTable().catch((e) => showToast(e.message));
    }
  });
  document.getElementById("audit-refresh-btn")?.addEventListener("click", loadAuditDashboardView);
}

async function bootstrapApp() {
  let savedTheme = "light";
  try {
    savedTheme = localStorage.getItem(THEME_STORAGE_KEY) || "light";
  } catch {
    savedTheme = "light";
  }
  applyTheme(savedTheme);

  bindGlobalEvents();
  setUnauthorizedHandler(handleUnauthorizedSession);

  // 未持有本地 Token 时直接展示登录门户
  if (!getAccessToken()) {
    resetAllClientState();
    showLoginScreen("");
    return;
  }

  // 校验现有 Token 有效性（/api/v1/auth/me）
  try {
    const user = await fetchCurrentUser();
    await enterAuthenticatedApp(user);
  } catch {
    clearAccessToken();
    resetAllClientState();
    showLoginScreen("");
  }
}

document.addEventListener("DOMContentLoaded", bootstrapApp);
