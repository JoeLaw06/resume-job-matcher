# -*- coding: utf-8 -*-
"""
tools/shoot_cdp.py —— 用 Chrome DevTools 协议截 WebView 视口

【为什么换方案】
之前用 PowerShell 的 CopyFromScreen 抓屏截图，有两个绕不开的问题：
  1. DPI 虚拟化 —— 本机缩放 125%，PowerShell 进程默认不感知 DPI，
     GetWindowRect 返回的坐标与 CopyFromScreen 的抓取坐标对不上，
     结果就是「右边被切掉一截」，看起来像布局溢出。
  2. 遮挡 —— 窗口被别的窗口压住时会拍到遮挡物。

实测证明布局本身没问题：视口 1346px、第三张卡右边界 1166px、
documentElement.scrollWidth - innerWidth = -15（负值，无溢出）。

【本方案】
pywebview 支持 REMOTE_DEBUGGING_PORT，开启后 WebView2 会开一个调试端口。
用 CDP 的 Page.captureScreenshot 直接抓**视口内容**：
  · 不受屏幕坐标影响
  · 不受 DPI 影响
  · 不受遮挡影响
  · 拿到的就是 WebView 实际渲染的像素，所见即所得

【用法】
    venv\\Scripts\\python.exe tools\\shoot_cdp.py
"""

import base64
import json
import os
import socket
import struct
import sys
import time
import urllib.parse
import urllib.request

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

SHOTS_DIR = os.path.join(BASE_DIR, 'tools', 'p4_shots')
DEBUG_PORT = 9333
VIEWPORT_W = 1346
VIEWPORT_H = 862

PAGES = [
    ('/',               'home',        '首页'),
    ('/resume',         'resume',      '简历录入'),
    ('/match',          'match',       '岗位匹配'),
    ('/jobs',           'jobs',        '岗位库'),
    ('/job/1',          'job-detail',  '岗位详情'),
    ('/about',          'about',       '关于'),
    ('/dev/components', 'components',  '组件样张'),
    # 【为什么列表里没有等待页】
    # 等待页的真实路由是 /match/waiting?task_id=xxx —— 必须带一个**活的** task_id，
    # 而 task 存在服务进程内存里（见 D-057 配套注意）。
    # 原来这里写的是 '/waiting'，那个路由根本不存在（404），
    # 截出来的是 404 错误页，**会把 tools/shoot_report.py 拍的真等待页覆盖掉**。
    # 等待页截图请用 tools/shoot_report.py（它会真跑一次 /match/run 造出 task）。
]


# ============ CDP 客户端（最小实现）============

def _find_cdp_target(port, timeout=20, want_path=None):
    """
    从调试端口找到页面的 WebSocket 地址。

    【want_path —— 修「截图整体错位一页」的 bug】
    页面导航（location.href = ...）之后，WebView2 的 target 会换一个新的
    WebSocket URL，但**旧 target 在 /json/list 里还会留一小会儿**。
    原实现直接返回列表里第一个 page target，于是：
      · 导航到第 N 页时，抓到的是第 N-1 页残留的 target
      · 结果所有截图**整体错位一页**（p4-resume.png 里画的是岗位匹配页）

    交接文档里写过「必须轮询等新 target 的 URL 变成目标页再抓」，
    但代码里一直没实现这个判断 —— 这次实窗验证把它暴露出来了。

    修法：传 want_path 时，只接受 URL 路径匹配该路径的 target，
    并轮询等待它出现（最多 timeout 秒）。
    """
    deadline = time.time() + timeout
    last_err = None
    fallback = None
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/json/list',
                                        timeout=3) as r:
                targets = json.loads(r.read().decode('utf-8'))
            pages = [t for t in targets
                     if t.get('type') == 'page' and t.get('webSocketDebuggerUrl')]
            if want_path:
                # 两边都去掉尾斜杠；根路径 '/' 去掉斜杠后是空串，
                # 要归一成 '/' —— 否则 '/' 永远匹配不上（这是第一版的 bug）。
                norm = want_path.rstrip('/') or '/'
                for t in pages:
                    url = t.get('url') or ''
                    path = urllib.parse.urlparse(url).path or '/'
                    if (path.rstrip('/') or '/') == norm:
                        return t
                # 没匹配上：先留一个兜底（可能是 404 空页），继续等
                if pages and fallback is None:
                    fallback = pages[0]
            elif pages:
                return pages[0]
        except Exception as e:
            last_err = e
        time.sleep(0.4)
    if fallback is not None:
        print(f'[WARN] 未等到 URL 匹配 {want_path} 的 target，'
              f'退回 {fallback.get("url", "")[:60]}')
        return fallback
    raise RuntimeError(f'未找到 CDP 目标：{last_err}')


