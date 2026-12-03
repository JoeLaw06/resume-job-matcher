# -*- coding: utf-8 -*-
"""
core/jd_ocr.py —— 岗位 JD 图片识别（D-066）

【这个模块解决什么问题】
用户在招聘平台（BOSS 直聘等）截一张岗位 JD 的图，系统识别成标准 JD 文本，
入库后可参与匹配诊断。用户不必再手工整理 txt 文件。

【与 core/job_data.py 的关系】
本模块只管「怎么从图片（或粘贴的文本）得到一份 JD 描述」，
**不碰数据库、不写文件**。落盘与入库由 blueprints/job.py 负责。

解析口径（学历/经验/技能/章节切分）**全部复用 job_data.py 的既有实现**，
不在这里另立一套 —— 这是 D-027 的规矩：规则只此一份，改一处不出现两处不一致。

【实测依据（2026-10-23，15 个 JD 全量）】
  · glm-4v-flash      平均 6.9 秒、0 截断、输出干净、免费可用
  · glm-4.1v-thinking-flash  思维链吃满 token → 长 JD 100% 截断，**不要用**
  · 真实故障形态：形近字误识（"大专"→"大学"）导致学历字段静默变成「不限」
    → 所以识别结果必须过一遍 validate_jd()，error 级禁止入库
"""

import base64
import io
import json
import os
import re
import threading
import time
from dataclasses import dataclass, field, asdict

import config


# ============================================================
# 数据结构
# ============================================================

@dataclass
class RecognizeResult:
    """一次识别的完整结果。"""
    ok: bool = False                       # 识别是否成功（不代表校验通过）
    fields: dict = field(default_factory=dict)
    txt: str = ''                          # 生成的标准 JD 文本
    raw: str = ''                          # 模型原始返回（调试用）
    elapsed_ms: int = 0
    usage: dict = field(default_factory=dict)
    truncated: bool = False                # 模型输出被 max_tokens 截断
    error_code: str = ''
    error_msg: str = ''
    error_hint: str = ''
    issues: list = field(default_factory=list)   # 校验结论（validate_jd 的输出）

    @property
    def error_count(self):
        return sum(1 for i in self.issues if i.get('level') == 'error')

    @property
    def warn_count(self):
        return sum(1 for i in self.issues if i.get('level') == 'warn')

    def to_dict(self):
        """给前端用的字典（去掉 raw 这种调试字段）。"""
        d = asdict(self)
        d.pop('raw', None)
        d['error_count'] = self.error_count
        d['warn_count'] = self.warn_count
        return d


@dataclass
class ValidationResult:
    """校验层结论。"""
    ok: bool = True
    issues: list = field(default_factory=list)

    @property
    def error_count(self):
        return sum(1 for i in self.issues if i.get('level') == 'error')

    @property
    def warn_count(self):
        return sum(1 for i in self.issues if i.get('level') == 'warn')


# ============================================================
# 提示词
# ============================================================
#
# 【为什么是纯文本而不是 JSON —— 实测打脸了设计假设】
# 最初的设计是让模型输出 JSON（理由：纯文本格式会漂移，章节标题可能被挤在一行）。
# 实测证明这个假设是错的：
#   · glm-4v-flash 的 max_tokens **硬上限就是 1024**（传 2048 直接报 400）
#   · 用 JSON 提示词时，模型经常输出到一半就停（completion 只有 363，
#     finish_reason 还报 stop），JSON 不闭合 → 解析失败
#   · 15 个 JD 实测：JSON 方案「输出不可解析」4 次、岗位名一致率仅 6/15
#   · 纯文本方案：0 次不可解析、岗位名一致 15/15、平均 6.9 秒
# 原因：JSON 的引号、键名、缩进都吃 token，长数组更容易半途而废。
# **纯文本更省 token，也更稳。** 格式漂移的问题改由
# postprocess()（清洗）+ validate_jd()（校验）两道关解决。
#
# 【提示词里两条针对性约束的来源】
#   · 「严禁形近字替换」—— 实测「大专及以上学历」被读成「大学及以上学历」，
#     导致学历字段静默变成「不限」，硬性条件不再检查
#   · 「章节标题必须独占一行」—— 下游 split_sections 靠「标题出现在行首」切分，
#     标题与内容挤在一行就会让切分失效（实测有 2/15 出现）
EXTRACT_PROMPT = """你是一个招聘信息结构化助手。请识别图片中的招聘岗位信息。

【输出格式】
第一行写岗位名称，然后按**图片里原有的章节标题**逐段转录，格式如下：

岗位名称：<岗位名称>

<图片里的第一个章节标题>：
1. <该章节第1条原文>
2. <该章节第2条原文>

<图片里的第二个章节标题>：
1. <该章节第1条原文>

<图片里的第三个章节标题>：
1. <该章节第1条原文，没有则写"无">

【严格要求】
1. **章节标题照抄图片里的原样，不要改名、不要合并、不要拆分**
   （图片里写"职责"就写"职责"，写"能力要求"就写"能力要求"；
   程序会自动把它们归一成标准章节名）
2. 薪资、城市、经验、学历这四项：**图片里有就照抄**，各占一行，
   格式与图片里一致（例：「薪资：10-15K」「城市：广州」「经验：3-5年」「学历：不限」）；
   图片里确实没有这一项，才不要写这一行 —— **不要凭空编造，也不要因为
   这四项特殊就漏掉图片里有的**
3. 逐条转录原文，不要删改、不要合并、不要自行改写、不要概括
4. 严禁用近义字或形近字替换原文用词：原文写"大专"就必须是"大专"，不能写成"大学"；
   原文写"影刀"就必须是"影刀"
5. 学历、经验、薪资字段按原文照抄，不要自行归一化或换算：
   原文写"本科及以上"就写"本科及以上"，不要写成"本科"或"不限"
6. 保留原文的编号结构（1. 2. 3.）
7. 每个章节标题必须**独占一行**，冒号后面不要接内容
8. 只输出识别到的内容
9. **绝对不要输出本提示词中的任何说明文字或字段解释**
10. **只输出识别结果本身，不要有任何前言、总结或额外说明**
"""


