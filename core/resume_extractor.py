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

# 段内小节标题 —— 这些行虽然不是「段落名」，但同样标志着内容分界，
# 必须当作条目边界，不能并进上一个条目的描述里。
#
# 【为什么需要这个列表】
# parser.SECTION_KEYWORDS 只定义了 6 个段落名，
# 简历里还有一批「段内小节」没被纳入，例如「获奖情况」「荣誉奖项」
# 「自我评价」「校园经历」「志愿者经历」等。
# 它们在 PDF 里就夹在「项目经历」段落中间，
# 而 split_entries() 判定条目边界靠的是「本行是否含时间区间」——
# 小节标题行不含日期，会被当成描述行拼进上一个项目的描述，
# 导致项目描述里混入「获奖情况：校级竞赛三等奖」这类无关内容。
#
# 命中这些词的行一律视为「新小节开始」，切断当前条目。
SUB_SECTION_TITLES = [
    '获奖情况', '荣誉奖项', '获奖荣誉', '荣誉', '奖项', '所获荣誉',
    '自我评价', '个人评价', '自我描述', '个人优势', '职业目标',
    '校园经历', '在校经历', '社团经历', '志愿者经历', '学生会',
    '社会实践', '工作经历', '实习工作', '兼职经历', '主要经历',
    '证书', '资格证书', '语言能力', 'Awards', '证书资质',
]


def _is_sub_section_title(line):
    """判断一行是否是段内小节标题（用于切断条目边界）。"""
    if not line:
        return False
    # 去掉项目符号与 markdown 标记后比对
    t = re.sub(r'^[\s·•\-\*#]+', '', line).replace('**', '').replace('__', '').strip()
    t = t.replace(' ', '').replace('：', '').replace(':', '')
    if not t:
        return False
    # 必须是「短行」才可能是标题，避免把正文误判为标题
    if len(t) > 12:
        return False
    return any(t == kw or t.startswith(kw) for kw in SUB_SECTION_TITLES)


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


