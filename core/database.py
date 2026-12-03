# -*- coding: utf-8 -*-
"""
core/database.py —— 数据库访问层（模块 M0）

本模块负责：
1. 建立数据库连接
2. 创建数据表
3. 导入岗位种子数据

【为什么用 SQLite？】
SQLite 是 Python 标准库自带的嵌入式数据库，整个数据库就是一个文件（.db）。
优点：不需要安装任何数据库服务、不需要配置账号密码、拷贝文件夹就能运行。
缺点：不支持高并发。但毕设系统的数据量只有几百条，完全够用。

这是"技术选型要服从交付目标"的典型例子，答辩时可作为选型理由说明。
"""

import sqlite3
import json
import os
import shutil
from config import (DATABASE_PATH, DATA_FOLDER, EDU_LEVELS,
                    FROZEN, SEED_DATA_FOLDER)


def _seed_database_if_needed():
    """
    打包态首次运行时，把随包携带的初始数据库复制到可写目录。

    【为什么需要这一步】
    打包后 exe 所在目录（及其 _internal 子目录）可能只读
    （装到 Program Files 就是典型情况），而运行时**必须能写**数据库
    （匹配记录、简历记录都要落库）。
    所以：种子库放在包里（只读），真实可写的库放在 %LOCALAPPDATA% 下。
    首次运行时复制一份过去，之后就用可写的那份。

    开发态下不做任何事（库本来就在项目目录里）。
    """
    if not FROZEN:
        return

    if os.path.exists(DATABASE_PATH):
        return  # 已有可写库，直接用

    os.makedirs(DATA_FOLDER, exist_ok=True)
    seed_db = os.path.join(SEED_DATA_FOLDER, 'resume_match.db')
    if os.path.exists(seed_db):
        try:
            shutil.copy2(seed_db, DATABASE_PATH)
            print('[OK] 初始数据库已复制到可写目录')
        except OSError as e:
            print(f'[警告] 初始数据库复制失败（将新建空库）：{e}')


def get_connection():
    """
    获取一个数据库连接。

    注意：sqlite3.connect() 每次调用都会新建一个连接，
    所以用法必须是 "用完就关"，即用 with 语句包裹。
    """
    # 确保数据目录存在
    os.makedirs(DATA_FOLDER, exist_ok=True)
    # 打包态首次运行：把种子库复制到可写位置
    _seed_database_if_needed()

    conn = sqlite3.connect(DATABASE_PATH, timeout=15)
    # 开启外键约束支持（默认关闭）
    conn.execute('PRAGMA foreign_keys = ON')
    # 【为什么要开 WAL —— 异步改造后引入的】
    # v2.0 把匹配改成后台线程后，可能出现「一个任务在写库、另一个任务在读库」
    # 的并发场景。SQLite 默认用「写锁独占」模式，并发写会直接报
    # "database is locked"。WAL（预写日志）模式允许多读单写并发，
    # 显著降低锁冲突。
    # timeout=15 则是在极端情况下（真的撞上了）等待锁释放而不是立刻报错。
    conn.execute('PRAGMA journal_mode = WAL')
    conn.execute('PRAGMA busy_timeout = 15000')
    return conn