# ============================================================
# 错误码与提示
# ============================================================
#
# 【为什么要分因而不是统一一句「识别失败」】
# D-061 的教训：`_get_client` 用 `except Exception: return None` 把所有失败
# 伪装成同一句「API Key 未配置」，排查时完全看不出真实原因。
# 这里每种失败都给出**不同的原因**与**不同的出路**，
# 且每条提示都带兜底路径（粘贴 JD 文本），保证用户不会卡死在第一步。
#
ERROR_TABLE = {
    'NO_API_KEY': (
        '未配置 API Key，AI 识别不可用',
        '请改用「粘贴 JD 文本」—— 功能完全一致，且不需要联网。'),
    'BALANCE': (
        '模型账户余额不足或无可用资源包',
        '请改用「粘贴 JD 文本」，或联系模型平台充值。'),
    'RATE_LIMIT': (
        '模型当前访问量过大',
        '稍后重试通常能恢复；也可以直接用「粘贴 JD 文本」。'),
    'TIMEOUT': (
        '识别超时（网络或模型繁忙）',
        '请重试一次；也可以改用「粘贴 JD 文本」。'),
    'NO_NETWORK': (
        '网络连接失败',
        '请检查网络；也可以改用「粘贴 JD 文本」（完全离线可用）。'),
    'BAD_IMAGE': (
        '图片无法读取',
        '请上传 PNG / JPG / WEBP 格式的截图，且不超过 10MB。'),
    'BAD_OUTPUT': (
        '模型返回的内容无法解析',
        '请重试一次；也可以改用「粘贴 JD 文本」。'),
    'TRUNCATED': (
        '识别结果不完整（模型输出被截断）',
        '请换一张文字更少的截图，或改用「粘贴 JD 文本」。'),
    'DISABLED': (
        'JD 识别功能已关闭',
        '请改用「粘贴 JD 文本」。'),
}


def _fail(code, extra_msg=''):
    """构造一个失败结果。"""
    msg, hint = ERROR_TABLE.get(code, ('识别失败', ''))
    return RecognizeResult(ok=False, error_code=code,
                           error_msg=msg + (('：' + extra_msg) if extra_msg else ''),
                           error_hint=hint)


# ============================================================
# 模型客户端
# ============================================================

_client_lock = threading.Lock()
_client = None
_client_error = ''


def _get_client():
    """
    惰性创建 openai 客户端。

    【与 core/llm_scorer._get_client 的区别】
    llm_scorer 用实例级缓存（每个 scorer 一个 client）；
    这里用模块级缓存 + 锁 —— 因为 JD 识别是低频操作（用户手动触���），
    但 web 请求是多线程的，裸的模块级变量在并发下可能创建多个 client。
    """
    global _client, _client_error
    with _client_lock:
        if _client is not None:
            return _client
        if not config.API_KEY:
            _client_error = 'API Key 未配置（config_local.py）'
            return None
        try:
            from openai import OpenAI
            _client = OpenAI(
                api_key=config.API_KEY,
                base_url=config.API_BASE_URL,
                timeout=config.JD_OCR_TIMEOUT,
                # 关掉客户端自带的内部重试：重试统一由本模块管，
                # 否则两层重试相乘，最坏 90s × 3 × 3 = 13 分钟（与 D-061 同理）
                max_retries=0,
            )
        except Exception as e:
            _client_error = f'{type(e).__name__}: {str(e)[:150]}'
            _client = None
        return _client


# ============================================================
# 图像预处理
# ============================================================

_ALLOWED_EXT = {'.png', '.jpg', '.jpeg', '.webp'}


def _prepare_image(data, filename):
    """
    校验并压缩图片，返回 base64 data URL。

    【为什么要压缩】
    手机截图常是 1080×2400，直接送模型 token 消耗高、响应慢、截断风险大。
    压到长边 1500px 后，视觉 token 数大约降到 1/2。

    【Pillow 缺失时怎么办】
    Pillow 是 PyMuPDF/pdfplumber 带进来的传递依赖，但本模块**直接**用它，
    所以 requirements.txt 里必须显式写上。
    万一目标机装不全，降级为「不压缩直接送」，功能不受影响，只是慢一点。
    """
    ext = os.path.splitext(filename or '')[1].lower()
    if ext and ext not in _ALLOWED_EXT:
        # 没扩展名时交给 Pillow 判；这里只拦明确不支持的
        return None, f'不支持的图片格式 {ext}'
    if len(data) > config.JD_OCR_MAX_UPLOAD:
        return None, (f'图片 {len(data) // 1024 // 1024}MB 超过 '
                      f'{config.JD_OCR_MAX_UPLOAD // 1024 // 1024}MB 上限')

    mime = {'.png': 'image/png', '.jpg': 'image/jpeg',
            '.jpeg': 'image/jpeg', '.webp': 'image/webp'}.get(ext, 'image/png')
    try:
        from PIL import Image
        img = Image.open(io.BytesIO(data))
        img.load()
        edge = max(img.size)
        if edge > config.JD_OCR_MAX_IMAGE_EDGE:
            ratio = config.JD_OCR_MAX_IMAGE_EDGE / edge
            new_size = (max(1, int(img.width * ratio)),
                        max(1, int(img.height * ratio)))
            img = img.convert('RGB').resize(new_size, Image.LANCZOS)
            buf = io.BytesIO()
            img.save(buf, format='JPEG', quality=85)
            data = buf.getvalue()
            mime = 'image/jpeg'
    except ImportError:
        pass          # Pillow 缺失 → 不压缩，照常送
    except Exception as e:
        return None, f'{type(e).__name__}: {str(e)[:80]}'

    b64 = base64.b64encode(data).decode('ascii')
    return f'data:{mime};base64,{b64}', None


