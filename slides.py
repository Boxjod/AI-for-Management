"""Self-contained, offline HTML presentation generated from saved records."""
import base64
import hashlib
from html import escape

SCRIPT = """const slides=[...document.querySelectorAll('.slide')];let index=0;const full=document.querySelector('#full');
function show(n){index=Math.max(0,Math.min(slides.length-1,n));slides.forEach((s,i)=>{s.hidden=i!==index;s.setAttribute('aria-hidden',i!==index)});document.querySelector('#counter').textContent=(index+1)+' / '+slides.length;document.querySelector('#prev').disabled=index===0;document.querySelector('#next').disabled=index===slides.length-1;document.querySelector('#bar').style.width=((index+1)/slides.length*100)+'%';}
document.querySelector('#prev').onclick=()=>show(index-1);document.querySelector('#next').onclick=()=>show(index+1);
full.onclick=async()=>{try{if(document.fullscreenElement)await document.exitFullscreen();else await document.documentElement.requestFullscreen();}catch(e){full.textContent=full.dataset.fallback;}};
document.addEventListener('keydown',e=>{if(['ArrowRight','PageDown',' '].includes(e.key)){e.preventDefault();show(index+1)}if(['ArrowLeft','PageUp'].includes(e.key)){e.preventDefault();show(index-1)}if(e.key==='Home')show(0);if(e.key==='End')show(slides.length-1)});show(0);"""
SCRIPT_HASH = base64.b64encode(hashlib.sha256(SCRIPT.encode()).digest()).decode()

# Slide copy. Every key must exist in both languages; business data (names, quotes) is never translated.
TEXT = {
    'zh': {
        'html_lang': 'zh-CN', 'title': 'AI4PM · 组会简报', 'foot': '本地工作空间',
        'mode_llm': '大模型分析已启用', 'mode_offline': '离线规则演示 · 非大模型分析',
        'cover_kicker': 'RESEARCH GROUP / WEEKLY BRIEF', 'cover_title': '让每一次探索，沉淀为进展。',
        'cover_lead': '科研组会简报 · 基于项目额度、成员调用记录与已保存的分析结果',
        'projects': '研究项目', 'students': '已分配学生', 'used_of': '已用 Token / {budget} 总额度',
        'cover_note': '包含标明来源的虚构演示 / 历史记录',
        'overview_kicker': '01 / RESOURCE OVERVIEW', 'overview_title': '把资源，分配给正在发生的研究。',
        'used_line': '已用 / {budget} Token', 'project_line': '{count} 位学生 · 已分配 {allocated}',
        'coverage': '确认进度', 'waiting': '等待核验', 'result': '本次结果：{engine}',
        'engine_llm': '大模型', 'engine_offline': '离线规则', 'expand': '展开核验依据 · {count} 项',
        'citation': '材料 {id} · 原始记录 {record_ref} · {reason}', 'continued': ' · 续', 'no_students': '尚未分配学生。',
        'discussion_kicker': 'DISCUSSION / NEXT STEPS', 'discussion_title': '本次组会，需要讨论什么？',
        'no_issues': '当前没有待协调事项。',
        'source_kicker': 'SOURCE / TRACEABILITY', 'source_title': '信息来自日常使用，依据始终可追溯。',
        'requests': '已记录用量条目', 'with_content': '含输入输出正文', 'pipeline': '材料录入 → 评审建议 → 核对原始记录 → 项目简报',
        'source_body': '确认进度按已核验验收项的权重计算。展开验收项可查看对应的材料和核对依据。',
        'source_note': '简报保存生成时的核验状态。项目额度用于管理账本。',
        'nav': '演示控制', 'hint': '← → 翻页', 'prev': '上一页', 'next': '下一页', 'full': '全屏放映', 'full_fallback': '请在新窗口放映',
        'result_failed': '本次建议生成失败。',
        'result_saved': '已保存的核验结果。',
    },
    'en': {
        'html_lang': 'en', 'title': 'AI4PM · Meeting Brief', 'foot': 'Local workspace',
        'mode_llm': 'LLM analysis enabled', 'mode_offline': 'Offline rules demo · not LLM analysis',
        'cover_kicker': 'RESEARCH GROUP / WEEKLY BRIEF', 'cover_title': 'Turn every exploration into progress.',
        'cover_lead': 'Research meeting brief · built from project budgets, member call records and saved analysis',
        'projects': 'Projects', 'students': 'Students assigned', 'used_of': 'Tokens used / {budget} budget',
        'cover_note': 'Includes clearly labelled fictional demo / historical records',
        'overview_kicker': '01 / RESOURCE OVERVIEW', 'overview_title': 'Resources for the research happening now.',
        'used_line': 'used / {budget} tokens', 'project_line': '{count} students · {allocated} allocated',
        'coverage': 'Confirmed progress', 'waiting': 'Awaiting verification', 'result': 'This run: {engine}',
        'engine_llm': 'LLM', 'engine_offline': 'offline rules', 'expand': 'Show verified evidence · {count}',
        'citation': 'Material {id} · Original record {record_ref} · {reason}', 'continued': ' · cont.', 'no_students': 'No students assigned yet.',
        'discussion_kicker': 'DISCUSSION / NEXT STEPS', 'discussion_title': 'What should we discuss today?',
        'no_issues': 'Nothing needs coordination right now.',
        'source_kicker': 'SOURCE / TRACEABILITY', 'source_title': 'Everyday use is the source — and every claim is traceable.',
        'requests': 'Usage records', 'with_content': 'With input / output content', 'pipeline': 'Material submission → review suggestions → original-record verification → project brief',
        'source_body': 'Confirmed progress uses the weights of verified criteria. Expand a criterion to inspect its materials and verification records.',
        'source_note': 'This brief preserves verification results at generation time. Project quotas are management budgets.',
        'nav': 'Presentation controls', 'hint': '← → to navigate', 'prev': 'Previous slide', 'next': 'Next slide', 'full': 'Fullscreen', 'full_fallback': 'Open in a new window to present',
        'result_failed': 'Suggestion generation failed this run.',
        'result_saved': 'Saved verification results.',
    },
}


