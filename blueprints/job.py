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

from flask import (Blueprint, render_template, request, abort, jsonify,
                   redirect, url_for, flash, session)

import config
from core.job_data import (list_jobs, get_job, get_job_categories,
                           delete_job, get_user_jobs_dir,
                           import_jobs_from_dir)
import core.jd_ocr as jd_ocr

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
    # 入库成功跳转过来时带上岗位名，页面据此高亮该行（D-066）
    added = request.args.get('added', '').strip()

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
        added=added,
        # 「载入演示岗位」只在随包素材非空时才出现（用户包种子库为空）
        has_demo_jobs=len(_demo_jobs_dir_files()) > 0,
    )


@bp.route('/job/<int:job_id>')
def job_detail(job_id):
    """岗位详情页。"""
    job = get_job(job_id)
    if not job:
        abort(404)
    return render_template('job_detail.html', job=job)


# ============================================================
# D-066：岗位库增删查（增 = JD 图片识别 / 粘贴文本 → 确认入库）
# ============================================================


@bp.route('/jobs/add')
def job_add():
    """
    添加岗位页（JD 识别入口）。

    空态只渲染页面骨架，识别结果由前端拿 /jobs/recognize 的响应渲染，
    **不存服务端 session** —— session cookie 有 4KB 上限，JD 文本轻易超限
    （D-043 已经在这个坑上栽过一次）。
    """
    return render_template(
        'job_add.html',
        ocr_enabled=bool(config.JD_OCR_ENABLED and config.API_KEY),
        # 「载入演示岗位」只在随包素材非空时才出现（用户包种子库为空）
        has_demo_jobs=len(_demo_jobs_dir_files()) > 0,
    )


def _demo_jobs_dir_files():
    """随包 jobs/ 目录里的 JD 文件列表（答辩素材；用户包里为空库）。"""
    import os
    d = os.path.join(config.BASE_DIR, 'jobs')
    try:
        return [n for n in sorted(os.listdir(d)) if n.endswith('.txt')]
    except OSError:
        return []


def _result_payload(result):
    """把 RecognizeResult 序列化成前端要的 JSON 结构。"""
    return {
        'ok': bool(result.ok),
        'fields': result.fields,
        'txt': result.txt,
        'issues': result.issues,
        'error_count': sum(1 for i in result.issues if i.get('level') == 'error'),
        'warn_count': sum(1 for i in result.issues if i.get('level') == 'warn'),
        'elapsed_ms': result.elapsed_ms,
        'truncated': result.truncated,
        'error_code': result.error_code,
        'error_msg': result.error_msg,
        'error_hint': result.error_hint,
    }


@bp.route('/jobs/recognize', methods=['POST'])
def job_recognize():
    """
    识别 JD（multipart 图片 **或** 表单文本），返回结构化结果。

    两条路径共用同一套 build_txt / validate_jd，所以前端与后续入库流程
    完全一致（粘贴路径是图片路径的零模型兜底，见 core/jd_ocr.py 的
    recognize_text 注释）。
    """
    raw_text = (request.form.get('jd_text') or '').strip()
    if raw_text:
        if len(raw_text) > 20000:
            return jsonify({'ok': False, 'error_code': 'BAD_OUTPUT',
                            'error_msg': '粘贴内容过长（超过 20000 字）',
                            'error_hint': '请只粘贴岗位 JD 部分',
                            'fields': {}, 'txt': '', 'issues': [],
                            'error_count': 0, 'warn_count': 0,
                            'elapsed_ms': 0, 'truncated': False}), 400
        result = jd_ocr.recognize_text(raw_text)
    else:
        f = request.files.get('image')
        if f is None or not f.filename:
            return jsonify({'ok': False, 'error_code': 'BAD_IMAGE',
                            'error_msg': '没有收到图片或文本',
                            'error_hint': '请上传 JD 截图，或改用「粘贴 JD 文本」',
                            'fields': {}, 'txt': '', 'issues': [],
                            'error_count': 0, 'warn_count': 0,
                            'elapsed_ms': 0, 'truncated': False}), 400
        result = jd_ocr.recognize_image(f.read(), f.filename)

    # 粘贴路径的识别本身不调模型，error 语义是「内容不合格」而非「识别失败」，
    # 但前端一律按同一个结构渲染，这里不做区分。
    return jsonify(_result_payload(result))


