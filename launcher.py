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
这里用 make_server + 线程，端口/窗口的时序完全可控。

【窗口方案：pywebview 无边框窗口，失败自动回退 Edge --app】
    · pywebview  —— 路线 B 方案。无边框窗口（frameless=True），
                    页面顶到四条边，窗口顶部由我们自己画 macOS 风格的
                    标题栏与红黄绿交通灯；交通灯是真按钮（通过 js_api
                    桥接调 destroy() / minimize() / maximize()）。
                    它的 edgechromium 后端依赖 **WebView2 Runtime**，
                    而 **Win10 不保证预装**（Win11 才预装）。
    · Edge --app  —— Edge 是 Windows 系统预装，`--app=` 模式开出的窗口
                    同样没有地址栏/标签页/书签栏，零额外依赖，
                    是「一定有窗口」的最后保障。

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

# ============================================================
# 控制台输出编码（打包态必需）
# ============================================================
# 【现象】
# 打包后的 exe 在 Windows 控制台里打中文全是乱码：
#     [����] ������λƥ�����ϵͳ ��������������˿�
# 而开发态（venv\Scripts\python.exe）完全正常。
#
# 【原因】
# PyInstaller 把源码按 **UTF-8** 编译进 exe，Python 的 stdout
# 默认按 **UTF-8** 写出；但 Windows 控制台的代码页默认是 **GBK(936)**，
# 于是「UTF-8 字节 → GBK 解码」就变成了乱码。
# 开发态不乱码是因为终端（Windows Terminal / PowerShell）
# 用了 UTF-8 代码页，而打包后的 exe 走的是 conhost 的默认代码页。
#
# 【修法】
# 启动时把 stdout/stderr 重新配置为 UTF-8，并让 Python 在输出时
# 用「replace」兜底（万一有字符真的编不进 GBK 也不至于抛异常）。
#
# 【为什么放在这里而不是 app.py】
# launcher.py 是 exe 的入口，所有控制台输出（含 app.py 里的）
# 都要经过它 —— 在这里设一次就够。且 `--no-window` 调试模式下
# 输出也走同一套编码。
try:
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    sys.stderr.reconfigure(encoding='utf-8', errors='replace')
except Exception:
    # 老版本 Python 或 stdout 被重定向为不可配置对象 → 忽略
    pass

# 保证从任意工作目录启动都能 import 到项目模块
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

APP_TITLE = '简历岗位匹配诊断系统'
WINDOW_SIZE = (1360, 900)
MIN_WINDOW_SIZE = (1100, 700)

# 窗口底色。与页面 --mac-window-bg 一致：
# 目的是 WebView 内容加载前的那一瞬间不闪白（frameless 下这个闪白很明显）。
WINDOW_BG = '#F5F5F7'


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


# ============ 窗口控制 API（js_api 桥）============

