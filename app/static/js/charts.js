/**
 * 星云智控 V0.9.1 原生 SVG 自适应图表、数据库字段中文化与高清图片导出引擎（零外部依赖）。
 *
 * 支持：
 * 1. 完整的业务数据库字段与常见查询别名中文映射词典（含词根自动兜底翻译）；
 * 2. 自动从查询结果（columns + rows）识别维度列与数值指标列；
 * 3. 绘制柱状图（bar）、折线图（line）、环形饼图（pie），坐标轴、图例与悬停提示全中文呈现；
 * 4. 自动适配浅色（Apple 科技蓝）与暗色（茅台流金）双主题并支持导出 2x 高清 PNG 图片。
 */

const SVG_NS = "http://www.w3.org/2000/svg";

const ID_LIKE_COL_RE = /^(id|.*_id|sku|order_no|demand_no|code)$/i;
const HAS_CHINESE_RE = /[\u4e00-\u9fa5]/;

/** 精确字段名中文映射词典（全部小写匹配，覆盖商品/订单/部门/各地区需求表全量字段） */
const EXACT_COLUMN_CN_MAP = {
  id: "编号",
  product_id: "商品编号",
  department_id: "部门编号",
  dept_id: "部门编号",
  order_id: "订单编号",
  demand_id: "需求编号",
  demand_no: "需求单号",
  sku: "商品编码",
  product_sku: "商品编码",
  product_name: "商品名称",
  prod_name: "商品名称",
  item_name: "商品名称",
  goods_name: "商品名称",
  category: "商品品类",
  product_category: "商品品类",
  unit_price: "单价(元)",
  catalog_unit_price: "目录单价(元)",
  quoted_unit_price: "意向单价(元)",
  quoted_price: "意向单价(元)",
  price: "单价(元)",
  avg_price: "平均单价(元)",
  avg_unit_price: "平均单价(元)",
  stock_qty: "当前库存",
  current_stock: "当前库存",
  available_stock: "当前库存",
  stock: "当前库存",
  total_stock: "总库存",
  safety_stock: "安全库存",
  safe_stock: "安全库存",
  shortage_qty: "缺口数量",
  shortage: "缺口数量",
  lack_qty: "缺口数量",
  deficit_qty: "缺口数量",
  gap_qty: "缺口数量",
  diff_qty: "缺口数量",
  requested_qty: "需求数量",
  total_requested_qty: "总需求数量",
  demand_qty: "需求数量",
  total_demand_qty: "总需求数量",
  fulfilled_qty: "已配货数量",
  total_fulfilled_qty: "已配货总量",
  remaining_qty: "未满足数量",
  unfulfilled_qty: "未满足数量",
  total_unfulfilled_qty: "未满足总量",
  pending_qty: "未满足数量",
  allocate_qty: "拟配货数量",
  allocated_qty: "已配货数量",
  total_allocate_qty: "配货总数",
  priority: "优先级",
  demand_priority: "优先级",
  demand_status: "需求状态",
  remark: "业务说明",
  restock_qty: "建议补货量",
  replenish_qty: "建议补货量",
  purchase_qty: "建议补货量",
  total_restock_qty: "合计补货量",
  restock_amount: "估算采购额(元)",
  estimated_amount: "估算采购额(元)",
  estimated_total_amount: "估算采购额(元)",
  estimated_restock_amount: "估算采购额(元)",
  purchase_amount: "估算采购额(元)",
  procurement_amount: "估算采购额(元)",
  shortage_amount: "缺口采购额(元)",
  subtotal: "小计金额(元)",
  stock_value: "库存货值(元)",
  inventory_value: "库存货值(元)",
  total_stock_value: "总库存货值(元)",
  department_name: "大区/部门",
  dept_name: "大区/部门",
  department: "大区/部门",
  department_region: "所属大区",
  region: "所属大区",
  area: "所属大区",
  manager: "部门负责人",
  manager_name: "部门负责人",
  order_no: "订单单号",
  order_code: "订单单号",
  customer_name: "客户名称",
  customer: "客户名称",
  client_name: "客户名称",
  completed_sales_amount: "销售额(元)",
  total_sales: "销售额(元)",
  total_sales_amount: "销售额(元)",
  sales_amount: "销售额(元)",
  total_amount: "销售额(元)",
  order_amount: "销售额(元)",
  total_order_amount: "销售额(元)",
  sum_amount: "销售额(元)",
  amount: "销售额(元)",
  revenue: "销售额(元)",
  total_revenue: "销售额(元)",
  avg_amount: "平均订单额(元)",
  avg_order_amount: "平均订单额(元)",
  average_amount: "平均订单额(元)",
  max_amount: "最高订单额(元)",
  min_amount: "最低订单额(元)",
  order_count: "订单数",
  orders_count: "订单数",
  total_orders: "订单数",
  completed_orders: "已完成订单数",
  completed_order_count: "已完成订单数",
  pending_orders: "待发货订单数",
  cancelled_orders: "已取消订单数",
  num_orders: "订单数",
  demand_count: "需求条数",
  open_demand_count: "待满足需求数",
  cnt: "记录数",
  count: "记录数",
  total_count: "总记录数",
  product_count: "商品数",
  sku_count: "商品种类数",
  low_stock_count: "缺货商品数",
  customer_count: "客户数",
  department_count: "部门数",
  dept_count: "部门数",
  sales_qty: "销量",
  total_qty: "销量",
  total_quantity: "销量",
  sold_qty: "销量",
  quantity: "销量",
  qty: "数量",
  status: "状态",
  order_status: "订单状态",
  order_date: "订单日期",
  order_month: "月份",
  month: "月份",
  ym: "年月",
  year: "年份",
  order_year: "年份",
  date: "日期",
  created_at: "创建时间",
  updated_at: "更新时间",
  ratio: "占比",
  share: "占比",
  percentage: "占比(%)",
  pct: "占比(%)",
};

