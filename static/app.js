'use strict';
const $ = (s, root = document) => root.querySelector(s);
const $$ = (s, root = document) => [...root.querySelectorAll(s)];
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const icon = name => `<svg aria-hidden="true"><use href="#i-${name}"/></svg>`;
const fmt = value => new Intl.NumberFormat('zh-CN').format(value || 0);
const compact = value => value >= 1000000 ? `${+(value / 1000000).toFixed(2)}M` : value >= 1000 ? `${+(value / 1000).toFixed(1)}k` : String(value);
const stamp = value => value ? new Date(value).toLocaleString('zh-CN', {month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hour12:false}) : '尚未分析';
const labels = {dashboard:'项目总览',members:'学生管理',sessions:'会话与归因',usage:'调用记录',actions:'待办与申请',report:'组会简报',upstream:'上游接入',chat:'项目问答',operations:'审批与应急'};
const statuses = {active:'进行中',complete:'已完成',blocked:'有阻塞',review:'待核验',overdue:'需跟进',pending:'等待记录'};
const status = key => `<span class="status ${esc(key)}">${esc(statuses[key] || key)}</span>`;
const avatar = (task, index = 0) => `<span class="avatar c${index % 6}" title="${esc(task.student)}">${esc(task.student.slice(-2))}</span>`;
const meter = (used, budget) => `<div class="meter ${used > budget ? 'over' : ''}"><span style="width:${Math.min(100, used / Math.max(1, budget) * 100)}%"></span></div>`;
let state, actor, currentPage = '', signature = '', polling = false, toastTimer, usageFilter = 'all';