class WindowApi:
    """
    暴露给 JS 的窗口控制接口 —— 交通灯按钮的底层实现。

    【为什么需要它】
    路线 B 走的是 frameless 无边框窗口，Windows 的原生标题栏
    （含真正的最小化/最大化/关闭按钮）被去掉了。macOS 风格的
    红黄绿三个圆点必须自己画，但画出来的按钮如果不接功能就是假的 ——
    观众点一下没反应，比没有按钮更糟。所以用 pywebview 的 js_api
    把这几个动作真正接到窗口上。

    【JS 侧怎么用】
        await window.pywebview.api.close()
        await window.pywebview.api.minimize()
        await window.pywebview.api.maximize()

    【边界】
    只做窗口操作，不碰任何业务逻辑。这里绝不能出现评分、匹配、
    数据落库一类的东西 —— 那是 Flask 那边的事。
    """

    def __init__(self, window):
        self._window = window
        # 调用记录 —— 只用于自测脚本确认交通灯真的接到了，
        # 不参与任何业务逻辑，也不写日志（答辩时不需要这些噪音）
        self._calls = []

    def close(self):
        """关闭应用窗口。webview.start() 会随之返回，服务随即退出。"""
        self._calls.append('close')
        try:
            self._window.destroy()
        except Exception as e:
            print(f'[窗口] 关闭失败：{type(e).__name__}: {e}', flush=True)
        return 'closed'

    def minimize(self):
        """最小化到任务栏。"""
        self._calls.append('minimize')
        try:
            self._window.minimize()
        except Exception as e:
            print(f'[窗口] 最小化失败：{type(e).__name__}: {e}', flush=True)
        return 'minimized'

    def maximize(self):
        """
        在「最大化 / 还原」之间切换。

        macOS 的绿键就是这个行为：点一下铺满，再点一下还原。
        所以这里要先查当前状态再决定动作。
        """
        self._calls.append('maximize')
        try:
            if self._is_maximized():
                self._window.restore()
                return 'restored'
            self._window.maximize()
            return 'maximized'
        except Exception as e:
            print(f'[窗口] 最大化失败：{type(e).__name__}: {e}', flush=True)
            return 'failed'

    def is_maximized(self):
        """给 JS 用的状态查询。"""
        return self._is_maximized()

    def _is_maximized(self):
        """
        判断当前是否最大化。

        pywebview 的 window.state 在不同后端上表现不完全一致，
        所以这里做多重兜底：state 属性 → 窗口高度与屏幕高度比较。
        任何一步失败都返回 False（宁可判断成未最大化，
        也不要让绿键点了没反应）。
        """
        try:
            import webview
            state = getattr(self._window, 'state', None)
            maximized_state = getattr(webview.state, 'maximized', None)
            if state is not None and maximized_state is not None and state == maximized_state:
                return True
        except Exception:
            pass

        try:
            screen_h = self._window.height
            import webview
            screens = getattr(webview, 'screens', None)
            if screens and screen_h:
                for s in screens:
                    if abs(s.height - screen_h) <= 2:
                        return True
        except Exception:
            pass
        return False


# ============ Win11 窗口圆角 ============

def apply_window_corner(window, preference=3):
    """
    设置 DWM 窗口圆角（macOS 窗口的关键观感之一）。

    【DWM 属性说明】
        DWMWA_WINDOW_CORNER_PREFERENCE = 33
            0 = DEFAULT（跟随系统）
            1 = DONTCARE（不圆）
            2 = ROUND（大圆角）
            3 = ROUNDSMALL（小圆角 —— 最接近 macOS 的观感）

    【为什么 Win11 / Win10 不用写版本判断分支】
        两种系统走**同一次调用**，由 Windows 自己决定是否产生视觉圆角。
        Win10 的 DWM 不支持这个属性，调用会被接受但不产生视觉效果。
        这样不存在「版本判断写错了」的可能，比 if/else 分支更稳。

    【实测】
        Win10 22H2 (19045) 上调用不抛异常、不崩溃、进程正常退出。

    【句柄怎么拿 —— 这里踩过坑】
        pywebview 6.2.1 里 **没有** window.native.GetHandle()，
        实测抛 AttributeError。正确写法是走 .NET WinForms 的 Handle 属性。
    """
    try:
        import ctypes
        from ctypes import wintypes

        hwnd = window.native.Handle.ToInt32()
        ctypes.windll.dwmapi.DwmSetWindowAttribute(
            wintypes.HWND(hwnd),
            wintypes.DWORD(33),
            ctypes.byref(ctypes.c_int(preference)),
            4,
        )
        return True
    except Exception as e:
        # Win10 / API 不可用 → 静默降级为直角，不影响启动
        print(f'[窗口] 圆角设置跳过（{type(e).__name__}: {e}）', flush=True)
        return False


# ============ Edge --app 回退方案 ============