# ============================================================
# 模型调用与输出解析
# ============================================================

def _call_model(image_url, retries=2):
    """
    调用视觉模型，返回 (raw_text, usage, truncated)。

    失败时抛异常，由 recognize_image 分类成错误码。
    """
    client = _get_client()
    if client is None:
        raise RuntimeError(_client_error or '客户端不可用')

    last = None
    for attempt in range(retries + 1):
        try:
            resp = client.chat.completions.create(
                model=config.JD_OCR_MODEL,
                messages=[{'role': 'user', 'content': [
                    {'type': 'text', 'text': EXTRACT_PROMPT},
                    {'type': 'image_url', 'image_url': {'url': image_url}},
                ]}],
                max_tokens=config.JD_OCR_MAX_TOKENS,
                temperature=0.1,
            )
            choice = resp.choices[0]
            raw = choice.message.content or ''
            usage = {
                'prompt_tokens': getattr(resp.usage, 'prompt_tokens', 0),
                'completion_tokens': getattr(resp.usage, 'completion_tokens', 0),
                'total_tokens': getattr(resp.usage, 'total_tokens', 0),
            }
            truncated = (choice.finish_reason == 'length')
            return raw, usage, truncated
        except Exception as e:
            last = e
            if attempt < retries:
                time.sleep(3 * (attempt + 1))
    raise last


def _strip_thinking(text):
    """
    剥掉思维链与各种包裹。

    【为什么需要】
    实测 glm-4.1v-thinking-flash 会把 <think>…</think> 直接写进 content
    （不是标准 thinking 模型那种 reasoning_content 分离形态），
    而且思维链能吃掉 960/970 的 token 预算。
    虽然默认模型是 glm-4v-flash（不产生思维链），但模型可换，
    这层清洗必须有，否则换个模型整个功能就崩。
    """
    text = re.sub(r'<think>.*?</think>', '', text, flags=re.S | re.I)
    text = re.sub(r'<think>.*$', '', text, flags=re.S | re.I)
    text = re.sub(r'^```(?:json)?\s*', '', text.strip())
    text = re.sub(r'\s*```$', '', text.strip())
    return text.strip()


def _fill_edu_exp_fallback(fields, content, header, requirement_text):
    """
    标题区没写学历/经验时，从任职要求正文兜底 —— 与入库解析器口径完全一致。

    【为什么必须这样】
    真正入库走的是 core/job_data.py 的 parse_jd_file()，
    它对学历/经验用的是 resolve_education() / resolve_experience()：
        标题区有值 → 取标题区
        标题区没值 → 从任职要求正文兜底（_detect_education / _detect_experience）
    而本模块原来只读标题区（header.get('学历', '')），
    于是出现一个用户看得见的不一致：
        确认页显示学历「空」  →  入库后岗位库里却是「大专」
    用户改了半天，存进去的值跟他看到的不一样。

    【为什么不在这里另写一套规则】
    D-027：规则只此一份。所以这里直接调用 job_data 的 resolve_*，
    不自己写正则。

    【兜底结果为「不限」时保持留空】
    「不限」在这里的含义是「正文里也没提到学历」，
    而不是「原文明确写了学历：不限」。
    两者含义不同，不能混：留空 → 用户在确认页看到空白，
    去核对原文；填「不限」→ 用户以为是识别结果。
    原文明确写「学历：不限」的情况走标题区，不经过这里。
    """
    from core.job_data import resolve_education, resolve_experience

    if not (fields.get('education') or '').strip():
        edu = resolve_education(content, header, requirement_text)
        if edu and edu != '不限':
            fields['education'] = edu

    if not (fields.get('experience') or '').strip():
        exp = resolve_experience(content, header, requirement_text)
        if exp and exp != '不限':
            fields['experience'] = exp

    return fields


