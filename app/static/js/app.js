/**
 * 星云智控 NEBULA V0.9.1 前端主控制器（极简去小框化 + 100% 纯净企业中文界面）。
 *
 * 负责：
 * 1. 顶部库存预警细条、无边框轻量顶栏、健康圆点、角色切换与浅色/黑金双主题联动；
 * 2. 企业门户（直达提问 + 实时硬件库存 / 知识资产 / 权限与审批展板）；
 * 3. AI 智控（一体式防遮挡输入盒、单行无框状态摘要、SQL 中文化表格+SVG 图表+自定义指标切换、
 *    RAG 同文档去重聚合参考条、无套娃宽松双列审批单草稿确认卡、历史会话与表结构抽屉）；
 * 4. 审批中心（无框底线 Tab 标签 + 分段类型切换、角色可见性隔离与管理员审批）；
 * 5. 企业知识库（五类办公文档拖拽上传、权限自适应锁定与防误删确认）；
 * 6. 审计监控（仅管理员可见：5 大核心指标卡、通道/角色中文分布条、自定义轻量下拉筛选与流水展开）。
 */

import {
  getCurrentRole,
  setCurrentRole,
  fetchHealth,
  fetchPortalOverview,
  fetchRbacRoles,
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
  renderSqlChart,
  exportSvgToPng,
} from "./charts.js";

/* ==================== 常量与全局状态 ==================== */

const THEME_STORAGE_KEY = "nebula_theme";
const SESSION_STORAGE_KEY = "nebula_active_session_id";
const SUPPORTED_UPLOAD_EXTS = [".pdf", ".docx", ".xlsx", ".md", ".txt"];
const MAX_UPLOAD_BYTES = 10 * 1024 * 1024;

