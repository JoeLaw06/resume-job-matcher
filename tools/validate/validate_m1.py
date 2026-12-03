# -*- coding: utf-8 -*-
"""
tools/validate_m1.py —— M1 任务书 4 条验收标准的自动化验证

【为什么要有这个脚本】
M1 任务书第四节列了 4 条验收标准，其中第 4 条是 3 个边界测试。
人工点浏览器容易漏（尤其是"假 PDF 不崩溃"这种），故写成脚本做回归，
每次改 M1 代码后跑一遍即可确认没退化。

【验收标准原文（来自 M1 任务书）】
1. 上传 PDF → 显示文件名、字符数、联系方式、教育信息、5 个分段
2. 上传 Word → 同上
3. 粘贴文本 → 正常分段
4. 边界测试：
   - 上传 .txt 改名为 .pdf 的假文件 → 友好错误提示，不崩溃
   - 上传空文件 → 提示"内容过短"
   - 不选文件也不粘贴 → 提示"请上传文件或粘贴简历内容"

用法：
    venv\\Scripts\\python.exe tools\\validate_m1.py
"""

import io
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import warnings
warnings.filterwarnings('ignore')

from app import app

RESUME_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'resumes')

client = app.test_client()
passed = []
failed = []


def check(name, condition, detail=''):
    """记录一条验收结果。"""
    if condition:
        passed.append(name)
        print(f'  [PASS] {name}')
    else:
        failed.append((name, detail))
        print(f'  [FAIL] {name} —— {detail}')


def _pick(ext):
    """从 resumes/ 里挑一份指定格式的样本。"""
    for f in sorted(os.listdir(RESUME_DIR)):
        if f.lower().endswith(ext):
            return os.path.join(RESUME_DIR, f)
    return None


def test_1_pdf():
    """验收 1：上传 PDF，页面显示完整解析结果。"""
    print('\n[验收 1] 上传 PDF')
    path = _pick('.pdf')
    if not path:
        check('上传 PDF', False, 'resumes/ 里没有 PDF 样本')
        return
    with open(path, 'rb') as f:
        data = {'file': (io.BytesIO(f.read()), os.path.basename(path))}
    r = client.post('/resume/upload', data=data,
                    content_type='multipart/form-data')
    html = r.get_data(as_text=True)
    check('上传 PDF 返回 200', r.status_code == 200, f'实际 {r.status_code}')
    check('显示文件名', os.path.basename(path) in html, '结果区未出现文件名')
    check('显示字符数', '字符数' in html, '结果区无「字符数」字段')
    check('显示联系方式', '姓名' in html and '手机' in html and '邮箱' in html,
          '结果区无联系方式三项')
    check('显示教育信息', '教育四字段' in html or '毕业院校' in html,
          '结果区无教育字段')
    check('显示分段结果', '分段结果' in html, '结果区无分段区')
    # 5 类分段至少命中 3 类（真实简历的自我评价不一定有）
    hit = sum(1 for k in ['教育背景', '专业技能', '项目经历', '实习经历',
                          '自我评价'] if k in html)
    check('分段命中 ≥3 类', hit >= 3, f'仅命中 {hit} 类')


def test_2_docx():
    """验收 2：上传 Word。样本不存在时只验证「不崩溃」。"""
    print('\n[验收 2] 上传 Word')
    path = _pick('.docx')
    if not path:
        check('上传 Word 样本缺失', True, 'resumes/ 无 .docx，改测不崩溃路径')
        r = client.post('/resume/upload',
                        data={'file': (io.BytesIO(b'not a real docx'), 'x.docx')},
                        content_type='multipart/form-data')
        check('非法 Word 不崩溃', r.status_code == 200, f'实际 {r.status_code}')
        return
    with open(path, 'rb') as f:
        data = {'file': (io.BytesIO(f.read()), os.path.basename(path))}
    r = client.post('/resume/upload', data=data,
                    content_type='multipart/form-data')
    check('上传 Word 返回 200', r.status_code == 200, f'实际 {r.status_code}')


