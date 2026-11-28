'use strict';
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon = name => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;

// ---------- Language & theme ----------
// All interface copy lives in static/i18n.js. t() fills {placeholders}; callers escape data values with esc() first.
const I18N = window.AI4M_I18N;
let lang = document.documentElement.lang === 'en' ? 'en' : 'zh';
let theme = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
const t = (key, vars) => {
  const text = I18N[lang][key] ?? I18N.zh[key] ?? key;
  return vars ? text.replace(/\{(\w+)\}/g, (match, name) => name in vars ? vars[name] : match) : text;
};
const locale = () => lang === 'en' ? 'en-US' : 'zh-CN';
const PAGES = ['dashboard', 'members', 'usage', 'actions', 'report'];

const fmt = value => new Intl.NumberFormat(locale()).format(value || 0);
const compact = value => value >= 1000000 ? `${+(value / 1000000).toFixed(2)}M` : value >= 1000 ? `${+(value / 1000).toFixed(1)}k` : String(value);
const stamp = value => value ? new Date(value).toLocaleString(locale(), {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}) : t('common.notAnalysed');
const statusLabel = key => I18N.zh['status.' + key] ? t('status.' + key) : key;
const status = key => `<span class="status ${esc(key)}">${esc(statusLabel(key))}</span>`;
const avatar = (task, index = 0) => `<span class="avatar c${index % 6}" title="${esc(task.student)}">${esc(task.student.slice(-2))}</span>`;
const meter = (used, budget) => `<div class="meter ${used > budget ? 'over' : ''}"><span style="width:${Math.min(100, used / Math.max(1, budget) * 100)}%"></span></div>`;
let state, actor, currentPage = '', signature = '', polling = false, toastTimer, usageFilter = 'all', syncKey = 'sync.connecting';

async function api(url, data) {
  const response = await fetch(url, data === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) {
    const error = new Error(result.error || t('common.requestFailed'));
    error.status = response.status;
    throw error;
  }
  return result;
}
function toast(message, error = false) {
  $('#toast').textContent = message;
  $('#toast').className = 'show' + (error ? ' error' : '');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $('#toast').className = '', 5000);
}
const taskById = id => state.tasks.find(t => t.id === id);
const projectById = id => state.projects.find(p => p.id === id);
const membersOf = project => project.members.map(m => taskById(m.task_id)).filter(Boolean);
const acceptedOf = task => (task.assessment?.criteria || []).filter(c => c.status === 'pass');
const openIssues = () => state.issues.filter(i => i.status === 'open');
const average = values => values.length ? Math.round(values.reduce((s, v) => s + v, 0) / values.length) : 0;
function heading(title, subtitle, actions = '', eyebrow = 'TOKEN WORKSPACE') {
  return `<div class="page-heading"><div><span class="eyebrow">${eyebrow}</span><h1><span class="line">${title}</span></h1><p>${subtitle}</p></div><div class="heading-actions">${actions}</div></div>`;
}
function runButton() {
  return `<button class="button" data-run ${state.job.running ? 'disabled' : ''}>${icon('spark')}${state.job.running ? t('run.busy') : t('run.idle')}</button>`;
}
function modeTag() {
  return state.engine === 'llm' && state.model_configured ? t('mode.llm') : state.engine === 'llm' ? t('mode.llmPending') : t('mode.offline');
}

// ---------- Student activity (GitHub-style heatmap) ----------
const DAY = 86400000;
const utcDate = iso => new Date(iso + 'T00:00:00Z');
const isoDay = date => date.toISOString().slice(0, 10);
const heatLevel = n => n <= 0 ? 0 : n === 1 ? 1 : n <= 3 ? 2 : n <= 5 ? 3 : 4;
function activityOf(task) {
  const a = state.activity, days = a.by_task[task.id] || {}, start = utcDate(a.start);
  const series = Array.from({length: a.days}, (_, i) => { const day = isoDay(new Date(start.getTime() + i * DAY)); return {day, count: days[day] || 0}; });
  let streak = 0, i = series.length - 1;
  if (!series[i].count) i--; // today not active yet: the streak still counts up to yesterday
  for (; i >= 0 && series[i].count; i--) streak++;
  const lastIndex = series.map(s => s.count > 0).lastIndexOf(true);
  return {
    series, streak,
    activeDays: series.filter(s => s.count).length,
    week: series.slice(-7).reduce((s, d) => s + d.count, 0),
    daysAgo: lastIndex < 0 ? null : series.length - 1 - lastIndex,
  };
}
const lastActiveLabel = daysAgo => daysAgo === null ? t('activity.never') : daysAgo === 0 ? t('activity.today') : daysAgo === 1 ? t('activity.yesterday') : t('activity.daysAgo', {count: daysAgo});
function heatmap(series) {
  const offset = utcDate(series[0].day).getUTCDay(), cols = Math.ceil((offset + series.length) / 7);
  const dateLabel = day => utcDate(day).toLocaleDateString(locale(), {month:'short', day:'numeric', timeZone:'UTC'});
  const months = [];
  let lastMonth = -1, lastCol = -9;
  for (let c = 0; c < cols; c++) {
    const first = series[Math.max(0, c * 7 - offset)], month = utcDate(first.day).getUTCMonth();
    if (month !== lastMonth && c - lastCol >= 3) { months.push(`<span style="grid-column:${c + 1}">${esc(utcDate(first.day).toLocaleDateString(locale(), {month:'short', timeZone:'UTC'}))}</span>`); lastCol = c; }
    lastMonth = month;
  }
  const cells = '<i class="pad"></i>'.repeat(offset) + series.map(s => `<i class="l${heatLevel(s.count)}" title="${esc(t(s.count ? 'activity.tip' : 'activity.none', {date: dateLabel(s.day), count: s.count}))}"></i>`).join('');
  return `<div class="heat-wrap" style="--cols:${cols}"><div class="heat-months" aria-hidden="true">${months.join('')}</div><div class="heat-days" aria-hidden="true"><span>${t('activity.mon')}</span><span>${t('activity.wed')}</span><span>${t('activity.fri')}</span></div><div class="heat" role="img" aria-label="${esc(t('activity.aria'))}">${cells}</div></div>`;
}
function activitySection() {
  const legend = [0, 1, 2, 3, 4].map(l => `<i class="l${l}"></i>`).join('');
  const rows = state.tasks.map(task => {
    const a = activityOf(task), project = projectById(state.allocations.find(x => x.task_id === task.id)?.project_id);
    return `<article class="activity-person"><header><div class="person">${avatar(task, state.tasks.indexOf(task))}<span><b>${esc(task.student)}</b><small>${esc(project?.name || t('members.unassigned'))} · ${esc(task.role)}</small></span></div><dl class="activity-stats"><div><dt>${t('activity.activeDays')}</dt><dd>${a.activeDays}</dd></div><div><dt>${t('activity.streak')}</dt><dd>${a.streak}</dd></div><div><dt>${t('activity.last')}</dt><dd class="${a.daysAgo !== null && a.daysAgo > 7 ? 'stale' : ''}">${esc(lastActiveLabel(a.daysAgo))}</dd></div></dl></header>${heatmap(a.series)}</article>`;
  }).join('');
  return `<section class="activity card" aria-labelledby="activity-title"><div class="section-heading"><div><span class="eyebrow">STUDENT ACTIVITY</span><h2 id="activity-title">${icon('pulse')} ${t('activity.title')}</h2></div><div class="heat-legend" aria-hidden="true">${t('activity.less')}${legend}${t('activity.more')}</div></div><p class="activity-note">${t('activity.note')}</p><div class="activity-grid">${rows}</div></section>`;
}