def _parse_output(raw):
    """
    把模型输出（纯文本）解析成 fields 字典。

    【为什么不用 JSON】
    见上面 EXTRACT_PROMPT 处的实测记录：JSON 方案在这个模型上经常半途而废。

    【解析方式】
    章节切分与标题区解析**全部复用 core/job_data.py 的既有函数**
    （split_sections / parse_header），不另立一套切分规则（D-027）。
    """
    text = _strip_thinking(raw)
    if not text:
        raise ValueError('模型返回空内容')

    from core.job_data import split_sections, parse_header

    sections = split_sections(text)
    header = parse_header(text)

    def split_items(block):
        """把一段切成条目数组。

        【为什么跳过纯标题行 —— 本轮新增】
        实测模型输出里，「能力要求：」这一行标题会被当成第 1 条内容
        混进 requirement 数组（数组里出现「能力要求：」这种没意义的项）。
        判据：一行去掉编号后如果整行是「XX：」形式（冒号后为空），
        判定为标题行，跳过。
        """
        out = []
        for ln in (block or '').split('\n'):
            s = re.sub(r'^\s*\d{1,2}\s*[.、)．]\s*', '', ln).strip(' 　\t')
            if not s or s == '无':
                continue
            # 纯标题行（冒号后无内容）→ 跳过
            if re.match(r'^[^\s：:]{2,10}[：:]$', s):
                continue
            out.append(s)
        return out

    position = ''
    m = re.search(r'岗位名称[:：]\s*(.+)', text)
    if m:
        position = m.group(1).strip()
    else:
        for ln in text.split('\n'):
            if ln.strip():
                position = re.sub(r'^\d{1,2}\s*[.、)．]\s*', '', ln).strip(' 　\t')
                break

    fields = {
        'position': position,
        'salary': header.get('薪资', ''),
        'city': header.get('城市', ''),
        'experience': header.get('经验', ''),
        'education': header.get('学历', ''),
        'duty': split_items(sections.get('duty', '')),
        'requirement': split_items(sections.get('requirement', '')),
        'bonus': split_items(sections.get('bonus', '')),
    }
    # 标题区没写学历/经验时从正文兜底（口径与 parse_jd_file 一致）
    _fill_edu_exp_fallback(fields, text, header,
                            sections.get('requirement', ''))

    return fields


# 章节名别名表 —— 归一用
# 【为什么要归一】
# 提示词要求「章节标题照抄图片原样」（模型一旦被要求改名就可能丢内容），
# 但下游 core/job_data.py 的 _SECTION_PATTERNS 只认固定的那几个名字。
# 所以：模型保留原名 → 程序在这里归一成标准名 → 下游一定能切对。
# 这三张表与 core/job_data.py 的 _SECTION_PATTERNS 语义一致，
# 是同一套语义的两种叫法（适配层），不是另立一套规则。
_DUTY_ALIASES = ['岗位职责', '工作内容', '岗位描述', '职位描述',
                 '工作职责', '主要职责', '职责', '工作职责描述']
_REQ_ALIASES = ['任职要求', '岗位要求', '任职资格', '应聘条件',
                '能力要求', '任职条件', '岗位任职要求', '任职要求条件']
_BONUS_ALIASES = ['加分项', '优先条件', '加分条件', '优先录用',
                  '具备以下条件优先', '加分']


def _normalize_section_titles(text):
    """
    章节名归一：把「职责：」「能力要求：」等别名改成标准三段名。

    归一后落在 core/job_data.py 的 _SECTION_PATTERNS 覆盖范围内，
    下游 split_sections 一定能切对，而 core 的既有口径一个字不用改。
    """
    for alias in _DUTY_ALIASES:
        text = re.sub(rf'(?m)^\s*{alias}\s*[:：]\s*$', '岗位职责：', text)
    for alias in _REQ_ALIASES:
        text = re.sub(rf'(?m)^\s*{alias}\s*[:：]\s*$', '任职要求：', text)
    for alias in _BONUS_ALIASES:
        text = re.sub(rf'(?m)^\s*{alias}\s*[:：]\s*$', '加分项：', text)
    return text


