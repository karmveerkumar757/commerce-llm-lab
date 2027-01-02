const models=data.models;
const base=models.find(r=>r.model==='local_base');
const pick=[...models].sort((a,b)=>b.tool_exact_pct-a.tool_exact_pct||b.tokens_s-a.tokens_s)[0];
const colors={local_ft:'#465bd6',ft_q8:'#0d967d',ft_fp16:'#9166d3',local_base:'#79889f'};
const signed=n=>(n>0?'+':'')+num(n,2);
function dot(r){
  const d=node('span','','dot');d.style.color=colors[r.model];return d;
}
function summary(){
  const cards=[
    tile('Recommended deployment',pick.name,'Highest exact match, then speed','layers','blue'),
    tile('Exact match gain',signed(pick.tool_exact_pct-base.tool_exact_pct),'vs. '+base.name+' on tool calls','target','good'),
    tile('Decode throughput',num(pick.tokens_s,2),pick.name+' · generation speed','speed','violet'),
    tile('Peak VRAM',num(pick.peak_device_used_MiB/1024,2),num(pick.peak_device_used_MiB)+' MiB · device total','memory','cyan')
  ];
  cards.forEach((c,i)=>c.querySelector('.kvalue').append(node('small',['',' pp',' tok/s',' GiB'][i])));
  el('kpis').replaceChildren(...cards);
  el('count').textContent=models.length+' deployments';
  el('sample').textContent=pick.n+' test prompts  ·  '+pick.tool_exact_n+' tool sequences  ·  '+pick.grounded_n+' policy questions  ·  Peak VRAM in MiB';
  for(const r of models.filter(x=>x!==pick).sort((a,b)=>b.grounded_pct-a.grounded_pct)){
    const row=node('div','','insight'),copy=node('div');
    copy.append(node('h3',r.name),node('p',signed(r.grounded_pct-pick.grounded_pct)+' pp policy QA, '+signed(r.tokens_s-pick.tokens_s)+' tok/s'));
    row.append(dot(r),copy);el('insights').append(row);
  }
}
const metrics={tool_exact_pct:'Exact match',grounded_pct:'Policy QA',schema_valid_pct:'Schema',tokens_s:'Decode tok/s',ttft_ms:'First token ms',p95_latency_ms:'P95 ms',peak_device_used_MiB:'VRAM MiB'};
for(const [key,label] of Object.entries(metrics))el('metric').add(new Option(label,key));
function compare(){
  const key=el('metric').value,dir=key.endsWith('_ms')||key.endsWith('_MiB')?1:-1;
  const ranked=[...models].sort((a,b)=>dir*(a[key]-b[key])||b.tokens_s-a.tokens_s);
  const max=Math.max(...models.map(r=>r.tokens_s));
  const rows=ranked.map((r,i)=>{
    const name=node('div','','name');
    name.append(node('span',i+1,'mono'),dot(r),r.name);
    if(r===pick)name.append(node('span','Recommended','tag blue'));
    const meter=node('div','','meter'),bar=node('span','','track'),fill=node('span');
    fill.style.width=(100*r.tokens_s/max)+'%';fill.style.background=colors[r.model];
    bar.append(fill);meter.append(bar,num(r.tokens_s,2));
    return [name,...Object.keys(metrics).map(k=>k==='tokens_s'?meter:k.endsWith('_pct')?num(r[k],2)+'%':num(r[k]))];
  });
  const trs=grid('models',['Deployment',...Object.values(metrics)],rows);
  const col=Object.keys(metrics).indexOf(key)+1;
  trs.forEach((tr,i)=>{
    tr.classList.toggle('pick',ranked[i]===pick);
    if(ranked[i][key]===ranked[0][key])tr.cells[col].classList.add('active');
  });
  const th=el('models').querySelectorAll('th')[col];
  th.setAttribute('aria-sort',dir===1?'ascending':'descending');
  th.className='active';
}
summary();el('metric').onchange=compare;compare();

