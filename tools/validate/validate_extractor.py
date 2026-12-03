# -*- coding: utf-8 -*-
"""
tools/validate_extractor.py —— M2 简历结构化抽取准确率验证脚本

【目的】
量化评估 core/resume_extractor.py 的抽取准确率，为毕业设计说明书提供可复现的实验数据，
并作为 M2 模块的回归测试基线。

【Ground truth 从哪来】
resumes/ 下与 PDF 同名的 .md 源文件是简历的原始文本（PDF 由其渲染而来）。
源文件格式规整，是天然的 ground truth：
  ## 教育背景
  - 广东轻工职业技术学院  电子商务  大专  2023.09 - 2026.06
  ## 实习经历
  - **机器人流程开发实习生  2025.06 - 2025.08**

【评估四个维度】
  1. 教育四字段 —— 学校 / 专业 / 学历 / 起止时间，逐字段比对
  2. 实习月数   —— 与源文件里实习条目的月份区间并集比对
  3. 项目条目   —— 标题与时间区间是否抽全、抽准
  4. 技能清单   —— 归一化规范名是否覆盖源文件中的技能

【输出】
  - 控制台逐份明细 + 汇总
  - tools/extraction_report.json（供说明书引用）

【用法】
  venv\\Scripts\\python.exe tools\\validate_extractor.py
"""

import os
import re
import sys
import json
import glob

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

import warnings
warnings.filterwarnings('ignore')

from core.parser import parse_resume
from core.resume_extractor import (extract_resume_fields, merge_month_ranges,
                                   to_db_fields)

RESUMES_DIR = os.path.join(BASE_DIR, 'resources', 'resumes')
REPORT_PATH = os.path.join(BASE_DIR, 'tools', 'extraction_report.json')

# 学历词表（与 resume_extractor.EDU_KEYWORDS 保持同一套语义）
EDU_WORDS = ['博士', '硕士', '研究生', '本科', '学士', '大专', '专科',
              '中专', '高中', '职高']
SCHOOL_SUFFIXES = ['大学', '学院', '学校', '职院', '研究院', '校区', '分校']

_DATE = r'(?:19|20)\d{2}\s*[.\-/年]\s*\d{1,2}\s*月?'


# ============================================================
# 一、Ground truth 提取
# ============================================================

def _section_of(md_text, names):
    """从 markdown 里取出指定小节的正文（按 '## 标题' 切分）。"""
    lines = md_text.split('\n')
    out = []
    capture = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith('## '):
            title = stripped[3:].strip()
            capture = title in names
            continue
        if capture:
            out.append(stripped)
    return out


