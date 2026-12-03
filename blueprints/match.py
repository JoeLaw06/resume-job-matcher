# -*- coding: utf-8 -*-
"""
blueprints/match.py —— 匹配页与报告页路由（M4/M5）

【职责】
1. /match/          匹配页：上传简历 + 选择岗位 + 触发双通道评分
2. /match/run       接收表单，执行双通道评分（规则并发 + LLM 并发）
3. /report/<id>     报告页：展示融合得分、双通道对比、四维雷达图、亮点与差距

【双通道的执行顺序】
    1. 规则算法通道（core/matcher.py）—— 本地计算，毫秒级
    2. LLM 语义通道（core/llm_scorer.py）—— 网络调用，7-14 秒，6 线程并发
    3. 融合（core/fusion.py）—— 加权融合 + 一致性检查
    4. 落库（match_records 表）

【为什么先算规则通道】
    规则通道是 LLM 不可用时的兜底。先算它，即使 LLM 全部失败，
    页面依然有完整的评分结果，不会白屏。
"""

import os
import sys
import json
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

import warnings
warnings.filterwarnings('ignore')

from flask import Blueprint, render_template, request, session, flash, redirect, url_for

import threading

import config
from core import match_progress, resume_cache
from core.parser import (parse_resume, clean_text, split_sections,
                         safe_upload_name, ALLOWED_EXT)
from core.resume_extractor import to_db_fields
from core.matcher import match as rule_match
from core.llm_scorer import LLMScorer, score_batch
from core.fusion import fuse
from core.job_analyzer import analyze_jd_file
from core.job_data import list_jobs, get_job
from core.database import get_connection, get_skill_dict, get_edu_level

bp = Blueprint('match_bp', __name__)

# 岗位画像缓存（避免每次请求都重新解析 JD）
_PROFILE_CACHE = {}


def get_profile(job_position, job_text=None, jd_file=None):
    """
    获取岗位画像，带缓存。

    【为什么多一个 jd_file 参数】
    JD 文件名与文件内的「岗位名称：」不一定一致：
        文件 JD-数据分析师（仓储运营）.txt  →  岗位名「数据分析师（仓储运营方向）」
        文件 JD-飞书RPA开发助理.txt        →  岗位名「飞书/RPA开发助理」（还含斜杠）
    以前按 `JD-{岗位名}.txt` 拼路径，这 4 个岗位找不到文件，
    匹配页直接报「岗位画像解析失败」——岗位在库里却选不了。
    现在源文件名在入库时记进 jobs.jd_file 列（见 core/database.py），
    按它反查即可，不再靠猜（D-004 的同一思路：源头记录，不让下游猜）。
    """
    if job_position in _PROFILE_CACHE:
        return _PROFILE_CACHE[job_position]

    profile = None
    if job_text:
        # 临时文件场景（上传的 JD），直接用文本分析
        import tempfile
        tmp = os.path.join(tempfile.gettempdir(), f'_jd_{abs(hash(job_position))}.txt')
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write(job_text)
        try:
            profile = analyze_jd_file(tmp)
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    else:
        job_file = _resolve_jd_file(job_position, jd_file)
        if job_file:
            profile = analyze_jd_file(job_file)

    if profile:
        _PROFILE_CACHE[job_position] = profile
    return profile


