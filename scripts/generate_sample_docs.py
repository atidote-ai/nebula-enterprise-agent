"""星云智控 V2.0 全格式企业知识库推倒重建脚本（6 份纯净自洽文档，覆盖全部 5 种格式）。

执行时先彻底清空 `data/sample_docs/` 下所有历史旧文档，再从零生成以下 6 份 100% 自洽的新版企业文档
（严禁硬编码任何商品进价、售价或毛利金额，且严禁包含任何历史禁用旧词）：
1. 星云产品规格与售后质保手册.pdf（4 页 PDF，嵌入 Windows 中文字体，覆盖全部 10 款真实 SKU，零价格数字）
2. 采购补货与供应商交付规范.docx（Word 正文 + 表格：安全库存预警、方案 B 主动备货 1~200 台、在途互斥、3 级审查全部系统管理员终审）
3. 销售配货优先级与大区履约规范.docx（Word 正文 + 表格：优先级排序、同需求在途互斥、在途预占防超卖、原子履约）
4. 员工请假与考勤管理制度.txt（TXT：年假/病假/事假/婚丧假、日期重叠防重、3 天常规审与超 3 天长假专项审，统一系统管理员审批）
5. 2026各销售大区季度业绩目标与提成表.xlsx（双 Sheet Excel：阶梯提成比例 + 5 个真实销售大区 Q4 营收目标）
6. 企业数据安全分级与财务保密合规手册.md（Markdown：三角色四域隔离、零利润泄露红线、只读问数与审计合规）

生成完成后立即调用项目自身的 `document_service.parse_document` 回读全部 6 份文档，
严格断言 PDF 页数与页码、全部 10 款 SKU、无中文乱码，且全文 0 处命中 9 个禁用旧词。

使用方式：
    .\\.venv\\Scripts\\python.exe scripts\\generate_sample_docs.py
"""

from pathlib import Path
import re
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

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.document_service import parse_document

SAMPLE_DOCS_DIR = PROJECT_ROOT / "data" / "sample_docs"

# V2.0 纯净 6 份全格式企业知识库文档清单
V20_SAMPLE_FILENAMES: tuple[str, ...] = (
    "星云产品规格与售后质保手册.pdf",
    "采购补货与供应商交付规范.docx",
    "销售配货优先级与大区履约规范.docx",
    "员工请假与考勤管理制度.txt",
    "2026各销售大区季度业绩目标与提成表.xlsx",
    "企业数据安全分级与财务保密合规手册.md",
)

# 严禁在任何知识文档或向量切片中出现的历史禁用旧词
FORBIDDEN_LEGACY_TERMS: tuple[str, ...] = (
    "财务VP",
    "财务副总裁",
    "供应链总监",
    "部门经理",
    "分管副总裁",
    "外勤补卡",
    "漏打卡",
    "普通员工",
    "华东销售经理",
)

