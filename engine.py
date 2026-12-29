"""ClipCraft Studio — local video processing engine.
Based on V9; multi-candidate editorial and technical quality gates; English or Turkish subtitles. No Google Cloud credentials or publishing code is used.
Use only videos you are allowed to download and edit.
"""
from __future__ import annotations
import stat, urllib.request, zipfile, time
import argparse, datetime as dt, hashlib, html, json, math, os, pathlib, queue, re, shutil, subprocess, sys, tempfile, textwrap, threading, urllib.parse as urlp, wave

ROOT=pathlib.Path(__file__).resolve().parent
OUT=ROOT/'outputs'/'ClipCraft'
LANGUAGES={'English':'en','Turkish':'tr'}
MODEL_URL='https://argos-net.com/v1/translate-en_tr-1_5.argosmodel'
MODEL_ROOT=ROOT/'models'/'argos-en-tr-1.5'
MODEL_SHA256='2d553a00880a0c21dea5b1c375535659e6bf18c9bf2ce9847c2a2fd2ff50316a'

CHUNK_SECONDS=300
CHUNK_OVERLAP=12
FAST_WINDOW=60
MODES={'Quick scan':'fast','Full scan':'full'}
DESIGNS={
 'Original': 'original',
 'Dynamic': 'dynamic',
 'Editorial': 'editorial',
 'Modern': 'modern',
}
DESIGN_INFO={
 'original':'Classic dark layout with yellow captions.',
 'dynamic':'Full-screen 9:16 crop with bold white and yellow captions.',
 'editorial':'Dark editorial layout with cream serif text.',
 'modern':'Pink-lavender gradient, rounded portrait frame and white caption card.',
}
DISK_RESERVE=1024**3
MIN_DURATION=30


def clean(s):return re.sub(r'\s+',' ',html.unescape(str(s or ''))).strip()
def atomic_json(path,d):
 tmp=path.with_suffix(path.suffix+'.tmp')
 tmp.write_text(json.dumps(d,ensure_ascii=False,indent=2),encoding='utf-8');tmp.replace(path)
def hash_file(path):
 with path.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def ff(name):
 local=ROOT/(name+('.exe' if os.name=='nt' else ''))
 p=str(local) if local.is_file() else shutil.which(name)
 if not p:raise RuntimeError(f'{name} not found. Install FFmpeg and FFprobe.')
 return p
