# -*- coding: utf-8 -*-
"""
blueprints/main.py —— 首页蓝图（模块 M0）

【什么是蓝图 Blueprint？】
Flask 中一个蓝图就是一个"功能模块的路由集合"。
每个模块单独写一个文件，通过 app.register_blueprint() 挂到主应用上。

这样做的好处：
1. 代码按功能分文件，不会全部堆在 app.py 里
2. 某个模块出问题时，不影响其他模块运行
3. 结构清晰，答辩时能直接按文件讲系统架构
"""

from flask import Blueprint, render_template

import config

bp = Blueprint('main_bp', __name__)


@bp.route('/')
def index():
    """
    首页。同时显示各模块的完成状态，便于了解开发进度。
    """
    module_status = [
        {'code': 'M0', 'name': '系统骨架与数据库', 'done': True,
         'desc': 'Flask 框架、SQLite 建表、技能词典导入'},
        {'code': 'M1', 'name': '简历录入与文本解析', 'done': True,
         'desc': '文本粘贴 / .docx 解析、分段'},
        {'code': 'M2', 'name': '简历结构化抽取', 'done': False,
         'desc': 'GLM-4-Flash 抽取 + 规则兜底'},
        {'code': 'M3', 'name': '岗位库管理', 'done': False,
         'desc': '岗位种子数据、检索与查看'},
        {'code': 'M4', 'name': '规则算法匹配引擎', 'done': True,
         'desc': 'TF-IDF 相似度、技能覆盖率、硬性条件检查'},
        {'code': 'M5', 'name': 'AI 语义评分通道', 'done': True,
         'desc': 'GLM-4-Flash 四维评分 + 五道输出校验防线'},
        {'code': 'M6', 'name': '双通道融合与报告', 'done': True,
         'desc': '加权融合、一致性检查、可解释性报告'},
    ]
    return render_template('index.html',
                           modules=module_status,
                           api_configured=bool(config.API_KEY))


@bp.route('/about')
def about():
    """系统说明页。可选模块，用于答辩时补充展示设计思路。"""
    return render_template('about.html')


@bp.route('/test/health')
def health():
    """
    健康检查接口。
    用途：部署验证时先用浏览器访问这个地址，确认服务活着。
    比直接访问首页更可靠——首页依赖模板渲染，出错时可能 500。
    """
    return {'status': 'ok', 'message': '简历岗位匹配诊断系统运行正常'}