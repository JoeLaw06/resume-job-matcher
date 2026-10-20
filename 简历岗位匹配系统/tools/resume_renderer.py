# -*- coding: utf-8 -*-
"""
tools/resume_renderer.py —— 简历渲染核心（PDF + Markdown）

【职责】
把结构化的简历数据渲染成 PDF 与 Markdown 两个版本。
排版风格完全沿用 tools/gen_demo_resumes.py：

  - 字体：黑体 SimHei（姓名、章节标题、项目标题）+ 宋体 SimSun（正文）
  - 配色：深蓝 #1F3B5F（姓名、章节标题、主分隔线）
          浅蓝 #B8C6D9（章节内的细分隔线）
          灰色 #555555（联系方式行）
  - 页面：A4，页边距 上18 / 下16 / 左22 / 右22 mm
  - 字号：姓名 20pt / 章节标题 13pt / 正文 10.5pt
  - 结构：姓名 → 求职意向行 → 主分隔线 → 各章节
          （每章节标题下带一条细分隔线）
  - 列表：技能与经历用「·」+ 14pt 缩进；项目标题用黑体

【为什么单独拆一个模块】
生成逻辑与渲染逻辑分离后，后续想改排版（比如换配色、加页眉）
只需改这一个文件，不用动数据构造部分。
"""

import os

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import HRFlowable, Paragraph, SimpleDocTemplate, Spacer

FONT_DIR = r'C:\Windows\Fonts'

# 配色常量
COLOR_MAIN = '#1F3B5F'      # 深蓝：姓名、章节标题
COLOR_SUB = '#B8C6D9'       # 浅蓝：章节内细分隔线
COLOR_CONTACT = '#555555'   # 灰色：联系方式


def register_fonts():
    """注册中文字体。系统需有 simhei.ttf（Windows 自带黑体）。"""
    pdfmetrics.registerFont(TTFont('SimHei', os.path.join(FONT_DIR, 'simhei.ttf')))
    try:
        pdfmetrics.registerFont(TTFont('SimSun', os.path.join(FONT_DIR, 'simsun.ttc'),
                                       subfontIndex=0))
    except Exception:
        # simsun.ttc 读取失败时退回黑体，保证不报错
        pdfmetrics.registerFont(TTFont('SimSun', os.path.join(FONT_DIR, 'simhei.ttf')))


def build_styles():
    """构建段落样式集合。"""
    s = {}
    s['name'] = ParagraphStyle('name', fontName='SimHei', fontSize=20, leading=26,
                               textColor=colors.HexColor(COLOR_MAIN))
    s['contact'] = ParagraphStyle('contact', fontName='SimSun', fontSize=10.5, leading=16,
                                  textColor=colors.HexColor(COLOR_CONTACT))
    s['section'] = ParagraphStyle('section', fontName='SimHei', fontSize=13, leading=18,
                                  textColor=colors.HexColor(COLOR_MAIN),
                                  spaceBefore=10, spaceAfter=2)
    s['bullet'] = ParagraphStyle('bullet', fontName='SimSun', fontSize=10.5, leading=16,
                                 leftIndent=14, spaceBefore=1, spaceAfter=1)
    s['proj'] = ParagraphStyle('proj', fontName='SimHei', fontSize=10.5, leading=16,
                               leftIndent=14, spaceBefore=3, spaceAfter=1)
    return s


def esc(text):
    """XML 特殊字符转义。ReportLab 的 Paragraph 用 XML 解析，& < > 必须转义。"""
    return str(text).replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')


def build_story(rec, st):
    """
    把简历数据渲染成 ReportLab 的内容流。

    章节顺序固定为：教育背景 → 专业技能 → 项目经历 →（获奖情况）→（实习经历）→ 自我评价
    """
    story = []

    # 姓名
    story.append(Paragraph(esc(rec['name']), st['name']))

    # 求职意向 + 联系方式
    story.append(Paragraph(
        '求职意向：%s&nbsp;&nbsp;电话：%s&nbsp;&nbsp;邮箱：%s'
        % (esc(rec['position']), esc(rec['phone']), esc(rec['email'])),
        st['contact']))

    story.append(Spacer(1, 2))
    story.append(HRFlowable(width='100%', thickness=1, color=colors.HexColor(COLOR_MAIN)))

    def section(title):
        """输出一个章节：标题 + 细分隔线。"""
        story.append(Paragraph(esc(title), st['section']))
        story.append(HRFlowable(width='100%', thickness=0.5, color=colors.HexColor(COLOR_SUB)))

    # 教育背景
    section('教育背景')
    story.append(Paragraph('·&nbsp;&nbsp;' + esc(rec['education']), st['bullet']))

    # 专业技能
    section('专业技能')
    for item in rec['skills']:
        story.append(Paragraph('·&nbsp;&nbsp;' + esc(item), st['bullet']))

    # 项目经历
    section('项目经历')
    for title, desc in rec['projects']:
        story.append(Paragraph(esc(title), st['proj']))
        story.append(Paragraph(esc(desc), st['bullet']))

    # 获奖情况（可选）
    if rec.get('awards'):
        section('获奖情况')
        for item in rec['awards']:
            story.append(Paragraph('·&nbsp;&nbsp;' + esc(item), st['bullet']))

    # 实习经历（可选）
    if rec.get('internship'):
        section('实习经历')
        for title, desc in rec['internship']:
            story.append(Paragraph(esc(title), st['proj']))
            story.append(Paragraph(esc(desc), st['bullet']))

    # 自我评价
    section('自我评价')
    story.append(Paragraph('·&nbsp;&nbsp;' + esc(rec['self']), st['bullet']))

    return story


def write_pdf(rec, out_dir):
    """输出 PDF，返回文件路径。"""
    st = build_styles()
    path = os.path.join(out_dir, rec['base'] + '.pdf')
    doc = SimpleDocTemplate(
        path, pagesize=A4,
        leftMargin=22 * mm, rightMargin=22 * mm,
        topMargin=18 * mm, bottomMargin=16 * mm,
        title=rec['name'] + ' 简历',
        author='毕业设计演示数据')
    doc.build(build_story(rec, st))
    return path


def write_md(rec, out_dir):
    """输出 Markdown，返回文件路径。"""
    lines = ['# %s' % rec['name'], '',
             '求职意向：%s   电话：%s   邮箱：%s'
             % (rec['position'], rec['phone'], rec['email']),
             '', '## 教育背景', '- %s' % rec['education'], '', '## 专业技能']
    lines += ['- %s' % s for s in rec['skills']]
    lines += ['', '## 项目经历']
    for t, d in rec['projects']:
        lines += ['- **%s**' % t, '  %s' % d]
    if rec.get('awards'):
        lines += ['', '## 获奖情况']
        lines += ['- %s' % a for a in rec['awards']]
    if rec.get('internship'):
        lines += ['', '## 实习经历']
        for t, d in rec['internship']:
            lines += ['- **%s**' % t, '  %s' % d]
    lines += ['', '## 自我评价', '- %s' % rec['self'], '']

    path = os.path.join(out_dir, rec['base'] + '.md')
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(lines))
    return path
