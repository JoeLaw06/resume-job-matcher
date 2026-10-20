# -*- coding: utf-8 -*-
"""
core/job_analyzer.py —— 岗位要求结构化分析（M3 增强）

职责：
把 JD 原文解析成「结构化岗位画像」，用于：
1. 生成简历时自动对齐岗位关键词
2. 计算匹配度（技能覆盖率、学历符合度、经验匹配度）

输出的岗位画像字段：
{
  'position': 岗位名,
  'category':  岗位类别,
  'education': 学历要求,
  'experience':经验要求,
  'core_skills':    核心技能（从任职要求中提取，权重高）
  'extra_skills':   加分技能（从加分项中提取，权重低）
  'keywords':       全部关键词（用于简历文本比对）
  'duty_text':      岗位职责正文
  'requirement_text':任职要求正文
}
"""

import re
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.database import get_skill_dict
from core.job_data import _detect_category, _detect_education, _detect_experience

# ============ 章节切分关键词 ============
# JD 常见章节标题。按出现顺序切分文本。
_SECTION_PATTERNS = [
    ('duty', ['岗位职责', '工作内容', '岗位描述', '职位描述', '工作职责', '主要职责']),
    ('requirement', ['任职要求', '岗位要求', '任职资格', '应聘条件', '能力要求', '任职条件']),
    ('bonus', ['加分项', '优先条件', '加分条件', '优先录用', '具备以下条件优先']),
]

# 技能词典（延迟加载）
_SKILL_DICT = {}


def _load_skill_dict():
    global _SKILL_DICT
    if not _SKILL_DICT:
        _SKILL_DICT = get_skill_dict()
    return _SKILL_DICT


def split_sections(text):
    """
    把 JD 文本切分成职责 / 要求 / 加分项三段。

    思路：找到各章节标题首次出现的位置，按位置切片。
    没找到的章节返回空字符串。
    """
    positions = {}   # {类型: 起始位置}

    for kind, keywords in _SECTION_PATTERNS:
        best = None
        for kw in keywords:
            idx = text.find(kw)
            if idx != -1 and (best is None or idx < best):
                best = idx
        if best is not None:
            positions[kind] = best

    if not positions:
        # 没有识别出任何章节标题：整篇当作任职要求处理
        return {'duty': '', 'requirement': text, 'bonus': ''}

    # 按位置排序，依次切片
    ordered = sorted(positions.items(), key=lambda x: x[1])
    result = {'duty': '', 'requirement': '', 'bonus': ''}

    for i, (kind, start) in enumerate(ordered):
        if i + 1 < len(ordered):
            end = ordered[i + 1][1]
        else:
            end = len(text)
        result[kind] = text[start:end]

    return result


def _match_skills(text, short_alias_needs_boundary=True):
    """
    在文本中匹配技能（与 job_data._extract_skills 相同的词边界规则）。

    重复实现而非直接复用，是为了让本模块的匹配规则可以独立调整——
    岗位画像对技能的要求与JD入库时的要求略有不同：
    入库时希望尽量多召回，画像时希望尽量准。
    """
    skill_dict = _load_skill_dict()
    if not skill_dict:
        return []

    lowered = text.lower()
    found = set()

    for canonical, aliases in skill_dict.items():
        for alias in [canonical] + list(aliases):
            if not alias:
                continue
            a = alias.lower()
            if len(a) <= 2:
                if re.search(r'(?<![a-z0-9])' + re.escape(a) + r'(?![a-z0-9+#])', lowered):
                    found.add(canonical)
                    break
            else:
                if a in lowered:
                    found.add(canonical)
                    break

    return sorted(found)


