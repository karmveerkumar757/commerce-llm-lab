const token=localStorage.buyerToken ||= crypto.randomUUID().replaceAll('-','');
let manualModel=false,editing=false,report,failed=false,previous=0,historyEvents=[];
let thread,mandate,busy=false,cost=0,tokens=0,elapsed=0,mode;
const inr=n=>'₹'+n.toLocaleString('en-IN',{maximumFractionDigits:5});
async function api(path,body){
 const r=await fetch(path,{method:body?'POST':'GET',headers:{'Content-Type':'application/json','X-Session':token},body:body?JSON.stringify(body):undefined});
 if(r.status===409)throw Error('This review has already changed. Reload to see the latest cart.');
 if(!r.ok)throw Error('Request failed ('+r.status+'). Check the mandate or server logs.');
 return r;
}

const stages=[
  ['Plan','Interpret the request and select tools'],
  ['Tools','Check the catalog, delivery and price'],
  ['Policy gate','Verify constraints and request approval'],
  ['Checkout','Create an order after approval'],
  ['Report','Package the outcome and evidence']
];
const phase={planner:0,research:1,review:2,gate:2,checkout:3};
function lock(v){
  busy=v;
  for(const id of ['send','model','example','task'])el(id).disabled=v||!!mandate;
  for(const id of ['approve','edit','cancel','qty','plus','minus','refresh'])el(id).disabled=v;
  el('export').disabled=v||!thread;
  el('loading').hidden=!v;
  el('history').setAttribute('aria-busy',String(v));
  if(!v)render();
}
function message(text,who='agent'){
  const row=node('div','','message '+who),avatar=node('div','','avatar');
  avatar.append(icon(who==='buyer'?'user':'bag'));row.append(avatar,node('p',text));el('history').append(row);
}
function payload(label,data,time){
  const d=node('details'),s=node('summary',label);
  s.prepend(icon('chev'));
  if(time!=null){s.className='timed';s.append(node('span',time+' ms','tag'))}
  d.append(s,node('pre',pretty(data)));return d;
}
function showTab(show){
  el('traceTab').setAttribute('aria-pressed',!show);
  el('reportTab').setAttribute('aria-pressed',show);
  el('report').hidden=!show;el('trace').hidden=show;
}
el('traceTab').onclick=()=>showTab(false);
el('reportTab').onclick=()=>showTab(true);
el('showReport').onclick=()=>{showTab(true);el('reportTab').focus()};
el('format').onchange=()=>{for(const id of ['md','json'])el(id).hidden=el('format').value!==id};
function render(){
  const last=historyEvents.at(-1)?.e;
  const current=report?5:mandate?2:last?.approved?3:last?.node==='planner'&&last.steps?.length?1:last?.node==='research'&&!last.hint?2:0;
  const active=busy||mandate;
  el('state').textContent=report?report.status:failed?'Stopped':mandate?'Needs approval':busy?'Running':thread?'Interrupted':'Ready';
  el('state').className='tag '+(failed||report?.status==='blocked'?'bad':report?.status==='cancelled'?'':mandate?'amber':report?'good':busy?'blue':'');
  el('metrics').textContent=thread?num(elapsed)+' ms · '+num(tokens)+' tokens · '+(cost===null?'Cost unknown':inr(cost)+' API'):'Waiting for a request';
  el('steps').replaceChildren();
  stages.forEach(([title,desc],i)=>{
    const items=historyEvents.filter(({e})=>phase[e.node]===i);
    const done=i===4?!!report:items.length>0&&current!==i;
    const li=node('li','',done?'done':current===i&&active?'current':'');
    const mark=node('span','','step');
    mark.append(done?icon('check'):String(i+1));
    const line=node('div','','spread');line.append(node('h3',title));
    if(items.length)line.append(node('span',num(items.reduce((sum,v)=>sum+v.duration,0))+' ms','tag'));
    if(i===4&&report)line.append(node('span','Included','tag'));
    li.append(mark,line);
    if(items.length){
      const e=items.at(-1).e;
      const note=e.hint||[
        e.steps?.length?e.steps.length+' steps planned':e.report?.status,
        e.tools?.length?e.tools.length+' tools called':e.report?.status,
        mandate?'Waiting for your review':e.approved?'Cart approved':e.report?.status,
        e.report?.status
      ][i];
      const d=payload(note||desc,items.map(v=>v.e));
      d.open=el('steps').dataset['open'+i]==='1';
      d.ontoggle=()=>{el('steps').dataset['open'+i]=d.open?'1':'0'};
      li.append(d);
    }else{
      li.append(node('small',i===4&&report?'Generated in the final step':report?'Skipped':desc));
    }
    el('steps').append(li);
  });
}
function editMode(on){
  editing=on;el('approve').hidden=on;
  el('quantity').hidden=!on;
  el('edit').replaceChildren(icon(on?'check':'edit'),on?'Review changes':'Edit');
  el('edit').classList.toggle('primary',on);
  el('cancel').textContent=on?'Discard changes':'Cancel';
  if(on){el('qty').value=mandate.quantity;el('qty').focus()}
}
function cart(m){
  message((mandate?'Updated quantity.':'I found an in-stock match.')+' Review the cart before I place the order.');
  mandate=m;editMode(false);
  el('cart').hidden=false;
  el('composer').hidden=true;
  const quote=m.market?.lowest_inr,delta=quote-m.unit_inr;
  const fields={product:m.name,sku:m.sku,price:inr(m.unit_inr),pin:m.pin,detail:m.quantity+' × '+inr(m.unit_inr),
    total:inr(m.total_inr),identity:m.id,market:quote?(delta===0?'Matches market':inr(Math.abs(delta))+(delta>0?' below':' above')+' market'):'No verified market price'};
  for(const [id,value] of Object.entries(fields))el(id).textContent=value;
  el('market').title=quote?'Lowest matched offer '+inr(quote):'';
}
function finish(e){
  report=e.report;mandate=null;editMode(false);
  el('cart').hidden=el('pending').hidden=true;
  el('composer').hidden=el('receipt').hidden=el('files').hidden=false;
  el('md').textContent=e.markdown;el('json').textContent=pretty(report);
  message(report.summary||report.status);
  const url=report.payment?.url;
  if(url && /^https:\/\/(rzp\.io|razorpay\.com)\//.test(url)){
    el('payment').href=url;el('payment').hidden=false;message('A payment link does not confirm payment.');
  }
}
function show(e){
  if(e.node==='error')throw Error(e.message);
  thread=e.thread;localStorage.lastThread=thread;
  if(e.node==='start'){render();return}
  // Server timestamps are cumulative within each stream or resume segment.
  const duration=Math.max(0,e.ms-previous);
  previous=e.node==='review'?0:e.ms;
  elapsed+=duration;historyEvents.push({e,duration});
  if(e.attempts){
    tokens=e.attempts.reduce((v,x)=>v+(x.tokens||0),0);
    cost=e.attempts.some(x=>x.cost_inr==null)?null:e.attempts.reduce((v,x)=>v+x.cost_inr,0);
  }
  if(e.mandate)cart(e.mandate);
  if(e.report)finish(e);
  render();
}
async function records(rows){
  rows??=await (await api('/audit/'+thread)).json();
  const tools=rows.filter(r=>['tool','tool_error','checkout_error','create_order','create_payment_link'].includes(r.kind));
  el('tools').hidden=!tools.length;el('nTools').textContent=tools.length;
  el('records').replaceChildren(...tools.map(r=>payload(r.details.tool||r.kind,r.details,r.details.ms)));
}
async function perform(fn){
  if(busy)return;
  lock(true);el('msg').textContent='';
  try{await fn()}catch(e){el('msg').textContent=e.message;failed=!mandate&&!report}
  finally{lock(false)}
}
el('example').onclick=()=>{el('task').value='Mujhe 1 x bottle INR 1500 tak 110001 pe order kar do';el('task').focus()};
el('send').onclick=()=>perform(async()=>{
  const task=el('task').value.trim();
  if(task.length<3){el('msg').textContent='Enter a product, budget and six-digit PIN.';return}
  cost=tokens=elapsed=previous=0;failed=false;historyEvents=[];thread=report=null;
  el('history').replaceChildren();message(task,'buyer');showTab(false);
  el('tools').hidden=el('files').hidden=el('receipt').hidden=el('payment').hidden=true;
  el('pending').hidden=false;
  el('tools').open=false;
  for(const key of Object.keys(el('steps').dataset))delete el('steps').dataset[key];
  mode=el('model').value;render();
  const r=await api('/chat/stream',{task,mode});
  let buffer='';
  for await(const chunk of r.body.pipeThrough(new TextDecoderStream())){
    buffer+=chunk;const events=buffer.split('\n\n');buffer=events.pop();
    for(const event of events)if(event.startsWith('data: '))show(JSON.parse(event.slice(6)));
  }
  if(!mandate&&!report)throw Error('Stream interrupted. Reload to recover the last recorded step.');
  await records();
});
el('minus').onclick=()=>el('qty').stepDown();
el('plus').onclick=()=>el('qty').stepUp();
for(const action of ['approve','edit','cancel'])el(action).onclick=()=>{
  if(!mandate||busy)return;
  if(action==='cancel'&&editing)return editMode(false);
  if(action==='edit'&&!editing)return editMode(true);
  if(action==='edit'&&!el('qty').reportValidity())return;
  perform(async()=>{
    const body={thread,action,approved:action==='approve',mandate_id:mandate.id};
    if(action==='edit')body.quantity=+el('qty').value;
    const events=await (await api('/chat/resume',body)).json();
    message(action==='edit'?'Change quantity to '+body.quantity:action==='approve'?'Approve this cart':'Cancel this cart','buyer');
    events.forEach(show);await records();
  });
};
function download(blob,name){
  const a=node('a');a.href=URL.createObjectURL(blob);
  a.download=name;a.click();setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
el('export').onclick=()=>perform(async()=>download(await (await api('/audit/'+thread)).blob(),'audit-'+thread+'.json'));
el('download').onclick=()=>{
  const type=el('format').value;
  download(new Blob([el(type).textContent],{type:type==='json'?'application/json':'text/markdown'}),'report-'+thread+'.'+type);
};
async function dashboard(){
 const data=await (await api('/dashboard')).json();
 if(!mode&&!manualModel)el('model').value=data.ft_ready?'local_ft':'local_base';
 for(const option of el('model').options){
   if(['hybrid','paid_api'].includes(option.value))option.disabled=data.local_demo||!data.paid_ready;
 }
 el('profile').textContent=data.local_demo?'PIN 110001 only · Simulated payments':data.simulation?'Simulated payments':data.test_payments?'Razorpay test mode':'Payments unconfigured';

 const rows=(data.benchmark?.results||[]).map(r=>[r.mode,r.n,
   ...[r.completion_pct,r.schema_accuracy_pct,r.compliance_pct].map(v=>v==null?'—':v.toFixed(1)+'%'),
   r.hallucinated_calls,r.api_inr_per_completed_checkout==null?'Unknown':inr(r.api_inr_per_completed_checkout),
   Math.round(r.p50_ms)+' ms',Math.round(r.p95_ms)+' ms']);
 grid('rows',['Model','Tasks','Completed','Schema','Compliance','Unknown calls','API cost / order','P50','P95'],rows);
 el('economics').textContent=data.benchmark?.economics?JSON.stringify(data.benchmark.economics,null,2):'Break-even needs paid usage and local cost inputs.';
}
el('model').onchange=()=>{manualModel=true;el('notice').textContent=['hybrid','paid_api'].includes(el('model').value)?'This mode can send the task to a paid provider. Use synthetic data.':'English and Romanized Hinglish. Prices include GST.';};

el('refresh').onclick=()=>perform(dashboard);
perform(async()=>{
  await dashboard();
  if(localStorage.lastThread){
    const r=await fetch('/audit/'+encodeURIComponent(localStorage.lastThread),{headers:{'X-Session':token}});
    if(r.ok){
      const rows=await r.json();
      const events=rows.filter(row=>row.details.node);
      if(events.length)message('Restored your last workflow.');
      for(const row of events)show(row.details);
      await records(rows);
      if(thread)return;
    }
  }
  message('What would you like to buy? Include a product, your budget and a six-digit delivery PIN. I’ll check availability and ask before checkout.');
  const samples=node('div','','samples');
  for(const [label,task] of [
    ['Mouse · ₹1,500','Order 1 x mouse under INR 1500 to PIN 110001'],
    ['Bottle · ₹1,500','Order 1 x bottle under INR 1500 to PIN 110001'],
    ['Keyboard · ₹2,500','Order 1 x keyboard under INR 2500 to PIN 110001']
  ]){
    const b=node('button',label);b.onclick=()=>{el('task').value=task;el('task').focus()};
    samples.append(b);
  }
  el('history').append(samples);
});
