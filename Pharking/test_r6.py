import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from importlib.util import find_spec

READY = all(find_spec(name) for name in ('filelock','rapidfuzz','httpx','jinja2','pytrio'))
if READY:
    from sft_compare import score, summarize, decoding
    from sft_r6 import ask, MODEL, sent_before, URL, MANIFEST
    from sft_r6_fit import guard_new, check_base, expired_before_init, verify_expired
    from sft_r6_score import strip_fence
    from sft_r6_official import previous
    from sft_r6_watch import records
    from sft_run import write

def question():
    return dict(case_id='fixture',source_hash='fixed',text='Drug A. No pain.',target='*',
                prompt='exact prompt',token_count=13,token_digest='digest',split='panel')

def sample():
    return dict(case_id='fixture',input_sha256='fixed',prompt_digest='digest',role='base',model=MODEL,
                adapter=None,decode=decoding('base'),route='pytrio_completions',input_tokens=13,
                output_tokens=5,output='{"events":[]}',echoed_model=True)


@unittest.skipUnless(READY, "Install requirements-sft.txt for SFT checks")
class R6Tests(unittest.TestCase):
    def test_ignore_partial_last_line_during_live_refresh(self):
        with tempfile.TemporaryDirectory() as tmp:
            path=Path(tmp)/'trace.jsonl'
            path.write_bytes(b'{"step":1,"started":10}\n{"step":1,"loss":')
            self.assertEqual(records(path),[dict(step=1,started=10)])

    def test_reject_an_existing_completed_step(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            write(root/'fit.started',dict(manifest=MANIFEST))
            write(root/'recover.started',dict(manifest=MANIFEST,previous_expired='a'))
            write(root/'run.json',dict(model=MODEL,run='b'))
            write(root/'trace.jsonl',dict(step=1,started=21))
            self.assertEqual(previous(root),({'a','b'},21))
            write(root/'trace.jsonl',dict(step=1,loss=.3),'a')
            with self.assertRaises(ValueError):previous(root)
    def test_recovery_only_before_first_batch(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder=Path(tmp)
            write(folder/'fit.started',dict(manifest=MANIFEST,model=MODEL))
            log=folder/'remote.jsonl'
            write(log,dict(jobs=[dict(run='original',status='CREATED')]),'a')
            with self.assertRaises(ValueError):expired_before_init(folder)
            write(log,dict(jobs=[dict(run='original',status='EXPIRED')]),'a')
            self.assertEqual(expired_before_init(folder),'original')
            (folder/'trace.jsonl').touch()
            with self.assertRaises(ValueError):expired_before_init(folder)

    def test_recovery_checks_remote_state_and_artifacts(self):
        from unittest.mock import MagicMock
        sdk=MagicMock()
        api=sdk.RestClient.return_value.__enter__.return_value
        prior=Mock(training_run_id='one',base_model=MODEL,lora_rank=16,status='EXPIRED')
        api.get_training_run.return_value.result.return_value=prior
        saved=api.list_checkpoints.return_value.result.return_value
        saved.checkpoints=[]
        verify_expired(sdk,'one',[prior])
        with self.assertRaises(ValueError):verify_expired(sdk,'one',[prior,prior])
        saved.checkpoints=['saved']
        with self.assertRaises(ValueError):verify_expired(sdk,'one',[prior])
        saved.checkpoints=[]
        prior.status='RUNNING'
        with self.assertRaises(ValueError):verify_expired(sdk,'one',[prior])

    def test_one_attempt_including_partial_initialization(self):
        for marker in ('fit.started','trace.jsonl','run.json','sampler-receipt.json','fit.done'):
            with tempfile.TemporaryDirectory() as tmp:
                guard_new(Path(tmp))
                (Path(tmp)/marker).touch()
                with self.assertRaises(ValueError):guard_new(Path(tmp))

    def test_honor_interrupted_send_and_no_prompt_substitution(self):
        with tempfile.TemporaryDirectory() as tmp,patch('sft_r6.CLOUD',Path(tmp)):
            write(Path(tmp)/'base.sent.jsonl',dict(case_id='fixture',digest='digest'),'a')
            sent,rows=sent_before([question()],'base',MODEL)
            self.assertEqual((sent,rows),({'fixture'},[]))
            with self.assertRaises(ValueError):check_base([question()])
            write(Path(tmp)/'base.responses.local.jsonl',sample(),'a')
            check_base([question()])
            for changed in (dict(token_digest='changed'),dict(token_count=14),dict(source_hash='changed')):
                with self.assertRaises(ValueError):check_base([{**question(),**changed}])

    def test_format_only_never_rewrites_content(self):
        json_text='{"events":[]}'
        wrapper='\x60'*3
        original=sample()
        wrapped={**original,'output':wrapper+'json\n'+json_text+'\n'+wrapper}
        self.assertEqual(strip_fence(wrapped),original)
        for text in ['prefix'+wrapped['output'],wrapped['output']+'after',wrapped['output']*2]:
            self.assertEqual(strip_fence(dict(output=text))['output'],text)

    def test_same_route_exact_sampling_and_no_reference(self):
        client=Mock()
        client.post.return_value.json.return_value=dict(choices=[dict(text='{"events":[]}')],
                usage=dict(prompt_tokens=13,completion_tokens=5),model=MODEL)
        r=ask(client,'test',MODEL,{**question(),'gold':'do not send'},'base')
        self.assertTrue(r['valid'] and r['echoed_model'])
        self.assertEqual(client.post.call_args.args,(URL,))
        self.assertEqual(client.post.call_args.kwargs['json'],dict(model=MODEL,prompt='exact prompt',
                         temperature=0,seed=42,max_tokens=192,stop=['<|im_end|>'],stream=False))
        client.post.return_value.json.return_value['usage']['prompt_tokens']=16
        self.assertEqual(ask(client,'test',MODEL,question(),'base')['error'],'token_count')

    def test_score_requires_real_model_and_counts_wrong_polarity(self):
        q={**question(),'input_sha256':'fixed'}
        event=dict(drug=['Drug A'],effect=['pain'],indication=[],status='negated')
        ref=dict(case_id='fixture',group='g1',events=[event])
        a={**sample(),'output':json.dumps(dict(events=[{**event,'status':'reported'}]))}
        with self.assertRaises(ValueError):score([q],[ref],[a],'base')
        scored=score([q],[ref],[a],'base',base_model=MODEL)
        result=summarize(scored,output_rate=6.44)
        self.assertEqual(result['caution_as_reported'],1)
        self.assertEqual(result['status_pairs']['f1'],0.)
        self.assertEqual(result['api_estimate_no_cache_cny']['elastic_64k'],.000043)
        missed=summarize(score([q],[ref],[],'base',base_model=MODEL))
        self.assertEqual(missed['status_pairs']['missed'],1)
        self.assertEqual(missed['errors'],{'missing':1})