def _resolve_jd_file(job_position, jd_file=None):
    """
    定位岗位对应的 JD 源文件路径，返回 None 表示找不到。

    优先用入库时记录的 jd_file；没有记录时回退到按岗位名拼路径
    （兼容旧数据与手工构造的岗位）。

    【D-066：必须同时找两个目录】
    · config.BASE_DIR/jobs/ —— 随包的答辩素材（答辩包）
    · %LOCALAPPDATA%\\ResumeJobMatcher\\user_jobs/ —— 用户通过 JD 识别自己添加的岗位
    以前只有第一个。用户添加的岗位入库时 jd_file 只记了文件名，
    在 jobs/ 里找不到 → get_profile 返回 None → 匹配页报「岗位画像解析失败」。
    这是「能添加、不能用」的功能断裂，交付前必须修。
    """
    from core.job_data import get_user_jobs_dir

    search_dirs = [os.path.join(config.BASE_DIR, 'jobs')]
    try:
        # 用户目录不存在时 get_user_jobs_dir 会创建，这里只取路径不建目录也行，
        # 但用户从没添加过岗位时没必要凭空建一个空目录
        user_dir = os.path.join(config.WRITABLE_DIR, 'user_jobs')
        if os.path.isdir(user_dir):
            search_dirs.append(user_dir)
    except Exception:
        pass

    for d in search_dirs:
        if jd_file:
            path = os.path.join(d, jd_file)
            if os.path.exists(path):
                return path
        # 回退：`JD-{岗位名}.txt`
        fallback = os.path.join(d, f'JD-{job_position}.txt')
        if os.path.exists(fallback):
            return fallback

    # 再回退：在目录里按岗位名扫描一次（岗位名与文件名不完全一致时兜底）
    for d in search_dirs:
        try:
            for name in sorted(os.listdir(d)):
                if not name.endswith('.txt'):
                    continue
                path = os.path.join(d, name)
                try:
                    with open(path, 'r', encoding='utf-8') as f:
                        first = f.readline().strip()
                except OSError:
                    continue
                if first.startswith('岗位名称'):
                    pos = first.split('：', 1)[-1].split(':', 1)[-1].strip()
                    if pos == job_position:
                        return path
        except OSError:
            pass

    return None


def _load_jobs_for_match(job_ids):
    """
    加载待匹配的岗位，返回 (jobs, errors)。
    jobs 每项含 id / name / text / skills / keywords / education / experience
    """
    jobs = []
    errors = []

    for jid in job_ids:
        job = get_job(jid)
        if not job:
            errors.append(f'岗位 ID {jid} 不存在')
            continue

        profile = get_profile(job['position'], jd_file=job.get('jd_file'))
        if not profile:
            errors.append(f'岗位「{job["position"]}」画像解析失败')
            continue

        job_text = job.get('description') or ''
        jobs.append({
            'id': jid,
            'name': job['position'],
            'text': job_text,
            'skills': profile['effective_core'],
            'keywords': profile['duty_keywords'],
            # 学历/经验取自岗位画像（与岗位库页同源，见 job_data.resolve_*）
            'education': profile['education'],
            'experience': profile['experience'],
            'category': profile['category'],
            'city': job.get('city', ''),
            'salary_min': job.get('salary_min'),
            'salary_max': job.get('salary_max'),
        })

    return jobs, errors


def _page_context():
    """
    构造匹配页所需的公共上下文。

    【为什么要抽成函数】
    早期版本在每个错误分支里手写 render_template('match.html', jobs=..., error=...)，
    漏传了 categories 变量，导致 Jinja2 抛 UndefinedError，
    所有错误提示都变成 500 错误页而不是友好提示。
    抽出这个函数后，所有返回路径的上下文完全一致，不会再漏。

    【preselect_job_ids —— D-066：自动勾选刚添加的岗位】
    用户刚上传完 JD 添加了岗位，接下来传简历就是为了跟这个岗位比。
    让他在匹配页从一列表格里自己找、自己勾，是纯多余动作 ——
    岗位多起来时还容易挑错。
    预选状态存在 session（见 blueprints/job.py 的 job_save），
    这里只取 ID 渲染成 checked。

    【为什么不在这里清掉预选】
    用户可能刷新匹配页、或从报告页「重新匹配」回来。
    立刻清掉会让预选在第二次打开时消失。
    真正的清空时机是「开始匹配」之后 —— 跑到 run_match() 里清，
    因为那一刻岗位选择已经提交出去了，预选使命完成。
    """
    jobs = list_jobs()
    categories = {}
    for j in jobs:
        cat = j['category'] or '其他'
        categories[cat] = categories.get(cat, 0) + 1

    preselect = []
    for jid in (session.get('preselect_job_ids') or []):
        try:
            preselect.append(int(jid))
        except (TypeError, ValueError):
            continue
    # 只保留页面上真实存在的岗位 id ——
    # 岗位可能已经被用户删掉了，还预选一个不存在的勾选框只会让页面显示错乱
    real_ids = {j['id'] for j in jobs}
    preselect = [i for i in preselect if i in real_ids]

    return {
        'jobs': jobs,
        'categories': categories,
        'resume_info': _load_cached_resume(),
        'preselect_job_ids': preselect,
    }


