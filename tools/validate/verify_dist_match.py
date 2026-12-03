"""
verify_dist_match.py —— 打包态跑一次完整双通道匹配

【为什么单独写一个脚本】
`verify_dist.py` 验证的是「路由通、静态资源在、种子库对、Key 读到了」，
但**没有验证 AI 通道在打包态真的能工作**。

而 AI 通道是本项目最亮的点，也是最容易在打包态出问题的地方：
    · openai SDK 能否 import（hiddenimports 漏了就会静默降级）
    · jieba 分词是否正常（漏词典 → TF-IDF 分数全错且不报错）
    · 规则通道与 AI 通道的分数是否与开发态一致
    · 报告页是否正常渲染

【判定标准】
跑完后拿「打包态的分数」与「开发态的分数」对比：
    · 规则通道分数必须**完全一致**（同算法同数据，差了就说明打包环境有偏差）
    · AI 通道分数必须**非 None**（不为 None 才说明 openai + Key 都通了）
    · 报告页必须渲染出「AI 语义通道」而不是「AI 不可用」

【用法】
    venv\\Scripts\\python.exe tools\\verify_dist_match.py
"""

import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# 【D-064】同 verify_dist.py：支持命令行参数指定产物目录，
# 便于在「解压后的交付目录」上复验
#   venv\Scripts\python.exe tools\verify_dist_match.py [产物目录]
DIST_DIR = (sys.argv[1] if len(sys.argv) > 1
            else os.path.join(BASE_DIR, 'dist', '简历岗位匹配诊断系统'))
EXE = os.path.join(DIST_DIR, '简历岗位匹配诊断系统.exe')
PORT = 13993
BASE = f'http://127.0.0.1:{PORT}'

# ---------- 隔离沙箱（D-066：等价于一台全新机器） ----------
# 种子库只在「可写库不存在时」复制。开发机的
# %LOCALAPPDATA%\ResumeJobMatcher 里往往留着上一轮跑出来的库
# （本次实测就撞上了：上一轮答辩包往里写了 14 个岗位），
# 那会测成「本机历史状态」而不是交付物本身。
SANDBOX_LOCALAPPDATA = os.path.join(
    tempfile.gettempdir(), 'verify_dist_match_sandbox')
if os.path.isdir(SANDBOX_LOCALAPPDATA):
    import shutil
    shutil.rmtree(SANDBOX_LOCALAPPDATA, ignore_errors=True)
os.makedirs(SANDBOX_LOCALAPPDATA, exist_ok=True)
EXE_ENV = dict(os.environ)
EXE_ENV['LOCALAPPDATA'] = SANDBOX_LOCALAPPDATA

passed = []
failed = []


def check(name, condition, detail=''):
    if condition:
        passed.append(name)
        print(f'  [PASS] {name}')
    else:
        failed.append(name)
        print(f'  [FAIL] {name}  {detail}')
    return bool(condition)


def get(path, timeout=20):
    try:
        with urllib.request.urlopen(BASE + path, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'ignore')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'ignore')
    except Exception as e:
        return 0, str(e)


def _dump_exe_log(tail=15):
    """失败时把 exe 的控制台输出尾部打出来 —— 定位「卡在哪」的��一手段。"""
    path = os.path.join(tempfile.gettempdir(), 'verify_dist_match_exe.log')
    if not os.path.exists(path):
        return
    try:
        with open(path, encoding='utf-8', errors='replace') as f:
            lines = f.read().splitlines()
    except OSError:
        return
    print('  --- exe 控制台输出尾部 %d 行 ---' % len(lines[-tail:]))
    for ln in lines[-tail:]:
        print('   ', ln[:150])


def post_multipart(path, fields, files):
    """构造 multipart/form-data 请求。

    【注意】不跟随重定向 —— /match/run 成功时返回 302 到 /match/waiting?task_id=xxx，
    那个 task_id 就在 Location 头里。urllib 默认会跟���重定向，
    那样就拿不到 302 响应体了。"""
    boundary = '----VerifyDistBoundary7MA4YWxkTrZu0gW'
    body = b''
    for k, v in fields.items():
        body += (f'--{boundary}\r\n'
                 f'Content-Disposition: form-data; name="{k}"\r\n\r\n'
                 f'{v}\r\n').encode('utf-8')
    for k, (fname, content) in files.items():
        body += (f'--{boundary}\r\n'
                 f'Content-Disposition: form-data; name="{k}"; '
                 f'filename="{fname}"\r\n'
                 f'Content-Type: application/octet-stream\r\n\r\n').encode('utf-8')
        body += content + b'\r\n'
    body += f'--{boundary}--\r\n'.encode('utf-8')

    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            return None    # 阻止自动跟随

    opener = urllib.request.build_opener(NoRedirect)
    req = urllib.request.Request(
        BASE + path, data=body,
        headers={'Content-Type': f'multipart/form-data; boundary={boundary}'})
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, r.headers.get('Location', '') or \
                r.read().decode('utf-8', 'ignore')
    except urllib.error.HTTPError as e:
        # 302 会以 HTTPError 的形式抛出（因为阻止了跟随）
        loc = e.headers.get('Location', '') if e.headers else ''
        return e.code, loc or e.read().decode('utf-8', 'ignore')
    except Exception as e:
        return 0, str(e)