@bp.route('/jobs/validate', methods=['POST'])
def job_validate():
    """
    只校验，不入库 —— 供确认页在用户改字段时实时重算。

    【为什么必须有这个接口（这是实测踩出来的 bug）】
    原来「确认入库」的置灰状态是识别响应里带来的**快照**：
    前端拿到识别结果算一次 error/warn 就把按钮置死，之后用户改字段
    也不重算。实测后果是 —— 用户明明已经把经验从「在校/应届」改成
    下拉框里的「应届」（完全合法），按钮仍然是灰的、红字仍然挂着，
    用户只能干瞪眼。服务端 /jobs/save 本来会重新校验、能通过，
    是前端把入口堵死了。

    所以校验必须是**可重复调用**的纯函数，页面状态跟着字段走。
    """
    payload = request.get_json(silent=True) or {}
    fields = _sanitize_fields(payload.get('fields') or {})
    txt = jd_ocr.build_txt(fields)
    v = jd_ocr.validate_jd(fields, txt, truncated=False)
    return jsonify({
        'ok': v.ok,
        'issues': v.issues,
        'error_count': v.error_count,
        'warn_count': v.warn_count,
    })


@bp.route('/jobs/save', methods=['POST'])
def job_save():
    """
    确认入库。

    【为什么服务端要重新校验一遍】
    前端已经把校验结论渲染给用户看了，但前端传来的 fields 是用户可改的，
    校验结论也是前端算的。入库前必须用**服务端同一份口径**重新校验，
    否则「改学历下拉框绕过校验」这类绕过就成立了。
    """
    payload = request.get_json(silent=True) or {}
    fields = payload.get('fields') or {}
    force = bool(payload.get('overwrite'))

    fields = _sanitize_fields(fields)
    txt = jd_ocr.build_txt(fields)
    v = jd_ocr.validate_jd(fields, txt, truncated=False)

    if not v.ok:
        return jsonify({
            'ok': False,
            'error_code': 'VALIDATION',
            'error_msg': f'仍有 {v.error_count} 项存疑，无法入库',
            'issues': v.issues,
            'error_count': v.error_count,
            'warn_count': v.warn_count,
        }), 422

    # 判重：同名岗位已存在时要求显式覆盖
    existing = [j for j in list_jobs() if j['position'] == fields['position']]
    if existing and not force:
        return jsonify({
            'ok': False,
            'error_code': 'DUPLICATE',
            'error_msg': f'岗位「{fields["position"]}」已存在',
            'error_hint': '确认要覆盖原岗位吗？',
            'needs_overwrite': True,
            'job_id': existing[0]['id'],
            'issues': v.issues,
        }), 409

    # 写源文件 → 幂等导入（按 position 覆盖）
    #
    # 【为什么要 try 住写文件】
    # 这是单机桌面应用，写文件失败的真实现场不少：
    #   · 磁盘满
    #   · 杀毒软件正在扫描该目录，文件被临时锁定（Windows 上很常见）
    #   · 用户把 LOCALAPPDATA 重定向到 OneDrive/网盘，同步进程占着文件
    # 不 try 的话 OSError 会一路冒到 Flask 变成 500 纯文本页，
    # 用户只看到「Internal Server Error」，完全不知道发生了什么。
    # 转成中文提示 + 明确的下一步，用户才知道该干什么。
    try:
        user_dir = get_user_jobs_dir()
        path = jd_ocr.save_user_job(fields, out_dir=user_dir)
    except OSError as e:
        return jsonify({
            'ok': False,
            'error_code': 'WRITE_FAILED',
            'error_msg': f'岗位文件写入失败：{type(e).__name__}',
            'error_hint': '通常是磁盘空间不足、或被杀毒软件/网盘同步占用。'
                          '请关闭占用该目录的程序（如 OneDrive）后重试，'
                          '或重启一次再试。',
            'issues': v.issues,
        }), 500

    try:
        inserted, updated = import_jobs_from_dir(user_dir, verbose=False,
                                                update_existing=True)
    except Exception as e:
        return jsonify({
            'ok': False,
            'error_code': 'IMPORT_FAILED',
            'error_msg': f'岗位文件已写入，但入库解析失败：{type(e).__name__}',
            'error_hint': '请到岗位库页确认该岗位是否已出现；若未出现，'
                          '检查 %LOCALAPPDATA%\\ResumeJobMatcher\\user_jobs\\ '
                          '下的文件内容是否完整。',
            'issues': v.issues,
        }), 500

    # 回查入库结果，取 job_id
    job = next((j for j in list_jobs() if j['position'] == fields['position']), None)
    if not job:
        return jsonify({
            'ok': False,
            'error_code': 'IMPORT_FAILED',
            'error_msg': '文件已写入，但入库解析失败，请检查岗位名称是否有效',
            'issues': v.issues,
        }), 500

    # 【D-066：记下「刚添加的岗位」，让后续流程自动带上它】
    # 正确的产品流程是：
    #     添加岗位 → 录入简历 → 匹配诊断
    # 用户刚添加的岗位就是他此刻的目标岗位，不该让他在匹配页
    # 从一列表格里再手动勾一次 —— 那是纯粹的多余动作。
    #
    # 【为什么放 session 而不是 URL 参数】
    # 匹配页的预选勾选要在「简历解析完 → 跳匹配页」之后仍然有效，
    # 中间隔着一次页面跳转。用 URL 参数（?preselect=8）得一路手工透传，
    # 任何一处漏传就失效，而且用户会看到一串莫名其妙的数字。
    # session 只有几十字节，不触碰 4KB 上限（D-043 的教训）。
    try:
        session['preselect_job_ids'] = [job['id']]
        session.modified = True
    except Exception:
        # session 写不进去也不该阻断入库 —— 只是预选功能失效而已
        pass

    return jsonify({
        'ok': True,
        'job_id': job['id'],
        'position': job['position'],
        'action': 'updated' if existing else 'inserted',
        'file': path.split('\\')[-1].split('/')[-1],
        'inserted': inserted,
        'updated': updated,
        'warn_count': v.warn_count,
        'issues': v.issues,
    })