def _load_cached_resume():
    """
    从服务端暂存取回当前简历，取不到返回 None。

    【一次性语义 —— 方案 A】
    若这份简历已被标记为「已使用」（即已经完成过一次匹配），
    则**清除它并返回 None** —— 用户刷新匹配页时看到的应该是空白上传界面，
    而不是上一份简历残留。
    报告页的「重新匹配」不依赖这条路径：它带 report_token 走
    restore_from_report() 从报告数据重新恢复一份简历。
    """
    token = session.get('resume_token')
    if not token:
        return None
    if resume_cache.is_used(token):
        # 已用过 → 清除，返回空白态
        resume_cache.drop(token)
        session.pop('resume_token', None)
        session.modified = True
        return None
    return resume_cache.load(token)


def _render_error(message):
    """渲染带错误提示的匹配页。"""
    ctx = _page_context()
    ctx['error'] = message
    return render_template('match.html', **ctx)


def _fused_for_session(fused):
    """
    把融合结果转成可安全放进 session 的普通 dict。

    【为什么要多这一步 —— D-027 的连带坑】
    fused['level'] 现在是 MatchLevel 枚举。它虽然继承 str，
    但 session 会被 JSON 序列化成普通字符串「高」，
    display_name 属性随之丢失，模板里取不到展示文案。
    因此这里显式补一个 level_display 字段，
    模板用 {{ r.fused.level_display }} 展示中文全称，
    用 {{ r.fused.level }} 作 CSS class（单字）。
    """
    out = dict(fused)
    level = fused.get('level')
    out['level'] = getattr(level, 'value', level)
    out['level_display'] = getattr(level, 'display_name', level)
    return out


@bp.route('/match/', methods=['GET'])
def match_page():
    """
    匹配页：显示上传表单与岗位列表。

    【from_report 参数】报告页的「重新匹配」会带 report_token 过来，
    表示「我要用刚才那份简历换个岗位再试一次」。
    此时从报告数据里恢复一份新的简历暂存（报告数据独立存服务端，
    不受简历暂存被清除的影响）。

    【job_ids 参数】岗位详情页的「用此岗位去匹配」按钮带过来，
    表示「我就要用这个岗位比」。自动勾选它，省得用户在一列表格里再找一遍。
    与 session 里的 preselect_job_ids 是**并集**关系 ——
    URL 参数是用户明确点的，session 是系统刚添加岗位时记的，
        两者都要生效，不能互相覆盖。
    """
    from_report = request.args.get('from_report')
    if from_report:
        new_token = resume_cache.restore_from_report(from_report)
        if new_token:
            old = session.get('resume_token')
            session['resume_token'] = new_token
            session.modified = True
            if old and old != new_token:
                resume_cache.drop(old)

    ctx = _page_context()

    # URL 参数指定的岗位：转成整数，忽略非法值
    extra = []
    for part in (request.args.get('job_ids') or '').split(','):
        part = part.strip()
        if not part:
            continue
        try:
            extra.append(int(part))
        except (TypeError, ValueError):
            continue
    if extra:
        real_ids = {j['id'] for j in ctx['jobs']}
        merged = list(ctx.get('preselect_job_ids') or [])
        for jid in extra:
            if jid in real_ids and jid not in merged:
                merged.append(jid)
        ctx['preselect_job_ids'] = merged

    return render_template('match.html', **ctx)


