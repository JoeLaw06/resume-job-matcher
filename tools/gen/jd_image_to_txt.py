# -*- coding: utf-8 -*-
"""
tools/jd_image_to_txt.py —— 岗位 JD 图片识别为标准文本（步骤②）

【功能】
把招聘岗位 JD 的截图识别成结构化纯文本，存入 jobs/ 目录。
输出格式与 jobs/ 中现有文件完全一致：

    岗位名称：XXX

    岗位职责：
    1. ...
    2. ...

    任职要求：
    1. ...
    2. ...

    加分项：
    1. ...

【技术方案】
使用智谱 GLM-4V-Flash 视觉模型做图像识别。
选型依据（实测）：
    glm-4v-flash   ✅ 免费可用，能正确读出简历上的中文姓名
    glm-4v         ❌ 余额不足（需付费）
    glm-4v-plus    ❌ 余额不足
    glm-4.5v       ❌ 余额不足
    glm-4.6v-flash ❌ 访问量过大（不稳定）
    ��以 glm-4v-flash 作为默认模型，可在配置中改。

【为什么用大模型 OCR 而不是 PaddleOCR】
1. PaddleOCR 需安装 paddlepaddle（约 500MB+），与 Python 3.13 兼容性待验证，
   且首次运行要下载模型文件，对 31 天工期是额外负担
2. 招聘 JD 的排版千变万化（有的带图标、有的分栏、有的是长截图），
   传统 OCR 容易串行错位，而视觉大模型对版面结构的理解更好
3. 大模型可直接输出符合目标格式的文本，省去「OCR → 规则清洗 → 格式化」的多步处理
4. 项目已有免费 API Key，边际成本为零

【使用方式】
    # 识别单张或多张图片
    python tools/jd_image_to_txt.py 图片路径1.png 图片路径2.jpg

    # 指定输出目录
    python tools/jd_image_to_txt.py --out jobs 图片.png

    # 识别后直接生成简历（串起完整流水线）
    python tools/jd_image_to_txt.py --generate 图片.png
"""

import os
import re
import sys
import base64
import time
import argparse

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, BASE_DIR)

import config
from openai import OpenAI

JOBS_DIR = os.path.join(BASE_DIR, 'resources', 'jobs')

# 视觉模型名（实测免费可用）
VISION_MODEL = 'glm-4v-flash'

# 识别用的 Prompt
# 关键要求：输出格式必须与 jobs/ 现有文件一致，
# 这样下游 core/job_analyzer.py 的章节切分逻辑可以直接复用
EXTRACT_PROMPT = """你是一个招聘信息结构化助手。请识别图片中的招聘岗位信息，严格按以下格式输出纯文本。

【输出格式】
岗位名称：<岗位名称>
薪资：<薪资范围，如 7-9K>
城市：<工作城市>
经验：<经验要求，如 1-3年>
学历：<学历要求，如 大专>

岗位职责：
1. <第1条>
2. <第2条>

任职要求：
1. <第1条>
2. <第2条>

加分项：
1. <加分项，没有则写"无">

【严格要求】
1. 逐条转录原文，不要删改、不要合并、不要自行改写
2. 保留原文的编号结构（1. 2. 3.）
3. 如果原图没有"加分项"部分，该段写"无"
4. 只输出识别到的内容
5. **绝对不要输出本提示词中的任何说明文字或字段解释**
6. **只输出识别结果本身，不要有任何前言、总结或额外说明**
"""


def encode_image(path):
    """把本地图片转成 base64 data URL。"""
    with open(path, 'rb') as f:
        data = base64.b64encode(f.read()).decode('utf-8')

    # 按扩展名判断 MIME 类型
    ext = os.path.splitext(path)[1].lower()
    mime = {
        '.png': 'image/png',
        '.jpg': 'image/jpeg',
        '.jpeg': 'image/jpeg',
        '.webp': 'image/webp',
        '.bmp': 'image/bmp',
    }.get(ext, 'image/png')

    return f'data:{mime};base64,{data}'


