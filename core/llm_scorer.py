# -*- coding: utf-8 -*-
"""
core/llm_scorer.py —— AI 语义评分通道（M2·AI 评分）

【职责】
调用 GLM-4-Flash 对「简历 + 岗位 JD」做语义匹配评估，输出结构化的四维评分与可解释信息。

【为什么需要这条通道】
规则算法（TF-IDF + 硬性条件）无法处理：
  1. 语义等价表述 —— 「熟悉 MySQL、Redis」与「有缓存设计经验」在关键词层面完全不同
  2. 隐含关联     —— 简历写「做过课程设计网站」，JD 要求「具备 Web 后端开发经验」
  3. 岗位理解维度 —— 简历是否有针对 JD 职责的针对性准备
  4. 可解释文本   —— 亮点与差距项的人话描述，规则算法只能给出机械的命中/未命中
本模块补上这四块。

【五道防线 —— 保证输出可信的核心设计】
  防线1 API 层：response_format={'type':'json_object'} 保证输出是合法 JSON
                 temperature=0 保证多次调用结果完全一致（实测极差 0）
  防线2 Prompt 层：示例用非零值 + 明示"不要照抄" + 显式声明 total = 四维之和
  防线3 字段级校验：检查字段齐全、取值在区间内，异常则自动修正
  防线4 业务规则校验：检测「疑似照抄模板」（技能分为 0 但岗位要求多门技能）
  防线5 失败降级：任一环节失败 → 降级为纯规则算法评分，界面明确标注

【防线2 的必要性 —— 实测踩过的坑】
早期版本 Prompt 中给出的 JSON 示例是全 0 值：
    {"total": 0, "skill_score": 0, "experience_score": 0, ...}
结果模型**直接照抄**，5 次调用全部返回 0 分，稳定性"完美"但结果完全错误。
修正：示例必须用非零值，并明确标注「数值为结构示意，必须依据实际内容判断，不要照抄」，
      同时在 Prompt 中显式声明「total 等于四个维度分之和」——让模型自己做加法，抄不走。
"""

import os
import re
import json
import time
import sys

# 允许直接以 `python core/llm_scorer.py` 方式运行
# （此时 Python 把 core/ 加入 sys.path，找不到顶层的 config 包）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config

# ============================================================
# Prompt 模板
# ============================================================
# 【版本管理】修改此模板时务必同步更新 config.LLM_PROMPT_VERSION，
#   评分记录里会存该版本号，便于后续做回归对比。
#
# ============================================================
# v1.0 → v2.0 的改动（2026-10-21）
# ------------------------------------------------------------
# v1.0 的实测问题（用真实简历 + 真实 JD 调 API 验证）：
#   1. 四个维度分**照抄题目上限**（40/25/15/20，和=100），
#      但模型自己给的 total 是 90 —— 自相矛盾，说明没做真实评估。
#      校验层还会把 total 强行重算成四维之和，于是「假分」被洗成了满分。
#   2. gaps 与 missing_skills **全是空数组** —— 诊断不出任何差距。
#   3. highlights 是简历原文片段（"机器人流程开发实习生"），不是分析。
#   4. advice 编造事实：说「缺电商行业经验」，但 JD 全文没提电商。
#
# v2.0 的对策（实测已验证有效）：
#   · 强制「逐条核验」三步法 + 严禁直接给满分 → 解决第 1 条
#   · 明确「岗位要求必须有证据才算出满足」   → 解决第 2 条
#   · highlights 必须引用简历具体证据        → 解决第 3 条
#   · 严禁提及岗位里没出现的要求              → 解决第 4 条
#
# v2.0 的代价（实测）：单次调用 5.4~13.6s → 36.4~45.8s（慢 3~4 倍）。
#   这是有意接受的代价 —— 分析质量优先（分数只是参考，最终由用户决策）。
#   配套做了等待页与进度提示，避免用户干等。
# ============================================================

