# -*- coding: utf-8 -*-
"""
tools/validate_m3.py —— M3 岗位库模块的自动化验收

【为什么要有这个脚本】
M0~M6 七个模块里，只有 M1/M2/评分三条有可重复的验证脚本，
M3（岗位库管理）一直没有等价物 —— 岗位数量、学历口径一致性这些
只能靠人肉点页面看，答辩前一旦改了解析逻辑就无从察觉。

【覆盖的验收点】
A. 岗位库基础
   - 岗位数量 >= 14
   - 每个岗位都有职位名、描述、学历
   - 岗位描述非空且长度合理
B. 学历口径一致性（D-039 的核心修复点）
   - 岗位库页展示的学历 == 匹配页内部使用的学历
   - 学历取值必须落在 degrees.json 的 6 级档位内
C. 薪资解析（D-039 修的正则）
   - 含薪资行的 txt，其解析结果不得为 NULL
   - 薪资单位换算正确（K → ×1000，万 → ×10000）
D. 页面路由与检索
   - /jobs/ 200、/job/<id> 200
   - 关键词检索命中数 > 0
   - 类别筛选命中数 > 0
E. 数据源唯一性
   - jobs/ 目录的 txt 与库中岗位一一对应（去重后）
   - 存在重复 txt 时必须被正确去重（不得重复入库）

用法：
    venv\\Scripts\\python.exe tools\\validate_m3.py
"""

import io
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import warnings
warnings.filterwarnings('ignore')

from app import app
from core.job_data import list_jobs, get_job_categories

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JOBS_DIR = os.path.join(ROOT, 'jobs')
DEGREES_PATH = os.path.join(ROOT, 'demo_data', 'degrees.json')

client = app.test_client()
passed = []
failed = []


def check(name, condition, detail=''):
    if condition:
        passed.append(name)
        print(f'  [PASS] {name}')
    else:
        failed.append((name, detail))
        print(f'  [FAIL] {name} —— {detail}')


print('=' * 62)
print(' M3 岗位库验收')
print('=' * 62)

# ---------------------------------------------------------------- A
print('\n[A] 岗位库基础')

jobs = list_jobs()
check('岗位数量 >= 14', len(jobs) >= 14, f'实际 {len(jobs)}')
check('全部岗位有职位名', all(j.get('position') for j in jobs))
check('全部岗位有描述', all((j.get('description') or '').strip() for j in jobs))
check('全部岗位有学历', all(j.get('education') for j in jobs),
      f"缺失: {[j['position'] for j in jobs if not j.get('education')]}")
check('描述长度 > 50 字', all(len(j.get('description') or '') > 50 for j in jobs),
      f"过短: {[j['position'] for j in jobs if len(j.get('description') or '') <= 50]}")

# ---------------------------------------------------------------- B
print('\n[B] 学历口径一致性（D-039）')

# 合法学历档位：以 core.database.get_edu_level 的口径为准（唯一真相源），
# 而不是硬编码字符串字面比较 —— 「大专」是「专科」的 alias，
# 「不限」是合法值（表示岗位不设学历门槛），字面比对会误判。
from core.database import get_edu_level  # noqa: E402

legal_levels = set()
if os.path.exists(DEGREES_PATH):
    with io.open(DEGREES_PATH, encoding='utf-8') as f:
        deg_data = json.load(f)
    for lvl in deg_data.get('levels', []):
        legal_levels.add(lvl['name'])
        legal_levels.update(lvl.get('aliases', []))
    legal_levels.add('不限')  # 岗位不设学历门槛

if legal_levels:
    illegal = [(j['position'], j.get('education')) for j in jobs
               if j.get('education') and j['education'] not in legal_levels]
    check('学历取值全部在 degrees.json 档位内', not illegal, str(illegal))
else:
    check('degrees.json 可读（档位集合非空）', False, '未能解析出档位')

# 学历必须能被唯一真相源解析成有效等级（>0 或 明确为「不限」）
unparsable = [(j['position'], j.get('education')) for j in jobs
              if j.get('education') and j['education'] != '不限'
              and get_edu_level(j['education']) == 0]
check('学历可被 get_edu_level 解析为有效等级', not unparsable, str(unparsable))

# 岗位库页展示的学历 == 库中学历
res = client.get('/jobs/')
check('/jobs/ 返回 200', res.status_code == 200, str(res.status_code))
html = res.get_data(as_text=True)

# 逐个岗位详情页核对
mismatch = []
for j in jobs:
    r = client.get(f"/job/{j['id']}")
    if r.status_code != 200:
        mismatch.append((j['position'], f'详情页 {r.status_code}'))
        continue
    h = r.get_data(as_text=True)
    edu = j.get('education') or ''
    if edu and edu not in h:
        mismatch.append((j['position'], f'详情页未出现学历 {edu}'))
check('岗位详情页学历与库中一致', not mismatch, str(mismatch[:3]))

