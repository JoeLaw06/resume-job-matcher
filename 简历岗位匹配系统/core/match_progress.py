# -*- coding: utf-8 -*-
"""
core/match_progress.py —— 匹配任务的进度追踪

【为什么需要】
v2.0 提示词让 AI 通道的单次调用从 5~14 秒涨到 36~46 秒
（逐条核验必须让模型输出更多内容，这是分析质量换来的代价）。
一次匹配勾 3~6 个岗位，浏览器要等 40 秒以上才拿到响应 ——
用户会以为页面卡死。

解法：把匹配改成**异步**：
    /match/run  → 立刻返回「任务已启动」+ 跳转等待页
    后台线程    → 实际做匹配，全程更新进度
    等待页      → 轮询 /api/match/progress，显示当前在做什么
    完成后      → 跳转报告页

【进度存在哪】
服务端内存（模块级 dict），不是 session：
    · 进度数据有「正在评估第几个岗位」这类信息，量小但更新频繁
    · 放 session 每次轮询都要重新序列化，反而更慢
    · 放内存是单进程演示场景的合理选择

【为什么要用「任务 id」而不是直接用 session】
同一浏览器可能开多个标签跑不同任务，用 task_id 区分更稳；
也让前端能明确知道轮询的是哪个任务。
"""

import threading
import time
import uuid

# 任务表：task_id -> 进度 dict
# 加锁是因为后台线程写、前端读，属于典型的跨线程共享状态。
_tasks = {}
_lock = threading.Lock()

# 保留的最大任务数：超过就清掉最旧的，防止长时间运行内存堆积
_MAX_TASKS = 20


def create_task(total_jobs, job_names=None):
    """创建一个匹配任务，返回 task_id。"""
    task_id = uuid.uuid4().hex
    now = time.time()
    with _lock:
        _prune_locked()
        _tasks[task_id] = {
            'id': task_id,
            'status': 'running',        # running / done / error
            'stage': 'starting',        # 当前阶段标识
            'stage_text': '正在准备…',   # 阶段的中文说明（给用户看）
            'total': total_jobs,
            'completed': 0,             # 已完成岗位数
            'current_job': '',          # 正在评估的岗位名
            'job_names': job_names or [],
            'started_at': now,
            'updated_at': now,
            'finished_at': None,
            'error': '',
            'report_token': '',         # 完成后的报告 token，供前端跳转
        }
    return task_id


def update(task_id, **fields):
    """更新任务进度。"""
    with _lock:
        t = _tasks.get(task_id)
        if not t:
            return
        t.update(fields)
        t['updated_at'] = time.time()


def get(task_id):
    """读取任务状态；不存在返回 None。"""
    with _lock:
        t = _tasks.get(task_id)
        return dict(t) if t else None


def finish(task_id, report_token=''):
    """标记任务完成。"""
    with _lock:
        t = _tasks.get(task_id)
        if not t:
            return
        t['status'] = 'done'
        t['stage'] = 'done'
        t['stage_text'] = '诊断完成，正在生成报告…'
        t['report_token'] = report_token
        t['finished_at'] = time.time()
        t['updated_at'] = t['finished_at']


def fail(task_id, error):
    """标记任务失败。"""
    with _lock:
        t = _tasks.get(task_id)
        if not t:
            return
        t['status'] = 'error'
        t['stage'] = 'error'
        t['stage_text'] = '匹配过程出错'
        t['error'] = str(error)[:300]
        t['finished_at'] = time.time()
        t['updated_at'] = t['finished_at']


def _prune_locked():
    """清理过多的旧任务（调用方必须已持有锁）。"""
    if len(_tasks) <= _MAX_TASKS:
        return
    # 按创建时间排序，删掉最旧的
    ordered = sorted(_tasks.items(), key=lambda kv: kv[1]['started_at'])
    for tid, _ in ordered[:len(_tasks) - _MAX_TASKS]:
        _tasks.pop(tid, None)


def elapsed(task_id):
    """已用秒数。"""
    t = get(task_id)
    if not t:
        return 0
    end = t.get('finished_at') or time.time()
    return int(end - t['started_at'])
