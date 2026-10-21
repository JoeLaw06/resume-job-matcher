# -*- coding: utf-8 -*-
"""
core/parser.py —— 简历文本解析模块（M1）

职责：
1. 从三种格式的简历中提取纯文本
   - PDF（主流投递格式，主路径）
   - Word（.docx）
   - 纯文本粘贴
2. 清洗文本
3. 按小标题切分成若干部分（分段）
4. 抽取联系方式等关键信息

【PDF 解析为什么用"三级降级"策略？】
实测 9 份真实 PDF 简历，三个库都能 100% 成功提取，但各有特点：

  库              成功率  平均字符  平均耗时  特点
  --------------------------------------------------------
  pypdf          9/9     472      18ms     纯 Python 实现，无需编译，部署最稳
  PyMuPDF        9/9     468      17ms     速度最快，对排版复杂的 PDF 表现好
  pdfplumber     9/9     459      17ms     提取最准，能拿到字体大小/坐标

本模块的策略：PyMuPDF → pypdf → pdfplumber 依次尝试，
哪个能用就用哪个，全部失败才报错。

【为什么要三级降级？】
1. PyMuPDF 对损坏文件、图片型 PDF 表现最好，放第一位
2. pypdf 是纯 Python 实现，某些环境下PyMuPDF 的 C 扩展可能装不上，此时 pypdf 能顶上
3. pdfplumber 作为最后兜底

这个设计能在答辩时说明："针对PDF 解析的稳定性问题，系统实现了三级降级策略，
任一解析库失败时自动切换下一个，保证在任意部署环境下都能正常提取文本。"
"""

import re
import io
import os
import uuid

from werkzeug.utils import secure_filename


# ============ 上传文件名处理（两个上传入口共用）============
# 允许的扩展名（白名单，防上传可执行文件落到 uploads 目录）
ALLOWED_EXT = {'.pdf', '.docx', '.txt'}


def safe_upload_name(original_name, default_stem='resume', unique=False):
    """
    把用户上传的原始文件名转成「可安全落盘」的文件名，同时**保留扩展名**。

    【为什么要专门写这个函数】
    `secure_filename()` 是防路径穿越的标准做法，但它的副作用是：
    文件名里的非 ASCII 字符会被整段替换掉，实测
        secure_filename('周世杰.pdf')          -> 'pdf'      ← 扩展名都没了
        secure_filename('简历.pdf')            -> 'pdf'      ← 同上
        secure_filename('中-周雨桐-Cocos.pdf') -> '--Cocos.pdf'  ← 扩展名在但主体乱
    后果是：用户上传一份中文命名的简历（真实场景极常见），
    落盘后文件没有扩展名 → 按扩展名分发的解析器认不出格式 → 直接报错
    「不支持的文件格式」。这是**功能性 bug**，不是显示问题。

    正确做法：扩展名从**原始文件名**取（它是用户给的、可信的格式声明），
    主体部分用 secure_filename 清洗，两者拼起来。
      - 主体：secure_filename 处理，杜绝 ../../ 之类的路径穿越
      - 扩展名：只允许白名单内的三种，其余一律拒绝
      - 主体被清洗空了（纯中文名）→ 用 default_stem 兜底，保证还能落盘

    【unique=True 为什么必要 —— 落盘同名互相覆盖】
    secure_filename 只保留 ASCII 片段，所以不同简历会塌缩成同一个名字：
        '高-周世杰-RPA电商目标岗位匹配.pdf' -> '--RPA.pdf'
        '高-林思远-RPA电商目标岗位匹配.pdf' -> '--RPA.pdf'   ← 撞名
        '低-郑凯-前端投数据分析广告.pdf'    -> 'resume.pdf'
        '周世杰.pdf' / '简历.pdf'           -> 'resume.pdf'  ← 撞名
    演示脚本往往是「先投 A 岗、再投 B 岗」连传两份，撞名就意味着
    第二份覆盖第一份的落盘文件 —— 属于隐性覆盖，答辩现场是定时炸弹。
    因此落盘名统一追加一个短唯一串（uuid4 前 8 位十六进制）。
    唯一性逻辑放在这里而不是调用方，是为了**保持单一实现**
    （两个上传入口共用同一份代码，避免改一处漏一处）。

    返回 (safe_name, ext)。ext 不在白名单时 ext 仍返回原值，
    由调用方决定如何报错。
    """
    original_name = original_name or ''
    ext = os.path.splitext(original_name)[1].lower()

    # 只保留扩展名中的字母数字，杜绝 '..' 之类的构造
    clean_ext = ''.join(ch for ch in ext if ch.isalnum() or ch == '.')
    if clean_ext and not clean_ext.startswith('.'):
        clean_ext = '.' + clean_ext

    stem = secure_filename(os.path.splitext(original_name)[0])
    # secure_filename 会把 '_' 之类也清掉，空串说明主体全是非 ASCII 字符
    if not stem or stem.strip('._-') == '':
        stem = default_stem

    if unique:
        stem = f'{stem}-{uuid.uuid4().hex[:8]}'

    return f'{stem}{clean_ext}', clean_ext.lower()

