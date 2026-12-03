# tools/ —— 脚本索引

这里放的是**开发与验证期使用的脚本**，不参与运行时。
按用途分四个子目录，另有若干 JSON 报告留在本层。

> 所有脚本都要用项目虚拟环境跑：`venv\Scripts\python.exe tools\xxx\yyy.py`

---

## gen/ —— 数据生成

| 脚本 | 作用 | 产出 |
|---|---|---|
| `gen_demo_resumes.py` | 生成演示用简历（虚构人物，供离线演示与回归用） | `resources/demo_data/resumes/*.pdf` |
| `gen_resumes_from_jd.py` | 按 JD 反推生成高 / 中 / 低三档简历，作为人工标注测试集 | `resources/resumes/*.pdf` + `tools/resumes_manifest.json` |
| `jd_image_to_txt.py` | JD 截图 → 识别 → 标准 JD 文本（离线批处理用，运行时走 `core/jd_ocr.py`） | `resources/jobs/*.txt` |
| `build_seed_db.py` | 从开发库生成随包种子库（保留岗位与技能词典，清空测试记录） | `data_seed/`、`data_seed_user/` |
| `fix_legacy_resumes.py` | 修复 M2 接入前落库的旧格式简历记录 | 直接改库 |
| `resume_renderer.py` | 简历 PDF 渲染模块，被上面两个生成器调用 | — |

---

## validate/ —— 回归校验（改算法后必跑）

| 脚本 | 校验对象 | 输出 |
|---|---|---|
| `validate_scoring.py` | **双通道评分**：两通道与人工标注的 Spearman 相关、档位准确率、逐份明细 | `validation_report.json` |
| `validate_extractor.py` | 结构化抽取准确率（教育四字段 / 实习月数 / 项目 / 技能） | `extraction_report.json` |
| `validate_jd_ocr.py` | JD 图片识别保真度与字段合规 | `jd_ocr_report.json` |
| `validate_m1.py` | M1 简历录入与解析：22 项边界用例（空文件 / 超长 / 乱码 / 扩展名白名单） | 控制台 |
| `validate_m3.py` | M3 岗位库：导入、检索、字段完整性 | 控制台 |
| `validate_llm_rules.py` | LLM 输出五道防线的规则校验 | 控制台 |
| `validate_fixes.py` | 历史 bug 的回归用例（防止改回去） | 控制台 |
| `verify_no_dev_deps.py` | 交付包不依赖开发期包 | 控制台 |
| `verify_dist*.py` | 打包产物冒烟：启动、匹配、完整用户流程 | 控制台 |
| `verify_window.py` | 桌面窗口方案（pywebview → Edge 回退） | `verify_window_report.json` |
| `verify_edge_fallback.py` | 仅验证 Edge `--app` 回退路径 | 控制台 |
| `verify_charts.js` | 报告页图表在无网络下的渲染（需 `npm i jsdom`） | 控制台 |

**最常跑的两个**：

```bash
venv\Scripts\python.exe tools\validate\validate_scoring.py   # 改评分算法后
venv\Scripts\python.exe tools\validate\validate_m1.py        # 改解析逻辑后
```

`validation_cache.json` 缓存了 LLM 调用结果，重跑约几秒；删掉它会重新调 API，
可用来验证 `temperature=0` 下输出是否稳定。

---

## dev/ —— 截图与取证（仅开发期）

| 脚本 | 作用 |
|---|---|
| `capture_window.py` | 抓取应用窗口截图 |
| `shoot_cdp.py` / `shoot_report.py` | 通过 CDP 驱动浏览器截取页面 |
| `verify_p2_window.py` | UI 改造期的窗口能力验证 |

这几个依赖本机 Chrome / Edge 调试端口，换机器不一定能直接跑。界面图已归档在
`docs/screenshots/`，一般不需要重跑。

`screenshot.js` / `verify_charts.js` 依赖 npm 包（`puppeteer-core` / `jsdom`），
仓库未锁 JS 依赖版本，需要自行 `npm install`。

---

## 本层文件

| 文件 | 说明 |
|---|---|
| `fixtures/jd_images/` | 15 张真实 JD 截图，`validate_jd_ocr.py` 的输入 |
| `validation_report.json` | 评分算法验证结果（README 中那张表的来源） |
| `validation_cache.json` | LLM 调用缓存 |
| `extraction_report.json` / `jd_ocr_report.json` | 抽取与 OCR 的验证明细 |
| `tools/resumes_manifest.json` | 三档测试简历的生成清单（含每份的目标岗位与标注档位） |