def _extract_duty_keywords(duty_text):
    """
    从岗位职责中提取业务关键词。

    这些词用于计算简历的「关键词贴合度」——
    即简历内容在多大程度上复述了岗位的实际工作内容。

    提取策略：匹配中文技术动宾短语与常见业务词组，
    优先用固定词表（准确率高），补充用高频双字词。
    """
    if not duty_text:
        return []

    # 常见业务动宾词组（准确度高）
    known = [
        '数据采集', '数据清洗', '数据整合', '数据存储', '数据分析', '数据统计',
        '报表统计', '数据看板', '可视化', '监控告警', '指标体系', '模型搭建',
        '流程设计', '流程优化', '流程建模', '需求分析', '需求拆解', '方案设计',
        '系统集成', '系统部署', '版本升级', '技术支持', '故障排查', '操作手册',
        '规范文档', '技术文档', '项目实施', '流程自动化', '自动化脚本',
        '自动化办公', '接口对接', '办公自动化', '业务沟通', '需求拆解',
        '用户培训', '操作培训', '规则设计', '表单流程', '校验规则',
        '游戏玩法', '玩法逻辑', '客户端框架', '模块设计', '逻辑功能',
        '性能优化', '内存优化', '网络优化', '调试发布', '问题攻关',
        'KPI制定', 'PDCA', '作业流程', '标准化制定', '培训赋能', '立项',
        '归因分析', '异常检测', 'LTV', '受众画像', '创意表现', '转化路径',
        '投放复盘', '策略报告', '数据口径', '全链路', '专项支持',
        '考核', '验收', '部署', '配置', '运维', '开发', '测试', '设计',
    ]

    found = []
    for kw in known:
        if kw in duty_text:
            found.append(kw)

    return found


def _normalize_experience(text):
    """把经验文本归一化为标准表述。"""
    if not text:
        return ''
    t = text.strip()
    if '不限' in t:
        return '不限'
    if '应届' in t or '毕业生' in t:
        return '应届'
    # 匹配「N年以内」「N-M年」「N年以上」
    m = re.search(r'(\d+)\s*-\s*(\d+)\s*年', t)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if hi <= 1:
            return '1年以内'
        return f'{lo}-{hi}年'
    m = re.search(r'(\d+)\s*年\s*以内', t)
    if m:
        return '1年以内' if int(m.group(1)) <= 1 else f'{int(m.group(1))}年以内'
    m = re.search(r'(\d+)\s*年\s*以上', t)
    if m:
        return f'{int(m.group(1))}年以上'
    return t


