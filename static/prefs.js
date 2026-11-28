'use strict';
// Loaded synchronously in <head> (CSP forbids inline scripts) so the saved theme, language and
// signed-out state apply before first paint — no flash of the wrong theme or of the dashboard behind
// the sign-in page. app.js owns switching afterwards.
(() => {
  const read = (key, allowed, fallback) => {
    try { const value = localStorage.getItem(key); return allowed.includes(value) ? value : fallback; }
    catch { return fallback; }
  };
  const root = document.documentElement;
  root.dataset.theme = read('ai4m-theme', ['dark', 'light'], 'dark');
  root.lang = read('ai4m-lang', ['zh', 'en'], 'zh') === 'en' ? 'en' : 'zh-CN';
  root.dataset.auth = 'out'; // Only /api/session can establish authentication.
})();
