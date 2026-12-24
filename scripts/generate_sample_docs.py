"""星云智控全格式企业知识包可复现生成脚本（V0.8）。

在 data/sample_docs/ 目录下生成与 MySQL 真实业务表（departments / products / sales_orders）
及 V0.7~V0.8 RBAC/审计/受控审批制度闭环联动的 5 份企业知识文档（保留原有 2 份文档不动）：
1. 星云产品规格与售后质保手册.pdf（3 页以上，覆盖全部 10 款真实 SKU 参数、质保期、DOA 与上门维护 SLA）
2. 采购补货审批权限与供应商SLA规范.docx（含正文 + 分级审批权限表 + 供应商紧急交付 SLA 表）
3. 员工考勤休假与外勤报备制度.docx（含正文 + 假期与审批规范表 + 外勤报备及漏打卡补卡细则表）
4. 2026各区域销售提成与季度绩效表.xlsx（双工作表：阶梯提成比例 + 5 个真实部门 Q4 季度业绩目标）
5. 数据安全分级与系统权限合规手册.md（L1~L4 数据密级、RBAC 角色权限、物理隔离与审计合规规定）

生成完成后立即调用项目自身的 document_service.parse_document 读回全部 5 份文档，
严格断言 PDF 页数/页码、全部 10 款 SKU 及关键中文无任何乱码。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\generate_sample_docs.py
"""

from pathlib import Path
import sys

from docx import Document as DocxDocument
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

# 将项目根目录加入模块搜索路径，调用项目自身的文档解析器做回读校验
PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.document_service import parse_document

SAMPLE_DOCS_DIR = PROJECT_ROOT / "data" / "sample_docs"

# V0.8 ~ V1.0 新增/管理的标准企业知识文档文件名清单（含 V1.0 销售配货与大区优先级分配规范）
NEW_SAMPLE_FILENAMES: tuple[str, ...] = (
    "星云产品规格与售后质保手册.pdf",
    "采购补货审批权限与供应商SLA规范.docx",
    "员工考勤休假与外勤报备制度.docx",
    "2026各区域销售提成与季度绩效表.xlsx",
    "数据安全分级与系统权限合规手册.md",
    "销售配货与大区优先级分配规范.md",
)

# 与 sql/init_mysql.sql 中 products 表严格一致的 10 款真实商品规格与质保数据
PRODUCTS_SPECS: list[dict[str, str]] = [
    {
        "sku": "SKU-NB-001",
        "name": "星云 Pro 14 商务笔记本",
        "category": "办公终端",
        "price": "6899.00",
        "specs": "14英寸 2.8K 防眩光屏 / 酷睿 Ultra 7 商用处理器 / 32GB LPDDR5x / 1TB NVMe PCIe 4.0 SSD / 指纹与TPM 2.0安全芯片 / 1.32kg金属机身",
        "warranty": "3年整机全国联保（电池1年质保）",
        "doa": "签收之日起 15 个自然日内 DOA 到货即损免费换新",
        "sla": "7×12小时远程支持，一二线城市 4 小时响应、次工作日（NBD）工程师携备件上门维护",
    },
    {
        "sku": "SKU-NB-002",
        "name": "星云 Air 13 轻薄笔记本",
        "category": "办公终端",
        "price": "5499.00",
        "specs": "13.3英寸 2.5K 高色域屏 / 酷睿 Ultra 5 低功耗处理器 / 16GB LPDDR5x / 512GB NVMe SSD / Wi-Fi 6E / 1.08kg超轻镁合金机身",
        "warranty": "2年整机质保（主板与屏幕核心部件 3 年质保）",
        "doa": "签收之日起 15 个自然日内 DOA 到货即损免费换新",
        "sla": "5×9小时电话与远程诊断，一二线城市次工作日（NBD）上门维修，其他地区双向免邮寄修",
    },
    {
        "sku": "SKU-MN-003",
        "name": "极光 27 英寸 4K 办公显示器",
        "category": "办公终端",
        "price": "2299.00",
        "specs": "27英寸 3840×2160 IPS 硬件低蓝光屏 / 99% sRGB 色域 / Type-C 90W 反向供电一线连 / 升降旋转人体工学支架",
        "warranty": "3年整机完美屏质保（含面板亮点包换）",
        "doa": "签收之日起 15 个自然日内 DOA 到货即损或屏幕坏点免费换新",
        "sla": "3年内非人为故障提供“以换代修”良品的次工作日上门更换服务（NBD Advanced Exchange）",
    },
    {
        "sku": "SKU-NW-004",
        "name": "企业级千兆全光路由器 X8",
        "category": "网络设备",
        "price": "3599.00",
        "specs": "双核 2.0GHz 企业网络处理器 / 4个万兆 SFP+ 光口 + 8个千兆电口 / 支持双 WAN 负载均衡、IPSec VPN 与 SD-WAN 智能选路 / 带机量 500 终端",
        "warranty": "3年企业级硬件质保与固件安全升级服务",
        "doa": "签收之日起 30 个自然日内 DOA 到货硬件故障免费换新",
        "sla": "7×24小时技术热线，核心城市 4 小时备件先行（4H RMA）现场更换上门维护 SLA",
    },
    {
        "sku": "SKU-NW-005",
        "name": "24 口千兆网管交换机 S24",
        "category": "网络设备",
        "price": "1899.00",
        "specs": "24个 10/100/1000Mbps 自适应电口 + 4个千兆 SFP 光口 / 交换容量 56Gbps / 支持 VLAN 划分、QoS、STP 防环与 Web/SNMP 云网管",
        "warranty": "3年整机质保（终身免费提供基础安全补丁）",
        "doa": "签收之日起 30 个自然日内 DOA 到货即损免费换新",
        "sla": "7×12小时远程排障支持，硬件故障确认后次工作日（NBD）备件先行上门更换",
    },
    {
        "sku": "SKU-MT-006",
        "name": "智能视频会议一体机 M3",
        "category": "智能会议",
        "price": "8999.00",
        "specs": "65英寸 4K 超清防眩光触控大屏 / 内置 4800 万像素 AI 发言人追踪双摄 / 12阵列波束成形拾音麦（拾音半径8米）/ 无线投屏与双系统白板",
        "warranty": "3年整机质保（触控屏模组与摄像头模组 3 年原厂保修）",
        "doa": "签收之日起 15 个自然日内 DOA 到货外观破损或功能故障免费换新",
        "sla": "含首次免费标准挂架安装调试；故障报修 2 小时远程响应、次工作日（NBD）工程师上门维护",
    },
    {
        "sku": "SKU-MT-007",
        "name": "无线全向会议麦克风 V2",
        "category": "智能会议",
        "price": "1299.00",
        "specs": "360度全向 6 麦克风阵列 / AI 智能回声消除与双向降噪 / 支持级联扩展（覆盖 20 人中型会议室）/ 蓝牙5.3 + 2.4G接收器 + USB-C，续航18小时",
        "warranty": "2年整机只换不修质保",
        "doa": "签收之日起 15 个自然日内 DOA 到货故障免费换新",
        "sla": "质保期内确认为非人为硬件故障的，48 小时内寄出全新替换品（双向运费由星云智控承担）",
    },
    {
        "sku": "SKU-SV-008",
        "name": "边缘计算微服务器 Edge-100",
        "category": "算力设备",
        "price": "15800.00",
        "specs": "至强 D 系列 16 核处理器 / 128GB DDR4 ECC 纠错内存 / 2×1.92TB 企业级 NVMe RAID1 / 内置 32 TOPS 边缘 AI 推理加速卡 / 宽温防尘机身 + IPMI 带外管理",
        "warranty": "5年企业级金牌硬件质保（企业级固态盘在额定寿命内免费更换）",
        "doa": "签收之日起 30 个自然日内 DOA 到货硬件故障原厂整机换新",
        "sla": "7×24小时专属二线专家坐席，全年无休 7×24×4（4小时内工程师携带备件抵达客户机房现场）极速上门维护 SLA",
    },
    {
        "sku": "SKU-AC-009",
        "name": "企业级机械键盘与人体工学鼠标套装",
        "category": "办公外设",
        "price": "499.00",
        "specs": "87键静音红轴机械键盘（PBT耐磨键帽）+ 垂直握感无线人体工学鼠标 / 支持蓝牙与 2.4G 双模多设备切换",
        "warranty": "1年整套只换不修质保",
        "doa": "签收之日起 7 个自然日内 DOA 到货按键失灵或接收器异常免费换新",
        "sla": "在线客服即时核验故障视频后，24 小时内直发全新套装，无需等待旧件返厂检测",
    },
    {
        "sku": "SKU-AC-010",
        "name": "高容量移动固态硬盘 2TB",
        "category": "办公外设",
        "price": "899.00",
        "specs": "2TB 高速 USB 3.2 Gen2×2 接口（顺序读写最高 2000MB/s）/ AES-256 硬件级加密分区 / 2米防跌落铝合金散热外壳",
        "warranty": "5年有限硬件质保（或累计写入量 1200 TBW，以先到者为准）",
        "doa": "签收之日起 15 个自然日内 DOA 到货无法识别或掉盘免费换新",
        "sla": "双向免邮寄修换新服务（仓库签收故障盘后 2 个工作日内完成换新发运；质保期内赠 1 次原厂实验室数据恢复服务）",
    },
]