def _sanitize_fields(fields):
    """
    规整前端传来的字段，形状与 core/jd_ocr.recognize_* 产出的完全一致。

    【为什么必须规整而不是直接用】
    前端传的 duty/requirement/bonus 是多行文本（用户可编辑），
    而内部约定是 list[str]。不统一的话 build_txt 会拼出错误格式。
    """
    def as_list(v):
        if isinstance(v, list):
            items = [str(x).strip() for x in v]
        else:
            items = [ln.strip() for ln in str(v or '').split('\n')]
        return [x for x in items if x and x != '无']

    def as_text(v, limit=200):
        return str(v or '').strip()[:limit]

    return {
        'position': as_text(fields.get('position'), 40),
        'salary': as_text(fields.get('salary'), 40),
        'city': as_text(fields.get('city'), 30),
        'experience': as_text(fields.get('experience'), 30),
        'education': as_text(fields.get('education'), 20),
        'duty': as_list(fields.get('duty')),
        'requirement': as_list(fields.get('requirement')),
        'bonus': as_list(fields.get('bonus')),
    }


@bp.route('/jobs/<int:job_id>/delete', methods=['POST'])
def job_delete(job_id):
    """
    删除岗位。

    【为什么要 POST 而不是 GET】
    GET 会被浏览器预取、会被爬虫误触，而且删除是不可撤销的。
    表单提交用 POST 是这个场景的正确语义。
    """
    ok, msg = delete_job(job_id, remove_file=True)
    if ok:
        flash(msg, 'success')
    else:
        flash(msg, 'error')
    return redirect(url_for('job_bp.job_list'))


@bp.route('/jobs/demo-load', methods=['POST'])
def job_demo_load():
    """
    一键载入随包演示岗位（答辩包用）。

    用户包的种子库是空的 —— 用户应当自己添加岗位。
    答辩包才需要这个入口，让评委不用现场上传 14 份 JD。
    """
    demo_dir = __import__('os').path.join(config.BASE_DIR, 'jobs')
    inserted, updated = import_jobs_from_dir(demo_dir, verbose=False,
                                            update_existing=True)
    flash(f'已载入演示岗位：新增 {inserted} 个，更新 {updated} 个', 'success')
    return redirect(url_for('job_bp.job_list'))