// ---------- Charts ----------
// Lightweight SVG/HTML charts (no library). Lines use non-scaling 2px strokes inside a stretched SVG;
// dots, labels and the crosshair are HTML positioned in %, so text never scales with the chart.
// Colour by job (docs/界面风格规范.md §5.4): project identity → --series-1..3 (validated), anything past
// three projects folds into --series-other; status parts → --green / --amber / neutral, always with a label.
const SERIES_SLOTS = 3;
const seriesColor = index => index < SERIES_SLOTS ? `var(--series-${index + 1})` : 'var(--series-other)';
const WEEKS = 12;
const chartData = new Map(); // chart id → {labels, series}, read by the hover layer
let chartSeq = 0;
function weekLabels() {
  const series = activityOf(state.tasks[0]).series, labels = [];
  for (let w = WEEKS - 1; w >= 0; w--) labels.push(series[Math.max(0, series.length - w * 7 - 7)].day);
  return labels;
}
function weeklyOf(tasks) {
  const out = Array(WEEKS).fill(0);
  tasks.forEach(task => {
    const series = activityOf(task).series;
    for (let w = 0; w < WEEKS; w++) {
      const end = series.length - (WEEKS - 1 - w) * 7;
      out[w] += series.slice(Math.max(0, end - 7), end).reduce((s, d) => s + d.count, 0);
    }
  });
  return out;
}
const niceMax = value => { const m = Math.max(1, value), p = 10 ** Math.floor(Math.log10(m)), f = m / p; return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 5 ? 5 : 10) * p; };
// series: [{name, color, values}] — one shared y-scale (never a second axis).
function lineChart({series, labels, height = 160, axes = true, area = series.length === 1, ariaLabel}) {
  const id = 'c' + (++chartSeq), n = labels.length, max = niceMax(Math.max(...series.flatMap(s => s.values)));
  const x = i => n === 1 ? 50 : i / (n - 1) * 100, y = v => 100 - v / max * 100;
  chartData.set(id, {labels, series: series.map(s => ({name: s.name, color: s.color, values: s.values}))});
  const paths = series.map(s => {
    const d = s.values.map((v, i) => `${i ? 'L' : 'M'}${x(i).toFixed(2)} ${y(v).toFixed(2)}`).join('');
    return (area ? `<path class="lc-area" d="${d}L100 100L0 100Z" style="fill:${s.color}"/>` : '') + `<path class="lc-line" d="${d}" style="stroke:${s.color}"/>`;
  }).join('');
  const ticks = axes ? [0, .5, 1].map(f => `<span class="lc-ytick" style="top:${100 - f * 100}%">${compact(Math.round(max * f))}</span><i class="lc-grid" style="top:${100 - f * 100}%"></i>`).join('') : '';
  const dots = series.map(s => `<i class="lc-dot" style="left:${x(n - 1)}%;top:${y(s.values[n - 1])}%;--c:${s.color}"></i>`).join('');
  // Direct end labels only when they do not collide (≥ 12% apart); otherwise the legend + tooltip carry identity.
  const ends = series.map(s => ({name: s.name, top: y(s.values[n - 1])})).sort((a, b) => a.top - b.top);
  const labelsFit = series.length > 1 && ends.every((e, i) => !i || e.top - ends[i - 1].top >= 12);
  const endLabels = labelsFit ? ends.map(e => `<span class="lc-end" style="top:${e.top}%">${esc(e.name)}</span>`).join('') : '';
  const xs = axes ? `<div class="lc-x">${labels.map((l, i) => `<span style="left:${x(i)}%">${i % 3 === (n - 1) % 3 ? esc(shortDate(l)) : ''}</span>`).join('')}</div>` : '';
  return `<div class="lc ${axes ? 'axes' : 'spark'} ${labelsFit ? 'labelled' : ''}" style="--h:${height}px"><div class="lc-plot" data-chart="${id}" tabindex="0" role="img" aria-label="${esc(ariaLabel)}">${ticks}<svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">${paths}</svg>${dots}${endLabels}<i class="lc-cross" hidden></i></div>${xs}</div>`;
}
const shortDate = day => utcDate(day).toLocaleDateString(locale(), {month:'numeric', day:'numeric', timeZone:'UTC'});
// One whole split into parts (accepted / needs review / awaiting evidence). Thin bar, 2px surface gaps, legend with counts.
function statusSplit(criteria, legend = true) {
  const parts = [['pass', 'var(--green)'], ['pending', 'var(--violet)'], ['conflict', 'var(--amber)'], ['missing', 'var(--seg-empty)']]
    .map(([key, color]) => ({key, color, count: criteria.filter(item => item.status === key).length}));
  const total = Math.max(1, criteria.length);
  const label = parts.map(p => `${t('detail.' + p.key)} ${p.count}`).join(' · ');
  return `<div class="seg" role="img" aria-label="${esc(label)}">${parts.filter(p => p.count).map(p => `<i style="flex:${p.count / total};background:${p.color}" title="${esc(t('detail.' + p.key))} ${p.count}"></i>`).join('')}</div>` +
    (legend ? `<div class="seg-legend">${parts.map(p => `<span><i style="background:${p.color}"></i>${t('detail.' + p.key)} <b>${p.count}</b></span>`).join('')}</div>` : '');
}
function showTip(plot, index) {
  const data = chartData.get(plot.dataset.chart), tip = $('#chart-tip');
  if (!data) return;
  const n = data.labels.length, cross = $('.lc-cross', plot), left = n === 1 ? 50 : index / (n - 1) * 100;
  cross.hidden = false; cross.style.left = left + '%';
  tip.replaceChildren();
  const head = document.createElement('div'); head.className = 'tip-head'; head.textContent = t('chart.weekOf', {date: shortDate(data.labels[index])}); tip.append(head);
  data.series.forEach(s => {
    const row = document.createElement('div'), key = document.createElement('i'), value = document.createElement('b'), name = document.createElement('span');
    key.style.background = s.color; value.textContent = t('chart.count', {count: s.values[index]}); name.textContent = s.name;
    row.append(key, value, name); tip.append(row);
  });
  const r = plot.getBoundingClientRect();
  tip.hidden = false;
  const tx = Math.min(innerWidth - tip.offsetWidth - 8, Math.max(8, r.left + r.width * left / 100 - tip.offsetWidth / 2));
  tip.style.left = tx + 'px'; tip.style.top = Math.max(8, r.top - tip.offsetHeight - 10) + 'px';
  plot.dataset.index = index;
}
function hideTip(plot) { $('#chart-tip').hidden = true; const cross = plot && $('.lc-cross', plot); if (cross) cross.hidden = true; }
document.addEventListener('pointermove', event => {
  const plot = event.target.closest?.('.lc-plot');
  if (!plot) { if (!$('#chart-tip').hidden && !document.activeElement?.matches?.('.lc-plot')) hideTip($('.lc-cross:not([hidden])')?.parentElement); return; }
  const r = plot.getBoundingClientRect(), n = chartData.get(plot.dataset.chart)?.labels.length || 1;
  showTip(plot, Math.round(Math.min(1, Math.max(0, (event.clientX - r.left) / r.width)) * (n - 1)));
}, {passive: true});
document.addEventListener('focusin', event => { if (event.target.matches?.('.lc-plot')) showTip(event.target, chartData.get(event.target.dataset.chart).labels.length - 1); });
document.addEventListener('focusout', event => { if (event.target.matches?.('.lc-plot')) hideTip(event.target); });
document.addEventListener('keydown', event => {
  const plot = document.activeElement;
  if (!plot?.matches?.('.lc-plot') || !['ArrowLeft', 'ArrowRight'].includes(event.key)) return;
  event.preventDefault();
  const n = chartData.get(plot.dataset.chart).labels.length;
  showTip(plot, Math.min(n - 1, Math.max(0, Number(plot.dataset.index ?? n - 1) + (event.key === 'ArrowRight' ? 1 : -1))));
});
addEventListener('scroll', () => { if (!$('#chart-tip').hidden) hideTip($('.lc-cross:not([hidden])')?.parentElement); }, {passive: true});

