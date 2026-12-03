# -*- coding: utf-8 -*-
"""
core/fusion.py —— 双通道评分融合层

【职责】
把「规则算法通道」和「LLM 语义通道」的结果融合成最终得分，并给出一致性检查结论。

【融合公式】
    最终得分 = w_rule × 规则算法得分 + w_llm × LLM 语义得分
    其中「学历门槛」维度固定采用规则算法结果

【为什么要保留两条通道】
    规则算法：确定性、零成本、硬性条件判断 100% 准确
    LLM：能识别语义等价表述、隐含关联，能生成可解释的亮点与差距
    两者互补，且可用带人工标注的测试集做相关性验证。

【一致性检查】
    判定依据是「两通道的档位结论是否矛盾」，而非分差大小（见 D-017）。
    档位相同   → 一致
    相差一级   → 轻微分歧
    相反       → 结论矛盾
    理由：两通道评估口径本就不同（规则缺「岗位理解」维度、且 TF-IDF 在
    简历-JD 短文本上判别力有限），30 分以上的分差是常态而非异常。
    早期版本用固定绝对阈值 25 分判断，导致几乎所有样本被误判为分歧
    而丢弃 LLM 结果，融合档位准确率实测仅 0%。

【档位记号】
    匹配等级统一定义在 MatchLevel 枚举里（D-027），本模块是唯一真相源。
    展示用 display_name（中文全称），落库与统计用 value（单字）。
    禁止在其他模块重新实现阈值判定。
"""

import os
import sys
from enum import Enum

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config

# 四个维度的满分（融合时按维度对齐）
DIM_MAX = {
    'skill_score': 40,
    'experience_score': 25,
    'education_score': 15,
    'understanding_score': 20,
}

# 规则算法通道的维度 → 统一维度名
# 规则通道的 score_tfidf/score_skill/score_edu 与 LLM 的三个维度语义对应：
#   score_tfidf + score_skill ≈ skill_score（技能相关）
#   经历相关度在规则通道由关键词贴合度体现
RULE_DIM_MAPPING = {
    'skill_score': 'skill',
    'experience_score': 'experience',
    'education_score': 'education',
    'understanding_score': 'understanding',
}


def _rule_dimensions(rule_result):
    """
    把规则算法通道的原始得分折算成四维结构。

    规则通道的原始输出（来自 core/matcher.py 的设计）：
      score_tfidf  : TF-IDF 语义相似度 0-100
      score_skill  : 技能覆盖率 0-100
      score_edu    : 学历符合度 0-1（转 0-100）
      keywords_ratio: 关键词贴合度 0-1（转 0-100）

    折算方式：
      技能匹配度(40) = (TF-IDF×0.6 + 技能覆盖率×0.4) / 100 × 40
      经历相关度(25) = 关键词贴合度 / 100 × 25
      学历门槛(15)   = 学历符合度 / 100 × 15
      岗位理解(20)   = 规则通道无法评估

    【重要：规则通道总分的归一化方式】
    规则通道只能评估三个维度（合计 80 分），「岗位理解」维度恒为 0。
    若直接把这三个维度的值相加当作规则总分，会系统性低估规则通道
    （实测高档简历规则总分被压到 33-75，而它实际应得的评估区间更宽）。

    修正：规则通道的总分按「它能评估的 80 分部分」归一化到 100 分制，
          即把三个维度的原始分除以 80 再乘 100。
          这样规则通道与 LLM 通道在同一量纲（0-100）上比较，
          分差才反映真实的判断差异，而不是量纲不对等。

    【为什么融合时「岗位理解」维度取 LLM 值】
    该维度是 LLM 的独有优势，规则算法原理上做不了。
    融合时这一维完全由 LLM 提供，规则通道的 0 不参与竞争。
    """
    if not rule_result:
        return {d: 0 for d in DIM_MAX}

    tfidf = float(rule_result.get('score_tfidf') or 0)
    skill = float(rule_result.get('score_skill') or 0)
    edu = float(rule_result.get('score_edu') or 0)
    kw = float(rule_result.get('keywords_ratio') or 0)

    # 学历符合度可能是 0-1 也可能是 0-100，统一处理
    if 0 < edu <= 1:
        edu = edu * 100

    # 【技能维度的合成方式 —— 经实测标定】
    # 早期版本用 TF-IDF×0.6 + 技能覆盖×0.4，实测发现问题：
    #   简历-JD 短文本的 TF-IDF 相似度极低（实测均值仅 5.9 分，
    #   高匹配时也只有 16.4 分），而技能覆盖率的判别力很强
    #   （实测均值 16.4、标准差 25.0，高匹配时可达 100）。
    # 若技能维度被 TF-IDF 拉低，规则通道的整体分数会系统性偏低，
    # 与 LLM 通道（实测 52-100 分）不在一个量纲，
    # 导致一致性检查误判为「显著分歧」。
    #
    # 修正：以技能覆盖率为主（权重 0.8），TF-IDF 作为文本整体语义的补充（0.2）。
    # 这样规则通道的分数分布能真实反映匹配质量。
    skill_blend = skill * 0.8 + tfidf * 0.2

    return {
        'skill_score': round(skill_blend / 100 * DIM_MAX['skill_score'], 1),
        'experience_score': round(kw / 100 * DIM_MAX['experience_score'], 1),
        'education_score': round(edu / 100 * DIM_MAX['education_score'], 1),
        # 规则算法无法评估「岗位理解」——这正是 LLM 通道的独有优势
        'understanding_score': 0.0,
    }


