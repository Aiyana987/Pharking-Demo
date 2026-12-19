import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from importlib.util import find_spec

READY = all(find_spec(name) for name in ('filelock','rapidfuzz','httpx','jinja2','pytrio'))
if READY:
    from sft_alternate import remaining, response, URL
    from sft_console import stages
    from sft_run import execute


@unittest.skipUnless(READY, "Install requirements-sft.txt for SFT checks")
class AlternativeTests(unittest.TestCase):
    def test_skip_every_sent_case_including_interrupted(self):
        rows=[{'case_id':c} for c in 'abc']
        sent=[dict(case_id='b',event='send')]
        self.assertEqual(remaining(rows,sent),[rows[0],rows[2]])
        with self.assertRaises(ValueError):remaining([rows[0]],sent)

    def test_no_native_replay(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            (root/'alternate').mkdir()
            (root/'alternate/requests.jsonl').touch()
            with self.assertRaises(RuntimeError):list(stages('trio',root/'cloud',True))
            self.assertEqual(list(stages('flash',root/'cloud',True)),['flash'])
            with patch('sft_run.R5',root),self.assertRaisesRegex(ValueError,'Native replay'):
                execute(SimpleNamespace(stage='lora'))

    def test_request_uses_exact_prompt_and_no_reference(self):
        client=Mock()
        client.post.return_value.json.return_value={'model':'service-alias','choices':[{'text':'ok'}]}
        result=response(client,'dummy','adapter',{'prompt':'verbatim','reference':'hidden'})
        self.assertFalse(result['echoed_weight'])
        call=client.post.call_args
        self.assertEqual(call.args,(URL,))
        self.assertEqual(call.kwargs['json'],dict(model='adapter',prompt='verbatim',temperature=0,
                         seed=42,max_tokens=192,stop=['<|im_end|>'],stream=False))
