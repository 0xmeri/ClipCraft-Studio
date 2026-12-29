"""ClipCraft Studio | Local-first desktop workspace served on loopback."""
from __future__ import annotations
import argparse, contextlib, datetime, hashlib, importlib.util, json, mimetypes, os, pathlib, re, secrets, shutil, tempfile, textwrap, threading, time, urllib.parse, uuid, webbrowser, zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import engine as e

ROOT=pathlib.Path(__file__).resolve().parent
DATA=pathlib.Path(os.environ.get('CLIPCRAFT_DATA',str(ROOT/'workspace'))).resolve()
WEB=ROOT/'web'; PROJECTS=DATA/'projects'; UPLOADS=DATA/'uploads'; EXPORTS=DATA/'exports'
for d in (PROJECTS,UPLOADS,EXPORTS):d.mkdir(parents=True,exist_ok=True)
TOKEN=secrets.token_urlsafe(32)
EXTS={'.mp4','.mov','.mkv','.webm','.avi','.m4v','.ts','.flv'}
DESIGNS=set(e.DESIGN_INFO); LOCK=threading.RLock(); JOB={'status':'idle','message':'Ready','progress':0}; ACTIVE=None
ID=re.compile(r'^[a-f0-9]{32}$')
def new_id():return uuid.uuid4().hex
def now():return datetime.datetime.now().isoformat(timespec='seconds')
def project_dir(pid):
 if not isinstance(pid,str) or not ID.fullmatch(pid):raise ValueError('Invalid project ID.')
 return PROJECTS/pid
def project_load(pid):
 p=project_dir(pid)/'project.json'
 if not p.is_file():raise ValueError('Project not found.')
 return json.loads(p.read_text(encoding='utf-8'))
def project_save(p):
 p['updated']=now();e.atomic_json(project_dir(p['id'])/'project.json',p)
def source_path(p):
 d=project_dir(p['id']);s=d/p['source_file']
 if not s.is_file():raise ValueError('The original video is missing.')
 return s
def clip_get(p,cid):
 for c in p['clips']:
  if c['id']==cid:return c
 raise ValueError('Clip not found.')
def log(msg,progress=None):
 with LOCK:
  JOB['message']=str(msg)[:500]
  if progress is not None:JOB['progress']=progress
def launch(kind,pid,fn):
 global ACTIVE
 with LOCK:
  if JOB['status']=='running':raise ValueError('Another task is already running.')
  JOB.clear();JOB.update(status='running',kind=kind,project=pid,message='Starting…',progress=0)
  def target():
   try:
    result=fn()
    with LOCK:JOB.update(status='done',message='Ready',progress=100,result=result,project=pid)
   except Exception as exc:
    with LOCK:JOB.update(status='error',message=str(exc)[:1500],project=pid)
   finally:
    global ACTIVE
    with LOCK:ACTIVE=None
  ACTIVE=threading.Thread(target=target,daemon=True);ACTIVE.start()
 return {'project':pid}

def list_projects():
 out=[]
 for f in PROJECTS.glob('*/project.json'):
  try:
   p=json.loads(f.read_text(encoding='utf-8'))
   out.append({k:p.get(k) for k in ('id','title','updated','status','settings')}|{'count':len(p.get('clips',[])),'exported':sum(bool(c.get('export')) for c in p.get('clips',[]))})
  except (ValueError,OSError):continue
 return sorted(out,key=lambda z:z.get('updated') or '',reverse=True)
def settings_read():
 p=DATA/'settings.json'
 return json.loads(p.read_text(encoding='utf-8')) if p.is_file() else {'brand':{'name':'','font':'Default','accent':'','logo':''},'mode':'fast'}
