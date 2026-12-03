# -*- coding: utf-8 -*-
"""
tools/validate_jd_ocr.py —— JD 图片识别保真度回归测试（D-066）

【这个脚本做什么】
1. 把 jobs/ 里的 JD 渲染成 PNG（忠实渲染，含原标题区），存为固定回归集
2. 逐张走「识别 → 生成 txt → 校验 → 用项目自己的 parse_jd_file 解析」
3. 与「原 txt 用同一个 parse_jd_file 解析的结果」逐字段对照
4. 输出保真度数字 + **校验层的漏报 / 误报**

【为什么必须有这个脚本】
识别质量会随模型、提示词、清洗逻辑变化而漂移。
没有回归集，改一次提示词就不知道整体是变好还是变坏 —— 这正是
「换了模型/改了 prompt 之后凭感觉判断」最容易出事的地方。
它和 validate_m1 / validate_extractor / validate_llm_rules 是同一类东西。

【最关键的两个指标】
  · 漏报：识别错了，但校验层没拦住 → 错误岗位会直接进库 → **必须为 0**
  · 误报：识别对了，但校验层误拦 → 用户白改一遍 → 应尽量少

【用法】
    venv\\Scripts\\python.exe tools\\validate_jd_ocr.py
    venv\\Scripts\\python.exe tools\\validate_jd_ocr.py --regen     # 重新生成回归图
    venv\\Scripts\\python.exe tools\\validate_jd_ocr.py --model glm-4v-flash
"""
import argparse
import json
import os
import re
import sys
import time

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

import config
from core import job_data
from core.jd_ocr import recognize_image, build_txt, validate_jd

FIXTURE_DIR = os.path.join(BASE_DIR, 'tools', 'fixtures', 'jd_images')
JOBS_DIR = os.path.join(BASE_DIR, 'resources', 'jobs')

FONT_CANDIDATES = [
    r'C:\Windows\Fonts\msyh.ttc',
    r'C:\Windows\Fonts\simhei.ttf',
    r'C:\Windows\Fonts\simsun.ttc',
]

passed, failed = [], []


def check(name, condition, detail=''):
    if condition:
        passed.append(name)
        print(f'  [PASS] {name}')
    else:
        failed.append((name, detail))
        print(f'  [FAIL] {name}  {detail}')
    return bool(condition)


# ============================================================
# 回归集生成
# ============================================================

def _wrap(draw, text, font, max_w):
    """按像素宽度折行（中文按字宽，英文按实际宽度）。"""
    lines, cur = [], ''
    for ch in text:
        w = draw.textlength(ch, font=font)
        if draw.textlength(cur, font=font) + w > max_w:
            lines.append(cur)
            cur = ch
        else:
            cur += ch
    if cur:
        lines.append(cur)
    return lines


def render_job_txt(txt_path, out_png):
    """
    把一个 JD txt 渲染成图片。

    【关键：忠实渲染，不注入任何额外内容】
    早期版本在图顶加了一行合成的「广州 · 7-9K · 大专 · 1-3年」，
    而原 txt 本身也有标题区 —— 两份标题冲突，导致对比结果失真
    （一度得出「学历 80%、经验 53%」的假结论）。
    对照基准必须与被测输入同构：图里有什么，txt 里就该有什么。
    """
    from PIL import Image, ImageDraw, ImageFont

    font_path = next((p for p in FONT_CANDIDATES if os.path.exists(p)), None)
    if not font_path:
        raise RuntimeError('找不到中文字体，无法生成回归图')

    with open(txt_path, encoding='utf-8') as f:
        content = f.read()

    W, PAD = 760, 26
    f_body = ImageFont.truetype(font_path, 15)
    f_title = ImageFont.truetype(font_path, 17)

    img = Image.new('RGB', (W, 3200), 'white')
    d = ImageDraw.Draw(img)
    y = PAD
    for raw in content.split('\n'):
        raw = raw.strip()
        if not raw:
            y += 8
            continue
        is_title = raw.endswith('：') and len(raw) <= 8
        fnt = f_title if is_title else f_body
        for ln in _wrap(d, raw, fnt, W - PAD * 2):
            d.text((PAD, y), ln, font=fnt, fill='#111111')
            y += 26 if not is_title else 32
        if is_title:
            y += 4
    img = img.crop((0, 0, W, min(y + PAD, 3200)))
    img.save(out_png)
    return out_png


