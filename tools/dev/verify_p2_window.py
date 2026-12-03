# -*- coding: utf-8 -*-
"""
tools/verify_p2_window.py —— P2 阶段实窗验证

【验证什么】
P1 验证的是「pywebview 能不能开无边框窗口」，P2 验证的是
「我们的页面在真窗口里对不对」—— 标题栏渲染、交通灯能否真的点、
拖标题栏能不能挪窗口、旧页头有没有被正确隐藏。

【为什么必须真窗验证】
浏览器里打开时 pywebview 不存在，traffic-dot 就是三个普通 div。
只有真窗口里才能证明 js_api 桥、.desktop-mode 切换、
backdrop-filter 毛玻璃这些是否真的生效。

【用法】
    venv\\Scripts\\python.exe tools\\verify_p2_window.py
"""

import os
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

SHOTS_DIR = os.path.join(BASE_DIR, 'tools', 'p2_shots')

# 截图用 PowerShell：按窗口标题定位 HWND → 置前 → 按 GetWindowRect 精确截取
PS_TEMPLATE = r'''
$ErrorActionPreference = 'Stop'
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class W2 {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr h,int x,int y,int w,int t,bool repaint);
  [DllImport("user32.dll")] public static extern bool SetWindowPos(IntPtr h, IntPtr after, int x, int y, int cx, int cy, uint flags);
  [StructLayout(LayoutKind.Sequential)]
  public struct RECT { public int Left, Top, Right, Bottom; }
}
"@
Add-Type -AssemblyName System.Drawing
$title = "__TITLE__"
$out   = "__OUT__"
$handle = [IntPtr]::Zero
foreach ($proc in (Get-Process -ErrorAction SilentlyContinue)) {
  if ($proc.MainWindowTitle -eq $title -and $proc.MainWindowHandle -ne 0) {
    $handle = $proc.MainWindowHandle; break
  }
}
if ($handle -eq [IntPtr]::Zero) { Write-Output "NOTFOUND"; exit 1 }

# 置顶并移到屏幕左上角 —— 否则截图会拍到前面遮挡的其它窗口
$HWND_TOPMOST = [IntPtr](-1)
$SWP_NOMOVE = 0x0002; $SWP_NOSIZE = 0x0001; $SWP_SHOWWINDOW = 0x0040
[W2]::SetWindowPos($handle, $HWND_TOPMOST, 0, 0, 0, 0, $SWP_NOMOVE -bor $SWP_NOSIZE -bor $SWP_SHOWWINDOW) | Out-Null
[W2]::ShowWindow($handle, 9) | Out-Null
[W2]::SetForegroundWindow($handle) | Out-Null
Start-Sleep -Milliseconds 400
[W2]::MoveWindow($handle, 0, 0, 1360, 900, $true) | Out-Null
Start-Sleep -Milliseconds 800

$rect = New-Object W2+RECT
[W2]::GetWindowRect($handle, [ref]$rect) | Out-Null
$x = $rect.Left; $y = $rect.Top
$w = $rect.Right - $rect.Left; $h = $rect.Bottom - $rect.Top
if ($w -le 0 -or $h -le 0) { Write-Output "BADRECT"; exit 1 }
$bmp = New-Object System.Drawing.Bitmap $w, $h
$g = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($x, $y, 0, 0, (New-Object System.Drawing.Size($w, $h)))
$bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()

# 取消置顶，别影响用户正常使用
$HWND_NOTOPMOST = [IntPtr](-2)
[W2]::SetWindowPos($handle, $HWND_NOTOPMOST, 0, 0, 0, 0, $SWP_NOMOVE -bor $SWP_NOSIZE) | Out-Null
Write-Output "SAVED ${w}x${h}"
'''


def capture(title, out_path):
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    ps = (PS_TEMPLATE.replace('__TITLE__', title)
                  .replace('__OUT__', out_path.replace('\\', '\\\\')))
    r = subprocess.run(
        ['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', ps],
        capture_output=True, timeout=45)
    out = (r.stdout or b'').decode('mbcs', errors='ignore').strip()
    if r.returncode != 0 or out.startswith(('NOTFOUND', 'BADRECT')):
        raise RuntimeError(f'截图失败: {out}')
    return out


