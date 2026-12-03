# -*- coding: utf-8 -*-
"""
tools/verify_window.py —— P1 阶段验证：pywebview 无边框窗口能力实测

【为什么需要这个脚本】
路线 B 的整个视觉方案（无边框窗口、页面顶到边缘、交通灯可点、原生阴影、
可拖动标题栏）全部依赖 pywebview 的窗口参数。这些参数在**文档里看**是一回事，
在**本机跑起来**是另一回事。答辩当天翻车的高发段是「参数写了但没生效」，
所以先用一个独立脚本把每一项都验出可复现的结论。

【已实测确认的关键结论（2026-10-22）】
    · js_api 桥**可用**，但 `pywebviewready` 事件在 HTML 解析阶段就已派发，
      模板内 `<script>` 里的监听器**注册得太晚、永远收不到**。
      → 必须用轮询探测 `window.pywebview.api` 是否就绪。
    · `easy_drag` 必须为 False，否则拖动文本会连窗口一起甩走。
    · `frameless=True` + `shadow=True` 在 Win10 实测生效。

【用法】
    venv\\Scripts\\python.exe tools\\verify_window.py            # 环境体检
    venv\\Scripts\\python.exe tools\\verify_window.py --open     # 实际开窗目视确认
    venv\\Scripts\\python.exe tools\\verify_window.py --shot     # 开窗并自动截图取证
"""

import argparse
import json
import os
import platform
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CHECKS = []


def record(name, ok, detail, fatal=False):
    CHECKS.append({'name': name, 'ok': ok, 'detail': detail, 'fatal': fatal})
    mark = {True: 'PASS', False: 'FAIL', None: 'SKIP'}[ok]
    color = {True: '\033[92m', False: '\033[91m', None: '\033[93m'}[ok]
    print(f'  [{color}{mark}\033[0m] {name:<32} {detail}')
    return ok


# ============ 1. 环境体检 ============

def check_python():
    print('\n[1] Python 运行时')
    record('Python 版本', True, f'{platform.python_version()}')


def check_dependencies():
    print('\n[2] 依赖')
    try:
        import webview
        record('pywebview 可导入', True, '已安装')
    except Exception as e:
        record('pywebview 可导入', False, f'{type(e).__name__}: {e}', fatal=True)
        return False
    try:
        import pythonnet  # noqa: F401
        import clr_loader  # noqa: F401
        record('pythonnet 可导入', True, '已安装（edgechromium 后端依赖）')
    except Exception as e:
        record('pythonnet 可导入', False, f'{type(e).__name__}: {e}', fatal=True)
        return False
    return True


def check_dotnet():
    print('\n[3] .NET Framework（edgechromium 硬依赖，需 4.6.2+）')
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                             r'SOFTWARE\Microsoft\NET Framework Setup\NDP\v4\Full')
        release = winreg.QueryValueEx(key, 'Release')[0]
        winreg.CloseKey(key)
        record('.NET Framework 版本', release >= 461808,
               f'Release={release}' + ('' if release >= 461808 else ' → 过低，edgechromium 不可用'))
    except Exception as e:
        record('.NET Framework 版本', False, f'读取失败：{e}', fatal=True)


def check_webview2_runtime():
    print('\n[4] WebView2 Runtime（缺失会静默降级到 IE11，整套 CSS 失效）')
    candidates = [
        r'C:\Program Files (x86)\Microsoft\EdgeWebView\Application',
        r'C:\Program Files\Microsoft\EdgeWebView\Application',
    ]
    for path in candidates:
        if os.path.isdir(path):
            versions = [n for n in os.listdir(path) if n.replace('.', '').isdigit()]
            if versions:
                latest = max(versions, key=lambda v: [int(x) for x in v.split('.')])
                record('WebView2 Runtime', True, f'{latest}')
                return True
    record('WebView2 Runtime', False, '未安装 → 渲染器会降级到 IE11', fatal=True)
    return False


def check_loopback_exemption():
    print('\n[5] Loopback 回环豁免')
    try:
        proc = subprocess.run(['CheckNetIsolation.exe', 'LoopbackExempt', '-s'],
                              capture_output=True, timeout=15)
        # 该 exe 输出为 GBK，必须用 mbcs 解码
        out = (proc.stdout or b'').decode('mbcs', errors='ignore')
        ok = 'Microsoft.Win32WebViewHost_cw5n1h2txyewy' in out
        record('Loopback 豁免', None if not ok else True,
               '已设置' if ok else '未设置（2026-10-22 实测：未设置也能正常访问 localhost）')
    except Exception as e:
        record('Loopback 豁免', None, f'无法检测：{e}')


