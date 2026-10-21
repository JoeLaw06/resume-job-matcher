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

import config
from core import resume_cache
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
    """
    jobs_dir = os.path.join(config.BASE_DIR, 'jobs')

    if jd_file:
        path = os.path.join(jobs_dir, jd_file)
        if os.path.exists(path):
            return path

    # 回退：按 `JD-{岗位名}.txt` 拼路径
    fallback = os.path.join(jobs_dir, f'JD-{job_position}.txt')
    if os.path.exists(fallback):
        return fallback

    # 再回退：在目录里按岗位名扫描一次（岗位名与文件名不完全一致时兜底）
    try:
        for name in sorted(os.listdir(jobs_dir)):
            if not name.endswith('.txt'):
                continue
            path = os.path.join(jobs_dir, name)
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
    """构造匹配页所需的公共上下文。

    【为什么要抽成函数】
    早期版本在每个错误分支里手写 render_template('match.html', jobs=..., error=...)，
    漏传了 categories 变量，导致 Jinja2 抛 UndefinedError，
    所有错误提示都变成 500 错误页而不是友好提示。
    抽出这个函数后，所有返回路径的上下文完全一致，不会再漏。

    【resume_info 从哪来 —— 修复 M1→M4 断链】
    之前这里读 session.get('resume_info')，但**全项目没有任何代码写过这个键**
    （resume.py 完全不碰 session），所以模板里那段「已载入简历」的判断
    永远为假 —— 写了 UI 没连数据。现在改为读服务端暂存的简历
    （core/resume_cache），由 M1 上传/粘贴成功后写入。
    """
    jobs = list_jobs()
    categories = {}
    for j in jobs:
        cat = j['category'] or '其他'
        categories[cat] = categories.get(cat, 0) + 1
    return {
        'jobs': jobs,
        'categories': categories,
        'resume_info': _load_cached_resume(),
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
    return render_template('match.html', **_page_context())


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

    jobs, errors = _load_jobs_for_match(job_ids)
    if not jobs:
        return _render_error('；'.join(errors) or '没有可用的岗位')

    # ---------- 3. 通道A：规则算法 ----------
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
    llm_results = score_batch(
        [{'id': j['id'], 'text': j['text'], 'skill_count': len(j['skills']),
          'name': j['name']} for j in jobs],
        raw_text,
        concurrency=config.LLM_SCORE_CONCURRENCY,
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
    if report_token:
        old = session.get('report_token')
        session['report_token'] = report_token
        session.modified = True
        if old and old != report_token:
            resume_cache.drop(old, resume_cache.PREFIX_REPORT)
    else:
        # 暂存失败：降级为把报告塞 session（小报告能装下，大的会超限但至少不崩）
        session['match_result'] = report_payload
        session.modified = True

    # ---------- 7. 标记简历为「已使用」 ----------
    # 【为什么】完成一次匹配后，简历不该继续留在「已载入」状态 ——
    # 用户刷新匹配页还看到上一份简历，会被当成脏数据残留。
    # 这里只打标记不删除：报告页的「重新匹配」还要靠报告数据恢复它。
    # 真正的清除发生在下次访问 /match/ 时（见 match_page）。
    resume_token = session.get('resume_token')
    if resume_token:
        resume_cache.mark_used(resume_token)

    return redirect(url_for('match_bp.show_report'))


@bp.route('/report')
def show_report():
    """报告页：展示双通道评分结果。

    【数据来源】优先从服务端暂存取（session 里只有 token），
    暂存不可用时回退到 session['match_result']（小报告能装下的情况）。
    """
    data = None
    token = session.get('report_token')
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

    return render_template('report.html',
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
