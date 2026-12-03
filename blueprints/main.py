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


def _module_list():
    """
    构造能力模块清单（供首页与关于页使用）。

    【为什么从 index 抽出来】
    模块清单原先只在首页渲染，带「已完成 / 待开发」徽标。
    那是**开发过程产物**而非产品功能 —— 答辩时观众看到「已完成」
    会想「那还有没完成的？」，一个求职诊断工具给用户看开发进度
    也不像成品。现在移到「关于」页，措辞改成产品视角。
    （done 字段保留：它反映的是「该模块的路由入口是否真的注册了」，
      在关于页作为「能力是否真的存在」的如实依据，不再对外展示成徽标。）
    """
    registered = _registered_modules() | EXTRA_DONE
    module_list = []
    for code in ['M0', 'M1', 'M2', 'M3', 'M4', 'M5', 'M6']:
        name, desc = _MODULE_META[code]
        module_list.append({
            'code': code, 'name': name, 'desc': desc,
            'done': code in registered,
        })
    return module_list


@bp.route('/')
def index():
    """
    首页。展示「快速开始」入口与核心工作流程。

    【模块清单为什么不在这里】
    那是开发过程产物，不是产品功能。已移到「关于」页，
    首页聚焦「用户现在该做什么」。
    """
    return render_template('index.html',
                           api_configured=bool(config.API_KEY))


def _load_validation_report():
    """
    读取量化验证报告（tools/validation_report.json）。

    【为什么要动态读而不是把数字写死在模板里】
    写死的数字会与实际验证结果漂移 —— 提示词或阈值一变，
    模板里的「0.9153 / 92.9%」就变成过时的假数据，
    而答辩时评委可能追问「这个数怎么来的」。
    动态读保证页面上的数字**永远等于最近一次真实验证的结果**。

    报告文件由 tools/validate_scoring.py 生成（跑一次约 13 分钟）。
    读不到时返回 None，模板会退回到不显示该表（而不是显示假数据）。
    """
    import json
    import os
    path = os.path.join(config.BASE_DIR, 'tools', 'validation_report.json')
    try:
        with open(path, encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    sp = data.get('spearman') or {}
    acc = data.get('level_accuracy') or {}
    return {
        'sample_count': data.get('sample_count', 0),
        'spearman_rule': sp.get('rule'),
        'spearman_llm': sp.get('llm'),
        'spearman_final': sp.get('final'),
        'acc_rule': acc.get('rule_level'),
        'acc_llm': acc.get('llm'),
        'acc_final': acc.get('final_level'),
        'prompt_version': (data.get('config') or {}).get('prompt_version', ''),
        'thresholds': (data.get('config') or {}).get('thresholds') or {},
    }


@bp.route('/about')
def about():
    """系统说明页。含系统定位、能力构成、技术选型与效果验证。

    答辩时用于展示设计思路与可解释性依据。
    """
    return render_template('about.html',
                           modules=_module_list(),
                           validation=_load_validation_report())


@bp.route('/test/health')
def health():
    """
    健康检查接口。
    用途：部署验证时先用浏览器访问这个地址，确认服务活着。
    比直接访问首页更可靠——首页依赖模板渲染，出错时可能 500。
    """
    return {'status': 'ok', 'message': '简历岗位匹配诊断系统运行正常'}


@bp.route('/dev/components')
def component_sample():
    """
    组件样张页（开发辅助，不属于业务功能）。

    【用途】
    把 components.css 里定义的全部组件与状态集中渲染到一页，
    便于：
      · 验收时一次性核对所有组件的观感
      · 改完 tokens.css 后立刻看到全局影响
      · 答辩前确认各状态（悬停/选中/禁用/加载）都正常

    【为什么放在 /dev/ 前缀下】
    它是开发期的辅助页面，不是产品功能。用路径前缀隔开，
    答辩演示时不会被误当成正式功能展示。
    """
    return render_template('sample.html')