const samples=rows.filter(r=>r.sample).map(r=>r.sample);
const allEvents=rows.filter(r=>r.event).map(r=>r.event);
const inventory=allEvents.find(e=>e.detail.inventory).detail.inventory;
const review=allEvents.find(e=>e.title==="LLM intervention");
const slider=el("scrub");
slider.max=samples.length-1;
const dual=allEvents.find(e=>e.detail.policy?.limits.min_fps===100);
const auto=allEvents.find(e=>e.revision===dual.revision&&e.detail.automatic===true);
const impossible=allEvents.find(e=>e.detail.policy?.limits.min_fps===600);
let timer;
function indexAt(e){
  if(!e)return -1;
  const i=samples.findIndex(m=>m.time>=e.time);
  return i===-1?samples.length-1:i;
}
function pause(){clearInterval(timer);timer=null;text("play","Play")}
function show(i){
  slider.value=i;
  const sample=samples[i], next=samples[i+1];
  const ev=allEvents.filter(e=>e.time<(next?.time||Infinity)&&e.revision<=sample.revision);
  const last=ev.at(-1);
  const applied=ev.findLast(e=>e.detail.policy);
  const priority=applied?.detail.policy||{priority:"balanced",limits:sample.limits};
  const s={session:"archive",stage:"running",health:last.title==="Verified"?"stable":"verifying",strategy:"hybrid",active:sample.revision,revision:sample.revision,model:review.detail.model,owner:sample.owner,inventory,load:sample.load,priority,events:ev,history:samples.slice(0,i+1)};
  render(s);
  text("recorded",applied?.note||"Initial balanced profile");
  text("loadname","Workload · "+sample.load);
  text("health",sample.failed.length?"Outside target":"Within target");
  el("health").className="state "+(sample.failed.length?"checking":"stable");
  text("time",local(sample.time)+" · "+sample.metrics.requests+" requests");
  text("position","Sample "+(i+1)+" / "+samples.length);
  text("why",last.title+" · "+last.note);
  for(const b of el("jumps").children)b.classList.toggle("selected",+b.dataset.at===i);
  el("events").scrollTop=0;
  const result=ev.findLast(e=>e.revision===sample.revision&&e.title==="Model returned");
  if(result&&sample.owner==="llm"){
    const line=Array.from(el("events").children).find(row=>row.dataset.id===String(result.id));
    if(line)line.open=true;
  }
  if(i===samples.length-1)pause();
}
const landmarks=[
  ["Start",0],
  ["Combined load",samples.findIndex(x=>x.load==="combined")],
  ["Manual review",indexAt(review)],
  ["Auto intervention",indexAt(auto)],
  ["Model response",indexAt(allEvents.find(e=>e.revision===auto.revision&&e.title==="Model returned"))-1],
  ["Trial result",indexAt(allEvents.find(e=>e.revision===auto.revision&&["Trial rejected","Verified"].includes(e.title)))-1],
  ["Dual target",samples.findLastIndex(x=>x.revision===auto.revision)],
  ["600 fps",indexAt(impossible)],
  ["Unmet",samples.findLastIndex(x=>x.revision===impossible.revision)],
  ["Recovery",samples.length-1]
];
for(const [title,i] of landmarks){
  if(i<0)continue;
  const b=node("button",samples[i].owner==="llm"?"purple":"",title);
  b.dataset.at=i;b.onclick=()=>{pause();show(i)};el("jumps").append(b);
}
el("filter").onchange=()=>timeline(state);
slider.oninput=()=>{pause();show(+slider.value)};
el("play").onclick=()=>{
  if(timer)return pause();
  if(+slider.value===samples.length-1)show(0);
  text("play","Pause");timer=setInterval(()=>show(+slider.value+1),420);
};
show(indexAt(auto));
