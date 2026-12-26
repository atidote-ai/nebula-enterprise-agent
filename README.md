# 星云智控（Nebula OS）V2.0

面向企业进销存与经营协同场景的 **RAG + Agent + HITL（Human-in-the-Loop）** 全栈 AI 应用系统。系统将自然语言知识问答、受控业务问数、动态图表分析与确定性审批事务落库打通，通过四域物理拆表、三角色 RBAC 权限隔离与数据库行锁事务，确保大模型能力在企业敏感经营数据场景下安全可控、可审计、可落库。

---

## 核心特性

- **多角色权限隔离与 JWT 鉴权**
  - 内置 `admin`（系统管理员）、`buyer`（采购专员）、`sales`（销售专员）三角色，基于 `PBKDF2-HMAC-SHA256` 随机盐密码哈希与 Bearer JWT 鉴权，并按真实登录账号物理隔离 Redis 多轮对话会话与可见业务数据。
- **受控 NL2SQL 问数与动态图表**
  - 按当前角色动态注入允许访问的业务表 Schema，结合只读安检门、SQL 报错自愈重试与行数/超时限制，支持在前端自动渲染柱状图/折线图与结构化数据表，并提供受控 Excel/CSV 导出。
- **企业制度 RAG 混合检索与原文溯源**
  - 支持 PDF、DOCX、XLSX、Markdown、TXT 全格式文档解析切片，采用本地 Chroma 向量检索（`BAAI/bge-small-zh-v1.5`）与 `jieba + BM25` 关键词检索双路召回，经 RRF 融合排序与最低余弦相似度阈值过滤后流式输出带原文片段与来源标注的回答。
- **AI 起草 + `PATCH` 草稿受控编辑 + 管理员审批事务闭环**
  - 大模型仅负责意图识别与参数提取，一切查库核价、在途防重、防超卖与审批级别判定均由确定性 Python 引擎完成；
  - 申请人可通过 `PATCH /api/v1/workflows/tickets/{ticket_no}` 调整待确认草稿参数，后端即时重算金额并复核红线，确认提交后由管理员终审批准并原子事务更新业务库。

---

## 系统架构图

```mermaid
flowchart TB
    FE["Web 前端 (React + Tailwind + Recharts)"]
    AUTH["JWT 鉴权与三角色 RBAC 上下文 (admin / buyer / sales)"]
    ROUTER["Agent 智能路由"]

    subgraph ENGINE["三路受控执行引擎"]
        direction LR
        RAG["RAG 混合检索与原文溯源 (Chroma + BM25 + RRF)"]
        SQL["受控 NL2SQL + 表白名单安检门与导出拦截"]
        WF["确定性审批引擎 + PATCH 草稿重算 + FOR UPDATE 行锁"]
    end

    subgraph STORAGE["持久化与隔离层"]
        direction LR
        CHROMA["Chroma 本地向量库"]
        MYSQL["MySQL 四域物理拆表 (三最小权限账号)"]
        REDIS["Redis 账号级会话隔离"]
    end

    FE --> AUTH
    AUTH --> ROUTER
    ROUTER --> RAG
    ROUTER --> SQL
    ROUTER --> WF
    RAG --> CHROMA
    SQL --> MYSQL
    WF --> MYSQL
    ROUTER --> REDIS
```

---

## 安全与工程亮点

### 1. 四域物理拆表与数据库最小权限隔离

系统在 MySQL 中将 7 张业务表按安全边界拆分为 4 个物理域，并与 3 张系统管控表隔离：

| 数据域 | 数据表 | 安全设计说明 |
| :--- | :--- | :--- |
| **公共库存域** | `products` | 仅保留 SKU、名称、分类、现货库存与安全库存，**严禁包含进价或售价字段**，从表结构根除价格泄露 |
| **采购价格与入库域** | `procurement_catalog`、`purchase_orders` | 存放采购进货单价、签约供应商、交付周期与正式采购入库流水，仅 `buyer` / `admin` 可见 |
| **销售大区与订单域** | `departments`、`regional_demands`、`sales_orders` | 存放销售大区、配货需求、客户意向单价与已完成销售订单，仅 `sales` / `admin` 可见 |
| **财务毛利域** | `profit_records` | 逐单销售收入、采购成本、已实现毛利与毛利率流水，**仅 `admin` 可见** |
| **系统管控域** | `users`、`approval_tickets`、`audit_logs` | 与只读问数账号 `ai_reader` 物理隔离，防止通过 SQL 问数探测密码哈希、审批单或审计日志 |