@bp.route('/match/run', methods=['POST'])
def run_match():
    """
    执行双通道匹配。

    表单字段：
        resume_text   粘贴的简历文本（可选）
        resume_file   上传的简历文件（可选）
        job_ids       选中的岗位 ID 列表
    """
    t_start = time.time()

    # ---------- 1. 获取简历文本 ----------
    # 【优先级：新上传 > 新粘贴 > 复用暂存】
    # 修复 M1→M4 断链：若表单既没传文件也没粘文本，就复用 M1 暂存的简历，
    # 用户在 M1 解析完直接跳过来勾岗位即可，不必再上传一次。
    # 「以新传的为准」——只要用户在匹配页传了新简历，就用新的并覆盖暂存。
    raw_text = (request.form.get('resume_text') or '').strip()
    filename = ''
    from_cache = False

    file = request.files.get('resume_file')
    if file and file.filename:
        # safe_upload_name：防路径穿越 + 保留扩展名 + 唯一后缀
        # 【为什么不能直接用 secure_filename(file.filename)】
        # 中文文件名会被它整段清掉（'周世杰.pdf' -> 'pdf'），
        # 落盘后没有扩展名 → parser 按扩展名分发 → 报「不支持的文件格式」。
        # 纯中文名在答辩现场极常见，必须能正常上传。
        # unique=True：不同中文名简历会塌缩成同一落盘名（'--RPA.pdf' / 'resume.pdf'），
        # 连传两份会互相覆盖，必须加唯一后缀。详见 core/parser.py 的说明。
        safe_name, ext = safe_upload_name(file.filename, unique=True)
        if ext not in ALLOWED_EXT:
            return _render_error(
                f'不支持的文件格式「{ext or "未知"}」，仅支持 PDF / Word / TXT')
        save_path = os.path.join(config.UPLOAD_FOLDER, safe_name)
        file.save(save_path)
        # 【展示名 vs 落盘名】filename 会入库并显示在报告页，
        # 必须用**原始文件名**（保留中文，如「高-周世杰-RPA电商目标岗位匹配.pdf」），
        # 而不是带 uuid 的落盘名 —— 落盘名是内部实现细节，不该出现在界面上。
        # 与 blueprints/resume.py 的 display_name 口径保持一致。
        filename = file.filename
        try:
            parsed = parse_resume(save_path)
            raw_text = parsed['raw_text']
            contact = parsed['contact']
            education = parsed['education']
            sections = parsed['sections']
            fields = parsed.get('fields') or {}
        except Exception as e:
            return _render_error(f'简历解析失败：{e}')
        finally:
            # 【必须删除临时文件】与 blueprints/resume.py 保持一致。
            # 理由有二：
            #   1. 隐私 —— 简历原件属个人隐私，答辩现场用的是真实简历，
            #      解析完就删，不在磁盘上留副本；
            #   2. 磁盘 —— 不删的话每次演示传一份就留一份，uploads/ 会越积越多。
            # 只删自己刚落的这一个文件（safe_name 带唯一后缀，不会误删别人的）。
            try:
                if os.path.exists(save_path):
                    os.remove(save_path)
            except OSError:
                pass
    else:
        if not raw_text:
            # ---------- 复用 M1 暂存的简历 ----------
            cached = _load_cached_resume()
            if cached:
                raw_text = cached['raw_text']
                contact = cached.get('contact') or {'name': '', 'phone': '', 'email': ''}
                education = cached.get('education') or {}
                sections = cached.get('sections') or {}
                fields = cached.get('fields') or {}
                filename = cached.get('filename') or '（来自简历录入）'
                from_cache = True
        if not raw_text:
            return _render_error(
                '请上传简历文件、粘贴简历内容，'
                '或先到「简历录入」页解析一份简历后再回来')
        if len(raw_text) < config.MIN_RESUME_LENGTH:
            return _render_error(
                f'简历内容过短（{len(raw_text)} 字），'
                f'至少需要 {config.MIN_RESUME_LENGTH} 字')
        if not from_cache:
            cleaned = clean_text(raw_text)
            raw_text = cleaned
            sections = split_sections(cleaned)
            contact = {'name': '', 'phone': '', 'email': ''}
            education = {'education': '', 'major': '', 'graduation_year': ''}
            filename = '粘贴的文本'
            # 粘贴文本同样走 M2 结构化抽取（与上传文件保持同一条链路）
            try:
                from core.resume_extractor import extract_resume_fields
                fields = extract_resume_fields(raw_text, sections)
            except Exception:
                fields = {}

    # ---------- 1b. 统一写缓存 ----------
    # 「以新传的为准」：只要本次不是复用缓存，就把新简历写进暂存并替换 token。
    # 这样用户在匹配页换了简历，返回上一页时看到的也是新的一份。
    if not from_cache:
        try:
            new_token = resume_cache.store({
                'filename': filename,
                'raw_text': raw_text,
                'contact': contact,
                'education': education,
                'sections': sections,
                'fields': fields,
            })
            if new_token:
                old = session.get('resume_token')
                session['resume_token'] = new_token
                session.modified = True
                if old and old != new_token:
                    resume_cache.drop(old)
        except Exception as e:
            print(f'[WARN] 简历暂存失败：{e}')

    # ---------- 2. 获取岗位 ----------
    job_ids = request.form.getlist('job_ids')
    if not job_ids:
        return _render_error('请至少选择一个目标岗位')
    try:
        job_ids = [int(x) for x in job_ids]
    except ValueError:
        return _render_error('岗位参数格式错误')

    # D-066：预选使命到此结束 —— 岗位选择已经随表单提交出去了。
    # 不清的话用户下次打开匹配页还会看到上次的岗位被勾着。
    if session.pop('preselect_job_ids', None) is not None:
        session.modified = True

    jobs, errors = _load_jobs_for_match(job_ids)
    if not jobs:
        return _render_error('；'.join(errors) or '没有可用的岗位')

    # ---------- 3. 启动后台匹配任务 ----------
    # 【为什么要异步】
    # v2.0 提示词让 AI 通道单次调用从 5~14 秒涨到 36~46 秒
    # （逐条核验必须让模型输出更多内容，这是分析质量换来的代价）。
    # 一次匹配勾 3~6 个岗位，浏览器要等 40 秒以上才拿到响应 ——
    # 用户会以为页面卡死，答辩现场尤其不能这样。
    #
    # 所以同步部分到这里就结束（取简历、选岗位、校验都是毫秒级），
    # 耗时的双通道评分交给后台线程；前端跳到等待页轮询进度。
    task_id = match_progress.create_task(
        total_jobs=len(jobs),
        job_names=[j['name'] for j in jobs],
    )
    match_progress.update(
        task_id, stage='rule',
        stage_text='正在运行规则算法通道（TF-IDF 相似度 + 技能覆盖率 + 硬性条件）…')

    # 后台线程不能再碰 request 上下文，所有需要的数据在这里打包传过去
    ctx = {
        'task_id': task_id,
        'raw_text': raw_text,
        'filename': filename,
        'contact': contact,
        'education': education,
        'sections': sections,
        'fields': fields,
        'from_cache': from_cache,
        'jobs': jobs,
        't_start': t_start,
        # 后台线程里拿不到 session，这里提前取出
        'resume_token': session.get('resume_token'),
    }
    threading.Thread(target=_run_match_background, args=(ctx,),
                     daemon=True).start()

    return redirect(url_for('match_bp.match_waiting', task_id=task_id))


