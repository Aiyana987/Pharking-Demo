"""Read PHEE archive without extracting it. Build supervised local research pairs, then train an optional CPU baseline."""
import argparse, hashlib, json, gzip, zipfile
from pathlib import Path
from collections import Counter
from tagger import train, evaluate, PATH, load

TASK="Extract reported drug, indication and effect spans for the target drug. Use verbatim text. Return JSON events. Use [] for missing fields or no matching event. Do not infer causation."
def instruction(context,target='*'):
    return [{'role':'system','content':TASK},
            {'role':'user','content':json.dumps({'target':target,'text':context},ensure_ascii=False,separators=(',',':'))}]
def example(text,target,events):
    return {'messages':instruction(text,target)+[{'role':'assistant','content':json.dumps({'events':events},ensure_ascii=False,separators=(',',':'))}]}

def read_rows(z,split):
    return [json.loads(l) for l in z.read('data/json/'+split+'.json').decode().splitlines() if l.strip()]

def convert(item):
    text=item['context']
    gold=set()
    def field(d,label):
        vals=[]
        for parts,offsets in zip(d.get('text',[]),d.get('start',[])):
            for term,a in zip(parts,offsets):
                if term and text[a:a+len(term)]==term:
                    vals.append(term)
                    gold.add((label,a,a+len(term)))
                else:raise ValueError('span: '+item['id'])
        return list(dict.fromkeys(vals))
    events=[]
    for ann in item['annotations']:
        for e in ann['events']:
            tx=e.get('Treatment',{})
            events.append({'drug':field(tx.get('Drug',{}),'D'),'indication':field(tx.get('Disorder',{}),'I'),
                           'effect':field(e.get('Effect',{}),'E')})
    return text,gold,events
def dump(p,rows):
    with open(p,'w',encoding='utf-8',newline='\n') as f:
        for row in rows:f.write(json.dumps(row,ensure_ascii=False,separators=(',',':'))+'\n')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def build(archive,out,fit):
    if hashlib.md5(archive.read_bytes()).hexdigest()!='f9310f0ca475cb9eaef3789abc32bbcc':
        raise ValueError('Use the unmodified Zenodo 7689970 archive')
    out.mkdir(exist_ok=True,parents=True)
    report={'dataset':'https://zenodo.org/records/7689970','archive_sha256':sha(archive),'splits':{}}
    with zipfile.ZipFile(archive) as z:
        splits={k:read_rows(z,k) for k in ('train','dev','test')}
    docs=set(); texts=set(); corpus={}
    for split,items in splits.items():
        groups={i['id'].split('_')[0] for i in items}
        normals={' '.join(i['context'].casefold().split()) for i in items}
        if docs&groups or texts&normals:raise ValueError('Split collision')
        docs.update(groups);texts.update(normals)
        pairs=[];count=Counter();skips=[];corpus[split]=[]
        for i in items:
            try:text,gold,events=convert(i)
            except ValueError:
                skips.append(i['id']);continue
            corpus[split].append((text,gold))
            count['events']+=len(events)
            count['drug_and_effect']+=sum(bool(e['drug'] and e['effect']) for e in events)
            if split!='train':continue
            if not events or any(not e['drug'] or not e['effect'] for e in events):continue
            count['sft_sources']+=1
            # Include untargeted examples and targeted examples with all matching events.
            pairs.append(example(text,'*',events))
            for term in sorted({d for e in events for d in e['drug']}):
                pairs.append(example(text,term,[e for e in events if term in e['drug']]))
        stats=report['splits'][split]={'documents':len(groups),'texts':len(items),'rejected_spans':skips,**count}
        if split=='train':
            dump(out/'train.local.jsonl',pairs)
            stats.update(sft_examples=len(pairs),sha256=sha(out/'train.local.jsonl'))
        print(split,stats,flush=True)
    report['group_overlap']=report['normalized_context_overlap']=0
    if fit:
        PATH.parent.mkdir(parents=True,exist_ok=True)
        weights=train(corpus['train'])
        with gzip.open(PATH,'wt',encoding='utf8',compresslevel=6) as f:json.dump(weights,f,separators=(',',':'))
        report['cpu_model']={'type':'averaged perceptron, 5 epochs, seed 29','sha256':sha(PATH),
            'evaluation':'Strict span micro scores. D=drug, I=indication, E=effect. No relation or causality metric.',
            'dev':evaluate(corpus['dev'],load()),'test':evaluate(corpus['test'],load())}
        print(report['cpu_model'])
        (PATH.parent/'metrics.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    (out/'data-report.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('archive',type=Path)
    ap.add_argument('output',type=Path)
    ap.add_argument('--fit-cpu',action='store_true')
    a=ap.parse_args()
    build(a.archive,a.output,a.fit_cpu)