def _open_edge_app_window(url):
    """
    用 Edge 的 --app 模式开独立窗口。

    --app 模式与普通浏览器窗口的区别：没有地址栏、没有标签页、
    没有书签栏、没有「后退/前进」按钮 —— 外观就是一个独立应用。

    【为什么需要这条回退路径】
    pywebview 依赖 WebView2 Runtime，Win10 不保证预装；
    缺 pythonnet 也会直接 ImportError。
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


def _check_webview2_runtime():
    """
    检测 WebView2 Runtime 是否安装。

    【为什么必须查】
    pywebview 在 Windows 上的渲染器选择顺序是：
        edgechromium → edgehtml → mshtml(IE11)
    如果 WebView2 没装，它会**静默降级到 IE11 内核**，
    然后整套 CSS 方案（backdrop-filter / CSS 变量 / 圆角 / 阴影）
    大面积失效，界面会像 2005 年的网页 —— 而且**不报任何错**。

    所以这里显式指定 gui='edgechromium'，让它失败就报错，
    而不是悄悄降级。这里再查一遍是为了给用户一句人话提示。
    """
    candidates = [
        r'C:\Program Files (x86)\Microsoft\EdgeWebView\Application',
        r'C:\Program Files\Microsoft\EdgeWebView\Application',
    ]
    for path in candidates:
        if os.path.isdir(path):
            try:
                versions = [n for n in os.listdir(path) if n.replace('.', '').isdigit()]
                if versions:
                    latest = max(versions, key=lambda v: [int(x) for x in v.split('.')])
                    return True, latest
            except OSError:
                pass
    return False, None


def _open_pywebview_window(url):
    """
    用 pywebview 开无边框窗口。

    【关键参数逐个说明】
        frameless=True     去掉系统标题栏 → 页面顶到四条边，
                           我们自己画 macOS 风格的标题栏与交通灯。
        easy_drag=False    **必须关**。它的默认语义是「拖动页面任意点
                           都能移动窗口」。本项目有简历粘贴的 textarea、
                           岗位列表、长报告，开着的话用户想选一段文字
                           就会把窗口甩到屏幕另一侧 —— 答辩现场是事故级。
                           改用拖动区域选择器（.pywebview-drag-region），
                           只有标题栏能拖。
        shadow=True        Win32 原生窗口阴影（Windows only）。
        text_select=True   允许选中简历文本，配合 easy_drag=False 使用。
        background_color   内容加载前的底色，避免 frameless 下闪白。

    【gui='edgechromium'】
        显式指定渲染器，防止静默降级到 IE11。
    """
    try:
        import webview
    except Exception as e:
        # 常见原因：pywebview 没装，或 pythonnet 缺失
        print(f'[窗口] pywebview 不可用（{type(e).__name__}: {e}）', flush=True)
        return None

    has_runtime, version = _check_webview2_runtime()
    if not has_runtime:
        print('[窗口] 未检测到 WebView2 Runtime —— pywebview 会降级到 IE11 内核，'
              'CSS 方案将失效。请安装 Microsoft Edge WebView2 Evergreen Runtime。',
              flush=True)

    api = WindowApi(None)   # 先建壳，窗口对象在下面拿到后再回填
    window = None
    try:
        window = webview.create_window(
            APP_TITLE,
            url,
            js_api=api,
            width=WINDOW_SIZE[0],
            height=WINDOW_SIZE[1],
            min_size=MIN_WINDOW_SIZE,
            frameless=True,
            easy_drag=False,
            shadow=True,
            background_color=WINDOW_BG,
            resizable=True,
            text_select=True,
            confirm_close=False,
        )
        api._window = window
    except Exception as e:
        print(f'[窗口] 创建 pywebview 窗口失败（{type(e).__name__}: {e}）', flush=True)
        return None

    def on_before_show(window, *args):
        """窗口显示前设圆角。Win10 上不生效但也不报错。"""
        apply_window_corner(window, preference=3)

    window.events.before_show += on_before_show

    try:
        # gui='edgechromium' 显式指定渲染器：
        # 缺了它，WebView2 缺失时会静默降级到 IE11，整套 CSS 静默失效。
        webview.start(gui='edgechromium')
    except Exception as e:
        print(f'[窗口] pywebview 事件循环异常（{type(e).__name__}: {e}）', flush=True)
        return None

    return 'pywebview'


def open_window(url, force_browser=False):
    """
    打开应用窗口。返回窗口方案名称（用于日志与答辩说明）。

    顺序：pywebview 无边框 → Edge --app → 系统默认浏览器
    """
    if force_browser:
        webbrowser.open(url)
        return '系统默认浏览器'

    # ---- 方案 1：pywebview 无边框窗口（观感最好）----
    scheme = _open_pywebview_window(url)
    if scheme:
        return scheme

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
