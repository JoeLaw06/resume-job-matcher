# -*- coding: utf-8 -*-
"""
verify_dist_userflow.py —— 用户包主流程端到端验证（D-066）

【验什么】
用户包交付的是一条**完整的新链路**，光靠 verify_dist.py 的路由 200
和 verify_dist_match.py 的单次匹配都覆盖不到：

    添加岗位（JD 粘贴识别）→ 确认入库 → 跳简历页并预选 → 匹配页已勾选

这条链路上每一环都可能单独断掉，而且**断了不报错**：
    · 入库成功但没写 session → 匹配页不预选（用户以为功能没生效）
    · 写了 session 但跳转地址错 → 落到岗位库页（用户已经反馈过这个问题）
    · 预选了但 match_records 里没这个岗位 → 匹配报错

所以这里把整条链跑一遍，每一环都断言。

【为什么在打包态验】
开发态能跑通不代表打包后能跑通 —— session 是 Flask 的 cookie，
打包后 SECRET_KEY / session 序列化路径都可能不一样。

【用法】
    venv\\Scripts\\python.exe tools\\verify_dist_userflow.py [产物目录]
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIST_DIR = (sys.argv[1] if len(sys.argv) > 1
            else os.path.join(BASE_DIR, 'dist', '简历岗位匹配诊断系统'))
EXE = os.path.join(DIST_DIR, '简历岗位匹配诊断系统.exe')
PORT = 13995
BASE = f'http://127.0.0.1:{PORT}'

SANDBOX_LOCALAPPDATA = os.path.join(
    tempfile.gettempdir(), 'verify_dist_userflow_sandbox')
if os.path.isdir(SANDBOX_LOCALAPPDATA):
    import shutil
    shutil.rmtree(SANDBOX_LOCALAPPDATA, ignore_errors=True)
os.makedirs(SANDBOX_LOCALAPPDATA, exist_ok=True)
EXE_ENV = dict(os.environ)
EXE_ENV['LOCALAPPDATA'] = SANDBOX_LOCALAPPDATA

passed = []
failed = []

# 一份可直接粘贴的标准 JD（用随包素材的原文，识别走零模型路径）
JD_TEXT = """岗位名称：初级后端开发工程师

工作内容：
1. 参与公司后端服务的开发与维护，完成 assigned 模块的编码与自测；
2. 根据产品需求编写接口文档，参与需求评审并提出技术可行性意见；
3. 编写单元测试与接口测试用例，配合测试完成缺陷定位与修复；
4. 参与线上服务的日常巡检与故障排查，协助优化服务性能。

