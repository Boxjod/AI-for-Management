# AI4PM · 科研小组进度督导智能体

面向河套学院秋令营题目四的第一版可运行作品：**提交成果 → 逐项验收 → 进度判定 → 异常待办 → 补充材料 / 导师复核 → 自动复评 → 组会简报**。

这不是一张静态设计图。网页、Flask 接口、SQLite 数据库和评审工作流已经连接；内置 6 位虚构同学，支持浏览器之间每 2 秒同步。

## 快速启动

环境：项目内的 Conda Python 3.10 环境（`.conda`），依赖 Flask 3.1.2。

```powershell
cd 'F:\深圳河套学院\4_实训\ai4m'
# 首次安装时执行（已安装可跳过）：
conda create --prefix .\.conda python=3.10 pip -y
.\.conda\python.exe -m pip install -r requirements.txt
# 启动：
.\start.ps1
```

打开 **http://127.0.0.1:8765**。也可双击 `start.bat`；窗口需保持运行。两个启动脚本均使用项目内的 `.conda` 环境，无需提前激活 Conda。终端中需要手动运行 `python` 命令时，可先执行 `conda activate .\.conda`。

首次启动生成演示数据库 `data/ai4m.db`，访问密码保存在旁边的 `data/ai4m.access.json`。该文件包含本机账号和密钥，请按角色分发访问密码，避免共享整个文件。导师账号为 `mentor`，资源管理员账号为 `admin`，学生使用自己的成员账号。重启保留数据和访问密码。端口占用时可设置 `AI4M_PORT=8767`。

- 学生打开任务的「查看依据」，可补交成果或提交求助。
- 「待办与申请」可登记实验、申请额度、处理组会待办和资源求助。导师确认组会待办后，学生才能看到。
- 「调用记录」支持导师导入日志并选择关联的实验。额度审批更新 AI4M 的账本，上游调用限额由模型网关管理。

## 先看哪些文件

- [方案与调研](docs/方案与调研.md)：考核映射、业务构思、来源、判定方法、异常分支与实施路线。
- [5 分钟演示脚本](docs/现场演示脚本.md)：现场操作、讲解词、追问答法。
- [验证记录](docs/验证记录.md)：已验证范围与未验证的真实平台连接。
- [界面风格规范](docs/界面风格规范.md)：颜色、字号、组件，以及信息页 / 功能页 / 弹窗层的视觉与动效规范。
- [原始考核说明文字](docs/考核说明原文提取.txt)：从用户提供的 PDF 提取。

## 已实现

| 页面 | 功能 |
| --- | --- |
| 进度总览 | 6 人任务、证据进度 / 自报进度、验收覆盖、异常提醒、最近动态、筛选与搜索 |
| 成果提交 | 记录 / 实验结果摘录、当前阻塞、自报进度、3 个可编辑演示案例 |
| 判定详情 | 权重、原文引用、理由、引擎标签、原始成果、导师逐项复核 |
| 异常跟进 | 缺证、自报偏差、阻塞、逾期、冲突和模型故障；复评后自动关闭 |
| 组会简报 | 从当前已保存结果生成简报，导出带引用的 Markdown |
| 运行记录 | 记录读取、评估、引用校验、状态写入、复核、异常关闭 |
| AI 使用情况 | Token 统计、New API JSON 日志导入、按请求标识去重 |

**确认进度等于已核验验收项的权重之和。** 学生提交后，任务显示「待核验」。导师在对应验收项下选定材料，填写所核对的原始记录和理由，再确认通过。核验绑定材料版本，新的提交独立核验。成员、任务与验收标准在 `seed.py` 中维护。

## 两种评审模式

### 离线规则演示（默认）

离线模式按关键词找候选材料，发现计划、否定或撤回表述时提示核对。导师核验后，后端更新确认进度和待办。

### 真实模型语义评审

在本机将 `.env.example` 复制为 `.env`，配置你已有的 OpenAI 兼容接口：

