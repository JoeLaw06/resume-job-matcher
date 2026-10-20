# -*- coding: utf-8 -*-
"""
launcher.py —— 桌面应用启动器（D-042）

【它解决什么问题】
答辩现场双击后要弹出一个**独立的应用窗口**（无地址栏、无标签页），
而不是让人打开浏览器敲 http://127.0.0.1:5000。

【工作方式】
    1. 后台线程启动 Flask（werkzeug 的 make_server，端口自动选空闲的）
    2. 前台开窗口，指向 http://127.0.0.1:<port>
    3. 窗口关闭 → 服务随之退出，进程干净结束

【为什么不用 app.run()】
app.run() 是阻塞式的且自带 reloader 逻辑，窗口就没法在前台开了。
这里改用 make_server + 线程，端口/窗口的时序完全可控。

【窗口方案：优先 pywebview，自动回退 Edge --app】
    · pywebview  —— 窗口可完全自定义（无边框、可改标题栏图标），最像原生应用。
                    但它的 edgechromium 后端依赖 **WebView2 Runtime**，
                    而 **Win10 不保证预装**（Win11 才预装）。
    · Edge --app  —— Edge 是 Windows 系统预装，`--app=` 模式开出的窗口
                    同样没有地址栏/标签页/书签栏，零额外依赖。

    所以：先试 pywebview，抛任何异常就回退到 Edge --app。
    两条路都能满足「独立窗口」这个要求，区别只是窗口外观精细度。

【命令行参数】
    --port N      指定端口（默认自动选空闲端口，避开 5000 被占用的情况）
    --no-window   只启动服务不开窗口（调试用）
    --browser     强制用系统默认浏览器打开（调试用，不走独立窗口）
"""

import argparse
import os
import socket
import sys
import threading
import time
import webbrowser

# 保证从任意工作目录启动都能 import 到项目模块
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

APP_TITLE = '简历岗位匹配诊断系统'
WINDOW_SIZE = (1360, 900)


# ============ 端口选择 ============

def find_free_port(preferred=5000):
    """
    找一个可用的端口。

    优先用 preferred（5000）；被占用则让系统随机分配一个。
    为什么要随机：演示机上可能有别的服务占着 5000，
    硬报错会让"双击就开"变成"双击就报错"。
    """
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(('127.0.0.1', preferred))
            return preferred
        except OSError:
            pass

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


# ============ 后台服务 ============

def start_server(port):
    """
    在后台线程里跑 Flask，返回 (server, thread)。

    用 werkzeug 的 make_server 而不是 app.run()，因为后者是阻塞的。
    """
    from werkzeug.serving import make_server
    from app import app

    server = make_server('127.0.0.1', port, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def wait_until_ready(port, timeout=10.0):
    """等服务真正能接受连接再开窗口，避免窗口打开瞬间显示"无法访问此页面"。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=0.5):
                return True
        except OSError:
            time.sleep(0.15)
    return False


# ============ 窗口方案 ============

def _open_edge_app_window(url):
    """
    用 Edge 的 --app 模式开独立窗口。

    --app 模式与普通浏览器窗口的区别：没有地址栏、没有标签页、
    没有书签栏、没有「后退/前进」按钮 —— 外观就是一个独立应用。

    【为什么需要这条回退路径】
    pywebview 依赖 WebView2 Runtime，Win10 不保证预装。
    Edge 则是 Windows 10/11 的系统预装浏览器，--app 模式零额外依赖，
    是「一定有窗口」的最后保障。

    返回 True 表示成功调起了 Edge。
    """
    # Edge 的常见安装位置（32 位与 64 位两个 Program Files）
    candidates = [
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
        # 用户级安装
        os.path.expandvars(r'%LOCALAPPDATA%\Microsoft\Edge\Application\msedge.exe'),
    ]

    edge_exe = None
    for path in candidates:
        if os.path.exists(path):
            edge_exe = path
            break

    if edge_exe is None:
        # 兜底：用系统默认浏览器（至少不会完全没有界面）
        webbrowser.open(url)
        return False

    # --app=URL  开独立窗口；--window-size 固定初始尺寸
    args = [
        edge_exe,
        f'--app={url}',
        f'--window-size={WINDOW_SIZE[0]},{WINDOW_SIZE[1]}',
        # 演示机上不要弹「首次使用需设置」向导
        '--no-first-run',
        '--no-default-browser-check',
        # 不把演示机的浏览历史写进用户配置目录
        '--user-data-dir=' + os.path.join(_user_data_dir(), 'edge-profile'),
    ]
    try:
        # subprocess.Popen 而非 os.system：非阻塞，父进程不等待
        import subprocess
        subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except Exception:
        webbrowser.open(url)
        return False


def _user_data_dir():
    """Edge 的用户数据目录，放到用户可写位置。"""
    base = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    path = os.path.join(base, 'ResumeJobMatcher', 'edge-profile')
    os.makedirs(path, exist_ok=True)
    return path


def open_window(url, force_browser=False):
    """
    打开应用窗口。返回窗口方案名称（用于日志与答辩说明）。

    顺序：pywebview → Edge --app → 系统默认浏览器
    """
    if force_browser:
        webbrowser.open(url)
        return '系统默认浏览器'

    # ---- 方案 1：pywebview（窗口最原生）----
    try:
        import webview
        webview.create_window(
            APP_TITLE, url,
            width=WINDOW_SIZE[0], height=WINDOW_SIZE[1],
            min_size=(1100, 700),
        )
        webview.start()
        return 'pywebview'
    except Exception as e:
        # WebView2 缺失 / pythonnet 缺失 / 其它任何问题都走这里
        print(f'[窗口] pywebview 不可用（{type(e).__name__}: {e}），'
              f'回退到 Edge --app 模式', flush=True)

    # ---- 方案 2：Edge --app（Win10 一定有）----
    if _open_edge_app_window(url):
        return 'Edge --app'

    # ---- 方案 3：系统默认浏览器（最后兜底）----
    webbrowser.open(url)
    return '系统默认浏览器'


# ============ 入口 ============

def main():
    parser = argparse.ArgumentParser(description=f'{APP_TITLE} 桌面启动器')
    parser.add_argument('--port', type=int, default=0,
                        help='指定端口（默认自动选空闲端口）')
    parser.add_argument('--no-window', action='store_true',
                        help='只启动服务不开窗口（调试用）')
    parser.add_argument('--browser', action='store_true',
                        help='用系统默认浏览器打开（调试用，不走独立窗口）')
    args = parser.parse_args()

    port = args.port or find_free_port(5000)
    print(f'[启动] {APP_TITLE} 正在启动，服务端口 {port}', flush=True)

    server, _thread = start_server(port)

    if not wait_until_ready(port):
        print('[错误] 服务启动超时', flush=True)
        server.shutdown()
        return 1

    url = f'http://127.0.0.1:{port}'

    if args.no_window:
        print(f'[启动] 服务已就绪：{url}（--no-window 模式，不开窗口）', flush=True)
        print('[提示] 按 Ctrl+C 退出', flush=True)
        try:
            while True:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        server.shutdown()
        return 0

    print(f'[窗口] 正在打开应用窗口：{url}', flush=True)
    scheme = open_window(url, force_browser=args.browser)
    print(f'[窗口] 窗口方案：{scheme}', flush=True)

    # 窗口关闭后服务一并退出
    server.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