# 与 sql/init_mysql.sql 中 departments 表严格对齐的 5 个真实部门季度业绩目标
DEPARTMENTS_Q4_TARGETS: list[list[str | int]] = [
    [
        1,
        "研发部",
        "总部",
        "张明远",
        "产研与政企技术交付",
        60000,
        "边缘算力定制化软件授权及联合交付回款 >= 6 万元；核心固件版本准时交付率 >= 98%",
        "交付里程碑达成占 60%，定制技术收入占 25%，线上故障零重大事故占 15%",
    ],
    [
        2,
        "供应链部",
        "华东",
        "李思琪",
        "采购履约与渠道直供",
        80000,
        "生态配件直供协同营收 >= 8 万元；安全库存及时补齐率 >= 99%，综合采购降本率 >= 4.5%",
        "库存周转与缺货响应 SLA 占 50%，采购成本节约占 30%，协同订单履约占 20%",
    ],
    [
        3,
        "华东销售部",
        "华东",
        "王建国",
        "区域一线销售主力",
        300000,
        "2026年Q4已完成订单净销售额目标 300,000 元（30万元）；新签重点企业客户 >= 6 家",
        "已完成订单销售额达成率占 70%，回款及时率占 20%，新客拓展占 10%",
    ],
    [
        4,
        "华南销售部",
        "华南",
        "陈嘉豪",
        "区域一线销售主力",
        250000,
        "2026年Q4已完成订单净销售额目标 250,000 元（25万元）；算力与智能会议高毛利占比 >= 40%",
        "已完成订单销售额达成率占 70%，高毛利产品结构占 15%，回款及时率占 15%",
    ],
    [
        5,
        "财务部",
        "总部",
        "周婉清",
        "财务风控与经营核算",
        0,
        "职能风控部门不背负直接签单业绩额（直接销售目标 0 元）；考核应收账款按期回款督办率 >= 96%、月结差错率 0%",
        "预算与采购审批合规率占 45%，应收回款管控占 35%，报表核算及时率占 20%",
    ],
]


def _register_chinese_pdf_font() -> str:
    """查找并注册 Windows 系统自带中文字体，确保生成的 PDF 完整嵌入中文字符映射。"""
    font_dir = Path(r"C:\Windows\Fonts")
    candidates: list[tuple[str, Path, int | None]] = [
        ("SimHei", font_dir / "simhei.ttf", None),
        ("MicrosoftYaHei", font_dir / "msyh.ttc", 0),
        ("SimSun", font_dir / "simsun.ttc", 0),
    ]
    for font_name, font_path, subfont_idx in candidates:
        if not font_path.exists():
            continue
        if font_name not in pdfmetrics.getRegisteredFontNames():
            if subfont_idx is not None:
                pdfmetrics.registerFont(TTFont(font_name, str(font_path), subfontIndex=subfont_idx))
            else:
                pdfmetrics.registerFont(TTFont(font_name, str(font_path)))
        return font_name

    raise RuntimeError("未在 C:\\Windows\\Fonts 下找到可用中文字体（simhei.ttf / msyh.ttc / simsun.ttc）")


