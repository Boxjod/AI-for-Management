"""Self-contained, offline HTML presentation generated from saved records."""
import base64
import hashlib
from html import escape

SCRIPT = """const slides=[...document.querySelectorAll('.slide')];let index=0;
function show(n){index=Math.max(0,Math.min(slides.length-1,n));slides.forEach((s,i)=>{s.hidden=i!==index;s.setAttribute('aria-hidden',i!==index)});document.querySelector('#counter').textContent=(index+1)+' / '+slides.length;document.querySelector('#prev').disabled=index===0;document.querySelector('#next').disabled=index===slides.length-1;document.querySelector('#bar').style.width=((index+1)/slides.length*100)+'%';}
document.querySelector('#prev').onclick=()=>show(index-1);document.querySelector('#next').onclick=()=>show(index+1);
document.querySelector('#full').onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}catch(e){document.querySelector('#full').textContent='请在新窗口放映';}};
document.addEventListener('keydown',e=>{if(['ArrowRight','PageDown',' '].includes(e.key)){e.preventDefault();show(index+1)}if(['ArrowLeft','PageUp'].includes(e.key)){e.preventDefault();show(index-1)}if(e.key==='Home')show(0);if(e.key==='End')show(slides.length-1)});show(0);"""
SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()


def render_slides(data, created, engine):
    e = lambda value: escape(str(value or ''), quote=True)
    projects, tasks = data['projects'], data['tasks']
    budget = sum(p['budget'] for p in projects)
    total = data['usage_totals']['tokens']
    mode = '大模型分析已启用' if engine == 'llm' else '离线规则演示 · 非大模型分析'
    pages = []
    def page(kicker, title, body, cover=False):
        pages.append(f'<section class="slide {"cover" if cover else ""}" hidden><div class="kicker">{e(kicker)}</div><h1>{e(title)}</h1>{body}<div class="slide-foot">AI4M / TOKEN WORKSPACE<span>{e(created[:10])} · 本地工作空间</span></div></section>')
    page('RESEARCH GROUP / WEEKLY BRIEF', '让每一次探索，沉淀为进展。',
         f'<p class="lead">科研组会简报 · 基于项目额度、成员调用记录与已保存的分析结果</p><div class="stats"><div><strong>{len(projects)}</strong><span>研究项目</span></div><div><strong>{len(data["allocations"])}</strong><span>已分配学生</span></div><div><strong>{total:,}</strong><span>已用 Token / {budget:,} 总额度</span></div></div><p class="note">{e(mode)} · 包含标明来源的虚构演示 / 历史记录</p>', True)
    page('01 / RESOURCE OVERVIEW', '把资源，分配给正在发生的研究。', '<div class="project-grid">' + ''.join(
        f'<article><h2>{e(p["name"])}</h2><p>{e(p["description"])}</p><strong class="number">{p["used"]:,}</strong><p>已用 / {p["budget"]:,} Token</p><div class="meter"><i style="width:{min(100, p["used"] / max(p["budget"], 1) * 100)}%"></i></div><p>{len(p["members"])} 位学生 · 已分配 {p["allocated"]:,}</p></article>' for p in projects) + '</div>')
    for p in projects:
        members = [t for t in tasks if t['id'] in {m['task_id'] for m in p['members']}]
        blocks = []
        for t in members:
            a = t['assessment'] or {'progress': 0, 'criteria': [], 'issues': [], 'engine': 'offline'}
            accepted = [c for c in a['criteria'] if c['status'] == 'pass']
            blocks.append(f'<article><div class="person">{e(t["student"])} <span>{e(t["role"])}</span></div><h2>{e(t["title"])}</h2><p class="number">{a["progress"]}% <small>依据覆盖率</small></p><p>{" · ".join(e(c["title"]) for c in accepted) or "等待可采纳的信息"}</p><p class="note">本次结果：{"大模型" if a["engine"] == "llm" else "离线规则"}</p><details><summary>展开采纳依据 · {len(accepted)} 项</summary>' + ''.join(f'<blockquote>{e(c["quote"])}<small>引用 {e(c["evidence_id"])} · {e(c["reason"])}</small></blockquote>' for c in accepted) + '</details></article>')
        # Keep each slide readable even when a project has many members.
        for start in range(0, max(1, len(blocks)), 2):
            page('PROJECT / ' + p['name'], p['name'] + (' · 续' if start else ''), '<div class="project-grid">' + ''.join(blocks[start:start+2]) + ('<p>尚未分配学生。</p>' if not blocks else '') + '</div>')
    issues = [(t, issue) for t in tasks if t['assessment'] for issue in t['assessment']['issues']]
    for start in range(0, max(1, len(issues)), 4):
        page('DISCUSSION / NEXT STEPS', '本次组会，需要讨论什么？', '<div class="discussion">' + ''.join(
            f'<article><span>{i+start+1:02}</span><div><h2>{e(t["student"])} · {e(issue["title"])}</h2><p>{e(issue["action"])}</p></div></article>'
            for i, (t, issue) in enumerate(issues[start:start+4])) + ('<p>当前没有待协调事项。</p>' if not issues else '') + '</div>')
    page('SOURCE / TRACEABILITY', '信息来自日常使用，依据始终可追溯。',
         f'<div class="stats"><div><strong>{data["usage_totals"]["requests"]}</strong><span>已记录用量条目</span></div><div><strong>{data["usage_totals"]["with_content"]}</strong><span>含输入输出正文</span></div></div><p class="lead">调用记录 → 自动分析 → 采纳依据 → 项目简报</p><p>只有 Token 计数的记录用于统计资源；含输入输出正文的记录才会触发内容分析。模型建议不代表实验已经执行。</p><p class="note">{e(mode)}。采纳数指验收项中有原文支持的条目数，引用可定位不代表已独立复现实验。本简报为生成时的快照；额度为管理账本，尚未强制限制上游调用。</p>')
    return '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>AI4M · 组会简报</title><style>' + STYLE + '</style></head><body><main>' + ''.join(pages) + '</main><nav aria-label="演示控制"><span class="hint">← → 翻页</span><button id="prev" aria-label="上一页">←</button><span id="counter" aria-live="polite"></span><button id="next" aria-label="下一页">→</button><button id="full">全屏放映</button></nav><div class="bar" id="bar"></div><script>' + SCRIPT + '</script></body></html>'


