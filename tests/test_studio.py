"""Offline tests. Synthetic video and timed words; no model download or external video."""
import json, os, pathlib, sys, tempfile, threading, time, unittest, urllib.request, urllib.error, zipfile
from unittest.mock import patch
sys.path.insert(0,str(pathlib.Path(__file__).resolve().parents[1]))
DATA=tempfile.TemporaryDirectory()
os.environ['CLIPCRAFT_DATA']=DATA.name
import app, engine
def fixture_words():
    phrases=[
        'I remember the first important lesson from my career.',
        'The experience taught me to work with people.',
        'My team helped me understand a difficult challenge.',
        'Every project became an opportunity to learn something.',
        'The most important change was building confidence steadily.',
        'I realized that patience makes a real difference.',
        'A favorite memory is helping friends achieve their dream.',
        'The work became easier with a clear shared purpose.',
        'The experience reminded me to listen to other people.',
        'The team learned from every difficult situation together.',
    ]
    out=[]
    for i in range(20):
        words=[]
        for j,w in enumerate(phrases[i%len(phrases)].split()):
            a=.25+i*3.65+j*.35
            words.append({'start':a,'end':a+.32,'text':w,'probability':.97})
        out.append({'start':words[0]['start'],'end':words[-1]['end'],'words':words,'text':phrases[i%len(phrases)]})
    return out
class StudioTests(unittest.TestCase):
    def test_scan_and_candidates(self):
        self.assertEqual(sum(b-a for a,b,_,_ in engine.analysis_plan(900,'fast')),180)
        self.assertEqual(sum(b-a for a,b,_,_ in engine.analysis_plan(900,'full')),900)
        rows=fixture_words()
        clips,_=engine.editorial_candidates(rows,75,30,40,'confidence')
        self.assertTrue(clips)
        self.assertTrue(all(30<=c['end']-c['start']<=40 for c in clips))
        self.assertTrue(any('confidence' in c['topic_matches'] for c in clips))
    def test_silence_plan(self):
        cues=[[.5,1.5,'One.'],[4,5,'Two.'],[5.2,6,'Three.']]
        keep=app.silence_plan(cues,7)
        self.assertEqual(len(keep),2)
        remap=app.remap_cues(cues,keep)
        self.assertAlmostEqual(remap[1][0]-remap[0][1],.44)
    def test_geometry(self):
        for w,h in [(1920,1080),(1080,1920),(720,720)]:
            for d in ['dynamic','editorial','modern']:
                fw,fh=(1080,1920) if d=='dynamic' else engine.framed_layout(w,h,d)[:2]
                vf,info=engine.cover_filter(w,h,fw,fh,{},d)
                self.assertNotIn('pad',vf)
                cw,ch,x,y=info['source_crop']
                self.assertLessEqual(cw+x,w);self.assertLessEqual(ch+y,h)
    def test_http_pipeline(self):
        server=app.ThreadingHTTPServer(('127.0.0.1',0),app.Handler)
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        base=f'http://127.0.0.1:{server.server_port}/'
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        def request(path,body=None,headers=None,raw=False):
            h={'X-ClipCraft-Token':app.TOKEN}
            if headers:h.update(headers)
            if body is not None and not isinstance(body,bytes):
                body=json.dumps(body).encode();h['Content-Type']='application/json'
            with opener.open(urllib.request.Request(base+path,data=body,headers=h),timeout=30) as r:
                return r.read() if raw else json.load(r)
        def job():
            deadline=time.monotonic()+150
            while time.monotonic()<deadline:
                j=request('api/job')
                if j['status']=='error':self.fail(j['message'])
                if j['status']=='done':return j
                time.sleep(.3)
            self.fail('Job timed out')
        try:
            self.assertIn(b'ClipCraft Studio',request('',raw=True))
            self.assertIn(b'Find clips',request('',raw=True))
            with self.assertRaises(urllib.error.HTTPError) as err:opener.open(base+'api/projects')
            self.assertEqual(err.exception.code,403)
            src=pathlib.Path(DATA.name)/'synthetic.mp4'
            engine.command([engine.ff('ffmpeg'),'-v','error','-y','-f','lavfi','-i','testsrc2=size=320x180:rate=15','-f','lavfi','-i','anoisesrc=color=pink:amplitude=0.12:sample_rate=44100','-t','75','-c:v','libx264','-threads','2','-preset','ultrafast','-c:a','aac',src])
            up=request('api/upload',src.read_bytes(),{'X-Filename':'synthetic.mp4','X-Upload-Kind':'video'})['upload']
            with patch.object(engine,'transcribe',return_value=fixture_words()):
                pid=request('api/analyze',{'upload':up,'rights':True,'name':'Test interview','language':'en','design':'modern','count':3,'duration':'30-40','mode':'fast','topic':'confidence','tracking':False})['project']
                j=job()
            p=request('api/project/'+pid);self.assertGreaterEqual(len(p['clips']),1)
            cid=p['clips'][0]['id'];c=p['clips'][0]
            c['cues'][0][2]='Edited subtitle.'
            updated=request('api/clip',{'project':pid,'clip':cid,'cues':c['cues'],'design':'dynamic','title':'Edited title','brand':{'name':'Test Studio','font':'Arial','accent':'#9144bb','logo':''}})
            self.assertEqual(updated['title'],'Edited title')
            request('api/preview',{'project':pid,'clip':cid});job()
            p=request('api/project/'+pid);c=p['clips'][0];path=app.project_dir(pid)/c['preview']
            meta=engine.probe(path);self.assertEqual((meta['width'],meta['height']),(540,960))
            self.assertIn('Edited subtitle',(path.with_suffix('.srt')).read_text())
            request('api/export',{'project':pid,'clips':[cid]});j=job()
            package=app.EXPORTS/j['result']['download']
            with zipfile.ZipFile(package) as z:self.assertEqual(sorted(pathlib.Path(n).suffix for n in z.namelist()),['.json','.mp4','.srt'])
            p=request('api/project/'+pid);out=app.project_dir(pid)/p['clips'][0]['export'];meta=engine.probe(out)
            self.assertEqual((meta['width'],meta['height']),(1080,1920))
            self.assertTrue(meta['audio'])
            self.assertEqual(len(request('api/projects')),1)
            print('Verified local HTTP, batch selection, caption edit, real FFmpeg preview/export, and ZIP.',flush=True)
        finally:
            server.shutdown();server.server_close()
if __name__=='__main__':unittest.main(verbosity=2)
