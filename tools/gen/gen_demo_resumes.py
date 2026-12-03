# -*- coding: utf-8 -*-
"""生成 9 份 demo 简历（2 高 / 3 中 / 4 低匹配度），同时输出 Markdown 与 PDF。

用法：python tools/gen_demo_resumes.py
输出：data/resumes/*.md 与 data/resumes/*.pdf
"""
import os

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
OUT_DIR = os.path.join(ROOT, "data", "resumes")
FONT_DIR = r"C:\Windows\Fonts"

# ---------- 注册中文字体 ----------
pdfmetrics.registerFont(TTFont("SimHei", os.path.join(FONT_DIR, "simhei.ttf")))
try:
    pdfmetrics.registerFont(TTFont("SimSun", os.path.join(FONT_DIR, "simsun.ttc"), subfontIndex=0))
except Exception:
    pdfmetrics.registerFont(TTFont("SimSun", os.path.join(FONT_DIR, "simhei.ttf")))

# ---------- 简历数据 ----------
DATA = [
    {
        "base": "高-陈嘉铭-游戏客户端开发",
        "name": "陈嘉铭", "position": "游戏客户端开发工程师（实习）",
        "phone": "188-2041-3321", "email": "chenjiaming2026@example.com",
        "education": "华南XX大学  计算机科学与技术  本科  2022.09 - 2026.06",
        "skills": [
            "熟练掌握 C/C++，有扎实的数据结构与算法、操作系统、计算机网络基础",
            "熟悉计算机图形学，掌握 DirectX、OpenGL、Vulkan 等图形 API",
            "熟练使用 Unity3D，了解 UE4（Unreal Engine），有完整游戏项目经验",
            "熟练使用 Git 进行版本管理，熟悉 Linux 基本操作",
        ],
        "projects": [
            ("3D 跑酷游戏《极速回廊》（毕业设计） 2025.03 - 2026.05",
             "基于 Unity3D 开发，独立完成场景搭建、角色控制、碰撞检测与关卡系统；使用对象池优化，内存占用降低 40%。"),
            ("软件渲染器 MiniRenderer  2024.09 - 2025.01",
             "使用 C++ 与 OpenGL 实现 Phong 光照、纹理映射与相机系统，加深对渲染管线的理解。"),
            ("UE4 场景 Demo  2025.06 - 2025.09",
             "在 UE4 中搭建开放场景并编写蓝图逻辑，完成交互机关与粒子特效。"),
        ],
        "awards": ["2025 年全国大学生计算机设计大赛省级二等奖"],
        "self": "热爱游戏开发，关注渲染与性能优化，能快速上手新引擎。",
    },
    {
        "base": "高-刘子轩-RPA开发工程师",
        "name": "刘子轩", "position": "RPA 开发工程师（实习）",
        "phone": "135-6077-8834", "email": "liuzixuan2026@example.com",
        "education": "广州XX职业技术学院  软件技术  大专  2023.09 - 2026.06",
        "skills": [
            "熟练掌握 Python，能独立完成办公自动化、接口对接与爬虫开发",
            "熟练使用影刀 RPA、uibot，可独立搭建机器人流程自动化",
            "熟悉 MySQL、SQL 查询与 Excel 数据处理",
            "了解 Flask、requests，熟悉接口测试与调试",
        ],
        "projects": [
            ("报销流程自动化机器人（企业实习） 2025.11 - 2026.04",
             "使用影刀 RPA 自动抓取报销单据、识别票据信息并写入财务系统，单笔处理时间从 15 分钟降至 3 分钟，覆盖公司 80% 报销场景。"),
            ("电商商品数据采集  2025.06 - 2025.09",
             "使用 Python + requests 编写爬虫采集竞品价格，清洗后写入 MySQL，支撑周报分析。"),
            ("Excel 对账脚本  2025.03 - 2025.05",
             "使用 pandas 自动对账并标记差异项，替代手工操作。"),
        ],
        "awards": ["影刀 RPA 认证工程师证书"],
        "self": "动手能力强，有真实业务场景落地经验，注重流程细节与稳定性。",
    },
    {
        "base": "中-周雨桐-Cocos游戏开发",
        "name": "周雨桐", "position": "Cocos 游戏开发工程师（实习）",
        "phone": "136-9812-7745", "email": "zhouyutong2026@example.com",
        "education": "广州XX学院  数字媒体技术  大专  2023.09 - 2026.06",
        "skills": [
            "熟练使用 JavaScript、TypeScript，掌握 HTML/CSS",
            "熟悉 Cocos Creator 2D 游戏开发，能独立完成玩法逻辑",
            "了解 Vue、Git，会基础动画与 UI 适配",
        ],
        "projects": [
            ("2D 消除小游戏《果果消》（课程设计） 2025.04 - 2025.07",
             "使用 Cocos Creator + TypeScript 实现三消核心玩法、计分与关卡系统，完成 UI 界面与音效接入。"),
            ("学院官网前端页面  2024.10 - 2025.01",
             "使用 HTML/CSS/JavaScript 完成响应式页面与轮播交互。"),
        ],
        "awards": [],
        "self": "对休闲游戏有浓厚兴趣，业余时间常研究小游戏玩法与商业化案例，希望进入游戏行业深耕。",
    },
    {
        "base": "中-林晓峰-数据分析仓储运营",
        "name": "林晓峰", "position": "数据分析师（实习）",
        "phone": "189-3350-2268", "email": "linxiaofeng2026@example.com",
        "education": "中南XX大学  信息管理与信息系统  本科  2022.09 - 2026.06",
        "skills": [
            "熟练使用 Python，掌握 pandas、numpy 进行数据清洗与统计分析",
            "熟悉 SQL、MySQL，能完成复杂联表查询与报表统计",
            "掌握回归分析、K-means 聚类等常用算法，会用 sklearn",
            "熟练使用 Excel、ECharts 制作数据看板与可视化报表",
        ],
        "projects": [
            ("高校图书馆借阅数据分析  2025.03 - 2025.06",
             "清洗 8 万条借阅记录，用 K-means 聚类划分读者群体，输出阅读偏好报告。"),
            ("学生会活动运营看板  2024.09 - 2024.12",
             "使用 ECharts 搭建活动报名、参与度实时看板，支撑运营决策。"),
            ("回归分析课程实验  2025.09 - 2025.12",
             "基于 sklearn 完成销量预测回归模型，评估 R方 与误差指标。"),
        ],
        "awards": ["校级数据分析竞赛三等奖"],
        "self": "数据基础扎实，习惯用数据驱动决策；了解仓储物流行业，愿意从基层数据岗位做起。",
    },
    {
        "base": "中-苏婉婷-飞书RPA开发助理",
        "name": "苏婉婷", "position": "飞书 / RPA 开发助理",
        "phone": "150-1189-6630", "email": "suwanting2026@example.com",
        "education": "广州XX职业技术学院  电子商务  大专  2023.09 - 2026.06",
        "skills": [
            "熟练使用 Excel，掌握 VLOOKUP、数据透视表，会用 pandas 处理数据",
            "熟悉飞书（多维表格、审批流、知识库），搭建过部门协作空间",
            "了解 Python 基础语法，能写简单脚本处理重复任务",
            "熟悉办公流程梳理，会用流程图表达业务痛点",
        ],
        "projects": [
            ("部门运营台账自动化  2025.02 - 2025.06",
             "使用飞书多维表格搭建订单登记与状态跟踪台账，配置自动化提醒，减少人工登记工作量。"),
            ("Excel 库存盘点脚本  2024.11 - 2025.01",
             "使用 Python + pandas 汇总多门店库存并标记缺货项。"),
            ("电商客服数据周报（实习） 2024.06 - 2024.09",
             "用 Excel 整理客服数据并输出周报，熟悉业务数据口径。"),
        ],
        "awards": [],
        "self": "业务理解快、文档习惯好，正在系统学习 RPA 自动化，愿意从助理岗位踏实做起。",
    },
    {
        "base": "低-黄志强-Java后端投游戏客户端",
        "name": "黄志强", "position": "后端开发工程师（实习）",
        "phone": "137-6644-9081", "email": "huangzhiqiang2026@example.com",
        "education": "长沙XX大学  软件工程  本科  2022.09 - 2026.06",
        "skills": [
            "熟练掌握 Java，熟悉 Spring Boot、Spring Cloud、MyBatis 框架",
            "熟悉 MySQL、Redis，掌握 SQL 优化与缓存设计",
            "了解 Vue、HTML/CSS，会写简单前端页面",
            "熟练使用 Git、Maven，了解 Docker 部署",
        ],
        "projects": [
            ("校园二手交易平台（毕业设计） 2025.03 - 2026.05",
             "基于 Spring Boot + MyBatis + MySQL 实现商品发布、订单与支付流程，使用 Redis 做热点缓存。"),
            ("图书管理系统  2024.09 - 2024.12",
             "Java 控制台 + MySQL 实现图书借阅与库存管理。"),
        ],
        "awards": [],
        "self": "后端基础扎实，习惯编写规范代码与接口文档。",
    },
    {
        "base": "低-吴美玲-财务行政投RPA",
        "name": "吴美玲", "position": "财务助理",
        "phone": "139-2210-4478", "email": "wumeiling2026@example.com",
        "education": "广州XX职业技术学院  会计  大专  2023.09 - 2026.06",
        "skills": [
            "熟练使用 Excel、财务软件，掌握常用函数与数据透视表",
            "熟悉发票、报销、台账等财务业务流程",
            "熟练使用办公软件，能制作规范文档与表格",
        ],
        "projects": [
            ("财务部实习  2025.06 - 2025.09",
             "负责发票整理、费用报销单据审核与台账录入。"),
            ("社团活动经费管理  2024.09 - 2025.01",
             "用 Excel 管理活动预算与支出明细。"),
        ],
        "awards": [],
        "self": "做事细心、责任心强，对重复性工作有强烈的优化意愿，正在学习办公自动化技能。",
    },
    {
        "base": "低-郑凯-前端投数据分析广告",
        "name": "郑凯", "position": "Web 前端开发工程师（实习）",
        "phone": "158-7745-3390", "email": "zhengkai2026@example.com",
        "education": "武汉XX学院  数字媒体技术  本科  2022.09 - 2026.06",
        "skills": [
            "熟练使用 HTML/CSS、JavaScript（ES6），掌握 Vue、React 框架",
            "熟悉 Bootstrap、微信小程序开发，会用 Webpack、Vite 构建",
            "了解 Node.js、Git",
        ],
        "projects": [
            ("电商官网与营销落地页  2025.02 - 2025.06",
             "使用 Vue + Vite 完成多端适配页面与埋点接入。"),
            ("校园二手小程序  2024.09 - 2024.12",
             "微信小程序 + 云开发实现商品发布与聊天。"),
            ("数据大屏展示页  2025.07 - 2025.10",
             "基于 ECharts 制作大屏展示页面（前端渲染示例数据）。"),
        ],
        "awards": ["2025 年学院网页设计大赛一等奖"],
        "self": "前端经验丰富，视觉还原度高；对数据分析和广告投放行业感兴趣，愿意转型学习。",
    },
    {
        "base": "低-何俊杰-应届生投飞书RPA",
        "name": "何俊杰", "position": "飞书 / RPA 开发助理（实习）",
        "phone": "186-9023-5561", "email": "hejunjie2026@example.com",
        "education": "广州XX职业技术学院  软件技术  大专  2023.09 - 2026.06",
        "skills": [
            "了解 Java 基础与面向对象编程",
            "了解 HTML/CSS，会写简单网页",
            "了解 MySQL 基础增删改查",
            "正在自学 Python 与办公自动化",
        ],
        "projects": [
            ("图书管理系统（课程设计） 2025.03 - 2025.06",
             "Java + MySQL 实现图书信息管理控制台程序。"),
        ],
        "awards": [],
        "self": "学习态度端正、适应力强，希望通过实习快速积累项目经验。",
    },
]