def command(args,cwd=None):
 kw={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
 p=subprocess.run([str(x) for x in args],cwd=cwd,capture_output=True,text=True,encoding='utf-8',errors='replace',**kw)
 if p.returncode:raise RuntimeError((p.stderr or p.stdout)[-2500:])
 return p.stdout
def probe(path):
 data=json.loads(command([ff('ffprobe'),'-v','error','-show_format','-show_streams','-of','json',path]))
 video=next((s for s in data['streams'] if s['codec_type']=='video' and not s.get('disposition',{}).get('attached_pic')),None)
 return {'duration':float(data['format']['duration']),'width':video['width'] if video else None,'height':video['height'] if video else None,'audio':any(s['codec_type']=='audio' for s in data['streams'])}
def choose_subject(s):
 name=re.sub(r'[^A-Za-z0-9]+','-',s).strip('-')[:40].rstrip('-')
 return name or 'Video'
def validate_url(link):
 import ipaddress
 p=urlp.urlsplit(link)
 if p.scheme!='https' or not p.hostname or p.username or p.password:
  raise ValueError('Enter a valid public HTTPS video URL.')
 host=p.hostname.lower()
 if host=='localhost' or host.endswith(('.local','.internal','.localhost')):
  raise ValueError('Local network URLs are not supported. Select a local file.')
 try:ip=ipaddress.ip_address(host)
 except ValueError:ip=None
 if ip is not None and not ip.is_global:raise ValueError('Local network URLs are not supported.')
 return p
def source_record(info,link):
 title=clean(info.get('title')) or 'Interview'
 return {'title':title,'publisher':clean(info.get('uploader') or info.get('channel') or urlp.urlsplit(link).hostname or 'Local file'),'subject':choose_subject(title),'url':link,'page':link,'duration':info.get('duration'),'language':clean(info.get('language') or 'en'),'license':clean(info.get('license')) or 'unknown','source_id':str(info.get('id') or '')}
def validate_info(info):
 if not isinstance(info,dict):raise RuntimeError('Unable to read video metadata.')
 if info.get('_type') in ('playlist','multi_video','url','url_transparent') or info.get('entries') is not None:
  raise RuntimeError('Enter one video URL. Channels and playlists are not supported.')
 if info.get('is_live') or info.get('live_status') in ('is_live','is_upcoming','post_live'):
  raise RuntimeError('Live or unfinished streams are not supported.')
 if info.get('has_drm') is True or info.get('availability') in ('private','premium_only','subscriber_only','needs_auth'):
  raise RuntimeError('Protected videos or videos requiring an account are not supported.')
 duration=info.get('duration')
 if duration is not None and (not math.isfinite(float(duration)) or float(duration)<MIN_DURATION):
  raise RuntimeError('Source video must be at least 30 seconds.')
 formats=info.get('formats') or []
 if formats and all(f.get('has_drm') is True for f in formats):
  raise RuntimeError('DRM-protected video is not supported.')
def check_disk(path,extra=0):
 if shutil.disk_usage(path).free<DISK_RESERVE+extra:
  raise RuntimeError('Insufficient disk space. Keep at least 1 GB free for temporary files.')

def ytdlp_options(work,log):
 class Logger:
  def debug(self,msg):pass
  def warning(self,msg):log('Source warning: '+str(msg)[:400])
  def error(self,msg):log('Source error: '+str(msg)[:400])
 def progress(d):
  if d.get('status')=='downloading':
   total=d.get('downloaded_bytes',0) or 0
   check_disk(work)
   log(f'Downloading video: {total//(1024*1024)} MB')
  elif d.get('status')=='finished':log('Download complete; preparing audio and video...')
 return {'logger':Logger(),'quiet':True,'noplaylist':True,'playlist_items':'1','extract_flat':'in_playlist',
  'outtmpl':str(work/'source.%(ext)s'),'ffmpeg_location':str(pathlib.Path(ff('ffmpeg')).parent),
  'format':'bv*[height<=1080]+ba/b[height<=1080]/b',
  'merge_output_format':'mp4/mkv','socket_timeout':25,'retries':2,'fragment_retries':2,
  'allow_unplayable_formats':False,'restrictfilenames':True,'overwrites':False,'ignoreerrors':False,
  'js_runtimes':{'deno':{},'node':{}},'progress_hooks':[progress],
  'writethumbnail':False,'writeinfojson':False,'writesubtitles':False,'writeautomaticsub':False}
def acquire_url(link,work,log):
 validate_url(link)
 try:from yt_dlp import YoutubeDL
 except ImportError:raise RuntimeError('yt-dlp is missing. Run: py -m pip install -U "yt-dlp[default]"')
 opts=ytdlp_options(work,log)
 log('Inspecting video source...')
 try:
  with YoutubeDL(opts) as ydl:info=ydl.extract_info(link,download=False)
  validate_info(info)
  # Allow long sources, but prefer 720p for >45 min to reduce download/storage.
  duration=float(info.get('duration') or 0)
  if duration>45*60:
   opts['format']='bv*[height<=720]+ba/b[height<=720]/bv*[height<=1080]+ba/b'
  check_disk(work)
  log('Source: '+clean(info.get('title'))[:100])
  expected_id=info.get('id')
  def match_filter(item,*,incomplete=False):
   if item.get('id') and expected_id and item['id']!=expected_id:return 'Source identity changed.'
   if incomplete:return None
   try:validate_info(item)
   except (ValueError,RuntimeError) as e:return str(e)
   return None
  with YoutubeDL({**opts,'match_filter':match_filter}) as ydl:result=ydl.extract_info(link,download=True)
  validate_info(result)
  if expected_id and result.get('id')!=expected_id:raise RuntimeError('Source identity changed.')
 except Exception as e:
  raise RuntimeError('Unable to acquire source. Check download permission, access, yt-dlp version and JavaScript runtime.\n'+str(e)[-1200:]) from e
 files=[p for p in work.iterdir() if p.is_file() and p.stem=='source' and p.suffix.lower() in ('.mp4','.mkv','.webm','.mov','.avi','.m4v','.ts','.flv')]
 if len(files)!=1:raise RuntimeError('Could not obtain a single complete video file.')
 path=files[0]
 check_disk(work)
 return path,source_record(result,link)
def acquire(source,work,log,local=False):
 if not local:return acquire_url(source,work,log)
 path=pathlib.Path(source).expanduser().resolve()
 if not path.is_file() or path.suffix.lower() not in ('.mp4','.mkv','.mov','.webm','.avi','.m4v','.ts','.flv'):
  raise ValueError('Select a valid local video file.')
 check_disk(work)
 log('Local video selected: '+path.name)
 return path,source_record({'title':path.stem,'uploader':'Local file'},path.as_uri())

def segment_plan(duration,chunk=CHUNK_SECONDS,overlap=CHUNK_OVERLAP):
 # All time is covered, with context on both sides of each internal boundary.
 if not math.isfinite(duration) or duration<MIN_DURATION or chunk<=0 or overlap<0:
  raise ValueError('Invalid analysis duration.')
 for i in range(math.ceil(duration/chunk)):
  a=i*chunk;b=min(duration,(i+1)*chunk)
  yield a,b,max(0,a-overlap),min(duration,b+overlap)

def analysis_plan(duration,mode='fast'):
 if mode not in ('fast','full'):raise ValueError('Unknown analysis mode.')
 if mode=='full':return list(segment_plan(duration))
 if not math.isfinite(duration) or duration<MIN_DURATION:raise ValueError('Invalid analysis duration.')
 # Short videos are fully scanned; longer videos use three disjoint windows.
 if duration<=180:return [(0,duration,0,duration)]
 w=FAST_WINDOW
 # Samples include the ending to avoid the common "always first clip" problem.
 starts=[0,(duration-w)/2,duration-w]
 return [(a,a+w,a,a+w) for a in starts]

def transcribe(path,work,rec,start,span,log,mode='fast'):
 # Load Whisper once. Only a few minutes of decoded audio are held at a time.
 try:
  from faster_whisper import WhisperModel
  import numpy as np
 except ImportError:raise RuntimeError('Whisper is missing. Run the setup command in README.')
 eng=str(rec.get('language','')).lower().startswith('en')
 modelname='base.en' if eng else 'base'
 plan=analysis_plan(span,mode)
 log('Preparing Whisper: '+('quick scan' if mode=='fast' else 'full video scan'))
 try:
  model=WhisperModel(modelname,device='cpu',compute_type='int8',cpu_threads=min(6,os.cpu_count() or 4),local_files_only=True)
 except Exception:
  model=WhisperModel(modelname,device='cpu',compute_type='int8',cpu_threads=min(6,os.cpu_count() or 4))
 wav=work/'speech.wav';rows=[];count=len(plan)
 for i,(lo,hi,read_lo,read_hi) in enumerate(plan,1):
  log(f'Speech analysis {i}/{count} | {lo/60:.1f}–{hi/60:.1f} min | {100*(i-1)/count:.0f}')
  check_disk(work)
  offset=start+read_lo
  command([ff('ffmpeg'),'-hide_banner','-loglevel','error','-y','-ss',str(offset),'-i',path,'-t',str(read_hi-read_lo),'-vn','-ac','1','-ar','16000',wav])
  with wave.open(str(wav),'rb') as f:audio=np.frombuffer(f.readframes(f.getnframes()),dtype='<i2').astype(np.float32)/32768
  # Silent regions are analyzed and counted, not treated as fatal errors.
  if not len(audio) or float(np.max(np.abs(audio)))<.002:
   wav.unlink(missing_ok=True);continue
  segs,info=model.transcribe(audio,language='en' if eng else None,task='transcribe',word_timestamps=True,vad_filter=True,beam_size=1 if mode=='fast' else 4,condition_on_previous_text=False)
  if info.language!='en' or float(getattr(info,'language_probability',1))<.60:
   wav.unlink(missing_ok=True);continue
  for seg in segs:
   if seg.no_speech_prob>.62 or seg.avg_logprob<-1.2:continue
   words=[]
   for w in seg.words or []:
    if w.start is None or w.end is None or not clean(w.word):continue
    x=float(w.start)+offset;y=float(w.end)+offset
    # Each midpoint is owned by exactly one analysis window.
    if start+lo<=(x+y)/2<start+hi and y>x:
     words.append({'start':x,'end':y,'text':clean(w.word),'probability':float(getattr(w,'probability',.8) or 0)})
   if words:rows.append({'start':words[0]['start'],'end':words[-1]['end'],'text':' '.join(w['text'] for w in words),'words':words})
  wav.unlink(missing_ok=True)
  del audio
 if sum(len(r['words']) for r in rows)<30:raise RuntimeError('Not enough reliable English speech was found.'+(' Try Full scan.' if mode=='fast' else ''))
 log(f'Analysis complete: {sum(b-a for a,b,_,_ in plan)/60:.1f}/{span/60:.1f} minutes, {count} sections.')
 return rows
# Editorial guardrails: evaluate all complete speech windows, then inspect the picture of
# several distinct finalists. Scores are local heuristics, not audience predictions.
INTRO=re.compile(r"^(?:hi\b|hello\b|hey (?:guys|everyone|there)\b|welcome\b|good (?:morning|evening)\b|thank(?:s| you) for (?:joining|having|watching)|you(?:'re| are) watching|today (?:we|i) (?:are|am|have|will|want)|we(?:'re| are) (?:here|joined|back)|joining (?:us|me)|let's (?:get started|begin)|how are you\b|before we (?:start|begin))",re.I)
OUTRO=re.compile(r"\b(?:like and subscribe|subscribe to (?:our|the|my) channel|thanks for watching|thank you for watching|see you next time|follow us on|don't forget to subscribe)\b",re.I)
FRAGMENT=re.compile(r"^(?:and|but|so|because|then|which|also|yeah|yes|no|well|um|uh|like|i mean|you know)\b",re.I)
DANGLING=re.compile(r"\b(?:and|but|because|so|or|to|the|a|an|with|of|that|which)\s*[.!?]?$",re.I)
THEMES=(r'\b(memory|memories|remember)\b',r'\b(friends|team|family|people|members)\b',r'\b(first|favorite|favourite|dream)\b',r'\b(stage|tour|performance|work|career|project|business)\b',r'\b(love|fun|feel|life|home)\b',r'\b(learn|learned|realized|surprised|challenge|difficult|important|experience)\b')
def editorial_candidates(rows,duration,minimum=30,maximum=40,topic=''):
 import bisect
 ws=sorted((w for s in rows for w in s['words'] if 0<=w['start']<w['end']<=duration+.15),key=lambda w:w['start'])
 points=[0]+[i+1 for i,w in enumerate(ws[:-1]) if re.search(r'[.!?]["\']?$',w['text']) and ws[i+1]['start']>=w['end']-.08]
 ends=sorted(set(points[1:]+([len(ws)] if ws and re.search(r'[.!?]["\']?$',ws[-1]['text']) else [])))
 choices=[];rejections={}
 def reject(reason):rejections[reason]=rejections.get(reason,0)+1
 for i in points:
  if i>=len(ws):continue
  a=max(0,ws[i]['start']-.16)
  if a>duration-minimum:continue
  for ix in range(bisect.bisect_right(ends,i),len(ends)):
   j=ends[ix]
   b=min(duration,ws[j-1]['end']+.24);length=b-a
   if length>maximum:break
   if length<minimum:continue
   chunk=ws[i:j];t=' '.join(w['text'] for w in chunk);first=' '.join(w['text'] for w in chunk[:16])
   if INTRO.search(first) or OUTRO.search(t):reject('intro_outro');continue
   if FRAGMENT.search(first) or DANGLING.search(t):reject('fragment');continue
   if not max(12,int(minimum*.7))<=len(chunk)<=int(maximum*3.5):reject('word_count');continue
   voiced=sum(max(0,w['end']-w['start']) for w in chunk)
   coverage=min(1,voiced/length)
   gap=max([0]+[max(0,y['start']-x['end']) for x,y in zip(chunk,chunk[1:])])
   conf=sum(float(w.get('probability',.8)) for w in chunk)/len(chunk)
   # A question alone is not an interview answer.
   if coverage<.40 or gap>2.6 or conf<.65:reject('speech_quality');continue
   if t.endswith('?'):reject('unanswered_end');continue
   groups=caption_groups([{'words':chunk}],a,b)
   if len(groups)<5:reject('captions');continue
   fast=sum(len(' '.join(ls))/max(.15,y-x)>25 for x,y,ls in groups)/len(groups)
   if fast>.35:reject('fast_subtitles');continue
   theme=sum(bool(re.search(p,t,re.I)) for p in THEMES)
   hook=bool(re.search(r'\?|\b(?:first|favorite|remember|never|surprised|realized|important|love|dream)\b',first,re.I))
   # Prefer a concrete opening and a complete answer. Avoid generic topic-only scores.
   specificity=len(set(re.findall(r"[a-z]{4,}",t.lower())))/max(1,len(chunk))
   score=40+18*coverage+16*conf+min(12,theme*3)+5*hook+min(5,specificity*10)-gap*2-abs(length-(minimum+maximum)/2)*.35-fast*12
   topic_tokens=set(re.findall(r'[a-z]{3,}',topic.lower()));topic_matches=sorted(topic_tokens & set(re.findall(r'[a-z]{3,}',t.lower())))
   score+=min(9,3*len(topic_matches))
   choices.append({'topic_matches':topic_matches,'start':round(a,3),'end':round(b,3),'transcript_score':round(min(100,score),1),'speech_fraction':round(coverage,3),'largest_pause_seconds':round(gap,2),'mean_word_confidence':round(conf,3),'fast_caption_fraction':round(fast,3),'text':t,'first_sentence':re.split(r'(?<=[.!?])\s+',t,maxsplit=1)[0]})
 return sorted(choices,key=lambda x:(-x['transcript_score'],x['start'])),rejections

def sample_picture(src,a,b,w,h):
 import numpy as np
 scale=min(320/w,320/h);sw=max(2,int(w*scale)//2*2);sh=max(2,int(h*scale)//2*2)
 kw={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
 p=subprocess.run([ff('ffmpeg'),'-hide_banner','-loglevel','error','-ss',str(a),'-i',str(src),'-t',str(b-a),'-an','-vf',f'fps=1,scale={sw}:{sh},format=gray','-f','rawvideo','-pix_fmt','gray','pipe:1'],capture_output=True,**kw)
 if p.returncode:raise RuntimeError('Frame analysis failed: '+p.stderr.decode(errors='replace')[-500:])
 n=len(p.stdout)//(sw*sh)
 if n<10:raise RuntimeError('Not enough frames for visual review.')
 return np.frombuffer(p.stdout[:n*sw*sh],dtype=np.uint8).reshape(n,sh,sw)
def picture_quality(frames,w,h):
 import numpy as np
 f=frames.astype(np.float32)
 brightness=f.mean(axis=(1,2));contrast=f.std(axis=(1,2))
 edge=(np.abs(np.diff(f,axis=1)).mean(axis=(1,2))+np.abs(np.diff(f,axis=2)).mean(axis=(1,2)))/2
 movement=np.abs(np.diff(f,axis=0)).mean(axis=(1,2))
 bad=float(np.mean((brightness<22)|(brightness>245)|(contrast<9)))
 static=float(np.mean(movement<.65)) if len(movement) else 1
 abrupt=float(np.mean(movement>45)) if len(movement) else 0
 sharp=float(np.median(edge))
 score=max(0,min(100,90-80*bad-35*static-25*abrupt+min(10,sharp)))
 # Optional face geometry; no face identity recognition. A stable single person is safe to crop.
 face_coverage=None;crop=None;face_center=None
 try:
  import cv2
  detector=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
  if not detector.empty():
   boxes=[];dominant=[]
   for frame in frames:
    faces=detector.detectMultiScale(frame,scaleFactor=1.12,minNeighbors=5,minSize=(20,20))
    if len(faces)==1:boxes.append(tuple(int(v) for v in faces[0]))
    if len(faces):
     ranked=sorted(faces,key=lambda r:int(r[2])*int(r[3]),reverse=True)
     if len(ranked)==1 or int(ranked[0][2])*int(ranked[0][3])>=1.65*int(ranked[1][2])*int(ranked[1][3]):
      x,y,fw,fh=ranked[0];dominant.append(((float(x)+fw/2)/frames.shape[2],(float(y)+fh/2)/frames.shape[1]))
   if len(dominant)>=max(3,len(frames)*.35):
    med=np.median(dominant,axis=0)
    # Only use a stable dominant face; avoid jumping between guests.
    if float(np.median(np.abs(np.array(dominant)[:,0]-med[0])))<.12:
     face_center=[round(float(med[0]),4),round(float(med[1]),4)]
   face_coverage=len(boxes)/len(frames)
   if face_coverage>=.8 and w/h>=9/16:
    sw=frames.shape[2];cw=h*9/16
    left=min(x for x,y,fw,fh in boxes)/sw*w;right=max(x+fw for x,y,fw,fh in boxes)/sw*w
    center=(left+right)/2
    if right-left<cw*.72:
     candidate=max(0,min(w-cw,center-cw/2))
     if left>=candidate+.04*cw and right<=candidate+.96*cw:crop=int(candidate)//2*2
 except (ImportError,AttributeError):pass
 return {'visual_score':round(score,1),'bad_frame_fraction':round(bad,3),'static_frame_fraction':round(static,3),'abrupt_change_fraction':round(abrupt,3),'edge_detail':round(sharp,2),'single_face_fraction':None if face_coverage is None else round(face_coverage,3),'crop_x':crop,'face_center':face_center,'passed':bad<=.15 and static<=.85 and sharp>=1.1}
def select_quality_clip(src,rows,meta,rec,log,mode='fast',minimum=30,maximum=40,topic='',count=3):
 choices,rejected=editorial_candidates(rows,meta['duration'],minimum,maximum,topic)
 if not choices:raise RuntimeError('No suitable complete-sentence clips found for the chosen duration.'+(' Try Full scan.' if mode=='fast' else ' No output was created.'))
 finalists=[]
 def add(c):
  if any(max(0,min(c['end'],p['end'])-max(c['start'],p['start']))/min(c['end']-c['start'],p['end']-p['start'])>.25 for p in finalists):return
  finalists.append(c)
 # Every 15-minute region with eligible speech gets its best candidate checked.
 regional={}
 for c in choices:regional.setdefault(int(c['start']//900),c)
 if mode=='full':
  for c in regional.values():add(c)
 # In addition, evaluate the global top-ranked non-overlapping alternatives.
 extra_budget=max(6,count*3) if mode=='fast' else max(8,count*3,min(24,math.ceil(meta['duration']/600)*3))
 initial=len(finalists)
 for c in choices:
  add(c)
  if len(finalists)>=initial+extra_budget:break
 log(f'{len(choices)} speech candidates found; {len(finalists)} distinct clips will be visually reviewed.')
 for k,c in enumerate(finalists,1):
  log(f'Visual quality review {k}/{len(finalists)}...')
  try:
   frames=sample_picture(src,c['start'],c['end'],meta['width'],meta['height'])
   v=picture_quality(frames,meta['width'],meta['height'])
  except RuntimeError as e:
   c.update(accepted=False,visual_error=str(e)[:500]);continue
  c.update(v)
  c['total_score']=round(.65*c['transcript_score']+.35*c['visual_score'],1)
  c['accepted']=v['passed'] and c['total_score']>=72
 passed=sorted((c for c in finalists if c['accepted']),key=lambda c:c['total_score'],reverse=True)
 if not passed:raise RuntimeError('No candidate passed the speech and visual quality thresholds.'+(' Try Full scan.' if mode=='fast' else ' No output was created.'))
 # Use actual spoken words as the headline, not an invented paraphrase.
 for c in passed:
  text=c['first_sentence'].strip()
  headline=' '.join(text.split()[:10])
  if headline!=text:headline=headline.rstrip(',.!?')+'…'
  c['hook']=headline
 plan=analysis_plan(meta['duration'],mode)
 report={'source_duration_seconds':meta['duration'],'analysis_mode':mode,'analyzed_seconds':sum(b-a for a,b,_,_ in plan),'analysis_windows':[[a,b] for a,b,_,_ in plan],'analysis_chunk_count':len(plan),'regional_candidate_count':len(regional),'candidate_count':len(choices),'rejected_transcript_windows':rejected,'finalists':[{k:v for k,v in c.items() if k not in ('text','first_sentence')} for c in finalists],'method':('Sampled transcript' if mode=='fast' else 'Full transcript')+' + sampled grayscale frames; heuristic thresholds, not semantic or human approval.'}
 return passed,report
def verify_rendered(path,srt,length):
 # Read entire output, not just the MP4 header.
 command([ff('ffmpeg'),'-hide_banner','-v','error','-xerror','-i',path,'-map','0:v:0','-map','0:a:0','-f','null','-'])
 kw={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
 p=subprocess.run([ff('ffmpeg'),'-hide_banner','-i',str(path),'-vn','-af','volumedetect','-f','null','-'],capture_output=True,text=True,encoding='utf-8',errors='replace',**kw)
 if p.returncode:raise RuntimeError('Audio verification failed.')
 m=re.search(r'mean_volume:\s*(-?[\d.]+) dB',p.stderr)
 if not m or float(m.group(1))< -38:raise RuntimeError('Output audio is too quiet or silent.')
 content=srt.read_text(encoding='utf-8')
 stamps=re.findall(r'(\d\d):(\d\d):(\d\d),(\d\d\d) --> (\d\d):(\d\d):(\d\d),(\d\d\d)',content)
 def sec(v):return int(v[0])*3600+int(v[1])*60+int(v[2])+int(v[3])/1000
 last=0
 if len(stamps)<5:raise RuntimeError('Not enough subtitle cues.')
 for t in stamps:
  a,b=sec(t[:4]),sec(t[4:])
  if a<last-.002 or b<=a or b>length+.05:raise RuntimeError('Invalid subtitle timing.')
  last=b
 return {'decoded_without_error':True,'subtitle_count':len(stamps),'mean_audio_db':float(m.group(1))}

def ass_time(sec):
 n=max(0,round(sec*100));h,n=divmod(n,360000);m,n=divmod(n,6000);s,n=divmod(n,100);return f'{h}:{m:02}:{s:02}.{n:02}'
def srt_time(sec):
 n=max(0,round(sec*1000));h,n=divmod(n,3600000);m,n=divmod(n,60000);s,n=divmod(n,1000);return f'{h:02}:{m:02}:{s:02},{n:03}'
def safe(s):return clean(s).replace('\\','/').replace('{','(').replace('}',')')
def caption_groups(rows,a,b):
 words=[dict(w) for s in rows for w in s['words'] if w['start']>=a-.12 and w['end']<=b+.08]
 groups=[];g=[]
 for w in words:
  if g and (len(' '.join(q['text'] for q in g)+' '+w['text'])>47 or len(g)>=7 or w['start']-g[-1]['end']>.55 or w['end']-g[0]['start']>3.15):
   groups.append(g);g=[]
  g.append(w)
  if re.search(r'[.!?]$',w['text']) and len(g)>=2:groups.append(g);g=[]
 if g:groups.append(g)
 out=[]
 for i,g in enumerate(groups):
  s=max(0,g[0]['start']-a);e=min(b-a,g[-1]['end']-a+.17)
  if i+1<len(groups):e=min(e,groups[i+1][0]['start']-a)
  if e-s>=.15:out.append((s,e,textwrap.wrap(' '.join(w['text'] for w in g),28,break_long_words=False,break_on_hyphens=False)))
 return out
def load_turkish_translator(log=print):
 # Argos bilingual model (official index), CTranslate2 is already used by Whisper.
 # The model is downloaded once; no captions or audio are sent to a translation service.
 try:
  import ctranslate2
  import sentencepiece as spm
 except ImportError as e:
  raise RuntimeError('For Turkish translation, install sentencepiece using pip.') from e
 if not (MODEL_ROOT/'model'/'model.bin').is_file() or not (MODEL_ROOT/'sentencepiece.model').is_file():
  log('Downloading the free English-to-Turkish translation model (first use only)...')
  MODEL_ROOT.parent.mkdir(parents=True,exist_ok=True)
  with tempfile.TemporaryDirectory(prefix='argos-',dir=MODEL_ROOT.parent) as temp:
   temp=pathlib.Path(temp);archive=temp/'model.zip';stage=temp/'model'
   req=urllib.request.Request(MODEL_URL,headers={'User-Agent':'ClipCraft-local-editor/1.0'})
   try:
    with urllib.request.urlopen(req,timeout=60) as source,archive.open('wb') as f:
     total=0
     while chunk:=source.read(1024*1024):
      total+=len(chunk)
      if total>350*1024*1024:raise RuntimeError('Model file exceeded the size limit.')
      f.write(chunk)
    if hash_file(archive)!=MODEL_SHA256:raise RuntimeError('Model checksum mismatch.')
    with zipfile.ZipFile(archive) as z:
     infos=z.infolist()
     if sum(i.file_size for i in infos)>700*1024*1024 or len(infos)>10000:raise RuntimeError('Invalid model archive.')
     for i in infos:
      parts=pathlib.PurePosixPath(i.filename).parts
      if not parts or any(x in ('..','/') or ':' in x or chr(92) in x for x in parts) or stat.S_ISLNK(i.external_attr>>16):
       raise RuntimeError('Unsafe model archive.')
     z.extractall(stage)
    metadata=next(stage.rglob('metadata.json'),None)
    if metadata is None:raise RuntimeError('Model metadata missing.')
    root=metadata.parent
    meta=json.loads(metadata.read_text(encoding='utf-8'))
    if meta.get('from_code')!='en' or meta.get('to_code')!='tr':raise RuntimeError('Incorrect model language.')
    if not (root/'model'/'model.bin').is_file() or not (root/'sentencepiece.model').is_file():
     raise RuntimeError('Unsupported translation model format.')
    if MODEL_ROOT.exists():shutil.rmtree(MODEL_ROOT)
    root.replace(MODEL_ROOT)
   except Exception as e:
    raise RuntimeError('Unable to download or install the Turkish model. Check your internet connection and retry. '+str(e)) from e
 meta=json.loads((MODEL_ROOT/'metadata.json').read_text(encoding='utf-8'))
 tokenizer=spm.SentencePieceProcessor(model_file=str(MODEL_ROOT/'sentencepiece.model'))
 engine=ctranslate2.Translator(str(MODEL_ROOT/'model'),device='cpu',compute_type='int8',intra_threads=min(6,os.cpu_count() or 4))
 prefix=meta.get('target_prefix') or ''
 def translate_many(texts):
  if not texts:return []
  tokens=[tokenizer.encode(t,out_type=str) for t in texts]
  results=engine.translate_batch(tokens,beam_size=4,replace_unknowns=True,max_batch_size=16,target_prefix=[[prefix]]*len(tokens) if prefix else None)
  translated=[]
  for r in results:
   h=r.hypotheses[0]
   if prefix and h and h[0]==prefix:h=h[1:]
   translated.append(clean(tokenizer.decode(h)))
  if len(translated)!=len(texts) or any(not t for t in translated):raise RuntimeError('Turkish subtitle translation is incomplete.')
  return translated
 return translate_many

def sentence_cues(rows,a,b):
 # Use actual Whisper word boundaries, not the English display-line wraps.
 # This preserves negation and phrases that span two subtitle lines.
 words=[w for row in rows for w in row['words'] if w['start']>=a-.12 and w['end']<=b+.08]
 groups=[];g=[]
 for w in words:
  if g and (w['start']-g[-1]['end']>1.2 or w['end']-g[0]['start']>22):
   groups.append(g);g=[]
  g.append(w)
  if re.search(r'[.!?]["\']?$',w['text']):groups.append(g);g=[]
 if g:groups.append(g)
 cues=[]
 for i,g in enumerate(groups):
  x=max(0,g[0]['start']-a);y=min(b-a,g[-1]['end']-a+.17)
  if i+1<len(groups):y=min(y,groups[i+1][0]['start']-a)
  if y-x>=.15:cues.append((x,y,[' '.join(w['text'] for w in g)]))
 return cues

def translate_captions(groups,translate_many):
 # Translate complete sentences when possible, then reflow translated captions within
 # their original sentence intervals. Translation timing is approximate, not word-aligned.
 batches=[];batch=[]
 for cue in groups:
  if batch and (cue[0]-batch[-1][1]>.75 or len(batch)>=4 or cue[1]-batch[0][0]>12):
   batches.append(batch);batch=[]
  batch.append(cue)
  if re.search(r'[.!?]["\']?$', ' '.join(cue[2])):batches.append(batch);batch=[]
 if batch:batches.append(batch)
 merged=[]
 for batch in batches:
  if merged and batch[-1][1]-batch[0][0]<.9 and batch[0][0]-merged[-1][-1][1]<.6:
   merged[-1].extend(batch)
  else:merged.append(batch)
 batches=merged
 texts=[' '.join(' '.join(c[2]) for c in batch) for batch in batches]
 translated=translate_many(texts)
 if len(translated)!=len(batches):raise RuntimeError('Translation count mismatch.')
 result=[]
 for cues,t in zip(batches,translated):
  text=clean(t)
  if not text:raise RuntimeError('Empty Turkish subtitle.')
  start,finish=cues[0][0],cues[-1][1]
  duration=finish-start
  # Reflow Turkish into readable pairs of lines and use the sentence interval
  # rather than individual English word times (Turkish word order differs).
  lines=textwrap.wrap(text,29,break_long_words=False,break_on_hyphens=False)
  if not lines or max(map(len,lines))>42 or len(text)/max(.4,duration)>30:
   raise RuntimeError('Turkish captions are too long or fast for this clip.')
  chunks=[lines[i:i+2] for i in range(0,len(lines),2)]
  if len(chunks)>1 and len(' '.join(chunks[-1]))<12:
   tail=' '.join(chunks[-2]+chunks[-1]).split()
   # Move enough words from the preceding block so both stay readable.
   split=min(range(1,len(tail)),key=lambda k:abs(len(' '.join(tail[:k]))-len(' '.join(tail[k:]))))
   chunks[-2:]=[textwrap.wrap(' '.join(tail[:split]),29,break_long_words=False),textwrap.wrap(' '.join(tail[split:]),29,break_long_words=False)]
  weights=[len(' '.join(x)) for x in chunks];total=sum(weights);elapsed=0
  for chunk,weight in zip(chunks,weights):
   a=start+duration*elapsed/total;elapsed+=weight
   b=min(finish,start+duration*elapsed/total)
   if b-a<.15:raise RuntimeError('Turkish subtitle interval is too short.')
   result.append((a,b,chunk))
 return result

def style_ass(rows,a,b,hook,rec,work,subtitle_lang="en",translator=None):
 end=b-a;ass=work/'captions.ass';srt=work/'captions.srt'
 header="""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Caption,Arial,63,&H0049D8FF,&H0049D8FF,&H00201A18,&H00201A18,-1,0,0,0,100,100,0,0,1,3,1,5,75,75,0,1
Style: Hook,Arial,48,&H00FFFFFF,&H00FFFFFF,&H00201A18,&H00201A18,-1,0,0,0,100,100,0,0,1,2,0,8,50,50,0,1
Style: Credit,Arial,30,&H00FFFFFF,&H00FFFFFF,&H00201A18,&H00201A18,0,0,0,0,100,100,1,0,1,1,1,9,25,25,25,1
Style: Art,Arial,20,&H00332940,&H00332940,&H00332940,&H00332940,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
 ev=[]
 def art(d,c,alpha):ev.append(r'Dialogue: 0,0:00:00.00,'+ass_time(end)+r',Art,,0,0,0,,{\an7\pos(0,0)\p1\bord0\shad0\1c&H'+c+r'&\alpha&H'+alpha+r'&}'+d+r'{\p0}')
 for y in range(1090,1920,15):
  alpha=round(255*(1-(.03+.72*((y-1090)/830)**1.1)));art(f'm 0 {y} l 1080 {y} 1080 {y+15} 0 {y+15}','26283C',f'{alpha:02X}')
 art('m 475 1660 b 475 1570 605 1570 605 1660 l 605 1735 b 605 1825 475 1825 475 1735 l 475 1660','8B929F','E0')
 for yy in (1652,1692,1732):
  art(f'm 475 {yy} l 521 {yy} 521 {yy+13} 475 {yy+13}','26283C','85')
  art(f'm 559 {yy} l 605 {yy} 605 {yy+13} 559 {yy+13}','26283C','85')
 art('m 452 1725 l 465 1725 465 1770 b 465 1857 615 1857 615 1770 l 615 1725 628 1725 628 1770 b 628 1875 452 1875 452 1770 l 452 1725','8B929F','D7')
 art('m 530 1850 l 550 1850 550 1900 580 1900 580 1910 500 1910 500 1900 530 1900','8B929F','D7')
 for i,h in enumerate([56,90,45,68,120,52,76,28,108,58,35,95,50,65,43,90]):
  x=14+i*28
  for xx in (x,1066-x-13):art(f'm {xx} {1920-h} l {xx+13} {1920-h} {xx+13} 1920 {xx} 1920','8B929F','E0')
 def cue(a,b,s,t):
  if b>a:ev.append(f'Dialogue: 2,{ass_time(a)},{ass_time(b)},{s},,0,0,0,,{t}')
 first=0
 hooklines=textwrap.wrap(safe(hook),40)
 cue(first,3.7,'Hook',r'{\an8\pos(540,65)\fad(120,250)}'+r'\N'.join(hooklines))
 cue(first,end,'Credit',r'{\an9\pos(1040,150)\alpha&H25&}'+'Source: '+safe(rec.get('publisher','Original source'))[:40])
 groups=rec.get('caption_override')
 if groups is None:groups=caption_groups(rows,a,b)
 if subtitle_lang=='tr' and rec.get('caption_override') is None:
  if translator is None:raise RuntimeError('Turkish translation model is not ready.')
  groups=translate_captions(sentence_cues(rows,a,b),translator)
 if len(groups)<5:raise RuntimeError('Not enough synchronized speech captions found.')
 srtlines=[]
 for i,(x,y,ls) in enumerate(groups,1):
  cue(x,y,'Caption',r'{\an5\pos(540,1370)\fad(55,55)}'+r'\N'.join(safe(t) for t in ls))
  srtlines.append(f'{i}\n{srt_time(x)} --> {srt_time(y)}\n'+'\n'.join(ls)+'\n')
 header,ev=apply_brand(header,ev,rec,end)
 ass.write_text(header+'\n'.join(ev)+'\n',encoding='utf-8');srt.write_text('\n'.join(srtlines),encoding='utf-8')
 return ass,srt,first
def framed_layout(w,h,design):
 # Fixed geometry copied proportionally from the approved design board.
 return (1080,792,0,520) if design=='editorial' else (1020,1136,30,206)

def cover_filter(w,h,fw,fh,rec,design):
 # Cover (never fit/pad): crop without distortion. Stable face geometry is
 # optional; use a centered crop when there is no reliable face detection.
 ratio=fw/fh
 if w/h>=ratio:
  cw=max(2,min(w//2*2,round(h*ratio/2)*2));ch=h//2*2
 else:
  cw=w//2*2;ch=max(2,min(h//2*2,round(w/ratio/2)*2))
 fx,fy=.5,.5
 face=rec.get('face_center')
 if face and len(face)==2 and all(math.isfinite(float(z)) for z in face):
  fx,fy=(max(0,min(1,float(z))) for z in face)
 elif rec.get('crop_x') is not None and w/h>=9/16:
  fx=(float(rec['crop_x'])+h*9/32)/w
 # Keep head toward the upper half on vertically cropped shots.
 x=max(0,min(w-cw,round((fx*w-cw/2)/2)*2))
 y=max(0,min(h-ch,round((fy*h-ch*(.38 if face else .5))/2)*2))
 x=int(x)//2*2;y=int(y)//2*2
 points=rec.get('face_track') or []
 if points:
  def coord_expression(axis):
   coords=[]
   for t,xx,yy in points:
    v=max(0,min(w-cw,xx*w-cw/2)) if axis==0 else max(0,min(h-ch,yy*h-ch*.38))
    coords.append((float(t),float(v)))
   exp=f'{coords[-1][1]:.3f}'
   for (t0,v0),(t1,v1) in reversed(list(zip(coords,coords[1:]))):
    exp=f'if(lt(t,{t1:.3f}),{v0:.3f}+({v1-v0:.3f})*max(0,t-{t0:.3f})/{max(.01,t1-t0):.3f},{exp})'
   return exp
  return f"crop={cw}:{ch}:x='{coord_expression(0)}':y='{coord_expression(1)}',scale={fw}:{fh}:flags=lanczos",{'source_crop':[cw,ch,x,y],'frame':[fw,fh],'focus':'tracked face'}
 return f'crop={cw}:{ch}:{x}:{y},scale={fw}:{fh}:flags=lanczos',{'source_crop':[cw,ch,x,y],'frame':[fw,fh],'focus':'face' if face else 'stable' if rec.get('crop_x') is not None else 'center'}

def design_ass(rows,a,b,hook,rec,work,subtitle_lang,translator,design,frame=None):
 if design=='original':
  return style_ass(rows,a,b,hook,rec,work,subtitle_lang,translator)
 end=b-a;ass=work/'captions.ass';srt=work/'captions.srt'
 # ASS colors are BBGGRR. Font families are standard on Windows.
 styles={
  'dynamic':('Arial Black',150,'FFFFFF','0B0B0B','Arial',83,'FFFFFF',-1,8),
  'editorial':('Georgia' if os.name=='nt' else 'Liberation Serif',130,'D7E8FA','171717','Georgia' if os.name=='nt' else 'Liberation Serif',170,'D7E8FA',0,0),
  'modern':('Arial Black',150,'101010','FFFFFF','Arial',65,'FFFFFF',-1,0),
 }
 font,fs,fg,outline,hfont,hfs,hfg,bold,bord=styles[design]
 def style(name,font,size,color,bold,outline,bord):
  return f'Style: {name},{font},{size},&H00{color},&H00{color},&H00{outline},&H00101010,{bold},0,0,0,100,100,0,0,1,{bord},0,5,0,0,0,1'
 header="""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
ScaledBorderAndShadow: yes
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
"""+'\n'.join([style('Caption',font,fs,fg,bold,outline,bord),style('Hook',hfont,hfs,hfg,-1 if design!='editorial' else 0,outline,3 if design=='dynamic' else 0),style('Credit','Arial',30,fg,0,outline,1 if design=='dynamic' else 0),style('Art','Arial',20,'FFFFFF',0,'FFFFFF',0)])+"""
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
 ev=[]
 def cue(x,y,sty,t,layer=2):
  if y>x:ev.append(f'Dialogue: {layer},{ass_time(x)},{ass_time(y)},{sty},,0,0,0,,{t}')
 def art(d,c,alpha='00',x=0,y=None):
  cue(x,end if y is None else y,'Art',r'{\an7\pos(0,0)\p1\bord0\shad0\1c&H'+c+r'&\alpha&H'+alpha+r'&}'+d+r'{\p0}',0)
 def box(x,y,w,h,c,alpha='00'):
  art(f'm {x} {y} l {x+w} {y} {x+w} {y+h} {x} {y+h}',c,alpha)
 def rounded(x,y,w,h,r,c,alpha='00'):
  k=round(r*.5523)
  art(f'm {x+r} {y} l {x+w-r} {y} b {x+w-r+k} {y} {x+w} {y+r-k} {x+w} {y+r} l {x+w} {y+h-r} b {x+w} {y+h-r+k} {x+w-r+k} {y+h} {x+w-r} {y+h} l {x+r} {y+h} b {x+r-k} {y+h} {x} {y+h-r+k} {x} {y+h-r} l {x} {y+r} b {x} {y+r-k} {x+r-k} {y} {x+r} {y}',c,alpha)
 def txt(x,y,sz=None):
  return r'{\an5\pos('+str(x)+','+str(y)+')'+(r'\fs'+str(sz) if sz else '')+'}'
 def wrap_lines(text,limit):
  return textwrap.wrap(safe(text),limit,break_long_words=True,break_on_hyphens=False)
 def sized(lines,base,width):
  # conservative sizing for long lines, including Turkish characters
  return min(base,int(width/max(1,max(map(len,lines)))*1.45))
 def accent(lines,color,normal):
  # Highlight one complete word per cue, not simulated word timing.
  key_words={'trust','dream','love','never','always','believe','fear','change','hope','learn','truth','strong','güven','inan','sevgi','hayal','kendime','asla','umut','gerçek','cesaret'}
  def score(w):
   token=re.sub(r'\W','',w).lower()
   return (100 if token in key_words else 0)+len(token)
  words=[(score(w),i,j) for i,line in enumerate(lines) for j,w in enumerate(line.split())]
  if not words:return ''
  _,i,j=max(words)
  result=[]
  for k,line in enumerate(lines):
   tokens=line.split()
   if k==i:
    word=tokens[j]
    tokens[j]=r'{\1c&H'+color+r'&'+(r'\i1' if design=='dynamic' else '')+'}'+(word.upper() if design=='dynamic' else word)+r'{\1c&H'+normal+r'&'+(r'\i0' if design=='dynamic' else '')+'}'
   result.append(' '.join(tokens))
  return r'\N'.join(result)
 def balanced(text,limit=2):
  # Balance short punchy lines instead of leaving a single orphan word.
  words=safe(text).split()
  if len(words)<2:return words or ['']
  if len(' '.join(words))<=14:return [' '.join(words)]
  j=min(range(1,len(words)),key=lambda j:abs(len(' '.join(words[:j]))-len(' '.join(words[j:]))))
  return [' '.join(words[:j]),' '.join(words[j:])]
 def measured(lines,base,width,maxheight):
  def weight(line):
   return sum(.32 if c in ' ilI.,!\'’' else .88 if c in 'MWmwĞÖÜ' else .64 if c.isupper() else .57 for c in line)
  return max(18,min(base,int(width/max(1,max(map(weight,lines)))),int(maxheight/(len(lines)*1.18))))
 headline=hook.upper() if design in ('dynamic','modern') else hook
 hl=balanced(headline)
 if design=='dynamic':
  # The source fills every pixel; subtle top/bottom shading only for contrast.
  for y in range(0,260,20):
   box(0,y,1080,20,'0B0B0B',f'{round(255*(.64+.36*y/260)):02X}')
  for y in range(1180,1920,20):
   box(0,y,1080,20,'0B0B0B',f'{round(255*(1-.31*(y-1180)/740)):02X}')
  if len(headline)<=23:hl=[headline]
  hsize=measured(hl,83,960,220)
  cue(0,end,'Hook',txt(540,112 if len(hl)==1 else 135,hsize)+r'{\i1}'+r'\N'.join(hl))
  uy=171 if len(hl)==1 else 230
  rounded(330,uy,420,12,6,'00EAFF')
  capx,capy,capwidth=525,1450,970
 elif design=='editorial':
  # Cream oversized italic title, edge-to-edge interview, centered cream divider.
  hsize=measured(hl,170,1010,425)
  cue(0,end,'Hook',txt(540,250,hsize)+r'{\i1}'+r'\N'.join(hl))
  box(450,1412,180,9,'D7E8FA')
  capx,capy,capwidth=540,1600,960
 else:
  fw,fh,x,y=frame
  # Horizontal pink-to-lavender gradient; only outside the fixed footage window.
  left=(255,178,211);right=(201,177,247)
  def bg_at(xx):
   f=max(0,min(1,xx/1080))
   rgb=tuple(round(a+(b-a)*f) for a,b in zip(left,right))
   return ''.join(f'{z:02X}' for z in rgb[::-1])
  for xx in range(0,1080,18):
   ww=min(18,1080-xx);col=bg_at(xx+ww/2)
   box(xx,0,ww,y,col);box(xx,y+fh,ww,1920-y-fh,col)
   if xx<x:box(xx,y,min(ww,x-xx),fh,col)
   if xx+ww>x+fw:box(max(xx,x+fw),y,xx+ww-max(xx,x+fw),fh,col)
  r=82;k=round(r*.5523)
  art(f'm {x} {y} l {x+r} {y} b {x+r-k} {y} {x} {y+r-k} {x} {y+r} l {x} {y}',bg_at(x+r/2))
  art(f'm {x+fw} {y} l {x+fw-r} {y} b {x+fw-r+k} {y} {x+fw} {y+r-k} {x+fw} {y+r} l {x+fw} {y}',bg_at(x+fw-r/2))
  art(f'm {x} {y+fh} l {x+r} {y+fh} b {x+r-k} {y+fh} {x} {y+fh-r+k} {x} {y+fh-r} l {x} {y+fh}',bg_at(x+r/2))
  art(f'm {x+fw} {y+fh} l {x+fw-r} {y+fh} b {x+fw-r+k} {y+fh} {x+fw} {y+fh-r+k} {x+fw} {y+fh-r} l {x+fw} {y+fh}',bg_at(x+fw-r/2))
  rounded(34,1390,1012,427,75,'FAF9FF')
  if len(headline)<=26:hl=[headline]
  cue(0,end,'Hook',txt(540,105,measured(hl,65,960,160))+r'{\fsp4}'+r'\N'.join(hl))
  capx,capy,capwidth=540,1605,930
 # Source attribution remains in the companion JSON and MP4 metadata.
 # Small visible credit stays below the primary layout.
 publisher=safe(rec.get('publisher','Original source'))[:45]
 cue(0,end,'Credit',txt(540,1870,23)+r'{\alpha&H30&}'+'Source: '+publisher)
 groups=rec.get('caption_override')
 if groups is None:groups=caption_groups(rows,a,b)
 if subtitle_lang=='tr' and rec.get('caption_override') is None:
  if translator is None:raise RuntimeError('Turkish translation model is not ready.')
  groups=translate_captions(sentence_cues(rows,a,b),translator)
 if len(groups)<5:raise RuntimeError('Not enough synchronized speech captions found.')
 srtlines=[]
 for i,(x,y,ls) in enumerate(groups,1):
  lines=balanced(' '.join(ls))
  size=measured(lines,fs,capwidth,340 if design=='dynamic' else 330)
  content=accent(lines,'00EAFF','FFFFFF') if design=='dynamic' else accent(lines,'9B4BFF','101010') if design=='modern' else r'\N'.join(lines)
  cue(x,y,'Caption',txt(capx,capy,size)+content)
  srtlines.append(f'{i}\n{srt_time(x)} --> {srt_time(y)}\n'+'\n'.join(ls)+'\n')
 header,ev=apply_brand(header,ev,rec,end)
 ass.write_text(header+'\n'.join(ev)+'\n',encoding='utf-8')
 srt.write_text('\n'.join(srtlines),encoding='utf-8')
 return ass,srt,0

def render(src,a,b,hook,rows,rec,work,dst,log,subtitle_lang="en",translator=None,mode='fast',design='original',preview=False):
 m=probe(src);w,h=m['width'],m['height'];length=b-a
 # Crop only when optional face geometry confirms a stable single subject.
 # Otherwise preserve the complete picture with padding, rather than cutting a face.
 crop=rec.get('crop_x')
 if w/h>=9/16 and crop is not None:
  cw=min(w//2*2,round(h*9/16/2)*2)
  x=max(0,min(w-cw,int(crop)))//2*2
  vf=f'crop={cw}:{h//2*2}:{x}:0,scale=1080:1920:flags=lanczos'
 elif abs(w/h-9/16)<.025:
  vf='scale=1080:1920:flags=lanczos'
 else:
  vf='scale=1080:1920:force_original_aspect_ratio=decrease:force_divisible_by=2,pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x201d1d'
 frame=None;framing=None
 if design=='dynamic':
  vf,framing=cover_filter(w,h,1080,1920,rec,design)
  log('Dynamic: full-screen 9:16 crop. Focus: '+framing['focus'])
 elif design in ('editorial','modern'):
  frame=framed_layout(w,h,design)
  fw,fh,x,y=frame
  bg='0x171717' if design=='editorial' else '0xF1B5DF'
  vf,framing=cover_filter(w,h,fw,fh,rec,design)
  vf+=f',pad=1080:1920:{x}:{y}:color={bg}'
 ass,srt,first=design_ass(rows,a,b,hook,rec,work,subtitle_lang,translator,design,frame)
 vf+=',setsar=1,fps=30'
 if first:vf+=",drawbox=x=0:y=0:w=iw:h=ih:color=0x201d1d:t=fill:enable='lt(t,0.6)'"
 vf+=',ass=captions.ass'
 if preview:vf+=',scale=540:960'
 log('Rendering: '+DESIGN_INFO[design])
 args=[ff('ffmpeg'),'-hide_banner','-loglevel','error','-y','-ss',str(a),'-i',src]
 logo=rec.get('logo_path')
 if logo and pathlib.Path(logo).is_file():
  args += ['-i',logo,'-filter_complex_threads','2','-filter_complex',f'[0:v]{vf}[base];[1:v]scale={60 if preview else 120}:-1[mark];[base][mark]overlay=24:H-h-40[out]','-map','[out]']
 else:args += ['-filter_threads','4','-vf',vf,'-map','0:v:0']
 args += ['-t',f'{length:.3f}','-map','0:a:0','-c:v','libx264','-threads',str(min(6,os.cpu_count() or 4)),'-preset','ultrafast' if preview else 'superfast','-crf','25' if preview else '21','-pix_fmt','yuv420p','-c:a','aac','-b:a','128k' if preview else '192k','-af',f'afade=t=in:d=0.05,afade=t=out:st={length-.23:.3f}:d=0.23','-movflags','+faststart','-metadata','title='+hook,'-metadata','comment=Source: '+rec['url']+' | '+rec['page'],dst]
 command(args,cwd=work)
 p=probe(dst)
 if (p['width'],p['height'])!=((540,960) if preview else (1080,1920)) or not p['audio'] or abs(p['duration']-length)>.55:raise RuntimeError('Video verification failed.')
 if framing is not None:p['framing']=framing
 shutil.copyfile(srt,dst.with_suffix('.srt'));return p


def apply_brand(header,ev,rec,end):
 brand=rec.get('brand') or {}
 font=brand.get('font','Default')
 if font in ('Arial','Georgia','Verdana','Tahoma'):
  header=re.sub(r'(Style: (?:Caption|Hook),)[^,]+',lambda m:m.group(1)+font,header)
 color=brand.get('accent','')
 if re.fullmatch(r'#[0-9a-fA-F]{6}',color):
  bgr=color[5:7]+color[3:5]+color[1:3]
  for old in ('00EAFF','9B4BFF','49D8FF'):
   header=header.replace(old,bgr.upper())
   ev=[e.replace(old,bgr.upper()) for e in ev]
 name=safe(brand.get('name',''))[:35]
 if name:
  ev.append('Dialogue: 3,0:00:00.00,'+ass_time(end)+r',Credit,,0,0,0,,{\an7\pos(30,30)\fs32\bord2\1c&HFFFFFF&}'+name)
 return header,ev

def face_track(src,a,b,w,h):
 """Sample dominant faces every second; return smoothed normalized positions.
 Not identity recognition or active-speaker detection. Center fallback is explicit.
 """
 try:
  import cv2
  import numpy as np
  scale=min(480/w,480/h);sw=max(2,int(w*scale)//2*2);sh=max(2,int(h*scale)//2*2)
  kw={'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}
  p=subprocess.run([ff('ffmpeg'),'-v','error','-ss',str(a),'-i',str(src),'-t',str(b-a),'-an','-vf',f'fps=1,scale={sw}:{sh},format=gray','-f','rawvideo','pipe:1'],capture_output=True,**kw)
  if p.returncode:return []
  frames=np.frombuffer(p.stdout[:len(p.stdout)//(sw*sh)*sw*sh],dtype=np.uint8).reshape(-1,sh,sw)
  detector=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
  hits=[]
  for i,frame in enumerate(frames):
   faces=sorted(detector.detectMultiScale(frame,1.1,5,minSize=(24,24)),key=lambda z:int(z[2])*int(z[3]),reverse=True)
   if len(faces) and (len(faces)==1 or int(faces[0][2])*int(faces[0][3])>1.6*int(faces[1][2])*int(faces[1][3])):
    x,y,fw,fh=faces[0];hits.append((i+.5,(x+fw/2)/sw,(y+fh/2)/sh))
  if len(hits)<max(3,len(frames)*.35):return []
  xs=np.interp(np.arange(len(frames))+.5,[z[0] for z in hits],[z[1] for z in hits])
  ys=np.interp(np.arange(len(frames))+.5,[z[0] for z in hits],[z[2] for z in hits])
  return [[i+.5,float(np.median(xs[max(0,i-1):i+2])),float(np.median(ys[max(0,i-1):i+2]))] for i in range(len(frames))]
 except Exception:return []