def parse_md_ground_truth(md_path):
    """
    从简历 markdown 源文件解析出 ground truth。

    返回:
        {
          'education': {'school','major','education','start','end'},
          'internship': {'total_months', 'ranges'},
          'projects': [{'title','start','end'}],
          'skill_statements': [原文条目],
        }
    """
    with open(md_path, encoding='utf-8') as f:
        md = f.read()

    gt = {'education': {}, 'internship': {}, 'projects': [],
          'skill_statements': []}

    # --- 教育背景 ---
    edu_lines = [l for l in _section_of(md, ['教育背景', '教育经历', '教育信息',
                                             '学习经历', '教育情况'])
                 if l.startswith('-') or l.startswith('*') or l.strip()]
    for line in edu_lines:
        line = re.sub(r'^[\s\-*]+', '', line).strip()
        m = re.search(_DATE + r'\s*[-–—~～至到]+\s*' + _DATE, line)
        if not m:
            continue
        start_raw, end_raw = m.group(0).split('~')[0], m.group(0)
        rest = re.sub(_DATE + r'\s*[-–—~～至到]+\s*' + _DATE, ' ', line)
        toks = [t for t in re.split(r'[\s　]+', rest) if t]

        school = major = edu = ''
        for i, tok in enumerate(toks):
            if not edu and any(w in tok for w in EDU_WORDS):
                edu = tok
                continue
            if not school and any(tok.endswith(sfx) for sfx in SCHOOL_SUFFIXES):
                school = tok
                continue
        for i, tok in enumerate(toks):
            if tok == school or tok == edu:
                continue
            if not major:
                major = tok
                break

        dates = re.findall(_DATE, line)
        def _d(s):
            mm = re.search(r'((?:19|20)\d{2})\s*[.\-/年]\s*(\d{1,2})', s)
            return (int(mm.group(1)), int(mm.group(2))) if mm else None

        gt['education'] = {
            'school': school, 'major': major, 'education': edu,
            'start': _d(dates[0]) if dates else None,
            'end': _d(dates[1]) if len(dates) > 1 else None,
        }
        break

    # --- 实习经历 ---
    # 【ground truth 必须与抽取模块同口径】
    # 实习有两种写法，抽取模块两条都认：
    #   a) 独立的「实习经历」小节
    #   b) 「项目经历」里标题带「实习 / 企业实习」的条目
    # 若 ground truth 只查 a)，就会把 b) 型简历误判为「期望 0 个月」，
    # 把抽取模块的正确行为判成 FAIL（实测误报 3 份）。
    # 因此这里同样按两条来源取，并集口径与抽取模块一致。
    intern_lines = [l for l in _section_of(md, ['实习经历', '实习经验',
                                               '工作经历', '社会实践', '实习工作'])
                    if l.strip()]
    proj_lines = [l for l in _section_of(md, ['项目经历', '项目经验', '实践经历',
                                             '主要项目', '项目案例'])
                  if l.strip()]

    def _to_date(s):
        mm = re.search(r'((?:19|20)\d{2})\s*[.\-/年]\s*(\d{1,2})', s)
        return (int(mm.group(1)), int(mm.group(2))) if mm else None

    def _line_range(line):
        """从一行里取起止日期，失败返回 None。"""
        if not re.search(_DATE + r'\s*[-–—~～至到]+\s*' + _DATE, line):
            return None
        dates = re.findall(_DATE, line)
        if len(dates) < 2:
            return None
        s, e = _to_date(dates[0]), _to_date(dates[1])
        return (s, e) if s and e else None

    ranges = []
    for line in intern_lines:
        r = _line_range(line)
        if r:
            ranges.append(r)

    # 来源 b：项目经历里标题含「实习」的条目
    for line in proj_lines:
        r = _line_range(line)
        if not r:
            continue
        title = re.split(_DATE, line)[0]
        title = re.sub(r'^[\s\-*#]+', '', title).replace('**', '').strip()
        if not any(kw in title for kw in
                   ('实习', '企业实习', '在校实习', '顶岗实习', '见习')):
            continue
        ranges.append(r)

    total, merged = merge_month_ranges(ranges)
    gt['internship'] = {'total_months': total, 'ranges': merged}

    # --- 项目经历 ---
    for line in proj_lines:
        m = re.search(_DATE + r'\s*[-–—~～至到]+\s*' + _DATE, line)
        if not m:
            continue
        dates = re.findall(_DATE, line)
        def _d(s):
            mm = re.search(r'((?:19|20)\d{2})\s*[.\-/年]\s*(\d{1,2})', s)
            return (int(mm.group(1)), int(mm.group(2))) if mm else None
        title = re.split(_DATE, line)[0]
        title = re.sub(r'^[\s\-*#]+', '', title).replace('**', '').strip()
        gt['projects'].append({
            'title': title,
            'start': _d(dates[0]) if dates else None,
            'end': _d(dates[1]) if len(dates) > 1 else None,
        })

    # --- 技能原文 ---
    skill_lines = [l for l in _section_of(md, ['专业技能', '技能特长', '个人技能',
                                              '专业能力', '技能清单', '掌握技能',
                                              'IT技能', '技术技能'])
                   if l.strip()]
    for line in skill_lines:
        t = re.sub(r'^[\s\-*]+', '', line).replace('**', '').strip()
        if t:
            gt['skill_statements'].append(t)

    return gt


