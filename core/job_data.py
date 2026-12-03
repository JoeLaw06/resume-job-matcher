# -*- coding: utf-8 -*-
"""
core/job_data.py —— 岗位数据解析与导入（M3）

职责：
1. 解析 JD 文本文件，自动抽取岗位名、学历要求、技能要求、经验要求
2. 导入 SQLite 数据库
3. 支持从云端同步岗位数据（可选增强）

【本模块的层次定位 —— 它是 JD 解析的基础层】
job_analyzer.py 在本模块之上做「岗位画像」（技能集合、业务关键词）。
因此「切章节」「读标题区」「抽学历/经验」这些**文本级**动作必须只在本模块实现一次，
job_analyzer 直接 import 复用，不另写一份。
理由同 D-027/D-028：两份实现必然漂移，改了一处忘了另一处，
答辩时就会出现「岗位库页写大专、匹配页按本科判」的自相矛盾。

【数据来源说明（答辩时会被问到）】
本项目岗位数据来源于公开招聘渠道及合作企业岗位信息，
经人工整理与结构化处理后形成，明确标注来源。
不使用爬虫批量采集，原因有二：
1. 规避反爬对抗带来的工期风险（31 天工期下不可接受）
2. 避免数据来源的合规性争议
"""

import os
import re
import json
import glob
import sys

# 允许直接以 `python core/job_data.py` 方式运行
# （此时 Python 会把 core/ 目录加入 sys.path，找不到顶层的 core 包）
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.database import get_connection, get_skill_dict


# ============ 一、JD 文本解析 ============

# 技能词典（从 skill_dict 表加载），用于把 JD 中的技能描述归一化
_SKILL_DICT = {}

# JD 常见章节标题。按出现顺序切分文本。
# 【为什么切章节再抽字段】
# 真实 JD 格式千差万别（有的分"岗位职责/任职要求"，有的分"工作内容/岗位要求"），
# 为每种格式写一套规则会让代码迅速膨胀且无法覆盖。
# 采用「关键词切分 + 章节内抽取」，对格式变化容忍度高。
_SECTION_PATTERNS = [
    ('duty', ['岗位职责', '工作内容', '岗位描述', '职位描述', '工作职责', '主要职责']),
    ('requirement', ['任职要求', '岗位要求', '任职资格', '应聘条件', '能力要求', '任职条件']),
    ('bonus', ['加分项', '优先条件', '加分条件', '优先录用', '具备以下条件优先']),
]


def split_sections(text):
    """
    把 JD 文本切分成职责 / 要求 / 加分项三段。

    思路：找到各章节标题首次出现的位置，按位置切片。
    没找到的章节返回空字符串。

    【为什么放在本模块】
    job_analyzer.py 也要切章节，但它是对本模块的复用方。
    切分规则只此一份，改动时不会出现两处不一致（D-027/D-028 的教训）。
    """
    positions = {}   # {类型: 起始位置}

    for kind, keywords in _SECTION_PATTERNS:
        best = None
        for kw in keywords:
            idx = text.find(kw)
            if idx != -1 and (best is None or idx < best):
                best = idx
        if best is not None:
            positions[kind] = best

    if not positions:
        # 没有识别出任何章节标题：整篇当作任职要求处理
        return {'duty': '', 'requirement': text, 'bonus': ''}

    # 按位置排序，依次切片
    ordered = sorted(positions.items(), key=lambda x: x[1])
    result = {'duty': '', 'requirement': '', 'bonus': ''}

    for i, (kind, start) in enumerate(ordered):
        if i + 1 < len(ordered):
            end = ordered[i + 1][1]
        else:
            end = len(text)
        result[kind] = text[start:end]

    return result


def parse_header(content):
    """
    解析 JD 标题区的结构化字段（学历 / 经验 / 薪资 / 城市）。

    【为什么标题区优先 —— D-014】
    招聘截图的「学历：」「经验：」写在标题区，那才是企业给出的硬性标注；
    而任职要求正文里常写"统招本科及以上"这类行业通用描述。
    例：「高级运维开发（游戏）」标题写"大专"、正文写"统招本科及以上"，
    以前只读正文会把它判成本科，误伤大专学历的求职者。

    返回字典，取不到的键不出现。
    """
    header = {}
    for key in ['学历', '经验', '薪资', '城市']:
        m = re.search(rf'^{key}[:：]\s*(.+)$', content, flags=re.M)
        if m:
            header[key] = m.group(1).strip()
    return header


