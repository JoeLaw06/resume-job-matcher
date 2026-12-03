# -*- coding: utf-8 -*-
"""
tools/build_seed_db.py —— 生成「干净的种子数据库」供打包携带

【为什么需要这个】
打包配置（build.spec）把 `data/` 整个目录收进包，当作**种子库**，
打包态首次运行时由 `core/database.py` 的 `_seed_database_if_needed()`
复制到 `%LOCALAPPDATA%\\ResumeJobMatcher\\` 作为可写库。

但开发态的 `data/resume_match.db` 里攒了**247 条历史匹配记录**和
**123 条历史简历记录** —— 那是整个开发期的测试残留：

    · match_records 247 条（含大量 llm_status='failed' 的降级测试记录）
      演示时若被评委翻到「历史匹配」，看到的是一串失败记录，很难看
    · resumes 表里有「粘贴的文本」「resume.pdf」这类**测试时随手上传**的条目，
      其中还带着我自己的手机号与邮箱（`158-7745-3390` 等）

【查证：这些数据演示时用不到】
全项目 grep 确认：`match_records` 与 `resumes` 两张表**只有 INSERT，
没有任何 SELECT**（页面不查历史记录，也不查历史简历）。
演示功能只依赖：
    · jobs 表          14 个岗位（D-039 的岗位画像来源）
    · skill_dict 表    104 条技能词典
    · resumes 表       仅用于「M1 解析结果暂存」这条数据通路的写入
    · match_records 表 仅用于记录每次匹配（写给答辩时演示可追溯）

所以种子库只需要 **jobs + skill_dict** 两张表的内容，
其余表留空表结构即可 —— 表结构由 `core/database.py` 的
`init_all()` 在首次运行时自动创建（`CREATE TABLE IF NOT EXISTS`）。

【这个脚本做什么】
1. 读开发态数据库
2. 新建一个干净的库，只保留 jobs / skill_dict 的数据
3. 其余表（resumes / match_records）只建空表（结构与开发态一致）
4. 输出到 `data_seed/resume_match.db`，供 build.spec 收集

【为什么不直接改 build.spec 指向开发态库】
那样等于把 247 条历史记录和带手机号的测试简历带进交付物 ——
交付物里出现「历史失败记录」和陌生手机号，答辩时是负资产。
种子库是**给目标机首次运行用的初始状态**，本来就该是干净的。

【用法】
    # 答辩包种子库（带 14 个演示岗位）
    venv\\Scripts\\python.exe tools\\build_seed_db.py --variant defense
    # 用户包种子库（岗位库为空，用户自己添加）
    venv\\Scripts\\python.exe tools\\build_seed_db.py --variant user

【D-066：为什么要两份种子库】
用户拿到手的系统，岗位库应当是空的 —— 岗位是用户自己上传 JD 加进来的，
预置一堆岗位会让用户以为「这些岗位是系统自己找来的」。
但答辩现场又需要现成岗位，否则演示时要现场上传 14 份 JD。
两个诉求只能靠两份不同的初始库满足：
    data_seed/       答辩包：带 jobs 行，评委打开就有东西看
    data_seed_user/  用户包：jobs 为空，第一步引导用户自己添加岗位
build.spec 用 SEED_DIR 环境变量决定收哪一份。
"""

import os
import shutil
import sqlite3
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

SRC_DB = os.path.join(BASE_DIR, 'data', 'resume_match.db')

# D-066：两种交付形态对应两份种子库
VARIANTS = {
    'defense': {'dir': 'data_seed', 'keep_jobs': True},
    'user':    {'dir': 'data_seed_user', 'keep_jobs': False},
}

# 要保留数据的表（演示必需）
KEEP_DATA_TABLES = ['jobs', 'skill_dict']

# 只保留空表结构的表（运行时由 init_all() 写入）
EMPTY_STRUCTURE_TABLES = ['resumes', 'match_records']


