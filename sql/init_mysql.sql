-- ============================================================================
-- 企业级智能知识库与问数助手（V0.3）MySQL 模拟业务库初始化脚本
-- 说明：
--   1. 统一采用 utf8mb4 编码，确保中文表/字段注释与业务数据无乱码；
--   2. 建表、模拟数据灌入与只读账号授权均具备幂等性，支持重复执行不报错；
--   3. 表与字段均附带清晰中文 COMMENT，供后续 NL2SQL 自动读取并理解表结构。
-- ============================================================================

SET NAMES utf8mb4;

-- 1. 初始化业务数据库
CREATE DATABASE IF NOT EXISTS `enterprise_biz`
    DEFAULT CHARACTER SET utf8mb4
    COLLATE utf8mb4_unicode_ci;

USE `enterprise_biz`;

-- 2. 建表：部门表（departments）
CREATE TABLE IF NOT EXISTS `departments` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '部门主键 ID',
    `name` VARCHAR(64) NOT NULL COMMENT '部门名称（唯一，如研发部、华东销售部）',
    `region` VARCHAR(32) NOT NULL COMMENT '所属区域或大区（如总部、华东、华南）',
    `manager` VARCHAR(32) NOT NULL COMMENT '部门负责人姓名',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '部门成立时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_departments_name` (`name`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='企业部门信息表，记录各业务与职能部门的名称、所属区域及负责人';

-- 3. 建表：商品与库存表（products）
CREATE TABLE IF NOT EXISTS `products` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '商品主键 ID',
    `sku` VARCHAR(32) NOT NULL COMMENT '商品唯一 SKU 编码',
    `name` VARCHAR(100) NOT NULL COMMENT '商品名称',
    `category` VARCHAR(50) NOT NULL COMMENT '商品分类（如办公终端、网络设备、智能会议、算力设备、办公外设）',
    `unit_price` DECIMAL(10, 2) NOT NULL COMMENT '商品销售单价（人民币元）',
    `stock_qty` INT NOT NULL DEFAULT 0 COMMENT '当前可用库存数量（件）',
    `safety_stock` INT NOT NULL DEFAULT 0 COMMENT '安全库存预警阈值（件），stock_qty 小于 safety_stock 表示存在缺货风险',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_products_sku` (`sku`),
    KEY `idx_products_category` (`category`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='企业商品与库存台账表，记录商品 SKU、分类、单价、当前库存及安全库存预警阈值';

-- 4. 建表：销售订单表（sales_orders）
CREATE TABLE IF NOT EXISTS `sales_orders` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '订单主键 ID',
    `order_no` VARCHAR(32) NOT NULL COMMENT '销售订单唯一编号（格式：SO + 年月日 + 序号）',
    `customer_name` VARCHAR(100) NOT NULL COMMENT '下单客户企业名称',
    `product_id` INT UNSIGNED NOT NULL COMMENT '购买商品 ID，外键关联 products.id',
    `department_id` INT UNSIGNED NOT NULL COMMENT '负责成交部门 ID，外键关联 departments.id',
    `quantity` INT UNSIGNED NOT NULL COMMENT '购买商品数量（件）',
    `total_amount` DECIMAL(12, 2) NOT NULL COMMENT '订单总金额（人民币元，等于商品单价乘以数量）',
    `status` VARCHAR(16) NOT NULL COMMENT '订单状态：已完成 / 待发货 / 已取消',
    `order_date` DATE NOT NULL COMMENT '订单下单日期（YYYY-MM-DD）',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_sales_orders_order_no` (`order_no`),
    KEY `idx_sales_orders_product_id` (`product_id`),
    KEY `idx_sales_orders_department_id` (`department_id`),
    KEY `idx_sales_orders_status` (`status`),
    KEY `idx_sales_orders_order_date` (`order_date`),
    CONSTRAINT `fk_sales_orders_product`
        FOREIGN KEY (`product_id`) REFERENCES `products` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT,
    CONSTRAINT `fk_sales_orders_department`
        FOREIGN KEY (`department_id`) REFERENCES `departments` (`id`)
        ON UPDATE CASCADE ON DELETE RESTRICT
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='企业销售订单明细表，记录客户下单商品、归属部门、数量、总金额、履约状态与下单日期';

