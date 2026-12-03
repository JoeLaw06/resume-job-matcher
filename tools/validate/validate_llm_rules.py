# -*- coding: utf-8 -*-
"""
tools/validate_llm_rules.py —— AI 语义通道「防线 4」业务规则回归测试

【为什么需要这个文件】
2026-10-22 实测发现一个**误伤项目亮点功能**的真 bug：

    防线4 规则1 原判据 = 「岗位技能数 > 阈值 且 skill_score == 0 → 疑似照抄模板」

但「skill_score == 0」有两种截然不同的成因：
    A. 照抄 Prompt 里的全 0 示例   → 无效输出，应拦截
    B. 真实评估出「全都不匹配」     → **有效结论，应放行**

实测案例：大数据运维简历投 Cocos 游戏开发岗（跨领域），
模型逐条核验后判定完全不符，四维全给 0（**这是正确结论**），
并输出了 11 条缺失技能、8 条差距对照句、一段可执行建议 —— 诊断质量很高。
但因为 skill_score == 0，被规则1 判成「疑似照抄模板」→ 重试 → 降级，
报告页显示「AI 不可用」，把项目最亮的功能整个丢掉了。

修复：加「有无诊断内容」这个判据。
    照抄模板 = 全 0 **且诊断内容全空**（gaps/missing/highlights/advice 都空）
    真实评估 = 全 0 **但诊断内容详实**

【这个文件的作用】
把上述判据固化成可重复执行的回归测试：
  · 修 bug 时不能把 v1.0 时代真抓到的「照抄题目上限」样本放过去
  · 修 bug 时不能引入新的误伤
每次改 core/llm_scorer.py 的业务规则后跑一遍。

【用法】
    venv\\Scripts\\python.exe tools\\validate_llm_rules.py
"""

import json
import os
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

from core.llm_scorer import check_business_rules, validate_and_fix  # noqa: E402

passed = []
failed = []


def check(name, condition, detail=''):
    if condition:
        passed.append(name)
        print(f'  [PASS] {name}')
    else:
        failed.append(name)
        print(f'  [FAIL] {name}  {detail}')


# ============================================================
# 样本库
# ============================================================
# 样本 A —— 真实跨领域不匹配（2026-10-22 截图那次，id=226 的原始返回）
# 特征：四维全 0，但 missing_skills / gaps / advice 都详实
SAMPLE_REAL_ZERO = {
    'total': 0, 'skill_score': 0, 'experience_score': 0,
    'education_score': 0, 'understanding_score': 0,
    'matched_skills': [],
    'missing_skills': ['Cocos Creator开发', 'TypeScript/JavaScript', '游戏模块设计'],
    'highlights': [],
    'gaps': ['岗位要求Cocos Creator开发经验，但简历中无相关经验',
             '岗位要求TypeScript/JavaScript熟练使用，但简历中无相关技能描述'],
    'advice': '整体不符合岗位要求，缺乏游戏开发相关经验和技能。建议候选人补充游戏开发相关项目经验。',
    'match_detail': {'skill_score': '0/40', 'experience_score': '0/25',
                     'education_score': '0/15', 'understanding_score': '0/20'},
}

# 样本 B —— v1.0「照抄题目上限」真样本（2026-10-21 实测抓到的 id=104）
# 特征：education/understanding 双满分，gaps/missing 空
#      但 highlights 有 7 条真实证据、advice 完整 —— 说明模型确实做了评估，
#      只是「差距分析」这一项没做
SAMPLE_COPIED_MAX = {
    'total': 85, 'skill_score': 30, 'experience_score': 20,
    'education_score': 15, 'understanding_score': 20,
    'matched_skills': ['Python', '影刀RPA', 'Coze'],
    'missing_skills': [],
    'highlights': ['精通Coze，能独立承担相关模块的设计与实现',
                   '熟练使用影刀RPA，能独立承担相关模块的设计与实现'],
    'gaps': [],
    'advice': '整体符合岗位要求，技能和经验方面表现良好。建议持续关注行业动态。',
    'match_detail': {'skill_score': '30/40', 'experience_score': '20/25',
                     'education_score': '15/15', 'understanding_score': '20/20'},
}

# 样本 C —— 真·照抄全 0 模板（所有诊断字段全空）
SAMPLE_COPIED_ZERO = {
    'total': 0, 'skill_score': 0, 'experience_score': 0,
    'education_score': 0, 'understanding_score': 0,
    'matched_skills': [], 'missing_skills': [], 'highlights': [],
    'gaps': [], 'advice': '',
    'match_detail': {},
}