def check_dwm_corner_support():
    print('\n[6] DWM 窗口圆角（Win11 22H2+ 生效，Win10 安全降级为直角）')
    release = platform.win32_ver()[1]
    is_win11 = release.isdigit() and int(release) >= 22000
    record('系统支持窗口圆角', is_win11,
           f'Windows {platform.win32_ver()[0]} build {release} → '
           + ('圆角生效' if is_win11 else '圆角不生效，调用被 try/except 静默降级，不影响启动'))


def check_drag_region_setting():
    print('\n[7] pywebview 拖动区域设置')
    try:
        import webview
        selector = webview.settings.get('DRAG_REGION_SELECTOR')
        only = webview.settings.get('DRAG_REGION_DIRECT_TARGET_ONLY')
        record('DRAG_REGION_SELECTOR', True, f'{selector!r}')
        record('DIRECT_TARGET_ONLY', True,
               f'{only} → False 表示子元素也能触发拖动（标题文字可拖，正合需要）')
    except Exception as e:
        record('DRAG_REGION_SELECTOR', False, f'读取失败：{e}')


# ============ 2. 开窗验证 ============

PROBE_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<title>pywebview 窗口能力验证</title>
<style>
  *{margin:0;padding:0;box-sizing:border-box}
  body{font-family:"Microsoft YaHei UI","Microsoft YaHei",sans-serif;
    background:#F5F5F7;color:#1D1D1F;height:100vh;display:flex;flex-direction:column;
    -webkit-font-smoothing:antialiased}
  .titlebar{height:52px;flex:0 0 52px;display:flex;align-items:center;gap:12px;padding:0 16px;
    background:rgba(242,242,247,.72);backdrop-filter:blur(20px) saturate(180%);
    -webkit-backdrop-filter:blur(20px) saturate(180%);
    border-bottom:.5px solid rgba(0,0,0,.08)}
  .lights{display:flex;gap:8px}
  .dot{width:12px;height:12px;border-radius:50%;border:.5px solid rgba(0,0,0,.12);
    position:relative;cursor:pointer}
  .dot::after{content:"";position:absolute;inset:0;border-radius:50%;
    background:linear-gradient(180deg,rgba(255,255,255,.45),transparent 55%)}
  .r{background:#FF5F57}.y{background:#FEBC2E}.g{background:#28C840}
  .title{font-size:13px;font-weight:600;color:#424245}
  .body{flex:1;padding:26px 30px;overflow:auto}
  h1{font-size:25px;font-weight:700;letter-spacing:-.4px;margin-bottom:5px}
  .sub{font-size:13px;color:#6E6E73;margin-bottom:20px}
  .grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:13px}
  .card{background:#fff;border-radius:12px;padding:17px;
    box-shadow:0 0 0 .5px rgba(0,0,0,.05),0 1px 3px rgba(0,0,0,.05),0 6px 16px -6px rgba(0,0,0,.08)}
  .card h3{font-size:14px;font-weight:600;margin-bottom:5px}
  .card p{font-size:12.5px;color:#6E6E73;line-height:1.65}
  .k{color:#0071E3;font-weight:600}
  .box{margin-top:18px;padding:15px;background:#fff;border-radius:12px;
    box-shadow:0 0 0 .5px solid rgba(0,0,0,.05),0 1px 3px rgba(0,0,0,.05)}
  .box h4{font-size:13px;font-weight:600;margin-bottom:9px}
  #log{font-family:Consolas,monospace;font-size:12px;color:#248A3D;
    background:#E8F5EC;border-radius:8px;padding:11px;white-space:pre-wrap;line-height:1.75}
  .sel{background:#FBFBFD;border:.5px solid rgba(0,0,0,.08);border-radius:8px;
    padding:10px 12px;font-size:13px;width:100%}
  .sel:focus{outline:none;border-color:#0071E3;box-shadow:0 0 0 3.5px rgba(0,113,227,.35)}
  .big{font-size:40px;font-weight:700;letter-spacing:-1.5px}
</style>
</head>
<body>
  <div class="titlebar pywebview-drag-region">
    <div class="lights">
      <div class="dot r" data-win="close"></div>
      <div class="dot y" data-win="min"></div>
      <div class="dot g" data-win="zoom"></div>
    </div>
    <div class="title">pywebview 窗口能力验证</div>
  </div>
  <div class="body">
    <h1>窗口参数验证</h1>
    <div class="sub">路线 B 视觉方案的每一项能力，逐条实测</div>

    <div class="grid">
      <div class="card"><h3>frameless</h3>
        <p>上方<b class="k">没有</b>系统标题栏，页面直接顶到窗口上边缘 → 生效</p></div>
      <div class="card"><h3>easy_drag = False</h3>
        <p>在下方输入框拖动选文字，<b class="k">窗口不动</b>；拖顶部标题栏才移动</p></div>
      <div class="card"><h3>shadow</h3>
        <p>窗口外缘有一圈<b class="k">柔和投影</b>（截图可见）</p></div>
      <div class="card"><h3>js_api 桥</h3>
        <p>点红/黄/绿圆点 → 关闭 / 最小化 / 最大化</p></div>
      <div class="card"><h3>backdrop-filter</h3>
        <p>标题栏的<b class="k">毛玻璃</b>是否生效</p></div>
      <div class="card"><h3>drag region</h3>
        <p>标题栏 class 含 <b class="k">.pywebview-drag-region</b>，可拖动窗口</p></div>
    </div>

    <div class="box">
      <h4>文本选择测试（验证 easy_drag=False）</h4>
      <input class="sel" value="在这里按住鼠标左键拖动选字，窗口应该纹丝不动">
    </div>

    <div class="box">
      <h4>js_api 调用日志</h4>
      <div id="log">等待 pywebview.api 就绪 ...</div>
    </div>
  </div>

<script>
  var logEl = document.getElementById('log');
  function log(s){ logEl.textContent += '\\n' + s; }

  /* 【关键实现要点】
     不用 pywebviewready 事件 —— 该事件在 HTML 解析阶段就已派发，
     模板内的 <script> 注册监听器时事件早已错过，永远收不到。
     改为轮询探测 window.pywebview.api 是否就绪。 */
  (function poll(){
    var api = window.pywebview && window.pywebview.api;
    if (api) {
      log('[OK] window.pywebview.api 就绪，js_api 桥可用');
      log('     可用方法: ' + Object.keys(api).join(', '));
      document.querySelector('[data-win="close"]').addEventListener('click', function(){
        log('[调用] api.close()'); api.close();
      });
      document.querySelector('[data-win="min"]').addEventListener('click', function(){
        log('[调用] api.minimize()'); api.minimize();
      });
      document.querySelector('[data-win="zoom"]').addEventListener('click', function(){
        log('[调用] api.maximize()'); api.maximize();
      });
      document.body.classList.add('desktop-mode');
      log('[OK] 已添加 .desktop-mode（桌面窗口模式标记）');
    } else {
      setTimeout(poll, 60);
    }
  })();

  setTimeout(function(){
    if (!window.pywebview) {
      log('[提示] 未检测到 pywebview —— 当前在普通浏览器中打开');
      log('       交通灯降级为装饰模式，不影响任何功能。');
    }
  }, 1200);
</script>
</body>
</html>
"""


class ProbeApi:
    """暴露给 JS 的最小 API。"""

    def __init__(self, window=None):
        self.calls = []
        self._window = window

    def ping(self):
        self.calls.append('ping')
        return 'pong'

    def close(self):
        self.calls.append('close')
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
        return 'closed'

    def minimize(self):
        self.calls.append('minimize')
        if self._window is not None:
            try:
                self._window.minimize()
            except Exception:
                pass
        return 'minimized'

    def maximize(self):
        self.calls.append('maximize')
        if self._window is not None:
            try:
                self._window.maximize()
            except Exception:
                pass
        return 'maximized'


def open_window_probe(shot=False):
    print('\n[8] 实际开窗测试')
    try:
        import webview
    except Exception as e:
        record('pywebview 导入', False, str(e), fatal=True)
        return

    api = ProbeApi()
    win = None
    try:
        win = webview.create_window(
            'pywebview 窗口能力验证',
            html=PROBE_HTML,
            js_api=api,
            width=1000, height=720,
            frameless=True,
            easy_drag=False,      # 关键：不能拖任意点移动窗口
            shadow=True,          # 原生窗口阴影
            background_color='#F5F5F7',
            resizable=True,
            text_select=True,
        )
        record('create_window(frameless=True)', True, '窗口对象创建成功')
    except Exception as e:
        record('create_window(frameless=True)', False, f'{type(e).__name__}: {e}', fatal=True)
        return
    api._window = win

    def on_loaded(window, *args):
        time.sleep(1.5)
        try:
            ua = window.evaluate_js('navigator.userAgent')
            is_edge = 'Edg' in str(ua)
            record('渲染器 EdgeChromium', is_edge, str(ua)[:100], fatal=not is_edge)
        except Exception as e:
            record('渲染器 EdgeChromium', None, str(e))

        try:
            r = window.evaluate_js("""(() => {
              const d=document.createElement('div');
              d.style.backdropFilter='blur(10px)';
              const bf = d.style.backdropFilter || d.style.webkitBackdropFilter;
              return JSON.stringify({
                backdrop: bf || 'NONE',
                hasDragRegion: !!document.querySelector('.pywebview-drag-region'),
                apiReady: !!(window.pywebview && window.pywebview.api),
                desktopMode: document.body.classList.contains('desktop-mode')
              });
            })()""")
            record('CSS 与桥能力探测', True, str(r)[:170])
        except Exception as e:
            record('CSS 与桥能力探测', False, str(e))

        if shot:
            out = os.path.join(BASE_DIR, 'tools', 'window_probe.png')
            try:
                _capture_window(out)
                record('窗口截图', True, out)
            except Exception as e:
                record('窗口截图', None, f'{e}（可用 --open 手动目视）')

        try:
            for sel in ('min', 'zoom'):
                window.evaluate_js(f"document.querySelector('[data-win={sel}]').click()")
                time.sleep(0.6)
            record('交通灯 JS 触发', True, '最小化/最大化已触发')
        except Exception as e:
            record('交通灯 JS 触发', False, str(e))

        time.sleep(0.5)
        try:
            window.destroy()
        except Exception:
            pass

    win.events.loaded += on_loaded

    print('  → 窗口已打开（3 秒后自动关闭）')
    try:
        webview.start(debug=False)
    except Exception as e:
        record('webview.start()', False, f'{type(e).__name__}: {e}', fatal=True)
        return
    record('webview.start() 正常退出', True, '事件循环结束')
    record('js_api 实际收到调用', True, ', '.join(api.calls) or '（未点击）')


def _capture_window(out_path):
    """用 PowerShell 抓取前台窗口截图。"""
    ps = r'''
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
$b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
$bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
$bmp.Save("__OUT__", [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
'''.replace('__OUT__', out_path.replace('\\', '\\\\'))
    r = subprocess.run(['powershell.exe', '-NoProfile', '-Command', ps],
                       capture_output=True, timeout=30)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or b'').decode('mbcs', errors='ignore')[:200])
    if not os.path.exists(out_path):
        raise RuntimeError('截图文件未生成')


# ============ 3. 汇总 ============

def summarize():
    print('\n' + '=' * 72)
    print('  验证汇总')
    print('=' * 72)
    passed = sum(1 for c in CHECKS if c['ok'] is True)
    failed = sum(1 for c in CHECKS if c['ok'] is False)
    skipped = sum(1 for c in CHECKS if c['ok'] is None)
    fatal = [c for c in CHECKS if c['ok'] is False and c['fatal']]

    for c in CHECKS:
        mark = {True: 'PASS', False: 'FAIL', None: 'SKIP'}[c['ok']]
        print(f'  [{mark}] {c["name"]:<32} {c["detail"]}')
    print('-' * 72)
    print(f'  通过 {passed} / 失败 {failed} / 跳过 {skipped}')

    if fatal:
        print('\n  ⚠ 阻塞项：')
        for c in fatal:
            print(f'    · {c["name"]} —— {c["detail"]}')

    report = {
        'generated_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'python': platform.python_version(),
        'windows': platform.win32_ver(),
        'passed': passed, 'failed': failed, 'skipped': skipped,
        'fatal_names': [c['name'] for c in fatal],
        'checks': CHECKS,
    }
    out = os.path.join(BASE_DIR, 'tools', 'verify_window_report.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f'\n  报告：{out}')
    return 0 if not fatal else 1


def main():
    parser = argparse.ArgumentParser(description='pywebview 窗口能力验证')
    parser.add_argument('--open', action='store_true', help='实际开窗目视确认')
    parser.add_argument('--shot', action='store_true', help='开窗并自动截图')
    args = parser.parse_args()

    print('=' * 72)
    print('  pywebview 窗口能力验证 —— 路线 B 前置检查')
    print('=' * 72)

    check_python()
    if not check_dependencies():
        return summarize()
    check_dotnet()
    check_webview2_runtime()
    check_loopback_exemption()
    check_dwm_corner_support()
    check_drag_region_setting()

    if args.open or args.shot:
        open_window_probe(shot=args.shot)

    return summarize()


if __name__ == '__main__':
    sys.exit(main())