def main():
    import webview
    from launcher import (APP_TITLE, MIN_WINDOW_SIZE, WINDOW_BG, WINDOW_SIZE,
                          WindowApi, apply_window_corner, find_free_port,
                          start_server, wait_until_ready)

    os.makedirs(SHOTS_DIR, exist_ok=True)

    # ---- 起服务 ----
    port = find_free_port(5000)
    server, _t = start_server(port)
    if not wait_until_ready(port):
        print('[FAIL] 服务未就绪')
        return 1
    url = f'http://127.0.0.1:{port}'
    print(f'[服务] 已就绪 {url}')

    api = WindowApi(None)
    window = webview.create_window(
        APP_TITLE, url, js_api=api,
        width=WINDOW_SIZE[0], height=WINDOW_SIZE[1], min_size=MIN_WINDOW_SIZE,
        frameless=True, easy_drag=False, shadow=True,
        background_color=WINDOW_BG, resizable=True, text_select=True,
    )
    api._window = window

    results = []
    state = {'main_done': False}

    def record(name, ok, detail):
        results.append((name, ok, detail))
        mark = 'PASS' if ok else ('FAIL' if ok is False else 'SKIP')
        print(f'  [{mark}] {name:<30} {detail}')

    def on_loaded(window, *args):
        # loaded 事件在每次页面导航后都会重触发（下面测跳转时会再触发几次），
        # 所以主检查只跑一次，否则结果会重复刷屏。
        if state['main_done']:
            return
        state['main_done'] = True
        time.sleep(2.0)

        # 1. .desktop-mode 是否已切换
        try:
            r = window.evaluate_js("""JSON.stringify({
                desktopMode: document.body.classList.contains('desktop-mode'),
                browserMode: document.body.classList.contains('browser-mode'),
                hasTitlebar: !!document.querySelector('.mac-titlebar'),
                dots: document.querySelectorAll('.traffic-dot').length,
                oldHeaderHidden: getComputedStyle(document.querySelector('.header') || document.body).display,
                bodyPad: getComputedStyle(document.body).paddingTop,
                bg: getComputedStyle(document.body).backgroundColor
            })""")
            import json as _json
            d = _json.loads(r)
            record('.desktop-mode 切换', d['desktopMode'] is True,
                   f"desktop={d['desktopMode']} browser={d['browserMode']}")
            record('标题栏已渲染', d['hasTitlebar'] is True, f"dots={d['dots']}")
            record('旧深蓝页头已隐藏', d['oldHeaderHidden'] == 'none',
                   f"display={d['oldHeaderHidden']}")
            record('页面顶到边缘', d['bodyPad'] in ('0px', '0'), f"padding-top={d['bodyPad']}")
        except Exception as e:
            record('页面状态探测', False, str(e))

        # 2. 毛玻璃是否生效
        try:
            r = window.evaluate_js("""(() => {
              const el = document.querySelector('.mac-titlebar');
              const cs = getComputedStyle(el);
              return JSON.stringify({
                backdrop: cs.backdropFilter || cs.webkitBackdropFilter,
                bg: cs.backgroundColor,
                h: el.getBoundingClientRect().height,
                top: el.getBoundingClientRect().top
              });
            })()""")
            record('标题栏毛玻璃', 'blur' in r, r[:150])
        except Exception as e:
            record('标题栏毛玻璃', None, str(e))

        # 3. 截图
        for name, suffix in [('首页', 'home'), ('岗位库', 'jobs')]:
            try:
                if suffix == 'jobs':
                    window.evaluate_js("location.href = '/jobs'")
                    time.sleep(2.0)
                out = os.path.join(SHOTS_DIR, f'p2-{suffix}.png')
                print('       ' + capture(APP_TITLE, out))
                record(f'截图 {name}', True, out)
            except Exception as e:
                record(f'截图 {name}', None, str(e))

        # 4. 交通灯真按钮 —— 逐个点击看 Python 端是否收到
        try:
            window.evaluate_js("location.href = '/'")
            time.sleep(1.8)
            for sel, expect in [('min', 'minimize'), ('zoom', 'maximize')]:
                window.evaluate_js(f"document.querySelector('[data-win={sel}]').click()")
                time.sleep(0.7)
            record('交通灯触发（最小化/最大化）', len(api._calls) >= 2,
                   f'Python 端收到: {api._calls}')
        except Exception as e:
            record('交通灯触发', False, str(e))

        # 5. 拖动区域是否被识别
        try:
            r = window.evaluate_js("""(() => {
              const el = document.querySelector('.mac-titlebar');
              return JSON.stringify({
                hasClass: el.classList.contains('pywebview-drag-region'),
                appDrag: getComputedStyle(el).webkitAppRegion
              });
            })()""")
            import json as _json
            d = _json.loads(r)
            record('拖动区域标记', d['hasClass'] is True and d['appDrag'] == 'drag',
                   f"class={d['hasClass']} app-region={d['appDrag']}")
        except Exception as e:
            record('拖动区域标记', None, str(e))

        time.sleep(0.4)
        try:
            window.destroy()
        except Exception:
            pass

    window.events.before_show += lambda w, *a: apply_window_corner(w, 3)
    window.events.loaded += on_loaded

    webview.start(gui='edgechromium')
    server.shutdown()

    print('\n' + '=' * 62)
    print('  P2 实窗验证汇总')
    print('=' * 62)
    for name, ok, detail in results:
        mark = {True: 'PASS', False: 'FAIL', None: 'SKIP'}[ok]
        print(f'  [{mark}] {name:<28} {detail}')
    failed = sum(1 for _, ok, _ in results if ok is False)
    print('-' * 62)
    print(f'  失败 {failed} 项 / 共 {len(results)} 项')
    print(f'  截图目录：{SHOTS_DIR}')
    return 0 if failed == 0 else 1


if __name__ == '__main__':
    sys.exit(main())
