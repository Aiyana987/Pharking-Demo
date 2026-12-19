"""Read-only, offline R6 dashboard. No SDK, credentials or network required."""
import argparse
import json
import os
import time
from pathlib import Path

from filelock import FileLock, Timeout
from sft_r6_watch import CLOUD, FIT, R6, ROOT, records, snapshot


PAGE = ROOT.parent / 'Pharking-Training.html'
FEED = PAGE.with_suffix('.js')
TEMPLATE = ROOT / 'web/training.html'


def metrics(path):
    if not path.exists():
        return {}
    results = json.loads(path.read_text(encoding='utf-8'))
    old = R6.parent / 'R5/alternate/scores.json'
    prior = json.loads(old.read_text(encoding='utf-8')) if old.exists() else {}
    panels = {}
    for name, group in results.items():
        key = ('公开英文文献' if name == '公开英文' else name) + ' · 全部题'
        if 'lora' in prior.get(key, {}):
            group['4B 微调 · 上一轮'] = prior[key]['lora']
        panels[name] = [
            [title, row['status_pairs']['f1'], row['status_pairs']['tp'],
             row['status_pairs']['gold'], row['caution_as_reported'], row['valid'], row['cases']]
            for title, row in group.items()
        ]
    return panels


def summarize(state, now):
    starts = state['pending']
    done = state['done']
    if [x['step'] for x in starts] != list(range(1, len(starts)+1)) or not len(done) <= len(starts) <= 82:
        raise ValueError('Inconsistent submission sequence')
    # The next step can be queued before the preceding one is acknowledged.
    # Estimate throughput by the wall-clock spacing of acknowledgements.
    steps = []
    for row, first in zip(done, starts):
        ack = first['started'] + row['seconds']
        steps.append([round(ack, 3), round(row['loss'], 6), first['count'], row['positions']])
    recent = steps[-11:]
    speed = None
    if len(recent) >= 3:
        speed = round((recent[-1][0] - recent[0][0]) / (len(recent)-1), 2)
        if speed <= 0:
            speed = None
    return dict(ts=int(now), start=state['started'], steps=steps, speed=speed,
                queued=len(starts), saved=state['complete'], finished=state['finished'],
                active=state['active'], stopped=state['stopped'], count=state['count'])


def payload():
    data = summarize(snapshot(), time.time())
    replies = CLOUD / 'lora.responses.local.jsonl'
    data['sent'] = len(records(CLOUD / 'lora.sent.jsonl'))
    data['fail'] = sum('error' in x for x in records(replies))
    data['lastReply'] = replies.stat().st_mtime if replies.exists() else None
    data['savedAt'] = (FIT / 'fit.done').stat().st_mtime if data['saved'] else None
    path = R6 / 'results/R6-paired.json'
    data['paired'] = data['finished'] and path.exists()
    data['metrics'] = metrics(path if data['paired'] else R6 / 'results/R6-base.json')
    data['terminal'] = data['stopped'] or data['paired']
    return data


def replace(path, content):
    scratch = path.with_suffix('.' + str(os.getpid()) + '.tmp')
    scratch.write_text(content, encoding='utf-8')
    scratch.replace(path)


def publish(data, page=True):
    # Whitelist aggregate counters above. Never export prompts, completions or run ids.
    value = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    replace(FEED, 'window.showTraining(' + value + ')\n')
    if page:
        replace(PAGE, TEMPLATE.read_text(encoding='utf-8').replace('/*INITIAL*/null', value))


def watch():
    deadline = time.monotonic() + 4*3600
    last = None
    while time.monotonic() < deadline:
        try:
            data = payload()
            signature = (len(data['steps']), data['saved'], data['count'], data['terminal'])
            publish(data, page=signature != last)
            last = signature
            if data['terminal']:
                return
        except (OSError, ValueError, KeyError):
            # Atomic reads can meet a report still being written. Retain the last good feed.
            pass
        time.sleep(4)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--watch', action='store_true')
    if parser.parse_args().watch:
        try:
            with FileLock(str(CLOUD / 'live-view.lock'), timeout=0):
                watch()
        except Timeout:
            raise SystemExit('Dashboard already running')
    else:
        publish(payload())
        print(PAGE)
