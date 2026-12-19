import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from importlib.util import find_spec

READY = all(find_spec(name) for name in ('filelock',))
if READY:
    import sft_r6_live as live


@unittest.skipUnless(READY, "Install requirements-sft.txt for SFT checks")
class DashboardTests(unittest.TestCase):
    def state(self):
        started = [100, 101, 150, 185, 220]
        submitted = [dict(step=i, started=t, count=64) for i, t in enumerate(started, 1)]
        # Overlapping calls. Acknowledgements are at 150, 185 and 220.
        done = [dict(step=i, loss=0.08, seconds=t, positions=100, extra='PRIVATE')
                for i, t in enumerate([50, 84, 70], 1)]
        return dict(pending=submitted, done=done, started=100, count=0, active=True,
                    stopped=False, complete=False, finished=False, error='PRIVATE')

    def test_overlap_does_not_inflate_speed_or_completed_samples(self):
        s = live.summarize(self.state(), 221)
        self.assertEqual(s['speed'], 35)
        self.assertEqual(s['queued'], 5)
        self.assertEqual(sum(row[2] for row in s['steps']), 192)
        self.assertNotIn('PRIVATE', json.dumps(s))

    def test_rejects_misaligned_steps(self):
        state = self.state()
        state['pending'][1]['step'] = 7
        with self.assertRaises(ValueError):
            live.summarize(state, 221)

    def test_offline_page_has_snapshot_and_separate_feed(self):
        with tempfile.TemporaryDirectory() as tmp:
            page = Path(tmp) / live.PAGE.name
            feed = page.with_suffix('.js')
            with patch.object(live, 'PAGE', page), patch.object(live, 'FEED', feed):
                data = live.summarize(self.state(), 221)
                live.publish(data)
                first = page.read_text(encoding='utf-8')
                self.assertNotIn('/*INITIAL*/null', first)
                self.assertIn('"ts":221', first)
                live.publish({**data, 'ts':225}, page=False)
                self.assertIn('"ts":225', feed.read_text(encoding='utf-8'))
                self.assertEqual(page.read_text(encoding='utf-8'), first)
