# -*- coding: utf-8 -*-
"""
tools/gen_resumes_from_jd.py —— 从岗位 JD 反向生成演示简历

【核心思想】
这份脚本的输入是「岗位 JD 文本」，输出是「匹配度不同的简历」。

关键在于：简历内容不是随手编的，而是**从 JD 的要求反推出来的**。
每一个技能描述词、每一条项目描述、每一个学历层次，都能追溯到 JD 的原文。

【匹配度的四维构造】
对同一个岗位，生成三档简历时按以下规则递减：

  ┌─────────────┬──────────────────┬──────────────────┬──────────────┐
  │  维度       │  高匹配          │  中匹配          │  低匹配      │
  ├─────────────┼──────────────────┼──────────────────┼──────────────┤
  │ 技能覆盖率   │ 命中 ≥85% 核心  │ 命中 45%-70%     │ 命中 ≤20%   │
  │ 技能措辞     │ 熟练掌握/精通     │ 熟悉/了解/掌握基础│ 了解/接触过  │
  │ 项目数量     │ 3 个岗位强相关    │ 2 个相关但简单   │ 1 个无关项目  │
  │ 量化指标     │ 有（降低40%等）   │ 无               │ 无          │
  │ 实习经历     │ 有               │ 无               │ 无          │
  │ 获奖情况     │ 有               │ 无               │ 无          │
  │ 学历         │ 达到或超过门槛    │ 接近门槛         │ 未达门槛     │
  │ 业务关键词   │ 岗位职责逐条对应  │ 部分对应         │ 基本不对应   │
  └─────────────┴──────────────────┴──────────────────┴──────────────┘

【学历门槛的处理】
岗位要求「本科」时：
  高匹配 → 本科        中匹配 → 专科        低匹配 → 专科
岗位要求「大专」时：
  高匹配 → 大专        中匹配 → 大专        低匹配 → 大专
  （此时三档靠技能与经历区分，不靠学历）

【使用方式】
  python tools/gen_resumes_from_jd.py                # 生成全部
  python tools/gen_resumes_from_jd.py --count 2      # 每档生成 2 份（用于试跑）
  python tools/gen_resumes_from_jd.py --jobs 岗位名   # 只处理指定岗位
"""

import os
import sys
import json
import random

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

from tools.resume_renderer import register_fonts, write_pdf, write_md
from core.job_analyzer import analyze_jd_file

JOBS_DIR = os.path.join(BASE_DIR, 'resources', 'jobs')
OUT_DIR = os.path.join(BASE_DIR, 'resources', 'resumes')
OUT_MANIFEST = os.path.join(BASE_DIR, 'tools', 'resumes_manifest.json')


# ============================================================
# 一、词库：用于生成自然中文描述
# ============================================================

# 技能 → 不同熟练度下的措辞
SKILL_VERB = {
    '高': ['熟练掌握', '精通', '熟练使用', '深入理解'],
    '中': ['熟悉', '了解', '掌握基础', '能够使用'],
    '低': ['了解', '接触过', '正在学习', '有基本概念'],
}

# 岗位类别 → 领域名词（用于项目描述）
DOMAIN_WORDS = {
    '后端': ('服务端', '接口服务', '业务中台'),
    '前端': ('前端页面', '交互界面', '可视化页面'),
    '测试': ('测试用例', '自动化测试', '质量保障'),
    '数据': ('数据看板', '分析模型', '指标体系'),
    '运维': ('部署环境', '监控告警', '运维流程'),
    '游戏': ('游戏客户端', '玩法逻辑', '关卡系统'),
    'RPA': ('自动化流程', '机器人流程', '办公自动化'),
    '算法': ('推荐模型', '算法工程', '特征工程'),
    '产品': ('需求文档', '产品方案', '迭代规划'),
    '设计': ('视觉稿', '交互原型', '设计规范'),
    '其他': ('业务系统', '日常任务', '工作流程'),
}

