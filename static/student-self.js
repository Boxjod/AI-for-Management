'use strict';
let studentKey='', clientId='', pendingPayload=null;
const element=id=>document.getElementById(id);
const notice=text=>{element('notice').textContent=text;};
async function studentApi(data) {
  const result=await fetch('/v1/student/quota-requests',{method:data?'POST':'GET',headers:{'Authorization':'Bearer '+studentKey,...(data?{'Content-Type':'application/json'}:{})},...(data?{body:JSON.stringify(data)}:{})});
  const json=await result.json();if(!result.ok)throw new Error(typeof json.error==='string'?json.error:'请求失败，请重新输入有效的学生 Key');return json;
}
async function refreshStudent(){
  const data=await studentApi();element('workspace').hidden=false;element('student').textContent=data.student;
  const project=element('project'), current=project.value;project.replaceChildren(new Option('个人预警额度 / 日常探索',''));
  data.projects.forEach(p=>project.add(new Option(p.name,p.id)));if([...project.options].some(o=>o.value===current))project.value=current;
  element('requests').replaceChildren();
  data.requests.forEach(r=>{const article=document.createElement('article');const title=document.createElement('h3');title.textContent=`${r.project_name||'个人预警额度'} · +${r.amount.toLocaleString()} Token · ${{pending:'待审批',approved:'已批准',rejected:'已拒绝'}[r.status]}`;const text=document.createElement('p');text.textContent=r.reason;const detail=document.createElement('small');detail.textContent=`${r.created_at} · ${r.decision_note||'等待老师处理'}`;article.append(title,text,detail);element('requests').append(article);});
}
element('connect').onsubmit=async e=>{e.preventDefault();studentKey=element('key').value.trim();element('key').value='';element('workspace').hidden=true;clientId='';pendingPayload=null;try{await refreshStudent();notice('已读取你的申请。');}catch(err){studentKey='';notice(err.message);}};
element('apply').onsubmit=async e=>{e.preventDefault();const button=e.submitter;button.disabled=true;const payload={project_id:element('project').value||null,amount:Number(element('amount').value),reason:element('reason').value};const packed=JSON.stringify(payload);if(pendingPayload!==packed){clientId=globalThis.crypto?.randomUUID?.()||`${Date.now()}-${Math.random().toString(36).slice(2)}`;pendingPayload=packed;}
  try{await studentApi({...payload,client_id:clientId});notice('申请已提交，请等待老师审批。');await refreshStudent();element('apply').reset();clientId='';pendingPayload=null;}catch(err){notice(err.message+'；网络恢复后可重试同一申请。');}finally{button.disabled=false;}};
element('refresh').onclick=async()=>{try{await refreshStudent();notice('审批结果已刷新。');}catch(err){notice(err.message);}};
element('disconnect').onclick=()=>{studentKey='';clientId='';pendingPayload=null;element('workspace').hidden=true;element('requests').replaceChildren();element('apply').reset();notice('已退出。');};