数据库层面拆分三个最小权限 MySQL 账号：`ai_reader`（业务 7 表只读）、`ai_audit`（仅 `audit_logs` 权限）、`ai_workflow`（工单及受控业务表事务权限）。

### 2. 三角色 RBAC 权限矩阵

| 角色 | 允许问数范围（物理表白名单） | 可发起工单 | 知识库管理 | 审批终审 / 财务毛利 / 全链路审计 |
| :--- | :--- | :--- | :---: | :---: |
| **`admin`（系统管理员）** | 全部 7 张业务表（唯一可查 `profit_records`） | 专职终审，不发起业务单 | 上传 / 删除 / 检索 | 全部允许 |
| **`buyer`（采购专员）** | `products`、`procurement_catalog`、`purchase_orders`（3 表） | 采购补货 `restock`、请假 `leave` | 仅只读检索 | 禁止（后端返回 `403`） |
| **`sales`（销售专员）** | `products`、`departments`、`regional_demands`、`sales_orders`（4 表） | 销售配货 `sales_allocation`、请假 `leave` | 仅只读检索 | 禁止（后端返回 `403`） |

此外，工单查询接口在响应序列化层对非 `admin` 角色执行二次出参脱敏，彻底剥离 `execution_result` 中的进价、成本、毛利及利润率字段。

### 3. NL2SQL 与导出接口白名单防越权

- **多层 SQL 安检门**：强制校验单条只读 `SELECT` 语句，解析引用表并对照当前 JWT 角色表白名单拦截越权访问，同时在 LLM 生成前加入语义防越权守卫，并强制注入结果集上限（`SQL_MAX_ROWS`）与超时控制（`SQL_QUERY_TIMEOUT`）。
- **导出防绕过防线**：`POST /api/v1/sql/export` 复用同一套角色表白名单与 SQL 安全校验，对无 SQL 直传场景额外校验列头与标题敏感字段黑名单，越权请求直接返回 `HTTP 403` 并全程记录至 `audit_logs`。

### 4. `SELECT ... FOR UPDATE` 行锁防并发脏写与在途硬防重

- **建单、编辑与确认多道门防重/防超卖**：
  - `restock`：同 SKU 存在在途工单（`draft` / `pending_approval`）直接拒绝并返回冲突单号，单 SKU 单次限制 `1 <= qty <= 200`；
  - `sales_allocation`：同 `demand_no` 在途防重，并实时累加同 SKU / 同需求在途预占量防止超卖；
  - `leave`：检查本人全部在途及已批准请假单，日期存在任意重叠直接拦截。
- **悲观行锁原子事务**：管理员执行审批通过（`POST /api/v1/workflows/tickets/{ticket_no}/review`）时，在单一 MySQL 事务中对工单、商品库存及大区需求行施加 `SELECT ... FOR UPDATE` 行锁，二次复核库存余量与需求缺口后再原子落库，杜绝并发超卖与状态脏写。

### 5. 双账本毛利实时联动

- 管理员专属接口 `GET /api/v1/finance/summary` 基于只读账号实时联动聚合两笔经营账本：
  1. **已实现销售毛利账**：审批通过 `sales_allocation` 时同步扣减现货库存、更新 `regional_demands` 履约进度、写入 `sales_orders`，并实时关联 `procurement_catalog.purchase_unit_price` 核算落账 `profit_records`，实时统计销售总收入、已实现成本（COGS）、总毛利与综合毛利率；
  2. **经营现金流与在库货值账**：审批通过 `restock` 时同步增加现货库存并写入 `purchase_orders`，实时汇总累计采购支出、经营现金流净额、当前在库货值、分商品毛利明细及最近 20 条逐单毛利流水。

---

## 界面预览

### 1. 账号登录与三角色快捷入口

支持真实账号密码 JWT 鉴权登录，并提供系统管理员、采购专员、销售专员三角色快捷填入演示入口。

![账号登录与三角色入口](docs/images/login-workbench.png)

### 2. 智能助手（受控业务问数、多视图图表与一键导出）

按当前登录角色裁剪侧边栏能力与数据范围，对话内支持智能路由、受控 NL2SQL 结果摘要、表格/条形图/折线图切换及受控表格导出。

![智能助手与受控业务问数](docs/images/assistant.png)

### 3. 审批中心（单据审核、状态跟踪与履约事务回写）

集中管理采购补货、销售配货与员工请假工单，展示审批明细与管理员终审后的原子履约结果（实时扣减库存、推进大区需求履约并生成正式订单，非管理员视角严格脱敏进价与毛利）。

![审批中心与履约回写](docs/images/workflow.png)

### 4. 财务毛利双账本与合规审计入口（仅系统管理员可见）

