const icons = {
  bag:'M4 7h16l1 14H3L4 7ZM8 9V6a4 4 0 018 0v3',
  chart:'M3 3v17h18M8 15v-4m5 4V5m5 10V8',
  external:'M13 5h6v6m0-6L9 15m10-1v5H5V5h5',
  chip:'M5 5h14v14H5zM9 9h6v6H9zM9 2v3m6-3v3M9 19v3m6-3v3M2 9h3m-3 6h3M19 9h3m-3 6h3',
  layers:'m12 3 10 5-10 5L2 8zM2 12l10 5 10-5M2 16l10 5 10-5',
  target:'M21 12a9 9 0 11-9-9M17 12a5 5 0 11-5-5M12 12l9-9M16 8V4l3-3v4h4l-3 3z',
  speed:'M3 17a10 10 0 1118 0H3zM12 14l5-6M7 11l-1-1M12 7V5',
  memory:'M2 6h20v12H2zM6 10v4m4-4v4m4-4v4m4-4v4M5 18v2m4-2v2m6-2v2m4-2v2',
  arrow:'m5 12 14 0m-6-6 6 6-6 6',chev:'m9 6 6 6-6 6',
  sort:'M8 4v16m-4-4 4 4 4-4M16 20V4m-4 4 4-4 4 4',
  check:'m5 12 4 4L19 6',minus:'M5 12h14',plus:'M5 12h14M12 5v14',
  download:'M12 3v12m-5-5 5 5 5-5M4 16v4h16v-4',
  report:'M6 2h8l5 5v15H5V2h1M14 2v6h5M9 12h6m-6 4h6',
  trace:'M3 12h5l3-9 4 18 2-9h4',clock:'M21 12a9 9 0 11-18 0 9 9 0 0118 0ZM12 7v5l3 2',
  chat:'M4 4h16v13H9l-5 4zM8 9h8m-8 4h5',
  shield:'M12 2 4 5v6q0 7 8 11 8-4 8-11V5zM8.5 12l2.5 2.5 5-5',
  edit:'m15 5 4 4M4 20l5-1L21 7l-4-4L5 15z',
  send:'M4 12h16m-7-7 7 7-7 7',
  language:'M2 5h12m-6-3v3m3 0q-1 9-9 12m3-9q2 5 6 7m1 6 5-13 5 13m-8-4h6',
  refresh:'M20 10a8 8 0 10-1 7M20 4v6h-6',
  box:'M12 2 2.8 7v10l9.2 5 9.2-5V7L12 2ZM3 7l9 5 9-5M12 12v10M7.5 4.5l9 5',
  pin:'M19 10q0 5-7 12-7-7-7-12a7 7 0 1114 0ZM14.5 10a2.5 2.5 0 11-5 0 2.5 2.5 0 015 0Z',
  user:'M16 8a4 4 0 11-8 0 4 4 0 018 0ZM4 21a8 6 0 0116 0',
  grid:'M3 3h7v7H3zm11 0h7v7h-7zM3 14h7v7H3zm11 0h7v7h-7z',
  stop:'M6 6l12 12M6 18 18 6',code:'m7 7-5 5 5 5m10-10 5 5-5 5M14 4l-4 16'
};
const el = id => document.getElementById(id);
function node(tag,text='',cls=''){
  const n=document.createElement(tag);
  n.textContent=text;
  if(cls)n.className=cls;
  return n;
}
function icon(name){
  const ns='http://www.w3.org/2000/svg';
  const svg=document.createElementNS(ns,'svg'),path=document.createElementNS(ns,'path');
  svg.setAttribute('viewBox','0 0 24 24');
  svg.setAttribute('class','ico '+name);
  svg.setAttribute('aria-hidden','true');
  path.setAttribute('d',icons[name]);svg.append(path);
  return svg;
}
document.querySelectorAll('[data-icon]').forEach(n=>n.replaceWith(icon(n.dataset.icon)));
document.querySelector('[data-page="'+document.body.dataset.view+'"]').setAttribute('aria-current','page');
if(location.protocol==='file:'){
  document.querySelectorAll('header a').forEach(a=>{
    a.href=a.getAttribute('href')==='/experiments'?'./experiments.html':'http://127.0.0.1:8013'+a.getAttribute('href');
  });
  el('context').textContent='Offline snapshot';
}
function tile(label,value,note,symbol,tone){
  const item=node('div','','tile');
  const title=node('div',label,'inline');
  const stamp=node('span','','stamp '+tone);
  stamp.append(icon(symbol));title.prepend(stamp);
  item.append(title,node('div',value,'kvalue'),node('small',note));return item;
}
function grid(id,labels,rows,cls=''){
  const table=node('table','','responsive '+cls);
  const head=table.createTHead().insertRow();
  labels.forEach(x=>{const h=node('th',x);h.scope='col';head.append(h)});
  const body=table.createTBody();
  for(const row of rows){
    const tr=body.insertRow();
    row.forEach((x,index)=>{
      const td=tr.insertCell();td.dataset.label=labels[index];td.append(x??'—');
    });
  }
  el(id).replaceChildren(table);return [...body.rows];
}
const pretty = value=>JSON.stringify(value,null,2);
const num = (n,d=0)=>n.toLocaleString('en-US',{minimumFractionDigits:d,maximumFractionDigits:d});