# 岗位类别 → 专属的补充技能句
# 【为什么要按类别定制】
# 早期版本用同一句「熟练使用 Excel、Git 进行日常协作与版本管理」，
# 这句话对任何岗位都成立，等于没有体现岗位差异。
# 现在每类岗位有自己的补充技能，内容才能真实反映岗位要求。
DOMAIN_EXTRA_SKILLS = {
    '后端': '熟悉 RESTful 接口设计与数据库事务处理，注重代码分层与接口文档规范',
    '前端': '熟悉组件化开发与响应式布局，能够处理常见浏览器兼容问题',
    '测试': '熟悉测试用例设计与缺陷跟踪流程，接触过接口自动化测试与日志分析',
    '数据': '能够从数据中定位问题并输出可执行的改进建议，熟悉数据口径与指标定义',
    '运维': '熟悉服务器环境配置与发布流程，能够独立完成部署、监控与故障定位',
    '游戏': '关注性能表现与用户体验，对内存占用与帧率优化有实际认知',
    'RPA': '能够独立完成需求拆解、流程建模与机器人上线部署，编写操作手册与规范文档',
    '算法': '具备特征工程与模型评估实践经验，关注算法在业务场景中的落地效果',
    '产品': '能够完成需求梳理与原型设计，习惯用数据验证产品决策',
    '设计': '能够输出完整设计稿与交互说明，关注视觉还原与组件规范',
    '其他': '具备良好的文档与沟通习惯，能够独立推进日常任务的落地',
}

# 学历表述（按要求层次）
# 校名用虚构但完整的名称，避免出现"XX"占位符显得粗糙
EDU_BY_LEVEL = {
    '博士': ['华南理工大学  计算机科学与技术  博士  2022.09 - 2026.06'],
    '硕士': ['暨南大学  软件工程  硕士  2022.09 - 2026.06'],
    '本科': ['华南理工大学  计算机科学与技术  本科  2022.09 - 2026.06',
             '广东工业大学  软件工程  本科  2022.09 - 2026.06',
             '仲恺农业工程学院  数字媒体技术  本科  2022.09 - 2026.06'],
    '大专': ['广州工程职业技术学院  软件技术  大专  2023.09 - 2026.06',
             '广东轻工职业技术学院  电子商务  大专  2023.09 - 2026.06',
             '广东交通职业技术学院  会计  大专  2023.09 - 2026.06'],
    '不限': ['广州工程职业技术学院  软件技术  大专  2023.09 - 2026.06'],
}

# 常见姓氏与名字（生成虚构人名用）
SURNAMES = ['王', '李', '张', '刘', '陈', '杨', '黄', '周', '吴', '徐',
            '孙', '胡', '朱', '高', '林', '何', '郭', '马', '罗', '梁']
GIVEN = ['嘉伟', '子墨', '思远', '文博', '雨桐', '若曦', '一鸣', '亦寒',
         '梓涵', '浩然', '诗琪', '博文', '晨曦', '锦程', '世杰', '天翊']


# ============================================================
# 二、匹配度计算：把简历内容与 JD 做比对，得出可验证的分数
# ============================================================