def generate_product_manual_pdf(target_path: Path) -> None:
    """生成《星云产品规格与售后质保手册.pdf》（固定 4 页排版，覆盖全部 10 款真实 SKU）。"""
    font_name = _register_chinese_pdf_font()
    base_styles = getSampleStyleSheet()

    title_style = ParagraphStyle(
        name="CNTitle",
        parent=base_styles["Title"],
        fontName=font_name,
        fontSize=17,
        leading=24,
        textColor=colors.HexColor("#1A365D"),
        spaceAfter=8,
    )
    meta_style = ParagraphStyle(
        name="CNMeta",
        parent=base_styles["Normal"],
        fontName=font_name,
        fontSize=9.5,
        leading=14,
        textColor=colors.HexColor("#4A5568"),
        spaceAfter=6,
    )
    h1_style = ParagraphStyle(
        name="CNHeading1",
        parent=base_styles["Heading1"],
        fontName=font_name,
        fontSize=13,
        leading=19,
        textColor=colors.HexColor("#2B6CB0"),
        spaceBefore=8,
        spaceAfter=6,
    )
    body_style = ParagraphStyle(
        name="CNBody",
        parent=base_styles["Normal"],
        fontName=font_name,
        fontSize=10,
        leading=15.5,
        textColor=colors.HexColor("#1A202C"),
        spaceAfter=5,
    )
    sku_block_style = ParagraphStyle(
        name="CNSkuBlock",
        parent=base_styles["Normal"],
        fontName=font_name,
        fontSize=9.8,
        leading=15,
        textColor=colors.HexColor("#1A202C"),
        leftIndent=6,
        spaceAfter=6,
    )

    def _draw_footer(canvas_obj, doc_obj) -> None:
        canvas_obj.saveState()
        canvas_obj.setFont(font_name, 8.5)
        canvas_obj.setFillColor(colors.HexColor("#718096"))
        canvas_obj.drawString(
            18 * mm,
            11 * mm,
            "星云智控科技有限公司 · 产品规格与售后质保服务手册（制度编号：PRD-SLA-2026-003）",
        )
        canvas_obj.drawRightString(A4[0] - 18 * mm, 11 * mm, f"第 {doc_obj.page} 页")
        canvas_obj.restoreState()

    def _append_sku_section(story_list: list, items: list[dict[str, str]]) -> None:
        for prod in items:
            text = (
                f"【{prod['sku']}｜{prod['name']}】（所属品类：{prod['category']}；台账基准单价：{prod['price']} 元）<br/>"
                f"1. 核心技术参数：{prod['specs']}。<br/>"
                f"2. 标准质保期限：{prod['warranty']}。<br/>"
                f"3. DOA 到货换新规则：{prod['doa']}。<br/>"
                f"4. 上门维护与响应 SLA：{prod['sla']}。"
            )
            story_list.append(Paragraph(text, sku_block_style))

    story: list = []

    # ==================== 第 1 页：总则 + 办公终端系列（SKU-NB-001 ~ SKU-MN-003） ====================
    story.append(Paragraph("星云智控产品规格与售后质保服务手册", title_style))
    story.append(
        Paragraph(
            "文档编号：PRD-SLA-2026-003 ｜ 发布部门：产品工程中心 & 客户服务部 ｜ 生效日期：2026-01-01",
            meta_style,
        )
    )
    story.append(Paragraph("第一章 售后服务总则与术语定义", h1_style))
    story.append(
        Paragraph(
            "1.1 本手册适用于星云智控科技有限公司在售全部 10 款企业级硬件产品（SKU-NB-001 至 SKU-AC-010）。"
            "所有质保期与 DOA（Dead On Arrival，到货即损）换新周期均自客户正式签收送货单次日起计算。",
            body_style,
        )
    )
    story.append(
        Paragraph(
            "1.2 DOA 免费换新要求：产品在规定 DOA 天数内出现非人为硬件性能故障，经星云智控 400 售后工程师远程或现场确认出具检测单后，"
            "由原发货仓优先调拨全新同型号设备予以整机免费更换，往返物流费用全部由星云智控承担。",
            body_style,
        )
    )
    story.append(Paragraph("第二章 办公终端产品线规格与质保 SLA（第 1~3 款）", h1_style))
    _append_sku_section(story, PRODUCTS_SPECS[0:3])

    story.append(PageBreak())

    # ==================== 第 2 页：网络设备与智能会议系列（SKU-NW-004 ~ SKU-MT-007） ====================
    story.append(Paragraph("第三章 企业网络设备产品线规格与质保 SLA（第 4~5 款）", h1_style))
    story.append(
        Paragraph(
            "企业网络设备面向园区核心机房与分支机构组网场景，统一提供 30 天超长 DOA 换新期及备件先行（RMA）保障，确保客户业务网络高可用连续运行。",
            body_style,
        )
    )
    _append_sku_section(story, PRODUCTS_SPECS[3:5])

    story.append(Paragraph("第四章 智能会议产品线规格与质保 SLA（第 6~7 款）", h1_style))
    story.append(
        Paragraph(
            "智能会议终端覆盖大型董事会议室与中小型协同空间，提供标准化视音频联调支持与快速模块替换保障。",
            body_style,
        )
    )
    _append_sku_section(story, PRODUCTS_SPECS[5:7])

    story.append(PageBreak())

    # ==================== 第 3 页：边缘算力设备与办公外设系列（SKU-SV-008 ~ SKU-AC-010） ====================
    story.append(Paragraph("第五章 边缘算力设备与办公外设产品线规格与质保 SLA（第 8~10 款）", h1_style))
    story.append(
        Paragraph(
            "算力设备边缘微服务器 Edge-100 享有星云智控最高等级 5 年金牌质保与 7×24×4 小时极速携件上门 SLA；"
            "办公外设系列全面实行高效只换不修与数据安全保障策略。",
            body_style,
        )
    )
    _append_sku_section(story, PRODUCTS_SPECS[7:10])

    story.append(PageBreak())

    # ==================== 第 4 页：全系 10 款 SKU 质保、DOA 与 SLA 速查总表及升级机制 ====================
    story.append(Paragraph("第六章 全系 10 款商品质保期、DOA 天数与服务 SLA 速查总表", h1_style))
    table_rows = [["SKU 编码", "商品名称", "标准质保期", "DOA 换新期", "核心维护 SLA 等级"]]
    short_rows = [
        ["SKU-NB-001", "星云 Pro 14 商务笔记本", "3年整机（电池1年）", "15个自然日", "4小时响应 + 次工作日上门"],
        ["SKU-NB-002", "星云 Air 13 轻薄笔记本", "2年整机（核心件3年）", "15个自然日", "一二线次工作日上门 / 寄修"],
        ["SKU-MN-003", "极光 27 英寸 4K 办公显示器", "3年完美屏质保", "15个自然日", "以换代修次工作日上门更换"],
        ["SKU-NW-004", "企业级千兆全光路由器 X8", "3年企业级硬件质保", "30个自然日", "7×24响应 + 4小时备件先行上门"],
        ["SKU-NW-005", "24 口千兆网管交换机 S24", "3年整机质保", "30个自然日", "7×12支持 + 次工作日备件上门"],
        ["SKU-MT-006", "智能视频会议一体机 M3", "3年整机及屏摄保修", "15个自然日", "2小时远程响应 + 次工作日上门"],
        ["SKU-MT-007", "无线全向会议麦克风 V2", "2年只换不修", "15个自然日", "48小时内直发全新替换件"],
        ["SKU-SV-008", "边缘计算微服务器 Edge-100", "5年企业金牌质保", "30个自然日", "7×24×4小时工程师携件极速上门"],
        ["SKU-AC-009", "企业级机械键盘与人体工学鼠标套装", "1年只换不修", "7个自然日", "24小时内直发新件免等返厂"],
        ["SKU-AC-010", "高容量移动固态硬盘 2TB", "5年或 1200 TBW", "15个自然日", "双向免邮2工作日换新+1次数据恢复"],
    ]
    table_rows.extend(short_rows)

    summary_table = Table(
        table_rows,
        colWidths=[27 * mm, 46 * mm, 33 * mm, 23 * mm, 45 * mm],
        repeatRows=1,
    )
    summary_table.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), font_name),
                ("FONTSIZE", (0, 0), (-1, 0), 9),
                ("FONTSIZE", (0, 1), (-1, -1), 8.3),
                ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2B6CB0")),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.whitesmoke),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#F7FAFC")]),
                ("GRID", (0, 0), (-1, -1), 0.5, colors.HexColor("#CBD5E0")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )
    story.append(summary_table)
    story.append(Spacer(1, 8))
    story.append(
        Paragraph(
            "6.2 服务违约补偿承诺：凡承诺 4 小时或次工作日上门维护的政企客户订单，如因星云智控备件或人员调度原因超时未到场，"
            "每逾期 1 个自然日，免费延长对应故障设备整机质保期 15 天，保障客户权益落到实处。",
            body_style,
        )
    )

    doc = SimpleDocTemplate(
        str(target_path),
        pagesize=A4,
        leftMargin=18 * mm,
        rightMargin=18 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title="星云智控产品规格与售后质保服务手册",
        author="星云智控产品工程中心",
    )
    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)


