# -*- coding: utf-8 -*-
"""
tools/fix_legacy_resumes.py —— 修复 resumes 表的历史测试残留

【要修什么】
M2 接入生产链路（D-030）之前，resumes 表里留着 8 条手工造的测试记录：
    extract_method = 'manual'    ← 按 D-030 应为 'rule'（真实抽取）
    internship_months = 6        ← 写死的假值，不是抽取结果
    education / major = ''       ← 抽取字段没落库

这批数据是早期调试时反复粘贴同一份简历留下的，raw_text 还在，
所以可以用真实抽取器重算一遍，把结构化字段补齐。

【为什么不直接删掉这 8 行】
match_records 表里有 9 条记录，其 resume_id 指向 1~9。
删 resumes 的行会让这批匹配记录失去对应的简历，
报告页与数据统计都要跟着受影响。
所以按"就地重算"处理：数据变真，历史关系保留。

【幂等】
已重算过的记录（extract_method='rule' 且字段非空）会被跳过，
重复执行不会覆盖已有的正确抽取结果。

用法：
    venv\\Scripts\\python.exe tools\\fix_legacy_resumes.py
"""

import os
import sys
import json

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

from core.database import get_connection
from core.parser import split_sections
from core.resume_extractor import extract_resume_fields, to_db_fields


def needs_fix(row):
    """
    判断一条记录是否需要重算。

    条件：抽取方式不是 rule，或结构化字段明显缺失。
    """
    if row['extract_method'] != 'rule':
        return True
    if not row['education'] or not row['major']:
        return True
    if row['internship_months'] is None:
        return True
    return False


def main():
    conn = get_connection()
    cursor = conn.cursor()
    cursor.execute('''
        SELECT id, filename, raw_text, education, major, graduation_year,
               internship_months, skills, projects, extract_method,
               school, edu_start, edu_end, skill_statements, internship_detail
        FROM resumes
    ''')
    columns = [d[0] for d in cursor.description]
    rows = [dict(zip(columns, r)) for r in cursor.fetchall()]

    fixed = 0
    skipped = 0
    for row in rows:
        if not needs_fix(row):
            skipped += 1
            continue

        raw_text = row['raw_text'] or ''
        if not raw_text.strip():
            print(f'  [跳过] id={row["id"]} raw_text 为空')
            continue

        try:
            fields = extract_resume_fields(raw_text, split_sections(raw_text))
            db_fields = to_db_fields(fields)
        except Exception as e:
            print(f'  [失败] id={row["id"]}: {type(e).__name__}: {e}')
            continue

        cursor.execute('''
            UPDATE resumes SET
                education = ?, major = ?, graduation_year = ?,
                internship_months = ?, skills = ?, projects = ?,
                extract_method = ?, school = ?, edu_start = ?, edu_end = ?,
                skill_statements = ?, internship_detail = ?
            WHERE id = ?
        ''', (
            db_fields['education'], db_fields['major'],
            db_fields['graduation_year'], db_fields['internship_months'],
            json.dumps(db_fields['skills'], ensure_ascii=False),
            json.dumps(db_fields['projects'], ensure_ascii=False),
            'rule',
            db_fields['school'], db_fields['edu_start'], db_fields['edu_end'],
            json.dumps(db_fields['skill_statements'], ensure_ascii=False),
            json.dumps(db_fields['internship_detail'], ensure_ascii=False),
            row['id'],
        ))
        fixed += 1
        detail = db_fields['internship_detail']
        print(f'  [重算] id={row["id"]} {row["filename"]} | '
              f'{db_fields["education"]}/{db_fields["major"]} | '
              f'实习{detail["total_months"]}月（{detail["source"]}）')

    conn.commit()

    print(f'\n完成：重算 {fixed} 条，跳过 {skipped} 条')

    # 复核
    cursor.execute('''
        SELECT id, filename, education, major, internship_months, extract_method
        FROM resumes ORDER BY id
    ''')
    print('\n--- 修复后的 resumes 表 ---')
    for r in cursor.fetchall():
        print(f'  id={r[0]:<3} {r[1]:<12} {r[2]:<4} {r[3]:<8} '
              f'实习{r[4]}月  方式={r[5]}')

    conn.close()


if __name__ == '__main__':
    main()