任职要求：
1. 熟悉 Python 编程语言，掌握面向对象编程与常用数据结构；
2. 熟悉 MySQL 或 PostgreSQL 等关系型数据库，能编写常用 SQL；
3. 了解 Linux 基本命令，会用 Git 管理代码；
4. 大专以上学历，计算机相关专业在校生或应届毕业生优先；
5. 有 Django 或 Flask 项目经验者优先。
"""


def check(name, condition, detail=''):
    if condition:
        passed.append(name)
        print(f'  [PASS] {name}')
    else:
        failed.append(name)
        print(f'  [FAIL] {name}  {detail}')
    return bool(condition)


def _mk_opener():
    """带 cookie jar 的 opener —— session 靠 cookie 传递。"""
    import http.cookiejar
    jar = http.cookiejar.CookieJar()
    return urllib.request.build_opener(
        urllib.request.HTTPCookieProcessor(jar)), jar


OPENER, COOKIE_JAR = _mk_opener()


def get(path, timeout=20):
    try:
        req = urllib.request.Request(BASE + path)
        with OPENER.open(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'ignore')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'ignore')
    except Exception as e:
        return 0, str(e)


def post_form(path, fields):
    """POST 表单（application/x-www-form-urlencoded）。"""
    body = urllib.parse.urlencode(fields).encode('utf-8')
    req = urllib.request.Request(
        BASE + path, data=body,
        headers={'Content-Type': 'application/x-www-form-urlencoded'})
    try:
        with OPENER.open(req, timeout=60) as r:
            return r.status, r.read().decode('utf-8', 'ignore'), \
                r.headers.get('Set-Cookie', '')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'ignore'), \
            e.headers.get('Set-Cookie', '')
    except Exception as e:
        return 0, str(e), ''


def post_json(path, payload):
    req = urllib.request.Request(
        BASE + path, data=json.dumps(payload).encode('utf-8'),
        headers={'Content-Type': 'application/json'})
    try:
        with OPENER.open(req, timeout=60) as r:
            return r.status, r.read().decode('utf-8', 'ignore'), \
                r.headers.get('Set-Cookie', '')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'ignore'), \
            e.headers.get('Set-Cookie', '')
    except Exception as e:
        return 0, str(e), ''


def get_with_cookie(path, timeout=20):
    return get(path, timeout)


def main():
    print('=' * 68)
    print('  用户包主流程端到端验证（JD 识别 → 入库 → 预选 → 匹配页）')
    print('=' * 68)

    if not os.path.isfile(EXE):
        print(f'[FAIL] 找不到 exe：{EXE}')
        return 1

    _log_path = os.path.join(tempfile.gettempdir(),
                             'verify_dist_userflow_exe.log')
    _log = open(_log_path, 'w', encoding='utf-8', errors='replace')
    import subprocess
    proc = subprocess.Popen(
        [EXE, '--no-window', '--port', str(PORT)],
        stdout=_log, stderr=subprocess.STDOUT, cwd=DIST_DIR, env=EXE_ENV)

    try:
        ready = False
        for _ in range(40):
            time.sleep(0.5)
            if get('/')[0] == 200:
                ready = True
                break
        if not check('exe 启动', ready):
            return 1

        # ---------- 1. 岗位库初始为空 ----------
        print('\n[1] 初始状态：岗位库为空')
        code, body = get('/jobs/')
        check('/jobs/ 200', code == 200, f'实际 {code}')
        check('岗位库初始为 0 条岗位', body.count('/job/') == 0,
              f'实际 {body.count("/job/")} 条')
        check('空库有引导文案', '岗位库还是空的' in body)

        # ---------- 2. 添加岗位页 ----------
        print('\n[2] 添加岗位页')
        code, body = get('/jobs/add')
        check('/jobs/add 200', code == 200, f'实际 {code}')
        check('页面含「粘贴 JD 文本」入口', '粘贴' in body)
        check('页面含「上传 JD 截图」入口', '截图' in body or '图片' in body)

        # ---------- 3. 粘贴识别（零模型路径）----------
        print('\n[3] 粘贴 JD 文本 → 识别')
        code, body, _ = post_form('/jobs/recognize', {'jd_text': JD_TEXT})
        check('POST /jobs/recognize 200', code == 200, f'实际 {code}')
        try:
            data = json.loads(body)
        except Exception:
            print(f'  响应不是 JSON: {body[:200]}')
            return 1
        check('识别返回 ok=true', bool(data.get('ok')), str(data)[:200])
        fields = data.get('fields') or {}
        check('岗位名识别正确', fields.get('position') == '初级后端开发工程师',
              f'实际 {fields.get("position")!r}')
        check('学历被识别', bool(fields.get('education')),
              f'实际 {fields.get("education")!r}')
        check('技能被识别（非空）', bool(fields.get('requirement')),
              'requirement 为空')
        check('识别文本含岗位名', '初级后端开发工程师' in (data.get('txt') or ''))

        # ---------- 4. 校验接口 ----------
        print('\n[4] 校验接口（改字段后重算）')
        code, body, _ = post_json('/jobs/validate', {'fields': fields})
        check('POST /jobs/validate 200', code == 200, f'实际 {code}')
        v = json.loads(body)
        check('校验通过（error_count=0）', v.get('error_count') == 0,
              str(v)[:200])

        # ---------- 5. 入库 ----------
        print('\n[5] 确认入库')
        code, body, sc = post_json('/jobs/save', {'fields': fields})
        check('POST /jobs/save 200', code == 200, f'实际 {code} {body[:150]}')
        r = json.loads(body) if body.startswith('{') else {}
        check('入库成功（ok=true）', bool(r.get('ok')), str(r)[:200])
        job_id = r.get('job_id')
        check('返回 job_id', bool(job_id), str(r)[:150])
        check('入库后写了 session（Set-Cookie 非空）', bool(sc),
              '没有 Set-Cookie → 预选功能会失效')

        # ---------- 6. 岗位库出现该岗位 ----------
        print('\n[6] 岗位库已出现新岗位')
        code, body = get('/jobs/')
        check('/jobs/ 200', code == 200, f'实际 {code}')
        check('岗位库有 1 条岗位', body.count('/job/') == 1,
              f'实际 {body.count("/job/")} 条')
        check('新岗位名已渲染', '初级后端开发工程师' in body)
        check('技能标签已渲染', 'tag tag-hit' in body)

        # ---------- 7. 简历页看到「目标岗位已就绪」 ----------
        print('\n[7] 简历页目标岗位提示')
        # 用同一个 cookie jar 的会话请求（session 靠 cookie 传递）
        code, rbody = get('/resume/')
        check('简历页 200', code == 200, f'实际 {code}')
        check('简历页出现「目标岗位已就绪」', '目标岗位已就绪' in rbody)
        check('简历页显示目标岗位名', '初级后端开发工程师' in rbody)

        # ---------- 8. 匹配页已预勾选 ----------
        print('\n[8] 匹配页预勾选')
        code, mbody = get('/match/')
        check('匹配页 200', code == 200, f'实际 {code}')
        check('匹配页出现目标岗位名', '初级后端开发工程师' in mbody)
        check('匹配页有 preselected 标记', 'preselected' in mbody)
        m = re.search(r'value="(\d+)"[^>]*checked', mbody)
        check('匹配页该岗位的 checkbox 已勾选', bool(m),
              '没找到 checked 的岗位 checkbox')
        if m:
            check('勾选的就是刚入库的岗位', m.group(1) == str(job_id),
                  f'勾了 {m.group(1)}，入库的是 {job_id}')

        # ---------- 9. 用户自加岗位的文件落在可写目录 ----------
        print('\n[9] 用户岗位文件落盘位置')
        uj = os.path.join(SANDBOX_LOCALAPPDATA, 'ResumeJobMatcher', 'user_jobs')
        check('user_jobs 目录已创建', os.path.isdir(uj), uj)
        if os.path.isdir(uj):
            fs = os.listdir(uj)
            check('目录里有岗位 txt 文件', len(fs) >= 1, str(fs))
            if fs:
                txt = open(os.path.join(uj, fs[0]), encoding='utf-8').read()
                check('txt 含岗位名', '初级后端开发工程师' in txt)

    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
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
    print('用户包主流程全部通过 —— JD 识别 → 入库 → 预选 → 匹配页 链路完整。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