def render_slides(data, created, engine, lang='zh', theme='dark'):
    T = TEXT[lang if lang in TEXT else 'zh']
    theme = theme if theme in ('dark', 'light') else 'dark'
    e = lambda value: escape(str(value or ''), quote=True)
    projects, tasks = data['projects'], data['tasks']
    budget = sum(p['budget'] for p in projects)
    total = data['usage_totals']['tokens']
    mode = T['mode_llm'] if engine == 'llm' else T['mode_offline']
    pages = []
    def page(kicker, title, body, cover=False):
        pages.append(f'<section class="slide {"cover" if cover else ""}" hidden><div class="kicker">{e(kicker)}</div><h1>{e(title)}</h1>{body}<div class="slide-foot">AI4PM / TOKEN WORKSPACE<span>{e(created[:10])} · {e(T["foot"])}</span></div></section>')
    page(T['cover_kicker'], T['cover_title'],
         f'<p class="lead">{e(T["cover_lead"])}</p><div class="stats"><div><strong>{len(projects)}</strong><span>{e(T["projects"])}</span></div><div><strong>{len({a["task_id"] for a in data["allocations"]})}</strong><span>{e(T["students"])}</span></div><div><strong>{total:,}</strong><span>{e(T["used_of"].format(budget=format(budget, ",")))}</span></div></div><p class="note">{e(mode)} · {e(T["cover_note"])}</p>', True)
    page(T['overview_kicker'], T['overview_title'], '<div class="project-grid">' + ''.join(
        f'<article><h2>{e(p["name"])}</h2><p>{e(p["description"])}</p><strong class="number">{p["used"]:,}</strong><p>{e(T["used_line"].format(budget=format(p["budget"], ",")))}</p><div class="meter"><i style="width:{min(100, p["used"] / max(p["budget"], 1) * 100)}%"></i></div><p>{e(T["project_line"].format(count=len(p["members"]), allocated=format(p["allocated"], ",")))}</p></article>' for p in projects) + '</div>')
    for p in projects:
        members = [{**t,**m,'id':t['id']} for m in p['members'] for t in tasks if t['id']==m['task_id']]
        blocks = []
        for t in members:
            a = t['assessment'] or {'progress': 0, 'criteria': [], 'issues': [], 'engine': 'offline'}
            accepted = [c for c in a['criteria'] if c['status'] == 'pass']
            result_label = T['result_failed'] if t.get('assessment_error') else T['result_saved']
            assessed_at = f' · {e(t["assessed_at"])}' if t.get('assessed_at') else ''
            blocks.append(f'<article><div class="person">{e(t["student"])} <span>{e(t["role"])}</span></div><h2>{e(t["title"])}</h2><p class="number">{a["progress"]}% <small>{e(T["coverage"])}</small></p><p>{" · ".join(e(c["title"]) for c in accepted) or e(T["waiting"])}</p><p class="note">{result_label}{assessed_at}</p><details><summary>{e(T["expand"].format(count=len(accepted)))}</summary>' + ''.join(f'<blockquote>{e(c["quote"])}<small>{e(T["citation"].format(id=c["evidence_id"], record_ref=c["record_ref"], reason=c["reason"]))}</small></blockquote>' for c in accepted) + '</details></article>')
        # Keep each slide readable even when a project has many members.
        for start in range(0, max(1, len(blocks)), 2):
            page('PROJECT / ' + p['name'], p['name'] + (T['continued'] if start else ''), '<div class="project-grid">' + ''.join(blocks[start:start+2]) + (f'<p>{e(T["no_students"])}</p>' if not blocks else '') + '</div>')
    issues = [({**t,**m}, issue) for p in projects for m in p['members'] for t in tasks
              if t['id']==m['task_id'] and m.get('assessment') for issue in m['assessment']['issues']]
    for start in range(0, max(1, len(issues)), 4):
        page(T['discussion_kicker'], T['discussion_title'], '<div class="discussion">' + ''.join(
            f'<article><span>{i+start+1:02}</span><div><h2>{e(t["student"])} · {e(issue["title"])}</h2><p>{e(issue["action"])}</p></div></article>'
            for i, (t, issue) in enumerate(issues[start:start+4])) + (f'<p>{e(T["no_issues"])}</p>' if not issues else '') + '</div>')
    page(T['source_kicker'], T['source_title'],
         f'<div class="stats"><div><strong>{data["usage_totals"]["requests"]}</strong><span>{e(T["requests"])}</span></div><div><strong>{data["usage_totals"]["with_content"]}</strong><span>{e(T["with_content"])}</span></div></div><p class="lead">{e(T["pipeline"])}</p><p>{e(T["source_body"])}</p><p class="note">{e(mode)} · {e(T["source_note"])}</p>')
    return (f'<!doctype html><html lang="{T["html_lang"]}" data-theme="{theme}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(T["title"])}</title><style>' + STYLE + '</style></head><body><main>' + ''.join(pages)
            + f'</main><nav aria-label="{e(T["nav"])}"><span class="hint">{e(T["hint"])}</span><button id="prev" aria-label="{e(T["prev"])}">←</button><span id="counter" aria-live="polite"></span><button id="next" aria-label="{e(T["next"])}">→</button><button id="full" data-fallback="{e(T["full_fallback"])}">{e(T["full"])}</button></nav><div class="bar" id="bar"></div><script>' + SCRIPT + '</script></body></html>')


