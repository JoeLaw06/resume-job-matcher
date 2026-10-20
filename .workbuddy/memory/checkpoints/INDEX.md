# 检查点索引

| 时间 | slug | 触发原因 | 下一步 |
|---|---|---|---|
| 2026-10-20 18:42 | milestone-core-modules-done | core五模块就位，AI语义评分模块待确认D1-D6后开工 | 确认D1-D6后实现core/llm_scorer.py |
| 2026-10-20 19:17 | milestone-git-repo-init | 启用git版本控制并与上下文沉淀绑定 | 确认D1-D6后实现core/llm_scorer.py的Prompt与JSON解析 |
| 2026-10-20 19:43 | dual-channel-scoring-module | 换会话交接：双通道评分模块 S1-S6 全部完成并实测通过，量化验证 28 份带人工标注简历，融合通道 Spearman 0.9153、档位准确率 92.9%，同时超过规则(0.8519/17.9%)与纯LLM(0.8834/64.3%)两条单通道 | 实现 M2 简历结构化抽取模块 core/resume_extractor.py，从简历文本解析实习起止时间换算月数、补齐教育四字段结构化、切回 strict_experience=True 后重跑验证 |
| 2026-10-20 21:45 | m2-done-await-acceptance | 换会话交接：M2 全链路完成待验收，M1 状态已核清（D-034） | M1 任务书剩余交付物 blueprints/resume.py + templates/resume.html |