# ---------- 样式 ----------
def build_styles():
    s = {}
    s["name"] = ParagraphStyle("name", fontName="SimHei", fontSize=20, leading=26,
                               textColor=colors.HexColor("#1F3B5F"))
    s["contact"] = ParagraphStyle("contact", fontName="SimSun", fontSize=10.5,
                                  leading=16, textColor=colors.HexColor("#555555"))
    s["section"] = ParagraphStyle("section", fontName="SimHei", fontSize=13, leading=18,
                                  textColor=colors.HexColor("#1F3B5F"), spaceBefore=10, spaceAfter=2)
    s["body"] = ParagraphStyle("body", fontName="SimSun", fontSize=10.5, leading=16,
                               spaceBefore=1, spaceAfter=1)
    s["bullet"] = ParagraphStyle("bullet", fontName="SimSun", fontSize=10.5, leading=16,
                                 leftIndent=14, spaceBefore=1, spaceAfter=1)
    s["proj"] = ParagraphStyle("proj", fontName="SimHei", fontSize=10.5, leading=16,
                               leftIndent=14, spaceBefore=3, spaceAfter=1)
    return s


def esc(text):
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def build_story(rec, st):
    story = []
    story.append(Paragraph(esc(rec["name"]), st["name"]))
    story.append(Paragraph(
        "求职意向：%s&nbsp;&nbsp;电话：%s&nbsp;&nbsp;邮箱：%s"
        % (esc(rec["position"]), esc(rec["phone"]), esc(rec["email"])), st["contact"]))
    story.append(Spacer(1, 2))
    story.append(HRFlowable(width="100%", thickness=1, color=colors.HexColor("#1F3B5F")))

    def section(title):
        story.append(Paragraph(esc(title), st["section"]))
        story.append(HRFlowable(width="100%", thickness=0.5,
                                color=colors.HexColor("#B8C6D9")))

    section("教育背景")
    story.append(Paragraph("·&nbsp;&nbsp;" + esc(rec["education"]), st["bullet"]))

    section("专业技能")
    for item in rec["skills"]:
        story.append(Paragraph("·&nbsp;&nbsp;" + esc(item), st["bullet"]))

    section("项目经历")
    for title, desc in rec["projects"]:
        story.append(Paragraph(esc(title), st["proj"]))
        story.append(Paragraph(esc(desc), st["bullet"]))

    if rec["awards"]:
        section("获奖情况")
        for item in rec["awards"]:
            story.append(Paragraph("·&nbsp;&nbsp;" + esc(item), st["bullet"]))

    section("自我评价")
    story.append(Paragraph("·&nbsp;&nbsp;" + esc(rec["self"]), st["bullet"]))
    return story


