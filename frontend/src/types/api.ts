export type RoleType = 'admin' | 'buyer' | 'sales';

export type NavKey =
  | 'workbench'
  | 'finance'
  | 'assistant'
  | 'workflow'
  | 'knowledge'
  | 'audit';

export interface PlaceholderContext {
  title: string;
  summary: string;
  suggestionPrompt?: string;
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
  // 仅采购专员与系统管理员返回
  purchase_unit_price?: number;
  supplier_name?: string | null;
  lead_time_days?: number | null;
  estimated_restock_amount?: number;
  has_in_flight_restock?: boolean;
  in_flight_ticket_no?: string | null;
  // 仅销售专员与系统管理员返回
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