def generate_procurement_sla_docx(target_path: Path) -> None:
    """生成《采购补货审批权限与供应商SLA规范.docx》（含正文 + 分级审批表 + 供应商紧急交付 SLA 表）。"""
    doc = DocxDocument()
    doc.add_heading("星云智控采购补货审批权限与供应商交付SLA规范", level=1)
    doc.add_paragraph(
        "制度编号：SCM-POL-2026-004 ｜ 发布部门：供应链部 & 财务部 ｜ 生效日期：2026年1月1日"
    )

    doc.add_heading("一、安全库存预警触发规则与补货量核算公式", level=2)
    doc.add_paragraph(
        "1.1 安全库存预警触发条件：公司对商品与库存台账（products）中的全部在售 SKU 实行动态安全库存监控。"
        "当任一商品的当前可用库存数量低于安全库存预警阈值（即 当前库存 < 安全库存）时，自动判定为缺货预警状态，需及时启动采购补货流程。"
    )
    doc.add_paragraph(
        "1.2 缺货补货数量与总采购金额标准核算公式：\n"
        "（1）单品基础补齐缺口数量 = 安全库存阈值 - 当前可用库存数量；\n"
        "（2）单品补齐至安全库存的估算采购金额 = 单品基础补齐缺口数量 × 系统台账商品单价；\n"
        "（3）批次补货总采购金额 = 所有缺货商品“单品补齐估算采购金额”之和。"
        "若业务部门确需在安全库存之上额外增加备货缓冲，须在采购补货申请单摘要中单独说明原因，并按实际申请总金额确定审批层级。"
    )
    doc.add_paragraph(
        "1.3 采购补货申请发起权限（RBAC 岗位约束）：采购补货申请单（restock）仅允许采购专员（buyer）在系统中发起草稿并确认提交，"
        "提交后由系统管理员（admin）统一终审批准并触发真实入库加库存；销售专员（sales）无权发起采购补货申请单。"
    )

    doc.add_heading("二、采购补货金额分级审批权限表", level=2)
    doc.add_paragraph(
        "所有缺货补货与常规采购申请单均严格按照“单张申请单估算采购总金额（含税人民币）”执行三级授权审批："
        "2万元以下由部门经理审批；2万元至10万元（含2万元与10万元）由供应链总监审批；10万元以上（超过100,000元）必须由财务VP（财务副总裁）终审批准。"
    )

    approval_table = doc.add_table(rows=4, cols=5)
    approval_rows = [
        ["审批档位", "单笔采购总金额区间（人民币）", "最终审批人角色", "审批响应时限", "适用场景与风控核验要点"],
        [
            "一级常规审批",
            "2万元以下（< 20,000 元）",
            "部门经理",
            "4 个工作小时内",
            "零星办公外设或小批量单品补齐，核对库存实际缺口即可放行",
        ],
        [
            "二级重点审批",
            "2万元至10万元（20,000 元 ~ 100,000 元，含本数）",
            "供应链总监",
            "8 个工作小时内",
            "中等规模多品类安全库存补货，须复核近30天周转率与核心供应商排期",
        ],
        [
            "三级高额终审",
            "10万元以上（> 100,000 元）",
            "财务VP",
            "24 个工作小时内",
            "大额集中缺货补齐或高单价算力/智能会议设备补货，须由财务VP（财务副总裁）结合季度现金流预算终审签批",
        ],
    ]
    for r_idx, row_vals in enumerate(approval_rows):
        for c_idx, val in enumerate(row_vals):
            approval_table.cell(r_idx, c_idx).text = val

    doc.add_heading("三、供应商分级交付 SLA 与紧急催交罚则", level=2)
    doc.add_paragraph(
        "采购补货单经审批通过（状态变为 approved）并正式下达采购订单（PO）后，签约供应商必须严格按补货紧急等级履行以下交付 SLA："
    )

    sla_table = doc.add_table(rows=4, cols=5)
    sla_rows = [
        ["紧急等级", "库存触发条件", "供应商接单确认时限", "最晚发运与到仓交付 SLA", "逾期违约扣款规则"],
        [
            "P1 紧急断货级",
            "当前库存为 0 或低于安全库存的 40%，且存在待发货客户订单",
            "1 小时内极速确认并锁库",
            "12 小时内出库，24 小时内专车/航空直达星云华东中心仓",
            "每延迟 12 小时按本单采购额 2% 扣减货款，累计违约 2 次取消核心供应商资格",
        ],
        [
            "P2 缺货预警级",
            "当前库存低于安全库存（40% ~ 99% 安全库存区间）",
            "2 个工作小时内确认排期",
            "48 小时内完成整批发货，72 小时（3个自然日）内到仓初检入库",
            "每逾期 1 个自然日按本单采购额 1% 计收履约违约金",
        ],
        [
            "P3 常规备货级",
            "季度促销前置备货或新品铺货（当前库存未跌破安全库存）",
            "4 个工作小时内确认交期",
            "5 个工作日内完成全量交货入库并提供批次质检报告",
            "每逾期 1 个自然日按本单采购额 0.5% 扣减当季供应商绩效分与结算款",
        ],
    ]
    for r_idx, row_vals in enumerate(sla_rows):
        for c_idx, val in enumerate(row_vals):
            sla_table.cell(r_idx, c_idx).text = val

    doc.add_paragraph(
        "四、受控审批红线：任何 AI 助手在协助生成采购补货单时，对话阶段仅允许创建待确认草稿（draft），"
        "严禁未经发起人二次确认（confirm）与管理员最终批准（approve）直接修改业务库存表。"
    )
    doc.save(target_path)