# 中文岗位类别关键词 → 类别名
# 注意：判定顺序即优先级，越靠前优先级越高。
# 原因：分类关键词之间存在包含关系（如"前端"含"端"字、
# "客户端开发"含"客户端"），必须把更具体的规则放在前面。
_CATEGORY_RULES = [
    (['RPA', '机器人流程自动化', '影刀', 'uibot'], 'RPA'),
    (['游戏', '客户端开发', 'Unity', 'UE4', 'Cocos', 'Unity3D'], '游戏'),
    (['数据分析师', '数据分析', '数据运营', '商业分析', '数据策略', '数据仓库'], '数据'),
    (['算法', '机器学习', '推荐算法', '自然语言处理', 'NLP'], '算法'),
    (['测试', '质量保障', '测试开发', 'QA'], '测试'),
    (['运维', 'SRE', '系统管理员', '技术支持工程师'], '运维'),
    (['前端开发', '前端工程师', 'Web前端', '网页开发', 'H5开发', '小程序开发'], '前端'),
    (['后端开发', '后端工程师', '服务端开发', 'Java开发', 'Python开发', 'Go开发'], '后端'),
    (['产品经理', '产品设计', '产品运营'], '产品'),
    (['UI设计', '交互设计', '视觉设计', '美术设计'], '设计'),
    (['UI', '设计', '美术'], '设计'),
]

# 城市关键词 → 城市名
_CITY_RULES = [
    '广州', '深圳', '珠海', '佛山', '东莞', '中山', '惠州', '汕头', '湛江',
    '北京', '上海', '天津', '重庆', '杭州', '南京', '苏州', '成都', '武汉',
    '西安', '长沙', '郑州', '青岛', '厦门', '福州', '济南', '合肥', '昆明',
]

# 薪资正则：14-20K / 12K-20K / 1.5万-2万 / 8-15k
#
# 【为什么单位是可选的】
# 原正则要求区间两侧都带单位（`8K-15K`），
# 但本项目 JD 标题区的实际写法是 `14-20K`（单位只写在右端），
# 导致所有岗位的薪资都解析失败、库里全是 NULL。
# 标题区格式以真实数据为准：薪资 → 城市 → 经验 → 学历，四行连排，
# 招聘截图原样导入，单位只出现一次。
_SALARY_PATTERN = re.compile(
    r'(\d+(?:\.\d+)?)\s*(?:k|K|千|万|w|W)?\s*[-~至到]\s*(\d+(?:\.\d+)?)\s*(?:k|K|千|万|w|W)'
)


def _detect_category(text):
    """根据岗位名称和描述判断岗位类别。"""
    for keywords, category in _CATEGORY_RULES:
        for kw in keywords:
            if kw in text:
                return category
    return '其他'


def _detect_city(text):
    """检测城市。找不到返回空字符串。"""
    for city in _CITY_RULES:
        if city in text:
            return city
    return ''


def _detect_salary(text):
    """
    检测薪资区间，统一换算为「元/月」。
    返回 (下限, 上限)，检测不到返回 (None, None)。

    【单位判定】
    优先看区间右侧的单位（真实 JD 写法是 "14-20K"，单位在右端），
    右侧没有再看左侧（兼容 "8K-15K" 的写法）。
    两侧都没有单位时按「K」处理。
    """
    m = _SALARY_PATTERN.search(text)
    if not m:
        return None, None

    try:
        low = float(m.group(1))
        high = float(m.group(2))
    except ValueError:
        return None, None

    # 单位判断：取实际出现的单位字符
    unit_text = m.group(0)
    if '万' in unit_text or 'w' in unit_text.lower():
        low *= 10000
        high *= 10000
    else:
        # K/千 → 元
        low *= 1000
        high *= 1000

    return int(low), int(high)


def _detect_education(text):
    """
    从自由文本中检测学历要求，取文本中出现的最高学历。
    顺序：博士 > 硕士 > 本科 > 大专 > 高中

    【注意：这是"兜底"口径，不是最终口径】
    单独调用它会把任职要求正文里的行业通用描述当成企业要求。
    最终学历必须走 resolve_education()，由标题区优先。
    """
    if '博士' in text:
        return '博士'
    if '硕士' in text or '研究生' in text:
        return '硕士'
    if '本科' in text or '学士' in text or '统招本科' in text:
        return '本科'
    if any(k in text for k in ['大专', '专科', '高职']):
        return '大专'
    if any(k in text for k in ['高中', '中专', '中职']):
        return '高中'
    return '不限'