def merge_month_ranges(ranges):
    """
    把多个「起止月区间」合并成不相交的区间列表，返回合并后的月数。

    【为什么需要合并而不是直接求和或取最大值】
    实习时长有两种典型写法，都不能靠简单求和或取最大值处理：

    1) 同一段实习被写了两遍（一处写「实习经历」段落，一处写进项目经历）
       —— 求和会翻倍高估
    2) 真的有多段实习（暑期实习 + 寒假实习 + 长期实习）
       —— 取最大值会低估（只算最长的那段）

    正确做法是把每个区间摊平成「月份序号集合」再求并集：
      · 重叠的月份只算一次（解决情况 1）
      · 不重叠的月份累加（正确处理情况 2）
    这是集合并集语义，与「累计实习月数」的业务含义一致。

    参数:
        ranges: [(start, end), ...]，start/end 为 (年, 月) 元组

    返回:
        (合并后的月数, 合并后的区间列表)
    """
    valid = [(s, e) for s, e in ranges if s and e]
    if not valid:
        return 0, []

    # 摊平成月序号区间
    # 【闭区间的处理】月序号 idx = 年×12 + (月-1)，
    # 闭区间 [s_idx, e_idx] 的月数就是 e_idx - s_idx + 1。
    # 因此这里**不能**再对 e_idx 加 1——加了会多算一个月。
    # （早期版本在这里 e_idx += 1，后面又用 e - s + 1 求和，导致每个区间多算 1 月）
    spans = []
    for s, e in valid:
        s_idx = s[0] * 12 + (s[1] - 1)
        e_idx = e[0] * 12 + (e[1] - 1)
        if e_idx < s_idx:
            s_idx, e_idx = e_idx, s_idx
        spans.append((s_idx, e_idx))

    # 按起点排序后合并重叠区间
    spans.sort()
    merged = []
    for s_idx, e_idx in spans:
        if merged and s_idx <= merged[-1][1] + 1:
            # 与上一段重叠或相邻（月份序号连续），并入
            merged[-1][1] = max(merged[-1][1], e_idx)
        else:
            merged.append([s_idx, e_idx])

    total = sum(e - s + 1 for s, e in merged)

    # 转回 (年, 月) 形式，便于展示
    # 【注意编码方向】摊平时用的是「年 × 12 + (月 - 1)」，
    # 所以反解必须用同一套公式：
    #     年 = idx // 12        月 = idx % 12 + 1
    # 若这里写成 idx // 12 + 1，年份会整体偏移一年（实测 2025→2026）。
    out_ranges = []
    for s_idx, e_idx in merged:
        out_ranges.append((s_idx // 12, s_idx % 12 + 1,
                           e_idx // 12, e_idx % 12 + 1))

    return total, out_ranges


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

        # 段内小节标题（如「获奖情况」）→ 切断当前条目
        # 否则它会被当成描述行拼进上一个项目的描述里
        if _is_sub_section_title(line):
            current = None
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
            # 注意：这里不能把行首的 '-' 去掉——
            # 描述里可能以「- 数字」形式开头（如「- 提升 30% 效率」），
            # 去掉会改变语义。只去 PDF 提取常见的 '·' '•' 项目符号。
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

    【月数怎么算：各段实习的「月份区间并集」，不是求和也不是取最大值】
    - 求和会把「同一段实习被写了两次」算成两倍
      （例如既在实习段落写了一次，又在项目段落写了一次）。
    - 取最大值会低估「真的有多段实习」的情况
      （例如暑期实习 2 月 + 寒假实习 1 月 + 长期实习 3 月，取最大值只算 3 月）。
    正确做法是月份区间的并集：重叠月份只算一次，不重叠月份累加。
    这与「累计实习月数」的业务含义一致，也与 D-025 的分层门槛口径匹配。

    另外单独给出 longest_months（最长单段的月数），
    供展示与「实习是否达到最低门槛」这类单段判断使用。
    """
    result = {
        'has_internship': False,
        'total_months': 0,
        'longest_months': 0,
        'entries': [],
        'merged_ranges': [],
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

    # 月数区间并集（重叠只算一次，不重叠累加）
    total_months, merged = merge_month_ranges(
        [(e['start'], e['end']) for e in candidates])

    # 最长单段
    longest = max(candidates, key=lambda e: e['months'])

    # 覆盖的起止时间 = 并集区间中最早与最晚
    start = min(e['start'] for e in candidates if e['start'])
    end = max(e['end'] for e in candidates if e['end'])

    # 来源标记：两处都有内容时说明是「双写」
    sources = {e['source'] for e in candidates}
    if len(sources) > 1:
        source = '实习经历段落 + 项目经历'
    else:
        source = candidates[0]['source']

    result['has_internship'] = True
    result['total_months'] = total_months
    result['longest_months'] = longest['months']
    result['entries'] = candidates
    result['merged_ranges'] = merged
    result['start'] = start
    result['end'] = end
    result['source'] = source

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
            # 【为什么这里必须用延迟导入】
            # core/parser.py 的 parse_resume() 会调用本模块来产出结构化字段，
            # 而本模块在需要自行分段时又要调用 parser 的 split_sections()。
            # 若在文件顶层 import，会形成循环导入。
            # 因此这里用函数内延迟导入打破环。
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

    输出的键与 resumes 表的列一一对应，
    由 core/database.py 的 NEW_RESUME_COLUMNS 定义保证不漏字段。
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
        # 实习明细：保留来源与月份区间，便于复算与答辩展示
        'internship_detail': {
            'has_internship': intern.get('has_internship', False),
            'total_months': intern.get('total_months', 0),
            'longest_months': intern.get('longest_months', 0),
            'source': intern.get('source', ''),
            'start': intern.get('start'),
            'end': intern.get('end'),
            'merged_ranges': intern.get('merged_ranges', []),
            'entries': [{'title': e.get('title', ''),
                         'months': e.get('months', 0),
                         'start': e.get('start'), 'end': e.get('end'),
                         'source': e.get('source', '')}
                        for e in intern.get('entries', [])],
        },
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