实时联动呈现累计销售收入、已实现总毛利、综合毛利率、经营现金流净额、当前在库货值、分商品毛利排行及最近逐单毛利流水，并配套全链路审计监控入口。

![财务毛利双账本总览](docs/images/finance-audit.png)

---

## 技术栈与目录结构

### 技术栈

- **后端**：Python 3.10+、FastAPI、Uvicorn、OpenAI Python SDK（兼容 DeepSeek / OpenAI 等 OpenAI 协议模型）、PyMySQL
- **检索与文档解析**：ChromaDB、FastEmbed（`BAAI/bge-small-zh-v1.5`）、`jieba` + `rank-bm25`、PyPDF、`python-docx`、`openpyxl`、`reportlab`
- **数据存储与缓存**：MySQL 8.0、Redis 7、Chroma 本地持久化
- **前端**：React 18、TypeScript 5、Vite 6、Tailwind CSS 3、Recharts、Lucide Icons（构建产物输出至 `app/static/`，与 FastAPI 单端口一体化交付）

### 目录结构

```text
nebula-enterprise-agent/
├── app/
│   ├── main.py                  # FastAPI 入口、路由挂载、静态前端托管与 /health 探活
│   ├── api/                     # 路由层：auth / chat / knowledge / sql_query / portal / finance / rbac / audit / workflow
│   ├── core/                    # 基础设施：配置加载 (config.py)、JWT 与密码哈希 (auth.py)、RBAC 策略 (rbac.py)
│   ├── db/                      # 存储连接层：MySQL 三账号连接池、Redis 客户端、Chroma 客户端
│   ├── schemas/                 # Pydantic 请求与响应数据契约
│   ├── services/                # 核心业务：Agent 调度、NL2SQL、RAG 混合检索、受控审批事务引擎、导出与审计
│   └── static/                  # 前端构建产物托管目录（Vite build 输出目录）
├── frontend/                    # React + TypeScript + Vite 前端源码
│   ├── src/components/          # 业务页面与交互组件（工作台、AI 助手、知识库、审批、财务、审计）
│   ├── src/lib/                 # API 封装、字段中文映射与格式化工具
│   └── vite.config.ts           # 开发代理与生产构建配置（outDir: ../app/static）
├── sql/
│   └── init_mysql.sql           # V2.0 四域物理拆表建表脚本、自洽基线数据与三账号最小权限授权
├── scripts/
│   ├── init_mysql.py            # MySQL 洁净初始化与三角色账号密码哈希写入脚本
│   ├── generate_sample_docs.py  # V2.0 6 份全格式示例企业文档生成脚本
│   ├── seed_knowledge.py        # Chroma 知识库洁净重建与切片质量断言脚本
│   ├── test_v20_backend.py      # V2.0 全链路业务闭环与角色隔离真机验收脚本
│   ├── test_v20_draft_edit.py   # V2.0 PATCH 草稿受控编辑与防篡改重算专项验收脚本
│   └── test_v20_hardening.py    # V2.0 安全防线、并发幂等行锁与财务对账压测脚本
├── data/
│   └── sample_docs/             # V2.0 6 份内置企业制度与业务示例文档（PDF/DOCX/XLSX/MD/TXT）
├── docs/
│   └── images/                  # README 展示用系统运行截图
├── .env.example                 # 完全脱敏的环境变量模板
├── requirements.txt             # Python 依赖清单
├── 启动星云智控.bat              # Windows 一键启动脚本（环境自检、防重复启动、健康检查后自动打开浏览器）
└── 停止星云智控.bat              # Windows 一键停止脚本（精准定位 8000 端口 uvicorn 并优雅释放）
```

---

## 本地快速启动指南

### 1. 环境要求

- **Python**：3.10 及以上（推荐 3.11+）
- **MySQL**：8.0（需先启动服务并具备可建库建账号的 `root` 凭据）
- **Redis**：7.x（默认连接 `127.0.0.1:6379`）
- **Node.js**：18+（仅需修改前端源码重新构建时安装；直接运行后端可直接使用已构建的 `app/static/`）

### 2. 创建虚拟环境并安装依赖

