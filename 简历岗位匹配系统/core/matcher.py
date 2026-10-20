# -*- coding: utf-8 -*-
"""
core/matcher.py —— 规则算法匹配引擎（M4 · 双通道的通道 A）

【职责】
用传统信息检索算法计算「简历 × 岗位」的匹配度，作为双通道评分体系中的
确定性基线通道。

【三项核心算法】
1. 硬性条件检查 —— 学历、专业、经验的门槛判定，结果为通过/不通过
2. TF-IDF 余弦相似度 —— 信息检索领域经典的文本表示方法
3. 技能覆盖率 —— 岗位要求技能被简历覆盖的比例

【为什么要有这条通道（而不是只用 LLM）】
- 确定性：同一输入永远同一输出，可复现、可回归测试
- 硬性条件判断 100% 准确：学历等级映射后精确比对，不存在误判
- 零成本零延迟：不需要网络
- 作为 LLM 通道的对照基准：两条通道的评分可与人工标注做相关性对比

【TF-IDF 原理】
- TF（词频）：某词在当前文本中出现的次数，反映"在这篇文档里有多重要"
- IDF（逆文档频率）：某词在所有文档中越罕见，权重越高
  IDF = log(N / df)，N 为文档总数，df 为包含该词的文档数
- TF-IDF = TF × IDF，刻画"该词对当前文档的代表性"
- 两段文本的相似度用余弦相似度：
  sim = (A·B) / (|A| × |B|)
"""

import os
import sys
import re
import json
import math

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config
from core.database import get_skill_dict, get_edu_level


# ============================================================
# 一、文本预处理
# ============================================================

# 中文停用词表
#
# 【重要修正】
# 早期版本把「熟悉、熟练、掌握、了解、具有、具备、能够、使用、开发、
# 完成、实现、负责、相关、要求」等词全部过滤掉了，
# 导致 TF-IDF 均值只有 3.9 分（几乎为零），规则通道总分被严重压低。
#
# 原因分析：简历是高度浓缩的「技能 + 项目」表达，JD 是「职责描述」，
# 两者用词重叠天然很低。如果再把描述技能状态的高频实义词也过滤掉，
# 可用于计算相似度的词就所剩无几了。
#
# 修正策略：只过滤真正的虚词（助词、连词、代词），
# 保留「熟悉/熟练/掌握/开发/使用」这类实义词——它们承载了能力强度信息。
STOP_WORDS = set([
    # 助词
    '的', '了', '着', '过', '是', '在', '有', '与', '及', '或', '等', '并',
    '而', '但', '也', '就', '都', '还', '很', '更', '最', '被', '把',
    # 连词与介词
    '为', '从', '到', '中', '上', '下', '以', '按', '对', '给', '让', '向',
    # 代词
    '我', '你', '他', '她', '它', '我们', '他们', '这', '那', '这个', '那个',
    # 量词与程度副词
    '一个', '一些', '各种', '多个', '该', '其', '此',
    # 英文虚词
    'a', 'an', 'the', 'and', 'or', 'of', 'to', 'in', 'for', 'is', 'are',
    'on', 'at', 'by', 'with', 'as', 'be',
])


def tokenize(text):
    """
    中文分词 + 过滤停用词。

    用 jieba 的精确模式切分。jieba 对中文简历和 JD 的分词效果良好，
    且完全离线，无需额外模型文件。
    """
    try:
        import jieba
        # 关闭 jieba 的日志输出，避免污染控制台
        jieba.setLogLevel(60)
        words = jieba.lcut(text)
    except ImportError:
        # jieba 不可用时的兜底：按标点与空白切分（效果较差但能跑）
        words = re.split(r'[\s,，。；;、：:（）()【】\[\]/"\'-]+', text)

    result = []
    for w in words:
        w = w.strip()
        if not w or len(w) < 1:
            continue
        if w.lower() in STOP_WORDS:
            continue
        # 过滤纯数字与单个无意义字符
        if w.isdigit():
            continue
        if len(w) == 1 and not ('\u4e00' <= w <= '\u9fa5'):
            continue
        result.append(w.lower())
    return result


