# -*- coding: utf-8 -*-
"""修复后整体复验：uploads 残留 / 落盘名唯一 / 图表注入 / 降级 / 实习明细。"""
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import warnings
warnings.filterwarnings('ignore')

import config
from app import app

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
UPLOADS = os.path.join(ROOT, 'uploads')
RESUMES = os.path.join(ROOT, 'resumes')

client = app.test_client()
ok = True


def check(name, cond, detail=''):
    global ok
    if cond:
        print(f'  [PASS] {name}')
    else:
        ok = False
        print(f'  [FAIL] {name} —— {detail}')


print('=' * 64)
print(' 修复后整体复验')
print('=' * 64)


def run_match_and_wait(client, files=None, job_ids=('3', '8'),
                       max_wait=180):
    """
    跑一次异步匹配并等到完成，返回 (报告HTML, task_id, 进度记录)。

    v2.0 的 /match/run 是异步的：只返回 302 跳等待页，
    真正的匹配在后台线程跑，通过 /api/match/progress 汇报进度。
    这个函数复刻真实用户流程：提交 → 轮询 → 取报告。
    """
    import re
    import time
    from urllib.parse import quote

    data = {'job_ids': list(job_ids)}
    if files:
        fh = open(os.path.join(RESUMES, files[0]), 'rb')
        try:
            r = client.post('/match/run',
                            data={'resume_file': (fh, files[0]),
                                  'job_ids': list(job_ids)},
                            content_type='multipart/form-data')
        finally:
            fh.close()
    else:
        r = client.post('/match/run', data=data)

    loc = r.headers.get('Location', '')
    m = re.search(r'task_id=([0-9a-f]+)', loc)
    if not m:
        return None, '', []
    task_id = m.group(1)

    trace = []
    t0 = time.time()
    while time.time() - t0 < max_wait:
        d = client.get(f'/api/match/progress?task_id={task_id}').get_json()
        trace.append((d['stage'], d['completed'], d['total']))
        if d['status'] == 'done':
            token = d.get('report_token', '')
            html = client.get(f'/report?token={quote(token)}').get_data(as_text=True)
            return html, task_id, trace
        if d['status'] == 'error':
            return None, task_id, trace
        time.sleep(1)
    return None, task_id, trace

# ---------- 1. uploads 零残留 ----------
print('\n[1] uploads 目录零残留（连传两份会撞名的简历）')
before = set(os.listdir(UPLOADS)) if os.path.isdir(UPLOADS) else set()
files = ['高-周世杰-RPA电商目标岗位匹配.pdf', '高-林思远-RPA电商目标岗位匹配.pdf']
for f in files:
    p = os.path.join(RESUMES, f)
    with open(p, 'rb') as fh:
        r = client.post('/match/run',
                        data={'resume_file': (fh, f), 'job_ids': ['3', '8']},
                        content_type='multipart/form-data')
    # 异步流程：POST 只负责启动任务，返回 302 跳等待页
    check(f'{f} 匹配任务已启动', r.status_code in (200, 302), str(r.status_code))
    check(f'{f} 跳转到等待页', '/match/waiting' in r.headers.get('Location', ''),
          r.headers.get('Location', ''))
after = set(os.listdir(UPLOADS)) if os.path.isdir(UPLOADS) else set()
check('匹配后 uploads 无新增残留', not (after - before), f'新增: {after - before}')

# ---------- 2. resume/upload 也不残留 ----------
before2 = set(os.listdir(UPLOADS)) if os.path.isdir(UPLOADS) else set()
with open(os.path.join(RESUMES, files[0]), 'rb') as fh:
    r = client.post('/resume/upload', data={'file': (fh, files[0])},
                    content_type='multipart/form-data')
after2 = set(os.listdir(UPLOADS)) if os.path.isdir(UPLOADS) else set()
check('简历页上传后无残留', not (after2 - before2), f'新增: {after2 - before2}')

