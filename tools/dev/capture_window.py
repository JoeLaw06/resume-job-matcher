# -*- coding: utf-8 -*-
"""
tools/capture_window.py —— pywebview 窗口截图取证

【为什么单独拆一个文件】
pywebview 的 edgechromium 后端在 Windows 上跑在 msedgewebview2.exe 进程里，
而 WebView2 的宿主窗口（就是 pywebview 创建的那扇窗）属于 python.exe 进程。
按进程名找窗口会找到一堆子进程窗口，按标题找才准。

【用法】
    venv\\Scripts\\python.exe tools\\capture_window.py
"""

import os
import subprocess
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)
sys.path.insert(0, os.path.join(BASE_DIR, 'tools'))

OUT = os.path.join(BASE_DIR, 'tools', 'window_probe.png')

# 截图用的 PowerShell 片段：按窗口标题找 HWND → 置前 → 按 GetWindowRect 精确截取
PS_TEMPLATE = r'''
$ErrorActionPreference = 'Stop'
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Win {
  [DllImport("user32.dll")] public static extern bool SetForegroundWindow(IntPtr h);
  [DllImport("user32.dll")] public static extern bool ShowWindow(IntPtr h, int cmd);
  [DllImport("user32.dll")] public static extern bool GetWindowRect(IntPtr h, out RECT r);
  [DllImport("user32.dll")] public static extern bool MoveWindow(IntPtr h,int x,int y,int w,int t,bool repaint);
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
    $handle = $proc.MainWindowHandle
    break
  }
}
if ($handle -eq [IntPtr]::Zero) {
  Write-Output "NOTFOUND:no window titled [$title]"
  exit 1
}

[Win]::ShowWindow($handle, 9) | Out-Null     # SW_RESTORE
[Win]::SetForegroundWindow($handle) | Out-Null
Start-Sleep -Milliseconds 800

$rect = New-Object Win+RECT
[Win]::GetWindowRect($handle, [ref]$rect) | Out-Null
$x = $rect.Left; $y = $rect.Top
$w = $rect.Right - $rect.Left
$h = $rect.Bottom - $rect.Top
if ($w -le 0 -or $h -le 0) { Write-Output "BADRECT"; exit 1 }

$bmp = New-Object System.Drawing.Bitmap $w, $h
$g   = [System.Drawing.Graphics]::FromImage($bmp)
$g.CopyFromScreen($x, $y, 0, 0, (New-Object System.Drawing.Size($w, $h)))
$bmp.Save($out, [System.Drawing.Imaging.ImageFormat]::Png)
$g.Dispose(); $bmp.Dispose()
Write-Output "SAVED ${w}x${h} at ${x},${y} -> $out"
'''


def capture(title, out_path):
    ps = (PS_TEMPLATE.replace('__TITLE__', title)
                  .replace('__OUT__', out_path.replace('\\', '\\\\')))
    r = subprocess.run(['powershell.exe', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-Command', ps],
                       capture_output=True, timeout=45)
    out = (r.stdout or b'').decode('mbcs', errors='ignore').strip()
    err = (r.stderr or b'').decode('mbcs', errors='ignore').strip()
    if r.returncode != 0:
        raise RuntimeError(f'截图失败 rc={r.returncode}: {out} {err}')
    return out


def main():
    import webview
    from verify_window import PROBE_HTML, ProbeApi

    api = ProbeApi()
    title = 'pywebview 窗口能力验证'
    win = webview.create_window(
        title, html=PROBE_HTML, js_api=api,
        width=1000, height=720,
        frameless=True, easy_drag=False, shadow=True,
        background_color='#F5F5F7', resizable=True, text_select=True,
    )

    def on_loaded(window, *args):
        time.sleep(2.0)
        try:
            print(capture(title, OUT))
        except Exception as e:
            print('截图异常:', e)
        time.sleep(0.4)
        try:
            window.destroy()
        except Exception:
            pass

    win.events.loaded += on_loaded
    webview.start(debug=False)
    print('js_api 调用:', api.calls)


if __name__ == '__main__':
    main()