STYLE = """
*{box-sizing:border-box}body{margin:0;font-family:'Segoe UI','Microsoft YaHei',sans-serif;color:#203c39;background:#edf1ee}main{min-height:calc(100vh - 65px)}.slide{position:relative;min-height:calc(100vh - 65px);padding:6vh 7vw 80px;background:#f8faf7}.slide[hidden]{display:none}.cover{background:radial-gradient(ellipse at 95% 10%,#dce9bf,transparent 55%),#f1f5ed}.kicker{font-size:12px;letter-spacing:3px;color:#67806e}h1{font-size:clamp(26px,4vw,56px);font-weight:600;line-height:1.35;letter-spacing:-1px;margin:25px 0 30px}h2{font-size:clamp(17px,2vw,25px);font-weight:600;margin:10px 0}.lead{font-size:clamp(16px,2vw,24px);max-width:900px;color:#61756a;line-height:1.9}p{line-height:1.8;color:#64776d;font-size:15px}.note{font-size:12px;color:#7b887f;margin-top:22px}.stats{display:flex;gap:8vw;margin:45px 0;flex-wrap:wrap}.stats strong{display:block;font-size:clamp(30px,5vw,64px);font-weight:500;letter-spacing:-2px}.stats span{display:block;font-size:13px;color:#7b8b80;margin-top:8px}.project-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:24px}.project-grid article{background:#fff;border:1px solid #e1e8de;border-radius:16px;padding:26px;min-width:0}.number{font-size:34px;color:#244c3d;margin:22px 0 0;display:block}.number small{font-size:13px;color:#789083}.meter{height:7px;background:#eaf0e7;border-radius:7px;overflow:hidden}.meter i{display:block;height:100%;background:#8daa73}.person{color:#4f785c}.person span{font-size:12px;margin-left:12px;color:#849388}details{border-top:1px solid #e9eee5;padding-top:14px;margin-top:18px}summary{cursor:pointer;font-size:13px;color:#657f6b}blockquote{margin:15px 0;font-size:14px;line-height:1.9;overflow-wrap:anywhere}blockquote small{display:block;color:#98a494;font-size:11px}.slide-foot{position:absolute;bottom:25px;left:7vw;right:7vw;display:flex;justify-content:space-between;gap:12px;font-size:10px;letter-spacing:1px;color:#95a18f}.discussion article{display:flex;gap:22px;padding:12px 0;border-bottom:1px solid #e1e8dd}.discussion article>span{font-size:25px;color:#9aaa8e;margin-top:8px}.discussion h2{font-size:19px}.discussion p{margin:6px 0 12px}nav{height:65px;padding:10px 7vw;display:flex;gap:20px;align-items:center;justify-content:flex-end;background:#fff;border-top:1px solid #e1e7dc}.hint{margin-right:auto;color:#899481;font-size:12px}button{background:#f2f5ee;border:1px solid #dfe6d9;border-radius:7px;padding:8px 16px;color:#4a674d;cursor:pointer}button:disabled{opacity:.3;cursor:default}button:focus-visible,summary:focus-visible{outline:3px solid #7d985b;outline-offset:3px}#counter{font-size:12px;color:#6f826d}.bar{height:3px;background:#88a45e;position:fixed;bottom:0;transition:width .2s}@media(max-width:600px){.slide{padding:35px 22px 90px}.stats{gap:25px;margin:28px 0}.project-grid{grid-template-columns:1fr}.slide-foot{left:22px;right:22px;font-size:9px}.hint{display:none}nav{gap:12px;padding:10px 20px;justify-content:center}}@media print{.slide[hidden]{display:block}.slide{break-after:page;min-height:100vh}nav,.bar{display:none}details{display:block}}
"""
