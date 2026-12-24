
"use strict";
const el=id=>document.getElementById(id);
const text=(id,value)=>{if(el(id).textContent!==value) el(id).textContent=value};
const node=(tag,cls,label)=>{
  const item=document.createElement(tag);
  if(cls)item.className=cls;
  if(label!==undefined)item.textContent=label;
  return item;
};
const local=t=>new Date(t*1000).toLocaleTimeString("en-GB",{hour12:false});
const names={traditional:"Traditional",llm:"LLM",policy:"Priority",system:"System",operator:"Operator",load:"Workload"};
const priorities={api:"API",video:"Video",database:"Database",balanced:"Balanced"};
const fields=[
  ["p95_ms","API p95","ms","max_p95_ms","≤","95% of completed requests finished within this time."],
  ["fps","Video speed","fps","min_fps","≥","Frames encoded per second by FFmpeg."],
  ["cpu_pct","Workload CPU","%","max_cpu_pct","≤","CPU time for the private services and pressure processes, divided by available CPUs."],
  ["pss_mib","Memory","MiB","max_pss_mib","≤","Proportional memory sampled across the managed processes."]
];
const fmt=n=>Number(n.toFixed(1)).toLocaleString("en-US");
const statuses={offline:"Offline",starting:"Starting",stopping:"Stopping",error:"Connection failed",warming:"Warming up",switching:"Switching",verifying:"Verifying",checking:"Checking",reviewing:"LLM review",limited:"Limits unmet",stable:"On target"};

