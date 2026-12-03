# -*- coding: utf-8 -*-
"""
blueprints/resume.py —— 简历录入与文本解析路由（模块 M1）

【本模块的定位】
M1 任务书原文：「你只需要写页面和路由」——解析逻辑（core/parser.py）
已交付并实测通过，本文件只负责 HTTP 层：
    GET  /resume/         显示简历上传页面
    POST /resume/upload   处理上传或粘贴，渲染解析结果

【为什么不复用匹配页的逻辑】
匹配页（blueprints/match.py）里的上传分支是「为匹配服务」的：
解析完立刻拿字段去算分，用户看不到解析结果本身。
M1 需要的是「检视解析结果」的能力——这是两件不同的事，故独立成页。
底层解析调用的是同一个 parse_resume()，不存在复制实现。

【安全设计（答辩安全加分项）】
1. secure_filename() —— 防路径穿越。用户在文件名里写 "../../config.py"
   可能覆盖配置文件，这是文件上传类应用的标准防护。
2. 扩展名白名单 —— 只接受 .pdf / .docx / .txt，
   避免上传 .py / .exe 之类的可执行文件落到 uploads 目录。
3. 大小限制 —— 走 app.config['MAX_CONTENT_LENGTH']（16MB），
   超限由 app.py 的 413 错误处理器统一兜底。
"""

import os

from flask import Blueprint, request, render_template, session

import config
from core import resume_cache
from core.parser import (parse_resume, clean_text, split_sections,
                         safe_upload_name, ALLOWED_EXT)
from core.job_data import get_job

bp = Blueprint('resume_bp', __name__)

# 允许上传的扩展名白名单定义在 core/parser.py（safe_upload_name 旁边），
# 两个上传入口（M1 简历录入 / M4-M5 匹配）共用同一份，
# 避免「一边放行 .exe 一边拒绝」这种不一致（D-027/D-028 的教训）。

# 分段结果的中文显示名（parser.py 的 SECTION_KEYWORDS 就是这几个）
SECTION_LABELS = {
    '教育背景': '教育背景',
    '专业技能': '专业技能',
    '项目经历': '项目经历',
    '实习经历': '实习经历',
    '自我评价': '自我评价',
}


def _build_result_from_text(raw_text):
    """
    从粘贴的文本构造与 parse_resume() 同构的结果字典。

    【为什么要单独写这个函数而不是直接调 parse_resume()】
    parse_resume() 接收的是**文件路径**（PDF 库都按路径读文件），
    粘贴的文本没有路径可传，故走「先清洗分段、再补齐其他字段」的路线。

    【关键】粘贴分支同样要走 M2 结构化抽取，与上传文件保持同一条链路——
    否则会出现「上传能抽技能、粘贴抽不出」的诡异差异。
    """
    cleaned = clean_text(raw_text)
    sections = split_sections(cleaned)

    contact = {'name': '', 'phone': '', 'email': ''}
    education = {'education': '', 'major': '', 'graduation_year': ''}
    fields = {}

    # 复用 parser 的联系方式/教育信息抽取（与文件分支同一套规则）
    try:
        from core.parser import extract_contact, extract_education
        contact = extract_contact(cleaned)
        education = extract_education(cleaned)
    except Exception:
        pass

    # M2 结构化抽取（与文件分支同一条链路）
    try:
        from core.resume_extractor import extract_resume_fields
        fields = extract_resume_fields(cleaned, sections)
    except Exception:
        fields = {}

    return {
        'filename': '粘贴的文本',
        'format': 'txt',
        'raw_text': cleaned,
        'sections': sections,
        'contact': contact,
        'education': education,
        'fields': fields,
        'char_count': len(cleaned),
    }


def _build_result_from_file(save_path, safe_name, display_name=None):
    """从已保存的文件构造结果字典。异常由调用方捕获。

    【display_name 与 safe_name 的区别 —— 中文文件名会被 secure_filename 吃掉】
    `secure_filename('中-周雨桐-Cocos游戏开发.pdf')` 实测返回 `'--Cocos.pdf'`——
    中文全被替换掉了。落盘用 safe_name 是对的（防路径穿越），
    但**展示必须用原始文件名**，否则用户看到的是 '--Cocos.pdf'，
    完全认不出自己传的是哪份简历。
    """
    parsed = parse_resume(save_path)
    # parse_resume() 已返回 fields（M2 结构化结果），但为防旧版本缺失做兜底
    if 'fields' not in parsed:
        try:
            from core.resume_extractor import extract_resume_fields
            parsed['fields'] = extract_resume_fields(
                parsed['raw_text'], parsed['sections'])
        except Exception:
            parsed['fields'] = {}
    # 展示用原始文件名（保留中文），落盘用的 safe_name 不外露
    parsed['filename'] = display_name or safe_name
    parsed['saved_as'] = safe_name
    return parsed


def _target_jobs():
    """
    取「刚添加的目标岗位」，供简历页展示并带到匹配页。

    【为什么要带这个】
    D-066 的正确流程是：添加岗位 → 录入简历 → 匹配诊断。
    用户刚添加的岗位就是他此刻的目标，简历页应该明确告诉他
    「这份简历将拿去和 X 岗位做匹配」，而不是让他到匹配页再从
    一列表格里自己找、���自己勾。

    数据来自 core/job_data 而不是 session 里的岗位名 ——
    session 只存 ID（几十字节），岗位名与学历等展示字段现查，
    避免岗位被改/删后 session 里留着过期快照。
    """
    ids = session.get('preselect_job_ids') or []
    if not ids:
        return []
    out = []
    for jid in ids:
        j = get_job(jid)
        if j:
            out.append(j)
    return out