def build_tfidf_vectors(texts, skill_dict=None, extra_weight=1.0):
    """
    用 sklearn 构建 TF-IDF 向量矩阵。

    参数:
        texts:        文本列表（第一个是简历，其余是岗位）
        skill_dict:   技能词典，用于给技术术语加权
        extra_weight: 技能词的额外权重倍数

    【为什么要做技能加权】
    纯 TF-IDF 把所有词一视同仁，但「Python」「影刀RPA」这类技术术语
    对"是否匹配"的意义远大于「团队」「负责」这类普通词。
    实现方式：把技术词在文本中重复出现 extra_weight 次，
    等价于给该词的 TF 乘以 extra_weight，从而提高其在向量中的权重。

    实测效果：纯 TF-IDF 的相似度均值仅 3.9 分（几乎为零），
    加权 + 修正停用词后区分度显著改善。
    """
    from sklearn.feature_extraction.text import TfidfVectorizer

    if skill_dict is None:
        skill_dict = get_skill_dict()

    # 收集所有技能词（规范名 + 别名），建立加权词集合
    skill_words = set()
    for canonical, aliases in skill_dict.items():
        skill_words.add(canonical.lower())
        for alias in aliases:
            if alias:
                skill_words.add(alias.lower())

    tokenized = []
    for t in texts:
        words = tokenize(t)
        weighted = []
        for w in words:
            weighted.append(w)
            # 技术词重复加权
            if w in skill_words:
                weighted.extend([w] * int(extra_weight))
        tokenized.append(' '.join(weighted))

    vectorizer = TfidfVectorizer(
        analyzer='word',        # 已分好词，直接按空格切
        ngram_range=(1, 2),     # 支持 1-gram 和 2-gram，捕捉「数据 采集」这类组合
        min_df=1,
        max_features=8000,
        sublinear_tf=True,      # 次线性 TF，抑制高频词的影响
    )
    matrix = vectorizer.fit_transform(tokenized)
    return vectorizer, matrix


def cosine_similarity(vec_a, vec_b):
    """
    计算两个 TF-IDF 向量的余弦相似度。

    用稀疏矩阵运算，避免稠密化带来的内存开销。
    """
    from sklearn.metrics.pairwise import cosine_similarity as sk_cos
    return float(sk_cos(vec_a, vec_b)[0][0])


# ============================================================
# 二、技能归一化
# ============================================================

def normalize_skills(text, skill_dict=None):
    """
    从文本中抽取技能并归一化到规范名。

    这是技能覆盖率计算的基础：简历写「Scrapy 爬虫」、JD 写「数据采集」，
    不归一化就无法判定为同一项技能。

    短别名（长度 ≤2）必须用词边界匹配，否则 "c" 会命中 "c++"。
    """
    if skill_dict is None:
        skill_dict = get_skill_dict()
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
                # 词边界：前后不能紧邻字母/数字/+/#，避免 c 命中 c++
                if re.search(r'(?<![a-z0-9])' + re.escape(a) + r'(?![a-z0-9+#])', lowered):
                    found.add(canonical)
                    break
            else:
                if a in lowered:
                    found.add(canonical)
                    break

    return sorted(found)


# ============================================================
# 三、硬性条件检查
# ============================================================

def check_hard_conditions(resume_edu_level, job_edu_level, resume_major='',
                           job_majors=None, resume_internship=0,
                           job_experience=''):
    """
    硬性条件检查：学历 / 专业 / 经验

    参数的学历字段有两种形态：
      resume_edu_level: 数字等级（0-5），来自 get_edu_level()
      job_edu_level:    文字要求（'大专' / '本科' / '不限'）
    内部统一转成数字等级再比较。

    返回 (是否通过, 检查明细列表)
    明细每项为 (条件名, 是否通过, 说明)
    """
    details = []

    # --- 学历 ---
    # 把岗位的文字要求转成数字等级
    job_level = get_edu_level(job_edu_level) if job_edu_level else 0
    if job_level > 0:
        if resume_edu_level >= job_level:
            details.append(('学历', True,
                            f'简历学历等级 {resume_edu_level} ≥ 岗位要求 {job_edu_level}'))
        else:
            details.append(('学历', False,
                            f'简历学历等级 {resume_edu_level} < 岗位要求 {job_edu_level}'))
    else:
        details.append(('学历', True, '岗位不限学历'))

    # --- 专业 ---
    if job_majors:
        if resume_major and any(m in resume_major or resume_major in m for m in job_majors):
            details.append(('专业', True, f'专业「{resume_major}」与岗位相关'))
        else:
            details.append(('专业', False, f'专业「{resume_major or "未填写"}」不在岗位偏好范围'))
    else:
        details.append(('专业', True, '岗位不限专业'))

    # --- 经验 ---
    exp_result = _check_experience(resume_internship, job_experience)
    details.append(('经验', exp_result[0], exp_result[1]))

    passed = all(d[1] for d in details)
    return passed, details