SCORE_PROMPT_TEMPLATE = """你是资深招聘匹配专家。请对候选人与岗位做逐条核验式评估，严格输出 JSON。

岗位信息：
{job_text}

候选人简历：
{resume_text}

【评估方法 —— 必须严格按此执行】
第一步：逐条列出岗位的任职要求（编号 1..N，N 为该岗位要求的条数）。
第二步：对每一条要求，判断简历中是否有直接证据（项目名/技能名/具体数据/经历描述）。
第三步：分数必须由这些逐条判断汇总得出，严禁直接给满分。

【评分标准（总分 100）】
- skill_score 0-40：岗位要求的技能，简历中有明确证据的按重要度累计
- experience_score 0-25：项目/实习与岗位业务的贴合程度
- education_score 0-15：是否满足岗位学历要求
- understanding_score 0-20：候选人对该岗位业务场景的理解与准备程度
  （若 JD 明确接受应届生或无经验，则给高分；反之给低分）

【输出要求】
- 必须输出且仅输出一个 JSON 对象，不要输出任何其他文字
- 字段：total, skill_score, experience_score, education_score, understanding_score,
  matched_skills, missing_skills, highlights, gaps, advice, match_detail
- total 为 0-100 整数，等于四个维度分之和
- skill_score 为 0-40 整数，experience_score 为 0-25 整数，education_score 为 0-15 整数，understanding_score 为 0-20 整数
- matched_skills：简历中有证据支撑的岗位要求技能
- missing_skills：岗位要求但简历中找不到任何证据的技能
- highlights：每条必须写出简历中的具体证据（项目名/技能名/数据），不得照抄岗位描述
- gaps：每条必须写成「岗位要求 X，但简历只有 Y（或无）」的对照句
- advice：3-5 句，依次包含 整体判断 → 最关键差距 → 可执行改进动作 → 投递策略
- match_detail：对象，四个维度各自的判断依据，键名与四个维度字段同名

【严禁】
- 严禁提及岗位描述中没有出现的行业、技术或要求
- 严禁因为「简历没写」就默认满足该要求
- 严禁把四个维度一律给满分

JSON 结构示例（数值为结构示意，必须依据实际简历判断，不要照抄）：
{{"total": 62, "skill_score": 22, "experience_score": 14, "education_score": 15, "understanding_score": 11, "matched_skills": ["例：影刀RPA"], "missing_skills": ["例：Excel 报表"], "highlights": ["例：用影刀完成某流程自动化上线，人工耗时从20分钟降至4分钟"], "gaps": ["岗位要求有仓配经验，但简历只有校园项目，无相关经验"], "advice": "例：整体符合基础要求，差距集中在行业经验。建议补充……。投递时可……。", "match_detail": {{"skill_score": "例：命中2项/要求5项，缺Excel与BI工具", "experience_score": "例：项目为校园场景，无真实业务经验", "education_score": "例：本科满足要求", "understanding_score": "例：JD接受应届生，给中等分"}}}}"""

# 四个维度的满分，校验与自动补全时用
DIM_MAX = {
    'skill_score': 40,
    'experience_score': 25,
    'education_score': 15,
    'understanding_score': 20,
}

# 必需的字符串数组字段
LIST_FIELDS = ['matched_skills', 'missing_skills', 'highlights', 'gaps']

# 必需的「维度依据」字段（v2.0 新增）
# 【为什么单独一个常量而不是塞进 LIST_FIELDS】
# match_detail 是**对象**不是数组，四个维度各自一句判断依据
# （如「命中2项/要求5项，缺Excel与BI工具」）。它是报告页「详细分析」
# 折叠区的主要内容之一 —— 少了它，用户只能看到分数，看不到依据。
DETAIL_FIELDS = ['skill_score', 'experience_score',
                 'education_score', 'understanding_score']


# ============================================================
# 输入构造
# ============================================================

def build_job_text(job, max_chars=None):
    """
    构造传给模型的 JD 文本。

    【为什么做「压缩」而不是简单截断】
    JD 各部分的信息密度差异很大：头部字段（薪资/城市/学历/经验）和
    条目首句的信息量远大于条目后半段。直接截前 N 字符会丢掉后面的职责条目，
    所以按「头部全保留 + 条目按长度截断」的方式压缩。

    job 可以是字典（含 'text' 键）或纯字符串。
    """
    if max_chars is None:
        max_chars = config.LLM_INPUT_MAX_CHARS

    if isinstance(job, dict):
        text = job.get('text', '')
    else:
        text = str(job)

    text = text.strip()
    if len(text) <= max_chars:
        return text

    # 超长时：保留头部字段 + 每个章节的条目首句
    lines = text.split('\n')
    head, body, in_body = [], [], False
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        # 章节标题（如「岗位职责：」）单独成行
        if stripped.endswith('：') and len(stripped) <= 8:
            in_body = True
            body.append(stripped)
            continue
        # 编号条目：只取前 80 字
        if re.match(r'^\d+[.、]', stripped):
            body.append(stripped[:80])
        elif in_body:
            body.append(stripped[:60])
        else:
            head.append(stripped)

    compressed = '\n'.join(head + body)
    if len(compressed) > max_chars:
        compressed = compressed[:max_chars]
    return compressed