def postprocess(text):
    """
    清洗模型输出，得到标准 JD 文本。

    【这段逻辑是从 tools/jd_image_to_txt.py 收编过来的】
    收编原因：那套清洗规则是踩着坑改出来的（视觉模型的各种输出怪癖），
    产品代码与工具代码各留一份 → 以后改了一处另一处就不一致（D-027 的教训）。
    现在**唯一实现**在 core/jd_ocr.py，tools/jd_image_to_txt.py 改为调用这里。

    要处理的几种情况：
      1. 模型可能输出 ``` 代码块包裹 → 剥掉
      2. 模型可能加"以下是识别结果："之类的引导语 → 去掉
      3. 章节标题可能带 Markdown 加粗 **岗位职责** → 去掉星号
      4. 章节标题与内容挤在一行 → 拆行（下游 split_sections 靠行首标题切分）
      5. 编号列表被挤在一行 → 拆行
      6. 空行过多 → 压缩
    """
    # 剥掉代码块包裹
    text = re.sub(r'^```(?:text)?\s*', '', text.strip())
    text = re.sub(r'\s*```$', '', text)

    # 去掉引导语（取"岗位名称"之前的部分全部丢弃）
    idx = text.find('岗位名称')
    if idx > 0:
        text = text[idx:]

    # 去掉 Markdown 加粗星号
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)

    # 【章节名归一 —— 本轮新增，2026-10-23】
    #
    # 【为什么需要】
    # 提示词要求「章节标题照抄图片原样」，因为模型一旦被要求改名，
    # 就会把「职责」改成「岗位职责」、把「能力要求」改成「任职要求」，
    # 有时甚至把整段内容弄丢（实测：JD-数据分析师（仓储运营）的
    # 7 条岗位职责整段消失，因为原文的标题叫「职责：」，
    # 而下游 split_sections 的 duty 关键词表里没有单独一个「职责」）。
    #
    # 所以反过来做：**让模型保留原名，程序负责归一**。
    # 归一后的名字落在 core/job_data.py 的 _SECTION_PATTERNS 覆盖范围内，
    # 下游切分一定能对上；而 core 的既有口径一个字不用改。
    #
    # 关键词表与 core/job_data.py 的 _SECTION_PATTERNS 保持一致
    # （这是同一套语义的两种叫法，属于「适配层」，不是另立一套规则）。
    text = _normalize_section_titles(text)

    # 统一章节标题格式（冒号前不加空格，中文全角冒号）
    titles = ['岗位职责', '工作内容', '任职要求', '岗位要求',
              '应聘条件', '能力要求', '加分项', '优先条件', '加分条件']
    for title in titles:
        text = re.sub(rf'^\s*{title}\s*[:：]\s*', f'{title}：', text, flags=re.M)

    # 【格式修正】章节标题必须独占一行
    # 视觉模型经常输出「岗位职责：1. xxx」这种挤在一起的格式，
    # 导致下游 core/job_data.py 的章节切分失效（切分靠「岗位职责」等标题出现在行首）
    for title in titles:
        text = re.sub(rf'({title})：\s*', rf'\1：\n', text)

    # 岗位名称保持与内容同行（与 jobs/ 现有文件格式一致）
    text = re.sub(r'岗位名称：\s*\n\s*', '岗位名称：', text)

    # 编号列表换行：把行中的「1.」「2.」提到行首
    #
    # 【关键】只在「行首已有内容」且「后面紧跟编号」时拆分，且必须保留原文的缩进。
    # 早期版本用 `^(.*?)(\d{1,2}\.\s+.*)$` 贪婪/懒惰匹配不当，
    # 会把「1. GEO生成式引擎优化核心执行 适配各大主流AI大模型...」这类
    # 一行内含多个编号的长句切错位置，导致内容错位。
    # 修正：要求编号后面必须跟换行或句末标点，否则不拆。
    lines = text.split('\n')
    new_lines = []
    for ln in lines:
        m = re.match(r'^(.+?)(\d{1,2}\.\s+)(\S.*)$', ln)
        if m and m.group(1).strip():
            head, num, body = m.group(1), m.group(2), m.group(3)
            # 只有当编号后紧跟的内容较短（像是一个新条目的开头）才拆
            if len(body) <= 30 or body.endswith(('；', '。', '，', ')')):
                new_lines.append(head.rstrip())
                new_lines.append(num + body)
                continue
        new_lines.append(ln)
    text = '\n'.join(new_lines)

    # 去掉因上面拆分产生的多余空行
    text = re.sub(r'\n{3,}', '\n\n', text)
    # 去掉行首多余空格
    text = re.sub(r'(?m)^[ \t]+', '', text)

    return text.strip()


# ============================================================
# 生成标准 txt
# ============================================================

def build_txt(fields):
    """
    结构化字段 → 标准 JD 文本。

    【格式依据】
    与 jobs/ 目录里现有 txt 完全一致（岗位名称 / 薪资 / 城市 / 经验 / 学历
    + 岗位职责 / 任职要求 / 加分项）。这样生成的文件能被 core/job_data.py
    的 parse_jd_file 直接解析，不需要任何适配。
    """
    f = fields or {}
    lines = []
    lines.append(f"岗位名称：{f.get('position', '')}")
    for key in ('salary', 'city', 'experience', 'education'):
        label = {'salary': '薪资', 'city': '城市',
                 'experience': '经验', 'education': '学历'}[key]
        val = (f.get(key) or '').strip()
        if val:
            lines.append(f'{label}：{val}')
    lines.append('')

    for title, key in (('岗位职责', 'duty'), ('任职要求', 'requirement'),
                       ('加分项', 'bonus')):
        lines.append(f'{title}：')
        items = f.get(key) or []
        if not items:
            lines.append('无')
        else:
            for i, item in enumerate(items, 1):
                lines.append(f'{i}. {item}')
        lines.append('')

    return '\n'.join(lines).rstrip() + '\n'


# ============================================================
# 校验层
# ============================================================

# 学历的合法值（与 core/job_data.py 的 _detect_education 口径一致）
_EDU_LEGAL = {'博士', '硕士', '本科', '大专', '高中', '不限'}
# 学历的模糊表述（原文照抄但系统要归一）
_EDU_VAGUE = ('及以上', '以上', '以上均可', '均可', '优先')
# 经验的合法形态（与 normalize_experience 的输出一致）
_EXP_PATTERN = re.compile(
    r'^(不限|应届|毕业生|1年以内|\d+年以内|\d+-\d+年|\d+年以上)$')


def _issue(level, field, message, hint='', suggestion=None):
    d = {'level': level, 'field': field, 'message': message, 'hint': hint}
    if suggestion is not None:
        d['suggestion'] = suggestion
    return d