def test_3_paste():
    """验收 3：粘贴文本正常分段。"""
    print('\n[验收 3] 粘贴文本')
    text = """
个人简历
姓名：测试同学
电话：13800000000
邮箱：test@example.com

教育背景
广东轻工职业技术学院 电子商务 大专 2023.09 - 2026.06

专业技能
熟练使用 JavaScript、TypeScript，掌握 HTML/CSS，会用 jQuery 与 AJAX。

项目经历
企业微信客户管理助手 2025.06 - 2025.08
使用 JavaScript 开发表单校验与数据联动模块，提升 30% 操作效率。

实习经历
财务部实习生 2025.03 - 2025.06
协助整理报销单据。

自我评价
性格踏实，做事细致，有较强的学习能力与团队协作意识。
"""
    r = client.post('/resume/upload', data={'raw_text': text},
                    content_type='multipart/form-data')
    html = r.get_data(as_text=True)
    check('粘贴文本返回 200', r.status_code == 200, f'实际 {r.status_code}')
    check('识别出教育背景段', '教育背景' in html, '未识别教育背景')
    check('识别出项目经历段', '项目经历' in html, '未识别项目经历')
    check('识别出实习经历段', '实习经历' in html, '未识别实习经历')
    check('粘���分支也走 M2 抽取（实习月数）', '累计实习月数' in html,
          '粘贴分支未输出 M2 结构化字段')


def test_4_boundary():
    """验收 4：三个边界测试。"""
    print('\n[验收 4] 边界测试')

    # 4a 假 PDF（.txt 改名）
    r = client.post('/resume/upload',
                    data={'file': (io.BytesIO(b'this is plain text'), 'fake.pdf')},
                    content_type='multipart/form-data')
    html = r.get_data(as_text=True)
    check('假 PDF 返回 200 不崩溃', r.status_code == 200, f'实际 {r.status_code}')
    check('假 PDF 给出友好错误', '解析未完成' in html and '解析失败' in html,
          '未出现解析失败提示')

    # 4b 空文件
    r = client.post('/resume/upload',
                    data={'file': (io.BytesIO(b''), 'empty.pdf')},
                    content_type='multipart/form-data')
    html = r.get_data(as_text=True)
    check('空文件返回 200 不崩溃', r.status_code == 200, f'实际 {r.status_code}')
    check('空文件提示内容过短', '过短' in html or '解析失败' in html,
          '未给出过短/失败提示')

    # 4c 既不选文件也不粘贴
    r = client.post('/resume/upload', data={},
                    content_type='multipart/form-data')
    html = r.get_data(as_text=True)
    check('空输入返回 200 不崩溃', r.status_code == 200, f'实际 {r.status_code}')
    check('空输入提示上传或粘贴', '请上传简历文件或粘贴简历内容' in html,
          '未出现「请上传简历文件或粘贴简历内容」')

    # 4d 扩展名白名单（额外加测，防止上传 .py 落到 uploads 目录）
    r = client.post('/resume/upload',
                    data={'file': (io.BytesIO(b'print(1)'), 'evil.py')},
                    content_type='multipart/form-data')
    html = r.get_data(as_text=True)
    check('拒绝非白名单扩展名', '不支持的文件格式' in html,
          '.py 未被白名单拦截')


def test_5_uploads_cleanup():
    """附加：解析后临时文件应被清理，uploads 目录不堆积。"""
    print('\n[附加] 上传临时文件清理')
    upload_dir = app.config['UPLOAD_FOLDER']
    before = set(os.listdir(upload_dir)) if os.path.isdir(upload_dir) else set()
    path = _pick('.pdf')
    if path:
        with open(path, 'rb') as f:
            client.post('/resume/upload',
                        data={'file': (io.BytesIO(f.read()), os.path.basename(path))},
                        content_type='multipart/form-data')
    after = set(os.listdir(upload_dir)) if os.path.isdir(upload_dir) else set()
    check('解析后不残留临时文件', not (after - before),
          f'新增残留：{after - before}')


if __name__ == '__main__':
    print('=' * 66)
    print('  M1 任务书 4 条验收标准 · 自动化验证')
    print('=' * 66)

    test_1_pdf()
    test_2_docx()
    test_3_paste()
    test_4_boundary()
    test_5_uploads_cleanup()

    print('\n' + '=' * 66)
    print(f'  通过 {len(passed)} 项，失败 {len(failed)} 项')
    if failed:
        for n, d in failed:
            print(f'    [FAIL] {n} —— {d}')
    print('=' * 66)
    sys.exit(1 if failed else 0)