def _connect(ws_url):
    """
    建立 WebSocket 连接，返回 (socket, call)。

    手写最小客户端，不引入 websocket-client 依赖 ——
    免得为了截图给项目加一个第三方依赖。
    """
    rest = ws_url.split('://', 1)[1]
    hostport, _, path = rest.partition('/')
    host, _, port_s = hostport.partition(':')
    port = int(port_s or 80)

    sock = socket.create_connection((host, port), timeout=20)
    sock.settimeout(20)

    key = base64.b64encode(os.urandom(16)).decode()
    req = (
        f'GET /{path} HTTP/1.1\r\n'
        f'Host: {hostport}\r\n'
        'Upgrade: websocket\r\n'
        'Connection: Upgrade\r\n'
        f'Sec-WebSocket-Key: {key}\r\n'
        'Sec-WebSocket-Version: 13\r\n\r\n'
    )
    sock.sendall(req.encode())

    buf = b''
    while b'\r\n\r\n' not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise RuntimeError('WebSocket 握手失败')
        buf += chunk

    state = {'id': 0}

    def send_text(msg):
        payload = msg.encode('utf-8')
        header = bytearray([0x81])
        length = len(payload)
        if length < 126:
            header.append(0x80 | length)
        elif length < (1 << 16):
            header.append(0x80 | 126)
            header += struct.pack('>H', length)
        else:
            header.append(0x80 | 127)
            header += struct.pack('>Q', length)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        sock.sendall(bytes(header) + masked)

    def recv_exact(n):
        """读满 n 字节。socket.recv 可能返回少于请求的量，必须循环。"""
        out = b''
        while len(out) < n:
            chunk = sock.recv(n - len(out))
            if not chunk:
                raise RuntimeError('WebSocket 连接已断开')
            out += chunk
        return out

    def recv_text():
        data = b''
        while True:
            b1, b2 = recv_exact(2)
            opcode = b1 & 0x0F
            masked = b2 & 0x80
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack('>H', recv_exact(2))[0]
            elif length == 127:
                length = struct.unpack('>Q', recv_exact(8))[0]
            mask = recv_exact(4) if masked else None
            payload = recv_exact(length) if length else b''
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x8:
                raise RuntimeError('WebSocket 被关闭')
            if opcode == 0x9:
                sock.sendall(bytes([0x8A, 0x80]) + os.urandom(4))
                continue
            if opcode == 0xA:
                continue
            if opcode in (0x1, 0x2):
                data += payload
                if b2 & 0x80:
                    continue
                return data.decode('utf-8', errors='ignore')

    def call(method, params=None, timeout_s=20):
        state['id'] += 1
        mid = state['id']
        send_text(json.dumps({
            'id': mid, 'method': method, 'params': params or {},
        }))
        end = time.time() + timeout_s
        while time.time() < end:
            raw = recv_text()
            try:
                obj = json.loads(raw)
            except Exception:
                continue
            if obj.get('id') == mid:
                if 'error' in obj:
                    raise RuntimeError(f"{method} 失败：{obj['error']}")
                return obj.get('result')
        raise RuntimeError(f'{method} 超时')

    return sock, call


def _cdp_capture(ws_url, out_path, full_page=False):
    """抓一张视口截图。full_page=True 时抓整页（用于长页面）。"""
    sock, call = _connect(ws_url)
    try:
        call('Page.enable')
        call('Emulation.setDeviceMetricsOverride', {
            'width': VIEWPORT_W, 'height': VIEWPORT_H,
            'deviceScaleFactor': 1, 'mobile': False,
        })
        params = {'format': 'png', 'captureBeyondViewport': bool(full_page)}
        if full_page:
            # 整页截图需要先拿到内容尺寸
            metrics = call('Page.getLayoutMetrics')
            size = metrics.get('cssContentSize') or metrics.get('contentSize') or {}
            h = int(size.get('height') or VIEWPORT_H)
            call('Emulation.setDeviceMetricsOverride', {
                'width': VIEWPORT_W, 'height': h,
                'deviceScaleFactor': 1, 'mobile': False,
            })
            time.sleep(0.8)
        res = call('Page.captureScreenshot', params)
        data = base64.b64decode(res['data'])
        with open(out_path, 'wb') as f:
            f.write(data)
        return len(data)
    finally:
        try:
            sock.close()
        except Exception:
            pass