def brand_check(b):
 if not isinstance(b,dict):raise ValueError('Invalid brand settings.')
 name=e.clean(b.get('name',''))[:35]
 font=b.get('font','Default')
 if font not in ('Default','Arial','Georgia','Verdana','Tahoma'):raise ValueError('Invalid font.')
 color=b.get('accent','')
 if color and not re.fullmatch(r'#[0-9a-fA-F]{6}',color):raise ValueError('Invalid accent color.')
 logo=b.get('logo','')
 if logo and (not re.fullmatch(r'[a-f0-9]{32}\.(?:png|jpg|jpeg|webp)',logo) or not (UPLOADS/logo).is_file()):raise ValueError('Logo not found.')
 return {'name':name,'font':font,'accent':color,'logo':logo}
def clean_settings(body):
 mode=body.get('mode','fast')
 if mode not in ('fast','full'):raise ValueError('Invalid analysis mode.')
 return {'brand':brand_check(body.get('brand') or {}),'mode':mode}
def options(body):
 design=body.get('design','modern');lang=body.get('language','en');mode=body.get('mode','fast')
 count=int(body.get('count',3));duration=body.get('duration','30-40')
 if design not in DESIGNS or lang not in ('en','tr') or mode not in ('fast','full') or count not in (1,3,5,10) or duration not in ('20-30','30-40','45-60'):raise ValueError('Invalid project options.')
 return {'design':design,'language':lang,'mode':mode,'count':count,'duration':duration,'topic':e.clean(body.get('topic',''))[:150],'tracking':bool(body.get('tracking',True)),'trim':bool(body.get('trim',False)),'brand':brand_check(body.get('brand') or settings_read()['brand'])}
def start_project(body):
 if JOB['status']=='running':raise ValueError('Another task is already running.')
 if body.get('rights') is not True:raise ValueError('Confirm that you have permission to download and edit the source.')
 opt=options(body);upload=body.get('upload','');url=str(body.get('url','')).strip()
 if bool(upload)==bool(url):raise ValueError('Choose one local video or one URL.')
 if upload:
  if not re.fullmatch(r'[a-f0-9]{32}\.[a-z0-9]+',upload) or pathlib.Path(upload).suffix not in EXTS or not (UPLOADS/upload).is_file():raise ValueError('Uploaded video not found.')
 else:e.validate_url(url)
 pid=new_id();folder=project_dir(pid);folder.mkdir()
 p={'id':pid,'title':e.clean(body.get('name',''))[:100] or 'Untitled project','created':now(),'status':'analyzing','settings':opt,'clips':[],'rights_confirmed':True}
 project_save(p)
 def run():
  try:
   if upload:
    ext=pathlib.Path(upload).suffix;src=folder/('source'+ext)
    shutil.move(str(UPLOADS/upload),src)
    src,rec=e.acquire(str(src),folder,log,local=True)
    rec['title']=p['title'];rec['subject']=e.choose_subject(p['title'])
   else:
    src,rec=e.acquire_url(url,folder,log)
    p['title']=rec['title'][:120]
   p['source_file']=src.name;p['source']=rec
   m=e.probe(src);p['duration']=m['duration']
   if not m['audio'] or not m['width'] or m['duration']<30:raise ValueError('Choose a video with English speech, at least 30 seconds long.')
   project_save(p);log('Detecting speech with Whisper…',15)
   rows=e.transcribe(src,folder,rec,0,m['duration'],log,opt['mode'])
   e.atomic_json(folder/'transcript.json',rows)
   log('Finding complete, distinct highlights…',65)
   lo,hi=map(int,opt['duration'].split('-'))
   passed,report=e.select_quality_clip(src,rows,m,rec,log,opt['mode'],lo,hi,opt['topic'],opt['count'])
   p['analysis']=report
   translation=e.load_turkish_translator(log) if opt['language']=='tr' else None
   for c in passed:
    if len(p['clips'])>=opt['count']:break
    a,b=c['start'],c['end']
    try:
     cues=e.caption_groups(rows,a,b) if not translation else e.translate_captions(e.sentence_cues(rows,a,b),translation)
     hook=c['hook'] if not translation else translation([c['first_sentence']])[0]
     hook=' '.join(hook.split()[:10])
     cid=new_id();thumb=folder/(cid+'.jpg')
     e.command([e.ff('ffmpeg'),'-v','error','-y','-ss',str(a+(b-a)*.35),'-i',src,'-frames:v','1','-vf','scale=480:-2',thumb])
     p['clips'].append({'id':cid,'start':a,'end':b,'title':hook,'caption_text':c['text'],'cues':[[x,y,' '.join(ls)] for x,y,ls in cues],'design':opt['design'],'quality':c['total_score'],'speech_fraction':c['speech_fraction'],'visual_score':c['visual_score'],'topic_matches':c.get('topic_matches',[]),'crop_x':c.get('crop_x'),'face_center':c.get('face_center'),'thumbnail':thumb.name,'trim':opt['trim'],'tracking':opt['tracking'],'brand':opt['brand'],'description':c['text'][:230]+'…' if len(c['text'])>230 else c['text'],'preview':None,'export':None})
    except Exception as exc:log('Candidate skipped: '+str(exc))
   if not p['clips']:raise RuntimeError('No candidate could be prepared. Try a different clip length or Full scan.')
   p['status']='ready';project_save(p);return {'count':len(p['clips'])}
  except Exception as exc:
   p['status']='error';p['error']=str(exc)[:1500];project_save(p);raise
 return launch('analyze',pid,run)