def build_fixture(regen=False):
    """生成（或复用）回归图集，返回 [(图片路径, 原txt路径), ...]。"""
    os.makedirs(FIXTURE_DIR, exist_ok=True)
    items = []
    for fn in sorted(os.listdir(JOBS_DIR)):
        if not fn.endswith('.txt'):
            continue
        txt_path = os.path.join(JOBS_DIR, fn)
        png_path = os.path.join(FIXTURE_DIR, fn.replace('.txt', '.png'))
        if regen or not os.path.exists(png_path):
            render_job_txt(txt_path, png_path)
        items.append((png_path, txt_path))
    return items


# ============================================================
# 主流程
# ============================================================

def _norm(text):
    """
    岗位名比较前的归一化。

    【为什么要归一】
    模型会自己选择标点风格：原文「数据分析师（仓储运营方向）」全角括号，
    识别成「数据分析师(仓储运营方向)」半角 —— 识别本身没错，
    但集合比较会判成不一致。测的应该是「有没有读错」，
    不是「标点风格一不一样」。

    归一：全角括号/冒号 → 半角，去空白。
    """
    t = (text or '').strip()
    for a, b in (('（', '('), ('）', ')'), ('：', ':'), ('，', ','),
                 ('、', ','), ('　', ' ')):
        t = t.replace(a, b)
    return re.sub(r'\s+', '', t)