# 与 sql/init_mysql.sql 中 products 表严格一致的 10 款硬件 SKU（严禁包含任何进价/售价/毛利数字）
PRODUCTS_SPECS: list[dict[str, str]] = [
    {
        "sku": "SKU-NB-001",
        "name": "星云 Pro 14 商务笔记本",
        "category": "办公终端",
        "specs": "14英寸 2.8K 防眩光屏 / 酷睿 Ultra 7 商用处理器 / 32GB LPDDR5x / 1TB NVMe PCIe 4.0 固态硬盘 / 指纹与 TPM 2.0 安全芯片 / 1.32kg 金属机身",
        "warranty": "3 年整机全国联保（电池 1 年质保）",
        "doa": "签收之日起 15 个自然日内 DOA 到货即损免费换新",
        "sla": "7×12 小时远程支持，一二线城市 4 小时响应、次工作日（NBD）工程师携备件上门维护",
    },
    {
        "sku": "SKU-NB-002",
        "name": "星云 Air 13 轻薄笔记本",
        "category": "办公终端",
        "specs": "13.3英寸 2.5K 高色域屏 / 酷睿 Ultra 5 低功耗处理器 / 16GB LPDDR5x / 512GB NVMe 固态硬盘 / Wi-Fi 6E / 1.08kg 超轻镁合金机身",
        "warranty": "2 年整机质保（主板与屏幕核心部件 3 年质保）",
        "doa": "签收之日起 15 个自然日内 DOA 到货即损免费换新",
        "sla": "5×9 小时电话与远程诊断，一二线城市次工作日（NBD）上门维修，其他地区双向免邮寄修",
    },
    {
        "sku": "SKU-MN-003",
        "name": "极光 27 英寸 4K 办公显示器",
        "category": "办公终端",
        "specs": "27英寸 3840×2160 IPS 硬件低蓝光屏 / 99% sRGB 色域 / Type-C 90W 反向供电一线连 / 升降旋转人体工学支架",
        "warranty": "3 年整机完美屏质保（含面板亮点包换）",
        "doa": "签收之日起 15 个自然日内 DOA 到货即损或屏幕坏点免费换新",
        "sla": "3 年内非人为故障提供以换代修良品的次工作日上门更换服务（NBD Advanced Exchange）",
    },
    {
        "sku": "SKU-NW-004",
        "name": "企业级千兆全光路由器 X8",
        "category": "网络设备",
        "specs": "双核 2.0GHz 企业网络处理器 / 4 个万兆 SFP+ 光口 + 8 个千兆电口 / 支持双 WAN 负载均衡、IPSec VPN 与 SD-WAN 智能选路 / 带机量 500 终端",
        "warranty": "3 年企业级硬件质保与固件安全升级服务",
        "doa": "签收之日起 30 个自然日内 DOA 到货硬件故障免费换新",
        "sla": "7×24 小时技术热线，核心城市 4 小时备件先行（4H RMA）现场更换上门维护 SLA",
    },
    {
        "sku": "SKU-NW-005",
        "name": "24 口千兆网管交换机 S24",
        "category": "网络设备",
        "specs": "24 个千兆自适应电口 + 4 个千兆 SFP 光口 / 交换容量 56Gbps / 支持 VLAN 划分、QoS、STP 防环与 Web/SNMP 云网管",
        "warranty": "3 年整机质保（终身免费提供基础安全补丁）",
        "doa": "签收之日起 30 个自然日内 DOA 到货即损免费换新",
        "sla": "7×12 小时远程排障支持，硬件故障确认后次工作日（NBD）备件先行上门更换",
    },
    {
        "sku": "SKU-MT-006",
        "name": "智能视频会议一体机 M3",
        "category": "智能会议",
        "specs": "65英寸 4K 超清防眩光触控大屏 / 内置 4800 万像素 AI 发言人追踪双摄 / 12 阵列波束成形拾音麦（拾音半径 8 米）/ 无线投屏与双系统白板",
        "warranty": "3 年整机质保（触控屏模组与摄像头模组 3 年原厂保修）",
        "doa": "签收之日起 15 个自然日内 DOA 到货外观破损或功能故障免费换新",
        "sla": "含首次免费标准挂架安装调试；故障报修 2 小时远程响应、次工作日（NBD）工程师上门维护",
    },
    {
        "sku": "SKU-MT-007",
        "name": "无线全向会议麦克风 V2",
        "category": "智能会议",
        "specs": "360 度全向 6 麦克风阵列 / AI 智能回声消除与双向降噪 / 支持级联扩展覆盖 20 人会议室 / 蓝牙 5.3 + 2.4G + USB-C，续航 18 小时",
        "warranty": "2 年整机只换不修质保",
        "doa": "签收之日起 15 个自然日内 DOA 到货故障免费换新",
        "sla": "质保期内确认为非人为硬件故障的，48 小时内寄出全新替换品（双向运费由星云智控承担）",
    },
    {
        "sku": "SKU-SV-008",
        "name": "边缘计算微服务器 Edge-100",
        "category": "算力设备",
        "specs": "至强 D 系列 16 核处理器 / 128GB DDR4 ECC 纠错内存 / 2×1.92TB 企业级 NVMe RAID1 / 内置 32 TOPS 边缘 AI 推理加速卡 / 宽温防尘机身 + IPMI 带外管理",
        "warranty": "5 年企业级金牌硬件质保（企业级固态盘在额定寿命内免费更换）",
        "doa": "签收之日起 30 个自然日内 DOA 到货硬件故障原厂整机换新",
        "sla": "7×24 小时专属二线专家坐席，全年无休 7×24×4（4 小时内工程师携带备件抵达客户机房现场）极速上门维护 SLA",
    },
    {
        "sku": "SKU-AC-009",
        "name": "企业级机械键盘与人体工学鼠标套装",
        "category": "办公外设",
        "specs": "87 键静音红轴机械键盘（PBT 耐磨键帽）+ 垂直握感无线人体工学鼠标 / 支持蓝牙与 2.4G 双模多设备切换",
        "warranty": "1 年整套只换不修质保",
        "doa": "签收之日起 7 个自然日内 DOA 到货按键失灵或接收器异常免费换新",
        "sla": "在线客服核验故障视频后，24 小时内直发全新套装，无需等待旧件返厂检测",
    },
    {
        "sku": "SKU-AC-010",
        "name": "高容量移动固态硬盘 2TB",
        "category": "办公外设",
        "specs": "2TB 高速 USB 3.2 Gen2×2 接口（顺序读写最高 2000MB/s）/ AES-256 硬件级加密分区 / 2 米防跌落铝合金散热外壳",
        "warranty": "5 年有限硬件质保（或累计写入量 1200 TBW，以先到者为准）",
        "doa": "签收之日起 15 个自然日内 DOA 到货无法识别或掉盘免费换新",
        "sla": "双向免邮寄修换新服务（仓库签收故障盘后 2 个工作日内完成换新发运；质保期内赠 1 次原厂数据恢复服务）",
    },
]

# 与 sql/init_mysql.sql 中 departments 表 5 个真实销售大区严格一致
REGIONS_Q4_TARGETS: list[list[str | int]] = [
    [
        1,
        "华东大区",
        "华东",
        "王建国",
        "长三角政企与金融客户核心增长区",
        320000,
        "2026年Q4已完成销售订单营收目标 320,000 元；重点企业新客签约 >= 6 家，订单按期履约率 >= 98%",
        "营收达成率占 70%，回款及时率占 20%，重点新客拓展占 10%",
    ],
    [
        2,
        "华南大区",
        "华南",
        "陈嘉豪",
        "大湾区渠道分销与制造企业主力区",
        260000,
        "2026年Q4已完成销售订单营收目标 260,000 元；智能会议与网络设备占比 >= 35%",
        "营收达成率占 70%，产品结构优化占 15%，回款及时率占 15%",
    ],
    [
        3,
        "华北大区",
        "华北",
        "林志远",
        "京津冀政企园区与教育科研重点区",
        220000,
        "2026年Q4已完成销售订单营收目标 220,000 元；网络设备与终端批量集采复购率 >= 85%",
        "营收达成率占 70%，老客复购率占 15%，回款及时率占 15%",
    ],
    [
        4,
        "西南大区",
        "西南",
        "周明轩",
        "成渝数字经济与成长型渠道拓展区",
        180000,
        "2026年Q4已完成销售订单营收目标 180,000 元；核心渠道伙伴活跃度 >= 90%",
        "营收达成率占 65%，渠道拓展占 20%，回款及时率占 15%",
    ],
    [
        5,
        "企业大客户部",
        "全国",
        "赵启明",
        "央国企总部及全国战略级大客户直销部",
        380000,
        "2026年Q4已完成销售订单营收目标 380,000 元；边缘算力与高端会议集采交付 SLA 达成率 100%",
        "营收达成率占 70%，战略大单交付满意度占 20%，回款及时率占 10%",
    ],
]