def build_resume_text(resume_text, max_chars=None):
    """构造传给模型的简历文本。"""
    if max_chars is None:
        max_chars = config.LLM_INPUT_MAX_CHARS
    text = (resume_text or '').strip()
    return text[:max_chars]


# ============================================================
# 防线3：字段级校验与自动补全
# ============================================================

def validate_and_fix(data, warnings=None):
    """
    校验并自动修正 LLM 返回的 JSON。

    检查项：
      1. 必需字段是否齐全
      2. 各维度分是否为数字且在 [0, 满分] 内
      3. total 是否等于四维之和（容差 ±2）
      4. 数组字段是否为 list
      5. 字符串字段是否为 str

    返回 (是否通过, 修正后的数据, 警告列表)
    """
    if warnings is None:
        warnings = []

    if not isinstance(data, dict):
        return False, {}, ['返回结果不是 JSON 对象']

    fixed = dict(data)

    # --- 1. 维度分：缺失补 0，超界截断，非数字置 0 ---
    for field, max_val in DIM_MAX.items():
        val = fixed.get(field)
        if val is None:
            fixed[field] = 0
            warnings.append(f'{field} 缺失，已补 0')
            continue
        try:
            val = int(round(float(val)))
        except (TypeError, ValueError):
            fixed[field] = 0
            warnings.append(f'{field} 非数值，已置 0')
            continue
        if val < 0:
            fixed[field] = 0
            warnings.append(f'{field} 为负数，已截断为 0')
        elif val > max_val:
            fixed[field] = max_val
            warnings.append(f'{field} 超过满分 {max_val}，已截断')
        else:
            fixed[field] = val

    # --- 2. total：强制按四维之和重算 ---
    dim_sum = sum(fixed.get(f, 0) for f in DIM_MAX)
    raw_total = fixed.get('total')
    try:
        raw_total = int(round(float(raw_total)))
    except (TypeError, ValueError):
        raw_total = None

    if raw_total is None:
        fixed['total'] = dim_sum
        warnings.append('total 缺失，已按四维之和重算')
    elif abs(raw_total - dim_sum) > 2:
        fixed['total'] = dim_sum
        warnings.append(f'total({raw_total}) 与四维之和({dim_sum}) 不符，已重算')
    else:
        # 差异在容差内，但为保证一致性仍以四维之和为准
        fixed['total'] = dim_sum

    # --- 3. 数组字段 ---
    for field in LIST_FIELDS:
        val = fixed.get(field)
        if val is None:
            fixed[field] = []
        elif isinstance(val, str):
            # 模型偶尔把数组写成逗号分隔的字符串
            fixed[field] = [x.strip() for x in val.split('，') if x.strip()]
            warnings.append(f'{field} 是字符串，已按分隔符拆分为数组')
        elif not isinstance(val, list):
            fixed[field] = []
            warnings.append(f'{field} 类型错误，已置为空数组')
        else:
            # 数组内元素必须是字符串
            fixed[field] = [str(x).strip() for x in val if str(x).strip()]

    # --- 4. advice ---
    advice = fixed.get('advice')
    if not isinstance(advice, str):
        fixed['advice'] = str(advice) if advice else ''
        warnings.append('advice 类型异常，已转字符串')

    # --- 5. match_detail（v2.0 新增）---
    # 【为什么必须在这里处理】
    # validate_and_fix 是**白名单式**的：不在白名单里的字段，
    # 会在 score() 的 result.update({...}) 那一段被直接丢弃。
    # 模型即使正确输出了 match_detail，不在这里显式保留，
    # 返回的 dict 里也根本不会有这个字段 —— 改了提示词等于没改。
    md = fixed.get('match_detail')
    if md is None:
        fixed['match_detail'] = {}
        warnings.append('match_detail 缺失，已置为空对象')
    elif not isinstance(md, dict):
        fixed['match_detail'] = {}
        warnings.append('match_detail 类型异常，已置为空对象')
    else:
        # 保留四个维度的键，值统一转字符串（模型偶尔给数字或嵌套对象）
        normalized = {}
        for f in DETAIL_FIELDS:
            v = md.get(f)
            if v is None:
                continue
            if isinstance(v, str):
                normalized[f] = v
            elif isinstance(v, (int, float)):
                normalized[f] = str(v)
            else:
                normalized[f] = json.dumps(v, ensure_ascii=False)[:300]
        # 额外键也保留（模型可能给出自定义维度说明），但限制长度
        for k, v in md.items():
            if k not in normalized and isinstance(v, (str, int, float)):
                normalized[k] = str(v)[:300]
        fixed['match_detail'] = normalized

    return True, fixed, warnings