def compute_match(rec, profile):
    """
    计算一份简历与目标岗位的匹配度。

    返回各维度得分，用于生成说明文档和验证匹配度是否真的由内容体现。
    这是"匹配度不靠标注"的证据——分数是从内容算出来的。
    """
    # 1) 技能覆盖率：简历技能命中岗位核心技能的比例
    #
    # 【重要修正：命中数少时不能只看比例】
    # 早期版本只算 len(hit)/len(core)。问题在于某些岗位核心技能很少
    # （例如「飞书RPA开发助理」的核心技能只有 Python 一项），
    # 命中 1 个就是 100%，导致低匹配档得分虚高、与高档无法区分。
    #
    # 修正：引入「绝对命中数」因子。
    #   命中数量本身也是能力信号——只掌握 1 项技能不可能完全胜任该岗位。
    #   factor = min(1, 命中数 / 3)，即命中 3 项以上才拿满系数。
    core = set(profile.get('effective_core') or profile['core_skills'] or ['Python'])
    resume_skills_text = ' '.join(rec['skills'])
    resume_proj_text = ' '.join(d for _, d in rec['projects'])
    resume_all = resume_skills_text + ' ' + resume_proj_text

    if core:
        hit = {s for s in core if s in resume_all}
        ratio = len(hit) / len(core)
        # 绝对命中数因子：掌握技能数量少，说明覆盖面窄
        amount_factor = min(1.0, len(hit) / 3)
        skill_ratio = ratio * amount_factor
    else:
        hit = set()
        skill_ratio = 0

    # 2) 经历深度
    depth = 0
    depth += min(len(rec['projects']), 3) / 3 * 0.5
    depth += 0.2 if rec.get('internship') else 0
    depth += 0.15 if rec.get('awards') else 0
    depth += 0.15 if any('降低' in d or '提升' in d or '覆盖' in d
                         for _, d in rec['projects']) else 0

    # 3) 学历符合度
    edu_req = profile['education']
    edu_order = {'不限': 0, '高中': 1, '大专': 2, '本科': 3, '硕士': 4, '博士': 5}
    resume_edu = 2 if '大专' in rec['education'] else (
        3 if '本科' in rec['education'] else (4 if '硕士' in rec['education'] else 1))
    req_level = edu_order.get(edu_req, 0)
    if req_level == 0:
        edu_score = 1.0
    elif resume_edu >= req_level:
        edu_score = 1.0
    elif resume_edu == req_level - 1:
        edu_score = 0.5
    else:
        edu_score = 0.0

    # 4) 关键词贴合度：JD 职责里的业务关键词在简历中出现的比例
    kw = [w for w in profile.get('duty_keywords', []) if len(w) >= 2]
    if kw:
        resume_text = ' '.join(rec['skills']) + ' ' + ' '.join(
            d for _, d in rec['projects']) + ' ' + rec.get('self', '')
        kw_hit = sum(1 for w in kw if w in resume_text)
        kw_ratio = kw_hit / len(kw)
    else:
        kw_ratio = skill_ratio

    # 综合得分
    total = skill_ratio * 0.45 + depth * 0.25 + edu_score * 0.15 + kw_ratio * 0.15

    return {
        'skill_ratio': round(skill_ratio, 3),
        'skill_hit': sorted(hit),
        'depth': round(depth, 3),
        'edu_score': edu_score,
        'kw_ratio': round(kw_ratio, 3),
        'total': round(total * 100, 1),
    }


# ============================================================
# 三、简历内容生成
# ============================================================

def _pick(rng, seq):
    return rng.choice(seq)


