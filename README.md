# AI4PM · 科研小组进度督导智能体

面向导师和学生的项目工作台：分配任务与预算、归集模型调用、核验成果、查询进展，并生成可离线放映的组会简报。支持飞书机器人、中英文和深浅主题。

**Flask + SQLite + 原生 HTML / CSS / JS，无需前端构建。**

## 快速启动

在项目根目录执行（Windows + Conda）：

```powershell
conda create --prefix .\.conda python=3.10 pip -y
.\.conda\python.exe -m pip install -r requirements.txt
.\start.ps1
```

之后可直接双击 `start.bat`，访问 **http://127.0.0.1:8765**。其他 Python 环境安装 `requirements.txt` 后运行 `python app.py`。

- 默认运行 **30 分钟模拟**，包含 3 个项目和 6 位虚构学生；每次启动在 `data/simulations/` 创建新数据库。
- 登录密码在对应数据库旁的 `.access.json` 中：导师账号 `mentor`，资源管理员 `admin`，学生使用成员账号。只分发对应角色的密码。
- 真实工作空间使用下方命令启动，默认数据库为 `data/ai4m.db`；`AI4M_PORT` 可更改端口。

```powershell
$env:AI4M_SIMULATION = '0'
.\start.ps1
```

## 使用流程

创建项目与预算 → 添加学生及验收标准 → 发放学生 Key、绑定工作目录 → 归集调用与核验成果 → 项目问答与组会简报。

确认进度按已核验的验收项计算；Token 用量和模型建议本身不代表完成。项目预算与个人额度用于管理提醒，上游消费限额由模型网关控制。模拟不会调用真实模型；主动运行上游冒烟测试会消耗额度。

## 目录

```text
app.py / *.py   服务入口与后端业务模块
static/        网页、样式和脚本
templates/     门户模板
scripts/       飞书启动、数据库备份、服务监测
examples/      调用样例与模拟场景
docs/          使用与开发文档；training/ 培训；archive/ 历史记录
deploy/        Nginx、systemd 与部署脚本
tests/         后端及浏览器验证
data/          本地运行数据（不提交）
```

## 文档

- [使用指南](docs/使用指南.md)：角色、模拟、模型配置、日志接口与验证命令。
- [学生接入](docs/学生接入与目录归因.md) · [飞书机器人](docs/飞书机器人接入.md) · [审批与运维](docs/应急与额度审批.md)。
- [新生速查卡](docs/training/新生AI使用速查卡.md) · [完整培训教程](docs/training/新生AI使用规范与培训教程.md)。
- [服务器部署](deploy/README.md) · [全部文档](docs/README.md)。

## 验证

在已安装项目依赖的 Python 环境中运行：

```powershell
python -m unittest discover -s tests -v
node tests/check_i18n.js
```

浏览器验证的安装和命令见[使用指南](docs/使用指南.md#开发与验证)。
