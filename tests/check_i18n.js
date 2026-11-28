// Checks static/i18n.js: zh and en define the same keys, placeholders match, and every key used in app.js / index.html exists.
// Run: node tests/check_i18n.js
const fs = require('fs');
const path = require('path');
const root = path.resolve(__dirname, '..');
const window = {};
new Function('window', fs.readFileSync(path.join(root, 'static/i18n.js'), 'utf8'))(window);
const {zh, en} = window.AI4M_I18N;
const errors = [];
const placeholders = s => [...s.matchAll(/\{(\w+)\}/g)].map(m => m[1]).sort().join(',');
for (const key of Object.keys(zh)) {
  if (!(key in en)) errors.push(`missing in en: ${key}`);
  else if (placeholders(zh[key]) !== placeholders(en[key])) errors.push(`placeholder mismatch: ${key}`);
}
for (const key of Object.keys(en)) if (!(key in zh)) errors.push(`missing in zh: ${key}`);

const app = fs.readdirSync(path.join(root, 'static')).filter(f => f.endsWith('.js') && f !== 'i18n.js').map(f => fs.readFileSync(path.join(root, 'static', f), 'utf8')).join('\n');
const html = fs.readFileSync(path.join(root, 'static/index.html'), 'utf8');
// Direct calls t('a.b') must resolve; any other quoted 'a.b' literal (ternaries, syncKey) counts as a use if it is a key.
const direct = [...app.matchAll(/\b(?:t|tr)\('([\w]+\.[\w.]+)'/g)].map(m => m[1]);
const literals = [...app.matchAll(/'([a-z]+\.[A-Za-z0-9]+)'/g)].map(m => m[1]).filter(k => k in zh);
const markup = [...html.matchAll(/data-i18n(?:-title|-aria)?="([\w.]+)"/g)].map(m => m[1]);
const used = new Set([...direct, ...literals, ...markup]);
for (const key of [...direct, ...markup, ...['pass','pending','missing','conflict'].map(status => 'detail.' + status), ...['mentor','student','admin'].map(role => 'identity.' + role)]) if (!(key in zh)) errors.push(`used but undefined: ${key}`);
// Keys built dynamically in app.js: 'nav.' + page, 'status.' + key, 'detail.' + c.status.
const dynamic = /^(nav\.(dashboard|members|usage|report)|identity\.|status\.|detail\.(pass|pending|missing|conflict)$)/;
for (const key of Object.keys(zh)) if (!used.has(key) && !dynamic.test(key)) errors.push(`defined but unused: ${key}`);

if (errors.length) { console.error(errors.join('\n')); process.exit(1); }
console.log(`i18n ok: ${Object.keys(zh).length} keys, ${used.size} referenced`);