/** 常见英文词根兜底中文映射表（应对大模型动态构造的组合别名） */
const TOKEN_ROOT_CN_MAP = {
  total: "合计",
  sum: "合计",
  avg: "平均",
  average: "平均",
  max: "最高",
  min: "最低",
  completed: "已完成",
  pending: "待处理",
  cancelled: "已取消",
  low: "低库存",
  safety: "安全",
  safe: "安全",
  shortage: "缺口",
  deficit: "缺口",
  lack: "缺口",
  gap: "缺口",
  demand: "需求",
  demands: "需求",
  requested: "需求",
  fulfilled: "已配货",
  remaining: "未满足",
  unfulfilled: "未满足",
  quoted: "意向",
  priority: "优先级",
  allocate: "配货",
  allocated: "已配货",
  allocation: "配货",
  remark: "说明",
  subtotal: "小计",
  restock: "补货",
  replenish: "补货",
  purchase: "采购",
  procurement: "采购",
  estimated: "估算",
  est: "估算",
  department: "部门",
  departments: "部门",
  dept: "部门",
  product: "商品",
  products: "商品",
  prod: "商品",
  item: "商品",
  sku: "编码",
  customer: "客户",
  customers: "客户",
  client: "客户",
  sales: "销售",
  sale: "销售",
  revenue: "营收",
  order: "订单",
  orders: "订单",
  stock: "库存",
  inventory: "库存",
  unit: "单位",
  price: "单价(元)",
  amount: "金额(元)",
  value: "货值(元)",
  money: "金额(元)",
  count: "数",
  cnt: "数",
  num: "数",
  qty: "数量",
  quantity: "数量",
  category: "品类",
  region: "大区",
  area: "区域",
  manager: "负责人",
  status: "状态",
  date: "日期",
  month: "月份",
  year: "年份",
  name: "名称",
  no: "单号",
  code: "编码",
  id: "编号",
  rate: "比例",
  ratio: "占比",
  pct: "占比",
};

/**
 * 将 SQL 返回的英文字段名或表达式翻译为规范的企业中文名称。
 * @param {string} rawCol 原始列名
 * @param {string[]} allColumns 同表所有列名（用于区分部门名称与商品名称等上下文）
 */
export function translateColumnName(rawCol, allColumns = []) {
  const raw = String(rawCol ?? "").trim();
  if (!raw) return "字段";
  if (HAS_CHINESE_RE.test(raw)) return raw;

  const lower = raw.toLowerCase();

  // 上下文感知：name 在部门表中译为“部门名称”，在商品表中译为“商品名称”
  if (lower === "name") {
    const lowerSet = new Set((allColumns || []).map((c) => String(c || "").toLowerCase()));
    if (
      (lowerSet.has("region") || lowerSet.has("manager")) &&
      !lowerSet.has("sku") &&
      !lowerSet.has("unit_price") &&
      !lowerSet.has("stock_qty")
    ) {
      return "部门名称";
    }
    return "商品名称";
  }

  if (EXACT_COLUMN_CN_MAP[lower]) {
    return EXACT_COLUMN_CN_MAP[lower];
  }

  // 处理未起别名的聚合函数表达式，如 COUNT(*)、SUM(total_amount)
  const fnMatch = lower.match(/^(count|sum|avg|max|min)\s*\(\s*([^)]*)\s*\)$/i);
  if (fnMatch) {
    const fn = fnMatch[1].toLowerCase();
    const inner = fnMatch[2].replace(/distinct\s+/i, "").trim();
    if (fn === "count") return "记录数";
    const innerCn = inner && inner !== "*" ? translateColumnName(inner, allColumns) : "数值";
    const prefixMap = { sum: "合计", avg: "平均", max: "最高", min: "最低" };
    return `${prefixMap[fn] || ""}${innerCn}`;
  }

  // 词根拆分自动兜底翻译
  const normalized = raw
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_");
  const parts = normalized.split("_").filter(Boolean);

  if (parts.length > 0) {
    const translatedParts = [];
    for (const part of parts) {
      const cn = TOKEN_ROOT_CN_MAP[part];
      if (cn) {
        if (translatedParts[translatedParts.length - 1] !== cn) {
          translatedParts.push(cn);
        }
      }
    }
    if (translatedParts.length > 0) {
      return translatedParts.join("").replace(/合计金额\(元\)/, "总金额(元)");
    }
  }

  return "业务指标";
}