def make_high(rec_base, profile, rng, name, identity, variant=0):
    """
    生成高匹配简历：技能全覆盖 + 深度经历 + 实习 + 获奖。

    内容与岗位强绑定：
      - 技能句直接用岗位的核心技术名
      - 补充技能句按岗位类别定制（DOMAIN_EXTRA_SKILLS）
      - 项目描述用岗位领域名词，直接对应岗位职责
    """
    core = profile.get('effective_core') or profile['core_skills'] or ['Python']
    domain = DOMAIN_WORDS.get(profile['category'], DOMAIN_WORDS['其他'])
    extra_skill = DOMAIN_EXTRA_SKILLS.get(profile['category'], DOMAIN_EXTRA_SKILLS['其他'])

    skills = []
    # variant 让同一档位的多份简历在措辞与技能排序上有差异，
    # 避免生成 4 份内容雷同的简历
    core_rotated = core[variant % len(core):] + core[:variant % len(core)]
    # 【按比例取技能】核心技能多时（如大数据架构 13 项），
    # 固定取 4 项会导致「中档命中数反而比高档多」的倒挂。
    # 改为：高���取 min(8, 全部)，中档取约一半，低档取 0-1 项。
    high_count = max(4, min(8, len(core_rotated)))
    for s in core_rotated[:high_count]:
        skills.append(f'{_pick(rng, SKILL_VERB["高"])}{s}，能独立承担相关模块的设计与实现')
    skills.append(extra_skill)
    skills.append('熟练使用 Excel 与 Git 进行日常协作、版本管理与数据核对')

    edu_req = profile['education']
    # 高档学历应达到或略超岗位要求；
    # 岗位要求大专时给大专，要求本科时给本科，不限时优先给本科
    if edu_req == '不限':
        edu_pool = EDU_BY_LEVEL['本科'] + EDU_BY_LEVEL['大专']
    elif edu_req == '博士':
        edu_pool = EDU_BY_LEVEL['博士']
    elif edu_req == '硕士':
        edu_pool = EDU_BY_LEVEL['硕士'] + EDU_BY_LEVEL['本科']
    else:
        edu_pool = EDU_BY_LEVEL.get(edu_req, EDU_BY_LEVEL['大专'])

    projects = [
        (f'{domain[0]}优化项目（毕业设计）  2025.09 - 2026.03',
         f'主导{domain[0]}的{_pick(rng, ["开发", "搭建", "落地"])}，覆盖{domain[1]}与{domain[2]}；'
         '通过流程与算法优化，人工处理时长从 20 分钟降至 4 分钟，覆盖 70% 业务场景。'),
        (f'{domain[1]}分析与看板搭建  2025.03 - 2025.08',
         f'使用{core[0]}完成数据清洗与指标统计，输出{domain[0]}看板，'
         '并推动 3 项流程改进项落地，形成完整闭环。'),
        (f'{domain[2]}自动化实现  2024.10 - 2025.02',
         '编写自动化脚本替代重复性操作，单次处理效率提升 60%，同步输出使用说明文档。'),
    ]

    return {
        'base': rec_base, 'job': profile['position'], 'level': '高',
        'name': name, 'position': identity,
        'phone': f'1{rng.choice("3578")}-{rng.randint(1000,9999)}-{rng.randint(1000,9999)}',
        'email': f'{name}2026@example.com',
        'education': _pick(rng, edu_pool),
        'skills': skills,
        'projects': projects,
        '校级技术项目竞赛三等奖': 'awards',
        'internship': [
            (f'{domain[1]}开发实习生  2025.06 - 2025.08',
             f'参与{domain[1]}相关需求分析与方案落地，独立完成一个模块从设计到上线的交付。')],
        'self': f'熟悉{core[0]}等核心技术栈，有完整的{domain[0]}项目落地经验，注重结果交付与跨团队协作。',
    }


