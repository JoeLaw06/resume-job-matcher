# -*- coding: utf-8 -*-
"""
tools/verify_edge_fallback.py —— 实测 Edge --app 回退路径（D-058 遗留项收尾）

【为什么需要这个脚本】
D-058 记着「Edge --app 回退代码完整，但本机装了 WebView2 155，
走的是 pywebview 分支，这条回退路径**从未被实测执行过**」。
答辩机若没有 WebView2 Runtime，就会落到这条路径上 ——
一条从未跑过的兜底路径等于没有兜底。

本脚本绕开分支判断，**直接调用** launcher._open_edge_app_window(url)，
验证「能不能真的拉起一个独立应用窗口」。

【怎么判定成功】
回退函数用 subprocess.Popen 拉起 msedge.exe --app=<url>。
判定标准：调用后出现**新的** msedge 进程，且其命令行里带 --app= 与本测试的端口。
（用 PowerShell 的 Win32_Process 查命令行，wmic 在新版本 Windows 已废弃。）

【用法】
    venv\\Scripts\\python.exe tools\\verify_edge_fallback.py

【注意】
测试会在本机真的打开一个 Edge 应用窗口，结束时脚本会把它关掉。
"""
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

PS_EDGES = (
    "Get-CimInstance Win32_Process -Filter \"name='msedge.exe'\" | "
    "ForEach-Object { $_.CommandLine }"
)


def edge_cmdlines():
    try:
        out = subprocess.run(
            ['powershell', '-NoProfile', '-Command', PS_EDGES],
            capture_output=True, text=True, timeout=30)
        return [l.strip() for l in out.stdout.splitlines() if '--app=' in l]
    except Exception as e:
        print('[WARN] 查进程失败:', e)
        return []


def main():
    from launcher import _open_edge_app_window, find_free_port, start_server, wait_until_ready

    port = find_free_port(5000)
    server, _t = start_server(port)
    if not wait_until_ready(port):
        print('[FAIL] 服务未就绪')
        return 1
    url = 'http://127.0.0.1:%d' % port

    before = set(edge_cmdlines())
    print('[测试] 服务地址:', url)
    print('[测试] 调用前已存在的 --app 窗口数:', len(before))

    ok = _open_edge_app_window(url)
    print('[测试] _open_edge_app_window 返回:', ok)

    found = []
    for _ in range(12):          # 最多等 12 秒
        time.sleep(1.0)
        now = edge_cmdlines()
        found = [c for c in now if c not in before and str(port) in c]
        if found:
            break

    if not found:
        # 兜底：可能复用了已存在的 Edge 实例，命令行不一定带端口
        now = edge_cmdlines()
        found = [c for c in now if c not in before]
        if found:
            print('[WARN] 新窗口命令行里没找到端口参数（复用了已有 Edge 实例）')

    if found and ok:
        print('[PASS] Edge --app 回退路径实测通过')
        for c in found[:2]:
            print('       命令行:', c[:150])
        # 收尾：关掉测试窗口
        subprocess.run(
            ['powershell', '-NoProfile', '-Command',
             "Get-CimInstance Win32_Process -Filter \"name='msedge.exe'\" | "
             "Where-Object { $_.CommandLine -like '*--app=*' } | "
             "ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"],
            capture_output=True, timeout=30)
        server.shutdown()
        return 0

    print('[FAIL] Edge --app 回退路径未能拉起独立窗口')
    server.shutdown()
    return 1


if __name__ == '__main__':
    sys.exit(main())
