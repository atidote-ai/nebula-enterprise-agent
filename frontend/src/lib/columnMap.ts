import { formatCurrency, formatDemandStatusLabel, formatPercent, formatPriorityLabel } from './format';

/**
 * V2.0 全量 7 张业务表字段与常见聚合别名 100% 中文映射表，
 * 杜绝在前端问数表格、图表或审计视图中出现英文列名或“业务指标/统计次数”等兜底词。
 */
const SQL_COLUMN_LABELS: Record<string, string> = {
  // 公共主键与通用维度列
  id: '序号',
  product_id: '商品编号',
  department_id: '大区编号',
  demand_id: '需求编号',
  sku: '商品编码',
  product_sku: '商品编码',
  name: '名称',
  product_name: '商品名称',
  item_name: '商品名称',
  department_name: '销售去向',
  dept_name: '销售去向',
  dept: '销售去向',
  region: '所属区域',
  department_region: '所属区域',
  manager: '大区负责人',
  category: '商品分类',
  status: '状态',
  remark: '业务说明',
  created_at: '创建时间',
  updated_at: '更新时间',

  // products 公共库存域
  stock_qty: '当前库存',
  current_stock: '当前现货',
  safety_stock: '安全库存',
  shortage_qty: '缺口数量',
  shortage: '缺口数量',
  gap_qty: '缺口数量',
  low_stock_count: '缺货商品数',
  product_count: '商品款数',
  sku_count: '商品款数',
  total_stock: '库存合计',
  total_stock_qty: '库存合计',

  // 订单与笔数聚合列
  order_count: '订单数',
  orders_count: '订单数',
  count_orders: '订单数',
  total_orders: '订单数',
  num_orders: '订单数',
  sales_order_count: '销售订单数',
  sales_count: '订单数',
  po_count: '采购单数',
  purchase_count: '采购单数',
  purchase_order_count: '采购单数',
  profit_order_count: '核算订单数',
  demand_count: '需求单数',
  ticket_count: '工单数',
  record_count: '记录数',
  cnt: '订单数',
  count: '订单数',

  // 数量聚合列
  qty: '数量',
  quantity: '数量',
  total_qty: '数量',
  sum_qty: '数量',
  total_quantity: '数量',
  sum_quantity: '数量',
  order_qty: '数量',
  sales_qty: '销售数量',
  sold_qty: '销售数量',
  total_sales_qty: '销售数量',
  total_sold_qty: '销售数量',
  purchase_qty: '采购数量',
  purchased_qty: '采购数量',
  total_purchase_qty: '采购数量',
  restock_qty: '补货数量',
  allocate_qty: '配货数量',
  requested_qty: '总需求数量',
  fulfilled_qty: '已配货数量',
  remaining_qty: '待满足数量',
  unfulfilled_qty: '待满足数量',

  // procurement_catalog & purchase_orders 采购域
  purchase_unit_price: '采购进价',
  avg_purchase_price: '平均进价',
  supplier_name: '供应商',
  lead_time_days: '交付周期（天）',
  po_no: '采购入库单号',
  ticket_no: '关联审批单号',
  total_cost: '采购总额',
  purchase_amount: '采购总额',
  total_purchase_cost: '采购总额',
  total_purchase_amount: '采购总额',
  procurement_cost: '采购总额',
  total_procurement_cost: '采购总额',
  sum_cost: '采购总额',
  sum_total_cost: '采购总额',
  cost: '采购成本',
  estimated_restock_amount: '预计补货成本',
  estimated_procurement_cost: '预计补货成本',
  estimated_cost: '预计成本',
  restock_cost: '补货成本',
  inventory_value: '在库货值',
  inventory_asset_value: '当前在库货值',
  received_at: '入库时间',
  purchase_date: '采购日期',

  // regional_demands & sales_orders 销售域
  demand_no: '需求单号',
  quoted_unit_price: '意向销售单价',
  priority: '优先级',
  order_no: '销售订单号',
  sale_unit_price: '成交单价',
  unit_price: '单价',
  avg_price: '平均单价',
  avg_unit_price: '平均单价',
  avg_sale_price: '平均售价',
  total_revenue: '销售总额',
  sales_amount: '销售总额',
  total_sales: '销售总额',
  total_sales_amount: '销售总额',
  total_sales_revenue: '销售总额',
  sales_revenue: '销售总额',
  revenue: '销售收入',
  sum_revenue: '销售总额',
  sum_total_revenue: '销售总额',
  sales_total: '销售总额',
  gmv: '销售总额',
  order_date: '成交日期',
  sale_date: '成交日期',
  order_month: '月份',
  sale_month: '月份',
  month: '月份',

  // profit_records 财务毛利域
  cost_unit_price: '核算进价',
  realized_cogs: '已售成本',
  cogs: '已售成本',
  gross_profit: '已实现毛利',
  total_gross_profit: '已实现毛利',
  total_profit: '已实现毛利',
  sum_profit: '已实现毛利',
  sum_gross_profit: '已实现毛利',
  company_total_gross_profit: '公司总毛利',
  profit: '已实现毛利',
  profit_margin: '毛利率',
  avg_margin: '毛利率',
  avg_profit_margin: '毛利率',
  blended_profit_margin: '综合毛利率',
  gross_margin: '毛利率',
  gross_profit_margin: '毛利率',
  margin: '毛利率',
  operating_cashflow_net: '经营现金流净额',

  // 通用金额汇总
  total: '合计',
  total_amount: '总金额',
  amount: '金额',
  subtotal: '小计',
};