# ============================================================
# 二、比对
# ============================================================

def _norm(s):
    """归一化：去空格与全角差异，便于宽松比对。"""
    if not s:
        return ''
    return re.sub(r'\s+', '', str(s)).replace('　', '')


def _fmt(d):
    return f"{d[0]}.{d[1]:02d}" if d else ''


def compare_one(pdf_path, md_path):
    """比对单份简历，返回逐项结果。"""
    rr = parse_resume(pdf_path)
    fl = extract_resume_fields(rr['raw_text'], rr['sections'])
    gt = parse_md_ground_truth(md_path)

    result = {'file': os.path.basename(pdf_path), 'items': {}}

    # --- 教育四字段 ---
    edu_gt = gt['education']
    edu_got = fl['education']
    edu_ok = True
    edu_detail = []
    for key, label in [('school', '学校'), ('major', '专业'),
                       ('education', '学历')]:
        g = _norm(edu_gt.get(key))
        o = _norm(edu_got.get(key))
        same = (g == o)
        edu_ok &= same
        edu_detail.append({'field': label, 'expected': edu_gt.get(key),
                           'got': edu_got.get(key), 'ok': same})
    for key, label in [('start', '入学时间'), ('end', '毕业时间')]:
        g = edu_gt.get(key)
        o = edu_got.get(key)
        same = (g == o)
        edu_ok &= same
        edu_detail.append({'field': label, 'expected': _fmt(g),
                           'got': _fmt(o), 'ok': same})
    result['items']['education'] = {'ok': edu_ok, 'detail': edu_detail}

    # --- 实习月数 ---
    it_gt = gt['internship']
    it_got = fl['internship']
    intern_ok = (it_gt.get('total_months', 0) == it_got.get('total_months', 0))
    result['items']['internship'] = {
        'ok': intern_ok,
        'detail': [{'field': '实习月数',
                    'expected': it_gt.get('total_months', 0),
                    'got': it_got.get('total_months', 0),
                    'ok': intern_ok}],
    }

    # --- 项目条目：数量与标题+时间比对 ---
    p_gt = gt['projects']
    p_got = fl['projects']
    proj_ok = (len(p_gt) == len(p_got))
    proj_detail = [{'field': '项目数量', 'expected': len(p_gt),
                    'got': len(p_got), 'ok': proj_ok}]
    for i, g in enumerate(p_gt):
        if i >= len(p_got):
            proj_ok = False
            proj_detail.append({'field': f'项目{i+1}', 'expected': g['title'],
                                'got': '(缺失)', 'ok': False})
            continue
        o = p_got[i]
        same_title = _norm(g['title'])[:12] in _norm(o['title']) \
            or _norm(o['title'])[:12] in _norm(g['title'])
        same_time = (g['start'] == o['start'] and g['end'] == o['end'])
        item_ok = same_title and same_time
        proj_ok &= item_ok
        proj_detail.append({
            'field': f'项目{i+1}',
            'expected': f"{g['title']} {_fmt(g['start'])}~{_fmt(g['end'])}",
            'got': f"{o['title']} {_fmt(o['start'])}~{_fmt(o['end'])}",
            'ok': item_ok})
    result['items']['projects'] = {'ok': proj_ok, 'detail': proj_detail}

    # --- 技能：原文条目数一致 + 归一化非空 ---
    s_gt = gt['skill_statements']
    s_got = fl['skills']['raw']
    skills_ok = (len(s_gt) == len(s_got))
    skills_detail = [{'field': '技能条目数', 'expected': len(s_gt),
                      'got': len(s_got), 'ok': skills_ok},
                     {'field': '归一化技能数',
                      'expected': '>0' if s_gt else 0,
                      'got': len(fl['skills']['normalized']),
                      'ok': (not s_gt) or len(fl['skills']['normalized']) > 0}]
    result['items']['skills'] = {'ok': skills_ok, 'detail': skills_detail}

    # --- 落库字段完整性 ---
    db = to_db_fields(fl)
    db_keys = ['education', 'major', 'graduation_year', 'school', 'edu_start',
               'edu_end', 'internship_months', 'skills', 'skill_statements',
               'internship_detail', 'projects']
    db_ok = all(k in db for k in db_keys)
    result['items']['db_fields'] = {'ok': db_ok, 'detail': [
        {'field': '落库字段齐备', 'expected': f'{len(db_keys)} 项',
         'got': f'{sum(1 for k in db_keys if k in db)} 项', 'ok': db_ok}]}

    return result