```powershell
# 克隆仓库
git clone https://github.com/atidote-ai/nebula-enterprise-agent.git
cd nebula-enterprise-agent

# 创建并激活虚拟环境（Windows PowerShell）
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

### 3. 配置 `.env`

复制配置模板并根据实际环境填写大模型 API 凭据（其余数据库、Redis 与 JWT 参数均提供本地默认配置，可按需覆盖）：

```powershell
Copy-Item .env.example .env
```

编辑 `.env`，至少填入以下必填项：

```env
LLM_API_KEY=your_llm_api_key_here
LLM_BASE_URL=https://api.openai.com/v1
LLM_MODEL=your_llm_model_here
```

### 4. 初始化 MySQL 业务库与知识库

确保本地 MySQL 8.0 与 Redis 已启动后，依次执行初始化脚本：

```powershell
# 1）初始化四域物理拆表、自洽基线数据、最小权限数据库账号与 3 个内置登录账号
# 若本机 MySQL root 密码非默认值，可通过 --password 指定
.\.venv\Scripts\python.exe scripts\init_mysql.py --reset

# 2）生成并入库 6 份 V2.0 示例企业文档至本地 Chroma 向量库（首次运行会自动下载 bge-small-zh-v1.5 模型）
.\.venv\Scripts\python.exe scripts\seed_knowledge.py --reset
```

### 5. 启动与停止服务

**方式 A：命令行启动（推荐日常稳定模式）**

```powershell
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

**方式 B：Windows 一键启停脚本**

- 启动：直接双击项目根目录的 `启动星云智控.bat`（自动检查 3306/6379 依赖与 8000 端口防重复启动，待 `/health` 正常后自动打开默认浏览器）；
- 停止：直接双击 `停止星云智控.bat`（精准优雅停止 8000 端口的 `uvicorn` 进程，不误杀其他 Python 进程）。

**前端二次开发与重新构建（可选）**

```powershell
cd frontend
npm install
# 开发模式（热更新，自动代理 /api 与 /health 到 127.0.0.1:8000）
npm run dev
# 生产构建（输出至 app/static/ 供 FastAPI 一体化托管）
npm run build
```

启动完成后访问：

- Web 应用入口：`http://127.0.0.1:8000`
- 健康检查接口：`http://127.0.0.1:8000/health`
- Swagger API 文档：`http://127.0.0.1:8000/docs`

### 6. 内置体验账号

执行 `scripts/init_mysql.py --reset` 后自动生成以下 3 个体验账号（初始密码均为 `123456`，数据库仅存 PBKDF2-SHA256 随机盐哈希）：

| 账号 | 初始密码 | 角色 | 典型体验场景 |
| :--- | :--- | :--- | :--- |
| `admin` | `123456` | 系统管理员 | 全 7 表问数、查看双账本财务毛利总览、审批采购/配货/请假工单、上传/删除知识库文档、查看全链路审计日志 |
| `buyer` | `123456` | 采购专员 | 查询库存缺口与供应商进价、AI 起草采购补货单并受控编辑草稿（验证越权问销售/毛利被拦截） |
| `sales` | `123456` | 销售专员 | 查询各大区配货需求与销售业绩、AI 起草销售配货单并受控编辑草稿（验证越权问进价/毛利被拦截） |

---

## 自动化验收与安全压测

在服务已运行（默认 `http://127.0.0.1:8000`，可通过 `--base-url` 指定）的前提下，可按需运行仓库内置的 3 套真机验收与压力测试脚本：

```powershell
# 1）全链路业务闭环与角色隔离真机验收（7 项核心闭环）
.\.venv\Scripts\python.exe scripts\test_v20_backend.py

# 2）PATCH 待确认草稿受控编辑专项验收
.\.venv\Scripts\python.exe scripts\test_v20_draft_edit.py

# 3）安全加固、并发幂等行锁与财务 0.00 差额对账压测（7 项苛刻压测）
.\.venv\Scripts\python.exe scripts\test_v20_hardening.py
```

主要覆盖验证项：

- **越权查询与导出拦截**：实测 `buyer` / `sales` 访问财务接口、跨角色问数及 `POST /api/v1/sql/export` 越权导出均返回 `403` 并落库 `audit_logs`，且非 `admin` 查询工单响应零进价/毛利字段泄露；
- **并发双批与批撤行锁竞争**：多线程并发压测 `approve vs approve`、`approve vs cancel`，验证基于 `SELECT ... FOR UPDATE` 行锁严格返回 1 个 `200` 与 1 个 `400`，杜绝并发超卖与状态脏写；
- **草稿防篡改重算与红线拦截**：验证 `PATCH` 注入伪造单价/总金额/审批人时后端 100% 忽略并按库内真实单价确定性重算金额与审查级别，同时拦截跨账号编辑、数量越界、在途预占超卖与请假日期重叠；
- **测试零残留与财务闭环对账**：各脚本末尾自动清理本次测试产生的工单、审计日志与 Redis 会话，精确恢复库存与需求基线，并断言 `累计采购支出 == 已售成本 + 在库货值` 差额为 `0.00`。