// Keep labels in CSS pixels even when the panel becomes a mobile card.
function plot(){
  const fig=el('plot'),w=fig.clientWidth-2*parseFloat(getComputedStyle(fig).paddingLeft);
  if(w<=0)return;
  const ns='http://www.w3.org/2000/svg',svg=document.createElementNS(ns,'svg');
  svg.setAttribute('viewBox','0 0 '+w+' 204');
  svg.setAttribute('role','img');
  svg.setAttribute('aria-label',models.map(r=>r.name+': '+num(r.grounded_pct,2)+'% at '+num(r.tokens_s,2)+' tok/s').join('. '));
  function draw(tag,attrs,text=''){
    const n=document.createElementNS(ns,tag);
    for(const [k,v] of Object.entries(attrs))n.setAttribute(k,v);
    n.textContent=text;svg.append(n);return n;
  }
  const x=v=>42+(w-60)*v/55,y=v=>16+(100-v)*2.55;
  for(let v=40;v<=100;v+=15){
    draw('line',{x1:42,y1:y(v),x2:w-12,y2:y(v),stroke:'#dde4ef','stroke-dasharray':v===40?'':'3 4'});
    draw('text',{x:34,y:y(v)+4,'text-anchor':'end'},v+'%');
  }
  for(let v=0;v<=50;v+=10)draw('text',{x:x(v),y:192,'text-anchor':'middle'},v);
  for(const r of models){
    const cx=x(r.tokens_s),cy=y(r.grounded_pct),left=r.tokens_s>30,fill=colors[r.model];
    draw('circle',{cx,cy,r:10,fill,opacity:.13});
    const pt=draw('circle',{cx,cy,r:5,fill});
    pt.append(draw('title',{},r.name+' · '+num(r.grounded_pct,2)+'% · '+num(r.tokens_s,2)+' tok/s'));
    const offset=r.model==='ft_fp16'?-13:r.model==='ft_q8'?23:4;
    draw('text',{x:cx+(left?-13:10),y:cy+offset,'text-anchor':left?'end':'start',class:'model'},r.name);
  }
  fig.replaceChildren(svg);
}
new ResizeObserver(plot).observe(el('plot'));

