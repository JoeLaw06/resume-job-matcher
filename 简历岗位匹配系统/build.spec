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
    ('static', 'static'),            # CSS
    ('jobs', 'jobs'),                # 15 份真实岗位 JD
    ('resumes', 'resumes'),          # 29 份演示简历
    ('demo_data', 'demo_data'),      # 初始快照与技能词典
    ('data', 'data'),                # 种子数据库（首次运行复制到可写位置）
    ('tools', 'tools'),              # 验证脚本（答辩现场跑量化结果）
    ('config_local.py', '.'),        # API Key（用户要求打进包）
]

# ---------- 随包携带的第三方数据文件 ----------
# jieba 的分词词典是**数据文件**（dict.txt / idf.txt），不是 .py，
# PyInstaller 的静态分析不会自动带上。漏了它不会报错，
# 只会让分词静默失效 → TF-IDF 结果全错 → 匹配分数失真。
# 这是本项目最容易踩且最难发现的坑，所以用 --collect-data 整体收集。
collect_data = ['jieba']
# pymupdf：带 .so/.dll 与字体资源
# pythonnet：带 runtime/Python.Runtime.dll 等 .NET 程序集（pywebview 的 edgechromium 后端要用）
collect_all = ['pymupdf', 'pythonnet']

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
