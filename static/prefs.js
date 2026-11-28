'use strict';
// 首次绘制前设置语言和主题，登录状态由后端会话接口确认。
(() => {
  const read = (key, allowed, fallback) => {
    try { const value = localStorage.getItem(key); return allowed.includes(value) ? value : fallback; }
    catch { return fallback; }
  };
  const root = document.documentElement;
  root.dataset.theme = read('ai4m-theme', ['dark', 'light'], 'dark');
  root.lang = read('ai4m-lang', ['zh', 'en'], 'zh') === 'en' ? 'en' : 'zh-CN';
  root.dataset.auth = 'out';
})();
