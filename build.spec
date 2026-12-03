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
    # 答辩包（带 14 个演示岗位）
    set SEED_VARIANT=defense && venv\\Scripts\\python.exe -m PyInstaller build.spec --noconfirm
    # 用户包（岗位库为空）
    set SEED_VARIANT=user && venv\\Scripts\\python.exe -m PyInstaller build.spec --noconfirm

【D-066：两种交付形态】
用户包的岗位库应当是空的 —— 岗位是用户自己上传 JD 加进来的。
但答辩现场需要现成岗位，否则演示时要现场上传 14 份 JD。
所以由环境变量 SEED_VARIANT 决定收哪一份种子库
（两者都由 tools/build_seed_db.py --variant 生成）：
    defense → data_seed/       带 jobs 行
    user    → data_seed_user/  jobs 为空
"""

import os

BASE = os.path.abspath(SPECPATH)

# ---------- 交付形态（D-066） ----------
SEED_VARIANT = os.environ.get('SEED_VARIANT', 'defense').strip().lower()
if SEED_VARIANT not in ('defense', 'user'):
    print(f'[FATAL] SEED_VARIANT 只能是 defense 或 user，收到：{SEED_VARIANT}')
    raise SystemExit(2)

SEED_DIRS = {'defense': 'data_seed', 'user': 'data_seed_user'}
SEED_DIR = SEED_DIRS[SEED_VARIANT]
if not os.path.isdir(os.path.join(BASE, SEED_DIR)):
    print(f'[FATAL] 种子库目录不存在：{SEED_DIR}')
    print(f'        先跑：venv\\Scripts\\python.exe tools\\build_seed_db.py --variant {SEED_VARIANT}')
    raise SystemExit(2)
print(f'[变体] {SEED_VARIANT}  →  种子库 {SEED_DIR}')

# ---------- 随包携带的数据目录 ----------
# 这些是**只读**资源，运行时从 _internal 下读取
datas = [
    ('templates', 'templates'),      # Jinja2 页面模板
    ('static', 'static'),            # CSS / JS / 离线 ECharts
    # 随包携带的 JD 素材目录。
    # 【D-066 注意】用户包也带 jobs/ 素材 —— 不是为了让用户看到预置岗位
    # （用户包种子库 jobs 表是空的，岗位库页仍然是空的），
    # 而是为了让「载入演示岗位」这个按钮在两个包里行为一致，
    # 同时 jobs/ 是 validate_jd_ocr.py 保真度回归集的生成源。
    # 用户包的 UI 上不会出现预置岗位，只有他自己添加的。
    (os.path.join('resources', 'jobs'), os.path.join('resources', 'jobs')),                # 15 份真实岗位 JD 素材
    (os.path.join('resources', 'resumes'), os.path.join('resources', 'resumes')),          # 29 份演示简历（UI 不可见，仅供回归脚本）
    (os.path.join('resources', 'demo_data'), os.path.join('resources', 'demo_data')),      # 初始快照与技能词典
    # 【种子库 —— 用 data_seed 而不是 data】
    # 开发态的 data/resume_match.db 攒了 247 条历史匹配记录和 123 条历史简历，
    # 里面还有我调试时随手上传的「粘贴的文本」条目（带手机号邮箱）。
    # 全项目查证：resumes 与 match_records 两张表**只有 INSERT 没有 SELECT**，
    # 演示功能不依赖它们 —— 只有 jobs（14 个岗位）与 skill_dict（104 条词典）是必需的。
    # 所以用 tools/build_seed_db.py 生成一份干净种子库：
    # 保留 jobs + skill_dict 的数据，其余表只留空结构（运行时 init_all() 自动建）。
    # 详见 D-063。
    #
    # 【D-066】SEED_DIR 由上方 SEED_VARIANT 决定：答辩包带岗位，用户包为空。
    (SEED_DIR, 'data'),             # 种子数据库（首次运行复制到可写位置）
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
    'tools/validate_fixes.py',
    # 【D-066 取代 D-051】D-051 曾判定「系统不需要 JD 图片识别能力」，
    # 理由是交付物里不该有误导性入口。现在用户要自己加岗位，
    # 图片识别成了**主流程第一步**（粘贴文本是它的零模型兜底），
    # 所以收进包里的 validate 脚本要加上它的保真度回归集 ——
    # 答辩现场被问「识别准确率多少」时可以直接跑出数字。
    # tools/jd_image_to_txt.py 仍**不收**：那是数据准备阶段的批处理工具，
    # 与产品的单张识别入口不是一回事，收了只会让评委多问一句「这俩什么关系」。
    'tools/validate_jd_ocr.py',
    # AI 通道业务规则回归（D-061）——
    # 答辩现场若被问到「AI 通道怎么保证不返回无效结果」，可以直接跑它，
    # 它会打印 19 项判据的真实通过情况，包括真实历史样本的联动校验。
    'tools/validate_llm_rules.py',
]
datas += [(f, os.path.join('tools', os.path.basename(f)))
          for f in VALIDATE_SCRIPTS]

# validate_jd_ocr.py 的输入是 tools/fixtures/jd_images/ 下的 15 张 PNG。
# 不带的话脚本在现场会因找不到样本直接退出 —— 「跑不出来」比「跑不过」更糟，
# 评委会以为功能坏了。所以这两项必须收。
datas.append((os.path.join('tools', 'fixtures', 'jd_images'),
              os.path.join('tools', 'fixtures', 'jd_images')))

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
    # ---------- 【必须】本项目自己的包 ----------
    # app.py 用 `__import__(module_path, fromlist=['bp'])` 动态导入蓝图
    # （见 app.py 的 blueprints 列表）。**动态导入是 PyInstaller 静态分析
    # 扫不到的** —— 不在这里显式声明，打包后 blueprints/ 整个包不会进产物，
    # 运行时报 ModuleNotFoundError，然后被 app.py 的
    # `except ModuleNotFoundError` 吞成「[SKIP] 模块尚未创建」——
    # **服务能起来但所有路由 404**，控制台只印一行看不懂的提示。
    #
    # 【实测踩过这个坑】2026-10-22 第一次打包：exe 启动正常、
    # 「[OK] 初始数据库已复制」也正常，但四个蓝图全部 [SKIP]，
    # curl 探测 / /resume /match /jobs /about 全部 HTTP 404。
    # 也就是说 **打包产物看起来一切正常，实际一个页面都打不开** ——
    # 这正是 D-058 说的「答辩当天翻车」场景。
    'blueprints',
    'blueprints.main',
    'blueprints.match',
    'blueprints.resume',
    'blueprints.job',
    'core',
    'core.database',
    'core.parser',
    'core.resume_extractor',
    'core.resume_cache',
    'core.matcher',
    'core.llm_scorer',
    'core.fusion',
    'core.job_analyzer',
    'core.job_data',
    'core.jd_ocr',          # D-066：JD 图片识别 / 粘贴解析 + 校验层
    'core.match_progress',
    'core.cloud_sync',

    # ---------- 第三方动态导入 ----------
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
    'pdfplumber',
    'pypdf',
    'docx',
    'openai',
    'reportlab.pdfgen.canvas',
    # 【D-064 打包清理】原来这里有 'engineio.async_drivers.threading'，
    # 那是 Flask-SocketIO 的东西 —— 本项目**完全没用 websocket**
    # （等待页用的是 800ms 轮询，见 waiting.html 的注释）。
    # 它在打包日志里留下一条 ERROR 级提示（Hidden import not found），
    # 属于自己制造噪音、还让人误以为打包出过问题 —— 已删。
    # 同样删掉的还有 'fitz'：PyMuPDF 1.24+ 起 fitz 只是兼容旧名的壳，
    # 官方已标注弃用（打包时会打 deprecation 警告），
    # 而项目代码用的是 import pymupdf（core/parser.py:156），
    # 全项目扫描确认没有任何地方 import fitz。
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

# ============================================================
# 打包后：在 exe 同级放一份 config_local.py
# ============================================================
# 【为什么需要】
# D-044 定的 Key 查找顺序是：
#     1) exe 同级目录        ← 优先级最高
#     2) %LOCALAPPDATA%\ResumeJobMatcher\
#     3) _internal/          ← build.spec 的 datas 落点
# 第 3 项能命中，AI 通道可用 —— 这点没问题。
# 但第 1 项（exe 同级）才是 D-044 特意排第一的：
#     「现场想换 Key，直接改这个文件即可，**不用重新打包**」
# 而 --onedir 模式下 datas 里的文件只会落到 _internal/，
# exe 同级目录是空的 —— 现场没地方放新 Key，想换就得重新打包，
# 违背了 D-044 的设计意图。
#
# 【怎么解决】
# COLLECT 之后手动复制一份到 exe 同级目录。
# 这样「现场换 Key」的操作路径就真的存在了：
#     用记事本打开 exe 同级的 config_local.py，改掉 ZHIPU_API_KEY 那一行，保存，
#     重启 exe —— 不用重新打包。
#
# 【安全性】
# 这个文件含真实 API Key。dist/ 已在 .gitignore 中（D-046），
# 不会入库。交付时用 zip 打包给用户是用户自己的机器。
import shutil

_dist_dir = os.path.join(BASE, 'dist', '简历岗位匹配诊断系统')
_key_src = os.path.join(BASE, 'config_local.py')
_key_dst = os.path.join(_dist_dir, 'config_local.py')
if os.path.exists(_key_src):
    shutil.copy2(_key_src, _key_dst)
    print('[OK] config_local.py 已复制到 exe 同级（现场可改 Key，不用重新打包）')
else:
    print('[WARN] 找不到 config_local.py，exe 同级不会有 Key 文件'
          '（AI 通道将降级为纯规则模式）')

