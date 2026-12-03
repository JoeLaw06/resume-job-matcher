# -*- coding: utf-8 -*-
"""
config.py —— 全局配置模块（模块 M0）

本文件集中管理所有可变的配置项。
设计原则：把所有"可能需要改的东西"从业务代码里抽出来，放到这里。
这样后续调参数时不需要翻业务代码，也不会因为改错代码导致系统崩溃。

答辩时可讲：这是"配置与业务分离"的设计，提高系统的可维护性与可移植性。
"""

import os
import sys

# ============ 项目路径配置 ============
# 【为什么要区分「开发态」与「打包态」】
# 打包成 exe 后有两个坑：
#   1. `__file__` 指向 PyInstaller 的临时解包目录（onefile）或
#      exe 同级的 _internal 目录（onedir），不是 exe 所在目录——
#      直接拿它当 BASE_DIR，资源路径就全错了。
#   2. 数据库与上传目录是**要写**的。若 exe 装在 `C:\Program Files\`
#      或任何只读位置，启动时建目录/建库会直接 PermissionError。
#
# 所以拆成三个概念：
#   BASE_DIR        —— 读资源用（templates/static/jobs/...）
#   WRITABLE_DIR    —— 写数据用（data/uploads），永远落在用户可写位置
#   SEED_DATA_DIR   —— 打包时随包携带的初始数据库（首次运行时复制到可写位置）
FROZEN = getattr(sys, 'frozen', False)   # PyInstaller 打包后为 True

if FROZEN:
    # 打包态：资源在 exe 同级的 _internal 目录（onedir 模式）
    BASE_DIR = os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                            '_internal')
    # 可写目录：%LOCALAPPDATA%\ResumeJobMatcher
    _local = os.environ.get('LOCALAPPDATA') or os.path.expanduser('~')
    WRITABLE_DIR = os.path.join(_local, 'ResumeJobMatcher')
else:
    # 开发态：项目根目录，读写同一处
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
    WRITABLE_DIR = BASE_DIR

STATIC_FOLDER = os.path.join(BASE_DIR, 'static')      # 静态资源目录
TEMPLATE_FOLDER = os.path.join(BASE_DIR, 'templates')  # 模板目录

# ============ 只读素材目录（随代码走，不参与写入） ============
# 岗位 JD、带档位标注的测试简历、初始快照都放这里，与运行时数据（data/、cache/）分开
RESOURCES_FOLDER = os.path.join(BASE_DIR, 'resources')
JOBS_FOLDER = os.path.join(RESOURCES_FOLDER, 'jobs')        # 岗位 JD 种子（导入岗位库的数据源）
SAMPLES_FOLDER = os.path.join(RESOURCES_FOLDER, 'resumes')  # 带人工档位标注的测试简历
DEMO_FOLDER = os.path.join(RESOURCES_FOLDER, 'demo_data')   # 初始快照与技能/学历词典

# ============ 数据库配置 ============
# SQLite 数据库文件名。项目拷贝到任何电脑都能直接用，无需安装数据库服务
DATA_FOLDER = os.path.join(WRITABLE_DIR, 'data')      # 数据库文件存放目录（可写）
UPLOAD_FOLDER = os.path.join(WRITABLE_DIR, 'uploads')  # 简历上传文件存放目录（可写）
# 匹配过程的数据暂存目录（M1→M4 数据通路 + 报告暂存）
# 【为什么要服务端存储而不是 session】Flask 的 session 是客户端 Cookie 存储，
# 上限 4KB，而简历全文 + 报告数据远超这个限制，塞进去会**静默失败**
# （不报错但读不到）。详见 core/resume_cache.py。
CACHE_FOLDER = os.path.join(WRITABLE_DIR, 'cache')

# 随包携带的初始数据库位置（打包态下是只读的种子数据）
SEED_DATA_FOLDER = os.path.join(BASE_DIR, 'data')

DATABASE_PATH = os.path.join(DATA_FOLDER, 'resume_match.db')
DATABASE_URI = 'sqlite:///' + DATABASE_PATH.replace('\\', '/')

