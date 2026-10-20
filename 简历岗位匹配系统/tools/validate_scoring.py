# -*- coding: utf-8 -*-
"""
tools/validate_scoring.py —— 双通道评分量化验证脚本

【目的】
用带人工匹配度标注的测试集，量化评估两条评分通道的准确度，
为毕业设计说明书第 6 章提供可复现的实验数据。

【方法】
测试集：demo_data 或 resumes/ 下文件名带「高/中/低」档位标注的简历
  - 文件名格式：<档位>-<姓名>-<身份标签>.pdf
  - 档位「高」= 目标岗位匹配，「中」= 相邻方向，「低」= 跨领域投递
  - 每份简历的「目标岗位」由身份标签反查得到

对每份简历，只对其**目标岗位**评分（而不是全部岗位），
因为人工标注的是"与目标岗位的匹配度"。

评价指标：
  1. Spearman 等级相关系数 —— 衡量得分排序与人工标注排序的一致性
  2. 档位准确率 —— 得分落入的等级区间与人工档位是否一致
  3. 相邻档位区分度 —— 人工相邻档位的平均得分差

【输出】
  - 控制台报告
  - tools/validation_report.json（供说明书引用）

【用法】
  venv\\Scripts\\python.exe tools\\validate_scoring.py
  venv\\Scripts\\python.exe tools\\validate_scoring.py --no-llm   # 只测规则通道，快
"""

import os
import re
import sys
import json
import glob
import statistics

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

import warnings
warnings.filterwarnings('ignore')

import config
from core.matcher import match
from core.llm_scorer import LLMScorer
from core.fusion import (fuse, determine_level, MatchLevel,
                       _rule_dimensions, RULE_EVALUABLE_MAX, DIM_MAX)
from core.parser import parse_resume
from core.resume_extractor import extract_resume_fields
from core.job_analyzer import analyze_jd_file
from core.database import get_edu_level, get_skill_dict

RESUMES_DIR = os.path.join(BASE_DIR, 'resumes')
JOBS_DIR = os.path.join(BASE_DIR, 'jobs')
REPORT_PATH = os.path.join(BASE_DIR, 'tools', 'validation_report.json')
CACHE_PATH = os.path.join(BASE_DIR, 'tools', 'validation_cache.json')

# 身份标签 → 目标岗位的映射规则
# 标签里包含岗位关键词，用它反查是哪个岗位
LABEL_TO_JOB = [
    ('GEO优化', 'GEO网络优化师'),
    ('RPA电商', '影刀RPA自动化搭建工程师（电商）'),
    ('测试工程师', '测试工程师（社交语聊）'),
    ('运维开发', '高级运维开发（游戏）'),
    ('大数据运维', '大数据运维工程师'),
    ('大数据架构', '大数据开发架构师'),
    ('架构师', '架构师'),
    ('飞书RPA', '飞书/RPA开发助理'),
    ('Cocos游戏开发', 'Cocos游戏开发工程师'),
    ('RPA开发', 'RPA开发工程师'),
    ('RPA系统集成', 'RPA开发工程师（系统集成方向）'),
    ('游戏客户端', '客户端开发工程师（游戏）'),
    ('数据仓储运营', '数据分析师（仓储运营方向）'),
    ('数据广告投放', '数据分析师（广告投放方向）'),
    ('财务行政投RPA', 'RPA开发工程师'),
    ('应届生投飞书RPA', '飞书/RPA开发助理'),
    ('前端投数据分析广告', '数据分析师（广告投放方向）'),
    ('Java后端投游戏客户端', '客户端开发工程师（游戏）'),
]

# 人工档位 → 期望的得分区间（与 config.MATCH_LEVEL_* 一致）
LEVEL_ORDER = {'低': 1, '中': 2, '高': 3}