def _clear_sample_docs_dir() -> int:
    """生成前彻底清空 data/sample_docs/ 下全部历史文件，确保零旧文档残留。"""
    SAMPLE_DOCS_DIR.mkdir(parents=True, exist_ok=True)
    removed = 0
    for item in SAMPLE_DOCS_DIR.iterdir():
        if item.is_file():
            item.unlink(missing_ok=True)
            removed += 1
    return removed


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
    """1. 生成《星云产品规格与售后质保手册.pdf》（4 页 PDF，覆盖全部 10 款 SKU，零价格数字）。"""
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
            "星云智控科技有限公司 · 产品规格与售后质保手册（编号：PRD-SLA-2026-V2）",
        )
        canvas_obj.drawRightString(A4[0] - 18 * mm, 11 * mm, f"第 {doc_obj.page} 页")
        canvas_obj.restoreState()

    def _append_sku_section(story_list: list, items: list[dict[str, str]]) -> None:
        for prod in items:
            text = (
                f"【{prod['sku']}｜{prod['name']}】（所属品类：{prod['category']}）<br/>"
                f"1. 核心技术参数：{prod['specs']}。<br/>"
                f"2. 标准质保期限：{prod['warranty']}。<br/>"
                f"3. DOA 到货换新规则：{prod['doa']}。<br/>"
                f"4. 上门维护与响应 SLA：{prod['sla']}。"
            )
            story_list.append(Paragraph(text, sku_block_style))

    story: list = []

    # 第 1 页：总则 + 办公终端系列（SKU-NB-001 ~ SKU-MN-003）
    story.append(Paragraph("星云智控产品规格与售后质保手册", title_style))
    story.append(
        Paragraph(
            "文档编号：PRD-SLA-2026-V2 ｜ 发布部门：产品工程中心与客户服务部 ｜ 生效日期：2026-01-01",
            meta_style,
        )
    )
    story.append(Paragraph("第一章 售后服务总则与术语定义", h1_style))
    story.append(
        Paragraph(
            "1.1 本手册适用于星云智控在售全部 10 款企业级硬件产品（SKU-NB-001 至 SKU-AC-010）。"
            "本手册仅承载硬件技术参数、标准质保期限、DOA（Dead On Arrival，到货即损）换新周期与上门维护 SLA，"
            "不含任何商品采购价或销售报价信息；各类价格均以业务数据库四域隔离权限实时查询为准。",
            body_style,
        )
    )
    story.append(
        Paragraph(
            "1.2 DOA 免费换新原则：设备在规定 DOA 天数内出现非人为硬件性能故障，经星云智控 400 售后工程师核验出具检测单后，"
            "由原发货仓优先调拨全新同型号设备整机免费更换，往返运费全部由星云智控承担。",
            body_style,
        )
    )
    story.append(Paragraph("第二章 办公终端产品线规格与质保 SLA（第 1～3 款）", h1_style))
    _append_sku_section(story, PRODUCTS_SPECS[0:3])

    story.append(PageBreak())

    # 第 2 页：网络设备与智能会议系列（SKU-NW-004 ~ SKU-MT-007）
    story.append(Paragraph("第三章 企业网络设备产品线规格与质保 SLA（第 4～5 款）", h1_style))
    story.append(
        Paragraph(
            "企业网络设备面向园区核心机房与分支组网场景，统一提供 30 天超长 DOA 换新期及备件先行（RMA）保障，确保客户业务网络高可用运行。",
            body_style,
        )
    )
    _append_sku_section(story, PRODUCTS_SPECS[3:5])

    story.append(Paragraph("第四章 智能会议产品线规格与质保 SLA（第 6～7 款）", h1_style))
    story.append(
        Paragraph(
            "智能会议终端覆盖大型董事会议室与中小型协同会议空间，提供标准化视音频调试支持与快速换新保障。",
            body_style,
        )
    )
    _append_sku_section(story, PRODUCTS_SPECS[5:7])

    story.append(PageBreak())

    # 第 3 页：边缘算力设备与办公外设系列（SKU-SV-008 ~ SKU-AC-010）
    story.append(Paragraph("第五章 边缘算力设备与办公外设产品线规格与质保 SLA（第 8～10 款）", h1_style))
    story.append(
        Paragraph(
            "边缘计算微服务器 Edge-100 享有最高等级 5 年金牌质保与 7×24×4 小时工程师携件极速上门 SLA；"
            "办公外设系列实行高效只换不修与数据恢复增值保障策略。",
            body_style,
        )
    )
    _append_sku_section(story, PRODUCTS_SPECS[7:10])

    story.append(PageBreak())

    # 第 4 页：全系 10 款 SKU 质保、DOA 与 SLA 速查总表
    story.append(Paragraph("第六章 全系 10 款硬件 SKU 质保期、DOA 天数与 SLA 速查总表", h1_style))
    table_rows = [["SKU 编码", "商品名称", "标准质保期", "DOA 换新期", "核心上门维护 SLA"]]
    table_rows.extend(
        [
            ["SKU-NB-001", "星云 Pro 14 商务笔记本", "3 年整机（电池 1 年）", "15 个自然日", "4 小时响应 + 次工作日上门"],
            ["SKU-NB-002", "星云 Air 13 轻薄笔记本", "2 年整机（核心件 3 年）", "15 个自然日", "一二线次工作日上门 / 免邮寄修"],
            ["SKU-MN-003", "极光 27 英寸 4K 办公显示器", "3 年完美屏质保", "15 个自然日", "以换代修次工作日上门更换"],
            ["SKU-NW-004", "企业级千兆全光路由器 X8", "3 年企业级硬件质保", "30 个自然日", "7×24 响应 + 4 小时备件先行上门"],
            ["SKU-NW-005", "24 口千兆网管交换机 S24", "3 年整机质保", "30 个自然日", "7×12 支持 + 次工作日备件上门"],
            ["SKU-MT-006", "智能视频会议一体机 M3", "3 年整机及屏摄保修", "15 个自然日", "2 小时远程响应 + 次工作日上门"],
            ["SKU-MT-007", "无线全向会议麦克风 V2", "2 年只换不修", "15 个自然日", "48 小时内直发全新替换件"],
            ["SKU-SV-008", "边缘计算微服务器 Edge-100", "5 年企业金牌质保", "30 个自然日", "7×24×4 小时工程师携件极速上门"],
            ["SKU-AC-009", "企业级机械键盘与人体工学鼠标套装", "1 年只换不修", "7 个自然日", "24 小时内直发新件免等返厂"],
            ["SKU-AC-010", "高容量移动固态硬盘 2TB", "5 年或 1200 TBW", "15 个自然日", "2 工作日换新 + 1 次原厂数据恢复"],
        ]
    )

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
            "6.2 服务违约补偿承诺：凡承诺 4 小时或次工作日上门维护的政企客户，如因星云智控备件或人员调度原因超时未到场，"
            "每逾期 1 个自然日免费延长对应故障设备整机质保期 15 天。",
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
        title="星云智控产品规格与售后质保手册",
        author="星云智控产品工程中心",
    )
    doc.build(story, onFirstPage=_draw_footer, onLaterPages=_draw_footer)