/** 将枚举型单元格英文状态值规范译为中文（供表格渲染调用） */
export function translateCellValue(rawCol, value) {
  if (value === null || value === undefined || value === "") return "--";
  const lowerCol = String(rawCol || "").toLowerCase();
  const strVal = String(value).trim();
  const lowerVal = strVal.toLowerCase();

  if (lowerCol.includes("priority")) {
    const map = { high: "高优先", medium: "中优先", low: "低优先" };
    if (map[lowerVal]) return map[lowerVal];
  }
  if (lowerCol.includes("status")) {
    const map = {
      open: "待配货",
      partial: "部分配货",
      fulfilled: "已满足",
      completed: "已完成",
      pending: "待发货",
      cancelled: "已取消",
    };
    if (map[lowerVal]) return map[lowerVal];
  }
  return strVal;
}

/** 批量翻译表头列表并确保无重名冲突（供表格展示与导出 Excel/CSV 共用） */
export function buildLocalizedColumns(columns = []) {
  const usedCounts = new Map();
  return columns.map((col) => {
    const baseCn = translateColumnName(col, columns);
    const seen = usedCounts.get(baseCn) || 0;
    usedCounts.set(baseCn, seen + 1);
    return {
      raw: col,
      label: seen === 0 ? baseCn : `${baseCn}${seen + 1}`,
    };
  });
}

/** 判断值是否可安全解析为有限数值 */
function toFiniteNumber(val) {
  if (typeof val === "number") {
    return Number.isFinite(val) ? val : null;
  }
  if (typeof val === "string") {
    const trimmed = val.trim().replace(/,/g, "");
    if (!trimmed) return null;
    const num = Number(trimmed);
    return Number.isFinite(num) ? num : null;
  }
  return null;
}

/** 紧凑数值格式化（坐标轴与柱顶标签使用） */
export function formatCompactNumber(num) {
  if (!Number.isFinite(num)) return "0";
  const abs = Math.abs(num);
  if (abs >= 1e8) {
    return `${(num / 1e8).toFixed(2).replace(/\.00$/, "")}亿`;
  }
  if (abs >= 1e4) {
    return `${(num / 1e4).toFixed(2).replace(/\.00$/, "")}万`;
  }
  if (Number.isInteger(num)) {
    return num.toLocaleString("zh-CN");
  }
  return num.toLocaleString("zh-CN", { maximumFractionDigits: 2 });
}

/** 精确数值格式化（悬停提示与图例使用） */
function formatExactNumber(num) {
  if (!Number.isFinite(num)) return "0";
  if (Number.isInteger(num)) {
    return num.toLocaleString("zh-CN");
  }
  return num.toLocaleString("zh-CN", { minimumFractionDigits: 0, maximumFractionDigits: 2 });
}

/** 截断过长坐标轴文字 */
function truncateLabel(text, maxLen = 10) {
  const str = String(text ?? "");
  return str.length > maxLen ? `${str.slice(0, maxLen - 1)}…` : str;
}

/** 读取当前激活主题（浅色极简 / 黑金典藏）的图表调色盘 */
function getThemePalette() {
  const style = getComputedStyle(document.documentElement);
  const readVar = (name, fallback) => (style.getPropertyValue(name) || "").trim() || fallback;
  return {
    colors: [
      readVar("--chart-c1", "#0071e3"),
      readVar("--chart-c2", "#1d1d1f"),
      readVar("--chart-c3", "#4c8bf5"),
      readVar("--chart-c4", "#6e6e73"),
      readVar("--chart-c5", "#00a389"),
      readVar("--chart-c6", "#b76e00"),
    ],
    grid: readVar("--chart-grid", "rgba(0,0,0,0.08)"),
    axis: readVar("--chart-axis", "#6e6e73"),
    textPrimary: readVar("--text-primary", "#1d1d1f"),
    textSecondary: readVar("--text-secondary", "#515154"),
    cardBg: readVar("--bg-card", "#ffffff"),
  };
}

