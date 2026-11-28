# pm.box2ai.com 部署

服务器：`8.134.90.171`，沿用 MicroDuck 的宝塔 Nginx + systemd 架构。

- 版本：`/opt/ai4m-pm/releases/`，运行链接：`/opt/ai4m-pm/current`。
- Python 3.11 环境：`/opt/ai4m-pm/venv`。
- 后端：`127.0.0.1:8765`，Gunicorn 单进程、8 线程，避免重复启动模拟调度。
- 数据：`/var/lib/ai4m-pm`，仅服务账号可读写；每次重启创建一轮新的模拟数据库，旧账本保留。上游配置属于当轮数据库，重启后需要重新配置。
- Nginx：`/www/server/panel/vhost/nginx/html_pm.box2ai.com.conf`。
- 访问入口：`/` 为公开首页，`/login` 为站内登录，`/workspace` 为登录后的项目工作台；已移除 Nginx Basic Auth 弹窗。
- 账号配置：`/var/lib/ai4m-pm/auth.json`，保存用户名、密码哈希和随机会话密钥，权限 0600，归 `ai4m` 所有。服务通过 `AI4M_AUTH_FILE` 启用登录；配置缺失时服务拒绝启动。
- 项目进度、学生调用和项目问答保持本地模拟；管理员可主动检测上游模型及运行真实冒烟测试。

## DNS 与 HTTPS

在阿里云 `box2ai.com` 解析中添加 `A` 记录：主机记录 `pm`，值 `8.134.90.171`。

`ai4m-pm-https.timer` 每 5 分钟检查解析；生效后申请 Let's Encrypt 证书并启用 HTTP → HTTPS 跳转，证书不足 30 天时自动续签。证书签发依赖公网 80 端口可达及 DNS 正确。登录会话使用 Secure / HttpOnly / SameSite Cookie，需通过 HTTPS 登录。

```bash
systemctl status ai4m-pm.service ai4m-pm-https.timer
journalctl -u ai4m-pm.service -n 50
journalctl -u ai4m-pm-https.service -n 50
# DNS 已生效时立即签发：
systemctl start ai4m-pm-https.service
```

## 更新与回退

将项目代码解压到新的 `/opt/ai4m-pm/releases/<版本>`，运行：

```bash
bash /opt/ai4m-pm/releases/<版本>/deploy/install.sh /opt/ai4m-pm/releases/<版本>
```

安装脚本保留旧版本，已有站内登录配置不变。上一个版本路径记录于 `/opt/ai4m-pm/previous-release.txt`；回退时将 `current` 链接指回该目录，再重启 `ai4m-pm.service`。重启将启动新一轮模拟。

上传包包含项目源代码、静态资源、文档、测试和部署配置；不包含本地 `.env`、虚拟环境、日志、真实数据库、Git 元数据及第三方参考仓库。飞书机器人未自动启动。

## 宝塔登记与 SSL

已登记于宝塔「网站 → HTML 项目」，站点 `pm.box2ai.com`，站点 ID 为 4，备注 `AI4M - Token Project Management (Flask / Gunicorn)`。类型与原 MicroDuck 站点一致，Nginx 反向代理到独立 Python 服务；服务由 systemd 管理。

Let's Encrypt 证书已启用，到期日为 2027-02-26；宝塔列表正确显示 SSL 状态。自动续签由 `ai4m-pm-https.timer` 管理。修改前宝塔站点数据库备份位于 `/root/ai4m-panel-backups/`。

## 站内登录

公开首页 → 登录 → 工作台。使用约定的 `pm` 账号登录；工作台顶部可退出，退出后项目接口不可访问。登录表单校验 CSRF，连续错误尝试限速；会话有效期为 8 小时（活动时续期）。页面与生产配置不保存明文密码。

首次部署前，准备 `/var/lib/ai4m-pm/auth.json`，包含 `username`、使用 `werkzeug.security.generate_password_hash` 生成的 `password_hash`、随机 `session_secret`，以及 `secure_cookie: true`。文件所有者为 `ai4m:ai4m`，权限 0600。更新凭证后重启服务；轮换会话密钥可使已有登录失效。