def _run_match_background(ctx):
    """
    后台执行双通道匹配（异步改造的核心）。

    【为什么单独抽成函数】
    后台线程不能访问 Flask 的 request 上下文，所以所有需要的数据
    都在 run_match 里打包好传进来；线程内部只做纯粹的计算与落库。

    【进度上报】
    每个阶段开始时更新 match_progress 的 stage / stage_text；
    LLM 通道通过 score_batch 的 progress 回调逐个岗位上报。
    """
    try:
        _match_core(
            ctx['task_id'], ctx['raw_text'], ctx['filename'], ctx['contact'],
            ctx['education'], ctx['sections'], ctx['fields'],
            ctx['jobs'], ctx['t_start'], ctx['resume_token'],
        )
    except Exception as e:
        import traceback
        traceback.print_exc()
        match_progress.fail(ctx['task_id'], f'{type(e).__name__}: {e}')


def _match_core(task_id, raw_text, filename, contact, education,
                sections, fields, jobs, t_start, ctx_resume_token):
    """双通道匹配的主体逻辑（异步化后独立成函数）。

    ctx_resume_token 必须在调用前取好 —— 后台线程里没有 request 上下文，
    拿不到 session。
    """

    t_rule = time.time()

    # 【M2 接入 —— 单一真相源】
    # 以前这里写死 internship_months: 6，理由是「实习月数解析属于 M2 的职责」。
    # 现在 M2 已上线（core/resume_extractor.py），改为读取真实抽取值。
    #
    # 教育四字段同样改用 M2 的抽取结果：
    #   旧 education 字段用固定下标切分，存在「学历列显示成专业」的缺陷，
    #   且专业名依赖硬编码词表而漏抽「会计」。
    # M2 用语义锚点（时间区间 → 学历独立词 → 学校后缀）重新抽取，四字段准确率 100%。
    edu_fields = fields.get('education') or {}
    intern_fields = fields.get('internship') or {}

    resume_edu = get_edu_level(edu_fields.get('education')
                               or education.get('education', ''))
    resume_info = {
        'edu_level': resume_edu,
        'major': edu_fields.get('major') or education.get('major', ''),
        'internship_months': intern_fields.get('total_months', 0),
    }
    skill_dict = get_skill_dict()

    rule_results = {}
    for job in jobs:
        rule_results[job['id']] = rule_match(
            raw_text, job['text'],
            job_skills=job['skills'],
            job_keywords=job['keywords'],
            resume_edu_level=resume_edu,
            job_edu_level=job['education'],
            resume_major=resume_info['major'],
            resume_internship=resume_info['internship_months'],
            job_experience=job['experience'],
            skill_dict=skill_dict,
        )
    rule_elapsed = int((time.time() - t_rule) * 1000)

    # ---------- 4. 通道B：LLM 语义（并发）----------
    t_llm = time.time()
    match_progress.update(
        task_id, stage='llm',
        stage_text='正在运行 AI 语义通道（逐条核验岗位要求与简历证据）…')

    def _on_llm_progress(done, total, job):
        """LLM 通道的逐岗位进度回调。"""
        name = ''
        if isinstance(job, dict):
            name = job.get('name', '')
        match_progress.update(
            task_id, completed=done, current_job=name,
            stage_text=f'AI 语义通道：已完成 {done}/{total} 个岗位'
                       + (f'（正在评估：{name}）' if name and done < total else ''))

    llm_results = score_batch(
        [{'id': j['id'], 'text': j['text'], 'skill_count': len(j['skills']),
          'name': j['name']} for j in jobs],
        raw_text,
        concurrency=config.LLM_SCORE_CONCURRENCY,
        progress=_on_llm_progress,
    )
    llm_elapsed = int((time.time() - t_llm) * 1000)

    # ---------- 5. 融合 + 落库 ----------
    conn = get_connection()
    cursor = conn.cursor()
    # 确保简历记录存在
    #
    # 【D-004 源头拆分落库】结构化字段在这里一次写全，
    # 下游（报告页、复算、论文数据）直接读列，不再从 raw_text 里猜。
    skill_fields = fields.get('skills') or {}
    db_fields = to_db_fields(fields)
    cursor.execute(
        '''INSERT INTO resumes (filename, raw_text, education, major, graduation_year,
                               internship_months, skills, projects, extract_method,
                               school, edu_start, edu_end, skill_statements,
                               internship_detail)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
        (filename, raw_text, db_fields['education'], db_fields['major'],
         db_fields['graduation_year'], db_fields['internship_months'],
         json.dumps(db_fields['skills'], ensure_ascii=False),
         json.dumps(db_fields['projects'], ensure_ascii=False),
         'rule',
         db_fields['school'], db_fields['edu_start'], db_fields['edu_end'],
         json.dumps(db_fields['skill_statements'], ensure_ascii=False),
         json.dumps(db_fields['internship_detail'], ensure_ascii=False)))
    resume_id = cursor.lastrowid

    results = []
    for job in jobs:
        rule = rule_results.get(job['id'], {})
        llm = llm_results.get(job['id'], {'ok': False, 'status': 'failed',
                                          'error': '未返回结果'})
        fused = fuse(rule, llm)

        cursor.execute('''
            INSERT INTO match_records
              (resume_id, job_id, score_total, score_hard, score_tfidf, score_skill,
               score_edu, matched_skills, missing_skills, suggestions,
               rule_score, llm_score, final_score, llm_detail, llm_status,
               fusion_note, prompt_version, match_level)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            resume_id, job['id'],
            fused['final_score'], rule.get('score_hard', 0),
            rule.get('score_tfidf', 0), rule.get('score_skill', 0), rule.get('score_edu', 0),
            json.dumps(fused['matched_skills'], ensure_ascii=False),
            json.dumps(fused['missing_skills'], ensure_ascii=False),
            fused['advice'],
            fused['rule_score'], fused['llm_score'], fused['final_score'],
            fused['raw'], fused['llm_status'], fused['note'],
            fused['prompt_version'], fused['level'].value,
        ))
        record_id = cursor.lastrowid

        results.append({
            'record_id': record_id,
            'job': job,
            'rule': rule,
            'llm': llm,
            'fused': fused,
        })

    conn.commit()
    conn.close()

    # ---------- 6. 存 session，跳过报告页 ----------
    # ---------- 6. 存报告，跳转报告页 ----------
    # 【为什么改用服务端暂存 —— 修 session 超限】
    # 报告数据含简历全文 + 多岗位评分明细 + LLM 原始 JSON 输出，
    # 实测放进 session 后 cookie 从 103 字节涨到 5190 字节，
    # **超过 Flask cookie 的 4KB 上限**。超限后 Flask 会静默丢弃 session，
    # 报告页就读不到数据（表现为「刚跑完就报暂无匹配结果」）。
    # 现在改为：报告存服务端文件，session 里只留一个 token。
    report_payload = {
        'resume_id': resume_id,
        'filename': filename,
        'contact': contact,
        'education': education,
        'sections': sections,
        # 简历内容一并存入报告数据。
        # 【为什么】报告页的「重新匹配」按钮要能换岗位再跑一次，
        # 而简历暂存在匹配完成后会被标记为「已使用」并清除。
        # 报告数据本身不依赖简历暂存（它独立存服务端），
        # 所以把简历内容带在报告里，就能随时恢复出一份新的简历暂存。
        'raw_text': raw_text,
        'fields': fields,
        # 实习明细：数据在 D-004 落库时就写全了，但此前只入库不展示。
        # 报告页展示它是为了「可解释性」——让答辩时能说清
        # 「实习 3 个月」这个数字是从哪几段经历、哪几个月算出来的。
        'internship_detail': db_fields.get('internship_detail') or {},
        'results': [{
            'record_id': r['record_id'],
            'job': r['job'],
            'rule': r['rule'],
            'llm': {k: v for k, v in r['llm'].items() if k != 'raw'},
            'fused': _fused_for_session(r['fused']),
        } for r in results],
        'timing': {
            'rule_ms': rule_elapsed,
            'llm_ms': llm_elapsed,
            'total_ms': int((time.time() - t_start) * 1000),
        },
    }
    report_token = resume_cache.store_report(report_payload)
    if not report_token:
        # 暂存失败：报告无处安放。
        # 【为什么不能降级塞 session】这段代码跑在**后台线程**里，
        # 而 Flask 的 session 依赖 request 上下文 —— 后台线程访问会抛
        # RuntimeError。这里只能记警告，由等待页提示用户重试。
        print('[WARN] 报告暂存失败，等待页将无法跳转报告')

    # ---------- 7. 标记简历为「已使用」 ----------
    # 【为什么】完成一次匹配后，简历不该继续留在「已载入」状态 ——
    # 用户刷新匹配页还看到上一份简历，会被当成脏数据残留。
    # 这里只打标记不删除：报告页的「重新匹配」还要靠报告数据恢复它。
    # 真正的清除发生在下次访问 /match/ 时（见 match_page）。
    # 【为什么用传入的 ctx_resume_token 而不是 session.get】
    # 后台线程里 session 不可用（见上文），所以这个值在 run_match
    # （有 request 上下文时）就取出来传进来。
    resume_token = ctx_resume_token
    if resume_token:
        resume_cache.mark_used(resume_token)

    # ---------- 8. 标记任务完成，等待页轮询到后跳报告页 ----------
    # 【为什么不再直接 redirect】
    # 异步改造后，这个函数跑在后台线程里，没有 request 上下文，
    # 不能 redirect。改为写进度状态，由等待页轮询到 done 后自行跳转。
    match_progress.update(task_id, stage='fusing',
                          stage_text='正在融合双通道结果并生成诊断报告…')
    match_progress.finish(task_id, report_token=report_token or '')