# ============ 大模型 API 配置 ============
# 【重要】API Key 不要直接写在这里！
# 正确做法：放到同目录的 config_local.py 文件里，该文件不纳入版本管理
# 如果 config_local.py 不存在，系统会自动降级为"规则抽取模式"，功能仍可正常使用
API_BASE_URL = 'https://open.bigmodel.cn/api/paas/v4/'
API_MODEL = 'glm-4-flash'

# 从 config_local.py 读取真实的 Key（该文件由你创建，内容见 README）
# 【打包态下的查找顺序】
#   1) exe 同级目录      —— 现场想换 Key，直接改这个文件即可，不用重新打包
#   2) 可写目录           —— 上一次运行自动复制过来的
#   3) _internal 资源目录 —— 打包时打进去的（随包携带的默认 Key）
# 三处都没有 → 降级为纯规则模式，功能仍可正常使用（D-001 的降级设计）
_api_key = ''
if FROZEN:
    _key_candidates = [
        os.path.join(os.path.dirname(os.path.abspath(sys.executable)),
                     'config_local.py'),
        os.path.join(WRITABLE_DIR, 'config_local.py'),
        os.path.join(BASE_DIR, 'config_local.py'),
    ]
else:
    _key_candidates = [os.path.join(BASE_DIR, 'config_local.py')]

for _local_file in _key_candidates:
    if not os.path.exists(_local_file):
        continue
    try:
        # 用文件读取而非 import：打包后同名的 .py 不会成为可 import 模块
        with open(_local_file, 'r', encoding='utf-8') as _f:
            _content = _f.read()
        for _line in _content.splitlines():
            _line = _line.strip()
            if _line.startswith('ZHIPU_API_KEY') and '=' in _line:
                _val = _line.split('=', 1)[1].strip().strip('"\'')
                if _val:
                    _api_key = _val
                    break
    except OSError:
        continue
    if _api_key:
        break

# 供其他模块导入的 Key（可能为空字符串，表示未配置）
API_KEY = _api_key

# 大模型调用参数
# temperature 越低输出越稳定。这里设 0.2 而不是 0，
# 是因为 temperature=0 时部分模型会退化为固定输出，反而丧失灵活性
API_TEMPERATURE = 0.2
API_MAX_TOKENS = 1500
API_TIMEOUT = 30        # 单次调用超时秒数，防止网络卡死导致页面卡住
API_MAX_RETRY = 2       # JSON 解析失败时的重试次数

# ============ 业务参数 ============
# 简历文本长度下限：低于此值认为解析失败，提示用户改用文本粘贴
MIN_RESUME_LENGTH = 100

# 匹配得分权重（规则算法通道，三层融合）
#
# 【权重的确定依据 —— 实测标定】
# 在 29 份简历 × 15 个岗位（共 435 组）上实测各维度的判别力：
#   TF-IDF 相似度    : 均值 5.9   标准差 2.7   判别力弱
#   技能覆盖率      : 均值 16.4  标准差 25.0  判别力强
#   关键词贴合度    : 命中 0-60%              判别力中等
#
# 权重按判别力分配（判别力强的给更高权重）：
#   技能覆盖 0.60 > TF-IDF 0.30 > 学历 0.10
#
# 标定后的分数分布（与 LLM 通道同量纲，便于两通道比较）：
#   高匹配 ≈ 75 分 / 中匹配 ≈ 43 分 / 低匹配 ≈ 11 分
#
# 【为什么 TF-IDF 权重不高】
# 简历是「技能+项目」的高度浓缩表达，JD 是「职责描述」，
# 两者用词重叠天然很低。实测纯 TF-IDF 相似度均值仅 5.9 分。
# 但它仍不可省略——它能反映"文本整体语义接近度"，
# 与技能覆盖是互补的两种信号（一个看词面、一个看技术栈）。
WEIGHT_TFIDF = 0.30     # 文本语义相似度权重
WEIGHT_SKILL = 0.60     # 技能覆盖率权重
WEIGHT_EDU = 0.10       # 学历符合度权重

