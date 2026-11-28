'use strict';
const projectChatDrafts = new Map();
const projectChatPending = new Set();

async function renderProjectChat() {
  const parts = location.hash.slice(1).split('/');
  const projectId = parts[1] ? decodeURIComponent(parts[1]) : state.projects[0]?.id;
  const mode = parts[2] === 'discussion' ? 'discussion' : 'progress';
  const project = projectById(projectId);
  if (!project) {
    $('#main').innerHTML = heading('项目问答','选择一个项目开始对话。') + '<div class="card empty">项目不存在或尚未创建。<a href="#dashboard">返回项目总览</a></div>';
    return;
  }
  const key = projectId + '/' + mode;
  const draft = projectChatDrafts.get(key) || {text:'', requestId:null};
  projectChatDrafts.set(key,draft);
  const prompts = mode==='progress' ? ['总结当前项目进度','哪些成员有阻塞或风险？','项目 Token 额度还剩多少？','下一步优先推进什么？'] : ['为这个项目设计下一阶段的验证方案','如何评价项目的交付质量？','根据现有任务拟一份组会讨论提纲'];
  $('#main').innerHTML = heading(mode==='progress'?'项目进度，<em>随时问清楚</em>。':'围绕项目，<em>继续深入讨论</em>。',project.name, '<a class="button" href="#dashboard">返回项目总览</a>','PROJECT / CONVERSATION') +
    `<div id="project-chat-view" class="project-chat-layout"><aside class="card chat-projects"><span class="eyebrow">PROJECTS</span><h2>项目对话</h2>${state.projects.map(p=>`<a href="#chat/${encodeURIComponent(p.id)}/${mode}" class="chat-project-link ${p.id===projectId?'selected':''}" ${p.id===projectId?'aria-current="page"':''}>${esc(p.name)}<small>${p.members.length} 位成员 · ${compact(p.used)} Token</small></a>`).join('')}<p class="muted">每个项目独立保存对话，回答使用提问时的项目资料。</p></aside>
    <section class="card chat-workspace"><div class="chat-toolbar"><div class="chat-tabs"><a href="#chat/${encodeURIComponent(projectId)}/progress" class="${mode==='progress'?'selected':''}" ${mode==='progress'?'aria-current="page"':''}>进度问答</a><a href="#chat/${encodeURIComponent(projectId)}/discussion" class="${mode==='discussion'?'selected':''}" ${mode==='discussion'?'aria-current="page"':''}>项目问答</a></div><button class="text-button" id="chat-reload">刷新对话</button></div>
    <div id="chat-engine" class="chat-engine">正在读取对话…</div>
    <div id="chat-messages" class="chat-messages" role="log" aria-label="项目对话记录" aria-live="polite"></div>
    <div class="chat-compose"><div class="chat-prompts">${prompts.map(p=>`<button type="button" class="button small" data-chat-prompt="${esc(p)}">${esc(p)}</button>`).join('')}</div>
    <form id="project-chat-form"><label class="field"><span>${mode==='progress'?'询问项目进度、成员阻塞或资源情况':'输入项目问题，支持连续追问'}</span><textarea name="question" required maxlength="2000" rows="3" placeholder="${mode==='progress'?'例如：目前哪些验收项还缺少依据？':'例如：刚才提到的验证方案，具体应该怎么执行？'}">${esc(draft.text)}</textarea></label><div class="chat-send-row"><span class="muted">Enter 换行 · Ctrl / ⌘ + Enter 发送</span><button class="button primary" type="submit">发送问题</button></div></form><p id="chat-error" class="notice" role="alert" hidden></p></div></section></div>`;
  const root=$('#project-chat-view'), form=$('#project-chat-form',root), box=$('#chat-messages',root);
  let turns=[], loaded=false, timer;
  function controls() {
    const waiting=projectChatPending.has(key)||turns.some(t=>t.status==='pending');
    $('button[type=submit]',form).disabled=!loaded||waiting;
    $('button[type=submit]',form).textContent=waiting?'正在回答…':'发送问题';
    $$('[data-retry-turn]',root).forEach(b=>b.disabled=waiting);
  }
  function paint() {
    const atBottom=box.scrollHeight-box.scrollTop-box.clientHeight<100;
    box.innerHTML=turns.length ? turns.map(t=>`<article class="chat-turn"><div class="chat-question"><span class="eyebrow">我的问题 · ${stamp(t.created_at)}</span><p>${esc(t.question)}</p></div><div class="chat-answer"><div class="chat-answer-meta"><b>${t.engine==='llm'?'模型回答':'本地资料查询'}</b><span>${esc(t.model||'项目记录')} · ${stamp(t.context_at)}</span></div>${t.status==='complete'?`<div class="chat-answer-text">${esc(t.answer)}</div>${t.citations.length?`<details class="chat-citations"><summary>查看本次引用资料 · ${t.citations.length} 条</summary>${t.citations.map(c=>`<section><b>[${esc(c.id)}] ${esc(c.title)}</b><blockquote>${esc(c.quote)}</blockquote><details><summary>查看资料快照</summary><pre>${esc(c.text)}</pre></details></section>`).join('')}<p class="muted">引用可定位到本次资料快照，不代表结论已经独立核验。演示数据以来源说明为准。</p></details>`:''}`:t.status==='pending'?'<p class="muted" role="status">正在读取项目资料并生成回答…</p>':`<p class="notice">${esc(t.error||'回答未完成')}</p><button class="button small" data-retry-turn="${esc(t.id)}">重试这个问题</button>`}</div></article>`).join('') : '<div class="chat-welcome"><span>✦</span><h2>从这个项目的问题开始</h2><p>询问进展、查找阻塞，或讨论下一步方案。<br>回答与引用资料会随对话保留。</p></div>';
    if(atBottom||!loaded)box.scrollTop=box.scrollHeight;
    $$('[data-retry-turn]',root).forEach(button=>button.addEventListener('click',()=>{const t=turns.find(t=>t.id===button.dataset.retryTurn);send(t.question,t.request_id,false);}));
    controls();
  }
  async function load() {
    try {
      const data=await api(`/api/projects/${encodeURIComponent(projectId)}/chat?mode=${mode}`);
      if(!root.isConnected)return;
      turns=data.turns;
      $('#chat-engine',root).innerHTML=data.engine==='llm'?`<i class="dot"></i> 使用 ${esc(data.model)} · 会将当前项目资料发送给已配置的上游模型`:'本地资料查询 · 开放式问答与连续语义追问需先<a href="#upstream">接入并测试模型 ↗</a>';
      paint();loaded=true;controls();
      clearTimeout(timer);
      if(turns.some(t=>t.status==='pending')||projectChatPending.has(key))timer=setTimeout(()=>{if(root.isConnected)load();},2000);
    }catch(error){if(root.isConnected){$('#chat-error',root).hidden=false;$('#chat-error',root).textContent=error.message;}}
  }
  async function send(question, requestId, clearDraft) {
    if(projectChatPending.has(key))return;
    projectChatPending.add(key);controls();$('#chat-error',root).hidden=true;
    // Show the pending question immediately; the server preserves it if generation fails.
    const existing=turns.find(t=>t.request_id===requestId);
    if(existing)existing.status='pending';
    else turns.push({id:requestId,request_id:requestId,question,status:'pending',engine:'llm',model:null,created_at:new Date().toISOString(),context_at:null});
    paint();box.scrollTop=box.scrollHeight;
    try {
      await api(`/api/projects/${encodeURIComponent(projectId)}/chat`,{mode,question,request_id:requestId});
      if(clearDraft&&draft.text.trim()===question){draft.text='';draft.requestId=null;if(root.isConnected)form.elements.question.value='';}
    }catch(error){if(root.isConnected){$('#chat-error',root).hidden=false;$('#chat-error',root).textContent=error.message;}}
    finally{projectChatPending.delete(key);if(root.isConnected)await load();}
  }
  form.elements.question.addEventListener('input',()=>{draft.text=form.elements.question.value;draft.requestId=null;});
  form.addEventListener('submit',event=>{event.preventDefault();const question=form.elements.question.value.trim();if(!question)return;draft.requestId ||= crypto.randomUUID();send(question,draft.requestId,true);});
  form.elements.question.addEventListener('keydown',event=>{if(event.key==='Enter'&&(event.ctrlKey||event.metaKey)){event.preventDefault();if(!$('button[type=submit]',form).disabled)form.requestSubmit();}});
  $$('[data-chat-prompt]',root).forEach(button=>button.addEventListener('click',()=>{form.elements.question.value=button.dataset.chatPrompt;draft.text=form.elements.question.value;draft.requestId=null;form.elements.question.focus();}));
  $('#chat-reload',root).addEventListener('click',()=>{ $('#chat-error',root).hidden=true;load();});
  await load();
}
