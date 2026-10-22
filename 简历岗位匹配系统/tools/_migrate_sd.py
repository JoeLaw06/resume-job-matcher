# -*- coding: utf-8 -*-
"""
tools/_migrate_sd.py —— P6 改版：把剩余页面迁到 Radiant 风格（sd-theme）

【做什么】
对 resume / match / jobs / job_detail / about 五个页面：
    1. body 的 class 从 mac-theme 换成 sd-theme
    2. 删除旧的 .mac-page 包装，换成 .sd-page
    3. 旧深蓝页头 → .sd-topbar 形态（标题 + 副标题）
    4. 旧的 .footer → .sd-win-foot

【为什么用脚本】
5 个页面结构一致（nav_bar → main → footer），手工改容易漏，
而且下次再加页面又得重来一遍。脚本改完会逐页校验标签配对。

【幂等】
已迁移过的页面会跳过 —— 靠检测 body 是否已带 sd-theme 判断。
"""

import io
import os
import re
import sys

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TPL = os.path.join(BASE_DIR, 'templates')

# 每页的标题与副标题
PAGE_META = {
    'resume.html':     ('简历录入与文本解析', '上传或粘贴简历，查看解析与结构化抽取结果'),
    'match.html':      ('智能匹配诊断', '双通道评分：TF-IDF 规则算法 + 大模型语义理解'),
    'jobs.html':       ('岗位库', '真实招聘岗位，可按类别与关键词检索'),
    'job_detail.html': (None, '岗位详情 · 硬性条件与技能要求'),
    'about.html':      ('系统说明', '设计思路 · 技术选型 · 关键取舍'),
}


def migrate(filename):
    path = os.path.join(TPL, filename)
    src = io.open(path, encoding='utf-8').read()

    if 'class="sd-theme"' in src:
        print(f'  [SKIP] {filename} 已迁移')
        return False

    # ---- 1. body class ----
    src = src.replace('<body class="mac-theme">', '<body class="sd-theme">', 1)
    if 'class="sd-theme"' not in src:
        print(f'  [FAIL] {filename} 找不到 body class')
        return False

    # ---- 2. 标题栏文案统一（效果图三张图都是应用名）----
    src = re.sub(r"\{\{ title_bar\('[^']*'\) \}\}", "{{ title_bar('简历岗位匹配诊断系统') }}", src)

    # ---- 3. .mac-page → .sd-page ----
    src = src.replace('<div class="mac-page">', '<div class="sd-page">')
    src = src.replace('</div>\n    </body>', '</div>\n    </body>')  # 结构不变

    # ---- 4. 旧深蓝页头 → .sd-topbar ----
    #    原结构：
    #        <header class="header">
    #            <div class="header-inner">
    #                <h1>标题</h1>
    #                <p class="subtitle">副标题</p>
    #            </div>
    #        </header>
    #    新结构（照效果图 a-report.html 的 .topbar）：
    #        <div class="sd-topbar">
    #            <h1>标题 <span>· 副标题</span></h1>
    #        </div>
    title, subtitle = PAGE_META.get(filename, (None, None))
    if title is not None:
        topbar = (
            '    <div class="sd-topbar">\n'
            '        <h1>%s <span>· %s</span></h1>\n'
            '    </div>\n' % (title, subtitle)
        )
    else:
        # job_detail 的标题含变量
        topbar = (
            '    <div class="sd-topbar">\n'
            '        <h1>{{ job.position }} <span>· 岗位详情 · 硬性条件与技能要求</span></h1>\n'
            '    </div>\n'
        )

    m = re.search(r'\n    <header class="header">.*?</header>\n', src, flags=re.S)
    if m:
        src = src[:m.start()] + '\n' + topbar + src[m.end():]
    else:
        # 旧页头已在上一轮删除，改为在 main 之前插入
        src = src.replace('    <div class="sd-page">\n',
                          '    <div class="sd-page">\n' + topbar, 1)

    # ---- 5. 旧页脚 → .sd-win-foot ----
    src = re.sub(
        r'<footer class="footer">\s*<p>(.*?)</p>\s*</footer>',
        r'<footer class="sd-win-foot">\1</footer>',
        src, flags=re.S)

    # ---- 6. 旧的 .page-title / .page-subtitle 移除（已在 topbar 里）----
    src = re.sub(r'\n *<h1 class="page-title">.*?</h1>', '', src, flags=re.S)
    src = re.sub(r'\n *<p class="page-subtitle">.*?</p>', '', src, flags=re.S)

    # ---- 7. 校验 ----
    checks = {
        'div 配对': len(re.findall(r'<div\b', src)) == len(re.findall(r'</div>', src)),
        'main 配对': src.count('<main') == src.count('</main>'),
        'footer 配对': src.count('<footer') == src.count('</footer>'),
        'sd-page 存在': src.count('<div class="sd-page">') == 1,
        'topbar 存在': src.count('<div class="sd-topbar">') == 1,
        '旧 header 已删': '<header class="header">' not in src,
        '旧 page-title 已删': 'page-title' not in src,
        '旧 footer 已改': '<footer class="footer">' not in src,
    }
    bad = [k for k, v in checks.items() if not v]
    if bad:
        print(f'  [FAIL] {filename} 校验未过：{bad}')
        print(f'         div 开 {len(re.findall(r"<div\\b", src))} / 闭 {len(re.findall(r"</div>", src))}')
        print('       （未写入，请检查）')
        return False

    io.open(path, 'w', encoding='utf-8').write(src)
    print(f'  [OK] {filename} 已迁移')
    return True


def main():
    print('P6 改版：批量迁移页面到 Radiant 风格（sd-theme）')
    ok = 0
    for filename in sorted(os.listdir(TPL)):
        if not filename.endswith('.html'):
            continue
        if filename in ('index.html', 'waiting.html', 'report.html', 'nav.html', 'sample.html'):
            continue  # 已手工改好
        if migrate(filename):
            ok += 1
    print(f'\n共迁移 {ok} 个页面')
    return 0


if __name__ == '__main__':
    sys.exit(main())