def validate_clip_edit(c,body):
 title=e.clean(body.get('title',c['title']))
 if not title or len(title)>120:raise ValueError('Enter a title of 1–120 characters.')
 des=body.get('design',c['design'])
 if des not in DESIGNS:raise ValueError('Invalid template.')
 brand=brand_check(body.get('brand',c['brand']))
 cues=body.get('cues',c['cues'])
 if len(cues)!=len(c['cues']):raise ValueError('Subtitle edits must keep original cue count and timing.')
 fixed=[]
 for old,new in zip(c['cues'],cues):
  if not isinstance(new,list) or len(new)!=3 or abs(float(new[0])-old[0])>.001 or abs(float(new[1])-old[1])>.001:raise ValueError('Subtitle timing cannot be changed in this editor.')
  t=e.clean(new[2])
  if not t or len(t)>150:raise ValueError('Each subtitle must contain 1–150 characters.')
  fixed.append([old[0],old[1],t])
 values={'title':title,'design':des,'brand':brand,'cues':fixed,'trim':bool(body.get('trim',c['trim'])),'tracking':bool(body.get('tracking',c['tracking'])),'description':e.clean(body.get('description',c['description']))[:1000]}
 if any(c.get(k)!=v for k,v in values.items()):
  c.update(values);c['preview']=None;c['export']=None
 return c
def save_clip(body):
 if JOB['status']=='running':raise ValueError('Wait for the current task to finish.')
 p=project_load(body['project']);c=clip_get(p,body['clip']);validate_clip_edit(c,body);project_save(p);return c

def silence_plan(cues,length):
 # Only remove subtitle-free gaps >=1.3s; retain 0.22s either side.
 keep=[];cursor=0
 for x,y in zip(cues,cues[1:]):
  gap=y[0]-x[1]
  if gap>=1.3:
   a=max(cursor,x[1]+.22);b=min(length,y[0]-.22)
   if b-a>.5:keep.append((cursor,a));cursor=b
 keep.append((cursor,length))
 return [(a,b) for a,b in keep if b-a>.05]
def remap_cues(cues,keep):
 out=[];pos=0
 for a,b in keep:
  for x,y,t in cues:
   lo,hi=max(a,x),min(b,y)
   if hi-lo>=.15:out.append([pos+lo-a,pos+hi-a,t])
  pos+=b-a
 return out