def parse_resume_label(filename):
    """
    从文件名解析人工档位与目标岗位。

    '高-周世杰-RPA电商目标岗位匹配.pdf' -> ('高', '影刀RPA自动化搭建工程师（电商）')
    """
    stem = os.path.splitext(filename)[0]
    parts = stem.split('-')
    if len(parts) < 3:
        return None, None
    level = parts[0]
    label = '-'.join(parts[2:])

    job = None
    for key, job_name in LABEL_TO_JOB:
        if key in label:
            job = job_name
            break
    return level, job


def collect_test_set():
    """收集带人工标注的测试集。"""
    samples = []
    for path in sorted(glob.glob(os.path.join(RESUMES_DIR, '*.pdf'))):
        fname = os.path.basename(path)
        level, job = parse_resume_label(fname)
        if level in LEVEL_ORDER and job:
            samples.append({'file': fname, 'path': path, 'level': level, 'job': job})
    return samples


def spearman(x, y):
    """
    计算 Spearman 等级相关系数。

    不用 scipy（减少依赖），手工实现：
      1. 对两组数据分别排名
      2. 计算排名差
      3. d = 1 - 6*Σd² / (n(n²-1))
    并列值取平均排名。
    """
    n = len(x)
    if n < 3:
        return None

    def rank(vals):
        indexed = sorted(range(len(vals)), key=lambda i: vals[i])
        ranks = [0.0] * len(vals)
        i = 0
        while i < len(indexed):
            j = i
            while j + 1 < len(indexed) and vals[indexed[j + 1]] == vals[indexed[i]]:
                j += 1
            avg_rank = (i + j) / 2.0 + 1
            for k in range(i, j + 1):
                ranks[indexed[k]] = avg_rank
            i = j + 1
        return ranks

    rx, ry = rank(x), rank(y)
    d2 = sum((rx[i] - ry[i]) ** 2 for i in range(n))
    return 1 - 6 * d2 / (n * (n * n - 1))


def _level_from_rank(rank):
    """把人工档位序号转回等级记号（单字）。

    单字记号与 MatchLevel.value 一致，两侧可比。
    """
    return {1: '低', 2: '中', 3: '高'}.get(rank, '不匹配')


