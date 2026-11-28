'use strict';

let meetingDraft = null, meetingNotes = '', preferredTask = '';

function taskField(selected = preferredTask) {
  const options = state.tasks.map(task => `<option value="${esc(task.id)}" ${task.id === selected ? 'selected' : ''}>${esc(task.student)} · ${esc(task.title)}</option>`);
  const projects=state.projects.map(p=>`<option value="${esc(p.id)}">${esc(p.name)}</option>`).join('');
  return `<label class="field">${tr('ops.task')}<select name="task_id" required>${options.join('')}</select></label><label class="field">${tr('members.colProject')}<select name="project_id"><option value="">按唯一项目自动选择</option>${projects}</select></label>`;
}

function field(label, name, attributes = '') {
  return `<label class="field">${label}<input name="${name}" ${attributes}></label>`;
}

function notesField(label, name, attributes = '', value = '') {
  return `<label class="field">${label}<textarea name="${name}" ${attributes}>${esc(value)}</textarea></label>`;
}

function operationForm(route, label, fields, options = '') {
  return `<form class="operation-form" data-operation="${esc(route)}" ${options}>
    ${fields}<p class="form-feedback" role="alert"></p>
    <button class="button primary" type="submit">${label}</button>
  </form>`;
}

function operationCard(title, content) {
  return `<section class="card operation-card"><h2>${title}</h2>${content}</section>`;
}

function sectionList(rows, renderRow, empty) {
  return rows.length ? `<div class="operation-list">${rows.map(renderRow).join('')}</div>` : `<p class="muted">${empty}</p>`;
}

function meetingDraftForm(item, index) {
  return operationForm('/api/meeting-actions', t('ops.meetingConfirm'),
    taskField(item.task_id) + field(t('ops.deliverable'), 'title', `required maxlength="200" value="${esc(item.title)}"`) +
    field(t('ops.deadline'), 'due', `type="date" required value="${esc(item.due)}"`) +
    notesField(t('ops.meetingSource'), 'source', 'required maxlength="4000"', item.source),
    `data-draft-index="${index}"`);
}

function meetingSection() {
  const mentor = actor.role === 'mentor';
  const preview = mentor ? operationForm('/api/meetings/draft', t('ops.extract'),
    notesField(t('ops.meetingNotes'), 'notes', `required maxlength="4000" placeholder="${esc(t('ops.meetingExample'))}"`, meetingNotes)) : '';
  const drafts = mentor && meetingDraft ?
    `<div class="preview-list">${meetingDraft.items.map(meetingDraftForm).join('')}
    ${meetingDraft.unparsed.map(line => `<p class="notice">${t('ops.checkDraft')}</p>
      ${meetingDraftForm({task_id:'',due:'',title:'',source:line}, -1)}`).join('')}</div>` : '';
  const list = sectionList(state.meeting_actions, item => {
    const completed = item.status === 'completed';
    const control = completed ? `<p>${t('ops.resultText', {result: esc(item.result)})}</p>` :
      operationForm(`/api/meeting-actions/${item.id}/complete`, t('ops.submitResult'),
        notesField(t('ops.resultSource'), 'result', 'required minlength="2" maxlength="2000"'));
    return `<details class="operation-item" data-collapse="meeting-${esc(item.id)}">
      <summary>${esc(item.title)} <span class="status ${completed ? 'complete' : 'pending'}">${completed ? t('ops.submitted') : t('ops.incomplete')}</span></summary>
      <div class="fold-content"><p>${esc(item.student)} · ${t('ops.due', {date: esc(item.due)})}</p><blockquote>${esc(item.source)}</blockquote>${control}</div>
    </details>`;
  }, t('ops.noMeetings'));
  return operationCard(t('ops.meetings'), preview + drafts + list);
}