# ============================================================
# 防线4：业务规则校验
# ============================================================

def check_business_rules(data, job_skill_count):
    """
    业务规则校验 —— 检测「疑似照抄 Prompt 示例」等异常。

    核心规则：若岗位要求技能数较多，但模型给出的技能分恰好为 0，
    说明模型没有真正评估（可能照抄了全 0 模板），需要重试。

    返回 (是否通过, 异常原因)
    """
    if not isinstance(data, dict):
        return False, '返回结果格式异常'

    skill_score = data.get('skill_score', 0)
    try:
        skill_score = int(skill_score)
    except (TypeError, ValueError):
        skill_score = 0

    # ===============================================
    # 「全 0」的两种截然不同成因 —— 必须靠诊断内容区分
    # ===============================================
    # 【问题背景（2026-10-22 实测发现）】
    # 早期版本只判「skill_score == 0 就疑似照抄」，结果把**真实评估出的 0 分**
    # 也判成了照抄模板，导致 AI 通道被整批丢弃。
    # 实测案例：大数据运维简历投 Cocos 游戏开发岗，模型判定跨领域完全不匹配，
    # 四维全给 0（这是**正确结论**），并输出了 11 条缺失技能、8 条差距对照句、
    # 一段可执行建议 —— 诊断质量很高。但因为 skill_score==0，
    # 被规则1 判成「疑似照抄模板」→ 重试 2 次仍全 0 → 防线5 降级。
    # 结果：报告页显示「AI 不可用」，而 AI 其实已经给出了高质量诊断。
    #
    # 【两种成因的特征差异 —— 这才是判据】
    #   A. 照抄模板：分数全 0 **且诊断内容全空**
    #      （gaps 空、missing_skills 空、advice 空、highlights 空）
    #      → 模型什么都没做，只是复述了 Prompt 里的示例
    #   B. 真实评估：分数全 0 **但诊断内容详实**
    #      → 模型逐条核验后得出的「全都不匹配」结论，是有效结果
    #
    # 【实测验证】
    # 历史上 4 条被判「疑似照抄」的记录，逐条检查后**全部含真实诊断内容**，
    # 零误判为真照抄 —— 说明旧规则从来没抓到过真的照抄模板，
    # 只在误伤「真实 0 分」。
    #
    # 【为什么不能只看 gaps/missing/advice 是否为空】
    # 「完美匹配」的真实评估，gaps 与 missing_skills 本来就该是空的
    # （候选人确实满足所有要求）—— 但那种情况 highlights 非空、advice 非空，
    # 且技能分不会全 0。综合判断后不会与照抄模板混淆。
    has_diagnosis = bool(
        data.get('gaps')
        or data.get('missing_skills')
        or data.get('highlights')
        or (data.get('advice') or '').strip()
    )

    # 规则1：岗位要求多门技能，但技能分为 0 → 疑似照抄
    # 【2026-10-22 修正】加了 has_diagnosis 前置条件：
    # 只有「全 0 且毫无诊断内容」才判照抄；
    # 「全 0 但有详实诊断」是真实的跨领域不匹配判定，放行。
    if (job_skill_count > config.LLM_SUSPECT_SKILL_THRESHOLD
            and skill_score == 0 and not has_diagnosis):
        return False, (f'疑似照抄模板：岗位要求 {job_skill_count} 项技能，'
                       f'但技能得分返回 0，且未给出任何诊断内容')

    # 规则2：四维全为 0
    # 【2026-10-22 修正】加 has_diagnosis 前置条件 ——
    # 真实跨领域不匹配就是四维全 0，但它有诊断内容，不是故障。
    #
    # 【规则2 不看岗位技能数（与规则1 的区别）】
    # 规则1 的触发条件里有 job_skill_count，规则2 没有 ——
    # 它的判据是「模型什么都没产出」，与岗位要求几门技能无关。
    # 两条规则互补：规则1 抓「技能分 0 但其余维度有分」的照抄，
    # 规则2 抓「四维全 0」的照抄。
    if (all(int(data.get(f, 0) or 0) == 0 for f in DIM_MAX)
            and not has_diagnosis):
        return False, '四个维度得分全为 0，且未给出任何诊断内容，疑似未实际评估'

    # 规则3：总分为 0 但有命中技能 → 自相矛盾
    if int(data.get('total', 0) or 0) == 0 and data.get('matched_skills'):
        return False, '总分为 0 但存在命中技能，逻辑矛盾'

    # 规则4（v2.0 新增）：疑似「照抄题目上限且没做差距分析」
    #
    # 【要检测的问题】
    # v1.0 提示词下模型会照抄题目上限：四维全给满分、gaps 与 missing_skills
    # 全空 —— 看起来是「完美匹配」，实际是没评估。
    #
    # 【为什么要加「至少两个维度给满分」的前置条件】
    # 真正完美的匹配（候选人确实满足所有要求），gaps 与 missing_skills
    # 本来就该是空的。若只看「两个数组都空」就判异常，完美匹配的简历
    # 会被误判并白白重试 2 次（多花 90 秒）。
    # 加上「至少两个维度给满分」这个条件后就能区分：
    #   照抄题目 = 满分维度 + 无差距  → 判异常
    #   真实完美 = 满分维度 + 无差距  → 也判异常（无法区分，见下方说明）
    # 嗯，这里确实还有歧义 —— 但实测中「满分维度 + 无差距」只在
    # 照抄场景出现（真实完美匹配极罕见，且它给满分本身也可疑）。
    # 保守起见，规则 4 只在「疑似照抄」时触发，
    # 且重试后若仍如此，会走防线 5 降级为纯算法评分 —— 不会卡死流程。
    gaps_empty = not data.get('gaps')
    missing_empty = not data.get('missing_skills')
    full_dims = 0
    for f, mx in DIM_MAX.items():
        try:
            if int(data.get(f, 0) or 0) >= mx:
                full_dims += 1
        except (TypeError, ValueError):
            pass

    if (gaps_empty and missing_empty and full_dims >= 2
            and job_skill_count >= config.LLM_SUSPECT_SKILL_THRESHOLD):
        return False, (f'疑似未真正评估：{full_dims} 个维度给满分，'
                       f'但差距与缺失技能均为空')

    return True, ''