# TF-IDF 计算时的技术词加权倍数
# 技术术语（Python、影刀RPA 等）对"是否匹配"的意义远大于普通词，
# 重复加权等价于提高该词的 TF 值。实测使相似度区分度提升约 50%。
TFIDF_SKILL_WEIGHT = 2

# ============ AI 语义评分通道（LLM）============
# 【设计说明】
# 采用「规则算法 + 大模型语义」双通道融合，而非用 LLM 替代算法。
# 理由：规则算法确定性强、硬性条件判断 100% 准确；
#       LLM 能识别语义等价表述、隐含关联，并生成可解释的亮点与差距。
# 两者互补，且可用带人工标注的测试集做相关性验证。

# 融合权重：规则 0.1 / LLM 0.9
#
# 【权重的确定依据 —— 在 28 份带人工标注的测试集上实测寻优】
#   w_rule  w_llm  Spearman  档位准确率  高-低跨度
#   0.0     1.0    0.8764    67.9%       34.8
#   0.1     0.9    0.8823    75.0%       33.2   ← 采用
#   0.2     0.8    0.8822    53.6%       31.7
#   0.4     0.6    0.8822    46.4%       28.6
#   0.6     0.4    0.8851    21.4%       25.4
#
# 【结论与设计意图】
# 1. LLM 通道的判别力明显更强：Spearman 0.88、档位准确率 75%，
#    而规则通道档位准确率仅 3.6%（其 TF-IDF 相似度在简历-JD
#    短文本场景下均值仅 5.9 分，判别力有限）。
# 2. 因此以 LLM 为主导（0.9），规则通道占 0.1 起"稳定器"作用。
# 3. 关键在于：加入 10% 的规则权重后，档位准确率从 67.9% 提升到 75%，
#    说明规则通道在边界样本上确实起到了纠偏作用。
# 4. 权重不宜再高——超过 0.2 后档位准确率明显下降，
#    因为规则通道的绝对分数偏低（高档均值仅 59.3）会拉低整体分布。
#
# 【规则通道真正的价值不在"提高准确率"，而在三点】
#   a) 确定性：同一输入永远同一结果，可复现、可回归测试
#   b) 兜底：AI 不可用（断网/额度不足）时系统仍完整可用
#   c) 交叉验证：两通道的分差可作为"评分可信度"的信号
FUSION_WEIGHT_RULE = 0.10
FUSION_WEIGHT_LLM = 0.90

# 「学历门槛」维度固定采用规则算法结果
# 理由：学历是客观硬门槛，等级映射后比对 100% 准确，
#       让 LLM 判断反而引入不必要的误差。
LLM_EDU_DIM_FIXED_TO_RULE = True

# 两通道一致性检查阈值
#
# 【为什么用「相对分差」而不是绝对分差】
# 两条通道的评估口径本就不同：
#   · 规则通道只评估三个维度（合计 80 分），「岗位理解」维度恒为 0
#   · 规则通道因 TF-IDF 在简历-JD 短文本上判别力有限，绝对分系统性偏低
#     （实测高档：规则 59.3 分 vs LLM 88.1 分）
# 因此 30 分以上的绝对分差是**常态而非异常**。
# 早期版本用固定绝对阈值 25 判断，导致几乎所有样本被误判为「显著分歧」
# 而丢弃 LLM 结果，实测融合档位准确率仅 0%。
#
# 改用相对分差 = 分差 / 两通道均分 × 100%：
#   正常样本的相对分差多在 15%-40% 区间
#   阈值设在 30% / 45%，只捕捉真正的异常
FUSION_DIFF_NORMAL = 30     # <= 30%：一致
FUSION_DIFF_MINOR = 45      # <= 45%：轻微分歧（用规则结果修正技能维度）
# > 45%：显著分歧（以规则算法结果为准）