function resourceSection() {
  const form = actor.role === 'admin' ? '' : operationForm('/api/resource-requests', t('ops.requestHelp'),
    taskField() + notesField(t('ops.helpDescription'), 'description', `minlength="2" maxlength="1000" required placeholder="${esc(t('ops.helpExample'))}"`));
  const labels = {pending:t('ops.awaitAssignment'), assigned:t('ops.awaitSchedule'),
                  offered:t('ops.awaitConfirmation'), resolved:t('ops.resolved')};
  const list = sectionList(state.resource_requests, item => {
    const url = `/api/resource-requests/${item.id}`;
    let action = '';
    if (item.status === 'pending' && actor.role === 'mentor') action = operationForm(url + '/assign', t('ops.assignAdmin'), '');
    if (item.status === 'assigned' && actor.role === 'admin') {
      action = operationForm(url + '/offer', t('ops.sendAvailability'), field(t('ops.availability'), 'availability', 'required minlength="2" maxlength="300"'));
    }
    if (item.status === 'offered' && actor.role === 'student') action = operationForm(url + '/confirm', t('ops.confirmResource'), '');
    return `<details class="operation-item" data-collapse="resource-${esc(item.id)}">
      <summary>${esc(item.student)} · ${esc(item.task_title)} <span class="status ${item.status==='resolved'?'complete':'pending'}">${labels[item.status]}</span></summary>
      <div class="fold-content"><p>${esc(item.description)}</p>${item.availability ? `<p>${t('ops.scheduled', {time: esc(item.availability)})}</p>` : ''}${action}</div>
    </details>`;
  }, t('ops.noRequests'));
  return operationCard(t('ops.resource'), form + list);
}

function quotaSection() {
  const form = operationForm('/api/quota-requests', t('ops.applyQuota'),
    taskField() + field(t('ops.amount'), 'amount', 'type="number" min="1" max="1000000000000" required') +
    field(t('ops.purpose'), 'reason', 'required minlength="2" maxlength="500"'), 'data-numbers="amount"');
  const labels = {pending:t('ops.awaitApproval'), approved:t('ops.approved'), rejected:t('ops.rejected')};
  const list = sectionList(state.quota_requests, request => {
    const project = projectById(request.project_id);
    const action = request.status === 'pending' && actor.role === 'mentor' ? operationForm(
      `/api/quota-requests/${request.id}`, t('ops.saveApproval'),
      `<label class="field">${t('ops.approval')}<select name="decision"><option value="approve">${t('ops.approve')}</option><option value="reject">${t('ops.reject')}</option></select></label>` +
      field(t('ops.decisionReason'), 'reason', 'required minlength="2" maxlength="500"')) : '';
    return `<details class="operation-item" data-collapse="quota-${esc(request.id)}">
      <summary>${esc(request.student)} · ${fmt(request.amount)} Token <span class="status ${request.status==='approved'?'complete':'pending'}">${labels[request.status]}</span></summary>
      <div class="fold-content"><p>${esc(request.project_name)} · ${esc(request.reason)}</p>
      ${project ? `<p>${t('ops.availableQuota', {amount: fmt(Math.max(0, project.budget - project.allocated))})}</p>` : ''}
      ${request.decision_reason ? `<p>${t('ops.approvalNote', {note: esc(request.decision_reason)})}</p>` : ''}${action}</div>
    </details>`;
  }, t('ops.noQuota'));
  return operationCard(t('ops.quotas'), form + list);
}

function experimentSection() {
  const form = operationForm('/api/experiments', t('ops.registerExperiment'),
    taskField() + field(t('ops.experimentName'), 'title', 'required minlength="2" maxlength="160"') +
    field(t('ops.expectedCalls'), 'expected_calls', 'type="number" min="1" max="1000000" required') +
    field(t('ops.expectedTokens'), 'budget', 'type="number" min="1" max="1000000000000" required'), 'data-numbers="budget expected_calls"');
  const list = sectionList(state.experiments, experiment => `<details class="operation-item" data-collapse="${esc(experiment.id)}">
    <summary>${esc(experiment.title)} · ${esc(experiment.student)}</summary><div class="fold-content">
    <p>${t('ops.experimentUsage', {used: fmt(experiment.used), budget: fmt(experiment.budget),
      calls: fmt(experiment.calls), expected: fmt(experiment.expected_calls)})}</p>
    <p>${t('ops.experimentLink', {id: esc(experiment.id)})}</p></div></details>`,
    t('ops.noExperiments'));
  return operationCard(t('ops.experiments'), form + list);
}

