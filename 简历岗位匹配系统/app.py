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
        except ModuleNotFoundError:
            print(f'[SKIP] 模块尚未创建，跳过: {desc}')
        except Exception as e:
            # 其他异常（变量名写错、路由冲突等）必须打印出来，
            # 否则会被静默跳过，调试时找不到原因
            print(f'[ERROR] 蓝图注册失败: {module_path} ({desc})')
            print(f'        原因: {type(e).__name__}: {e}')

    # ---------- 首页路由在 blueprints/main.py 中定义 ----------
    # 各模块的完成状态也在那里统一维护，避免两处不同步

    @app.errorhandler(413)
    def file_too_large(e):
        """上传文件超过大小限制时的友好提示。"""
        return '文件超过 16MB 上限，请压缩后重试', 413

    return app


# 确保目录存在
import os
for folder in [config.UPLOAD_FOLDER, config.DATA_FOLDER]:
    os.makedirs(folder, exist_ok=True)

# 启动时自动初始化数据库（幂等操作，重复执行安全）
init_all()

app = create_app()

if __name__ == '__main__':
    print('\n' + '=' * 50)
    print('  简历岗位匹配诊断系统')
    print('  访问地址: http://127.0.0.1:5000')
    if config.API_KEY:
        print('  大模型 API: 已配置（GLM-4-Flash）')
    else:
        print('  大模型 API: 未配置，将使用规则抽取模式（功能仍可用）')
        print('  配置方法：同目录新建 config_local.py，写入 ZHIPU_API_KEY = "你的Key"')
    print('  按 Ctrl+C 停止服务')
    print('=' * 50 + '\n')
    app.run(debug=True, host='127.0.0.1', port=5000)