def validate_jd(fields, txt, truncated=False, raw_text=''):
    """
    校验识别结果。

    【判据来源】
    全部复用 core/job_data.py 的既有口径：
      · resolve_education / _detect_education  学历
      · resolve_experience / normalize_experience  经验
      · _extract_skills  技能
      · parse_header  标题区
    不在这里另立一套（D-027）。

    【error 与 warn 的划分】
    error = 「识别结果不可信 / 不完整」→ 禁止入库，用户必须先处理
    warn = 「可能有歧义但不至于错」→ 允许入库，但要在确认页高亮

    【raw_text 参数是干什么的 —— 本轮新增】
    用来区分「模型没识别到这一段」与「原文这一段本来就是空的」。
    实测：JD-架构师 的原文职责写的是「1. 无具体职责描述」，
    识别成空是**忠实于原文**，但只按字段判断就会误报成「没识别到岗位职责」。
    有了 raw_text 就能看出：原文那一段确实只有「无…」→ 不该拦。
    """
    from core import job_data
    from core.job_data import (parse_header, resolve_education,
                               resolve_experience, normalize_experience,
                               _detect_education, _extract_skills)

    # 【必须】技能词典缓存不初始化时，_extract_skills 会静默返回空列表，
    # 「技能命中数」这条判据就形同虚设（实测踩过：保真度测试里两边都空，
    # 看起来 15/15 一致，实际是假一致）。
    job_data.ensure_skill_dict()

    issues = []
    f = fields or {}

    def section_is_placeholder(title, items):
        """
        判断「该章节在原文里本来就是空的」。

        判据：识别文本里有这个章节标题，且它下面第一条内容以「无」开头
        （如「无」「无具体职责描述」「无特殊要求」）。
        """
        if items:
            return False
        if not raw_text:
            return False
        pat = (rf'(?m)^\s*{title}\s*[:：]\s*$\s*\n'
               rf'\s*(?:\d{{1,2}}\s*[.、)．]\s*)?无')
        return bool(re.search(pat, raw_text))

    # --- 1. 截断 ---
    if truncated:
        issues.append(_issue(
            'error', '', '识别结果不完整：模型输出被截断',
            '请换一张文字更少的截图，或改用「粘贴 JD 文本」。'))

    # --- 2. 章节完整性 ---
    req = f.get('requirement') or []
    duty = f.get('duty') or []
    if not req or req == ['无']:
        if not section_is_placeholder('任职要求', req):
            issues.append(_issue(
                'error', 'requirement', '没有识别到任职要求',
                '任职要求是硬性条件的主要来源，缺了会导致学历与经验判不出来。'))
    if not duty or duty == ['无']:
        if not section_is_placeholder('岗位职责', duty):
            issues.append(_issue(
                'error', 'duty', '没有识别到岗位职责', '请确认图片里是否包含岗位职责部分。'))

    # --- 3. 学历合法性 ---
    edu_raw = (f.get('education') or '').strip()
    if edu_raw == '不限':
        # 【D-066 补漏：实测回归集里唯一的一例漏报】
        # 模型把「大专 / 3-5年」读成了「不限」。这类失败最危险 ——
        # 「不限」在下游处处合法（硬性条件检查直接跳过、不提示任何问题），
        # 所以前面所有规则都拦不住它，用户也看不出哪里不对。
        # 定 warn 不定 error：原文确实可能写「不限」，
        # 拦死会误杀（这正是本次修掉的那类 bug）。
        # 但必须提醒 —— 用户在确认页看到「不限」要去核对一眼。
        issues.append(_issue(
            'warn', 'education',
            '学历识别为「不限」，请核对原文',
            '若原文明确写了学历要求（大专/本科等），请在下拉框里改成正确值 —— '
            '「不限」会让学历硬性条件检查被跳过。'))
    elif edu_raw:
        edu_norm = _detect_education(edu_raw)
        if edu_norm == '不限' and edu_raw not in ('不限',):
            # 【实测的真实故障】原文"大专及以上学历"被识别成"大学及以上学历" →
            # _detect_education 认不出"大学" → 归一为"不限" → 硬性条件不检查
            issues.append(_issue(
                'error', 'education',
                f'学历「{edu_raw}」无法识别为有效学历',
                '可能是识别有误（例如"大专"被读成"大学"），请手动选择正确学历。'))
        elif any(v in edu_raw for v in _EDU_VAGUE):
            # 【D-066 修正：这条是 warn 不是 error】
            # 「本科及以上学历」归一为「本科」是**设计上的正确行为**（D-014 定的口径），
            # 不是识别错误。原先定成 error 会造成真实阻塞：
            # 用户在确认页的学历下拉框里选「本科」（合法值），
            # 按钮却因为这条 error 一直是灰的 —— 用户改对了却不让提交。
            # 只有「原值非空却归一为不限」才是真识别错误（大专被读成大学），那条仍拦。
            issues.append(_issue(
                'warn', 'education',
                f'学历「{edu_raw}」是模糊表述，系统按「{edu_norm}」处理',
                '请确认是否接受这个取值。',
                suggestion=edu_norm if edu_norm != '不限' else '不限'))
        elif edu_norm not in _EDU_LEGAL:
            issues.append(_issue(
                'error', 'education',
                f'学历「{edu_raw}」不在合法取值范围内',
                '请手动选择。', suggestion=edu_norm))

    # --- 4. 经验合法性 ---
    exp_raw = (f.get('experience') or '').strip()
    if exp_raw == '不限':
        # 同上：经验读成「不限」也会让硬性条件检查失效。
        # 但要放过一种合法情况 —— 原文标题区真的写「经验：不限」。
        # 判据：正文里若出现任何年限表述，说明原文其实有要求，
        # 此时「不限」就是识别丢了信息。
        if re.search(r'\d+\s*年', txt or '') and '经验：不限' in (txt or ''):
            issues.append(_issue(
                'warn', 'experience',
                '经验识别为「不限」，但正文里出现了年限表述，请核对',
                '若原文确实有年限要求，请在下拉框里改成正确值。'))
    elif exp_raw:
        exp_norm = normalize_experience(exp_raw)
        if len(exp_raw) > 12:
            # 【实测的真实故障】经验被抽成整句"一年以上IAA小游戏游戏行业相关经验，最好是做三消类"
            # 这条是识别错误（字段被污染），必须拦。
            issues.append(_issue(
                'error', 'experience',
                '经验字段识别成了整句话，请手动选择',
                '请从下拉框里选一个标准表述。'))
        elif exp_norm != exp_raw:
            # 【D-066 修正：这条是 warn 不是 error】
            # 「在校/应届」→「应届」、「3年以上经验」→「3年以上」这类归一，
            # 是 normalize_experience 在**正确工作**，不是识别出错。
            # 原先定成 error 造成真实阻塞：用户在下拉框里选了「应届」这个合法值，
            # 按钮却因为这条 error 一直灰着，改对了也不让提交。
            # 真正该拦的是上面那条「被抽成整句话」。
            issues.append(_issue(
                'warn', 'experience',
                f'经验表述「{exp_raw}」已归一为「{exp_norm}」',
                '请确认是否接受这个取值。', suggestion=exp_norm))
        elif not _EXP_PATTERN.match(exp_norm):
            issues.append(_issue(
                'error', 'experience',
                f'经验表述「{exp_raw}」无法识别为标准区间',
                '请手动选择。', suggestion=exp_norm))

    # --- 5. 技能命中数 ---
    # 【注意】_extract_skills 依赖模块级词典缓存，未初始化会静默返回空列表
    skill_hits = _extract_skills(txt or '')
    if len(skill_hits) == 0 and len(txt or '') > 80:
        # 【D-066 修正：这条是 warn 不是 error】
        # 设计文档原定 warn。定成 error 会造成死锁 ——
        # 确认页没有「补技能」的控件，用户看到红字也无处可改，
        # 按钮永远灰着，岗位永远进不了库。
        # 而且确实存在合法的零技能岗位（行政、销售岗的 JD 里没有技术词）。
        issues.append(_issue(
            'warn', '',
            '没有识别到任何技能词典内的技能',
            '若这是技术岗，请确认截图是否完整；'
            '若是非技术岗（行政/销售等），忽略此提示即可。'))

    # --- 6. 标题区 vs 正文交叉校验 ---
    # 【为什么是 warn 不是 error】
    # D-014 明确「标题区优先」：正文里写"统招本科及以上"是行业通用描述，
    # 不是这家企业的实际门槛。这种冲突是**设计上的正常现象**，
    # 不是识别错误，所以只提示不拦截。
    if edu_raw:
        header = parse_header(txt or '')
        body_edu = _detect_education((txt or '').split('任职要求')[-1]
                                     if '任职要求' in (txt or '') else (txt or ''))
        if header.get('学历') and body_edu and body_edu != '不限':
            h_raw = header['学历']
            h_norm = _detect_education(h_raw)
            if h_norm != '不限' and h_norm != body_edu:
                issues.append(_issue(
                    'warn', 'education',
                    f'标题区学历「{h_raw}」与正文「{body_edu}」不一致',
                    f'系统按标题区取值（{h_norm}），这是招聘页的通行做法。'))

    # --- 7. 岗位名 ---
    pos = (f.get('position') or '').strip()
    if not pos:
        issues.append(_issue('error', 'position', '岗位名称为空', '请填写岗位名称。'))
    elif len(pos) > 40:
        issues.append(_issue('error', 'position',
                              f'岗位名称过长（{len(pos)} 字）',
                              '请精简到 40 字以内。'))

    # --- 8. 总长度 ---
    if len((txt or '').strip()) < 30:
        issues.append(_issue('error', '',
                              f'识别到的内容过短（{len((txt or "").strip())} 字）',
                              '请确认图片是否正确、是否包含完整 JD。'))

    err = sum(1 for i in issues if i['level'] == 'error')
    return ValidationResult(ok=(err == 0), issues=issues)