/** 创建带属性的 SVG 节点 */
function createSvgEl(tag, attrs = {}) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v !== undefined && v !== null) {
      el.setAttribute(k, String(v));
    }
  }
  return el;
}

/**
 * 分析 SQL 结果集，自动提取维度列与全部可绘图的数值指标列。
 */
export function analyzeSqlChartModel(columns = [], rows = []) {
  if (!Array.isArray(rows) || rows.length === 0) {
    return { canChart: false, labelColumn: null, metricColumns: [], mode: "empty" };
  }

  const cols =
    Array.isArray(columns) && columns.length > 0
      ? columns
      : Object.keys(rows[0] || {});

  const numericCols = [];
  const textCols = [];

  for (const col of cols) {
    let validCount = 0;
    let nonNullCount = 0;
    for (const row of rows) {
      const val = row ? row[col] : null;
      if (val !== null && val !== undefined && String(val).trim() !== "") {
        nonNullCount += 1;
        if (toFiniteNumber(val) !== null) {
          validCount += 1;
        }
      }
    }
    if (nonNullCount > 0 && validCount === nonNullCount) {
      numericCols.push(col);
    } else {
      textCols.push(col);
    }
  }

  // 优先排除纯主键 ID 列作为业务度量（除非没有其他数值列）
  const businessMetrics = numericCols.filter((c) => !ID_LIKE_COL_RE.test(c));
  const metricColumns = businessMetrics.length > 0 ? businessMetrics : numericCols;

  if (metricColumns.length === 0) {
    return { canChart: false, labelColumn: null, metricColumns: [], mode: "no_numeric" };
  }

  // 单行纯汇总指标查询自动转为多指标对比序列
  if (rows.length === 1 && textCols.length === 0 && metricColumns.length >= 1) {
    return {
      canChart: true,
      labelColumn: null,
      metricColumns,
      mode: "single_row_metrics",
    };
  }

  // 优先选择名称/部门/商品/分类/日期等语义列作为 X 轴标签
  const preferredLabel =
    textCols.find((c) => /name|名称|部门|商品|客户|分类|品类|日期|月份|status|状态|region|区域|大区/i.test(c)) ||
    textCols[0] ||
    cols.find((c) => !metricColumns.includes(c)) ||
    cols[0];

  return {
    canChart: true,
    labelColumn: preferredLabel,
    metricColumns,
    mode: "rows",
  };
}

/** 根据分析模型构建标准化中文绘图点序列 [{ label, value }] */
function buildSeriesPoints(model, columns, rows, selectedMetric) {
  if (model.mode === "single_row_metrics") {
    const firstRow = rows[0] || {};
    return model.metricColumns.map((col) => ({
      label: translateColumnName(col, columns),
      value: toFiniteNumber(firstRow[col]) ?? 0,
    }));
  }

  const metric =
    selectedMetric && model.metricColumns.includes(selectedMetric)
      ? selectedMetric
      : model.metricColumns[0];

  return rows.slice(0, 24).map((row, idx) => {
    const rawLabel = model.labelColumn ? row[model.labelColumn] : `第 ${idx + 1} 项`;
    return {
      label:
        rawLabel !== null && rawLabel !== undefined && String(rawLabel).trim() !== ""
          ? String(rawLabel)
          : `第 ${idx + 1} 项`,
      value: toFiniteNumber(row[metric]) ?? 0,
    };
  });
}

/** 绑定全局图表悬停浮层事件 */
function bindTooltip(targetEl, htmlText) {
  const tooltip = document.getElementById("chart-tooltip");
  if (!tooltip) return;

  targetEl.style.cursor = "pointer";
  targetEl.addEventListener("mouseenter", () => {
    tooltip.textContent = htmlText;
    tooltip.classList.remove("hidden");
  });
  targetEl.addEventListener("mousemove", (ev) => {
    const offset = 14;
    const x = Math.min(window.innerWidth - 230, ev.clientX + offset);
    const y = Math.max(12, ev.clientY - 36);
    tooltip.style.left = `${x}px`;
    tooltip.style.top = `${y}px`;
  });
  targetEl.addEventListener("mouseleave", () => {
    tooltip.classList.add("hidden");
  });
}

