# CLAUDE.md

AI4PM：科研小组 Token 资源与进度工作台。Flask + SQLite 后端，`static/` 下是无构建的原生 HTML / CSS / JS 前端，`slides.py` 生成可离线放映的组会简报 HTML。项目说明见 `README.md`。

## 改界面前必读

完整视觉规范：[docs/界面风格规范.md](docs/界面风格规范.md)。先读其中的 **§0 Agent 速查**（文件分工、常见任务做法、不能破坏的约束），涉及哪一块再看对应章节。下面是硬性约束的摘要。

### 页面类型

- **信息页**：`#dashboard`、`#report`、`slides.py` 生成的简报。可以用首屏大标题、全强度流光、完整进场动效。
- **功能页**：`#members`、`#usage`、`#actions`。信息密度优先，动效只用区块上浮、行级错峰、进度条生长、数字滚动，不加持续循环动画。
- **弹窗层**：`#project-dialog`、`#detail-dialog`、`#toast`。
- 新页面先归类，拿不准时按功能页处理。
- 进入网站先是登录页（使用 `/api/login` 和 `/api/session` 的服务端角色认证，不信任 localStorage 身份；`html[data-auth]` 仅控制显示）；登录后的看板顺序是：关键指标 → 项目进度 → 每周活动图 → 学生活跃度 → 研究洞察 → 资源概览。导师先看进展，Token 用量放在最后。
- 图表颜色只用经过校验的 `--series-1/2/3`，第 4 个及以后的项目合并为“其他”；规则见规范 §5.4。

### 不能破坏的约束

1. **零依赖。** CSP 为 `default-src 'self'; script-src 'self'`，不能引入 CDN、外部字体、外部图片或内联脚本。
2. **简报 CSP。** 简报页的 CSP 是 `default-src 'none'`，只放行 `slides.SCRIPT` 的 sha256。样式只写进 `STYLE`，文案只写进 `TEXT`，不要新增其他 `<script>`、`onclick` 这类属性或外部资源。
3. **文案只放在 `static/i18n.js`**（`zh` / `en` 两份，key 一一对应）。页面里用 `t('key', {var})` 取文案，数据值先 `esc()`；外壳里的固定文案用 `data-i18n` / `data-i18n-title` / `data-i18n-aria` 标记。业务数据和服务端提示不翻译。改完运行 `node tests/check_i18n.js`。
4. **颜色只用 `static/style.css` 的变量。** 深色在 `:root`，亮色在 `:root[data-theme=light]`，两边变量名一一对应。不写死 `#fff`、`#000`、`rgba(255,255,255,…)`、`rgba(0,0,0,…)`：半透明叠加写 `rgb(var(--tint) / a)`，深色内嵌底和阴影写 `rgb(var(--shade) / calc(a * var(--shade-k)))`。亮色专用的覆盖只写在 "Light mode: component overrides" 一节。
5. **保留 DOM 契约。** `app.js` 与 `tests/browser_demo.py` 依赖现有 class / id（如 `.project-card`、`.mini-member`、`.log-record`、`#project-form`、`[data-collapse]`、`#report-frame`、`#counter`、`#next`）和中文按钮文案（"查看依据""管理学生与额度""保存分配""回放示例调用""导入并自动分析""下载 HTML"等）。改动前先搜索 `tests/`。
6. **数据每 2 秒轮询，`#main` 会被整体重绘。**
   - 进场动画只能通过 `animateEntry()` 加类触发（`.page-heading.enter`、`.rv` → `.rv.in`、`.media`），不要在 CSS 里直接给 `#main` 内的元素写进场 `animation`。
   - 需要常驻的视觉层（例如 `.hero-backdrop` 流光）放在 `#main` 之外。
   - 新增需要滚动出现的区块，加入 `animateEntry()` 的选择器列表；新增需要滚动计数的数字，加入 `COUNTERS`。
7. **不能出现横向溢出。** 动画只用纵向位移、缩放、透明度和 `clip-path`；进场关键帧使用独立的 `translate` / `scale` 属性，填充模式用 `backwards`。浏览器测试会在 390px 宽度检查 4 个页面。
8. **尊重减少动态效果。** `prefers-reduced-motion` 时全局关闭动画；新的 JS 动效需要先检查 `motionOK()`。
9. **品牌名是 AI4PM**，但环境变量 `AI4M_*`、下载文件名 `AI4M-meeting.html`、`localStorage` 键 `ai4m-*` 是技术标识，不要改。

## 验证

```powershell
python -m unittest discover -s tests -v
node --check static/app.js
node tests/check_i18n.js
python tests/browser_demo.py   # 需要 playwright 与 chromium；使用 8766 端口和临时数据库
```

改界面后至少在"中文 + 深色"和"英文 + 亮色"两种组合下各检查一次。`test-results/`、`data/`、`.env` 已被忽略，不要提交。