-- 5. 幂等灌入模拟部门数据（5 个部门）
INSERT INTO `departments` (`id`, `name`, `region`, `manager`, `created_at`)
VALUES
    (1, '研发部', '总部', '张明远', '2023-03-01 09:00:00'),
    (2, '供应链部', '华东', '李思琪', '2023-03-15 09:00:00'),
    (3, '华东销售部', '华东', '王建国', '2023-04-01 09:00:00'),
    (4, '华南销售部', '华南', '陈嘉豪', '2023-04-10 09:00:00'),
    (5, '财务部', '总部', '周婉清', '2023-03-01 09:00:00')
AS new_dept
ON DUPLICATE KEY UPDATE
    `name` = new_dept.`name`,
    `region` = new_dept.`region`,
    `manager` = new_dept.`manager`,
    `created_at` = new_dept.`created_at`;

-- 6. 幂等灌入模拟商品与库存数据（10 种商品，其中 3 种故意低于安全库存以便测试缺货预警）
INSERT INTO `products` (`id`, `sku`, `name`, `category`, `unit_price`, `stock_qty`, `safety_stock`)
VALUES
    (1,  'SKU-NB-001', '星云 Pro 14 商务笔记本',           '办公终端', 6899.00,  45, 20),
    (2,  'SKU-NB-002', '星云 Air 13 轻薄笔记本',           '办公终端', 5499.00,  12, 20), -- 低于安全库存（缺口 8）
    (3,  'SKU-MN-003', '极光 27 英寸 4K 办公显示器',       '办公终端', 2299.00,  38, 15),
    (4,  'SKU-NW-004', '企业级千兆全光路由器 X8',          '网络设备', 3599.00,   8, 15), -- 低于安全库存（缺口 7）
    (5,  'SKU-NW-005', '24 口千兆网管交换机 S24',          '网络设备', 1899.00,  26, 10),
    (6,  'SKU-MT-006', '智能视频会议一体机 M3',            '智能会议', 8999.00,   5, 10), -- 低于安全库存（缺口 5）
    (7,  'SKU-MT-007', '无线全向会议麦克风 V2',            '智能会议', 1299.00,  34, 15),
    (8,  'SKU-SV-008', '边缘计算微服务器 Edge-100',        '算力设备', 15800.00, 14,  8),
    (9,  'SKU-AC-009', '企业级机械键盘与人体工学鼠标套装', '办公外设',  499.00, 120, 40),
    (10, 'SKU-AC-010', '高容量移动固态硬盘 2TB',           '办公外设',  899.00,  62, 25)
AS new_prod
ON DUPLICATE KEY UPDATE
    `sku` = new_prod.`sku`,
    `name` = new_prod.`name`,
    `category` = new_prod.`category`,
    `unit_price` = new_prod.`unit_price`,
    `stock_qty` = new_prod.`stock_qty`,
    `safety_stock` = new_prod.`safety_stock`;

