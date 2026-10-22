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
ARCHIVE_NAME = "DECISIONS_ARCHIVE.md"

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
    """按 '## ' 标题切分 STATE.md。

    同名小节会被**合并**（内容按出现顺序拼接），而不是只保留最后一个。
    原因：AI 刷新 STATE 时常写成「在末尾追加新小节」而非「覆盖对应小节」，
    导致同名小节堆叠（如多个 '## 进行中'）。旧实现只保留最后一个，
    前面的段落被静默吞掉 —— 表现为交接摘要丢失内容且完全无报错。
    合并后即使小节重复也不会丢信息，重复情况由 verify 单独报黄标。
    """
    out, cur, buf = {}, "_preamble", []

    def flush(key, lines):
        body = "\n".join(lines).strip()
        if not body:
            return
        if key in out:
            out[key] = out[key] + "\n\n" + body
        else:
            out[key] = body

    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            flush(cur, buf)
            cur, buf = m.group(1).strip(), []
        else:
            buf.append(line)
    flush(cur, buf)
    return out


def duplicate_sections(text: str) -> dict:
    """统计 STATE.md 中重复出现的小节标题，返回 {标题: 次数}。"""
    counts = {}
    for line in text.splitlines():
        m = re.match(r"^##\s+(.+?)\s*$", line)
        if m:
            k = m.group(1).strip()
            counts[k] = counts.get(k, 0) + 1
    return {k: v for k, v in counts.items() if v > 1}


def count_decisions(text: str) -> int:
    return len(re.findall(r"^###\s+D-\d+", text, re.M))


# ---------------------------------------------------------------- 账本切分

# 决策条目块的起始行：'### D-0xx | ... | 状态:xxx'
_ENTRY_HEAD = re.compile(r"^###\s+(D-\d+)\s*\|", re.M)


def split_ledger(text: str) -> tuple:
    """把账本切成 (头部, [(决策号, 完整条目文本), ...])。

    头部 = 第一个决策条目之前的所有内容（标题、只追加规则、取代关系索引）。
    条目 = 从 '### D-0xx' 行起，到下一个 '### D-0xx' 行之前（含中间的分隔线）。
    条目文本原样保留（不 strip 内容），保证归档后正文一字不差。
    """
    matches = list(_ENTRY_HEAD.finditer(text))
    if not matches:
        return text, []
    head = text[:matches[0].start()]
    entries = []
    for i, mm in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        entries.append((mm.group(1), text[mm.start():end]))
    return head, entries


def entry_status(block: str) -> str:
    """取条目的状态字段文本（'生效' / '已取代（...）' / ...）。"""
    m = re.search(r"状态[:：]\s*([^\n|]+)", block)
    return m.group(1).strip() if m else ""


def is_superseded(block: str) -> bool:
    """是否已被取代（状态含 '已取代'）。"""
    return "已取代" in entry_status(block)


def _archive_pointer(kept_count: int, archived_count: int, first_archived: str,
                     last_archived: str, archive_name: str,
                     kept_ids: list = None, kept_note: str = "") -> str:
    kept_ids = kept_ids or []
    id_range = ""
    if kept_ids:
        id_range = f"，编号跨 {kept_ids[0]} ~ {kept_ids[-1]}"
    note = f"\n- 保留条目中包含「已被取代」与「取代关系索引内」的条目{kept_note}，\n" \
           f"  它们是新会话理解「为什么改成现在这样」的关键锚点，不可归档。\n" if kept_note else ""
    return (
        f"\n## 归档说明\n\n"
        f"- 本文件为**当前活跃账本**，保留 {kept_count} 条决策{id_range}。\n"
        f"- 另有 {archived_count} 条更早的决策（{first_archived} ~ {last_archived}）已移至\n"
        f"  [`{archive_name}`](./{archive_name})，正文原文保留，**未做任何删改**。\n"
        f"- 决策总条数不变（活跃 + 归档 = 全部），只是物理上分了两个文件。\n"
        f"- 回查旧决策：`grep \"{first_archived}\" {archive_name}`\n"
        f"- 取代关系索引见上方表格，始终留在本文件头部，不会随归档丢失。\n"
        f"{note}"
    )