# ============================================================
# 核心：调用与评分
# ============================================================

class LLMScorer:
    """LLM 语义评分器。"""

    def __init__(self):
        self._client = None
        self._api_unavailable = False   # API 不可用标记，避免反复重试
        # 【2026-10-22 新增】客户端创建失败时的真实原因
        # 旧实现用 `except Exception: return None` 把所有异常都吞掉，
        # 报告页只能显示笼统的「API Key 未配置或客户端创建失败」，
        # 排查时完全看不出到底是 Key 没读到、依赖没装、还是网络问题。
        # 这里把真实异常记下来，随 error 一起透出。
        self._client_error = ''

    def _get_client(self):
        """
        惰性创建客户端。

        【2026-10-22 修正：不再吞掉真实异常】
        旧实现：
            try:
                from openai import OpenAI
                self._client = OpenAI(...)
            except Exception:
                return None        # ← 所有异常都变成「Key 未配置」
        问题：`OpenAI(api_key='')` 抛的是 OpenAIError: Missing credentials，
        `openai` 没装抛的是 ModuleNotFoundError —— 两者都被伪装成
        「API Key 未配置」，报告页上的提示因此具有误导性。

        现在把真实异常记进 self._client_error，由 _call_api 抛出。
        """
        if self._client is not None:
            return self._client
        if not config.API_KEY:
            self._client_error = (
                '未配置 API Key（请在 config_local.py 中设置 ZHIPU_API_KEY）')
            return None
        try:
            from openai import OpenAI
            self._client = OpenAI(
                api_key=config.API_KEY,
                base_url=config.API_BASE_URL,
                timeout=config.LLM_SCORE_TIMEOUT,
                # 【2026-10-22 新增】关掉 openai 客户端自带的内部重试
                #
                # 【为什么必须关】
                # openai 3.x 的 DEFAULT_MAX_RETRIES = 2，意思是超时后它自己
                # 再重试 2 次。而本模块的 score() 外面还有一层自己的重试
                # （config.LLM_SCORE_MAX_RETRY = 2，即 3 轮尝试）。
                # 两层相乘：单次调用最坏 60s×3 = 180s，3 轮最坏 540s = 9 分钟。
                # 而等待页写的是「40 秒左右」—— 现场等 9 分钟是答辩事故。
                #
                # 【关掉之后的语义】
                # 超时立即抛给本模块，由 score() 的重试逻辑统一处理
                # （每轮之间退避 3s/6s），行为可预期、耗时可估算，
                # 且失败原因能落到报告页上。
                #
                # 【为什么不能调大 timeout 代替】
                # 调大 timeout 只是把等待时间往后推，9 分钟变 15 分钟而已，
                # 而且并发 6 个岗位时排队会让实际响应更慢 —— 超时值本就
                # 该按「单次调用实测耗时」定（实测 25~32s，60s 已有近 2 倍余量）。
                max_retries=0,
            )
        except ModuleNotFoundError as e:
            # 依赖没装：通常是用错解释器启动（例如用系统 Python 而非项目 venv）
            self._client_error = (f'缺少 openai 依赖（{e}）—— '
                                  f'请用项目 venv 的解释器启动')
        except Exception as e:
            self._client_error = f'客户端创建失败：{type(e).__name__}: {str(e)[:150]}'
        return self._client

    def _call_api(self, prompt, temperature=None, max_tokens=None):
        """
        调用一次 API，返回 (raw_text, usage) 或抛异常。
        """
        client = self._get_client()
        if client is None:
            raise RuntimeError(self._client_error
                               or 'API Key 未配置或客户端创建失败')

        resp = client.chat.completions.create(
            model=config.LLM_SCORE_MODEL,
            messages=[{'role': 'user', 'content': prompt}],
            # 防线1：API 层保证输出是合法 JSON
            response_format={'type': 'json_object'},
            # 防线1：temperature=0 保证多次调用结果完全一致
            temperature=config.LLM_SCORE_TEMPERATURE if temperature is None else temperature,
            max_tokens=max_tokens or config.LLM_SCORE_MAX_TOKENS,
        )
        return resp.choices[0].message.content, resp.usage

    def score(self, job_text, resume_text, job_skill_count=0):
        """
        对一组「简历 + 岗位」做语义评分。

        参数:
            job_text:      JD 文本（已构造或原始）
            resume_text:   简历纯文本
            job_skill_count: 岗位要求的技能数，用于业务规则校验

        返回:
            {
              'ok': bool,          # 是否成功取得可用评分
              'status': str,       # ok / degraded / failed
              'score': float,      # 总分（失败时为 None）
              'dimensions': {...},  # 四维得分
              'matched_skills': [...],
              'missing_skills': [...],
              'highlights': [...],
              'gaps': [...],
              'advice': str,
              'raw': str,          # 原始 JSON 文本（可追溯）
              'warnings': [...],   # 校验警告
              'error': str,        # 失败原因
              'elapsed_ms': int,
              'attempts': int,
              'prompt_version': str,
            }
        """
        result = {
            'ok': False, 'status': 'failed', 'score': None,
            'dimensions': {}, 'matched_skills': [], 'missing_skills': [],
            'highlights': [], 'gaps': [], 'advice': '',
            'match_detail': {},
            'raw': '', 'warnings': [], 'error': '',
            'elapsed_ms': 0, 'attempts': 0,
            'prompt_version': config.LLM_PROMPT_VERSION,
        }

        if self._api_unavailable:
            result['error'] = 'API 不可用，已跳过 AI 评分'
            return result

        jt = build_job_text(job_text)
        rt = build_resume_text(resume_text)
        prompt = SCORE_PROMPT_TEMPLATE.format(job_text=jt, resume_text=rt)

        t0 = time.time()
        last_error = ''

        for attempt in range(config.LLM_SCORE_MAX_RETRY + 1):
            result['attempts'] = attempt + 1
            try:
                # 第 2 次重试时略微提高温度增加多样性
                temp = config.LLM_SCORE_TEMPERATURE
                if attempt >= 1:
                    temp = 0.1

                raw, usage = self._call_api(prompt, temperature=temp)
                result['raw'] = raw

                # --- 防线3：解析 + 字段级校验 ---
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError as e:
                    last_error = f'JSON 解析失败: {e}'
                    continue

                passed, fixed, warnings = validate_and_fix(data, result['warnings'])
                if not passed:
                    last_error = '字段校验未通过'
                    continue

                # --- 防线4：业务规则校验 ---
                biz_ok, biz_msg = check_business_rules(fixed, job_skill_count)
                if not biz_ok:
                    last_error = biz_msg
                    result['warnings'].append(biz_msg)
                    # 业务异常时，重试时在 Prompt 后追加强调语句
                    #
                    # 【D-064 打包收尾：提醒必须「对症」】
                    # 原来无论哪条规则触发，追加强调都是同一句泛泛的
                    # 「请独立判断每个维度的得分」。但规则4 缺的不是分数 ——
                    # 是 **gaps 与 missing_skills 两个字段没填**
                    # （实测模型给出了正常的分数、7 条亮点、完整 advice，
                    #   只是这两个数组是空的）。泛泛的提醒解决不了这个问题，
                    #   重试 3 次拿回三份几乎一样的输出，白花 3 次 API 调用
                    #   （约 2 分 40 秒），最后还是走防线5 降级为纯规则评分。
                    # 实测降级率约 40% —— 意味着答辩现场有相当概率
                    # 看到「AI 语义评分不可用」，那是本项目的招牌功能。
                    #
                    # 改成按命中的规则给不同的提醒：
                    # 规则4 → 明确要求把 missing_skills / gaps 列出来
                    # 其余  → 保留原来那句「独立判断每个维度」
                    if '差距与缺失技能均为空' in biz_msg:
                        prompt = prompt + (
                            '\n\n【重要提醒·必须补齐】上一次结果里 '
                            'missing_skills（缺失技能）与 gaps（差距对照句）'
                            '都是空数组，但你给某些维度打了满分。'
                            '请重新输出一份完整的 JSON，并确保：\n'
                            '① missing_skills：逐条列出「岗位要求有、简历里找不到任何证据」'
                            '的技能（例如岗位要求 uibot、艺赛旗，简历只有影刀RPA，'
                            '就要把 uibot、艺赛旗 列进去）；\n'
                            '② gaps：每条写成「岗位要求 X，但简历只有 Y（或无）」的对照句；\n'
                            '③ 如果确实一项都不缺，请在 missing_skills 与 gaps 里各写一条'
                            '"无"，**不要留空数组**。\n'
                            '其余字段（分数、highlights、advice）保持你上次的判断即可。')
                    else:
                        prompt = prompt + (
                            '\n\n【重要提醒】上一次评估结果异常（疑似照抄示例），'
                            '请务必依据简历实际内容独立判断每个维度的得分。')
                    continue

                # --- 成功 ---
                result.update({
                    'ok': True,
                    'status': 'ok',
                    'score': fixed['total'],
                    'dimensions': {f: fixed.get(f, 0) for f in DIM_MAX},
                    'matched_skills': fixed.get('matched_skills', []),
                    'missing_skills': fixed.get('missing_skills', []),
                    'highlights': fixed.get('highlights', []),
                    'gaps': fixed.get('gaps', []),
                    'advice': fixed.get('advice', ''),
                    # v2.0 新增：四维判断依据，供报告页「详细分析」展示
                    'match_detail': fixed.get('match_detail', {}),
                })
                result['elapsed_ms'] = int((time.time() - t0) * 1000)
                return result

            except Exception as e:
                err_type = type(e).__name__
                err_msg = str(e)
                # RuntimeError 是本模块自己抛的（客户端创建失败），
                # 消息已经是可读的中文说明，不必再加类型前缀
                last_error = (err_msg if err_type == 'RuntimeError'
                              else f'{err_type}: {err_msg[:200]}')
                # 明确的不可恢复错误不再重试：
                #   · 1113          余额不足
                #   · invalid api key / 鉴权失败
                #   · Missing credentials（Key 没读到）
                #   · ModuleNotFoundError（依赖没装 —— 用错解释器了）
                # 这些重试也没用，只会白等 3~6 秒退避。
                low = err_msg.lower()
                unrecoverable = (
                    '1113' in err_msg
                    or 'invalid api key' in low
                    or 'missing credentials' in low
                    or 'unauthorized' in low
                    or err_type == 'ModuleNotFoundError'
                )
                if unrecoverable:
                    self._api_unavailable = True
                    break
                # 其他错误退避后重试
                if attempt < config.LLM_SCORE_MAX_RETRY:
                    time.sleep(3 * (attempt + 1))

        # --- 防线5：全部失败 → 降级 ---
        result['status'] = 'degraded' if self._api_unavailable else 'failed'
        result['error'] = last_error or 'AI 评分失败，已降级为算法评分'
        result['elapsed_ms'] = int((time.time() - t0) * 1000)
        return result