const ROLE_FALLBACK_META = {
  admin: {
    role: "admin",
    display_name: "系统管理员",
    short_scope: "全表只读 · 完整管理权限",
    data_scope: "可查询全公司部门、商品库存与销售订单数据",
    permissions: {
      knowledge_upload: true,
      knowledge_delete: true,
      audit_view: true,
    },
  },
  east_manager: {
    role: "east_manager",
    display_name: "华东销售经理",
    short_scope: "华东大区行级隔离",
    data_scope: "可查询全部商品库存，部门与销售订单仅限华东销售部",
    permissions: {
      knowledge_upload: true,
      knowledge_delete: false,
      audit_view: false,
    },
  },
  staff: {
    role: "staff",
    display_name: "普通员工",
    short_scope: "仅限公开库存",
    data_scope: "仅可查询公开商品与库存台账，不含部门及销售订单数据",
    permissions: {
      knowledge_upload: false,
      knowledge_delete: false,
      audit_view: false,
    },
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
  sales_orders: "销售订单明细表",
};

const TICKET_TYPE_LABELS = {
  restock: "缺货采购补货",
  leave: "员工请假申请",
  attendance_fix: "外勤漏打卡补卡",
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

const state = {
  activeView: "portal",
  theme: "light",
  rolesMap: { ...ROLE_FALLBACK_META },
  alertDismissed: false,
  portalOverview: null,
  knowledgeDocs: [],
  knowledgeFilesMap: new Map(),
  chatMode: "auto",
  sessionId: "",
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

/** 将后端描述中附带的底层英文表名括号清洗为纯净中文文案 */
function formatPureChineseScope(rawText) {
  return String(rawText ?? "")
    .replace(/[（(]\s*departments\s*\/\s*products\s*\/\s*sales_orders\s*[)）]/gi, "（部门、商品库存与销售订单）")
    .replace(/[（(]\s*(?:products|departments|sales_orders)\s*[)）]/gi, "")
    .replace(/\bRBAC\b\s*/gi, "")
    .replace(/\bSLA\b/g, "交付时效")
    .replace(/\bSKU\b/g, "商品")
    .trim();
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
  return `nebula-${ts}-${rand}`;
}

/** 行内 Markdown 安全转换（入参须已经过 escapeHtml 转义） */
function renderInlineSafeMarkdown(escapedText) {
  return escapedText
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
}

/**
 * 严格防 XSS 的轻量级 Markdown + GFM 表格渲染器。
 * 所有原始文本先做 HTML 实体转义，再构造受控标签，杜绝脚本注入。
 */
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

/** 单遍词法高亮只读查询语句（严格先转义每个片段，防止 < > 破坏标签） */
function highlightSafeSql(rawSql) {
  const sql = String(rawSql ?? "");
  const tokenRe =
    /('(?:''|\\'|[^'])*')|\b(\d+(?:\.\d+)?)\b|\b(SELECT|FROM|WHERE|JOIN|LEFT|RIGHT|INNER|OUTER|ON|GROUP|BY|ORDER|HAVING|LIMIT|OFFSET|AS|AND|OR|NOT|IN|IS|NULL|COUNT|SUM|AVG|MIN|MAX|ROUND|COALESCE|CASE|WHEN|THEN|ELSE|END|ASC|DESC|DISTINCT|WITH|UNION|ALL)\b/gi;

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

function showToast(message, durationMs = 2600) {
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
    // 先收起其他已展开的自定义下拉菜单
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

/* ==================== 主题、导航视图与抽屉控制 ==================== */

function applyTheme(nextTheme) {
  const clean = nextTheme === "dark" ? "dark" : "light";
  state.theme = clean;
  document.documentElement.setAttribute("data-theme", clean);
  const label = document.getElementById("theme-toggle-label");
  if (label) {
    label.textContent = clean === "dark" ? "浅色" : "黑金";
  }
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

function getRoleMeta(roleCode = getCurrentRole()) {
  const base = ROLE_FALLBACK_META[roleCode] || ROLE_FALLBACK_META.admin;
  const loaded = state.rolesMap[roleCode];
  if (!loaded) return base;
  return {
    ...base,
    ...loaded,
    display_name: loaded.display_name || base.display_name,
    short_scope: base.short_scope,
    data_scope: formatPureChineseScope(loaded.data_scope || base.data_scope),
    permissions: {
      ...base.permissions,
      ...(loaded.permissions || {}),
    },
  };
}

function switchView(targetView) {
  const role = getCurrentRole();
  let view = targetView;
  if (view === "audit" && role !== "admin") {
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
  } else if (view === "audit" && role === "admin") {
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

/* ==================== 健康探针与角色切换（100% 纯净中文） ==================== */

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

function renderRoleDropdownOptions() {
  const listEl = document.getElementById("role-options-list");
  if (!listEl) return;
  const activeRole = getCurrentRole();
  const orderedCodes = ["admin", "east_manager", "staff"];

  listEl.innerHTML = orderedCodes
    .map((code) => {
      const meta = getRoleMeta(code);
      const isSelected = code === activeRole;
      return `
        <button type="button" class="role-option-btn ${isSelected ? "is-selected" : ""}" data-select-role="${escapeHtml(code)}" role="menuitem">
          <div class="role-opt-top">
            <span class="role-opt-name">${escapeHtml(meta.display_name)}</span>
            ${isSelected ? '<span class="role-opt-check">当前</span>' : ""}
          </div>
          <div class="role-opt-scope">${escapeHtml(meta.data_scope)}</div>
        </button>
      `;
    })
    .join("");

  listEl.querySelectorAll("[data-select-role]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const chosen = btn.getAttribute("data-select-role");
      document.getElementById("role-dropdown")?.classList.add("hidden");
      document.getElementById("role-trigger-btn")?.setAttribute("aria-expanded", "false");
      if (chosen && chosen !== getCurrentRole()) {
        handleRoleChange(chosen);
      }
    });
  });
}

function syncRoleDependentStaticUI() {
  const role = getCurrentRole();
  const meta = getRoleMeta(role);

  const roleLabel = document.getElementById("current-role-label");
  if (roleLabel) roleLabel.textContent = meta.display_name;

  const auditNavBtn = document.getElementById("nav-audit-btn");
  if (auditNavBtn) {
    auditNavBtn.classList.toggle("hidden", !meta.permissions.audit_view);
  }

  const portalScopeTag = document.getElementById("portal-role-scope-tag");
  if (portalScopeTag) {
    portalScopeTag.textContent = `当前视角：${meta.display_name} · ${meta.short_scope}`;
  }
  const compRole = document.getElementById("portal-comp-role");
  if (compRole) {
    compRole.textContent = `${meta.display_name} · ${meta.short_scope}`;
  }
  const compDesc = document.getElementById("portal-comp-scope-desc");
  if (compDesc) {
    compDesc.textContent = meta.data_scope;
  }

  const canRestock = role === "admin" || role === "east_manager";
  document.getElementById("portal-restock-action-wrap")?.classList.toggle("hidden", !canRestock);
  document.getElementById("portal-staff-restock-hint")?.classList.toggle("hidden", canRestock);
  document.getElementById("workflow-new-restock-btn")?.classList.toggle("hidden", !canRestock);

  const scopeBadge = document.getElementById("assistant-scope-badge");
  if (scopeBadge) {
    scopeBadge.textContent = `${meta.display_name} · ${meta.short_scope}`;
    scopeBadge.title = meta.data_scope;
  }

  const wfHint = document.getElementById("workflow-role-hint");
  if (wfHint) {
    wfHint.textContent =
      role === "admin"
        ? "当前为系统管理员视角：可查看全公司所有角色提交的审批工单，并对待审批工单执行批准或驳回。"
        : `当前为${meta.display_name}视角：仅展示本角色发起的审批工单（权限范围隔离），审批决策仅对系统管理员开放。`;
  }

  const canUpload = Boolean(meta.permissions.knowledge_upload);
  document.getElementById("kb-upload-enabled-ui")?.classList.toggle("hidden", !canUpload);
  document.getElementById("kb-upload-locked-ui")?.classList.toggle("hidden", canUpload);

  renderRoleDropdownOptions();
}

async function handleRoleChange(nextRole) {
  setCurrentRole(nextRole);
  const meta = getRoleMeta(nextRole);
  syncRoleDependentStaticUI();

  if (state.activeView === "audit" && nextRole !== "admin") {
    showToast(`已切换为「${meta.display_name}」，自动返回企业门户`);
    switchView("portal");
  } else {
    showToast(`已切换为「${meta.display_name}」视角`);
  }

  await Promise.allSettled([
    loadPortalOverviewAndBanner(),
    refreshWorkflowCounters(),
  ]);

  if (state.activeView === "workflows") {
    await loadWorkflowTicketsView();
  } else if (state.activeView === "knowledge") {
    await loadKnowledgeBaseView();
  } else if (state.activeView === "audit" && nextRole === "admin") {
    await loadAuditDashboardView();
  }

  document.querySelectorAll("[data-hitl-card-ticket]").forEach((cardEl) => {
    const rawJson = cardEl.getAttribute("data-ticket-json");
    if (rawJson) {
      try {
        const ticketObj = JSON.parse(rawJson);
        const replacement = createHitlTicketElement(ticketObj, { inChat: true });
        cardEl.replaceWith(replacement);
      } catch {
        // ignore
      }
    }
  });
}

async function initRbacRoles() {
  try {
    const data = await fetchRbacRoles();
    if (data && Array.isArray(data.roles)) {
      data.roles.forEach((item) => {
        if (item && item.role) {
          state.rolesMap[item.role] = item;
        }
      });
    }
  } catch {
    // 使用内置兜底元数据
  }
  syncRoleDependentStaticUI();
}

/* ==================== 顶部动态告警细条与企业门户视图 ==================== */

function updateTopAlertBanner(overview) {
  const bar = document.getElementById("top-alert-bar");
  const textEl = document.getElementById("top-alert-text");
  if (!bar || !textEl || !overview) return;

  const lowCount = Number(overview.low_stock_count || 0);
  if (lowCount <= 0 || state.alertDismissed) {
    bar.classList.add("hidden");
    return;
  }

  const canRestock = Boolean(overview.can_initiate_restock);
  const estStr = formatMoney(overview.estimated_restock_total || 0);
  if (canRestock) {
    textEl.textContent = `当前 ${lowCount} 款核心硬件低于安全库存（缺口补齐估算 ¥${estStr}） · 立即前往 AI 智控生成补货审批单 >`;
  } else {
    textEl.textContent = `当前 ${lowCount} 款核心硬件低于安全库存 · 立即前往 AI 智控查看公开库存缺口明细 >`;
  }
  bar.classList.remove("hidden");
}

async function loadPortalOverviewAndBanner() {
  try {
    const overview = await fetchPortalOverview();
    state.portalOverview = overview;
    updateTopAlertBanner(overview);
    renderPortalHardwareCard(overview);
  } catch (err) {
    const tbody = document.getElementById("portal-products-tbody");
    if (tbody) {
      tbody.innerHTML = `<tr><td colspan="5" class="empty-cell">读取商品库存摘要失败：${escapeHtml(err.message)}</td></tr>`;
    }
  }
}

function renderPortalHardwareCard(overview) {
  if (!overview) return;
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
    const p1 = pro14 ? `商务旗舰款库存 ${pro14.stock_qty} 件` : "";
    const p2 = air13
      ? `轻薄款库存 ${air13.stock_qty}/${air13.safety_stock} 件${air13.is_low_stock ? "（低于安全库存）" : ""}`
      : "";
    laptopLine.textContent = [p1, p2].filter(Boolean).join(" · ") || "在库正常";
  }

  const edgeLine = document.getElementById("showcase-edge-stock");
  if (edgeLine && edge100) {
    edgeLine.textContent = `单价 ¥${formatMoney(edge100.unit_price)} · 当前库存 ${edge100.stock_qty} 件（安全库存 ${edge100.safety_stock} 件）`;
  }

  const displayList =
    Array.isArray(overview.featured_products) && overview.featured_products.length > 0
      ? overview.featured_products
      : allProducts.slice(0, 6);

  const tbody = document.getElementById("portal-products-tbody");
  if (!tbody) return;

  tbody.innerHTML = displayList
    .map((item) => {
      const statusHtml = item.is_low_stock
        ? `<span class="status-inline is-low">缺口 ${escapeHtml(item.shortage_qty)} 件</span>`
        : `<span class="status-inline is-ok">库存充足</span>`;
      return `
        <tr>
          <td class="code-mono">${escapeHtml(item.sku)}</td>
          <td>${escapeHtml(item.name)}</td>
          <td class="num">¥${escapeHtml(formatMoney(item.unit_price))}</td>
          <td class="num">${escapeHtml(item.stock_qty)} / ${escapeHtml(item.safety_stock)} 件</td>
          <td>${statusHtml}</td>
        </tr>
      `;
    })
    .join("");
}

async function refreshKnowledgeSummaryForPortal() {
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
      if (ext in extCounts) {
        extCounts[ext] += 1;
      }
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
        .slice(0, 6)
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
  try {
    const res = await fetchWorkflowTickets({ limit: 100, offset: 0 });
    const items = Array.isArray(res.items) ? res.items : [];
    const draftCount = items.filter((t) => t.status === "draft").length;
    const pendingCount = items.filter((t) => t.status === "pending_approval").length;
    const actionableCount = draftCount + pendingCount;

    const draftEl = document.getElementById("portal-draft-count");
    if (draftEl) draftEl.textContent = String(draftCount);

    const pendingEl = document.getElementById("portal-pending-count");
    if (pendingEl) pendingEl.textContent = String(pendingCount);

    const navBadge = document.getElementById("nav-workflow-badge");
    if (navBadge) {
      navBadge.textContent = String(actionableCount);
      navBadge.classList.toggle("hidden", actionableCount === 0);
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

/* ==================== AI 智控：模式、会话抽屉与表结构抽屉 ==================== */

function setChatMode(mode) {
  const validModes = ["auto", "rag", "sql", "hybrid", "action", "chat"];
  const next = validModes.includes(mode) ? mode : "auto";
  state.chatMode = next;
  document.querySelectorAll("#chat-mode-selector .mode-tab").forEach((tab) => {
    tab.classList.toggle("is-active", tab.dataset.mode === next);
  });
}

function saveSessionId(id) {
  state.sessionId = id;
  try {
    localStorage.setItem(SESSION_STORAGE_KEY, id);
  } catch {
    // ignore
  }
}

function startNewChatSession() {
  if (state.isStreaming && state.abortController) {
    state.abortController.abort();
  }
  saveSessionId(generateSessionId());
  state.activeCharts.clear();
  const listEl = document.getElementById("chat-messages");
  if (listEl) listEl.innerHTML = "";
  document.getElementById("chat-empty-state")?.classList.remove("hidden");
  closeAllDrawers();
  document.getElementById("chat-input")?.focus();
}

async function refreshChatSessionsCount() {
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
  body.innerHTML = `<div class="empty-cell">正在同步历史会话...</div>`;

  const sessions = await refreshChatSessionsCount();
  if (sessions.length === 0) {
    body.innerHTML = `<div class="empty-cell">暂无历史对话记录</div>`;
    return;
  }

  body.innerHTML = sessions
    .map((s) => {
      const isCurrent = s.session_id === state.sessionId ? "is-current" : "";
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
        if (targetId === state.sessionId) {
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
    saveSessionId(sessionId);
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
  const meta = getRoleMeta();
  if (sub) sub.textContent = `${meta.display_name} · 可见业务表结构`;
  body.innerHTML = `<div class="empty-cell">正在读取业务库表结构...</div>`;

  try {
    const res = await fetchSqlSchema();
    const tables = Array.isArray(res.tables) ? res.tables : [];
    if (tables.length === 0) {
      body.innerHTML = `<div class="empty-cell">当前角色暂无可见业务表</div>`;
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
    wrapper.textContent = `安全策略拦截：${sqlResult.reject_reason || "请求超出当前只读或角色数据权限范围"}`;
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

    // 100% 中文化表头数据表格
    const tablePanel = document.createElement("div");
    tablePanel.className = "sql-table-panel";
    const ths = localizedCols.map((col) => `<th>${escapeHtml(col.label)}</th>`).join("");
    const trs = rows
      .map(
        (r) =>
          `<tr>${localizedCols
            .map((col) => {
              const cellVal = r[col.raw];
              return `<td>${escapeHtml(cellVal === null || cellVal === undefined ? "--" : cellVal)}</td>`;
            })
            .join("")}</tr>`
      )
      .join("");
    tablePanel.innerHTML = `<table class="clean-table"><thead><tr>${ths}</tr></thead><tbody>${trs}</tbody></table>`;
    wrapper.appendChild(tablePanel);

    // SVG 图表视图面板（采用内联分段按钮或自定义轻量下拉切换中文指标，彻底告别原生 select）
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
            // 导出文件表头同步采用中文化列名
            const cnColumns = localizedCols.map((c) => c.label);
            const cnRows = rows.map((r) => {
              const mapped = {};
              localizedCols.forEach((c) => {
                mapped[c.label] = r[c.raw];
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
      ? ` · 权限范围：${formatPureChineseScope(sqlResult.data_scope)}`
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

/* ==================== AI 智控：RAG 溯源按文件去重聚合参考条 ==================== */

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

  // 按文件名去重聚合，保留首次命中顺序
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
        ? `第 ${pages.join("、")} 页`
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

/* ==================== 审批工单卡片（去套娃、细分割线、宽松 2 列网格、常规字重） ==================== */

function renderTicketPayloadHtml(ticket) {
  const payload = ticket.payload || {};
  const type = ticket.ticket_type;

  if (type === "restock" && Array.isArray(payload.items) && payload.items.length > 0) {
    const rowsHtml = payload.items
      .map(
        (it) => `
          <tr>
            <td class="code-mono">${escapeHtml(it.sku)}</td>
            <td>${escapeHtml(it.name)}</td>
            <td class="num">${escapeHtml(it.stock_qty)} / ${escapeHtml(it.safety_stock)} 件</td>
            <td class="num">${escapeHtml(it.restock_qty)} 件</td>
            <td class="num">¥${escapeHtml(formatMoney(it.unit_price))}</td>
            <td class="num">¥${escapeHtml(formatMoney(it.estimated_amount))}</td>
          </tr>
        `
      )
      .join("");

    return `
      <div class="hitl-restock-section">
        <div class="table-responsive">
          <table class="clean-table">
            <thead>
              <tr>
                <th>商品编码</th>
                <th>缺货商品名称</th>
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
          <span>共 ${escapeHtml(payload.sku_count ?? payload.items.length)} 款缺货商品 · 合计补货 ${escapeHtml(payload.total_restock_qty ?? 0)} 件</span>
          <span>估算采购总额：<span style="color:var(--accent);font-weight:600;">¥${escapeHtml(formatMoney(payload.estimated_total_amount))}</span></span>
        </div>
        <div class="hitl-kv-grid">
          <div class="hitl-kv-item is-full">
            <span class="hitl-kv-label">制度分级审批依据</span>
            <span class="hitl-kv-val">${escapeHtml(formatPureChineseScope(payload.approval_rule || `按制度由 ${ticket.approver_role} 审批`))}</span>
          </div>
          <div class="hitl-kv-item is-full">
            <span class="hitl-kv-label">供应商交付时效要求</span>
            <span class="hitl-kv-val">${escapeHtml(formatPureChineseScope(payload.sla_requirement || "按标准采购交付时效执行"))}</span>
          </div>
        </div>
      </div>
    `;
  }

  if (type === "leave") {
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

  return `
    <div class="hitl-kv-grid">
      <div class="hitl-kv-item">
        <span class="hitl-kv-label">补卡日期与卡别</span>
        <span class="hitl-kv-val num">${escapeHtml(payload.fix_date || "--")} · ${escapeHtml(payload.punch_type || "补卡")}（${escapeHtml(payload.punch_time || "--")}）</span>
      </div>
      <div class="hitl-kv-item">
        <span class="hitl-kv-label">考勤场景与地点</span>
        <span class="hitl-kv-val">${escapeHtml(payload.scene || "外勤补卡")} · ${escapeHtml(payload.location_or_client || "--")}</span>
      </div>
      <div class="hitl-kv-item is-full">
        <span class="hitl-kv-label">补卡事由</span>
        <span class="hitl-kv-val">${escapeHtml(payload.reason || ticket.summary)}</span>
      </div>
      <div class="hitl-kv-item is-full">
        <span class="hitl-kv-label">考勤制度核对条款</span>
        <span class="hitl-kv-val">${escapeHtml(payload.policy_rule || "须在考勤异常发生后 3 个工作日内提交补卡申请")}</span>
      </div>
    </div>
  `;
}

function createHitlTicketElement(ticket, { inChat = true, onUpdated = null } = {}) {
  const card = document.createElement("article");
  card.className = "hitl-draft-card";
  card.setAttribute("data-hitl-card-ticket", ticket.ticket_no);
  card.setAttribute("data-ticket-json", JSON.stringify(ticket));

  const role = getCurrentRole();
  const isOwnerOrAdmin = role === "admin" || role === ticket.applicant_role;
  const isAdmin = role === "admin";
  const status = ticket.status || "draft";
  const typeLabel = TICKET_TYPE_LABELS[ticket.ticket_type] || "业务审批申请";
  const statusLabel = TICKET_STATUS_LABELS[status] || "处理中";
  const statusDotCls = TICKET_STATUS_DOT_CLASS[status] || "is-muted";
  const applicantMeta = getRoleMeta(ticket.applicant_role);

  let reviewNoteHtml = "";
  if (ticket.reviewer_comment || ticket.reviewer_role) {
    const reviewerName = getRoleMeta(ticket.reviewer_role || "admin").display_name;
    reviewNoteHtml = `
      <div class="hitl-review-note">
        审批意见（${escapeHtml(reviewerName)}）：${escapeHtml(ticket.reviewer_comment || "已处理")}
      </div>
    `;
  }

  let actionsHtml = "";
  if (status === "draft") {
    if (isOwnerOrAdmin) {
      actionsHtml = `
        <span style="font-size:12.5px;color:var(--text-tertiary);">当前为待确认草稿，核对无误后点击提交进入正式审批</span>
        <div class="hitl-btn-group">
          <button type="button" class="btn-rect btn-plain" data-wf-action="cancel">撤销草稿</button>
          <button type="button" class="btn-rect btn-primary" data-wf-action="confirm">确认提交审批</button>
        </div>
      `;
    } else {
      actionsHtml = `<span style="font-size:12.5px;color:var(--text-tertiary);">仅申请人（${escapeHtml(applicantMeta.display_name)}）或系统管理员可确认该草稿</span>`;
    }
  } else if (status === "pending_approval") {
    if (!inChat && isAdmin) {
      actionsHtml = `
        <div class="hitl-btn-group">
          ${isOwnerOrAdmin ? '<button type="button" class="btn-rect btn-plain" data-wf-action="cancel">撤销工单</button>' : ""}
        </div>
        <div class="admin-review-box">
          <input type="text" class="review-comment-input" data-review-comment placeholder="填写审批意见或驳回说明（选填）..." maxlength="300" />
          <button type="button" class="btn-rect btn-danger-soft" data-wf-action="reject">驳回</button>
          <button type="button" class="btn-rect btn-primary" data-wf-action="approve">批准</button>
        </div>
      `;
    } else {
      actionsHtml = `
        <span style="font-size:12.5px;color:var(--accent);">已提交至审批队列，等待${escapeHtml(ticket.approver_role)}审批</span>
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
    <h4 class="hitl-title">${escapeHtml(formatPureChineseScope(ticket.title))}</h4>
    <div class="hitl-meta-row num">
      <span>申请人：${escapeHtml(applicantMeta.display_name)}</span>
      <span>制度审批人：${escapeHtml(ticket.approver_role)}</span>
      <span>创建时间：${escapeHtml(formatShortTime(ticket.created_at))}</span>
    </div>
    <p class="hitl-summary-text">${escapeHtml(formatPureChineseScope(ticket.summary))}</p>
    ${renderTicketPayloadHtml(ticket)}
    ${reviewNoteHtml}
    <div class="hitl-actions-row">${actionsHtml}</div>
  `;

  const applyUpdatedTicket = async (updatedTicket, toastText) => {
    showToast(toastText);
    const freshCard = createHitlTicketElement(updatedTicket, { inChat, onUpdated });
    card.replaceWith(freshCard);
    document.querySelectorAll(`[data-hitl-card-ticket="${CSS.escape(updatedTicket.ticket_no)}"]`).forEach((el) => {
      if (el !== freshCard) {
        el.setAttribute("data-ticket-json", JSON.stringify(updatedTicket));
      }
    });
    await refreshWorkflowCounters();
    if (typeof onUpdated === "function") {
      onUpdated(updatedTicket);
    }
  };

  card.querySelectorAll("[data-wf-action]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const action = btn.getAttribute("data-wf-action");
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
            `审批单 ${ticket.ticket_no} 已${action === "approve" ? "批准" : "驳回"}`
          );
        }
      } catch (err) {
        btn.disabled = false;
        showToast(`操作失败：${err.message}`);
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
  if (state.isStreaming) return;
  const textarea = document.getElementById("chat-input");
  const message = String(rawInputText !== null ? rawInputText : textarea?.value || "").trim();
  if (!message) return;

  if (textarea && rawInputText === null) {
    textarea.value = "";
    textarea.style.height = "auto";
  }

  document.getElementById("chat-empty-state")?.classList.add("hidden");
  appendUserTurnElement(message);

  const container = document.getElementById("chat-messages");
  const turnEl = document.createElement("div");
  turnEl.className = "msg-turn-assistant";

  // 单行无边框极淡灰轨迹摘要条（彻底告别多个浮空胶囊框）
  const traceLine = document.createElement("div");
  traceLine.className = "trace-summary-line";
  const traceTextEl = document.createElement("span");
  traceTextEl.className = "trace-summary-text num";
  traceTextEl.textContent = "正在分析意图并调度执行...";
  traceLine.appendChild(traceTextEl);

  const planMount = document.createElement("div");
  const sqlMount = document.createElement("div");
  const hitlMount = document.createElement("div");
  const ragMount = document.createElement("div");

  const proseEl = document.createElement("div");
  proseEl.className = "assistant-prose";
  proseEl.innerHTML = `<span class="streaming-cursor"></span>`;

  const metricsMount = document.createElement("div");

  turnEl.append(traceLine, planMount, sqlMount, hitlMount, ragMount, proseEl, metricsMount);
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
      sessionId: state.sessionId,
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
          hitlMount.innerHTML = "";
          hitlMount.appendChild(createHitlTicketElement(evt.action_draft, { inChat: true }));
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
    refreshChatSessionsCount();
    if (currentRoute === "action") {
      refreshWorkflowCounters();
    }
  }
}

/* ==================== 视图 3：审批中心 ==================== */

async function loadWorkflowTicketsView() {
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
      listEl.innerHTML = `<div class="bento-card empty-cell">当前筛选条件下暂无审批工单，可点击右上角按钮发起业务申请。</div>`;
      return;
    }

    listEl.innerHTML = "";
    items.forEach((ticket) => {
      const cardEl = createHitlTicketElement(ticket, {
        inChat: false,
        onUpdated: () => {
          if (state.workflowFilterStatus) {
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

    const roleMeta = getRoleMeta();
    const canDelete = Boolean(roleMeta.permissions.knowledge_delete);

    grid.innerHTML = docs
      .map((doc) => {
        const badge = getExtBadgeInfo(doc.filename);
        const fileInfo = filesMap.get(doc.filename);
        const timeStr = fileInfo ? formatShortTime(fileInfo.updated_at) : "预置标准制度";
        const sizeStr = fileInfo ? `${fileInfo.size_kb} KB · ` : "";
        const stem = doc.filename.replace(/\.[^.]+$/, "");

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
              <button
                type="button"
                class="btn-rect ${canDelete ? "btn-plain" : "btn-plain"}"
                data-del-doc="${escapeHtml(doc.doc_id)}"
                data-del-name="${escapeHtml(doc.filename)}"
                ${canDelete ? "" : 'disabled title="当前角色无删除知识库文档权限"'}
              >
                删除
              </button>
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
  const roleMeta = getRoleMeta();
  if (!roleMeta.permissions.knowledge_upload) {
    showToast("当前角色无上传知识库文档权限");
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

/* ==================== 视图 5：安全审计与运行监控（100% 中文呈现） ==================== */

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
    east_manager: "华东销售经理",
    staff: "普通员工",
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
      <td>${escapeHtml(getRoleMeta(log.user_role).display_name)}</td>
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
              ? `<div style="color:var(--status-danger);">拦截原因说明：${escapeHtml(formatPureChineseScope(log.block_reason))}</div>`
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
  if (getCurrentRole() !== "admin") {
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

  document.getElementById("top-alert-action")?.addEventListener("click", () => {
    const canRestock = getCurrentRole() !== "staff";
    if (canRestock) {
      jumpToAssistantAndAsk("请根据当前低于安全库存的缺货商品生成采购补货申请草稿", "action");
    } else {
      jumpToAssistantAndAsk("请列出当前低于安全库存的缺货商品名称、单价与缺口数量", "sql");
    }
  });
  document.getElementById("top-alert-close")?.addEventListener("click", () => {
    state.alertDismissed = true;
    document.getElementById("top-alert-bar")?.classList.add("hidden");
  });

  document.getElementById("portal-restock-btn")?.addEventListener("click", () => {
    jumpToAssistantAndAsk("请根据当前低于安全库存的缺货商品生成采购补货申请草稿", "action");
  });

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

  document.querySelectorAll("[data-quick-prompt]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const prompt = btn.getAttribute("data-quick-prompt");
      const mode = btn.getAttribute("data-quick-mode") || "auto";
      jumpToAssistantAndAsk(prompt, mode);
    });
  });

  // 顶栏角色切换菜单与页面空白点击自动收起（同时管理自定义下拉菜单）
  const roleTrigger = document.getElementById("role-trigger-btn");
  const roleDropdown = document.getElementById("role-dropdown");
  roleTrigger?.addEventListener("click", (ev) => {
    ev.stopPropagation();
    document.querySelectorAll(".custom-dropdown-menu").forEach((m) => m.classList.add("hidden"));
    const hidden = roleDropdown?.classList.toggle("hidden");
    roleTrigger.setAttribute("aria-expanded", hidden ? "false" : "true");
  });
  document.addEventListener("click", (ev) => {
    if (!ev.target.closest("#role-switcher")) {
      roleDropdown?.classList.add("hidden");
      roleTrigger?.setAttribute("aria-expanded", "false");
    }
    if (!ev.target.closest(".custom-dropdown")) {
      document.querySelectorAll(".custom-dropdown-menu").forEach((m) => m.classList.add("hidden"));
    }
  });

  document.getElementById("theme-toggle-btn")?.addEventListener("click", () => {
    applyTheme(state.theme === "dark" ? "light" : "dark");
  });

  // AI 智控：一体式输入盒内部模式切换、自适应高度、回车发送与停止生成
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

  // 审批中心无框底线 Tab 与分段类型切换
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

  // 知识库点击与拖拽上传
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
    if (getRoleMeta().permissions.knowledge_upload) {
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

  // 审计页自定义轻量下拉菜单绑定与分页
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

  let savedSession = "";
  try {
    savedSession = localStorage.getItem(SESSION_STORAGE_KEY) || "";
  } catch {
    savedSession = "";
  }
  saveSessionId(savedSession || generateSessionId());

  bindGlobalEvents();
  await initRbacRoles();
  await Promise.allSettled([
    refreshHealthStatus(),
    refreshPortalData(),
    refreshChatSessionsCount(),
  ]);
}

document.addEventListener("DOMContentLoaded", bootstrapApp);
