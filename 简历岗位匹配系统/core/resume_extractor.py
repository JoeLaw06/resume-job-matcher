# -*- coding: utf-8 -*-
"""
core/resume_extractor.py —— 简历结构化抽取模块（M2）

【职责】
把 core/parser.py 切分出来的简历段落，抽取成「可直接落库、可直接参与计算」的
结构化字段。这是对 D-004（结构化字段在数据源头拆分并落库）的落地实现。

【为什么必须有这个模块】
D-004 之后，一个核心诉求是「禁止下游猜索引解析字符串」。但 parser.py 输出的
段落仍然是自然语言文本，比如：

    ·  广东轻工职业技术学院 电子商务 大专 2023.09 - 2026.06

下游（matcher / database / validate_scoring）要拿到「实习月数」这个数值，
就必须有人把这段话读成 3 个月。本模块就是那个「读的人」。

【抽取的四类字段】
1. 教育背景 —— 学校 / 专业 / 学历 / 起止时间（D-004 要求四字段在源头拆开）
2. 实习经历 —— 起止时间 → 换算成月数（供 matcher 的 resume_internship 使用）
3. 项目经历 —— 项目名称 + 起止时间 + 描述（供报告页展示与后续分析）
4. 专业技能 —— 技能条目原文 + 归一化后的规范技能名（复用 D-003 的技能词典）

【核心算法：时间段 → 月数】
日期区间统一转成「绝对月序号」再相减：

    绝对月序号 = 年 × 12 + (月 - 1)

这样「2025.06 - 2025.08」= 3 个月，「2025.11 - 2026.04」= 6 个月，
跨年、跨月都不需要特殊处理。

【月数是「闭区间」还是「开区间」？—— 本模块的明确取舍】
闭区间，即 2025.06 - 2025.08 记 3 个月。
理由：招聘场景下「2025年6月至8月」的自然含义就是这三个月都在岗；
若按开区间算成 2 个月，恰好 2 个月的实习会算成 1 个月，
与 HR 的口径不符。已在下方 INCLUSIVE_MONTHS 常量中显式标出。

【为什么不用大模型来抽这些字段】
1. 硬约束「规则算法零模型依赖」——抽取结果必须离线可用、断网可用
2. 这些字段的书写格式在测试集里高度规整（29 份简历 100% 覆盖），
   规则方法的准确率可以做到 100%，用大模型反而引入了不确定性
3. 答辩现场需要可复现：同一份简历跑两次必须得到同一个结果

【与 parser.py 的关系】
parser.py 负责「文本 → 段落」（M1），本模块负责「段落 → 结构化字段」（M2）。
两者职责单一，互不依赖对方的实现细节：本模块只消费
「{段落名: 段落文本}」这个字典，与它怎么来的无关。
"""

import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.database import get_skill_dict


# ============================================================
# 一、词表与常量
# ============================================================

# 学历关键词 → 数字等级
#
# 【为什么这里要自己维护一份，而不用 config.EDU_LEVELS】
# config.EDU_LEVELS 是给「已经抽出来的学历文本」做查表的，
# 里面含 '大学'、'学士' 这类容易误伤的词（见下方 SCHOOL_SUFFIXES 的说明）。
# 本模块面对的是「整行教育信息」，需要先切分再查表，
# 所以这里单独定义「切分用的学历词表」，切出干净的学历词后再走
# get_edu_level()，避免下游拿整行去查表。
EDU_KEYWORDS = ['博士', '硕士', '研究生', '本科', '学士', '大专', '专科',
                '中专', '高中', '职高']

# 学校名后缀
#
# 【为什么必须用后缀而不是「包含 XX大学」来判断学校】
# 「中南XX大学 信息管理与信息系统 本科」这一行里，
# 如果用「包含'大学'」判断学校，会把「XX大学」判成学历。
# 所以学校靠「后缀」识别（大学/学院/学校/职院…），
# 学历靠「独立词」识别，两者互不干扰。
SCHOOL_SUFFIXES = ['大学', '学院', '学校', '职院', '研究院', '校区', '分校']

