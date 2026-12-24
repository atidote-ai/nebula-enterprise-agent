-- ============================================================================
-- 企业级智能知识库与问数助手（V1.0）MySQL 模拟业务库初始化脚本
-- 说明：
--   1. 统一采用 utf8mb4 编码，确保中文表/字段注释与业务数据无乱码；
--   2. 建表、模拟数据灌入与三账号物理隔离授权均具备幂等性，支持重复执行不报错；
--   3. 业务 4 表（departments / products / sales_orders / regional_demands）附带完整中文 COMMENT，
--      供 NL2SQL 按角色白名单读取；系统管控表（users / audit_logs / approval_tickets）与 ai_reader 物理隔离。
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
    `name` VARCHAR(64) NOT NULL COMMENT '部门名称（唯一，如研发部、华东销售部、企业大客户部）',
    `region` VARCHAR(32) NOT NULL COMMENT '所属区域或大区（如总部、华东、华南、全国）',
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
    `total_amount` DECIMAL(12, 2) NOT NULL COMMENT '订单总金额（人民币元，等于成交单价乘以数量）',
    `status` VARCHAR(16) NOT NULL COMMENT '订单状态：已完成 / completed（审批配货生成） / 待发货 / 已取消',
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

-- 5. 建表：各地区商品需求表（regional_demands，V1.0 新增）
CREATE TABLE IF NOT EXISTS `regional_demands` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '需求记录主键 ID',
    `demand_no` VARCHAR(32) NOT NULL COMMENT '各地区需求唯一编号（如 DM-202612-001）',
    `department_id` INT UNSIGNED NOT NULL COMMENT '提报需求的业务部门或大区 ID，外键关联 departments.id',
    `product_id` INT UNSIGNED NOT NULL COMMENT '需求商品 ID，外键关联 products.id',
    `requested_qty` INT UNSIGNED NOT NULL COMMENT '该地区提报的商品总需求数量（件）',
    `fulfilled_qty` INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '当前已批准配货出货的数量（件），剩余待满足数量 = requested_qty - fulfilled_qty',
    `quoted_unit_price` DECIMAL(10, 2) NOT NULL COMMENT '客户意向采购单价（人民币元），现货紧张时用于评估毛利与配货优先级',
    `priority` VARCHAR(16) NOT NULL DEFAULT 'medium' COMMENT '需求紧急优先级：high（高优先）/ medium（中优先）/ low（低优先）',
    `status` VARCHAR(16) NOT NULL DEFAULT 'open' COMMENT '需求履约状态：open（未配货）/ partial（部分已配货）/ fulfilled（已全部满足）',
    `remark` VARCHAR(500) NULL COMMENT '业务背景、客户等级与交付周期要求说明',
    `created_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '需求提报创建时间',
    `updated_at` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP COMMENT '需求配货状态最后更新时间',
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
  COMMENT='各地区业务部门商品采购与配货需求台账表，记录需求数量、已配货量、意向报价、紧急优先级与履约状态';

-- 6. 幂等灌入模拟部门数据（6 个部门，含企业大客户部以支撑多区配货博弈）
INSERT INTO `departments` (`id`, `name`, `region`, `manager`, `created_at`)
VALUES
    (1, '研发部',       '总部', '张明远', '2023-03-01 09:00:00'),
    (2, '供应链部',     '华东', '李思琪', '2023-03-15 09:00:00'),
    (3, '华东销售部',   '华东', '王建国', '2023-04-01 09:00:00'),
    (4, '华南销售部',   '华南', '陈嘉豪', '2023-04-10 09:00:00'),
    (5, '财务部',       '总部', '周婉清', '2023-03-01 09:00:00'),
    (6, '企业大客户部', '全国', '赵启明', '2023-05-01 09:00:00')
AS new_dept
ON DUPLICATE KEY UPDATE
    `name` = new_dept.`name`,
    `region` = new_dept.`region`,
    `manager` = new_dept.`manager`,
    `created_at` = new_dept.`created_at`;

-- 7. 幂等灌入模拟商品与库存数据（10 种商品，其中 3 种低于安全库存）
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

-- 8. 幂等灌入模拟销售订单数据（28 条，覆盖 2026-09 至 2026-12，含已完成 / 待发货 / 已取消）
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

-- 9. 幂等灌入模拟各地区商品需求数据（10 条：覆盖紧俏供不应求与现货充足两类配货决策场景）
INSERT INTO `regional_demands` (
    `id`, `demand_no`, `department_id`, `product_id`,
    `requested_qty`, `fulfilled_qty`, `quoted_unit_price`, `priority`, `status`, `remark`
)
VALUES
    -- 紧俏场景一：SKU-NB-002 星云 Air 13（现货 12 台，总需求 24 台 -> 严重供不应求，三区优先级与报价分化）
    (1,  'DM-202612-001', 3, 2, 10, 0, 5699.00, 'high',   'open', '华东战略金融客户紧急扩容采购，报价高于基准价 200 元，要求本周内交付'),
    (2,  'DM-202612-002', 6, 2,  8, 0, 5799.00, 'high',   'open', '央国企总部年度集采加急单，企业大客户最高优先级，意向单价 5799 元'),
    (3,  'DM-202612-003', 4, 2,  6, 0, 5399.00, 'medium', 'open', '华南渠道商常规补单，意向单价略低于基准价，可接受分批交付'),

    -- 紧俏场景二：SKU-NW-004 千兆全光路由器 X8（现货 8 台，总需求 11 台 -> 供不应求）
    (4,  'DM-202612-004', 6, 4,  6, 0, 3750.00, 'high',   'open', '政企园区核心网络割接加急单，大客户 SLA 要求 48 小时内发运'),
    (5,  'DM-202612-005', 4, 4,  5, 0, 3599.00, 'medium', 'open', '华南制造园区分支组网常规采购需求'),

    -- 紧俏场景三：SKU-MT-006 智能视频会议一体机 M3（现货 5 台，总需求 7 台 -> 供不应求）
    (6,  'DM-202612-006', 3, 6,  4, 0, 9299.00, 'high',   'open', '上海上市公司董事会议室年底验收项目，高报价高毛利'),
    (7,  'DM-202612-007', 4, 6,  3, 0, 8899.00, 'low',    'open', '华南渠道展厅样机意向采购，交付周期宽松'),

    -- 现货充足场景：SKU-NB-001（现货 45 台）与 SKU-SV-008（现货 14 台），便于常规配货与扣库存实测
    (8,  'DM-202612-008', 3, 1, 10, 0, 6999.00, 'medium', 'open', '华东互联网企业新员工入职批量配机需求'),
    (9,  'DM-202612-009', 4, 1,  8, 0, 6899.00, 'low',    'open', '华南代理商季度常规备货需求'),
    (10, 'DM-202612-010', 6, 8,  4, 0, 16500.00, 'high',  'open', '重点算力大客户边缘推理集群一期部署，高单价优先交付')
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

-- 10. 建表：系统登录账号表（users，V1.0 新增）
-- 严禁将该表加入 NL2SQL 白名单；仅允许 ai_workflow 只读查询，密码哈希由 scripts/init_mysql.py 使用 PBKDF2 加盐写入
CREATE TABLE IF NOT EXISTS `users` (
    `id` INT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '用户主键 ID',
    `username` VARCHAR(64) NOT NULL COMMENT '企业登录账号（唯一）',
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
  COMMENT='企业系统真实登录账号与哈希凭据表（与业务只读账号 ai_reader 物理隔离）';

-- 11. 建表：全链路审计与性能监控日志表（audit_logs，V0.7 ~ V1.0）
-- 严禁将该表加入 NL2SQL 白名单，仅允许独立审计账号 ai_audit 访问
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

-- 12. 建表：Human-in-the-Loop 受控审批工单表（approval_tickets，V0.8 ~ V1.0）
-- 严禁将该表加入 NL2SQL 白名单，仅允许独立工作流账号 ai_workflow 访问
CREATE TABLE IF NOT EXISTS `approval_tickets` (
    `id` BIGINT UNSIGNED NOT NULL AUTO_INCREMENT COMMENT '审批工单自增主键 ID',
    `ticket_no` VARCHAR(32) NOT NULL COMMENT '审批工单唯一编号（格式：AP-YYYYMMDD-XXXX）',
    `ticket_type` VARCHAR(32) NOT NULL COMMENT '审批单类型（restock 采购补货 / sales_allocation 销售配货 / leave 员工请假）',
    `applicant_username` VARCHAR(64) NOT NULL DEFAULT '' COMMENT '申请发起人登录账号（如 buyer / sales）',
    `applicant_role` VARCHAR(32) NOT NULL COMMENT '申请发起人角色（admin / buyer / sales）',
    `session_id` VARCHAR(128) NOT NULL COMMENT '发起草稿所属对话会话标识',
    `title` VARCHAR(200) NOT NULL COMMENT '审批单标题',
    `summary` VARCHAR(1000) NOT NULL COMMENT '审批单核心业务摘要说明',
    `payload_json` JSON NOT NULL COMMENT '结构化业务参数 JSON（如补货明细、配货方案、请假日期天数等）',
    `approver_role` VARCHAR(64) NOT NULL COMMENT '结合企业制度推导的应审批人角色（如 部门经理 / 供应链总监 / 财务VP / 系统管理员）',
    `status` VARCHAR(32) NOT NULL DEFAULT 'draft' COMMENT '工单状态（draft 待本人确认 / pending_approval 待审批 / approved 已批准 / rejected 已驳回 / cancelled 已撤销）',
    `reviewer_username` VARCHAR(64) NULL COMMENT '实际执行审批处理的管理员登录账号',
    `reviewer_role` VARCHAR(32) NULL COMMENT '实际执行审批处理的角色（仅限 admin）',
    `reviewer_comment` VARCHAR(512) NULL COMMENT '审批处理意见或驳回原因',
    `execution_result_json` JSON NULL COMMENT '管理员批准后实际执行的事务变更明细（如库存前后变化、需求更新状态与生成订单号）',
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
  COMMENT='企业级 HITL 受控审批工单表（对话阶段仅写 draft，批准后在受控事务中变更业务表）';

-- 13. 物理权限隔离一：ai_reader（大模型 NL2SQL 专用）
-- 仅授予业务 4 表的 SELECT 只读权限；对 users、audit_logs、approval_tickets 零权限，且无任何写权限
CREATE USER IF NOT EXISTS 'ai_reader'@'%' IDENTIFIED BY 'ai_reader_dev_123';
ALTER USER 'ai_reader'@'%' IDENTIFIED BY 'ai_reader_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`departments` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`products` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`sales_orders` TO 'ai_reader'@'%';
GRANT SELECT ON `enterprise_biz`.`regional_demands` TO 'ai_reader'@'%';

-- 14. 物理权限隔离二：ai_audit（全链路审计专用）
-- 仅授予 audit_logs 的 SELECT / INSERT / DELETE 权限
CREATE USER IF NOT EXISTS 'ai_audit'@'%' IDENTIFIED BY 'ai_audit_dev_123';
ALTER USER 'ai_audit'@'%' IDENTIFIED BY 'ai_audit_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_audit'@'%';
GRANT SELECT, INSERT, DELETE ON `enterprise_biz`.`audit_logs` TO 'ai_audit'@'%';

-- 15. 物理权限隔离三：ai_workflow（认证与受控审批业务事务专用）
-- 严格按最小权限授予：users(SELECT)、approval_tickets(CRUD)、products(SELECT/UPDATE)、
-- regional_demands(SELECT/UPDATE)、sales_orders(SELECT/INSERT/DELETE)、departments(SELECT)；对 audit_logs 零权限
CREATE USER IF NOT EXISTS 'ai_workflow'@'%' IDENTIFIED BY 'ai_workflow_dev_123';
ALTER USER 'ai_workflow'@'%' IDENTIFIED BY 'ai_workflow_dev_123';
REVOKE ALL PRIVILEGES, GRANT OPTION FROM 'ai_workflow'@'%';
GRANT SELECT ON `enterprise_biz`.`users` TO 'ai_workflow'@'%';
GRANT SELECT, INSERT, UPDATE, DELETE ON `enterprise_biz`.`approval_tickets` TO 'ai_workflow'@'%';
GRANT SELECT, UPDATE ON `enterprise_biz`.`products` TO 'ai_workflow'@'%';
GRANT SELECT, UPDATE ON `enterprise_biz`.`regional_demands` TO 'ai_workflow'@'%';
GRANT SELECT, INSERT, DELETE ON `enterprise_biz`.`sales_orders` TO 'ai_workflow'@'%';
GRANT SELECT ON `enterprise_biz`.`departments` TO 'ai_workflow'@'%';
FLUSH PRIVILEGES;