let state=null,busy=false,lastPlot="",lastEvents="",serial=0,painted=0;
const charts=fields.map(([key,name,unit,limit,op,tip])=>{
  const box=node("div","metric");
  box.title=tip;
  const value=node("div","value"),num=node("span"),goal=node("div","target");
  value.append(num,node("span","unit",unit));
  const svg=document.createElementNS("http://www.w3.org/2000/svg","svg");
  svg.setAttribute("viewBox","0 0 160 60"); svg.setAttribute("preserveAspectRatio","none");
  svg.setAttribute("aria-hidden","true");
  box.append(node("div","name",name),value,svg,goal);el("plots").append(box);
  return (h,s,latest)=>{
    const limitValue=s.priority.limits[limit],miss=latest?.failed.includes(limit);
    box.classList.toggle("miss",!!miss);
    num.textContent=latest?fmt(latest.metrics[key]):"—";
    goal.textContent=(miss?"Miss · ":"Target ")+op+" "+limitValue+" "+unit;
    const values=h.map(x=>x.metrics[key]);
    const guides=h.map(x=>x.limits[limit]);
    const low=Math.min(...values,...guides,limitValue)*.78;
    const high=Math.max(...values,...guides,limitValue,low+1)*1.07;
    const y=n=>(56-52*(n-low)/(high-low)).toFixed(2);
    const slots=Math.max(h.length,12);
    const x=i=>((slots-h.length+i)*157/(slots-1)+1.5).toFixed(2);
    const path=values.map((n,i)=>(i?"L":"M")+x(i)+" "+y(n)).join(" ");
    const ref=guides.map((n,i)=>(i?"H"+x(i)+" V":"M0 ")+y(n)).join(" ");
    // Only finite numbers computed from service measurements enter SVG geometry.
    svg.innerHTML='<path d="'+(ref||"M0 "+y(limitValue)+" H160")+'" stroke="#95aabf" stroke-width="1.1" stroke-dasharray="4 4"/>'+
      (values.length?'<path d="'+path+' L158.5 60 H'+x(0)+' Z" stroke="none" fill="currentColor" opacity=".09"/><path d="'+path+'" stroke-width="2"/><circle cx="158.5" cy="'+y(values.at(-1))+'" r="2.7" stroke="none" fill="currentColor"/>':"");
  };
});
function plot(s){
  const h=s.history.slice(-60),last=h.at(-1),latest=last?.revision===s.revision?last:null;
  const key=[s.session,s.revision,s.stage,last?.seq].join("/");
  if(lastPlot===key)return;
  lastPlot=key;
  charts.forEach(c=>c(h,s,latest));
  text("measure",latest?(latest.metrics.errors?latest.metrics.errors+" request errors":fmt(latest.metrics.rps)+" req/s · 0 errors"):"Awaiting sample");
  const slots=Math.max(h.length,12);
  el("strip").replaceChildren(...Array.from({length:slots},(_,i)=>{
    const record=h[i+h.length-slots],bar=node("div",record?.owner);
    if(record?.parallel_review)bar.classList.add("overlap");
    if(record)bar.title=local(record.time)+" · "+(record.parallel_review?"Feedback + model review":names[record.owner])+" · "+(record.failed.length?"Outside target":"Within target")+" · "+fmt(record.metrics.fps)+" fps";
    return bar;
  }));
  el("testKey").hidden=!h.some(row=>row.owner==="system");
  el("bothKey").hidden=!h.some(row=>row.parallel_review);
  text("range",h.length?local(h[0].time)+" · "+h.length+" samples":"Waiting for samples");
  el("strip").nextElementSibling.lastElementChild.textContent=last?local(last.time):"Now";
  const c=latest?.config,m=latest?.metrics;
  const list=[
    ["FFmpeg",c?s.inventory.resolution+" · "+c.threads+" thread"+(c.threads===1?"":"s")+" · "+c.preset+" · nice "+c.nice+" · cap "+c.pace+" fps":"Video encoder"],
    ["PostgreSQL",c?fmt(m.queries)+" queries · "+fmt(m.sql_ms)+" ms p95 · pool "+c.pool:"Private database"],
    ["Web API",c?fmt(m.requests)+" requests · "+fmt(m.hits)+" cache hits · "+c.cache+" slots":"HTTP request handler"]
  ];
  if(s.load==="pipeline")list.push(["Pipeline",c?"API surge · gzip "+c.compression+" + CPU job · "+m.by_cpu.extra+"% CPU":"Attaching…"]);
  else if(s.load==="compression")list.push(["gzip",c?"Level "+c.compression+" · "+m.by_cpu.extra+"% CPU":"Attaching…"]);
  else if(["combined","cpu"].includes(s.load))list.push(["CPU load",c?m.by_cpu.extra+"% CPU":"Starting…"]);
  el("services").replaceChildren(...list.map(([title,data])=>{
    const row=node("div","service");row.append(node("strong","",title),node("span","",data));return row;
  }));
}
function eventInfo(e){
  const d=e.detail,info=["Revision "+e.revision];
  if(d.parser)info.push("Read by "+d.parser);
  if(e.title==="LLM intervention")info.push(d.automatic?"Triggered by feedback":"Requested by operator");
  if(d.tool)info.push("MCP · "+d.tool);
  if(d.model)info.push("Model · "+d.model);
  if(d.parallel)info.push("Parallel review");
  if(d.rank)info.push("Proposal "+d.rank+(d.action?" · "+d.action:""));
  if(d.candidate && d.live && d.origin){
    for(const [key,val] of Object.entries(d.candidate)){
      if(d.live[key]!==val)info.push(key+" at review "+d.origin[key]+" · latest "+d.live[key]+" → "+val);
    }
  }
  if(d.error)info.push(d.error);
  if(d.policy||d.limits){
    const limits=d.limits||d.policy.limits;
    for(const [,n,u,k,o] of fields)info.push(n+" "+o+" "+limits[k]+" "+u);
  }
  for(const [key,[a,b]] of Object.entries(d.changes||{}))info.push(key+"  "+a+" → "+b);
  if(d.metrics)for(const [k,n,u] of fields)info.push(n+"  "+fmt(d.metrics[k])+" "+u);
  if(d.readings?.measurements){
    info.push(d.action+" · Windows "+d.seq.join(" / "));
    for(const m of d.readings.measurements){
      const side="minimum" in m?"minimum":"maximum";
      info.push(m.metric+"  "+m.readings.join(" / ")+"  ("+side+" "+m[side]+")");
    }
  }
  if(d.proposal){
    for(const [name,vote] of Object.entries(d.proposal.ballots||{})){
      info.push(name+" · "+vote.decision+" · Reported violations "+(vote.violations.join(", ")||"none"));
    }
    if(d.seconds!=null)info.push("Review lasted "+d.seconds+" s");
    const ranked=d.proposal.ranked||[];
    if(ranked.length)info.push(...ranked.map((p,i)=>(i+1)+". "+p.action));
    else info.push("Proposed action · "+(d.proposal.action||d.proposal.decision));
    if(d.proposal.reference)info.push("References · "+d.proposal.reference.join(", "));
  }
  const config=d.config||d.readback?.config;
  if(config)info.push(Object.entries(config).map(([k,v])=>k+" "+v).join(" · "));
  if(d.readback?.actual_nice!=null)info.push("Linux nice "+d.readback.actual_nice+" · FFmpeg PID "+d.readback.encoder);
  if(d.readback?.epoch!=null)info.push("Worker confirmed update "+d.readback.epoch);
  return info.join("\n");
}
function timeline(s){
  const host=el("events"),filter=el("filter").value;
  const key=[s.session,filter,s.events.at(-1)?.id].join("/");
  if(lastEvents===key)return;
  lastEvents=key;
  const nodes=new Map(Array.from(host.querySelectorAll("details"),v=>[v.dataset.id,v]));
  const prior=host.scrollTop,oldHeight=host.scrollHeight;
  const rows=s.events.filter(e=>!filter||e.source===filter).reverse().map(e=>{
    if(nodes.has(String(e.id)))return nodes.get(String(e.id));
    const box=node("details"),summary=node("summary"),by=node("div","byline");
    box.dataset.id=e.id;
    by.append(node("b",e.source,names[e.source]),node("time","",local(e.time)));
    summary.append(by,node("strong","",e.title),node("p","",e.note));
    box.append(summary,node("pre","",eventInfo(e)));
    return box;
  });
  host.replaceChildren(...(rows.length?rows:[node("p","empty",filter?"No matching decisions yet.":"Start a session to see measurements, adjustments and model reviews here.")]));
  if(prior>5)host.scrollTop=prior+host.scrollHeight-oldHeight;
}
// The controller timeline shows who was deciding, separately from verified changes.
let selectedMode="hybrid",probe=null;
const feedbackOnly=mode=>["traditional","adaptive"].includes(mode);
function availability() {
  const selected=state && ["running","starting","stopping"].includes(state.stage)?state.strategy:selectedMode;
  const label=el("readiness");
  if(!label||document.body.classList.contains("archive"))return;
  label.className="";
  if(feedbackOnly(selected)){
    label.textContent="Numerical tuning only. Ambiguous requests may still use Ollama.";
  }else if(!probe){
    label.textContent="Checking local model…";
  }else{
    label.className=probe.ready?"ready":"waiting";
    label.textContent=probe.message;
  }
}
async function checkModel(){
  try{
    const r=await fetch("/api/control/readiness",{cache:"no-store",signal:AbortSignal.timeout(6500)});
    if(!r.ok)throw Error();
    probe=await r.json();
  }catch{probe={ready:false,message:"Model status unavailable. Feedback can run independently."}}
  availability();
  setTimeout(checkModel,15000);
}
function sessionControls(s) {
  const locked=["starting","running","stopping"].includes(s.stage);
  if(locked)selectedMode=s.strategy||"hybrid";
  for(const b of document.querySelectorAll("#strategy button")){
    b.hidden=!(s.strategies||["hybrid","parallel","traditional"]).includes(b.dataset.strategy);
    b.disabled=locked||busy;
    b.setAttribute("aria-pressed",String(b.dataset.strategy===selectedMode));
  }
  el("review").hidden=feedbackOnly(selectedMode);
  el("model").hidden=feedbackOnly(selectedMode);
  availability();
}
function outcome(s){
  const wrap=el("outcome");
  const session=s.events.filter(e=>e.revision===s.active);
  const review=session.findLast(e=>["LLM intervention","Review unavailable"].includes(e.title));
  const reviewEvents=review?session.filter(e=>e.id>=review.id):[];
  const proposal=reviewEvents.findLast(e=>e.title==="Model returned");
  const applied=reviewEvents.find(e=>e.title==="Settings applied"&&e.source==="llm");
  const blocked=reviewEvents.filter(e=>e.title==="Proposal screened out");
  const rollback=reviewEvents.find(e=>e.title==="Trial rejected");
  const cancelled=reviewEvents.find(e=>e.title==="Review cancelled");
  const offline=reviewEvents.find(e=>["Model unavailable","Review unavailable","Review timed out"].includes(e.title));
  const tests=reviewEvents.filter(e=>e.title==="Trial started");
  const skipped=reviewEvents.findLast(e=>["Trials skipped","Review skipped"].includes(e.title));
  const confirmation=session.findLast(e=>e.title==="Verified");
  wrap.hidden=s.stage!=="running"||s.active!==s.revision||!review;
  if(wrap.hidden)return;
  let badge="In review", info=review.note;
  if(cancelled){badge="Review cancelled";info=cancelled.note}
  else if(offline){badge="Fallback";info=offline.note}
  else if(rollback){badge="Rolled back";info="Two checks missed the target. Restored the earlier settings."}
  else if(skipped){badge="Skipped";info=skipped.note}
  else if(s.trial_stage){
    badge=s.trial_stage==="judging"?"Comparing results":"Temporary trial "+tests.length+" of 2";
    const current=tests.at(-1)?.detail.proposal?.action;
    info=s.trial_stage==="judging"?"The model sees each result separately, with only the limits and measurements.":s.trial_stage==="restoring"?"Restoring the original settings after "+current+".":"Testing "+current+" for four warmup windows and two measured windows.";
  }
  else if(applied){
    badge="Live trial";
    info=Object.entries(applied.detail.changes).map(([k,v])=>(k==="pace"?"Input cap":k)+" "+v[0]+" → "+v[1]+(k==="pace"?" fps":"")).join(" · ");
  }else if(reviewEvents.at(-1)?.title==="Revising proposal"){badge="Revising";info="Checking alternatives after the first proposals failed validation."} else if(proposal){
    badge=blocked.length?"Screened out":"Held";
    info=blocked.at(-1)?.detail.blocked||reviewEvents.find(e=>e.title==="No trial needed")?.note||"No live change.";
  }
  if(confirmation&&confirmation.id>review.id&&s.health==="stable"){
    if(confirmation.source==="llm")badge="LLM verified";
    else if(cancelled)badge="Feedback verified";
    else info+=" Traditional control met the targets.";
  }
  const meta=[offline?"Local model unavailable":review.detail.automatic?"Automatic":"Manual"];
  if(review.detail.parallel)meta.push("Parallel");
  if(proposal?.detail.seconds!=null)meta.push(fmt(reviewEvents.reduce((v,e)=>v+(e.detail.seconds||0),0))+" s review");
  if(blocked.length)meta.push(blocked.length+" screened");
  const plan=proposal?.detail.proposal;
  if(plan?.ballots){
    info+=" Votes · "+Object.entries(plan.ballots).map(([action,v])=>action+" "+v.decision).join(" / ")+".";
    if(plan.action==="hold")info+=" No single winner.";
  }
  if(plan?.review?.assessments){
    const entries=Object.entries(plan.review.assessments);
    info+=" Scores from separate calls. "+entries.map(([key,estimate])=>key+" scored "+estimate.score).join(", ")+".";
    if(plan.action==="hold")info+=" No unique positive score.";
  }
  if(plan?.hypotheses && plan.prediction && plan.action!=="hold"){
    const pred=plan.prediction;
    const metric=pred.metric.replaceAll("_"," ");
    const claim=plan.hypotheses[pred.hypothesis];
    const estimate=plan.review?.assessments?.[plan.action];
    info+=estimate?" Predicted "+metric+" after the change was "+estimate.expected_value+".":" "+claim+" Predicted "+metric+" would "+pred.direction+".";
    const test=s.experiments?.find(t=>t.epoch===applied?.detail.readback?.epoch);
    if(test){
      info+=" Measured "+test.before+" → "+test.after.join(", ")+".";
      if(!test.all_limits_met)info+=" The next review can use these readings.";
    }
  }
  text("outcomeTitle",badge);
  text("outcomeMeta",meta.join(" · "));
  text("outcomeInfo",info);
  wrap.classList.toggle("accepted",badge==="LLM verified");
}

