# -*- coding: utf-8 -*-
"""
tools/shoot_report.py —— 生成一份真实报告数据并截图

【为什么需要单独一个脚本】
报告页的数据来自真实的匹配结果（resume_cache），不能像其它页那样
直接访问 URL 截图。而且 /api/match 返回的是**给外部调用用的简化格式**
（扁平的 final_score / dimensions），报告页模板要的是**完整嵌套格式**
（r.fused.final_score / r.fused.dimensions.rule 等）—— 两者结构不同，
不能直接塞。

所以这里走**和用户实际使用完全一样的路径**：
  1. POST /match/ 表单 → 拿到 task_id
  2. 轮询 /api/match/progress?task_id=... 直到完成
  3. 拿到 report_token
  4. 打开 /report?token=... 截图

【用法】
    venv\\Scripts\\python.exe tools\\shoot_report.py
"""

import os
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)
sys.path.insert(0, os.path.join(BASE_DIR, 'tools'))

SHOTS_DIR = os.path.join(BASE_DIR, 'tools', 'p4_shots')

# 一段够长的简历文本（保证能抽出教育/实习/项目/技能）
RESUME_TEXT = """
罗韬 男 19岁 广州
教育背景：广州工程技术职业学院 软件技术专业 大专 2023.09-2026.06
主修课程：Python 程序设计、数据库原理、Web 前端、数据结构

实习经历：
2025.07-2025.09  影刀机器人实习
负责电商对账流程自动化，使用 Python 编写采集脚本，搭建影刀 RPA 流程完成 3 条电商对账流程自动化，
日均处理订单 2000 条，效率提升 40%。使用 Selenium 实现网页数据采集。

2024.07-2024.08  广州某信息科技公司 数据处理实习生
使用 Python + pandas 处理每日运营数据，完成文档抽取与报表生成，
编写 SQL 查询语句完成 MySQL 基础增删改查，输出日报周报。

项目经历：
校园二手交易平台（2025.03-2025.05）
使用 Python Flask 搭建后端，MySQL 数据库存储商品与订单信息，
实现用户注册登录、搜索、发布与交易流程。

技能清单：
Python、Flask、MySQL、pandas、Selenium、影刀 RPA、uibo、爬虫、数据采集、文档抽取、流程自动化、Git
"""


