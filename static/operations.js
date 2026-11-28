'use strict';

let meetingDraft = null, meetingNotes = '', preferredTask = '';

function taskField(selected = preferredTask) {
  const options = state.tasks.map(task => `<option value="${esc(task.id)}" ${task.id === selected ? 'selected' : ''}>${esc(task.student)} · ${esc(task.title)}</option>`);
  return `<label class="field">任务<select name="task_id" required>${options.join('')}</select></label>`;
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
  return operationForm('/api/meeting-actions', '确认创建待办',
    taskField(item.task_id) + field('要交的结果', 'title', `required maxlength="200" value="${esc(item.title)}"`) +
    field('截止日期', 'due', `type="date" required value="${esc(item.due)}"`) +
    notesField('会议原文', 'source', 'required maxlength="4000"', item.source),
    `data-draft-index="${index}"`);
}

function meetingSection() {
  const mentor = actor.role === 'mentor';
  const preview = mentor ? operationForm('/api/meetings/draft', '提取待办',
    notesField('组会记录', 'notes', 'required maxlength="4000" placeholder="陈一诺 下周五前复查 10 条异常数据，提交复查表。"', meetingNotes)) : '';
  const drafts = mentor && meetingDraft ?
    `<div class="preview-list">${meetingDraft.items.map(meetingDraftForm).join('')}
    ${meetingDraft.unparsed.map(line => `<p class="notice">请核对负责人、日期和交付内容后填写。</p>
      ${meetingDraftForm({task_id:'',due:'',title:'',source:line}, -1)}`).join('')}</div>` : '';
  const list = sectionList(state.meeting_actions, item => {
    const completed = item.status === 'completed';
    const control = completed ? `<p>提交结果 ${esc(item.result)}</p>` :
      operationForm(`/api/meeting-actions/${item.id}/complete`, '提交结果',
        notesField('成果或出处', 'result', 'required minlength="2" maxlength="2000"'));
    return `<details class="operation-item" data-collapse="meeting-${esc(item.id)}">
      <summary>${esc(item.title)} <span class="status ${completed ? 'complete' : 'pending'}">${completed ? '已提交' : '待完成'}</span></summary>
      <div class="fold-content"><p>${esc(item.student)} · ${esc(item.due)} 前交</p><blockquote>${esc(item.source)}</blockquote>${control}</div>
    </details>`;
  }, '暂无组会待办。');
  return operationCard('组会待办', preview + drafts + list);
}

function resourceSection() {
  const form = actor.role === 'admin' ? '' : operationForm('/api/resource-requests', '提交求助',
    taskField() + notesField('需要什么帮助', 'description', 'minlength="2" maxlength="1000" required placeholder="例如，需要安排一次 GPU 使用时段"'));
  const labels = {pending:'待导师转交',assigned:'待管理员回复',offered:'待学生确认',resolved:'已解决'};
  const list = sectionList(state.resource_requests, item => {
    const url = `/api/resource-requests/${item.id}`;
    let action = '';
    if (item.status === 'pending' && actor.role === 'mentor') action = operationForm(url + '/assign', '交给管理员', '');
    if (item.status === 'assigned' && actor.role === 'admin') {
      action = operationForm(url + '/offer', '回复可用时段', field('可用时段', 'availability', 'required minlength="2" maxlength="300"'));
    }
    if (item.status === 'offered' && actor.role === 'student') action = operationForm(url + '/confirm', '确认已拿到资源', '');
    return `<details class="operation-item" data-collapse="resource-${esc(item.id)}">
      <summary>${esc(item.student)} · ${esc(item.task_title)} <span class="status ${item.status==='resolved'?'complete':'pending'}">${labels[item.status]}</span></summary>
      <div class="fold-content"><p>${esc(item.description)}</p>${item.availability ? `<p>可用时段 ${esc(item.availability)}</p>` : ''}${action}</div>
    </details>`;
  }, '暂无求助。');
  return operationCard('任务求助', form + list);
}

function quotaSection() {
  const form = operationForm('/api/quota-requests', '提交额度申请',
    taskField() + field('追加 Token 数', 'amount', 'type="number" min="1" max="1000000000000" required') +
    field('用途', 'reason', 'required minlength="2" maxlength="500"'), 'data-numbers="amount"');
  const labels = {pending:'待审批',approved:'已批准',rejected:'已拒绝'};
  const list = sectionList(state.quota_requests, request => {
    const project = projectById(request.project_id);
    const action = request.status === 'pending' && actor.role === 'mentor' ? operationForm(
      `/api/quota-requests/${request.id}`, '保存审批',
      `<label class="field">审批结果<select name="decision"><option value="approve">批准</option><option value="reject">拒绝</option></select></label>` +
      field('审批理由', 'reason', 'required minlength="2" maxlength="500"')) : '';
    return `<details class="operation-item" data-collapse="quota-${esc(request.id)}">
      <summary>${esc(request.student)} · ${fmt(request.amount)} Token <span class="status ${request.status==='approved'?'complete':'pending'}">${labels[request.status]}</span></summary>
      <div class="fold-content"><p>${esc(request.project_name)} · ${esc(request.reason)}</p>
      ${project ? `<p>项目还可分配 ${fmt(Math.max(0, project.budget - project.allocated))} Token</p>` : ''}
      ${request.decision_reason ? `<p>审批意见 ${esc(request.decision_reason)}</p>` : ''}${action}</div>
    </details>`;
  }, '暂无额度申请。');
  return operationCard('额度申请', form + list);
}

