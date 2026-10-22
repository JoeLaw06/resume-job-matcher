# 检查点索引

| 时间 | slug | 触发原因 | 下一步 |
|---|---|---|---|
| 2026-10-20 18:42 | milestone-core-modules-done | core五模块就位，AI语义评分模块待确认D1-D6后开工 | 确认D1-D6后实现core/llm_scorer.py |
| 2026-10-20 19:17 | milestone-git-repo-init | 启用git版本控制并与上下文沉淀绑定 | 确认D1-D6后实现core/llm_scorer.py的Prompt与JSON解析 |
| 2026-10-20 19:43 | dual-channel-scoring-module | 换会话交接：双通道评分模块 S1-S6 全部完成并实测通过，量化验证 28 份带人工标注简历，融合通道 Spearman 0.9153、档位准确率 92.9%，同时超过规则(0.8519/17.9%)与纯LLM(0.8834/64.3%)两条单通道 | 实现 M2 简历结构化抽取模块 core/resume_extractor.py，从简历文本解析实习起止时间换算月数、补齐教育四字段结构化、切回 strict_experience=True 后重跑验证 |
| 2026-10-20 21:54 | m1-m2-done-await | 换会话交接：M1 交付层 + M2 全链路完成，验收中 | M3 岗位库页 blueprints/job.py |
| 2026-10-20 21:57 | m1-m2-accepted-m3 | 换会话交接：M1 交付层与 M2 均已完成并验收，阻塞解除，下一步 M3 岗位库页 | M3 岗位库页 blueprints/job.py |
| 2026-10-20 22:36 | m1-m2-accepted-m3 | 换会话交接：M1/M2 完成并验收，M3 前置就绪，下一步 M3 岗位库页 | M3 岗位库页 blueprints/job.py（job_data.py 解析器与 jd_file 列已就绪） |
| 2026-10-20 22:37 | all-modules-done-report | 换会话交接：M0~M6 全部完成，下一步报告页展示实习明细 + 论文正文 | templates/report.html 展示 internship_detail 明细（D-030） |
| 2026-10-20 23:20 | parse-consolidation-fixes | 四步校准确认后完成 D-039~D-041：JD 解析收敛单一实现、岗位数据源统一 jobs/、上传文件名 safe_upload_name（修中文名传不上去）、技能词典去重+只补 Cocos Creator；基线 Spearman 0.9153 / 档位 92.9% 无回归 | 报告页展示 internship_detail 明细（D-030） |
| 2026-10-21 10:49 | desktop-pkg-phase2 | 换会话交接：M0~M6 七模块全完成，桌面版 D-042 阶段一（launcher+build.spec）已写完，打包未执行 | 执行 PyInstaller --onedir 打包，产出 dist/，并在无 Python 环境的干净机上验证双击 exe 可启动 |
| 2026-10-21 11:06 | desktop-pkg-phase2 | 换会话交接：M0~M6 七模块全完成，桌面版 D-042 阶段一（launcher+build.spec）已写完，打包未执行 | 执行 PyInstaller --onedir 打包，产出 dist/，并在无 Python 环境的干净机上验证双击 exe 可启动 |
| 2026-10-21 11:29 | d050-mainline-reorder | 四步校准后落账 D-050：主线顺序改为 验收M0-M6 → UI设计 → 整合 → 功能测试 → 打包 | M0~M6 全量验收：跑三条基线 + 补 validate_m3.py + 逐模块核查产出验收清单，产出后停下汇报 |
| 2026-10-21 11:47 | m0-m6-acceptance-done | M0~M6 全量验收完成：4 条基线全绿，发现 3 项待修问题（未擅自修改） | 用户表态 3 项问题后进入 UI 设计（D-050 阶段二） |
| 2026-10-21 17:03 | fixes-and-tech-debt | 修复验收 3 项问题 + 3 项技术约束 + 观察1；离线 ECharts 落地、static/js 补齐、CSS 分三层 | UI 设计（D-050 阶段二），需用户明确指令 |
| 2026-10-21 21:27 | ui-copy-fix-7items | 7 项展示层修正完成（5 项+2 项同类残留）；补写 D-052 落账；STATE 同名小节合并 4→1 | UI 设计（D-050 阶段二），需用户明确指令 |
| 2026-10-21 21:32 | ui-redesign-stage | 换会话交接：M0~M6 全量验收通过 + AI诊断v2.0 + UI前置改进完成，下一步 UI 设计 | UI 设计：templates/ 六模板改版 + static/css/pages/ 视觉重做，等待页优先 |
| 2026-10-22 14:21 | archive-test | 归档功能自测 | 验证后删除 |
| 2026-10-22 14:36 | ui-radiant-done | 换会话交接：UI 改版 P1~P6 全部完成，Radiant 风格落地 | 整合 M0-M6 与新 UI：全站视觉走查 + 完全体功能测试 |
| 2026-10-22 14:37 | ui-radiant-done | 换会话交接：UI 改版 P1~P6 全部完成，Radiant 风格落地 | 整合 M0-M6 与新 UI：全站视觉走查 + 完全体功能测试 |
| 2026-10-22 14:40 | ui-radiant-done | 换会话交接：UI 改版 P1~P6 全部完成，Radiant 风格落地 | 整合 M0-M6 与新 UI：全站视觉走查 + 完全体功能测试 |
| 2026-10-22 20:11 | paper-phase | 打包完成，进入论文阶段 | 论文正文 |