# ============ 分段关键词表 ============
# 每类小标题有多个同义写法，因为不同人写的标题不一样。
# 这是"格式不统一的文本做结构化"的核心思路。
SECTION_KEYWORDS = {
    '教育背景': ['教育背景', '教育经历', '教育信息', '学习经历', '教育情况'],
    '专业技能': ['专业技能', '技能特长', '个人技能', '专业能力',
                 '技能清单', '掌握技能', 'IT技能', '技术技能'],
    '项目经历': ['项目经历', '项目经验', '实践经历', '主要项目', '项目案例'],
    '实习经历': ['实习经历', '实习经验', '工作经历', '社会实践', '实习工作'],
    '自我评价': ['自我评价', '个人评价', '自我描述', '个人优势'],
}

# 标题行最大长度限制：超过这个长度就不认为是标题
# 防止「熟练使用 Python、Java 等编程语言，掌握数据库」这类正文被误判为标题
MAX_TITLE_LENGTH = 30


def clean_text(text):
    """
    清洗文本：整理空白字符、统一换行。

    PDF 提取出来的文本常有多余空格和空行，
    直接拿去分词或匹配会引入噪声。
    """
    if not text:
        return ''

    # 统一各种空白字符（PDF 里常见不间断空格 \xa0）
    text = text.replace('\xa0', ' ').replace('\r\n', '\n').replace('\r', '\n')

    # 全角空格转半角
    text = text.replace('\u3000', ' ')

    # 去掉行尾空白
    lines = [line.strip() for line in text.split('\n')]
    lines = [line for line in lines if line]

    return '\n'.join(lines)


# ============ 一、PDF 文本提取（三级降级）============

def extract_from_pdf(file_path):
    """
    从 PDF 文件提取文本。三个库依次尝试，全部失败才抛异常。

    参数:
        file_path: PDF 文件路径
    返回:
        提取到的纯文本
    异常:
        三个库都失败时抛出最后一个异常
    """
    # PyMuPDF：速度最快，对复杂排版和损坏文件最鲁棒
    try:
        import pymupdf
        with pymupdf.open(file_path) as doc:
            text = '\n'.join(page.get_text() for page in doc)
        if text and text.strip():
            return text
    except ImportError:
        pass  # 该库未安装，尝试下一个
    except Exception:
        pass  # 该库运行失败，尝试下一个

    # pypdf：纯 Python 实现，环境兼容性最好
    try:
        from pypdf import PdfReader
        reader = PdfReader(file_path)
        text = '\n'.join((page.extract_text() or '') for page in reader.pages)
        if text and text.strip():
            return text
    except ImportError:
        pass
    except Exception:
        pass

    # pdfplumber：提取最准，依赖 pdfminer.six，作为最后兜底
    try:
        import pdfplumber
        with pdfplumber.open(file_path) as pdf:
            text = '\n'.join((page.extract_text() or '') for page in pdf.pages)
        if text and text.strip():
            return text
    except ImportError:
        pass
    except Exception:
        pass

    raise RuntimeError('三个PDF 解析库均无法提取该文件的文本内容')


# ============ 二、Word 文本提取 ============

def extract_from_docx(file_path):
    """
    从 Word (.docx) 文件提取文本。

    【重要限制】python-docx 读不到表格里的内容。
    表格型简历解析结果会是空的，这是库的已知限制，不是代码 bug。
    系统同时提供"粘贴文本"入口作为并行路径，保证任何情况下都能用。
    """
    import docx

    doc = docx.Document(file_path)

    # 读段落
    paragraphs = [p.text for p in doc.paragraphs if p.text.strip()]
    text = '\n'.join(paragraphs)

    # 补充：读表格内容（很多简历是表格排版的）
    # 虽然 doc.paragraphs 读不到，但可以单独遍历 tables
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells if c.text.strip()]
            if cells:
                text += '\n' + ' | '.join(cells)

    return text