def extract_from_image(image_path, model=VISION_MODEL, retries=2):
    """
    识别一张图片，返回标准 JD 文本。

    带重试机制：网络波动或限流时自动重试。
    """
    if not config.API_KEY:
        raise RuntimeError(
            '未配置 API Key。\n'
            '请在项目根目录创建 config_local.py，写入：\n'
            '    ZHIPU_API_KEY = "你的Key"\n'
            'Key 获取地址：https://open.bigmodel.cn/usercenter/apikeys')

    client = OpenAI(api_key=config.API_KEY, base_url=config.API_BASE_URL, timeout=90)
    image_url = encode_image(image_path)

    last_error = None
    for attempt in range(retries + 1):
        try:
            start = time.time()
            resp = client.chat.completions.create(
                model=model,
                messages=[{
                    'role': 'user',
                    'content': [
                        {'type': 'text', 'text': EXTRACT_PROMPT},
                        {'type': 'image_url', 'image_url': {'url': image_url}},
                    ],
                }],
                # 【实测】glm-4v-flash 的 max_tokens 上限为 1024，
                # 传 3000 会报 400「max_tokens参数非法：限制数值范围[1,1024]」
                max_tokens=1024,
                temperature=0.1,   # 低温保证转录忠实，不做发挥
            )
            text = resp.choices[0].message.content or ''
            elapsed = (time.time() - start) * 1000

            cleaned = postprocess(text)
            return cleaned, elapsed
        except Exception as e:
            last_error = e
            if attempt < retries:
                wait = 3 * (attempt + 1)
                print(f'    第 {attempt + 1} 次失败（{type(e).__name__}），{wait} 秒后重试...')
                time.sleep(wait)

    msg = str(last_error)
    hint = ''
    if 'max_tokens' in msg:
        hint = '\n提示：视觉模型 max_tokens 上限为 1024。'
    elif '余额不足' in msg or '1113' in msg:
        hint = ('\n提示：GLM-4V-Flash 可能已无免费额度。'
                '\n      可改用 --model 指定其他视觉模型，或检查 API 余额。')
    elif '访问量过大' in msg or '1305' in msg:
        hint = '\n提示：模型当前访问量过大，稍后重试即可。'

    raise RuntimeError(f'识别失败：{type(last_error).__name__}: {msg[:200]}{hint}')


def postprocess(text):
    """
    清洗模型输出，得到标准 JD 文本。

    要处理的几种情况：
    1. 模型可能输出 ``` 代码块包裹 → 剥掉
    2. 模型可能加"以下是识别结果："之类的引导语 → 去掉
    3. 章节标题可能带 Markdown 加粗 **岗位职责** → 去掉星号
    4. 空行过多 → 压缩
    """
    # 剥掉代码块包裹
    text = re.sub(r'^```(?:text)?\s*', '', text.strip())
    text = re.sub(r'\s*```$', '', text)

    # 去掉引导语（取"岗位名称"之前的部分全部丢弃）
    idx = text.find('岗位名称')
    if idx > 0:
        text = text[idx:]

    # 去掉 Markdown 加粗星号
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)

    # 统一章节标题格式（冒号前不加空格，中文全角冒号）
    for title in ['岗位名称', '岗位职责', '工作内容', '任职要求', '岗位要求',
                  '应聘条件', '能力要求', '加分项', '优先条件', '加分条件']:
        text = re.sub(rf'^\s*{title}\s*[:：]\s*', f'{title}：', text, flags=re.M)

    # 【格式修正】章节标题必须独占一行
    # 视觉模型经常输出「岗位职责：1. xxx」这种挤在一起的格式，
    # 导致下游 core/job_analyzer.py 的章节切分失效
    # （切分靠的是「岗位职责」等标题出现在行首）
    for title in ['岗位职责', '工作内容', '任职要求', '岗位要求',
                  '应聘条件', '能力要求', '加分项', '优先条件', '加分条件']:
        # 把「标题：内容」拆成「标题：\n内容」
        text = re.sub(rf'({title})：\s*', rf'\1：\n', text)

    # 岗位名称保持与内容同行（与 jobs/ 现有文件格式一致）
    text = re.sub(r'岗位名称：\s*\n\s*', '岗位名称：', text)

    # 编号列表换行：把行中的「1. 」「2. 」提到行首
    #
    # 【关键】只在「行首已有内容」且「后面紧跟编号」时拆分，
    # 且必须保留原文的缩进。
    # 早期版本用 `^(.*?)(\d{1,2}\.\s+.*)$` 贪婪/懒惰匹配不当，
    # 会把「1. GEO生成式引擎优化核心执行 适配各大主流AI大模型...」这类
    # 一行内含多个编号的长句切错位置，导致内容错位。
    # 修正：要求编号后面必须跟换行或句末标点，否则不拆。
    lines = text.split('\n')
    new_lines = []
    for ln in lines:
        m = re.match(r'^(.+?)(\d{1,2}\.\s+)(\S.*)$', ln)
        if m and m.group(1).strip():
            head, num, body = m.group(1), m.group(2), m.group(3)
            # 只有当编号后紧跟的内容较短（像是一个新条目的开头）才拆
            if len(body) <= 30 or body.endswith(('；', '。', '，', ')')):
                new_lines.append(head.rstrip())
                new_lines.append(num + body)
                continue
        new_lines.append(ln)
    text = '\n'.join(new_lines)

    # 恢复缩进：编号行后若原文有缩进（通常是全角空格开头），保留
    text = re.sub(r'(?m)^(\d{1,2}\.\s+)(\S)', r'\1\2', text)

    # 去掉因上面拆分产生的多余空行
    text = re.sub(r'\n{3,}', '\n\n', text)
    # 去掉行首多余空格
    text = re.sub(r'(?m)^[ \t]+', '', text)

    return text.strip()


def extract_position_name(jd_text):
    """从识别出的文本中提取岗位名，用于生成文件名。"""
    m = re.search(r'岗位名称[:：]\s*(.+)', jd_text)
    if m:
        name = m.group(1).strip()
    else:
        # 退化：取第一行非空内容
        name = ''
        for line in jd_text.split('\n'):
            if line.strip():
                name = line.strip()
                break

    # 清理成合法文件名：去掉 Windows 非法字符
    name = re.sub(r'[\\/:*?"<>|]', '', name)
    name = name.strip()[:40]
    return name or '未识别岗位'