def _check_experience(resume_months, job_experience):
    """
    经验要求检查（分层口径，D-025）。返回 (是否通过, 说明)。

    【为什么改成分层，而不是统一折算成年限】
    早期实现把岗位经验要求统一折算成实习月数门槛
    （1-3年→12月、3-5年→36月、5-10年→60月），实测导致 28 份测试样本中
    24 份在经验项被判不通过并触发硬性封顶 55 分，档位准确率崩塌。
    根因不是解析能力，而是**测试集构成与岗位经验要求结构性不匹配**：
    简历多为应届，岗位多为社招。

    真实招聘场景里，「应届/入门岗」看的是有没有动手过，
    「社招岗」看的是攒没攒够年限——两者本就该用不同口径。

    分层规则（见 config 中的分层配置与决策 D-025）：
      · 要求 ≤1 年（含"经验不限"/"1年以内"）：有实习即通过；
        无实习视为「在校可接受」，同样通过——**本档永不触发封顶**
      · 要求 1-3 年：实习 ≥3 个月通过，≥6 个月记为「经验充足」，
        <3 个月不通过（触发封顶）
      · 要求 3-5 年 / 5-10 年 / N 年以上：保留严格年限折算。
        当前测试集此类样本的实习月数普遍不足，该档标记为「未验证」

    【返回值语义】
        第一个元素为 True 表示该档不阻断硬性条件（不触发封顶）。
    """
    if not job_experience or job_experience in ('不限', '', '经验不限', '无经验要求'):
        if resume_months > 0:
            return True, f'岗位不限经验，有 {resume_months} 个月实习经历'
        return True, '岗位不限经验，无实习经历亦可接受'

    # --- 入门档：要求上限 ≤1 年（含"1年以内"）---
    m = re.search(r'(\d+)\s*年\s*以内', job_experience)
    if m:
        if resume_months > 0:
            return True, (f'岗位经验要求 {job_experience}，有 {resume_months} 个月实习经历，'
                          f'满足入门档要求')
        return True, (f'岗位经验要求 {job_experience}，无实习经历；'
                      f'按在校/可接受处理，不参与封顶')

    # --- 明确写"应届"的岗位：实习达标即可，无实习视为在校可接受 ---
    if '应届' in job_experience:
        if resume_months >= 1:
            return True, f'有 {resume_months} 个月实习经历，满足应届岗位实操要求'
        return True, '岗位接受应届生，无实习经历按在校可接受处理，不参与封顶'

    # --- 区间档：1-3 年 / 3-5 年 / 5-10 年 ---
    m = re.search(r'(\d+)\s*-\s*(\d+)\s*年', job_experience)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))

        # 1-3 年 → 初级档：实习月数门槛
        if lo <= config.EXPERIENCE_TIER_ENTRY_MAX_YEARS < hi:
            min_m = config.EXPERIENCE_TIER_JUNIOR_MIN_MONTHS
            full_m = config.EXPERIENCE_TIER_JUNIOR_FULL_MONTHS
            if resume_months >= full_m:
                return True, (f'实习 {resume_months} 个月，达到 {lo}-{hi} 年岗位的'
                              f'初级档要求（经验充足，≥{full_m} 个月）')
            if resume_months >= min_m:
                return True, (f'实习 {resume_months} 个月，达到 {lo}-{hi} 年岗位的'
                              f'初级档要求（≥{min_m} 个月）')
            return False, (f'实习 {resume_months} 个月，低于 {lo}-{hi} 年岗位的'
                           f'初级档门槛 {min_m} 个月')

        # 3-5 年 / 5-10 年 → 社招档：保留严格年限折算，标记未验证
        need = lo * 12
        if resume_months >= need:
            return True, f'实习 {resume_months} 个月，满足 {lo} 年经验要求'
        return False, (f'实习 {resume_months} 个月，低于要求的 {lo} 年'
                       f'（社招档口径，测试集未验证）')

    # --- N 年以上 ---
    m = re.search(r'(\d+)\s*年\s*以上', job_experience)
    if m:
        years = int(m.group(1))
        need = years * 12
        if resume_months >= need:
            return True, f'实习 {resume_months} 个月，满足 {years} 年以上要求'
        return False, (f'实习 {resume_months} 个月，低于要求的 {years} 年'
                       f'（社招档口径，测试集未验证）')

    return True, '岗位未明确经验要求'