/** 绘制右上角中文图例 */
function appendLegend(svg, labelText, color, palette, width) {
  const group = createSvgEl("g", {
    transform: `translate(${width - 28}, 20)`,
  });
  const display = truncateLabel(labelText, 18);
  const textEl = createSvgEl("text", {
    x: 0,
    y: 0,
    "text-anchor": "end",
    fill: palette.textSecondary,
    "font-size": "12",
    "font-weight": "500",
    "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei UI', sans-serif",
  });
  textEl.textContent = display;
  group.appendChild(textEl);

  const approxTextWidth = Math.min(200, display.length * 12.5 + 14);
  const dot = createSvgEl("rect", {
    x: -approxTextWidth,
    y: -9,
    width: 8,
    height: 8,
    rx: 2,
    fill: color,
  });
  group.appendChild(dot);
  svg.appendChild(group);
}

/** 绘制柱状图 */
function renderBarSvg(points, metricLabelCn, palette) {
  const width = 720;
  const height = 300;
  const pad = { top: 38, right: 28, bottom: 54, left: 66 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const svg = createSvgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width: "100%",
    height: "290",
    role: "img",
    "aria-label": `${metricLabelCn} 柱状图`,
  });

  const maxVal = Math.max(...points.map((p) => Math.max(0, p.value)), 0);
  const minVal = Math.min(...points.map((p) => Math.min(0, p.value)), 0);
  const yMax = maxVal > 0 ? maxVal * 1.14 : 1;
  const yMin = minVal < 0 ? minVal * 1.14 : 0;
  const yRange = yMax - yMin || 1;

  const yToPx = (v) => pad.top + plotH - ((v - yMin) / yRange) * plotH;
  const zeroY = yToPx(0);

  const steps = 4;
  for (let i = 0; i <= steps; i += 1) {
    const val = yMin + (yRange * i) / steps;
    const y = yToPx(val);
    svg.appendChild(
      createSvgEl("line", {
        x1: pad.left,
        y1: y,
        x2: width - pad.right,
        y2: y,
        stroke: palette.grid,
        "stroke-width": i === 0 ? "1.1" : "1",
        "stroke-dasharray": i === 0 ? "" : "3 3",
      })
    );
    const tick = createSvgEl("text", {
      x: pad.left - 10,
      y: y + 4,
      "text-anchor": "end",
      fill: palette.axis,
      "font-size": "11",
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Microsoft YaHei UI', sans-serif",
    });
    tick.textContent = formatCompactNumber(val);
    svg.appendChild(tick);
  }

  appendLegend(svg, metricLabelCn, palette.colors[0], palette, width);

  const count = points.length;
  const slotW = plotW / count;
  const barW = Math.max(12, Math.min(44, slotW * 0.54));
  const tiltLabels = count > 7;

  points.forEach((pt, idx) => {
    const cx = pad.left + slotW * idx + slotW / 2;
    const x = cx - barW / 2;
    const valY = yToPx(pt.value);
    const topY = Math.min(valY, zeroY);
    const barH = Math.max(2.5, Math.abs(zeroY - valY));

    const rect = createSvgEl("rect", {
      x,
      y: topY,
      width: barW,
      height: barH,
      rx: Math.min(4, barW / 3),
      fill: palette.colors[0],
      opacity: "0.9",
    });
    rect.addEventListener("mouseenter", () => rect.setAttribute("opacity", "1"));
    rect.addEventListener("mouseleave", () => rect.setAttribute("opacity", "0.9"));
    bindTooltip(rect, `${pt.label} · ${metricLabelCn}：${formatExactNumber(pt.value)}`);
    svg.appendChild(rect);

    const valText = createSvgEl("text", {
      x: cx,
      y: pt.value >= 0 ? topY - 6 : topY + barH + 13,
      "text-anchor": "middle",
      fill: palette.textPrimary,
      "font-size": count > 12 ? "10" : "11",
      "font-weight": "500",
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Microsoft YaHei UI', sans-serif",
    });
    valText.textContent = formatCompactNumber(pt.value);
    svg.appendChild(valText);

    const xLabel = createSvgEl("text", {
      x: cx,
      y: height - pad.bottom + 18,
      "text-anchor": tiltLabels ? "end" : "middle",
      fill: palette.axis,
      "font-size": "11.5",
      transform: tiltLabels ? `rotate(-24 ${cx} ${height - pad.bottom + 18})` : undefined,
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei UI', sans-serif",
    });
    xLabel.textContent = truncateLabel(pt.label, tiltLabels ? 9 : 11);
    svg.appendChild(xLabel);
  });

  return svg;
}