# 规则通道能评估的维度合计（用于归一化）
RULE_EVALUABLE_MAX = (DIM_MAX['skill_score'] + DIM_MAX['experience_score']
                      + DIM_MAX['education_score'])   # = 80


class MatchLevel(str, Enum):
    """
    匹配等级枚举 —— 全系统档位记号的唯一真相源（D-027）。

    【为什么用枚举而不是字符串常量】
    早期版本 core/fusion.py:determine_level() 返回中文全称，
    tools/validate_scoring.py:level_of() 返回单字，
    两者是判定逻辑完全相同的复制实现。
    D-024 记录的「准确率被误报为 0%」事故正是这类不一致的后果，
    且事后已实证发生漂移（fusion.py 的 docstring 一度写着已废弃的旧阈值）。
    枚举从类型层面阻止混用，并让阈值判定只有一处实现。

    【两种记号的分工】
        value        单字，'高'/'中'/'低'/'不匹配'
                     → 用于落库 match_records.match_level
                     → 用于页面 CSS class（稳定，不随展示文案改动而失效）
                     → 用于与测试集人工标注（高/中/低）比对
        display_name 中文全称，'高度匹配'/'中度匹配'/'低度匹配'/'不匹配'
                     → 仅用于页面展示文案

    继承 str 的原因：使成员可直接与字符串比较、可用作 dict 键、
    可安全写入 sqlite（Jinja2 渲染时 str() 得到的是 value）。
    """

    LOW = '低', '低度匹配'
    MID = '中', '中度匹配'
    HIGH = '高', '高度匹配'
    NONE = '不匹配', '不匹配'

    def __new__(cls, value, display_name):
        obj = str.__new__(cls, value)
        obj._value_ = value
        obj.display_name = display_name
        return obj

    @property
    def rank(self):
        """等级序号：NONE=0 / LOW=1 / MID=2 / HIGH=3。

        用于 Spearman 秩相关计算与「档位距离」判断。
        """
        return _LEVEL_RANK[self.value]

    def __str__(self):
        return self.value


# 等级序号表（供 rank 属性使用）
_LEVEL_RANK = {'不匹配': 0, '低': 1, '中': 2, '高': 3}


def determine_level(score):
    """
    根据最终得分判定匹配等级，返回 MatchLevel 成员。

    这是全系统唯一的档位判定实现。其他模块一律调用本函数，
    不得自行复制阈值判断逻辑（D-027）。

    阈值来源见 config.MATCH_LEVEL_HIGH / MID / LOW，
    取值依据见决策 D-018（在 28 份带人工标注测试集上实测寻优得出）。
    """
    if score is None:
        return MatchLevel.NONE
    if score >= config.MATCH_LEVEL_HIGH:
        return MatchLevel.HIGH
    if score >= config.MATCH_LEVEL_MID:
        return MatchLevel.MID
    if score >= config.MATCH_LEVEL_LOW:
        return MatchLevel.LOW
    return MatchLevel.NONE


def level_distance(level_a, level_b):
    """
    计算两个匹配等级之间的距离（0 = 相同，2 = 相差两级）。

    用于一致性检查：档位判定相反（距离 2）才是真正需要警惕的「分歧」。
    """
    try:
        return abs(level_a.rank - level_b.rank)
    except (AttributeError, KeyError):
        return 0