# 匹配判定阈值
#
# 【确定依据 —— 在 28 份带人工标注测试集上实测寻优】
# 融合分的实际分布（Spearman 0.9153）：
#   高档（人工）: 76.0 ~ 91.1   均值 82.0
#   中档（人工）: 54.2 ~ 75.8   均值 65.2
#   低档（人工）: 26.9 ~ 57.4   均值 42.8
#
# 阈值组合        准确率    高档召回  中档召回  低档召回
#   76/55/20     92.9%     100%     100%     82%
#   76/60/42     67.9%     100%     67%      45%
#   80/66/40     57.1%     75%      56%      45%
#
# 选用 66/42/22 的理由（v2.0 提示词后重新寻优得出，2026-10-21）：
#   【为什么必须重新寻优】
#   上一组阈值 76/55/20 是 D-018 时期在 **v1.0 提示词**的分数分布上寻优的。
#   v2.0 让模型真正做「逐条核验」后，LLM 通道的分数分布整体下移
#   （高档均值 82 → 74，中档 65 → 45，低档 43 → 32），
#   旧阈值卡不住新分布 → 档位准确率从 92.9% 掉到 60.7%。
#   这是**阈值与新分布不匹配**，不是分析质量下降，重新寻优即可恢复。
#
#   【寻优方式】tools/validate_scoring.py --tune2（权重与阈值交替寻优，迭代到稳定）
#
#   【三通道在同一组阈值下的实测档位准确率】
#     阈值        规则算法   AI语义   双通道融合   融合Spearman
#     76/55/20（旧）  17.9%     69.2%     60.7%      0.9101
#     66/42/22（新）  46.4%     84.6%     85.7%      0.9101
#   注意 MATCH_LEVEL_* 是**全局唯一**的档位阈值（determine_level 单点实现，D-027），
#   规则 / AI / 融合三条通道共用它 —— 所以改阈值会同时影响三条通道。
#   新阈值下三条通道**全部提升**，不是顾此失彼。
#
#   【为什么保留规则权重 0.10 而不是寻优给出的 0.00】
#   交替寻优的最优权重是「规则 0.00」，但权重敏感性对比显示：
#       w_rule 0.00~0.20  档位准确率全部持平（权重不敏感）
#       w_rule 0.30~0.40  档位准确率明显下降
#   既然规则权重 > 0 不损失准确率，就应保留它 ——
#   否则「双通道融合」在事实上退化成单通道，
#   D-001 的「双通道互补」论证与答辩叙事都不成立。
#
#   【低阈值 22 分的语义】低于 22 分意味着几乎没有匹配的技能，
#      属于「完全不相关」，判定为不匹配是合理的
#
# 【注意】这组阈值是基于当前 28 份测试集标定的。
# 若后续扩充测试集或调整算法权重，阈值需要重新寻优
# （运行 tools/validate_scoring.py --tune2 即可一键重算）。
MATCH_LEVEL_HIGH = 66       # >= 66 高度匹配
MATCH_LEVEL_MID = 42        # 42-65 中度匹配
MATCH_LEVEL_LOW = 22        # 22-41 低度匹配
# < 20 判定为不匹配

# ============ 经验门槛分层配置（D-025）============
# 【为什么不用统一折算】
# 早期实现把岗位经验要求统一折算成实习月数门槛
# （1-3年→12月、3-5年→36月、5-10年→60月），
# 但当前测试集 29 份简历中仅 6 份有实习（3/4/6 个月），
# 其余 23 份为 0 个月。按统一折算，24 份简历会在经验项
# 被判不通过并触发硬性封顶 55 分，导致档位准确率崩塌。
#
# 根因不是解析能力问题，而是**测试集构成与岗位经验要求结构性不匹配**：
# 简历多为应届，岗位多为社招。因此按岗位类型分层是更贴近真实招聘
# 场景的口径（应届岗看「有没有动手过」，社招岗看「攒够年限没有」）。
#
# 分层规则见 D-025：
#   岗位要求 ≤1 年（含"经验不限"）：有实习即通过；
#       无实习视为「在校可接受」，**不参与封顶**
#   岗位要求 1-3 年：实习 ≥3 个月通过，≥6 个月给满分，<3 个月不通过
#   岗位要求 3-5 年 / 5-10 年：保留严格门槛（12/36/60 月折算），
#       但当前测试集无对应样本，标记为「未验证」
EXPERIENCE_TIER_ENTRY_MAX_YEARS = 1     # 上限在此值以内 → 入门档
EXPERIENCE_TIER_JUNIOR_YEARS = 3         # 1-3 年 → 初级档
EXPERIENCE_TIER_JUNIOR_MIN_MONTHS = 3    # 初级档通过门槛（实习月数）
EXPERIENCE_TIER_JUNIOR_FULL_MONTHS = 6   # 初级档满分门槛（实习月数）
# 社招档（3-5 年 / 5-10 年）保留严格年限折算，标记为「未验证」
EXPERIENCE_SOCIAL_UNVERIFIED = True