# ============================================================
# 对外入口
# ============================================================

def recognize_image(data, filename):
    """
    识别一张 JD 截图，返回 RecognizeResult。

    不落盘、不入库。失败时返回 ok=False 的结果对象（不抛异常），
    调用方直接渲染错误态。
    """
    if not config.JD_OCR_ENABLED:
        return _fail('DISABLED')
    if not config.API_KEY:
        return _fail('NO_API_KEY')

    t0 = time.time()
    image_url, err = _prepare_image(data, filename)
    if not image_url:
        return _fail('BAD_IMAGE', err)

    try:
        raw, usage, truncated = _call_model(image_url)
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if '1113' in msg or '余额' in msg:
            return _fail('BALANCE')
        if '1305' in msg or '访问量' in msg or 'rate' in low:
            return _fail('RATE_LIMIT')
        if 'timeout' in low or 'timed out' in low:
            return _fail('TIMEOUT')
        if 'connection' in low or 'network' in low or 'dns' in low:
            return _fail('NO_NETWORK')
        if not config.API_KEY:
            return _fail('NO_API_KEY')
        return _fail('NO_NETWORK', f'{type(e).__name__}: {msg[:150]}')

    elapsed = int((time.time() - t0) * 1000)

    # 清洗（收编自 tools 版，所有格式怪癖都在这里处理）
    cleaned = postprocess(raw)

    # 【截断检测】
    # 纯文本方案下 finish_reason 是可靠的（实测 15 个 JD 全部 'stop' 且输出完整），
    # 所以只用它做截断信号。
    #
    # 【为什么不用「输出以句末标点收尾」当信号 —— 试过，不可靠】
    # 很多 JD 的最后一行是「无」「3年以上」这类，本来就不以句号收尾，
    # 拿它当信号会误判（实测 15 个里误判 7 例）。
    #
    # 【JSON 方案下 finish_reason 会撒谎】
    # 那是 JSON 方案特有的问题（模型半途而废却报 stop），
    # 纯文本方案不存在；「模型没写完某一段」由校验层的
    # 「任职要求/岗位职责为空」两条判据兜住。
    looks_truncated = truncated

    try:
        fields = _parse_output(cleaned)
    except Exception as e:
        return _fail('BAD_OUTPUT', str(e)[:120])

    txt = build_txt(fields)
    v = validate_jd(fields, txt, looks_truncated, raw_text=cleaned)
    return RecognizeResult(ok=True, fields=fields, txt=txt, raw=raw,
                           elapsed_ms=elapsed, usage=usage,
                           truncated=looks_truncated, issues=v.issues)