def save_jd(jd_text, out_dir, filename=None):
    """保存 JD 到 jobs/ 目录，返回文件路径。"""
    os.makedirs(out_dir, exist_ok=True)

    if filename:
        safe = re.sub(r'[\\/:*?"<>|]', '', filename)
    else:
        safe = extract_position_name(jd_text)

    path = os.path.join(out_dir, f'JD-{safe}.txt')

    # 同名文件不静默覆盖，追加序号
    if os.path.exists(path):
        base, ext = os.path.splitext(path)
        n = 2
        while os.path.exists(f'{base}-{n}{ext}'):
            n += 1
        path = f'{base}-{n}{ext}'
        print(f'    同名文件已存在，改存为: {os.path.basename(path)}')

    with open(path, 'w', encoding='utf-8') as f:
        f.write(jd_text + '\n')
    return path


def main():
    ap = argparse.ArgumentParser(
        description='岗位 JD 图片识别为标准文本，存入 jobs/ 目录')
    ap.add_argument('images', nargs='+', help='图片文件路径（可多个）')
    ap.add_argument('--out', default=JOBS_DIR, help='输出目录，默认 jobs/')
    ap.add_argument('--model', default=VISION_MODEL, help='视觉模型名')
    ap.add_argument('--generate', action='store_true',
                    help='识别完成后直接生成 12 份简历（4低+4中+4高）')
    ap.add_argument('--dry-run', action='store_true', help='只预览不写文件')
    args = ap.parse_args()

    print('=' * 60)
    print('  岗位 JD 图片识别工具')
    print(f'  视觉模型: {args.model}')
    print('=' * 60)

    saved = []

    for img in args.images:
        if not os.path.exists(img):
            print(f'\n[跳过] 文件不存在: {img}')
            continue

        print(f'\n[识别] {os.path.basename(img)}'
              f'  ({os.path.getsize(img) / 1024:.0f} KB)')

        try:
            text, elapsed = extract_from_image(img, args.model)
        except Exception as e:
            print(f'    [失败] {e}')
            continue

        print(f'    耗时 {elapsed:.0f} ms，识别 {len(text)} 字符')
        position = extract_position_name(text)
        print(f'    岗位名称: {position}')

        if args.dry_run:
            print('    --- 识别结果预览 ---')
            for line in text.split('\n')[:12]:
                print(f'    {line}')
            print('    ...')
            continue

        path = save_jd(text, args.out)
        saved.append(path)
        print(f'    [已保存] {path}')

    if not args.dry_run and saved:
        print(f'\n共保存 {len(saved)} 个 JD 文件到 {args.out}')

    # 可选：接着生成简历
    if args.generate and saved:
        print('\n' + '=' * 60)
        print('  接着生成简历（4低 + 4中 + 4高 = 12 份）')
        print('=' * 60)

        # 【重要】只针对本次识别出的岗位生成简历，
        # 而不是扫描 jobs/ 里的全部 JD。
        # 否则每次加一个新岗位都会把历史岗位的简历重新生成一遍。
        new_positions = []
        for path in saved:
            with open(path, 'r', encoding='utf-8') as f:
                content = f.read()
            pos = extract_position_name(content)
            if pos and pos not in new_positions:
                new_positions.append(pos)

        print(f'本次识别的岗位: {", ".join(new_positions)}')

        sys.path.insert(0, os.path.join(BASE_DIR, 'tools'))
        import gen_resumes_from_jd as gen

        # 必须先注册中文字体，否则渲染 PDF 会报字体未找到
        gen.register_fonts()

        # 构造一个临时的 jobs 目录，只放本次识别出的 JD
        import tempfile
        import shutil
        tmpdir = tempfile.mkdtemp(prefix='jd_new_')
        try:
            for path in saved:
                shutil.copy(path, tmpdir)

            gen.OUT_DIR = os.path.join(BASE_DIR, 'resources', 'resumes')
            gen.OUT_MANIFEST = os.path.join(BASE_DIR, 'tools', 'resumes_manifest.json')

            # 用临时目录作为 JD 来源，保证只生成本次的新岗位
            manifest = gen.build_manifest(total_per_level=4, jobs_dir=tmpdir)
            print(f'待生成 {len(manifest)} 份简历\n')

            results = []
            for item in manifest:
                rec = item['rec']
                m = item['match']
                pdf_path = gen.write_pdf(rec, gen.OUT_DIR)
                md_path = gen.write_md(rec, gen.OUT_DIR)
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
                })
                print(f"[OK] {rec['base']}.pdf  岗位={rec['job']}  "
                      f"综合得分={m['total']}")

            with open(gen.OUT_MANIFEST, 'w', encoding='utf-8') as f:
                import json
                json.dump(results, f, ensure_ascii=False, indent=2)
            print(f'\n清单已保存: {gen.OUT_MANIFEST}')
            print(f'输出目录: {gen.OUT_DIR}')
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == '__main__':
    main()