-- 7. 幂等灌入模拟销售订单数据（28 条，覆盖 2026-09 至 2026-12，含已完成 / 待发货 / 已取消）
INSERT INTO `sales_orders` (
    `id`, `order_no`, `customer_name`, `product_id`, `department_id`,
    `quantity`, `total_amount`, `status`, `order_date`
)
VALUES
    -- 2026 年 9 月（7 条）
    (1,  'SO20260902001', '沪上智联科技有限公司',       1, 3,  5, 34495.00, '已完成', '2026-09-02'),
    (2,  'SO20260905002', '鹏城云创信息技术有限公司',   6, 4,  2, 17998.00, '已完成', '2026-09-05'),
    (3,  'SO20260909003', '江南数科软件股份有限公司',   3, 3, 10, 22990.00, '已完成', '2026-09-09'),
    (4,  'SO20260914004', '粤海物流供应链集团',         4, 4,  4, 14396.00, '已完成', '2026-09-14'),
    (5,  'SO20260918005', '苏杭精密制造有限公司',       9, 2, 30, 14970.00, '已完成', '2026-09-18'),
    (6,  'SO20260922006', '珠江智慧医疗科技',           2, 4,  3, 16497.00, '已取消', '2026-09-22'),
    (7,  'SO20260928007', '申城金融数据服务有限公司',   8, 1,  2, 31600.00, '已完成', '2026-09-28'),

    -- 2026 年 10 月（7 条）
    (8,  'SO20261008001', '杭州云栖电商科技有限公司',   1, 3,  8, 55192.00, '已完成', '2026-10-08'),
    (9,  'SO20261011002', '深圳前海星耀科技',           5, 4,  6, 11394.00, '已完成', '2026-10-11'),
    (10, 'SO20261015003', '南京启明教育集团',           7, 3, 12, 15588.00, '已完成', '2026-10-15'),
    (11, 'SO20261019004', '广州南沙港务数字化中心',     8, 4,  3, 47400.00, '已完成', '2026-10-19'),
    (12, 'SO20261023005', '无锡宏远半导体有限公司',    10, 2, 20, 17980.00, '已完成', '2026-10-23'),
    (13, 'SO20261026006', '东莞智造装备有限公司',       4, 4,  2,  7198.00, '已取消', '2026-10-26'),
    (14, 'SO20261030007', '上海浦江新能源科技',         6, 3,  3, 26997.00, '已完成', '2026-10-30'),

    -- 2026 年 11 月（7 条）
    (15, 'SO20261103001', '苏州工业园生物医药实验室',   8, 3,  4, 63200.00, '已完成', '2026-11-03'),
    (16, 'SO20261107002', '佛山顺德智能家居集团',       2, 4,  6, 32994.00, '已完成', '2026-11-07'),
    (17, 'SO20261111003', '宁波海运信息科技有限公司',   5, 2,  8, 15192.00, '已完成', '2026-11-11'),
    (18, 'SO20261114004', '厦门鹭岛软件园运营公司',     3, 4, 15, 34485.00, '已完成', '2026-11-14'),
    (19, 'SO20261118005', '合肥科创新材料研究院',       1, 3,  4, 27596.00, '已完成', '2026-11-18'),
    (20, 'SO20261122006', '珠海横琴跨境金融科技',       7, 4,  5,  6495.00, '已取消', '2026-11-22'),
    (21, 'SO20261127007', '沪上智联科技有限公司',       4, 1,  5, 17995.00, '已完成', '2026-11-27'),

    -- 2026 年 12 月（7 条）
    (22, 'SO20261202001', '杭州云栖电商科技有限公司',   2, 3, 10, 54990.00, '已完成', '2026-12-02'),
    (23, 'SO20261205002', '深圳前海星耀科技',           6, 4,  4, 35996.00, '已完成', '2026-12-05'),
    (24, 'SO20261209003', '江南数科软件股份有限公司',   9, 3, 40, 19960.00, '已完成', '2026-12-09'),
    (25, 'SO20261212004', '广州天河数字文创产业园',    10, 4, 15, 13485.00, '待发货', '2026-12-12'),
    (26, 'SO20261216005', '常州新能源电池制造有限公司', 8, 3,  2, 31600.00, '待发货', '2026-12-16'),
    (27, 'SO20261219006', '鹏城云创信息技术有限公司',   1, 4,  6, 41394.00, '待发货', '2026-12-19'),
    (28, 'SO20261221007', '南京启明教育集团',           3, 2,  8, 18392.00, '待发货', '2026-12-21')
AS new_order
ON DUPLICATE KEY UPDATE
    `order_no` = new_order.`order_no`,
    `customer_name` = new_order.`customer_name`,
    `product_id` = new_order.`product_id`,
    `department_id` = new_order.`department_id`,
    `quantity` = new_order.`quantity`,
    `total_amount` = new_order.`total_amount`,
    `status` = new_order.`status`,
    `order_date` = new_order.`order_date`;

-- 8. 建表：全链路审计与性能监控日志表（audit_logs，V0.7 新增）
-- 严禁将该表加入 NL2SQL 白名单，仅允许独立审计账号 ai_audit 访问
CREATE TABLE IF NOT EXISTS `audit_logs` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '审计日志自增主键 ID',
    `request_id` VARCHAR(64) NOT NULL COMMENT '单次请求唯一追踪标识',
    `session_id` VARCHAR(128) NOT NULL COMMENT '所属对话会话标识',
    `user_role` VARCHAR(32) NOT NULL COMMENT '请求发起角色（admin / east_manager / staff）',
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