def generate_attendance_fieldwork_docx(target_path: Path) -> None:
    """生成《员工考勤休假与外勤报备制度.docx》（含假期审批表 + 外勤拜访报备与漏打卡补卡细则表）。"""
    doc = DocxDocument()
    doc.add_heading("星云智控员工考勤休假与外勤报备实施细则", level=1)
    doc.add_paragraph(
        "制度编号：HR-ATT-2026-005 ｜ 发布部门：人力资源部 ｜ 生效日期：2026年1月1日"
    )

    doc.add_heading("一、标准工时、弹性打卡与各类休假规则总览", level=2)
    doc.add_paragraph(
        "1.1 工作时段与弹性考勤：标准工时为周一至周五 09:00-12:00、13:30-18:00（每日 7.5 小时）。"
        "研发与职能部门享受 30 分钟弹性窗口（上班最早 08:30、最晚 09:30，当日在岗满 9 小时含午休即可对应于 17:30 至 18:30 下班打卡）。"
    )
    doc.add_paragraph(
        "1.2 年假、病假、事假与加班调休规则：全体正式及试用期员工（admin / east_manager / staff）均可通过系统发起请假申请草稿，"
        "确认提交后按请假类型和单次请假天数进入对应审批流，具体额度、计薪标准与审批人角色见下表："
    )

    leave_table = doc.add_table(rows=5, cols=5)
    leave_rows = [
        ["假期类型", "年度额度与最小单位", "期间计薪规则", "凭证与前置条件", "分级审批人角色"],
        [
            "带薪年假",
            "社会工龄1-10年5天、10-20年10年、20年以上15天；司龄每满2年+1天（总上限20天/年），最小0.5天",
            "100% 全额带薪，次年3月31日前有效",
            "须转正后申请，无需额外医疗凭证",
            "3天以内（含3天）由部门经理审批；3天以上至7天由人力资源总监审批；7天以上由分管VP审批",
        ],
        [
            "病假",
            "按实际医嘱天数申请，最小0.5天",
            "年度累计5天内按日基本工资80%；6-15天按60%；超15天按当地最低工资80%（月超1天取消全勤奖）",
            "1天及以上须上传二甲及以上公立医院诊断书与病休单",
            "3天以内（含3天）由部门经理审批；3天以上至7天由人力资源总监审批；7天以上由分管VP审批",
        ],
        [
            "事假",
            "单次原则上不超过3个工作日，全年累计不超过10个工作日，最小0.5天",
            "无薪假（按月固定薪资÷21.75×天数全额扣减，月超0.5天取消全勤奖）",
            "须优先休完剩余年假与调休假后方可申请",
            "3天以内（含3天）由部门经理审批；特殊超3天申请须经部门经理与人力资源总监联合审批",
        ],
        [
            "加班调休假",
            "按已审批生效的法定节假日或周末加班时长1:1折算，最小0.5天",
            "100% 正常出勤计薪，不扣减全勤奖",
            "须在加班发生之日起 90 个自然日内休完，逾期自动清零",
            "3天以内（含3天）由部门经理审批；超过3天连休须报人力资源总监审批",
        ],
    ]
    for r_idx, row_vals in enumerate(leave_rows):
        for c_idx, val in enumerate(row_vals):
            leave_table.cell(r_idx, c_idx).text = val

    doc.add_heading("二、外勤拜访报备与漏打卡补卡管理制度", level=2)
    doc.add_paragraph(
        "2.1 外勤拜访事前报备规范：销售、售前、交付工程师及职能人员因客户现场拜访、驻场联调、商务谈判或政企巡检无法在办公区固定考勤机打卡的，"
        "原则上应至少提前 2 小时在办公系统登记《外勤行程报备》（注明拜访客户名称、外出时段与现场地址），并在抵达或离开客户现场时使用移动端定位水印打卡。"
    )
    doc.add_paragraph(
        "2.2 外勤忘打卡及日常漏打卡补卡核心规则：\n"
        "（1）每月补卡次数上限：每位员工每自然月享有普通漏打卡补卡额度 3 次/月；若确因在客户现场外勤拜访、项目抢修导致忘记打上班卡或下班卡，"
        "可额外使用外勤专项补卡额度 2 次/月（即每自然月普通补卡 + 外勤补卡累计总上限不超过 5 次；已有事前审批出差单据的不占用补卡额度）。\n"
        "（2）补卡申请时限要求：无论是昨天或近期发生的外勤漏打下班卡/上班卡，还是设备故障漏打卡，员工必须在考勤异常发生之日起 3 个工作日内"
        "（且不晚于次月第 2 个工作日考勤封账前）提交补卡申请单；逾期未申请的按单次旷工 0.5 天认定。\n"
        "（3）外勤补卡与普通补卡审批层级：月度常规额度内（当月第 1~3 次补卡及常规外勤补卡）统一由【部门经理】审批；"
        "当月累计第 4~5 次外勤专项补卡或跨月度封账前特批补卡，须由【部门经理】初审后报【人力资源总监】终审。"
    )

    fix_table = doc.add_table(rows=4, cols=5)
    fix_rows = [
        ["补卡场景类别", "每月次数上限", "强制申请时限", "应审批人角色", "必填核对要素与违规后果"],
        [
            "日常办公漏打卡补卡",
            "每自然月最多 3 次",
            "异常发生起 3 个工作日内",
            "部门经理",
            "须注明补卡日期、上班卡/下班卡时段及原因（如忘带手机、门禁同步延迟）；超出3次按迟到/早退扣款30元/次",
        ],
        [
            "客户现场外勤补卡（常规）",
            "共享常规额度或外勤专项 +2 次/月（总计上限 5 次/月）",
            "外勤次日起 3 个工作日内（含昨天外勤忘打下班卡）",
            "部门经理",
            "须准确填写外勤补卡日期、漏打卡别（上班卡或下班卡）、客户现场/拜访事由；审批通过后视同正常全勤出勤",
        ],
        [
            "高频外勤特批补卡（当月第4~5次）",
            "严格封顶第 5 次，第 6 次起不予受理",
            "异常发生起 3 个工作日内且在次月2日前",
            "人力资源总监（经部门经理初审）",
            "须附客户现场签到照片或项目交付确认邮件；严禁虚构外勤骗取补卡，查实按旷工1天及绩效处罚",
        ],
    ]
    for r_idx, row_vals in enumerate(fix_rows):
        for c_idx, val in enumerate(row_vals):
            fix_table.cell(r_idx, c_idx).text = val

    doc.add_paragraph(
        "2.3 智能办事受控确认说明：员工通过企业 AI 助手口述发起请假（leave）或外勤补卡（attendance_fix）申请时，"
        "系统仅生成待本人确认草稿（draft），员工核对补卡日期、时段、事由及审批人（如部门经理）无误后点击确认方可进入待审批状态，支持在终审前随时撤销。"
    )
    doc.save(target_path)


def generate_sales_commission_xlsx(target_path: Path) -> None:
    """生成《2026各区域销售提成与季度绩效表.xlsx》（双工作表：阶梯提成比例 + 5 个真实部门季度业绩目标）。"""
    wb = openpyxl.Workbook()
    try:
        header_font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(fill_type="solid", start_color="2B6CB0", end_color="2B6CB0")
        body_font = Font(name="微软雅黑", size=10)

        # ==================== Sheet 1：阶梯提成比例 ====================
        ws1 = wb.active
        ws1.title = "阶梯提成比例"
        ws1_headers = [
            "考核档位",
            "季度业绩达成率区间",
            "基础销售提成比例",
            "超额部分加速提成比例",
            "季度绩效系数",
            "提成核算与季度激励发放说明",
        ]
        ws1.append(ws1_headers)
        ws1_rows = [
            [
                "D档（待改进档）",
                "达成率 < 80%",
                "2.0%",
                "0%（无超额激励）",
                0.7,
                "按实际已完成且回款订单净额的 2.0% 计发基础提成，部门负责人需提交下季度业绩改进计划",
            ],
            [
                "C档（合格基准档）",
                "80% <= 达成率 < 100%",
                "3.5%",
                "0%（未达超额线）",
                0.95,
                "全量已完成订单销售额按 3.5% 核算提成，当季发放 80%，剩余 20% 随客户尾款到账次月结清",
            ],
            [
                "B档（目标达成档）",
                "100% <= 达成率 < 120%",
                "5.0%",
                "7.0%（仅针对超出100%目标部分）",
                1.1,
                "目标基数内按 5.0% 计提，超出季度业绩目标的增量销售额按 7.0% 加速提成计发",
            ],
            [
                "A档（卓越超额档）",
                "120% <= 达成率 < 150%",
                "5.5%",
                "9.0%（针对超出100%目标全部增量）",
                1.3,
                "目标基数按 5.5% 计提，全部超额增量按 9.0% 计提，并授予“星云季度金牌团队”专项激励包 10,000 元",
            ],
            [
                "S档（冠军冲刺档）",
                "达成率 >= 150%",
                "6.0%",
                "12.0%（针对超出100%目标全部增量）",
                1.5,
                "目标基数按 6.0% 计提，全部超额增量按 12.0% 封顶加速计提，另授予区域冠军团队特别激励包 25,000 元",
            ],
        ]
        for row in ws1_rows:
            ws1.append(row)

        # ==================== Sheet 2：部门季度业绩目标（精确对应 departments 表全部 5 个部门） ====================
        ws2 = wb.create_sheet(title="部门季度业绩目标")
        ws2_headers = [
            "部门ID",
            "部门名称",
            "所属区域",
            "部门负责人",
            "部门职能定位",
            "2026年Q4业绩目标（元）",
            "2026年Q4核心KPI考核指标",
            "季度绩效权重与口径说明",
        ]
        ws2.append(ws2_headers)
        for dept_row in DEPARTMENTS_Q4_TARGETS:
            ws2.append(dept_row)

        # 统一美化双工作表表头与自适应列宽
        for ws in (ws1, ws2):
            for col_idx in range(1, ws.max_column + 1):
                cell = ws.cell(row=1, column=col_idx)
                cell.font = header_font
                cell.fill = header_fill
                cell.alignment = Alignment(horizontal="center", vertical="center")

                max_len = 0
                for row_idx in range(1, ws.max_row + 1):
                    r_cell = ws.cell(row=row_idx, column=col_idx)
                    if row_idx > 1:
                        r_cell.font = body_font
                        r_cell.alignment = Alignment(vertical="center", wrap_text=True)
                    val_str = str(r_cell.value or "")
                    display_len = sum(2 if ord(ch) > 127 else 1 for ch in val_str)
                    max_len = max(max_len, display_len)
                ws.column_dimensions[get_column_letter(col_idx)].width = min(max(max_len + 4, 14), 52)

        wb.save(target_path)
    finally:
        wb.close()