const CURRENCY_KEY_HINTS = [
  'price',
  'cost',
  'revenue',
  'profit',
  'amount',
  'sales_total',
  'total_sales',
  'subtotal',
  'value',
  'cashflow',
  'cogs',
  'gmv',
  '金额',
  '收入',
  '总额',
  '成本',
  '毛利',
  '单价',
  '货值',
  '进价',
  '售价',
];

const PERCENT_KEY_HINTS = ['margin', 'ratio', 'rate', '毛利率', '占比', '比率'];

export function translateSqlColumnName(rawColumn: string): string {
  const trimmed = rawColumn.trim();
  if (!trimmed) return '字段';
  // 已经是纯中文列别名时直接返回
  if (/[\u4e00-\u9fa5]/.test(trimmed) && !/[a-zA-Z_]/.test(trimmed)) {
    return trimmed;
  }
  const lower = trimmed.toLowerCase();
  if (SQL_COLUMN_LABELS[lower]) {
    return SQL_COLUMN_LABELS[lower];
  }
  // 去掉表前缀（如 p.stock_qty -> stock_qty）
  const bare = lower.includes('.') ? lower.split('.').pop() || lower : lower;
  if (SQL_COLUMN_LABELS[bare]) {
    return SQL_COLUMN_LABELS[bare];
  }
  // 去掉聚合函数表达式括号（如 sum(qty) / count(id)）
  const funcMatch = bare.match(/^(sum|count|avg|max|min)\s*\(([^)]+)\)$/);
  if (funcMatch) {
    const fn = funcMatch[1];
    const innerRaw = funcMatch[2].trim();
    const innerBare = innerRaw.includes('.') ? innerRaw.split('.').pop() || innerRaw : innerRaw;
    if (fn === 'count') return '订单数';
    if (SQL_COLUMN_LABELS[innerBare]) return SQL_COLUMN_LABELS[innerBare];
  }
  // 智能语义词根匹配，彻底杜绝掉回“业务指标/统计次数”生硬兜底词
  if (bare.includes('margin') || bare.includes('rate') || bare.includes('ratio')) return '毛利率';
  if (bare.includes('profit')) return '已实现毛利';
  if (bare.includes('revenue') || bare.includes('sales_amount') || bare.includes('sale_amount')) {
    return '销售总额';
  }
  if (bare.includes('cost') || bare.includes('procurement') || bare.includes('purchase_amount')) {
    return '采购总额';
  }
  if (bare.includes('price')) return '单价';
  if (bare.includes('amount')) return '总金额';
  if (bare.includes('qty') || bare.includes('quantity') || bare.includes('sold')) return '数量';
  if (bare.includes('order') && (bare.includes('cnt') || bare.includes('count') || bare.includes('num'))) {
    return '订单数';
  }
  if (bare.includes('count') || bare.includes('cnt') || bare.includes('num')) return '笔数';
  if (bare.includes('stock')) return '库存';
  if (bare.includes('product') || bare.includes('item')) return '商品名称';
  if (bare.includes('dept') || bare.includes('department') || bare.includes('region')) return '销售去向';
  if (bare.includes('date') || bare.includes('time') || bare.includes('month')) return '日期';
  if (bare.includes('supplier')) return '供应商';

  return trimmed;
}