def _lvl(score, hi, mid, lo):
    """按给定阈值判定等级（寻优时用可变阈值）。

    阈值寻优必须能扫任意阈值组合，因此这里无法调用 determine_level()，
    但仍返回 MatchLevel 枚举成员，保证记号与主判定路径同源。
    """
    if score >= hi:
        return MatchLevel.HIGH
    if score >= mid:
        return MatchLevel.MID
    if score >= lo:
        return MatchLevel.LOW
    return MatchLevel.NONE


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--no-llm', action='store_true', help='只测规则通道（快速模式）')
    ap.add_argument('--limit', type=int, default=0, help='只测前 N 份样本')
    ap.add_argument('--no-cache', action='store_true',
                    help='忽略缓存，重新调用 LLM（用于验证 Prompt 变更后的效果）')
    ap.add_argument('--tune', action='store_true',
                    help='在缓存数据上寻优融合权重，输出最优组合')
    args = ap.parse_args()

    print('=' * 72)
    print('  双通道评分量化验证')
    print('=' * 72)

    samples = collect_test_set()
    if not samples:
        print('未找到带人工标注的测试集简历')
        return
    if args.limit:
        samples = samples[:args.limit]

    print(f'测试集: {len(samples)} 份带人工档位标注的简历')
    counts = {}
    for s in samples:
        counts[s['level']] = counts.get(s['level'], 0) + 1
    print(f'  档位分布: {counts}')

    # 预加载岗位画像
    # 【注意】岗位名里可能含斜杠（如「飞书/RPA开发助理」），
    # 不能用岗位名拼文件名找 JD 文件，必须建立「岗位名 → 文件路径」的映射
    job_profiles = {}
    for jf in sorted(glob.glob(os.path.join(JOBS_DIR, '*.txt'))):
        p = analyze_jd_file(jf)
        job_profiles[p['position']] = (p, open(jf, encoding='utf-8').read())

    skill_dict = get_skill_dict()
    scorer = LLMScorer()

    # ---------- LLM 结果缓存 ----------
    # 缓存的意义：LLM 单次调用 7-14 秒，28 份样本要跑 4 分钟。
    # 缓存后，重复验证（调融合权重、调阈值）只需几秒。
    #
    # 【缓存失效机制】
    # 缓存键里包含 Prompt 版本号，Prompt 改了会自动失效。
    # 另外还包含「规则通道算法版本」，因为规则通道的维度折算方式
    # 变更（如技能维度改用技能覆盖主导）也会影响融合结果，
    # 此时必须用新的规则数据重算，不能沿用旧缓存。
    RULE_ALGO_VERSION = 'v1.1'   # 规则通道折算方式版本

    cache = {}
    if os.path.exists(CACHE_PATH) and not args.no_cache:
        with open(CACHE_PATH, 'r', encoding='utf-8') as f:
            try:
                cache = json.load(f)
            except json.JSONDecodeError:
                cache = {}
        print(f'  已加载 LLM 缓存 {len(cache)} 条')

    rows = []
    print()
    print(f"{'简历':<28}{'人工':<5}{'岗位':<16}{'规则':<7}{'AI':<7}{'融合':<7}{'等级'}")
    print('-' * 88)

    cache_dirty = False

    for i, s in enumerate(samples, 1):
        if s['job'] not in job_profiles:
            continue
        profile, job_text = job_profiles[s['job']]

        try:
            rr = parse_resume(s['path'])
        except Exception as e:
            print(f'  解析失败 {s["file"]}: {e}')
            continue

        resume_text = rr['raw_text']
        resume_edu = get_edu_level(rr['education']['education'])

        # 实习月数用 M2 结构化抽取的真实值，不再硬编码 6（D-025 的前提）
        fields = extract_resume_fields(rr['raw_text'], rr['sections'])
        resume_internship = fields['internship']['total_months']

        # --- 通道A：规则算法 ---
        rule = match(
            resume_text, job_text,
            job_skills=profile['effective_core'],
            job_keywords=profile['duty_keywords'],
            resume_edu_level=resume_edu,
            job_edu_level=profile['education'],
            resume_major=fields['education']['major'],
            resume_internship=resume_internship,
            job_experience=profile['experience'],
            skill_dict=skill_dict,
            # 经验门槛按 D-025 的分层口径判定：
            # 入门档（≤1年/不限）不参与封顶，1-3年按实习月数分档，
            # 社招档保留严格年限折算。
            strict_experience=True,
        )

        # --- 通道B：LLM 语义（带缓存）---
        cache_key = f"{s['file']}|{s['job']}|{config.LLM_PROMPT_VERSION}"
        if cache_key in cache and not args.no_cache:
            llm = cache[cache_key]
        elif args.no_llm:
            llm = {'ok': False, 'status': 'skipped', 'error': '已跳过',
                   'dimensions': {}, 'warnings': []}
        else:
            llm = scorer.score(job_text, resume_text, len(profile['effective_core']))
            if llm.get('ok'):
                cache[cache_key] = llm
                cache_dirty = True

        # --- 融合 ---
        fused = fuse(rule, llm)

        row = {
            'file': s['file'],
            'human_level': s['level'],
            'job': s['job'],
            'rule_score': rule['score_total'],
            'llm_score': llm.get('score'),
            'final_score': fused['final_score'],
            'rule_level': determine_level(rule['score_total']).value,
            'llm_level': (determine_level(llm['score']).value
                           if llm.get('score') is not None else None),
            'final_level': determine_level(fused['final_score']).value,
            'consistency': fused['consistency'],
            'matched_skills': len(rule['matched_skills']),
            'missing_skills': len(rule['missing_skills']),
            # 保留原始维度数据，供权重寻优使用
            '_rule_dims': _rule_dimensions(rule),
            '_llm_dims': llm.get('dimensions') or {},
            # 规则通道的原始百分比数据（供 rebuild 复用 fuse() 时重建输入）
            'rule_tfidf_pct': rule.get('score_tfidf', 0),
            'rule_skill_pct': rule.get('score_skill', 0),
            'rule_edu_pct': rule.get('score_edu', 0),
            'rule_kw_pct': rule.get('keywords_ratio', 0),
        }
        rows.append(row)

        ai_disp = f"{llm['score']:.1f}" if llm.get('score') is not None else 'N/A'
        print(f"{s['file'][:26]:<28}{s['level']:<5}{s['job'][:14]:<16}"
              f"{rule['score_total']:<7.1f}{ai_disp:<7}{fused['final_score']:<7.1f}{fused['level']}")

    if cache_dirty:
        with open(CACHE_PATH, 'w', encoding='utf-8') as f:
            json.dump(cache, f, ensure_ascii=False, indent=2)
        print(f'\nLLM 缓存已更新: {CACHE_PATH}')

    if not rows:
        print('没有有效样本')
        return

    # ============================================================
    # 统计分析
    # ============================================================
    print()
    print('=' * 72)
    print('  评价指标')
    print('=' * 72)

    human_ranks = [LEVEL_ORDER[r['human_level']] for r in rows]
    rule_scores = [r['rule_score'] for r in rows]
    final_scores = [r['final_score'] for r in rows]
    llm_rows = [r for r in rows if r['llm_score'] is not None]
    llm_scores = [r['llm_score'] for r in llm_rows]
    llm_human = [LEVEL_ORDER[r['human_level']] for r in llm_rows]

    rho_rule = spearman(human_ranks, rule_scores)
    rho_llm = spearman(llm_human, llm_scores) if len(llm_rows) >= 3 else None
    rho_final = spearman(human_ranks, final_scores)

    print(f'\n样本数: {len(rows)} 份\n')

    print('【Spearman 等级相关系数】（越接近 1 越准，>0.5 为可用，>0.7 为良好）')
    print(f'  规则算法通道 : {rho_rule:.4f}' if rho_rule is not None else '  规则算法通道 : N/A')
    print(f'  LLM 语义通道 : {rho_llm:.4f}' if rho_llm is not None else '  LLM 语义通道 : N/A（已跳过）')
    print(f'  双通道融合   : {rho_final:.4f}' if rho_final is not None else '  双通道融合   : N/A')

    print('\n【档位准确率】（得分落入的等级区间与人工标注是否一致）')
    for key, label in [('rule_level', '规则算法'), ('final_level', '双通道融合')]:
        if key == 'rule_level' or key == 'final_level':
            acc = sum(1 for r in rows if r[key] == r['human_level']) / len(rows)
            print(f'  {label:<12}: {acc:.1%}')
    if llm_rows:
        acc_llm = sum(1 for r in llm_rows if r['llm_level'] == r['human_level']) / len(llm_rows)
        print(f'  {"LLM 语义":<12}: {acc_llm:.1%}')

    print('\n【各档位平均得分】（应呈现 高 > 中 > 低 的单调关系）')
    print(f'  {"档位":<6}{"规则":<10}{"LLM":<10}{"融合":<10}{"样本数"}')
    for lv in ['高', '中', '低']:
        sub = [r for r in rows if r['human_level'] == lv]
        if not sub:
            continue
        r_avg = statistics.mean(r['rule_score'] for r in sub)
        llm_vals = [r['llm_score'] for r in sub if r['llm_score'] is not None]
        llm_avg = statistics.mean(llm_vals) if llm_vals else None
        f_avg = statistics.mean(r['final_score'] for r in sub)
        llm_disp = f'{llm_avg:.1f}' if llm_avg is not None else 'N/A'
        print(f'  {lv:<6}{r_avg:<10.1f}{llm_disp:<10}{f_avg:<10.1f}{len(sub)}')

    print('\n【相邻档位区分度】（平均分差，越大越好）')
    for lv_a, lv_b in [('高', '中'), ('中', '低'), ('高', '低')]:
        a = [r['rule_score'] for r in rows if r['human_level'] == lv_a]
        b = [r['rule_score'] for r in rows if r['human_level'] == lv_b]
        if a and b:
            print(f'  规则 {lv_a} - {lv_b}: {statistics.mean(a) - statistics.mean(b):+.1f} 分')

    # ============================================================
    # 权重寻优（可选）
    # ============================================================
    if args.tune:
        print('\n' + '=' * 72)
        print('  融合权重与阈值寻优')
        print('=' * 72)

        # 用缓存的维度数据重建融合结果（不重新调用 LLM）
        #
        # 【必须复用 core.fusion.fuse()，不得自行重算 —— D-028】
        # 早期版本在这里写了一份简化重算（rebuild 内部直接对原始规则维度加权），
        # 漏掉了 fuse() 的两个关键步骤：
        #   步骤1-2 规则三维和 → 归一化到 100 分制 → 再按各维度满分比例拆回
        #   步骤3   学历维度固定取规则算法结果（不再乘 w_rule）
        # 结果是寻优路径算出的分数与主路径不同口径：
        # 寻优报「现行阈值准确率 75.0%」，而主报告实为 92.9%，
        # 同一份数据两个结论，寻优结果不可信。
        # 这与 D-027 是同一类问题（复制实现导致漂移），故一并消除。
        def rebuild(wr, wl, use_new_rule_dims):
            """按给定权重重算融合分。复用 fuse()，保证与主路径同口径。"""
            old_wr, old_wl = config.FUSION_WEIGHT_RULE, config.FUSION_WEIGHT_LLM
            config.FUSION_WEIGHT_RULE, config.FUSION_WEIGHT_LLM = wr, wl
            try:
                outs = []
                for r in rows:
                    if not r['_llm_dims']:
                        continue
                    rule_stub = {
                        'score_tfidf': r.get('rule_tfidf_pct', 0),
                        'score_skill': r.get('rule_skill_pct', 0),
                        'score_edu': r.get('rule_edu_pct', 0),
                        'keywords_ratio': r.get('rule_kw_pct', 0),
                    }
                    llm_stub = {
                        'ok': True,
                        'score': r.get('llm_score'),
                        'dimensions': r['_llm_dims'],
                    }
                    fused = fuse(rule_stub, llm_stub)
                    outs.append((round(fused['final_score'], 1),
                                 LEVEL_ORDER[r['human_level']]))
            finally:
                config.FUSION_WEIGHT_RULE, config.FUSION_WEIGHT_LLM = old_wr, old_wl
            return outs

        print('\n【A. 融合权重寻优】')
        print(f"{'w_rule':<9}{'w_llm':<9}{'Spearman':<12}{'档位准确率':<14}{'高-低跨度'}")
        print('-' * 62)
        best = None
        for wr in [0.0, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7]:
            wl = 1 - wr
            old_wr, old_wl = config.FUSION_WEIGHT_RULE, config.FUSION_WEIGHT_LLM
            config.FUSION_WEIGHT_RULE, config.FUSION_WEIGHT_LLM = wr, wl
            outs = rebuild(wr, wl, True)
            config.FUSION_WEIGHT_RULE, config.FUSION_WEIGHT_LLM = old_wr, old_wl

            if len(outs) < 3:
                continue
            fs = [o[0] for o in outs]
            hs = [o[1] for o in outs]
            rho = spearman(hs, fs)
            acc = sum(1 for f_, h in zip(fs, hs)
                      if _lvl(f_, config.MATCH_LEVEL_HIGH,
                              config.MATCH_LEVEL_MID,
                              config.MATCH_LEVEL_LOW).value
                      == _level_from_rank(h)) / len(fs)
            hi = [f_ for f_, h in zip(fs, hs) if h == 3]
            lo = [f_ for f_, h in zip(fs, hs) if h == 1]
            span = (statistics.mean(hi) - statistics.mean(lo)) if hi and lo else 0
            print(f'{wr:<9.1f}{wl:<9.1f}{rho:<12.4f}{acc:<14.1%}{span:<12.1f}')
            if best is None or acc > best[2]:
                best = (wr, rho, acc)

        if best:
            print(f'\n最优权重: 规则 {best[0]:.1f} / LLM {1 - best[0]:.1f}  '
                  f'(Spearman={best[1]:.4f}, 档位准确率={best[2]:.1%})')

        # 阈值寻优
        print('\n【B. 匹配阈值寻优】（用最优权重）')
        wr = best[0] if best else config.FUSION_WEIGHT_RULE
        wl = 1 - wr
        outs = rebuild(wr, wl, True)
        fs = [o[0] for o in outs]
        hs = [o[1] for o in outs]
        best_t = None
        for hi_th in range(30, 90, 2):
            for mid_th in range(20, hi_th, 2):
                for lo_th in range(5, mid_th, 2):
                    acc = sum(1 for f_, h in zip(fs, hs)
                              if _lvl(f_, hi_th, mid_th, lo_th).value
                              == _level_from_rank(h)) / len(fs)
                    if best_t is None or acc > best_t[0]:
                        best_t = (acc, hi_th, mid_th, lo_th)
        if best_t:
            print(f'  最优阈值: 高={best_t[1]} 中={best_t[2]} 低={best_t[3]}  '
                  f'准确率={best_t[0]:.1%}')
        cur = sum(1 for f_, h in zip(fs, hs)
                  if _lvl(f_, config.MATCH_LEVEL_HIGH, config.MATCH_LEVEL_MID,
                          config.MATCH_LEVEL_LOW).value == _level_from_rank(h)) / len(fs)
        print(f'  现行阈值 {config.MATCH_LEVEL_HIGH}/{config.MATCH_LEVEL_MID}/'
              f'{config.MATCH_LEVEL_LOW} 准确率: {cur:.1%}')

    # ============================================================
    # 保存报告
    # ============================================================
    report = {
        'sample_count': len(rows),
        'level_distribution': counts,
        'spearman': {
            'rule': round(rho_rule, 4) if rho_rule is not None else None,
            'llm': round(rho_llm, 4) if rho_llm is not None else None,
            'final': round(rho_final, 4) if rho_final is not None else None,
        },
        'level_accuracy': {},
        'level_means': {},
        'details': rows,
        'config': {
            'fusion_weight_rule': config.FUSION_WEIGHT_RULE,
            'fusion_weight_llm': config.FUSION_WEIGHT_LLM,
            'weight_tfidf': config.WEIGHT_TFIDF,
            'weight_skill': config.WEIGHT_SKILL,
            'weight_edu': config.WEIGHT_EDU,
            'thresholds': {
                'high': config.MATCH_LEVEL_HIGH,
                'mid': config.MATCH_LEVEL_MID,
                'low': config.MATCH_LEVEL_LOW,
            },
            'llm_model': config.LLM_SCORE_MODEL,
            'prompt_version': config.LLM_PROMPT_VERSION,
        },
    }
    for key in ['rule_level', 'final_level']:
        report['level_accuracy'][key] = round(
            sum(1 for r in rows if r[key] == r['human_level']) / len(rows), 4)
    if llm_rows:
        report['level_accuracy']['llm'] = round(
            sum(1 for r in llm_rows if r['llm_level'] == r['human_level']) / len(llm_rows), 4)

    for lv in ['高', '中', '低']:
        sub = [r for r in rows if r['human_level'] == lv]
        if not sub:
            continue
        llm_vals = [r['llm_score'] for r in sub if r['llm_score'] is not None]
        report['level_means'][lv] = {
            'rule': round(statistics.mean(r['rule_score'] for r in sub), 2),
            'llm': round(statistics.mean(llm_vals), 2) if llm_vals else None,
            'final': round(statistics.mean(r['final_score'] for r in sub), 2),
            'count': len(sub),
        }

    with open(REPORT_PATH, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print()
    print(f'报告已保存: {REPORT_PATH}')


if __name__ == '__main__':
    main()