# 样本 D —— 真实完美匹配（四维不可能全 0，但保留作边界对照）
# 特征：gaps/missing 空（确实满足所有要求），但 highlights/advice 详实
SAMPLE_PERFECT = {
    'total': 90, 'skill_score': 36, 'experience_score': 22,
    'education_score': 15, 'understanding_score': 17,
    'matched_skills': ['Python', '影刀RPA'],
    'missing_skills': [],
    'highlights': ['精通影刀RPA，完成3条流程自动化上线'],
    'gaps': [],
    'advice': '整体高度匹配。建议投递时突出自动化落地经验。',
    'match_detail': {'skill_score': '36/40'},
}


# ============================================================
# 一、防线 4 业务规则的行为判定
# ============================================================
print('\n[1] 防线4 业务规则（check_business_rules）')

# A. 真实 0 分 + 有诊断 → 必须放行（这是本次修复的核心）
ok, msg = check_business_rules(SAMPLE_REAL_ZERO, 4)
check('真实0分+有诊断 → 放行（不再误判为照抄）', ok, f'实际拦下：{msg}')

# B. v1.0 照抄题目上限 → 必须仍然拦下（不能把真 bug 的防线拆了）
ok, msg = check_business_rules(SAMPLE_COPIED_MAX, 4)
check('v1.0照抄题目上限 → 仍被拦截', not ok, f'实际放行了：{msg}')

# C. 真·照抄全 0 模板（诊断全空）→ 必须拦下
ok, msg = check_business_rules(SAMPLE_COPIED_ZERO, 4)
check('真·照抄全0模板（诊断全空）→ 被拦截', not ok, f'实际放行了：{msg}')

# D. 真实完美匹配 → 放行
ok, msg = check_business_rules(SAMPLE_PERFECT, 4)
check('真实完美匹配 → 放行', ok, f'实际拦下：{msg}')

# E. 边界：全 0 且全空，岗位技能数低于阈值 → 规则2 仍应拦
#    （规则2 的判据是「模型什么都没产出」，与技能数无关）
ok, msg = check_business_rules(SAMPLE_COPIED_ZERO, 1)
check('全0全空（技能数=1）→ 规则2 仍拦截', not ok, f'实际放行了：{msg}')

# F. 边界：全 0 但有 advice（最小诊断信号）→ 放行
minimal_diag = dict(SAMPLE_COPIED_ZERO)
minimal_diag['advice'] = '岗位要求与简历背景差距较大，建议评估是否调整投递方向。'
ok, msg = check_business_rules(minimal_diag, 4)
check('全0但有advice → 放行（最小诊断信号也算评估）', ok, f'实际拦下：{msg}')

# G. 边界：全 0 但只有 highlights → 放行
hl_only = dict(SAMPLE_COPIED_ZERO)
hl_only['highlights'] = ['简历中提到的一次实习经历']
ok, msg = check_business_rules(hl_only, 4)
check('全0但有highlights → 放行', ok, f'实际拦下：{msg}')

# H. 规则3（自相矛盾）不受本次修改影响
contradict = dict(SAMPLE_PERFECT)
contradict['total'] = 0
contradict['skill_score'] = 0
ok, msg = check_business_rules(contradict, 4)
check('规则3：总分0但有命中技能 → 仍被拦截', not ok, f'实际放行了：{msg}')


# ============================================================
# 二、防线 3 字段级校验（确认没被波及）
# ============================================================
print('\n[2] 防线3 字段级校验（validate_and_fix）')

passed3, fixed3, warns = validate_and_fix(SAMPLE_REAL_ZERO)
check('防线3 通过（合法 JSON 不被拒）', passed3)
check('total 按四维之和重算 = 0', fixed3['total'] == 0, f'实际 {fixed3["total"]}')
check('missing_skills 保留 3 条', len(fixed3['missing_skills']) == 3,
      f'实际 {len(fixed3["missing_skills"])}')
check('gaps 保留 2 条', len(fixed3['gaps']) == 2, f'实际 {len(fixed3["gaps"])}')
check('match_detail 保留四维依据', len(fixed3['match_detail']) == 4,
      f'实际 {len(fixed3["match_detail"])}')
check('原始诊断内容未被篡改',
      fixed3['advice'].startswith('整体不符合岗位要求'),
      fixed3['advice'][:40])