def main():
    import webview
    from app import app
    from launcher import (APP_TITLE, MIN_WINDOW_SIZE, WINDOW_BG, WINDOW_SIZE,
                          WindowApi, apply_window_corner, find_free_port,
                          start_server, wait_until_ready)
    from shoot_cdp import _find_cdp_target, _cdp_capture

    port = find_free_port(5000)
    server, _t = start_server(port)
    if not wait_until_ready(port):
        print('[FAIL] 服务未就绪')
        return 1
    base = f'http://127.0.0.1:{port}'
    print(f'[服务] {base}')

    # ---- 1. 走真实流程：POST /match/run → task_id ----
    token = None
    with app.test_client() as client:
        # job_ids 是表单数组（request.form.getlist），
        # 用 data={'job_ids': ['1','2','3','4']} 传，不能用逗号分隔的字符串
        resp = client.post('/match/run', data={
            'resume_text': RESUME_TEXT,
            'job_ids': ['1', '2', '3', '4'],
            'filename': '罗韬简历.pdf',
        }, follow_redirects=False)
        print(f'[匹配] 状态={resp.status_code} Location={resp.headers.get("Location", "")[:120]}')

        # 从跳转地址里取 task_id
        loc = resp.headers.get('Location', '')
        task_id = ''
        if 'task_id=' in loc:
            task_id = loc.split('task_id=')[1].split('&')[0]
        print(f'[匹配] task_id={task_id}')

        # ---- 2. 轮询直到完成 ----
        if task_id:
            deadline = time.time() + 180
            while time.time() < deadline:
                pr = client.get(f'/api/match/progress?task_id={task_id}')
                d = pr.get_json()
                st = d.get('status')
                print(f'  进度: {st} · {d.get("message", "")}')
                if st == 'done':
                    token = d.get('report_token')
                    break
                if st == 'error':
                    print('[FAIL] 匹配出错:', d.get('error'))
                    break
                time.sleep(2.0)

    if not token:
        print('[FAIL] 没拿到 report_token')
        server.shutdown()
        return 1
    print(f'[匹配] 完成 report_token={token}')

    # ---- 3. 等待页截图 ----
    # 等待页需要真实的 task_id（/match/waiting?task_id=xxx），
    # 这里造一个进行中的任务，让它停在「AI 语义通道」阶段。
    from core import match_progress
    tid = match_progress.create_task(
        total_jobs=4,
        job_names=['Cocos游戏开发工程师', 'GEO网络优化师',
                   'RPA开发工程师', 'RPA开发工程师（系统集成方）'],
    )
    match_progress.update(tid, stage='llm',
                          stage_text='正在评估 3 / 4 个岗位',
                          progress=72,
                          message='正在评估 3 / 4 个岗位',
                          current_job='RPA 开发工程师 · AI 语义通道')

    # ---- 4. 开窗截图 ----
    webview.settings['REMOTE_DEBUGGING_PORT'] = 9333

    api = WindowApi(None)
    window = webview.create_window(
        APP_TITLE, f'{base}/report?token={token}', js_api=api,
        width=WINDOW_SIZE[0], height=WINDOW_SIZE[1], min_size=MIN_WINDOW_SIZE,
        frameless=True, easy_drag=False, shadow=True,
        background_color=WINDOW_BG, resizable=True, text_select=True,
    )
    api._window = window

    state = {'done': False, 'phase': 0}

    def on_loaded(window, *args):
        if state['done']:
            return
        state['done'] = True
        time.sleep(4.0)
        try:
            tgt = _find_cdp_target(9333)
            out = os.path.join(SHOTS_DIR, 'p4-report.png')
            size = _cdp_capture(tgt['webSocketDebuggerUrl'], out)
            print(f'  [OK] 诊断报告  {size} bytes -> {out}')

            out2 = os.path.join(SHOTS_DIR, 'p4-report-full.png')
            size2 = _cdp_capture(tgt['webSocketDebuggerUrl'], out2, full_page=True)
            print(f'  [OK] 诊断报告整页  {size2} bytes -> {out2}')

            # 切到等待页再截
            # 【关键】导航后不能立刻用旧的 CDP target 截图 ——
            # 旧 target 还指着报告页，截图会拍到导航过渡态（404 页面）。
            # 要等新 target 的 URL 变成等待页，再抓。
            window.evaluate_js(f"location.href = '/match/waiting?task_id={tid}'")
            deadline = time.time() + 20
            tgt2 = None
            while time.time() < deadline:
                time.sleep(1.0)
                try:
                    cand = _find_cdp_target(9333)
                except Exception:
                    continue
                if 'waiting' in (cand.get('url') or ''):
                    tgt2 = cand
                    break
            if tgt2 is None:
                print('  [WARN] 没等到等待页的 CDP target')
                tgt2 = _find_cdp_target(9333)
            else:
                time.sleep(2.0)
            out3 = os.path.join(SHOTS_DIR, 'p4-waiting.png')
            size3 = _cdp_capture(tgt2['webSocketDebuggerUrl'], out3)
            print(f'  [OK] 等待页  {size3} bytes -> {out3}')
        except Exception as e:
            print(f'  [FAIL] 截图失败：{e}')
        time.sleep(0.4)
        try:
            window.destroy()
        except Exception:
            pass

    window.events.before_show += lambda w, *a: apply_window_corner(w, 3)
    window.events.loaded += on_loaded

    webview.start(gui='edgechromium')
    server.shutdown()
    return 0


if __name__ == '__main__':
    sys.exit(main())