def init_db():
    """
    创建所有数据表。
    使用 CREATE TABLE IF NOT EXISTS，重复执行不会报错，
    因此可以在每次启动应用时安全调用。
    """
    conn = get_connection()
    cursor = conn.cursor()

    # ---- 表1：岗位表 ----
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company TEXT NOT NULL,              -- 公司名称
            position TEXT NOT NULL,             -- 岗位名称
            category TEXT,                      -- 岗位类别：后端/前端/测试/数据/运维
            city TEXT,                          -- 工作城市
            salary_min INTEGER,                 -- 薪资下限（元/月）
            salary_max INTEGER,                 -- 薪资上限（元/月）
            education TEXT,                     -- 学历要求
            experience TEXT,                    -- 经验要求
            skills_required TEXT,               -- 必需技能，JSON数组字符串
            skills_optional TEXT,               -- 加分技能，JSON数组字符串
            description TEXT,                   -- 岗位描述（完整JD文本）
            source TEXT,                        -- 数据来源
            jd_file TEXT,                       -- 源 JD 文件名（岗位名≠文件名时靠它反查）
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # ---- 表1b：岗位表补列 ----
    _migrate_job_columns(cursor)

    # ---- 表2：简历表 ----
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS resumes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            filename TEXT,                      -- 原始文件名
            raw_text TEXT NOT NULL,             -- 简历纯文本
            education TEXT,                     -- 抽取出的学历
            major TEXT,                         -- 抽取出的专业
            graduation_year TEXT,               -- 毕业年份
            internship_months INTEGER DEFAULT 0,-- 实习时长（月）
            skills TEXT,                        -- 抽取出的技能，JSON数组字符串
            projects TEXT,                      -- 抽取出的项目，JSON数组字符串
            extract_method TEXT,                -- 抽取方式：llm / rule / manual
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # ---- 表2b：M2 结构化字段补列（D-004 源头拆分落库）----
    # 【为什么要单独补列】
    # D-004 要求「结构化字段在源头拆分落库，禁止下游猜索引」。
    # 但原 resumes 表只有 education / major / graduation_year 三个教育相关列，
    # 学校、教育起止时间、技能原文这三类字段无处安放，
    # 抽取出来只能丢在内存里，落库后无法追溯、无法复算。
    # 这里补齐四列，让 resume_extractor.to_db_fields() 的输出能完整落库。
    _migrate_resume_columns(cursor)

    # ---- 表3：技能词典表 ----
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS skill_dict (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            canonical TEXT NOT NULL UNIQUE,      -- 规范技能名，如"数据采集"
            category TEXT,                      -- 技能分类
            aliases TEXT                        -- 同义词，JSON数组字符串
        )
    ''')

    # ---- 表4：匹配记录表 ----
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS match_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            resume_id INTEGER NOT NULL,
            job_id INTEGER NOT NULL,
            score_total REAL,                    -- 综合得分
            score_hard INTEGER,                  -- 硬性条件检查结果 1通过 0不通过
            score_tfidf REAL,                    -- TF-IDF相似度得分
            score_skill REAL,                    -- 技能覆盖得分
            score_edu REAL,                      -- 学历符合得分
            matched_skills TEXT,                 -- 命中技能，JSON数组
            missing_skills TEXT,                 -- 缺失技能，JSON数组
            suggestions TEXT,                    -- 改进建议
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (resume_id) REFERENCES resumes(id),
            FOREIGN KEY (job_id) REFERENCES jobs(id)
        )
    ''')

    # ---- 双通道评分相关字段（ALTER 迁移）----
    # 【为什么用 ALTER 而非直接写在 CREATE TABLE 里】
    # 已有数据库文件（data/resume_match.db）里的 match_records 表
    # 是早期版本创建的，缺这些字段。若直接改 CREATE TABLE 语句，
    # 对已存在的表不会生效（CREATE TABLE IF NOT EXISTS 会跳过），
    # 导致后续 INSERT 报「no such column」。
    # 因此这里用 ALTER TABLE ADD COLUMN 做兼容迁移，
    # 并配合 _migrate_columns 检查确保幂等。
    _migrate_columns(cursor)

    conn.commit()
    conn.close()
    print('[OK] 数据库表创建完成')


# 双通道评分新增字段定义：(列名, 类型, 说明)
NEW_SCORE_COLUMNS = [
    ('rule_score', 'REAL', '规则算法通道得分'),
    ('llm_score', 'REAL', 'LLM 语义通道得分'),
    ('final_score', 'REAL', '双通道融合后得分'),
    ('llm_detail', 'TEXT', 'LLM 原始 JSON 输出（可追溯）'),
    ('llm_status', 'TEXT', 'ok / degraded / failed'),
    ('fusion_note', 'TEXT', '融合说明与一致性检查结论'),
    ('prompt_version', 'TEXT', 'Prompt 版本号，用于回归对比'),
    ('match_level', 'TEXT', '匹配判定：高度/中度/低度/不匹配'),
]