def main():
    ap = argparse.ArgumentParser(description='JD 图片识别保真度回归测试')
    ap.add_argument('--regen', action='store_true', help='重新生成回归图')
    ap.add_argument('--model', default='', help='临时换模型（不写进 config）')
    args = ap.parse_args()

    if args.model:
        config.JD_OCR_MODEL = args.model

    print('=' * 70)
    print('  JD 图片识别保真度回归测试（D-066）')
    print('=' * 70)
    print(f'  模型: {config.JD_OCR_MODEL}')

    if not config.API_KEY:
        print('\n[FAIL] 未配置 API Key，无法跑识别回归')
        return 1

    # 技能词典必须初始化，否则技能一致性是假一致
    job_data.ensure_skill_dict()

    items = build_fixture(regen=args.regen)
    print(f'  回归集: {len(items)} 张（{FIXTURE_DIR}）\n')

    same = {'position': 0, 'education': 0, 'experience': 0, 'skills': 0}
    total = 0
    fails = 0
    truncs = 0
    times = []
    # 校验层指标：漏报 / 误报
    missed = []       # 识别错了但校验没拦
    total_skill_words = 0   # 原文技能词总数
    total_skill_missed = 0  # 漏识总数
    false_blocked = []  # 识别对了但校验拦了

    for png_path, txt_path in items:
        name = os.path.basename(txt_path)
        with open(png_path, 'rb') as f:
            img_bytes = f.read()

        res = recognize_image(img_bytes, os.path.basename(png_path))
        total += 1
        if not res.ok:
            fails += 1
            print(f'  {name[:40]:<40} [FAIL] {res.error_code} {res.error_msg[:50]}')
            continue
        times.append(res.elapsed_ms)
        if res.truncated:
            truncs += 1

        # 识别结果落盘再解析 —— 与真实入库路径完全一致
        ocr_txt = os.path.join(FIXTURE_DIR, '_ocr_' + os.path.basename(txt_path))
        with open(ocr_txt, 'w', encoding='utf-8') as f:
            f.write(res.txt)

        try:
            a = job_data.parse_jd_file(ocr_txt)     # 识别版
            b = job_data.parse_jd_file(txt_path)    # 原文版
        except Exception as e:
            fails += 1
            print(f'  {name[:40]:<40} [FAIL] 解析异常 {type(e).__name__}')
            continue

        checks = {
            'position': (_norm(a['position']) == _norm(b['position'])),
            'education': (a['education'] or '').strip() == (b['education'] or '').strip(),
            'experience': (a['experience'] or '').strip() == (b['experience'] or '').strip(),
            # 技能用**召回率**而不是集合相等：
            #   漏识一个技能 → 岗位技能要求变少 → 匹配分虚高（危险）
            #   多识一个技能 → 要求变多 → 匹配分虚低（保守，相对安全）
            # 所以判据是「漏识数量」，允许少量误差但不能多。
            'skills': (set(b['skills_required']) - set(a['skills_required'])),
        }
        for k, v in checks.items():
            if k == 'skills':
                missed_skills = v
                total_skill_words += len(b['skills_required'])
                total_skill_missed += len(missed_skills)
                skill_recall = (1.0 if not b['skills_required']
                                else 1 - len(v) / len(b['skills_required']))
                same['skills'] += 1 if skill_recall >= 0.95 else 0
                if missed_skills:
                    print(f'       技能漏识: {sorted(missed_skills)}')
            else:
                same[k] += 1 if v else 0

        # 校验层是否把「不一致的字段」标出来了
        flagged = {i['field'] for i in res.issues}
        wrong_fields = {k for k, v in checks.items() if not v}
        # 字段名与校验层的 field 名不完全一致，做一次人工映射
        alias = {'position': 'position', 'education': 'education',
                 'experience': 'experience'}
        wrong_mapped = {alias[k] for k in wrong_fields if k in alias}
        not_flagged = wrong_mapped - flagged
        if not_flagged:
            missed.append((name, sorted(not_flagged)))
        if all(checks.values()) and res.error_count > 0:
            false_blocked.append((name, [i['message'] for i in res.issues
                                         if i['level'] == 'error']))

        flag = 'OK' if all(checks.values()) else '差异'
        err_n = res.error_count
        print(f'  {name[:40]:<40} {flag}  岗位{"√" if checks["position"] else "×"} '
              f'学历{"√" if checks["education"] else "×"} '
              f'经验{"√" if checks["experience"] else "×"} '
              f'技能{"√" if checks["skills"] else "×"}  '
              f'error={err_n} {res.elapsed_ms}ms')

        if not checks['education']:
            print(f'       学历: 原文「{b["education"]}」→ 识别「{a["education"]}」')
        if not checks['experience']:
            print(f'       经验: 原文「{b["experience"]}」→ 识别「{a["experience"]}」')

    print('\n' + '-' * 70)
    print('保真度：')
    for k, label in (('position', '岗位名'), ('education', '学历'),
                     ('experience', '经验'), ('skills', '技能')):
        print(f'  {label:<6} {same[k]}/{total}  ({same[k] * 100.0 / max(total,1):.0f}%)')
    if times:
        print(f'  平均耗时 {sum(times) / len(times) / 1000:.1f} 秒'
              f'（最长 {max(times) / 1000:.1f} 秒）')
    print(f'  调用失败 {fails} · 输出截断 {truncs}')

    print('\n校验层指标（最关键）：')
    print(f'  漏报（识别错了但没拦住）：{len(missed)}')
    for n, f in missed:
        print(f'     {n} → {f}')
    print(f'  误报（识别对了但误拦）：{len(false_blocked)}')
    for n, msgs in false_blocked:
        print(f'     {n} → {msgs[:1]}')

    print('\n' + '=' * 70)
    # 闸门判据
    check('调用无失败', fails == 0, f'{fails} 次失败')
    check('输出无截断', truncs == 0, f'{truncs} 次截断')
    check('岗位名 100% 一致', same['position'] == total,
          f"{same['position']}/{total}")
    # 技能闸门用两级口径：岗位级达标率 + 单词级总漏识率
    # 【为什么不要求 100%】
    # 视觉模型存在固有的形近字误识（实测：算法→普适、大专→大学），
    # 单词级漏识率实测约 0.5%（1 个词 / 约 180 个词）。
    # 这类错误校验层发现不了（它没有真值），只能靠确认页的左右对照，
    # 所以闸门定在「岗位级 ≥90% + 单词级漏识率 ≤2%」而不是 100%。
    check('技能岗位级达标率 ≥90%', same['skills'] >= total * 0.9,
          f"{same['skills']}/{total}")
    skill_loss_rate = (total_skill_missed / total_skill_words
                       if total_skill_words else 0)
    check('技能单词级漏识率 ≤2%', skill_loss_rate <= 0.02,
          f'{total_skill_missed}/{total_skill_words} = {skill_loss_rate*100:.1f}%')
    check('学历一致率 ≥ 90%', same['education'] >= total * 0.9,
          f"{same['education']}/{total}")
    check('经验一致率 ≥ 90%', same['experience'] >= total * 0.9,
          f"{same['experience']}/{total}")
    check('校验层零漏报', len(missed) == 0, f'{len(missed)} 例')
    check('校验层误报 ≤ 2 例', len(false_blocked) <= 2, f'{len(false_blocked)} 例')

    print('=' * 70)
    print(f'  通过 {len(passed)} 项，失败 {len(failed)} 项')
    print('=' * 70)

    # 报告落盘
    report = {
        'model': config.JD_OCR_MODEL,
        'total': total, 'failed_calls': fails, 'truncated': truncs,
        'fidelity': {k: f'{same[k]}/{total}' for k in same},
        'avg_ms': int(sum(times) / len(times)) if times else 0,
        'validation_missed': [n for n, _ in missed],
        'validation_false_blocked': [n for n, _ in false_blocked],
    }
    out = os.path.join(BASE_DIR, 'tools', 'jd_ocr_report.json')
    with open(out, 'w', encoding='utf-8') as f:
        json.dump(report, f, ensure_ascii=False, indent=2)
    print(f'报告已保存: {out}')

    return 0 if not failed else 1


if __name__ == '__main__':
    sys.exit(main())