function experimentSection() {
  const form = operationForm('/api/experiments', '登记实验',
    taskField() + field('实验名称', 'title', 'required minlength="2" maxlength="160"') +
    field('预计调用次数', 'expected_calls', 'type="number" min="1" max="1000000" required') +
    field('预计 Token 数', 'budget', 'type="number" min="1" max="1000000000000" required'), 'data-numbers="budget expected_calls"');
  const list = sectionList(state.experiments, experiment => `<details class="operation-item" data-collapse="${esc(experiment.id)}">
    <summary>${esc(experiment.title)} · ${esc(experiment.student)}</summary><div class="fold-content">
    <p>${fmt(experiment.used)} / ${fmt(experiment.budget)} Token · ${fmt(experiment.calls)} / ${fmt(experiment.expected_calls)} 次调用</p>
    <p>导入时选择这个实验，或在单条日志的 <code>experiment_id</code> 填入 <code>${esc(experiment.id)}</code></p></div></details>`,
    '暂无实验登记。');
  return operationCard('实验用量', form + list);
}

function alertsSection() {
  const states = {open:'待核查',normal:'正常使用',unrelated:'用途不符'};
  const list = sectionList(state.usage_alerts, alert => {
    const action = actor.role === 'mentor' && alert.status === 'open' ? operationForm(`/api/usage-alerts/${alert.id}`, '保存核查结果',
      `<label class="field">结果<select name="decision"><option value="normal">正常使用</option><option value="unrelated">用途不符</option></select></label>` +
      field('原因', 'reason', 'required minlength="2" maxlength="500"')) : '';
    return `<details class="operation-item" data-collapse="alert-${esc(alert.id)}">
      <summary>${esc(alert.student)} · ${esc(alert.message)} <span class="status ${alert.status==='open'?'review':'complete'}">${states[alert.status]}</span></summary>
      <div class="fold-content"><p>${esc(alert.project_name)}</p><ul>${alert.records.map(record =>
        `<li><b>${esc(record.request_id || record.id)}</b> · ${fmt(record.tokens)} Token
        ${record.called_at === null ? '' : ' · ' + stamp(new Date(record.called_at * 1000).toISOString())}
        ${record.experiment_id ? ` · ${esc(state.experiments.find(plan => plan.id === record.experiment_id)?.title || record.experiment_id)}` : ''}
        <p>${esc(record.input_excerpt)}</p></li>`).join('')}</ul>
      ${alert.reason ? `<p>核查意见 ${esc(alert.reason)}</p>` : ''}${action}</div>
    </details>`;
  }, '暂无用量提醒。');
  return operationCard('用量核查', list);
}

function renderActions() {
  const cards = actor.role === 'admin' ? resourceSection() :
    meetingSection() + resourceSection() + quotaSection() + experimentSection() + alertsSection();
  $('#main').innerHTML = `<div class="page-heading"><div><h1>待办与申请</h1></div></div><div class="operation-grid">${cards}</div>`;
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
  for (const name of (form.dataset.numbers || '').split(' ').filter(Boolean)) data[name] = Number(data[name]);
  if (form.dataset.submission !== undefined) data.request_id = form.dataset.requestId ||= crypto.randomUUID();
  try {
    const result = await api(form.dataset.operation, data);
    if (form.dataset.operation === '/api/meetings/draft') {
      meetingNotes = data.notes;
      meetingDraft = result;
      render(true);
      if (!result.items.length && !result.unparsed.length) toast('这段记录没有可提取的待办');
      return;
    }
    if (form.dataset.draftIndex !== undefined && meetingDraft) {
      if (Number(form.dataset.draftIndex) >= 0) meetingDraft.items.splice(Number(form.dataset.draftIndex), 1);
      else meetingDraft.unparsed = meetingDraft.unparsed.filter(line => line !== data.source);
    }
    form.closest('dialog')?.close();
    toast(form.dataset.submission !== undefined ? '材料已保存，等待核验' : '已保存');
    await refresh(true);
  } catch (error) {
    feedback.textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
