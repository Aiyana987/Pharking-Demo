import unittest
from pv_intake import intake,example

class Intake(unittest.TestCase):
    def review(self,**updates):
        item=dict(drug=['剂甲'],indication=[],effect=['头晕'],status='reported')
        item.update(updates)
        return intake('📝剂甲与剂乙。头晕或头晕。',{'events':[item]},source_id='test',location='p.1')

    def test_negative_stays_in_evidence_only(self):
        r=example()
        self.assertFalse(r['submission_allowed'])
        a,b=r['evidence']
        self.assertEqual(a['review_hints_only']['effect'],'E.i.1.1a')
        self.assertEqual(b['queue'],'negative_evidence')
        self.assertEqual(b['review_hints_only'],{})
        self.assertEqual(b['mentions']['effect'][0]['verbatim'],'耳鸣')
        self.assertEqual(set(r['checks'].values()),{'not_assessed'})

    def test_no_invention_or_automatic_pairing(self):
        with self.assertRaises(ValueError):self.review(effect=['不存在'])
        r=self.review(drug=['剂甲','剂乙'],status='speculated')
        self.assertEqual(len(r['evidence']),1)
        e=r['evidence'][0]
        self.assertIn('confirm_grouping_no_auto_pairing',e['flags'])
        self.assertIn('resolve_repeated_text',e['flags'])
        self.assertEqual(e['mentions']['drug'][0]['source_ranges'],[[1,3]])
        self.assertNotIn('code',e)
        self.assertEqual(self.review(status='both')['evidence'][0]['review_hints_only'],{})
        self.assertEqual(self.review(effect=[])['evidence'][0]['queue'],'review_treatment_only')
    def test_empty_is_not_clearance(self):
        r=intake('无资料',dict(events=[]),source_id='test',location='p.2')
        self.assertIn('nothing_extracted_does_not_rule_out_case',r['issues'])
        self.assertFalse(r['submission_allowed'])
    def test_language_hints_and_target_are_local(self):
        ans={'events':[dict(drug=['ABC'],indication=[],effect=['fever'],status='reported')]}
        def check(lang,target='ABC'):
            return intake('ABC fever',ans,source_id='local',location='p1',language=lang,target=target)
        for lang in ('en-US','ENG','en_GB'):
            self.assertEqual(check(lang)['evidence'][0]['review_hints_only']['effect'],'E.i.1.2')
        self.assertIn('unconfirmed_language',check('und')['issues'])
        self.assertEqual(example()['evidence'][0]['review_hints_only']['verify_event_language'],'E.i.1.1b')
        with self.assertRaises(ValueError):check('en','DEF')