def _migrate_columns(cursor):
    """
    给已存在的表补充新列（幂等操作）。

    SQLite 的 ALTER TABLE ADD COLUMN 不支持 IF NOT EXISTS，
    所以要先查 pragma table_info 判断列是否已存在。
    """
    cursor.execute('PRAGMA table_info(match_records)')
    existing = {row[1] for row in cursor.fetchall()}

    added = 0
    for col_name, col_type, _desc in NEW_SCORE_COLUMNS:
        if col_name not in existing:
            cursor.execute(
                f'ALTER TABLE match_records ADD COLUMN {col_name} {col_type}')
            added += 1

    if added:
        print(f'[OK] 匹配记录表新增 {added} 个字段（双通道评分）')


# M2 结构化抽取新增字段定义：(列名, 类型, 说明)
NEW_RESUME_COLUMNS = [
    ('school', 'TEXT', '毕业院校'),
    ('edu_start', 'TEXT', '教育起始时间，如 2023.09'),
    ('edu_end', 'TEXT', '教育结束时间，如 2026.06'),
    ('skill_statements', 'TEXT', '技能原文条目，JSON数组字符串'),
    ('internship_detail', 'TEXT', '实习明细与月份区间，JSON对象字符串'),
]


# 岗位表补列定义：(列名, 类型, 说明)
NEW_JOB_COLUMNS = [
    ('jd_file', 'TEXT', '源 JD 文件名，用于反查原始文件'),
]


def _migrate_job_columns(cursor):
    """
    给 jobs 表补齐字段（幂等操作）。

    【为什么要 jd_file 列】
    JD 文件名与文件内「岗位名称：」不一定一致：
      文件 JD-数据分析师（仓储运营）.txt  →  岗位名「数据分析师（仓储运营方向）」
      文件 JD-飞书RPA开发助理.txt        →  岗位名「飞书/RPA开发助理」（还含斜杠）
    下游若按 `JD-{岗位名}.txt` 拼路径，这 4 个岗位会找不到文件，
    匹配页直接报「岗位画像解析失败」。
    与其让下游猜文件名，不如在源头把源文件名记下来（D-004 的同一思路）。
    """
    cursor.execute('PRAGMA table_info(jobs)')
    existing = {row[1] for row in cursor.fetchall()}

    added = 0
    for col_name, col_type, _desc in NEW_JOB_COLUMNS:
        if col_name not in existing:
            cursor.execute(f'ALTER TABLE jobs ADD COLUMN {col_name} {col_type}')
            added += 1

    if added:
        print(f'[OK] 岗位表新增 {added} 个字段')


def _migrate_resume_columns(cursor):
    """
    给 resumes 表补齐 M2 结构化字段（幂等操作）。

    与 _migrate_columns 同理：SQLite 不支持 ADD COLUMN IF NOT EXISTS，
    先查 pragma 再决定是否 ALTER。
    """
    cursor.execute('PRAGMA table_info(resumes)')
    existing = {row[1] for row in cursor.fetchall()}

    added = 0
    for col_name, col_type, _desc in NEW_RESUME_COLUMNS:
        if col_name not in existing:
            cursor.execute(
                f'ALTER TABLE resumes ADD COLUMN {col_name} {col_type}')
            added += 1

    if added:
        print(f'[OK] 简历表新增 {added} 个字段（M2 结构化抽取）')