# 非字典 → 拒
passed3b, _, _ = validate_and_fix('not a dict')
check('非 dict 输入被拒绝', not passed3b)

# 字段缺失 → 补 0 并告警
passed3c, fixed3c, warns3c = validate_and_fix({'total': 50})
check('字段缺失时补 0 并告警', passed3c and len(warns3c) >= 4,
      f'告警数 {len(warns3c)}')


# ============================================================
# 三、与真实历史样本的联动校验
# ============================================================
print('\n[3] 真实历史样本（读数据库）')

# 【为什么有两个候选路径】
# 开发态：<项目>/data/resume_match.db（含全部历史记录）
# 打包态：种子库在 <_internal>/data/，但**开发残留记录已被清空**
#         （见 tools/build_seed_db.py 与 D-063），
#         所以打包态读种子库拿不到历史样本 —— 这一段会跳过。
# 真正的历史样本在演示机的可写库 %LOCALAPPDATA%\ResumeJobMatcher\data\ 下。
import config as _config

_db_candidates = [
    os.path.join(BASE_DIR, 'data', 'resume_match.db'),
    os.path.join(_config.DATA_FOLDER, 'resume_match.db'),
]
db_path = next((p for p in _db_candidates if os.path.exists(p)), None)

if not db_path:
    print('  [SKIP] 未找到数据库文件，跳过历史样本联动校验')
else:
    print(f'  数据库：{db_path}')
    import sqlite3
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row

    # 2026-10-22 截图那次的原始返回 → 修好后应放行
    row = conn.execute(
        "SELECT llm_detail FROM match_records WHERE id=226").fetchone()
    if row and row['llm_detail']:
        d = json.loads(row['llm_detail'])
        ok, msg = check_business_rules(d, 4)
        check('历史 id=226（截图那次）→ 修复后放行', ok, f'实际拦下：{msg}')
    else:
        print('  [SKIP] 无 id=226（干净种子库不含历史记录）')

    # v1.0 真照抄样本 → 仍应拦下
    row = conn.execute(
        "SELECT llm_detail FROM match_records WHERE id=104").fetchone()
    if row and row['llm_detail']:
        d = json.loads(row['llm_detail'])
        ok, msg = check_business_rules(d, 4)
        check('历史 id=104（v1.0真照抄）→ 仍拦截', not ok, f'实际放行了：{msg}')
    else:
        print('  [SKIP] 无 id=104（干净种子库不含历史记录）')

    # 全量扫描：历史上所有「疑似照抄」的记录，修复后应全部放行
    #
    # 【注意：这里只针对「规则1/规则2 误伤」这一类】
    # 历史上有两种「疑似照抄」：
    #   · 规则1 命中（技能分为 0）→ 真实 0 分，修复后应放行
    #   · 规则4 命中（多个维度给满分）→ v1.0 照抄上限真样本，**必须继续拦下**
    # 断言写成「全部放行」会误报 —— 那是把规则4 的防线拆了。
    # 正确判据：修复后仍被拦的，必须是命中规则4（满维度）的样本。
    rows = conn.execute(
        "SELECT id, llm_detail, fusion_note FROM match_records "
        "WHERE llm_status='failed' AND llm_detail != ''").fetchall()
    if not rows:
        # 打包态的干净种子库里没有历史失败记录（开发残留已被清空，见 D-063）
        print('  [SKIP] 该数据库无历史失败记录（干净种子库），跳过全量扫描')
    else:
        wrongly_rejected = []
        for r in rows:
            d = json.loads(r['llm_detail'])
            ok, msg = check_business_rules(d, 4)
            if not ok:
                # 仍被拦 → 必须是「多维度给满分」的照抄上限样本
                full_dims = sum(
                    1 for f, mx in (('skill_score', 40), ('experience_score', 25),
                                    ('education_score', 15), ('understanding_score', 20))
                    if int(d.get(f, 0) or 0) >= mx)
                if full_dims < 2:
                    wrongly_rejected.append((r['id'], msg))
        check(f'历史上 {len(rows)} 条失败记录：无「真实0分」被误伤',
              not wrongly_rejected, f'仍被误伤：{wrongly_rejected}')
    conn.close()


# ============================================================
# 汇总
# ============================================================
print('\n' + '=' * 66)
print(f'  通过 {len(passed)} 项，失败 {len(failed)} 项')
print('=' * 66)
if failed:
    for f in failed:
        print(f'  [FAIL] {f}')
    sys.exit(1)
print('防线4 业务规则回归测试通过。')