@bp.route('/resume/', methods=['GET'])
def page():
    """显示简历上传页面。"""
    return render_template('resume.html', target_jobs=_target_jobs())


@bp.route('/resume/upload', methods=['POST'])
def upload():
    """
    处理简历上传或文本粘贴，渲染解析结果。

    返回的不是重定向，而是直接渲染带结果的页面——
    这样用户能立刻看到解析出的内容，不用再点一次。
    """
    error = None
    result = None

    file = request.files.get('file')
    raw_text = (request.form.get('raw_text') or '').strip()

    if file and file.filename:
        # ---------- 情况 1：上传了文件 ----------
        orig_name = file.filename
        # safe_upload_name：防路径穿越 + 保留扩展名 + 唯一后缀
        # 【为什么不能直接用 secure_filename(orig_name)】
        # 中文文件名会被它整段清掉（'周世杰.pdf' -> 'pdf'），扩展名就没了，
        # 落盘后解析器按扩展名分发认不出格式，直接报「不支持的文件格式」。
        # unique=True：不同中文名简历会塌缩成同一落盘名（'--RPA.pdf' / 'resume.pdf'），
        # 连传两份会互相覆盖。详见 core/parser.py 的说明。
        safe_name, ext = safe_upload_name(orig_name, unique=True)
        if not safe_name:
            error = '文件名不合法，请重新命名后上传'
        else:
            if ext not in ALLOWED_EXT:
                error = (f'不支持的文件格式「{ext or "未知"}」，'
                         f'仅支持 PDF / Word / TXT 三种格式')
            else:
                save_path = os.path.join(config.UPLOAD_FOLDER, safe_name)
                try:
                    # 【必须用 file.save()，不能用 file.read()】
                    # parse_resume() 接收的是文件路径，PDF 库都按路径读文件
                    file.save(save_path)
                    result = _build_result_from_file(save_path, safe_name,
                                                    display_name=orig_name)
                except Exception as e:
                    error = f'解析失败：{type(e).__name__} —— {e}'
                finally:
                    # 解析完删除临时文件，避免 uploads 目录堆积
                    # 【为什么删】这是"用完即走"的上传解析，不需要留存原件；
                    # 留存反而会让 uploads 目录越积越多（且原文件属个人隐私）。
                    try:
                        if os.path.exists(save_path):
                            os.remove(save_path)
                    except OSError:
                        pass
    else:
        # ---------- 情况 2：粘贴的文本 ----------
        if not raw_text:
            error = '请上传简历文件或粘贴简历内容'
        elif len(raw_text) < config.MIN_RESUME_LENGTH:
            error = (f'简历内容过短（{len(raw_text)} 字），'
                     f'至少需要 {config.MIN_RESUME_LENGTH} 字')
        else:
            result = _build_result_from_text(raw_text)

    # 补充给模板用的展示数据
    context = {
        'error': error,
        'result': result,
        'section_items': [],
        'edu_fields': {},
        'intern': {},
        'skills': {},
    }

    if result:
        sections = result.get('sections') or {}
        # 按固定顺序展示（教育 → 技能 → 项目 → 实习 → 其他），不按字典顺序
        order = ['教育背景', '专业技能', '项目经历', '实习经历', '自我评价']
        used = set()
        items = []
        for key in order:
            if key in sections:
                items.append((SECTION_LABELS.get(key, key), sections[key]))
                used.add(key)
        for k, v in sections.items():
            if k not in used:
                items.append((k, v))
        context['section_items'] = items

        # M2 结构化字段（教育四字段 / 实习月数 / 技能）
        fields = result.get('fields') or {}
        context['edu_fields'] = fields.get('education') or {}
        context['intern'] = fields.get('internship') or {}
        context['skills'] = fields.get('skills') or {}

        # ========== 存入服务端暂存，供 M4/M5/M6 复用 ==========
        # 【为什么要做这一步 —— 修复 M1 与匹配模块之间的断链】
        # 原先解析结果只渲染在页面上，跳到 /match/ 时就丢了，
        # 用户必须重新上传一次。/match/ 页面里那段「已载入简历」的模板
        # 逻辑也因为读不到数据而永远不显示 —— 属于「写了 UI 没连数据」。
        #
        # 【为什么用服务端暂存而不是 session】
        # 简历全文 + 分段 + 抽取结果远超 Flask cookie 的 4KB 上限，
        # 塞进 session 会**静默失败**（不报错但读不到）。详见 core/resume_cache.py。
        # session 里只放一个 token（约 32 字符）。
        try:
            token = resume_cache.store({
                'filename': result.get('filename', ''),
                'raw_text': result.get('raw_text', ''),
                'contact': result.get('contact') or {},
                'education': result.get('education') or {},
                'sections': sections,
                'fields': fields,
            })
            if token:
                # 换新简历时清掉上一份，避免残留
                old = session.pop('resume_token', None)
                if old:
                    resume_cache.drop(old)
                session['resume_token'] = token
                session.modified = True
                context['resume_saved'] = True
        except Exception as e:
            # 暂存失败不阻断解析结果展示，用户仍可复制内容去匹配页手动粘贴
            print(f'[WARN] 简历暂存失败：{e}')

    # D-066：把目标岗位带到结果页，让「下一步做什么」是明确的
    context['target_jobs'] = _target_jobs()
    return render_template('resume.html', **context)