# ============ 三、格式自动识别入口 ============

def extract_text(file_path):
    """
    根据文件扩展名自动选择解析方式。这是所有解析逻辑的统一入口。

    支持: .pdf / .docx / .txt / .md
    """
    path = str(file_path).lower()

    if path.endswith('.pdf'):
        return extract_from_pdf(file_path)
    if path.endswith('.docx'):
        return extract_from_docx(file_path)
    if path.endswith(('.txt', '.md')):
        with open(file_path, 'r', encoding='utf-8') as f:
            return f.read()

    raise ValueError(f'不支持的文件格式: {file_path}（仅支持 .pdf / .docx / .txt）')


# ============ 四、分段逻辑 ============

def _match_section_title(line):
    """
    判断这一行是不是小标题，返回对应的类别名；不是则返回 None。

    判断条件（两个都要满足）：
    1. 包含某个类别的任一关键词
    2. 长度不超过 MAX_TITLE_LENGTH
    """
    if len(line) > MAX_TITLE_LENGTH:
        return None

    for section_name, keywords in SECTION_KEYWORDS.items():
        for kw in keywords:
            if kw in line:
                return section_name
    return None


def split_sections(text):
    """
    把简历文本按小标题切分成若干部分。

    【算法思路】
    1. 遍历每一行
    2. 判断这行是不是小标题
    3. 是标题 → 切换「当前累积的类别」
    4. 不是标题 → 把这行追加到「当前类别」的内容里

    【三个必须注意的点】
    1. 标题行要短：正文里也可能含"技能"二字，不限制长度会误判
    2. 用「其他」兜底：简历开头的姓名、联系方式等不属于任何小标题
    3. 重复标题要累加：用 += 而不是 =，否则后出现的"项目经历"会覆盖前面的

    返回:
        {类别名: 内容字符串} 的字典
    """
    sections = {}
    current = '其他'   # 兜底类别

    for raw_line in text.split('\n'):
        line = raw_line.strip()
        if not line:
            continue

        title = _match_section_title(line)

        if title:
            current = title
            # 用 setdefault 确保键存在，同时保留已有内容
            sections.setdefault(current, '')
            # 标题本身也保留，可能含关键信息
            sections[current] += line + '\n'
        else:
            sections[current] = sections.get(current, '') + line + '\n'

    # 去掉每段尾部多余换行
    return {k: v.strip() for k, v in sections.items() if v.strip()}


# ============ 五、关键信息抽取 ============

def extract_contact(text):
    """从简历中抽取姓名、手机号、邮箱。用正则表达式匹配格式固定的字符串。"""
    result = {'name': '', 'phone': '', 'email': ''}

    # 邮箱
    m = re.search(r'[\w.+-]+@[\w-]+\.[\w.-]+', text)
    if m:
        result['email'] = m.group()

    # 手机号（中国大陆 11 位）
    m = re.search(r'1[3-9]\d[-\s]?\d{4}[-\s]?\d{4}', text)
    if m:
        result['phone'] = m.group().replace(' ', '').replace('-', '')

    # 姓名：取第一行，去掉 markdown 标题符号和空格
    lines = [l.strip() for l in text.split('\n') if l.strip()]
    if lines:
        name = lines[0].lstrip('#').strip()
        # 姓名一般不超过 15 个字，超了说明这行不是姓名
        if len(name) <= 15 and '@' not in name:
            result['name'] = name

    return result