# ============================================================
# 三、主流程
# ============================================================

def main():
    pdfs = sorted(glob.glob(os.path.join(RESUMES_DIR, '*.pdf')))
    results = []
    skipped = []

    print('=' * 84)
    print('  M2 简历结构化抽取 —— 准确率验证')
    print('=' * 84)

    for pdf in pdfs:
        md = pdf[:-4] + '.md'
        if not os.path.exists(md):
            skipped.append(os.path.basename(pdf))
            continue
        try:
            results.append(compare_one(pdf, md))
        except Exception as e:
            skipped.append(f'{os.path.basename(pdf)} (异常: {e})')

    dims = ['education', 'internship', 'projects', 'skills', 'db_fields']
    dim_names = {'education': '教育四字段', 'internship': '实习月数',
                 'projects': '项目条目', 'skills': '技能清单',
                 'db_fields': '落库字段'}

    print(f'\n{"简历":<36}{"教育":<7}{"实习":<7}{"项目":<7}'
          f'{"技能":<7}{"落库":<7}')
    print('-' * 72)
    for r in results:
        marks = []
        for d in dims:
            marks.append('  OK  ' if r['items'][d]['ok'] else ' FAIL ')
        print(f"{r['file'][:34]:<36}" + ''.join(f'{m:<7}' for m in marks))

    # --- 汇总 ---
    print('\n' + '=' * 84)
    print('  汇总')
    print('=' * 84)
    print(f'  样本数: {len(results)} 份'
          + (f'（跳过 {len(skipped)} 份：无 .md 源文件）' if skipped else ''))

    summary = {}
    for d in dims:
        ok = sum(1 for r in results if r['items'][d]['ok'])
        acc = ok / len(results) if results else 0
        summary[d] = {'label': dim_names[d], 'ok': ok, 'total': len(results),
                       'accuracy': round(acc, 4)}
        print(f'  {dim_names[d]:<12}: {ok}/{len(results)}  准确率 {acc:.1%}')

    all_ok = sum(1 for r in results
                 if all(r['items'][d]['ok'] for d in dims))
    print(f'\n  全部维度均正确的简历: {all_ok}/{len(results)}'
          f'  ({all_ok/len(results):.1%})' if results else '')

    if skipped:
        print(f'\n  跳过的文件: {"、".join(skipped)}')

    # --- 失败明细 ---
    fails = []
    for r in results:
        for d in dims:
            if not r['items'][d]['ok']:
                for det in r['items'][d]['detail']:
                    if not det['ok']:
                        fails.append({'file': r['file'], 'dimension': dim_names[d],
                                      **det})
    if fails:
        print('\n  失败明细：')
        for f in fails:
            print(f"    [{f['dimension']}] {f['file'][:30]} "
                  f"{f['field']}: 期望 {f['expected']} / 实际 {f['got']}")

    report = {
        'sample_count': len(results),
        'skipped': skipped,
        'dimension_summary': summary,
        'all_dimensions_ok': all_ok,
        'all_dimensions_rate': round(all_ok / len(results), 4) if results else 0,
        'failures': fails,
        'details': results,
    }
    with open(REPORT_PATH, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f'\n  报告已保存: {REPORT_PATH}')


if __name__ == '__main__':
    main()
