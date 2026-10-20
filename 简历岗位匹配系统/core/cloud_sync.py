# -*- coding: utf-8 -*-
"""
core/cloud_sync.py —— 云端数据同步（可选增强模块 M6）

【这个模块是可选的，不是系统的必需依赖】
系统的主存储仍然是本地 SQLite，云端只做「可选的数据同步」。
这样设计的原因见文件末尾的设计说明。

功能：
1. 从云端拉取岗位数据，合并到本地数据库
2. 把本地匹配记录上传到云端（数据统计）
3. 断线时自动跳过，不影响主流程

【为什么不做成"纯云数据库"？】
答辩现场的核心风险是演示失败。若数据只存云端，以下任一情况都会让系统当场不可用：
  1. 演示电脑网络不稳定或临时断网
  2. 云服务商限流 / 免费额度耗尽
  3. 免费实例因闲置被自动暂停（Supabase 免费版 7 天不活动即暂停）
  4. 账号被风控或服务区域故障

而原始需求明确要求「打包到演示电脑上能够本地运行」。
因此本系统采用「本地主存储 + 云端可选同步」的双模架构：
  断网 → 本地 SQLite 正常工作，演示不受影响
  有网 → 可选从云端同步岗位数据，实现数据更新与多端共享

【答辩时的表述】
「系统采用本地优先（Local-First）的双模存储架构：本地 SQLite 作为主存储保证离线可用性，
云端数据库作为可选的数据同步层用于岗位库更新与多端访问。
这一设计优先保证了演示环境的可靠性，同时预留了数据共享的扩展能力。」
"""

import os
import json
import sys
import requests

# 允许直接以 `python core/cloud_sync.py` 方式运行
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import BASE_DIR

# 云端同步配置文件（不填则该功能自动禁用）
CLOUD_CONFIG_PATH = os.path.join(BASE_DIR, 'cloud_config.json')

# 请求超时（秒）——设短一点，避免拖慢主流程
REQUEST_TIMEOUT = 10


def _load_cloud_config():
    """
    读取云端配置。
    配置不存在或格式错误时返回 None，表示云端功能未启用。
    """
    if not os.path.exists(CLOUD_CONFIG_PATH):
        return None
    try:
        with open(CLOUD_CONFIG_PATH, 'r', encoding='utf-8') as f:
            cfg = json.load(f)
        if not cfg.get('enabled'):
            return None
        if not cfg.get('url') or not cfg.get('key'):
            return None
        return cfg
    except (json.JSONDecodeError, OSError):
        return None


def is_cloud_enabled():
    """云端同步是否已启用。页面可据此显示状态徽标。"""
    return _load_cloud_config() is not None


def _headers(cfg):
    """构造请求头。"""
    headers = {'Content-Type': 'application/json'}
    if cfg.get('token'):
        headers['Authorization'] = f'Bearer {cfg["token"]}'
    elif cfg.get('key'):
        headers['apikey'] = cfg['key']
    return headers


def fetch_jobs_from_cloud():
    """
    从云端拉取岗位数据。

    返回:
        (success: bool, message: str, jobs: list)
        成功时 jobs 是岗位字典列表，失败时 jobs 为空列表
    """
    cfg = _load_cloud_config()
    if not cfg:
        return False, '云端同步未配置', []

    url = cfg['url'].rstrip('/') + '/rest/v1/jobs'
    params = {'select': '*', 'limit': cfg.get('limit', 500)}

    try:
        resp = requests.get(url, headers=_headers(cfg), params=params,
                            timeout=REQUEST_TIMEOUT)
        if resp.status_code != 200:
            return False, f'云端返回状态码 {resp.status_code}', []
        data = resp.json()
        if not isinstance(data, list):
            return False, '云端返回数据格式异常', []
        return True, f'成功获取 {len(data)} 条岗位', data
    except requests.exceptions.Timeout:
        return False, '云端请求超时（已跳过，不影响本地功能）', []
    except requests.exceptions.RequestException as e:
        return False, f'云端连接失败：{type(e).__name__}', []


def sync_jobs_to_local():
    """
    把云端岗位数据合并到本地数据库。

    合并策略：按 (position, company) 判断是否已存在，存在则跳过。
    这样可以反复执行而不会产生重复数据（幂等）。

    返回:
        (success, message, new_count)
    """
    from core.database import get_connection

    ok, msg, cloud_jobs = fetch_jobs_from_cloud()
    if not ok:
        return False, msg, 0

    conn = get_connection()
    cursor = conn.cursor()
    new_count = 0

    for job in cloud_jobs:
        position = job.get('position')
        if not position:
            continue

        cursor.execute('SELECT id FROM jobs WHERE position = ? AND IFNULL(company, "") = ?',
                       (position, job.get('company') or ''))
        if cursor.fetchone():
            continue

        # 云端返回的 skills 字段可能是 JSON 字符串，也可能已经是列表
        for key in ['skills_required', 'skills_optional']:
            val = job.get(key)
            if isinstance(val, list):
                job[key] = json.dumps(val, ensure_ascii=False)
            elif val is None:
                job[key] = '[]'

        cursor.execute('''
            INSERT INTO jobs (company, position, category, city, salary_min, salary_max,
                              education, experience, skills_required, skills_optional,
                              description, source)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            job.get('company', ''), position, job.get('category', ''),
            job.get('city', ''), job.get('salary_min'), job.get('salary_max'),
            job.get('education', ''), job.get('experience', ''),
            job.get('skills_required', '[]'), job.get('skills_optional', '[]'),
            job.get('description', ''), job.get('source', '云端同步'),
        ))
        new_count += 1

    conn.commit()
    conn.close()
    return True, f'同步完成，新增 {new_count} 条岗位', new_count


def upload_match_record(record):
    """
    把一条匹配记录上传到云端（用于数据统计）。

    失败不影响主流程，静默返回 False。
    """
    cfg = _load_cloud_config()
    if not cfg:
        return False

    url = cfg['url'].rstrip('/') + '/rest/v1/match_records'
    try:
        resp = requests.post(url, headers=_headers(cfg), json=record,
                             timeout=REQUEST_TIMEOUT)
        return resp.status_code in (200, 201)
    except requests.exceptions.RequestException:
        return False


if __name__ == '__main__':
    print('云端同步状态:', '已启用' if is_cloud_enabled() else '未配置（不影响本地功能）')
    if is_cloud_enabled():
        ok, msg, jobs = fetch_jobs_from_cloud()
        print(f'拉取结果: {msg}')