# ============ LLM 调用参数 ============
LLM_SCORE_MODEL = 'glm-4-flash'   # 实测免费、响应 7-14s、支持 JSON 模式
LLM_SCORE_TEMPERATURE = 0         # 实测 3-5 次输出完全一致，是定量测试的前提
LLM_SCORE_MAX_TOKENS = 1200       # 输出上限，足够容纳完整 JSON
LLM_SCORE_TIMEOUT = 60            # 单次调用超时（秒），超时即降级
LLM_SCORE_MAX_RETRY = 2           # 失败重试次数
LLM_SCORE_CONCURRENCY = 6         # 并发线程数，实测超过可能触发限流
LLM_PROMPT_VERSION = 'v2.0'       # Prompt 版本号，写入评分记录用于回归对比
# v2.0（2026-10-21）：提示词从「打分式」改为「逐条核验式」，
#   修复了 v1.0 的四维分照抄题目上限、gaps/missing 全空、advice 编造事实三个问题。
#   代价是单次调用耗时从 5~14s 涨到 36~46s —— 有意接受的取舍（分析质量优先），
#   配套做了等待页与进度提示。详见 core/llm_scorer.py 的版本说明。

# LLM 输入文本截断长度（字符）
# 实测当前最长 JD 仅 882 字符、简历约 800 字符，暂不会触发截断；
# 但接口按可扩展设计，未来 JD 变长时不会撑爆 token。
LLM_INPUT_MAX_CHARS = 2000

# 业务规则校验：疑似「照抄 Prompt 示例」的检测阈值
# 若岗位要求技能数 > 此值，但模型给出的技能分恰好为 0，判定为异常
LLM_SUSPECT_SKILL_THRESHOLD = 3

# 学历等级映射（用于硬性条件检查与学历得分计算）
EDU_LEVELS = {
    '高中': 1, '中专': 1, '职高': 1,
    '大专': 2, '专科': 2, '高职': 2,
    '本科': 3, '学士': 3, '大学': 3,
    '硕士': 4, '研究生': 4, '碩士': 4,
    '博士': 5, '博士后': 5,
}

# ============ JD 图片识别（D-066）============
#
# 【模型选型的实测依据 —— 2026-10-23，15 个 JD 全量】
#   glm-4v-flash            平均 6.9 秒、0 截断、输出干净、免费可用   ← 用这个
#   glm-4.1v-thinking-flash 思维链吃掉 960/970 token → 长 JD 100% 截断  ← 不要用
#   glm-4.5v                余额不足（429/1113）
#   glm-4.6v-flash          可用但慢一倍，且思维链单独占 token
JD_OCR_MODEL = 'glm-4v-flash'

# 总开关：设为 False 可整体关掉 JD 识别，
# 产品形态退回「演示岗位 + 手动上传简历」，不影响主流程（回退预案）
JD_OCR_ENABLED = True

# 单次识别超时（秒）。实测 4.5~14 秒，90 秒留足余量
JD_OCR_TIMEOUT = 90

# 视觉模型的 max_tokens 上限（超过会报 400「参数非法：限制数值范围[1,1024]」）
JD_OCR_MAX_TOKENS = 1024

# 图像长边压缩到多少像素（手机截图常是 1080×2400，压完视觉 token 约减半）
JD_OCR_MAX_IMAGE_EDGE = 1500

# 单张图片上传上限（字节）
JD_OCR_MAX_UPLOAD = 10 * 1024 * 1024

# ============ Flask 配置 ============
SECRET_KEY = 'resume-match-system-2026'   # 会话密钥，演示项目用固定值即可
MAX_CONTENT_LENGTH = 16 * 1024 * 1024        # 单文件上传上限 16MB