def cmd_archive(args):
    """把旧决策条目移出主账本，落到独立归档文件。

    设计原则（与账本「只追加」规则不冲突）：
      - 归档是**搬迁**，不是删除 —— 条目正文原文逐字保留在归档文件
      - 主账本头部规则、取代关系索引、归档指针始终留在主账本
      - **已被取代的决策永不归档**（它们是新会话理解"为什么改"的关键锚点）
      - 归档后主账本条数 = 保留数 + 被取代条目数
      - 幂等：归档文件已存在则追加，不覆盖
    """
    root = Path(args.root).resolve()
    m = mem_root(root)
    dec_p = m / "DECISIONS.md"
    if not dec_p.exists():
        print(f"[archive] 错误：找不到 {dec_p}", file=sys.stderr)
        return 2

    dec = read_text(dec_p)
    head, entries = split_ledger(dec)
    if not entries:
        print("[archive] 账本无决策条目，无需归档", file=sys.stderr)
        return 2

    keep_n = args.keep if args.keep > 0 else MAX_DECISIONS_KEPT
    total = len(entries)

    # ── 选出保留集合 ──────────────────────────────────────────
    # 保留规则（三条，缺一不可）：
    #   ① 最近 keep_n 条
    #   ② 已被取代的条目 —— 它们是新会话理解"为什么改"的关键锚点
    #   ③ 取代关系索引里出现的所有编号 —— 索引是当前生效链的入口，
    #      若把被取代者或取代者归档掉，新会话在主账本里就找不到
    #      「现行阈值/权重/一致性口径」这类当前有效的约束。
    superseded = {d for d, b in entries if is_superseded(b)}
    indexed = set(re.findall(r"D-\d{3}", head))
    tail_keep = entries[-keep_n:] if keep_n < total else entries[:]
    tail_ids = {d for d, _ in tail_keep}

    kept, to_archive = [], []
    for d, b in entries:
        if d in tail_ids or d in superseded or d in indexed:
            kept.append((d, b))
        else:
            to_archive.append((d, b))

    # 全部保留则无事可做
    if not to_archive:
        print(f"[archive] 无需归档：账本 {total} 条，其中 {len(superseded)} 条已被取代"
              f"（永不归档），其余均在保留窗口内")
        return 0

    # ── 预览模式 ──────────────────────────────────────────────
    if args.dry_run:
        print(f"[archive] 预览（--dry-run，未写入任何文件）")
        print(f"  账本总条数 : {total}")
        print(f"  保留条数   : {len(kept)}")
        print(f"  归档条数   : {len(to_archive)}")
        print(f"  归档范围   : {to_archive[0][0]} ~ {to_archive[-1][0]}")
        print(f"  归档文件   : {m / ARCHIVE_NAME}")
        print(f"  主账本预计 : {total - len(to_archive)} 条")
        print(f"  永不归档   : 被取代 {sorted(superseded) or '无'}"
              f"；取代索引内 {sorted(indexed) or '无'}")
        print("-" * 52)
        for d, _ in to_archive:
            print(f"  将归档 {d}")
        return 0

    # ── 写归档文件 ────────────────────────────────────────────
    arch_p = m / ARCHIVE_NAME
    if arch_p.exists():
        old_arch = read_text(arch_p)
        # 幂等：已归档过的条目不再重复搬
        already = set(re.findall(r"^###\s+(D-\d+)\s*\|", old_arch, re.M))
        dup = [d for d, _ in to_archive if d in already]
        if dup:
            print(f"[archive] 跳过 {len(dup)} 条已在归档文件中的条目: "
                  f"{dup[0]} ~ {dup[-1]}")
            to_archive = [(d, b) for d, b in to_archive if d not in already]
            kept += [(d, b) for d, b in entries
                     if d in already and d not in {x for x, _ in kept}]
        if not to_archive:
            print("[archive] 全部候选条目已在归档文件中，无需追加")
            return 0
    else:
        old_arch = ""

    if old_arch:
        new_arch = old_arch.rstrip() + "\n\n---\n\n"
    else:
        new_arch = (
            f"# 决策账本 · 归档卷\n\n"
            f"> 本文件存放从 `DECISIONS.md` 移出的历史决策条目。\n"
            f"> **正文原样搬迁，未做任何删改**；主账本 `DECISIONS.md` 保留头部规则、\n"
            f"> 取代关系索引与当前活跃条目。\n"
            f"> 回查方式：`grep \"D-0xx\" DECISIONS_ARCHIVE.md`。\n"
            f"> 归档时间：{ts_human(now())}\n\n---\n\n"
        )
    for _, b in to_archive:
        # 剥掉条目尾部自带的分隔线，归档文件统一用一个 --- 分隔，
        # 否则会出现双重分隔线（原条目带一个 + 归档追加一个）
        body = re.sub(r"(?:\n[ \t]*---[ \t]*)+$", "", b.rstrip())
        new_arch += body.rstrip() + "\n\n---\n\n"
    new_arch = new_arch.rstrip() + "\n"
    write_text(arch_p, new_arch)

    # ── 重写主账本 ────────────────────────────────────────────
    kept_ids = [d for d, _ in kept]
    new_head = head.rstrip() + "\n"
    if "## 归档说明" not in new_head:
        kept_note = ""
        if superseded:
            kept_note = f"（如 {'、'.join(sorted(superseded))}）"
        new_head += _archive_pointer(
            len(kept), len(to_archive),
            to_archive[0][0], to_archive[-1][0], ARCHIVE_NAME,
            kept_ids=kept_ids, kept_note=kept_note)
    new_dec = new_head + "\n" + "\n".join(
        re.sub(r"(?:\n[ \t]*---[ \t]*)+$", "", b.rstrip()) + "\n\n---\n\n"
        for _, b in kept)
    write_text(dec_p, new_dec)

    print(f"[archive] 归档完成")
    print(f"  归档文件 : {arch_p}")
    print(f"  归档条数 : {len(to_archive)}（{to_archive[0][0]} ~ {to_archive[-1][0]}）")
    print(f"  主账本   : {dec_p}")
    print(f"  保留条数 : {len(kept)} / 总计 {total + len(to_archive)} 条")
    if superseded:
        print(f"  保留被取代条目（永不归档）: {'、'.join(sorted(superseded))}")
    print(f"  回查方式 : grep \"{to_archive[0][0]}\" {ARCHIVE_NAME}")
    return 0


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

    TPL = """# 交接摘要

- 生成时间: {ts}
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

    def build():
        return TPL.format(ts=ts_human(dt), root=root, dec_p=dec_p,
                           goals=goals, constraints=constraints, selection=selection,
                           done=done, doing=doing, openq=openq, notdo=notdo,
                           nxt=nxt, recent_txt=recent_txt)

    out = build()
    tok = estimate_tokens(out)
    trimmed = []

    # ── 多级裁剪：改变量，最后统一重建 ──────────────────────────
    # 设计说明：早期版本用「增量 replace 链」——每档裁完就 out.replace(旧文本)。
    # 但同一段被裁过后，后续档再用**原始文本**去 replace 就匹配不到了，
    # 导致「已定选型(进一步精简)」等档静默失效（脚本正常退出、token 估算正常，
    # 但段内容纹丝不动）。现在改为：各档只修改局部变量（selection/notdo/...），
    # 全部裁完再统一 build() 一次。
    #
    # 裁剪优先级（信息价值低 → 高）：
    #   已完成 → 最近决策回显 → 不要再提 → 已定选型 → 进行中 → 硬约束
    # 关键原则：目标 / 下一步 / 未解决问题 为必读项，永不裁剪。

    # ① 「已完成」：里程碑长文一律折叠，git 历史与 checkpoints/ 可回溯
    done_full = done
    notdo_full = notdo
    selection_full = selection
    doing_full = doing
    constraints_full = constraints

    if tok > budget:
        done = "\n".join(done_full.splitlines()[:2]) or "（略）"
        done += "\n  （已裁剪，完整里程碑见 checkpoints/ 与 git log）"
        trimmed.append("已完成")
        out = build()
        tok = estimate_tokens(out)

    if tok > budget:
        recent_txt = "（已裁剪，完整账本见 DECISIONS.md）"
        trimmed.append("最近决策回显")
        out = build()
        tok = estimate_tokens(out)

    if tok > budget:
        # 「不要再提」：保留最近条目（越新的否决越关键），旧的折进账本
        keep = [l for l in notdo_full.splitlines() if l.strip()][-8:]
        if keep:
            notdo = "\n".join(keep) + \
                "\n- （较早的已否决项已折叠，完整清单见 DECISIONS.md 与 STATE.md「故意不做」）"
            trimmed.append("不要再提(仅保留最近8条)")
            out = build()
            tok = estimate_tokens(out)

    if tok > budget:
        # 「已定选型」：按决策号排序，保留「奠基 3 条 + 最新 8 条」，中间折叠。
        # 奠基决策（架构/红线/零模型依赖）不能丢，最新决策（当前生效口径）不能丢，
        # 中间演进过程可从账本回查。
        lines = selection_full.splitlines()
        if len(lines) > 4:
            head, sep, data = lines[0], lines[1], [l for l in lines[2:] if l.strip()]
            KEY = re.compile(r"D-0(\d\d)")
            scored = []
            for idx, l in enumerate(data):
                km = KEY.search(l)
                scored.append((int(km.group(1)) if km else 999, idx, l))
            scored.sort(key=lambda x: (x[0], x[1]))
            keep_idx = set(range(min(3, len(scored))))
            keep_idx |= set(range(max(0, len(scored) - 8), len(scored)))
            keep = [data[i] for i in sorted(keep_idx)]
            selection = head + "\n" + sep + "\n" + "\n".join(keep) + \
                "\n| … | （中间演进项已折叠，完整表见 STATE.md） | | |"
            trimmed.append("已定选型(奠基3+最新8)")
            out = build()
            tok = estimate_tokens(out)

    if tok > budget:
        # 「进行中」段裁剪。不能靠"保留含 D-0xx 的行"——项目推进到几十条决策后，
        # 几乎每行都带决策号，等于一行没裁。正确做法是**保留指针但截断描述**：
        # 决策号本身就是回查入口，长的细节可从 STATE.md 与账本取。
        doing_lines = [l for l in doing_full.splitlines() if l.strip()]
        keep_doing = [l for l in doing_lines[:3]]
        for l in doing_lines[3:]:
            dm = re.search(r"D-0\d\d", l)
            if dm and l not in keep_doing:
                cut = dm.end()
                keep_doing.append(l[:cut] + " " + l[cut:cut + 50].split("。")[0][:50])
        if keep_doing and len(keep_doing) < len(doing_lines):
            doing = "\n".join(keep_doing) + \
                f"\n  - （另有 {len(doing_lines) - len(keep_doing)} 条进展细节已折叠，" \
                "完整内容见 STATE.md「进行中」）"
            trimmed.append("进行中(保留状态要点与决策指针)")
            out = build()
            tok = estimate_tokens(out)

    if tok > budget:
        # 「硬约束」原本是必读项，但项目从 4 个模块长到 8 个模块 + 桌面版后，
        # 硬约束段会撑爆预算。按「保留规则性约束、折叠描述性条目」处理 ——
        # 描述性内容可从 STATE.md 回查，规则性约束（红线、本地运行、零模型依赖）
        # 必须留。
        cons_lines = [l for l in constraints_full.splitlines() if l.strip()]
        keep_cons, n_fold = [], 0
        for l in cons_lines:
            if (("[user]" in l or "[code]" in l) and len(l) < 90) or any(
                    k in l for k in ("红线", "本地", "零模型", "答辩", "API Key", "不依赖")):
                keep_cons.append(l)
            else:
                n_fold += 1
        if n_fold:
            constraints = "\n".join(keep_cons) + \
                f"\n- （另有 {n_fold} 条描述性约束已折叠，完整清单见 STATE.md「硬约束」）"
            trimmed.append(f"硬约束(保留{len(keep_cons)}条规则性/折叠{n_fold}条描述性)")
            out = build()
            tok = estimate_tokens(out)

    if tok > budget:
        # 「已定选型」兜底：只留奠基 2 + 最新 4
        lines = selection_full.splitlines()
        if len(lines) > 4:
            head, sep, data = lines[0], lines[1], [l for l in lines[2:] if l.strip()]
            KEY = re.compile(r"D-0(\d\d)")
            scored = []
            for i, l in enumerate(data):
                km = KEY.search(l)
                scored.append((int(km.group(1)) if km else 999, i, l))
            scored.sort(key=lambda x: (x[0], x[1]))
            keep_idx = set(range(min(2, len(scored))))
            keep_idx |= set(range(max(0, len(scored) - 4), len(scored)))
            keep = [data[i] for i in sorted(keep_idx)]
            selection = head + "\n" + sep + "\n" + "\n".join(keep) + \
                "\n| … | （中间演进项已折叠，完整表见 STATE.md） | | |"
            trimmed.append("已定选型(奠基2+最新4)")
            out = build()
            tok = estimate_tokens(out)

    if tok > budget:
        keep = [l for l in notdo_full.splitlines() if l.strip()][-4:]
        if keep:
            notdo = "\n".join(keep) + \
                "\n- （较早的已否决项已折叠，完整清单见 DECISIONS.md）"
            trimmed.append("不要再提(仅保留最近4条)")
            out = build()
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
    arch_p = m / ARCHIVE_NAME
    if arch_p.exists():
        _, arch_entries = split_ledger(read_text(arch_p))
        arch_ids = [d for d, _ in arch_entries]
        print(f" 归档条目      : {len(arch_ids)} 条"
              + (f"（{arch_ids[0]} ~ {arch_ids[-1]}，见 {ARCHIVE_NAME}）" if arch_ids else ""))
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
    # 8. STATE 是否漏了账本里的最新决策（账本与快照漂移）
    if entries and state.strip():
        last_did = entries[-1][0]
        if last_did not in state:
            problems.append(
                f"[红] 账本最新决策 {last_did} 未出现在 STATE.md —— "
                "快照与账本漂移，接手者会看不到这条决策")
        # 8b. STATE 头部声明的条数是否与实际一致
        # 注意：归档后 STATE 里的「决策账本: N 条」指**总条数**（活跃 + 归档），
        # 不能直接跟主账本条数比，否则归档后一律误报。
        arch_count = 0
        arch_p_cnt = m / ARCHIVE_NAME
        if arch_p_cnt.exists():
            _, arch_ents_cnt = split_ledger(read_text(arch_p_cnt))
            arch_count = len(arch_ents_cnt)
        total_decisions = len(entries) + arch_count
        dm = re.search(r"决策账本[:：]\s*(\d+)\s*条", state)
        if dm and int(dm.group(1)) != total_decisions:
            problems.append(
                f"[红] STATE.md 头部声明账本 {dm.group(1)} 条，实际 {total_decisions} 条"
                + (f"（活跃 {len(entries)} + 归档 {arch_count}）" if arch_count else "")
                + " —— 刷新快照时漏改了计数")
        # 8c. 最近 3 条决策是否都在 STATE 里出现（防止只同步了老决策）
        missing_recent = [d for d, _ in entries[-3:] if d not in state]
        for d in missing_recent:
            problems.append(f"[红] 最近决策 {d} 未同步到 STATE.md")
        # 8d. STATE 是否引用了账本里不存在的决策号（决策已定但没落账）
        # 注意：归档后，主账本只保留最近若干条，**归档卷里的条目同样算「已落账」**。
        # 若只查主账本，归档过的历史决策会被误报成「未落盘」。
        valid_ids = {d for d, _ in entries}
        arch_p_tmp = m / ARCHIVE_NAME
        if arch_p_tmp.exists():
            _, arch_ents_tmp = split_ledger(read_text(arch_p_tmp))
            valid_ids |= {d for d, _ in arch_ents_tmp}
        cited = set(re.findall(r"D-(\d{3})", state))
        ghost = sorted("D-" + c for c in cited if "D-" + c not in valid_ids)
        for g in ghost:
            problems.append(
                f"[红] STATE.md 引用了 {g}，但账本与归档卷里都没有这条决策 —— "
                "该决策尚未落盘，接手者会查不到")
    # 9. STATE 小节重复（同名小节堆叠）
    dups = duplicate_sections(state)
    for k, v in dups.items():
        problems.append(
            f"[黄] STATE.md 小节「{k}」重复出现 {v} 次 —— "
            "刷新时应覆盖对应小节而不是追加同名小节")

    # 10. 归档文件一致性（归档后主账本与归档卷的并集必须等于原始总条数）
    arch_p = m / ARCHIVE_NAME
    if arch_p.exists():
        arch_txt = read_text(arch_p)
        _, arch_entries = split_ledger(arch_txt)
        arch_ids = [d for d, _ in arch_entries]
        main_ids = [d for d, _ in entries]
        dup_ids = sorted(set(arch_ids) & set(main_ids))
        if dup_ids:
            problems.append(
                f"[红] {len(dup_ids)} 条决策同时存在于主账本与归档文件: "
                f"{dup_ids[0]} ~ {dup_ids[-1]} —— 归档会重复，改正其一")
        if len(set(arch_ids)) != len(arch_ids):
            problems.append(f"[红] 归档文件内部有重复决策条目 —— 归档被重复执行过")
        # 编号连续性：主账本与归档合起来应覆盖 1..max
        all_ids = sorted(set(arch_ids) | set(main_ids),
                         key=lambda x: int(x.split("-")[1]))
        if all_ids:
            nums = [int(x.split("-")[1]) for x in all_ids]
            gaps = [n for n in range(1, max(nums) + 1) if n not in nums]
            if gaps:
                problems.append(
                    f"[红] 决策编号有缺口: 缺 {gaps[:8]}{'...' if len(gaps) > 8 else ''} "
                    f"—— 决策可能在归档或编辑中丢失")
            if min(nums) != 1:
                problems.append(
                    f"[红] 决策编号从 {min(nums)} 开始，D-001 缺失 —— "
                    "最早的决策可能已丢失")
        # 归档条目必须有完整四字段
        for did, blk in arch_entries:
            for f in ("决策", "理由", "否决的替代方案", "推翻此决策的触发条件"):
                if not _field(blk, f).strip():
                    problems.append(
                        f"[红] 归档条目 {did} 缺失「{f}」字段 —— 归档搬迁时内容损坏")
                    break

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
    ap.add_argument("cmd", choices=["init", "cp", "handoff", "status", "probe",
                                     "verify", "archive"])
    ap.add_argument("--root", default=".", help="项目根目录（默认当前目录）")
    ap.add_argument("--count", type=int, default=3, help="probe: 出题数量（默认3）")
    ap.add_argument("--slug", default="checkpoint", help="检查点 slug（kebab-case，≤4 词）")
    ap.add_argument("--reason", default="", help="触发原因")
    ap.add_argument("--next", dest="next", default="", help="下一步动作")
    ap.add_argument("--verify", default="", help="校验命令与结果")
    ap.add_argument("--blocked", default="", help="阻塞项")
    ap.add_argument("--token-budget", type=int, default=TOKEN_LIMIT)
    ap.add_argument("--keep", type=int, default=0,
                    help="archive: 主账本保留多少条最近决策（0=用默认 %d）" % MAX_DECISIONS_KEPT)
    ap.add_argument("--dry-run", action="store_true",
                    help="archive: 只预览不写入")
    ap.add_argument("--strict", action="store_true")
    args = ap.parse_args()

    handler = {"init": cmd_init, "cp": cmd_cp, "handoff": cmd_handoff,
               "status": cmd_status, "probe": cmd_probe, "verify": cmd_verify,
               "archive": cmd_archive}
    try:
        sys.exit(handler[args.cmd](args) or 0)
    except KeyboardInterrupt:
        sys.exit(130)


if __name__ == "__main__":
    main()