# 实习经历的判定关键词
#
# 【为什么要同时看「段落名」和「标题关键词」】
# 测试集里的实习有三种写法：
#   a) 独立的「实习经历」段落           → 段落名即可判定
#   b) 项目标题里带「实习」二字          → 如「财务部实习 2025.06 - 2025.09」
#   c) 项目标题里带「（企业实习）」      → 如「报销流程自动化机器人（企业实习）」
# 只看 a 会漏掉 b/c（测试集里 3 份简历属于 b/c 型），
# 只看 b/c 会把课程设计误判成实习，所以两条规则都要用。
INTERNSHIP_KEYWORDS = ['实习', '企业实习', '在校实习', '顶岗实习', '见习']

# 毕业年份等时间字段的通用日期正则
# 支持 2025.06 / 2025-06 / 2025/06 / 2025年6月 四种写法
_DATE_PATTERN = r'(?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?'

# 月数是否闭区间（详见文件头说明）
INCLUSIVE_MONTHS = True

# 段落名别名：parser.py 的 SECTION_KEYWORDS 与这里的对应关系
SECTION_EDUCATION = '教育背景'
SECTION_SKILLS = '专业技能'
SECTION_PROJECTS = '项目经历'
SECTION_INTERNSHIP = '实习经历'


# ============================================================
# 二、日期解析
# ============================================================

def parse_date(text):
    """
    从一段文本中解析出第一个日期，返回 (年, 月) 或 None。

    支持的写法：2025.06 / 2025-06 / 2025/06 / 2025年6月 / 2025.6
    """
    if not text:
        return None
    m = re.search(r'((?:19|20)\d{2})\s*[.\-/年]\s*(\d{1,2})\s*月?', text)
    if not m:
        return None
    year = int(m.group(1))
    month = int(m.group(2))
    if not (1 <= month <= 12):
        return None
    return year, month


def parse_date_range(text):
    """
    从一段文本中解析出「起止时间」，返回 (start, end) 或 None。

    start / end 均为 (年, 月) 元组。

    【为什么用「贪婪匹配到第一个日期 + 后面跟连接符 + 第二个日期」】
    简历里同一行可能出现多个数字（如「2025.06 - 2025.08 覆盖 70% 业务场景」），
    只有成对出现的「日期 连接符 日期」才是时间区间。
    """
    if not text:
        return None

    # 连接符：- ~ 至 到 —— PDF 提取后可能是各种形态
    sep = r'\s*[-–—~～至到]+\s*'
    pattern = (r'((?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?)'
               + sep +
               r'((?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?)')

    m = re.search(pattern, text)
    if not m:
        return None

    start = parse_date(m.group(1))
    end = parse_date(m.group(2))
    if not start or not end:
        return None
    if end < start:
        # 起止颠倒（少见但存在，如手误写成 2026.06 - 2023.09），交换
        start, end = end, start
    return start, end


def months_between(start, end):
    """
    计算两个 (年, 月) 之间的月数。

    【闭区间语义】2025.06 - 2025.08 → 3 个月
    跨年同样正确：2025.11 - 2026.04 → 6 个月
    """
    if not start or not end:
        return 0
    start_idx = start[0] * 12 + (start[1] - 1)
    end_idx = end[0] * 12 + (end[1] - 1)
    diff = end_idx - start_idx
    if INCLUSIVE_MONTHS:
        diff += 1
    return max(0, diff)


# ============================================================
# 三、教育背景
# ============================================================