def analyze_jd_file(file_path):
    """
    分析单个 JD 文件，生成结构化岗位画像。
    """
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 岗位名称
    position = ''
    m = re.search(r'岗位名称[:：]\s*(.+)', content)
    if m:
        position = m.group(1).strip()
    else:
        for line in content.split('\n'):
            if line.strip():
                position = line.strip()
                break

    # 【优先】解析图片识别出的头部结构化字段
    # 招聘截图的「学历：」「经验：」在标题区而非正文，
    # 如果只读任职要求正文会误判
    # 例：「高级运维开发」标题写大专、任职条件写"统招本科及以上"，
    #     前者是企业硬性标注（更可信），后者是行业通用描述
    header = {}
    for key in ['学历', '经验', '薪资', '城市']:
        m = re.search(rf'^{key}[:：]\s*(.+)$', content, flags=re.M)
        if m:
            header[key] = m.group(1).strip()

    sections = split_sections(content)
    duty = sections['duty']
    requirement = sections['requirement']
    bonus = sections['bonus']

    # 核心技能：来自任职要求
    core_skills = _match_skills(requirement)
    # 加分技能：来自加分项
    extra_skills = _match_skills(bonus)
    # 职责中提到的技能也纳入，但优先级低于任职要求
    duty_skills = _match_skills(duty)

    all_skills = sorted(set(core_skills) | set(duty_skills) | set(extra_skills))

    # 业务关键词：从岗位职责中提取，用于计算「关键词贴合度」
    # 这些词是岗位职责里的动宾短语和业务名词，
    # 例如「数据采集」「流程设计」「报表统计」等
    duty_keywords = _extract_duty_keywords(duty)

    # 【重要修正：核心技能过少时用职责技能补足】
    # 部分岗位（如「飞书/RPA开发助理」）的任职要求只写了 Python 一项，
    # 核心技能集合过小会导致：
    #   1. 命中 1 个核心技能 = 覆盖率 100%，无法区分高/中/低匹配
    #   2. 匹配算法失真，简历质量差异体现不出来
    # 修正：当核心技能少于 3 项时，把职责技能并入核心集，
    #       使核心集反映岗位的完整技术要求。
    effective_core = list(core_skills)
    if len(effective_core) < 3:
        for s in duty_skills:
            if s not in effective_core:
                effective_core.append(s)
    if len(effective_core) < 3:
        for s in extra_skills:
            if s not in effective_core:
                effective_core.append(s)

    # 【软技能分离】"团队协作""沟通表达"这类属于软素质要求，
    # 几乎任何简历都能声称具备，若计入核心技能会让匹配度失真
    #（命中 2 个软技能 = 40% 覆盖率，虚高）。
    # 修正：把它们归入 soft_skills，核心集只保留可客观验证的技术技能。
    SOFT_SKILLS = {'团队协作', '沟通表达', '逻辑思维', '学习能力', '责任心',
                   '抗压能力', '执行力', '商业敏感度', '领导力'}
    soft = [s for s in effective_core if s in SOFT_SKILLS]
    effective_core = [s for s in effective_core if s not in SOFT_SKILLS]
    core_skills_tech = [s for s in core_skills if s not in SOFT_SKILLS]

    # 学历判定：头部字段优先于正文
    edu = ''
    if header.get('学历'):
        # 头部写「学历不限」时不作为约束
        if '不限' in header['学历']:
            edu = '不限'
        else:
            edu = _detect_education(header['学历'])
    if not edu:
        edu = _detect_education(requirement or content)

    # 经验判定：头部字段优先
    exp = ''
    if header.get('经验'):
        exp = _normalize_experience(header['经验'])
    if not exp or exp == '不限':
        body_exp = _detect_experience(requirement or content)
        # 头部明确写了经验时以头部为准（企业真实标注）
        exp = body_exp if not header.get('经验') else exp

    return {
        'position': position,
        'category': _detect_category(position + ' ' + content[:300]),
        'education': edu,
        'experience': exp,
        'header': header,
        'core_skills': core_skills,
        'core_skills_tech': sorted(core_skills_tech),
        'soft_skills': sorted(soft),
        'effective_core': sorted(effective_core),
        'extra_skills': extra_skills,
        'duty_skills': duty_skills,
        'all_skills': all_skills,
        'keywords': all_skills,
        'duty_keywords': duty_keywords,
        'duty_text': duty,
        'requirement_text': requirement,
        'bonus_text': bonus,
        'raw': content,
    }


def analyze_all(jobs_dir):
    """分析目录下所有 JD 文件。"""
    import glob
    result = {}
    for path in sorted(glob.glob(os.path.join(jobs_dir, '*.txt'))):
        try:
            profile = analyze_jd_file(path)
            result[profile['position']] = profile
        except Exception as e:
            print(f'  [跳过] {os.path.basename(path)}: {e}')
    return result


if __name__ == '__main__':
    import warnings
    warnings.filterwarnings('ignore')

    base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    jobs_dir = os.path.join(base, 'demo_data', 'jobs')

    print(f'分析目录: {jobs_dir}\n')
    profiles = analyze_all(jobs_dir)

    for pos, p in profiles.items():
        print(f'【{pos}】')
        print(f'  类别    : {p["category"]}    学历: {p["education"]}    经验: {p["experience"]}')
        print(f'  核心技能: {", ".join(p["core_skills"])}')
        print(f'  加分技能: {", ".join(p["extra_skills"])}')
        print(f'  职责技能: {", ".join(p["duty_skills"])}')
        print()