async function api(url, data) {
  const response = await fetch(url, data === undefined ? {} : {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  const result = await response.json();
  if (response.status === 401 && result.code === 'authentication_required') location.replace('/login');
  if (!response.ok) {
    const error = new Error(result.error || '请求失败，请重试');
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
const membersOf = project => project.members.map(m => ({...taskById(m.task_id),...m,id:m.task_id})).filter(t=>t.student);
const acceptedOf = task => (task.assessment?.criteria || []).filter(c => c.status === 'pass');
const openIssues = () => state.issues.filter(i => i.status === 'open');
function heading(title, subtitle, actions = '', eyebrow = 'TOKEN WORKSPACE') {
  return `<div class="page-heading"><div><span class="eyebrow">${eyebrow}</span><h1><span class="line">${title}</span></h1><p>${subtitle}</p></div><div class="heading-actions">${actions}</div></div>`;
}
function runButton() {
  return `<button class="button" data-run ${state.job.running ? 'disabled' : ''}>${icon('spark')}${state.job.running ? '正在分析…' : '更新洞察'}</button>`;
}
function modeTag() {
  if(state.simulation?.enabled)return '连续模拟 · 本地验收';
  return state.engine === 'llm' && state.model_configured ? '大模型分析' : state.engine === 'llm' ? '模型配置待完成' : '离线规则演示';
}
function projectCard(p, index) {
  const members = membersOf(p), passed = members.reduce((s,t) => s + acceptedOf(t).length, 0);
  const issues = openIssues().filter(i => members.some(t => t.id === i.task_id));
  return `<article class="project-card card"><div class="project-top"><span class="project-symbol tone-${index % 3}">${icon(['doc','spark','grid'][index % 3])}</span><button class="icon-button" data-project="${esc(p.id)}" aria-label="管理${esc(p.name)}">${icon('users')}</button></div><h3>${esc(p.name)}</h3><p class="project-description">${esc(p.description)}</p>${simulationProject(p)}<div class="quota-heading"><span>Token 使用量</span><span class="quota-ratio ${p.used > p.budget ? 'warning' : ''}">${p.budget ? Math.round(p.used / p.budget * 100) : p.used ? '超额' : '0'}${p.budget || !p.used ? '%' : ''}</span></div><div class="quota-value">${compact(p.used)} <small>/ ${compact(p.budget)}</small></div>${meter(p.used,p.budget)}<div class="quota-foot"><span>${p.used > p.budget ? `超出 ${compact(p.used-p.budget)}` : `剩余 ${compact(p.remaining)}`} Token</span><span>${members.length} 位学生</span></div><div class="project-bottom"><div class="avatar-stack">${members.slice(0,4).map(t => avatar(t,state.tasks.indexOf(t))).join('') || '<span class="muted">等待分配学生</span>'}</div><span class="project-state ${issues.length ? 'attention' : ''}"><i class="dot"></i>${issues.length ? '有待跟进事项' : '运行平稳'}</span></div><div class="project-chat-links"><a class="button small" href="#chat/${encodeURIComponent(p.id)}/progress">${icon('spark')}进度问答</a><a class="text-button" href="#chat/${encodeURIComponent(p.id)}/discussion">项目问答 ↗</a></div><details class="project-details" data-collapse="project-${esc(p.id)}"><summary>成员与采纳详情 <span>${passed} 项已核验 ${icon('arrow')}</span></summary><div class="fold-content">${members.map(t => `<div class="mini-member"><div>${avatar(t,state.tasks.indexOf(t))}<span><b>${esc(t.student)}</b><small>${acceptedOf(t).length} / ${t.criteria.length} 项已核验 · ${t.assessment?.progress || 0}% 确认进度</small></span></div><button class="text-button" data-detail="${t.id}" data-detail-project="${esc(p.id)}">查看依据 ↗</button></div>`).join('') || '<p class="muted">在项目管理中分配学生即可开始。</p>'}<button class="button small" data-project="${esc(p.id)}">管理学生与额度</button></div></details></article>`;
}
function renderDashboard() {
  const budget = state.projects.reduce((s,p) => s+p.budget,0), used = state.attribution_totals?.project||0;
  const allocated = state.projects.reduce((s,p) => s+p.allocated,0);
  $('#main').innerHTML = heading('把 Token，变成<em>研究进展</em>。','分配项目资源，自动读取成员调用，让有价值的信息自然浮现。',`<a class="button" href="#report">${icon('doc')}组会简报</a><button class="button primary" data-project="new">＋ 新建项目</button>`,'A LITTLE FOCUS. MORE PROGRESS.') +
    `<div class="pipeline-steps"><a href="#dashboard">① 创建项目与预算</a><a href="#members">② 添加学生</a><span>③ 加入多个项目</span><a href="#members">④ 发放 Key 与绑定目录</a><a href="#sessions">⑤ 查看会话用量</a></div><section class="overview-strip" aria-label="资源概览"><div><span>项目总额度</span><strong>${compact(budget)}<small>Token</small></strong><p>${state.projects.length} 个研究项目 · ${new Set(state.allocations.map(a=>a.task_id)).size} 位已分配学生</p></div><div><span>已使用 Token</span><strong>${compact(used)}<small>/ ${budget ? (used/budget*100).toFixed(1) : '0'}%</small></strong><p>${state.usage_totals.requests} 条用量记录 · ${state.usage_totals.with_content} 条含正文</p></div><div><span>日常开发与探索</span><strong>${compact(state.attribution_totals?.exploration||0)}<small>Token</small></strong><p>待归属 ${compact(state.attribution_totals?.unassigned||0)} · <a href="#sessions">查看目录归因 ↗</a></p></div><div class="overview-art" aria-hidden="true"><span>↗</span><small>IDEAS INTO<br>PROGRESS.</small></div></section>
    <div class="section-heading"><h2>进行中的项目 <span>${state.projects.length.toString().padStart(2,'0')}</span></h2><span class="muted">资源有边界，探索有空间。</span></div><section class="project-grid" aria-label="项目列表">${state.projects.map(projectCard).join('')}</section>
    ${simulationDashboard()}<section class="insights card">
      <div class="section-heading"><div><h2>${icon('spark')} 进度与待办</h2></div>
        <div class="heading-actions"><span class="mode-tag">${modeTag()}</span>${runButton()}</div></div>
      <div class="insight-flow"><span>提交材料</span><b>→</b><span>生成评审建议</span><b>→</b><span>核对原始记录</span><b>→</b><span>更新进度</span></div>
      <p class="insight-note">${state.job.running ? esc(state.job.message) : '确认进度按已核验的验收项计算。'}</p>
      <details data-collapse="insights"><summary>展开核验结果和待办<span>${openIssues().length} 项待跟进 ${icon('arrow')}</span></summary>
        <div class="fold-content"><div class="insight-grid">${state.tasks.map(t=>`<div class="insight-item"><div>${avatar(t,state.tasks.indexOf(t))}<b>${esc(t.student)}</b>${status(t.assessment?.status || 'pending')}</div><p>${esc(t.title)}</p><button class="text-button" data-detail="${t.id}">${acceptedOf(t).length} / ${t.criteria.length} 项已核验 · 查看原文 ↗</button></div>`).join('')}</div>
        <div class="issue-list">${openIssues().map(i=>`<div><span>${esc(i.student)} · ${esc(i.title)}</span><p>${esc(i.action)}</p></div>`).join('') || '<p class="muted">当前没有待跟进事项。</p>'}</div></div></details></section>`;
}
function openAssignment(taskId) {
  $('#project-content').innerHTML=`<button class="close-dialog" aria-label="关闭">×</button><span class="eyebrow">ASSIGN PROJECT</span><h2>为${esc(taskById(taskId).student)}分配项目</h2><div class="assignment-options">${state.projects.map(p=>`<button class="button" data-assign-project="${esc(p.id)}" data-student="${taskId}">${esc(p.name)} →</button>`).join('')}<button class="button primary" data-assign-project="new" data-student="${taskId}">＋ 新建项目</button></div>`;
  $('#project-dialog').showModal();
}
function syncImportExperiments() {
  const select = $('#import-experiment');
  if (!select) return;
  const plans = state.experiments.map(plan => [plan.id, `${plan.student} · ${plan.title}`]);
  const key = JSON.stringify(plans);
  if (key === select.dataset.plans) return;
  const selected = select.value;
  select.replaceChildren(new Option('按原日志导入', ''), ...plans.map(([id, title]) => new Option(title, id)));
  if (plans.some(([id]) => id === selected)) select.value = selected;
  select.dataset.plans = key;
}
function renderUsage() {
  const records=state.records.filter(r=>usageFilter==='all'||r.project_id===usageFilter||r.category===usageFilter);
  $('#main').innerHTML=heading('日常的每一次调用，都是<em>信息来源</em>。',state.simulation?.enabled?'学生开发活动持续写入；输入、输出、异常与验收结果均为模拟数据。':'自动归集模型输入、输出与 Token 用量，为项目进展提供可追溯的依据。',`${state.simulation?.enabled?'':'<button class="button" id="sample-call">回放示例调用</button>'}${runButton()}`,'USAGE & CONVERSATIONS')+
    `<section class="usage-summary"><div>${icon('pulse')}<span><b>${fmt(state.usage_totals.requests)}</b> 条用量记录</span></div><div>${icon('doc')}<span><b>${fmt(state.usage_totals.with_content)}</b> 条含输入输出正文</span></div><div><i class="dot"></i><span>${modeTag()} · ${state.job.running?'分析中':'新正文自动分析'}</span></div></section><div class="card logs-card"><div class="card-heading"><h2>调用明细</h2><label class="filter-label">项目<select id="usage-filter"><option value="all">全部归属</option><option value="exploration" ${usageFilter==='exploration'?'selected':''}>日常开发与探索</option><option value="unassigned" ${usageFilter==='unassigned'?'selected':''}>待归属</option>${state.projects.map(p=>`<option value="${esc(p.id)}" ${usageFilter===p.id?'selected':''}>${esc(p.name)}</option>`).join('')}</select></label></div><div class="log-list">${records.map(r=>`<details class="log-record" data-collapse="log-${esc(r.id)}"><summary><span class="log-person">${esc(r.student)}<small>${esc(projectById(r.project_id)?.name || usageCategory[r.category] || '历史记录')} · ${esc(r.model)}</small></span><span class="log-amount">${fmt(r.tokens)}<small>Token</small></span><span class="log-status">${r.simulation_status?({failed:'失败 / 重试',accepted:'验收通过',completed:'已完成'}[r.simulation_status]):r.input_text||r.output_text?'含对话正文':'仅用量'}</span><span class="log-time">${stamp(r.created_at)}</span><span class="fold-arrow">${icon('arrow')}</span></summary><div class="fold-content"><div class="record-meta"><span>来源：${esc(r.source)}</span>${r.simulation_tool?`<span>工具：${esc(r.simulation_tool)}</span><span>模拟耗时 ${r.simulation_duration_ms/1000}s · TTS ${fmt(r.tts_characters)} 字符</span>`:''}<span>目录：${esc(r.working_directory||'未上报')}</span><span>会话：${esc(r.session_id||'未上报')}</span><span>归因：${esc(r.attribution_reason||'历史归属')}</span><button class="text-button" data-correct-usage="${esc(r.id)}">修正归属</button><span>请求：${esc(r.request_id || r.id)}</span><span>输入 ${r.prompt_tokens===null?'未记录':fmt(r.prompt_tokens)} / 输出 ${r.completion_tokens===null?'未记录':fmt(r.completion_tokens)} Token</span></div>${r.input_text||r.output_text?`<div class="transcript-grid"><section><span class="eyebrow">INPUT / 成员输入</span><pre>${esc(r.input_text || '未记录输入正文')}</pre></section><section><span class="eyebrow">OUTPUT / 模型输出</span><pre>${esc(r.output_text || '未记录输出正文')}</pre></section></div><button class="text-button" data-detail="${esc(r.task_id)}">查看该成员的分析依据 ↗</button>`:'<p class="muted">此记录只包含用量，不包含对话正文，不用于推断研究进展。</p>'}</div></details>`).join('')||'<div class="empty">该项目还没有调用记录。</div>'}</div><div class="card-foot">展示最近 100 条中的匹配记录 · 输入输出默认折叠</div></div><details class="card secondary-details" data-collapse="ingest"><summary>日志接入与导入<span>管理员设置 ${icon('arrow')}</span></summary><div class="fold-content import-grid"><div><h3>由网关自动传入调用记录</h3><p class="muted">向 <code>POST /api/usage/ingest</code> 发送成员的调用日志。系统按 request_id 去重，并从输入输出正文自动提取依据。</p><p class="muted">当前提供接收接口及文件导入，尚未连接真实网关。New API 的用量日志通常不包含正文，需由调用端一并传入 input / output 或 messages / choices。</p><details><summary>查看接入格式</summary><pre class="code-example">${esc(JSON.stringify({namespace:'lab-gateway',records:[{type:2,request_id:'unique-request-id',username:'chenyinuo',model_name:'your-model',prompt_tokens:1200,completion_tokens:800,input:'成员输入原文',output:'模型输出原文'}]},null,2))}</pre></details></div><form id="import-form"><label class="field"><span>平台标识</span><input id="usage-namespace" required maxlength="80" value="new-api-lab"></label><label class="field"><span>JSON 日志文件</span><input id="usage-file" type="file" accept=".json,application/json" required></label><button type="submit" class="button primary" id="import-usage">导入并自动分析</button><p class="muted">最多 1 MB / 1000 条。非消耗日志自动忽略。</p></form></div></details><details class="card secondary-details" data-collapse="events"><summary>分析运行记录<span>最近 ${state.events.length} 条 ${icon('arrow')}</span></summary><div class="fold-content event-list">${state.events.map(e=>`<div><small>${stamp(e.created_at)} · ${esc(e.student || '工作空间')}</small><p>${esc(e.message)}</p></div>`).join('')}</div></details>`;
  $('#usage-filter').addEventListener('change',e=>{usageFilter=e.target.value;renderUsage();});
  for (const record of records) {
    const log = $$('details.log-record').find(node => node.dataset.collapse === 'log-' + record.id);
    if (record.called_at !== null && log) $('.log-time', log).textContent = stamp(new Date(record.called_at * 1000).toISOString());
    if (record.experiment_id && log) {
      const tag = document.createElement('span');
      tag.textContent = '实验 ' + (state.experiments.find(plan => plan.id === record.experiment_id)?.title || record.experiment_id);
      $('.record-meta', log).append(tag);
    }
  }
  if (actor.role !== 'mentor') {
    $('#sample-call')?.remove();
    $('details[data-collapse="ingest"]').remove();
    return;
  }
  const experimentField = document.createElement('label');
  experimentField.className = 'field';
  experimentField.innerHTML = '关联实验<select id="import-experiment"></select>';
  $('#import-usage').before(experimentField);
  syncImportExperiments();
  $('#import-form').addEventListener('submit',async event=>{
    event.preventDefault();const button=$('#import-usage');button.disabled=true;
    try {
      const file = $('#usage-file').files[0];
      if (file.size > 1024 * 1024) throw new Error('日志文件最大 1 MB');
      const value = JSON.parse(await file.text());
      let entries = Array.isArray(value) ? value : value?.records || value?.data?.items;
      if (!Array.isArray(entries)) throw new Error('日志文件中找不到记录列表');
      const plan = state.experiments.find(item => item.id === $('#import-experiment')?.value);
      if (plan) {
        const username = taskById(plan.task_id)?.username;
        if (!entries.some(record => record?.type === 2 && record.username === username)) {
          throw new Error('文件中没有该实验成员的调用记录');
        }
        entries = entries.map(record => record?.type === 2 && record.username === username && !record.experiment_id
          ? {...record, experiment_id: plan.id} : record);
      }
      const result = await api('/api/usage/import', {namespace:$('#usage-namespace').value,records:entries});
      toast(`接收 ${result.accepted} 条，过滤重复 ${result.duplicates} 条，${result.extracted} 条材料进入评审`);
      await refresh(true);
    } catch (error) {
      toast(error.message, true);
    } finally {
      button.disabled = false;
    }
  });
  $('#sample-call')?.addEventListener('click',async event=>{
    const button=event.currentTarget;button.disabled=true;
    try {const sample=await api('/sample-calls.json');const result=await api('/api/usage/ingest',sample);toast(result.duplicates?'示例已回放，无需重复计入':'示例调用已接入，正在自动读取输入输出');await refresh(true);}catch(e){toast(e.message,true);}finally{button.disabled=false;}
  });
}
function renderReport() {
  $('#main').innerHTML=heading('让组会，从<em>有价值的讨论</em>开始。','汇总项目额度、成员进展与待协调事项，生成可直接放映的 HTML 简报。',`<button class="button" id="refresh-report">${icon('pulse')}重新生成</button><a class="button primary" href="/api/report/slides?download=1">${icon('upload')}下载 HTML</a>`,'MEETING / PRESENTATION')+`<section class="presentation-card"><div class="presentation-toolbar"><span><i class="dot"></i>组会简报 · HTML 演示文稿</span><a class="text-button" href="/api/report/slides" target="_blank" rel="noopener">新窗口放映 ↗</a></div><iframe id="report-frame" title="组会简报演示文稿" src="/api/report/slides" allow="fullscreen"></iframe></section><p class="presentation-note">点击演示文稿后，使用 ← → 翻页。下载的 HTML 可离线放映，采纳依据可在每页展开查看。</p>`;
  $('#refresh-report').addEventListener('click',()=>{$('#report-frame').src='/api/report/slides?t='+Date.now();toast('已按当前记录重新生成简报');});
}
function renderCriterion(task, criterion) {
  const states = {pass:['complete','已核验'], pending:['review','待核验'], missing:['pending','待补交'], conflict:['review','需补证']};
  const [style, label] = states[criterion.status];
  const suggestion = criterion.suggestion;
  const preferred = criterion.pending_evidence_id || criterion.evidence_id || suggestion?.evidence_id;
  const sourceOptions = task.evidence.filter(item => item.eligible && (!item.criterion_id || item.criterion_id === criterion.id))
    .map(item => `<option value="${esc(item.id)}" ${item.id === preferred ? 'selected' : ''}>${esc(item.title)} · ${esc(item.id)}</option>`).join('');
  const reviewer = criterion.reviewer === 'quality_verifier' ? '独立验收程序' : criterion.reviewer === 'simulation' ? '模拟验收' : criterion.reviewer;
  const review = actor.role === 'mentor' ? `<details class="review-details" data-detail-fold="review-${esc(criterion.id)}"><summary>导师复核</summary>
    ${operationForm('/api/review', '保存复核',
      `<input type="hidden" name="task_id" value="${esc(task.id)}"><input type="hidden" name="criterion_id" value="${esc(criterion.id)}">${task.project_id?`<input type="hidden" name="project_id" value="${esc(task.project_id)}">`:""}
      <label class="field">复核决定<select name="decision"><option value="accept">确认通过</option><option value="reject">退回材料</option></select></label>
      <label class="field">材料<select name="evidence_id" required><option value="">请选择材料</option>${sourceOptions}</select></label>` +
      field('核对的原始记录（通过时必填）', 'record_ref', 'maxlength="240" placeholder="例如实验平台运行编号或报告原件位置"') +
      field('复核理由', 'reason', 'required minlength="8" maxlength="500"'))}</details>` : '';
  return `<details class="criterion" data-detail-fold="${esc(criterion.id)}"><summary><span>${esc(criterion.title)}<small>权重 ${criterion.weight}%</small></span>
    <span class="status ${style}">${label}</span></summary>
    <div class="fold-content"><p>${esc(criterion.reason)}</p>
    ${reviewer ? `<p>核验人 ${esc(reviewer)}${criterion.record_ref ? ` · 原始记录 ${esc(criterion.record_ref)}` : ''}</p>` : ''}
    ${criterion.quote ? `<blockquote>${esc(criterion.quote)}</blockquote>
    <button type="button" class="text-button" data-source="${esc(criterion.evidence_id)}">查看引用原文</button>` : ''}
    ${criterion.pending_evidence_id ? `<p><button type="button" class="text-button" data-source="${esc(criterion.pending_evidence_id)}">查看待核验材料</button></p>` : ''}
    ${suggestion ? `<details class="review-details" data-detail-fold="suggestion-${esc(criterion.id)}"><summary>查看评审建议</summary>
      <p>${esc(suggestion.reason)}</p>${suggestion.quote ? `<blockquote>${esc(suggestion.quote)}</blockquote>` : ''}</details>` : ''}
    ${review}</div></details>`;
}

function renderMaterial(task, item) {
  const sources = {student:'组员提交', mentor:'导师提交', call:'调用记录', sample:'演示材料'};
  const reviews = item.reviews || [];
  return `<details class="evidence-card" data-detail-fold="${esc(item.id)}" id="source-${esc(item.id)}">
    <summary>${esc(item.title)}</summary><div class="fold-content">
    <p class="citation">${sources[item.origin] || '历史材料'} · ${esc(item.source)} · ${esc(item.id)}${item.eligible ? '' : ' · 仅供参考'}</p>
    ${item.quality_rate != null ? `<p>填报的实测通过率 ${esc(item.quality_rate)}%</p>` : ''}
    <pre>${esc(item.content)}</pre>
    ${reviews.length ? reviews.map(check => {
      const title = task.criteria.find(row => row.id === check.criterion_id)?.title;
      return `<p><b>${esc(title)} · ${check.decision === 'accept' ? '已核验' : '已退回'}</b> · ${esc(check.reason)}
      ${check.record_ref ? `<br>核对依据 ${esc(check.record_ref)}` : ''}</p>`;
    }).join('') : item.eligible ? '<p>材料待核验</p>' : ''}</div></details>`;
}

const detailRevision = task => [task.run_id, task.assessment_error?.run_id, task.evidence.length].join(':');
function detailTask(id, projectId) {
  const task=taskById(id);
  if(!task || !projectId)return task;
  const member=state.allocations.find(a=>a.task_id===id&&a.project_id===projectId);
  return member?{...task,...member,id,project_id:projectId,evidence:task.evidence.filter(e=>e.project_id===projectId)}:task;
}
function openDetail(id, projectId='') {
  if (!state) return;
  const memberships=state.allocations.filter(a=>a.task_id===id);
  projectId ||= memberships[0]?.project_id || '';
  const t = detailTask(id,projectId);
  if (!t) return;
  const dialog = $('#detail-dialog');
  const openFolds = dialog.open && dialog.dataset.task === id ?
    $$('details[open][data-detail-fold]', dialog).map(item => item.dataset.detailFold) : [];
  dialog.dataset.task = id;
  dialog.dataset.project = projectId;
  dialog.dataset.revision = detailRevision(t);
  const a = t.assessment;
  const failure = t.assessment_error;
  const criterionOptions = t.criteria.map(item => `<option value="${esc(item.id)}">${esc(item.title)}</option>`).join('');
  const rate = t.criteria.some(item => item.id === 't2-c2') ?
    '<label class="field" data-quality-field hidden>实测通过率（%，自动核验时填写）<input name="quality_rate" type="number" min="0" max="100" step="0.1" disabled></label>' : '';
  const material = operationForm('/api/evidence', '提交材料',
    `<input type="hidden" name="task_id" value="${esc(t.id)}">${projectId?`<input type="hidden" name="project_id" value="${esc(projectId)}">`:""}` +
    `<label class="field">验收项<select name="criterion_id" required><option value="">请选择验收项</option>${criterionOptions}</select></label>` +
    field('材料标题', 'title', 'required minlength="2" maxlength="120"') +
    field('出处', 'source', 'required maxlength="80" placeholder="自动核验请填完整运行编号"') + rate +
    notesField('报告或运行记录原文', 'content', 'required minlength="20" maxlength="6000"'), 'data-submission');
  $('#detail-content').innerHTML = `
    <div class="detail-head"><button class="close-dialog" aria-label="关闭">×</button>
      <h2>${esc(t.title)}</h2><p class="muted">${esc(t.student)} · ${a?.engine==='llm'?'在线模型建议':'离线规则建议'}</p>
      ${memberships.length>1?`<label class="field">所属项目<select id="detail-project">${memberships.map(m=>`<option value="${esc(m.project_id)}" ${m.project_id===projectId?'selected':''}>${esc(projectById(m.project_id)?.name)}</option>`).join('')}</select></label>`:''}
      <div class="detail-stats"><div><strong>${acceptedOf(t).length}<small> / ${t.criteria.length}</small></strong><span>已核验</span></div>
      <div><strong>${a?.progress ?? '—'}<small>%</small></strong><span>确认进度</span></div>
      <div><strong>${t.evidence.length}</strong><span>材料</span></div></div>
    </div>
    <div class="detail-body">
      ${failure ? `<div class="notice" role="status">本次未能生成评审建议。${esc(failure.message)}
        <button type="button" class="button small" data-retry="${esc(t.id)}">重试评审</button></div>` : ''}
      <details class="source-details" data-detail-fold="submit"><summary>补交成果</summary><div class="fold-content">${material}</div></details>
      <p><a class="text-button" href="#actions" data-task-help="${esc(t.id)}">需要帮助</a></p>
      ${(a?.criteria || []).map(item => renderCriterion(t, item)).join('')}
      <details class="source-details" id="task-sources" data-detail-fold="sources"><summary>材料原文 <span>${t.evidence.length} 条</span></summary>
        <div class="fold-content">${t.evidence.map(item => renderMaterial(t, item)).join('') || '<p class="muted">暂无材料。</p>'}
        </div></details>
      <p class="citation">评审时间 ${stamp(t.assessed_at)} · ${esc(t.run_id)}</p>
    </div>`;
  const qualityField = $('[data-quality-field]', dialog);
  $('#detail-project', dialog)?.addEventListener('change', event=>openDetail(id,event.target.value));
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

function showLogin() {
  actor = null;
  clearWorkArea();
  $('#logout').hidden = true;
  $('.shell > footer').hidden = true;
  $('#profile-mark').textContent = '未';
  $('#profile-label').textContent = '请登录';
  $('#breadcrumb-page').textContent = '登录';
  $('#sync-label').textContent = '等待登录';
  $$('nav a[data-page]').forEach(link => link.hidden = true);
  $('#main').innerHTML = `<section class="card operation-card login-card"><h1>登录 AI4M</h1>
    <form id="login-form" class="operation-form">
      ${field('账号', 'username', 'required autocomplete="username"')}
      ${field('访问密码', 'password', 'type="password" required autocomplete="current-password"')}
      <p class="form-feedback" role="alert"></p><button class="button primary" type="submit">登录</button>
    </form>
    </section>`;
  $('#login-form').addEventListener('submit', async event => {
    event.preventDefault();
    const form = event.currentTarget;
    const button = $('button', form);
    button.disabled = true;
    try {
      const result = await api('/api/login', Object.fromEntries(new FormData(form)));
      await activateSession(result.actor);
    } catch (error) {
      $('.form-feedback', form).textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
}

const allowedPage = page => actor && (actor.role === 'admin' ? ['actions','operations'].includes(page) : actor.role === 'mentor' || ['dashboard','usage','actions','sessions'].includes(page));
function displayIdentity(person) {
  actor = person;
  const roles = {mentor:'导师',student:'学生',admin:'管理员'};
  $('#profile-label').textContent = `${roles[actor.role]} · ${actor.username}`;
  $('#profile-mark').textContent = roles[actor.role][0];
  $('#logout').hidden = Boolean($('.portal-signout'));
  $('.shell > footer').hidden = false;
  $$('nav a[data-page]').forEach(link => link.hidden = !allowedPage(link.dataset.page));
}

async function activateSession(person) {
  displayIdentity(person);
  await refresh(true);
}

function render(preserve = false) {
  if (!actor || !state) return;
  const requested = location.hash.slice(1).split('/')[0];
  const page = Object.hasOwn(labels, requested) && allowedPage(requested) ? requested :
    actor.role === 'admin' ? 'actions' : 'dashboard';
  const openKeys=preserve&&page===currentPage ? $$('details[open][data-collapse]').map(d=>d.dataset.collapse) : [];
  currentPage=page;
  $$('nav a[data-page]').forEach(a=>{a.classList.toggle('active',a.dataset.page===page);a.setAttribute('aria-current',a.dataset.page===page?'page':'false');});
  $('#breadcrumb-page').textContent=labels[page];
  moveNavIndicator();
  // 只在进入页面时播放进场动画。
  const entering=page!==enteredPage;enteredPage=page;
  document.body.dataset.page=page;heroStart();
  revealer?.disconnect();
  ({dashboard:renderDashboard,members:renderMembers,usage:renderUsage,sessions:renderSessions,actions:renderActions,report:renderReport,upstream:renderUpstream,chat:renderProjectChat,operations:renderOperations})[page]();
  if (actor.role !== 'mentor') $$('#main [data-project], #main [data-assign], #main a[href="#report"], #main .pipeline-steps, #main .project-chat-links, #main [data-correct-usage]').forEach(node => node.remove());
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
        next.job, next.records, next.students, next.directory_rules, next.simulation?.revision, next.events[0]?.id, next.meeting_actions, next.resource_requests,
        next.quota_requests, next.experiments, next.usage_alerts]);
      const changed = signature !== nextSignature, wasRunning = state?.job.running;
      state = next;
      updateSimulationBanner();
      $('#sync-label').textContent = '已同步';
      $('#connection-dot').classList.remove('offline');
      // 轮询时保留正在编辑的表单。
      const fields = 'form:focus-within, form[data-dirty]';
      const dialog = $('#detail-dialog[open]');
      const editing = $(fields, $('#main')) || $('#usage-file')?.files.length;
      if (!currentPage || force || (changed && !editing && !['report','upstream','chat','operations'].includes(currentPage))) {
        render(true);
        signature = nextSignature;
      }
      syncImportExperiments();
      const task = dialog && detailTask(dialog.dataset.task,dialog.dataset.project);
      if (task && !$(fields, dialog) && dialog.dataset.revision !== detailRevision(task)) openDetail(task.id,dialog.dataset.project);
      if (wasRunning && !state.job.running) toast(state.job.error || '评审已完成', Boolean(state.job.error));
    } catch (error) {
      if (actor !== session) return;
      if (error.status === 401) showLogin();
      else {
        $('#sync-label').textContent = '连接重试中';
        $('#connection-dot').classList.add('offline');
        if (!state) $('#main').innerHTML = '<div class="card empty">正在连接本地工作空间，页面会自动重试。</div>';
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
    if(target.classList.contains('close-dialog')||target.classList.contains('close-dialog-button'))target.closest('dialog').close();
    if(target.dataset.project)openProject(target.dataset.project);
    if(target.dataset.assign)openAssignment(target.dataset.assign);
    if(target.dataset.assignProject){$('#project-dialog').close();openProject(target.dataset.assignProject,target.dataset.student);}
    if(target.dataset.detail) {
      await refresh();
      openDetail(target.dataset.detail,target.dataset.detailProject);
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
        toast('正在重新评审');
        await refresh(true);
      } finally { target.disabled = false; }
    }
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
document.addEventListener('input', event => {
  const form = event.target.closest('form[data-operation]');
  if (form) form.dataset.dirty = '';
});
$('#today').textContent=new Date().toLocaleDateString('zh-CN',{month:'long',day:'numeric'});
$('#logout').addEventListener('click', async () => {
  try { await api('/api/logout', {}); showLogin(); }
  catch (error) { toast(error.message, true); }
});
if (location.protocol === 'file:') {
  location.replace('http://127.0.0.1:8765/' + location.hash);
} else {
  api('/api/session').then(result => result.actor ? activateSession(result.actor) : showLogin()).catch(error => {
    $('#main').textContent = error.message;
  });
  setInterval(() => refresh(), 2000);
}
