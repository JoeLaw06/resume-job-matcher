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

from flask import Blueprint, render_template, current_app

import config

bp = Blueprint('main_bp', __name__)


# 各模块的静态说明（能力描述不随注册状态变化，故与状态分开维护）
_MODULE_META = {
    'M0': ('系统骨架与数据库', 'Flask 框架、SQLite 建表、技能词典导入'),
    'M1': ('简历录入与文本解析', '上传/粘贴 → 解析结果与结构化抽取一览'),
    'M2': ('简历结构化抽取', '教育四字段 / 实习月数 / 项目 / 技能（纯规则）'),
    'M3': ('岗位库管理', '岗位种子数据、检索与查看'),
    'M4': ('规则算法匹配引擎', 'TF-IDF 相似度、技能覆盖率、硬性条件检查'),
    'M5': ('AI 语义评分通道', 'GLM-4-Flash 四维评分 + 五道输出校验防线'),
    'M6': ('双通道融合与报告', '加权融合、一致性检查、可解释性报告'),
}

# 蓝图名 → 模块编号（用于从 app.blueprints 反推哪些模块真的注册了）
_BLUEPRINT_TO_MODULE = {
    'main_bp': 'M0',
    'resume_bp': 'M1',
    'match_bp': 'M4/M5/M6',
    'job_bp': 'M3',
}


def _registered_modules():
    """
    从 Flask 实际注册的蓝图反推已上线的模块编号集合。

    【为什么要改成自动推导 —— D-034】
    旧实现是一份手写的静态数组（'done': True/False），
    结果出现过「首页标 M1 已就绪」与「app.py 启动打 [SKIP] M1 简历录入」
    同时成立的自相矛盾——手写的状态会与真实交付物脱节。
    改成从 current_app.blueprints 取真实注册情况后，
    状态显示**不可能说谎**。

    【局限与取舍】
    蓝图注册只代表「该模块有自己的路由入口」，不代表「模块功能完全做完」；
    反过来，某个模块的能力完全可能寄生在别的模块的页面上。
    所以对这类「没有独立入口、但能力已完成并已验收」的模块，
    仍需要额外标记 —— 见下面的 EXTRA_DONE。

    【M2 为什么在 EXTRA_DONE 里】
    M2（简历结构化抽取）没有独立的路由入口，它的产出（教育四字段 /
    实习月数 / 技能清单）是在 M1 的 `/resume/` 页面上以「结构化抽取」
    区块展示的。能力已完成并通过 29/29 全维度 100% 的抽取验证，
    用户已于 2026-10-20 验收，故标记为已完成。
    这不是"漏了没做"，而是模块划分使然。
    """
    registered = set()
    try:
        names = set(current_app.blueprints.keys())
    except RuntimeError:
        names = set()
    for bp_name, module_code in _BLUEPRINT_TO_MODULE.items():
        if bp_name in names:
            if '/' in module_code:
                registered.update(module_code.split('/'))
            else:
                registered.add(module_code)
    return registered


# 没有独立路由入口、但能力已完成并已验收的模块（不体现在蓝图注册里）
# M2 的展示位置：/resume/ 页面的「结构化抽取」区块
EXTRA_DONE = {'M2'}


@bp.route('/')
def index():
    """
    首页。同时显示各模块的完成状态，便于了解开发进度。

    状态由蓝图实际注册情况自动推导（D-034），不再手写。
    """
    registered = _registered_modules() | EXTRA_DONE

    module_status = []
    for code in ['M0', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6']:
        name, desc = _MODULE_META[code]
        module_status.append({
            'code': code, 'name': name, 'desc': desc,
            'done': code in registered,
        })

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