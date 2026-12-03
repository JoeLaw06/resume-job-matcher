# -*- coding: utf-8 -*-
"""
app.py —— 应用主入口（模块 M0）

运行方式：
    python app.py
然后浏览器打开 http://127.0.0.1:5000

本文件负责：
1. 创建 Flask 应用
2. 注册各功能模块的蓝图（Blueprint）
3. 首次启动时自动初始化数据库
"""

from flask import Flask, render_template

import config
from core.database import init_all


def create_app():
    """应用工厂函数。"""
    app = Flask(
        __name__,
        static_folder=config.STATIC_FOLDER,
        template_folder=config.TEMPLATE_FOLDER
    )

    # 从配置模块加载 Flask 配置
    app.config['SECRET_KEY'] = config.SECRET_KEY
    app.config['MAX_CONTENT_LENGTH'] = config.MAX_CONTENT_LENGTH
    app.config['UPLOAD_FOLDER'] = config.UPLOAD_FOLDER

    # ---------- 注册蓝图 ----------
    # 每个功能模块一个蓝图文件，通过 register_blueprint 挂载。
    # 后续开发 M1~M5 时，只需要新建对应的 blueprints/xxx.py 文件并在这里加一行。
    #
    # 注意：这里用 try/except 包住，是为了让你在某个模块还没写完时，
    # 主程序依然能启动、其余模块依然能用，便于分模块开发调试。
    #
    # 【重要】每个蓝图文件里定义的变量名统一为 bp（即 Blueprint('xxx') 的结果），
    #          所以注册时统一取模块的 bp 属性，不要去取蓝图的名字。
    blueprints = [
        ('blueprints.main',   'M0 首页'),
        ('blueprints.match',  'M4/M5 双通道匹配与报告'),
        ('blueprints.resume', 'M1 简历录入'),
        ('blueprints.job',    'M3 岗位库'),
    ]

    for module_path, desc in blueprints:
        try:
            module = __import__(module_path, fromlist=['bp'])
            app.register_blueprint(module.bp)
            print(f'[OK] 蓝图注册成功: {module_path} ({desc})')
        except ModuleNotFoundError as e:
            # 【为什么这里要区分「开发期没写」与「打包期漏收」】
            # 原本所有 ModuleNotFoundError 都被吞成「[SKIP] 模块尚未创建」，
            # 结果 2026-10-22 第一次打包时，四个蓝图全部因为
            # **PyInstaller 没扫到 __import__ 动态导入**而缺包，
            # 控制台只印四行「[SKIP] 模块尚未创建」——
            # 服务照常启动、种子库照常复制、看起来一切正常，
            # 但所有路由 404，**打包产物一个页面都打不开**。
            #
            # 现在区分两种情况：
            #   · 开发期真的没写这个模块 → 跳过（保留原行为）
            #   · 打包期模块应该在但没进包 → **明确报致命错误**
            # 判据：模块目录存在（说明源码在）但 import 失败（说明没打进包）
            import os as _os
            _pkg_dir = _os.path.join(
                _os.path.dirname(_os.path.abspath(__file__)),
                module_path.split('.')[0])
            if _os.path.isdir(_pkg_dir):
                print(f'[FATAL] 蓝图模块存在但无法导入（打包时漏收）：{module_path}')
                print(f'        原因: {type(e).__name__}: {e}')
                print('        → 检查 build.spec 的 hiddenimports 是否包含该模块')
                raise
            print(f'[SKIP] 模块尚未创建，跳过: {desc}')
        except Exception as e:
            # 其他异常（变量名写错、路由冲突等）必须打印出来，
            # 否则会被静默跳过，调试时找不到原因
            print(f'[ERROR] 蓝图注册失败: {module_path} ({desc})')
            print(f'        原因: {type(e).__name__}: {e}')

    # ---------- 首页路由在 blueprints/main.py 中定义 ----------
    # 各模块的完成状态也在那里统一维护，避免两处不同步

    # ---------- 全局导航栏（注册为 Jinja 全局函数）----------
    #
    # 【为什么注册成全局，而不是每个模板写 {% from 'nav.html' import nav_bar %}】
    # 之前用的是「每个模板 import 一次」，结果新增 waiting.html 时忘了加，
    # 页面直接 500（UndefinedError: 'nav_bar' is undefined）。
    # 改成全局注册后，任何模板直接写 {{ nav_bar('match') }} 就能用，
    # 新增页面不会再漏 —— 这类「靠人记着做」的事情越少越好。
    #
    # 【怎么把 Jinja 模板里的宏变成 Python 函数】
    # nav.html 定义的是一个 Jinja 宏，它不是 Python 模块，没法直接 import。
    # 做法：用 Jinja 自己加载这个模板，取出宏对象，注册进 jinja_env.globals。
    # 宏在 Jinja 内部调用时会自动拿到当前渲染上下文，
    # 所以宏里的 url_for 依然能正常工作。
    _nav_tpl = app.jinja_env.get_template('nav.html')
    app.jinja_env.globals['nav_bar'] = _nav_tpl.module.nav_bar
    # P2：桌面标题栏宏（macOS 风格交通灯）同样注册成全局。
    # 与 nav_bar 同一个理由 —— 靠人记着在每个模板 import 一次，
    # 新增页面一定会漏，漏了就是 500。
    app.jinja_env.globals['title_bar'] = _nav_tpl.module.title_bar

    @app.errorhandler(413)
    def file_too_large(e):
        """上传文件超过大小限制时的友好提示。"""
        return '文件超过 16MB 上限，请压缩后重试', 413

    return app


# 确保目录存在
import os
for folder in [config.UPLOAD_FOLDER, config.DATA_FOLDER, config.CACHE_FOLDER]:
    os.makedirs(folder, exist_ok=True)

# 启动时自动初始化数据库（幂等操作，重复执行安全）
init_all()

app = create_app()

if __name__ == '__main__':
    # 命令行参数：--debug 开启调试模式（默认关闭，理由见下方注释）
    import argparse
    parser = argparse.ArgumentParser(description='简历岗位匹配诊断系统')
    parser.add_argument('--debug', action='store_true',
                        help='开启调试模式（会启用热重载，代码改动后自动重启）')
    args = parser.parse_args()

    print('\n' + '=' * 50)
    print('  简历岗位匹配诊断系统')
    print('  访问地址: http://127.0.0.1:5000')
    if config.API_KEY:
        print('  大模型 API: 已配置（GLM-4-Flash）')
    else:
        print('  大模型 API: 未配置，将使用规则抽取模式（功能仍可用）')
        print('  配置方法：同目录新建 config_local.py，写入 ZHIPU_API_KEY = "你的Key"')
    if args.debug:
        print('  调试模式：已开启（热重载已启用，代码改动会自动重启服务）')
    print('  按 Ctrl+C 停止服务')
    print('=' * 50 + '\n')
    # 【为什么 debug 默认改成 False】
    # debug=True 会开启 Werkzeug 的文件监视自动重载：任何 .py 文件被写入时，
    # 服务会立刻重启去加载它。问题在于**重载发生在写入完成之前**——
    # 实测在开发过程中外部改动 core/database.py 时，服务热重载到了
    # 「函数还没定义完」的中间态，直接崩在
    # `NameError: name '_migrate_job_columns' is not defined`，
    # 整个应用起不来。
    #
    # 本项目是单机答辩演示，代码改动后手动重启即可，
    # 不需要热重载。故默认关闭 debug；确需调试时用 --debug 参数开启。
    # （Flask 3 改用 app.debug 而不是传 debug= 给 run()）
    app.debug = args.debug
    app.run(host='127.0.0.1', port=5000, debug=args.debug)