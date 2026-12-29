"use strict";
const $=id=>document.getElementById(id);
const token=document.querySelector('meta[name="clipcraft-token"]').content;
const templates={
 original:{name:'Original',detail:'Original composition with clean captions',colors:['#202123','#f7f5ef','#a7a9ad']},
 dynamic:{name:'Dynamic',detail:'Full-screen portrait, bold highlighted words',colors:['#ffffff','#ffe91c','#222222']},
 editorial:{name:'Editorial',detail:'Magazine-inspired headline and dark framing',colors:['#252525','#f4e9d5']},
 modern:{name:'Modern',detail:'Pink and lavender shapes with clean captions',colors:['#d875b1','#baabe9','#f7f5ef']}
};
let design='modern', file=null, project=null, active=null, selected=new Set(), busy=false, polling=false, settings={brand:{name:'',font:'Default',accent:'',logo:''},mode:'fast'}, logoDraft='', showAll=false;
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e;}
function media(id,name){return '/media/'+id+'/'+name+'?token='+encodeURIComponent(token);}
function api(path,body){return fetch('/api/'+path,{method:body===undefined?'GET':'POST',headers:{'X-ClipCraft-Token':token,...(body===undefined?{}:{'Content-Type':'application/json'})},...(body===undefined?{}:{body:JSON.stringify(body)})}).then(async r=>{const j=await r.json().catch(()=>({error:'Server response could not be read.'}));if(!r.ok)throw Error(j.error||'Request failed.');return j;});}
async function upload(f,kind='video'){const r=await fetch('/api/upload',{method:'POST',headers:{'X-ClipCraft-Token':token,'X-Filename':encodeURIComponent(f.name),'X-Upload-Kind':kind},body:f});const j=await r.json();if(!r.ok)throw Error(j.error);return j.upload;}
let toastTimer;
function toast(message,error=false){$('toast').textContent=message;$('toast').className=error?'error':'';$('toast').hidden=false;clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('toast').hidden=true,error?11000:4500);}
function fail(e){toast(e.message||String(e),true);}
function guarded(fn){return async(...args)=>{try{await fn(...args);}catch(e){fail(e);}};}
function videoClear(){const v=$('video');v.pause();v.removeAttribute('src');v.load();v.hidden=true;}
function current(){return project?.clips.find(c=>c.id===active);}
function time(s){return Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0');}
function date(s){return new Date(s).toLocaleDateString('en-US',{month:'short',day:'numeric'});}
function status(title,detail,progress){$('activity').hidden=false;$('status').textContent=title;$('status-detail').textContent=detail;$('progress').value=Math.max(0,Math.min(100,progress||0));$('percent').textContent=progress!=null?Math.round(progress)+'%':'';}
function controls(){const c=current();$('find').disabled=busy;$('browse').disabled=busy;$('url').disabled=busy;$('render-preview').disabled=busy||!c;$('edit').disabled=busy||!c;$('export').disabled=busy||!project||!selected.size;$('export-count').textContent=selected.size?'('+selected.size+')':'';$('new').disabled=busy;$('projects').disabled=busy;$('settings').disabled=busy;document.querySelectorAll('.style').forEach(x=>x.disabled=busy);document.querySelectorAll('.clip-row input,.clip-row button').forEach(x=>x.disabled=busy);}
function renderStyles(){
 const grid=$('style-grid');grid.replaceChildren();
 for(const [id,t] of Object.entries(templates)){
  const btn=el('button','style'+(design===id?' selected':''));btn.type='button';btn.setAttribute('aria-pressed',String(design===id));btn.setAttribute('aria-label',t.name+' style');
  const img=el('img');img.src='/assets/'+id+'.jpg';img.alt=t.name+' example output';btn.append(img,el('span','selected-tick','✓'));
  const foot=el('span','style-footer');foot.append(el('span','',t.name));const sw=el('span','swatches');for(const color of t.colors){const i=el('i');i.style.background=color;sw.append(i);}foot.append(sw);btn.append(foot);
  btn.addEventListener('click',guarded(async()=>{if(busy)return;const c=current();if(c&&c.design!==id){const updated=await api('clip',{project:project.id,clip:c.id,design:id});Object.assign(c,updated);}design=id;renderStyles();renderClips();showPreview();}));grid.append(btn);
 }controls();
}
function showPreview(){
 const c=current(), t=templates[design], vid=$('video');videoClear();
 $('poster').hidden=false;$('poster').src='/assets/'+design+'.jpg';$('poster').alt=t.name+' example output';
 $('sample-label').hidden=false;$('sample-label').textContent=t.name.toUpperCase()+' · SAMPLE';$('preview-label').textContent='Style sample';$('preview-title').textContent=c?.title||t.name;$('preview-detail').textContent=c?time(c.start)+' – '+time(c.end)+' · '+t.name+' · '+Math.round(c.quality)+' quality score':t.detail;
 if(c&&(c.preview||c.export)){
  $('poster').hidden=true;$('sample-label').hidden=true;vid.src=media(project.id,c.preview||c.export);vid.hidden=false;$('preview-label').textContent=c.preview?'Rendered preview':'Exported clip';
 }else if(c){$('preview-label').textContent='Selected style';$('preview-detail').textContent+=' · Render to inspect this clip';}
 controls();
}
function renderClips(){
 const wrap=$('clips');wrap.replaceChildren();$('review-section').hidden=!project;
 if(!project)return;
 $('select-all').textContent=selected.size===project.clips.length?'Clear selection':'Select all';
 $('review-meta').textContent=project.title+' · '+project.clips.length+' of '+project.settings.count+' requested · quality is a heuristic, not a viral prediction';
 if(!project.clips.length){wrap.append(el('p','empty',project.error||'No highlights yet.'));return;}
 for(const c of project.clips){
  const row=el('div','clip-row'+(active===c.id?' active':''));const check=el('input');check.type='checkbox';check.checked=selected.has(c.id);check.setAttribute('aria-label','Select '+c.title+' for export');check.onclick=ev=>ev.stopPropagation();check.onchange=()=>{if(check.checked)selected.add(c.id);else selected.delete(c.id);$('select-all').textContent=selected.size===project.clips.length?'Clear selection':'Select all';controls();};
  const img=el('img');img.src=media(project.id,c.thumbnail);img.alt='Source frame';
  const info=el('div','clip-main');info.append(el('strong','',c.title),el('small','',time(c.start)+' – '+time(c.end)+' · '+templates[c.design].name+(c.export?' · Exported':'')));
  const q=el('span','quality',Math.round(c.quality)+'/100');q.title='Heuristic speech and visual quality score';
  const edit=el('button','secondary','Edit');edit.onclick=ev=>{ev.stopPropagation();activate(c.id);openEdit();};
  row.append(check,img,info,q,edit);row.addEventListener('click',()=>{if(!busy)activate(c.id);});wrap.append(row);
 }
 controls();
}
function activate(id){active=id;design=current().design;renderStyles();renderClips();showPreview();}
async function loadProject(id,keep=false){
 const prev=active;project=await api('project/'+id);if(!keep){selected=new Set(project.clips.map(c=>c.id));}
 if(project.clips.length){active=project.clips.some(c=>c.id===prev)&&keep?prev:project.clips[0].id;design=current().design;}else active=null;
 renderStyles();renderClips();showPreview();await listProjects();
}
async function listProjects(){
 const rows=await api('projects');const root=$('recent');root.replaceChildren();if(!rows.length){const box=el('div','empty');box.append(el('span','empty-icon','▷'));const desc=el('div');desc.append(el('strong','','No projects yet'),el('span','','Add a video and find your first highlights.'));box.append(desc);root.append(box);return;}
 const list=el('div','recent-list');
 for(const p of rows.slice(0,showAll?100:3)){
  const btn=el('button','project-row');btn.append(el('span','project-icon','▷'));const n=el('span','project-name');n.append(el('strong','',p.title),el('small','',p.count+' clips · '+p.status+(p.exported?' · '+p.exported+' exported':'')));btn.append(n,el('small','',date(p.updated)),el('span','','›'));btn.onclick=guarded(async()=>{if(busy)return;await loadProject(p.id);$('review-section').scrollIntoView({behavior:'smooth',block:'nearest'});});list.append(btn);
 }root.append(list);
}
function setFile(f){file=f||null;$('filename').textContent=file?file.name:'Choose a video';if(file)$('url').value='';}
$('browse').onclick=()=>$('file').click();$('file').onchange=()=>setFile($('file').files[0]);$('url').oninput=()=>{if($('url').value.trim()){setFile(null);$('file').value='';}};
const source=document.querySelector('.source-row');source.ondragover=e=>{e.preventDefault();if(!busy)source.classList.add('dragging');};source.ondragleave=()=>source.classList.remove('dragging');source.ondrop=e=>{e.preventDefault();source.classList.remove('dragging');if(!busy&&e.dataTransfer.files.length)setFile(e.dataTransfer.files[0]);};
$('advanced-toggle').onclick=()=>{$('advanced').hidden=!$('advanced').hidden;$('advanced-toggle').setAttribute('aria-expanded',String(!$('advanced').hidden));};
$('new').onclick=()=>{if(busy)return;project=null;active=null;selected.clear();setFile(null);$('file').value='';$('url').value='';$('rights').checked=false;design='modern';$('activity').hidden=true;renderStyles();renderClips();showPreview();window.scrollTo({top:0,behavior:'smooth'});};
$('projects').onclick=$('see-all').onclick=guarded(async()=>{showAll=!showAll;$('see-all').textContent=showAll?'Show recent':'See all ›';await listProjects();$('recent-section').scrollIntoView({behavior:'smooth',block:'start'});});
$('templates').onclick=()=>$('style-section').scrollIntoView({behavior:'smooth',block:'start'});
$('select-all').onclick=()=>{if(!project)return;if(selected.size===project.clips.length)selected.clear();else selected=new Set(project.clips.map(c=>c.id));renderClips();controls();};
async function poll(){if(polling)return;polling=true;let errors=0;try{while(true){
 let j;try{j=await api('job');errors=0;}catch(e){if(++errors>4)throw e;await new Promise(r=>setTimeout(r,1500));continue;}
 if(j.status==='running'){status(j.kind==='analyze'?'Finding highlights':j.kind==='preview'?'Rendering preview':'Exporting clips',j.message,j.progress);await new Promise(r=>setTimeout(r,1100));continue;}
 if(j.status==='done'){
  await loadProject(j.project,j.kind!=='analyze');status('Complete',j.kind==='analyze'?j.result.count+' highlights prepared.':j.kind==='preview'?'Preview is ready.':j.result.count+' clips exported.',100);
  if(j.kind==='export'){const a=el('a');a.href='/download/'+j.result.download+'?token='+encodeURIComponent(token);a.download=j.result.download;document.body.append(a);a.click();a.remove();if(j.result.failures.length)toast('Some clips failed: '+j.result.failures.map(x=>x.error).join('; '),true);}
  break;
 }if(j.status==='error'){status('Task failed',j.message,0);if(j.project)await loadProject(j.project,true).catch(()=>{});toast(j.message,true);break;}break;
 }}finally{polling=false;busy=false;controls();}}
$('find').onclick=guarded(async()=>{if(busy)return;const url=$('url').value.trim();if(!file&&!url)throw Error('Choose a local video or paste a video link.');if(!$('rights').checked)throw Error('Confirm your permission to edit this source.');busy=true;controls();try{
 status('Preparing source',file?'Copying the video to the local workspace…':'Resolving video link…',2);
 const up=file?await upload(file):'';
 await api('analyze',{upload:up,url:file?'':url,name:file?file.name.replace(/\.[^.]+$/,''):'',rights:true,language:$('language').value,duration:$('duration').value,count:Number($('count').value),design,mode:$('mode').value,topic:$('topic').value,tracking:$('tracking').checked,trim:$('trim').checked,brand:settings.brand});await poll();
 }catch(e){busy=false;controls();status('Task failed',e.message,0);throw e;}});
$('render-preview').onclick=guarded(async()=>{if(busy||!current())return;busy=true;controls();try{const result=await api('preview',{project:project.id,clip:active});if(result.cached){await loadProject(project.id,true);busy=false;controls();return;}await poll();}catch(e){busy=false;controls();throw e;}});
$('export').onclick=guarded(async()=>{if(busy||!selected.size)return;busy=true;controls();try{await api('export',{project:project.id,clips:[...selected]});await poll();}catch(e){busy=false;controls();throw e;}});
function openEdit(){const c=current();if(!c||busy)return;$('edit-title').value=c.title;$('edit-description').value=c.description;$('edit-design').value=c.design;$('edit-track').checked=c.tracking;$('edit-trim').checked=c.trim;$('edit-brand').checked=JSON.stringify(c.brand)===JSON.stringify(settings.brand);$('cue-list').replaceChildren();c.cues.forEach(([a,b,t])=>{const line=el('div','cue');line.append(el('small','',time(a)+' – '+time(b)));const input=el('textarea');input.value=t;input.maxLength=150;input.rows=2;input.setAttribute('aria-label','Caption at '+time(a));line.append(input);$('cue-list').append(line);});$('edit-dialog').showModal();}
$('edit').onclick=openEdit;
$('save-edit').onclick=guarded(async()=>{const c=current();const cues=c.cues.map(([a,b],i)=>[a,b,$('cue-list').querySelectorAll('textarea')[i].value]);const updated=await api('clip',{project:project.id,clip:c.id,title:$('edit-title').value,description:$('edit-description').value,design:$('edit-design').value,tracking:$('edit-track').checked,trim:$('edit-trim').checked,brand:$('edit-brand').checked?settings.brand:{name:'',font:'Default',accent:'',logo:''},cues});Object.assign(c,updated);$('edit-dialog').close();activate(c.id);toast('Changes saved. Render a new preview or export.');});
$('settings').onclick=guarded(async()=>{$('brand-name').value=settings.brand.name;$('brand-font').value=settings.brand.font;$('brand-accent-on').checked=!!settings.brand.accent;$('brand-accent').value=settings.brand.accent||'#d376ad';$('default-mode').value=settings.mode;logoDraft=settings.brand.logo;$('brand-logo').value='';$('logo-status').textContent=logoDraft?'A logo is saved.':'No logo saved.';$('settings-dialog').showModal();const t=await api('tools');$('tools-list').replaceChildren();for(const [name,ok] of Object.entries(t))$('tools-list').append(el('span',ok?'tool-ok':'tool-missing',(ok?'✓ ':'○ ')+name.replace('_',' ')+(ok?'':' · missing')));});
$('remove-logo').onclick=()=>{logoDraft='';$('brand-logo').value='';$('logo-status').textContent='Logo will be removed.';};
$('save-settings').onclick=guarded(async()=>{if($('brand-logo').files.length)logoDraft=await upload($('brand-logo').files[0],'logo');settings=await api('settings',{brand:{name:$('brand-name').value,font:$('brand-font').value,accent:$('brand-accent-on').checked?$('brand-accent').value:'',logo:logoDraft},mode:$('default-mode').value});$('mode').value=settings.mode;$('settings-dialog').close();toast('Settings saved.');});
(async()=>{try{settings=await api('settings');$('mode').value=settings.mode;renderStyles();showPreview();await listProjects();const j=await api('job');if(j.status==='running'){busy=true;controls();await poll();}}catch(e){fail(e);}})();
