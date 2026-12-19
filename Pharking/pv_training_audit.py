"""Offline coverage of train-only PV labels. Does not load development or evaluation records."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import zipfile
from prepare import read_rows, convert, sha
from sft_freeze import digest, group, project

def audit(archive, root):
    manifest=json.loads((root/'manifest.json').read_text('utf8'))
    if sha(archive)!=manifest['source_sha256']:raise ValueError('PHEE source changed')
    with zipfile.ZipFile(archive) as z:rows=read_rows(z,'train')
    trained=[json.loads(line) for line in (root/'training/train.local.jsonl').read_text('utf8').splitlines()]
    if digest(trained)!=manifest['train_sha256']:raise ValueError('Training data changed')
    source=defaultdict(list)
    raw=Counter()
    for row in rows:
        source[group(row),row['context']].append(row)
        raw.update(e['event_type'] for a in row['annotations'] for e in a['events'])
    kinds=Counter()
    counts=Counter()
    spans=Counter()
    paths=['Subject','Subject.Age','Subject.Gender','Treatment.Drug','Treatment.Disorder',
           'Treatment.Route','Treatment.Dosage','Treatment.Freq','Treatment.Duration',
           'Treatment.Time_elapsed','Effect','Severity']
    for item in trained:
        if item['source']!='phee':continue
        if item['target']!='*':raise ValueError('Expected full-text target')
        row,=source[item['group'],item['text']]
        if project(row)[1]!=item['events']:raise ValueError('Wrong projection')
        counts['passages']+=1
        terms=[v for e in item['events'] for k in ['drug','indication','effect'] for v in e[k]]
        counts['repeated_term_passages']+=any(item['text'].count(v)>1 for v in terms)
        all_events=convert(row)[2]
        original=[e for a in row['annotations'] for e in a['events']]
        retained=[e for e,fields in zip(original,all_events,strict=True) if any(fields.values())]
        for e,out in zip(retained,item['events'],strict=True):
            kind=e['event_type']
            kinds[kind]+=1
            counts['events']+=1
            counts['multiple_drugs_or_results']+=len(out['drug'])>1 or len(out['effect'])>1
            if out['status']=='reported' and out['drug'] and out['effect']:
                counts['reported_with_drug_and_effect']+=1
                counts['therapeutic_in_reported_with_drug_and_effect']+=kind=='Potential_therapeutic_event'
            for path in paths:
                field=e
                for key in path.split('.'):field=field.get(key,{})
                spans[path]+=any(term for part in field.get('text',[]) for term in part)
    if counts['passages']!=manifest['counts']['phee']:raise ValueError('Coverage mismatch')
    return dict(source_train_events=dict(raw),retained_event_types=dict(kinds),retained_counts=dict(counts),
                retained_events_with_raw_span=dict(spans))

if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('archive',type=Path)
    args=parser.parse_args()
    root=Path(__file__).resolve().parent/'.local/experiments/R5'
    result=audit(args.archive,root)
    target=root/'results/pv-training-audit.json'
    target.write_text(json.dumps(result,indent=2),encoding='utf8')
    print(target.read_text('utf8'))