STYLE = """
:root{color-scheme:dark;--grad:linear-gradient(90deg,#59dbee,#a78bfa 52%,#fc73bf);--line:rgba(255,255,255,.09)}
*{box-sizing:border-box}body{margin:0;font-family:Inter,-apple-system,BlinkMacSystemFont,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;color:#d4d4d8;background:#08080b;-webkit-font-smoothing:antialiased}main{min-height:calc(100vh - 65px)}
.slide{position:relative;min-height:calc(100vh - 65px);padding:6vh 7vw 80px;overflow:hidden;background:radial-gradient(640px 380px at 8% -10%,rgba(89,219,238,.12),transparent 70%),radial-gradient(700px 420px at 100% 0%,rgba(252,115,191,.1),transparent 70%),#08080b}
.slide:before{content:'';position:absolute;inset:0;pointer-events:none;background-image:linear-gradient(rgba(255,255,255,.035) 1px,transparent 1px),linear-gradient(90deg,rgba(255,255,255,.035) 1px,transparent 1px);background-size:56px 56px;-webkit-mask-image:radial-gradient(ellipse 70% 60% at 60% 0%,#000 15%,transparent 75%);mask-image:radial-gradient(ellipse 70% 60% at 60% 0%,#000 15%,transparent 75%)}
.slide>*{position:relative;z-index:1}.slide-foot{position:absolute}.slide[hidden]{display:none}
.cover:after{content:'';position:absolute;z-index:0;right:-6vw;top:50%;width:min(46vw,720px);aspect-ratio:1;border-radius:50%;background:conic-gradient(from 0deg,#59dbee,#a78bfa,#fc73bf,#59dbee);filter:blur(90px);opacity:.38;transform:translateY(-50%);animation:orb 36s linear infinite;pointer-events:none}
@keyframes orb{to{transform:translateY(-50%) rotate(360deg)}}@media(prefers-reduced-motion:reduce){.cover:after{animation:none}}
.cover{background:radial-gradient(800px 520px at 100% 0%,rgba(252,115,191,.2),transparent 65%),radial-gradient(700px 480px at 0% 100%,rgba(89,219,238,.16),transparent 65%),#08080b}
.cover h1{background:linear-gradient(180deg,#fff 30%,#a1a1aa);-webkit-background-clip:text;background-clip:text;color:transparent}
.kicker{display:inline-flex;align-items:center;gap:10px;font-size:12px;letter-spacing:3px;color:#a1a1aa;border:1px solid var(--line);border-radius:999px;padding:6px 16px 6px 12px;background:rgba(255,255,255,.03)}.kicker:before{content:'';width:7px;height:7px;border-radius:50%;background:var(--grad)}
h1{font-size:clamp(26px,4vw,58px);font-weight:600;line-height:1.3;letter-spacing:-1.5px;margin:26px 0 30px;color:#fff}h2{font-size:clamp(17px,2vw,25px);font-weight:600;margin:10px 0;color:#f4f4f5}
.lead{font-size:clamp(16px,2vw,24px);max-width:900px;color:#a1a1aa;line-height:1.8}p{line-height:1.8;color:#a1a1aa;font-size:15px}.note{font-size:12px;color:#71717a;margin-top:22px}
.stats{display:flex;gap:0;margin:45px 0;flex-wrap:wrap}.stats>div{padding:0 4vw}.stats>div:first-child{padding-left:0}.stats>div+div{border-left:1px solid var(--line)}.stats strong{display:block;font-size:clamp(30px,5vw,64px);font-weight:600;letter-spacing:-2px;color:#fff;font-variant-numeric:tabular-nums}.stats span{display:block;font-size:13px;color:#a1a1aa;margin-top:8px;letter-spacing:.5px}
.project-grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:24px}.project-grid article{position:relative;background:linear-gradient(180deg,rgba(255,255,255,.05),rgba(255,255,255,.018));border:1px solid var(--line);border-radius:20px;padding:26px;min-width:0;overflow:hidden}.project-grid article:before{content:'';position:absolute;inset:0 0 auto;height:1px;background:var(--grad);opacity:.7}
.number{font-size:36px;font-weight:600;color:#fff;margin:22px 0 0;display:block;letter-spacing:-1px;font-variant-numeric:tabular-nums}.number small{font-size:13px;color:#71717a;font-weight:400;letter-spacing:0}
.meter{height:7px;background:rgba(255,255,255,.07);border-radius:999px;overflow:hidden}.meter i{display:block;height:100%;background:var(--grad);border-radius:999px;box-shadow:0 0 14px rgba(167,139,250,.55)}
.person{color:#59dbee;font-weight:500}.person span{font-size:12px;margin-left:12px;color:#71717a;font-weight:400}
details{border-top:1px solid var(--line);padding-top:14px;margin-top:18px}summary{cursor:pointer;font-size:13px;color:#a1a1aa}summary:hover{color:#fff}
blockquote{margin:15px 0;padding:10px 14px;font-size:14px;line-height:1.8;overflow-wrap:anywhere;color:#e4e4e7;background:rgba(255,255,255,.03);border-left:2px solid #a78bfa;border-radius:0 10px 10px 0}blockquote small{display:block;color:#71717a;font-size:11px;margin-top:4px}
.slide-foot{bottom:25px;left:7vw;right:7vw;display:flex;justify-content:space-between;gap:12px;font-size:10px;letter-spacing:1.5px;color:#52525b}
.discussion article{display:flex;gap:22px;padding:14px 0;border-bottom:1px solid var(--line)}.discussion article>span{font-size:26px;font-weight:600;margin-top:6px;background:var(--grad);-webkit-background-clip:text;background-clip:text;color:transparent;font-variant-numeric:tabular-nums}.discussion h2{font-size:19px}.discussion p{margin:6px 0 12px}
nav{height:65px;padding:10px 7vw;display:flex;gap:14px;align-items:center;justify-content:flex-end;background:rgba(12,12,16,.9);border-top:1px solid var(--line)}.hint{margin-right:auto;color:#71717a;font-size:12px}
button{background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.15);border-radius:999px;padding:7px 18px;color:#f4f4f5;cursor:pointer;font:inherit;transition:background .2s}button:hover{background:rgba(255,255,255,.1)}#full{background:#fafafa;color:#09090b;border-color:#fafafa;font-weight:600}button:disabled{opacity:.3;cursor:default}button:focus-visible,summary:focus-visible{outline:2px solid #59dbee;outline-offset:3px}
#counter{font-size:12px;color:#a1a1aa;font-variant-numeric:tabular-nums;min-width:44px;text-align:center}.bar{height:3px;background:var(--grad);position:fixed;bottom:0;transition:width .25s;box-shadow:0 0 12px rgba(167,139,250,.7)}
@keyframes up{from{opacity:0;translate:0 28px}}@keyframes blurin{from{opacity:0;translate:0 .4em;filter:blur(14px)}}@keyframes grow{from{scale:0 1}}
.slide:not([hidden]) .kicker{animation:up .6s cubic-bezier(.16,1,.3,1) backwards}
.slide:not([hidden]) h1{animation:blurin 1s cubic-bezier(.16,1,.3,1) .08s backwards}
.slide:not([hidden]) h1~p,.slide:not([hidden]) .stats>div,.slide:not([hidden]) .project-grid>*,.slide:not([hidden]) .discussion>*{animation:up .8s cubic-bezier(.16,1,.3,1) .3s backwards}
.slide:not([hidden]) .stats>div:nth-child(2),.slide:not([hidden]) .project-grid>:nth-child(2),.slide:not([hidden]) .discussion>:nth-child(2){animation-delay:.4s}
.slide:not([hidden]) .stats>div:nth-child(3),.slide:not([hidden]) .project-grid>:nth-child(3),.slide:not([hidden]) .discussion>:nth-child(3){animation-delay:.5s}
.slide:not([hidden]) .discussion>:nth-child(4){animation-delay:.6s}
.slide:not([hidden]) .meter i{animation:grow 1.3s cubic-bezier(.16,1,.3,1) .6s backwards;transform-origin:0 50%}
@media(prefers-reduced-motion:reduce){.slide *{animation:none!important}}
@media(max-width:600px){.slide{padding:35px 22px 90px}.stats{gap:25px 0;margin:28px 0}.stats>div{padding:0 18px}.project-grid{grid-template-columns:1fr}.slide-foot{left:22px;right:22px;font-size:9px}.hint{display:none}nav{gap:12px;padding:10px 20px;justify-content:center}}
[data-theme=light]{color-scheme:light;--line:rgba(24,24,27,.1)}
[data-theme=light] body{color:#3f3f46;background:#f7f7f9}
[data-theme=light] .slide{background:radial-gradient(640px 380px at 8% -10%,rgba(8,145,178,.1),transparent 70%),radial-gradient(700px 420px at 100% 0%,rgba(219,39,119,.08),transparent 70%),#f7f7f9}
[data-theme=light] .cover{background:radial-gradient(800px 520px at 100% 0%,rgba(219,39,119,.12),transparent 65%),radial-gradient(700px 480px at 0% 100%,rgba(8,145,178,.12),transparent 65%),#f7f7f9}
[data-theme=light] .slide:before{background-image:linear-gradient(rgba(24,24,27,.05) 1px,transparent 1px),linear-gradient(90deg,rgba(24,24,27,.05) 1px,transparent 1px)}
[data-theme=light] .cover:after{opacity:.22}
[data-theme=light] .cover h1{background-image:linear-gradient(180deg,#18181b 40%,#52525b)}
[data-theme=light] h1,[data-theme=light] .stats strong,[data-theme=light] .number{color:#18181b}[data-theme=light] h2{color:#27272a}
[data-theme=light] .lead,[data-theme=light] p,[data-theme=light] .stats span,[data-theme=light] summary,[data-theme=light] #counter,[data-theme=light] .kicker{color:#52525b}[data-theme=light] summary:hover{color:#18181b}
[data-theme=light] .note,[data-theme=light] .number small,[data-theme=light] .person span,[data-theme=light] blockquote small,[data-theme=light] .hint,[data-theme=light] .slide-foot{color:#71717a}
[data-theme=light] .kicker{background:rgba(255,255,255,.7)}
[data-theme=light] .project-grid article{background:#fff;box-shadow:0 1px 2px rgba(24,24,27,.04),0 12px 32px -18px rgba(24,24,27,.18)}
[data-theme=light] .meter{background:rgba(24,24,27,.07)}[data-theme=light] .meter i{box-shadow:none}
[data-theme=light] .person{color:#0e7490}
[data-theme=light] blockquote{color:#27272a;background:rgba(24,24,27,.035)}
[data-theme=light] nav{background:rgba(255,255,255,.92)}
[data-theme=light] button{background:#fff;border-color:rgba(24,24,27,.15);color:#18181b}[data-theme=light] button:hover{background:#f4f4f5}
[data-theme=light] #full{background:#18181b;color:#fff;border-color:#18181b}
[data-theme=light] button:focus-visible,[data-theme=light] summary:focus-visible{outline-color:#0891b2}
@media print{*{animation:none!important}body,.slide,.cover{background:#fff!important;color:#18181b}.slide:before,.cover:after{display:none}h1,.cover h1,h2,.stats strong,.number{color:#18181b!important;-webkit-text-fill-color:#18181b}p,.lead,.stats span,summary{color:#52525b}.discussion article>span{background:none;color:#71717a!important;-webkit-text-fill-color:#71717a}.project-grid article{background:#fff;border-color:#e4e4e7}blockquote{background:#f4f4f5;color:#27272a}.slide[hidden]{display:block}.slide{break-after:page;min-height:100vh}nav,.bar{display:none}details{display:block}}
"""
