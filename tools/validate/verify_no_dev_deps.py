# -*- coding: utf-8 -*-
"""
verify_no_dev_deps.py —— 验证打包产物不依赖开发环境（D-064 打包收尾）

【为什么需要】
本机装��� Python、装了 WebView2、装了 Edge，而且**项目源码树就在旁边**。
「exe 能跑」这件事在开发机上证明不了「目标机上也能跑」。

本脚本做三件事，把开发环境尽可能摘掉：
  1. 工作目录切到系统临时目录（远离项目源码树）
  2. 环境变量清空 PYTHONPATH / PYTHONHOME / VIRTUAL_ENV
     （防止 exe 意外捡到开发态的 venv 与解释器路径）
  3. 启动 exe 后逐个探测路由，并检查它是不是真的在监听

【它能证明什么 / 不能证明什么】
能证明：产物不依赖项目源码树、不依赖 PYTHONPATH 指向的 venv，
        不依赖当前工作目录，路由与静态资源在「干净环境」下全部可用。
不能证明：目标机没装 WebView2 时的 Edge 回退（那台机器上才有意义，
        已由 tools/verify_edge_fallback.py 单独覆盖）、
        以及真·全新 Windows 系统的 DLL 依赖差异（需另一台机器）。

用法：
    venv\\Scripts\\python.exe tools\\verify_no_dev_deps.py <产物目录>
"""
import os
import subprocess
import sys
import tempfile
import time
import urllib.request

TIMEOUT = 90


def probe(url):
    try:
        with urllib.request.urlopen(url, timeout=4) as r:
            return r.status, r.read()
    except Exception as e:
        return 0, str(e).encode('utf-8', 'ignore')


def main():
    dist_dir = sys.argv[1] if len(sys.argv) > 1 else os.path.join(
        os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
        'dist', '简历岗位匹配诊断系统')
    exe = os.path.join(dist_dir, '简历岗位匹配诊断系统.exe')
    if not os.path.isfile(exe):
        print('[FAIL] 找不到 exe:', exe)
        return 1

    # 1) 干净工作目录：系统临时目录，与项目源码树无关
    workdir = tempfile.mkdtemp(prefix='d064_clean_')
    # 2) 干净环境：摘掉所有指向开发态的变量
    env = {k: v for k, v in os.environ.items()
           if not k.startswith('PYTHON')
           and k not in ('VIRTUAL_ENV', 'PYTHONSTARTUP')}

    print('[测试] 产物目录:', dist_dir)
    print('[测试] 工作目录:', workdir, '（系统临时目录，非项目源码树）')
    print('[测试] 环境变量已摘除 PYTHONPATH / PYTHONHOME / VIRTUAL_ENV')

    proc = subprocess.Popen([exe], cwd=workdir, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    port = None
    base = None
    t0 = time.time()
    while time.time() - t0 < 40:
        # exe 的窗口走 pywebview，端口在控制台输出里
        line = proc.stdout.readline()
        if not line:
            break
        text = line.decode('utf-8', 'ignore').strip()
        if '服务端口' in text or 'http://127.0.0.1' in text:
            print('   ', text)
            for tok in text.replace('：', ' ').split():
                if tok.startswith('http://127.0.0.1:'):
                    base = tok.rstrip('/')
                    break
            if base:
                break
    if not base:
        # 兜底：从 5000 起扫
        for p in range(5000, 5040):
            st, _ = probe('http://127.0.0.1:%d/' % p)
            if st == 200:
                base = 'http://127.0.0.1:%d' % p
                break
    if not base:
        print('[FAIL] 未能确定服务端口（exe 没起来？）')
        try:
            proc.terminate()
        except Exception:
            pass
        return 1

    print('[测试] 服务地址:', base)
    ok = True
    for path in ('/', '/resume/', '/match/', '/jobs/', '/job/1', '/about',
                 '/static/icons.svg', '/static/fonts/InterVariable.ttf',
                 '/static/css/sd/fonts.css'):
        st, body = probe(base + path)
        mark = 'OK ' if st == 200 else 'FAIL'
        if st != 200:
            ok = False
        extra = ''
        if path.endswith('icons.svg'):
            extra = ' (%d bytes)' % len(body)
        if path.endswith('.ttf'):
            extra = ' (%d KB)' % (len(body) // 1024)
        print('  [%s] %-38s %s%s' % (mark, path, st, extra))

    # 首页必须真的引用了图标 sprite，否则图标方块是空的
    st, body = probe(base + '/')
    if st == 200 and b'icons.svg#i-doc' not in body:
        print('  [FAIL] 首页未引用 icons.svg#i-doc')
        ok = False
    else:
        print('  [OK ] 首页已引用图标 sprite')

    try:
        proc.terminate()
        proc.wait(timeout=10)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass

    print('\n[判定]', '[PASS] 产物在无开发环境依赖下全部可用' if ok
          else '[FAIL] 存在不可用项')
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
