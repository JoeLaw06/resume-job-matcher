# -*- coding: utf-8 -*-
"""
core/job_data.py —— 岗位数据解析与导入（M3）

职责：
1. 解析 JD 文本文件，自动抽取岗位名、学历要求、技能要求、经验要求
2. 导入 SQLite 数据库
3. 支持从云端同步岗位数据（可选增强）

【为什么用"关键词规则"解析 JD 而不是手写固定字段？】
真实招聘 JD 的格式千差万别，有的分"岗位职责/任职要求"，
有的分"工作内容/岗位要求/能力要求/加分项"。
如果为每种格式写一套解析规则，代码会迅速膨胀且无法覆盖。
本模块采用「先切分章节 → 再按章节关键词抽取字段」的思路，
对格式变化有较好的容忍度。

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

# 薪资正则：12K-20K / 8-15k / 1.5万-2万
_SALARY_PATTERN = re.compile(
    r'(\d+(?:\.\d+)?)\s*(?:k|K|千|万|w|W)\s*[-~至到]\s*(\d+(?:\.\d+)?)\s*(?:k|K|千|万|w|W)'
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
    """
    m = _SALARY_PATTERN.search(text)
    if not m:
        return None, None

    try:
        low = float(m.group(1))
        high = float(m.group(2))
    except ValueError:
        return None, None

    # 单位判断：含「万」则乘 10000，含「w/W」也乘 10000
    unit = m.group(0)
    if '万' in unit or 'w' in unit.lower():
        low *= 10000
        high *= 10000
    else:
        # K/千 → 元
        low *= 1000
        high *= 1000

    return int(low), int(high)


def _detect_education(text):
    """
    检测学历要求，取 JD 中出现的最高学历要求。
    顺序：博士 > 硕士 > 本科 > 大专 > 高中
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
    """检测经验要求。"""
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

    salary_min, salary_max = _detect_salary(content)
    skills = _extract_skills(content)

    return {
        'company': company,
        'position': position,
        'category': _detect_category(position + ' ' + content[:500]),
        'city': _detect_city(content),
        'salary_min': salary_min,
        'salary_max': salary_max,
        'education': _detect_education(content),
        'experience': _detect_experience(content),
        'skills_required': skills,
        'skills_optional': [],
        'description': description,
        'source': '公开招聘信息人工整理',
    }


# ============ 二、导入数据库 ============

def import_jobs_from_dir(jobs_dir, verbose=True):
    """
    从目录批量导入 JD 文件到数据库。

    已存在的岗位（按 position 判断）会跳过，实现幂等。
    返回导入的条数。
    """
    global _SKILL_DICT
    if not _SKILL_DICT:
        _SKILL_DICT = get_skill_dict()

    files = sorted(glob.glob(os.path.join(jobs_dir, '*.txt')))
    if not files:
        return 0

    conn = get_connection()
    cursor = conn.cursor()
    inserted = 0

    for path in files:
        try:
            job = parse_jd_file(path)
        except Exception as e:
            if verbose:
                print(f'  [跳过] {os.path.basename(path)}: {e}')
            continue

        if not job['position']:
            continue

        # 幂等检查
        cursor.execute('SELECT id FROM jobs WHERE position = ?', (job['position'],))
        if cursor.fetchone():
            if verbose:
                print(f'  [已存在] {job["position"]}')
            continue

        cursor.execute('''
            INSERT INTO jobs (company, position, category, city, salary_min, salary_max,
                              education, experience, skills_required, skills_optional,
                              description, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            job['company'], job['position'], job['category'], job['city'],
            job['salary_min'], job['salary_max'], job['education'], job['experience'],
            json.dumps(job['skills_required'], ensure_ascii=False),
            json.dumps(job['skills_optional'], ensure_ascii=False),
            job['description'], job['source'],
        ))
        inserted += 1
        if verbose:
            print(f'  [导入] {job["position"]} | 技能{len(job["skills_required"])}个 | '
                  f'{job["education"]} | {job["category"]}')

    conn.commit()
    conn.close()
    return inserted


def list_jobs(limit=None, category=None, keyword=None):
    """查询岗位列表，供页面调用。"""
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
    rows = [dict(zip(columns, row)) for row in cursor.fetchall()]
    conn.close()
    return rows


def get_job(job_id):
    """按 ID 查询单个岗位。"""
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM jobs WHERE id = ?', (job_id,))
    row = cursor.fetchone()
    if row:
        columns = [d[0] for d in cursor.description]
        result = dict(zip(columns, row))
        # 把 JSON 字符串还原成列表
        for key in ['skills_required', 'skills_optional']:
            try:
                result[key] = json.loads(result[key]) if result[key] else []
            except json.JSONDecodeError:
                result[key] = []
        conn.close()
        return result
    conn.close()
    return None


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

    demo_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            'demo_data', 'jobs')
    print(f'从目录导入: {demo_dir}')
    count = import_jobs_from_dir(demo_dir)
    print(f'\n成功导入 {count} 条岗位')

    print('\n--- 岗位列表 ---')
    for j in list_jobs():
        skills = json.loads(j['skills_required']) if j['skills_required'] else []
        print(f'[{j["category"]}] {j["position"]} | {j["education"]} | '
              f'{j["experience"]} | 技能: {", ".join(skills[:6])}')