export type RoleType = 'admin' | 'buyer' | 'sales';

export type NavKey =
  | 'workbench'
  | 'finance'
  | 'assistant'
  | 'workflow'
  | 'knowledge'
  | 'audit';

export type ChatMode = 'auto' | 'chat' | 'rag' | 'sql' | 'hybrid' | 'action';

export type WorkflowTicketType = 'restock' | 'sales_allocation' | 'leave';

export type WorkflowTicketStatus =
  | 'draft'
  | 'pending_approval'
  | 'approved'
  | 'rejected'
  | 'cancelled';

export interface AssistantPrefill {
  prompt: string;
  title?: string;
  summary?: string;
  mode?: ChatMode;
}

export interface AuthUserInfo {
  username: string;
  display_name: string;
  role: RoleType;
  role_label: string;
  data_scope: string;
  allowed_tables: string[];
  allowed_ticket_types: string[];
  permissions: Record<string, boolean>;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: AuthUserInfo;
}

export interface LogoutResponse {
  logged_out: boolean;
  username: string;
  message: string;
}

export interface PortalAllProductItem {
  id: number;
  sku: string;
  name: string;
  category: string;
  stock_qty: number;
  safety_stock: number;
  is_low_stock: boolean;
  shortage_qty: number;
  purchase_unit_price?: number;
  supplier_name?: string | null;
  lead_time_days?: number | null;
  estimated_restock_amount?: number;
  has_in_flight_restock?: boolean;
  in_flight_ticket_no?: string | null;
  has_in_flight_allocation?: boolean;
}

export interface PortalDemandItem {
  demand_no: string;
  department_id: number;
  department_name: string;
  region: string;
  product_id: number;
  sku: string;
  product_name: string;
  current_stock: number;
  requested_qty: number;
  fulfilled_qty: number;
  remaining_qty: number;
  quoted_unit_price: number;
  priority: 'high' | 'medium' | 'low' | string;
  status: 'open' | 'partial' | 'fulfilled' | string;
  is_supply_tight: boolean;
  has_in_flight_allocation: boolean;
  in_flight_ticket_no: string | null;
  in_flight_allocation_ticket_no: string | null;
  in_flight_allocated_qty: number;
  remark: string | null;
}

export interface PortalFinanceOverview {
  total_sales_revenue: number;
  total_gross_profit: number;
  blended_profit_margin: number;
  profit_order_count: number;
  total_procurement_cost: number;
  inventory_asset_value: number;
}

export interface PortalOverviewResponse {
  username: string;
  display_name: string;
  role: RoleType;
  can_initiate_restock: boolean;
  can_initiate_sales_allocation: boolean;
  can_review_workflow: boolean;
  can_view_finance: boolean;
  total_products: number;
  low_stock_count: number;
  estimated_restock_total: number | null;
  all_products: PortalAllProductItem[];
  open_demand_count: number | null;
  total_unfulfilled_qty: number | null;
  open_demands?: PortalDemandItem[] | null;
  pending_ticket_count: number | null;
  finance_summary: PortalFinanceOverview | null;
}

export interface FinanceProductProfitItem {
  product_id: number;
  sku: string;
  product_name: string;
  category: string;
  sold_qty: number;
  total_revenue: number;
  total_cost: number;
  gross_profit: number;
  profit_margin: number;
}

export interface FinanceProfitRecordItem {
  order_no: string;
  sku: string;
  product_name: string;
  department_name: string;
  qty: number;
  cost_unit_price: number;
  sale_unit_price: number;
  total_cost: number;
  total_revenue: number;
  gross_profit: number;
  profit_margin: number;
  created_at: string;
}

export interface FinanceSummaryResponse {
  total_sales_revenue: number;
  realized_cogs: number;
  total_gross_profit: number;
  blended_profit_margin: number;
  profit_order_count: number;
  total_procurement_cost: number;
  operating_cashflow_net: number;
  inventory_asset_value: number;
  by_product: FinanceProductProfitItem[];
  recent_profit_records: FinanceProfitRecordItem[];
}