def _detect_experience(text):
    """
    从自由文本中检测经验要求。

    【注意：这是"兜底"口径，不是最终口径】
    单独调用它会漏掉「1-3年」这类区间表述（只认"N年以上"）。
    最终经验必须走 resolve_experience()，由标题区优先。
    """
    if '经验' in text or '年以上' in text:
        years = re.findall(r'(\d+)\s*年以上', text)
        if years:
            max_y = max(int(y) for y in years)
            if max_y >= 3:
                return f'{max_y}年以上'
            if max_y == 2:
                return '2-3年'
            if max_y == 1:
                return '1-2年'
        if '应届' in text or '优秀应届' in text or '应届毕业生' in text:
            return '应届'
    if '应届' in text or '毕业生' in text:
        return '应届'
    return '不限'


def normalize_experience(text):
    """
    把经验表述归一化为标准写法。

    支持："1年以内" / "1-3年" / "3-5年" / "5-10年" / "3年以上" / "应届" / "不限"。

    【为什么要归一化】
    标题区写「1-3年」、正文写「三年以上」、写「1年以内」，
    在 matcher._check_experience() 里对应的是完全不同的三档门槛
    （初级档 / 社招档 / 入门档），表述不统一就会判错档。
    归一化后，判档只认一种字符串。
    """
    if not text:
        return ''
    t = text.strip()
    if '不限' in t:
        return '不限'
    if '应届' in t or '毕业生' in t:
        return '应届'
    # 匹配「N-M年」
    m = re.search(r'(\d+)\s*-\s*(\d+)\s*年', t)
    if m:
        lo, hi = int(m.group(1)), int(m.group(2))
        if hi <= 1:
            return '1年以内'
        return f'{lo}-{hi}年'
    # 匹配「N年以内」
    m = re.search(r'(\d+)\s*年\s*以内', t)
    if m:
        return '1年以内' if int(m.group(1)) <= 1 else f'{m.group(1)}年以内'
    # 匹配「N年以上」
    m = re.search(r'(\d+)\s*年\s*以上', t)
    if m:
        return f'{int(m.group(1))}年以上'
    return t


def resolve_education(content, header=None, requirement_text=''):
    """
    判定岗位学历要求 —— 标题区优先（D-014 的唯一实现）。

    规则：
      1. 标题区写了学历 → 以标题区为准
         （标题区写"不限"时视为无学历约束）
      2. 标题区没写 → 用任职要求正文兜底

    【为什么必须标题区优先】
    「高级运维开发（游戏）」标题区写"学历：大专"，
    但任职要求正文写"统招本科及以上学历"——那是行业通用描述，
    不是这家企业的实际门槛。只读正文会把它判成本科，
    误伤所有大专学历的求职者，也让岗位库页显示与实际不符。
    """
    if header is None:
        header = parse_header(content)

    if header.get('学历'):
        if '不限' in header['学历']:
            return '不限'
        edu = _detect_education(header['学历'])
        if edu and edu != '不限':
            return edu

    return _detect_education(requirement_text or content)


def resolve_experience(content, header=None, requirement_text=''):
    """
    判定岗位经验要求 —— 标题区优先（D-014 的唯一实现）。

    规则：
      1. 标题区写了经验 → 以标题区为准（即使写的是"不限"）
      2. 标题区没写 → 用任职要求正文兜底

    【与学历的差别】
    学历标题区写"不限"要转成"不限"（无约束）；
    经验标题区写"不限"同样是企业的真实表态（就是不看经验），
    两者都保持"不限"，由 matcher 的入门档逻辑处理。
    """
    if header is None:
        header = parse_header(content)

    if header.get('经验'):
        return normalize_experience(header['经验'])

    return _detect_experience(requirement_text or content)


def _extract_skills(text):
    """
    从 JD 文本中抽取技能，并归一化到规范名。

    归一化逻辑：
    对技能词典里每个规范名及其全部别名，在 JD 文本中做大小写不敏感的搜索，
    命中则记录规范名。这样「Scrapy 爬虫」会被归一为「数据采集」。

    【关键坑：不能用简单的子串包含】
    早期版本用 `alias.lower() in lowered` 判断，结果出现两类严重误判：
      1. 别名 "c" 命中了 "c++"、"c#"，导致 C++ 岗位被识别出「C语言」
      2. 别名 "go" 命中了 "django"、"goal"，导致不相关岗位被识别出「Go」
    修正方案：短别名（长度 <= 2）必须用「词边界」匹配，
    即前后不能紧邻字母或数字。
    """
    if not _SKILL_DICT:
        return []

    lowered = text.lower()
    found = set()

    for canonical, aliases in _SKILL_DICT.items():
        candidates = [canonical] + list(aliases)
        for alias in candidates:
            if not alias:
                continue
            alias_lower = alias.lower()

            if len(alias_lower) <= 2:
                # 短别名必须做词边界匹配，防止 "c" 匹配到 "c++"、"go" 匹配到 "django"
                if re.search(r'(?<![a-z0-9])' + re.escape(alias_lower) + r'(?![a-z0-9+#])',
                             lowered):
                    found.add(canonical)
                    break
            else:
                if alias_lower in lowered:
                    found.add(canonical)
                    break

    return sorted(found)


