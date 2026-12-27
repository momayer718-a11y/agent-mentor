from pathlib import Path
import sys,tempfile,json,unittest
from unittest.mock import patch,call
from urllib.parse import parse_qs,urlsplit
from compression import zstd
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'plugin'))
import setup_feishu as sf,permissions as pm,archive as ar,preview as pv
APP='cli_demo1234'

class Install(unittest.TestCase):
    def test_manifest(self):
        self.assertEqual(json.loads((sf.HERE/'feishu-scopes.json').read_text())['scopes'],pm.PLAN)
        url=urlsplit(pm.apply_url(APP))
        self.assertEqual((url.hostname,url.path),('open.feishu.cn','/page/scope-apply'))
        params=parse_qs(url.query)
        self.assertEqual(params['clientID'],[APP])
        self.assertEqual(params['scopes'][0].split(','),sorted(set(sum(pm.PLAN.values(),[]))))
        self.assertNotIn('im:message:send_as_bot',pm.PLAN['user'])
        self.assertIn('application:application:self_manage',pm.PLAN['tenant'])
    def test_invalid(self):
        with self.assertRaises(ValueError):pm.apply_url(APP+'&scopes=other')
    def test_install_order(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sf,'HOME',Path(d)),patch.object(sf,'CONFIG',Path(d)/'c'),patch('builtins.input',return_value='') as prompt,patch.object(sf,'profile_id',return_value=None),patch.object(sf,'register',return_value=APP) as register,patch.object(sf,'check_console',return_value=False),patch.object(sf,'oauth') as oauth,patch.object(sf,'launch') as launch:
            self.assertFalse(sf.setup())
            launch.assert_called_once_with(pm.apply_url(APP))
            register.assert_called_once_with();oauth.assert_not_called();prompt.assert_called_once()
            self.assertEqual(json.loads(sf.CONFIG.read_text()),dict(app_id=APP,profile=sf.PROFILE))
    def test_os_popup(self):
        with patch.object(sf.sys,'platform','darwin'),patch.object(sf.subprocess,'run') as run:
            run.return_value.returncode=0
            sf.launch(pm.apply_url(APP))
            run.assert_called_once_with(['/usr/bin/open',pm.apply_url(APP)])
    def test_version(self):
        row={'status':1,'publish_time':'1','scopes':[{'scope':'docx:document:readonly','token_types':['user']}],'event_infos':[{'event_type':pm.EVENT}]}
        enabled,ok=pm.inspect_version({'data':{'items':[{'status':0},row]}})
        self.assertTrue(ok);self.assertIn('docx:document:readonly',pm.missing(enabled)['tenant'])
        self.assertNotIn('docx:document:readonly',pm.missing(enabled)['user'])
        with self.assertRaises(ValueError):pm.inspect_version({'items':[{'status':0}]})
    def test_rebind(self):
        with patch.object(sf,'profile_id',return_value='cli_otherapp'),self.assertRaises(ValueError):sf.select_app(APP)
    def test_native_registration(self):
        with patch.object(sf,'profile_id',side_effect=[None,APP]),patch.object(sf,'cli',return_value='lark-cli'),patch.object(sf.subprocess,'run') as run:
            run.return_value.returncode=0
            self.assertEqual(sf.register(),APP)
            run.assert_called_once_with(['lark-cli','config','init','--new','--name','agent-mentor','--brand','feishu','--lang','zh_cn'],stdout=sf.subprocess.DEVNULL,timeout=660)
    def test_expired(self):
        with patch.object(sf,'profile_id',return_value=None),patch.object(sf,'cli',return_value='lark-cli'),patch.object(sf.subprocess,'run') as run:
            run.return_value.returncode=1
            with self.assertRaises(ValueError):sf.register()
    def test_reuse(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sf,'CONFIG',Path(d)/'f'),patch.object(sf,'profile_id',return_value=APP),patch.object(sf,'register') as reg:
            self.assertEqual(sf.select_app(),APP)
            reg.assert_not_called()
    def test_missing_binding(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sf,'CONFIG',Path(d)/'f'),patch.object(sf,'profile_id',return_value=None),patch.object(sf,'register') as reg:
            sf.CONFIG.write_text(json.dumps({'app_id':APP}))
            with self.assertRaises(ValueError):sf.select_app()
            reg.assert_not_called()
    def test_locked(self):
        with tempfile.TemporaryDirectory() as d,patch.object(sf,'HOME',Path(d)),patch.object(sf,'register') as reg:
            with (sf.HOME/'setup.lock').open('a') as f:
                sf.fcntl.flock(f,sf.fcntl.LOCK_EX)
                with self.assertRaises(ValueError):sf.setup()
                reg.assert_not_called()
    def test_preview(self):
        x=json.loads((sf.HERE/'demo.json').read_text())
        self.assertEqual(pv.preview(**x)['status'],'preview_only')
        for change in [dict(chat_id='other'),dict(mentions=[]),dict(sender_type='bot')]:
            self.assertEqual(pv.preview(x['course'],x['event']|change)['status'],'ignored')
        x['course']['lessons'][0]['approved']=False
        self.assertEqual(pv.preview(**x)['status'],'teacher_review')

class Archive(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(ar.selection,'registry',return_value=({}, {}, {})))
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup)
        self.root=Path(t.name)
        for k,v in [('HOME',self.root/'state'),('sources',lambda:[('codex',self.root/'c'),('claude',self.root/'a')])]:
            p=patch.object(ar,k,v);p.start();self.addCleanup(p.stop)
        ar.HOME.mkdir();(self.root/'c').mkdir();(self.root/'a').mkdir()
        self.cfg={'mode':'all_except','include':[],'exclude':['/blocked']}
        self.save()
        self.p=self.root/'c/a.jsonl'
        self.p.write_text(json.dumps({'type':'session_meta','payload':{'id':'1','cwd':'/work'}})+'\n'+self.line('中文检索 password=wrong'))
    def save(self):(ar.HOME/'scope.json').write_text(json.dumps(self.cfg))
    def line(self,text):
        return json.dumps({'type':'response_item','payload':{'role':'user','content':[{'type':'input_text','text':text}]}})+'\n'
    def test_add_and_revoke(self):
        self.assertEqual(ar.sync()['indexed'],1)
        self.assertNotIn('wrong',ar.search('中文')[0]['excerpt'])
        self.assertEqual(ar.sync()['unchanged'],1)
        with self.p.open('a') as f:f.write(self.line('新增资料'))
        ar.sync();self.assertEqual(len(ar.search('新增资料')),1)
        self.cfg['exclude'].append('/work');self.save()
        self.assertEqual(ar.search('新增资料'),[])
        self.assertEqual(ar.sync()['excluded'],1)
    def test_zstd_claude(self):
        with zstd.open(str(self.p)+'.zst','wb') as f:f.write(self.p.read_bytes())
        (self.root/'a/b.jsonl').write_text(json.dumps({'sessionId':'2','cwd':'/work','type':'assistant','message':{'role':'assistant','content':'教学助手'}})+'\n')
        self.assertEqual(ar.sync()['indexed'],3)
        self.assertEqual(len(ar.search('中文检索')),1)
        self.assertEqual(ar.search('教学助手')[0]['host'],'claude')
    def test_malformed(self):
        ar.sync();self.p.write_text(self.p.read_text()+'{')
        self.assertEqual(ar.sync()['failed'],1);self.assertFalse(ar.search('中文'))
    def test_deleted(self):
        ar.sync();self.p.unlink()
        self.assertEqual(ar.sync()['removed'],1);self.assertFalse(ar.search('中文'))
