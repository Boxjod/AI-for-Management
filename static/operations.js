'use strict';

let meetingDraft = null, meetingNotes = '', preferredTask = '';

function taskField(selected = preferredTask) {
  const options = state.tasks.map(task => `<option value="${esc(task.id)}" ${task.id === selected ? 'selected' : ''}>${esc(task.student)} · ${esc(task.title)}</option>`);
  return `<label class="field">${t('ops.task')}<select name="task_id" required>${options.join('')}</select></label>`;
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
