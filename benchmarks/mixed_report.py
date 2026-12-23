"""Create an offline paired-results viewer for one or more verified cohorts."""
import argparse
import json
from pathlib import Path
from .verify_mixed import verify, summarize, NAMES, require, export

HTML = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ForkOS · Mixed services</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f6f7f5;color:#172f31;font:16px/1.55 system-ui,sans-serif}
main{max-width:1100px;margin:0 auto;padding:34px 24px 72px}h1,h2,h3,p{margin:0 0 12px}h1{font-size:clamp(31px,4.6vw,51px);letter-spacing:-.048em;line-height:1.12;margin:16px 0}h2{font-size:25px;letter-spacing:-.035em;margin-top:32px}
h3{font-size:19px}p{max-width:85ch;color:#40555b}header{border-bottom:1px solid #b7c8c7;padding-bottom:20px}
header b,small,label{font:600 12px/1.5 system-ui,sans-serif;text-transform:uppercase;letter-spacing:.09em;color:#226762}
nav{display:flex;gap:12px;align-items:flex-end;flex-wrap:wrap;margin:18px 0}select{display:block;background:white;color:#172f31;border:1px solid #a8bcba;font:500 15px system-ui;border-radius:5px;padding:9px 26px 9px 10px;max-width:100%;margin-top:4px}
a{color:#10695d;text-underline-offset:4px}section{background:white;overflow-x:auto;border-radius:8px;border:1px solid #d9e2e0;margin:12px 0}
table{border-collapse:collapse;width:100%;font-size:15px;white-space:nowrap;font-variant-numeric:tabular-nums}
td,th{text-align:right;padding:12px 14px;border-bottom:1px solid #e4eae8}th{font-size:13px;color:#536868;background:#eef2f0;font-weight:600}tr:last-child td{border:0}
td:first-child,th:first-child{text-align:left}td:first-child{font-weight:600}td:nth-child(2),th:nth-child(2){text-align:left}
.meter{margin-top:5px;height:6px;width:120px;background:#e4eeec;border-radius:3px;overflow:hidden}.meter div{height:100%;background:#137565}.agent div{background:#687884}.explorer div{background:#2451bf}.hybrid div{background:#704fb0}
.ok{color:#106858}.bad{background:#fff2e8;color:#a6411a}.notes{font-size:14px}.note{border-left:3px solid #307466;padding:6px 15px;margin:16px 0}
details{padding:12px 16px;border-bottom:1px solid #dae6e4}summary{cursor:pointer;font-weight:600;color:#205b55}pre{font:13px/1.6 ui-monospace,monospace;white-space:pre-wrap;overflow-wrap:anywhere}
#compare td{white-space:normal}#compare th:nth-child(2),#compare td:nth-child(2){text-align:right}#limits{font-size:14px}
@media(max-width:620px){main{padding:24px 14px}td,th{padding:10px}table{font-size:14px}.meter{width:76px}h2{font-size:22px}}
</style>
<main>
<header><b>ForkOS &nbsp; / &nbsp; Linux performance lab</b>
<h1 id="title">Can an agent keep three services within limits?</h1>
<p>FFmpeg encodes video while a web API serves sales reports from PostgreSQL. Each policy faces four changes in demand and a final period of light load.</p></header>
<nav><label>Run group<select id="group"></select></label><a id="ci" target="_blank" rel="noopener">GitHub Actions ↗</a></nav>
<h2>Which policies met every limit?</h2>
<p>A phase passes only if both fresh checks meet all six limits. Time includes proposals, inference and verification. Each VM runs every policy.</p>
<section id="summary"></section>
<p id="paired" class="note"></p>
<div id="memory"><h2>Did Qwen explore different settings?</h2>
<section id="exploration"></section>
<p class="notes">Unique settings count distinct full configurations proposed and tested across the group. An exact match repeats a complete setting from the model’s retrieved trials. Seeing history does not establish that it caused a decision.</p></div>
<h2>Which settings did the model contribute?</h2>
<section id="attribution"></section>
<p class="notes">A model choice counts only when its new proposal was measured and selected for the two checks. Success with that choice alone does not establish a causal benefit.</p>
<h2>Where did each policy succeed?</h2>
<section id="compare"></section>
<p class="notes">Counts are phases passed per VM group. Measurements within the same VM share history. The first four phases run in shuffled order. A verified profile carries into the next phase.</p>
<h2>Inspect a real decision</h2>
<nav><label>VM seed<select id="vm"></select></label><label>Workload<select id="load"></select></label><label>Controller<select id="policy"></select></label></nav>
<h3 id="status"></h3><p id="limits"></p>
<section id="readings"></section>
<p class="notes">Settings are encoder threads, preset, PostgreSQL pool size, API cache entries and Linux nice value. Orange cells missed the limit. The two final rows use the same selected settings on fresh requests.</p>
<div id="explain"></div>
<h2>What this test measures</h2>
<p>Every adaptive policy can make three proposals. Independent Qwen receives measurements, allowed controls and the field reference. It sees no load label, worked example or future schedule. The hybrid consults Qwen at most once per phase after numerical adjustments struggle. Fixed keeps the initial application settings. Bayesian search has the same short budget.</p>
<p>CPU and sampled proportional memory cover the measured workload. Inference happens between replays and adds wall time. This is a synthetic batch experiment on hosted Linux VMs. It does not measure continuous availability or quality of the encoded image.</p>
</main>
<script>
const data=__DATA__, names=__NAMES__, labels={default:'Fixed',traditional:'Traditional',bayes:'Bayesian',agent:'Original Qwen',explorer:'New Qwen',hybrid:'Hybrid'};
const el=id=>document.getElementById(id), n=(x,d=1)=>Number(x).toFixed(d);
function select(id,opts,initial){el(id).replaceChildren(...opts.map(([k,v])=>new Option(v,k))); if(initial!==undefined)el(id).value=initial}
function table(t,rows){return '<table><thead><tr>'+t.map(h=>'<th>'+h+'</th>').join('')+'</tr></thead><tbody>'+rows.map(c=>'<tr>'+c+'</tr>').join('')+'</tbody></table>'}
const td=(s,c='')=>'<td class="'+c+'">'+s+'</td>';
function text(tag,s){const a=document.createElement(tag);a.textContent=s;return a}
function paint(){
 const d=data[el('group').value], rows=d.rows, reps=[...new Set(rows.map(r=>r.rep))];
 const phases=d.summary.map(x=>x.arm), hasNew=phases.includes('explorer');
 const policies=Object.entries(labels).filter(([k])=>phases.includes(k));
 el('memory').hidden=!hasNew;
 el('title').textContent=hasNew?'Did exploration and memory improve Qwen?':'Can an agent keep three services within limits?';
 el('exploration').innerHTML=table(['Planner','Calls','With history','Unique settings','Exact matches','Errors'],
 d.summary.filter(s=>['agent','explorer','hybrid'].includes(s.arm)).map(s=>td(labels[s.arm])+td(s.calls)+td(s.calls_with_history)+td(s.unique_proposals)+td(s.exact_repeats_from_history)+td(s.model_errors)));
 el('ci').href='https://github.com/nayanananto/forkos/actions/runs/'+d.id;
 el('summary').innerHTML=table(['Policy','All phases','Under load','Light load','Model calls','Median time / VM'],
 d.summary.map(s=>td(labels[s.arm])+td(s.passed+' / '+s.phases+'<div class="meter '+s.arm+'"><div style="width:'+100*s.passed/s.phases+'%"></div></div>')+
 td(s.stressed+' / '+(4*reps.length))+td((s.passed-s.stressed)+' / '+reps.length)+td(s.calls)+td(n(s.median_run_s/60)+' min')));
 el('attribution').innerHTML=table(['Policy','Phases with calls','Model choice tested in checks','Model choice passed','Passed with no call'],
 d.summary.filter(s=>['agent','explorer','hybrid'].includes(s.arm)).map(s=>td(labels[s.arm])+td(s.phases_with_call)+td(s.chosen_from_model)+td(s.passed_model_choice)+td(s.passes_without_call)));
 const at=(phase,a)=>rows.filter(r=>r.phase===phase&&r.arm===a&&r.passed).length;
 el('compare').innerHTML=table(['Load',...policies.map(x=>x[1])],names.map((s,i)=>td(s)+policies.map(([a])=>td(at(i,a)+' / '+reps.length)).join('')));
 const by=a=>rows.filter(r=>r.arm===a), matches=by('hybrid').map(r=>[r,by('traditional').find(t=>t.phase===r.phase&&t.rep===r.rep)]);
 const wins=matches.filter(([r,t])=>r.passed&&!t.passed).length, losses=matches.filter(([r,t])=>!r.passed&&t.passed).length;
 el('paired').textContent='Of '+matches.length+' matched VM and workload pairs, '+wins+' passed only with hybrid and '+losses+' passed only with traditional feedback. Both policies gave the same outcome on the other '+(matches.length-wins-losses)+'.';
 const focus=hasNew?'explorer':'agent';
 if(hasNew){
  const paired=by('explorer').map(r=>[r,by('agent').find(b=>b.phase===r.phase&&b.rep===r.rep)]);
  const gained=paired.filter(([a,b])=>a.passed&&!b.passed).length;
  const lost=paired.filter(([a,b])=>!a.passed&&b.passed).length;
  el('paired').textContent='Compared on the same VM and load, new Qwen gained '+gained+' passes and lost '+lost+'. The two versions agreed on '+(paired.length-gained-lost)+' of '+paired.length+' outcomes.';
 }
 const hasHistory=r=>r.actions.some(a=>a.model&&JSON.parse(a.model.request.messages[1].content).own_history?.episodes.length);
 const exact=r=>r.actions.some(a=>{
   if(!a.accepted||!a.model)return false;
   const mem=JSON.parse(a.model.request.messages[1].content).own_history;
   return mem&&mem.episodes.some(e=>e.measured.some(t=>mem.control_order.every((k,i)=>a.config[k]===t.values[i])));
 });
 const example=by(focus).find(r=>r.passed&&exact(r))||by(focus).find(r=>r.passed&&hasHistory(r))||by(focus).find(hasHistory)||by(focus).find(r=>r.actions.length)||rows[0];
 select('vm',reps.map(x=>[x,'VM '+x]),example.rep);select('load',names.map((s,i)=>[i,s]),example.phase);select('policy',policies,focus);inspect();
}
function inspect(){
 const r=data[el('group').value].rows.find(x=>x.rep==el('vm').value&&x.phase==el('load').value&&x.arm==el('policy').value);
 const l=r.limits, calls=r.actions.filter(x=>x.model);
 el('status').textContent=(r.passed?'Passed both checks':'Failed verification')+' · '+n(r.seconds)+' s · '+calls.length+' model call'+(calls.length===1?'':'s');
 el('limits').textContent='Required ≥ '+l.min_fps+' fps, p95 ≤ '+l.max_p95_ms+' ms, CPU ≤ '+l.max_cpu_pct+'%, memory ≤ '+l.max_pss_mib+' MiB, size ≤ '+l.max_kib_frame+' KiB/frame and zero errors.';
 const used=r.actions.map((x,i)=>[x,i+1]).filter(([x])=>x.accepted);
 const stages=['Entry',...used.map(([x,i])=>'Try '+i+' · '+(x.source==='agent'?'Qwen':labels[x.source])),'Check 1','Check 2'];
 el('readings').innerHTML=table(['Step','Settings','FPS','p95 ms','CPU %','MiB','KiB/frame','Errors'],[...r.trials,...r.checks].map((t,i)=>{
   const c=t.config;
   return td(stages[i])+td([c.threads,c.preset,c.pool,c.cache,c.nice].join(' / '))+
    ['fps','p95_ms','cpu_pct','pss_mib','kib_frame','errors'].map(k=>td(t.metrics[k],t.failed.includes((k==='fps'?'min_':'max_')+k)?'bad':'')).join('');
 }));
 const parent=el('explain');parent.replaceChildren();
 if(!calls.length)parent.append(text('p','No model was called during this phase.'));
 for(const [idx,x] of r.actions.entries()){
   if(!x.model)continue;
   const block=document.createElement('section'), m=x.model;
   const details=document.createElement('details');
   details.append(text('summary','Try '+(idx+1)+' · Qwen · '+n(m.seconds)+' s · '+(x.accepted?'tested':'rejected')+' · view request and reply'));
   const req=m.request.messages;
   const memory=JSON.parse(req[1].content).own_history;
   if(memory){
     const list=memory.episodes.flatMap(e=>e.measured);
     const hit=x.accepted&&list.some(t=>memory.control_order.every((k,i)=>t.values[i]===x.config[k]));
     const info=text('p','Try '+(idx+1)+' used context from '+memory.episodes.length+' earlier phase'+(memory.episodes.length===1?'':'s')+' containing '+list.length+' model trial'+(list.length===1?'':'s')+'.'+(hit?' The proposal matches a retrieved configuration.':''));
     info.style.margin='12px 16px 0';block.append(info);
     if(list.length){
       const section=document.createElement('section');
       section.style.margin='10px 16px';
       section.innerHTML=table(['Earlier settings','Exact match','FPS','p95 ms','CPU %','MiB','KiB/frame','Errors'],list.map(t=>{
         const match=x.accepted&&memory.control_order.every((k,i)=>t.values[i]===x.config[k]);
         return td(t.values.join(' / '))+td(match?'Yes':'',match?'ok':'')+t.samples[0].map(v=>td(v)).join('');
       }));
       block.append(section);
       const hint=text('p','These are earlier measurements under different limits. Expand the request below to see their context and any additional checks.');
       hint.className='notes';hint.style.margin='8px 16px';block.append(hint);
     }
   }
   details.append(text('pre',req[0].content+'\\n\\n'+JSON.stringify(JSON.parse(req[1].content),null,2)+'\\n\\n'+(m.response?.message.content||m.error)));
   block.append(details);parent.append(block);
 }
}
select('group',data.map((g,i)=>[i,g.label]));el('group').onchange=paint;for(let k of ['policy','vm','load'])el(k).onchange=inspect;paint();
</script></html>"""


def page(groups):
    data = json.dumps(groups,ensure_ascii=True,separators=(",",":")).replace("<","\\u003c")
    return HTML.replace("__NAMES__",json.dumps(NAMES)).replace("__DATA__",data)


def build(roots, out, replay=False):
    groups=[]
    for root in roots:
        folders=sorted(root.glob("mixed-*-through-5"))
        require(folders and root.name.isdecimal(),"pass a numeric GitHub run folder containing final artifacts")
        revs={(f/"revision.txt").read_text().splitlines()[0] for f in folders}
        require(len(revs)==1 and all((f/"revision.txt").read_text().splitlines()[1]==root.name for f in folders),
                "mixed runs")
        rows=[r for f in folders for r in verify(f,5,replay)]
        reps=sorted({r["rep"] for r in rows})
        require(len(reps)==len(folders),"duplicate VM")
        export(rows,out/root.name)
        label=f"Seeds {reps[0]}–{reps[-1]} · {next(iter(revs))[:7]}"
        groups.append(dict(id=root.name,label=label,rows=rows,summary=summarize(rows)))
    (out/"ForkOS-Mixed.html").write_text(page(groups),encoding="utf8")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("roots",type=Path,nargs="+")
    parser.add_argument("--out",type=Path,required=True)
    parser.add_argument("--bayes",action="store_true")
    args=parser.parse_args()
    build(args.roots,args.out,args.bayes)
