'use strict';
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon = name => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
const fmt = value => new Intl.NumberFormat('zh-CN').format(value || 0);
const compact = value => value >= 1000000 ? `${+(value / 1000000).toFixed(2)}M` : value >= 1000 ? `${+(value / 1000).toFixed(1)}k` : String(value);
const stamp = value => value ? new Date(value).toLocaleString('zh-CN', {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}) : '尚未分析';
const labels = {dashboard:'项目总览',members:'学生与额度',usage:'调用记录',report:'组会简报'};
const statuses = {active:'进行中',complete:'已完成',blocked:'有阻塞',review:'待复核',overdue:'需跟进',pending:'等待记录'};
const status = key => `<span class="status ${esc(key)}">${esc(statuses[key] || key)}</span>`;
const avatar = (task, index = 0) => `<span class="avatar c${index % 6}" title="${esc(task.student)}">${esc(task.student.slice(-2))}</span>`;
const meter = (used, budget) => `<div class="meter ${used > budget ? 'over' : ''}"><span style="width:${Math.min(100, used / Math.max(1, budget) * 100)}%"></span></div>`;
let state, currentPage = '', signature = '', polling = false, toastTimer, usageFilter = 'all';

async function api(url, data) {
  const response = await fetch(url, data === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || '请求失败，请重试');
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
function heading(title, subtitle, actions = '', eyebrow = 'TOKEN WORKSPACE') {
  return `<div class="page-heading"><div><span class="eyebrow">${eyebrow}</span><h1><span class="line">${title}</span></h1><p>${subtitle}</p></div><div class="heading-actions">${actions}</div></div>`;
}
function runButton() {
  return `<button class="button" data-run ${state.job.running ? 'disabled' : ''}>${icon('spark')}${state.job.running ? '正在分析…' : '更新洞察'}</button>`;
}
function modeTag() {
  return state.engine === 'llm' && state.model_configured ? '大模型分析' : state.engine === 'llm' ? '模型配置待完成' : '离线规则演示';
}
function projectCard(p, index) {
  const members = membersOf(p), passed = members.reduce((s,t) => s + acceptedOf(t).length, 0);
  const issues = openIssues().filter(i => members.some(t => t.id === i.task_id));
  return `<article class="project-card card"><div class="project-top"><span class="project-symbol tone-${index % 3}">${icon(['doc','spark','grid'][index % 3])}</span><button class="icon-button" data-project="${esc(p.id)}" aria-label="管理${esc(p.name)}">${icon('users')}</button></div><h3>${esc(p.name)}</h3><p class="project-description">${esc(p.description)}</p><div class="quota-heading"><span>Token 使用量</span><span class="quota-ratio ${p.used > p.budget ? 'warning' : ''}">${p.budget ? Math.round(p.used / p.budget * 100) : p.used ? '超额' : '0'}${p.budget || !p.used ? '%' : ''}</span></div><div class="quota-value">${compact(p.used)} <small>/ ${compact(p.budget)}</small></div>${meter(p.used,p.budget)}<div class="quota-foot"><span>${p.used > p.budget ? `超出 ${compact(p.used-p.budget)}` : `剩余 ${compact(p.remaining)}`} Token</span><span>${members.length} 位学生</span></div><div class="project-bottom"><div class="avatar-stack">${members.slice(0,4).map(t => avatar(t,state.tasks.indexOf(t))).join('') || '<span class="muted">等待分配学生</span>'}</div><span class="project-state ${issues.length ? 'attention' : ''}"><i class="dot"></i>${issues.length ? '有待跟进事项' : '运行平稳'}</span></div><details class="project-details" data-collapse="project-${esc(p.id)}"><summary>成员与采纳详情 <span>${passed} 项采纳 ${icon('arrow')}</span></summary><div class="fold-content">${members.map(t => `<div class="mini-member"><div>${avatar(t,state.tasks.indexOf(t))}<span><b>${esc(t.student)}</b><small>${acceptedOf(t).length} / ${t.criteria.length} 项采纳 · ${t.assessment?.progress || 0}% 依据覆盖</small></span></div><button class="text-button" data-detail="${t.id}">查看依据 ↗</button></div>`).join('') || '<p class="muted">在项目管理中分配学生即可开始。</p>'}<button class="button small" data-project="${esc(p.id)}">管理学生与额度</button></div></details></article>`;
}
function renderDashboard() {
  const budget = state.projects.reduce((s,p) => s+p.budget,0), used = state.usage_totals.tokens;
  const allocated = state.projects.reduce((s,p) => s+p.allocated,0);
  $('#main').innerHTML = heading('把 Token，变成<em>研究进展</em>。','分配项目资源，自动读取成员调用，让有价值的信息自然浮现。',`<a class="button" href="#report">${icon('doc')}组会简报</a><button class="button primary" data-project="new">＋ 新建项目</button>`,'A LITTLE FOCUS. MORE PROGRESS.') +
    `<section class="overview-strip" aria-label="资源概览"><div><span>项目总额度</span><strong>${compact(budget)}<small>Token</small></strong><p>${state.projects.length} 个研究项目 · ${state.allocations.length} 位已分配学生</p></div><div><span>已使用 Token</span><strong>${compact(used)}<small>/ ${budget ? (used/budget*100).toFixed(1) : '0'}%</small></strong><p>${state.usage_totals.requests} 条用量记录 · ${state.usage_totals.with_content} 条含正文</p></div><div><span>待分配给学生</span><strong>${compact(Math.max(0,budget-allocated))}<small>Token</small></strong><p>已分配 ${compact(allocated)} · <a href="#members">调整额度 ↗</a></p></div><div class="overview-art" aria-hidden="true"><span>↗</span><small>IDEAS INTO<br>PROGRESS.</small></div></section>
    <div class="section-heading"><h2>进行中的项目 <span>${state.projects.length.toString().padStart(2,'0')}</span></h2><span class="muted">资源有边界，探索有空间。</span></div><section class="project-grid" aria-label="项目列表">${state.projects.map(projectCard).join('')}</section>
    <section class="insights card"><div class="section-heading"><div><span class="eyebrow">FROM CONVERSATIONS TO INSIGHTS</span><h2>${icon('spark')} 研究洞察</h2></div><div class="heading-actions"><span class="mode-tag">${modeTag()}</span>${runButton()}</div></div><div class="insight-flow"><span>成员使用模型</span><b>→</b><span>读取输入 / 输出</span><b>→</b><span>提取项目进展</span><b>→</b><span>生成组会简报</span></div><p class="insight-note">${state.job.running ? esc(state.job.message) : '含正文的调用记录接入后自动分析，学生无需另行提交证据。'}${state.engine === 'offline' ? ' 当前使用离线规则，可接入大模型进行语义分析。' : ''}</p><details data-collapse="insights"><summary>展开采纳统计与待跟进信息<span>${openIssues().length} 项待跟进 ${icon('arrow')}</span></summary><div class="fold-content"><div class="insight-grid">${state.tasks.map(t=>`<div class="insight-item"><div>${avatar(t,state.tasks.indexOf(t))}<b>${esc(t.student)}</b>${status(t.assessment?.status || 'pending')}</div><p>${esc(t.title)}</p><button class="text-button" data-detail="${t.id}">${acceptedOf(t).length} / ${t.criteria.length} 项采纳 · 查看原文 ↗</button></div>`).join('')}</div><div class="issue-list">${openIssues().map(i=>`<div><span>${esc(i.student)} · ${esc(i.title)}</span><p>${esc(i.action)}</p></div>`).join('') || '<p class="muted">当前没有待跟进事项。</p>'}</div></div></details></section>`;
}
function renderMembers() {
  $('#main').innerHTML = heading('合适的资源，交给<em>合适的人</em>。','按项目分配学生与 Token 额度，集中查看使用情况。', '<button class="button primary" data-project="new">＋ 新建项目</button>', 'PEOPLE & ALLOCATION') +
    `<div class="card member-card"><div class="card-heading"><h2>学生与额度 <span class="muted">${state.tasks.length} 人</span></h2><span class="muted">当前额度周期 · 累计记录</span></div><div class="table-scroll"><table><thead><tr><th>学生</th><th>所属项目</th><th>已用 / 分配 Token</th><th>分配状态</th><th>管理</th></tr></thead><tbody>${state.tasks.map(t=>{const a=state.allocations.find(a=>a.task_id===t.id), p=a&&projectById(a.project_id);return `<tr><td><div class="person">${avatar(t,state.tasks.indexOf(t))}<span><b>${esc(t.student)}</b><small>${esc(t.role)}</small></span></div></td><td>${p?esc(p.name):'<span class="muted">未分配</span>'}</td><td class="token-cell"><b>${fmt(a?.used ?? t.tokens)}</b><small> / ${a?fmt(a.quota):'—'}</small>${a?meter(a.used,a.quota):''}</td><td><span class="status ${!a?'pending':a.used>a.quota?'review':'complete'}">${!a?'待分配':a.used>a.quota?'已超额':'额度正常'}</span></td><td>${p?`<button class="text-button" data-project="${esc(p.id)}">调整分配 ↗</button>`:`<button class="text-button" data-assign="${t.id}">分配项目 ↗</button>`}</td></tr>`;}).join('')}</tbody></table></div></div><div class="quiet-note">${icon('doc')}额度用于项目预算与超额提醒；当前未连接上游网关的强制限额。历史用量保留在调用发生时的项目。</div><details class="card secondary-details" data-collapse="allocation-details"><summary>项目额度明细与账号映射<span>${icon('arrow')}</span></summary><div class="fold-content"><div class="allocation-list">${state.projects.map(p=>`<div><b>${esc(p.name)}</b><span>总额度 ${fmt(p.budget)} · 已分配 ${fmt(p.allocated)}</span><button class="text-button" data-project="${esc(p.id)}">管理 ↗</button></div>`).join('')}</div><p class="muted">调用账号：${state.tasks.map(t=>`${esc(t.student)} / ${esc(t.username)}`).join('，')}</p></div></details>`;
}
function openProject(id, selectedStudent = '') {
  const p = projectById(id) || {id:'',name:'',description:'',budget:200000,members:[]};
  $('#project-content').innerHTML = `<button class="close-dialog" aria-label="关闭">×</button><span class="eyebrow">PROJECT RESOURCES</span><h2>${p.id?'管理项目与额度':'新建研究项目'}</h2><p class="muted">为项目设置资源池，再将额度分配给学生。</p><form id="project-form" data-id="${esc(p.id)}"><div class="form-grid"><label class="field"><span>项目名称</span><input name="name" maxlength="80" required value="${esc(p.name)}" placeholder="例如：校园智能助手"></label><label class="field"><span>项目 Token 总额度</span><input name="budget" type="number" min="0" max="1000000000000" step="1" required value="${p.budget}"></label></div><label class="field"><span>项目简介</span><input name="description" maxlength="300" value="${esc(p.description)}" placeholder="简述项目的研究方向"></label><div class="allocation-header"><h3>分配学生</h3><small>勾选加入项目，设置个人额度</small></div><div class="allocation-editor">${state.tasks.map(t=>{const a=state.allocations.find(a=>a.task_id===t.id), assignedElsewhere=a&&a.project_id!==p.id, checked=p.members.some(m=>m.task_id===t.id)||t.id===selectedStudent;return `<div class="allocation-row ${assignedElsewhere?'unavailable':''}"><label><input type="checkbox" name="member" value="${t.id}" ${checked?'checked':''} ${assignedElsewhere?'disabled':''}>${avatar(t,state.tasks.indexOf(t))}<span>${esc(t.student)}<small>${assignedElsewhere?esc(projectById(a.project_id)?.name):esc(t.role)}</small></span></label><input aria-label="${esc(t.student)}的 Token 额度" data-quota="${t.id}" type="number" min="0" max="1000000000000" step="1" value="${a?.quota ?? 50000}" ${!checked||assignedElsewhere?'disabled':''}></div>`;}).join('')}</div><div class="allocation-total" id="allocation-total" aria-live="polite"></div><p class="muted">跨项目调整时，先在原项目取消分配。历史调用仍归属原项目。</p><div class="form-actions"><button type="button" class="button close-dialog-button">取消</button><button type="submit" class="button primary">保存分配</button></div></form>`;
  const form=$('#project-form');
  const updateTotal=()=>{let sum=0;$$('[name="member"]',form).forEach(c=>{const input=$(`[data-quota="${c.value}"]`,form);input.disabled=!c.checked||c.disabled;if(c.checked&&!c.disabled)sum+=Number(input.value);});const budget=Number(form.elements.budget.value);$('#allocation-total').textContent=`已分配 ${fmt(sum)} / ${fmt(budget)} Token${sum>budget?' · 超出项目额度':''}`;$('#allocation-total').classList.toggle('warning',sum>budget);};
  form.addEventListener('input',updateTotal);updateTotal();
  form.addEventListener('submit',async event=>{
    event.preventDefault();const button=$('button[type="submit"]',form);button.disabled=true;
    try {
      const members=$$('[name="member"]:checked',form).filter(c=>!c.disabled).map(c=>({task_id:c.value,quota:Number($(`[data-quota="${c.value}"]`,form).value)}));
      await api('/api/projects',{id:form.dataset.id||undefined,name:form.elements.name.value,description:form.elements.description.value,budget:Number(form.elements.budget.value),members});
      $('#project-dialog').close();toast('项目与学生额度已保存');await refresh(true);
    }catch(e){let error=$('.form-error',form);if(!error){error=document.createElement('p');error.className='form-error notice';error.setAttribute('role','alert');form.append(error);}error.textContent=e.message;}finally{button.disabled=false;}
  });
  $('#project-dialog').showModal();
}
function openAssignment(taskId) {
  $('#project-content').innerHTML=`<button class="close-dialog" aria-label="关闭">×</button><span class="eyebrow">ASSIGN PROJECT</span><h2>为${esc(taskById(taskId).student)}分配项目</h2><div class="assignment-options">${state.projects.map(p=>`<button class="button" data-assign-project="${esc(p.id)}" data-student="${taskId}">${esc(p.name)} →</button>`).join('')}<button class="button primary" data-assign-project="new" data-student="${taskId}">＋ 新建项目</button></div>`;
  $('#project-dialog').showModal();
}
function renderUsage() {
  const records=state.records.filter(r=>usageFilter==='all'||r.project_id===usageFilter);
  $('#main').innerHTML=heading('日常的每一次调用，都是<em>信息来源</em>。','自动归集模型输入、输出与 Token 用量，为项目进展提供可追溯的依据。',`<button class="button" id="sample-call" ${state.job.running?'disabled':''}>${icon('pulse')}回放示例调用</button>${runButton()}`,'USAGE & CONVERSATIONS')+
    `<section class="usage-summary"><div>${icon('pulse')}<span><b>${fmt(state.usage_totals.requests)}</b> 条用量记录</span></div><div>${icon('doc')}<span><b>${fmt(state.usage_totals.with_content)}</b> 条含输入输出正文</span></div><div><i class="dot"></i><span>${modeTag()} · ${state.job.running?'分析中':'新正文自动分析'}</span></div></section><div class="card logs-card"><div class="card-heading"><h2>调用明细</h2><label class="filter-label">项目<select id="usage-filter"><option value="all">全部项目</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${usageFilter===p.id?'selected':''}>${esc(p.name)}</option>`).join('')}</select></label></div><div class="log-list">${records.map(r=>`<details class="log-record" data-collapse="log-${esc(r.id)}"><summary><span class="log-person">${esc(r.student)}<small>${esc(projectById(r.project_id)?.name || '历史记录')} · ${esc(r.model)}</small></span><span class="log-amount">${fmt(r.tokens)}<small>Token</small></span><span class="log-status">${r.input_text||r.output_text?'含对话正文':'仅用量'}</span><span class="log-time">${stamp(r.created_at)}</span><span class="fold-arrow">${icon('arrow')}</span></summary><div class="fold-content"><div class="record-meta"><span>来源：${esc(r.source)}</span><span>请求：${esc(r.request_id || r.id)}</span><span>输入 ${r.prompt_tokens===null?'未记录':fmt(r.prompt_tokens)} / 输出 ${r.completion_tokens===null?'未记录':fmt(r.completion_tokens)} Token</span></div>${r.input_text||r.output_text?`<div class="transcript-grid"><section><span class="eyebrow">INPUT / 成员输入</span><pre>${esc(r.input_text || '未记录输入正文')}</pre></section><section><span class="eyebrow">OUTPUT / 模型输出</span><pre>${esc(r.output_text || '未记录输出正文')}</pre></section></div><button class="text-button" data-detail="${esc(r.task_id)}">查看该成员的分析依据 ↗</button>`:'<p class="muted">此记录只包含用量，不包含对话正文，不用于推断研究进展。</p>'}</div></details>`).join('')||'<div class="empty">该项目还没有调用记录。</div>'}</div><div class="card-foot">展示最近 100 条中的匹配记录 · 输入输出默认折叠</div></div><details class="card secondary-details" data-collapse="ingest"><summary>日志接入与导入<span>管理员设置 ${icon('arrow')}</span></summary><div class="fold-content import-grid"><div><h3>由网关自动传入调用记录</h3><p class="muted">向 <code>POST /api/usage/ingest</code> 发送成员的调用日志。系统按 request_id 去重，并从输入输出正文自动提取依据。</p><p class="muted">当前提供接收接口及文件导入，尚未连接真实网关。New API 的用量日志通常不包含正文，需由调用端一并传入 input / output 或 messages / choices。</p><details><summary>查看接入格式</summary><pre class="code-example">${esc(JSON.stringify({namespace:'lab-gateway',records:[{type:2,request_id:'unique-request-id',username:'chenyinuo',model_name:'your-model',prompt_tokens:1200,completion_tokens:800,input:'成员输入原文',output:'模型输出原文'}]},null,2))}</pre></details></div><form id="import-form"><label class="field"><span>平台标识</span><input id="usage-namespace" required maxlength="80" value="new-api-lab"></label><label class="field"><span>JSON 日志文件</span><input id="usage-file" type="file" accept=".json,application/json" required></label><button type="submit" class="button primary" id="import-usage">导入并自动分析</button><p class="muted">最多 1 MB / 1000 条。非消耗日志自动忽略。</p></form></div></details><details class="card secondary-details" data-collapse="events"><summary>分析运行记录<span>最近 ${state.events.length} 条 ${icon('arrow')}</span></summary><div class="fold-content event-list">${state.events.map(e=>`<div><small>${stamp(e.created_at)} · ${esc(e.student || '工作空间')}</small><p>${esc(e.message)}</p></div>`).join('')}</div></details>`;
  $('#usage-filter').addEventListener('change',e=>{usageFilter=e.target.value;renderUsage();});
  $('#import-form').addEventListener('submit',async event=>{
    event.preventDefault();const button=$('#import-usage');button.disabled=true;
    try {const file=$('#usage-file').files[0];if(file.size>1024*1024)throw new Error('日志文件最大 1 MB');const value=JSON.parse(await file.text());const result=await api('/api/usage/import',{namespace:$('#usage-namespace').value,records:Array.isArray(value)?value:value.records||value.data?.items});toast(`接收 ${result.accepted} 条，去重 ${result.duplicates} 条；${result.extracted} 条正文进入分析`);await refresh(true);}catch(e){toast(e.message,true);}finally{button.disabled=false;}
  });
  $('#sample-call').addEventListener('click',async event=>{
    const button=event.currentTarget;button.disabled=true;
    try {const sample=await api('/sample-calls.json');const result=await api('/api/usage/ingest',sample);toast(result.duplicates?'示例已回放，无需重复计入':'示例调用已接入，正在自动读取输入输出');await refresh(true);}catch(e){toast(e.message,true);}finally{button.disabled=false;}
  });
}
function renderReport() {
  $('#main').innerHTML=heading('让组会，从<em>有价值的讨论</em>开始。','汇总项目额度、成员进展与待协调事项，生成可直接放映的 HTML 简报。',`<button class="button" id="refresh-report">${icon('pulse')}重新生成</button><a class="button primary" href="/api/report/slides?download=1">${icon('upload')}下载 HTML</a>`,'MEETING / PRESENTATION')+`<section class="presentation-card"><div class="presentation-toolbar"><span><i class="dot"></i>组会简报 · HTML 演示文稿</span><a class="text-button" href="/api/report/slides" target="_blank" rel="noopener">新窗口放映 ↗</a></div><iframe id="report-frame" title="组会简报演示文稿" src="/api/report/slides" allow="fullscreen"></iframe></section><p class="presentation-note">点击演示文稿后，使用 ← → 翻页。下载的 HTML 可离线放映，采纳依据可在每页展开查看。</p>`;
  $('#refresh-report').addEventListener('click',()=>{$('#report-frame').src='/api/report/slides?t='+Date.now();toast('已按当前记录重新生成简报');});
}
function openDetail(id) {
  const t=taskById(id);if(!t)return;const a=t.assessment;
  $('#detail-content').innerHTML=`<div class="detail-head"><button class="close-dialog" aria-label="关闭">×</button><span class="eyebrow">INSIGHT / TRACEABILITY</span><h2>${esc(t.title)}</h2><p class="muted">${esc(t.student)} · ${esc(t.role)} · ${a?.engine==='llm'?'大模型分析':'离线规则演示'}</p><div class="detail-stats"><div><strong>${acceptedOf(t).length}<small> / ${t.criteria.length}</small></strong><span>采纳项</span></div><div><strong>${a?.progress || 0}<small>%</small></strong><span>依据覆盖率</span></div><div><strong>${t.evidence.length}</strong><span>来源记录（含历史）</span></div></div></div><div class="detail-body"><p class="muted">采纳表示当前验收项有原文支持。模型建议不等于已完成实验。</p>${a?.fallback?`<div class="notice">${esc(a.fallback)}，候选结果需复核。</div>`:''}${(a?.criteria||[]).map(c=>`<details class="criterion"><summary><span>${esc(c.title)}<small>权重 ${c.weight}%</small></span><span class="status ${c.status==='pass'?'complete':c.status==='conflict'?'review':'pending'}">${{pass:'已采纳',missing:'等待依据',conflict:'待复核'}[c.status]}</span></summary><div class="fold-content"><p>${esc(c.reason)}</p>${c.quote?`<blockquote>${esc(c.quote)}</blockquote><p class="citation">引用 ${esc(c.evidence_id)} · ${c.human_review?'导师复核':`判断强度 ${Math.round(c.confidence*100)}%`}</p>`:'<p class="muted">尚未从记录中找到对应依据。</p>'}<details class="review-details"><summary>导师复核 / 更正</summary><form class="review-form" data-task="${t.id}" data-criterion="${esc(c.id)}"><label class="field"><span>复核决定</span><select name="decision"><option value="accept">采纳该项</option><option value="reject">不采纳该项</option></select></label><label class="field"><span>自动提取或历史依据</span><select name="evidence_id"><option value="">选择依据（采纳时必选）</option>${t.evidence.map(e=>`<option value="${esc(e.id)}">${esc(e.title)}</option>`).join('')}</select></label><label class="field"><span>复核理由</span><input name="reason" minlength="8" maxlength="500" required></label><button class="button small" type="submit">保存复核</button></form></details></div></details>`).join('')}<details class="source-details"><summary>展开完整来源记录<span>${t.evidence.length} 条 ${icon('arrow')}</span></summary><div class="fold-content">${t.evidence.map(e=>`<details class="evidence-card"><summary>${esc(e.title)}</summary><div class="fold-content"><p class="citation">${esc(e.source)} · ${stamp(e.created_at)} · ${esc(e.id)}</p><pre>${esc(e.content)}</pre></div></details>`).join('')||'<p class="muted">等待含输入输出正文的调用记录。</p>'}</div></details><p class="citation">${stamp(t.assessed_at)} · ${esc(t.run_id)}<br>调用原文可追溯，不代表已经独立验证研究结果。</p></div>`;
  $$('.review-form').forEach(form=>form.addEventListener('submit',async event=>{
    event.preventDefault();const button=$('button',form);button.disabled=true;
    try{await api('/api/review',{...Object.fromEntries(new FormData(form)),task_id:form.dataset.task,criterion_id:form.dataset.criterion});$('#detail-dialog').close();toast('复核已保存，正在更新分析');await refresh(true);}catch(e){toast(e.message,true);}finally{button.disabled=false;}
  }));
  if(!$('#detail-dialog').open)$('#detail-dialog').showModal();
  if(motionOK())$$('#detail-dialog .detail-stats strong').forEach(countUp);
}
function render(preserve = false) {
  const page=labels[location.hash.slice(1)]?location.hash.slice(1):'dashboard';
  const openKeys=preserve&&page===currentPage ? $$('details[open][data-collapse]').map(d=>d.dataset.collapse) : [];
  currentPage=page;
  $$('nav a[data-page]').forEach(a=>{a.classList.toggle('active',a.dataset.page===page);a.setAttribute('aria-current',a.dataset.page===page?'page':'false');});
  $('#breadcrumb-page').textContent=labels[page];
  moveNavIndicator();
  if(!state)return;
  // Entry animations play only when the user arrives on a page, never on background data re-renders.
  const entering=page!==enteredPage;enteredPage=page;
  document.body.dataset.page=page;heroStart();
  revealer?.disconnect();
  ({dashboard:renderDashboard,members:renderMembers,usage:renderUsage,report:renderReport})[page]();
  $$('details[data-collapse]').forEach(d=>{if(openKeys.includes(d.dataset.collapse))d.open=true;});
  if(entering&&motionOK())animateEntry();
}
// ---------- Motion ----------
const motionOK=()=>!matchMedia('(prefers-reduced-motion: reduce)').matches;
const COUNTERS='.overview-strip strong, .quota-value, .usage-summary b, .token-cell b, .log-amount';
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
  $$('.project-card',main).forEach((card,i)=>card.style.setProperty('--i',i));
  $$('tbody tr, .log-record',main).forEach((row,i)=>row.style.setProperty('--r',Math.min(i,12)));
  revealer=new IntersectionObserver(entries=>entries.forEach(entry=>{
    if(!entry.isIntersecting)return;
    const el=entry.target;revealer.unobserve(el);el.classList.add('in');
    [el,...$$(COUNTERS,el)].filter(n=>n.matches(COUNTERS)).forEach(countUp);
  }),{rootMargin:'0px 0px -6% 0px'});
  const media='.overview-strip, .usage-summary, .presentation-card, .member-card, .logs-card';
  $$(`${media}, .section-heading, .project-card, .insights, .quiet-note, .secondary-details, .presentation-note`,main).forEach(el=>{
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
async function refresh(force = false) {
  if(polling)return;polling=true;
  try {
    const next=await api('/api/state');
    const nextSignature=JSON.stringify([next.projects,next.tasks.map(t=>[t.id,t.run_id,t.tokens]),next.job,next.records,next.events[0]?.id]);
    const changed=signature!==nextSignature, wasRunning=state?.job.running;
    state=next;
    $('#sync-label').textContent='已同步';$('#connection-dot').classList.remove('offline');
    // Do not destroy in-progress form edits or reset the presentation on background refresh.
    const editing=$('form input:focus, form select:focus')||$('#usage-file')?.files.length;
    if(!currentPage||force||(changed&&!editing&&currentPage!=='report')){render(true);signature=nextSignature;}
    if(wasRunning&&!state.job.running){toast(state.job.error||'调用内容分析完成，项目洞察已更新',Boolean(state.job.error));}
  }catch(e){$('#sync-label').textContent='连接重试中';$('#connection-dot').classList.add('offline');if(!state)$('#main').innerHTML='<div class="card empty">正在连接本地工作空间，请确认服务已启动。页面会自动重试。</div>';}finally{polling=false;}
}
document.addEventListener('click',async event=>{
  const target=event.target.closest('button,a');if(!target)return;
  try {
    if(target.classList.contains('close-dialog')||target.classList.contains('close-dialog-button'))target.closest('dialog').close();
    if(target.dataset.project)openProject(target.dataset.project);
    if(target.dataset.assign)openAssignment(target.dataset.assign);
    if(target.dataset.assignProject){$('#project-dialog').close();openProject(target.dataset.assignProject,target.dataset.student);}
    if(target.dataset.detail)openDetail(target.dataset.detail);
    if(target.hasAttribute('data-run')){target.disabled=true;try{await api('/api/run',{});toast('正在读取记录并更新洞察');await refresh(true);}finally{target.disabled=false;}}
  }catch(e){toast(e.message,true);}
});
// Dashboard hero: flowing light ribbons drawn on a canvas outside #main, so 2-second data syncs never reset it.
// Full strength on the dashboard and dimmed by CSS elsewhere; pauses while the tab is hidden and
// draws one still frame when the user prefers reduced motion.
const heroStart = (() => {
  const canvas = $('#hero-canvas'), ctx = canvas?.getContext('2d');
  if (!ctx) return () => {};
  const still = matchMedia('(prefers-reduced-motion: reduce)');
  const LINES = 44, NODES = 12, colors = ['#59dbee', '#a78bfa', '#fc73bf'];
  let w = 0, h = 0, t = 0, last = 0, raf = 0;
  const resize = () => {
    const dpr = Math.min(2, devicePixelRatio || 1);
    w = canvas.clientWidth; h = canvas.clientHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  };
  // u: 0..1 across the ribbon (left → right), k: 0..1 across the bundle of lines.
  const y = (u, k) => h * .44 + (k - .5) * h * .62 * (.12 + u * .95)
    + Math.sin(u * 5.4 + t * .55 + k * 2.2) * h * .1 * u
    + Math.sin(u * 12 - t * .8 + k * 4.6) * h * .022 * u;
  const draw = () => {
    ctx.clearRect(0, 0, w, h);
    ctx.globalCompositeOperation = 'lighter';
    const x0 = w * .18, span = w - x0 + 20, grad = ctx.createLinearGradient(x0, 0, w, 0);
    colors.forEach((c, i) => grad.addColorStop(i / 2, c));
    ctx.strokeStyle = grad; ctx.lineWidth = 1;
    for (let i = 0; i < LINES; i++) {
      const k = i / (LINES - 1);
      ctx.globalAlpha = .06 + .3 * Math.sin(Math.PI * k) ** 2;
      ctx.beginPath();
      for (let x = x0; x <= w + 20; x += 9) { const u = (x - x0) / span; x === x0 ? ctx.moveTo(x, y(u, k)) : ctx.lineTo(x, y(u, k)); }
      ctx.stroke();
    }
    for (let j = 0; j < NODES; j++) {
      const k = (j + .5) / NODES, u = (j * .618 + t * (.025 + (j % 3) * .008)) % 1;
      const px = x0 + u * span, py = y(u, k), r = 14 + (j % 4) * 4, glow = ctx.createRadialGradient(px, py, 0, px, py, r);
      glow.addColorStop(0, '#ffffff'); glow.addColorStop(.12, colors[j % 3]); glow.addColorStop(1, 'transparent');
      ctx.globalAlpha = .35 + .5 * Math.sin(Math.PI * u);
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
  resize();
  return () => { if (!raf) { last = 0; raf = requestAnimationFrame(frame); } };
})();
window.addEventListener('hashchange',()=>{render();window.scrollTo(0,0);});
$('#today').textContent=new Date().toLocaleDateString('zh-CN',{month:'long',day:'numeric'});
refresh();setInterval(()=>refresh(),2000);