def extract_education_fields(edu_text):
    """
    从「教育背景」段落中抽取学校 / 专业 / 学历 / 起止时间。

    【注意函数名的区别】
    本函数吃的是「教育背景这一段的文本」，
    而 core/parser.py 里的 extract_education(text) 吃的是「整篇简历文本」，
    两者不是同一个东西，名字上刻意区分开，避免误用。

    输入是一整段文本（可能含多行），输出一个字典：
    {
        'school': '广东轻工职业技术学院',
        'major': '电子商务',
        'education': '大专',
        'edu_level': 2,
        'start': (2023, 9),
        'end': (2026, 6),
        'edu_time': '2023.09 - 2026.06',
        'duration_months': 34,
    }

    【解析思路：三步切分，而不是靠固定下标】
    原始行是「学校  专业  学历  起止时间」四段式，但段与段之间的空格数量
    在 PDF 提取后不固定（有时 2 个空格、有时 1 个），靠下标切分极易出错
    （D-004 记录的「学历列显示成专业」就是下标切分导致的）。

    因此改用「按语义定锚点」：
      1. 先用正则把时间区间摘走（时间格式最 distinctive，不会误伤）
      2. 再从剩下的词里找学历（独立词，优先级从高到低）
      3. 最后按学校后缀识别学校，剩下的是专业
    """
    result = {
        'school': '', 'major': '', 'education': '', 'edu_level': 0,
        'start': None, 'end': None, 'edu_time': '',
        'duration_months': 0,
    }
    if not edu_text:
        return result

    lines = [l.strip() for l in edu_text.split('\n') if l.strip()]
    # 第一行通常是段落标题「教育背景」，跳过
    if lines and lines[0].replace(' ', '') in ('教育背景', '教育经历', '教育信息',
                                               '学习经历', '教育情况'):
        lines = lines[1:]
    if not lines:
        return result

    # 优先用含时间区间的行（时间区间最能定位教育信息）
    target = ''
    for line in lines:
        if re.search(_DATE_PATTERN + r'.*' + _DATE_PATTERN, line) \
                or re.search(_DATE_PATTERN, line):
            target = line
            break
    if not target:
        target = lines[0]

    # --- 步骤 1：摘出时间区间 ---
    rest = target
    date_range = parse_date_range(target)
    if date_range:
        result['start'], result['end'] = date_range
        # 把时间区间文本从整行里去掉，避免「2023.09」「2026.06」被当成学校/专业
        rest = re.sub(
            r'((?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?)'
            r'\s*[-–—~～至到]+\s*'
            r'((?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?)',
            ' ', target)
    else:
        # 没有区间，只有单个日期（毕业年份类信息）
        single = parse_date(target)
        if single:
            result['end'] = single

    # 清理项目符号（PDF 提取出来的 '·' 前缀）与 markdown 粗体标记
    rest = re.sub(r'^[\s·•\-\*]+', '', rest)
    rest = rest.replace('**', '').replace('__', '')

    # --- 步骤 2：找学历（独立词，长的优先）---
    tokens = [t for t in re.split(r'[\s　]+', rest) if t]
    edu_idx = -1
    for kw in EDU_KEYWORDS:          # EDU_KEYWORDS 已按「长词优先」排列
        for i, tok in enumerate(tokens):
            if kw in tok:
                edu_idx = i
                result['education'] = kw
                break
        if edu_idx >= 0:
            break

    # --- 步骤 3：找学校（后缀识别），剩下的是专业 ---
    school_idx = -1
    for i, tok in enumerate(tokens):
        if i == edu_idx:
            continue
        if any(tok.endswith(sfx) for sfx in SCHOOL_SUFFIXES):
            school_idx = i
            result['school'] = tok
            break

    if school_idx >= 0:
        # 专业 = 除学校、学历以外的所有词
        major_parts = [t for i, t in enumerate(tokens)
                       if i not in (school_idx, edu_idx)]
        result['major'] = ' '.join(major_parts)
    elif edu_idx >= 0:
        # 没识别出学校：那第一个非学历词当学校（启发式兜底）
        for i, tok in enumerate(tokens):
            if i != edu_idx:
                result['school'] = tok
                break
        rest_tokens = [t for i, t in enumerate(tokens) if i not in (edu_idx,)]
        result['major'] = ' '.join(rest_tokens[1:]) if len(rest_tokens) > 1 else ''
    else:
        # 既没学历也没学校：按「学校 专业」两段切
        if len(tokens) >= 2:
            result['school'] = tokens[0]
            result['major'] = ' '.join(tokens[1:])
        elif tokens:
            result['major'] = tokens[0]

    # 学历 → 数字等级（走数据库的映射，保证与硬性条件检查同一套口径）
    if result['education']:
        from core.database import get_edu_level
        result['edu_level'] = get_edu_level(result['education'])

    # 起止时间的可读形式与时长
    if result['start'] and result['end']:
        result['edu_time'] = (f"{result['start'][0]}.{result['start'][1]:02d} - "
                              f"{result['end'][0]}.{result['end'][1]:02d}")
        result['duration_months'] = months_between(result['start'], result['end'])

    return result


# ============================================================
# 四、经历条目（项目 / 实习）
# ============================================================

