# CP-20261022-1440-ui-radiant-done.md

- 时间：2026-10-22 14:40
- 触发原因：换会话交接：UI 改版 P1~P6 全部完成，Radiant 风格落地
- Git：branch=main  commit=c0539d7  dirty=yes(3 files)
- 变更文件：workbuddy/memory/HANDOFF.md、.workbuddy/memory/STATE.md、.workbuddy/memory/checkpoints/CP-20261022-1437-ui-radiant-done.md
- 校验：M1 22/22；M2 29/29；M3 22/22；validate_fixes 断言已更新为新类名后全通过
- 决策账本条目数：40
- 阻塞：无

## 状态快照（STATE.md 内联）

```
# 当前状态快照

> **整体覆盖写**。每次刷新 = 此刻的真实状态。
> 硬约束后必须带来源标签：[code] 代码可验证 / [user] 用户指令 / [ai] AI建议待确认

- session_id: manual
- 最后更新: 2026-10-22 14:35
- 项目路径: E:\毕业设计\简历岗位匹配系统
- git 仓库根: E:\毕业设计（main 分支）
- 决策账本: 59 条（D-001~D-059，其中 D-054~D-059 为 UI 改版本轮新增）

## 当前目标

**主线 = D-050 阶段三：整合 M0-M6 与新 UI → 完全体功能测试 → 通关后打包 → 论文正文。**

UI 改版 P1~P6 已全部完成（Radiant 风格落地，8 页全迁移），**不再是待办**。
下一个具体动作：全站视觉走查 + 8 页功能回归，把 UI 改版与 M0~M6 的整合问题一次清掉。

**接手必读**：`E:\WorkBuddy 工作内容\2026-10-21\毕设UI设计\11-UI阶段交接文档.md`
（含 Apple HIG → superdesign Radiant 的风格反转对照表、全部设计令牌、
逐页类名、7 条踩过的坑）。原始效果图源码 `explore/a-*.html` 的数值可直接照抄。

红线：11-10 打包完成；11-20 论文交付；11-25 答辩。
**打包类动作（PyInstaller / dist / build）必须等用户明确指令** —— 用户已划过红线。

## 硬约束

- [user] 真实技术开发，不是增删改查（任务书第 7 条红线）
- [user] 答辩电脑本地运行、能打包带走、不依赖云端；观感要「像软件」—— 双击 exe 弹独立窗口，不接受地址栏
- [user] 规则算法零模型依赖；LLM 仅可选增强，断网/超时必须降级
- [user] 方案按「答辩当天会不会翻车」排序；多阶段任务只做第一阶段就停（D-049）；验收发现问题只报告不擅改
- [user] 产出文件存 `E:\WorkBuddy 工作内容\<日期>\<主题>\`
- [user] 视觉必须对齐**用户提供的效果图**（superdesign Radiant 风格），不接受「差不多」
- [code] 代码在 `简历岗位匹配系统\`，git 根 `E:\毕业设计`（main）；`config_local.py` 含真实 Key 不入库（D-044）
- [code] Python 3.9–3.13 兼容，依赖全用 `>=`；用项目 venv 禁全局 pip（D-010/D-033）
- [code] 岗位数据唯一源 `jobs/`；上传名走 `safe_upload_name()`（D-039/D-040）；不需 JD 图片识别（D-051）
- [code] 改动后必跑 4 条基线（`validate_m1`/`validate_extractor`/`validate_m3`/`validate_fixes`）+ `validate_scoring`
- [code] ECharts 离线携带（`static/vendor/`）**禁 CDN**（D-051）；打包态读 `BASE_DIR`、写 `%LOCALAPPDATA%`，必带 `--collect-data jieba`（D-043/D-045）
- [code] CSS 新样式挂 `body.sd-theme` 下不改旧类名定义（D-056）；验收断言绑功能语义不绑 CSS 类名（D-059）

## 技术选型

| 项 | 选择 | 理由摘要 | 决策ID |
|---|---|---|---|
| 桌面窗口 | pywebview 无边框（frameless=True）+ Edge `--app` 回退 | 交通灯/拖动区域可自绘；Win10 不保证有 WebView2 | D-054 |
| 视觉风格 | superdesign Radiant（电光蓝/两段式巨标题/彩色光晕/胶囊/彩虹辉光） | 效果图源码逐项照抄 | D-055 |
| CSS 分层 | 作用域隔离（`body.sd-theme`），旧类名定义不动 | 旧类名被 9 模板引用，改定义会连锁炸 | D-056 |
| UI 验收 | CDP 抓 pywebview 视口截图，逐页对照效果图 | 抓屏有 DPI 虚拟化且受遮挡影响 | D-057 |
| 窗口能力验证 | 实测报告落档（14 通过/1 失败/1 跳过） | 目标机环境不能假定与开发机一致 | D-058 |
| 断言写法 | 绑功能语义，不绑 CSS 类名 | 类名会随改版变，绑类名会把改版误判成回归 | D-059 |
| 交付形态 | 双击 exe → 独立桌面窗口 | 用户原话「浏览器打开显得不够专业」 | D-042 |
| 双通道融合 | 规则 0.10 / AI 0.90，阈值 66/42/22 | 寻优结果 | D-028 |
| 报告数据 | 独立暂存 + token 传参 | 后台线程无 request 上下文 | D-033 |

## 进行中

- **UI 改版 P1~P6 已完成**（Radiant 风格落地，8 页全迁移，视觉一致性约 92%）。
  P3+P4 曾按 Apple HIG 实现 → **已被用户否决**（D-055）；P6 整体重建为 Radiant 风格
  （新建 `static/css/sd/` 四层，8 页全改）。详见 D-054~D-059 与交接文档。
- **待办（本轮主线）**：全站视觉走查 + 8 页功能回归 → 整合 M0-M6 与新 UI
- **未做**：P7 图表图标细化、P8 Inter 字体（需解冻打包）、P9 打包、P10 总验收

## 已完成

- M0~M6 七模块全部完成并全量验收（M1 22/22、M2 29/29、M3 22/22、validate_fixes 全通过）
- AI 诊断 v2.0「逐条核验」提示词，产出可解释差距项与改进建议（D-052）
- 桌面窗口层落地：无边框窗口 + 交通灯 + 拖动区域 + 原始输出可追溯
- UI 改版 P1~P6 全部完成；D-054~D-059 六条决策补录进账本
- `validate_fixes.py` 断言改为语义断言；`report.css` 死代码清理并修掉 `.job-tab` 覆盖 `.sd-chip` 的冲突

## 未解决问题

| # | 问题 | 说明 | 归属 |
|---|---|---|---|
| 1 | **用户说「还有很多缺陷」但未给清单** | P6 交付后用户原话。**需用户列出具体项** —— 当前唯一外部依赖 | 等用户 |
| 2 | Inter 字体未随包 | 字宽与效果图有细微差异。Inter 是 OFL 许可**可**分发，但要下载字体+改 `build.spec`+解冻打包 | P8 |
| 3 | emoji 跨平台质感 | Windows 用 Segoe UI Emoji（扁平），mac 用 Apple Color Emoji（立体）。形态/尺寸/位置已一致 | 无解 |
| 4 | 旋转锥形渐变边框未用于主流程 | 效果图 CTA/进度条那两处是**静态彩虹辉光**；旋转边框是 superdesign 的 prompt 输入框组件 | 需用户指定位置 |
| 5 | 桌面 vibrancy 透色 | pywebview 的 `vibrancy` 官方标注 macOS only | 无解 |
| 6 | 窗口原生圆角 | DWM 仅 Win11 22H2+ 生效，Win10 无效（已 try/except 降级） | Win10 无解 |
| 7 | Edge `--app` 回退**未实测执行过** | 代码完整，但本机装了 WebView2 155 走的是 pywebview 分支；目标机无 WebView2 才走回退 | P9 目标机验证 |
| 8 | 4 页未逐页精修 | resume/match/jobs/job_detail/about 只套统一组件样式，精致度可能不及首页/报告页 | P6 后续 |

## 故意不做

| 方向 | 否决原因 |
|---|---|
| Apple HIG 视觉风格（系统蓝/多层阴影/左侧栏/Lucide 单色） | **理解偏差**。效果图来自 superdesign.dev，是另一套视觉语言。用户原话：「只是给页面套了一层 macOS 窗口外壳，内部的组件样式…几乎完全没变」。旧层文件保留可回退（D-055） |
| `easy_drag=True`（默认）／Edge `--app` 作主方案 | 前者：拖任意点会移窗口，选简历文字就把窗口甩走（答辩事故级）。后者：无法自绘标题栏，拿不到交通灯（仅保留为回退）（D-054） |
| Tailwind / shadcn-ui / 组件库 / SCSS | 破坏「原生 HTML/CSS/JS」定位与打包流程（build.spec 需重写），默认观感与效果图不符（D-055/D-056） |
| Playwright 截图 / `websocket-client` 依赖 | 前者截的是浏览器不是 pywebview 窗口且要下内核；后者为一次性工具加运行时依赖不划算（D-057） |
| 断言换成 `'sd-ring' in b2`（换新类名） | 治标不治本，下次改版换类名又红。已改为语义断言（D-059） |
| 在目标机上直接试窗口能力 | 答辩前只有一次机会，不能拿它当测试环境（D-058） |

## 下一步

**执行这个动作**：
1. 请用户在下一条消息里列出「还有很多缺陷」的具体项（这是当前唯一的外部依赖）
2. 同时可并行做：全站视觉走查 —— 用 `venv\Scripts\python.exe tools\shoot_cdp.py`
   产出 8 页截图，逐页对照 `E:\WorkBuddy 工作内容\2026-10-21\毕设UI设计\explore\a-*.html`
   找出会有差异的项
3. 修复后跑 4 条基线：`validate_m1.py` / `validate_extractor.py` / `validate_m3.py` / `validate_fixes.py`
4. 目标产出文件：`简历岗位匹配系统\tools\p4_shots\*.png`（更新后的对照截图）

```

## 下一步

整合 M0-M6 与新 UI：全站视觉走查 + 完全体功能测试