# ============================================================
# 四、关键词贴合度
# ============================================================

def keyword_coverage(resume_text, job_keywords, job_skills=None):
    """
    岗位业务关键词在简历中的覆盖比例。

    这衡量的是「简历是否体现了岗位的实际工作内容」，
    比单纯的技能匹配更贴近业务相关性。

    【实测修正：加入技能词作为补充匹配】
    早期版本只用 duty_keywords（岗位职责里的业务词，如「数据采集」「部署」）
    匹配简历，结果该维度几乎恒为 0（实测 0.1/25 分），
    导致规则通道的「经历相关度」维度形同虚设。
    原因：这些业务词描述的是「岗位要做什么」，
    而简历写的是「我做过什么」（多为技能与项目名），用词本就不重合。

    修正：把岗位要求的技能名也纳入匹配集合。
    技能词是岗位与简历之间真正的语义桥梁——
    简历里出现「影刀RPA」就能证明涉及「自动化流程」这类工作内容。
    """
    if not job_keywords and not job_skills:
        return 0.0, []

    resume_lower = resume_text.lower()
    keyword_pool = list(job_keywords or [])

    hit = []
    for kw in keyword_pool:
        if kw and kw.lower() in resume_lower:
            hit.append(kw)

    # 技能词单独统计命中率，作为业务关键词覆盖的补充
    skill_hit = []
    if job_skills:
        for sk in job_skills:
            if sk and sk.lower() in resume_lower:
                skill_hit.append(sk)

    # 综合覆盖率：业务关键词与技能词按 4:6 加权
    # （技能词权重更高，因为它是更可靠的语义桥梁）
    kw_part = len(hit) / len(keyword_pool) if keyword_pool else 0
    sk_part = len(skill_hit) / len(job_skills) if job_skills else 0

    if keyword_pool and job_skills:
        coverage = kw_part * 0.4 + sk_part * 0.6
    elif keyword_pool:
        coverage = kw_part
    else:
        coverage = sk_part

    return round(coverage, 4), hit


# ============================================================
# 五、主匹配函数
# ============================================================

