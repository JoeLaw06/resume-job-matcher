# 毕业设计项目长期记忆

> 项目：简历岗位匹配诊断系统（Python + Flask）
> 代码：`E:\毕业设计\简历岗位匹配系统\`　git 根：`E:\毕业设计`（main）
> 认知快照：`.workbuddy\memory\`（DECISIONS.md 决策账本 / STATE.md 状态 / HANDOFF.md 交接）

---

## ★ 正在进行的工作：UI 改造阶段（接手先读）

**交接文档**：`E:\WorkBuddy 工作内容\2026-10-21\毕设UI设计\11-UI阶段交接文档.md`
**原始效果图源码**（全部数值可直接照抄）：
`E:\WorkBuddy 工作内容\2026-10-21\毕设UI设计\explore\a-home.html` / `a-report.html` / `a-waiting.html`

### 设计风格已反转过一次（最容易搞错的一点）

**用户否决了 Apple HIG 风格，当前生效的是 superdesign.dev Radiant 风格。**

- 错误做法（已废弃，`static/css/mac/` 保留但停用）：系统蓝 `#0071E3`、
  24px 单色标题、纯色背景、白底卡片、多层灰阴影、**左侧边栏**、Lucide 单色图标
- 当前做法（`static/css/sd/` 四层，`body.sd-theme`）：电光蓝 `#2b7fff`、
  **46px/800 两段式混排标题**、**纵向渐变+三层彩色光晕**、`#f7f7f9` 灰底卡片 + 1px 极细描边、
  **胶囊 999px 圆角**、**白底胶囊按钮 + 蓝描边 + 焦点环 + 彩虹辉光**、
  **顶部胶囊 chip 导航（无侧边栏）**、**彩色 emoji 图标**

用户原话：「只是给页面套了一层 macOS 窗口外壳，内部的组件样式、UI 视觉风格、
特效表现、字体风格和排版布局几乎完全没变。」

**教训**：拿到风格参考图时，必须先读参考图的**源码 / 设计 token**，
而不是按「风格名」去套另一个产品的设计体系。

### 切换开关

`static/css/pages/base.css` 顶部：注释掉 **5** 行 `sd/` 的 `@import`、
取消 3 行 `mac/` 的注释即可回退。旧层文件未删。

> 2026-10-22 新增第 5 行 `sd/content.css`（五个内容页的专属版式）。
> `content.css` 的规则全挂在 `body.sd-theme` 下，回退后自然不生效。

### 视觉层五层结构（2026-10-22 起）

```
static/css/sd/
  tokens.css     令牌（配色/字阶/圆角/阴影/渐变/动效/间距）
  window.css     窗口壳（38px 标题栏 + url-pill + 顶部胶囊 chip 导航）
  components.css 通用组件（卡片/按钮/表单/表格/标签/chip/语义整卡/统计行/差距列表）
  pages.css      首页 / 等待页 / 报告页 三个关键页的专属布局
  content.css    简历录入 / 岗位匹配 / 岗位库 / 岗位详情 / 关于 五个内容页的专属版式
```

### 两条既定规矩

1. **组件层作用域隔离** —— 新规则挂 `body.sd-theme` 下，**不改** `.btn`/`.card`/`.form-input`
   等旧类名定义（它们被 9 个模板、上百行 CSS 引用，改定义会连锁炸）