def trim_source(src,a,b,work,cues):
 keep=silence_plan(cues,b-a)
 if len(keep)==1:return src,a,b,cues,keep
 # Trim video and audio on the same boundaries, concatenate in source order.
 filters=[];labels=[]
 for i,(lo,hi) in enumerate(keep):
  filters.append(f'[0:v]trim=start={lo:.4f}:end={hi:.4f},setpts=PTS-STARTPTS[v{i}]')
  filters.append(f'[0:a]atrim=start={lo:.4f}:end={hi:.4f},asetpts=PTS-STARTPTS[a{i}]')
  labels.append(f'[v{i}][a{i}]')
 filters.append(''.join(labels)+f'concat=n={len(keep)}:v=1:a=1[outv][outa]')
 target=work/'trimmed.mp4'
 e.command([e.ff('ffmpeg'),'-v','error','-y','-ss',str(a),'-i',src,'-filter_complex_threads','2','-filter_complex',';'.join(filters),'-map','[outv]','-map','[outa]','-c:v','libx264','-preset','ultrafast','-crf','18','-c:a','aac','-b:a','192k',target])
 return target,0,sum(y-x for x,y in keep),remap_cues(cues,keep),keep

def make_clip(p,c,preview):
 folder=project_dir(p['id']);src=source_path(p);a,b=c['start'],c['end'];cues=c['cues'];original_length=b-a
 with tempfile.TemporaryDirectory(prefix='render-',dir=folder) as tmp:
  work=pathlib.Path(tmp);keep=[(0,b-a)]
  if c['trim']:src,a,b,cues,keep=trim_source(src,a,b,work,cues)
  meta=e.probe(src)
  rec={**p['source'],'face_center':c.get('face_center'),'crop_x':c.get('crop_x'),'caption_override':[[x,y,textwrap.wrap(t,28) if c['design']=='original' else [t]] for x,y,t in cues],'brand':c['brand']}
  if c['brand'].get('logo'):rec['logo_path']=str(UPLOADS/c['brand']['logo'])
  if c['tracking'] and c['design']!='original':
   log('Sampling face position for reframing…');rec['face_track']=e.face_track(src,a,b,meta['width'],meta['height'])
  suffix='preview' if preview else 'export';name=f"{c['id']}-{suffix}-{new_id()[:8]}"
  target=folder/(name+'.mp4')
  try:
   output=e.render(src,a,b,c['title'],[],rec,work,target,log,p['settings']['language'],None,p['settings']['mode'],c['design'],preview=preview)
   if preview:
    c['preview']=target.name;c['preview_duration']=output['duration'];c['framing']=output.get('framing',{}).get('focus','fit')
   else:
    verified=e.verify_rendered(target,target.with_suffix('.srt'),b-a)
    c['export']=target.name
    e.atomic_json(target.with_suffix('.json'),{'clipcraft_version':'13.0','title':c['title'],'description':c['description'],'source':p['source'].get('url'),'source_title':p['title'],'source_start':c['start'],'source_end':c['end'],'source_duration':original_length,'retained_ranges_relative':keep,'subtitle_language':p['settings']['language'],'design':c['design'],'quality_score_heuristic':c['quality'],'framing':output.get('framing'),'verification':verified,'rights_confirmed':p['rights_confirmed'],'published':False,'sha256':e.hash_file(target)})
   project_save(p)
   return target
  except Exception:
   for ext in ('.mp4','.srt','.json'):target.with_suffix(ext).unlink(missing_ok=True)
   raise
def run_preview(body):
 pid=body['project'];cid=body['clip'];p=project_load(pid);c=clip_get(p,cid)
 if c.get('preview') and (project_dir(pid)/c['preview']).is_file():return {'cached':True,'project':pid}
 return launch('preview',pid,lambda: {'preview':make_clip(p,c,True).name,'clip':cid})