function render(s){
  if(state?.session!==s.session||s.stage==="offline")message("");
  state=s;
  sessionControls(s);
  const running=s.stage==="running",active=running||s.stage==="starting",handoff=running&&s.owner==="llm";
  const concurrent=running&&!!s.parallel_review;
  const testing=running&&s.trial_stage&&s.trial_stage!=="judging";
  text("actorTitle",testing?"Linux trial in progress":concurrent?"Working in parallel":"In control");
  const status=running?s.health:s.stage;
  const ready=running&&!busy;
  text("health",statuses[status]||status);el("health").className="state "+status;
  text("time",s.history.length?"Last sample "+local(s.history.at(-1).time):"");
  text("platform",s.inventory.cores&&running?(s.inventory.light?"Linux light":"Linux")+" · "+s.inventory.cores+" CPUs":"Linux session");
  text("model",s.model);
  el("trad").setAttribute("aria-current",String(running&&!handoff&&!testing));el("llm").setAttribute("aria-current",String(handoff||concurrent));
  text("toggle",active?"Stop session":s.stage==="stopping"?"Stopping…":"Start session");
  el("toggle").classList.toggle("live",active);el("toggle").disabled=s.stage==="stopping";
  el("downloadLog").hidden=!s.session;
  el("focus").querySelector("strong").textContent=priorities[s.priority.priority];
  el("send").disabled=!ready;el("instruction").disabled=!ready;
  for(const b of document.querySelectorAll("#examples button"))b.disabled=!ready;
  el("review").disabled=!ready||!!s.trial_stage||handoff||concurrent||s.review||feedbackOnly(s.strategy);
  for(const b of document.querySelectorAll("[data-mode]")){
    b.hidden=!(s.workloads||["normal","traffic","combined","cpu","compression"]).includes(b.dataset.mode);
    b.disabled=!ready||(["pipeline","compression"].includes(b.dataset.mode)&&!s.inventory.gzip);
    b.setAttribute("aria-pressed",String(b.dataset.mode===s.load));
  }
  text("expiry",running&&s.pressure_seconds?"Reset in "+s.pressure_seconds+"s":"");
  el("trad").classList.toggle("on",running&&!handoff&&!testing);el("llm").classList.toggle("on",handoff||concurrent);
  el("actor").className="owner "+(concurrent?"parallel":handoff?"ai":running?"back":"");
  const lastFailure=s.events.findLast(e=>e.revision===s.revision&&["Model unavailable","No trial needed","Trial rejected"].includes(e.title));
  const hint={
    offline:"Choose a tuning strategy and start a session. Enter a priority as soon as Linux connects.",
    starting:"Preparing a private PostgreSQL database and starting the encoder and API. On WSL the first sample can take a few minutes.",
    stopping:"Closing the private workloads and saving the session log.",
    error:"The Linux worker disconnected. Check the server log before restarting.",
    switching:"Applying the new priority and workload settings to Linux.",
    stable:"Traditional feedback is watching all targets. Two consecutive samples met your limits.",
    limited:lastFailure?lastFailure.note+" Targets remain unmet.":"Targets remain unmet. Adjust a limit or request a review.",
    reviewing:"The LLM is assessing recent measurements. Linux services continue while it responds.",
    checking:"A target was missed. Checking a second sample before changing settings.",
    verifying:"Measuring the effect of the latest settings before accepting them."
  };
  if(status==="offline"&&selectedMode==="controlled")hint.offline="After two unsuccessful corrections, Linux tests two changes proposed by the model. The model reviews each result before deployment.";
  if(status==="offline"&&selectedMode==="parallel")hint.offline="After two misses, feedback keeps tuning while the LLM reviews the same workload.";
  if(status==="offline"&&selectedMode==="hypothesis")hint.offline="After two unsuccessful adjustments, the model scores two hypotheses in separate calls. A unique positive winner can be tested. Retries use measured outcomes.";
  if(status==="offline"&&selectedMode==="adaptive")hint.offline="Feedback chooses a feasible input cap and adjusts threads and database concurrency from measurements.";
  if(status==="offline"&&selectedMode==="adaptive_parallel")hint.offline="Adaptive feedback keeps tuning while the LLM reviews measurements after two misses.";
  if(status==="limited"&&feedbackOnly(selectedMode))hint.limited="Targets remain unmet. Adjust a limit or the workload.";
  text("why",testing?"Each test restarts the request sequence and clears the response cache. Linux restores the original settings between tests.":concurrent?"Traditional feedback is still active. The model is reviewing the measurements.":s.review?"Review queued for the next complete sample.":handoff&&status!=="reviewing"?"Testing the LLM proposal. Two misses trigger an automatic rollback.":hint[status]||"Waiting for the first complete sample.");
  outcome(s);plot(s);timeline(s);
}
function message(str,fail=false){text("message",str);el("message").classList.toggle("fail",fail)}
async function request(action,value){
  const index=++serial;
  if(action&&busy&&action!=="stop")return;
  if(action){busy=true;if(state)render(state);message(action==="priority"?"Reading your priority…":"")}
  try{
    const res=await fetch("/api/control"+(action?"/"+action:""),action?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({value:value||""})}:{cache:"no-store",signal:AbortSignal.timeout(7000)});
    const data=await res.json();
    if(!res.ok)throw Error(typeof data.detail==="string"?data.detail:"Check your request and try again.");
    if(index>painted){painted=index;render(data)}
    if(action==="priority"&&state.revision===data.revision){
      el("instruction").value="";
      message(priorities[data.priority.priority]+" priority accepted.");
    }
  }catch(error){
    if(action)message(error.message,true);
    else if(index>=painted){
      text("health","Reconnecting…");el("health").className="state error";
      for(const b of document.querySelectorAll("button"))b.disabled=true;
    }
  }finally{
    if(action){busy=false;if(state)render(state)}
  }
}
el("command").onsubmit=e=>{e.preventDefault();if(!busy)request("priority",el("instruction").value.trim())};
el("toggle").onclick=()=>["starting","running"].includes(state.stage)?request("stop"):request("start",selectedMode);
for(const b of document.querySelectorAll("#strategy button"))b.onclick=()=>{selectedMode=b.dataset.strategy;if(state)render(state)};
el("review").onclick=()=>request("review");
el("filter").onchange=()=>{el("events").scrollTop=0;if(state)timeline(state)};
for(const b of document.querySelectorAll("#examples button"))b.onclick=()=>{el("instruction").value=b.textContent;el("instruction").focus()};
for(const b of document.querySelectorAll("[data-mode]"))b.onclick=()=>request("load",b.dataset.mode);
async function poll(){await request();setTimeout(poll,1000)}
if(!document.body.classList.contains("archive")){poll();checkModel()}