function inspect(r){
  const panel=node('div','','pad'),line=node('div','','spread');
  const select=node('select');select.setAttribute('aria-label','Compare response for case '+r.id);
  select.add(new Option('Tuned Q4 · '+r.ft,'1'));select.add(new Option('Base Q4 · '+r.base,'0'));
  line.append(node('small',r.group+' · '+r.lang+' · Input check: '+r.guard),select);
  const pair=node('div','','pair'),raw=node('details');
  const label=node('summary',' Both raw responses','small muted');label.prepend(icon('chev'));
  const originals=node('div','','pair');
  r.responses.forEach((s,i)=>{
    const block=node('div');block.append(node('small',i?'Tuned Q4':'Base Q4'),node('pre',s));originals.append(block);
  });
  raw.append(label,originals);
  function diff(){
    let plan;
    try{plan=JSON.parse(r.responses[+select.value])}catch{}
    const args=name=>Array.isArray(plan?.calls)?plan.calls.find(c=>c?.name===name)?.arguments:null;
    const search=args('search_catalog');
    const actual={intent:plan?.intent,item:search?.query,quantity:plan?.quantity,
      budget:search?.budget_inr,pin:args('verify_pincode_delivery')?.pin};
    pair.replaceChildren();
    const keys=Object.keys(r.expected);
    for(const [index,obj] of [r.expected,actual].entries()){
      const box=node('div'),pre=node('pre','','diff');
      pre.append(node('span','{'));
      keys.forEach((k,i)=>{
        const line='  '+pretty(k)+': '+pretty(obj[k]??null)+(i===keys.length-1?'':',');
        pre.append(node('span',line,actual[k]===r.expected[k]?'':index?'bad':'good'));
      });
      pre.append(node('span','}'));
      box.append(node('small',index?'Actual · extracted fields':'Expected'),pre);
      pair.append(box);
    }
  }
  select.onchange=diff;diff();panel.append(line,pair,raw);return panel;
}
for(const g of new Set(data.scenarios.map(r=>r.group)))el('group').add(new Option(g,g));
let start=0;
function filter(){
 const g=el('group').value,l=el('lang').value,out=el('result').value;
 const rows=data.scenarios.filter(r=>(!g||g===r.group)&&(!l||l===r.lang)&&(!out||({errors:r.ft!=='correct',gain:r.ft==='correct'&&r.base!=='correct',loss:r.base==='correct'&&r.ft!=='correct'})[out]));
 const score=k=>rows.filter(r=>r[k]==='correct').length+'/'+rows.length;
 el('scores').textContent=rows.length?'Base Q4   '+score('base')+'     ·     Tuned Q4   '+score('ft'):'No matching cases';
 el('examples').replaceChildren();
 for(const r of rows.slice(start,start+4)){

   const d=node('details'),title=node('summary');
   title.append(icon('chev'),node('span','#'+r.id,'mono muted'),node('span',r.turns.join(' → '),'prompt'),
     node('span','Tuned · '+r.ft,'tag '+(r.ft==='correct'?'good':'amber')));
   d.append(title,inspect(r));el('examples').append(d);

 }
 el('page').textContent=rows.length?(start+1)+'–'+Math.min(start+4,rows.length)+' of '+rows.length:'';
 el('prev').disabled=!start;el('next').disabled=start+4>=rows.length
}
for(const k of ['group','lang','result'])el(k).onchange=()=>{start=0;filter()};
el('prev').onclick=()=>{start-=4;filter()};el('next').onclick=()=>{start+=4;filter()};filter();
grid('qa',['Method','Correct / 50','Supported / 38','Abstained / 12 unsupported','Mean clauses'],['1','3','5','adaptive','extractive'].map(k=>{
 const rows=data.policy.filter(r=>r.results[k].correct),hits=rows.filter(r=>r.source).length;
 return [Number(k)?'Top '+k:k,rows.length,hits,rows.length-hits,(data.policy.reduce((s,r)=>s+r.results[k].k,0)/50).toFixed(2)]
}));

function loadMetrics(){
  if(el('measure').selectedIndex===0){
    grid('load',['Clients','Pass','Isolated','P50 ms','P95 ms','P99 ms','Timeouts'],
      data.load.map(r=>[r.name,r.passed,r.isolated,r.p50_ms,r.p95_ms,r.p99_ms,r.timeouts]));
  }else{
    grid('load',['Clients','Flows/min','HTTP/min','Output tok/s','Peak RAM MiB','Peak VRAM MiB'],
      data.load.map(r=>[r.name,r.workflows_min,r.http_requests_min,r.output_tokens_s,num(r.peak_ram_mib),num(r.peak_vram_mib)]));
  }
}
el('measure').onchange=loadMetrics;loadMetrics();
const usage=data.usage;
el('op').textContent=usage.input+' input and '+usage.output+' output tokens across 50 cases with '+usage.done+' simulated checkouts. Enter your assumptions to estimate costs.';
el('calculator').oninput=()=>{el('op').textContent='Recalculate with the new assumptions.';el('projection').replaceChildren()};
el('calculator').onsubmit=e=>{
 e.preventDefault();
 const [i,o,f,v]=['inputRate','outputRate','fixed','variable'].map(id=>el(id).valueAsNumber);
 const cost=(usage.input*i+usage.output*o)/1e6/usage.done;
 if(!Number.isFinite((cost+v)*100000+f)){el('op').textContent='Use smaller, finite inputs.';return}
 el('op').textContent='Hypothetical token spend per checkout ₹'+cost.toFixed(5)+' · '+(cost>v?'Local break-even at '+Math.ceil(f/(cost-v))+' checkouts':cost===v&&f===0?'Equal costs at all volumes':'No local cost advantage at these rates');
 grid('projection',['Checkouts','Token spend ₹','Local spend ₹','Difference ₹'],[10000,100000].map(n=>[n,(n*cost).toFixed(2),(f+n*v).toFixed(2),(n*(cost-v)-f).toFixed(2)]))
};