# ============ 主流程 ============

def main():
    import webview
    from launcher import (APP_TITLE, MIN_WINDOW_SIZE, WINDOW_BG, WINDOW_SIZE,
                          WindowApi, apply_window_corner, find_free_port,
                          start_server, wait_until_ready)

    os.makedirs(SHOTS_DIR, exist_ok=True)

    port = find_free_port(5000)
    server, _t = start_server(port)
    if not wait_until_ready(port):
        print('[FAIL] 服务未就绪')
        return 1
    url = f'http://127.0.0.1:{port}'
    print(f'[服务] {url}')

    webview.settings['REMOTE_DEBUGGING_PORT'] = DEBUG_PORT

    api = WindowApi(None)
    window = webview.create_window(
        APP_TITLE, url, js_api=api,
        width=WINDOW_SIZE[0], height=WINDOW_SIZE[1], min_size=MIN_WINDOW_SIZE,
        frameless=True, easy_drag=False, shadow=True,
        background_color=WINDOW_BG, resizable=True, text_select=True,
    )
    api._window = window

    state = {'ready': False}

    def on_loaded(window, *args):
        if state['ready']:
            return
        state['ready'] = True
        time.sleep(2.5)

        try:
            target = _find_cdp_target(DEBUG_PORT)
            print(f'[CDP] 已连接 {target.get("url", "")[:60]}')
        except Exception as e:
            print(f'[FAIL] CDP 连接失败：{e}')
            try:
                window.destroy()
            except Exception:
                pass
            return

        for path, slug, name in PAGES:
            try:
                window.evaluate_js(f"location.href = '{path}'")
                time.sleep(1.2)
                # 每次都重新查 target —— 页面导航后 WebSocket 目标会变，
                # 复用旧连接会立刻断开。
                # want_path：只接受 URL 匹配本页的 target，
                # 否则会抓到上一页残留的 target，导致所有截图整体错位一页。
                tgt = _find_cdp_target(DEBUG_PORT, want_path=path)
                out = os.path.join(SHOTS_DIR, f'p4-{slug}.png')
                # 截图尺寸异常小 = 截到的是 404/空白页，不写盘
                # （否则会用一张废图覆盖掉之前拍对的截图）
                MIN_PLAUSIBLE = 40000
                # 组件样张页很长：整页截一份看全貌，再截一份视口看细节
                if slug == 'components':
                    size = _cdp_capture(tgt['webSocketDebuggerUrl'], out,
                                         full_page=True)
                    out2 = os.path.join(SHOTS_DIR, 'p4-components-top.png')
                    window.evaluate_js("window.scrollTo(0, 0)")
                    time.sleep(0.6)
                    _cdp_capture(tgt['webSocketDebuggerUrl'], out2, full_page=False)
                    print(f'  [OK] {name:8} {path:12} {size} bytes（含首屏细节图）')
                    continue
                size = _cdp_capture(tgt['webSocketDebuggerUrl'], out,
                                     full_page=False)
                if size < MIN_PLAUSIBLE:
                    print(f'  [WARN] {name:8} {path:12} 截图仅 {size} 字节'
                          f'（疑似 404/空白页），已丢弃不写盘')
                    try:
                        os.remove(out)
                    except OSError:
                        pass
                    continue
                print(f'  [OK] {name:8} {path:12} {size} bytes')
            except Exception as e:
                print(f'  [FAIL] {name:8} {path:12} {e}')

        time.sleep(0.4)
        try:
            window.destroy()
        except Exception:
            pass

    window.events.before_show += lambda w, *a: apply_window_corner(w, 3)
    window.events.loaded += on_loaded

    webview.start(gui='edgechromium')
    server.shutdown()
    print(f'\n截图目录：{SHOTS_DIR}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