def main(variant='defense'):
    cfg = VARIANTS[variant]
    # 用户包不带岗位行 —— jobs 表留空结构，由用户自己添加
    keep_data_tables = ['skill_dict'] if not cfg['keep_jobs'] else ['jobs', 'skill_dict']
    out_dir = os.path.join(BASE_DIR, cfg['dir'])
    out_db = os.path.join(out_dir, 'resume_match.db')

    if not os.path.exists(SRC_DB):
        print(f'[FAIL] 源数据库不存在：{SRC_DB}')
        print('       提示：先跑一次应用让 init_all() 建库')
        return 1

    print(f'[变体] {variant}  →  输出目录 {cfg["dir"]}  '
          f'（jobs 行{"保留" if cfg["keep_jobs"] else "清空"}）')

    print(f'[源] {SRC_DB}')
    src = sqlite3.connect(SRC_DB)
    src.row_factory = sqlite3.Row

    # 统计源库内容（用于报告）
    stats = {}
    for t in keep_data_tables + EMPTY_STRUCTURE_TABLES:
        try:
            stats[t] = src.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
        except sqlite3.Error:
            stats[t] = 0
    print('[源库内容]')
    for t, n in stats.items():
        tag = '保留' if t in keep_data_tables else '清空'
        print(f'  {t:16} {n:>5} 行   → {tag}')

    # 建目标库
    if os.path.exists(out_dir):
        shutil.rmtree(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    dst = sqlite3.connect(out_db)
    dst.row_factory = sqlite3.Row

    # 1. 复制表结构（不复制数据）
    src_tables = src.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
    for t in src_tables:
        dst.execute(t['sql'])

    # 2. 复制索引与视图
    for row in src.execute(
            "SELECT type, name, sql FROM sqlite_master "
            "WHERE type IN ('index','view') AND sql IS NOT NULL "
            "AND name NOT LIKE 'sqlite_%'").fetchall():
        try:
            dst.execute(row['sql'])
        except sqlite3.Error:
            pass   # 个别索引可能因表数据为空而建不了，不影响功能

    # 3. 保留数据的表：逐行拷贝
    for t in keep_data_tables:
        rows = src.execute(f'SELECT * FROM {t}').fetchall()
        if not rows:
            print(f'[拷贝] {t}: 0 行')
            continue
        cols = rows[0].keys()
        ph = ','.join('?' * len(cols))
        dst.executemany(
            f'INSERT INTO {t} ({",".join(cols)}) VALUES ({ph})',
            [tuple(r[c] for c in cols) for r in rows])
        print(f'[拷贝] {t}: {len(rows)} 行')

    # 4. 确认空表确实为空
    for t in EMPTY_STRUCTURE_TABLES + (['jobs'] if not cfg['keep_jobs'] else []):
        n = dst.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
        print(f'[清空] {t}: {n} 行')

    dst.commit()
    dst.execute('VACUUM')      # 压缩体积
    dst.close()
    src.close()

    size = os.path.getsize(out_db)
    print(f'\n[完成] {out_db}  {size/1024:.0f} KB')
    print(f'       （开发态库 {os.path.getsize(SRC_DB)/1024:.0f} KB → 种子库 {size/1024:.0f} KB）')

    # 5. 自检：种子库能否独立建出完整结构
    print('\n[自检] 用种子库跑一次 init_all() 验证结构完整')
    import config
    # 指向种子库做一次初始化演练（不污染开发态库）
    original = config.DATABASE_PATH
    try:
        config.DATABASE_PATH = out_db
        import importlib
        import core.database as dbmod
        importlib.reload(dbmod)
        dbmod.DATABASE_PATH = out_db
        conn = dbmod.get_connection()
        expect_jobs = '非 0' if cfg['keep_jobs'] else '必须为 0'
        ok = True
        for t in ('jobs', 'skill_dict', 'resumes', 'match_records'):
            n = conn.execute(f'SELECT COUNT(*) FROM {t}').fetchone()[0]
            print(f'  {t:16} {n:>5} 行')
            if t == 'jobs':
                if cfg['keep_jobs'] and n == 0:
                    ok = False
                if not cfg['keep_jobs'] and n != 0:
                    ok = False
        conn.close()
        if not ok:
            print(f'  [FAIL] jobs 行数不符合 {variant} 变体的要求（{expect_jobs}）')
            return 1
    except Exception as e:
        print(f'  [FAIL] {type(e).__name__}: {e}')
        return 1
    finally:
        config.DATABASE_PATH = original

    return 0


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser(description='生成打包用种子数据库')
    ap.add_argument('--variant', choices=sorted(VARIANTS.keys()),
                    default='defense',
                    help='defense=答辩包（带演示岗位）；user=用户包（岗位库为空）')
    args = ap.parse_args()
    sys.exit(main(args.variant))