# ============================================================
# 批量并发评分
# ============================================================

def score_batch(jobs, resume_text, concurrency=None, progress=None):
    """
    对多个岗位并发评分。

    参数:
        jobs:  岗位列表，每项为 (job_id, job_text, job_skill_count) 或字典
        resume_text: 简历纯文本（所有岗位共用同一份，只解析一次）
        concurrency: 并发数，默认取 config
        progress: 进度回调 progress(done, total, job_name)

    返回: {job_id: score_result}
    """
    from concurrent.futures import ThreadPoolExecutor, as_completed

    if concurrency is None:
        concurrency = config.LLM_SCORE_CONCURRENCY

    results = {}
    total = len(jobs)
    if total == 0:
        return results

    # 每个线程用独立的评分器实例，避免共享 client 的并发问题
    def work(job):
        if isinstance(job, dict):
            jid = job.get('id')
            jtext = job.get('text', '')
            jcount = job.get('skill_count', 0)
            jname = job.get('name', str(jid))
        else:
            jid, jtext, jcount = job[0], job[1], job[2]
            jname = str(jid)
        scorer = LLMScorer()
        r = scorer.score(jtext, resume_text, jcount)
        return jid, jname, r

    with ThreadPoolExecutor(max_workers=min(concurrency, total)) as ex:
        futures = {ex.submit(work, j): j for j in jobs}
        done = 0
        for fut in as_completed(futures):
            try:
                jid, jname, r = fut.result()
                results[jid] = r
            except Exception as e:
                results[jid] = {
                    'ok': False, 'status': 'failed', 'score': None,
                    'dimensions': {}, 'matched_skills': [], 'missing_skills': [],
                    'highlights': [], 'gaps': [], 'advice': '',
                    'match_detail': {},
                    'raw': '', 'warnings': [], 'error': f'{type(e).__name__}: {e}',
                    'elapsed_ms': 0, 'attempts': 0,
                    'prompt_version': config.LLM_PROMPT_VERSION,
                }
            done += 1
            if progress:
                progress(done, total, jobs[done - 1] if done <= len(jobs) else None)

    return results


