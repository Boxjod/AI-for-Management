# CLAUDE.md

AI4M：科研小组 Token 资源与进度工作台。Flask + SQLite 后端，`static/` 下是无构建的原生 HTML / CSS / JS 前端，`slides.py` 生成可离线放映的组会简报 HTML。项目说明见 `README.md`。

## 改界面前必读

完整视觉规范：[docs/界面风格规范.md](docs/界面风格规范.md)（设计参数、组件、信息页 / 功能页 / 弹窗层的分别规范、动效规则）。下面是必须遵守的硬性约束。

### 页面类型

- **信息页**：`#dashboard`、`#report`、`slides.py` 生成的简报。可以用 Hero 大标题、全强度流光、完整进场动效。
- **功能页**：`#members`、`#usage`。信息密度优先，动效只用区块上浮、行级错峰、进度条生长、数字滚动，不加持续循环动画。
- **弹窗层**：`#project-dialog`、`#detail-dialog`、`#toast`。
- 新页面先归类，拿不准时按功能页处理。

### 不能破坏的约束

1. **零依赖。** CSP 为 `default-src 'self'; script-src 'self'`，不能引入 CDN、外部字体、外部图片或内联脚本。
2. **简报 CSP。** 简报页的 CSP 是 `default-src 'none'`，只放行 `slides.SCRIPT` 的 sha256。样式只写进 `STYLE`，不要新增其他 `<script>`、`onclick` 这类属性或外部资源。
3. **保留 DOM 契约。** `app.js` 与 `tests/browser_demo.py` 依赖现有 class / id（如 `.project-card`、`.log-record`、`#project-form`、`[data-collapse]`、`#report-frame`、`#counter`、`#next`）和按钮文案（"查看依据""管理学生与额度""保存分配""回放示例调用""导入并自动分析""下载 HTML"等）。改动前先搜索 `tests/`。
4. **颜色和尺寸用 `static/style.css` 顶部 `:root` 的变量**，不写死新色值。品牌渐变 `--grad` 每页标题最多用一处；绿 / 琥珀 / 玫红只表示状态。
5. **数据每 2 秒轮询，`#main` 会被整体重绘。**
   - 进场动画只能通过 `animateEntry()` 加类触发（`.page-heading.enter`、`.rv` → `.rv.in`、`.media`），不要在 CSS 里直接给 `#main` 内的元素写进场 `animation`。
   - 需要常驻的视觉层（例如 `.hero-backdrop` 流光）放在 `#main` 之外。
   - 新增需要滚动出现的区块，加入 `animateEntry()` 的选择器列表；新增需要滚动计数的数字，加入 `COUNTERS`。
6. **不能出现横向溢出。** 动画只用纵向位移、缩放和透明度；进场关键帧使用独立的 `translate` / `scale` 属性，填充模式用 `backwards`，避免覆盖悬停时的 `transform`。浏览器测试会在 390px 宽度检查 4 个页面。
7. **尊重减少动态效果。** `prefers-reduced-motion` 时全局关闭动画；新的 JS 动效需要先检查 `motionOK()`。

## 验证

```powershell
python -m unittest discover -s tests -v
node --check static/app.js
python tests/browser_demo.py   # 需要 playwright 与 chromium；使用 8766 端口和临时数据库
```

`test-results/`、`data/`、`.env` 已被忽略，不要提交。