def generate_procurement_norm_docx(target_path: Path) -> None:
    """2. 生成《采购补货与供应商交付规范.docx》（方案 B、在途互斥、3 级审查统一系统管理员终审）。"""
    doc = DocxDocument()
    doc.add_heading("星云智控采购补货与供应商交付规范", level=1)
    doc.add_paragraph(
        "制度编号：SCM-PROC-2026-V2 ｜ 适用岗位：采购专员与系统管理员 ｜ 生效日期：2026年1月1日"
    )

    doc.add_heading("一、安全库存预警与方案 B 主动备货规则", level=2)
    doc.add_paragraph(
        "1.1 安全库存预警触发机制：公司对公共库存台账（products）中的全部在售 SKU 实行实时安全库存监控。"
        "当某商品当前可用库存低于安全库存预警阈值（stock_qty < safety_stock）时，自动进入缺货预警状态，"
        "基础补齐缺口数量 = 安全库存阈值 - 当前可用库存数量。"
    )
    doc.add_paragraph(
        "1.2 方案 B 主动备货规则：采购补货申请单（restock）仅允许采购专员发起。"
        "依据方案 B 业务规则，采购专员既可以对低于安全库存的缺货商品发起补齐采购（支持指定单品或一键给当前所有缺货商品补货），"
        "也允许根据季度销售预测对尚未跌破安全库存的畅销商品发起前置主动备货。"
        "为防止误操作与资金过度占用，无论缺货补齐还是主动备货，单 SKU 单次采购数量严格限制在 1～200 台之间（1 <= 采购数量 <= 200），"
        "超出 200 台或小于 1 台的申请将被系统在建草稿与确认提交两道门直接拦截。"
    )
    doc.add_paragraph(
        "1.3 采购成本核算口径：所有采购补货单的估算采购成本统一以采购价格目录表（procurement_catalog）中的实时采购进货单价为准核算，"
        "文档内不硬编码任何具体商品进价金额。"
    )

    doc.add_heading("二、同 SKU 在途互斥防重规则（硬红线）", level=2)
    doc.add_paragraph(
        "2.1 同 SKU 在途强互斥：只要目标 SKU 在审批工单表中已存在状态为待确认草稿（draft）或待管理员审批（pending_approval）的未完结采购补货单，"
        "系统在创建草稿与确认提交两道校验门均会立即拒绝新建或重复提交，并明确返回冲突工单编号。"
        "采购专员必须等待系统管理员审批完成，或先主动撤销原在途工单后，方可针对该 SKU 发起新的采购申请。"
    )
    doc.add_paragraph(
        "2.2 一键全缺货补货自动去重：当采购专员要求一键给当前所有缺货商品补货时，系统自动过滤并跳过已有在途补货单的 SKU；"
        "若当前全部缺货商品均已有在途补货单，系统直接提示冲突单号并拒绝重复建单。"
    )

    doc.add_heading("三、采购成本三级审查标准（全部统一由系统管理员终审）", level=2)
    doc.add_paragraph(
        "采购补货单按单张申请单的估算采购总成本划分为三个审查级别，用以明确复核深度与响应时效；"
        "所有级别的采购补货单均统一由「系统管理员」执行最终审批（approve/reject），系统管理员批准后在原子事务内自动增加库存并写入正式采购入库单（purchase_orders）。"
    )

    review_table = doc.add_table(rows=4, cols=5)
    review_rows = [
        ["审查级别", "单笔估算采购总成本区间", "唯一终审审批人", "审批响应时限", "复核重点说明"],
        [
            "常规审查级",
            "2 万元以下（< 20,000 元）",
            "系统管理员",
            "4 个工作小时内",
            "核对商品库存缺口或主动备货合理性及单次数量是否在 1～200 台范围内",
        ],
        [
            "重点审查级",
            "2 万元～10 万元（20,000 元～100,000 元，含本数）",
            "系统管理员",
            "12 个工作小时内",
            "核对多品类缺货紧急度、核心供应商交期及近期库存周转健康度",
        ],
        [
            "高额专项审查级",
            "10 万元以上（> 100,000 元）",
            "系统管理员",
            "24 个工作小时内",
            "结合公司经营现金流与在库货值水平执行专项资金复核后签批入库",
        ],
    ]
    for r_idx, row_vals in enumerate(review_rows):
        for c_idx, val in enumerate(row_vals):
            review_table.cell(r_idx, c_idx).text = val

    doc.add_heading("四、供应商交付时效 SLA 与违约扣款标准", level=2)
    sla_table = doc.add_table(rows=4, cols=5)
    sla_rows = [
        ["紧急等级", "触发业务场景", "供应商接单确认时限", "到仓交付 SLA 时限", "逾期违约罚则"],
        [
            "P1 紧急断货级",
            "当前库存为 0 或低于安全库存 40%，存在断供风险",
            "1 小时内确认锁库",
            "12 小时内出库，24 小时内直达中心仓",
            "每逾期 12 小时按该笔采购入库总额扣减 2% 货款",
        ],
        [
            "P2 缺货预警级",
            "当前库存低于安全库存（40%～99% 安全库存区间）",
            "2 个工作小时内确认排期",
            "48 小时内整批发货，72 小时内到仓验收",
            "每逾期 1 个自然日按该笔采购总额计收 1% 违约金",
        ],
        [
            "P3 主动备货级",
            "方案 B 未缺货主动前置备货（库存 >= 安全库存）",
            "4 个工作小时内确认交期",
            "按采购目录标准交付周期（2～5 个自然日）入库",
            "每逾期 1 个自然日按该笔采购总额扣减 0.5% 履约分与结算款",
        ],
    ]
    for r_idx, row_vals in enumerate(sla_rows):
        for c_idx, val in enumerate(row_vals):
            sla_table.cell(r_idx, c_idx).text = val

    doc.add_paragraph(
        "五、受控审批合规红线：对话阶段仅允许生成待本人确认的草稿单（draft），严禁未经本人二次确认与系统管理员批准直接修改库存或写入采购入库单。"
    )
    doc.save(target_path)


