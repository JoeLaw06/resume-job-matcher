# -*- coding: utf-8 -*-
"""
core/resume_cache.py —— 数据暂存（M1 → M4/M5/M6 的数据通路 + 报告暂存）

【要解决什么问题一：M1 与 M4 之间没有数据通路】
M1（简历录入解析）解析完的结果，需要传给 M4/M5/M6（匹配）继续用。
原先两者之间**没有任何数据通路**：M1 只把结果渲染在页面上，
跳到 /match/ 时 M4 只能看到空白的上传框，必须让用户再传一次。
/match/ 页面里那段「已载入简历」的模板逻辑也因此永远不显示 ——
属于典型的「写了 UI 没连数据」。

【要解决什么问题二：Flask session 装不下这些数据】
Flask 默认的 session 是**客户端 cookie 存储** —— 整个 session 被序列化后
塞进响应头的 Cookie 里，浏览器每次请求都原样带回来。而这些数据包含：
    · raw_text      简历全文，动辄 2000~8000 字
    · sections      分段列表
    · fields        M2 结构化抽取（教育四字段/实习月数/项目/技能）
    · report        报告（多岗位评分明细 + LLM 原始 JSON 输出）
Flask 的 cookie 有 4KB 上限，超了之后 session 写入会**静默失败**
（不抛异常，只是下个请求读不到），表现为「明明存了却丢了」。
实测：跑完一次匹配后 session cookie 从 103 字节涨到 5190 字节，
已经超限 —— 这是一个一直存在但尚未暴露的隐患。

【本模块的方案：服务端暂存 + token 索引】
只往 session 放一个很小的 token（约 32 字符），真正的数据放在
%LOCALAPPDATA% 下的临时文件里，通过 token 索引。这样：
    · session 体积恒定在 200 字节以内，永不超限
    · 简历全文与报告数据不出现在 Cookie 里（顺带避免隐私数据落在浏览器端）
    · 打包态下也能工作（写目录走 config.WRITABLE_DIR）

【生命周期】
· 写入时清理 2 小时前的旧文件（防止长时间运行堆积）
· 每次访问都会校验 token 存在且文件在
· 换了新简历会覆盖同一个 token（用户视角是「当前这份简历」）

【为什么不做成「上传文件直接落盘 + 数据库记录」】
演示场景下 M1 与 M4 是连续动作，中间不跨会话；用临时文件足够，
且不必新增数据表、不必写迁移，避免为一个演示流程引入持久化复杂度。
"""

import io
import json
import os
import time
import uuid

import config

# 暂存有效期：2 小时。答辩现场从头到尾也就十几分钟，
# 给足冗余的同时避免演示一天后残留一堆旧文件。
_TTL_SECONDS = 2 * 3600

# 暂存类型前缀
PREFIX_RESUME = 'resume'
PREFIX_REPORT = 'report'


def cache_dir():
    """暂存目录。优先用可写目录（打包态下 exe 所在位置可能只读）。"""
    base = getattr(config, 'CACHE_FOLDER', None)
    if not base:
        base = os.path.join(getattr(config, 'WRITABLE_DIR', None) or config.BASE_DIR,
                            'cache')
    os.makedirs(base, exist_ok=True)
    return base


def _path_for(token, prefix=PREFIX_RESUME):
    """由 token 推导文件路径。token 只允许十六进制，杜绝路径穿越。"""
    safe = ''.join(ch for ch in (token or '') if ch in '0123456789abcdef')
    if not safe:
        return None
    return os.path.join(cache_dir(), f'{prefix}_{safe}.json')


def _purge_expired():
    """清理过期暂存文件。写新文件前调用，避免长期运行堆积。"""
    now = time.time()
    try:
        names = os.listdir(cache_dir())
    except OSError:
        return
    for name in names:
        if not (name.endswith('.json')
                and (name.startswith(PREFIX_RESUME + '_')
                     or name.startswith(PREFIX_REPORT + '_'))):
            continue
        p = os.path.join(cache_dir(), name)
        try:
            if now - os.path.getmtime(p) > _TTL_SECONDS:
                os.remove(p)
        except OSError:
            pass


def _store(prefix, data):
    """通用写入。返回 token；失败返回 None（调用方需有降级路径）。"""
    _purge_expired()
    token = uuid.uuid4().hex
    payload = dict(data)
    payload['_saved_at'] = time.time()
    # used 标记：用于「一次性」语义 —— 见 mark_used / is_used
    payload['used'] = False
    try:
        with io.open(_path_for(token, prefix), 'w', encoding='utf-8') as f:
            json.dump(payload, f, ensure_ascii=False)
    except OSError as e:
        # 暂存失败不能阻断主流程：返回 None，调用方退回「让用户重新上传」
        print(f'[WARN] {prefix} 暂存失败（{e}）')
        return None
    return token