function alertsSection() {
  const states = {open:t('ops.awaitCheck'), normal:t('ops.normal'), unrelated:t('ops.unrelated')};
  const list = sectionList(state.usage_alerts, alert => {
    const action = actor.role === 'mentor' && alert.status === 'open' ? operationForm(`/api/usage-alerts/${alert.id}`, t('ops.saveCheck'),
      `<label class="field">${t('ops.outcome')}<select name="decision"><option value="normal">${states.normal}</option><option value="unrelated">${states.unrelated}</option></select></label>` +
      field(t('ops.reason'), 'reason', 'required minlength="2" maxlength="500"')) : '';
    return `<details class="operation-item" data-collapse="alert-${esc(alert.id)}">
      <summary>${esc(alert.student)} · ${esc(alert.message)} <span class="status ${alert.status==='open'?'review':'complete'}">${states[alert.status]}</span></summary>
      <div class="fold-content"><p>${esc(alert.project_name)}</p><ul>${alert.records.map(record =>
        `<li><b>${esc(record.request_id || record.id)}</b> · ${fmt(record.tokens)} Token
        ${record.called_at === null ? '' : ' · ' + stamp(new Date(record.called_at * 1000).toISOString())}
        ${record.experiment_id ? ` · ${esc(state.experiments.find(plan => plan.id === record.experiment_id)?.title || record.experiment_id)}` : ''}
        <p>${esc(record.input_excerpt)}</p></li>`).join('')}</ul>
      ${alert.reason ? `<p>${t('ops.checkNote', {note: esc(alert.reason)})}</p>` : ''}${action}</div>
    </details>`;
  }, t('ops.noAlerts'));
  return operationCard(t('ops.alerts'), list);
}

function renderActions() {
  const cards = actor.role === 'admin' ? resourceSection() :
    meetingSection() + resourceSection() + quotaSection() + experimentSection() + alertsSection();
  $('#main').innerHTML = `<div class="page-heading"><div><h1>${t('nav.actions')}</h1></div></div><div class="operation-grid">${cards}</div>`;
}