def split_entries(section_text):
    """
    把「项目经历 / 实习经历」段落拆成一个个条目。

    返回的每个条目：
    {
        'title': '机器人流程开发实习生',   # 标题（不含时间）
        'desc': '参与机器人流程相关需求分析与方案落地，……',  # 描述
        'start': (2025, 6),
        'end': (2025, 8),
        'months': 3,
        'raw': '机器人流程开发实习生 2025.06 - 2025.08',  # 原始首行
    }

    【条目边界的判定：靠「含时间区间」这一特征】
    PDF 提取出来的文本里，一个条目的首行必然带时间区间
    （「标题 2025.06 - 2025.08」），描述行则没有。
    因此以「本行是否含完整时间区间」作为新条目的分界，
    不含区间的行归入上一个条目的描述。

    这样处理还有个额外好处：PDF 会把长描述折行，
    折行后的续行同样不含时间区间，会被正确地并入描述。
    """
    entries = []
    if not section_text:
        return entries

    lines = [l.strip() for l in section_text.split('\n') if l.strip()]

    current = None
    for line in lines:
        # 段落标题行本身要跳过
        if line.replace(' ', '') in ('项目经历', '项目经验', '实践经历', '主要项目',
                                    '项目案例', '实习经历', '实习经验', '工作经历',
                                    '社会实践', '实习工作', '获奖情况'):
            continue

        date_range = parse_date_range(line)
        if date_range:
            start, end = date_range
            # 标题 = 时间区间之前的部分
            title = re.split(
                r'((?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?)'
                r'\s*[-–—~～至到]+\s*'
                r'((?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?)',
                line)[0]
            title = re.sub(r'^[\s·•\-\*]+', '', title).strip()
            title = title.replace('**', '').replace('__', '').strip()

            current = {
                'title': title,
                'desc': '',
                'start': start,
                'end': end,
                'months': months_between(start, end),
                'raw': line,
            }
            entries.append(current)
        elif current is not None:
            # 描述行（含 PDF 折行产生的续行）
            text = re.sub(r'^[\s·•]+', '', line).replace('**', '').strip()
            if text:
                if current['desc']:
                    current['desc'] += ' ' + text
                else:
                    current['desc'] = text

    return entries


def is_internship_title(title):
    """判断一个条目标题是否代表一段实习经历。"""
    if not title:
        return False
    return any(kw in title for kw in INTERNSHIP_KEYWORDS)


def extract_internship(sections):
    """
    抽取实习经历：起止时间与月数。

    【数据来源有两条，都要采】
    a) 「实习经历」段落里的条目 —— 整段都算实习
    b) 「项目经历」段落里标题含「实习 / 企业实习」的条目 —— 也算实习
       （测试集里 3 份简历是这种写法，见文件头说明）

    【月数怎么算：取各段实习月数的最大值，不是求和】
    求和会把「同一段实习被写了两次」算成两倍
    （例如既在实习段落写了一次，又在项目段落写了一次）。
    取最大值更稳：一个人同期不会同时在两家公司实习，
    真实可用的实习时长就是最长的那一段。
    """
    result = {
        'has_internship': False,
        'total_months': 0,
        'entries': [],
        'start': None,
        'end': None,
        'source': '',
    }

    candidates = []

    # --- 来源 a：实习经历段落 ---
    for entry in split_entries(sections.get(SECTION_INTERNSHIP, '')):
        entry = dict(entry)
        entry['source'] = '实习经历段落'
        candidates.append(entry)

    # --- 来源 b：项目经历段落里带「实习」的条目 ---
    for entry in split_entries(sections.get(SECTION_PROJECTS, '')):
        if is_internship_title(entry['title']):
            entry = dict(entry)
            entry['source'] = '项目经历（标题含实习）'
            candidates.append(entry)

    if not candidates:
        return result

    # 按月数降序：最长的一段就是主要实习经历
    candidates.sort(key=lambda e: e['months'], reverse=True)

    main = candidates[0]
    result['has_internship'] = True
    result['total_months'] = main['months']
    result['start'] = main['start']
    result['end'] = main['end']
    result['source'] = main['source']
    result['entries'] = candidates

    return result


# ============================================================
# 五、技能
# ============================================================

