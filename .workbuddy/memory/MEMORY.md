# 毕业设计项目长期记忆

> 项目：简历岗位匹配诊断系统（Python + Flask）
> 代码：`E:\毕业设计\简历岗位匹配系统\`　git 根：`E:\毕业设计`（main）
> 认知快照：`.workbuddy\memory\`（DECISIONS.md 决策账本 / STATE.md 状态 / HANDOFF.md 交接）

---

## 协作节奏（强制）

- **方案选定 ≠ 授权执行全部阶段**。用户确认方案后，只做**第一阶段**，
  做完必须停下来汇报、给可验证的实物（截图/运行结果），等用户明确说"继续"再往下走。
  一次把多阶段做完再汇报，等于替用户做了验收判断。
- **打包/发布类动作尤其要等明确指令**。项目未验收、UI 未定稿时打包，
  产出的必然是要重做的东西，还会污染项目目录（dist/build 数百 MB）。
- 用户在长任务中会喊停（"你到底在干嘛"、"我还没让你打包呢"）。听到就**立刻停手**，
  清理已产生的中间产物，简短说明现状，问下一步做什么。不要辩解。

## 交付形态（已定 D-042）

- 目标形态：**双击 exe → 独立桌面窗口**（不是浏览器页面），目标机零环境依赖。
- 用户原话：「浏览器打开显得不够专业」「只要是风险最小的方案」。
  评估方案风险时，**按「答辩当天会不会翻车」排序**，不要按「我这边开发工时」排序。
- 落地路径（按阶段，每阶段完成后停下确认）：
  1. `launcher.py` 窗口化 —— pywebview 优先，自动回退 Edge `--app`（Win10 不保证有 WebView2）
  2. PyInstaller `--onedir` 打包 —— `--collect-data jieba`（漏了会静默失效）、
     `--collect-all pymupdf pythonnet`
  3. 干净机验证 → 产出 zip 到 `E:\WorkBuddy 工作内容\<日期>\<主题>\`
- 时间红线：**11-10 前完成打包 + 干净机验证**（11-20 论文交付、11-25 答辩）。

## 打包相关的既有约定

- `dist/` 与 `build/` 已进 `.gitignore`，不入库（可由 `build.spec` 重新生成）。
- 打包态路径约定（`config.py`）：
  - 读资源（templates/static/jobs/...）→ `BASE_DIR` = exe 同级 `_internal`
  - 写数据（data/uploads）→ `WRITABLE_DIR` = `%LOCALAPPDATA%\ResumeJobMatcher`
    （装到 Program Files 会只读，必须落到用户目录）
  - 种子库随包携带，首次运行复制到可写位置（`core/database.py` 的 `_seed_database_if_needed`）
  - API Key 三处查找：exe 同级 → 可写目录 → `_internal`（现场换 Key 不用重新打包）

## 反复出现的坑（同类问题再次出现时先查这里）

| 症状 | 根因 | 位置 |
|---|---|---|
| 中文文件名上传报「不支持的文件格式」 | `secure_filename()` 会把纯中文名的扩展名清空 | D-040，`core/parser.py: safe_upload_name()` |
| 岗位库页与匹配页对同一岗位给出不同学历 | 两条解析路径各写一份实现 | D-039，收敛到 `core/job_data.py` |
| 薪资全是 NULL | 正则要求区间两侧带单位（`8K-15K`），真实 JD 是 `14-20K` | D-039 |
| 技能词典条数与实际生效数对不上 | canonical UNIQUE 约束会静默丢弃重复项 | D-041，`seed_skills()` 改报实际行数 |
| 改技能词典后档位准确率骤降 | 加了泛化词（如 RPA），变成"人人命中"的噪声项 | D-041，改完必须重跑 `tools/validate_scoring.py` |
| 服务在文件写入时崩溃 | Flask `debug=True` 热重载加载到半成品文件 | D-037，debug 默认关闭 |
| 同一份数据两个结论 | 寻优路径自己重算而非复用 `fuse()` | D-028 |

## 验证基线（改动后必须回到这些数字）

```
M1 验收            22/22   (tools/validate_m1.py)
M3 验收            22/22   (tools/validate_m3.py)
M2 抽取            29/29 全维度 100%  (tools/validate_extractor.py)
validate_fixes     全通过
评分三通道        规则 0.8451 / 46.4%   AI 0.9226 / 84.6%   融合 0.9101 / 85.7%
档位阈值          66 / 42 / 22   融合权重 规则0.10 / AI0.90
```

任何改动后跑这三个：`tools/validate_m1.py`、`tools/validate_extractor.py`、`tools/validate_scoring.py`。

> **旧数字 0.9153 / 92.9% 已作废**（D-052）——那是 v1.0「模型照抄题目」缺陷下的数字，
> 校验层会把 total 强行重算成四维之和，分数是假分。当前口径以 DECISIONS.md D-052 为唯一权威。

## 记忆分层

- 项目专属的举例、夹具、排查过程 → 写在本项目账本里（`.workbuddy\memory\`）
- 跨项目的强制规则、协作偏好 → 写用户级 `C:\Users\ADMIN\.workbuddy\user-<uid>-personal\MEMORY.md`
- **判定口径**：这条信息在一个与本项目无关的对话里出现，会不会显得突兀？会 → 就不能进全局层。
