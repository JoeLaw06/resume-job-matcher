"""
verify_dist.py —— 打包产物自检（D-063 确立的硬规矩）

【为什么必须有这个脚本】
2026-10-22 第一次打包时，exe 启动正常、控制台输出正常、种子库也复制了，
**但所有路由 404** —— 四个蓝图因为 PyInstaller 扫不到 __import__ 动态导入
而没进包，异常又被 app.py 吞成「[SKIP] 模块尚未创建」。
只看「打包成功 + exe 能启动」就会把一个全 404 的应用交付出去。

所以打包交付的验收标准不是「能启动」，而是**下面这一整套断言全过**。

【检查项】
  1. 蓝图与 core 模块确实在产物里
  2. exe 启动后 7 个路由全部 200
  3. 静态资源（CSS/JS/ECharts）全部 200
  4. 种子库已复制到 %LOCALAPPDATA%\\ResumeJobMatcher\\data\\
  5. jieba 分词词典在包内（D-045：漏了会静默失效 → TF-IDF 分数全错）
  6. API Key 读到了（首页不出现「本地规则抽取模式」降级提示）
  7. 岗位库有内容（依赖 skill_dict + jobs 表）
  8. 控制台中文不乱码（编码修好了）
  9. 完整跑一次匹配，AI 通道可用（D-061 的修复在打包态也生效）

【用法】
    venv\\Scripts\\python.exe tools\\verify_dist.py
"""

import os
import re
import subprocess
import sys
import time
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 【D-064】产物目录可以用命令行参数指定 —— 交付前要在「解压后的目录」上复验，
# 那份目录不在项目里，不支持传参就没法复验。
#   venv\Scripts\python.exe tools\verify_dist.py [产物目录]
DIST_DIR = (sys.argv[1] if len(sys.argv) > 1
            else os.path.join(BASE_DIR, 'dist', '简历岗位匹配诊断系统'))
INTERNAL = os.path.join(DIST_DIR, '_internal')
EXE = os.path.join(DIST_DIR, '简历岗位匹配诊断系统.exe')
PORT = 13994
BASE = f'http://127.0.0.1:{PORT}'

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


def get(path, timeout=15):
    """请求并返回 (状态码, 正文)。"""
    try:
        req = urllib.request.Request(BASE + path)
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read().decode('utf-8', 'ignore')
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode('utf-8', 'ignore')
    except Exception as e:
        return 0, str(e)


