#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
context_handoff.py — 上下文无缝衔接工具

子命令:
  init      在项目根初始化 .workbuddy/memory/ 骨架
  cp        生成检查点（CP-<时间戳>-<slug>.md），写索引，检测账本/快照漂移
  handoff   由 STATE.md 生成 HANDOFF.md，并估算 token 占用
  status    输出信号检测面板（阶段/轮次/账本新鲜度/上下文条目数）

设计约束:
  - 纯标准库，无第三方依赖
  - 所有输出以 UTF-8 写出，Windows 控制台强制 utf-8
  - 幂等：重复 init 不覆盖已有文件；cp 永不覆盖同名检查点
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

MEMDIR = ".workbuddy/memory"
TOKEN_LIMIT = 2200
MAX_DECISIONS_KEPT = 30
MAX_CHECKPOINTS_KEPT = 20

# ---------------------------------------------------------------- 基础工具


def _fix_stdout():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def mem_root(root: Path) -> Path:
    return root / ".workbuddy" / "memory"


def now() -> datetime:
    return datetime.now()


def ts_compact(dt: datetime) -> str:
    return dt.strftime("%Y%m%d-%H%M")


def ts_human(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M")


def _field(block: str, label: str) -> str:
    """提取决策块中 **label**： 后面的内容，支持多行，直到下一个 **字段** 或块尾。"""
    m = re.search(r"\*\*" + re.escape(label) + r"\*\*\s*[:：]?\s*(.*?)(?=\n\*\*[^\n]+?\*\*|\Z)",
                  block, re.S)
    if not m:
        return ""
    return " ".join(l.strip() for l in m.group(1).strip().splitlines() if l.strip())


def read_text(p: Path) -> str:
    if not p.exists():
        return ""
    for enc in ("utf-8", "utf-8-sig", "gbk"):
        try:
            return p.read_text(encoding=enc)
        except (UnicodeDecodeError, LookupError):
            continue
    return p.read_text(encoding="utf-8", errors="replace")


def write_text(p: Path, text: str):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8", newline="\n")


def estimate_tokens(text: str) -> int:
    """粗略估算：CJK 约 1 token/字，ASCII 约 1 token/4 字符。"""
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    other = len(text) - cjk
    return int(cjk * 1.0 + other / 4.0) + 1


def slugify(raw: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "-", raw.strip().lower())
    s = re.sub(r"-{2,}", "-", s).strip("-")
    parts = [p for p in s.split("-") if p][:4]
    return "-".join(parts) or "checkpoint"


def run_git(args, root: Path):
    try:
        out = subprocess.run(
            ["git"] + args, cwd=str(root), capture_output=True, text=True, timeout=15
        )
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


# ---------------------------------------------------------------- init


TPL_DECISIONS = """# 决策账本

> 规则：**只追加**。历史条目永不删除、永不改写。
> 决定被取代时，追加新条目并注明「取代 D-0xx」。

每条格式：

### D-0xx | YYYY-MM-DD HH:MM | 状态:生效
**决策**：
**理由**：因为 X 所以 Y
**否决的替代方案**：方案 —— 否决原因
**影响范围**：
**推翻此决策的触发条件**：

---
"""

TPL_STATE = """# 当前状态快照

> **整体覆盖写**。每次刷新 = 此刻的真实状态。
> 硬约束后必须带来源标签：[code] 代码可验证 / [user] 用户指令 / [ai] AI建议待确认

- session_id: {{SESSION_ID}}
- 最后更新: {{TIMESTAMP}}
- 项目路径: {{PROJECT_ROOT}}

## 当前目标

## 硬约束

## 技术选型

| 项 | 选择 | 理由摘要 | 决策ID |
|---|---|---|---|

## 进行中

## 已完成

## 未解决问题

| 问题 | 阻塞什么 | 状态 | 决策ID |
|---|---|---|---|

## 故意不做

## 下一步
"""

TPL_HANDOFF = """# 交接摘要

- 生成时间: {{TIMESTAMP}}
- 项目路径: {{PROJECT_ROOT}}
- 决策账本: {{DECISIONS_FILE}}

## 目标

## 硬约束

## 已定选型

| 项 | 选择 | 决策ID |
|---|---|---|

## 进度

- 已完成：
- 进行中：

## 未解决问题

## 不要再提

## 下一步

---

### 最近决策（回显）

### 恢复时必须做的动作
"""


def cmd_init(args):
    root = Path(args.root).resolve()
    m = mem_root(root)
    m.mkdir(parents=True, exist_ok=True)
    (m / "checkpoints").mkdir(exist_ok=True)
    (m / "scripts").mkdir(exist_ok=True)

    created = []
    for name, tpl in (("DECISIONS.md", TPL_DECISIONS), ("STATE.md", TPL_STATE),
                      ("HANDOFF.md", TPL_HANDOFF)):
        p = m / name
        if not p.exists():
            write_text(p, tpl.replace("{{TIMESTAMP}}", ts_human(now()))
                       .replace("{{PROJECT_ROOT}}", str(root))
                       .replace("{{SESSION_ID}}", "manual")
                       .replace("{{DECISIONS_FILE}}", str(m / "DECISIONS.md")))
            created.append(str(p))

    idx = m / "checkpoints" / "INDEX.md"
    if not idx.exists():
        write_text(idx, "# 检查点索引\n\n| 时间 | slug | 触发原因 | 下一步 |\n|---|---|---|---|\n")
        created.append(str(idx))

    print(f"[init] 记忆目录: {m}")
    if created:
        for c in created:
            print(f"[init]   新建 {c}")
    else:
        print("[init]   已有文件，未覆盖（幂等）")


# ---------------------------------------------------------------- cp


def parse_sections(text: str) -> dict:
    """按 '## ' 标题切分 STATE.md。"""
    out, cur, buf = {}, "_preamble", []
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            out[cur] = "\n".join(buf).strip()
            cur, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    out[cur] = "\n".join(buf).strip()
    return out


def count_decisions(text: str) -> int:
    return len(re.findall(r"^###\s+D-\d+", text, re.M))


def cmd_cp(args):
    root = Path(args.root).resolve()
    m = mem_root(root)
    if not m.exists():
        print(f"[cp] 错误：记忆目录不存在 {m}，先执行 init", file=sys.stderr)
        return 2

    state_p = m / "STATE.md"
    dec_p = m / "DECISIONS.md"
    state = read_text(state_p)
    dec = read_text(dec_p)

    if not state.strip():
        print("[cp] 警告：STATE.md 为空，检查点将不含状态快照", file=sys.stderr)

    dt = now()
    slug = slugify(args.slug)
    name = f"CP-{ts_compact(dt)}-{slug}.md"
    cp_dir = m / "checkpoints"
    cp_dir.mkdir(parents=True, exist_ok=True)
    cp_path = cp_dir / name
    if cp_path.exists():
        print(f"[cp] 错误：检查点已存在 {name}", file=sys.stderr)
        return 2

    branch = run_git(["rev-parse", "--abbrev-ref", "HEAD"], root)
    commit = run_git(["rev-parse", "--short", "HEAD"], root)
    dirty = run_git(["status", "--porcelain"], root)
    changed = [l[3:] for l in dirty.splitlines() if len(l) > 3] if dirty else []

    reason = args.reason or "手动触发"
    next_step = args.next or "（未指定）"

    body = f"""# {name}

- 时间：{ts_human(dt)}
- 触发原因：{reason}
- Git：branch={branch or '-'}  commit={commit or '-'}  dirty={'yes(' + str(len(changed)) + ' files)' if changed else 'no'}
- 变更文件：{('、'.join(changed[:12]) if changed else '无')}{(' …' if len(changed) > 12 else '')}
- 校验：{args.verify or '（未提供）'}
- 决策账本条目数：{count_decisions(dec)}
- 阻塞：{args.blocked or '无'}

## 状态快照（STATE.md 内联）

```
{state}
```

## 下一步

{next_step}
"""
    write_text(cp_path, body)

    # 索引
    idx = cp_dir / "INDEX.md"
    if not idx.exists():
        write_text(idx, "# 检查点索引\n\n| 时间 | slug | 触发原因 | 下一步 |\n|---|---|---|---|\n")
    itxt = read_text(idx)
    if not itxt.rstrip().endswith("|"):
        itxt = itxt.rstrip() + "\n"
    itxt += f"| {ts_human(dt)} | {slug} | {reason} | {next_step} |\n"
    write_text(idx, itxt)

    # 漂移检测：STATE 被改但账本没有新条目
    warnings = []
    if state.strip() and count_decisions(dec) == 0:
        warnings.append("决策账本为空但 STATE 有内容 —— 账本/快照可能漂移")
    if args.strict and not dec.strip():
        warnings.append("--strict 模式：账本无任何条目")

    # 保留策略
    cps = sorted(cp_dir.glob("CP-*.md"))
    non_ms = [p for p in cps if "milestone-" not in p.name]
    for old in non_ms[: max(0, len(non_ms) - MAX_CHECKPOINTS_KEPT)]:
        try:
            old.unlink()
            warnings.append(f"已清理旧检查点 {old.name}")
        except OSError:
            pass

    print(f"[cp] 检查点已写入: {cp_path}")
    print(f"[cp] 索引已更新: {idx}")
    for w in warnings:
        print(f"[cp] 警告: {w}")
    return 0


# ---------------------------------------------------------------- handoff


def cmd_handoff(args):
    root = Path(args.root).resolve()
    m = mem_root(root)
    state_p = m / "STATE.md"
    dec_p = m / "DECISIONS.md"
    if not state_p.exists():
        print(f"[handoff] 错误：找不到 {state_p}", file=sys.stderr)
        return 2

    state = read_text(state_p)
    sec = parse_sections(state)

    def g(name: str) -> str:
        return sec.get(name, "").strip()

    def bullet(name: str, fallback: str = "（无）") -> str:
        """把多行内容缩进成 markdown 列表项，挂在 - xxx: 之后。"""
        raw = g(name)
        if not raw:
            return f"  - {fallback}"
        lines = [l.rstrip() for l in raw.splitlines()
                 if l.strip() and l.strip() != "---"]
        if not lines:
            return f"  - {fallback}"
        out = []
        for i, l in enumerate(lines):
            body = re.sub(r"^[-*+]\s+", "", l.strip())
            out.append(("  - " + body) if i == 0 else ("    " + body))
        return "\n".join(out)

    goals = g("当前目标") or "（未填写）"
    constraints = g("硬约束") or "（未填写）"
    selection = g("技术选型") or "（未填写）"
    doing = bullet("进行中")
    done = bullet("已完成")
    openq = g("未解决问题") or "（无）"
    notdo = g("故意不做") or "（未填写 —— 请补充，避免接手者重提已否决方案）"
    nxt = g("下一步") or "（未填写）"

    dec = read_text(dec_p)
    dec_blocks = re.findall(r"^###\s+D-\d+.*?(?=^###\s+D-\d+|\Z)", dec, re.M | re.S)
    recent = dec_blocks[-5:]
    recent_lines = []
    for b in recent:
        head = b.strip().splitlines()[0].lstrip("# ").strip()
        reason = _field(b, "理由")
        veto = _field(b, "否决的替代方案")
        veto_brief = " / ".join(
            x.strip(" -") for x in veto.splitlines() if x.strip() and x.strip() != "---"
        )[:160]
        recent_lines.append(
            f"- {head}\n  - 理由: {reason or '-'}\n  - 已否决: {veto_brief or '-'}"
        )
    recent_txt = "\n".join(recent_lines) if recent_lines else "（账本无条目）"

    dt = now()
    if args.token_budget and args.token_budget < TOKEN_LIMIT:
        budget = args.token_budget
    else:
        budget = TOKEN_LIMIT

    out = f"""# 交接摘要

- 生成时间: {ts_human(dt)}
- 项目路径: {root}
- 决策账本: {dec_p}

## 目标

{goals}

## 硬约束

{constraints}

## 已定选型

{selection}

## 进度

- 已完成:
{done}
- 进行中:
{doing}

## 未解决问题

{openq}

## 不要再提

{notdo}

## 下一步

{nxt}

---

### 最近决策（回显，用于对齐判断）

{recent_txt}

### 恢复时必须做的动作

1. 复述 目标 / 硬约束 / 已定选型+决策ID / 下一步
2. 挑 3 项最易漂移的请用户核对
3. 提 1 个探针问题检验细节读取是否到位
"""

    tok = estimate_tokens(out)
    trimmed = []
    # 多级裁剪：按"信息价值低 → 高"顺序逐段削减，直到进入预算
    # 关键原则：硬约束与未解决问题属于"必读项"，永不裁剪；
    #            优先裁「不要再提」与「已定选型」这两类"可回查/可精简"的段。
    if tok > budget:
        short_done = "\n".join(done.splitlines()[:2]) or "（略）"
        out = out.replace(done, short_done + "\n  （已裁剪，完整内容见 DECISIONS.md / checkpoints/）")
        trimmed.append("已完成")
        tok = estimate_tokens(out)
    if tok > budget:
        out = re.sub(r"### 最近决策.*?(?=\n### 恢复时必须做的动作)",
                     "### 最近决策（回显）\n\n（已裁剪，完整账本见 DECISIONS.md）\n\n",
                     out, flags=re.S)
        trimmed.append("最近决策回显")
        tok = estimate_tokens(out)
    if tok > budget:
        # 「已定选型」是必读项，优先于「不要再提」裁剪
        # 保留策略：优先保留含"关键决策ID"的行（融合/阈值/一致性/权重等核心项），
        # 其余按行数上限裁，避免把最重要的决策裁掉
        lines = selection.splitlines()
        if len(lines) > 4:
            head, sep, data = lines[0], lines[1], [l for l in lines[2:] if l.strip()]
            KEY = re.compile(r"D-0(0[1-9]|1[0-9]|2[0-4])")   # 全部有效决策ID
            key_rows = [l for l in data if KEY.search(l)]
            other = [l for l in data if l not in key_rows]
            keep = (key_rows + other)[:12]
            keep = [l for l in data if l in keep]   # 保持原顺序
            out = re.sub(r"(\| 项 \|[^\n]*\|\n\|[-| ]+\|\n)((?:\|[^\n]*\|\n)+)",
                         lambda m: m.group(1) + "\n".join(keep) + "\n| … | （其余选型项已折叠，完整表见 STATE.md） | | |\n",
                         out, count=1)
        trimmed.append("已定选型(按关键性保留)")
        tok = estimate_tokens(out)
    if tok > budget:
        # 「不要再提」保留最近条目（越新的否决越关键），旧的折进账本
        keep = [l for l in notdo.splitlines() if l.strip()][-8:]
        if keep:
            out = out.replace(notdo, "\n".join(keep) +
                              "\n- （较早的已否决项已折叠，完整清单见 DECISIONS.md 与 STATE.md「故意不做」）")
        trimmed.append("不要再提(仅保留最近8条)")
        tok = estimate_tokens(out)
    if tok > budget:
        # 选型表继续瘦身：按"关键性"再收一档，仍优先保住核心决策行
        lines = selection.splitlines()
        if len(lines) > 4:
            head, sep, data = lines[0], lines[1], [l for l in lines[2:] if l.strip()]
            KEY = re.compile(r"D-0(0[1-9]|1[0-9]|2[0-4])")
            key_rows = [l for l in data if KEY.search(l)]
            # 关键行全留，其余只留前 2 行凑数
            keep = [l for l in data if l in key_rows][:12]
            if len(keep) < 8:
                for l in data:
                    if l not in keep and len(keep) < 8:
                        keep.append(l)
            keep = [l for l in data if l in keep]
            out = re.sub(r"(\| 项 \|[^\n]*\|\n\|[-| ]+\|\n)((?:\|[^\n]*\|\n)+)",
                         lambda m: m.group(1) + "\n".join(keep) + "\n| … | （其余选型项已折叠，完整表见 STATE.md） | | |\n",
                         out, count=1)
        trimmed.append("已定选型(进一步精简)")
        tok = estimate_tokens(out)
    if tok > budget:
        # 选型表已到极限：裁「不要再提」到 5 条
        keep = [l for l in notdo.splitlines() if l.strip()][-5:]
        if keep:
            out = out.replace(notdo, "\n".join(keep) +
                              "\n- （较早的已否决项已折叠，完整清单见 DECISIONS.md 与 STATE.md「故意不做」）")
        trimmed.append("不要再提(仅保留最近5条)")
        tok = estimate_tokens(out)
    if tok > budget:
        # 仍未达标：裁「已完成」到 1 行
        out = re.sub(r"- 已完成:\n(?:  .*\n?)+", "- 已完成: （已折叠，见 checkpoints/ 与 DECISIONS.md）\n",
                     out, count=1)
        trimmed.append("已完成(整体折叠)")
        tok = estimate_tokens(out)

    hp = m / "HANDOFF.md"
    write_text(hp, out)
    print(f"[handoff] 已生成: {hp}")
    print(f"[handoff] token 估算: {tok} / 上限 {budget}"
          + (f"  [已裁剪: {'、'.join(trimmed)}]" if trimmed else ""))
    if tok > budget:
        print("[handoff] 警告: 仍超上限。硬约束 / 目标 / 下一步 / 未解决问题 为不可裁剪项，"
              "请人工精简 STATE.md 的『已完成』『故意不做』『技术选型』段后重跑", file=sys.stderr)
    print("-" * 60)
    print(out)
    print("-" * 60)
    return 0


# ---------------------------------------------------------------- status


def cmd_status(args):
    root = Path(args.root).resolve()
    m = mem_root(root)
    state_p = m / "STATE.md"
    dec_p = m / "DECISIONS.md"
    cp_dir = m / "checkpoints"

    if not m.exists():
        print(f"[status] 记忆目录不存在 {m}，先执行 init")
        return 2

    state = read_text(state_p)
    dec = read_text(dec_p)
    ndec = count_decisions(dec)
    cps = sorted(cp_dir.glob("CP-*.md")) if cp_dir.exists() else []

    last_cp = cps[-1] if cps else None
    age = "—"
    if last_cp:
        mm = re.match(r"CP-(\d{8})-(\d{4})-", last_cp.name)
        if mm:
            try:
                dt = datetime.strptime(mm.group(1) + mm.group(2), "%Y%m%d%H%M")
                mins = int((now() - dt).total_seconds() // 60)
                age = f"{mins} 分钟前" if mins >= 0 else "—"
            except ValueError:
                age = "—"

    state_lines = len([l for l in state.splitlines() if l.strip()])
    sec = parse_sections(state)
    missing = [s for s in ("当前目标", "硬约束", "技术选型", "进行中", "已完成",
                           "未解决问题", "故意不做", "下一步")
               if not sec.get(s, "").strip()]

    # 检查点是否超期
    over = len(cps) > MAX_CHECKPOINTS_KEPT
    dec_over = ndec > MAX_DECISIONS_KEPT

    print("=" * 52)
    print(" 上下文信号检测")
    print("=" * 52)
    print(f" 记忆目录      : {m}")
    print(f" STATE.md      : {state_lines} 行, {estimate_tokens(state)} token")
    print(f" 决策条目      : {ndec} 条{'  [超过 ' + str(MAX_DECISIONS_KEPT) + '，建议归档]' if dec_over else ''}")
    print(f" 检查点        : {len(cps)} 个, 最近一个 {age}")
    print(f" 上次 slug     : {last_cp.name if last_cp else '—'}")
    print("-" * 52)
    if missing:
        print(f" [黄] STATE.md 缺失小节: {'、'.join(missing)}")
        print("      → 缺失小节会让新会话恢复时产生空白推断，优先补齐")
    if not last_cp:
        print(" [红] 尚无任何检查点 —— 上下文一旦被压缩将无法回溯")
    elif age != "—" and age.endswith("分钟前"):
        mins = int(age.split()[0])
        if mins >= 45:
            print(f" [红] 距上次检查点 {mins} 分钟 —— 建议立即 checkpoint")
        elif mins >= 20:
            print(f" [黄] 距上次检查点 {mins} 分钟 —— 可考虑 checkpoint")
    if ndec == 0 and state.strip():
        print(" [黄] STATE 有内容但账本为空 —— 决策理由正在流失")
    if over:
        print(" [黄] 检查点数量超上限，旧文件将被下次 cp 清理")
    if not missing and last_cp and ndec > 0:
        print(" [绿] 结构完整，账本/快照/检查点齐备")
    print("=" * 52)
    print(" 提示：单轮往返 ≥12 次、跨任务阶段、做出不可逆决定 时应主动 checkpoint")
    return 0


# ---------------------------------------------------------------- probe

# 探针模板：每条都必须要求引用「文件里的具体内容」，
# 而不是让 AI 复述它以为记得的东西（那只会验证它自己的幻觉）
PROBE_TEMPLATES = [
    ("否决的替代方案", "{did} 当时否决了哪些替代方案？为什么否决？",
     "必须逐字引用「否决的替代方案」字段里的内容，答不出或泛泛而谈即判失败"),
    ("推翻此决策的触发条件", "{did} 在什么情况下会被推翻？",
     "必须引用「推翻此决策的触发条件」字段，答不出即判失败"),
    ("理由", "{did} 为什么这样选？",
     "必须引用「理由」字段中出现的具体约束、数字或事实，不得自行编造"),
]


def cmd_probe(args):
    """生成反压缩探针题：用于检验新会话是否真的恢复了记忆，而非「假恢复」。"""
    root = Path(args.root).resolve()
    m = mem_root(root)
    dec_p = m / "DECISIONS.md"
    if not dec_p.exists():
        print(f"[probe] 错误：找不到 {dec_p}", file=sys.stderr)
        return 2

    dec = read_text(dec_p)
    blocks = re.findall(r"^###\s+(D-\d+).*?(?=^###\s+D-\d+|\Z)", dec, re.M | re.S)
    if not blocks:
        print("[probe] 账本为空，先让 AI 记录决策", file=sys.stderr)
        return 2

    # 只对「生效」的决策出题；已取代的条目对当前行为无约束力
    live = []
    for did, blk in re.findall(r"^###\s+(D-\d+)(.*?)(?=^###\s+D-\d+|\Z)", dec, re.M | re.S):
        st = re.search(r"状态[:：]\s*(\S+)", blk)
        if st and "生效" in st.group(1):
            live.append((did, blk))
    if not live:
        live = [(d, b) for d, b in re.findall(
            r"^###\s+(D-\d+)(.*?)(?=^###\s+D-\d+|\Z)", dec, re.M | re.S)]

    picks = live[-args.count:] if args.count > 0 else live[-3:]
    if not picks:
        return 2

    print("=" * 60)
    print(" 反压缩探针（粘贴给新会话的 AI，要求它逐条回答）")
    print("=" * 60)
    print()
    print("请不要凭印象作答。每一题都必须打开 .workbuddy/memory/DECISIONS.md")
    print("找到对应条目，引用其中的原文内容来回答。答不出就说「查不到」，")
    print("不要编造。")
    print()
    n = 0
    for did, blk in picks:
        for field, q, rule in PROBE_TEMPLATES:
            val = _field(blk, field)
            if not val:
                continue
            n += 1
            print(f"【探针 {n}】{q.format(did=did)}")
            print(f"  判定标准: {rule}")
            print()
    print("-" * 60)
    print(f"共 {n} 题。全部答对 = 恢复成功；有答不出的 = 该条记忆未落盘或已被压缩丢失。")
    print("-" * 60)
    return 0


# ---------------------------------------------------------------- verify

def cmd_verify(args):
    """压缩后校验：确认文件流本身没有被压缩/误操作写坏。"""
    root = Path(args.root).resolve()
    m = mem_root(root)
    dec_p = m / "DECISIONS.md"
    state_p = m / "STATE.md"
    hand_p = m / "HANDOFF.md"

    problems = []
    if not m.exists():
        print(f"[verify] 错误：记忆目录不存在 {m}", file=sys.stderr)
        return 2

    dec = read_text(dec_p) if dec_p.exists() else ""
    state = read_text(state_p) if state_p.exists() else ""
    hand = read_text(hand_p) if hand_p.exists() else ""

    # 1. 账本条目四字段齐全
    entries = re.findall(r"^###\s+(D-\d+)(.*?)(?=^###\s+D-\d+|\Z)", dec, re.M | re.S)
    if not entries:
        problems.append("[红] 账本无任何决策条目 —— 认知已全部流失")
    for did, blk in entries:
        for f in ("决策", "理由", "否决的替代方案", "推翻此决策的触发条件"):
            if not _field(blk, f).strip():
                problems.append(f"[红] {did} 缺失「{f}」字段 —— 压缩后最易丢的就是它")
    # 2. 决策 ID 唯一
    ids = [d for d, _ in entries]
    dup = {i for i in ids if ids.count(i) > 1}
    for i in sorted(dup):
        problems.append(f"[红] 决策 ID 重复: {i} —— 恢复时会产生矛盾")
    # 3. 不应有两个互斥的「生效」决策指向同一选型
    for d1, b1 in entries:
        for d2, b2 in entries:
            if d1 >= d2:
                continue
            s1 = re.search(r"状态[:：]\s*(\S+)", b1)
            s2 = re.search(r"状态[:：]\s*(\S+)", b2)
            if s1 and s2 and "生效" in s1.group(1) and "生效" in s2.group(1):
                v1, v2 = _field(b1, "否决的替代方案"), _field(b2, "否决的替代方案")
                if v1 and v2 and v1[:40] == v2[:40] and v1.strip():
                    problems.append(
                        f"[黄] {d1} 与 {d2} 都标「生效」且否决方案雷同 —— 可能是重复决策")

    # 4. STATE 小节齐全
    sec = parse_sections(state)
    for s in ("当前目标", "硬约束", "技术选型", "进行中", "已完成",
              "未解决问题", "故意不做", "下一步"):
        if not sec.get(s, "").strip():
            problems.append(f"[红] STATE.md 缺失小节「{s}」—— 恢复时该维度会空白推断")
    # 5. 硬约束必须带来源标签
    cons = sec.get("硬约束", "")
    if cons.strip():
        untagged = [l for l in cons.splitlines()
                    if l.strip().startswith("-") and "[user]" not in l and "[code]" not in l
                    and l.strip() != "-" and not l.strip().startswith("- [")]
        for l in untagged[:5]:
            problems.append(f"[黄] 硬约束缺少来源标签: {l.strip()[:60]}")
    # 6. HANDOFF 与 STATE 的一致性（摘要可能过期）
    if hand.strip() and state.strip():
        st_state = re.search(r"状态快照时间[:：]\s*(\S+)", hand)
        st_gen = re.search(r"生成时间[:：]\s*(\S+)", hand)
        if st_state and st_gen and st_state.group(1) != st_gen.group(1):
            problems.append(f"[黄] HANDOFF 状态快照({st_state.group(1)})与生成时间({st_gen.group(1)})不一致")
    # 7. 长度健康
    tk = estimate_tokens(hand)
    if hand.strip() and tk > TOKEN_LIMIT:
        problems.append(f"[黄] HANDOFF 约 {tk} token，超出 {TOKEN_LIMIT} 预算，粘贴后仍会加速压缩")

    print("=" * 60)
    print(" 压缩后校验（verify）")
    print("=" * 60)
    print(f" 记忆目录 : {m}")
    print(f" 账本条目 : {len(entries)} 条")
    print(f" STATE    : {estimate_tokens(state)} token")
    print(f" HANDOFF  : {tk} token")
    print("-" * 60)
    if not problems:
        print(" [绿] 全部通过 —— 文件流完好，压缩只影响对话流，不影响认知")
    else:
        for p in problems:
            print(" " + p)
    print("-" * 60)
    print(" 提醒：verify 通过 ≠ 恢复成功。仍需跑 probe 检验 AI 是否真读到账本。")
    return 0


# ---------------------------------------------------------------- main


def main():
    _fix_stdout()
    ap = argparse.ArgumentParser(description="上下文无缝衔接工具")
    ap.add_argument("cmd", choices=["init", "cp", "handoff", "status", "probe", "verify"])
    ap.add_argument("--root", default=".", help="项目根目录（默认当前目录）")
    ap.add_argument("--count", type=int, default=3, help="probe: 出题数量（默认3）")
    ap.add_argument("--slug", default="checkpoint", help="检查点 slug（kebab-case，≤4 词）")
    ap.add_argument("--reason", default="", help="触发原因")
    ap.add_argument("--next", dest="next", default="", help="下一步动作")
    ap.add_argument("--verify", default="", help="校验命令与结果")
    ap.add_argument("--blocked", default="", help="阻塞项")
    ap.add_argument("--token-budget", type=int, default=TOKEN_LIMIT)
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    handler = {"init": cmd_init, "cp": cmd_cp, "handoff": cmd_handoff,
               "status": cmd_status, "probe": cmd_probe, "verify": cmd_verify}
    try:
        sys.exit(handler[args.cmd](args) or 0)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