def run_export(body):
 pid=body['project'];p=project_load(pid);ids=body.get('clips',[])
 if not isinstance(ids,list) or not ids or len(ids)>10 or len(set(ids))!=len(ids):raise ValueError('Select at least one clip.')
 clips=[clip_get(p,cid) for cid in ids]
 def run():
  successes=[];failures=[]
  for i,c in enumerate(clips,1):
   log(f'Exporting {i}/{len(clips)}…',100*(i-1)/len(clips))
   try:
    target=project_dir(pid)/c['export'] if c.get('export') else None
    if target is None or not target.is_file():target=make_clip(p,c,False)
    successes.append((c,target))
   except Exception as exc:failures.append({'clip':c['id'],'error':str(exc)[:400]})
  if not successes:raise RuntimeError('No clip was exported. '+str(failures))
  zipname=e.choose_subject(p['title'])+'-'+new_id()[:8]+'.zip';package=EXPORTS/zipname
  with zipfile.ZipFile(package,'w',zipfile.ZIP_STORED) as z:
   for i,(c,target) in enumerate(successes,1):
    stem=f'{i:02d}-{e.choose_subject(c["title"])}'
    for ext in ('.mp4','.srt','.json'):z.write(target.with_suffix(ext),stem+ext)
  return {'download':zipname,'count':len(successes),'failures':failures}
 return launch('export',pid,run)
def check_tools():
 result={x:bool(importlib.util.find_spec(x)) for x in ('faster_whisper','numpy','cv2','sentencepiece','ctranslate2','yt_dlp')}
 for x in ('ffmpeg','ffprobe'):
  try:e.ff(x);result[x]=True
  except RuntimeError:result[x]=False
 return result