def parse_jd_file(file_path):
    """
    解析单个 JD 文件，返回结构化岗位字典。

    返回字段与 jobs 表一一对应。
    """
    with open(file_path, 'r', encoding='utf-8') as f:
        content = f.read()

    # 岗位名称：优先取"岗位名称："后面的内容
    position = ''
    m = re.search(r'岗位名称[:：]\s*(.+)', content)
    if m:
        position = m.group(1).strip()
    else:
        # 退而求其次：取第一行非空内容
        for line in content.split('\n'):
            line = line.strip()
            if line:
                position = line
                break

    # 公司名：JD 文本里通常没有，留空或用文件名
    company = ''

    # 描述内容：去掉第一行的岗位名称（避免重复）
    description = content
    if position and description.startswith(position):
        description = description[len(position):].strip()

    # 标题区（学历/经验/薪资/城市）与章节切分
    # 【为什么学历/经验要走 resolve_* 而不是 _detect_*】
    # D-014 定的口径是「标题区优先」。_detect_education 读全文取最高学历，
    # 会把任职要求正文里的"统招本科及以上"当成企业门槛，
    # 把标题区写"大专"的岗位误判成本科。
    header = parse_header(content)
    sections = split_sections(content)
    requirement = sections.get('requirement', '')

    salary_min, salary_max = _salary_from_header(header, content)
    skills = _extract_skills(content)

    return {
        'company': company,
        'position': position,
        'category': _detect_category(position + ' ' + content[:500]),
        'city': header.get('城市') or _detect_city(content),
        'salary_min': salary_min,
        'salary_max': salary_max,
        'education': resolve_education(content, header, requirement),
        'experience': resolve_experience(content, header, requirement),
        'skills_required': skills,
        'skills_optional': [],
        'description': description,
        'source': '公开招聘信息人工整理',
        # 源文件名：岗位名 ≠ 文件名（见下方注释），下游按岗位名拼路径会找不到文件
        'jd_file': os.path.basename(file_path),
    }


def _salary_from_header(header, content):
    """
    解析薪资区间，返回 (下限, 上限)，单位「元/月」。

    标题区优先；标题区没有则回退到全文正则。
    换算逻辑复用 _detect_salary（唯一一份）。
    """
    if header.get('薪资'):
        # 标题区格式固定为 "14-23K·13薪" / "7-9K"
        low, high = _detect_salary(header['薪资'])
        if low is not None:
            return low, high
    return _detect_salary(content)


# ============ 二、导入数据库 ============

def ensure_skill_dict():
    """
    确保技能词典缓存已加载，返回 {规范名: [同义词]}。

    【为什么要有这个函数】
    _extract_skills 依赖模块级缓存 _SKILL_DICT，
    缓存没初始化时它会**静默返回空列表**（不是报错）。
    实测踩过这个坑：做 JD 识别保真度测试时忘了初始化，
    「技能一致率 15/15」看起来完美，其实两边都是空数组 —— 结论完全无效。
    凡是会用 _extract_skills 的地方，都先调这个函数。
    """
    global _SKILL_DICT
    if not _SKILL_DICT:
        _SKILL_DICT = get_skill_dict()
    return _SKILL_DICT