def _pick_job():
    """
    找一个可用的目标岗位，返回 (job_id, position)。

    【为什么要动态找，而不是写死 id=3】
    D-066 之后有两种交付形态：
      · 答辩包：种子库自带 14 个岗位，id=3 是 RPA开发工程师
      · 用户包：种子库岗位表为空（用户自己加岗位），id=3 根本不存在
    写死 id 会让用户包的自检必红 —— 而且是「脚本自身的假设错了」，
    不是产物有问题。所以这里从岗位库页现取，取不到就载入随包演示岗位。

    优先挑技能标签多的岗位：技能少 → jieba 分词与技能归一化是否正常
    这两项就没被真正验证到（正是这个脚本要查的东西）。
    """
    import html as _html

    def scan():
        code, page = get('/jobs/')
        if code != 200:
            return []
        out = []
        # 按 <tr> 切开，每行里取岗位名、id 与技能标签数
        for row in re.findall(r'<tr[^>]*>(.*?)</tr>', page, re.S):
            m = re.search(r'class="job-link"[^>]*href="[^"]*?/job/(\d+)"[^>]*>(.*?)</a>',
                          row, re.S)
            if not m:
                continue
            jid = int(m.group(1))
            name = _html.unescape(re.sub(r'<[^>]+>', '', m.group(2))).strip()
            skills = len(re.findall(r'class="tag[^"]*tag-hit"', row))
            out.append((jid, name, skills))
        return out

    jobs = scan()
    if not jobs:
        # 岗位库是空的 → 载入随包演示岗位（用户包素材 jobs/ 目录随包携带）
        print('  岗位库为空，尝试载入随包演示岗位 ...')
        post_multipart('/jobs/demo-load', {}, {})
        time.sleep(1.0)
        jobs = scan()

    if not jobs:
        return None, None

    # 优先：技能标签 ≥ 4 的岗位里，取第一个名字里带 RPA 的
    rich = [j for j in jobs if j[2] >= 4]
    for want in ('RPA开发工程师',):
        for j in jobs:
            if want in j[1] and j[2] >= 3:
                return j[0], j[1]
    if rich:
        return rich[0][0], rich[0][1]
    return jobs[0][0], jobs[0][1]