export function isCurrencyColumn(colKey: string): boolean {
  const lower = colKey.toLowerCase();
  if (isPercentColumn(lower)) return false;
  if (lower.includes('qty') || lower.includes('count') || lower.includes('cnt')) return false;
  return CURRENCY_KEY_HINTS.some((hint) => lower.includes(hint));
}

export function isPercentColumn(colKey: string): boolean {
  const lower = colKey.toLowerCase();
  return PERCENT_KEY_HINTS.some((hint) => lower.includes(hint));
}

export function formatSqlCellValue(colKey: string, value: unknown): string {
  if (value === null || value === undefined || value === '') {
    return '—';
  }
  const lower = colKey.toLowerCase();
  if (lower === 'priority') {
    return formatPriorityLabel(String(value));
  }
  if (lower === 'status') {
    const s = String(value).toLowerCase();
    if (s === 'completed') return '已完成';
    if (s === 'pending') return '待履约';
    if (s === 'cancelled') return '已取消';
    return formatDemandStatusLabel(s);
  }
  if (typeof value === 'number') {
    if (isPercentColumn(lower)) {
      return formatPercent(value);
    }
    if (isCurrencyColumn(lower)) {
      return formatCurrency(value);
    }
    return Number.isInteger(value)
      ? new Intl.NumberFormat('zh-CN').format(value)
      : new Intl.NumberFormat('zh-CN', { maximumFractionDigits: 2 }).format(value);
  }
  const str = String(value);
  if (/^-?\d+(\.\d+)?$/.test(str)) {
    const num = Number(str);
    if (!Number.isNaN(num)) {
      if (isPercentColumn(lower)) return formatPercent(num);
      if (isCurrencyColumn(lower)) return formatCurrency(num);
    }
  }
  return str;
}

export function getRoleChineseLabel(role: string): string {
  switch (role.toLowerCase()) {
    case 'admin':
      return '系统管理员';
    case 'buyer':
      return '采购专员';
    case 'sales':
      return '销售专员';
    default:
      return '企业成员';
  }
}

export function getRouteChineseLabel(route: string): string {
  switch (route.toLowerCase()) {
    case 'auto':
      return '智能路由';
    case 'sql':
      return '业务问数';
    case 'rag':
      return '制度检索';
    case 'hybrid':
      return '综合协同';
    case 'action':
      return '业务审批';
    case 'chat':
      return '常规对话';
    default:
      return '智能问答';
  }
}

export function getSqlStatusChineseLabel(sqlStatus: string): string {
  switch (sqlStatus.toLowerCase()) {
    case 'success':
      return '查询成功';
    case 'rejected':
      return '安全拦截';
    case 'error':
      return '执行异常';
    case 'none':
      return '未涉及查库';
    default:
      return '已记录';
  }
}

export function getTicketTypeChineseLabel(ticketType: string): string {
  switch (ticketType) {
    case 'restock':
      return '采购补货单';
    case 'sales_allocation':
      return '销售配货单';
    case 'leave':
      return '员工请假单';
    default:
      return '业务审批单';
  }
}

export function getTicketStatusChineseLabel(ticketStatus: string): string {
  switch (ticketStatus) {
    case 'draft':
      return '待本人确认';
    case 'pending_approval':
      return '待管理员审批';
    case 'approved':
      return '已批准';
    case 'rejected':
      return '已驳回';
    case 'cancelled':
      return '已撤销';
    default:
      return '处理中';
  }
}

export function getFileFormatLabel(filename: string): string {
  const lower = filename.toLowerCase();
  if (lower.endsWith('.pdf')) return 'PDF';
  if (lower.endsWith('.docx') || lower.endsWith('.doc')) return 'Word';
  if (lower.endsWith('.xlsx') || lower.endsWith('.xls')) return 'Excel';
  if (lower.endsWith('.md')) return 'Markdown';
  if (lower.endsWith('.txt')) return 'TXT';
  return '文档';
}