@bp.route('/match/waiting')
def match_waiting():
    """
    匹配等待页（v2.0 异步改造）。

    【为什么需要这一页】
    v2.0 提示词让 AI 通道单次调用从 5~14 秒涨到 36~46 秒。
    没有这一页，浏览器会白屏干等 40 秒以上，用户以为卡死。

    【这一页做什么】
    展示匹配流程的各个阶段与当前进度，并轮询进度接口。
    【UI 设计】当前是最基础版本 —— 阶段列表 + 进度条 + 已用时。
    后续 UI 设计阶段会重新设计视觉（见进度页的样式文件）。
    """
    task_id = request.args.get('task_id', '')
    task = match_progress.get(task_id)
    if not task:
        # 任务不存在（服务重启、token 失效等）→ 回匹配页
        return redirect(url_for('match_bp.match_page'))
    return render_template('waiting.html', task=task, task_id=task_id)


@bp.route('/api/match/progress')
def match_progress_api():
    """
    匹配进度查询接口（供等待页轮询）。

    返回 JSON：{
        'status': 'running' | 'done' | 'error',
        'stage': 阶段标识,
        'stage_text': 阶段说明,
        'progress': 0~100 的整数百分比（服务端换算，见 core/match_progress.py），
        'completed': 已完成岗位数,
        'total': 岗位总数,
        'current_job': 正在评估的岗位名,
        'elapsed': 已用秒数,
        'report_token': 完成后可跳转报告页的 token,
        'error': 错误信息
    }
    """
    task_id = request.args.get('task_id', '')
    task = match_progress.get(task_id)
    if not task:
        return {'status': 'error', 'error': '任务不存在或已过期', 'elapsed': 0}, 404
    return {
        'status': task['status'],
        'stage': task['stage'],
        'stage_text': task['stage_text'],
        # D-064：等待页的进度条一直读这个字段，之前接口没返回它，
        # 导致百分比恒为 0。补上后前端不用改逻辑即可正常推进。
        'progress': match_progress.progress(task_id),
        'completed': task['completed'],
        'total': task['total'],
        'current_job': task['current_job'],
        'elapsed': match_progress.elapsed(task_id),
        'report_token': task.get('report_token', ''),
        'error': task.get('error', ''),
    }