def match(resume_text, job_text, job_skills=None, job_keywords=None,
          resume_edu_level=0, job_edu_level='不限', resume_major='',
          job_majors=None, resume_internship=0, job_experience='',
          skill_dict=None, strict_experience=True, hard_cap=55):
    """
    规则算法通道的主函数。

    参数:
        resume_text:      简历纯文本
        job_text:         岗位 JD 全文
        job_skills:       岗位要求的技能列表
        job_keywords:     岗位业务关键词列表
        resume_edu_level: 简历学历等级（数字）
        job_edu_level:    岗位学历要求（文字）
        resume_major:     简历专业
        job_majors:       岗位偏好专业列表
        resume_internship:简历实习月数
        job_experience:   岗位经验要求
        strict_experience: 是否严格执行经验硬门槛
        hard_cap:         硬性条件不通过时的总分封顶值

    【关于 strict_experience】
    经验门槛需要从简历中解析出实习月数，这属于 M2 结构化抽取的职责。
    在 M2 完成前，系统无法准确获知实习时长，若强行用 0 或固定值判断，
    会把大量样本误判为"不通过经验要求"并被封顶（实测封顶 55 分），
    掩盖算法本身的真实表现。
    因此提供这个开关：验证阶段用 False 只做参考，产线上用 True 严格执行。

    返回:
        {
          'score_total': float,        # 规则算法总分 0-100
          'score_hard': 0/1,           # 硬性条件是否通过
          'score_tfidf': float,        # TF-IDF 相似度 0-100
          'score_skill': float,        # 技能覆盖率 0-100
          'score_edu': float,          # 学历符合度 0-1
          'keywords_ratio': float,     # 关键词贴合度 0-1
          'hard_pass': bool,
          'hard_details': [...],
          'matched_skills': [...],
          'missing_skills': [...],
          'hit_keywords': [...],
          'suggestions': str,
        }
    """
    if skill_dict is None:
        skill_dict = get_skill_dict()

    job_skills = job_skills or []
    job_keywords = job_keywords or []

    # --- 1. TF-IDF 相似度（技能加权）---
    try:
        vectorizer, matrix = build_tfidf_vectors(
            [resume_text, job_text], skill_dict,
            extra_weight=config.TFIDF_SKILL_WEIGHT)
        sim = cosine_similarity(matrix[0], matrix[1])
    except Exception:
        sim = 0.0
    score_tfidf = round(max(0.0, min(1.0, sim)) * 100, 2)

    # --- 2. 技能覆盖率 ---
    resume_skills = set(normalize_skills(resume_text, skill_dict))
    job_skill_set = set(job_skills)
    matched = sorted(resume_skills & job_skill_set)
    missing = sorted(job_skill_set - resume_skills)
    if job_skill_set:
        score_skill = round(len(matched) / len(job_skill_set) * 100, 2)
    else:
        score_skill = 0.0

    # --- 3. 关键词贴合度 ---
    kw_ratio, hit_keywords = keyword_coverage(resume_text, job_keywords, job_skills)

    # --- 4. 硬性条件 ---
    if strict_experience:
        hard_pass, hard_details = check_hard_conditions(
            resume_edu_level, job_edu_level, resume_major, job_majors,
            resume_internship, job_experience)
    else:
        # 宽松模式：经验只作参考不参与判定
        hard_pass, hard_details = check_hard_conditions(
            resume_edu_level, job_edu_level, resume_major, job_majors,
            resume_internship, '')
        for i, (nm, ok, desc) in enumerate(hard_details):
            if nm == '经验':
                hard_details[i] = (nm, True, desc + '（参考项，不参与判定）')

    # --- 5. 学历符合度 ---
    if not job_edu_level or job_edu_level == '不限':
        score_edu = 1.0
    elif resume_edu_level >= get_edu_level(job_edu_level):
        score_edu = 1.0
    elif resume_edu_level == get_edu_level(job_edu_level) - 1:
        score_edu = 0.5
    else:
        score_edu = 0.0

    # --- 6. 加权总分 ---
    score_total = (config.WEIGHT_TFIDF * score_tfidf
                   + config.WEIGHT_SKILL * score_skill
                   + config.WEIGHT_EDU * score_edu * 100)

    # 硬性条件不通过时封顶，避免"技能高分但学历不达标"排在前面
    if not hard_pass:
        score_total = min(score_total, hard_cap)

    score_total = round(score_total, 2)

    # --- 7. 改进建议 ---
    suggestions = _build_suggestions(matched, missing, hard_details, hit_keywords,
                                     job_keywords)

    return {
        'score_total': score_total,
        'score_hard': 1 if hard_pass else 0,
        'score_tfidf': score_tfidf,
        'score_skill': score_skill,
        'score_edu': score_edu,
        'keywords_ratio': round(kw_ratio, 4),
        'hard_pass': hard_pass,
        'hard_details': hard_details,
        'matched_skills': matched,
        'missing_skills': missing,
        'hit_keywords': hit_keywords,
        'suggestions': suggestions,
    }