# ============================================================
# 独立测试入口
# ============================================================

if __name__ == '__main__':
    import sys
    import warnings
    warnings.filterwarnings('ignore')
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

    from core.parser import parse_resume
    from core.job_analyzer import analyze_jd_file

    job_file = 'jobs/JD-影刀RPA自动化搭建工程师（电商）.txt'
    resume_file = 'resumes/高-周世杰-RPA电商目标岗位匹配.pdf'

    job_text = open(job_file, encoding='utf-8').read()
    profile = analyze_jd_file(job_file)
    resume_text = parse_resume(resume_file)['raw_text']

    scorer = LLMScorer()
    r = scorer.score(job_text, resume_text, len(profile['effective_core']))

    print('=' * 60)
    print(f"状态: {r['status']}  得分: {r['score']}  耗时: {r['elapsed_ms']}ms  "
          f"尝试: {r['attempts']}次")
    print('=' * 60)
    if r['ok']:
        print('维度得分:')
        for k, v in r['dimensions'].items():
            print(f'  {k:<20} {v}/{DIM_MAX[k]}')
        print(f"命中技能: {r['matched_skills']}")
        print(f"缺失技能: {r['missing_skills']}")
        print(f"亮点: {r['highlights']}")
        print(f"差距: {r['gaps']}")
        print(f"建议: {r['advice']}")
    else:
        print(f"失败原因: {r['error']}")
    if r['warnings']:
        print(f"警告: {r['warnings']}")