@bp.route('/report')
def show_report():
    """报告页：展示双通道评分结果。

    【数据来源】
    优先从 URL 参数 token 取（异步改造后由等待页跳转时携带），
    其次从 session['report_token'] 取（兼容旧链接），
    最后回退到 session['match_result']（小报告能装下的情况）。
    """
    data = None
    token = request.args.get('token') or session.get('report_token')
    if token:
        data = resume_cache.load_report(token)
    if not data:
        data = session.get('match_result')
    if not data:
        return render_template('report.html', data=None,
                               message='暂无匹配结果，请先执行一次匹配')

    # 找到融合得分最高的岗位作为主展示
    results = data['results']
    main = max(results, key=lambda r: r['fused']['final_score'] or 0)

    # 报告 token 传给模板：报告页的「重新匹配」按钮要用它恢复简历
    return render_template('report.html',
                           report_token=token or '',
                           data=data,
                           main=main,
                           results=results)


@bp.route('/api/match', methods=['POST'])
def api_match():
    """
    JSON API 版本，供答辩现场用 curl 或脚本快速验证。

    请求体：{"resume_text": "...", "job_ids": [1, 2]}
    """
    payload = request.get_json(silent=True) or {}
    raw_text = (payload.get('resume_text') or '').strip()
    job_ids = payload.get('job_ids') or []

    if not raw_text or not job_ids:
        return {'ok': False, 'error': '缺少 resume_text 或 job_ids'}, 400

    jobs, errors = _load_jobs_for_match([int(x) for x in job_ids])
    if not jobs:
        return {'ok': False, 'error': '；'.join(errors) or '没有可用岗位'}, 400

    resume_edu = get_edu_level('')
    skill_dict = get_skill_dict()

    rule_results = {}
    for job in jobs:
        rule_results[job['id']] = rule_match(
            raw_text, job['text'],
            job_skills=job['skills'], job_keywords=job['keywords'],
            job_edu_level=job['education'], job_experience=job['experience'],
            skill_dict=skill_dict)

    llm_results = score_batch(
        [{'id': j['id'], 'text': j['text'], 'skill_count': len(j['skills'])} for j in jobs],
        raw_text)

    out = []
    for job in jobs:
        fused = fuse(rule_results.get(job['id'], {}), llm_results.get(job['id'], {}))
        out.append({
            'job': job['name'],
            'final_score': fused['final_score'],
            'level': fused['level'],
            'rule_score': fused['rule_score'],
            'llm_score': fused['llm_score'],
            'consistency': fused['consistency'],
            'dimensions': fused['dimensions'],
            'matched_skills': fused['matched_skills'],
            'missing_skills': fused['missing_skills'],
            'highlights': fused['highlights'],
            'gaps': fused['gaps'],
            'advice': fused['advice'],
        })

    return {'ok': True, 'results': out}