def write_md(rec):
    lines = ["# %s" % rec["name"], "",
             "求职意向：%s   电话：%s   邮箱：%s" % (rec["position"], rec["phone"], rec["email"]),
             "", "## 教育背景", "- %s" % rec["education"], "",
             "## 专业技能"]
    lines += ["- %s" % s for s in rec["skills"]]
    lines += ["", "## 项目经历"]
    for t, d in rec["projects"]:
        lines += ["- **%s**" % t, "  %s" % d]
    if rec["awards"]:
        lines += ["", "## 获奖情况"]
        lines += ["- %s" % a for a in rec["awards"]]
    lines += ["", "## 自我评价", "- %s" % rec["self"], ""]
    path = os.path.join(OUT_DIR, rec["base"] + ".md")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def write_pdf(rec):
    st = build_styles()
    path = os.path.join(OUT_DIR, rec["base"] + ".pdf")
    doc = SimpleDocTemplate(path, pagesize=A4,
                            leftMargin=22 * mm, rightMargin=22 * mm,
                            topMargin=18 * mm, bottomMargin=16 * mm,
                            title=rec["name"] + " 简历", author="毕业设计 demo 数据")
    doc.build(build_story(rec, st))


def main():
    os.makedirs(OUT_DIR, exist_ok=True)
    for rec in DATA:
        write_md(rec)
        write_pdf(rec)
        print("已生成:", rec["base"])


if __name__ == "__main__":
    main()