def _build_suggestions(matched, missing, hard_details, hit_keywords, job_keywords):
    """根据检查结果生成改进建议。"""
    parts = []

    # 硬性条件未通过优先提示
    for name, ok, desc in hard_details:
        if not ok:
            parts.append(f'未通过{name}要求：{desc}')

    if missing:
        parts.append(f'缺失岗位要求的技能：{"、".join(missing[:6])}')

    missing_keywords = [k for k in job_keywords if k not in hit_keywords]
    if missing_keywords:
        parts.append(f'简历未体现的业务关键词：{"、".join(missing_keywords[:5])}')

    if matched:
        parts.append(f'已具备：{"、".join(matched[:6])}')

    if not parts:
        parts.append('简历与岗位要求高度吻合，建议重点打磨项目成果描述。')

    return '；'.join(parts) + '。'


# ============================================================
# 六、批量匹配（多岗位）
# ============================================================

def match_batch(resume_text, jobs, resume_info=None, skill_dict=None):
    """
    对多个岗位计算规则算法匹配度。

    jobs: 岗位字典列表，每项需含 'id', 'text', 'skills', 'keywords',
          'education', 'experience', 'majors'
    resume_info: 简历的结构化信息
        {'edu_level': int, 'major': str, 'internship_months': int}

    返回 {job_id: match_result}
    """
    if skill_dict is None:
        skill_dict = get_skill_dict()
    resume_info = resume_info or {}

    results = {}
    for job in jobs:
        try:
            results[job['id']] = match(
                resume_text,
                job.get('text', ''),
                job_skills=job.get('skills') or [],
                job_keywords=job.get('keywords') or [],
                resume_edu_level=resume_info.get('edu_level', 0),
                job_edu_level=job.get('education', '不限'),
                resume_major=resume_info.get('major', ''),
                job_majors=job.get('majors'),
                resume_internship=resume_info.get('internship_months', 0),
                job_experience=job.get('experience', ''),
                skill_dict=skill_dict,
            )
        except Exception as e:
            results[job['id']] = {
                'score_total': 0, 'score_hard': 0, 'score_tfidf': 0,
                'score_skill': 0, 'score_edu': 0, 'keywords_ratio': 0,
                'hard_pass': False, 'hard_details': [],
                'matched_skills': [], 'missing_skills': [], 'hit_keywords': [],
                'suggestions': f'匹配计算出错：{type(e).__name__}',
            }
    return results


# ============================================================
# 独立测试入口
# ============================================================

if __name__ == '__main__':
    import warnings
    warnings.filterwarnings('ignore')
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    from core.parser import parse_resume
    from core.job_analyzer import analyze_jd_file

    job_file = 'jobs/JD-影刀RPA自动化搭建工程师（电商）.txt'
    resume_file = 'resumes/高-周世杰-RPA电商目标岗位匹配.pdf'

    job_text = open(job_file, encoding='utf-8').read()
    profile = analyze_jd_file(job_file)
    rr = parse_resume(resume_file)

    r = match(
        rr['raw_text'], job_text,
        job_skills=profile['effective_core'],
        job_keywords=profile['duty_keywords'],
        resume_edu_level=get_edu_level(rr['education']['education']),
        job_edu_level=profile['education'],
        resume_major=rr['education']['major'],
        resume_internship=6,
        job_experience=profile['experience'],
    )

    print('=' * 62)
    print('  规则算法匹配引擎自测')
    print('=' * 62)
    print(f"  综合得分  : {r['score_total']}")
    print(f"  TF-IDF    : {r['score_tfidf']}")
    print(f"  技能覆盖  : {r['score_skill']}")
    print(f"  学历符合  : {r['score_edu']}")
    print(f"  关键词贴合: {r['keywords_ratio']}")
    print(f"  硬性条件  : {'通过' if r['hard_pass'] else '不通过'}")
    for name, ok, desc in r['hard_details']:
        print(f"    - {name}: {'✓' if ok else '✗'} {desc}")
    print(f"  命中技能  : {r['matched_skills']}")
    print(f"  缺失技能  : {r['missing_skills']}")
    print(f"  命中关键词: {r['hit_keywords']}")
    print(f"  建议      : {r['suggestions']}")
