# -*- coding: utf-8 -*-
"""
build.spec —— PyInstaller 打包配置（D-042）

目标：产出 `dist/简历岗位匹配系统/`，整目录拷到演示机双击 exe 即用，
      目标机不需 Python、不需联网。

【为什么用 --onedir 而不是 --onefile】
--onefile 每次启动都要把 PyMuPDF / scikit-learn / scipy 这些含 C 扩展的库
解压到临时目录：启动慢、杀毒软件常误报、答辩现场翻车概率高。
--onedir 是一次性解包，稳定性好得多，代价只是目录大一点。

【为什么必须 --collect-data jieba】
jieba 的分词词典是**数据文件**（不是 .py），PyInstaller 不会自动带。
漏了它不会报错，只会让分词静默失效 → TF-IDF 结果全错 → 匹配分数失真。
这是本项目最容易踩且最难发现的坑。

【--collect-all pymupdf】
PyMuPDF 2.x 带了一堆 .so/.dll 与字体资源，需要整体收集。

用法：
    venv\\Scripts\\python.exe -m PyInstaller build.spec --noconfirm
"""

import os

BASE = os.path.abspath(SPECPATH)

# ---------- 随包携带的数据目录 ----------
# 这些是**只读**资源，运行时从 _internal 下读取
datas = [
    ('templates', 'templates'),      # Jinja2 页面模板
    ('static', 'static'),            # CSS / JS / 离线 ECharts
    ('jobs', 'jobs'),                # 15 份真实岗位 JD（D-051：演示只用预置 txt）
    ('resumes', 'resumes'),          # 29 份演示简历
    ('demo_data', 'demo_data'),      # 初始快照与技能词典
    ('data', 'data'),                # 种子数据库（首次运行复制到可写位置）
    ('config_local.py', '.'),        # API Key（用户要求打进包）
]

# ---------- 随包携带的验证脚本 ----------
# 【为什么只收这 4 个，而不是整个 tools/ 目录】
# tools/ 里有两类东西：
#   ① 验证脚本（validate_*.py）—— 答辩现场要能当场跑出量化数字，必须带；
#   ② 数据生产工具（jd_image_to_txt.py / gen_*.py / fix_legacy_resumes.py 等）
#      —— 属于「项目外的数据准备环节」。
# 依据 D-051：系统**不需要具备 JD 图片识别能力**，演示只用提前准备好的
# txt + PDF。若把 jd_image_to_txt.py 打进包，交付物里就多了一个
# 「现场上传 JD 图片」的误导性入口 —— 演示时误点反而是事故。
# 排除它是「交付边界」问题，不只是体积问题。
VALIDATE_SCRIPTS = [
    'tools/validate_m1.py',
    'tools/validate_extractor.py',
    'tools/validate_scoring.py',
    'tools/validate_m3.py',
]
datas += [(f, os.path.join('tools', os.path.basename(f)))
          for f in VALIDATE_SCRIPTS]

# ---------- 随包携带的第三方数据文件 ----------
# jieba 的分词词典是**数据文件**（dict.txt / idf.txt），不是 .py，
# PyInstaller 的静态分析不会自动带上。漏了它不会报错，
# 只会让分词静默失效 → TF-IDF 结果全错 → 匹配分数失真。
# 这是本项目最容易踩且最难发现的坑，所以用 --collect-data 整体收集。
collect_data = ['jieba']
# pymupdf：带 .so/.dll 与字体资源
# pythonnet：带 runtime/Python.Runtime.dll 等 .NET 程序集（pywebview 的 edgechromium 后端要用）
# pywebview：带 webview/js 下的注入脚本与 webview/lib 下的 WebView2 加载器
#   —— 漏了它窗口能开，但 js_api 桥（交通灯点击）会静默失效。
#   注：pywebview 官方自带 PyInstaller hook，会自动收集一部分；
#   这里显式加上是为了把 webview/lib 里的 DLL 也一并带走。
collect_all = ['pymupdf', 'pythonnet', 'pywebview']

hiddenimports = [
    # 动态导入的模块：PyInstaller 静态分析扫不到，需手工声明
    'jieba',
    'jieba.analyse',
    'jieba._compat',
    'sklearn.feature_extraction.text',
    'sklearn.metrics.pairwise',
    'sklearn.preprocessing',
    'sklearn.utils',
    'scipy.sparse',
    'scipy.special',
    'scipy.linalg',
    'pymupdf',
    'fitz',
    'pdfplumber',
    'pypdf',
    'docx',
    'openai',
    'reportlab.pdfgen.canvas',
    'engineio.async_drivers.threading',
]

# 排除用不到的大块头，减少体积
excludes = [
    'onnxruntime',      # openai 的可选依赖，项目完全不用（45MB）
    'networkx',         # 同上（15MB）
    'tkinter',
    'matplotlib',
    'IPython',
    'jupyter',
    'notebook',
    'pytest',
    'setuptools',
    'pip',
    'wheel',
]

a = Analysis(
    ['launcher.py'],
    pathex=[BASE],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
    collect_data=collect_data,
    collect_all=collect_all,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name='简历岗位匹配诊断系统',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,            # UPX 压缩会触发部分杀软误报，且对含 C 扩展的库易出问题
    console=True,         # 保留控制台：出错时能看到原因，答辩时更有底气
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name='简历岗位匹配诊断系统',
)
