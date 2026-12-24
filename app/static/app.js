/**
 * 星云智控 · Nebula AI 前端交互核心脚本
 * 零外部依赖 · 原生 ES6+ · 100% 对齐 FastAPI 后端 API 与 SSE 事件协议
 */

(() => {
  "use strict";

  /* ========================================================================
     1. 常量配置与全局状态
     ======================================================================== */
  const STORAGE_KEYS = {
    THEME: "nebula_theme",
    SESSION_ID: "nebula_session_id",
  };

  const ALLOWED_UPLOAD_EXTS = [".txt", ".md", ".pdf"];
  const MAX_UPLOAD_BYTES = 10 * 1024 * 1024; // 10MB

  const MODE_PLACEHOLDERS = {
    auto: "输入企业制度疑问或实时业务数据问题，系统将自动调度最合适的能力…",
    rag: "输入企业规章、差旅报销、考勤或制度相关问题…",
    sql: "输入业务库统计问题，例如库存预警、各部门销售额或订单明细…",
    chat: "开启自由多轮对话，支持结合上文继续追问与总结…",
  };

  const state = {
    sessionId: "",
    chatMode: "auto",
    isStreaming: false,
    abortController: null,
    activeDrawer: null,
    isUploading: false,
    confirmDeleteDocId: null,
    documents: [],
    schemaLoaded: false,
  };

  /* ========================================================================
     2. 内联线性 SVG 图标库（统一 1.5px 描边，拒绝 Emoji 图标）
     ======================================================================== */
  const ICONS = {
    rag: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M4.2 5.2C4.2 4.1 5.1 3.2 6.2 3.2H15.8V15.4H6.2C5.1 15.4 4.2 16.2 4.2 17.2V5.2Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M7.6 6.8H12.6M7.6 9.8H11.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    sql: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><ellipse cx="10" cy="5.2" rx="5.6" ry="2.1" stroke="currentColor" stroke-width="1.5"/><path d="M4.4 5.2V14.8C4.4 16 6.9 16.9 10 16.9C13.1 16.9 15.6 16 15.6 14.8V5.2" stroke="currentColor" stroke-width="1.5"/><path d="M4.4 10C4.4 11.2 6.9 12.1 10 12.1C13.1 12.1 15.6 11.2 15.6 10" stroke="currentColor" stroke-width="1.5"/></svg>`,
    chat: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M4 9.5C4 6.2 6.7 3.8 10 3.8C13.3 3.8 16 6.2 16 9.5C16 12.8 13.3 15.2 10 15.2C9 15.2 8 15 7.2 14.6L4.2 15.8L5 13C4.4 12 4 10.8 4 9.5Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>`,
    rejected: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M10 2.8L15.8 5.2V9.8C15.8 13.5 13.3 16 10 17.2C6.7 16 4.2 13.5 4.2 9.8V5.2L10 2.8Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M10 7.2V10.6M10 13.2H10.01" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    spark: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M10 3L11.7 8.3L17 10L11.7 11.7L10 17L8.3 11.7L3 10L8.3 8.3L10 3Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>`,
    chevron: `<svg class="trace-chevron" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M5.5 7.8L10 12.3L14.5 7.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    copy: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><rect x="7" y="7" width="9" height="9.5" rx="2" stroke="currentColor" stroke-width="1.5"/><path d="M13 7V5.2C13 4.3 12.3 3.5 11.3 3.5H5.7C4.8 3.5 4 4.3 4 5.2V11.3C4 12.3 4.8 13 5.7 13H7" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    check: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M4.8 10.4L8.4 14L15.4 6.6" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    code: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M7.2 6.2L3.5 10L7.2 13.8M12.8 6.2L16.5 10L12.8 13.8M11 4.8L9 15.2" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    doc: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M6 3.2H11.6L15.5 7.1V15.8C15.5 16.4 15 16.8 14.4 16.8H6C5.4 16.8 5 16.4 5 15.8V4.2C5 3.6 5.4 3.2 6 3.2Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M11.5 3.4V7.2H15.3" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/></svg>`,
    trash: `<svg class="ui-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M4 5.8H16M7.6 5.8V4.3C7.6 3.7 8.1 3.2 8.7 3.2H11.3C11.9 3.2 12.4 3.7 12.4 4.3V5.8M5.8 5.8L6.4 15.4C6.5 16.2 7.1 16.8 7.9 16.8H12.1C12.9 16.8 13.5 16.2 13.6 15.4L14.2 5.8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    toastSuccess: `<svg class="ui-icon toast-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="7" stroke="currentColor" stroke-width="1.5"/><path d="M7.1 10.2L9.1 12.2L13.1 8" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/></svg>`,
    toastInfo: `<svg class="ui-icon toast-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="7" stroke="currentColor" stroke-width="1.5"/><path d="M10 9.2V13.4M10 6.8H10.01" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/></svg>`,
    toastWarning: `<svg class="ui-icon toast-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><path d="M10 3.6L16.8 15.6H3.2L10 3.6Z" stroke="currentColor" stroke-width="1.5" stroke-linejoin="round"/><path d="M10 8.2V11.3M10 13.5H10.01" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
    toastError: `<svg class="ui-icon toast-icon" viewBox="0 0 20 20" fill="none" aria-hidden="true"><circle cx="10" cy="10" r="7" stroke="currentColor" stroke-width="1.5"/><path d="M7.5 7.5L12.5 12.5M12.5 7.5L7.5 12.5" stroke="currentColor" stroke-width="1.5" stroke-linecap="round"/></svg>`,
  };

  /* ========================================================================
     3. DOM 引用缓存
     ======================================================================== */
  const dom = {
    body: document.body,
    brandHome: document.getElementById("brand-home"),
    healthTrigger: document.getElementById("health-trigger"),
    healthDot: document.getElementById("health-dot"),
    healthLabel: document.getElementById("health-label"),
    healthUpdated: document.getElementById("health-updated"),
    healthFastapi: document.getElementById("health-fastapi"),
    healthRedis: document.getElementById("health-redis"),
    healthMysql: document.getElementById("health-mysql"),
    healthMessage: document.getElementById("health-message"),

    btnKnowledge: document.getElementById("btn-knowledge"),
    knowledgeBadge: document.getElementById("knowledge-badge"),
    btnSchema: document.getElementById("btn-schema"),
    btnNewChat: document.getElementById("btn-new-chat"),
    btnClearHistory: document.getElementById("btn-clear-history"),
    btnTheme: document.getElementById("btn-theme"),

    toastStack: document.getElementById("toast-stack"),
    chatViewport: document.getElementById("chat-viewport"),
    chatStream: document.getElementById("chat-stream"),

    composerForm: document.getElementById("composer-form"),
    chatInput: document.getElementById("chat-input"),
    btnSend: document.getElementById("btn-send"),
    modeSelector: document.getElementById("mode-selector"),
    modeSlider: document.getElementById("mode-slider"),
    modeOptions: Array.from(document.querySelectorAll(".mode-option")),
    promptChips: Array.from(document.querySelectorAll(".prompt-chip")),

    drawerBackdrop: document.getElementById("drawer-backdrop"),
    drawerKnowledge: document.getElementById("drawer-knowledge"),
    drawerSchema: document.getElementById("drawer-schema"),
    btnRefreshKnowledge: document.getElementById("btn-refresh-knowledge"),
    btnRefreshSchema: document.getElementById("btn-refresh-schema"),
    closeDrawerBtns: Array.from(document.querySelectorAll("[data-close-drawer]")),

    knowledgeSummary: document.getElementById("knowledge-summary"),
    knowledgeList: document.getElementById("knowledge-list"),
    uploadDropzone: document.getElementById("upload-dropzone"),
    knowledgeFileInput: document.getElementById("knowledge-file-input"),
    uploadCopy: document.getElementById("upload-copy"),
    uploadProgress: document.getElementById("upload-progress"),
    uploadProgressText: document.getElementById("upload-progress-text"),

    schemaSummary: document.getElementById("schema-summary"),
    schemaList: document.getElementById("schema-list"),
  };

  /* ========================================================================
     4. 安全转义与工具函数
     ======================================================================== */
  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function sanitizeUrl(rawUrl) {
    const trimmed = String(rawUrl || "").trim();
    if (/^(https?:\/\/|mailto:)/i.test(trimmed)) {
      return trimmed;
    }
    return null;
  }

  function generateSessionId() {
    let randomPart = "";
    if (window.crypto && typeof window.crypto.getRandomValues === "function") {
      const bytes = new Uint8Array(6);
      window.crypto.getRandomValues(bytes);
      randomPart = Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
    } else {
      randomPart = Math.random().toString(16).slice(2, 12);
    }
    return `web-${Date.now().toString(36)}-${randomPart}`;
  }

  function loadOrCreateSessionId() {
    try {
      const existing = localStorage.getItem(STORAGE_KEYS.SESSION_ID);
      if (existing && existing.trim()) {
        return existing.trim();
      }
    } catch (_) {}
    const fresh = generateSessionId();
    saveSessionId(fresh);
    return fresh;
  }

  function saveSessionId(sessionId) {
    try {
      localStorage.setItem(STORAGE_KEYS.SESSION_ID, sessionId);
    } catch (_) {}
  }

  function formatTimeNow() {
    const now = new Date();
    const hh = String(now.getHours()).padStart(2, "0");
    const mm = String(now.getMinutes()).padStart(2, "0");
    const ss = String(now.getSeconds()).padStart(2, "0");
    return `${hh}:${mm}:${ss}`;
  }

  function getFileExtension(filename) {
    const idx = String(filename || "").lastIndexOf(".");
    return idx >= 0 ? filename.slice(idx).toLowerCase() : "";
  }

  async function copyToClipboard(text) {
    if (navigator.clipboard && window.isSecureContext) {
      await navigator.clipboard.writeText(text);
      return;
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    document.execCommand("copy");
    document.body.removeChild(ta);
  }

  /* ========================================================================
     5. 顶部轻提示（Toast）
     ======================================================================== */
  function showToast(message, type = "info", duration = 3200) {
    const iconMap = {
      success: ICONS.toastSuccess,
      info: ICONS.toastInfo,
      warning: ICONS.toastWarning,
      error: ICONS.toastError,
    };

    const el = document.createElement("div");
    el.className = `toast-item toast-${type}`;
    el.innerHTML = `${iconMap[type] || ICONS.toastInfo}<span>${escapeHtml(message)}</span>`;
    dom.toastStack.appendChild(el);

    // 控制同时展示数量，保持顶部清爽
    while (dom.toastStack.children.length > 3) {
      dom.toastStack.firstChild.remove();
    }

    window.setTimeout(() => {
      el.classList.add("is-leaving");
      window.setTimeout(() => el.remove(), 260);
    }, duration);
  }

  /* ========================================================================
     6. 轻量纯 JS SQL 关键字高亮（严格先转义防 XSS）
     ======================================================================== */
  const SQL_KEYWORDS = new Set([
    "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "RIGHT", "INNER", "OUTER", "FULL",
    "CROSS", "ON", "AS", "GROUP", "BY", "ORDER", "LIMIT", "OFFSET", "HAVING",
    "AND", "OR", "NOT", "IN", "IS", "NULL", "BETWEEN", "LIKE", "CASE", "WHEN",
    "THEN", "ELSE", "END", "DISTINCT", "DESC", "ASC", "WITH", "RECURSIVE",
    "UNION", "ALL", "EXISTS", "TRUE", "FALSE", "OVER", "PARTITION", "USING",
  ]);

  const SQL_FUNCTIONS = new Set([
    "COUNT", "SUM", "AVG", "MIN", "MAX", "COALESCE", "IFNULL", "NULLIF",
    "ROUND", "FLOOR", "CEIL", "ABS", "CAST", "CONVERT", "DATE_FORMAT",
    "YEAR", "MONTH", "DAY", "CURDATE", "NOW", "CONCAT", "SUBSTRING",
    "SUBSTR", "LENGTH", "LOWER", "UPPER", "TRIM", "IF", "ROW_NUMBER",
    "RANK", "DENSE_RANK",
  ]);

  function highlightSql(rawSql) {
    const source = String(rawSql || "");
    const tokenRe = /'(?:\\.|''|[^'\\])*'|`(?:``|[^`])*`|\b\d+(?:\.\d+)?\b|\b[A-Za-z_][A-Za-z0-9_]*\b/g;
    let out = "";
    let lastIndex = 0;
    let match;

    while ((match = tokenRe.exec(source)) !== null) {
      if (match.index > lastIndex) {
        out += escapeHtml(source.slice(lastIndex, match.index));
      }
      const token = match[0];
      const escaped = escapeHtml(token);

      if (token.startsWith("'")) {
        out += `<span class="sql-str">${escaped}</span>`;
      } else if (token.startsWith("`")) {
        out += `<span class="sql-ident">${escaped}</span>`;
      } else if (/^\d/.test(token)) {
        out += `<span class="sql-num">${escaped}</span>`;
      } else {
        const upper = token.toUpperCase();
        if (SQL_KEYWORDS.has(upper)) {
          out += `<span class="sql-kw">${escaped}</span>`;
        } else if (SQL_FUNCTIONS.has(upper)) {
          out += `<span class="sql-fn">${escaped}</span>`;
        } else {
          out += escaped;
        }
      }
      lastIndex = tokenRe.lastIndex;
    }

    if (lastIndex < source.length) {
      out += escapeHtml(source.slice(lastIndex));
    }
    return out;
  }

  /* ========================================================================
     7. 纯 JS 安全 Markdown 渲染器（零外部依赖 · 防 XSS · 支持 GFM 表格）
     ======================================================================== */
  function renderInlineMarkdown(rawText) {
    const text = String(rawText || "");
    // 优先拆分行内代码，保护其中的符号不被误解析
    const parts = text.split(/(`[^`\n]+`)/g);

    return parts
      .map((part, index) => {
        if (index % 2 === 1) {
          const codeBody = part.slice(1, -1);
          return `<code class="md-inline-code">${escapeHtml(codeBody)}</code>`;
        }

        // 先对原始普通文本做 HTML 转义，彻底杜绝 XSS 注入
        let safe = escapeHtml(part);

        // 安全超链接 [文本](https://...)
        safe = safe.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (full, label, rawHref) => {
          const decodedHref = rawHref.replace(/&amp;/g, "&");
          const validHref = sanitizeUrl(decodedHref);
          if (!validHref) return full;
          return `<a href="${escapeHtml(validHref)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
        });

        // 删除线 ~~text~~
        safe = safe.replace(/~~([^~\n]+?)~~/g, "<del>$1</del>");

        // 加粗 **text**
        safe = safe.replace(/\*\*([^*\n]+?)\*\*/g, "<strong>$1</strong>");

        // 斜体 *text*（避免误伤数学乘号或蛇形字段名）
        safe = safe.replace(/\*([^*\n]+?)\*/g, "<em>$1</em>");

        return safe;
      })
      .join("");
  }

  function splitTableRow(line) {
    let trimmed = line.trim();
    if (trimmed.startsWith("|")) trimmed = trimmed.slice(1);
    if (trimmed.endsWith("|")) trimmed = trimmed.slice(0, -1);
    return trimmed.split(/(?<!\\)\|/).map((cell) => cell.replace(/\\\|/g, "|").trim());
  }

  function isTableDelimiterLine(line) {
    const trimmed = line.trim();
    if (!trimmed.includes("-")) return false;
    const cells = splitTableRow(trimmed);
    if (cells.length === 0) return false;
    // 要求至少 2 列，或首尾均有竖线的单列表格
    if (cells.length === 1 && !(trimmed.startsWith("|") && trimmed.endsWith("|"))) {
      return false;
    }
    return cells.every((cell) => /^:?-{3,}:?$/.test(cell));
  }

  function parseTableAlignments(delimiterLine) {
    return splitTableRow(delimiterLine).map((cell) => {
      const starts = cell.startsWith(":");
      const ends = cell.endsWith(":");
      if (starts && ends) return "center";
      if (ends) return "right";
      return "left";
    });
  }

  function renderCodeBlockHtml(lang, rawCode) {
    const cleanLang = (lang || "").trim().toLowerCase();
    const labelText = cleanLang ? cleanLang.toUpperCase() : "CODE";
    const bodyHtml = cleanLang === "sql" ? highlightSql(rawCode) : escapeHtml(rawCode);

    return (
      `<div class="md-code-block">` +
      `<div class="terminal-bar">` +
      `<span class="terminal-label"><span class="terminal-dots" aria-hidden="true"><i></i><i></i><i></i></span>${escapeHtml(labelText)}</span>` +
      `<button type="button" class="copy-code-btn" data-copy-code>${ICONS.copy}<span>复制代码</span></button>` +
      `</div>` +
      `<pre><code>${bodyHtml}</code></pre>` +
      `</div>`
    );
  }

  function renderBlocks(lines) {
    const htmlParts = [];
    let i = 0;

    while (i < lines.length) {
      const line = lines[i];
      const trimmed = line.trim();

      if (!trimmed) {
        i += 1;
        continue;
      }

      // 1. 围栏代码块 ```lang
      const fenceMatch = trimmed.match(/^```([a-zA-Z0-9_+-]*)\s*$/);
      if (fenceMatch) {
        const lang = fenceMatch[1] || "";
        const codeLines = [];
        i += 1;
        while (i < lines.length && !/^```\s*$/.test(lines[i].trim())) {
          codeLines.push(lines[i]);
          i += 1;
        }
        if (i < lines.length) i += 1; // 跳过结束 ```
        htmlParts.push(renderCodeBlockHtml(lang, codeLines.join("\n")));
        continue;
      }

      // 2. 标题 # ~ ######
      const headingMatch = trimmed.match(/^(#{1,6})\s+(.+)$/);
      if (headingMatch) {
        const level = headingMatch[1].length;
        htmlParts.push(`<h${level}>${renderInlineMarkdown(headingMatch[2])}</h${level}>`);
        i += 1;
        continue;
      }

      // 3. 分割线
      if (/^(?:[-*_]\s*){3,}$/.test(trimmed)) {
        htmlParts.push("<hr />");
        i += 1;
        continue;
      }

      // 4. GFM 表格（标题行 + 分隔行 + 数据行）
      if (
        line.includes("|") &&
        i + 1 < lines.length &&
        isTableDelimiterLine(lines[i + 1])
      ) {
        const headers = splitTableRow(line);
        const aligns = parseTableAlignments(lines[i + 1]);
        const bodyRows = [];
        i += 2;

        while (
          i < lines.length &&
          lines[i].trim() &&
          lines[i].includes("|") &&
          !/^```/.test(lines[i].trim())
        ) {
          bodyRows.push(splitTableRow(lines[i]));
          i += 1;
        }

        const theadHtml = headers
          .map((cell, idx) => {
            const align = aligns[idx] || "left";
            return `<th style="text-align:${align}">${renderInlineMarkdown(cell)}</th>`;
          })
          .join("");

        const tbodyHtml = bodyRows
          .map((row) => {
            const cols = headers.map((_, idx) => {
              const align = aligns[idx] || "left";
              return `<td style="text-align:${align}">${renderInlineMarkdown(row[idx] ?? "")}</td>`;
            });
            return `<tr>${cols.join("")}</tr>`;
          })
          .join("");

        htmlParts.push(
          `<div class="md-table-wrap"><table class="md-table"><thead><tr>${theadHtml}</tr></thead><tbody>${tbodyHtml}</tbody></table></div>`
        );
        continue;
      }

      // 5. 引用块 >
      if (/^>\s?/.test(trimmed)) {
        const quoteLines = [];
        while (i < lines.length && /^>\s?/.test(lines[i].trim())) {
          quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
          i += 1;
        }
        htmlParts.push(`<blockquote>${renderBlocks(quoteLines)}</blockquote>`);
        continue;
      }

      // 6. 无序列表
      if (/^\s*[-*+•]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*[-*+•]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*[-*+•]\s+/, ""));
          i += 1;
        }
        const liHtml = items.map((item) => `<li>${renderInlineMarkdown(item)}</li>`).join("");
        htmlParts.push(`<ul>${liHtml}</ul>`);
        continue;
      }

      // 7. 有序列表
      if (/^\s*\d+[.)]\s+/.test(line)) {
        const items = [];
        while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
          items.push(lines[i].replace(/^\s*\d+[.)]\s+/, ""));
          i += 1;
        }
        const liHtml = items.map((item) => `<li>${renderInlineMarkdown(item)}</li>`).join("");
        htmlParts.push(`<ol>${liHtml}</ol>`);
        continue;
      }

      // 8. 普通段落（遇到下一个块级语法起点即停止）
      const paraLines = [];
      while (i < lines.length) {
        const cur = lines[i];
        const curTrim = cur.trim();
        if (!curTrim) break;
        if (
          /^```/.test(curTrim) ||
          /^(#{1,6})\s+/.test(curTrim) ||
          /^(?:[-*_]\s*){3,}$/.test(curTrim) ||
          /^>\s?/.test(curTrim) ||
          /^\s*[-*+•]\s+/.test(cur) ||
          /^\s*\d+[.)]\s+/.test(cur) ||
          (cur.includes("|") && i + 1 < lines.length && isTableDelimiterLine(lines[i + 1]))
        ) {
          break;
        }
        paraLines.push(cur);
        i += 1;
      }

      if (paraLines.length > 0) {
        htmlParts.push(`<p>${paraLines.map(renderInlineMarkdown).join("<br />")}</p>`);
      } else {
        i += 1;
      }
    }

    return htmlParts.join("");
  }

  function renderMarkdown(rawText, { streaming = false } = {}) {
    const normalized = String(rawText || "").replace(/\r\n/g, "\n");
    if (!normalized) return "";

    let html = renderBlocks(normalized.split("\n"));
    if (streaming && html) {
      const cursor = `<span class="streaming-cursor" aria-hidden="true"></span>`;
      const tailTagRe = /(<\/(?:p|li|h[1-6]|blockquote)>)$/;
      if (tailTagRe.test(html)) {
        html = html.replace(tailTagRe, `${cursor}$1`);
      } else {
        html += cursor;
      }
    }
    return html;
  }

  /* ========================================================================
     8. 视图状态、主题与滑动模式选择器
     ======================================================================== */
  function setViewState(view) {
    if (dom.body.dataset.view === view) return;
    dom.body.dataset.view = view;
    window.requestAnimationFrame(updateModeSlider);
  }

  function toggleTheme() {
    const current = document.documentElement.getAttribute("data-theme") || "light";
    const next = current === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    try {
      localStorage.setItem(STORAGE_KEYS.THEME, next);
    } catch (_) {}
    showToast(next === "dark" ? "已切换至暗夜流金深色" : "已切换至晨光旗舰浅色", "info", 2000);
  }

  function updateModeSlider() {
    const activeBtn = dom.modeOptions.find((btn) => btn.dataset.mode === state.chatMode);
    if (!activeBtn || !dom.modeSlider) return;
    dom.modeSlider.style.width = `${activeBtn.offsetWidth}px`;
    dom.modeSlider.style.transform = `translateX(${activeBtn.offsetLeft}px)`;
  }

  function setChatMode(mode) {
    state.chatMode = mode;
    dom.modeOptions.forEach((btn) => {
      const active = btn.dataset.mode === mode;
      btn.classList.toggle("is-active", active);
      btn.setAttribute("aria-checked", String(active));
    });
    dom.chatInput.placeholder = MODE_PLACEHOLDERS[mode] || MODE_PLACEHOLDERS.auto;
    updateModeSlider();
  }

  function autoResizeTextarea() {
    dom.chatInput.style.height = "auto";
    const nextHeight = Math.min(dom.chatInput.scrollHeight, 168);
    dom.chatInput.style.height = `${Math.max(nextHeight, 28)}px`;
    updateSendButtonState();
  }

  function updateSendButtonState() {
    if (state.isStreaming) {
      dom.btnSend.disabled = false;
      dom.btnSend.classList.add("is-streaming");
      dom.btnSend.title = "停止生成";
      dom.btnSend.setAttribute("aria-label", "停止生成");
      return;
    }
    dom.btnSend.classList.remove("is-streaming");
    dom.btnSend.title = "发送 (Enter)";
    dom.btnSend.setAttribute("aria-label", "发送消息");
    dom.btnSend.disabled = dom.chatInput.value.trim().length === 0;
  }

  function isNearBottom() {
    const scrollBottom = window.scrollY + window.innerHeight;
    return document.documentElement.scrollHeight - scrollBottom < 160;
  }

  function scrollToBottom(smooth = true) {
    window.scrollTo({
      top: document.documentElement.scrollHeight,
      behavior: smooth ? "smooth" : "auto",
    });
  }

  /* ========================================================================
     9. 对话流 DOM 构建（用户气泡、AI 调度轨、RAG/SQL 溯源折叠）
     ======================================================================== */
  function appendUserMessage(content) {
    const row = document.createElement("article");
    row.className = "msg-row msg-user";

    const bubble = document.createElement("div");
    bubble.className = "user-bubble";
    bubble.textContent = content;

    row.appendChild(bubble);
    dom.chatStream.appendChild(row);
    return row;
  }

  function createAssistantMessage({ isHistory = false } = {}) {
    const row = document.createElement("article");
    row.className = "msg-row msg-assistant";

    const metaRail = document.createElement("div");
    metaRail.className = "ai-meta-rail";

    if (isHistory) {
      metaRail.innerHTML =
        `<span class="route-pill route-chat">${ICONS.spark}<span>历史会话 · Nebula AI</span></span>`;
    } else {
      metaRail.innerHTML =
        `<span class="route-pill route-thinking">${ICONS.spark}<span>智能调度中</span><span class="thinking-dots" aria-hidden="true"><i></i><i></i><i></i></span></span>`;
    }

    const traceStack = document.createElement("div");
    traceStack.className = "trace-stack";
    traceStack.hidden = true;

    const bodyEl = document.createElement("div");
    bodyEl.className = "ai-body";

    row.appendChild(metaRail);
    row.appendChild(traceStack);
    row.appendChild(bodyEl);
    dom.chatStream.appendChild(row);

    return { row, metaRail, traceStack, bodyEl, routeState: null };
  }

  function updateRoutePill(msgRefs, route, reason = "") {
    msgRefs.routeState = { route, reason };

    const metaMap = {
      rag: { cls: "route-rag", icon: ICONS.rag, label: "企业制度 · RAG" },
      sql: { cls: "route-sql", icon: ICONS.sql, label: "业务账本 · NL2SQL" },
      chat: { cls: "route-chat", icon: ICONS.chat, label: "通用对话 · Chat" },
      rejected: { cls: "route-rejected", icon: ICONS.rejected, label: "安全防线 · 已拦截越权操作" },
    };

    const meta = metaMap[route] || metaMap.chat;
    const reasonHtml = reason
      ? `<span class="route-reason" title="${escapeHtml(reason)}">${escapeHtml(reason)}</span>`
      : "";

    msgRefs.metaRail.innerHTML =
      `<span class="route-pill ${meta.cls}">${meta.icon}<span>${meta.label}</span></span>${reasonHtml}`;
  }

  function renderSourcesTrace(msgRefs, sources) {
    if (!Array.isArray(sources)) return;
    msgRefs.traceStack.hidden = false;

    if (sources.length === 0) {
      const emptyNote = document.createElement("div");
      emptyNote.className = "trace-card";
      emptyNote.innerHTML =
        `<div class="trace-toggle" style="cursor:default;">` +
        `<span class="trace-toggle-left">${ICONS.doc}<span class="trace-title">参考制度依据 · 0 条</span><span class="trace-meta-summary">知识库中未检索到匹配条款</span></span>` +
        `</div>`;
      msgRefs.traceStack.appendChild(emptyNote);
      return;
    }

    // 提炼去重文件名摘要
    const uniqueFiles = [];
    sources.forEach((item) => {
      const name = String(item.filename || "").trim();
      if (name && !uniqueFiles.includes(name)) uniqueFiles.push(name);
    });

    const cardsHtml = sources
      .map((item) => {
        const filename = escapeHtml(item.filename || "未命名制度文档");
        const pageTag =
          item.page !== null && item.page !== undefined
            ? `<span class="micro-tag micro-tag-rag">第 ${escapeHtml(item.page)} 页</span>`
            : "";
        const chunkIdx = Number.isInteger(item.chunk_index) ? item.chunk_index + 1 : 1;
        const chunkTag = `<span class="micro-tag">切片 #${chunkIdx}</span>`;
        const excerpt = escapeHtml(String(item.content || "").trim());

        return (
          `<div class="source-item">` +
          `<div class="source-item-head">` +
          `<span class="source-filename">${ICONS.doc}<span>${filename}</span></span>` +
          `<span class="source-tags">${pageTag}${chunkTag}</span>` +
          `</div>` +
          `<p class="source-excerpt">${excerpt}</p>` +
          `</div>`
        );
      })
      .join("");

    const card = document.createElement("div");
    card.className = "trace-card trace-sources";
    card.innerHTML =
      `<button type="button" class="trace-toggle" aria-expanded="false">` +
      `<span class="trace-toggle-left">${ICONS.doc}<span class="trace-title">参考制度依据 · ${sources.length} 条</span><span class="trace-meta-summary">${escapeHtml(uniqueFiles.join("、"))}</span></span>` +
      `${ICONS.chevron}` +
      `</button>` +
      `<div class="trace-body-wrap"><div class="trace-body-inner"><div class="source-list">${cardsHtml}</div></div></div>`;

    msgRefs.traceStack.appendChild(card);
  }

  function renderSqlTrace(msgRefs, sqlResult) {
    if (!sqlResult || typeof sqlResult !== "object") return;
    msgRefs.traceStack.hidden = false;

    const status = sqlResult.status || "unknown";
    const rowCount = Number.isFinite(sqlResult.row_count) ? sqlResult.row_count : 0;
    const rawSql = sqlResult.sql ? String(sqlResult.sql).trim() : "";
    const rejectReason = sqlResult.reject_reason ? String(sqlResult.reject_reason).trim() : "";

    // 若 SQL 被安全策略拦截，同步升级顶部状态胶囊为琥珀橙警示态
    if (status === "rejected") {
      updateRoutePill(
        msgRefs,
        "rejected",
        rejectReason || "检测到非只读或越权数据操作，已由安全策略拦截"
      );

      const card = document.createElement("div");
      card.className = "trace-card trace-rejected";
      card.innerHTML =
        `<button type="button" class="trace-toggle" aria-expanded="false">` +
        `<span class="trace-toggle-left">${ICONS.rejected}<span class="trace-title">只读安检门审计 · 已拦截执行</span><span class="trace-meta-summary">未向数据库下发任何语句</span></span>` +
        `${ICONS.chevron}` +
        `</button>` +
        `<div class="trace-body-wrap"><div class="trace-body-inner"><div class="security-audit-body">` +
        `<div class="security-audit-box"><strong>拦截说明：</strong>${escapeHtml(rejectReason || "系统仅开放受控只读查询，已拒绝高危或越权操作。")}</div>` +
        `</div></div></div>`;

      msgRefs.traceStack.appendChild(card);
      return;
    }

    // 正常执行或带 SQL 的溯源折叠（默认折叠）
    if (rawSql) {
      const truncatedHint = sqlResult.truncated ? "（已触发上限截断）" : "";
      const summaryText =
        status === "error"
          ? "只读执行遇到异常"
          : `只读查询完成${truncatedHint}`;

      const card = document.createElement("div");
      card.className = "trace-card trace-sql";
      card.innerHTML =
        `<button type="button" class="trace-toggle" aria-expanded="false">` +
        `<span class="trace-toggle-left">${ICONS.code}<span class="trace-title">查看执行 SQL · 命中 ${rowCount} 行</span><span class="trace-meta-summary">${escapeHtml(summaryText)}</span></span>` +
        `${ICONS.chevron}` +
        `</button>` +
        `<div class="trace-body-wrap"><div class="trace-body-inner"><div class="sql-terminal-wrap">` +
        `<div class="sql-terminal">` +
        `<div class="terminal-bar">` +
        `<span class="terminal-label"><span class="terminal-dots" aria-hidden="true"><i></i><i></i><i></i></span>MySQL · 只读执行</span>` +
        `<button type="button" class="copy-code-btn" data-copy-code>${ICONS.copy}<span>复制 SQL</span></button>` +
        `</div>` +
        `<pre class="sql-pre"><code>${highlightSql(rawSql)}</code></pre>` +
        `</div></div></div></div>`;

      msgRefs.traceStack.appendChild(card);
      return;
    }

    // 无 SQL 语句且执行异常的兜底折叠条
    if (status === "error") {
      const card = document.createElement("div");
      card.className = "trace-card";
      card.innerHTML =
        `<div class="trace-toggle" style="cursor:default;">` +
        `<span class="trace-toggle-left">${ICONS.code}<span class="trace-title">查库执行异常</span><span class="trace-meta-summary">${escapeHtml(rejectReason || "未能成功生成或执行 SQL")}</span></span>` +
        `</div>`;
      msgRefs.traceStack.appendChild(card);
    }
  }

  /* ========================================================================
     10. 统一 SSE 流式对话请求
     ======================================================================== */
  async function sendMessage(rawQuestion) {
    const question = String(rawQuestion || "").trim();
    if (!question || state.isStreaming) return;

    setViewState("chat");
    appendUserMessage(question);

    dom.chatInput.value = "";
    autoResizeTextarea();

    const msgRefs = createAssistantMessage({ isHistory: false });
    scrollToBottom(true);

    state.isStreaming = true;
    const controller = new AbortController();
    state.abortController = controller;
    updateSendButtonState();

    let fullText = "";
    let renderScheduled = false;
    let streamError = null;
    let stoppedByUser = false;

    const flushMarkdown = (streamingFlag) => {
      msgRefs.bodyEl.innerHTML = renderMarkdown(fullText, { streaming: streamingFlag });
      if (isNearBottom()) {
        scrollToBottom(false);
      }
    };

    const scheduleRender = () => {
      if (renderScheduled) return;
      renderScheduled = true;
      window.requestAnimationFrame(() => {
        renderScheduled = false;
        flushMarkdown(true);
      });
    };

    const handleSseLine = (rawLine) => {
      const line = rawLine.trim();
      if (!line || !line.startsWith("data:")) return false;

      const dataStr = line.slice(5).trim();
      if (dataStr === "[DONE]") {
        return true; // 流式结束
      }

      let event;
      try {
        event = JSON.parse(dataStr);
      } catch (_) {
        return false;
      }

      if (event.error) {
        streamError = String(event.error);
        return true;
      }

      if ("route" in event) {
        updateRoutePill(msgRefs, event.route, event.reason || "");
        return false;
      }

      if ("sources" in event) {
        renderSourcesTrace(msgRefs, event.sources);
        return false;
      }

      if ("sql_result" in event) {
        renderSqlTrace(msgRefs, event.sql_result);
        return false;
      }

      if (typeof event.content === "string" && event.content.length > 0) {
        fullText += event.content;
        scheduleRender();
      }
      return false;
    };

    try {
      const response = await fetch("/api/v1/chat/stream", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "text/event-stream",
        },
        body: JSON.stringify({
          session_id: state.sessionId,
          message: question,
          chat_mode: state.chatMode,
        }),
        signal: controller.signal,
      });

      if (!response.ok) {
        let detail = `请求失败（HTTP ${response.status}）`;
        try {
          const errJson = await response.json();
          if (errJson && errJson.detail) {
            detail = typeof errJson.detail === "string" ? errJson.detail : JSON.stringify(errJson.detail);
          }
        } catch (_) {}
        throw new Error(detail);
      }

      if (!response.body) {
        throw new Error("当前浏览器不支持流式响应读取");
      }

      const reader = response.body.getReader();
      const decoder = new TextDecoder("utf-8");
      let buffer = "";
      let finished = false;

      while (!finished) {
        const { value, done } = await reader.read();
        if (done) break;

        buffer += decoder.decode(value, { stream: true });
        const lines = buffer.split("\n");
        buffer = lines.pop() ?? "";

        for (const line of lines) {
          if (handleSseLine(line)) {
            finished = true;
            break;
          }
        }
      }

      // 处理流结束时残留的尾部缓冲行
      if (!finished && buffer.trim()) {
        handleSseLine(buffer);
      }

      if (streamError) {
        throw new Error(streamError);
      }

      // 渲染最终静止态正文（移除呼吸光标）
      if (fullText) {
        msgRefs.bodyEl.innerHTML = renderMarkdown(fullText, { streaming: false });
      } else {
        msgRefs.bodyEl.innerHTML = `<p style="color:var(--text-tertiary)">本次请求未返回文本内容。</p>`;
      }

      // 若未收到任何 route 事件（异常边界），补齐柔和状态胶囊
      if (!msgRefs.routeState) {
        updateRoutePill(msgRefs, "chat", "已完成回复");
      }
    } catch (err) {
      if (err && err.name === "AbortError") {
        stoppedByUser = true;
        if (fullText) {
          msgRefs.bodyEl.innerHTML = renderMarkdown(fullText, { streaming: false });
        } else {
          msgRefs.row.remove();
        }
        showToast("已停止本次回复生成", "info", 2200);
      } else {
        const errMsg =
          err instanceof TypeError
            ? "无法连接后端服务，请确认 FastAPI 服务正在运行"
            : String(err.message || "流式对话发生异常");

        showToast(errMsg, "error", 4200);

        if (!msgRefs.routeState) {
          msgRefs.metaRail.innerHTML =
            `<span class="route-pill route-rejected">${ICONS.rejected}<span>请求中断</span></span>`;
        }

        const bannerHtml =
          `<div class="ai-error-banner">${ICONS.toastError}<span>${escapeHtml(errMsg)}</span></div>`;
        if (fullText) {
          msgRefs.bodyEl.innerHTML = renderMarkdown(fullText, { streaming: false }) + bannerHtml;
        } else {
          msgRefs.bodyEl.innerHTML = bannerHtml;
        }
      }
    } finally {
      state.isStreaming = false;
      state.abortController = null;
      updateSendButtonState();
      if (!stoppedByUser && isNearBottom()) {
        scrollToBottom(false);
      }
      dom.chatInput.focus();
    }
  }

  /* ========================================================================
     11. 会话历史拉取、新建对话与清空记录
     ======================================================================== */
  async function loadSessionHistory() {
    try {
      const res = await fetch(
        `/api/v1/chat/history/${encodeURIComponent(state.sessionId)}`,
        { headers: { Accept: "application/json" } }
      );
      if (!res.ok) return;

      const data = await res.json();
      const messages = Array.isArray(data.messages) ? data.messages : [];
      if (messages.length === 0) {
        setViewState("welcome");
        return;
      }

      dom.chatStream.innerHTML = "";
      messages.forEach((msg) => {
        if (msg.role === "user") {
          appendUserMessage(msg.content || "");
        } else if (msg.role === "assistant") {
          const refs = createAssistantMessage({ isHistory: true });
          refs.bodyEl.innerHTML = renderMarkdown(msg.content || "", { streaming: false });
        }
      });

      setViewState("chat");
      window.requestAnimationFrame(() => scrollToBottom(false));
    } catch (_) {
      // Redis 离线或初次打开时静默停留在欢迎态
    }
  }

  function startNewConversation() {
    if (state.isStreaming && state.abortController) {
      state.abortController.abort();
    }
    state.sessionId = generateSessionId();
    saveSessionId(state.sessionId);
    dom.chatStream.innerHTML = "";
    dom.chatInput.value = "";
    autoResizeTextarea();
    setViewState("welcome");
    dom.chatInput.focus();
    showToast("已开启全新对话", "success", 2200);
  }

  async function clearCurrentHistory() {
    if (state.isStreaming) {
      showToast("正在生成回复，请稍候再清空记录", "warning", 2400);
      return;
    }

    try {
      const res = await fetch(
        `/api/v1/chat/history/${encodeURIComponent(state.sessionId)}`,
        {
          method: "DELETE",
          headers: { Accept: "application/json" },
        }
      );

      if (!res.ok) {
        let detail = `清空失败（HTTP ${res.status}）`;
        try {
          const err = await res.json();
          if (err && err.detail) detail = err.detail;
        } catch (_) {}
        throw new Error(detail);
      }

      const data = await res.json();
      dom.chatStream.innerHTML = "";
      dom.chatInput.value = "";
      autoResizeTextarea();
      setViewState("welcome");
      dom.chatInput.focus();
      showToast(data.message || "已清空当前会话记录", "success", 2600);
    } catch (err) {
      showToast(
        err instanceof TypeError ? "服务连接失败，无法清空历史记录" : err.message,
        "error",
        3600
      );
    }
  }

  /* ========================================================================
     12. 实时健康状态检测（/health）
     ======================================================================== */
  function setHealthRow(el, ok, okText, errText) {
    el.textContent = ok ? okText : errText;
    el.className = `health-val ${ok ? "is-ok" : "is-err"}`;
  }

  async function refreshHealth(manual = false) {
    dom.healthDot.className = "status-dot is-loading";

    try {
      const res = await fetch("/health", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!res.ok) {
        throw new Error(`HTTP ${res.status}`);
      }
      const data = await res.json();
      const redisOk = data.redis === "connected";
      const mysqlOk = data.mysql === "connected";
      const allOk = data.status === "ok" && redisOk && mysqlOk;

      dom.healthDot.className = `status-dot ${allOk ? "is-ok" : "is-degraded"}`;
      dom.healthLabel.textContent = allOk ? "运行正常" : "部分异常";
      dom.healthUpdated.textContent = `更新于 ${formatTimeNow()}`;
      setHealthRow(dom.healthFastapi, true, "运行正常", "连接异常");
      setHealthRow(dom.healthRedis, redisOk, "已连接", "未连接");
      setHealthRow(dom.healthMysql, mysqlOk, "已连接", "不可用");
      dom.healthMessage.textContent = data.message || (allOk ? "全部基础设施运行正常" : "存在依赖服务异常");

      if (manual) {
        showToast(allOk ? "服务健康检查正常" : dom.healthMessage.textContent, allOk ? "success" : "warning", 2400);
      }
    } catch (_) {
      dom.healthDot.className = "status-dot is-offline";
      dom.healthLabel.textContent = "服务离线";
      dom.healthUpdated.textContent = `检测于 ${formatTimeNow()}`;
      setHealthRow(dom.healthFastapi, false, "运行正常", "无法连接");
      setHealthRow(dom.healthRedis, false, "已连接", "未知");
      setHealthRow(dom.healthMysql, false, "已连接", "未知");
      dom.healthMessage.textContent = "无法连接 FastAPI 后端服务，请检查服务是否启动。";

      if (manual) {
        showToast("无法连接到后端服务", "error", 3200);
      }
    }
  }

  /* ========================================================================
     13. 右侧滑出式毛玻璃抽屉：知识库管理 & 业务库表结构
     ======================================================================== */
  function openDrawer(name) {
    state.activeDrawer = name;
    dom.drawerBackdrop.classList.add("is-visible");
    dom.drawerBackdrop.setAttribute("aria-hidden", "false");

    const panels = {
      knowledge: dom.drawerKnowledge,
      schema: dom.drawerSchema,
    };

    Object.entries(panels).forEach(([key, panel]) => {
      const open = key === name;
      panel.classList.toggle("is-open", open);
      panel.setAttribute("aria-hidden", String(!open));
    });

    if (name === "knowledge") {
      fetchKnowledgeDocuments();
    } else if (name === "schema") {
      fetchBusinessSchema(!state.schemaLoaded);
    }
  }

  function closeDrawer() {
    if (!state.activeDrawer) return;
    state.activeDrawer = null;
    state.confirmDeleteDocId = null;
    dom.drawerBackdrop.classList.remove("is-visible");
    dom.drawerBackdrop.setAttribute("aria-hidden", "true");
    dom.drawerKnowledge.classList.remove("is-open");
    dom.drawerKnowledge.setAttribute("aria-hidden", "true");
    dom.drawerSchema.classList.remove("is-open");
    dom.drawerSchema.setAttribute("aria-hidden", "true");
  }

  /* ---------- 知识库列表渲染与管理 ---------- */
  function renderKnowledgeList() {
    const docs = state.documents;
    if (!docs || docs.length === 0) {
      dom.knowledgeList.innerHTML =
        `<div class="drawer-empty">${ICONS.doc}<span>知识库暂无已入库文档<br />可将制度文件拖拽至上方区域快速入库</span></div>`;
      return;
    }

    dom.knowledgeList.innerHTML = docs
      .map((doc) => {
        const ext = getFileExtension(doc.filename).replace(".", "") || "doc";
        const extCls = ext === "pdf" ? "ext-pdf" : ext === "md" ? "ext-md" : "";
        const isConfirming = state.confirmDeleteDocId === doc.doc_id;
        const shortId = String(doc.doc_id || "").slice(0, 8);

        const actionsHtml = isConfirming
          ? `<button type="button" class="doc-confirm-btn" data-confirm-delete="${escapeHtml(doc.doc_id)}">确认删除</button>` +
            `<button type="button" class="doc-cancel-btn" data-cancel-delete>取消</button>`
          : `<button type="button" class="doc-del-btn" data-ask-delete="${escapeHtml(doc.doc_id)}" title="删除文档切片" aria-label="删除 ${escapeHtml(doc.filename)}">${ICONS.trash}</button>`;

        return (
          `<div class="doc-card">` +
          `<div class="doc-main">` +
          `<span class="doc-ext-badge ${extCls}">${escapeHtml(ext)}</span>` +
          `<div class="doc-info">` +
          `<p class="doc-name" title="${escapeHtml(doc.filename)}">${escapeHtml(doc.filename)}</p>` +
          `<p class="doc-meta"><span>${escapeHtml(doc.chunk_count)} 条切片</span><span class="doc-id-chip">ID ${escapeHtml(shortId)}</span></p>` +
          `</div>` +
          `</div>` +
          `<div class="doc-actions">${actionsHtml}</div>` +
          `</div>`
        );
      })
      .join("");
  }

  async function fetchKnowledgeDocuments(withSpin = false) {
    if (withSpin) dom.btnRefreshKnowledge.classList.add("is-spinning");

    try {
      const res = await fetch("/api/v1/knowledge/documents", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!res.ok) {
        let detail = `读取失败（HTTP ${res.status}）`;
        try {
          const err = await res.json();
          if (err && err.detail) detail = err.detail;
        } catch (_) {}
        throw new Error(detail);
      }

      const data = await res.json();
      state.documents = Array.isArray(data.documents) ? data.documents : [];
      dom.knowledgeBadge.textContent = String(data.total ?? state.documents.length);
      dom.knowledgeSummary.textContent = `共 ${data.total ?? 0} 份文档 · ${data.total_chunks ?? 0} 条向量切片`;
      renderKnowledgeList();
    } catch (err) {
      dom.knowledgeSummary.textContent = "知识库连接异常";
      dom.knowledgeList.innerHTML =
        `<div class="drawer-empty">${ICONS.toastError}<span>${escapeHtml(err.message || "无法加载已入库文档")}</span>` +
        `<button type="button" class="retry-btn" id="retry-knowledge-btn">重新加载</button></div>`;
      const retryBtn = document.getElementById("retry-knowledge-btn");
      if (retryBtn) retryBtn.addEventListener("click", () => fetchKnowledgeDocuments(true));
    } finally {
      if (withSpin) {
        window.setTimeout(() => dom.btnRefreshKnowledge.classList.remove("is-spinning"), 350);
      }
    }
  }

  function setUploadUiState(uploading, filename = "") {
    state.isUploading = uploading;
    dom.uploadDropzone.classList.toggle("is-uploading", uploading);
    dom.uploadCopy.hidden = uploading;
    dom.uploadProgress.hidden = !uploading;
    if (uploading) {
      dom.uploadProgressText.textContent = `正在解析并入库：${filename}`;
    }
  }

  async function handleFileUpload(file) {
    if (!file || state.isUploading) return;

    const ext = getFileExtension(file.name);
    if (!ALLOWED_UPLOAD_EXTS.includes(ext)) {
      showToast("仅支持上传 .txt / .md / .pdf 格式文档", "warning", 3200);
      return;
    }
    if (file.size === 0) {
      showToast("上传文件内容为空，请重新选择", "warning", 3000);
      return;
    }
    if (file.size > MAX_UPLOAD_BYTES) {
      showToast("单文件大小不能超过 10MB 上限", "warning", 3200);
      return;
    }

    setUploadUiState(true, file.name);

    try {
      const formData = new FormData();
      formData.append("file", file);

      const res = await fetch("/api/v1/knowledge/upload", {
        method: "POST",
        body: formData,
      });

      if (!res.ok) {
        let detail = `上传失败（HTTP ${res.status}）`;
        try {
          const err = await res.json();
          if (err && err.detail) detail = err.detail;
        } catch (_) {}
        throw new Error(detail);
      }

      const data = await res.json();
      const replacedTip =
        data.replaced_chunks > 0 ? `（已自动替换旧切片 ${data.replaced_chunks} 条）` : "";
      showToast(
        `已入库《${data.filename}》，生成 ${data.indexed_count} 条切片${replacedTip}`,
        "success",
        3800
      );
      await fetchKnowledgeDocuments();
    } catch (err) {
      showToast(err.message || "文档上传入库失败", "error", 4000);
    } finally {
      setUploadUiState(false);
      dom.knowledgeFileInput.value = "";
    }
  }

  async function handleDeleteDocument(docId) {
    try {
      const res = await fetch(
        `/api/v1/knowledge/documents/${encodeURIComponent(docId)}`,
        {
          method: "DELETE",
          headers: { Accept: "application/json" },
        }
      );
      if (!res.ok) {
        let detail = `删除失败（HTTP ${res.status}）`;
        try {
          const err = await res.json();
          if (err && err.detail) detail = err.detail;
        } catch (_) {}
        throw new Error(detail);
      }

      const data = await res.json();
      state.confirmDeleteDocId = null;
      showToast(data.message || "已移除文档向量切片", "success", 3000);
      await fetchKnowledgeDocuments();
    } catch (err) {
      showToast(err.message || "删除文档失败", "error", 3600);
    }
  }

  /* ---------- 业务库表结构卡片渲染 ---------- */
  function renderSchemaCards(data) {
    const tables = Array.isArray(data.tables) ? data.tables : [];
    dom.schemaSummary.textContent = `${data.database || "业务库"} · 共 ${data.table_count ?? tables.length} 张只读表`;

    if (tables.length === 0) {
      dom.schemaList.innerHTML =
        `<div class="drawer-empty">${ICONS.sql}<span>当前数据库暂未发现可查询的业务表</span></div>`;
      return;
    }

    dom.schemaList.innerHTML = tables
      .map((table) => {
        const columns = Array.isArray(table.columns) ? table.columns : [];
        const colsHtml = columns
          .map((col) => {
            const tags = [];
            if (col.column_key === "PRI") {
              tags.push(`<span class="col-key-tag col-key-pk">PK</span>`);
            } else if (col.column_key === "UNI") {
              tags.push(`<span class="col-key-tag col-key-uni">UNIQUE</span>`);
            }
            if (col.foreign_key) {
              tags.push(
                `<span class="col-key-tag col-key-fk">FK → ${escapeHtml(col.foreign_key)}</span>`
              );
            }

            const commentHtml = col.column_comment
              ? `<p class="col-comment">${escapeHtml(col.column_comment)}</p>`
              : "";

            return (
              `<div class="col-row">` +
              `<div class="col-top">` +
              `<span class="col-name-wrap"><span class="col-name">${escapeHtml(col.column_name)}</span>${tags.join("")}</span>` +
              `<span class="col-type">${escapeHtml(col.column_type)}</span>` +
              `</div>` +
              commentHtml +
              `</div>`
            );
          })
          .join("");

        return (
          `<section class="table-card">` +
          `<header class="table-card-head">` +
          `<div class="table-title-wrap">` +
          `<h3 class="table-name">${escapeHtml(table.table_name)}</h3>` +
          `<p class="table-comment">${escapeHtml(table.table_comment || "业务基础数据表")}</p>` +
          `</div>` +
          `<span class="micro-tag micro-tag-accent">${columns.length} 字段</span>` +
          `</header>` +
          `<div class="col-list">${colsHtml}</div>` +
          `</section>`
        );
      })
      .join("");
  }

  async function fetchBusinessSchema(withSpin = false) {
    if (withSpin) dom.btnRefreshSchema.classList.add("is-spinning");

    try {
      const res = await fetch("/api/v1/sql/schema", {
        headers: { Accept: "application/json" },
        cache: "no-store",
      });
      if (!res.ok) {
        let detail = `读取表结构失败（HTTP ${res.status}）`;
        try {
          const err = await res.json();
          if (err && err.detail) detail = err.detail;
        } catch (_) {}
        throw new Error(detail);
      }

      const data = await res.json();
      state.schemaLoaded = true;
      renderSchemaCards(data);
    } catch (err) {
      dom.schemaSummary.textContent = "业务库连接异常";
      dom.schemaList.innerHTML =
        `<div class="drawer-empty">${ICONS.toastError}<span>${escapeHtml(err.message || "无法读取业务库表结构")}</span>` +
        `<button type="button" class="retry-btn" id="retry-schema-btn">重试读取</button></div>`;
      const retryBtn = document.getElementById("retry-schema-btn");
      if (retryBtn) retryBtn.addEventListener("click", () => fetchBusinessSchema(true));
    } finally {
      if (withSpin) {
        window.setTimeout(() => dom.btnRefreshSchema.classList.remove("is-spinning"), 350);
      }
    }
  }

  /* ========================================================================
     14. 全局事件绑定与初始化
     ======================================================================== */
  function bindEvents() {
    // 品牌点击平滑回顶并聚焦输入框
    dom.brandHome.addEventListener("click", (e) => {
      e.preventDefault();
      window.scrollTo({ top: 0, behavior: "smooth" });
      dom.chatInput.focus();
    });

    // 顶栏按钮事件
    dom.healthTrigger.addEventListener("click", () => refreshHealth(true));
    dom.btnTheme.addEventListener("click", toggleTheme);
    dom.btnKnowledge.addEventListener("click", () => openDrawer("knowledge"));
    dom.btnSchema.addEventListener("click", () => openDrawer("schema"));
    dom.btnNewChat.addEventListener("click", startNewConversation);
    dom.btnClearHistory.addEventListener("click", clearCurrentHistory);

    // 抽屉关闭与刷新
    dom.drawerBackdrop.addEventListener("click", closeDrawer);
    dom.closeDrawerBtns.forEach((btn) => btn.addEventListener("click", closeDrawer));
    dom.btnRefreshKnowledge.addEventListener("click", () => fetchKnowledgeDocuments(true));
    dom.btnRefreshSchema.addEventListener("click", () => fetchBusinessSchema(true));

    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && state.activeDrawer) {
        closeDrawer();
      }
    });

    // 滑动胶囊模式选择器
    dom.modeOptions.forEach((btn) => {
      btn.addEventListener("click", () => setChatMode(btn.dataset.mode || "auto"));
    });
    window.addEventListener("resize", updateModeSlider);

    // 表单提交与快捷键（兼容中文输入法组字）
    dom.composerForm.addEventListener("submit", (e) => {
      e.preventDefault();
      if (state.isStreaming && state.abortController) {
        state.abortController.abort();
        return;
      }
      sendMessage(dom.chatInput.value);
    });

    dom.chatInput.addEventListener("input", autoResizeTextarea);
    dom.chatInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
        e.preventDefault();
        if (!state.isStreaming && dom.chatInput.value.trim()) {
          sendMessage(dom.chatInput.value);
        }
      }
    });

    // 首屏快捷胶囊示例按钮（默认走当前模式，若在欢迎态点击直接发问）
    dom.promptChips.forEach((chip) => {
      chip.addEventListener("click", () => {
        const prompt = chip.dataset.prompt || "";
        if (!prompt || state.isStreaming) return;
        sendMessage(prompt);
      });
    });

    // 对话流事件委托：溯源折叠条 + 代码/SQL 一键复制
    dom.chatStream.addEventListener("click", async (e) => {
      const toggleBtn = e.target.closest(".trace-toggle");
      if (toggleBtn) {
        const card = toggleBtn.closest(".trace-card");
        if (card && card.querySelector(".trace-body-wrap")) {
          const isOpen = card.classList.toggle("is-open");
          toggleBtn.setAttribute("aria-expanded", String(isOpen));
        }
        return;
      }

      const copyBtn = e.target.closest("[data-copy-code]");
      if (copyBtn) {
        const container = copyBtn.closest(".sql-terminal, .md-code-block");
        const codeEl = container ? container.querySelector("pre code") : null;
        if (!codeEl) return;

        try {
          await copyToClipboard(codeEl.textContent || "");
          const originalHtml = copyBtn.innerHTML;
          copyBtn.classList.add("is-copied");
          copyBtn.innerHTML = `${ICONS.check}<span>已复制</span>`;
          window.setTimeout(() => {
            copyBtn.classList.remove("is-copied");
            copyBtn.innerHTML = originalHtml;
          }, 1800);
        } catch (_) {
          showToast("复制失败，请手动选中复制", "warning", 2400);
        }
      }
    });

    // 知识库拖拽与点击上传
    dom.uploadDropzone.addEventListener("click", () => {
      if (!state.isUploading) dom.knowledgeFileInput.click();
    });
    dom.uploadDropzone.addEventListener("keydown", (e) => {
      if ((e.key === "Enter" || e.key === " ") && !state.isUploading) {
        e.preventDefault();
        dom.knowledgeFileInput.click();
      }
    });
    dom.knowledgeFileInput.addEventListener("change", (e) => {
      const file = e.target.files && e.target.files[0];
      if (file) handleFileUpload(file);
    });

    ["dragenter", "dragover"].forEach((evt) => {
      dom.uploadDropzone.addEventListener(evt, (e) => {
        e.preventDefault();
        e.stopPropagation();
        if (!state.isUploading) dom.uploadDropzone.classList.add("is-dragover");
      });
    });

    dom.uploadDropzone.addEventListener("dragleave", (e) => {
      e.preventDefault();
      e.stopPropagation();
      if (!dom.uploadDropzone.contains(e.relatedTarget)) {
        dom.uploadDropzone.classList.remove("is-dragover");
      }
    });

    dom.uploadDropzone.addEventListener("drop", (e) => {
      e.preventDefault();
      e.stopPropagation();
      dom.uploadDropzone.classList.remove("is-dragover");
      if (state.isUploading) return;
      const file = e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0];
      if (file) handleFileUpload(file);
    });

    // 知识库文档列表事件委托（两步就地确认删除）
    dom.knowledgeList.addEventListener("click", (e) => {
      const askBtn = e.target.closest("[data-ask-delete]");
      if (askBtn) {
        state.confirmDeleteDocId = askBtn.getAttribute("data-ask-delete");
        renderKnowledgeList();
        return;
      }

      const cancelBtn = e.target.closest("[data-cancel-delete]");
      if (cancelBtn) {
        state.confirmDeleteDocId = null;
        renderKnowledgeList();
        return;
      }

      const confirmBtn = e.target.closest("[data-confirm-delete]");
      if (confirmBtn) {
        const docId = confirmBtn.getAttribute("data-confirm-delete");
        if (docId) {
          confirmBtn.disabled = true;
          confirmBtn.textContent = "删除中…";
          handleDeleteDocument(docId);
        }
      }
    });
  }

  async function init() {
    state.sessionId = loadOrCreateSessionId();
    bindEvents();
    setChatMode("auto");
    autoResizeTextarea();

    // 字体加载后重新对齐一次滑动胶囊位置
    window.requestAnimationFrame(updateModeSlider);
    if (document.fonts && document.fonts.ready) {
      document.fonts.ready.then(updateModeSlider).catch(() => {});
    }

    // 并行初始化基础设施状态、知识库角标计数与当前会话历史
    await Promise.all([
      refreshHealth(false),
      fetchKnowledgeDocuments(false),
      loadSessionHistory(),
    ]);

    // 每 60 秒静默刷新一次健康指示灯
    window.setInterval(() => {
      if (document.visibilityState === "visible") {
        refreshHealth(false);
      }
    }, 60000);
  }

  document.addEventListener("DOMContentLoaded", init);
})();