def recognize_text(text):
    """
    粘贴 JD 文本 → 结构化字段 + 标准 txt（**不调用模型**）。

    【为什么单独一条路径】
    · 零网络、零延迟、100% 准确 —— 答辩现场网络不可控时的保命通道
    · 与 recognize_image 共用 build_txt / validate_jd，
      所以前端与蓝图可以用同一套接口与同一套校验

    【怎么从自由文本切成结构化字段】
    优先复用 core/job_data.py 的章节切分（split_sections），
    标题区（parse_header）取学历/经验/薪资/城市，
    数组按行切分。这样粘贴路径与图片路径产出的 txt 结构完全一致。
    """
    if not config.JD_OCR_ENABLED:
        return _fail('DISABLED')

    t0 = time.time()
    raw_text = (text or '').strip()
    if not raw_text:
        return _fail('BAD_OUTPUT', '内容为空')

    from core.job_data import split_sections, parse_header

    # 粘贴的原文也要做章节名归一 —— 否则用户粘的原文里写「职责：」
    # 而下游只认「岗位职责」，duty 段就会整段丢失（与图片路径同一个坑）
    raw_text = _normalize_section_titles(raw_text)

    sections = split_sections(raw_text)
    header = parse_header(raw_text)

    def split_items(block):
        """把一段切成条目数组。

        【为什么跳过纯标题行 —— 本轮新增】
        实测模型输出里，「能力要求：」这一行标题会被当成第 1 条内容
        混进 requirement 数组（数组里出现「能力要求：」这种没意义的项）。
        判据：一行去掉编号后如果整行是「XX：」形式（冒号后为空），
        判定为标题行，跳过。
        """
        out = []
        for ln in (block or '').split('\n'):
            s = re.sub(r'^\s*\d{1,2}\s*[.、)．]\s*', '', ln).strip(' 　\t')
            if not s or s == '无':
                continue
            # 纯标题行（冒号后无内容）→ 跳过
            if re.match(r'^[^\s：:]{2,10}[：:]$', s):
                continue
            out.append(s)
        return out

    # 岗位名：优先「岗位名称：」，否则第一行非空
    position = ''
    m = re.search(r'岗位名称[:：]\s*(.+)', raw_text)
    if m:
        position = m.group(1).strip()
    else:
        for ln in raw_text.split('\n'):
            if ln.strip():
                position = ln.strip()
                break
    position = re.sub(r'^\d{1,2}\s*[.、)．]\s*', '', position).strip(' 　\t')

    fields = {
        'position': position,
        'salary': header.get('薪资', ''),
        'city': header.get('城市', ''),
        'experience': header.get('经验', ''),
        'education': header.get('学历', ''),
        'duty': split_items(sections.get('duty', '')),
        'requirement': split_items(sections.get('requirement', '')),
        'bonus': split_items(sections.get('bonus', '')),
    }
    # 【与 _parse_output 同口径】标题区没写学历/经验时从任职要求正文兜底，
    # 保证「确认页看到的」与「入库后岗位库里存的」是同一个值。
    _fill_edu_exp_fallback(fields, raw_text, header,
                            sections.get('requirement', ''))

    txt = build_txt(fields)
    v = validate_jd(fields, txt, truncated=False)
    return RecognizeResult(ok=True, fields=fields, txt=txt,
                           elapsed_ms=int((time.time() - t0) * 1000),
                           usage={}, truncated=False, issues=v.issues)


def save_user_job(fields, out_dir=None):
    """
    把用户确认过的岗位写入用户目录，返回文件路径。

    【为什么写到 %LOCALAPPDATA% 而不是 jobs/】
    · 打包态 jobs/ 在 _internal/ 下（只读资源区），且那是**演示素材区**
    · 用户自己的岗位不该混进演示数据里
    jobs/ 文件夹继续随包，作为答辩现场的兜底素材。
    """
    if out_dir is None:
        out_dir = os.path.join(config.WRITABLE_DIR, 'user_jobs')
    os.makedirs(out_dir, exist_ok=True)

    name = re.sub(r'[\\/:*?"<>|]', '', (fields.get('position') or '')).strip()
    name = name[:40] or '未命名岗位'
    path = os.path.join(out_dir, f'JD-{name}.txt')

    # 同名不静默覆盖：加序号
    if os.path.exists(path):
        base, ext = os.path.splitext(path)
        n = 2
        while os.path.exists(f'{base}-{n}{ext}'):
            n += 1
        path = f'{base}-{n}{ext}'

    with open(path, 'w', encoding='utf-8') as f:
        f.write(build_txt(fields))
    return path