document.addEventListener('submit', async event => {
  const form = event.target;
  if (!form.matches('form[data-operation]')) return;
  event.preventDefault();
  const button = $('button[type=submit]', form);
  const feedback = $('.form-feedback', form);
  button.disabled = true;
  feedback.textContent = '';
  const data = Object.fromEntries(new FormData(form));
  if(data.project_id==='')delete data.project_id;
  for (const name of (form.dataset.numbers || '').split(' ').filter(Boolean)) data[name] = Number(data[name]);
  if (form.dataset.submission !== undefined) data.request_id = form.dataset.requestId ||= crypto.randomUUID();
  try {
    const result = await api(form.dataset.operation, data);
    if (form.dataset.operation === '/api/meetings/draft') {
      meetingNotes = data.notes;
      meetingDraft = result;
      render(true);
      if (!result.items.length && !result.unparsed.length) toast(t('ops.emptyDraft'));
      return;
    }
    if (form.dataset.draftIndex !== undefined && meetingDraft) {
      if (Number(form.dataset.draftIndex) >= 0) meetingDraft.items.splice(Number(form.dataset.draftIndex), 1);
      else meetingDraft.unparsed = meetingDraft.unparsed.filter(line => line !== data.source);
    }
    form.closest('dialog')?.close();
    toast(form.dataset.submission !== undefined ? t('ops.materialSaved') : t('ops.saved'));
    await refresh(true);
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
async function renderOperations(force=false) {
  if (!force && document.querySelector('#operations-panel')) return;
  $('#main').innerHTML=heading('审批与<em>应急处置</em>','额度申请、人工介入、用量核对与恢复预案。', `<a class="button" href="/student.html" target="_blank" rel="noopener">学生申请入口 ↗</a><button class="button" id="operations-refresh">刷新</button>`)+`<div id="operations-panel" aria-live="polite">正在读取备案…</div>`;
  $('#operations-refresh').onclick=()=>renderOperations(true);
  try {
    const data=await api('/api/operations');
    if(currentPage!=='operations')return;
    const statusNames={pending:tr('ops.awaitApproval'),approved:tr('ops.approved'),rejected:tr('ops.rejected'),open:'待接管',handling:'处理中',resolved:tr('ops.resolved'),sent:'已投递',sending:'投递中',failed:'投递失败'};
    const history=id=>data.audit.filter(a=>a.target_id===id).map(a=>`<p><small>${esc(stamp(a.created_at))} · ${esc(a.actor)} · ${esc(a.action)}</small><br>${esc(a.note)}</p>`).join('')||`<p class="muted">暂无处理记录</p>`;
    $('#operations-panel').innerHTML=`<section class="card ops-block"><div class="section-heading"><h2>${data.paused?'模型调用已暂停':'模型调用开放中'}</h2><button class="button ${data.paused?'':'primary'}" id="operations-gateway">${data.paused?'恢复调用':'暂停新调用'}</button></div><p>飞书审批：${data.delivery_ready?'已配置投递队列；实际发送结果见每条申请':'尚未启用，请先在本页审批；模拟模式不会发送卡片'}</p><p class="muted">暂停只拦截新模型调用，进行中的请求会继续；额度是预算管理，不是强制限额。批准申请不会充值上游。</p><button class="text-button" id="incident-new">＋ 人工登记异常</button></section>
    <section class="card ops-block"><h2>额度申请 <small>${data.requests.filter(r=>r.status==='pending').length} 待审批</small></h2>${data.requests.map(r=>`<details class="ops-item"><summary><b>${esc(r.student)}</b> · ${esc(r.project_name||'个人预警额度')} · +${fmt(r.amount)} Token <span class="status">${statusNames[r.status]}</span></summary><p>${esc(r.reason)}</p><p class="muted">${esc(r.id)} · ${stamp(r.created_at)} · 飞书：${statusNames[r.delivery_status]||'待投递'} ${esc(r.last_error||'')}</p><p>${r.project_id?'批准后项目总预算及该学生项目额度各增加申请量。':'批准后个人预警额度增加申请量。'}原本不限额则继续不限额。</p>${r.status==='pending'?`<button class="button primary" data-approve="${esc(r.id)}">${tr('ops.approve')}</button> <button class="button" data-reject="${esc(r.id)}">${tr('ops.reject')}</button>`:''}${r.delivery_status==='failed'?` <button class="button" data-delivery-retry="${esc(r.id)}">重试卡片投递</button>`:''}${history(r.id)}</details>`).join('')||`<p class="muted">学生使用自己的 API Key 登录申请入口后提交申请。</p>`}</section>
    <section class="card ops-block"><h2>异常备案与人工接管</h2>${data.incidents.map(i=>`<details class="ops-item"><summary><b>${esc(data.runbooks[i.kind]?.title||i.kind)}</b> · ${statusNames[i.status]} · ${i.occurrences} 次</summary><p>${esc(i.detail)}</p><p class="muted">负责人：${esc(i.owner||'待认领')} · 请求号：${esc(i.request_id||'无')} · 最近发生 ${stamp(i.updated_at)}</p><p>${esc(data.runbooks[i.kind]?.action)}</p><button class="button" data-incident="${esc(i.id)}">接管 / 更新 / 关闭</button>${history(i.id)}</details>`).join('')||`<p class="muted">暂无异常备案。</p>`}</section>
    <section class="card ops-block"><h2>待核账调用</h2><p class="muted">按请求号与上游账单核对。补录用量请使用调用记录导入，并保存凭据；这里确认核账不会自动改写用量。</p>${data.journal.map(j=>`<details class="ops-item"><summary>${esc(j.id)} · ${esc(j.model)}</summary><p>学生 ${esc(j.task_id)} · ${stamp(j.started_at)} · 已捕获输入 ${j.prompt_tokens??'未知'} / 输出 ${j.completion_tokens??'未知'}</p><button class="button" data-reconcile="${esc(j.id)}">记录核账完成</button></details>`).join('')||`<p class="muted">暂无待核账调用。</p>`}</section>
    <section class="card ops-block"><h2>应急预案</h2><p class="muted">平台崩溃时需要独立监控进程发现故障；详情及备份命令见仓库 docs/应急与额度审批.md。</p>${Object.values(data.runbooks).map(r=>`<details class="ops-item"><summary>${esc(r.title)}</summary><p>${esc(r.action)}</p></details>`).join('')}</section>`;
    const noteForm=(title, fields, submit)=>{
      const dialog=$('#project-dialog');
      $('#project-content').innerHTML=`<form id="operations-form"><div class="dialog-heading"><h2>${esc(title)}</h2><button type="button" class="button" id="operations-close">${tr('common.close')}</button></div>${fields}<label class="field"><span>处理意见 / 依据（请勿填写密钥）</span><textarea name="note" required maxlength="2000" rows="4"></textarea></label><button class="button primary" type="submit">确认并留痕</button><p id="operations-error" role="alert"></p></form>`;
      $('#operations-close').onclick=()=>dialog.close();
      $('#operations-form').onsubmit=async e=>{
        e.preventDefault(); const button=e.submitter;button.disabled=true;
        try {await submit(Object.fromEntries(new FormData(e.target)));dialog.close();await renderOperations(true);toast('处理记录已保存');}
        catch(err){$('#operations-error').textContent=err.message;button.disabled=false;}
      };
      dialog.showModal();
    };
    $('#operations-gateway').onclick=()=>noteForm(data.paused?'恢复新调用':'暂停新调用','',values=>api('/api/operations/gateway',{paused:!data.paused,note:values.note}));
    $('#incident-new').onclick=()=>noteForm('登记异常','',values=>api('/api/operations/incidents',{detail:values.note}));
    $$('[data-approve],[data-reject]').forEach(b=>b.onclick=()=>noteForm(b.dataset.approve?'批准额度申请':'拒绝额度申请','',values=>api(`/api/operations/requests/${encodeURIComponent(b.dataset.approve||b.dataset.reject)}/decide`,{decision:b.dataset.approve?'approved':'rejected',note:values.note})));
    $$('[data-delivery-retry]').forEach(b=>b.onclick=async()=>{try{await api(`/api/operations/outbox/${encodeURIComponent(b.dataset.deliveryRetry)}/retry`,{});await renderOperations(true);}catch(e){toast(e.message,true);}});
    $$('[data-incident]').forEach(b=>b.onclick=()=>noteForm('人工处置',`<label class="field"><span>负责人</span><input name="owner" required maxlength="100"></label><label class="field"><span>状态</span><select name="status"><option value="handling">处理中</option><option value="resolved">已解决（请填写恢复验证依据）</option><option value="open">重新打开</option></select></label>`,values=>api(`/api/operations/incidents/${encodeURIComponent(b.dataset.incident)}`,values)));
    $$('[data-reconcile]').forEach(b=>b.onclick=()=>noteForm('确认用量已核对','',values=>api(`/api/operations/journal/${encodeURIComponent(b.dataset.reconcile)}/reconcile`,values)));
  } catch(e) {if(currentPage==='operations')$('#operations-panel').textContent=e.message;}
}