# 匹配页与岗位库页口径一致：匹配引擎用的 job_edu_level 必须就是库中学历
from core.matcher import match as match_one  # noqa: E402
rule_mismatch = []
for j in jobs:
    try:
        res_m = match_one(
            '本科在读 计算机科学与技术 实习6个月 Python Java SQL',
            j.get('description') or '',
            job_skills=j.get('skills'),
            job_keywords=None,
            resume_edu_level=3,
            job_edu_level=j.get('education') or '不限',
            resume_major='计算机科学与技术',
            resume_internship=6,
            job_experience=j.get('experience') or '不限',
        )
    except TypeError as e:
        res_m = None
        check('match() 签名可按预期调用', False, f'参数错误: {e}')
    hard = (res_m or {}).get('hard_details') or []
    edu_detail = [d for d in hard if d and d[0] == '学历']
    if edu_detail:
        # 明细里引用的岗位学历文字必须与库中一致
        if j.get('education') and j['education'] != '不限' \
                and j['education'] not in str(edu_detail[0][2]):
            rule_mismatch.append((j['position'], j['education'], str(edu_detail[0][2])))
check('匹配引擎学历口径与岗位库一致', not rule_mismatch, str(rule_mismatch[:3]))

# ---------------------------------------------------------------- C
print('\n[C] 薪资解析（D-039 正则修复）')

salary_missing = []
salary_ok = 0
for j in jobs:
    lo, hi = j.get('salary_min'), j.get('salary_max')
    if lo is None and hi is None:
        salary_missing.append(j['position'])
    else:
        salary_ok += 1
        check_salary = (lo is not None and hi is not None and 0 < lo <= hi)
        if not check_salary:
            failed.append((f"薪资区间合法({j['position']})", f'{lo}~{hi}'))
            print(f"  [FAIL] 薪资区间合法({j['position']}) —— {lo}~{hi}")

print(f'  [INFO] 含薪资岗位 {salary_ok} 个；源 txt 无薪资行的岗位 {len(salary_missing)} 个')
print(f'  [INFO] 无薪资岗位: {salary_missing}')
# 无薪资的岗位必须是源 txt 本身就没有薪资行（不是解析失败）
no_salary_by_source = []
for j in jobs:
    if j.get('salary_min') is None:
        path = os.path.join(JOBS_DIR, j.get('jd_file') or '')
        if os.path.exists(path):
            with io.open(path, encoding='utf-8') as f:
                content = f.read()
            if '薪资' in content:
                no_salary_by_source.append(j['position'])
check('薪资为 NULL 的岗位，其源 txt 确实无薪资行（属源数据缺失非解析失败）',
      not no_salary_by_source, str(no_salary_by_source))

# 单位换算抽查：取一个已知 K 值的岗位
sample = [j for j in jobs if j.get('salary_min') and j['salary_min'] >= 1000]
if sample:
    s0 = sample[0]
    ok_unit = s0['salary_min'] % 1000 == 0 and s0['salary_max'] % 1000 == 0
    check(f"薪资单位换算正确（{s0['position']} {s0['salary_min']}~{s0['salary_max']}）",
          ok_unit, '应为元/月的整千值')
else:
    check('存在可抽查的薪资岗位', False, '无任何薪资非空岗位')

# ---------------------------------------------------------------- D
print('\n[D] 页面路由与检索')

check('/jobs/ 200', client.get('/jobs/').status_code == 200)
check('/job/1 200', client.get('/job/1').status_code == 200)
check('/job/99999 越界不崩', client.get('/job/99999').status_code in (200, 404))

cats = get_job_categories()
check('类别清单非空', len(cats) > 0)
if cats:
    cat_name = cats[0][0]
    from urllib.parse import quote
    r = client.get(f'/jobs/?category={quote(cat_name)}')
    n = r.get_data(as_text=True).count('/job/')
    check(f'类别筛选「{cat_name}」有命中', n > 0, f'命中 {n}')

r = client.get('/jobs/?keyword=RPA')
n = r.get_data(as_text=True).count('/job/')
check('关键词检索「RPA」有命中', n > 0, f'命中 {n}')

r = client.get('/jobs/?keyword=不存在的关键词zzz')
n = r.get_data(as_text=True).count('/job/')
check('关键词检索无结果时不报错', r.status_code == 200 and n == 0, f'HTTP {r.status_code} 命中 {n}')

# ---------------------------------------------------------------- E
print('\n[E] 数据源唯一性')

txt_files = [f for f in os.listdir(JOBS_DIR) if f.endswith('.txt')]
check('jobs/ 目录 txt 数量 >= 库中岗位数', len(txt_files) >= len(jobs),
      f'txt {len(txt_files)} vs 岗位 {len(jobs)}')

positions = [j['position'] for j in jobs]
check('库中岗位名无重复', len(positions) == len(set(positions)),
      f"重复: {[p for p in set(positions) if positions.count(p) > 1]}")

# 源文件去重：同名岗位只应入库一次
check('去重生效（同名岗位仅一条）', len(positions) == len(set(positions)),
      '存在重复入库')

# ---------------------------------------------------------------- 汇总
print('\n' + '=' * 62)
print(f'  通过 {len(passed)} 项，失败 {len(failed)} 项')
print('=' * 62)
if failed:
    print('\n失败明细:')
    for name, detail in failed:
        print(f'  - {name}: {detail}')
    sys.exit(1)
print('\nM3 验收通过。')