/** 绘制折线趋势图 */
function renderLineSvg(points, metricLabelCn, palette) {
  const width = 720;
  const height = 300;
  const pad = { top: 38, right: 32, bottom: 54, left: 66 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;

  const svg = createSvgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width: "100%",
    height: "290",
    role: "img",
    "aria-label": `${metricLabelCn} 折线图`,
  });

  const gradId = `nebulaLineGrad-${Math.random().toString(36).slice(2, 8)}`;
  const defs = createSvgEl("defs");
  const grad = createSvgEl("linearGradient", { id: gradId, x1: "0", y1: "0", x2: "0", y2: "1" });
  grad.appendChild(createSvgEl("stop", { offset: "0%", "stop-color": palette.colors[0], "stop-opacity": "0.22" }));
  grad.appendChild(createSvgEl("stop", { offset: "100%", "stop-color": palette.colors[0], "stop-opacity": "0.0" }));
  defs.appendChild(grad);
  svg.appendChild(defs);

  const vals = points.map((p) => p.value);
  const maxVal = Math.max(...vals, 0);
  const minVal = Math.min(...vals, 0);
  const yMax = maxVal > 0 ? maxVal * 1.15 : 1;
  const yMin = minVal < 0 ? minVal * 1.15 : 0;
  const yRange = yMax - yMin || 1;
  const yToPx = (v) => pad.top + plotH - ((v - yMin) / yRange) * plotH;

  for (let i = 0; i <= 4; i += 1) {
    const val = yMin + (yRange * i) / 4;
    const y = yToPx(val);
    svg.appendChild(
      createSvgEl("line", {
        x1: pad.left,
        y1: y,
        x2: width - pad.right,
        y2: y,
        stroke: palette.grid,
        "stroke-width": "1",
        "stroke-dasharray": i === 0 ? "" : "3 3",
      })
    );
    const tick = createSvgEl("text", {
      x: pad.left - 10,
      y: y + 4,
      "text-anchor": "end",
      fill: palette.axis,
      "font-size": "11",
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Microsoft YaHei UI', sans-serif",
    });
    tick.textContent = formatCompactNumber(val);
    svg.appendChild(tick);
  }

  appendLegend(svg, metricLabelCn, palette.colors[0], palette, width);

  const count = points.length;
  const coords = points.map((pt, idx) => {
    const x = count === 1 ? pad.left + plotW / 2 : pad.left + (plotW * idx) / (count - 1);
    const y = yToPx(pt.value);
    return { ...pt, x, y };
  });

  if (coords.length > 1) {
    const baseLineY = yToPx(Math.max(0, yMin));
    const areaD = [
      `M ${coords[0].x} ${baseLineY}`,
      ...coords.map((c) => `L ${c.x} ${c.y}`),
      `L ${coords[coords.length - 1].x} ${baseLineY}`,
      "Z",
    ].join(" ");
    svg.appendChild(createSvgEl("path", { d: areaD, fill: `url(#${gradId})` }));

    const lineD = coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x} ${c.y}`).join(" ");
    svg.appendChild(
      createSvgEl("path", {
        d: lineD,
        fill: "none",
        stroke: palette.colors[0],
        "stroke-width": "2.2",
        "stroke-linecap": "round",
        "stroke-linejoin": "round",
      })
    );
  }

  const tiltLabels = count > 7;
  coords.forEach((c) => {
    const circle = createSvgEl("circle", {
      cx: c.x,
      cy: c.y,
      r: "4.2",
      fill: palette.colors[0],
      stroke: palette.cardBg,
      "stroke-width": "2",
    });
    bindTooltip(circle, `${c.label} · ${metricLabelCn}：${formatExactNumber(c.value)}`);
    svg.appendChild(circle);

    const vLabel = createSvgEl("text", {
      x: c.x,
      y: c.y - 10,
      "text-anchor": "middle",
      fill: palette.textPrimary,
      "font-size": count > 12 ? "10" : "11",
      "font-weight": "500",
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Microsoft YaHei UI', sans-serif",
    });
    vLabel.textContent = formatCompactNumber(c.value);
    svg.appendChild(vLabel);

    const xLabel = createSvgEl("text", {
      x: c.x,
      y: height - pad.bottom + 18,
      "text-anchor": tiltLabels ? "end" : "middle",
      fill: palette.axis,
      "font-size": "11.5",
      transform: tiltLabels ? `rotate(-24 ${c.x} ${height - pad.bottom + 18})` : undefined,
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei UI', sans-serif",
    });
    xLabel.textContent = truncateLabel(c.label, tiltLabels ? 9 : 11);
    svg.appendChild(xLabel);
  });

  return svg;
}

/** 极坐标转笛卡尔坐标 */
function polarToCartesian(cx, cy, r, angleRad) {
  return {
    x: cx + r * Math.cos(angleRad),
    y: cy + r * Math.sin(angleRad),
  };
}

/** 构造环形扇区 SVG Path */
function buildDonutArcPath(cx, cy, rOuter, rInner, startAngle, endAngle) {
  if (endAngle - startAngle >= Math.PI * 1.999) {
    const mid = startAngle + Math.PI;
    return [
      buildDonutArcPath(cx, cy, rOuter, rInner, startAngle, mid),
      buildDonutArcPath(cx, cy, rOuter, rInner, mid, startAngle + Math.PI * 1.999),
    ].join(" ");
  }
  const largeArc = endAngle - startAngle > Math.PI ? 1 : 0;
  const p1 = polarToCartesian(cx, cy, rOuter, startAngle);
  const p2 = polarToCartesian(cx, cy, rOuter, endAngle);
  const p3 = polarToCartesian(cx, cy, rInner, endAngle);
  const p4 = polarToCartesian(cx, cy, rInner, startAngle);
  return [
    `M ${p1.x} ${p1.y}`,
    `A ${rOuter} ${rOuter} 0 ${largeArc} 1 ${p2.x} ${p2.y}`,
    `L ${p3.x} ${p3.y}`,
    `A ${rInner} ${rInner} 0 ${largeArc} 0 ${p4.x} ${p4.y}`,
    "Z",
  ].join(" ");
}

/** 绘制环形饼图（含中心总计与右侧对齐中文图例） */
function renderPieSvg(points, metricLabelCn, palette) {
  const width = 720;
  const height = 290;
  const svg = createSvgEl("svg", {
    viewBox: `0 0 ${width} ${height}`,
    width: "100%",
    height: "280",
    role: "img",
    "aria-label": `${metricLabelCn} 占比饼图`,
  });

  const positive = points
    .map((p) => ({ label: p.label, value: Math.max(0, p.value) }))
    .filter((p) => p.value > 0)
    .sort((a, b) => b.value - a.value);

  const total = positive.reduce((acc, item) => acc + item.value, 0);
  if (total <= 0) {
    const emptyText = createSvgEl("text", {
      x: width / 2,
      y: height / 2,
      "text-anchor": "middle",
      fill: palette.axis,
      "font-size": "13",
    });
    emptyText.textContent = "当前指标数值均为 0，无法绘制占比饼图";
    svg.appendChild(emptyText);
    return svg;
  }

  let slices = positive;
  if (positive.length > 6) {
    const top5 = positive.slice(0, 5);
    const otherSum = positive.slice(5).reduce((s, x) => s + x.value, 0);
    slices = [...top5, { label: "其他项合计", value: otherSum }];
  }

  const cx = 195;
  const cy = 145;
  const rOuter = 96;
  const rInner = 56;
  let currentAngle = -Math.PI / 2;

  slices.forEach((slice, idx) => {
    const ratio = slice.value / total;
    const sweep = ratio * Math.PI * 2;
    const nextAngle = currentAngle + sweep;
    const color = palette.colors[idx % palette.colors.length];

    const path = createSvgEl("path", {
      d: buildDonutArcPath(cx, cy, rOuter, rInner, currentAngle, nextAngle),
      fill: color,
      stroke: palette.cardBg,
      "stroke-width": "2",
    });
    const pctStr = `${(ratio * 100).toFixed(1)}%`;
    bindTooltip(path, `${slice.label} · ${metricLabelCn}：${formatExactNumber(slice.value)}（${pctStr}）`);
    svg.appendChild(path);
    currentAngle = nextAngle;
  });

  const centerLabel = createSvgEl("text", {
    x: cx,
    y: cy - 6,
    "text-anchor": "middle",
    fill: palette.axis,
    "font-size": "11.5",
    "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei UI', sans-serif",
  });
  centerLabel.textContent = truncateLabel(metricLabelCn, 9);
  svg.appendChild(centerLabel);

  const centerTotal = createSvgEl("text", {
    x: cx,
    y: cy + 16,
    "text-anchor": "middle",
    fill: palette.textPrimary,
    "font-size": "16",
    "font-weight": "600",
    "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Microsoft YaHei UI', sans-serif",
  });
  centerTotal.textContent = formatCompactNumber(total);
  svg.appendChild(centerTotal);

  const legendStartX = 350;
  const legendStartY = Math.max(44, 145 - (slices.length * 30) / 2);

  slices.forEach((slice, idx) => {
    const y = legendStartY + idx * 31;
    const color = palette.colors[idx % palette.colors.length];
    const pct = ((slice.value / total) * 100).toFixed(1);

    svg.appendChild(
      createSvgEl("rect", {
        x: legendStartX,
        y: y - 9,
        width: 9,
        height: 9,
        rx: 2.5,
        fill: color,
      })
    );

    const nameEl = createSvgEl("text", {
      x: legendStartX + 17,
      y,
      fill: palette.textPrimary,
      "font-size": "12.5",
      "font-weight": "400",
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'PingFang SC', 'HarmonyOS Sans SC', 'Microsoft YaHei UI', sans-serif",
    });
    nameEl.textContent = truncateLabel(slice.label, 14);
    svg.appendChild(nameEl);

    const valEl = createSvgEl("text", {
      x: width - 30,
      y,
      "text-anchor": "end",
      fill: palette.textSecondary,
      "font-size": "12",
      "font-family": "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Microsoft YaHei UI', sans-serif",
    });
    valEl.textContent = `${formatExactNumber(slice.value)}（${pct}%）`;
    svg.appendChild(valEl);
  });

  return svg;
}

/**
 * 渲染 SQL 原生 SVG 图表到指定挂载节点并返回创建的 <svg> 元素。
 */
export function renderSqlChart({
  mountEl,
  chartType = "bar",
  columns = [],
  rows = [],
  selectedMetric = null,
}) {
  if (!mountEl) return null;
  mountEl.innerHTML = "";

  const model = analyzeSqlChartModel(columns, rows);
  if (!model.canChart) {
    const hint = document.createElement("div");
    hint.className = "empty-cell";
    hint.textContent = "当前查询结果不含可绘图的数值指标列，请切换至数据表格查看。";
    mountEl.appendChild(hint);
    return null;
  }

  const activeRawMetric =
    model.mode === "single_row_metrics"
      ? null
      : selectedMetric && model.metricColumns.includes(selectedMetric)
      ? selectedMetric
      : model.metricColumns[0];

  const metricLabelCn =
    model.mode === "single_row_metrics"
      ? "汇总指标对比"
      : translateColumnName(activeRawMetric, columns);

  const points = buildSeriesPoints(model, columns, rows, activeRawMetric);
  const palette = getThemePalette();

  let svgEl = null;
  if (chartType === "line") {
    svgEl = renderLineSvg(points, metricLabelCn, palette);
  } else if (chartType === "pie") {
    svgEl = renderPieSvg(points, metricLabelCn, palette);
  } else {
    svgEl = renderBarSvg(points, metricLabelCn, palette);
  }

  mountEl.appendChild(svgEl);
  return svgEl;
}

/**
 * 将当前 SVG 图表光栅化导出为 2x 高清 PNG 图片并下载。
 */
export async function exportSvgToPng(svgEl, title = "星云业务数据图表") {
  if (!svgEl) {
    throw new Error("请先切换至图表视图后再保存图片");
  }

  const palette = getThemePalette();
  const clone = svgEl.cloneNode(true);
  const viewBox = (clone.getAttribute("viewBox") || "0 0 720 300")
    .split(/\s+/)
    .map(Number);
  const vbWidth = viewBox[2] || 720;
  const vbHeight = viewBox[3] || 300;

  clone.setAttribute("xmlns", SVG_NS);
  clone.setAttribute("width", String(vbWidth));
  clone.setAttribute("height", String(vbHeight));

  const bgRect = createSvgEl("rect", {
    x: 0,
    y: 0,
    width: vbWidth,
    height: vbHeight,
    rx: 12,
    fill: palette.cardBg,
  });
  clone.insertBefore(bgRect, clone.firstChild);

  const serialized = new XMLSerializer().serializeToString(clone);
  const dataUrl = `data:image/svg+xml;charset=utf-8,${encodeURIComponent(serialized)}`;

  const img = new Image();
  await new Promise((resolve, reject) => {
    img.onload = resolve;
    img.onerror = () => reject(new Error("图表图片转码失败"));
    img.src = dataUrl;
  });

  const scale = 2;
  const canvas = document.createElement("canvas");
  canvas.width = vbWidth * scale;
  canvas.height = vbHeight * scale;
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  ctx.drawImage(img, 0, 0, vbWidth, vbHeight);

  const safeName = String(title || "业务数据图表").replace(/[\\/:*?"<>|]+/g, "_").slice(0, 50);
  const pngUrl = canvas.toDataURL("image/png");
  const link = document.createElement("a");
  link.href = pngUrl;
  link.download = `${safeName}.png`;
  document.body.appendChild(link);
  link.click();
  link.remove();
}