def import_jobs_from_dir(jobs_dir, verbose=True, update_existing=True):
    """
    从目录批量导入 JD 文件到数据库。

    幂等策略：按 position 判断岗位是否已存在。
      · 不存在 → INSERT
      · 已存在且 update_existing=True → UPDATE（把源文件的新解析结果覆盖回库）
      · 已存在且 update_existing=False → 跳过

    【为什么要支持 UPDATE 而不是一律跳过】
    解析口径修正过（如学历改走标题区，见 D-014）之后，
    库里已有的记录会变成旧口径的产物。此时若仍然"已存在就跳过"，
    改了代码也重导不出正确数据，只能手工改库。
    让「重新导入」= 「以源文件为准刷新」，重跑一次即可对齐。

    返回 (新增条数, 更新条数)。
    """
    ensure_skill_dict()

    files = sorted(glob.glob(os.path.join(jobs_dir, '*.txt')))
    if not files:
        return 0, 0

    conn = get_connection()
    cursor = conn.cursor()
    inserted = 0
    updated = 0

    for path in files:
        try:
            job = parse_jd_file(path)
        except Exception as e:
            if verbose:
                print(f'  [跳过] {os.path.basename(path)}: {e}')
            continue

        if not job['position']:
            continue

        skills_required = json.dumps(job['skills_required'], ensure_ascii=False)
        skills_optional = json.dumps(job['skills_optional'], ensure_ascii=False)

        # 幂等检查
        cursor.execute('SELECT id FROM jobs WHERE position = ?', (job['position'],))
        existing = cursor.fetchone()
        if existing:
            if not update_existing:
                if verbose:
                    print(f'  [已存在] {job["position"]}')
                continue
            cursor.execute('''
                UPDATE jobs SET company = ?, category = ?, city = ?,
                    salary_min = ?, salary_max = ?, education = ?, experience = ?,
                    skills_required = ?, skills_optional = ?, description = ?,
                    source = ?, jd_file = ?
                WHERE id = ?
            ''', (
                job['company'], job['category'], job['city'],
                job['salary_min'], job['salary_max'], job['education'],
                job['experience'], skills_required, skills_optional,
                job['description'], job['source'], job['jd_file'],
                existing[0],
            ))
            updated += 1
            if verbose:
                print(f'  [更新] {job["position"]} | 技能{len(job["skills_required"])}个 | '
                      f'{job["education"]} | {job["category"]}')
            continue

        cursor.execute('''
            INSERT INTO jobs (company, position, category, city, salary_min, salary_max,
                              education, experience, skills_required, skills_optional,
                              description, source, jd_file)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            job['company'], job['position'], job['category'], job['city'],
            job['salary_min'], job['salary_max'], job['education'], job['experience'],
            skills_required, skills_optional,
            job['description'], job['source'], job['jd_file'],
        ))
        inserted += 1
        if verbose:
            print(f'  [导入] {job["position"]} | 技能{len(job["skills_required"])}个 | '
                  f'{job["education"]} | {job["category"]}')

    conn.commit()
    conn.close()
    return inserted, updated


def _decode_skill_fields(row):
    """
    把岗位行里的技能 JSON 字段还原成列表。

    【为什么要统一还原】
    数据库里 skills_required / skills_optional 存的是 JSON 字符串，
    get_job() 一直会还原成列表，但 list_jobs() 之前没有。
    同一个字段在两个接口里类型不同，页面模板按列表遍历就会静默渲染成空——
    这类"接口类型不一致"的问题最难查，模板不报错，只是内容不见了。
    统一在这里还原，调用方拿到的永远是列表。
    """
    for key in ['skills_required', 'skills_optional']:
        val = row.get(key)
        if isinstance(val, str):
            try:
                row[key] = json.loads(val) if val else []
            except json.JSONDecodeError:
                row[key] = []
        elif val is None:
            row[key] = []
    return row


def list_jobs(limit=None, category=None, keyword=None):
    """查询岗位列表，供页面调用。技能字段已还原为列表。"""
    conn = get_connection()
    cursor = conn.cursor()

    sql = 'SELECT * FROM jobs WHERE 1=1'
    params = []
    if category:
        sql += ' AND category = ?'
        params.append(category)
    if keyword:
        sql += ' AND (position LIKE ? OR description LIKE ? OR company LIKE ?)'
        like = f'%{keyword}%'
        params.extend([like, like, like])
    sql += ' ORDER BY id'
    if limit:
        sql += f' LIMIT {int(limit)}'

    cursor.execute(sql, params)
    columns = [d[0] for d in cursor.description]
    rows = [_decode_skill_fields(dict(zip(columns, row)))
            for row in cursor.fetchall()]
    conn.close()
    return rows


def get_job(job_id):
    """按 ID 查询单个岗位。技能字段已还原为列表。"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM jobs WHERE id = ?', (job_id,))
    row = cursor.fetchone()
    if row:
        columns = [d[0] for d in cursor.description]
        result = _decode_skill_fields(dict(zip(columns, row)))
        conn.close()
        return result
    conn.close()
    return None


def delete_job(job_id, remove_file=False):
    """
    删除一个岗位（D-066）。

    返回 (是否成功, 说明文字)。

    【为什么要先删 match_records 而不是直接 DELETE FROM jobs】
    match_records 有外键指向 jobs(id)，但 SQLite 默认**不开外键强制**
    （PRAGMA foreign_keys 默认 OFF，本项目也没显式打开）。
    所以直接 DELETE FROM jobs 不会报错，只会留下一批指向已删除岗位的
    孤儿记录 —— 而这些记录在报告页是会被读出来展示的
    （match_records 是「演示可追溯」的数据源），届时会显示岗位名缺失。
    所以这里显式先删关联记录，再删岗位本体。

    【remove_file】
    True 时连带删除该岗位的源 JD 文本。用户自己通过识别添加的岗位
    源文件在 %LOCALAPPDATA%\\ResumeJobMatcher\\user_jobs\\，
    删库不删文件会留下垃圾文件；但 jobs/ 下随包的答辩素材不能删，
    所以由调用方决定（UI 上用户删的只可能是自己添加的）。
    """
    job = get_job(job_id)
    if not job:
        return False, '岗位不存在或已被删除'

    conn = get_connection()
    cursor = conn.cursor()
    # 先清关联的匹配记录
    cursor.execute('DELETE FROM match_records WHERE job_id = ?', (job_id,))
    removed_records = cursor.rowcount
    cursor.execute('DELETE FROM jobs WHERE id = ?', (job_id,))
    conn.commit()
    conn.close()

    file_msg = ''
    if remove_file:
        import config as _config
        # 只允许删 user_jobs/ 下的文件，防止误删随包的答辩素材
        user_dir = get_user_jobs_dir()
        jd_file = job.get('jd_file') or ''
        if jd_file:
            safe = os.path.basename(jd_file)
            path = os.path.join(user_dir, safe)
            try:
                if os.path.abspath(os.path.dirname(path)) == \
                        os.path.abspath(user_dir) and os.path.exists(path):
                    os.remove(path)
                    file_msg = f'，源文件 {safe} 已删除'
            except OSError:
                file_msg = '，源文件删除失败（可手动清理）'

    return True, f'已删除岗位「{job["position"]}」' \
                 f'（同时清理 {removed_records} 条关联匹配记录{file_msg}）'


def get_user_jobs_dir():
    """
    用户自建岗位的源文件目录（%LOCALAPPDATA%\\ResumeJobMatcher\\user_jobs）。

    【为什么要 makedirs(exist_ok=True)】
    干净机上这个目录（连同 %LOCALAPPDATA%\\ResumeJobMatcher 本身）
    事先并不存在。不建就会 FileNotFoundError。
    exist_ok=True 是为了二次调用不报错。

    【失败时怎么办】
    makedirs 也可能失败（磁盘满、权限被改、被杀毒软件锁）。
    这里不吞异常 —— 让调用方拿到真实原因去给出可操作的中文提示，
    静默 fallback 到别处反而会让人找不到文件。
    """
    import config as _config
    path = os.path.join(_config.WRITABLE_DIR, 'user_jobs')
    os.makedirs(path, exist_ok=True)
    return path


def get_job_categories():
    """获取所有岗位类别及数量，用于筛选下拉框。"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT category, COUNT(*) FROM jobs GROUP BY category ORDER BY COUNT(*) DESC')
    result = cursor.fetchall()
    conn.close()
    return result


if __name__ == '__main__':
    import warnings
    warnings.filterwarnings('ignore')

    # 【数据源统一到 jobs/】
    # 以前默认导入 demo_data/jobs/（只有 7 份），
    # 而实际使用的岗位数据在 jobs/（15 个 txt，去重后 14 个岗位）。
    # 两个目录并存导致「库里到底有几条岗位」这个问题反复出现。
    # demo_data/ 保留为初始快照归档，导入一律以 jobs/ 为准。
    base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    jobs_dir = os.path.join(base_dir, 'resources', 'jobs')
    print(f'从目录导入: {jobs_dir}')
    inserted, updated = import_jobs_from_dir(jobs_dir)
    print(f'\n导入完成：新增 {inserted} 条，更新 {updated} 条')

    print('\n--- 岗位列表 ---')
    for j in list_jobs():
        # list_jobs 已把技能字段还原成列表，直接取用
        skills = j['skills_required'] or []
        print(f'[{j["category"]}] {j["position"]} | {j["education"]} | '
              f'{j["experience"]} | 技能: {", ".join(skills[:6])}')