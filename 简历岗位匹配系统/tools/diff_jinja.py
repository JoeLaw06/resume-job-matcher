"""
diff_jinja.py —— 模板数据字段差异检查（视觉改版专用护栏）

【为什么需要这个】
D-056 的教训：P6 重写报告页模板时改了业务字段的渲染逻辑
（`intern.get('segments')` 写成 `r2.get()`），真实结构是 list，
直接 500。根因是「重写模板前没有先确认用到哪些数据字段」。

【这个脚本做什么】
提取模板里所有 Jinja 表达式（`{{ ... }}` 与 `{% ... %}`），
按「变量名 / 键名 / 调用名」三个维度做集合比对：
  · 只允许**新增**（视觉改造常常需要加装饰性变量）
  · 不允许**丢失**任何原有字段 —— 丢失 = 业务字段没渲染 = 静默数据缺失
  · 报告类：把差异打印出来，供人工确认

用法：
    python tools/diff_jinja.py --before <目录A> --after <目录B>
    python tools/diff_jinja.py --git <模板路径>      # 与 git HEAD 版本比对
"""
import argparse
import os
import re
import subprocess
import sys

# {{ ... }} 里的表达式
RE_EXPR = re.compile(r"\{\{(.*?)\}\}", re.S)
# {% ... %} 里的块标签（for/if/set 等）
RE_TAG = re.compile(r"\{%.*?%\}", re.S)
# 表达式里出现的标识符
RE_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
# Jinja 内置与过滤器，不算业务字段
BUILTIN = {
    'if', 'else', 'elif', 'endif', 'for', 'endfor', 'in', 'not', 'and', 'or',
    'is', 'none', 'True', 'False', 'loop', 'set', 'endset', 'with', 'endwith',
    'block', 'endblock', 'include', 'import', 'from', 'macro', 'endmacro',
    'call', 'endcall', 'filter', 'do', 'break', 'continue', 'raw', 'endraw',
    'tojson', 'length', 'default', 'int', 'float', 'string', 'join', 'list',
    'upper', 'lower', 'trim', 'title', 'capitalize', 'first', 'last', 'sort',
    'abs', 'round', 'sum', 'min', 'max', 'batch', 'selectattr', 'rejectattr',
    'map', 'select', 'reject', 'groupby', 'indent', 'truncate', 'url_for',
    'get', 'items', 'values', 'keys', 'append', 'update', 'count', 'reverse',
    'namespace', 'dict', 'safe', 'striptags', 'replace', 'format',
}


def extract(text):
    """提取模板用到的标识符集合。"""
    ids = set()
    for m in RE_EXPR.finditer(text):
        for t in RE_IDENT.findall(m.group(1)):
            if t not in BUILTIN:
                ids.add(t)
    for m in RE_TAG.finditer(text):
        for t in RE_IDENT.findall(m.group(0)):
            if t not in BUILTIN:
                ids.add(t)
    return ids


def read_git(path, root):
    try:
        r = subprocess.run(
            ['git', 'show', f'HEAD:{os.path.relpath(path, root)}'],
            cwd=root, capture_output=True, text=True, encoding='utf-8')
        if r.returncode == 0:
            return r.stdout
    except Exception:
        pass
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--before', help='改前模板目录')
    ap.add_argument('--after', help='改后模板目录')
    ap.add_argument('--git', help='与 git HEAD 版本比对（单文件）')
    ap.add_argument('--root', default=os.path.dirname(
        os.path.dirname(os.path.abspath(__file__))))
    args = ap.parse_args()

    if args.git:
        pairs = [(args.git, read_git(args.git, args.root))]
    else:
        names = [n for n in os.listdir(args.after) if n.endswith('.html')]
        pairs = []
        for n in names:
            after_p = os.path.join(args.after, n)
            before_p = os.path.join(args.before, n)
            if not os.path.exists(before_p):
                continue
            with open(before_p, encoding='utf-8') as f:
                pairs.append((after_p, f.read()))

    ok = True
    for after_p, before_text in pairs:
        if before_text is None:
            print(f'[跳过] {after_p} —— 找不到改前版本')
            continue
        with open(after_p, encoding='utf-8') as f:
            after_text = f.read()
        b, a = extract(before_text), extract(after_text)
        lost = sorted(b - a)
        added = sorted(a - b)
        name = os.path.basename(after_p)
        if lost:
            ok = False
            print(f'[红] {name} 丢失字段 {lost}')
            print('     —— 业务字段没渲染 = 静默数据缺失，必须恢复')
        else:
            print(f'[绿] {name} 无字段丢失' + (f'（新增 {added}）' if added else ''))
    return 0 if ok else 1


if __name__ == '__main__':
    sys.exit(main())