def make_mid(rec_base, profile, rng, name, identity, variant=0):
    """
    生成中匹配简历：技能部分命中 + 简单项目 + 无量化 + 无实习。

    【关键设计】中匹配档的关键词密度必须介于高低之间：
      - 技能只用「熟悉/了解/掌握基础」措辞
      - 命中技能约为核心技能的一半
      - 补充技能句用弱化版（对应类别的中等表述）
      - 项目描述笼统，不含量化指标
    """
    core = profile.get('effective_core') or profile['core_skills'] or ['Python']
    domain = DOMAIN_WORDS.get(profile['category'], DOMAIN_WORDS['其他'])
    # 命中数下限保证：中匹配至少命中 2 项技术技能，
    # 且必须严格多于低匹配档（低档只命中 0-1 项），
    # 否则核心技能很少的岗位会出现中低档同分、区分度不足。
    # 中档命中数 = 核心的一半（下限 2，上限 4）
    # 必须严格少于高档的取数，否则会出现命中数倒挂
    hit_count = max(2, min(4, len(core) // 2))
    hit_count = min(hit_count, len(core))
    hit = core[:hit_count]

    skills = []
    hit_rotated = hit[variant % len(hit):] + hit[:variant % len(hit)]
    for s in hit_rotated:
        skills.append(f'{_pick(rng, SKILL_VERB["中"])}{s}')
    skills.append(f'了解{_pick(rng, core[1:]) if len(core) > 1 else "团队协作"}，能配合完成基础工作')
    skills.append('熟悉 Excel 等办公软件，可完成日常数据整理与汇总')

    edu_req = profile['education']
    # 【重要】中档学历不能高于岗位要求。
    # 岗位要求大专时若写本科，会出现"学历达标但匹配度只有中等"的逻辑矛盾，
    # 评委一眼就能看出数据不自洽。
    if edu_req in ('本科', '硕士', '博士'):
        edu_pool = EDU_BY_LEVEL['大专']      # 故意未达门槛
    elif edu_req == '不限':
        edu_pool = EDU_BY_LEVEL['大专']
    else:
        edu_pool = EDU_BY_LEVEL['大专']

    # 项目描述用通用措辞，不含量化指标
    projects = [
        (f'{domain[1]}课程实践  2025.03 - 2025.07',
         f'在课程实践中使用{_pick(rng, hit)}完成{domain[0]}的基础实现，熟悉基本流程与开发规范。'),
        (f'{domain[2]}小项目  2024.10 - 2025.01',
         '独立完成一个小型项目，实现核心功能并撰写说明文档，锻炼了需求拆解与编码能力。'),
    ]

    return {
        'base': rec_base, 'job': profile['position'], 'level': '中',
        'name': name, 'position': identity,
        'phone': f'1{rng.choice("3578")}-{rng.randint(1000,9999)}-{rng.randint(1000,9999)}',
        'email': f'{name}2026@example.com',
        'education': _pick(rng, edu_pool),
        'skills': skills,
        'projects': projects,
        'awards': [],
        'internship': [],
        'self': f'对{domain[0]}方向有兴趣，学习主动性强，希望通过实习进一步提升实践能力。',
    }


def make_low(rec_base, profile, rng, name, identity, variant=0):
    """
    生成低匹配简历：技能错位 + 无关项目 + 无实习无获奖。

    【关键设计】低匹配的内容必须刻意避开岗位关键词。
    早期版本中「自我评价」和项目描述会偶然出现岗位词，
    导致低匹配档得分虚高（43 分），与中匹配档区分度不足。
    修正方式：项目与评价只描述与技术栈相关的通用内容，
    不使用 profile 里的任何业务词。
    """
    domain = DOMAIN_WORDS.get(profile['category'], DOMAIN_WORDS['其他'])

    # 故意使用与岗位无关的技能栈
    off = ['Java', 'Spring Boot', 'MySQL', 'HTML/CSS', 'JavaScript', 'Excel']
    rng.shuffle(off)
    # variant 决定取 off 里的哪几项，让同档位多份简历技术栈不同
    off = off[variant % len(off):] + off[:variant % len(off)]
    off = (off + off)[:6]

    skills = [
        f'熟练掌握{off[0]}，熟悉{off[1]}等框架',
        f'了解{off[2]}、{off[3]}，能完成基础的数据增删改查',
        f'掌握{off[4]}基础语法，做过简单的页面开发',
        '具备良好的沟通与学习能力，服从安排',
    ]

    edu_req = profile['education']
    # 低档学历同样不能高于岗位要求，保持数据自洽
    if edu_req in ('本科', '硕士', '博士'):
        edu_pool = EDU_BY_LEVEL['大专']
    else:
        edu_pool = EDU_BY_LEVEL['大专']

    # 项目描述使用通用措辞，不含岗位业务词
    projects = [
        ('图书管理系统（课程设计）  2025.03 - 2025.06',
         f'使用{off[0]} + {off[2]}实现图书信息管理控制台程序，完成借阅与库存管理功能。'),
        ('学生成绩管理小程序  2024.10 - 2024.12',
         f'使用{off[4]}完成页面表单与本地存储功能，实现数据的录入与展示。'),
    ]

    return {
        'base': rec_base, 'job': profile['position'], 'level': '低',
        'name': name, 'position': identity,
        'phone': f'1{rng.choice("3578")}-{rng.randint(1000,9999)}-{rng.randint(1000,9999)}',
        'email': f'{name}2026@example.com',
        'education': _pick(rng, edu_pool),
        'skills': skills,
        'projects': projects,
        'awards': [],
        'internship': [],
        'self': '做事踏实有耐心，正在系统学习相关技术，希望从基础工作开始积累经验。',
    }


# ============================================================
# 四、主流程
# ============================================================

def build_manifest(total_per_level=4, only_jobs=None, jobs_dir=None):
    """
    构建生成清单。

    【分配规则：总共固定 12 份，在多个岗位间分摊】
    用户需求是「4 低 + 4 中 + 4 高 = 共 12 份」，而不是每个岗位各生成 12 份。
    因此这里的逻辑是：
      - 遍历所有岗位，每个岗位按「高 → 中 → 低」的顺序轮流取一个档位
      - 直到 12 份生成完毕
    这样既保证了 4/4/4 的档位配比，又能让多个岗位都被覆盖到。

    例：2 个岗位时 → 岗位A高1中1低1、岗位A高1中1低1、岗位A高1中1低1、岗位B高1中1低1
        （即前 3 个岗位各出完一轮，剩余名额继续轮）

    返回 [{rec, profile, match}, ...]
    """
    import glob
    rng = random.Random(20261020)   # 固定随机种子，保证可复现

    job_files = sorted(glob.glob(os.path.join(jobs_dir or JOBS_DIR, '*.txt')))
    if only_jobs:
        job_files = [f for f in job_files
                     if any(k in os.path.basename(f) for k in only_jobs)]

    if not job_files:
        raise SystemExit(f'未在 {JOBS_DIR} 找到 JD 文件')

    profiles = []
    for path in job_files:
        try:
            profiles.append(analyze_jd_file(path))
        except Exception as e:
            print(f'  [跳过] {os.path.basename(path)}: {e}')

    if not profiles:
        raise SystemExit('没有可用的 JD')

    # 岗位 → 身份标签（用于文件名）
    # 沿用已有简历的命名习惯：身份标签描述「求职者是谁 + 投什么方向」
    IDENTITY = {
        '高': '目标岗位匹配',
        '中': '相邻方向尝试',
        '低': '跨领域投递',
    }

    # 身份标签的简写映射：把冗长的岗位名压成短标签
    SHORT_LABEL = {
        # 已有岗位
        'Cocos游戏开发工程师': 'Cocos游戏开发',
        'RPA开发工程师': 'RPA开发',
        'RPA开发工程师（系统集成方向）': 'RPA系统集成',
        '客户端开发工程师（游戏）': '游戏客户端',
        '数据分析师（仓储运营方向）': '数据仓储运营',
        '数据分析师（广告投放方向）': '数据广告投放',
        '飞书/RPA开发助理': '飞书RPA',
        # 2026-10-20 从招聘截图识别的新岗位
        'GEO网络优化师': 'GEO优化',
        '影刀RPA自动化搭建工程师（电商）': 'RPA电商',
        '测试工程师（社交语聊）': '测试工程师',
        '高级运维开发（游戏）': '运维开发',
        '大数据运维工程师': '大数据运维',
        '架构师': '架构师',
        '大数据开发架构师': '大数据架构',
    }

    manifest = []
    used_names = set()
    idx = 0

    # ===== 分配逻辑：总共 N×3 份，在岗位间轮流取档位 =====
    #
    # 需求是「4 低 + 4 中 + 4 高 = 共 12 份」，不是每个岗位各 12 份。
    # 实现方式：把所有 (岗位, 档位) 组合按「岗位优先、档位轮换」排序，
    # 然后依次取满 N×3 个。这样：
    #   - 档位配比严格保持 N : N : N
    #   - 多个岗位都能被覆盖到（而不是全堆在第一个岗位上）
    #
    # 例：3 个岗位、每档 4 份（共 12 份）
    #   岗位A高 岗位B高 岗位C高 岗位A中 岗位B中 岗位C中
    #   岗位A低 岗位B低 岗位C低 岗位A高 岗位B高 岗位A中
    LEVELS = [('高', make_high), ('中', make_mid), ('低', make_low)]

    # 构造 (岗位索引, 档位索引) 序列
    #
    # 【关键设计】连续 3 份属于同一岗位，分别是高/中/低。
    # 目的：让每个入选岗位都有一整套三档简历，
    #      这样答辩时可以拿同一个岗位的三份做直观对比，
    #      证明「匹配度差异来自内容本身而非文件名标注」。
    #
    # 例：4 个岗位、每档 4 份（共 12 份）
    #   岗位A高 岗位A中 岗位A低
    #   岗位B高 岗位B中 岗位B低
    #   岗位C高 岗位C中 岗位C低
    #   岗位D高 岗位D中 岗位D低
    #
    # 档位配比严格为 4:4:4；岗位数不足时循环复用。
    combos = []
    total = total_per_level * 3
    for i in range(total):
        p_idx = (i // 3) % len(profiles)
        lv_idx = i % 3
        combos.append((p_idx, lv_idx))

    for p_idx, lv_idx in combos:
        p = profiles[p_idx]
        level, maker = LEVELS[lv_idx]
        short = profile_short_name(p['position'])
        # 未登记的岗位自动截断，保证文件名不过长
        label = SHORT_LABEL.get(p['position'], short[:12])

        # 名字去重
        while True:
            nm = _pick(rng, SURNAMES) + _pick(rng, GIVEN)
            if nm not in used_names:
                used_names.add(nm)
                break

        identity = f'{label}{IDENTITY[level]}'
        base = f"{level}-{nm}-{identity}"

        # 同档位内的第几份，用作差异化参数
        variant = sum(1 for x in manifest
                      if x['profile']['position'] == p['position']
                      and x['rec']['level'] == level)
        rec = maker(base, p, rng, nm, identity, variant=variant)
        match = compute_match(rec, p)
        manifest.append({'rec': rec, 'profile': p, 'match': match})
        idx += 1

    return manifest


def _edu_parts(education_text):
    """
    把教育字段拆成 (学校, 专业, 学历, 时间) 四部分。

    格式约定：'学校  专业  学历  起止时间'（用两个空格分隔）
    例：'广东交通职业技术学院  会计  大专  2023.09 - 2026.06'

    【为什么要单独拆】
    早期版本生成汇总表时用 split('  ')[1] 取「学历」，
    结果取到的是索引 1 的「专业」，导致表格里学历列显示成会计、软件技术。
    教训：结构化字段应该在数据源头拆好并存进 manifest，
    下游直接取值，不要靠猜索引解析字符串。
    """
    if not education_text:
        return ('', '', '', '')
    parts = [p.strip() for p in education_text.split('  ') if p.strip()]
    parts += [''] * (4 - len(parts))
    return tuple(parts[:4])


def profile_short_name(position):
    """从岗位名生成简短身份标签。"""
    # 去掉括号内的补充说明
    short = position.split('（')[0].split('(')[0]
    return short


def main():
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--count', type=int, default=4,
                    help='每档份数（总份数 = count × 3，默认 4 → 共 12 份）')
    ap.add_argument('--jobs', nargs='*', help='只处理匹配的岗位名关键词')
    ap.add_argument('--dry-run', action='store_true', help='只打印不写文件')
    args = ap.parse_args()

    register_fonts()
    os.makedirs(OUT_DIR, exist_ok=True)

    print(f'读取 JD 目录: {JOBS_DIR}')
    manifest = build_manifest(args.count, args.jobs)
    print(f'待生成 {len(manifest)} 份简历\n')

    results = []
    for item in manifest:
        rec = item['rec']
        m = item['match']
        if args.dry_run:
            print(f"[DRY] {rec['base']}  岗位={rec['job']}  预估匹配度={m['total']}")
        else:
            pdf_path = write_pdf(rec, OUT_DIR)
            md_path = write_md(rec, OUT_DIR)
            results.append({
                'file': os.path.basename(pdf_path),
                'md': os.path.basename(md_path),
                'name': rec['name'],
                'level': rec['level'],
                'job': rec['job'],
                'match': m,
                'skills': rec['skills'],
                'projects': [t for t, _ in rec['projects']],
                'education': rec['education'],
                # 【结构化拆分】教育字段格式为「学校  专业  学历  时间」，
                # 单独拆出专业与学历，避免下游靠 split 猜索引取错字段
                'school': _edu_parts(rec['education'])[0],
                'major': _edu_parts(rec['education'])[1],
                'edu_level': _edu_parts(rec['education'])[2],
                'edu_time': _edu_parts(rec['education'])[3],
                'job_edu_require': item['profile']['education'],
            })
            print(f"[OK] {rec['base']}.pdf  岗位={rec['job']}  "
                  f"技能命中={len(m['skill_hit'])}/{m['skill_ratio']:.0%}  "
                  f"综合得分={m['total']}")

    if not args.dry_run:
        with open(OUT_MANIFEST, 'w', encoding='utf-8') as f:
            json.dump(results, f, ensure_ascii=False, indent=2)
        print(f'\n清单已保存: {OUT_MANIFEST}')
        print(f'输出目录: {OUT_DIR}')


if __name__ == '__main__':
    main()