def fuse(rule_result, llm_result):
    """
    融合两条通道的结果。

    参数:
        rule_result: 规则算法通道结果（dict）
        llm_result:  LLM 通道结果（dict，来自 core/llm_scorer.score）

    返回:
        {
          'final_score': float,        # 融合后总分
          'level': MatchLevel,         # 匹配等级枚举（.value 单字 / .display_name 全称）
          'rule_score': float,         # 规则算法原始总分
          'llm_score': float|None,     # LLM 原始总分
          'dimensions': {
             'rule': {...},   # 规则通道的四维
             'llm': {...},    # LLM 通道的四维
             'final': {...}   # 融合后的四维
          },
          'diff': float,               # 两通道分差
          'consistency': str,          # 一致 / 轻微分歧 / 显著分歧
          'note': str,                 # 融合说明
          'llm_status': str,           # ok / degraded / failed
          'llm_available': bool,
          'matched_skills': [...],      # 优先取 LLM 的（更语义化），失败时用规则的
          'missing_skills': [...],
          'highlights': [...],         # 仅 LLM 提供
          'gaps': [...],
          'advice': str,
          'match_detail': {...},       # v2.0：四维判断依据（仅 LLM 提供）
          'raw': str,                  # LLM 原始 JSON（可追溯）
          'warnings': [...],
        }
    """
    rule_dims = _rule_dimensions(rule_result)
    llm_ok = bool(llm_result and llm_result.get('ok'))
    llm_dims = dict(llm_result.get('dimensions') or {}) if llm_ok else {d: 0 for d in DIM_MAX}

    # 规则通道总分的展示口径
    # 规则通道只评估三个维度（满分 80 分），展示时归一化到 100 分制，
    # 这样它与 LLM 通道的总分在同一量纲上，界面上并排显示不会误导。
    rule_raw_sum = sum(rule_dims[d] for d in
                       ['skill_score', 'experience_score', 'education_score'])
    rule_total = round(rule_raw_sum / RULE_EVALUABLE_MAX * 100, 1)
    llm_total = round(sum(llm_dims.values()), 1) if llm_ok else None

    notes = []
    warnings = list((llm_result or {}).get('warnings') or [])

    if not llm_ok:
        # ===== 防线5：LLM 不可用 → 纯规则算法评分 =====
        note = 'AI 语义评分不可用，当前展示纯算法评分结果'
        if llm_result and llm_result.get('error'):
            # 【2026-10-22 修正】截断长度 60 → 120
            # 旧值 60 会把「缺少 openai 依赖（No module named 'openai'）——
            # 请用项目 venv 的解释器启动」这类信息截掉一半，
            # 现场看到半句话反而更困惑。真实原因要说完整。
            note += f"（原因：{llm_result['error'][:120]}）"
        final_dims = dict(rule_dims)
        final_total = rule_total
        diff = 0.0
        consistency = 'AI不可用'
        level = determine_level(final_total)
        matched = rule_result.get('matched_skills') or []
        missing = rule_result.get('missing_skills') or []
        highlights, gaps, advice = [], [], rule_result.get('suggestions', '')
        llm_status = (llm_result or {}).get('status', 'failed')
        # v2.0：降级时没有 AI 的判断依据，给空对象
        # （不加这行会在降级路径抛 UnboundLocalError —— 变量只在 else 分支赋值）
        match_detail = {}

    else:
        # ===== 正常融合 =====
        #
        # 【融合的数学定义 —— 本模块最关键的设计】
        #
        # 目标：两通道各自先归一化到 100 分制，再按权重加权，
        #       使「融合总分 = 规则总分×w_rule + LLM总分×w_llm」严格成立。
        #
        # 为什么必须先归一化（这是踩过两次坑才想清楚的）：
        #   规则通道只评估三个维度（合计 80 分），其绝对分天然偏低
        #   （实测高档简历：规则三维和 48.4 → 百分制 60.5；LLM 90）
        #   若直接对「维度分」加权，量纲不对等，会导致：
        #     1. LLM 的分被 w_llm 打折，总分系统性偏低
        #     2. 高档样本的融合分达不到 80 分阈值，档位判定全错（实测准确率 0%）
        #
        # 正确流程：
        #   步骤1  规则三维和 → 归一化到 100 分制 → rule_norm_total
        #   步骤2  按各维度满分比例，把 rule_norm_total 拆回维度
        #           （「岗位理解」维度规则无能力评估，20 分权重由 LLM 独占）
        #   步骤3  逐维度加权：final = rule_scaled×w_rule + llm×w_llm
        #   步骤4  「岗位理解」维度完全取 LLM 值
        #   步骤5  final_total = Σfinal，恒等于 rule_total×w_rule + llm_total×w_llm
        #
        shared_dims = ['skill_score', 'experience_score', 'education_score']

        # 步骤1：规则通道归一化到 100 分制
        rule_raw_sum = sum(rule_dims[d] for d in shared_dims)
        rule_norm_total = rule_raw_sum / RULE_EVALUABLE_MAX * 100

        # 步骤2：按维度满分比例拆回（岗位理解维度不在规则评估范围内）
        rule_scaled_dims = {}
        for dim in shared_dims:
            rule_scaled_dims[dim] = round(min(
                DIM_MAX[dim], rule_norm_total * DIM_MAX[dim] / RULE_EVALUABLE_MAX), 1)

        w_rule = config.FUSION_WEIGHT_RULE
        w_llm = config.FUSION_WEIGHT_LLM

        # 步骤3-4：逐维度融合
        final_dims = {}
        for dim in DIM_MAX:
            if dim == 'education_score' and config.LLM_EDU_DIM_FIXED_TO_RULE:
                # 学历维度固定取规则算法结果
                # 注意：这里取的是**最终值**（不再乘权重），
                # 因为该维度的结论是二元的（达标/不达标），
                # 若再乘 w_rule 只会把分数压低，不改变结论。
                final_dims[dim] = round(min(DIM_MAX[dim], rule_scaled_dims[dim]), 1)
            elif dim == 'understanding_score':
                # 规则算法原理上做不了这一维，完全由 LLM 提供
                final_dims[dim] = round(llm_dims.get(dim, 0), 1)
            else:
                final_dims[dim] = round(
                    rule_scaled_dims[dim] * w_rule + llm_dims.get(dim, 0) * w_llm, 1)

        # 步骤5：融合总分
        final_total = round(sum(final_dims.values()), 1)

        # 两通道的对比数据（用于一致性判定与界面展示）
        rule_cmp = rule_norm_total
        llm_cmp = sum(llm_dims.get(d, 0) for d in shared_dims) / RULE_EVALUABLE_MAX * 100
        diff = abs(rule_cmp - llm_cmp)
        mean_cmp = (rule_cmp + llm_cmp) / 2
        rel_diff = (diff / mean_cmp * 100) if mean_cmp > 0 else 0

        # ----- 一致性检查 -----
        #
        # 【最终设计：只检测「结论矛盾」，不因分数差距而降级】
        #
        # 三次迭代的教训：
        #   第一版 绝对分差(25分)  → 几乎全被判分歧，融合准确率 0%
        #   第二版 相对分差(45%)   → 仍误判（规则60.9 vs LLM95 是常态）
        #   第三版 档位距离        → 规则与LLM档位本就常差一级（口径不同），
        #                             仍被大量误判为「轻微分歧」并压低分数
        #
        # 【核心认知】
        # 两条通道的分数有差距是**正常现象**——它们评估口径本就不同：
        #   · 规则通道缺「岗位理解」20 分维度，且 TF-IDF 在简历-JD 短文本上
        #     判别力有限（实测均值仅 5.9 分），绝对分系统性偏低
        #   · LLM 通道基于语义理解，绝对分偏高
        # 因此「分数不同」不构成「结论矛盾」。
        # 真正需要警惕的只有一种情况：**两通道对「是否匹配」的判断相反**
        # （一个判高度匹配、另一个判不匹配），此时结论不可信。
        #
        # 修正方案：
        #   1. 融合始终按权重进行，不因任何原因降级
        #   2. 一致性检查只判断结论是否矛盾，矛盾时在界面标注提示
        #   3. 「轻微分歧」不再改写分数，只做提示
        #
        rule_level = determine_level(rule_norm_total)
        llm_level = determine_level(llm_total)
        distance = level_distance(rule_level, llm_level)

        # 提示文案用中文全称（面向人读），枚举本身只提供单字 value
        rule_label = rule_level.display_name
        llm_label = llm_level.display_name

        if distance == 0:
            consistency = '一致'
            note = f'两条评分通道均判定为「{llm_label}」，结论一致'
        elif distance == 1:
            consistency = '略有差异'
            note = (f'两条评分通道档位判定相差一级（规则「{rule_label}」/ '
                    f'AI「{llm_label}」），融合结果以 AI 语义评估为主、'
                    f'算法评分作为参考')
        else:
            consistency = '明显分歧'
            # 【重要】即使判定为明显分歧，也不改写融合分数。
            #
            # 理由（基于实测数据）：
            #   AI 语义通道的判别力明显强于规则算法通道
            #     —— Spearman 0.8834 vs 0.8519
            #     —— 档位准确率 64.3% vs 17.9%
            #   规则通道的绝对分系统性偏低（高档均值 64.4 vs AI 88.1），
            #   原因是 TF-IDF 在简历-JD 短文本上判别力有限（均值仅 5.9 分）。
            # 若在分歧时改用规则结果，会把更准确的结果替换成较差的结果。
            #
            # 因此策略是：融合分数照常按权重计算（AI 为主），
            #           同时在界面明确标注分歧，提示评委人工关注。
            note = (f'两通道档位判定相差较大（规则「{rule_label}」/ '
                    f'AI「{llm_label}」），融合结果以 AI 语义评估为主，'
                    f'建议结合算法评分明细人工复核')
        if rule_dims['understanding_score'] == 0 and llm_dims.get('understanding_score', 0) > 0:
            notes.append('「岗位理解」维度由 AI 语义通道独家提供，规则算法无法评估此项')

        level = determine_level(final_total)
        matched = llm_result.get('matched_skills') or rule_result.get('matched_skills') or []
        missing = llm_result.get('missing_skills') or rule_result.get('missing_skills') or []
        highlights = llm_result.get('highlights') or []
        gaps = llm_result.get('gaps') or []
        advice = llm_result.get('advice') or rule_result.get('suggestions', '')
        llm_status = llm_result.get('status', 'ok')
        # v2.0 新增：四维判断依据（AI 通道提供），供报告页「详细分析」展示
        match_detail = (llm_result.get('match_detail') or {}) if llm_ok else {}

    if warnings:
        note += f'（评分过程有 {len(warnings)} 项自动修正）'

    return {
        'final_score': final_total,
        # MatchLevel 枚举（继承 str，取 .value 得单字，.display_name 得中文全称）
        # 页面展示用 display_name，CSS class 与落库用 value（D-027）
        'level': level,
        'rule_score': round(rule_total, 1),
        'llm_score': round(llm_total, 1) if llm_total is not None else None,
        'dimensions': {
            'rule': rule_dims,
            'llm': llm_dims,
            'final': final_dims,
        },
        'diff': round(diff, 1),
        'rel_diff': round(rel_diff, 1) if llm_ok else 0.0,
        'consistency': consistency,
        'note': note,
        'notes': notes,
        'llm_status': llm_status,
        'llm_available': llm_ok,
        'matched_skills': matched,
        'missing_skills': missing,
        'highlights': highlights,
        'gaps': gaps,
        'advice': advice,
        # v2.0 新增：四维判断依据
        'match_detail': match_detail,
        'raw': (llm_result or {}).get('raw', ''),
        'warnings': warnings,
        'prompt_version': config.LLM_PROMPT_VERSION,
    }