def extract_skills(skill_text, skill_dict=None):
    """
    抽取技能清单。

    返回：
    {
        'raw': ['熟练使用 JavaScript、TypeScript，掌握 HTML/CSS', ...],  # 原文条目
        'normalized': ['JavaScript', 'TypeScript', 'HTML', ...],          # 归一化规范名
    }

    【为什么要「原文 + 规范名」两份】
    原文条目给人看（报告页要展示「你写了哪些技能」），
    规范名给算法用（要和岗位技能清单做集合运算，必须归一化，
    否则「爬虫 / Scrapy / 数据采集」会被当成三个不同的技能）。
    归一化复用 D-003 建立的技能词典，与 matcher.py 用的是同一套规则。
    """
    result = {'raw': [], 'normalized': []}
    if not skill_text:
        return result

    lines = [l.strip() for l in skill_text.split('\n') if l.strip()]
    for line in lines:
        if line.replace(' ', '') in ('专业技能', '技能特长', '个人技能', '专业能力',
                                    '技能清单', '掌握技能', 'IT技能', '技术技能'):
            continue
        text = re.sub(r'^[\s·•\-\*]+', '', line).replace('**', '').strip()
        if text:
            result['raw'].append(text)

    # 归一化：用技能词典匹配整段文本
    if skill_dict is None:
        try:
            skill_dict = get_skill_dict()
        except Exception:
            skill_dict = {}

    if skill_dict and result['raw']:
        joined = '\n'.join(result['raw'])
        found = set()
        lowered = joined.lower()
        for canonical, aliases in skill_dict.items():
            for alias in [canonical] + list(aliases or []):
                if not alias:
                    continue
                a = alias.lower()
                if len(a) <= 2:
                    # 短别名必须用词边界，否则 'c' 会命中 'c++'
                    if re.search(r'(?<![a-z0-9])' + re.escape(a) + r'(?![a-z0-9+#])',
                                 lowered):
                        found.add(canonical)
                        break
                else:
                    if a in lowered:
                        found.add(canonical)
                        break
        result['normalized'] = sorted(found)

    return result


# ============================================================
# 六、对外主接口
# ============================================================

def extract_resume_fields(raw_text, sections=None, skill_dict=None):
    """
    简历结构化抽取的统一入口（M2）。

    参数:
        raw_text:  简历纯文本（用于兜底：段落切分失败时直接从全文里找教育信息）
        sections:  {段落名: 段落文本} 字典，来自 parser.split_sections()
        skill_dict: 技能词典，None 时自动从数据库读取

    返回:
        {
          'education': {
              'school': '广东轻工职业技术学院',
              'major': '电子商务',
              'education': '大专',
              'edu_level': 2,
              'start': (2023, 9), 'end': (2026, 6),
              'edu_time': '2023.09 - 2026.06',
              'duration_months': 34,
          },
          'internship': {
              'has_internship': True,
              'total_months': 3,
              'start': (2025, 6), 'end': (2025, 8),
              'source': '实习经历段落',
              'entries': [ {...}, ... ],
          },
          'projects': [
              {'title': '...', 'desc': '...', 'start': (...), 'end': (...),
               'months': 4, 'raw': '...'},
          ],
          'skills': {'raw': [...], 'normalized': [...]},
        }

    【设计要点：任何一步失败都不能抛异常】
    抽取失败时返回「字段为空但结构完整」的结果，
    上层照样能落库、能跑匹配，只是字段少一些。
    简历解析属于「尽力而为」环节，不能因为一个字段没抽到就整页 500。
    """
    empty_education = {
        'school': '', 'major': '', 'education': '', 'edu_level': 0,
        'start': None, 'end': None, 'edu_time': '', 'duration_months': 0,
    }
    empty_internship = {
        'has_internship': False, 'total_months': 0, 'entries': [],
        'start': None, 'end': None, 'source': '',
    }

    result = {
        'education': dict(empty_education),
        'internship': dict(empty_internship),
        'projects': [],
        'skills': {'raw': [], 'normalized': []},
    }

    try:
        if sections is None:
            from core.parser import split_sections
            sections = split_sections(raw_text or '')

        # --- 教育背景 ---
        edu_text = sections.get(SECTION_EDUCATION, '')
        if edu_text:
            result['education'] = extract_education_fields(edu_text)
        elif raw_text:
            # 兜底：没有「教育背景」段落时，从全文里找含学历词与日期的行
            for line in raw_text.split('\n'):
                if any(kw in line for kw in EDU_KEYWORDS) and re.search(_DATE_PATTERN, line):
                    result['education'] = extract_education_fields(line)
                    break

        # --- 实习经历 ---
        result['internship'] = extract_internship(sections)

        # --- 项目经历 ---
        result['projects'] = split_entries(sections.get(SECTION_PROJECTS, ''))

        # --- 技能 ---
        result['skills'] = extract_skills(sections.get(SECTION_SKILLS, ''), skill_dict)

    except Exception:
        # 结构化抽取失败不阻断主流程：返回空结构
        result['education'] = dict(empty_education)
        result['internship'] = dict(empty_internship)
        result['projects'] = []
        result['skills'] = {'raw': [], 'normalized': []}

    return result