def generate_sales_allocation_norm_docx(target_path: Path) -> None:
    """3. 生成《销售配货优先级与大区履约规范.docx》（优先级、在途互斥、在途预占防超卖与原子履约）。"""
    doc = DocxDocument()
    doc.add_heading("星云智控销售配货优先级与大区履约规范", level=1)
    doc.add_paragraph(
        "制度编号：SLS-ALLOC-2026-V2 ｜ 适用岗位：销售专员与系统管理员 ｜ 生效日期：2026年1月1日"
    )

    doc.add_heading("一、现货不足时的大区配货优先级顺序", level=2)
    doc.add_paragraph(
        "1.1 当同一商品在各销售大区（华东大区、华南大区、华北大区、西南大区、企业大客户部）的累计待满足需求总量大于当前可用现货库存时，"
        "销售专员在拟定销售配货申请单（sales_allocation）时必须严格遵循以下三级优先级顺序："
    )

    prio_table = doc.add_table(rows=4, cols=4)
    prio_rows = [
        ["优先顺位", "核心判定维度", "具体执行规则", "履约保障要求"],
        [
            "第一优先级",
            "高紧急度与战略大客户",
            "优先满足优先级标记为 high（高优先）及企业大客户部承接的央国企、金融、政企重点加急订单",
            "优先足额配货，若全量现货仍不足则先满足最紧迫交付节点",
        ],
        [
            "第二优先级",
            "客户销售意向报价",
            "同为相同紧急度等级时，优先配货给客户销售意向单价（quoted_unit_price）更高的需求单，提升公司整体营收质量",
            "严禁倒挂调拨，实际成交价以对应需求单的客户意向单价为准",
        ],
        [
            "第三优先级",
            "常规补单与分批交付",
            "中低优先级（medium / low）及可接受分批交付的渠道常规需求，在满足高优先需求后按剩余可用现货有序分配",
            "支持分批部分履约（partial），待后续采购补货到仓后继续配齐",
        ],
    ]
    for r_idx, row_vals in enumerate(prio_rows):
        for c_idx, val in enumerate(row_vals):
            prio_table.cell(r_idx, c_idx).text = val

    doc.add_heading("二、同需求单在途互斥防重与在途预占防超卖红线", level=2)
    doc.add_paragraph(
        "2.1 同需求单在途强互斥：同一地区需求编号（demand_no）只要已存在处于待确认草稿（draft）或待管理员审批（pending_approval）状态的在途配货单，"
        "系统在创建草稿与确认提交两道校验门均会立即拦截，并返回冲突工单编号；必须等待系统管理员审批结束或先撤销原单后方可重新发起。"
    )
    doc.add_paragraph(
        "2.2 在途预占防超卖双上限红线：系统实时汇总所有未完结在途配货单对目标 SKU 的预占总量（in_flight_alloc_sku）"
        "以及对目标需求单的预占量（in_flight_alloc_demand），强制要求任何新建草稿与确认提交同时满足以下两条硬公式："
    )
    doc.add_paragraph(
        "（1）SKU 现货防超卖公式：本次拟配货数量 <= 商品当前现货库存 - 该 SKU 所有在途配货单预占总量；\n"
        "（2）需求余量防超额公式：本次拟配货数量 <= 需求总数量 - 需求已满足数量 - 该需求在途预占总量。\n"
        "任一公式不满足时，系统立即在草稿或确认阶段拦截，并清晰展示当前现货、在途预占量与可配上限。"
    )

    doc.add_heading("三、系统管理员终审批准后的原子履约流程", level=2)
    doc.add_paragraph(
        "3.1 销售配货单仅允许销售专员发起，全部统一由「系统管理员」终审。"
    )
    doc.add_paragraph(
        "3.2 管理员批准生效的原子事务动作：管理员批准后，后端在单一数据库行锁事务内依次完成："
        "再次校验现货与需求余量 -> 扣减商品可用库存 -> 累加地区需求已配货量并自动更新状态（全部配齐为 fulfilled，部分配货为 partial）"
        "-> 按对应需求单的客户意向单价自动生成状态为 completed 的正式销售订单（sales_orders）-> 系统后台自动完成财务毛利流水核算归档。"
        "如管理员驳回申请，仅记录驳回意见，绝不改动任何库存、需求或订单数据。"
    )
    doc.save(target_path)