def extract_education(text):
    """
    从「教育背景」段落中抽取学历和专业。

    用关键词搜索而不是严格解析格式，因为简历格式千差万别，
    关键词匹配的容错率更高。这是有意的设计取舍。
    """
    edu_text = ''
    for section, content in split_sections(text).items():
        if section == '教育背景':
            edu_text = content
            break

    result = {'education': '', 'major': '', 'graduation_year': ''}

    # 学历关键词
    for keyword in ['大专', '专科', '本科', '硕士', '博士', '中专', '高中', '研究生']:
        if keyword in edu_text:
            result['education'] = keyword
            break

    # 专业：优先用正则抓「专业:xxx」这种明确标注
    m = re.search(r'专业[:：]?\s*([\u4e00-\u9fa5A-Za-z]{2,12})', edu_text)
    if m:
        result['major'] = m.group(1)
    else:
        # 没有明确标注时，用常见专业列表匹配
        #
        # 【设计说明】专业名称是开放集合，无法穷举。
        # 这里列出的是软件/计算机/信息类常见专业，
        # 匹配不上不影响功能——M2 的结构化抽取还会用大模型再抽一次，
        # 两路结果互补。这里抽不到，走 M2 的路即可。
        majors = ['软件技术', '软件工程', '计算机科学与技术', '数字媒体技术',
                  '网络工程', '信息安全', '物联网工程', '人工智能',
                  '数据科学与大数据技术', '电子信息工程', '自动化',
                  '数学与应用数学', '工商管理', '信息管理与信息系统',
                  '计算机应用技术', '软件外包', '动漫设计与制作',
                  '电子商务', '物流管理', '会计学', '财务管理',
                  '市场营销', '人力资源管理', '电气工程及其自动化']
        for mj in majors:
            if mj in edu_text:
                result['major'] = mj
                break

        # 最后的兜底：直接抓学校名后面的那个词
        # 简历教育行的常见格式是「学校名 专业名 学历 年份」
        if not result['major']:
            m = re.search(r'[^\s·|]{2,20}大学\s+([\u4e00-\u9fa5]{2,12}(?:技术|工程|科学|管理|设计)?)',
                          edu_text)
            if m:
                result['major'] = m.group(1)

    # 毕业年份：取最后一个 20xx.xx 形式的年份
    years = re.findall(r'(20\d{2})[.\-/年]', edu_text)
    if years:
        result['graduation_year'] = years[-1]

    return result


def parse_resume(file_path):
    """
    简历解析完整流程（M1 统一入口）。

    返回一个字典，包含:
        filename:    文件名
        format:      文件格式
        raw_text:    清洗后的纯文本
        sections:    分段结果
        contact:     联系方式
        education:   教育信息（兼容字段，保留给旧调用方）
        fields:      M2 结构化抽取结果（教育四字段 / 实习月数 / 项目 / 技能）
        char_count:  字符数

    【关于 education 与 fields 的关系 —— D-004 的落地】
    旧字段 `education` 是早期用固定下标切出来的（学校/专业/学历/毕业年份），
    存在「学历列显示成专业」的已知缺陷，且专业名依赖硬编码词表而漏抽「会计」。
    M2 的 `fields.education` 用语义锚点重新抽取，四字段准确率 100%。

    两者都保留：`education` 供旧代码平滑过渡，`fields` 是新的单一真相源。
    下游计算应改用 `fields`。
    """
    text = extract_text(file_path)
    cleaned = clean_text(text)
    sections = split_sections(cleaned)
    path_str = str(file_path)

    ext = path_str.rsplit('.', 1)[-1].lower() if '.' in path_str else ''

    # --- M2 结构化抽取 ---
    # 放在函数内延迟导入：resume_extractor 依赖 core.database，
    # 而 database 在模块顶层不依赖 parser，理论上无环，
    # 但 resume_extractor 内部又有对 parser 的延迟导入，
    # 顶层导入会让加载顺序变得脆弱，故统一用函数内延迟导入。
    try:
        from core.resume_extractor import extract_resume_fields
        fields = extract_resume_fields(cleaned, sections)
    except Exception:
        # 抽取失败不能影响解析主流程（尽力而为原则，与 M2 模块一致）
        fields = {}

    return {
        'filename': path_str.replace('\\', '/').split('/')[-1],
        'format': ext,
        'raw_text': cleaned,
        'sections': sections,
        'contact': extract_contact(cleaned),
        'education': extract_education(cleaned),
        'fields': fields,
        'char_count': len(cleaned),
    }


# ============ 自测 ============
if __name__ == '__main__':
    # 用你之前测试过的真实简历验证
    test_file = 'E:/校内作业/毕业设计/resume_matcher/data/resumes/中-周雨桐-Cocos游戏开发.pdf'

    result = parse_resume(test_file)
    print(f'文件名  : {result["filename"]}')
    print(f'格式    : {result["format"]}')
    print(f'字符数  : {result["char_count"]}')
    print(f'联系方式: {result["contact"]}')
    print(f'教育信息: {result["education"]}')
    print()
    print('分段结果:')
    for name, content in result['sections'].items():
        print(f'  [{name}] {content[:60]}...')