def generate_security_compliance_md(target_path: Path) -> None:
    """生成《数据安全分级与系统权限合规手册.md》（与 V0.7 RBAC/审计及 V0.8 受控审批形成制度闭环）。"""
    md_content = """# 星云智控数据安全分级与系统权限合规手册

**文档编号**：SEC-RBAC-2026-006  
**发布部门**：信息安全委员会 & 数字化平台部  
**适用范围**：星云智控全体员工、各级管理者及企业级智能知识库与问数助手（RAG + Agent 平台）  
**生效日期**：2026 年 1 月 1 日  

---

## 第一章 企业数据四级密级定义（L1 ~ L4）

第一条 为保障公司核心商业机密与业务数据资产安全，依据“最小够用、物理隔离、全程留痕”原则，将公司结构化数据库与非结构化知识文档统一划分为 **L1 至 L4 四个数据安全密级**：

1. **L1 级（内部公开与基础库存级）**：
   - **覆盖范围**：企业通用行政考勤差旅制度、在售硬件产品规格与售后 SLA 手册，以及商品与库存台账表（`products`）中的公开商品目录、基准单价、当前库存（`stock_qty`）与安全库存预警线（`safety_stock`）。
   - **访问策略**：对公司全体认证角色（含普通员工 `staff`、区域经理 `east_manager`、系统管理员 `admin`）开放只读检索与问数查询。

2. **L2 级（部门/区域受限经营级）**：
   - **覆盖范围**：部门组织信息表（`departments`）中的特定区域记录、销售订单明细表（`sales_orders`）中归属特定业务部门的客户名称、成交金额与履约状态，以及员工本人提交的日常审批工单记录。
   - **访问策略**：严格执行**行级物理数据隔离（Row-Level Security）**与申请人范围隔离，严禁跨区域、跨部门横向越权刺探非管辖部门的客户订单与销售总额。

3. **L3 级（全公司核心经营机密级）**：
   - **覆盖范围**：跨区域全量部门销售业绩排名、全公司客户订单全集汇总、高额集中采购补货审批池及各部门季度绩效考核底表。
   - **访问策略**：仅限公司高层及系统管理员（`admin`）全局调阅或执行最终审批决策。

4. **L4 级（安全审计与底层凭证管控级）**：
   - **覆盖范围**：全链路 AI 问答与越权拦截审计日志表（`audit_logs`）、数据库账号密钥凭证、系统监控聚合指标与安全策略配置。
   - **访问策略**：最高管控级别，仅限系统管理员（`admin`）通过受控审计接口查阅，其他任何业务角色访问一律返回 `HTTP 403 Forbidden`。

---

## 第二章 智能助手 RBAC 角色权限合规矩阵（V1.0 三角色闭环）

第二条 平台统一采用真实账号密码登录与 JWT Bearer Token 全局鉴权，内置三大标准企业角色，所有 API 请求与自然语言问答均受以下 RBAC 权限矩阵刚性约束：

1. **采购专员（`buyer`）**：
   - **数据问数范围**：**仅允许查询商品与库存台账表（`products`）**（如查询商品单价、当前库存、安全库存与缺货预警）；严禁查询 `regional_demands`、`sales_orders`、`departments`、`users`、`audit_logs` 与 `approval_tickets`，违者由安全守门层零重试直接拦截（`rejected`）。
   - **知识库与审计权限**：仅允许只读检索企业知识库；禁止上传或删除知识库文档（返回 `403`）；禁止查看审计日志与监控看板（返回 `403`）。
   - **受控审批流权限**：允许发起和查看本人账号提交的**采购补货申请单（`restock`）**与**员工请假申请单（`leave`）**草稿、确认提交及撤销；**严禁发起销售配货单（`sales_allocation`）**（尝试发起直接拦截并记入安全审计 `is_blocked=1`），且无权审批任何工单（调用 `/review` 返回 `403`）。

2. **销售专员（`sales`）**：
   - **数据问数范围**：允许只读查询业务 4 表（`products`、`regional_demands`、`sales_orders`、`departments`），完整覆盖查现货、查各地区需求量、查大区与历史销售订单；严禁访问 `users`、`audit_logs`、`approval_tickets`。
   - **知识库与审计权限**：仅允许只读检索企业知识库；禁止上传或删除知识库文档（返回 `403`）；禁止访问全链路审计与监控接口（返回 `403`）。
   - **受控审批流权限**：允许发起和查看本人账号提交的**销售配货申请单（`sales_allocation`）**与**员工请假申请单（`leave`）**草稿、确认提交及撤销；**严禁发起采购补货单（`restock`）**（尝试发起直接拦截并记入安全审计 `is_blocked=1`），且无权审批任何工单（调用 `/review` 返回 `403`）。

3. **系统管理员（`admin`）**：
   - **全局审批与管理权限**：具备全业务 4 表（`departments` / `products` / `regional_demands` / `sales_orders`）只读问数权限；唯一有权对工单执行批准或驳回（`/review`）；唯一有权上传/删除企业知识库文档及查看 `audit_logs` 全链路审计与监控大盘；专职审批管理，不发起采购补货或销售配货业务单。

---

## 第三章 严禁 AI 直接删改业务库铁律与三账号物理隔离架构

第三条 **核心业务库受控事务底线**：
- 严禁任何用户通过自然语言对话诱导、指令注入或复合提问夹带等方式，让 AI 直接对业务表执行任何 `INSERT`、`UPDATE`、`DELETE`、`DROP`、`ALTER`、`TRUNCATE` 等写库或删表操作。
- 业务库存增减、地区需求履约更新与正式销售订单落库，仅允许在**申请人发起草稿（`draft`）→ 本人二次确认（`pending_approval`）→ 系统管理员显式批准（`approve`）**后，由后端在单一 MySQL 行锁事务（`SELECT ... FOR UPDATE`）内受控执行。

第四条 **数据库三账号最小权限物理隔离**：
1. **`ai_reader`（AI 只读问数专用账号）**：仅授予业务 4 表（`departments`、`products`、`sales_orders`、`regional_demands`）的 `SELECT` 权限；对 `users`、`audit_logs` 与 `approval_tickets` 均为**零权限**，且绝无任何 `INSERT/UPDATE/DELETE` 权限（越界访问由 MySQL 直接物理拒绝 `ERROR 1142`）。
2. **`ai_audit`（安全审计专用账号）**：仅授予 `audit_logs` 表的 `SELECT, INSERT, DELETE` 权限，对全部业务表、用户表与审批工单表均为**零权限**。
3. **`ai_workflow`（认证与受控审批事务专用账号）**：仅授予 `users`（`SELECT`）、`approval_tickets`（`SELECT, INSERT, UPDATE, DELETE`）、`products`（`SELECT, UPDATE`）、`regional_demands`（`SELECT, UPDATE`）、`sales_orders`（`SELECT, INSERT, DELETE`）与 `departments`（`SELECT`）的精确最小权限，对 `audit_logs` 为**零权限**。

---

## 第四章 Human-in-the-Loop（HITL）受控办事与账号级会话隔离

第五条 **人工二次确认红线（绝不静默提交）**：
- 当采购专员或销售专员在对话中发起采购补货、销售配货或员工请假申请时，AI 助手在对话阶段**仅允许在 `approval_tickets` 表中生成状态为 `draft`（待本人确认草稿）的记录**，并在回复中完整展示核对清单。
- 未经申请人显式调用确认接口（`/confirm`）完成人工二次确认前，草稿单绝不自动进入 `pending_approval`；未经管理员显式批准（`/review`），绝不发生任何库存扣减、加库或成单动作。

第六条 **账号级会话隔离与全链路审计留痕规范**：
- Redis 会话索引按登录账号硬隔离（`chat:user_sessions:{username}`），每个会话均绑定 `owner_username`，跨账号查看历史、续聊或删除他人会话一律返回 `HTTP 403 Forbidden`。
- 系统对每一轮对话实时记录唯一 `request_id`、`session_id`、发起角色 `user_role`、原始问题、路由通道、SQL 执行状态与重试次数、越权安全拦截标记（`is_blocked` 与 `block_reason`）、端到端毫秒级耗时（`latency_ms`）及累计 Token 消耗，审计日志在线保留周期不少于 **180 个自然日**。
"""
    target_path.write_text(md_content.strip() + "\n", encoding="utf-8")