```dotenv
AI4M_ENGINE=llm
AI4M_PROTOCOL=chat-completions
AI4M_BASE_URL=https://你的网关地址/v1
AI4M_API_KEY=填写在本机的密钥
AI4M_MODEL=网关实际支持的模型名称
AI4M_PORT=8765
```

重启后可以点「更新洞察」评审。当网关使用 `/responses` 时，将 `AI4M_PROTOCOL` 设为 `responses`。模型密钥仅供后端读取。日志接入使用本机访问文件的 `ingest_key`，由调用端在 `Authorization: Bearer …` 请求头传入。

模型只接收任务和候选材料，返回验收建议。后端核对引用后保存建议。模型请求失败时仍可通过导师复核更新确认进度，详情页显示原因和「重试评审」。

首次初始化使用离线规则。之后提交材料会触发当前模式的评审。配置可用的在线模型后，可用 `python tests/online_demo.py` 在独立演示数据库检查「模型建议通过后保持 30%，导师核验后升到 70%」。

### 独立程序核验质量报告

质量验证项 `t2-c2` 支持由课题组控制的程序核验。配置 `AI4M_QUALITY_VERIFIER_KEY` 和 `AI4M_QUALITY_DATA_VERSION`，将专用密钥交给负责运行验收和统计原始数据的程序。学生提交时选择「质量验证」，填写完整运行编号、报告原文和实测通过率。

独立程序使用 `Authorization: Bearer …` 向 `POST /api/quality-runs` 提交 `task_id`、`evidence_id`、`run_id`、`data_version`、`passed` 和 `total`。后端核对任务、材料和数据版本，按通过数除以总数计算百分比，四舍五入到一位小数。计算结果、填报值和报告原文一致时，该项才通过。运行编号和计数一并保存，重复提交同一次核验会返回原结果。

## New API 使用日志

初版实现**JSON 文件导入**，尚未自动连接真实 New API 管理端。打开「AI 使用情况」，导入 `examples/new-api-usage.json` 可演示。

支持数组或 `{ "data": { "items": [...] } }`。每条消耗记录需有 `type=2`、稳定 `request_id`、`username`、`model_name`、整数 `prompt_tokens` / `completion_tokens`。支持页面显示的 6 个 username，真实成员接入时需要建立账号映射。

按「平台标识 + request_id」去重。任意非法记录使整批回滚，并返回出错条目。最多 1000 条 / 1 MB。有 `messages` 时依据 `role` 区分成员输入和助手回复。可选的 `created_at` 使用 Unix 秒或带时区的 ISO 日期时间，频次统计使用这个时间。可选的 `experiment_id` 用于关联实验。

New API 官方路由中，`/api/log/self` 获取当前用户日志，`/api/log/` 要求管理员权限。实际鉴权、字段版本、分页等需针对你的部署再联调。不要求提供管理员凭证来演示本版本。

## 验证

```powershell
python -m unittest discover -s tests -v
node --check static/app.js
node tests/check_i18n.js
```

浏览器端验证为可选开发依赖，不影响应用运行：

```powershell
python -m pip install playwright
python -m playwright install chromium
python tests/browser_demo.py
```

浏览器测试启动独立的 8766 端口和临时数据库，不改变正式演示数据；桌面 / 手机截图与下载结果写入 `test-results/`。

## 结构

```text
app.py             Flask API、事务、状态与异常写入、异步巡检、简报
engine.py          规则 / 模型评审、引用校验、权重计算、异常决策
seed.py            虚构成员、固定任务、验收标准与初始案例
static/            无需构建、无 CDN 依赖的网页
examples/          New API 日志样例
tests/             自动化验证
docs/              方案、考核原文、演示与验证说明
data/ai4m.db        自动生成的本地数据库
```

本版本在本机运行，监听 127.0.0.1。后端核对学生、导师和管理员的登录与权限。模型或离线规则生成评审建议，进度按已核验的材料计算。组会简报读取已保存的核验结果。通知进入本地待办。