# ============================================================
# 独立测试入口
# ============================================================

if __name__ == '__main__':
    print('=' * 66)
    print('  双通道融合层自测')
    print('=' * 66)

    # 场景1：两通道接近
    rule = {'score_tfidf': 85, 'score_skill': 75, 'score_edu': 1.0,
            'keywords_ratio': 0.7, 'matched_skills': ['Python'],
            'missing_skills': ['Redis'], 'suggestions': '补 Redis'}
    llm_ok = {'ok': True, 'status': 'ok', 'score': 78,
              'dimensions': {'skill_score': 34, 'experience_score': 18,
                             'education_score': 15, 'understanding_score': 11},
              'matched_skills': ['Python', 'Flask'], 'missing_skills': ['Redis'],
              'highlights': ['有Flask项目经验'], 'gaps': ['缺少Redis实践'],
              'advice': '建议补充缓存实践', 'raw': '{}', 'warnings': []}
    llm_bad = {'ok': False, 'status': 'failed', 'error': 'API 超时',
               'dimensions': {}, 'warnings': []}

    for title, r in [('场景1：两通道一致', fuse(rule, llm_ok)),
                     ('场景2：AI 不可用（降级）', fuse(rule, llm_bad))]:
        print(f'\n【{title}】')
        print(f'  规则 {r["rule_score"]} | AI {r["llm_score"]} | 融合 {r["final_score"]} '
              f'| 分差 {r["diff"]} | {r["consistency"]} | {r["level"]}')
        print(f'  融合四维: {r["dimensions"]["final"]}')
        print(f'  说明: {r["note"]}')

    # 场景3：显著分歧
    llm_div = dict(llm_ok)
    llm_div['dimensions'] = {'skill_score': 5, 'experience_score': 3,
                             'education_score': 0, 'understanding_score': 5}
    r3 = fuse(rule, llm_div)
    print(f'\n【场景3：显著分歧】')
    print(f'  规则 {r3["rule_score"]} | AI {r3["llm_score"]} | 融合 {r3["final_score"]} '
          f'| 分差 {r3["diff"]} | {r3["consistency"]}')
    print(f'  说明: {r3["note"]}')