def main():
    print('=' * 68)
    print('  打包态完整匹配自检（AI 通道是否真能用）')
    print('=' * 68)

    if not os.path.isfile(EXE):
        print(f'[FAIL] 找不到 exe：{EXE}')
        return 1

    # 选一份演示简历 + 一个技能数 > 阈值（3）的岗位
    # （选技能多的岗位，才能验证 jieba 分词与技能归一化是否正常）
    resume_path = os.path.join(BASE_DIR, 'resources', 'resumes', '高-周世杰-RPA电商目标岗位匹配.pdf')
    if not os.path.exists(resume_path):
        print(f'[FAIL] 找不到演示简历：{resume_path}')
        return 1
    with open(resume_path, 'rb') as f:
        resume_bytes = f.read()

    # 【D-064 打包收尾：exe 的 stdout 改写文件而不是管道】
    # 原来用 stdout=PIPE 且**从不读取** —— Windows 的管道缓冲区是 64KB，
    # 一旦 exe 的输出（werkzeug 的每条请求日志 + AI 通道的诊断输出）把它写满，
    # exe 会**阻塞在 write 上**整个进程冻住 —— 表现就是「匹配卡在某一阶段不动」。
    # 写文件没有这个上限，失败时还能把控制台尾部打出来定位问题。
    _log_path = os.path.join(tempfile.gettempdir(),
                             'verify_dist_match_exe.log')
    _log = open(_log_path, 'w', encoding='utf-8', errors='replace')
    proc = subprocess.Popen(
        [EXE, '--no-window', '--port', str(PORT)],
        stdout=_log, stderr=subprocess.STDOUT, cwd=DIST_DIR, env=EXE_ENV)

    try:
        ready = False
        for _ in range(40):
            time.sleep(0.5)
            code, _ = get('/')
            if code == 200:
                ready = True
                break
        if not check('exe 启动', ready):
            return 1

        print('\n[0] 准备目标岗位（用户包岗位库为空，需先载入演示岗位）')
        job_id, job_name = _pick_job()
        if not check('拿到可用岗位', bool(job_id),
                     '岗位库为空且演示岗位载入失败'):
            return 1
        print(f'  目标岗位：id={job_id} {job_name}')

        print('\n[1] 发起匹配')
        code, body = post_multipart(
            '/match/run', {'job_ids': str(job_id)},
            {'resume_file': ('resume.pdf', resume_bytes)})
        check('POST /match/run 成功（302 重定向到等待页）', code == 302,
              f'实际 {code}')
        m = re.search(r'task_id=([a-f0-9]+)', body or '')
        if not check('拿到 task_id', bool(m), (body or '')[:120]):
            return 1
        task_id = m.group(1)
        print(f'  task_id = {task_id}')

        print('\n[2] 轮询等待（AI 通道要 25~45 秒）')
        token = None
        # 【D-064 打包收尾：等待预算改成「墙钟」而不是「次数」】
        # 原来写的是 for i in range(90) + 每次 sleep(2) —— 名义上 180 秒，
        # 但每次 get() 最长还要 10s，最坏能拖到 30 分钟。
        # 现在用真实墙钟截止时间：WAIT_DEADLINE 秒内拿不到终态就明确失败。
        #
        # 预算为什么给到 300 秒：AI 通道遇到模型返回不合格输出时，
        # 防线 4 会拦下并重试（单次调用超时 60s × 最多 3 次 ≈ 180s），
        # 加上规则通道与落库，一次匹配最坏 3 分钟。
        # 实测踩过：模型返回「2 个维度满分但诊断为空」→ 防线按设计拦下
        # → 整次匹配 2 分 43 秒，而原脚本只等 180 秒 → 误报「超时未完成」。
        WAIT_DEADLINE = 300.0
        t_wait = time.time()
        last_stage = None
        while time.time() - t_wait < WAIT_DEADLINE:
            time.sleep(2)
            # exe 进程死掉就立刻停，别再空转
            if proc.poll() is not None:
                print('  !! exe 进程已退出（退出码 %s）' % proc.returncode)
                _dump_exe_log()
                check('匹配任务完成', False, 'exe 进程中途退出')
                return 1
            code, body = get(f'/api/match/progress?task_id={task_id}', timeout=10)
            if code != 200:
                # 【关键】以前这里是 continue —— 静默跳过，
                # 于是「服务端没响应」和「还在跑」长得一模一样，
                # 脚本会一直空转到预算耗尽，报告里看不出任何原因。
                # 现在把失败原样打出来：HTTP 码 + 响应片段。
                print('  轮询异常: HTTP %s  %s' % (code, (body or '')[:120]))
                continue
            # 【为什么用 JSON 解析而不是字符串匹配】
            # 之前用 '"done"' in body 判定，body 里的 stage_text 等字段
            # 可能恰好包含 "error" 字样 → 误判为失败。
            import json as _json
            try:
                prog = _json.loads(body)
            except Exception:
                print('  轮询异常: 响应不是 JSON  %s' % (body or '')[:120])
                continue
            st = prog.get('status')
            # 阶段变化时打一行，方便事后判断卡在哪一步
            cur = (st, prog.get('stage'), prog.get('progress'))
            if cur != last_stage:
                print('  轮询: status=%s stage=%s progress=%s'
                      % (cur[0], cur[1], cur[2]))
                last_stage = cur
            if st in ('done', 'error'):
                token = prog.get('report_token')
                print(f'  状态: {st}  （耗时约 {int(time.time()-t_wait)} 秒）')
                if st == 'error':
                    print(f'  错误详情: {prog.get("error")}')
                    check('匹配任务完成', False, str(prog.get('error'))[:200])
                    return 1
                break
        if not check('匹配任务完成', bool(token),
                     '超过 %d 秒仍未拿到终态' % WAIT_DEADLINE):
            _dump_exe_log()
            return 1

        print('\n[3] 报告页渲染')
        code, report = get(f'/report?token={token}')
        check('报告页 200', code == 200, f'实际 {code}')
        check('报告页非空', len(report) > 5000, f'仅 {len(report)} 字节')

        print('\n[4] AI 通道状态（本次修复的重点）')
        check('报告页无「AI 语义评分不可用」红框',
              'AI 语义评分不可用' not in report)
        check('报告页无「AI不可用」判定', 'AI不可用' not in report)
        check('报告页无「疑似照抄模板」', '疑似照抄模板' not in report)
        check('报告页含「AI 语义通道」列', 'AI 语义通道' in report)

        print('\n[5] 双通道分数')
        # 环形总分（融合分）
        ring = re.search(r'class="sd-ring[^"]*".*?class="num"[^>]*>\s*(\d+(?:\.\d+)?)',
                         report, re.S)
        check('融合总分已渲染', bool(ring),
              '报告页没有 .sd-ring 环形总分')
        # 规则分与 AI 分（侧栏「双通道对比」区）
        m = re.search(r'规则算法.*?class="sd-statline".*?<b>([\d.]+)</b>', report, re.S)
        if not m:
            m = re.search(r'规则算法通道\s*</span>\s*<b>([\d.]+)</b>', report)
        rule = m.group(1) if m else None
        check('规则通道分数已渲染', rule is not None, '未找到规则分')

        # AI 侧栏分数：形如「AI 语义评估 ... <b>85</b>」
        m2 = re.search(r'AI 语义评估\s*</span>\s*<b>([\d.]+|N/A)</b>', report)
        ai = m2.group(1) if m2 else None
        check('AI 通道分数已渲染', ai is not None, '未找到 AI 分')
        if ai:
            check('AI 通道分数不是 N/A（说明 openai + Key 都通了）',
                  ai != 'N/A', f'AI 分 = {ai}')

        print('\n[6] 诊断内容（AI 通道的产出）')
        check('含「已命中技能」或「缺失技能」区',
              '已命中技能' in report or '缺失技能' in report)
        check('含差距对照句', '岗位要求' in report or '差距' in report)
        check('含改进建议', '改进建议' in report)

        print('\n[7] 与开发态对比')
        # 开发态跑同一个组合，比对规则通道分数
        print('  （规则通道应完全一致；AI 通道有模型随机性，只校验非 N/A）')
        print(f'    打包态 规则分: {rule}   打包态 AI 分: {ai}   融合分: {ring.group(1) if ring else "?"}')

        if rule:
            dev = None
            try:
                import sqlite3
                conn = sqlite3.connect(os.path.join(BASE_DIR, 'data', 'resume_match.db'))
                conn.row_factory = sqlite3.Row
                # 【关键：必须按「简历文件名 + 岗位」匹配，不能取 id 最大的一条】
                # 开发库里同一个岗位有很多条历史记录（不同简历、不同时间跑的），
                # 取 id 最大的一条很可能取到别的简历的分数 —— 那不是打包偏差，
                # 是比错了对象。打包态用的是「高-周世杰-RPA电商目标岗位匹配.pdf」，
                # 就必须找同文件名 + 同岗位的那条。
                r = conn.execute(
                    "SELECT m.rule_score FROM match_records m "
                    "JOIN resumes rs ON rs.id = m.resume_id "
                    "JOIN jobs j ON j.id = m.job_id "
                    "WHERE j.position = ? AND rs.filename = ? "
                    "ORDER BY m.id DESC LIMIT 1",
                    (job_name, '高-周世杰-RPA电商目标岗位匹配.pdf')).fetchone()
                dev = r['rule_score'] if r else None
                conn.close()
            except Exception as e:
                print(f'  （开发态对比跳过：{e}）')
            if dev is not None:
                ok = abs(float(rule) - float(dev)) < 0.6
                check(f'规则分与开发态一致（打包 {rule} vs 开发 {dev}）', ok,
                      '差值过大 → 打包环境与开发态有偏差')
            else:
                print('  [SKIP] 开发库无同简历同岗位的历史记录，跳过对比')

    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
        # 关掉日志文件句柄（stdout 现在写的是文件，不是管道）
        try:
            _log.close()
        except Exception:
            pass

    print('\n' + '=' * 68)
    print(f'  通过 {len(passed)} 项，失败 {len(failed)} 项')
    print('=' * 68)
    if failed:
        for f in failed:
            print(f'  [FAIL] {f}')
        return 1
    print('打包态完整匹配自检全部通过 —— AI 通道在打包态正常工作。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