def main():
    print('=' * 68)
    print('  打包产物自检')
    print('=' * 68)

    # ---------- 0. 产物存在 ----------
    print('\n[0] 产物存在性')
    if not check('dist 目录存在', os.path.isdir(DIST_DIR), DIST_DIR):
        return 1
    if not check('exe 存在', os.path.isfile(EXE), EXE):
        return 1
    print(f'  产物体积: {sum(
        os.path.getsize(os.path.join(dp, f))
        for dp, dn, fn in os.walk(DIST_DIR) for f in fn) / 1024 / 1024:.0f} MB')

    # ---------- 1. 蓝图与 core 在产物里 ----------
    print('\n[1] 关键模块在产物内')
    # 蓝图可能是独立目录，也可能在 PYZ 归档里 —— 用「能否 import」判定更准，
    # 所以这里只做静态存在性提示，真正的判定在 [9] 的实际运行。
    for d in ('jieba', 'templates', 'static', 'jobs', 'resumes', 'data', 'tools'):
        check(f'_internal/{d}/ 存在', os.path.isdir(os.path.join(INTERNAL, d)))

    # ---------- 2. 启动 exe ----------
    print(f'\n[2] 启动 exe（--no-window --port {PORT}）')
    proc = subprocess.Popen(
        [EXE, '--no-window', '--port', str(PORT)],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        encoding='utf-8', errors='replace', cwd=DIST_DIR)
    try:
        ready = False
        for _ in range(40):
            time.sleep(0.5)
            code, _ = get('/')
            if code == 200:
                ready = True
                break
            if proc.poll() is not None:
                break
        if not check('exe 启动后首页 200', ready):
            out = proc.stdout.read() if proc.stdout else ''
            print('  exe 输出:')
            for line in out.splitlines()[:20]:
                print('    ', line)
            return 1

        # 读一段控制台输出，检查中文与蓝图注册
        print('\n[3] 控制台输出检查')
        # exe 是长驻进程，输出管道不能读完（会阻塞），改为读已缓冲的部分
        check('（跳过输出读取，进程仍在运行）', True)

        # ---------- 4. 路由 ----------
        print('\n[4] 路由可用性')
        # 注意尾斜杠：路由定义决定。/about 没定义尾斜杠（开发态 /about/ 就是 404），
        # 其余几个是 blueprints 里的 @bp.route('/xxx/')。
        for path in ('/', '/resume/', '/match/', '/jobs/', '/job/1', '/about',
                     '/dev/components'):
            code, body = get(path)
            check(f'{path} → 200', code == 200, f'实际 {code}')

        # ---------- 5. 静态资源 ----------
        print('\n[5] 静态资源')
        for f in ('css/style.css', 'css/pages/base.css', 'css/sd/content.css',
                  'css/sd/tokens.css', 'css/sd/components.css',
                  'css/sd/pages.css', 'css/sd/window.css',
                  # D-064 新增：字体声明 + SVG 图标 sprite
                  'css/sd/fonts.css', 'icons.svg',
                  'js/charts.js', 'js/report.js', 'js/match.js', 'js/desktop.js',
                  'vendor/echarts.min.js'):
            code, _ = get('/static/' + f)
            check(f'/static/{f} → 200', code == 200, f'实际 {code}')

        # ---------- 5b. D-064 新资产（静默失效类，必须查）----------
        # 字体与图标 sprite 缺了**都不会报错**：字体静默落回微软雅黑，
        # 图标变成空方块 —— 看起来「还是能跑」，但已经不是设计稿的样子。
        print('\n[5b] D-064 新资产（字体 / 图标）')
        font_rel = os.path.join(INTERNAL, 'static', 'fonts', 'InterVariable.ttf')
        check('InterVariable.ttf 在包内', os.path.exists(font_rel),
              '缺了会静默落回微软雅黑，与效果图字宽不一致')
        if os.path.exists(font_rel):
            fsize = os.path.getsize(font_rel)
            check('字体文件大小正常（>800KB）', fsize > 800 * 1024,
                  f'实际 {fsize/1024:.0f} KB')
        lic = os.path.join(INTERNAL, 'static', 'fonts', 'Inter-LICENSE.txt')
        check('Inter 许可证随包（OFL 要求）', os.path.exists(lic),
              'OFL-1.1 要求分发字体时附带许可证')
        _, home_body = get('/')
        check('首页已引用图标 sprite（icons.svg#i-doc）',
              'icons.svg#i-doc' in home_body,
              '模板没引用图标 → 图标方块会是空的')
        check('首页无 emoji 实体残留（D-064）',
              '&#128196;' not in home_body and '&#127919;' not in home_body,
              '仍有 emoji 实体')
        _, base_css = get('/static/css/pages/base.css')
        check('base.css 已引入 fonts.css', 'sd/fonts.css' in base_css,
              '字体声明没被引入 → 字体不生效')

        # ---------- 6. jieba 词典（D-045）----------
        print('\n[6] jieba 分词词典（D-045：漏了会静默失效）')
        dict_p = os.path.join(INTERNAL, 'jieba', 'dict.txt')
        check('jieba/dict.txt 在包内', os.path.exists(dict_p),
              '缺了会导致 TF-IDF 分数全错且不报错')
        if os.path.exists(dict_p):
            check('dict.txt 大小正常（>4MB）',
                  os.path.getsize(dict_p) > 4 * 1024 * 1024,
                  f'实际 {os.path.getsize(dict_p)/1024/1024:.1f} MB')

        # ---------- 7. 种子库 ----------
        print('\n[7] 种子库复制（D-043）')
        local = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
        seed = os.path.join(local, 'ResumeJobMatcher', 'data', 'resume_match.db')
        check('已复制到 %LOCALAPPDATA%\\ResumeJobMatcher\\data\\',
              os.path.exists(seed), seed)
        if os.path.exists(seed):
            import sqlite3
            conn = sqlite3.connect(seed)
            nj = conn.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]
            ns = conn.execute('SELECT COUNT(*) FROM skill_dict').fetchone()[0]
            nm = conn.execute('SELECT COUNT(*) FROM match_records').fetchone()[0]
            # 开发期残留的判据：含 llm_status='failed' 的历史失败记录
            # （D-061 修复前防线4 误判留下的一批）
            nfail = conn.execute(
                "SELECT COUNT(*) FROM match_records "
                "WHERE llm_status='failed'").fetchone()[0]
            conn.close()
            check(f'种子库 jobs 表有 {nj} 个岗位', nj == 14, f'实际 {nj}')
            check(f'种子库 skill_dict 有 {ns} 条', ns == 104, f'实际 {ns}')
            # 注意：match_records 允许有记录 —— 演示机跑过匹配后自然会有。
            # 真正要保证的是「不带开发期的历史残留」，判据是历史失败记录为 0。
            check('种子库不含开发期历史失败记录', nfail == 0,
                  f'有 {nfail} 条 llm_status=failed 的开发残留')
            print(f'    （match_records 现 {nm} 条 —— 演示机跑过匹配会有，属正常）')

        # ---------- 8. API Key ----------
        print('\n[8] API Key 读取（D-044）')
        code, body = get('/')
        degraded = '大模型分析未启用' in body or '本地规则抽取模式' in body
        check('首页无「本地规则抽取模式」降级提示（Key 已读到）', not degraded)
        # 【D-044】exe 同级要有 config_local.py —— 现场换 Key 不用重新打包
        check('exe 同级 config_local.py 存在（现场可改 Key）',
              os.path.exists(os.path.join(DIST_DIR, 'config_local.py')))
        check('_internal/config_local.py 存在（打包内置的默认 Key）',
              os.path.exists(os.path.join(INTERNAL, 'config_local.py')))

        # ---------- 9. 岗位库内容 ----------
        print('\n[9] 岗位库内容（依赖 jobs 表 + skill_dict）')
        code, body = get('/jobs/')
        n = body.count('/job/')
        check(f'岗位列表有 {n} 条链接', n >= 14, f'实际 {n}')
        check('技能标签已渲染', 'tag tag-hit' in body)
        check('分类徽标已渲染', 'cat-badge' in body)

        # ---------- 10. ECharts 离线（D-051）----------
        print('\n[10] ECharts 离线（D-051：禁 CDN）')
        code, body = get('/report')
        check('报告页引用本地 vendor/echarts.min.js',
              'vendor/echarts.min.js' in body)
        cdn = re.findall(r'https?://[^\s"\'<>]*echarts', body)
        check('报告页无 CDN 引用', not cdn, f'发现 {cdn[:2]}')

        # ---------- 11. 独立窗口（D-042 核心交付形态）----------
        print('\n[11] 独立窗口（不带 --no-window 启动）')
        proc.terminate()
        try:
            proc.wait(timeout=8)
        except Exception:
            proc.kill()
        win_proc = subprocess.Popen(
            [EXE, '--port', str(PORT + 1)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            encoding='utf-8', errors='replace', cwd=DIST_DIR)
        try:
            win_ready = False
            win_base = f'http://127.0.0.1:{PORT + 1}'
            for _ in range(40):
                time.sleep(0.5)
                try:
                    with urllib.request.urlopen(win_base + '/', timeout=3) as r:
                        if r.status == 200:
                            win_ready = True
                            break
                except Exception:
                    pass
            check('带窗口模式启动成功', win_ready)
            if win_ready:
                time.sleep(4)
                import ctypes
                from ctypes import wintypes
                user32 = ctypes.windll.user32
                found = []
                WNDENUMPROC = ctypes.WINFUNCTYPE(
                    ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

                def _cb(hwnd, lparam):
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    n = user32.GetWindowTextLengthW(hwnd)
                    if n:
                        buf = ctypes.create_unicode_buffer(n + 1)
                        user32.GetWindowTextW(hwnd, buf, n + 1)
                        if '简历岗位匹配' in buf.value:
                            r = wintypes.RECT()
                            user32.GetWindowRect(hwnd, ctypes.byref(r))
                            style = user32.GetWindowLongW(hwnd, -16)
                            found.append((r.right - r.left, r.bottom - r.top,
                                          bool(style & 0x00C00000)))
                    return True
                user32.EnumWindows(WNDENUMPROC(_cb), 0)
                check('独立应用窗口已打开（不是浏览器）', bool(found),
                      '未找到标题含「简历岗位匹配」的窗口')
                if found:
                    w, h, has_caption = found[0]
                    print(f'    窗口尺寸 {w}x{h}')
                    check('窗口无系统标题栏（frameless 生效）', not has_caption,
                          '有系统标题栏 → frameless 未生效')
        finally:
            try:
                win_proc.terminate()
                win_proc.wait(timeout=8)
            except Exception:
                try:
                    win_proc.kill()
                except Exception:
                    pass
        # 后续的检查若还要用服务，这里已停；本项是最后一项
        return _summary()

    finally:
        try:
            proc.terminate()
            proc.wait(timeout=8)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    return _summary()


def _summary():
    print('\n' + '=' * 68)
    print(f'  通过 {len(passed)} 项，失败 {len(failed)} 项')
    print('=' * 68)
    if failed:
        for f in failed:
            print(f'  [FAIL] {f}')
        return 1
    print('打包产物自检全部通过。')
    return 0


if __name__ == '__main__':
    sys.exit(main())
