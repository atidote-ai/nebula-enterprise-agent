-- ============================================================================
-- 企业级智能知识库与问数助手（V2.0）MySQL 四域物理拆表初始化脚本
-- 设计原则：
--   1. 彻底实现「公共库存域 / 采购价格与入库域 / 销售大区与订单域 / 财务毛利域」四域物理拆表；
--   2. products 表严禁保留任何进价或售价字段，从表结构层面消除价格混淆与越权泄露；
--   3. 7 张业务表（products / procurement_catalog / purchase_orders / departments /
--      regional_demands / sales_orders / profit_records）附带完整中文注释供 NL2SQL 按角色白名单读取；
--   4. 3 张系统管控表（users / approval_tickets / audit_logs）与只读账号 ai_reader 物理隔离；
--   5. 历史采购入库、已完成销售订单、实时库存与财务毛利流水严格数学闭环自洽。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 初始化业务数据库
CREATE DATABASE IF NOT EXISTS `enterprise_biz`
    DEFAULT CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE `enterprise_biz`;

-- ============================================================================
-- 一、业务 7 表建表（四域物理拆分）
-- ============================================================================

-- 1.1 公共库存域：商品与库存表（products，严禁包含任何进价或售价字段）
CREATE TABLE IF NOT EXISTS `products` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '商品主键 ID',
    `sku` VARCHAR(32) NOT NULL COMMENT '商品唯一 SKU 编码',
    `name` VARCHAR(100) NOT NULL COMMENT '商品名称',
    `category` VARCHAR(50) NOT NULL COMMENT '商品分类（办公终端 / 网络设备 / 智能会议 / 算力设备 / 办公外设）',
    `stock_qty` INT NOT NULL DEFAULT 0 COMMENT '当前可用现货库存数量（件）',
    `safety_stock` INT NOT NULL DEFAULT 0 COMMENT '安全库存预警阈值（件），stock_qty 小于 safety_stock 表示缺货预警',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '商品建档时间',
    `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '库存与商品信息最后更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_products_sku` (`sku`),
    KEY `idx_products_category` (`category`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='公共库存域：企业商品与实时库存台账表（仅含 SKU、分类、当前库存与安全库存，不含任何进价或售价）';

-- 1.2 采购价格域：采购目录与供应商报价表（procurement_catalog，仅 buyer / admin 可见）
CREATE TABLE IF NOT EXISTS `procurement_catalog` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '采购目录主键 ID',
    `product_id` INT UNSIGNED NOT NULL COMMENT '关联商品 ID，唯一外键关联 products.id',
    `sku` VARCHAR(32) NOT NULL COMMENT '商品唯一 SKU 编码',
    `purchase_unit_price` DECIMAL(10, 2) NOT NULL COMMENT '采购进货单价（人民币元）',
    `supplier_name` VARCHAR(100) NOT NULL COMMENT '签约核心供应商名称',
    `lead_time_days` INT UNSIGNED NOT NULL DEFAULT 3 COMMENT '标准采购交付周期（自然日）',
    `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '采购目录最后更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_procurement_catalog_product_id` (`product_id`),
    UNIQUE KEY `uk_procurement_catalog_sku` (`sku`),
    CONSTRAINT `fk_procurement_catalog_product`
        FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='采购价格域：商品采购进价、签约供应商与交付周期目录表（仅采购专员与系统管理员可见）';

-- 1.3 采购入库域：正式采购入库单表（purchase_orders，仅 buyer / admin 可见）
CREATE TABLE IF NOT EXISTS `purchase_orders` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '采购入库单主键 ID',
    `po_no` VARCHAR(32) NOT NULL COMMENT '采购入库单唯一编号（格式：PO + 年月日 + 序号）',
    `ticket_no` VARCHAR(32) NULL COMMENT '关联的采购补货审批工单号（期初基线采购入库可为空）',
    `product_id` INT UNSIGNED NOT NULL COMMENT '入库商品 ID，外键关联 products.id',
    `sku` VARCHAR(32) NOT NULL COMMENT '入库商品 SKU 编码',
    `qty` INT UNSIGNED NOT NULL COMMENT '本次采购入库数量（件）',
    `purchase_unit_price` DECIMAL(10, 2) NOT NULL COMMENT '采购入库单价（人民币元）',
    `total_cost` DECIMAL(12, 2) NOT NULL COMMENT '本次采购入库总成本（人民币元，= qty * purchase_unit_price）',
    `received_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '采购入库时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_purchase_orders_po_no` (`po_no`),
    KEY `idx_purchase_orders_ticket_no` (`ticket_no`),
    KEY `idx_purchase_orders_product_id` (`product_id`),
    KEY `idx_purchase_orders_sku` (`sku`),
    KEY `idx_purchase_orders_received_at` (`received_at`),
    CONSTRAINT `fk_purchase_orders_product`
        FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='采购入库域：正式采购入库单与采购成本支出流水表（仅采购专员与系统管理员可见）';

-- 1.4 销售大区域：销售大区/部门表（departments，仅 sales / admin 可见）
CREATE TABLE IF NOT EXISTS `departments` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '销售大区主键 ID',
    `name` VARCHAR(64) NOT NULL COMMENT '销售大区或业务部门名称（唯一）',
    `region` VARCHAR(32) NOT NULL COMMENT '所属地理区域（华东 / 华南 / 华北 / 西南 / 全国）',
    `manager` VARCHAR(32) NOT NULL COMMENT '大区负责人姓名',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '大区成立时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_departments_name` (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='销售大区域：企业 5 个真实销售大区及大客户业务部门信息表（仅销售专员与系统管理员可见）';

-- 1.5 各区需求域：各地区商品配货需求表（regional_demands，仅 sales / admin 可见）
CREATE TABLE IF NOT EXISTS `regional_demands` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '需求记录主键 ID',
    `demand_no` VARCHAR(32) NOT NULL COMMENT '各地区需求唯一编号（如 DM-202612-001）',
    `department_id` INT UNSIGNED NOT NULL COMMENT '提报需求的销售大区 ID，外键关联 departments.id',
    `product_id` INT UNSIGNED NOT NULL COMMENT '需求商品 ID，外键关联 products.id',
    `requested_qty` INT UNSIGNED NOT NULL COMMENT '该大区提报的总需求数量（件）',
    `fulfilled_qty` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '累计已批准配货出货数量（件），剩余待满足 = requested_qty - fulfilled_qty',
    `quoted_unit_price` DECIMAL(10, 2) NOT NULL COMMENT '客户销售意向单价（人民币元）',
    `priority` VARCHAR(16) NOT NULL DEFAULT 'medium' COMMENT '需求紧急优先级：high（高优先）/ medium（中优先）/ low（低优先）',
    `status` VARCHAR(16) NOT NULL DEFAULT 'open' COMMENT '需求履约状态：open（未配货）/ partial（部分已配货）/ fulfilled（已全部满足）',
    `remark` VARCHAR(500) NULL COMMENT '客户等级、交付周期与业务背景说明',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '需求创建时间',
    `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '需求最后更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_regional_demands_demand_no` (`demand_no`),
    KEY `idx_regional_demands_department_id` (`department_id`),
    KEY `idx_regional_demands_product_id` (`product_id`),
    KEY `idx_regional_demands_priority` (`priority`),
    KEY `idx_regional_demands_status` (`status`),
    CONSTRAINT `fk_regional_demands_department`
        FOREIGN KEY (`department_id`) REFERENCES `departments` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT `fk_regional_demands_product`
        FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='各区需求域：各销售大区商品需求、客户意向售价与配货履约台账表（仅销售专员与系统管理员可见）';

-- 1.6 销售订单域：正式销售订单表（sales_orders，仅 sales / admin 可见）
CREATE TABLE IF NOT EXISTS `sales_orders` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '销售订单主键 ID',
    `order_no` VARCHAR(32) NOT NULL COMMENT '销售订单唯一编号（格式：SO + 年月日 + 序号）',
    `ticket_no` VARCHAR(32) NULL COMMENT '关联的销售配货审批工单号（历史基线订单可为空）',
    `department_id` INT UNSIGNED NOT NULL COMMENT '成交销售大区 ID，外键关联 departments.id',
    `product_id` INT UNSIGNED NOT NULL COMMENT '成交商品 ID，外键关联 products.id',
    `qty` INT UNSIGNED NOT NULL COMMENT '销售成交数量（件）',
    `sale_unit_price` DECIMAL(10, 2) NOT NULL COMMENT '实际销售成交单价（人民币元）',
    `total_revenue` DECIMAL(12, 2) NOT NULL COMMENT '销售订单总收入（人民币元，= qty * sale_unit_price）',
    `status` VARCHAR(16) NOT NULL DEFAULT 'completed' COMMENT '订单状态：completed（已完成）/ pending（待履约）/ cancelled（已取消）',
    `order_date` DATE NOT NULL COMMENT '订单成交日期（YYYY-MM-DD）',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_sales_orders_order_no` (`order_no`),
    KEY `idx_sales_orders_ticket_no` (`ticket_no`),
    KEY `idx_sales_orders_department_id` (`department_id`),
    KEY `idx_sales_orders_product_id` (`product_id`),
    KEY `idx_sales_orders_status` (`status`),
    KEY `idx_sales_orders_order_date` (`order_date`),
    CONSTRAINT `fk_sales_orders_department`
        FOREIGN KEY (`department_id`) REFERENCES `departments` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT `fk_sales_orders_product`
        FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='销售订单域：正式销售订单、成交单价与销售收入明细表（仅销售专员与系统管理员可见）';

-- 1.7 财务毛利域：已实现销售毛利核算表（profit_records，仅 admin 独享）
CREATE TABLE IF NOT EXISTS `profit_records` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '毛利流水主键 ID',
    `order_no` VARCHAR(32) NOT NULL COMMENT '关联已完成销售订单编号（唯一，外键关联 sales_orders.order_no）',
    `product_id` INT UNSIGNED NOT NULL COMMENT '关联商品 ID，外键关联 products.id',
    `sku` VARCHAR(32) NOT NULL COMMENT '商品 SKU 编码',
    `qty` INT UNSIGNED NOT NULL COMMENT '已实现销售数量（件）',
    `cost_unit_price` DECIMAL(10, 2) NOT NULL COMMENT '核算进货单价（人民币元，取自 procurement_catalog）',
    `sale_unit_price` DECIMAL(10, 2) NOT NULL COMMENT '核算销售单价（人民币元，取自 sales_orders）',
    `total_cost` DECIMAL(12, 2) NOT NULL COMMENT '已售商品进货总成本 COGS（人民币元，= qty * cost_unit_price）',
    `total_revenue` DECIMAL(12, 2) NOT NULL COMMENT '已实现销售总收入（人民币元，= qty * sale_unit_price）',
    `gross_profit` DECIMAL(12, 2) NOT NULL COMMENT '已实现销售毛利（人民币元，= total_revenue - total_cost）',
    `profit_margin` DECIMAL(6, 2) NOT NULL COMMENT '销售毛利率百分比（%，= gross_profit / total_revenue * 100）',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '利润核算入账时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_profit_records_order_no` (`order_no`),
    KEY `idx_profit_records_product_id` (`product_id`),
    KEY `idx_profit_records_sku` (`sku`),
    KEY `idx_profit_records_created_at` (`created_at`),
    CONSTRAINT `fk_profit_records_order`
        FOREIGN KEY (`order_no`) REFERENCES `sales_orders` (`order_no`)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT `fk_profit_records_product`
        FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='财务毛利域：已完成销售订单的进价成本、销售收入、已实现毛利与毛利率流水表（仅系统管理员独享）';

-- ============================================================================
-- 二、系统管控 3 表建表（与只读业务账号 ai_reader 物理隔离）
-- ============================================================================

-- 2.1 系统登录账号表（users）
CREATE TABLE IF NOT EXISTS `users` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '用户主键 ID',
    `username` VARCHAR(64) NOT NULL COMMENT '企业登录账号（唯一：admin / buyer / sales）',
    `password_hash` VARCHAR(255) NOT NULL COMMENT 'PBKDF2-SHA256 随机盐密码哈希（严禁存储明文）',
    `role` VARCHAR(32) NOT NULL COMMENT '用户所属角色（admin / buyer / sales）',
    `display_name` VARCHAR(64) NOT NULL COMMENT '用户中文展示名称',
    `is_active` TINYINT(1) NOT NULL DEFAULT 1 COMMENT '账号启用状态（1=启用，0=停用）',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '账号创建时间',
    `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '账号更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_users_username` (`username`),
    KEY `idx_users_role` (`role`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='企业系统真实登录账号与 PBKDF2 哈希凭据表（与业务只读账号 ai_reader 物理隔离）';

-- 2.2 受控审批工单表（approval_tickets，仅保留 restock / sales_allocation / leave，统一由系统管理员审批）
CREATE TABLE IF NOT EXISTS `approval_tickets` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '审批工单自增主键 ID',
    `ticket_no` VARCHAR(32) NOT NULL COMMENT '审批工单唯一编号（格式：AP-YYYYMMDD-XXXX）',
    `ticket_type` VARCHAR(32) NOT NULL COMMENT '审批单类型（restock 采购补货 / sales_allocation 销售配货 / leave 员工请假）',
    `applicant_username` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '申请发起人登录账号（buyer / sales）',
    `applicant_role` VARCHAR(32) NOT NULL COMMENT '申请发起人角色（admin / buyer / sales）',
    `session_id` VARCHAR(128) NOT NULL COMMENT '发起草稿所属对话会话标识',
    `title` VARCHAR(200) NOT NULL COMMENT '审批单标题',
    `summary` VARCHAR(1000) NOT NULL COMMENT '审批单核心业务摘要说明',
    `payload_json` JSON NOT NULL COMMENT '结构化业务参数 JSON（补货明细、配货方案、请假日期与审查级别等）',
    `approver_role` VARCHAR(64) NOT NULL DEFAULT '系统管理员' COMMENT '唯一终审审批人角色（硬编码统一为 系统管理员）',
    `status` VARCHAR(32) NOT NULL DEFAULT 'draft' COMMENT '工单状态（draft 待本人确认 / pending_approval 待审批 / approved 已批准 / rejected 已驳回 / cancelled 已撤销）',
    `reviewer_username` VARCHAR(64) NULL COMMENT '实际执行审批处理的管理员登录账号',
    `reviewer_role` VARCHAR(32) NULL COMMENT '实际执行审批处理的角色（仅限 admin）',
    `reviewer_comment` VARCHAR(512) NULL COMMENT '审批处理意见或驳回原因',
    `execution_result_json` JSON NULL COMMENT '管理员批准后实际执行的事务变更明细（非 admin 出参严格剥离进价与利润字段）',
    `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '工单草稿创建时间',
    `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3) COMMENT '工单状态最后更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_approval_tickets_ticket_no` (`ticket_no`),
    KEY `idx_approval_tickets_applicant_username` (`applicant_username`),
    KEY `idx_approval_tickets_applicant_role` (`applicant_role`),
    KEY `idx_approval_tickets_ticket_type` (`ticket_type`),
    KEY `idx_approval_tickets_status` (`status`),
    KEY `idx_approval_tickets_session_id` (`session_id`),
    KEY `idx_approval_tickets_created_at` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='企业级 HITL 受控审批工单表（仅保留 restock / sales_allocation / leave，审批人统一为系统管理员）';

-- 2.3 全链路审计与监控日志表（audit_logs）
CREATE TABLE IF NOT EXISTS `audit_logs` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '审计日志自增主键 ID',
    `request_id` VARCHAR(64) NOT NULL COMMENT '单次请求唯一追踪标识',
    `session_id` VARCHAR(128) NOT NULL COMMENT '所属对话会话标识',
    `user_role` VARCHAR(32) NOT NULL COMMENT '请求发起角色（admin / buyer / sales）',
    `question` TEXT NOT NULL COMMENT '用户原始提问内容',
    `chat_mode` VARCHAR(32) NOT NULL COMMENT '请求指定的对话模式（auto / chat / rag / sql / hybrid / action）',
    `route` VARCHAR(32) NOT NULL COMMENT '实际命中的执行通道（chat / rag / sql / hybrid / action）',
    `sql_status` VARCHAR(16) NOT NULL DEFAULT 'none' COMMENT 'SQL 执行状态（success / rejected / error / none）',
    `generated_sql` TEXT NULL COMMENT '实际执行的只读 SQL 语句（未走 SQL 或被拦截时为空）',
    `retry_count` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT 'SQL 执行报错自动纠错重试次数',
    `is_blocked` TINYINT(1) NOT NULL DEFAULT 0 COMMENT '是否命中安全防线或 RBAC 越权拦截（0=否，1=是）',
    `block_reason` VARCHAR(512) NULL COMMENT '触发拦截时的中文原因说明',
    `latency_ms` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '端到端总耗时（毫秒）',
    `prompt_tokens` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '本轮累计 Prompt Token 数',
    `completion_tokens` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '本轮累计 Completion Token 数',
    `total_tokens` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '本轮累计总 Token 数',
    `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '审计日志落库时间',
    PRIMARY KEY (`id`),
    KEY `idx_audit_logs_request_id` (`request_id`),
    KEY `idx_audit_logs_session_id` (`session_id`),
    KEY `idx_audit_logs_user_role` (`user_role`),
    KEY `idx_audit_logs_route` (`route`),
    KEY `idx_audit_logs_is_blocked` (`is_blocked`),
    KEY `idx_audit_logs_created_at` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='企业级全链路问答审计与耗时/Token 监控日志表（与业务只读账号权限物理隔离）';

-- ============================================================================
-- 三、自洽基线数据灌入（库存、采购、销售、毛利完全闭环自洽）
-- ============================================================================

-- 3.1 销售大区（5 个真实大区/部门）
INSERT INTO `departments` (`id`, `name`, `region`, `manager`, `created_at`)
VALUES
    (1, '华东大区',     '华东', '王建国', '2023-03-01 09:00:00'),
    (2, '华南大区',     '华南', '陈嘉豪', '2023-03-15 09:00:00'),
    (3, '华北大区',     '华北', '林志远', '2023-04-01 09:00:00'),
    (4, '西南大区',     '西南', '周明轩', '2023-04-15 09:00:00'),
    (5, '企业大客户部', '全国', '赵启明', '2023-05-01 09:00:00')
AS new_dept
ON DUPLICATE KEY UPDATE
    `name` = new_dept.`name`,
    `region` = new_dept.`region`,
    `manager` = new_dept.`manager`,
    `created_at` = new_dept.`created_at`;

-- 3.2 公共商品与实时库存台账（10 款硬件 SKU，含 3 款低于安全库存的缺货商品，严禁含价格字段）
INSERT INTO `products` (`id`, `sku`, `name`, `category`, `stock_qty`, `safety_stock`)
VALUES
    (1,  'SKU-NB-001', '星云 Pro 14 商务笔记本',           '办公终端',  45, 20),
    (2,  'SKU-NB-002', '星云 Air 13 轻薄笔记本',           '办公终端',  12, 20), -- 缺货预警（缺口 8）
    (3,  'SKU-MN-003', '极光 27 英寸 4K 办公显示器',       '办公终端',  38, 15),
    (4,  'SKU-NW-004', '企业级千兆全光路由器 X8',          '网络设备',   8, 15), -- 缺货预警（缺口 7）
    (5,  'SKU-NW-005', '24 口千兆网管交换机 S24',          '网络设备',  26, 10),
    (6,  'SKU-MT-006', '智能视频会议一体机 M3',            '智能会议',   5, 10), -- 缺货预警（缺口 5）
    (7,  'SKU-MT-007', '无线全向会议麦克风 V2',            '智能会议',  34, 15),
    (8,  'SKU-SV-008', '边缘计算微服务器 Edge-100',        '算力设备',  14,  8),
    (9,  'SKU-AC-009', '企业级机械键盘与人体工学鼠标套装', '办公外设', 120, 40),
    (10, 'SKU-AC-010', '高容量移动固态硬盘 2TB',           '办公外设',  62, 25)
AS new_prod
ON DUPLICATE KEY UPDATE
    `sku` = new_prod.`sku`,
    `name` = new_prod.`name`,
    `category` = new_prod.`category`,
    `stock_qty` = new_prod.`stock_qty`,
    `safety_stock` = new_prod.`safety_stock`;

-- 3.3 采购目录与供应商进价（与销售报价配合使全系毛利率位于 28% ~ 38% 健康区间）
INSERT INTO `procurement_catalog` (
    `id`, `product_id`, `sku`, `purchase_unit_price`, `supplier_name`, `lead_time_days`
)
VALUES
    (1,  1,  'SKU-NB-001',  4800.00, '苏州华创精密制造有限公司',   3),
    (2,  2,  'SKU-NB-002',  3900.00, '苏州华创精密制造有限公司',   3),
    (3,  3,  'SKU-MN-003',  1620.00, '深圳视界光电科技有限公司',   2),
    (4,  4,  'SKU-NW-004',  2350.00, '杭州烽火数通设备有限公司',   4),
    (5,  5,  'SKU-NW-005',  1280.00, '杭州烽火数通设备有限公司',   3),
    (6,  6,  'SKU-MT-006',  5900.00, '广州智汇音视频设备有限公司', 5),
    (7,  7,  'SKU-MT-007',   860.00, '广州智汇音视频设备有限公司', 2),
    (8,  8,  'SKU-SV-008', 10800.00, '无锡昆仑算力硬件有限公司',   5),
    (9,  9,  'SKU-AC-009',   310.00, '东莞精工外设科技有限公司',   2),
    (10, 10, 'SKU-AC-010',   640.00, '合肥晶存半导体有限公司',     2)
AS new_cat
ON DUPLICATE KEY UPDATE
    `product_id` = new_cat.`product_id`,
    `sku` = new_cat.`sku`,
    `purchase_unit_price` = new_cat.`purchase_unit_price`,
    `supplier_name` = new_cat.`supplier_name`,
    `lead_time_days` = new_cat.`lead_time_days`;

-- 3.4 期初基线采购入库单（每款 SKU 采购入库总量 = 历史已完成销量 + 当前现货库存，库存与成本完全闭环）
INSERT INTO `purchase_orders` (
    `id`, `po_no`, `ticket_no`, `product_id`, `sku`,
    `qty`, `purchase_unit_price`, `total_cost`, `received_at`
)
VALUES
    (1,  'PO20260925001', NULL, 1,  'SKU-NB-001',  67,  4800.00, 321600.00, '2026-09-25 10:00:00'),
    (2,  'PO20260925002', NULL, 2,  'SKU-NB-002',  30,  3900.00, 117000.00, '2026-09-25 10:15:00'),
    (3,  'PO20260925003', NULL, 3,  'SKU-MN-003',  65,  1620.00, 105300.00, '2026-09-25 10:30:00'),
    (4,  'PO20260925004', NULL, 4,  'SKU-NW-004',  19,  2350.00,  44650.00, '2026-09-25 10:45:00'),
    (5,  'PO20260925005', NULL, 5,  'SKU-NW-005',  38,  1280.00,  48640.00, '2026-09-25 11:00:00'),
    (6,  'PO20260925006', NULL, 6,  'SKU-MT-006',  14,  5900.00,  82600.00, '2026-09-25 11:15:00'),
    (7,  'PO20260925007', NULL, 7,  'SKU-MT-007',  52,   860.00,  44720.00, '2026-09-25 11:30:00'),
    (8,  'PO20260925008', NULL, 8,  'SKU-SV-008',  23, 10800.00, 248400.00, '2026-09-25 11:45:00'),
    (9,  'PO20260925009', NULL, 9,  'SKU-AC-009', 160,   310.00,  49600.00, '2026-09-25 14:00:00'),
    (10, 'PO20260925010', NULL, 10, 'SKU-AC-010',  92,   640.00,  58880.00, '2026-09-25 14:15:00')
AS new_po
ON DUPLICATE KEY UPDATE
    `po_no` = new_po.`po_no`,
    `ticket_no` = new_po.`ticket_no`,
    `product_id` = new_po.`product_id`,
    `sku` = new_po.`sku`,
    `qty` = new_po.`qty`,
    `purchase_unit_price` = new_po.`purchase_unit_price`,
    `total_cost` = new_po.`total_cost`,
    `received_at` = new_po.`received_at`;

-- 3.5 历史销售订单（20 条：16 条 completed、2 条 pending、2 条 cancelled，覆盖全部 5 大区与 10 款 SKU）
INSERT INTO `sales_orders` (
    `id`, `order_no`, `ticket_no`, `department_id`, `product_id`,
    `qty`, `sale_unit_price`, `total_revenue`, `status`, `order_date`
)
VALUES
    -- 2026 年 10 月（6 条 completed）
    (1,  'SO20261005001', NULL, 1, 1,  10,  6899.00,  68990.00, 'completed', '2026-10-05'),
    (2,  'SO20261009002', NULL, 2, 6,   4,  8999.00,  35996.00, 'completed', '2026-10-09'),
    (3,  'SO20261014003', NULL, 1, 3,  15,  2299.00,  34485.00, 'completed', '2026-10-14'),
    (4,  'SO20261018004', NULL, 3, 4,   6,  3599.00,  21594.00, 'completed', '2026-10-18'),
    (5,  'SO20261022005', NULL, 4, 9,  40,   499.00,  19960.00, 'completed', '2026-10-22'),
    (6,  'SO20261027006', NULL, 5, 8,   5, 15800.00,  79000.00, 'completed', '2026-10-27'),

    -- 2026 年 11 月（6 条 completed + 1 条 cancelled）
    (7,  'SO20261103001', NULL, 2, 5,  12,  1899.00,  22788.00, 'completed', '2026-11-03'),
    (8,  'SO20261108002', NULL, 3, 7,  18,  1299.00,  23382.00, 'completed', '2026-11-08'),
    (9,  'SO20261112003', NULL, 1, 2,  10,  5499.00,  54990.00, 'completed', '2026-11-12'),
    (10, 'SO20261116004', NULL, 4, 10, 30,   899.00,  26970.00, 'completed', '2026-11-16'),
    (11, 'SO20261119005', NULL, 2, 7,   5,  1299.00,   6495.00, 'cancelled', '2026-11-19'),
    (12, 'SO20261120006', NULL, 5, 1,  12,  6999.00,  83988.00, 'completed', '2026-11-20'),
    (13, 'SO20261125007', NULL, 2, 2,   8,  5599.00,  44792.00, 'completed', '2026-11-25'),

    -- 2026 年 12 月（4 条 completed + 2 条 pending + 1 条 cancelled）
    (14, 'SO20261202001', NULL, 1, 8,   4, 16200.00,  64800.00, 'completed', '2026-12-02'),
    (15, 'SO20261206002', NULL, 5, 6,   5,  9299.00,  46495.00, 'completed', '2026-12-06'),
    (16, 'SO20261208003', NULL, 4, 5,   4,  1899.00,   7596.00, 'cancelled', '2026-12-08'),
    (17, 'SO20261210004', NULL, 3, 3,  12,  2350.00,  28200.00, 'completed', '2026-12-10'),
    (18, 'SO20261215005', NULL, 2, 4,   5,  3699.00,  18495.00, 'completed', '2026-12-15'),
    (19, 'SO20261218006', NULL, 4, 9,  30,   499.00,  14970.00, 'pending',   '2026-12-18'),
    (20, 'SO20261220007', NULL, 3, 10, 15,   899.00,  13485.00, 'pending',   '2026-12-20')
AS new_order
ON DUPLICATE KEY UPDATE
    `order_no` = new_order.`order_no`,
    `ticket_no` = new_order.`ticket_no`,
    `department_id` = new_order.`department_id`,
    `product_id` = new_order.`product_id`,
    `qty` = new_order.`qty`,
    `sale_unit_price` = new_order.`sale_unit_price`,
    `total_revenue` = new_order.`total_revenue`,
    `status` = new_order.`status`,
    `order_date` = new_order.`order_date`;

-- 3.6 基线财务毛利核算流水（与上述 16 条 completed 销售订单严格 1:1 闭环对应）
INSERT INTO `profit_records` (
    `id`, `order_no`, `product_id`, `sku`, `qty`,
    `cost_unit_price`, `sale_unit_price`,
    `total_cost`, `total_revenue`, `gross_profit`, `profit_margin`, `created_at`
)
VALUES
    (1,  'SO20261005001', 1,  'SKU-NB-001', 10,  4800.00,  6899.00, 48000.00, 68990.00, 20990.00, 30.42, '2026-10-05 18:00:00'),
    (2,  'SO20261009002', 6,  'SKU-MT-006',  4,  5900.00,  8999.00, 23600.00, 35996.00, 12396.00, 34.44, '2026-10-09 18:00:00'),
    (3,  'SO20261014003', 3,  'SKU-MN-003', 15,  1620.00,  2299.00, 24300.00, 34485.00, 10185.00, 29.53, '2026-10-14 18:00:00'),
    (4,  'SO20261018004', 4,  'SKU-NW-004',  6,  2350.00,  3599.00, 14100.00, 21594.00,  7494.00, 34.70, '2026-10-18 18:00:00'),
    (5,  'SO20261022005', 9,  'SKU-AC-009', 40,   310.00,   499.00, 12400.00, 19960.00,  7560.00, 37.88, '2026-10-22 18:00:00'),
    (6,  'SO20261027006', 8,  'SKU-SV-008',  5, 10800.00, 15800.00, 54000.00, 79000.00, 25000.00, 31.65, '2026-10-27 18:00:00'),
    (7,  'SO20261103001', 5,  'SKU-NW-005', 12,  1280.00,  1899.00, 15360.00, 22788.00,  7428.00, 32.60, '2026-11-03 18:00:00'),
    (8,  'SO20261108002', 7,  'SKU-MT-007', 18,   860.00,  1299.00, 15480.00, 23382.00,  7902.00, 33.80, '2026-11-08 18:00:00'),
    (9,  'SO20261112003', 2,  'SKU-NB-002', 10,  3900.00,  5499.00, 39000.00, 54990.00, 15990.00, 29.08, '2026-11-12 18:00:00'),
    (10, 'SO20261116004', 10, 'SKU-AC-010', 30,   640.00,   899.00, 19200.00, 26970.00,  7770.00, 28.81, '2026-11-16 18:00:00'),
    (11, 'SO20261120006', 1,  'SKU-NB-001', 12,  4800.00,  6999.00, 57600.00, 83988.00, 26388.00, 31.42, '2026-11-20 18:00:00'),
    (12, 'SO20261125007', 2,  'SKU-NB-002',  8,  3900.00,  5599.00, 31200.00, 44792.00, 13592.00, 30.34, '2026-11-25 18:00:00'),
    (13, 'SO20261202001', 8,  'SKU-SV-008',  4, 10800.00, 16200.00, 43200.00, 64800.00, 21600.00, 33.33, '2026-12-02 18:00:00'),
    (14, 'SO20261206002', 6,  'SKU-MT-006',  5,  5900.00,  9299.00, 29500.00, 46495.00, 16995.00, 36.55, '2026-12-06 18:00:00'),
    (15, 'SO20261210004', 3,  'SKU-MN-003', 12,  1620.00,  2350.00, 19440.00, 28200.00,  8760.00, 31.06, '2026-12-10 18:00:00'),
    (16, 'SO20261215005', 4,  'SKU-NW-004',  5,  2350.00,  3699.00, 11750.00, 18495.00,  6745.00, 36.47, '2026-12-15 18:00:00')
AS new_pr
ON DUPLICATE KEY UPDATE
    `order_no` = new_pr.`order_no`,
    `product_id` = new_pr.`product_id`,
    `sku` = new_pr.`sku`,
    `qty` = new_pr.`qty`,
    `cost_unit_price` = new_pr.`cost_unit_price`,
    `sale_unit_price` = new_pr.`sale_unit_price`,
    `total_cost` = new_pr.`total_cost`,
    `total_revenue` = new_pr.`total_revenue`,
    `gross_profit` = new_pr.`gross_profit`,
    `profit_margin` = new_pr.`profit_margin`,
    `created_at` = new_pr.`created_at`;

-- 3.7 各销售大区商品需求台账（10 条：包含供不应求的配货冲突场景与现货充足常规场景）
INSERT INTO `regional_demands` (
    `id`, `demand_no`, `department_id`, `product_id`,
    `requested_qty`, `fulfilled_qty`, `quoted_unit_price`, `priority`, `status`, `remark`
)
VALUES
    -- 紧俏冲突场景一：SKU-NB-002 星云 Air 13（现货 12 台，总需求 24 台 -> 严重供不应求）
    (1,  'DM-202612-001', 1, 2, 10, 0, 5699.00, 'high',   'open', '华东大区战略金融客户紧急扩容需求，客户意向单价 5699 元，要求本周内交付'),
    (2,  'DM-202612-002', 5, 2,  8, 0, 5799.00, 'high',   'open', '企业大客户部央国企总部年度集采加急单，最高优先级，意向单价 5799 元'),
    (3,  'DM-202612-003', 2, 2,  6, 0, 5399.00, 'medium', 'open', '华南大区渠道商常规补单，意向单价 5399 元，可接受分批交付'),

    -- 紧俏冲突场景二：SKU-NW-004 千兆全光路由器 X8（现货 8 台，总需求 11 台 -> 供不应求）
    (4,  'DM-202612-004', 5, 4,  6, 0, 3750.00, 'high',   'open', '企业大客户部政企园区核心网络割接加急单，要求 48 小时内发运'),
    (5,  'DM-202612-005', 3, 4,  5, 0, 3599.00, 'medium', 'open', '华北大区制造园区分支组网常规采购需求'),

    -- 紧俏冲突场景三：SKU-MT-006 智能视频会议一体机 M3（现货 5 台，总需求 7 台 -> 供不应求）
    (6,  'DM-202612-006', 1, 6,  4, 0, 9299.00, 'high',   'open', '华东大区上市公司董事会议室年底验收项目，高报价优先履约'),
    (7,  'DM-202612-007', 4, 6,  3, 0, 8899.00, 'low',    'open', '西南大区渠道展厅样机意向采购，交付周期宽松'),

    -- 现货充足常规场景：SKU-NB-001（现货 45 台）与 SKU-SV-008（现货 14 台）
    (8,  'DM-202612-008', 1, 1, 10, 0, 6999.00, 'medium', 'open', '华东大区互联网企业新员工入职批量配机需求'),
    (9,  'DM-202612-009', 2, 1,  8, 0, 6899.00, 'low',    'open', '华南大区代理商季度常规备货需求'),
    (10, 'DM-202612-010', 5, 8,  4, 0, 16500.00, 'high',  'open', '企业大客户部边缘推理集群一期部署，高单价优先交付')
AS new_demand
ON DUPLICATE KEY UPDATE
    `demand_no` = new_demand.`demand_no`,
    `department_id` = new_demand.`department_id`,
    `product_id` = new_demand.`product_id`,
    `requested_qty` = new_demand.`requested_qty`,
    `fulfilled_qty` = new_demand.`fulfilled_qty`,
    `quoted_unit_price` = new_demand.`quoted_unit_price`,
    `priority` = new_demand.`priority`,
    `status` = new_demand.`status`,
    `remark` = new_demand.`remark`;

-- ============================================================================
-- 四、MySQL 三账号物理最小权限隔离授权
-- ============================================================================

-- 4.1 ai_reader（NL2SQL 只读与财务聚合只读专用）
-- 仅授予上述 7 张业务表的 SELECT 权限；对 users / approval_tickets / audit_logs 零权限；严禁任何写权限
CREATE USER IF NOT EXISTS 'ai_reader'@'%' IDENTIFIED BY 'ai_reader_dev_123';
ALTER USER 'ai_reader'@'%' IDENTIFIED BY 'ai_reader_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`products` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`procurement_catalog` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`purchase_orders` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`departments` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`regional_demands` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`sales_orders` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`profit_records` TO 'ai_reader'@'%';

-- 4.2 ai_audit（全链路审计日志专用）
-- 仅授予 audit_logs 表的 SELECT / INSERT / DELETE 权限
CREATE USER IF NOT EXISTS 'ai_audit'@'%' IDENTIFIED BY 'ai_audit_dev_123';
ALTER USER 'ai_audit'@'%' IDENTIFIED BY 'ai_audit_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_audit'@'%';
GRANT SELECT, INSERT, DELETE ON `enterprise_biz`.`audit_logs` TO 'ai_audit'@'%';

-- 4.3 ai_workflow（认证与受控审批原子事务专用）
-- 严格按最小权限授予：users(SELECT)、approval_tickets(CRUD)、products(SELECT,UPDATE)、
-- procurement_catalog(SELECT)、purchase_orders(SELECT,INSERT,DELETE)、departments(SELECT)、
-- regional_demands(SELECT,UPDATE)、sales_orders(SELECT,INSERT,DELETE)、profit_records(SELECT,INSERT,DELETE)
CREATE USER IF NOT EXISTS 'ai_workflow'@'%' IDENTIFIED BY 'ai_workflow_dev_123';
ALTER USER 'ai_workflow'@'%' IDENTIFIED BY 'ai_workflow_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_workflow'@'%';
GRANT SELECT ON `enterprise_biz`.`users` TO 'ai_workflow'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `enterprise_biz`.`approval_tickets` TO 'ai_workflow'@'%';
GRANT SELECT, UPDATE ON `enterprise_biz`.`products` TO 'ai_workflow'@'%';
GRANT SELECT ON `enterprise_biz`.`procurement_catalog` TO 'ai_workflow'@'%';
GRANT SELECT, INSERT, DELETE ON `enterprise_biz`.`purchase_orders` TO 'ai_workflow'@'%';
GRANT SELECT ON `enterprise_biz`.`departments` TO 'ai_workflow'@'%';
GRANT SELECT, UPDATE ON `enterprise_biz`.`regional_demands` TO 'ai_workflow'@'%';
GRANT SELECT, INSERT, DELETE ON `enterprise_biz`.`sales_orders` TO 'ai_workflow'@'%';
GRANT SELECT, INSERT, DELETE ON `enterprise_biz`.`profit_records` TO 'ai_workflow'@'%';

FLUSH PRIVILEGES;