def generate_leave_policy_txt(target_path: Path) -> None:
    """4. 生成《员工请假与考勤管理制度.txt》（纯净 TXT，统一系统管理员审批，零禁用旧词）。"""
    txt_content = """星云智控员工请假与考勤管理制度
制度编号：HR-LEAVE-2026-V2
发布部门：人力资源与行政管理中心
适用范围：星云智控全体在职员工（含采购专员、销售专员等各业务与职能岗位）
生效日期：2026年1月1日

一、标准工作时间与考勤纪律
1. 公司实行标准工时制，工作时间为周一至周五 09:00-12:00、13:30-18:00（每日标准工时 7.5 小时）。
2. 员工因个人或家庭事务无法按时到岗的，必须提前通过企业智能助手或审批系统发起请假申请草稿（leave），经本人确认提交并获系统管理员批准后方可休假。
3. 未经请假审批擅自离岗或无故缺勤的，按旷工处理；所有假期最小申请单位为 0.5 天，单次请假申请天数须在 0.5 天至 30 天合理区间内。

二、各类假期天数标准、计薪口径与申请材料要求
1. 带薪年假：
   - 额度标准：累计社会工龄满 1 年不满 10 年者享有 5 天/年；满 10 年不满 20 年者享有 10 天/年；满 20 年及以上者享有 15 天/年；司龄每满 2 年额外增加 1 天福利年假，年度总上限 20 天。
   - 计薪与材料：100% 全额带薪；转正后即可申请，无需提交额外医疗或证明材料，当年年假有效期至次年 3 月 31 日。
2. 病假：
   - 额度标准：按实际诊疗需要申请，最小单位 0.5 天。
   - 计薪与材料：年度累计 5 天以内按日基本工资 80% 计发，6 至 15 天按 60% 计发；单次病假 1 天及以上须提供二级甲等及以上公立医院出具的诊断证明书与病休建议单。
3. 事假：
   - 额度标准：单次原则上不超过 3 个工作日，全年累计不超过 10 个工作日，最小单位 0.5 天。
   - 计薪与材料：事假为无薪假，按月固定薪资除以 21.75 乘以实际事假天数扣减；申请事假前须优先使用完毕当年剩余年假与调休假。
4. 婚假：
   - 额度标准：符合国家法定结婚年龄登记结婚的员工享有 10 天带薪婚假，须自结婚证签发之日起 1 年内一次性连续休完。
   - 计薪与材料：100% 全额带薪，提交申请时须附结婚证原件扫描件或照片核验。
5. 丧假：
   - 额度标准：员工直系亲属（父母、配偶、子女及配偶父母）去世享有 3 天带薪丧假，外地奔丧可酌情核增路程假。
   - 计薪与材料：100% 全额带薪，事后须补充提交相关证明材料归档。
6. 加班调休假：
   - 额度标准：按已审批生效的周末或法定节假日加班时长 1:1 折算调休假，须在加班发生之日起 90 个自然日内休完，逾期自动作废。

三、请假日期校验与严禁日期重叠重复提交规则
1. 起止日期合法性：申请请假时结束日期必须大于或等于开始日期（end_date >= start_date），且申请天数不得超出起止日期的自然日跨度。
2. 严禁日期区间重叠重复提交：系统在生成请假草稿与确认提交两道环节，均会自动核查当前登录账号名下全部处于草稿（draft）、待审批（pending_approval）及已批准（approved）状态的请假单。只要新申请的起止日期与已有请假单存在任意一天重叠，系统将直接拒绝建单并返回原冲突工单编号；如需调整休假时间，须先撤销原未完结工单后重新发起。

四、请假审查级别与统一审批权限
为确保考勤管理高效透明，所有员工请假申请按单次请假时长划分为两个审查级别，全部统一由「系统管理员」执行审批：
1. 常规审查级（单次请假 3 天及以内，含 3 天）：由系统管理员常规核验工作交接情况后于 4 个工作小时内完成审批。
2. 长假专项审查级（单次请假超过 3 天）：由系统管理员专项复核岗位备岗交接安排与相关证明材料后于 12 个工作小时内完成审批。

五、受控流程说明
员工发起请假仅生成待本人确认草稿，核对假期类型、起止日期、天数与事由无误后点击确认提交，经系统管理员批准后正式生效；批准或驳回请假单均不触发任何业务库存或订单变更。
"""
    target_path.write_text(txt_content.strip() + "\n", encoding="utf-8")