// ---------- Dashboard (project board) ----------
function kpiRow() {
  const tasks = state.tasks, criteria = tasks.flatMap(task => task.assessment?.criteria || []);
  const weekly = weeklyOf(tasks), now = weekly[WEEKS - 1], prev = weekly[WEEKS - 2], delta = now - prev;
  const active = tasks.filter(task => activityOf(task).week > 0).length, avg = average(tasks.map(task => task.assessment?.progress || 0));
  const issueStudents = new Set(openIssues().map(i => i.task_id)).size;
  const sign = delta > 0 ? '+' : delta < 0 ? '−' : '±';
  return `<section class="kpi-row" aria-label="${esc(t('board.kpis'))}">
    <article class="kpi card"><span class="kpi-label">${t('kpi.progress')}</span><div class="kpi-value">${avg}<small>%</small></div>${meter(avg, 100)}<p>${t('kpi.progressNote', {count: state.projects.length})}</p></article>
    <article class="kpi card"><span class="kpi-label">${t('kpi.criteria')}</span><div class="kpi-value">${criteria.filter(c => c.status === 'pass').length}<small> / ${criteria.length}</small></div>${statusSplit(criteria)}</article>
    <article class="kpi card"><span class="kpi-label">${t('kpi.followUps')}</span><div class="kpi-value">${openIssues().length}</div><p>${t('kpi.followNote', {count: issueStudents})}</p><button class="text-button" type="button" data-scroll="insights">${t('kpi.followLink')}</button></article>
    <article class="kpi card"><span class="kpi-label">${t('kpi.week')}</span><div class="kpi-value">${now}<small> ${t('kpi.weekUnit')}</small><span class="kpi-delta ${delta > 0 ? 'up' : delta < 0 ? 'down' : ''}">${sign}${Math.abs(delta)}</span></div>${lineChart({series: [{name: t('kpi.week'), color: 'var(--series-2)', values: weekly}], labels: weekLabels(), height: 44, axes: false, ariaLabel: t('chart.aria', {name: t('kpi.week'), count: now})})}<p>${t('kpi.activeNote', {active, total: tasks.length})} · ${t('kpi.vsLast')}</p></article>
  </section>`;
}
function projectCard(p, index) {
  const members = membersOf(p), criteria = members.flatMap(m => m.assessment?.criteria || []);
  const progress = average(members.map(m => m.assessment?.progress || 0));
  const issues = openIssues().filter(i => members.some(m => m.id === i.task_id));
  const weekly = weeklyOf(members), color = seriesColor(index);
  const memberRows = members.map(m => `<li>${avatar(m, state.tasks.indexOf(m))}<span>${esc(m.student)}</span>${meter(m.assessment?.progress || 0, 100)}<b>${m.assessment?.progress || 0}%</b></li>`).join('');
  return `<article class="project-card card" style="--project:${color}"><div class="project-top"><span class="project-symbol tone-${index % 3}">${icon(['doc','spark','grid'][index % 3])}</span><span class="project-state ${issues.length ? 'attention' : ''}"><i class="dot"></i>${issues.length ? t('project.attention') : t('project.steady')}</span><button class="icon-button" data-project="${esc(p.id)}" aria-label="${esc(t('project.manageAria', {name: p.name}))}">${icon('users')}</button></div><h3>${esc(p.name)}</h3><p class="project-description">${esc(p.description)}</p>
    <div class="progress-heading"><span>${t('project.progress')}</span><span>${t('project.acceptedOf', {accepted: criteria.filter(c => c.status === 'pass').length, total: criteria.length})}</span></div><div class="progress-value">${progress}<small>%</small></div>${meter(progress, 100)}
    <div class="project-split">${statusSplit(criteria)}</div>
    <div class="chart-head"><span>${t('chart.weekly')}</span><span>${t('chart.thisWeek', {count: weekly[WEEKS - 1]})}</span></div>${lineChart({series: [{name: p.name, color, values: weekly}], labels: weekLabels(), height: 56, axes: false, ariaLabel: t('chart.aria', {name: p.name, count: weekly[WEEKS - 1]})})}
    <ul class="member-progress" aria-label="${esc(t('project.memberProgress'))}">${memberRows || `<li class="muted">${t('project.noStudents')}</li>`}</ul>
    <div class="quota-line"><span>${t('project.usage')}</span><b>${compact(p.used)} / ${compact(p.budget)}</b><span class="${p.used > p.budget ? 'warning' : ''}">${p.budget ? Math.round(p.used / p.budget * 100) + '%' : p.used ? t('project.over') : '0%'}</span></div>
    <details class="project-details" data-collapse="project-${esc(p.id)}"><summary>${t('project.details')} <span>${t('project.accepted', {count: criteria.filter(c => c.status === 'pass').length})} ${icon('arrow')}</span></summary><div class="fold-content">${members.map(m => `<div class="mini-member"><div>${avatar(m,state.tasks.indexOf(m))}<span><b>${esc(m.student)}</b><small>${t('project.memberLine', {accepted: acceptedOf(m).length, total: m.criteria.length, progress: m.assessment?.progress || 0})}</small></span></div><button class="text-button" data-detail="${m.id}">${t('project.viewEvidence')}</button></div>`).join('') || `<p class="muted">${t('project.empty')}</p>`}<button class="button small" data-project="${esc(p.id)}">${t('project.manage')}</button></div></details></article>`;
}
function boardChart() {
  const labels = weekLabels();
  const series = state.projects.slice(0, SERIES_SLOTS).map((p, i) => ({name: p.name, color: seriesColor(i), values: weeklyOf(membersOf(p))}));
  const rest = state.projects.slice(SERIES_SLOTS);
  if (rest.length) series.push({name: t('chart.other'), color: seriesColor(SERIES_SLOTS), values: weeklyOf(rest.flatMap(membersOf))});
  const legend = series.map(s => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join('');
  const table = `<details class="chart-table" data-collapse="board-table"><summary>${t('chart.table')}<span>${icon('arrow')}</span></summary><div class="fold-content table-scroll"><table><thead><tr><th>${t('chart.weekCol')}</th>${series.map(s => `<th>${esc(s.name)}</th>`).join('')}</tr></thead><tbody>${labels.map((l, i) => `<tr><td>${esc(shortDate(l))}</td>${series.map(s => `<td>${s.values[i]}</td>`).join('')}</tr>`).join('')}</tbody></table></div></details>`;
  return `<section class="board-chart card"><div class="section-heading"><div><span class="eyebrow">WEEKLY ACTIVITY</span><h2>${icon('pulse')} ${t('chart.boardTitle')}</h2></div><div class="chart-legend">${legend}</div></div><p class="activity-note">${t('chart.boardNote')}</p>${lineChart({series, labels, height: 200, area: false, ariaLabel: t('chart.boardTitle')})}${table}</section>`;
}
function renderDashboard() {
  const budget = state.projects.reduce((s,p) => s+p.budget,0), used = state.usage_totals.tokens;
  const allocated = state.projects.reduce((s,p) => s+p.allocated,0);
  chartData.clear();
  const name = state.tasks.find(task => task.username === actor.username)?.student || actor.username;
  $('#main').innerHTML = heading(t('board.title'), t('board.subtitle', {name: esc(name)}), `<a class="button" href="#report">${icon('doc')}${t('common.brief')}</a><button class="button primary" data-project="new">${t('common.newProject')}</button>`, t('board.eyebrow')) +
    kpiRow() +
    `<div class="section-heading" id="projects"><h2>${t('dash.projects')} <span>${state.projects.length.toString().padStart(2,'0')}</span></h2><span class="muted">${t('dash.projectsNote')}</span></div><section class="project-grid" aria-label="${esc(t('dash.projectList'))}">${state.projects.map(projectCard).join('')}</section>
    ${boardChart()}
    ${activitySection()}
    <section class="insights card" id="insights"><div class="section-heading"><div><span class="eyebrow">${t('insights.eyebrow')}</span><h2>${icon('spark')} ${t('insights.title')}</h2></div><div class="heading-actions"><span class="mode-tag">${modeTag()}</span>${runButton()}</div></div><div class="insight-flow"><span>${t('insights.step1')}</span><b>→</b><span>${t('insights.step2')}</span><b>→</b><span>${t('insights.step3')}</span><b>→</b><span>${t('insights.step4')}</span></div><p class="insight-note">${state.job.running ? esc(state.job.message) : t('insights.note')}${state.engine === 'offline' ? t('insights.offlineNote') : ''}</p><details data-collapse="insights"><summary>${t('insights.expand')}<span>${t('insights.openCount', {count: openIssues().length})} ${icon('arrow')}</span></summary><div class="fold-content"><div class="insight-grid">${state.tasks.map(task=>`<div class="insight-item"><div>${avatar(task,state.tasks.indexOf(task))}<b>${esc(task.student)}</b>${status(task.assessment?.status || 'pending')}</div><p>${esc(task.title)}</p><button class="text-button" data-detail="${task.id}">${t('insights.itemLink', {accepted: acceptedOf(task).length, total: task.criteria.length})}</button></div>`).join('')}</div><div class="issue-list">${openIssues().map(i=>`<div><span>${esc(i.student)} · ${esc(i.title)}</span><p>${esc(i.action)}</p></div>`).join('') || `<p class="muted">${t('insights.noIssues')}</p>`}</div></div></details></section>
    <div class="section-heading resources-heading"><h2>${t('dash.overview')}</h2><a class="text-button" href="#members">${t('dash.adjust')}</a></div><section class="overview-strip" aria-label="${esc(t('dash.overview'))}"><div><span>${t('dash.budget')}</span><strong>${compact(budget)}<small>Token</small></strong><p>${t('dash.budgetNote', {projects: state.projects.length, students: state.allocations.length})}</p></div><div><span>${t('dash.used')}</span><strong>${compact(used)}<small>/ ${budget ? (used/budget*100).toFixed(1) : '0'}%</small></strong><p>${t('dash.usedNote', {requests: state.usage_totals.requests, content: state.usage_totals.with_content})}</p></div><div><span>${t('dash.unallocated')}</span><strong>${compact(Math.max(0,budget-allocated))}<small>Token</small></strong><p>${t('dash.allocatedNote', {amount: compact(allocated)})}</p></div><div class="overview-art" aria-hidden="true"><span>↗</span><small>IDEAS INTO<br>PROGRESS.</small></div></section>`;
}

// ---------- Sign-in landing page ----------
// Developer credits. Names are proper nouns and stay as written; school / year / role go through i18n.
// Avatars are local files (CSP blocks external images). A missing file falls back to the initials badge.
const CREDITS = [
  {name: '谢俊', initials: '谢', school: 'uni.tju', year: 'year.m3', role: 'role.box2ai', github: 'https://github.com/Boxjod', avatar: '/avatars/xiejun.jpg'},
  {name: '徐柯楠', initials: '柯楠', school: 'uni.ecnu', year: 'year.m2', role: 'role.verymath', github: 'https://github.com/ConanXu-math', avatar: '/avatars/xukenan.jpg'},
  // TODO: avatar pending — add static/avatars/yanyutao.jpg, then set avatar: '/avatars/yanyutao.jpg'.
  {name: '严禹韬', initials: '禹韬', school: 'uni.buaa', year: 'year.b4', role: 'role.metacase', github: 'https://github.com/MycroftYan', avatar: null},
];
// "Marquee light" credits: a seamless loop (the list is rendered twice; the copy is aria-hidden and
// unfocusable), pauses on hover / focus, and becomes a static wrapped row under reduced motion.
function creditCard(c, copy) {
  const tab = copy ? ' tabindex="-1"' : '';
  return `<a class="credit" href="${esc(c.github)}" target="_blank" rel="noopener noreferrer"${tab}><span class="credit-avatar${c.avatar ? '' : ' no-img'}" data-initials="${esc(c.initials)}">${c.avatar ? `<img src="${esc(c.avatar)}" alt="" decoding="async">` : ''}</span><span class="credit-body"><b>${esc(c.name)}</b><small>${t(c.school)} · ${t(c.year)}</small><em>${t(c.role)}</em></span><span class="credit-gh">GitHub ↗</span></a>`;
}
function creditsMarquee() {
  const list = copy => `<div class="marquee-group"${copy ? ' aria-hidden="true"' : ''}>${CREDITS.map(c => creditCard(c, copy)).join('')}</div>`;
  return `<section class="credits" aria-label="${esc(t('credits.label'))}"><span class="credits-label"><i></i>${t('credits.label')}</span><div class="marquee"><div class="marquee-track">${list(false)}${list(true)}</div></div></section>`;
}
// A missing avatar image shows the initials badge instead (CSP forbids inline onerror handlers).
document.addEventListener('error', event => {
  if (event.target.matches?.('.credit-avatar img')) event.target.parentElement.classList.add('no-img');
}, true);
function renderLanding(errorMessage = '') {
  const landing = $('#landing');
  const oldForm = $('#login-form', landing);
  const values = oldForm && new FormData(oldForm);
  landing.innerHTML = `<header class="landing-top"><span class="landing-logo" aria-label="AI4PM"><svg class="brand-mark" aria-hidden="true"><use href="#logo-mark"/></svg><svg class="landing-word" aria-hidden="true"><use href="#logo-word"/></svg></span><span class="prefs"><button class="pref-button" data-pref="lang" type="button"></button><button class="pref-button icon" data-pref="theme" type="button"></button></span></header>
    <section class="page-heading hero-heading landing-hero">
      <h1><span class="line">${t('login.title')}</span></h1>
      <form class="login-card" id="login-form" autocomplete="on">
        <div class="login-fields">
          <label class="field"><span>${t('login.account')}</span><input name="username" autocomplete="username" maxlength="80" required></label>
          <label class="field"><span>${t('login.password')}</span><input name="password" type="password" autocomplete="current-password" maxlength="80" required></label>
          <button class="button primary" type="submit">${t('login.submit')}${icon('arrow')}</button>
        </div>
        <p class="form-feedback" role="alert"></p>
      </form>
    </section>`;
  const form = $('#login-form', landing);
  if (values) {
    form.elements.username.value = values.get('username') || '';
    form.elements.password.value = values.get('password') || '';
  }
  const feedback = $('.form-feedback', form);
  feedback.textContent = errorMessage;
  form.addEventListener('submit', async event => {
    event.preventDefault();
    const button = $('button', form);
    button.disabled = true;
    feedback.textContent = '';
    try {
      const result = await api('/api/login', Object.fromEntries(new FormData(form)));
      await activateSession(result.actor);
    } catch (error) {
      feedback.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  applyShell();
  if (motionOK()) $('.landing-hero', landing).classList.add('enter');
}

// ---------- Members ----------
function renderMembers() {
  $('#main').innerHTML = heading(t('members.title'), t('members.subtitle'), `<button class="button primary" data-project="new">${t('common.newProject')}</button>`, t('members.eyebrow')) +
    `<div class="card member-card"><div class="card-heading"><h2>${t('members.card')} <span class="muted">${t('members.count', {count: state.tasks.length})}</span></h2><span class="muted">${t('members.period')}</span></div><div class="table-scroll"><table><thead><tr><th>${t('members.colStudent')}</th><th>${t('members.colProject')}</th><th>${t('members.colTokens')}</th><th>${t('members.colStatus')}</th><th>${t('members.colManage')}</th></tr></thead><tbody>${state.tasks.map(task=>{const a=state.allocations.find(a=>a.task_id===task.id), p=a&&projectById(a.project_id);return `<tr><td><div class="person">${avatar(task,state.tasks.indexOf(task))}<span><b>${esc(task.student)}</b><small>${esc(task.role)}</small></span></div></td><td>${p?esc(p.name):`<span class="muted">${t('members.unassigned')}</span>`}</td><td class="token-cell"><b>${fmt(a?.used ?? task.tokens)}</b><small> / ${a?fmt(a.quota):'—'}</small>${a?meter(a.used,a.quota):''}</td><td><span class="status ${!a?'pending':a.used>a.quota?'review':'complete'}">${!a?t('members.stateUnassigned'):a.used>a.quota?t('members.stateOver'):t('members.stateOk')}</span></td><td>${p?`<button class="text-button" data-project="${esc(p.id)}">${t('members.adjust')}</button>`:`<button class="text-button" data-assign="${task.id}">${t('members.assign')}</button>`}</td></tr>`;}).join('')}</tbody></table></div></div><div class="quiet-note">${icon('doc')}${t('members.note')}</div><details class="card secondary-details" data-collapse="allocation-details"><summary>${t('members.allocDetails')}<span>${icon('arrow')}</span></summary><div class="fold-content"><div class="allocation-list">${state.projects.map(p=>`<div><b>${esc(p.name)}</b><span>${t('members.allocLine', {budget: fmt(p.budget), allocated: fmt(p.allocated)})}</span><button class="text-button" data-project="${esc(p.id)}">${t('members.manage')}</button></div>`).join('')}</div><p class="muted">${t('members.accounts')}${state.tasks.map(task=>`${esc(task.student)} / ${esc(task.username)}`).join(t('members.accountSep'))}</p></div></details>`;
}
function openProject(id, selectedStudent = '') {
  const p = projectById(id) || {id:'',name:'',description:'',budget:200000,members:[]};
  $('#project-content').innerHTML = `<button class="close-dialog" aria-label="${esc(t('common.close'))}">×</button><span class="eyebrow">${t('dialog.projectEyebrow')}</span><h2>${p.id?t('dialog.editTitle'):t('dialog.newTitle')}</h2><p class="muted">${t('dialog.lead')}</p><form id="project-form" data-id="${esc(p.id)}"><div class="form-grid"><label class="field"><span>${t('dialog.name')}</span><input name="name" maxlength="80" required value="${esc(p.name)}" placeholder="${esc(t('dialog.namePlaceholder'))}"></label><label class="field"><span>${t('dialog.budget')}</span><input name="budget" type="number" min="0" max="1000000000000" step="1" required value="${p.budget}"></label></div><label class="field"><span>${t('dialog.description')}</span><input name="description" maxlength="300" value="${esc(p.description)}" placeholder="${esc(t('dialog.descriptionPlaceholder'))}"></label><div class="allocation-header"><h3>${t('dialog.assign')}</h3><small>${t('dialog.assignHint')}</small></div><div class="allocation-editor">${state.tasks.map(task=>{const a=state.allocations.find(a=>a.task_id===task.id), assignedElsewhere=a&&a.project_id!==p.id, checked=p.members.some(m=>m.task_id===task.id)||task.id===selectedStudent;return `<div class="allocation-row ${assignedElsewhere?'unavailable':''}"><label><input type="checkbox" name="member" value="${task.id}" ${checked?'checked':''} ${assignedElsewhere?'disabled':''}>${avatar(task,state.tasks.indexOf(task))}<span>${esc(task.student)}<small>${assignedElsewhere?esc(projectById(a.project_id)?.name):esc(task.role)}</small></span></label><input aria-label="${esc(t('dialog.quotaAria', {name: task.student}))}" data-quota="${task.id}" type="number" min="0" max="1000000000000" step="1" value="${a?.quota ?? 50000}" ${!checked||assignedElsewhere?'disabled':''}></div>`;}).join('')}</div><div class="allocation-total" id="allocation-total" aria-live="polite"></div><p class="muted">${t('dialog.moveNote')}</p><div class="form-actions"><button type="button" class="button close-dialog-button">${t('common.cancel')}</button><button type="submit" class="button primary">${t('dialog.save')}</button></div></form>`;
  const form=$('#project-form');
  const updateTotal=()=>{let sum=0;$$('[name="member"]',form).forEach(c=>{const input=$(`[data-quota="${c.value}"]`,form);input.disabled=!c.checked||c.disabled;if(c.checked&&!c.disabled)sum+=Number(input.value);});const budget=Number(form.elements.budget.value);$('#allocation-total').textContent=t('dialog.total', {sum: fmt(sum), budget: fmt(budget)})+(sum>budget?t('dialog.totalOver'):'');$('#allocation-total').classList.toggle('warning',sum>budget);};
  form.addEventListener('input',updateTotal);updateTotal();
  form.addEventListener('submit',async event=>{
    event.preventDefault();const button=$('button[type="submit"]',form);button.disabled=true;
    try {
      const members=$$('[name="member"]:checked',form).filter(c=>!c.disabled).map(c=>({task_id:c.value,quota:Number($(`[data-quota="${c.value}"]`,form).value)}));
      await api('/api/projects',{id:form.dataset.id||undefined,revision:p.revision,name:form.elements.name.value,description:form.elements.description.value,budget:Number(form.elements.budget.value),members});
      $('#project-dialog').close();toast(t('dialog.saved'));await refresh(true);
    }catch(e){let error=$('.form-error',form);if(!error){error=document.createElement('p');error.className='form-error notice';error.setAttribute('role','alert');form.append(error);}error.textContent=e.message;}finally{button.disabled=false;}
  });
  $('#project-dialog').showModal();
}
function openAssignment(taskId) {
  $('#project-content').innerHTML=`<button class="close-dialog" aria-label="${esc(t('common.close'))}">×</button><span class="eyebrow">${t('dialog.assignEyebrow')}</span><h2>${t('dialog.assignTitle', {name: esc(taskById(taskId).student)})}</h2><div class="assignment-options">${state.projects.map(p=>`<button class="button" data-assign-project="${esc(p.id)}" data-student="${taskId}">${esc(p.name)} →</button>`).join('')}<button class="button primary" data-assign-project="new" data-student="${taskId}">${t('common.newProject')}</button></div>`;
  $('#project-dialog').showModal();
}
function syncImportExperiments() {
  const select = $('#import-experiment');
  if (!select) return;
  const plans = state.experiments.map(plan => [plan.id, `${plan.student} · ${plan.title}`]);
  const key = JSON.stringify(plans);
  if (key === select.dataset.plans) return;
  const selected = select.value;
  select.replaceChildren(new Option(t('usage.keepOriginal'), ''), ...plans.map(([id, title]) => new Option(title, id)));
  if (plans.some(([id]) => id === selected)) select.value = selected;
  select.dataset.plans = key;
}
function renderUsage() {
  const records=state.records.filter(r=>usageFilter==='all'||r.project_id===usageFilter);
  const sample={namespace:'lab-gateway',records:[{type:2,request_id:'unique-request-id',username:'chenyinuo',model_name:'your-model',prompt_tokens:1200,completion_tokens:800,input:t('usage.sampleInput'),output:t('usage.sampleOutput')}]};
  $('#main').innerHTML=heading(t('usage.title'),t('usage.subtitle'),`<button class="button" id="sample-call" ${state.job.running?'disabled':''}>${icon('pulse')}${t('usage.replay')}</button>${runButton()}`,t('usage.eyebrow'))+
    `<section class="usage-summary"><div>${icon('pulse')}<span><b>${fmt(state.usage_totals.requests)}</b>${t('usage.records')}</span></div><div>${icon('doc')}<span><b>${fmt(state.usage_totals.with_content)}</b>${t('usage.withContent')}</span></div><div><i class="dot"></i><span>${modeTag()} · ${state.job.running?t('usage.analysing'):t('usage.autoAnalyse')}</span></div></section><div class="card logs-card"><div class="card-heading"><h2>${t('usage.details')}</h2><label class="filter-label">${t('usage.project')}<select id="usage-filter"><option value="all">${t('usage.allProjects')}</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${usageFilter===p.id?'selected':''}>${esc(p.name)}</option>`).join('')}</select></label></div><div class="log-list">${records.map(r=>`<details class="log-record" data-collapse="log-${esc(r.id)}"><summary><span class="log-person">${esc(r.student)}<small>${esc(projectById(r.project_id)?.name || t('usage.archived'))} · ${esc(r.model)}</small></span><span class="log-amount">${fmt(r.tokens)}<small>Token</small></span><span class="log-status">${r.input_text||r.output_text?t('usage.hasTranscript'):t('usage.usageOnly')}</span><span class="log-time">${stamp(r.created_at)}</span><span class="fold-arrow">${icon('arrow')}</span></summary><div class="fold-content"><div class="record-meta"><span>${t('usage.source', {value: esc(r.source)})}</span><span>${t('usage.request', {value: esc(r.request_id || r.id)})}</span><span>${t('usage.tokens', {input: r.prompt_tokens===null?t('usage.notRecorded'):fmt(r.prompt_tokens), output: r.completion_tokens===null?t('usage.notRecorded'):fmt(r.completion_tokens)})}</span></div>${r.input_text||r.output_text?`<div class="transcript-grid"><section><span class="eyebrow">${t('usage.input')}</span><pre>${esc(r.input_text || t('usage.noInput'))}</pre></section><section><span class="eyebrow">${t('usage.output')}</span><pre>${esc(r.output_text || t('usage.noOutput'))}</pre></section></div><button class="text-button" data-detail="${esc(r.task_id)}">${t('usage.viewEvidence')}</button>`:`<p class="muted">${t('usage.usageOnlyNote')}</p>`}</div></details>`).join('')||`<div class="empty">${t('usage.empty')}</div>`}</div><div class="card-foot">${t('usage.foot')}</div></div><details class="card secondary-details" data-collapse="ingest"><summary>${t('usage.ingest')}<span>${t('usage.ingestAdmin')} ${icon('arrow')}</span></summary><div class="fold-content import-grid"><div><h3>${t('usage.gatewayTitle')}</h3><p class="muted">${t('usage.gatewayHelp')}</p><p class="muted">${t('usage.gatewayNote')}</p><details><summary>${t('usage.format')}</summary><pre class="code-example">${esc(JSON.stringify(sample,null,2))}</pre></details></div><form id="import-form"><label class="field"><span>${t('usage.namespace')}</span><input id="usage-namespace" required maxlength="80" value="new-api-lab"></label><label class="field"><span>${t('usage.file')}</span><input id="usage-file" type="file" accept=".json,application/json" required></label><button type="submit" class="button primary" id="import-usage">${t('usage.import')}</button><p class="muted">${t('usage.importLimit')}</p></form></div></details><details class="card secondary-details" data-collapse="events"><summary>${t('usage.events')}<span>${t('usage.eventsCount', {count: state.events.length})} ${icon('arrow')}</span></summary><div class="fold-content event-list">${state.events.map(e=>`<div><small>${stamp(e.created_at)} · ${esc(e.student || t('common.workspace'))}</small><p>${esc(e.message)}</p></div>`).join('')}</div></details>`;
  $('#usage-filter').addEventListener('change',e=>{usageFilter=e.target.value;renderUsage();});
  for (const record of records) {
    const log = $$('details.log-record').find(node => node.dataset.collapse === 'log-' + record.id);
    if (record.called_at !== null && log) $('.log-time', log).textContent = stamp(new Date(record.called_at * 1000).toISOString());
    if (record.experiment_id && log) {
      const tag = document.createElement('span');
      tag.textContent = t('usage.experimentLabel', {name: state.experiments.find(plan => plan.id === record.experiment_id)?.title || record.experiment_id});
      $('.record-meta', log).append(tag);
    }
  }
  if (actor.role !== 'mentor') {
    $('#sample-call').remove();
    $('details[data-collapse="ingest"]').remove();
    return;
  }
  const experimentField = document.createElement('label');
  experimentField.className = 'field';
  experimentField.innerHTML = `${t('usage.experiment')}<select id="import-experiment"></select>`;
  $('#import-usage').before(experimentField);
  syncImportExperiments();
  $('#import-form').addEventListener('submit',async event=>{
    event.preventDefault();const button=$('#import-usage');button.disabled=true;
    try {
      const file = $('#usage-file').files[0];
      if (file.size > 1024 * 1024) throw new Error(t('usage.fileTooLarge'));
      const value = JSON.parse(await file.text());
      let entries = Array.isArray(value) ? value : value?.records || value?.data?.items;
      if (!Array.isArray(entries)) throw new Error(t('usage.noRecordList'));
      const plan = state.experiments.find(item => item.id === $('#import-experiment').value);
      if (plan) {
        const username = taskById(plan.task_id)?.username;
        if (!entries.some(record => record?.type === 2 && record.username === username)) {
          throw new Error(t('usage.noExperimentRecords'));
        }
        entries = entries.map(record => record?.type === 2 && record.username === username && !record.experiment_id
          ? {...record, experiment_id: plan.id} : record);
      }
      const result = await api('/api/usage/import', {namespace:$('#usage-namespace').value,records:entries});
      toast(t('usage.imported', {accepted: result.accepted, duplicates: result.duplicates, extracted: result.extracted}));
      await refresh(true);
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  $('#sample-call').addEventListener('click',async event=>{
    const button=event.currentTarget;button.disabled=true;
    try {const sample=await api('/sample-calls.json');const result=await api('/api/usage/ingest',sample);toast(result.duplicates?t('usage.replayDuplicate'):t('usage.replayDone'));await refresh(true);}catch(e){toast(e.message,true);}finally{button.disabled=false;}
  });
}

// ---------- Report ----------
const slidesUrl = (extra = '') => `/api/report/slides?lang=${lang}&theme=${theme}${extra}`;
function renderReport() {
  $('#main').innerHTML=heading(t('report.title'),t('report.subtitle'),`<button class="button" id="refresh-report">${icon('pulse')}${t('report.regenerate')}</button><a class="button primary" href="${slidesUrl('&download=1')}">${icon('upload')}${t('report.download')}</a>`,t('report.eyebrow'))+`<section class="presentation-card"><div class="presentation-toolbar"><span><i class="dot"></i>${t('report.toolbar')}</span><a class="text-button" href="${slidesUrl()}" target="_blank" rel="noopener">${t('report.newWindow')}</a></div><iframe id="report-frame" title="${esc(t('report.frameTitle'))}" src="${slidesUrl()}" allow="fullscreen"></iframe></section><p class="presentation-note">${t('report.note')}</p>`;
  $('#refresh-report').addEventListener('click',()=>{$('#report-frame').src=slidesUrl('&t='+Date.now());toast(t('report.regenerated'));});
}
function renderCriterion(task, criterion) {
  const styles = {pass:'complete', pending:'review', missing:'pending', conflict:'review'};
  const suggestion = criterion.suggestion;
  const preferred = criterion.pending_evidence_id || criterion.evidence_id || suggestion?.evidence_id;
  const sourceOptions = task.evidence.filter(item => item.eligible && (!item.criterion_id || item.criterion_id === criterion.id))
    .map(item => `<option value="${esc(item.id)}" ${item.id === preferred ? 'selected' : ''}>${esc(item.title)} · ${esc(item.id)}</option>`).join('');
  const reviewer = criterion.reviewer === 'quality_verifier' ? t('detail.verifier') : criterion.reviewer;
  const review = actor.role === 'mentor' ? `<details class="review-details" data-detail-fold="review-${esc(criterion.id)}"><summary>${t('detail.review')}</summary>
    ${operationForm('/api/review', t('detail.saveReview'),
      `<input type="hidden" name="task_id" value="${esc(task.id)}"><input type="hidden" name="criterion_id" value="${esc(criterion.id)}">
      <label class="field">${t('detail.decision')}<select name="decision"><option value="accept">${t('detail.accept')}</option><option value="reject">${t('detail.reject')}</option></select></label>
      <label class="field">${t('detail.evidence')}<select name="evidence_id" required><option value="">${t('detail.chooseEvidence')}</option>${sourceOptions}</select></label>` +
      field(t('detail.recordRef'), 'record_ref', `maxlength="240" placeholder="${esc(t('detail.recordPlaceholder'))}"`) +
      field(t('detail.reason'), 'reason', 'required minlength="8" maxlength="500"'))}</details>` : '';
  return `<details class="criterion" data-detail-fold="${esc(criterion.id)}"><summary><span>${esc(criterion.title)}<small>${t('detail.weight', {weight: criterion.weight})}</small></span>
    <span class="status ${styles[criterion.status]}">${t('detail.' + criterion.status)}</span></summary>
    <div class="fold-content"><p>${esc(criterion.reason)}</p>
    ${reviewer ? `<p>${t('detail.checkedBy', {name: esc(reviewer)})}${criterion.record_ref ? ` · ${t('detail.originalRecord', {record: esc(criterion.record_ref)})}` : ''}</p>` : ''}
    ${criterion.quote ? `<blockquote>${esc(criterion.quote)}</blockquote>
    <button type="button" class="text-button" data-source="${esc(criterion.evidence_id)}">${t('detail.viewSource')}</button>` : ''}
    ${criterion.pending_evidence_id ? `<p><button type="button" class="text-button" data-source="${esc(criterion.pending_evidence_id)}">${t('detail.pendingMaterial')}</button></p>` : ''}
    ${suggestion ? `<details class="review-details" data-detail-fold="suggestion-${esc(criterion.id)}"><summary>${t('detail.suggestion')}</summary>
      <p>${esc(suggestion.reason)}</p>${suggestion.quote ? `<blockquote>${esc(suggestion.quote)}</blockquote>` : ''}</details>` : ''}
    ${review}</div></details>`;
}

function renderMaterial(task, item) {
  const sources = {student:t('detail.originStudent'), mentor:t('detail.originMentor'), call:t('detail.originCall'), sample:t('detail.originSample')};
  const reviews = item.reviews || [];
  return `<details class="evidence-card" data-detail-fold="${esc(item.id)}" id="source-${esc(item.id)}">
    <summary>${esc(item.title)}</summary><div class="fold-content">
    <p class="citation">${sources[item.origin] || t('detail.originHistory')} · ${esc(item.source)} · ${esc(item.id)}${item.eligible ? '' : ' · ' + t('detail.referenceOnly')}</p>
    ${item.quality_rate != null ? `<p>${t('detail.rate', {rate: esc(item.quality_rate)})}</p>` : ''}
    <pre>${esc(item.content)}</pre>
    ${reviews.length ? reviews.map(check => {
      const title = task.criteria.find(row => row.id === check.criterion_id)?.title;
      return `<p><b>${esc(title)} · ${check.decision === 'accept' ? t('detail.pass') : t('detail.returned')}</b> · ${esc(check.reason)}
      ${check.record_ref ? `<br>${t('detail.originalRecord', {record: esc(check.record_ref)})}` : ''}</p>`;
    }).join('') : item.eligible ? `<p>${t('detail.materialPending')}</p>` : ''}</div></details>`;
}

const detailRevision = task => [task.run_id, task.assessment_error?.run_id, task.evidence.length].join(':');
function openDetail(id) {
  if (!state) return;
  const task = taskById(id);
  if (!task) return;
  const dialog = $('#detail-dialog');
  const openFolds = dialog.open && dialog.dataset.task === id ?
    $$('details[open][data-detail-fold]', dialog).map(item => item.dataset.detailFold) : [];
  dialog.dataset.task = id;
  dialog.dataset.revision = detailRevision(task);
  const a = task.assessment;
  const failure = task.assessment_error;
  const criterionOptions = task.criteria.map(item => `<option value="${esc(item.id)}">${esc(item.title)}</option>`).join('');
  const rate = task.criteria.some(item => item.id === 't2-c2') ?
    `<label class="field" data-quality-field hidden>${t('detail.measuredRate')}<input name="quality_rate" type="number" min="0" max="100" step="0.1" disabled></label>` : '';
  const material = operationForm('/api/evidence', t('detail.submit'),
    `<input type="hidden" name="task_id" value="${esc(task.id)}">` +
    `<label class="field">${t('detail.criterion')}<select name="criterion_id" required><option value="">${t('detail.chooseCriterion')}</option>${criterionOptions}</select></label>` +
    field(t('detail.materialTitle'), 'title', 'required minlength="2" maxlength="120"') +
    field(t('detail.source'), 'source', `required maxlength="80" placeholder="${esc(t('detail.sourcePlaceholder'))}"`) + rate +
    notesField(t('detail.originalText'), 'content', 'required minlength="20" maxlength="6000"'), 'data-submission');
  $('#detail-content').innerHTML = `
    <div class="detail-head"><button class="close-dialog" aria-label="${esc(t('common.close'))}">×</button>
      <h2>${esc(task.title)}</h2><p class="muted">${esc(task.student)} · ${a?.engine === 'llm' ? t('mode.llm') : t('mode.offline')}</p>
      <div class="detail-stats"><div><strong>${acceptedOf(task).length}<small> / ${task.criteria.length}</small></strong><span>${t('detail.pass')}</span></div>
      <div><strong>${a?.progress ?? '—'}<small>%</small></strong><span>${t('detail.coverage')}</span></div>
      <div><strong>${task.evidence.length}</strong><span>${t('detail.evidence')}</span></div></div>
    </div>
    <div class="detail-body">
      ${failure ? `<div class="notice" role="status">${t('detail.suggestionFailed', {reason: esc(failure.message)})}
        <button type="button" class="button small" data-retry="${esc(task.id)}">${t('detail.retry')}</button></div>` : ''}
      <details class="source-details" data-detail-fold="submit"><summary>${t('detail.submitSection')}</summary><div class="fold-content">${material}</div></details>
      <p><a class="text-button" href="#actions" data-task-help="${esc(task.id)}">${t('detail.help')}</a></p>
      ${(a?.criteria || []).map(item => renderCriterion(task, item)).join('')}
      <details class="source-details" id="task-sources" data-detail-fold="sources"><summary>${t('detail.allSources')} <span>${t('detail.sourceCount', {count: task.evidence.length})}</span></summary>
        <div class="fold-content">${task.evidence.map(item => renderMaterial(task, item)).join('') || `<p class="muted">${t('detail.waitingSources')}</p>`}
        </div></details>
      <p class="citation">${t('detail.assessedAt', {time: stamp(task.assessed_at)})} · ${esc(task.run_id)}</p>
    </div>`;
  const qualityField = $('[data-quality-field]', dialog);
  if (qualityField) $('form[data-submission] [name=criterion_id]', dialog).addEventListener('change', event => {
    qualityField.hidden = event.target.value !== 't2-c2';
    $('input', qualityField).disabled = qualityField.hidden;
  });
  $$('[data-detail-fold]', dialog).forEach(item => item.open = openFolds.includes(item.dataset.detailFold));
  if (!dialog.open) dialog.showModal();
  if(motionOK())$$('#detail-dialog .detail-stats strong').forEach(countUp);
}

function clearWorkArea() {
  state = null;
  chartData.clear();
  $('#chart-tip').hidden = true;
  $('#chart-tip').replaceChildren();
  $('#toast').className = '';
  $('#toast').replaceChildren();
  currentPage = signature = enteredPage = '';
  usageFilter = 'all';
  delete document.body.dataset.page;
  revealer?.disconnect();
  meetingDraft = null;
  meetingNotes = preferredTask = '';
  $$('dialog[open]').forEach(dialog => dialog.close());
  $('#detail-content').replaceChildren();
  $('#project-content').replaceChildren();
  $('#main').replaceChildren();
}

function showLogin(errorMessage = '') {
  actor = null;
  syncKey = 'sync.connecting';
  clearWorkArea();
  document.documentElement.dataset.auth = 'out';
  document.body.dataset.page = 'landing';
  $('#landing').replaceChildren();
  renderLanding(errorMessage);
  dispatchEvent(new Event('resize'));
  heroStart();
  window.scrollTo(0, 0);
}

const allowedPage = page => actor && (actor.role === 'admin' ? page === 'actions' : actor.role === 'mentor' || page !== 'report');
function displayIdentity(person) {
  actor = person;
  document.documentElement.dataset.auth = 'in';
  $('#landing').replaceChildren();
  $$('nav a[data-page]').forEach(link => link.hidden = !allowedPage(link.dataset.page));
  applyShell();
  dispatchEvent(new Event('resize'));
}

async function activateSession(person) {
  displayIdentity(person);
  await refresh(true);
}

function render(preserve = false) {
  if (!actor || !state) return;
  const requested = location.hash.slice(1);
  const page = PAGES.includes(requested) && allowedPage(requested) ? requested :
    actor.role === 'admin' ? 'actions' : 'dashboard';
  const openKeys=preserve&&page===currentPage ? $$('details[open][data-collapse]').map(d=>d.dataset.collapse) : [];
  currentPage=page;
  $$('nav a[data-page]').forEach(a=>{a.classList.toggle('active',a.dataset.page===page);a.setAttribute('aria-current',a.dataset.page===page?'page':'false');});
  $('#breadcrumb-page').textContent=t('nav.' + page);
  moveNavIndicator();
  // 只在进入页面时播放进场动画。
  const entering=page!==enteredPage;enteredPage=page;
  document.body.dataset.page=page;heroStart();
  revealer?.disconnect();
  ({dashboard:renderDashboard,members:renderMembers,usage:renderUsage,actions:renderActions,report:renderReport})[page]();
  if (actor.role !== 'mentor') $$('#main [data-project], #main [data-assign], #main a[href="#report"]').forEach(node => node.remove());
  $$('details[data-collapse]').forEach(d=>{if(openKeys.includes(d.dataset.collapse))d.open=true;});
  if(entering&&motionOK())animateEntry();
}
// Static shell copy (sidebar, top bar, footer) is marked with data-i18n / data-i18n-title / data-i18n-aria in index.html.
function applyShell() {
  document.title = t('app.title');
  $$('[data-i18n]').forEach(el => el.textContent = t(el.dataset.i18n));
  $$('[data-i18n-title]').forEach(el => el.title = t(el.dataset.i18nTitle));
  $$('[data-i18n-aria]').forEach(el => el.setAttribute('aria-label', t(el.dataset.i18nAria)));
  $('#sync-label').textContent = t(syncKey);
  $('#today').textContent = new Date().toLocaleDateString(locale(), {month:'long', day:'numeric'});
  // Language / theme toggles exist on both the landing page and the top bar ([data-pref]).
  $$('[data-pref=lang]').forEach(button => {
    button.textContent = lang === 'zh' ? 'EN' : '中';
    button.title = t(lang === 'zh' ? 'prefs.toEnglish' : 'prefs.toChinese'); button.setAttribute('aria-label', button.title);
  });
  $$('[data-pref=theme]').forEach(button => {
    button.innerHTML = icon(theme === 'dark' ? 'sun' : 'moon');
    button.title = t(theme === 'dark' ? 'prefs.toLight' : 'prefs.toDark'); button.setAttribute('aria-label', button.title);
  });
  const roles = {mentor:t('side.mentor'), student:t('side.student'), admin:t('side.admin')};
  const name = actor ? `${roles[actor.role]} · ${actor.username}` : '';
  $$('[data-user-name]').forEach(el => el.textContent = name);
  $$('[data-user-initial]').forEach(el => el.textContent = name.slice(0, 1).toUpperCase());
  // The footer credits live outside #main, so they are rebuilt only here (language change), never by polling.
  $('.credits-slot').innerHTML = creditsMarquee();
  $('meta[name="theme-color"]').content = theme === 'dark' ? '#08080b' : '#f7f7f9';
}
function setPreference(key, value) {
  try { localStorage.setItem('ai4m-' + key, value); } catch {}
  if (key === 'lang') { lang = value; document.documentElement.lang = value === 'en' ? 'en' : 'zh-CN'; }
  if (key === 'theme') { theme = value; document.documentElement.dataset.theme = value; }
  if (actor) {
    applyShell();
    render(true);
  } else {
    renderLanding($('#login-form .form-feedback')?.textContent || '');
  }
  heroRedraw();
}

// ---------- Motion ----------
const motionOK=()=>!matchMedia('(prefers-reduced-motion: reduce)').matches;
const COUNTERS='.overview-strip strong, .kpi-value, .progress-value, .quota-line b, .member-progress b, .usage-summary b, .token-cell b, .log-amount, .activity-stats dd';
let enteredPage='', revealer;
// Count a number up from zero in place, keeping its suffix ("176.6k", "58,100"), then restore the exact text.
function countUp(el) {
  const node=[...el.childNodes].find(n=>n.nodeType===3&&n.textContent.trim());
  const match=node?.textContent.match(/^(\s*)(\d[\d,]*(?:\.\d+)?)([\s\S]*)$/);
  if(!match)return;
  const original=node.textContent, target=parseFloat(match[2].replace(/,/g,'')), places=(match[2].split('.')[1]||'').length;
  const format=v=>match[2].includes(',')?v.toLocaleString('en-US',{minimumFractionDigits:places,maximumFractionDigits:places}):v.toFixed(places);
  const start=performance.now(), duration=1200;
  const tick=now=>{
    if(!node.isConnected)return;
    const p=Math.min(1,(now-start)/duration);
    node.textContent=p<1?match[1]+format(target*(1-Math.pow(1-p,4)))+match[3]:original;
    if(p<1)requestAnimationFrame(tick);
  };
  requestAnimationFrame(tick);
}
function animateEntry() {
  const main=$('#main');
  $('.page-heading',main)?.classList.add('enter');
  const topbar=$('.topbar');topbar.classList.remove('scan');void topbar.offsetWidth;topbar.classList.add('scan');
  $$('.kpi',main).forEach((card,i)=>card.style.setProperty('--i',i));
  $$('.project-card, .activity-person',main).forEach((card,i)=>card.style.setProperty('--i',i % 3));
  $$('tbody tr, .log-record',main).forEach((row,i)=>row.style.setProperty('--r',Math.min(i,12)));
  revealer=new IntersectionObserver(entries=>entries.forEach(entry=>{
    if(!entry.isIntersecting)return;
    const el=entry.target;revealer.unobserve(el);el.classList.add('in');
    [el,...$$(COUNTERS,el)].filter(n=>n.matches(COUNTERS)).forEach(countUp);
  }),{rootMargin:'0px 0px -6% 0px'});
  const media='.overview-strip, .usage-summary, .presentation-card, .member-card, .logs-card, .activity, .board-chart';
  $$(`${media}, .section-heading, .kpi, .project-card, .activity-person, .insights, .quiet-note, .secondary-details, .presentation-note`,main).forEach(el=>{
    el.classList.add('rv');if(el.matches(media))el.classList.add('media');revealer.observe(el);
  });
}
function moveNavIndicator() {
  const link=$('nav a.active'), bar=$('.nav-indicator');
  if(!link||!bar)return;
  bar.style.height=link.offsetHeight+'px';bar.style.transform=`translateY(${link.offsetTop}px)`;
  if(!bar.classList.contains('ready'))requestAnimationFrame(()=>bar.classList.add('ready'));
}
addEventListener('resize',moveNavIndicator);
// Spotlight follows the pointer on every card; project cards also tilt slightly.
document.addEventListener('pointermove',event=>{
  const card=event.target.closest?.('.card');if(!card)return;
  const r=card.getBoundingClientRect(), x=event.clientX-r.left, y=event.clientY-r.top;
  card.style.setProperty('--mx',x+'px');card.style.setProperty('--my',y+'px');
  if(card.classList.contains('project-card')&&motionOK()){
    card.style.setProperty('--rx',((y/r.height-.5)*-4).toFixed(2)+'deg');
    card.style.setProperty('--ry',((x/r.width-.5)*5).toFixed(2)+'deg');
  }
},{passive:true});
function refresh(force = false) {
  if (!actor) return Promise.resolve();
  if (polling) return force ? polling.then(() => refresh(true)) : polling;
  const session = actor;
  polling = (async () => {
    try {
      const next = await api('/api/state');
      if (actor !== session) return;
      if (next.actor.username !== actor.username || next.actor.role !== actor.role) {
        clearWorkArea();
        displayIdentity(next.actor);
      }
      const nextSignature = JSON.stringify([next.projects, next.tasks.map(t => [t.id, detailRevision(t), t.tokens]),
        next.job, next.records, next.events[0]?.id, next.meeting_actions, next.resource_requests,
        next.quota_requests, next.experiments, next.usage_alerts, next.activity]);
      const changed = signature !== nextSignature, wasRunning = state?.job.running;
      state = next;
      syncKey = 'sync.ok';
      $('#sync-label').textContent = t(syncKey);
      $('#connection-dot').classList.remove('offline');
      // 轮询时保留正在编辑的表单。
      const fields = 'form:focus-within, form[data-dirty]';
      const dialog = $('#detail-dialog[open]');
      const editing = $(fields, $('#main')) || $('#usage-file')?.files.length;
      if (!currentPage || force || (changed && !editing && currentPage !== 'report')) {
        render(true);
        signature = nextSignature;
      }
      syncImportExperiments();
      const task = dialog && taskById(dialog.dataset.task);
      if (task && !$(fields, dialog) && dialog.dataset.revision !== detailRevision(task)) openDetail(task.id);
      if (wasRunning && !state.job.running) toast(state.job.error || t('run.done'), Boolean(state.job.error));
    } catch (error) {
      if (actor !== session) return;
      if (error.status === 401) showLogin();
      else {
        syncKey = 'sync.retry';
        $('#sync-label').textContent = t(syncKey);
        $('#connection-dot').classList.add('offline');
        if (!state) $('#main').innerHTML = `<div class="card empty">${t('sync.waiting')}</div>`;
      }
    } finally {
      polling = false;
    }
  })();
  return polling;
}
document.addEventListener('click',async event=>{
  const target=event.target.closest('button,a');if(!target)return;
  try {
    if(target.dataset.pref==='lang')setPreference('lang',lang==='zh'?'en':'zh');
    if(target.dataset.pref==='theme')setPreference('theme',theme==='dark'?'light':'dark');
    if (target.hasAttribute('data-logout')) {
      target.disabled = true;
      try {
        await api('/api/logout', {});
        showLogin();
      } finally {
        target.disabled = false;
      }
      return;
    }
    if(target.dataset.scroll)document.getElementById(target.dataset.scroll)?.scrollIntoView({behavior:motionOK()?'smooth':'auto',block:'start'});
    if(target.classList.contains('close-dialog')||target.classList.contains('close-dialog-button'))target.closest('dialog').close();
    if(target.dataset.project)openProject(target.dataset.project);
    if(target.dataset.assign)openAssignment(target.dataset.assign);
    if(target.dataset.assignProject){$('#project-dialog').close();openProject(target.dataset.assignProject,target.dataset.student);}
    if(target.dataset.detail) {
      await refresh();
      openDetail(target.dataset.detail);
    }
    if(target.dataset.source) {
      const source = document.getElementById('source-' + target.dataset.source);
      if (source) {
        $('#task-sources').open = source.open = true;
        source.scrollIntoView({block:'nearest'});
      }
    }
    if(target.dataset.taskHelp) {
      preferredTask = target.dataset.taskHelp;
      $('#detail-dialog').close();
    }
    if(target.dataset.retry) {
      target.disabled = true;
      try {
        await api('/api/run', {task_id:target.dataset.retry});
        $('#detail-dialog').close();
        toast(t('run.started'));
        await refresh(true);
      } finally { target.disabled = false; }
    }
    if(target.hasAttribute('data-run')){target.disabled=true;try{await api('/api/run',{});toast(t('run.started'));await refresh(true);}finally{target.disabled=false;}}
  }catch(e){toast(e.message,true);}
});

// ---------- Hero light ribbons ----------
// Flowing light ribbons drawn on a canvas outside #main, so 2-second data syncs never reset it.
// Full strength on the dashboard and dimmed by CSS elsewhere; pauses while the tab is hidden and
// draws one still frame when the user prefers reduced motion. Light theme uses deeper colours and
// normal blending ('lighter' would wash out on a light background).
let heroRedraw = () => {};
const heroStart = (() => {
  const canvas = $('#hero-canvas'), ctx = canvas?.getContext('2d');
  if (!ctx) return () => {};
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const LINES = 44, NODES = 12, PALETTE = {dark: ['#59dbee', '#a78bfa', '#fc73bf'], light: ['#0891b2', '#7c3aed', '#db2777']};
  let w = 0, h = 0, t = 0, last = 0, raf = 0;
  const resize = () => {
    const dpr = Math.min(2, devicePixelRatio || 1);
    w = canvas.clientWidth; h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  // u: 0..1 across the ribbon (left → right), k: 0..1 across the bundle of lines.
  const y = (u, k) => h * .46 + (k - .5) * h * .58 * (.16 + u * .9)
    + Math.sin(u * 5.4 + t * .55 + k * 2.2) * h * .1 * (.3 + u)
    + Math.sin(u * 12 - t * .8 + k * 4.6) * h * .02 * u;
  const draw = () => {
    const light = theme === 'light', colors = PALETTE[theme], gain = light ? .75 : 1;
    ctx.clearRect(0, 0, w, h);
    ctx.globalCompositeOperation = light ? 'source-over' : 'lighter';
    const x0 = -20, span = w + 40, grad = ctx.createLinearGradient(0, 0, w, 0);
    colors.forEach((c, i) => grad.addColorStop(i / 2, c));
    ctx.strokeStyle = grad; ctx.lineWidth = 1;
    for (let i = 0; i < LINES; i++) {
      const k = i / (LINES - 1);
      ctx.globalAlpha = (.06 + .3 * Math.sin(Math.PI * k) ** 2) * gain;
      ctx.beginPath();
      for (let x = x0; x <= w + 20; x += 9) { const u = (x - x0) / span; x === x0 ? ctx.moveTo(x, y(u, k)) : ctx.lineTo(x, y(u, k)); }
      ctx.stroke();
    }
    for (let j = 0; j < NODES; j++) {
      const k = (j + .5) / NODES, u = (j * .618 + t * (.025 + (j % 3) * .008)) % 1;
      const px = x0 + u * span, py = y(u, k), r = 14 + (j % 4) * 4, glow = ctx.createRadialGradient(px, py, 0, px, py, r);
      glow.addColorStop(0, light ? colors[j % 3] : '#ffffff'); glow.addColorStop(.12, colors[j % 3]); glow.addColorStop(1, 'transparent');
      ctx.globalAlpha = (.35 + .5 * Math.sin(Math.PI * u)) * gain;
      ctx.fillStyle = glow; ctx.fillRect(px - r, py - r, r * 2, r * 2);
    }
    ctx.globalAlpha = 1; ctx.globalCompositeOperation = 'source-over';
  };
  const frame = now => {
    raf = 0;
    if (!document.body.dataset.page || document.hidden) return;
    t += Math.min(50, now - (last || now)) / 1000; last = now;
    draw();
    if (!still.matches) raf = requestAnimationFrame(frame);
  };
  addEventListener('resize', () => { resize(); if (still.matches) draw(); });
  document.addEventListener('visibilitychange', () => heroStart());
  heroRedraw = () => { if (still.matches) draw(); };
  resize();
  return () => { if (!raf) { last = 0; raf = requestAnimationFrame(frame); } };
})();
window.addEventListener('hashchange',()=>{render();window.scrollTo(0,0);});
document.addEventListener('input', event => {
  const form = event.target.closest('form[data-operation]');
  if (form) form.dataset.dirty = '';
});
if (location.protocol === 'file:') {
  location.replace('http://127.0.0.1:8765/' + location.hash);
} else {
  api('/api/session').then(result => result.actor ? activateSession(result.actor) : showLogin())
    .catch(error => showLogin(error.message));
  setInterval(() => refresh(), 2000);
}
