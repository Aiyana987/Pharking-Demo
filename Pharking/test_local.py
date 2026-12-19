"""Run with python -B -X utf8 test_local.py. Uses a new database and invented, nonclinical examples."""
import unittest, json, csv, io, tempfile, hashlib
import threading
from unittest.mock import patch
from http.client import HTTPConnection
from pathlib import Path
import server as srv
import engine as eng
import learning

class Local(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        old=srv.DB
        self.addCleanup(setattr,srv,'DB',old)
        srv.DB=Path(self.tmp.name)/'test.db'
        srv.setup()
    def save(self,**kw):
        d=srv.create(kw)
        with srv.conn(True) as db:srv.insert(db,d)
        return d
    def act(self,d,op,i=0,**kw):
        p={'doc':d['id'],'rev':d['rev'],'op':op,**kw}
        if op in ('edit','ignore','undo','reset'):p['row']=d['rows'][i]['id']
        with srv.conn(True) as db:
            srv.mutate(db,p)
            return srv.get(db,d['id'])
    def test_evidence_negation_and_text(self):
        d=srv.create({'sample':0})
        self.assertEqual([r['kind'] for r in d['rows'][:4]],['indication','event','negated','negated'])
        for r in d['rows']:
            for ref in ('drug','term'):eng.verify(r[ref],d['segs'])
        bad=dict(d['rows'][1]['term'],text='虚构')
        with self.assertRaises(ValueError):eng.verify(bad,d['segs'])
        self.assertTrue(d['run']['counts']['read_context'])
        self.assertTrue(all(len(x)==21 for x in csv.reader(io.StringIO(srv.table(d).decode('utf-8-sig')))))
    def test_boundaries(self):
        self.assertFalse(srv.create({'sample':4})['rows'])
        self.assertTrue(all(r['kind']=='unclear' for r in srv.create({'sample':2})['rows'] if r['term']['text']=='头晕'))
        self.assertFalse(eng.extract(eng.index(['患者使用药物A。','次日出现皮疹。']),'')[0])
        self.assertEqual(eng.extract(eng.index(['口服药物A后不能排除头晕。']),'')[0][0]['kind'],'unclear')
        self.assertFalse(srv.create({'target':'布洛芬','text':'患者服用阿莫西林后出现皮疹。'})['rows'])
    def test_english_weights_and_scope(self):
        d=srv.create({'sample':3})
        self.assertEqual([r['kind'] for r in d['rows']],['indication','event','negated'])
        weights=eng.tagger.PATH
        m=json.loads((weights.parent/'metrics.json').read_text('utf8'))
        self.assertEqual(hashlib.sha256(weights.read_bytes()).hexdigest(),m['cpu_model']['sha256'])
        self.assertTrue(all(r['kind']!='indication' for r in eng.extract(d['segs'],'','safety')[0]))
    def test_manual_unicode(self):
        d=self.save(text='💊 药物A，术语甲、术语甲。')
        p={'drug':'药物A','term':'术语甲','ds':1,'ts':1,'kind':'event'}
        with self.assertRaises(ValueError):self.act(d,'add',**p)
        d=self.act(d,'add',ta=d['segs'][0]['text'].rfind('术语甲'),**p)
        self.assertEqual(d['rows'][-1]['drug']['a'],2)
        self.assertEqual(d['rows'][-1]['status'],'corrected')
    def test_conflicts_undo_and_hints(self):
        a=self.save(sample=5); b=self.save(sample=6)
        self.assertEqual(learning.reference_hints(b,[a]),{})
        c=self.act(a,'ignore',note='问卷范例')
        with self.assertRaises(ValueError):self.act(a,'edit',kind='event')
        self.assertIn('问卷范例',srv.table(c).decode('utf8'))
        h=learning.reference_hints(b,[c])[b['rows'][0]['id']]
        self.assertTrue(h['excluded'])
        self.assertEqual(h['note'],'问卷范例')
        self.assertEqual(b['rows'][0]['status'],'pending')
        with self.assertRaises(ValueError):self.act(c,'consent',allow=True)
        u=self.act(c,'undo')
        self.assertEqual(u['rows'],a['rows'])
        self.assertFalse(learning.reference_hints(b,[u]))
    def test_snapshot_and_revoke(self):
        for n in range(3):
            d=self.save(text=''.join(f'记录{n*4+k}，患者使用药物A后出现皮疹。' for k in range(4)))
            self.assertEqual(len(d['rows']),4)
            with self.assertRaises(ValueError):self.act(d,'consent',allow=True)
            for i in range(4):
                d=self.act(d,'edit',i,kind='indication' if i==0 else 'event')
            d=self.act(d,'consent',allow=True)
            with srv.conn() as db:
                a=srv.state(db,d['id'])['stats']
                self.assertEqual(a['eligible'],n==2)
        with srv.conn() as db:
            lines=srv.snapshot(db,a['version']).splitlines()
            self.assertEqual(len(lines),12)
            self.assertTrue(all(len(json.loads(l)['messages'])==3 for l in lines))
        self.act(d,'consent',allow=False)
        with srv.conn() as db:
            with self.assertRaises(ValueError):srv.snapshot(db,a['version'])
    def test_exclude_and_contradiction(self):
        one=self.save(text='患者用药物A后发生皮疹。')
        two=self.save(text='患者用药物A后发生皮疹。')
        a=self.act(self.act(one,'edit',kind='event'),'consent',allow=True)
        b=self.act(self.act(two,'ignore'),'consent',allow=True)
        stats,rows=learning.make_batch([a,b])
        self.assertFalse(rows)
        self.assertEqual(stats['conflicts'],1)
    def test_platform_reject_wrong_quote(self):
        d=self.save(sample=0)
        p={'target':'阿莫西林','case_id':'PV-01','items':[{'term':'皮疹','reason':'自写接口测试','status':'event',
           'evidence':[{'sid':1,'quote':'阿莫西林'},{'sid':2,'quote':'发生皮疹'}]}]}
        with self.assertRaises(ValueError):self.act(d,'compare',evidence=p)
        p['items'][0]['evidence'][1]['quote']='出现皮疹'
        self.assertEqual(self.act(d,'compare',evidence=p)['rows'],d['rows'])

    def test_local_launch_and_link(self):
        with srv.LocalServer(('127.0.0.1',0),srv.Handler) as http:
            thread=threading.Thread(target=http.serve_forever,daemon=True)
            thread.start()
            try:
                port=http.server_port
                self.assertTrue(srv.same_instance(port))
                self.assertFalse(srv.same_instance(port,Path(self.tmp.name)/'other.db'))
                with patch.object(srv.webbrowser,'open') as browser, patch.object(srv.LocalServer,'serve_forever',side_effect=AssertionError('duplicate server')):
                    srv.start(port,True)
                    browser.assert_called_once_with('http://127.0.0.1:'+str(port)+'/')
                headers={'Sec-Fetch-Site':'cross-site','Sec-Fetch-Mode':'navigate','Sec-Fetch-Dest':'document'}
                for path,expected in [('/',200),('/graph',200),('/healthz',403),('/export/unknown.csv',403)]:
                    client=HTTPConnection('127.0.0.1',port,timeout=3)
                    try:
                        client.request('GET',path,headers=headers)
                        res=client.getresponse()
                        self.assertEqual(res.status,expected)
                        res.read()
                    finally:client.close()
            finally:
                http.shutdown()
                thread.join(3)

if __name__=='__main__':unittest.main(verbosity=2)
