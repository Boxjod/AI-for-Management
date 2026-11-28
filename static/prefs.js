'use strict';
// Loaded synchronously in <head> (CSP forbids inline scripts) so the saved theme, language and
// sign-in state apply before first paint — no flash of the wrong theme or of the dashboard behind
// the sign-in page. app.js owns switching afterwards.
(() => {
  const read = (key, allowed, fallback) => {
    try { const value = localStorage.getItem(key); return allowed.includes(value) ? value : fallback; }
    catch { return fallback; }
  };
  let signedIn = false;
  try { signedIn = Boolean(JSON.parse(localStorage.getItem('ai4m-user') || 'null')?.name); } catch {}
  const root = document.documentElement;
  root.dataset.theme = read('ai4m-theme', ['dark', 'light'], 'dark');
  root.lang = read('ai4m-lang', ['zh', 'en'], 'zh') === 'en' ? 'en' : 'zh-CN';
  root.dataset.auth = signedIn ? 'in' : 'out';
})();
