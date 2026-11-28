'use strict';
const upstreamProtocols = {chat:'OpenAI Chat Completions',responses:'OpenAI Responses',anthropic:'Anthropic Messages',gemini:'Gemini generateContent'};
const upstreamFamilies = {openai:'OpenAI 兼容',anthropic:'Anthropic',gemini:'Gemini'};

async function renderUpstream() {
  $('#main').innerHTML = heading('接入模型，<em>验证可用性</em>。','面向老师与实验室管理员：配置上游服务，查看模型，验证真实调用。','','UPSTREAM / CONNECTION') +
    '<div id="upstream-workspace" aria-live="polite"><div class="card empty">正在读取上游配置…</div></div>';
  const root = $('#upstream-workspace');
  try {
    const config = await api('/api/upstream');
    if (root.isConnected) drawUpstream(root, config);
  } catch (error) {
    if (root.isConnected) root.innerHTML = `<div class="notice" role="alert">${esc(error.message)} <button class="button small" id="retry-upstream">重新加载</button></div>`;
    $('#retry-upstream')?.addEventListener('click', renderUpstream);
  }
}

function drawUpstream(root, initial) {
  let config = initial, busy = false, dirty = false;
  root.innerHTML = `<div class="upstream-grid">
    <section class="card upstream-panel"><span class="eyebrow">01 / CONNECTION</span><h2>上游服务</h2>
      <form id="upstream-config" autocomplete="off">
        <label class="field"><span>上游 URL</span><input name="base_url" type="url" required maxlength="2000" placeholder="https://api.example.com/v1" value="${esc(config.base_url || '')}"></label>
        <p class="muted upstream-help">支持服务根地址、API 基础地址或完整的聊天接口地址。</p>
        <label class="field"><span>API Key</span><input name="api_key" type="password" autocomplete="new-password" maxlength="4096" ${config.configured?'':'required'} placeholder="${config.configured?'已保存；留空保留现有密钥':'填写上游 API Key'}"></label>
        <p class="muted upstream-help">密钥仅保存在本机服务端，不回显到页面。更换 URL 时需重新填写密钥。</p>
        <div class="upstream-actions"><button class="button primary" type="submit">保存并检测</button><button class="button" type="button" id="upstream-discover">重新检测</button></div>
      </form><p id="upstream-status" class="muted" role="status"></p>
    </section>
    <section class="card upstream-panel"><span class="eyebrow">02 / SMOKE TEST</span><h2>模型冒烟测试</h2>
      <form id="upstream-smoke">
        <label class="field"><span>模型 ID（可从列表选择或手动填写）</span><input name="model" list="upstream-model-options" required maxlength="300" placeholder="例如 gpt-4.1-mini" value="${esc(config.smoke?.model || '')}"><datalist id="upstream-model-options"></datalist></label>
        <label class="field"><span>通信方式</span><select name="protocol"><option value="auto">自动尝试兼容接口</option>${Object.entries(upstreamProtocols).map(([id,name])=>`<option value="${id}">${name}</option>`).join('')}</select></label>
        <p class="muted upstream-help">发送“Reply with only OK.”验证文本生成，最多输出 64–128 Token。自动模式可能尝试多个接口，调用会消耗上游额度。</p>
        <button class="button primary" type="submit">运行冒烟测试</button>
      </form>
    </section>
  </div><div id="upstream-error" role="alert"></div><div id="upstream-results"></div>`;
  const form = $('#upstream-config',root), smokeForm = $('#upstream-smoke',root);
  const statusLine = $('#upstream-status',root);
  function controls() {
    $$('input,select,button',root).forEach(el=>el.disabled=busy);
    $('#upstream-discover',root).disabled=busy||dirty||!config.configured;
    $('button[type=submit]',smokeForm).disabled=busy||dirty||!config.configured;
  }
  function results() {
    const attempts = config.discovery?.attempts || [];
    const models = [...new Set(attempts.filter(a=>a.ok).flatMap(a=>a.models))].sort();
    $('#upstream-model-options',root).innerHTML=models.map(m=>`<option value="${esc(m)}"></option>`).join('');
    if (!smokeForm.elements.model.value && models.length) smokeForm.elements.model.value=models[0];
    const test = config.smoke;
    $('#upstream-results',root).innerHTML = `${test?`<section class="card upstream-panel upstream-test-result"><div class="section-heading"><h2>最近一次冒烟测试</h2><span class="status ${test.ok?'complete':'review'}">${test.ok?'测试通过':'测试未通过'}</span></div><p>${esc(test.model)} · ${stamp(test.checked_at)}</p>${test.ok?`<p>通信方式：${esc(upstreamProtocols[test.result.protocol])} · 耗时 ${fmt(test.result.latency_ms)} ms</p><pre class="upstream-output">${esc(test.result.output)}</pre><details><summary>查看 Token 用量</summary><pre class="upstream-output">${esc(JSON.stringify(test.result.usage,null,2))}</pre></details>`:''}${upstreamAttemptTable(test.attempts,true)}</section>`:''}
      <section class="card upstream-panel"><div class="section-heading"><div><span class="eyebrow">DISCOVERY / MODELS</span><h2>通信探测与模型列表</h2></div><span class="muted">${models.length} 个模型</span></div>
      <p class="muted">${config.discovery?`检测时间：${stamp(config.discovery.checked_at)}。`:'保存后自动检测。'}列表接口通过只表示可读取目录；生成接口和模型权限以冒烟测试为准。未提供列表的服务也可以手动填写模型 ID 测试。</p>
      ${attempts.length?upstreamAttemptTable(attempts,false):''}
      ${attempts.some(a=>a.truncated)?'<p class="notice">上游列表有后续分页，当前展示首批模型；其他模型可手动输入 ID 测试。</p>':''}
      <label class="field"><span>搜索模型</span><input id="upstream-model-search" type="search" placeholder="按模型名称筛选"></label>
      <div id="upstream-model-list"></div></section>`;
    function modelList() {
      const query=$('#upstream-model-search',root).value.toLowerCase();
      const matches=models.filter(m=>m.toLowerCase().includes(query));
      $('#upstream-model-list',root).innerHTML = matches.length ? `<div class="upstream-models">${matches.slice(0,200).map(m=>`<button class="upstream-model" type="button" data-model="${esc(m)}"><b>${esc(m)}</b><span>${test?.ok&&test.model===m?'最近测试通过':'上游已列出 · 待验证'}</span></button>`).join('')}</div>${matches.length>200?'<p class="muted">展示前 200 项，请搜索缩小范围。</p>':''}` : '<p class="muted upstream-empty">暂无匹配模型，可在冒烟测试中手动填写模型 ID。</p>';
      $$('.upstream-model',root).forEach(button=>button.addEventListener('click',()=>{smokeForm.elements.model.value=button.dataset.model;smokeForm.elements.model.focus();}));
      controls();
    }
    $('#upstream-model-search',root).addEventListener('input',modelList);
    modelList();
  }
  async function run(message, action) {
    if(busy)return;
    busy=true;controls();statusLine.textContent=message;$('#upstream-error',root).textContent='';
    try {await action();results();}
    catch(error){results();$('#upstream-error',root).innerHTML=`<p class="notice">${esc(error.message)}</p>`;statusLine.textContent='操作未完成，请查看错误说明。';}
    finally{busy=false;controls();}
  }
  async function discover() {
    config=await api('/api/upstream/discover',{revision:config.revision});
    statusLine.textContent=config.discovery.ok?'模型目录检测完成，请选择模型验证生成接口。':'未获取模型目录；可手动填写模型 ID 进行测试。';
  }
  form.addEventListener('input',()=>{dirty=true;statusLine.textContent='配置有未保存修改，请保存后再测试。';controls();});
  form.addEventListener('submit',event=>{
    event.preventDefault();
    const data=Object.fromEntries(new FormData(form));
    run('正在保存配置并探测模型目录…',async()=>{
      config=await api('/api/upstream',{...data,revision:config.revision});
      dirty=false;form.elements.api_key.value='';form.elements.api_key.required=false;form.elements.api_key.placeholder='已保存；留空保留现有密钥';form.elements.base_url.value=config.base_url;
      await discover();
    });
  });
  $('#upstream-discover',root).addEventListener('click',()=>run('正在探测模型目录…',discover));
  smokeForm.addEventListener('submit',event=>{
    event.preventDefault();
    const data=Object.fromEntries(new FormData(smokeForm));
    run('正在发送真实测试请求，请稍候…',async()=>{
      config=await api('/api/upstream/smoke',{...data,revision:config.revision});
      statusLine.textContent=config.smoke.ok?'模型调用成功，已确认通信方式。':'模型测试未通过，请查看各接口的测试结果。';
    });
  });
  statusLine.textContent=config.configured?'配置已保存。':'填写上游地址和密钥后开始。';
  results();controls();
}

function upstreamAttemptTable(attempts, smoke) {
  return `<div class="table-scroll upstream-attempts"><table><thead><tr><th>${smoke?'生成接口':'模型目录接口'}</th><th>结果</th><th>耗时</th></tr></thead><tbody>${attempts.map(a=>`<tr><td><b>${esc(smoke?upstreamProtocols[a.protocol]:upstreamFamilies[a.family])}</b><small>${esc(a.base_url)}</small></td><td><span class="status ${a.ok?'complete':'review'}">${a.ok?(smoke?'生成成功':'目录可读'):'未通过'}</span><small>${a.http_status?'HTTP '+a.http_status+' · ':''}${esc(a.ok?(smoke?'收到文本回复':a.models.length+' 个模型'):a.error)}</small></td><td>${fmt(a.latency_ms)} ms</td></tr>`).join('')}</tbody></table></div>`;
}
