# 简历岗位匹配诊断系统

> 广州工程技术职业学院 · 软件技术专业毕业设计>   
> 基于大模型语义理解的简历解析与岗位匹配诊断系统

---

## 一、快速开始

### 1. 首次运行

双击 **`run.bat`**

脚本会自动完成：创建虚拟环境 → 安装依赖 → 启动服务  
首次运行约需 2-3 分钟（下载依赖包），之后启动只需几秒。

### 2. 访问系统

浏览器打开：**<http://127.0.0.1:5000>**

### 3. 停止服务

在命令行窗口按 **Ctrl + C**

---

## 二、配置 API Key（可选，但建议配置）

**不配置也能运行**——系统会自动降级为「规则抽取模式」，所有核心功能均可用。  
配置后 M2 模块的抽取精度会明显提升。

### 配置步骤

1. 打开 <https://open.bigmodel.cn/usercenter/apikeys>
2. 用手机号注册并登录
3. 在 API Keys 页面点击创建，复制生成的 Key（以 `sk-` 开头）
4. 把项目根目录下的 `config_local_example.py` **复制一份并重命名为 `config_local.py`**     
   （在资源管理器里右键 → 复制 → 粘贴 → 重命名为 `config_local.py`）
5. 打开 `config_local.py`，把占位符替换成你的真实 Key：

```python
ZHIPU_API_KEY = "sk-你的真实Key"
```

1. 重启应用。首页顶部会显示「**大模型 API 已配置**」

### 为什么 Key 要单独放一个文件？

真实项目中 API Key 属于敏感信息，不能写进代码仓库，否则代码一旦泄露，别人就能用你的 Key 消耗你的额度。这是基本的安全设计规范。

---

## 三、项目结构

```
简历岗位匹配系统/
├── app.py                       应用主入口（创建Flask 应用、注册蓝图）
├── config.py                    全局配置（路径、权重、学历等级映射）
├── config_local.py              【需自建】API Key 配置
├── config_local_example.py      API Key 配置示例
├── requirements.txt             依赖清单
├── pip.ini                      pip 镜像加速配置（阿里云源）
├── run.bat                Windows 一键启动脚本
│
├── core/                        核心业务逻辑（与Web 层分离）
│   ├── database.py              M0：建表 + 技能词典 + 学历等级映射
│   ├── parser.py                M1：简历文本解析与分段
│   ├── llm.py                   M2：GLM-4-Flash API 封装
│   ├── extractor.py             M2：结构化抽取（LLM + 规则兜底）
│   ├── job_data.py              M3：岗位种子数据
│   ├── matcher.py               M4：匹配算法（硬性 + TF-IDF + 技能覆盖）
│   └── advisor.py               M5：改进建议生成
│
├── blueprints/                路由层（每个模块一个蓝图）
│   ├── main.py                  M0：首页
│   ├── resume.py                M1：简历录入
│   ├── job.py                   M3：岗位库
│   └── match.py                 M4/M5：匹配与报告
│
├── templates/                   HTML 模板
│   ├── index.html               首页
│   ├── resume.html              简历录入页
│   ├── jobs.html                岗位列表页
│   ├── job_detail.html岗位详情页
│   └── report.html诊断报告页
│
├── static/
│   ├── css/style.css            全局样式
│   └── js/echarts.min.js        ECharts（需手动下载，见下）
│
├── data/
│   └── resume_match.db          SQLite 数据库文件（自动生成）
│
└── uploads/                     上传的简历文件（自动生成）
```

---

## 四、常见问题

### Q1：双击 run.bat 闪退 / 提示找不到 python？

**解决**：确认系统已安装 Python 并勾选了「Add to PATH」。  
打开命令行输入 `python --version` 验证。  
如果没装，去 <https://www.python.org/downloads/> 下载安装，安装时务必勾选 **Add Python to PATH**。

### Q2：提示端口被占用（Address already in use）？

系统默认占用 5000 端口。两种解决方式：

- 关闭占用 5000 端口的其他程序（如 Jupyter Notebook 默认也用 8888，改用 5000 容易冲突）
- 修改端口：打开 `app.py`，把最后一行 `port=5000` 改成 `port=5050`，然后访问 `http://127.0.0.1:5050`

### Q3：pip 安装很慢或超时？

**项目已内置镜像加速**，无需额外配置。项目根目录有 `pip.ini` 和 `run.bat` 里都指定了阿里云镜像源。

如果你手动执行安装命令，推荐加上镜像参数：

```bash
# 阿里云源（推荐，国内可用，实测最快）
venv\Scripts\python.exe -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/

# 清华源（部分网络环境不可用，实测失败）
venv\Scripts\python.exe -m pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 官方源（兜底，慢）
venv\Scripts\python.exe -m pip install -r requirements.txt
```