// ============================================================================
// 第二阶段：审批工单、对话流式问答、知识库、审计监控类型定义
// ============================================================================

export interface WorkflowTicketItem {
  id?: number;
  ticket_no: string;
  ticket_type: WorkflowTicketType | string;
  applicant_username: string;
  applicant_role: RoleType | string;
  session_id: string;
  title: string;
  summary: string;
  payload: Record<string, unknown>;
  approver_role: string;
  status: WorkflowTicketStatus | string;
  reviewer_username?: string | null;
  reviewer_role?: string | null;
  reviewer_comment?: string | null;
  execution_result?: Record<string, unknown> | null;
  created_at: string;
  updated_at?: string;
}

export interface WorkflowTicketListResponse {
  total: number;
  limit: number;
  offset: number;
  items: WorkflowTicketItem[];
}

export interface WorkflowDraftUpdatePayload {
  items?: Array<{ sku: string; restock_qty: number }>;
  allocations?: Array<{ demand_no: string; allocate_qty: number }>;
  leave_type?: string;
  start_date?: string;
  end_date?: string;
  reason?: string;
}

export interface ChatSessionMeta {
  session_id: string;
  owner_username: string;
  title: string;
  updated_at: string;
  message_count: number;
}

export interface ChatSessionListResponse {
  total: number;
  sessions: ChatSessionMeta[];
}

export interface ChatHistoryMessage {
  role: 'user' | 'assistant';
  content: string;
}

export interface ChatHistoryResponse {
  session_id: string;
  count: number;
  messages: ChatHistoryMessage[];
}

export interface SqlResultPayload {
  status: 'success' | 'rejected' | 'error';
  sql?: string | null;
  columns: string[];
  rows: Record<string, unknown>[];
  row_count: number;
  truncated?: boolean;
  retry_count?: number;
  reject_reason?: string | null;
  data_scope?: string | null;
}

export interface RagSourceItem {
  doc_id: string;
  filename: string;
  chunk_index: number;
  page?: number | null;
  content: string;
  score?: number;
}

export interface ChatStreamEvent {
  route?: string;
  reason?: string;
  sql_result?: SqlResultPayload;
  sources?: RagSourceItem[];
  action_draft?: WorkflowTicketItem;
  content?: string;
  error?: string;
  metrics?: Record<string, unknown>;
}

export interface IndexedDocumentInfo {
  doc_id: string;
  filename: string;
  chunk_count: number;
}

export interface IndexedDocumentListResponse {
  total: number;
  total_chunks: number;
  documents: IndexedDocumentInfo[];
}

export interface UploadedFileInfo {
  filename: string;
  file_type: string;
  file_size: number;
  size_kb: number;
  updated_at: string;
}

export interface UploadedFileListResponse {
  total: number;
  files: UploadedFileInfo[];
}

export interface DocumentUploadResponse {
  doc_id: string;
  filename: string;
  file_type: string;
  file_size: number;
  total_chunks: number;
  indexed_count: number;
  replaced_chunks: number;
}

export interface DeleteDocumentResponse {
  doc_id: string;
  deleted: boolean;
  deleted_chunks: number;
  message: string;
}

export interface AuditLogItem {
  id: number;
  request_id: string;
  session_id: string;
  user_role: RoleType | string;
  question: string;
  chat_mode: string;
  route: string;
  sql_status: string;
  generated_sql?: string | null;
  retry_count: number;
  is_blocked: boolean;
  block_reason?: string | null;
  latency_ms: number;
  created_at: string;
}

export interface AuditLogListResponse {
  total: number;
  limit: number;
  offset: number;
  items: AuditLogItem[];
}

export interface DistributionBucket {
  count: number;
  ratio: number;
}

export interface AuditMetricsResponse {
  total_requests: number;
  blocked_requests: number;
  total_sql_retries: number;
  avg_latency_ms: number;
  route_distribution: Record<string, DistributionBucket>;
  role_distribution: Record<string, DistributionBucket>;
}
