"""Offline smoke tests for R5. No requests, weights, research data or account needed."""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

READY=all(importlib.util.find_spec(m) for m in ('rapidfuzz','jinja2','pytrio'))
if READY:
    import sft_compare as sc
    import sft_run as job
    import sft_freeze as sf
    from sft_examples import additions,event,probes

@unittest.skipUnless(READY,"Install requirements-sft.txt for SFT checks")
class Offline(unittest.TestCase):
    def setUp(self):
        data=[sf.trial('After A, no rash.','*',[event('A','','rash','negated')],'sim','g1'),
              sf.trial('B appeared only in the index.','*',[],'sim','g2')]
        self.qs,self.refs=sf.requests(data,'sim',None)
        self.good=[dict(case_id=q['case_id'],input_sha256=q['input_sha256'],role='base',model=sf.MODEL,
                        adapter=None,decode=sf.DECODE,output=sf.compact(dict(events=r['events'])))
                   for q,r in zip(self.qs,self.refs)]
    def score(self,rows):
        return sc.score(self.qs,self.refs,rows,'base')
    def test_status_and_false_alarm(self):
        broken=[dict(self.good[0],output=self.good[0]['output'].replace('negated','reported')),
                dict(self.good[1],output=sf.compact(dict(events=[event('B','','index')])))]
        a=self.score(broken)
        b=self.score(self.good)
        scores=sc.summarize(a)
        self.assertEqual(scores['caution_as_reported'],1)
        self.assertEqual(scores['negative_false_alarms'],1)
        self.assertEqual(scores['pairs']['tp'],1)
        self.assertEqual(scores['status_pairs']['tp'],0)
        self.assertEqual(sc.paired(a,b)['delta_F1_points'],100)
        self.assertEqual(len(sc.paired(b,a)['regressions']),2)
    def test_derived_format_check_cannot_change_original_or_invent_terms(self):
        from sft_value import wrap_one
        q=self.qs[0]
        r=dict(self.good[0],output=self.good[0]['output'].replace('["rash"]','"rash"'))
        self.assertRaises(ValueError,sc.validate,r,q)
        copy=wrap_one(r,q)
        self.assertEqual(sc.validate(copy,q),sc.validate(self.good[0],q))
        self.assertRaises(ValueError,sc.validate,r,q)
        invented=dict(r,output=r['output'].replace('rash','fever'))
        self.assertIs(wrap_one(invented,q),invented)
        invalid=dict(r,output=r['output'].replace('negated','not_a_label'))
        self.assertIs(wrap_one(invalid,q),invalid)
    def test_missing_and_invented(self):
        scores=sc.summarize(self.score([dict(self.good[0],output=self.good[0]['output'].replace('rash','fever'))]))
        self.assertEqual(scores['errors'],{'unquoted':1,'missing':1})
        self.assertEqual(scores['status_pairs']['missed'],1)
        self.assertEqual(scores['fully_correct_pairs'],0)
        self.assertRaises(ValueError,self.score,self.good*2)
        self.assertRaises(ValueError,self.score,[dict(self.good[0],input_sha256='mismatch')])
        self.assertRaises(ValueError,self.score,[dict(self.good[0],decode={})])
    def test_probes_do_not_enter_training(self):
        rows=list(additions())
        self.assertFalse({x[0] for x in rows}&{x[0] for x in probes()})
        self.assertEqual(len(probes()),24)
        self.assertTrue(sf.near('A sample of the original record.',['a sample of the original record']))
        for t,target,events,*_ in rows+probes():
            obj=dict(output=sf.compact(dict(events=events)),role='base')
            self.assertEqual(sc.validate(obj,dict(target=target,text=t)),events)
    def test_budget_and_restart(self):
        with tempfile.TemporaryDirectory() as tmp:
            d=Path(tmp)
            self.assertRaises(ValueError,job.guard,'fit',10,d)
            self.assertRaises(ValueError,job.guard,'pilot',.01,d)
            self.assertRaises(ValueError,job.guard,'pilot',float('nan'),d)
            self.assertRaises(ValueError,job.guard,'flash',1.5,d)
            job.guard('pilot',10,d)
            job.write(d/'pilot.started',{})
            self.assertRaises(ValueError,job.guard,'pilot',10,d)
            job.write(d/'base.done',{})
            job.guard('fit',10,d)
            job.write(d/'fit.started',{})
            self.assertRaises(ValueError,job.guard,'fit',10,d)
    def test_separate_channels(self):
        from sft_console import environment,stages,CHANNEL
        with patch.dict(job.os.environ,DEEPSEEK_API_KEY='dummy1',PYTRIO_API_KEY='dummy2'):
            for channel,key in CHANNEL.items():
                env=environment(channel,'dummy3')
                self.assertEqual(set(env).intersection(CHANNEL.values()),{key})
                self.assertEqual(env[key],'dummy3')
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            self.assertEqual(list(stages('trio',folder)),['pilot','base','fit','lora'])
            (folder/'pilot.started').touch()
            with self.assertRaises(RuntimeError):list(stages('trio',folder))
            self.assertEqual(list(stages('flash',folder)),['flash'])
    def test_training_protocol_with_fake_responses(self):
        import pytrio as trio
        from concurrent.futures import Future
        order=[]
        class CheckedFuture(Future):
            def result(self,timeout=None):
                order.append('collect')
                return super().result(timeout=timeout)
        def done(obj):
            f=CheckedFuture()
            f.set_result(obj)
            return f
        class LocalTraining:
            model_id=sf.MODEL
            training_run_cuid='fake-run'
            def get_tokenizer(self):return None
            def forward_backward(self,data,loss_fn,auto_shift):
                if auto_shift:raise AssertionError()
                order.append('fw')
                return done(SimpleNamespace(loss_fn_outputs=[{'logprobs':SimpleNamespace(tolist=lambda:[-4.,-1.])} for r in data]))
            def optim_step(self,adam):
                order.append('opt')
                return done(None)
            def save_weights_for_sampler(self,name):
                order.append('save')
                return done(SimpleNamespace(path='fake',model=sf.MODEL))
        fake=SimpleNamespace(create_lora_training_client=lambda **kw:LocalTraining())
        batch=[dict(model_input=[1,2],target_tokens=[2,3],weights=[0.,1.])]*6
        with tempfile.TemporaryDirectory() as tmp,patch.object(job,'verify_training',return_value=batch),patch('builtins.print'):
            folder=Path(tmp)
            job.train(trio,fake,None,dict(rank=16,seed=712,batch=1,steps=6,learning_rate=.0001),folder)
            self.assertEqual(job.load(folder/'sampler.json')['path'],'fake')
            self.assertEqual(sc.read(folder/'trace.jsonl')[-1]['loss'],1.)
            self.assertEqual(order,['fw','opt']+['fw','opt','collect','collect']*5+
                             ['collect','collect','save','collect'])
            self.assertEqual([r['step'] for r in sc.read(folder/'trace.jsonl') if 'loss' in r],list(range(1,7)))
    def test_flash_mock(self):
        import httpx
        mock=dict(id='fake',model='deepseek-flash',usage=dict(prompt_tokens=10,completion_tokens=4),
                  choices=[{'finish_reason':'stop','message':{'content':'{"events":[]}'}}])
        with patch('httpx.post',return_value=httpx.Response(200,json=mock,request=httpx.Request('POST','https://example.org'))) as send,patch.dict(job.os.environ,DEEPSEEK_API_KEY='fake'):
            self.assertEqual(job.flash(self.qs[1])['output_tokens'],4)
            body=send.call_args.kwargs['json']
            self.assertEqual(body['thinking']['type'],'disabled')
            self.assertEqual(body['messages'],sf.messages(self.qs[1]['text'],'*'))
            self.assertNotIn('seed',body)