class Handler(BaseHTTPRequestHandler):
 def log_message(self,*args):pass
 def reply(self,data,status=200):
  raw=json.dumps(data,ensure_ascii=False).encode()
  self.send_response(status);self.send_header('Content-Type','application/json; charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.end_headers();self.wfile.write(raw)
 def allowed(self):
  return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
 def authorized(self):
  return self.allowed() and secrets.compare_digest(self.headers.get('X-ClipCraft-Token',''),TOKEN)
 def send_file(self,p,download=False):
  if not p.is_file():self.send_error(404);return
  size=p.stat().st_size;lo,hi=0,size-1;status=200
  rng=self.headers.get('Range','')
  if rng:
   m=re.fullmatch(r'bytes=(\d+)-(\d*)',rng)
   if not m:self.send_error(416);return
   lo=int(m[1]);hi=min(size-1,int(m[2]) if m[2] else size-1)
   if lo>hi:self.send_error(416);return
   status=206
  self.send_response(status);self.send_header('Content-Type',mimetypes.guess_type(p.name)[0] or 'application/octet-stream');self.send_header('Content-Length',str(hi-lo+1));self.send_header('Accept-Ranges','bytes');self.send_header('X-Content-Type-Options','nosniff')
  if status==206:self.send_header('Content-Range',f'bytes {lo}-{hi}/{size}')
  if download:self.send_header('Content-Disposition',f'attachment; filename="{p.name}"')
  self.end_headers()
  try:
   with p.open('rb') as f:
    f.seek(lo);remaining=hi-lo+1
    while remaining:
     chunk=f.read(min(1024*1024,remaining))
     if not chunk:break
     self.wfile.write(chunk);remaining-=len(chunk)
  except (BrokenPipeError,ConnectionResetError):pass
 def do_GET(self):
  if not self.allowed():self.send_error(403);return
  path=urllib.parse.urlsplit(self.path).path;parts=path.strip('/').split('/')
  try:
   if path=='/':
    raw=(WEB/'index.html').read_text(encoding='utf8').replace('__CLIPCRAFT_TOKEN__',TOKEN).encode()
    self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(raw)));self.send_header('Cache-Control','no-store');self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' blob: data:; media-src 'self' blob:; connect-src 'self'; frame-ancestors 'none'");self.end_headers();self.wfile.write(raw);return
   if path in ('/style.css','/app.js'):return self.send_file(WEB/path[1:])
   if len(parts)==2 and parts[0]=='assets' and re.fullmatch(r'(original|dynamic|editorial|modern)\.jpg',parts[1]):return self.send_file(WEB/'assets'/parts[1])
   if not self.authorized() and parts[0]=='api':self.send_error(403);return
   if path=='/api/projects':return self.reply(list_projects())
   if path=='/api/job':return self.reply(dict(JOB))
   if path=='/api/settings':return self.reply(settings_read())
   if path=='/api/tools':return self.reply(check_tools())
   if len(parts)==3 and parts[:2]==['api','project']:return self.reply(project_load(parts[2]))
   # Media URLs are unguessable; the session token in the query also protects playback/download.
   query=urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
   if not secrets.compare_digest(query.get('token',[''])[0],TOKEN):self.send_error(403);return
   if len(parts)==3 and parts[0]=='media':
    p=project_dir(parts[1]);n=parts[2]
    if re.fullmatch(r'[a-f0-9]{32}(?:-(?:preview|export)-[a-f0-9]{8})?\.(?:jpg|mp4|srt|json)',n):return self.send_file(p/n)
   if len(parts)==2 and parts[0]=='download' and re.fullmatch(r'[A-Za-z0-9-]+\.zip',parts[1]):return self.send_file(EXPORTS/parts[1],True)
   self.send_error(404)
  except Exception as exc:self.reply({'error':str(exc)},400)
 def do_POST(self):
  if not self.authorized():self.send_error(403);return
  try:
   path=urllib.parse.urlsplit(self.path).path;length=int(self.headers.get('Content-Length','0'))
   if path=='/api/upload':
    name=urllib.parse.unquote(self.headers.get('X-Filename',''));ext=pathlib.Path(name).suffix.lower();kind=self.headers.get('X-Upload-Kind','video')
    allowed=EXTS if kind=='video' else {'.png','.jpg','.jpeg','.webp'}
    maximum=10*1024**3 if kind=='video' else 10*1024**2
    if ext not in allowed or not 0<length<=maximum:raise ValueError('Unsupported file or file too large.')
    e.check_disk(UPLOADS,length);uid=new_id()+ext;dst=UPLOADS/uid
    try:
     with dst.open('wb') as f:
      remaining=length
      while remaining:
       chunk=self.rfile.read(min(1024*1024,remaining))
       if not chunk:raise ValueError('Upload interrupted.')
       f.write(chunk);remaining-=len(chunk)
     if kind=='logo':
      raw=e.command([e.ff('ffprobe'),'-v','error','-show_streams','-of','json',dst])
      streams=json.loads(raw).get('streams',[])
      if not any(x.get('codec_type')=='video' and x.get('width',0)>0 and x.get('height',0)>0 for x in streams):raise ValueError('Invalid logo image.')
     return self.reply({'upload':uid})
    except Exception:dst.unlink(missing_ok=True);raise
   if not 0<length<=2*1024**2:raise ValueError('Invalid request size.')
   data=json.loads(self.rfile.read(length))
   if path=='/api/analyze':return self.reply(start_project(data))
   if path=='/api/clip':return self.reply(save_clip(data))
   if path=='/api/preview':return self.reply(run_preview(data))
   if path=='/api/export':return self.reply(run_export(data))
   if path=='/api/settings':
    settings=clean_settings(data);e.atomic_json(DATA/'settings.json',settings);return self.reply(settings)
   self.send_error(404)
  except Exception as exc:self.reply({'error':str(exc)},400)

def main():
 parser=argparse.ArgumentParser(description='ClipCraft Studio — local video workspace')
 parser.add_argument('--port',type=int,default=8765);parser.add_argument('--no-browser',action='store_true')
 args=parser.parse_args();server=ThreadingHTTPServer(('127.0.0.1',args.port),Handler)
 address=f'http://127.0.0.1:{server.server_port}/'
 print('ClipCraft Studio is running at '+address+'\nKeep this window open while editing. Press Ctrl+C to stop.',flush=True)
 if not args.no_browser:webbrowser.open(address)
 try:server.serve_forever()
 except KeyboardInterrupt:pass
 finally:server.server_close()
if __name__=='__main__':main()
