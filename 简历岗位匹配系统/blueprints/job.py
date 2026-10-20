# -*- coding: utf-8 -*-
"""
blueprints/job.py —— 岗位库页（模块 M3）

两个路由：
    GET /jobs/          岗位列表（支持按类别筛选 + 关键词搜索）
    GET /job/<int:id>   岗位详情（硬性条件 + 技能要求 + 完整 JD）

【数据从哪来】
岗位数据由 core/job_data.py 从 jobs/ 目录的 JD 文本解析后落库（jobs 表）。
本模块只负责"读 + 展示"，不做任何解析：
    - 学历/经验等硬性条件在入库时已按标题区口径判定（D-014）
    - 技能清单在入库时已用技能词典归一化（D-003）
这样岗位库页展示的内容，与匹配引擎实际使用的岗位画像同源，
不会出现"页面上写大专、匹配时按本科判"的自相矛盾。

【为什么用 jd_file 列反查源文件】
JD 文件名与文件内的岗位名不一定一致（如 JD-数据分析师（仓储运营）.txt
对应岗位名「数据分析师（仓储运营方向）」），按岗位名拼路径会找不到文件。
源文件名在入库时记进 jd_file 列（见 core/database.py 的补列逻辑）。
"""

from flask import Blueprint, render_template, request, abort

from core.job_data import list_jobs, get_job, get_job_categories

bp = Blueprint('job_bp', __name__)


@bp.route('/jobs/')
def job_list():
    """
    岗位列表页。

    查询参数：
        category  类别筛选（空表示全部）
        keyword   关键词搜索（岗位名 / JD 正文 / 公司）
    """
    category = request.args.get('category', '').strip()
    keyword = request.args.get('keyword', '').strip()

    jobs = list_jobs(category=category or None, keyword=keyword or None)

    # get_job_categories() 返回 [(类别, 数量), ...]，转成字典方便模板遍历
    categories = {cat: cnt for cat, cnt in get_job_categories()}

    return render_template(
        'jobs.html',
        jobs=jobs,
        categories=categories,
        selected_category=category,
        keyword=keyword,
        total=len(list_jobs()),
    )


@bp.route('/job/<int:job_id>')
def job_detail(job_id):
    """岗位详情页。"""
    job = get_job(job_id)
    if not job:
        abort(404)
    return render_template('job_detail.html', job=job)