def to_db_fields(fields):
    """
    把抽取结果整理成可直接写进 resumes 表的扁平字典。

    【为什么要单独做这个转换】
    数据库表的列是扁平的（education / major / internship_months / skills / projects），
    而抽取结果是嵌套的。转换逻辑放在这里，
    下游（blueprint / tools）直接取字典即可，不需要各自写一遍转换。
    """
    edu = fields.get('education', {})
    intern = fields.get('internship', {})
    skills = fields.get('skills', {})
    projects = fields.get('projects', [])

    return {
        'education': edu.get('education', ''),
        'major': edu.get('major', ''),
        'graduation_year': str(edu['end'][0]) if edu.get('end') else '',
        'school': edu.get('school', ''),
        'edu_start': f"{edu['start'][0]}.{edu['start'][1]:02d}" if edu.get('start') else '',
        'edu_end': f"{edu['end'][0]}.{edu['end'][1]:02d}" if edu.get('end') else '',
        'internship_months': intern.get('total_months', 0),
        'skills': skills.get('normalized', []),
        'skill_statements': skills.get('raw', []),
        'projects': [{'title': p.get('title', ''),
                      'months': p.get('months', 0),
                      'start': f"{p['start'][0]}.{p['start'][1]:02d}" if p.get('start') else '',
                      'end': f"{p['end'][0]}.{p['end'][1]:02d}" if p.get('end') else ''}
                     for p in projects],
    }


# ============================================================
# 独立测试入口
# ============================================================

if __name__ == '__main__':
    import warnings
    warnings.filterwarnings('ignore')
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    from core.parser import parse_resume

    test_files = [
        'resumes/高-周世杰-RPA电商目标岗位匹配.pdf',   # 有独立实习经历段落
        'resumes/高-刘子轩-RPA开发工程师.pdf',          # 实习写在项目里（企业实习）
        'resumes/低-吴美玲-财务行政投RPA.pdf',          # 实习写在项目里（财务部实习）
        'resumes/中-林晓峰-数据分析仓储运营.pdf',        # 无实习
    ]

    print('=' * 70)
    print('  简历结构化抽取自测（M2）')
    print('=' * 70)

    for path in test_files:
        if not os.path.exists(path):
            print(f'\n[跳过] 文件不存在: {path}')
            continue

        rr = parse_resume(path)
        fields = extract_resume_fields(rr['raw_text'], rr['sections'])

        print(f"\n--- {os.path.basename(path)} ---")
        edu = fields['education']
        print(f"  教育: 学校={edu['school']} | 专业={edu['major']} | "
              f"学历={edu['education']}(等级{edu['edu_level']}) | 时间={edu['edu_time']}")
        intern = fields['internship']
        print(f"  实习: {intern['total_months']} 个月 | 来源={intern['source']} | "
              f"条目数={len(intern['entries'])}")
        for e in intern['entries']:
            print(f"        - {e['title']} | {e['start']}~{e['end']} | {e['months']}个月")
        print(f"  项目: {len(fields['projects'])} 个")
        for p in fields['projects'][:3]:
            print(f"        - {p['title']} | {p['months']}个月")
        print(f"  技能: 原文{len(fields['skills']['raw'])}条 | "
              f"规范名 {fields['skills']['normalized']}")
