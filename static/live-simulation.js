'use strict';

const simulationPerson = id => state?.simulation?.students?.find(s => s.task_id === id);
const simulationTime = seconds => `${String(Math.floor(seconds/60)).padStart(2,'0')}:${String(seconds%60).padStart(2,'0')}`;

function updateSimulationBanner() {
  const demo = state?.simulation, root = $('#simulation-banner');
  if (!root) return;
  root.hidden = !demo?.enabled;
  document.body.dataset.simulation = demo?.enabled ? 'true' : 'false';
  if (!demo?.enabled) return;
  root.innerHTML = `<div><i class="dot"></i><b>${demo.error?'模拟异常':demo.running?'模拟运行中':'30 分钟模拟已完成'}</b><span>所有学生、调用和成果均为模拟数据</span></div><div><strong>${simulationTime(demo.elapsed_seconds)} / 30:00</strong><span>${demo.completed} / ${demo.total} 条开发活动</span></div>${demo.error?`<p>${esc(demo.error)}</p>`:''}`;
}

function simulationStudentInline(id) {
  const s = simulationPerson(id);
  return s ? `<div class="live-student-inline"><span class="${s.online?'live-online':''}">${esc(s.status)}</span><small>${esc(s.tool)} · ${esc(s.model)}</small></div>` : '';
}

function simulationProject(p) {
  if (!state.simulation?.enabled) return '';
  const people = state.simulation.students.filter(s=>s.project_id===p.id);
  const members = membersOf(p), progress = members.length ? Math.round(members.reduce((n,s)=>n+(s.assessment?.progress||0),0)/members.length) : 0;
  return `<div class="live-project-progress"><div><b>开发进度 ${progress}%</b><small>成员验收覆盖率均值</small></div>${meter(progress,100)}${people.map(s=>`<p><span class="live-person-dot ${s.phase>=0?'busy':''}"></span><b>${esc(s.name)}</b><span>${esc(s.status)}</span></p>`).join('')}<details data-collapse="live-milestones-${esc(p.id)}"><summary>展开开发任务与验收进展</summary>${members.map(t=>`<section><b>${esc(t.student)} · ${esc(t.title)}</b>${(t.assessment?.criteria||t.criteria||[]).map(c=>`<p class="live-criterion ${c.status==='pass'?'passed':''}">${c.status==='pass'?'✓':'○'} ${esc(c.title)} <small>${c.weight}%</small></p>`).join('')}</section>`).join('')}</details></div>`;
}

function simulationDashboard() {
  const demo = state.simulation;
  if (!demo?.enabled) return '';
  const processing = demo.students.filter(s=>s.phase>=0).length;
  return `<section class="live-development card" aria-label="学生实时开发"><div class="section-heading"><div><span class="eyebrow">LIVE DEVELOPMENT / 模拟</span><h2>学生正在开发什么</h2></div><span class="muted">${demo.running?'6 位模拟在线 · '+processing+' 个任务流转中':'本轮开发结束'}</span></div><div class="live-student-grid">${demo.students.map((s,i)=>`<article class="live-student ${s.phase>=0?'busy':''}" data-live-student="${s.task_id}"><div class="live-student-head">${avatar({student:s.name},i)}<div><b>${esc(s.name)}</b><small>${esc(projectById(s.project_id)?.name)}</small></div><span class="live-state">${esc(s.status)}</span></div><p class="live-work-title">${esc(s.title)}</p><div class="live-tools"><span>${esc(s.tool)}</span><b>${esc(s.model)}</b></div><div class="live-flow" aria-label="${esc(s.status)}">${['编写','提交',s.channel==='tts'?'合成':s.channel==='local'?'执行':'推理','测试','归档'].map((name,i)=>`<span class="${s.phase===i?'current':s.phase>i?'done':''}">${name}</span>`).join('')}</div><div class="live-student-foot"><span>${s.requests} 条记录 · ${compact(s.tokens)} Token</span><a href="#sessions/${s.task_id}">会话详情 ↗</a></div></article>`).join('')}</div><div class="live-stream"><div class="section-heading"><h3>最新数据流</h3><a href="#usage" class="text-button">全部调用记录 ↗</a></div>${demo.recent.length?demo.recent.slice(0,5).map(e=>`<div class="live-stream-row"><span class="live-event-dot ${e.status}"></span><time>${stamp(e.timestamp)}</time><b>${esc(e.student)}</b><span>${esc(e.title)}</span><small>${{accepted:'验收通过',failed:'失败，进入修复',completed:'结果已记录'}[e.status]}</small></div>`).join(''):'<p class="muted live-awaiting">学生正在准备输入与编写代码，首批调用结果将在启动后约 30 秒进入账本。</p>'}</div><p class="live-note">服务端持续运行，切换页面或关闭浏览器也不会暂停。模型调用、测试结果和验收记录会进入本工作空间；TTS 按字符单独计量（当前 ${fmt(demo.tts_characters)} 字符）。</p></section>`;
}