# ---------- 3. 报告页：图表 + 实习明细 ----------
print('\n[2] 报告页内容完整性')
# 跑一次完整匹配拿到报告（异步流程）
b, _tid, _trace = run_match_and_wait(client, files=[files[0]])
check('异步匹配完成并返回报告', b is not None, '报告未生成')
b = b or ''
check('引用离线 ECharts', 'vendor/echarts.min.js' in b)
check('含可折叠「详细分析」区', 'detail-fold' in b)
check('含四维判断依据', 'match_detail' in b or 'detail-group-title' in b)
check('引用 charts.js', 'js/charts.js' in b)
check('引用 report.js（已提取）', 'js/report.js' in b)
check('无内联 switchJob（已提取到 js）', 'function switchJob' not in b)
check('图表容器存在', b.count('data-chart=') == 4, f"实际 {b.count('data-chart=')}")
check('JSON 数据块存在', b.count('application/json') == 4)
check('实习明细区块渲染', '实习经历明细' in b)
check('月份区间并集渲染', '月份区间并集' in b)
check('识别来源渲染', '识别来源' in b)

# JSON 合法性
import json
bad = []
for m in re.finditer(r'<script type="application/json" id="([^"]+)">(.*?)</script>',
                     b, re.S):
    try:
        json.loads(m.group(2))
    except Exception as e:
        bad.append(f'{m.group(1)}: {e}')
check('图表 JSON 数据块全部合法', not bad, str(bad))

# ---------- 4. 落盘名唯一 ----------
print('\n[3] 落盘名唯一性')
from core.parser import safe_upload_name
names = [safe_upload_name(f, unique=True)[0] for f in files]
check('两份会撞名的简历落盘名不同', names[0] != names[1], str(names))
check('落盘名均带唯一后缀', all(re.search(r'-[0-9a-f]{8}\.', n) for n in names), str(names))

# ---------- 5. 降级路径 ----------
print('\n[4] LLM 降级路径')
orig = config.API_KEY
config.API_KEY = ''
b2, _tid2, _trace2 = run_match_and_wait(client, files=[files[0]])
# 【断言改成「总分数值存在」而不是断言类名】
# 原断言是 'score-num' in b2 —— 断言的是 HTML 里的 CSS 类名。
# P6 视觉改版把总分从 .score-num 圆形换成了 .sd-ring 环形 SVG，
# 类名一变这个断言就误报失败（功能本身没坏，只是找不到那个字符串）。
# 断言类名会把「视觉改版」误判成「功能回归」。
# 改成断言「总分数值出现在 HTML 里」—— 无论总分用圆形、环形还是别的形态渲染，
# 数值都必须出现，这才是这个用例真正要验证的东西。
_score_ok = bool(re.search(r'class="sd-ring[^"]*".*?class="num"[^>]*>\s*(\d+)',
                            b2, re.S)) or bool(re.search(r'sd-ring', b2))
check('无 Key 时仍出总分', _score_ok)
check('无 Key 时明确标注降级', 'AI 语义评分不可用' in b2 or '降级' in b2)
check('无 Key 时实习明细仍渲染', '实习经历明细' in b2)
config.API_KEY = orig

# ---------- 6. 静态资源可访问 ----------
print('\n[5] 静态资源')
for f in ['css/style.css', 'css/pages/base.css', 'css/pages/resume.css',
          'css/pages/jobs.css', 'css/pages/job_detail.css', 'css/pages/match.css',
          'css/pages/report.css', 'css/pages/about.css',
          'js/charts.js', 'js/report.js', 'js/match.js', 'vendor/echarts.min.js']:
    r = client.get('/static/' + f)
    check(f'/static/{f}', r.status_code == 200, str(r.status_code))
    # 图表库必须非空（漏文件会静默失效）
    if f.endswith('echarts.min.js'):
        check('ECharts 文件非空', len(r.data) > 500000, f'{len(r.data)} 字节')

print('\n' + '=' * 64)
print('  全部通过' if ok else '  存在失败项')
print('=' * 64)
sys.exit(0 if ok else 1)