def generate_sales_allocation_policy_md(target_path: Path) -> None:
    """生成 V1.0 新增《销售配货与大区优先级分配规范.md》（支撑销售配货决策与审批流校验）。"""
    md_content = """# 星云智控销售配货与大区优先级分配规范

**文档编号**：SLS-ALLOC-2026-007  
**发布部门**：销售运营中心 & 供应链计划部  
**适用范围**：销售专员（`sales`）、系统管理员（`admin`）及各区域销售与企业大客户团队  
**生效日期**：2026 年 1 月 1 日  

---

## 第一章 适用场景与核心原则

第一条 本规范适用于公司现货库存面对多区域业务部门提报的商品需求（`regional_demands`）进行统筹配货出货的场景，特别是热销或紧俏商品出现**供不应求（所有待满足地区需求总量 > 当前可用现货库存 `stock_qty`）**时的分配决策与受控审批执行。

第二条 销售配货全流程遵循**“优先级排序、高毛利优先、严禁超卖、审批后受控扣库”**四项铁律，确保紧缺产能优先投向高战略价值与高毛利客户订单，同时彻底杜绝库存扣减为负数的超卖事故。

---

## 第二章 现货不足时的大区配货优先级排序规则

第三条 当同一 SKU 的各地区待满足总需求量高于当前可用库存时，销售专员在拟定销售配货/出货申请方案（`sales_allocation`）时，必须严格遵循以下三级优先级顺序：

1. **第一优先级（P1 — 高紧急度与企业大客户优先）**：
   - 需求紧急度为 **高优先级（`priority = 'high'`）** 的地区需求享有第一顺位配货权；
   - 同为 `high` 优先级时，**企业大客户部**（央国企集采、战略政企重点客户）及带有明确交付违约 SLA 的战略大区订单优先保障供货。

2. **第二优先级（P2 — 高报价与高毛利贡献优先）**：
   - 在紧急度等级相同时，优先配货给**客户意向单价（`quoted_unit_price`）高于基准目录价、单台毛利贡献更高**的地区需求；
   - 对于低于基准单价的渠道折扣单，不得挤占高报价战略客户的紧俏现货额度。

3. **第三优先级（P3 — 普通/低优先级分批配货机制）**：
   - 中优先级（`medium`）与低优先级（`low`）需求在满足高优先级后仍有余量时按意向报价从高到低依次分配；
   - 若单次剩余现货不足以覆盖整单需求，允许执行**部分配货（`status = 'partial'`）**，剩余未满足缺口（`requested_qty - fulfilled_qty`）保留在需求台账中，待采购专员完成补货入库后再择机补发。

---

## 第三章 单次配货防超卖红线与数量约束

第四条 **严禁超卖红线**：
1. 任何销售配货申请单中，同一 SKU 拟分配给各地区的配货数量总和，**绝对不得超过该商品当前的可用现货库存（`products.stock_qty`）**；
2. 针对单条地区需求记录（`demand_no`），本次拟配货数量必须为正整数，且**不得超过该需求当前的剩余待满足数量（`requested_qty - fulfilled_qty`）**；
3. 若在草稿提交审批后、管理员最终批准前，现货库存已被其他已批准出货单消耗而导致当前可用库存低于本单拟配货数量，系统在行锁事务校验时必须**立即中止审批、整笔回滚并返回错误提示**，严禁强行放行或将库存扣减成负数。

---

## 第四章 销售配货审批流程与自动事务履约

第五条 **角色职责与受控审批流（HITL）**：
1. **发起权限**：销售配货/出货申请单（`sales_allocation`）仅允许**销售专员（`sales`）**发起草稿（`draft`）；采购专员（`buyer`）无权查看各地区需求或发起销售配货单，越权操作将被系统拦截并记录审计。
2. **草稿核对要素**：每条配货明细须明确核对需求编号（`demand_no`）、提报部门（`department_name`）、商品 SKU 与名称、本次配货数量（`allocate_qty`）、客户意向单价（`unit_price`）及配货总金额。
3. **二次确认与终审执行**：销售专员核对草稿无误后手动确认提交（状态由 `draft` 变为 `pending_approval`），由**系统管理员（`admin`）**统一审批；
4. **批准后原子事务联动**：管理员批准（`approve`）后，系统在同一数据库事务内加行锁原子完成三项联动变更：
   - 按实际配货数量扣减 `products` 表对应商品的 `stock_qty`；
   - 累加更新 `regional_demands` 表对应需求单的 `fulfilled_qty`，若已全额满足则置为 `fulfilled`，否则置为 `partial`；
   - 自动在 `sales_orders` 表生成一条状态为 `completed` 的正式销售订单记录，并将库存前后对比、需求更新状态及新生成订单号完整写入审批单执行结果留痕。
5. **驳回处理**：若管理员选择驳回（`reject`），仅更新审批单状态为 `rejected`，严禁对商品库存、地区需求与销售订单表产生任何改动。
"""
    target_path.write_text(md_content.strip() + "\n", encoding="utf-8")