def mark_used(token, prefix=PREFIX_RESUME):
    """
    把一份暂存标记为「已使用」。

    【为什么需要这个 —— 一次性语义】
    用户完成一次匹配后，简历就不该继续留在「已载入」状态：
    刷新匹配页还看到上一份简历，会被当成脏数据残留。
    但报告页的「重新匹配」按钮还要能继续用这份简历 ——
    所以不能直接删，得先标记，下次访问 /match/ 时再判断并清除。

    返回是否标记成功。
    """
    p = _path_for(token, prefix)
    if not p or not os.path.exists(p):
        return False
    try:
        with io.open(p, encoding='utf-8') as f:
            data = json.load(f)
        data['used'] = True
        with io.open(p, 'w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False)
        return True
    except (OSError, ValueError):
        return False


def is_used(token, prefix=PREFIX_RESUME):
    """判断一份暂存是否已被标记为「已使用」。文件不存在时返回 False。"""
    p = _path_for(token, prefix)
    if not p or not os.path.exists(p):
        return False
    try:
        with io.open(p, encoding='utf-8') as f:
            return bool(json.load(f).get('used'))
    except (OSError, ValueError):
        return False


def restore_from_report(report_token):
    """
    从报告数据里恢复出一份可用的简历暂存，返回新 token。

    【为什么需要】
    报告页的「重新匹配」按钮要能继续用同一份简历换岗位再跑。
    但简历暂存在匹配完成后已被标记为「已使用」，
    而报告数据本身不依赖简历暂存（它独立存服务端）——
    所以从报告里取出简历内容，重新写一份新的暂存即可。

    返回新 token；报告不存在或缺关键字段时返回 None。
    """
    report = load(report_token, PREFIX_REPORT)
    if not report:
        return None
    raw_text = report.get('raw_text')
    if not raw_text:
        return None
    return store({
        'filename': report.get('filename', ''),
        'raw_text': raw_text,
        'contact': report.get('contact') or {},
        'education': report.get('education') or {},
        'sections': report.get('sections') or {},
        'fields': report.get('fields') or {},
    })


def store(data):
    """
    暂存一份已解析的简历，返回 token（32 位十六进制）。

    参数 data: {
        'filename':  原始文件名（展示用，保留中文）,
        'raw_text':  简历全文（匹配必需）,
        'contact':   {'name','phone','email'},
        'education': {'education','major','graduation_year',...},
        'sections':  分段 dict,
        'fields':    M2 结构化抽取结果,
    }
    """
    return _store(PREFIX_RESUME, data)


def store_report(data):
    """
    暂存一次匹配报告，返回 token。

    【为什么报告也要走服务端存储】
    报告数据里含：简历全文、每个岗位的规则/LLM 原始输出
    （LLM 的 raw JSON 可能有几百字）、多岗位的完整评分明细。
    实测 session cookie 会从 103 字节涨到 5190 字节 ——
    **超过 Flask cookie 的 4KB 上限**。超限后 Flask 会静默丢弃 session，
    导致报告页读不到数据（表现为「刚跑完就报暂无匹配结果」）。
    """
    return _store(PREFIX_REPORT, data)


def load(token, prefix=PREFIX_RESUME):
    """按 token 取回数据；token 无效/文件不存在/已损坏均返回 None。"""
    p = _path_for(token, prefix)
    if not p or not os.path.exists(p):
        return None
    try:
        # 超过有效期视为失效，避免用到隔夜��旧数据
        if time.time() - os.path.getmtime(p) > _TTL_SECONDS:
            os.remove(p)
            return None
        with io.open(p, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_report(token):
    """按 token 取回报告数据。"""
    return load(token, PREFIX_REPORT)


def drop(token, prefix=PREFIX_RESUME):
    """删除一份暂存（换新数据时调用，避免残留）。"""
    p = _path_for(token, prefix)
    if p and os.path.exists(p):
        try:
            os.remove(p)
        except OSError:
            pass


def clear_all():
    """清空全部暂存（演示前重置用）。"""
    _purge_expired()
    try:
        for name in os.listdir(cache_dir()):
            if name.endswith('.json') and (
                    name.startswith(PREFIX_RESUME + '_')
                    or name.startswith(PREFIX_REPORT + '_')):
                os.remove(os.path.join(cache_dir(), name))
    except OSError:
        pass
