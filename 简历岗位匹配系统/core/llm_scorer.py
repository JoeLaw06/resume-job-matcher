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

SCORE_PROMPT_TEMPLATE = """你是招聘匹配专家。请评估候选人与岗位的匹配度，严格输出 JSON。

岗位信息：
{job_text}

候选人简历：
{resume_text}

评分标准（总分100）：
- 技能匹配度 40分：岗位要求的技能，候选人掌握多少
- 经历相关度 25分：项目/实习与岗位业务的贴合程度
- 学历门槛 15分：是否满足岗位学历要求
- 岗位理解 20分：候选人对岗位职责的理解与准备程度

输出要求：
- 必须输出且仅输出一个 JSON 对象
- 字段名固定为 total, skill_score, experience_score, education_score, understanding_score, matched_skills, missing_skills, highlights, gaps, advice
- total 为 0-100 的整数，等于四个维度分之和
- skill_score 为 0-40 整数，experience_score 为 0-25 整数，education_score 为 0-15 整数，understanding_score 为 0-20 整数
- matched_skills / missing_skills / highlights / gaps 为字符串数组
- advice 为字符串
- 不要输出 JSON 以外的任何文字

JSON 结构示例（数值为结构示意，必须依据实际简历判断，不要照抄）：
{{"total": 78, "skill_score": 32, "experience_score": 18, "education_score": 15, "understanding_score": 13, "matched_skills": ["例：影刀RPA"], "missing_skills": ["例：电商业务经验"], "highlights": ["例：有自动化流程项目经验"], "gaps": ["例：缺少行业经验"], "advice": "例：建议补充电商场景实践"}}"""

# 四个维度的满分，校验与自动补全时用
DIM_MAX = {
    'skill_score': 40,
    'experience_score': 25,
    'education_score': 15,
    'understanding_score': 20,
}

# 必需的字符串数组字段
LIST_FIELDS = ['matched_skills', 'missing_skills', 'highlights', 'gaps']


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

    # 规则1：岗位要求多门技能，但技能分为 0 → 疑似照抄
    if job_skill_count > config.LLM_SUSPECT_SKILL_THRESHOLD and skill_score == 0:
        return False, (f'疑似照抄模板：岗位要求 {job_skill_count} 项技能，'
                       f'但技能得分返回 0')

    # 规则2：四维全为 0
    if all(int(data.get(f, 0) or 0) == 0 for f in DIM_MAX):
        return False, '四个维度得分全为 0，疑似未实际评估'

    # 规则3：总分为 0 但有命中技能 → 自相矛盾
    if int(data.get('total', 0) or 0) == 0 and data.get('matched_skills'):
        return False, '总分为 0 但存在命中技能，逻辑矛盾'

    return True, ''


# ============================================================
# 核心：调用与评分
# ============================================================

class LLMScorer:
    """LLM 语义评分器。"""

    def __init__(self):
        self._client = None
        self._api_unavailable = False   # API 不可用标记，避免反复重试

    def _get_client(self):
        """惰性创建客户端。API Key 未配置时返回 None。"""
        if self._client is not None:
            return self._client
        if not config.API_KEY:
            return None
        try:
            from openai import OpenAI
            self._client = OpenAI(
                api_key=config.API_KEY,
                base_url=config.API_BASE_URL,
                timeout=config.LLM_SCORE_TIMEOUT,
            )
        except Exception:
            return None
        return self._client

    def _call_api(self, prompt, temperature=None, max_tokens=None):
        """
        调用一次 API，返回 (raw_text, usage) 或抛异常。
        """
        client = self._get_client()
        if client is None:
            raise RuntimeError('API Key 未配置或客户端创建失败')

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
                })
                result['elapsed_ms'] = int((time.time() - t0) * 1000)
                return result

            except Exception as e:
                last_error = f'{type(e).__name__}: {str(e)[:200]}'
                # 明确的不可恢复错误（Key 错误、余额不足）不再重试
                msg = str(e)
                if '1113' in msg or 'invalid api key' in msg.lower():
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