def generate_sales_targets_xlsx(target_path: Path) -> None:
    """5. 生成《2026各销售大区季度业绩目标与提成表.xlsx》（双工作表：阶梯提成比例 + 各大区季度业绩目标）。"""
    wb = openpyxl.Workbook()
    try:
        header_font = Font(name="微软雅黑", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(fill_type="solid", start_color="2B6CB0", end_color="2B6CB0")
        body_font = Font(name="微软雅黑", size=10)

        # Sheet 1：阶梯提成比例
        ws1 = wb.active
        ws1.title = "阶梯提成比例"
        ws1.append(
            [
                "考核档位",
                "季度营收达成率区间",
                "基础销售提成比例",
                "超额部分加速提成比例",
                "季度绩效系数",
                "提成核算与激励发放说明",
            ]
        )
        for row in [
            [
                "D档（待改进档）",
                "达成率 < 80%",
                "2.0%",
                "0%（无超额激励）",
                0.7,
                "按实际已完成且回款订单净营收的 2.0% 计发基础提成，大区负责人须提交下季度改进方案",
            ],
            [
                "C档（合格基准档）",
                "80% <= 达成率 < 100%",
                "3.5%",
                "0%（未达超额线）",
                0.95,
                "全量已完成订单营收按 3.5% 核算提成，当季发放 80%，剩余 20% 随客户尾款到账次月结清",
            ],
            [
                "B档（目标达成档）",
                "100% <= 达成率 < 120%",
                "5.0%",
                "7.0%（仅针对超出100%目标部分）",
                1.1,
                "目标基数内按 5.0% 计提，超出季度业绩目标的增量营收按 7.0% 加速提成计发",
            ],
            [
                "A档（卓越超额档）",
                "120% <= 达成率 < 150%",
                "5.5%",
                "9.0%（针对超出100%目标全部增量）",
                1.3,
                "目标基数按 5.5% 计提，全部超额增量按 9.0% 计提，并授予季度金牌大区专项激励 10,000 元",
            ],
            [
                "S档（冠军冲刺档）",
                "达成率 >= 150%",
                "6.0%",
                "12.0%（针对超出100%目标全部增量）",
                1.5,
                "目标基数按 6.0% 计提，全部超额增量按 12.0% 封顶加速计提，另授予冠军团队特别激励 25,000 元",
            ],
        ]:
            ws1.append(row)

        # Sheet 2：各大区季度业绩目标（精确对应 departments 表 5 个真实销售大区）
        ws2 = wb.create_sheet(title="各大区季度业绩目标")
        ws2.append(
            [
                "大区ID",
                "销售大区名称",
                "所属地理区域",
                "大区负责人",
                "核心业务定位",
                "2026年Q4营收目标（元）",
                "2026年Q4核心KPI指标",
                "季度绩效权重口径",
            ]
        )
        for region_row in REGIONS_Q4_TARGETS:
            ws2.append(region_row)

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
    """6. 生成《企业数据安全分级与财务保密合规手册.md》（四域隔离、零利润泄露、只读问数与审计红线）。"""
    md_content = """# 星云智控企业数据安全分级与财务保密合规手册

**文档编号**：SEC-FIN-2026-V2  
**发布部门**：信息安全委员会与数字化治理中心  
**适用范围**：星云智控全体员工及企业级智能知识库与问数助手（V2.0 四域隔离架构）  
**生效日期**：2026 年 1 月 1 日  

---

## 第一章 四域物理拆表与企业数据四级密级定义（L1 ～ L4）

第一条 为从根源上杜绝采购进价、销售报价与财务毛利交叉泄露，公司业务数据库严格实施**公共库存域、采购价格与入库域、销售大区与订单域、财务毛利域**四域物理拆表，公共商品库存表（`products`）严禁存放任何进价或售价字段。全公司数据资产统一划分为 **L1 至 L4 四个密级**：

1. **L1 级（公共库存与产品规格级）**：
   - 涵盖商品库存台账（`products` 中的 SKU、名称、分类、当前库存与安全库存）以及非涉密企业制度手册、硬件规格与售后质保 SLA。
   - 访问策略：对全体已认证角色（`采购专员`、`销售专员`、`系统管理员`）开放只读访问。

2. **L2 级（进销双端商业隔离级）**：
   - **采购商业机密子域**：采购价格目录表（`procurement_catalog` 中的采购进价、供应商与交付周期）与采购入库单表（`purchase_orders`），仅限`采购专员`与`系统管理员`查阅，**严禁向销售专员开放**。
   - **销售商业机密子域**：销售大区表（`departments`）、各地区需求表（`regional_demands` 中的客户意向报价与优先级）与销售订单表（`sales_orders` 中的实际成交价与销售收入），仅限`销售专员`与`系统管理员`查阅，**严禁向采购专员开放**。

3. **L3 级（核心财务毛利与经营现金流机密级 · 管理员独享）**：
   - 涵盖财务毛利流水表（`profit_records` 中的单品进货成本、销售毛利与毛利率）、财务汇总接口（`/api/v1/finance/summary`）中的累计销售毛利账、经营现金流净额与在库货值。
   - 访问策略：**财务毛利与经营现金流仅系统管理员独享**，采购专员与销售专员一律禁止访问，接口调用统一返回 `HTTP 403`，自然语言问数在入口守卫层零重试直接拦截。

4. **L4 级（系统安全审计与身份凭据管控级）**：
   - 涵盖登录账号与 PBKDF2 密码哈希表（`users`）、受控审批工单表（`approval_tickets`）与全链路审计日志表（`audit_logs`）。
   - 访问策略：与 AI 只读问数账号物理隔离；审计日志与监控指标仅限`系统管理员`查阅。

---

## 第二章 三角色权责矩阵与财务保密红线

第二条 系统采用真实账号密码与 JWT Bearer Token 全局鉴权，内置三大标准企业角色，严格执行“**采购不见售价与大区需求、销售不见进价与采购单、财务毛利与经营现金流仅系统管理员独享**”的保密红线：

| 角色名称 | 角色标识 | 允许查询的业务表白名单 | 允许发起的受控审批单 | 财务毛利与审批管理权限 |
| --- | --- | --- | --- | --- |
| 采购专员 | `buyer` | `products`、`procurement_catalog`、`purchase_orders` | 采购补货/主动备货单（`restock`）、员工请假单（`leave`） | 严禁查看销售售价、大区需求、财务毛利与审计日志；无审批权 |
| 销售专员 | `sales` | `products`、`departments`、`regional_demands`、`sales_orders` | 销售配货单（`sales_allocation`）、员工请假单（`leave`） | 严禁查看采购进价、采购入库单、财务毛利与审计日志；无审批权 |
| 系统管理员 | `admin` | 全部 7 张业务表（唯一可查 `profit_records`） | 专职终审管理，不直接发起采购补货或销售配货单 | 唯一有权审批所有工单、查看财务毛利汇总、管理知识库与审阅审计监控 |

第三条 **语义防越权零重试与工单出参脱敏双防线**：
- 若采购专员提问涉及利润、毛利、毛利率、售价、销售额、客户报价或各地区需求，或销售专员提问涉及利润、毛利、毛利率、采购成本、进价、采购单或供应商报价，系统前置语义守卫立即零重试拦截（`rejected`），并记入安全审计日志（`is_blocked=1`），严禁模型估算或绕路拼接答案。
- 管理员批准销售配货单并自动核算写入 `profit_records` 后，非管理员角色（尤其是销售专员）在查询工单列表或工单详情接口时，响应序列化层必须彻底剥离一切进价、成本、毛利、毛利率及利润流水编号字段，杜绝审批旁路泄密。

---

## 第三章 AI 查库只读防删改、会话硬隔离与全链路审计红线

第四条 **数据库三账号物理最小权限隔离**：
1. **`ai_reader`（NL2SQL 只读专用）**：仅拥有 7 张业务表的 `SELECT` 权限，对 `users`、`approval_tickets`、`audit_logs` 零权限，且严禁任何 `INSERT`、`UPDATE`、`DELETE`、`DROP`、`ALTER` 等写操作，物理层触发 MySQL `1142` 拒绝。
2. **`ai_audit`（审计专用）**：仅拥有 `audit_logs` 表权限，确保审计留痕独立可控。
3. **`ai_workflow`（审批事务专用）**：仅在系统管理员显式批准待审工单后，通过 `SELECT ... FOR UPDATE` 悲观行锁在单一原子事务内执行库存更新、需求履约、入库单/销售单落库与利润核算，任一步校验失败整笔回滚。

第五条 **账号级会话硬隔离与全链路审计留痕**：
- 每个对话会话在 Redis 中强制绑定归属登录账号，跨账号访问他人会话历史、续聊或删除统一返回 `HTTP 403`。
- 每一轮问答、NL2SQL 执行结果、Token 消耗、响应耗时以及每一次越权或删改拦截（`is_blocked=1`）均完整记入 `audit_logs`，供系统管理员持续审计追踪。
"""
    target_path.write_text(md_content.strip() + "\n", encoding="utf-8")


def _verify_generated_docs(expected_paths: list[Path]) -> None:
    """用项目自身 parse_document 回读全部 6 份文档，断言无乱码、带页码、覆盖 10 SKU 且 0 禁用旧词。"""
    print("\n--- 开始用项目 parse_document 回读核验全部 6 份新版企业知识库文档 ---")

    actual_files = sorted(p.name for p in SAMPLE_DOCS_DIR.iterdir() if p.is_file())
    expected_names = sorted(V20_SAMPLE_FILENAMES)
    assert actual_files == expected_names, (
        f"data/sample_docs/ 文件集合不匹配！预期 {expected_names}，实际 {actual_files}"
    )

    for doc_path in expected_paths:
        segments = parse_document(doc_path)
        assert segments, f"文档回读为空：{doc_path.name}"
        full_text = "\n".join(seg.text for seg in segments)
        assert full_text.strip(), f"文档回读文本为空：{doc_path.name}"
        assert "\ufffd" not in full_text, f"文档包含乱码替换符：{doc_path.name}"

        # 严格断言 0 处禁用旧词
        for bad_term in FORBIDDEN_LEGACY_TERMS:
            assert bad_term not in full_text, (
                f"文档 {doc_path.name} 命中禁用旧词：{bad_term!r}"
            )

        if doc_path.suffix.lower() == ".pdf":
            pages = [seg.page for seg in segments]
            assert len(segments) >= 4, f"PDF 预期至少 4 页，实际仅 {len(segments)} 页"
            assert all(isinstance(p, int) and p >= 1 for p in pages), f"PDF 缺失页码：{pages}"
            for prod in PRODUCTS_SPECS:
                assert prod["sku"] in full_text, f"PDF 缺失商品编码：{prod['sku']}"
                assert prod["name"] in full_text, f"PDF 缺失商品名称：{prod['name']}"
            # 断言 PDF 不含任何具体价格数字（如“XXXX元”或“基准单价”）
            assert "基准单价" not in full_text, "PDF 严禁出现基准单价字样"
            price_match = re.search(r"\d[\d,]*(?:\.\d+)?\s*元", full_text)
            assert price_match is None, f"PDF 严禁硬编码商品价格，发现：{price_match.group(0)}"
            print(f"  [PDF 校验通过] {doc_path.name} | 页数={len(segments)} | 字符数={len(full_text)} | 10 SKU 齐全 | 0 价格 | 0 禁用词")
        elif doc_path.suffix.lower() == ".xlsx":
            assert len(segments) == 2, f"Excel 预期 2 个工作表，实际 {len(segments)}"
            assert "阶梯提成比例" in full_text and "各大区季度业绩目标" in full_text
            for r in REGIONS_Q4_TARGETS:
                assert str(r[1]) in full_text, f"Excel 缺失销售大区：{r[1]}"
            print(f"  [XLSX 校验通过] {doc_path.name} | 工作表数={len(segments)} | 字符数={len(full_text)} | 5 大区齐全 | 0 禁用词")
        else:
            print(f"  [{doc_path.suffix.upper().lstrip('.')} 校验通过] {doc_path.name} | 段落数={len(segments)} | 字符数={len(full_text)} | 0 禁用词")


def generate_all_sample_docs() -> list[Path]:
    """清空旧文档并从零生成 V2.0 全部 6 份全格式企业知识库文档，完成后自动回读断言。"""
    removed = _clear_sample_docs_dir()
    print(f"=== 开始推倒重建 V2.0 全格式企业知识库（已清空历史旧文件 {removed} 份） ===")

    generators = [
        (V20_SAMPLE_FILENAMES[0], generate_product_manual_pdf),
        (V20_SAMPLE_FILENAMES[1], generate_procurement_norm_docx),
        (V20_SAMPLE_FILENAMES[2], generate_sales_allocation_norm_docx),
        (V20_SAMPLE_FILENAMES[3], generate_leave_policy_txt),
        (V20_SAMPLE_FILENAMES[4], generate_sales_targets_xlsx),
        (V20_SAMPLE_FILENAMES[5], generate_security_compliance_md),
    ]

    created_paths: list[Path] = []
    for filename, fn in generators:
        target = SAMPLE_DOCS_DIR / filename
        fn(target)
        created_paths.append(target)
        print(f"  [已生成] {target.name}（{target.stat().st_size:,} 字节）")

    _verify_generated_docs(created_paths)
    print(f"\n=== V2.0 全格式企业知识库 6 份纯净文档生成与回读断言全部通过 ===")
    return created_paths


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    generate_all_sample_docs()


if __name__ == "__main__":
    main()
