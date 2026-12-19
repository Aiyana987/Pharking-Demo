import json
import unittest
from unittest.mock import patch

from importlib.util import find_spec

READY = all(find_spec(name) for name in ('filelock','rapidfuzz','httpx','jinja2','pytrio'))
if READY:
    from sft_r6_review import caution_routes, common_ids, fee, replay


def event(status='reported'):
    return dict(drug=['测试药'], indication=[], effect=['头晕'], status=status)


@unittest.skipUnless(READY, "Install requirements-sft.txt for SFT checks")
class ReviewTests(unittest.TestCase):
    def setUp(self):
        self.q = dict(case_id='fixture', text='测试药后未出现头晕。', target='*',
                      input_sha256='frozen', gold='do not pass')
        self.reply = dict(case_id='fixture', role='lora', input_sha256='frozen',
                          output=json.dumps(dict(events=[event('negated')])), private='secret')

    def test_replay_keeps_negation_and_withholds_reference(self):
        from harness.pipeline import run
        with patch('sft_r6_review.run', wraps=run) as tool:
            local = replay(self.q, self.reply)
        self.assertNotIn('do not pass', str(tool.call_args))
        self.assertNotIn('secret', str(tool.call_args))
        self.assertEqual(local['events'][0]['queue'], 'negative_evidence')
        self.assertEqual(local, replay(self.q, self.reply, 'stdio'))

    def test_no_fallback_on_bad_binding_or_nonverbatim_field(self):
        for change in [{'case_id':'other'}, {'input_sha256':'other'}, {'error':'failed'},
                       {'output':json.dumps(dict(events=[{**event(), 'effect':['no match']}]))}]:
            with self.assertRaises(ValueError):
                replay(self.q, {**self.reply, **change})

    def test_empty_response_goes_to_review(self):
        r = replay(self.q, {**self.reply, 'output':'{"events":[]}'})
        self.assertEqual(r, {'queue':'verify_empty', 'events':[]})

    def test_any_ordinary_copy_prevents_claiming_conflict_detection(self):
        conflict = dict(values=event(), queue='review_status_conflict')
        ref = dict(events=[event('speculated')])
        result = caution_routes(dict(events=[conflict, conflict]), ref)
        self.assertEqual(result, {'conflict':1})
        result = caution_routes(dict(events=[conflict, dict(values=event(), queue='review_mention')]), ref)
        self.assertEqual(result, {'ordinary':1})

    def test_matching_keeps_format_failures_and_charges_output_rate(self):
        a = dict(case_id='a', output='bad format', input_tokens=100, output_tokens=10)
        b = dict(case_id='b', error='no answer')
        self.assertEqual(common_ids({'x':[a,b], 'y':[a,dict(case_id='b',output='ok')]}), {'a'})
        self.assertAlmostEqual(fee([a], 'large'), .1444)
        with self.assertRaises(ValueError):
            fee([b], 'large')