-- 9. 建表：Human-in-the-Loop 受控审批工单表（approval_tickets，V0.8 新增）
-- 严禁将该表加入 NL2SQL 白名单，仅允许独立工作流账号 ai_workflow 访问
CREATE TABLE IF NOT EXISTS `approval_tickets` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '审批工单自增主键 ID',
    `ticket_no` VARCHAR(32) NOT NULL COMMENT '审批工单唯一编号（格式：AP-YYYYMMDD-XXXX）',
    `ticket_type` VARCHAR(32) NOT NULL COMMENT '审批单类型（leave 请假 / attendance_fix 外勤补卡 / restock 缺货补货）',
    `applicant_role` VARCHAR(32) NOT NULL COMMENT '申请发起人角色（admin / east_manager / staff）',
    `session_id` VARCHAR(128) NOT NULL COMMENT '发起草稿所属对话会话标识',
    `title` VARCHAR(200) NOT NULL COMMENT '审批单标题',
    `summary` VARCHAR(1000) NOT NULL COMMENT '审批单核心业务摘要说明',
    `payload_json` JSON NOT NULL COMMENT '结构化业务参数 JSON（如缺货明细与估算总额、请假日期天数、补卡时间原因等）',
    `approver_role` VARCHAR(64) NOT NULL COMMENT '结合企业制度推导的应审批人角色（如 部门经理 / 供应链总监 / 财务VP）',
    `status` VARCHAR(32) NOT NULL DEFAULT 'draft' COMMENT '工单状态（draft 待本人确认 / pending_approval 待审批 / approved 已批准 / rejected 已驳回 / cancelled 已撤销）',
    `reviewer_role` VARCHAR(32) NULL COMMENT '实际执行审批处理的角色（仅限 admin）',
    `reviewer_comment` VARCHAR(512) NULL COMMENT '审批处理意见或驳回原因',
    `created_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) COMMENT '工单草稿创建时间',
    `updated_at` DATETIME(3) NOT NULL DEFAULT CURRENT_TIMESTAMP(3) ON UPDATE CURRENT_TIMESTAMP(3) COMMENT '工单状态最后更新时间',
    PRIMARY KEY (`id`),
    UNIQUE KEY `uk_approval_tickets_ticket_no` (`ticket_no`),
    KEY `idx_approval_tickets_applicant_role` (`applicant_role`),
    KEY `idx_approval_tickets_ticket_type` (`ticket_type`),
    KEY `idx_approval_tickets_status` (`status`),
    KEY `idx_approval_tickets_session_id` (`session_id`),
    KEY `idx_approval_tickets_created_at` (`created_at`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='企业级 HITL 受控审批工单表（对话阶段仅写 draft，与业务只读账号物理隔离）';

-- 10. 创建专供 AI 问数使用的只读账号（仅授予三张业务表的 SELECT 权限，对 audit_logs 与 approval_tickets 零权限）
CREATE USER IF NOT EXISTS 'ai_reader'@'%' IDENTIFIED BY 'ai_reader_dev_123';
ALTER USER 'ai_reader'@'%' IDENTIFIED BY 'ai_reader_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`departments` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`products` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`sales_orders` TO 'ai_reader'@'%';

-- 11. 创建专供审计日志读写的最小权限账号（仅授予 audit_logs 表的 SELECT/INSERT/DELETE，对业务三表及 approval_tickets 零权限）
CREATE USER IF NOT EXISTS 'ai_audit'@'%' IDENTIFIED BY 'ai_audit_dev_123';
ALTER USER 'ai_audit'@'%' IDENTIFIED BY 'ai_audit_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_audit'@'%';
GRANT SELECT, INSERT, DELETE ON `enterprise_biz`.`audit_logs` TO 'ai_audit'@'%';

-- 12. 创建专供 HITL 受控审批工作流的最小权限账号（仅授予 approval_tickets 的 SELECT/INSERT/UPDATE/DELETE，对业务三表及 audit_logs 零权限）
CREATE USER IF NOT EXISTS 'ai_workflow'@'%' IDENTIFIED BY 'ai_workflow_dev_123';
ALTER USER 'ai_workflow'@'%' IDENTIFIED BY 'ai_workflow_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_workflow'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `enterprise_biz`.`approval_tickets` TO 'ai_workflow'@'%';
FLUSH PRIVILEGES;
