import unittest,tempfile,importlib.util
from pathlib import Path
from unittest.mock import patch
READY=all(importlib.util.find_spec(x) for x in ('rapidfuzz','filelock','httpx','pytrio'))
if READY:
    import httpx
    from sft_resume import allowed,resumable,safe_error
    from sft_compare import read
    from sft_run import write,guard

@unittest.skipUnless(READY,'Requires SFT environment')
class Resume(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.out=self.path/'result.jsonl'
        self.q=[dict(case_id=str(i),input_sha256=str(i)+'hash') for i in range(5)]
        p=patch('builtins.print')
        p.start()
        self.addCleanup(p.stop)
    def dispatch(self,fn,rows=None):
        resumable('flash',rows or self.q,None,fn,self.out,workers=2,backoff=lambda x:None)
    def test_completed_raw_preserved_on_resume(self):
        self.dispatch(lambda q:dict(output='raw '+q['case_id']),self.q[:2])
        before=read(self.out)
        calls=[]
        def fn(q):
            calls.append(q['case_id'])
            if q['case_id']=='3' and calls.count('3')==1:raise httpx.ConnectError('bad connection')
            return dict(output='new')
        self.dispatch(fn)
        self.assertEqual(sorted(calls),['2','3','3','4'])
        self.assertEqual(read(self.out)[:2],before)
        self.dispatch(lambda q:self.fail('must not retry'))
        self.assertEqual(len(read(self.out)),5)
    def test_unknown_status_blocks_replay(self):
        def fail(q):raise httpx.ReadTimeout('possible completion')
        with self.assertRaises(RuntimeError):self.dispatch(fail)
        with self.assertRaises(ValueError):self.dispatch(lambda q:self.fail('unsafe'))
        self.assertFalse(allowed('fit',self.path))
        write(self.path/'pilot.started',{})
        self.assertTrue(allowed('pilot',self.path))
        guard('pilot',10,self.path,True)
        write(self.path/'fit.started',{})
        self.assertFalse(allowed('pilot',self.path))
        self.assertFalse(allowed('fit',self.path))
        with self.assertRaises(ValueError):guard('fit',10,self.path,True)
    def test_development_timeouts_are_frozen_separately(self):
        import sft_run as job
        dev=[dict(case_id=f'dev-{i:04d}',input_sha256=str(i)) for i in range(1,65)]
        (self.path/'cloud').mkdir()
        (self.path/'results').mkdir()
        log=self.path/'results/base-dev.local.jsonl'
        manifest=dict(splits=dict(panel=dict(inputs='panel')))
        self.assertFalse(job.pilot_only(self.path,manifest))
        for i,q in enumerate(dev[:16]):
            result={'output':'sample'} if i<8 else {'error':'TimeoutError'}
            write(log,dict(q,model=job.MODEL,decode=job.DECODE,role='base',adapter=None,**result),'a')
        marker=self.path/'cloud/pilot-only-development.json'
        write(marker,dict(kept=8,unknown=8,unused=48,panel='panel',dev_log_sha=job.sha(log)))
        with patch.object(job,'frozen',return_value=dev):
            self.assertTrue(job.pilot_only(self.path,manifest))
            dev[10]['case_id']='changed'
            with self.assertRaises(ValueError):job.pilot_only(self.path,manifest)
            dev[10]['case_id']='dev-0011'
            write(log,{},'a')
            with self.assertRaises(ValueError):job.pilot_only(self.path,manifest)
    def test_drift_and_partial_send(self):
        self.dispatch(lambda q:dict(output='ok'),self.q[:1])
        self.q[0]['input_sha256']='changed'
        with self.assertRaises(ValueError):self.dispatch(lambda q:dict(output='unexpected'))
        self.q[0]['input_sha256']='0hash'
        write(self.out.with_suffix('.attempts'),dict(case_id='1',event='send'),'a')
        with self.assertRaises(ValueError):self.dispatch(lambda q:dict(output='unexpected'))
    def test_adapter_timeout_is_counted_as_failure_without_replay(self):
        log=self.path/'lora-panel.local.jsonl'
        calls=[]
        def model(q):
            calls.append(q['case_id'])
            if q['case_id']=='1':raise TimeoutError()
            return dict(output='response')
        with self.assertRaises(RuntimeError):resumable('lora',self.q,'adapter',model,log,workers=2)
        with self.assertRaises(ValueError):resumable('lora',self.q,'adapter',model,log)
        self.assertEqual(resumable('lora',self.q,'adapter',model,log,retain_timeouts=True),1)
        self.assertEqual(sorted(calls),list('01234'))
        self.assertEqual(len(read(log)),5)
        self.assertEqual(read(log)[1]['error'],'TimeoutError')
        log.with_suffix('.attempts').write_text('',encoding='utf8')
        with self.assertRaises(ValueError):resumable('lora',self.q,'adapter',model,log,retain_timeouts=True)
    def test_provider_diagnostics_redacted(self):
        req=httpx.Request('POST','https://example.org')
        exc=httpx.HTTPStatusError('private message',request=req,response=httpx.Response(402,request=req))
        self.assertEqual(safe_error(exc),'HTTP_402')
    def test_adapter_recovery_stops_after_one_unanswered_fresh_question(self):
        log=self.path/'lora-panel.local.jsonl'
        calls=[]
        def outage(q):
            calls.append(q['case_id'])
            raise TimeoutError()
        with self.assertRaises(RuntimeError):resumable('lora',self.q,'a',outage,log,workers=2)
        self.assertEqual(sorted(calls),['0','1'])
        with self.assertRaises(RuntimeError):resumable('lora',self.q,'a',outage,log,workers=6,retain_timeouts=True)
        self.assertEqual(sorted(calls),['0','1','2'])
    def test_post_training_resume_never_creates_new_training(self):
        from sft_console import stages
        from sft_run import MODEL
        for stage in ('pilot','base','fit'):write(self.path/(stage+'.done'),{})
        write(self.path/'lora.started',{})
        write(self.path/'sampler.json',dict(path='sample',model=MODEL))
        write(self.path/'sampler-receipt.json',dict(path='sample',model=MODEL))
        self.assertEqual(list(stages('trio',self.path,recover=True)),['lora'])
        guard('lora',10,self.path,True)
        with self.assertRaises(ValueError):guard('fit',10,self.path)
        write(self.path/'sampler.json',dict(path='different',model=MODEL),'w')
        with self.assertRaises(ValueError):guard('lora',10,self.path,True)