2. **重写复杂模板前先 diff 数据字段** —— 已有教训：改报告页业务字段渲染逻辑导致 500
   （`merged_ranges` 是数组不是 dict）。业务字段从 `git show HEAD:<file>` 取原版，只改视觉
   → **已有工具**：`tools/diff_jinja.py`，比对改前/改后模板的 Jinja 字段集合，
   报「丢失字段」即红。改模板前先跑这个。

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
| **截图右边被切 / 拍到别的窗口** | PowerShell 抓屏有 DPI 虚拟化问题（本机缩放 125%） | **用 `tools/shoot_cdp.py`（Chrome DevTools 协议）**，抓 WebView 视口，不受屏幕坐标/DPI/遮挡影响 |
| **CSS 改完效果没变** | 旧规则在新规则之后加载，或没放在同优先级的作用域下 | 确认 `base.css` 的 `@import` 顺序；组件规则一律挂 `body.sd-theme` 下 |
| **属性列表被挤成竖排** | 旧 CSS 的 `grid-template-columns: repeat(auto-fill, minmax(150px,1fr))` 残留 | 只改 `display:flex` 不够，**必须显式写 `grid-template-columns: none`** |
| **CDP 截图整体错位一页** | 页面导航后旧 target 在 `/json/list` 里还留一小会儿，`_find_cdp_target` 抓到上一页的 target | 已修：`shoot_cdp.py` 的 `_find_cdp_target(want_path=...)` 轮询等 URL 匹配的新 target。**根路径 `/` 要归一化**（`''.rstrip('/') or '/'`），否则永远匹配不上 |
| **新 CSS 规则被旧层覆盖** | `pages/*.css` 在 `base.css` **之后**加载（见模板 `<link>` 顺序），同优先级时旧层赢 | 新层规则一律写 `body.sd-theme .sd-page--content X`（0,3,0），压住旧层的 0,1,0 / 0,2,0 |
| **表格某列被裁切** | `white-space:nowrap` 下 `max-width` 完全失效（nowrap 时单元格只会被内容撑开） | 技能列等标签多的列要单独放开 `white-space:normal` + 给 `min-width`；表格外层套 `overflow-x:auto` 的滚动容器 |
| **AI 通道「不可用」但其实调用成功了** | 防线4 规则1 只看 `skill_score == 0` 就判「照抄模板」，把**真实评估出的 0 分**误杀了 | 判据必须加「有无诊断内容」：全 0 **且** gaps/missing/highlights/advice 全空才是照抄（D-061） |
| **失败原因全是「API Key 未配置」** | `_get_client` 的 `except Exception: return None` 把 Key 未读到 / 依赖没装 / 客户端创建失败全伪装成同一句 | 按异常类型分别记录真实原因（D-061）。另注：`validate_fixes.py` 会 `config.API_KEY=''` **故意**造降级样本，库里那批「Key未配」是自测数据不是故障 |
| **一次匹配等 9 分钟** | openai 客户端 `DEFAULT_MAX_RETRIES=2` × 本模块 `LLM_SCORE_MAX_RETRY=2`，超时被放大 | 客户端 `max_retries=0`，重试统一由本模块管（D-061） |
| **打包产物「能启动但全 404」** | `app.py` 用 `__import__()` 动态导入蓝图，PyInstaller 扫不到 → `blueprints/`+`core/` 整个包没进产物；异常又被吞成「[SKIP] 模块尚未创建」 | build.spec 的 `hiddenimports` 补项目内模块 + app.py 改成「模块目录存在却 import 失败 → [FATAL] 终止启动」（D-063） |
| **打包态控制台中文乱码** | PyInstaller 按 UTF-8 编译、Python 按 UTF-8 写 stdout，Windows conhost 默认代码页 GBK | exe 入口 `sys.stdout.reconfigure(encoding='utf-8')`（D-063） |
| **打包交付带了开发残留** | 开发态 db 里有历史匹配记录与带手机号的测试简历 | 用 `tools/build_seed_db.py` 生成干净种子库，build.spec 收 `data_seed/`（D-063） |

## 验证基线（改动后必须回到这些数字）

```
M1 验收            22/22   (tools/validate_m1.py)
M3 验收            22/22   (tools/validate_m3.py)
M2 抽取            29/29 全维度 100%  (tools/validate_extractor.py)
validate_fixes     全通过
防线4 规则回归     19/19   (tools/validate_llm_rules.py)   ← 2026-10-22 新增
评分三通道        规则 0.8451 / 46.4%   AI 0.9252 / 82.1%   融合 0.9101 / 85.7%
档位阈值          66 / 42 / 22   融合权重 规则0.10 / AI0.90
```

任何改动后跑这三个：`tools/validate_m1.py`、`tools/validate_extractor.py`、`tools/validate_scoring.py`。

> **旧数字 0.9153 / 92.9% 已作废**（D-052）——那是 v1.0「模型照抄题目」缺陷下的数字，
> 校验层会把 total 强行重算成四维之和，分数是假分。当前口径以 DECISIONS.md D-052 为唯一权威。

> **2026-10-22 数字再更新**（D-062）：AI `0.9226/84.6%` → **`0.9206/81.5%`**、
> 融合 `0.9101/85.7%` → **`0.9101/82.1%`**。变化来自 D-061 修掉「真实 0 分被误判」
> 后，1 个原本被整条丢弃的跨领域样本进入了统计（该样本修复前**靠 AI 坏掉而侥幸蒙对**）。
> 不是退化，是测量方法修正后的正常结果。

> **2026-10-23 数字再更新**（D-065，当前口径）：AI `0.9206/81.5%` → **`0.9252/82.1%`**、
> 融合 `0.9101/82.1%` → **`0.9101/85.7%`**。**样本数没变（28 份），没有丢任何样本** ——
> 变化来自 D-065 修掉「防线4 触发后的重试提醒不对症」：
> 修复前 28 个样本里有 **1 个**被防线拦下降级（llm_score=None），
> 修复后 **28/28 全部有效**。规则通道 `0.8451/46.4%` 始终未变。
> **现行口径以 D-065 为准。**

## 记忆分层

- 项目专属的举例、夹具、排查过程 → 写在本项目账本里（`.workbuddy\memory\`）
- 跨项目的强制规则、协作偏好 → 写用户级 `C:\Users\ADMIN\.workbuddy\user-<uid>-personal\MEMORY.md`
- **判定口径**：这条信息在一个与本项目无关的对话里出现，会不会显得突兀？会 → 就不能进全局层。