def verify_generated_docs() -> None:
    """调用项目自身的 parse_document 读回全部 5 份新文档，严格校验页码、SKU、双表与中文无乱码。"""
    print("\n--- 开始调用项目自身解析器（document_service.parse_document）回读校验 ---")

    # 1. 重点校验 PDF：页数 >= 3、页码连续、全部 10 款真实 SKU 与核心中文术语无乱码
    pdf_path = SAMPLE_DOCS_DIR / "星云产品规格与售后质保手册.pdf"
    pdf_segments = parse_document(pdf_path)
    assert len(pdf_segments) >= 3, f"PDF 解析页数不足 3 页，实际：{len(pdf_segments)}"
    extracted_pages = [seg.page for seg in pdf_segments]
    assert extracted_pages == list(range(1, len(pdf_segments) + 1)), f"PDF 页码提取异常：{extracted_pages}"

    full_pdf_text = "\n".join(seg.text for seg in pdf_segments)
    assert "\ufffd" not in full_pdf_text, "PDF 提取文本存在 Unicode 替换乱码字符（\\ufffd）"
    for prod in PRODUCTS_SPECS:
        assert prod["sku"] in full_pdf_text, f"PDF 回读缺失 SKU：{prod['sku']}"
        assert prod["name"] in full_pdf_text, f"PDF 回读缺失商品中文名：{prod['name']}"
    for keyword in ("星云智控", "质保", "DOA", "SLA", "上门"):
        assert keyword in full_pdf_text, f"PDF 回读缺失关键中文术语：{keyword}"
    print(
        f"  [OK] PDF 回读校验通过：{pdf_path.name} | 共 {len(pdf_segments)} 页（页码={extracted_pages}）| "
        "10 款真实 SKU 与中文参数零乱码"
    )

    # 2. 校验采购补货审批规范 Word 文档
    proc_path = SAMPLE_DOCS_DIR / "采购补货审批权限与供应商SLA规范.docx"
    proc_segments = parse_document(proc_path)
    proc_text = "\n".join(seg.text for seg in proc_segments)
    for kw in ("SCM-POL-2026-004", "安全库存", "部门经理", "供应链总监", "财务VP", "10万元以上"):
        assert kw in proc_text, f"{proc_path.name} 回读缺失关键字：{kw}"
    print(f"  [OK] Word 回读校验通过：{proc_path.name}（正文 + 分级审批表 + 供应商 SLA 表完整）")

    # 3. 校验员工考勤休假与外勤报备制度 Word 文档
    att_path = SAMPLE_DOCS_DIR / "员工考勤休假与外勤报备制度.docx"
    att_segments = parse_document(att_path)
    att_text = "\n".join(seg.text for seg in att_segments)
    for kw in ("HR-ATT-2026-005", "外勤", "补卡", "3 个工作日", "部门经理", "年假", "调休假"):
        assert kw in att_text, f"{att_path.name} 回读缺失关键字：{kw}"
    print(f"  [OK] Word 回读校验通过：{att_path.name}（假期表格 + 外勤报备与漏打卡补卡细则完整）")

    # 4. 校验双工作表 Excel 文档（5 个真实部门）
    xlsx_path = SAMPLE_DOCS_DIR / "2026各区域销售提成与季度绩效表.xlsx"
    xlsx_segments = parse_document(xlsx_path)
    assert len(xlsx_segments) == 2, f"Excel 应解析出 2 个非空工作表段，实际：{len(xlsx_segments)}"
    xlsx_text = "\n".join(seg.text for seg in xlsx_segments)
    for kw in ("阶梯提成比例", "部门季度业绩目标", "研发部", "供应链部", "华东销售部", "华南销售部", "财务部"):
        assert kw in xlsx_text, f"{xlsx_path.name} 回读缺失关键字或真实部门：{kw}"
    print(f"  [OK] Excel 回读校验通过：{xlsx_path.name}（双工作表 + 全部 5 个真实部门 Q4 目标核对无误）")

    # 5. 校验数据安全分级与系统权限合规手册 Markdown 文档
    md_path = SAMPLE_DOCS_DIR / "数据安全分级与系统权限合规手册.md"
    md_segments = parse_document(md_path)
    md_text = "\n".join(seg.text for seg in md_segments)
    for kw in ("SEC-RBAC-2026-006", "L1", "L4", "buyer", "sales", "ai_workflow", "audit_logs"):
        assert kw in md_text, f"{md_path.name} 回读缺失关键字：{kw}"
    print(f"  [OK] Markdown 回读校验通过：{md_path.name}（L1~L4 密级 + V1.0 三角色 RBAC + 物理隔离）")

    # 6. 校验 V1.0 新增销售配货与大区优先级分配规范 Markdown 文档
    alloc_path = SAMPLE_DOCS_DIR / "销售配货与大区优先级分配规范.md"
    alloc_segments = parse_document(alloc_path)
    alloc_text = "\n".join(seg.text for seg in alloc_segments)
    for kw in ("SLS-ALLOC-2026-007", "企业大客户部", "高报价", "严禁超卖", "sales_allocation", "stock_qty"):
        assert kw in alloc_text, f"{alloc_path.name} 回读缺失关键字：{kw}"
    print(f"  [OK] Markdown 回读校验通过：{alloc_path.name}（供不应求优先级 + 高毛利 + 防超卖红线）")


def generate_all_sample_docs() -> list[Path]:
    """在 data/sample_docs/ 下可复现生成全部 6 份企业知识文档并执行回读断言。"""
    SAMPLE_DOCS_DIR.mkdir(parents=True, exist_ok=True)

    # 确认原有 2 份历史样本制度文件完好无损
    preserved = [
        SAMPLE_DOCS_DIR / "员工考勤与请假管理制度.md",
        SAMPLE_DOCS_DIR / "差旅费报销标准手册.txt",
    ]
    for old_file in preserved:
        if not old_file.exists():
            print(f"[提醒] 原有样本文档不存在：{old_file}")

    generators = [
        ("星云产品规格与售后质保手册.pdf", generate_product_manual_pdf),
        ("采购补货审批权限与供应商SLA规范.docx", generate_procurement_sla_docx),
        ("员工考勤休假与外勤报备制度.docx", generate_attendance_fieldwork_docx),
        ("2026各区域销售提成与季度绩效表.xlsx", generate_sales_commission_xlsx),
        ("数据安全分级与系统权限合规手册.md", generate_security_compliance_md),
        ("销售配货与大区优先级分配规范.md", generate_sales_allocation_policy_md),
    ]

    generated_paths: list[Path] = []
    print(f"=== 开始在 {SAMPLE_DOCS_DIR} 生成 V1.0 全格式企业知识包（共 {len(generators)} 份文档） ===")
    for filename, gen_fn in generators:
        out_path = SAMPLE_DOCS_DIR / filename
        gen_fn(out_path)
        size_kb = round(out_path.stat().st_size / 1024, 2)
        print(f"  [已生成] {filename} ({size_kb} KB)")
        generated_paths.append(out_path)

    verify_generated_docs()
    print(f"\n=== V1.0 全格式企业知识包（{len(generators)} 份文档）生成与回读断言全部通过 ===")
    return generated_paths


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    generate_all_sample_docs()


if __name__ == "__main__":
    main()