> **实测记录**：清华源 `pypi.tuna.tsinghua.edu.cn` 在部分网络下会报>   
> `No matching distribution found`，阿里云源 `mirrors.aliyun.com` 正常。>   
> `run.bat` 已实现自动降级：阿里云 → 清华 → 官方，逐个尝试直到成功。

### Q4：双击 run.bat 出现乱码，或每行都报"不是内部或外部命令"？

**这是编码问题，已在最新版本修复。**&#x5982;果你的版本仍有问题：

**原因**：`.bat` 文件如果包含中文注释，而文件保存为 UTF-8 编码，cmd.exe 会用系统 ANSI 代码页（中文 Windows 是 GBK）去解析，导致中文乱码字节中混入 `&`、`|`、`>` 等命令符号，于是每一行注释都被当成命令执行。

**解决办法**（三选一）：

1. 重新下载最新版 `run.bat`（已改为纯 ASCII 英文，不可能乱码）
2. 用记事本打开 `run.bat` → 另存为 → 编码选 **ANSI**（不是 UTF-8）
3. 手动修改：删掉所有中文注释行

**预防原则**：`.bat` 脚本里**永远不要写中文注释**，中文提示交给 Python 侧输出（Python 支持 UTF-8 输出，不会有这个问题）。本项目的做法是：`run.bat` 全英文，中文提示由 `app.py` 的 `print()` 输出。

---

### Q5：控制台里的中文显示成`鍒嗘瀯` 或 `????`？

在 `run.bat` 里加两行环境变量即可（最新版本已包含）：

```bat
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
```

---

### Q6：上传 Word 文件解析出来是空的？

`.docx` 解析对**表格型简历**和**文本框型简历**会失效（内容存在表格单元格里，python-docx 的 `paragraphs` 读不到）。  
**解决**：用页面上的「粘贴文本」入口，Word 里 Ctrl+A 全选、Ctrl+C 复制，直接粘贴即可。两条路径并行提供，保证任何情况下都能用。

### Q7：调用大模型报 401 / 4012 错误？

- 401：API Key 不正确，检查 `config_local.py` 里有没有多余空格或换行
- 4012：Key 已失效或额度耗尽，去智谱平台确认

### Q8：调用大模型很慢或卡住？

config.py 里 `API_TIMEOUT = 30` 是超时秒数。若网络不稳定，可调小到 15。  
超时会自动降级为规则抽取，不会卡死页面。

---

## 五、ECharts 本地化（M5 模块前完成）

报告页的雷达图需要 ECharts，**不能走 CDN**（答辩现场网络不可靠）。

### 下载步骤

1. 打开 <https://cdn.jsdelivr.net/npm/echarts@5.5.0/dist/echarts.min.js>
2. 复制全部内容
3. 保存到项目 `static/js/echarts.min.js`

### 验证

模板中这样引入：

```html
<script src="{{ url_for('static', filename='js/echarts.min.js') }}"></script>
```

断网后刷新报告页，雷达图仍能正常显示即表示本地化成功。

---

## 六、技术选型说明

答辩可能问到的问题与回答要点：

| 提问                    | 回答要点                                                         |
| --------------------- | ------------------------------------------------------------ |
| 为什么用 SQLite 不用 MySQL？ | 演示要求「拷贝即运行」，SQLite 是 Python 自带的嵌入式数据库，零安装零配置；数据量仅数百条，完全满足需求  |
| 为什么不用 Vue？            | 避免前端构建链路在演示现场的失败风险，采用 Jinja2 模板 + 原生 JS，零构建依赖                |
| 为什么不用向量数据库？           | TF-IDF + 技能词典归一化在 150 条数据规模下准确率足够；引入向量库会显著增加部署复杂度，与轻量可移植目标冲突 |
| 大模型输出不稳定怎么处理？         | Prompt 约束 + JSON 校验 + 两次重试 + 规则抽取兜底，四道防线保证系统始终可用             |
| 岗位数据从哪来？              | 公开招聘页面人工摘录 150 条，来源标注清晰。不写爬虫是为控制工期风险并规避数据合规问题                |

---

## 七、开发进度

| 模块 | 名称        | 状态    |
| -- | --------- | ----- |
| M0 | 系统骨架与数据库  | ✅ 已完成 |
| M1 | 简历录入与文本解析 | 待开发   |
| M2 | 简历结构化抽取   | 待开发   |
| M3 | 岗位库管理     | 待开发   |
| M4 | 匹配计算引擎    | 待开发   |
| M5 | 诊断报告      | 待开发   |

详细开发路线见《模块化开发路线.md》
