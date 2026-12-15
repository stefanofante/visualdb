"""Recipient page with no external assets, desktop routes or persisted secrets."""

from html import escape
from dbvisual.i18n import t


def page():
    def label(key):
        return escape(str(t(key)), quote=True)

    return f"""<!doctype html><html><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>DBVisual</title><link rel="stylesheet" href="/form.css"></head>
    <body><header>DBVisual</header><main><h1>{label("workspace.share_title")}</h1>
    <label>{label("workspace.share_key")}<input type="password" id="key" autocomplete="off"></label>
    <button id="open">{label("workspace.share_open")}</button>
    <button hidden id="exit">{label("workspace.ai_logout")}</button>
    <button hidden id="export">CSV</button>
    <p role="alert" hidden id="message">{label("workspace.share_error")}</p>
    <section id="rows" data-save="{label("common.save")}"></section></main>
    <script defer src="/form.js"></script></body></html>"""


CSS = """
:root{color-scheme:light dark;font:100% system-ui}
body{margin:0}header{font-weight:bold;background:#155a85;color:white;padding:1rem 5%}
main{width:min(92%,58rem);margin:auto}h1{font-size:1.55rem}
article{border:1px solid #8794a2;border-radius:.6rem;display:grid;grid-template-columns:repeat(auto-fit,minmax(12rem,1fr));gap:1rem;padding:1rem;margin:1.2rem 0}
input,button{box-sizing:border-box;font:inherit;border:1px solid #808995;padding:.55rem;border-radius:.35rem}
input{display:block;width:100%;margin-top:.25rem}input:read-only{border:0;padding-left:0}
button{color:white;background:#155a85;cursor:pointer;margin:.6rem .5rem 0 0;align-self:end}
:focus-visible{outline:3px solid #d87b11}p[role=alert]{color:#cc4d44}
"""

JS = """
const byId=id=>document.getElementById(id);
let key='', generation=0;
const rows=byId('rows');
function clear(){
  generation++;key='';rows.replaceChildren();byId('key').value='';
  byId('exit').hidden=byId('export').hidden=true;
}
window.addEventListener('pagehide',clear);
byId('exit').onclick=clear;
async function call(op,body={}){
  const res=await fetch('/form/'+op,{method:'POST',credentials:'omit',
    headers:{'Authorization':'Bearer '+key,'Content-Type':'application/json','X-DBV-Form':'1'},
    body:JSON.stringify(body),redirect:'error',cache:'no-store'});
  if(!res.ok)throw Error();
  return op==='export'?res.blob():res.json();
}
function element(parent,kind,text){
  const el=document.createElement(kind);el.textContent=text||'';parent.append(el);return el;
}
async function load(){
  const rev=++generation;
  try{
    const data=await call('open');
    if(rev!==generation)return;
    rows.replaceChildren();
    byId('message').hidden=true;byId('exit').hidden=false;byId('export').hidden=!data.export;
    element(rows,'h2',data.workspace+' · '+data.title);
    if(data.role==='designer'){
      const panel=element(rows,'article'),labels={};
      for(const field of data.fields){
        const input=element(element(panel,'label',field),'input');
        input.value=data.labels[field]||field;input.maxLength=60;
        input.onchange=()=>labels[field]=input.value;
      }
      element(panel,'button',rows.dataset.save).onclick=()=>save('design',{labels});
    }
    for(const row of data.records){
      const panel=element(rows,'article'),changes={};
      for(const field of data.fields){
        const input=element(element(panel,'label',data.labels[field]||field),'input');
        input.value=row.values[field]??'';input.readOnly=!data.editable.includes(field);
        input.oninput=()=>changes[field]=input.value;
      }
      if(data.editable.length)element(panel,'button',rows.dataset.save).onclick=()=>save('update',{record:row.record,changes});
    }
  }catch{clear();byId('message').hidden=false;}
}
async function save(op,body){
  try{await call(op,body);await load();}catch{byId('message').hidden=false;}
}
byId('open').onclick=()=>{key=byId('key').value.trim();byId('key').value='';load();};
byId('export').onclick=async()=>{
  try{
    const data=await call('export');
    const a=document.createElement('a');a.href=URL.createObjectURL(data);a.download='DBVisual.csv';a.click();
    setTimeout(()=>URL.revokeObjectURL(a.href),1000);
  }catch{byId('message').hidden=false;}
};
"""