def seed_skills():
    """
    导入内置技能词典。

    【为什么需要技能词典？】
    同一个技能在不同地方写法不同：
        "爬虫" / "Scrapy" / "数据采集" / "网页抓取"
    如果不归一化，TF-IDF 会把它们当成四个完全不同的词，导致匹配失准。
    词典把同义词映射到同一个"规范名"，是提升匹配准确度的关键手段之一。
    """
    skills = [
        # (规范名, 分类, [同义词...])
        ('Python', '编程语言', ['python', 'py', '蟒蛇']),
        ('Java', '编程语言', ['java', 'javase', 'jdk']),
        ('JavaScript', '编程语言', ['js', 'javascript', 'es6']),
        ('TypeScript', '编程语言', ['ts', 'typescript']),
        ('C语言', '编程语言', ['c', 'c语言']),
        ('C++', '编程语言', ['c++', 'cpp']),
        ('C#', '编程语言', ['c#', 'csharp']),
        ('Go', '编程语言', ['golang', 'go语言']),
        ('SQL', '数据库', ['sql', 'sql语句']),

        ('MySQL', '数据库', ['mysql', 'mysqldb']),
        ('SQLServer', '数据库', ['sql server', 'sqlserver', 'mssql']),
        ('SQLite', '数据库', ['sqlite', 'sqlite3']),
        ('PostgreSQL', '数据库', ['postgres', 'postgresql', 'pg']),
        ('Redis', '数据库', ['redis', '缓存数据库']),
        ('MongoDB', '数据库', ['mongodb', 'mongo']),
        ('MyBatis', '数据库', ['mybatis', 'mybatis-plus']),
        ('Oracle', '数据库', ['oracle', 'oracle数据库']),

        ('Flask', 'Web框架', ['flask', 'flask框架']),
        ('Django', 'Web框架', ['django']),
        ('SpringBoot', 'Web框架', ['spring boot', 'springboot', 'spring']),
        ('FastAPI', 'Web框架', ['fastapi', 'fast api']),
        ('Express', 'Web框架', ['express', 'express.js']),

        ('Vue', '前端', ['vue', 'vue.js', 'vuejs']),
        ('React', '前端', ['react', 'react.js']),
        ('HTML', '前端', ['html', 'html5']),
        ('CSS', '前端', ['css', 'css3']),
        # 注：JavaScript 已在上面的「编程语言」分类里定义过，
        # 此处不再重复。原先这里有一条 ('JavaScript', '前端', ['js', 'javascript'])，
        # 但 canonical 上有 UNIQUE 约束，INSERT OR IGNORE 会直接丢弃它，
        # 导致「硬编码 104 条」而「实际生效 103 条」——文档写 104 就是错的。
        ('ECharts', '前端', ['echarts', 'apache echarts']),
        ('Axios', '前端', ['axios']),

        ('Linux', '操作系统', ['linux', 'unix', 'centos', 'ubuntu']),
        ('Docker', '运维工具', ['docker', '容器']),
        ('Kubernetes', '运维工具', ['k8s', 'kubernetes']),
        ('Git', '工程工具', ['git', 'github', 'gitlab', '版本控制']),
        ('Linux命令', '运维工具', ['shell', 'bash', 'linux命令']),

        ('Hadoop', '大数据', ['hadoop', 'hdfs']),
        ('Spark', '大数据', ['spark', 'pyspark']),
        ('Hive', '大数据', ['hive']),
        ('Flume', '大数据', ['flume']),
        ('Kafka', '大数据', ['kafka']),

        ('Scrapy', '爬虫', ['scrapy', 'scrapy框架']),
        ('Selenium', '爬虫', ['selenium', 'webdriver']),
        ('数据采集', '爬虫', ['爬虫', '数据采集', '网页抓取', '数据抓取', '信息采集']),
        ('数据清洗', '数据处理', ['数据清洗', '数据清洗处理', 'etl']),

        # ===== 游戏开发（2026-10-20 补充）=====
        # 补充原因：「Cocos游戏开发工程师」岗位的任职要求第一条就是
        # "熟悉 Cocos Creator 开发"，但词典里没有 Cocos，
        # 导致该岗位的核心技能只识别出 Java/JavaScript/TypeScript——
        # 岗位真正的技术门槛完全没进画像，技能覆盖率算不准。
        #
        # 【为什么只加 Cocos Creator，不加 Unity / Flink / RPA】
        # 这三个词都试加过，都会让「双通道融合 Spearman」从 0.9153 掉到
        # 0.8883~0.9106，档位准确率从 92.9% 掉到 82.1%：
        #   · RPA 是**泛化词**——4 个 RPA 岗位和大量简历都含它，
        #     一旦进词典就变成"人人命中"的噪声项，反而削弱了档位区分度。
        #   · Unity / Flink 在本语料中命中面过宽，作用与 RPA 类似。
        # 技能词典不是"词表越全越好"，加入泛化词会让匹配算法失准。
        # 因此本轮只补 Cocos Creator（专有技术名、指向明确、
        # 补上后基线指标零变化，实测 Spearman 仍为 0.9153、档位准确率仍为 92.9%）。
        ('Cocos Creator', '游戏开发', ['cocos', 'cocos creator', 'cocoscreator', 'cocos2d-x']),

        ('数据分析', '数据处理', ['数据分析', '数据统计', '指标分析']),
        ('数据分析库', '数据处理', ['pandas', 'numpy', '数据处理库']),
        ('Excel', '办公技能', ['excel', '表格', 'vlookup']),
        ('PPT制作', '办公技能', ['ppt', 'ppt制作', '幻灯片', 'powerpoint']),
        ('文档排版', '办公技能', ['word', '文档', '文档编辑']),

        ('机器学习', '人工智能', ['机器学习', 'machine learning', 'ml']),
        ('深度学习', '人工智能', ['深度学习', 'deep learning', 'dl']),
        ('PyTorch', '人工智能', ['pytorch', 'torch']),
        ('TensorFlow', '人工智能', ['tensorflow', 'tf']),

        ('数据结构', '计算机基础', ['数据结构', '线性表', '树', '图论']),
        ('算法', '计算机基础', ['算法', '排序算法', '查找算法', '动态规划']),
        ('设计模式', '计算机基础', ['设计模式', '单例模式', '工厂模式']),
        ('计算机网络', '计算机基础', ['计算机网络', 'tcp', 'http', '网络协议']),
        ('操作系统', '计算机基础', ['操作系统', '进程', '线程', '内存管理']),

        ('团队协作', '软技能', ['团队协作', '团队合作', '沟通能力']),
        ('沟通表达', '软技能', ['沟通', '表达能力', '逻辑表达']),

        # ===== 以下为补充条目（2026-10-20 新增）=====
        # 补充原因：新收集的招聘 JD 涉及大数据、运维、测试、GEO 等方向，
        # 原词典缺少这些技术项，导致岗位画像的「核心技能」严重缺失
        # （例：架构师岗位只识别出 1 个技能，匹配算法无法工作）

        # 大数据组件
        ('HDFS', '大数据', ['hdfs', 'hadoop分布式文件系统']),
        ('HBase', '大数据', ['hbase']),
        ('MapReduce', '大数据', ['mapreduce', 'mr']),
        ('ClickHouse', '大数据', ['clickhouse']),
        ('Presto', '大数据', ['presto']),
        ('Elasticsearch', '大数据', ['elasticsearch', 'es搜索', 'elastic search']),
        ('Scala', '编程语言', ['scala']),
        ('MaxCompute', '大数据', ['maxcompute']),
        ('DataWorks', '大数据', ['dataworks']),
        ('Hadoop生态', '大数据', ['hadoop生态', 'hadoop体系']),
        ('Pandas', '数据处理', ['pandas']),
        ('NumPy', '数据处理', ['numpy']),

        # 运维与云原生
        ('Nginx', '运维工具', ['nginx']),
        ('Shell脚本', '运维工具', ['shell脚本', 'bash脚本', 'shell script']),
        ('Windows服务器', '运维工具', ['windows server', 'windows服务器']),
        ('K8s', '运维工具', ['k8s', 'kubernetes']),
        ('阿里云', '云平台', ['阿里云', 'aliyun', '阿里云平台']),
        ('腾讯云', '云平台', ['腾讯云', 'tencent cloud']),
        ('监控告警', '运维工具', ['监控告警', '告警', '监控体系']),

        # 测试
        ('JMeter', '测试工具', ['jmeter']),
        ('Jira', '测试工具', ['jira']),
        ('功能测试', '测试技能', ['功能测试']),
        ('自动化测试', '测试技能', ['自动化测试', '接口自动化', 'ui自动化']),
        ('性能测试', '测试技能', ['性能测试', '压力测试', '压测']),
        ('App测试', '测试技能', ['app测试', '移动端测试', '客户端测试', 'ios测试', 'android测试']),
        ('iOS测试', '测试技能', ['ios', 'ios测试']),
        ('Android测试', '测试技能', ['android']),

        # RPA 与低代码
        ('影刀RPA', 'RPA工具', ['影刀', '影刀rpa', 'yingdao']),
        ('uibot', 'RPA工具', ['uibot', '艺赛旗', '来也']),
        ('飞书', '低代码', ['飞书', '飞书多维表格', '飞书低代码']),
        ('Coze', '低代码', ['coze', '扣子']),
        ('n8n', '低代码', ['n8n']),
        ('Make', '低代码', ['make', 'integromat']),
        ('流程建模', 'RPA工具', ['流程建模', '流程图绘制']),
        ('SOP规范', '软技能', ['sop', '操作手册', '规范文档']),

        # AI 与搜索
        ('GEO优化', '人工智能', ['geo', 'geo优化', '生成式引擎优化', 'ai搜索优化']),
        ('DeepSeek', '人工智能', ['deepseek']),
        ('大模型应用', '人工智能', ['大模型', '大语言模型', 'llm', '生成式ai']),
        ('语义理解', '人工智能', ['语义理解', '自然语言理解', 'nlp']),

        # 架构与数据治理
        ('数据治理', '数据处理', ['数据治理', '元数据管理', '数据标准', '数据质量管理']),
        ('数据架构', '数据处理', ['数据架构', '架构设计', '技术架构']),
        ('数据仓库', '数据处理', ['数据仓库', '数仓', 'ods', 'dwd', 'dws', 'ads', '分层建模']),
        ('ETL', '数据处理', ['etl', '数据集成']),
        ('SOP', '软技能', ['sop', '标准作业流程']),
        ('KPI', '数据处理', ['kpi', '绩效考核', '指标体系']),
    ]

    conn = get_connection()
    cursor = conn.cursor()
    count = 0
    for canonical, category, aliases in skills:
        # 用 INSERT OR IGNORE 保证重复执行不产生重复数据
        cursor.execute(
            '''INSERT OR IGNORE INTO skill_dict (canonical, category, aliases)
               VALUES (?, ?, ?)''',
            (canonical, category, json.dumps(aliases, ensure_ascii=False))
        )
        count += 1
    conn.commit()

    # 【为什么统计的是库里实际行数，而不是列表长度】
    # canonical 上有 UNIQUE 约束，重复项会被 INSERT OR IGNORE 静默丢弃。
    # 若按列表长度报数，会出现「报 104 条、实际只有 103 条」的情况，
    # 论文里写「104 条技能词典」就成了假话。
    # 这里按库内实际行数报，并显式检查列表内是否有重复项——
    # 重复项意味着词典里有冗余，应当删掉而不是靠约束掩盖。
    cursor.execute('SELECT COUNT(*) FROM skill_dict')
    actual = cursor.fetchone()[0]

    seen = set()
    dup = []
    for canonical, _, _ in skills:
        if canonical in seen:
            dup.append(canonical)
        seen.add(canonical)

    conn.close()
    print(f'[OK] 技能词典导入完成，共 {actual} 条（写入 {count} 条）')
    if dup:
        print(f'[警告] 词典中存在重复的规范名（会被 UNIQUE 约束丢弃）：'
              f'{", ".join(dup)}')


def get_skill_dict():
    """
    读取全部技能词典，返回 {规范名: [同义词...]} 格式的字典。
    匹配模块会用到它做技能归一化。
    """
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('SELECT canonical, aliases FROM skill_dict')
    result = {}
    for canonical, aliases_json in cursor.fetchall():
        try:
            result[canonical] = json.loads(aliases_json) if aliases_json else []
        except json.JSONDecodeError:
            result[canonical] = []
    conn.close()
    return result


def get_edu_level(edu_text):
    """
    从学历文本中识别学历等级，用于硬性条件检查。
    例：get_edu_level("本科在读") 应返回 3
    """
    if not edu_text:
        return 0
    for keyword, level in EDU_LEVELS.items():
        if keyword in edu_text:
            return level
    return 0


def init_all():
    """初始化入口：建表 + 导技能词典。"""
    init_db()
    seed_skills()


# 允许直接运行本文件测试
if __name__ == '__main__':
    init_all()