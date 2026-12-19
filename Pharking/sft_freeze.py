"""Prepare separate train, inference and scoring files locally. Never imports a cloud client."""
import argparse, hashlib, json, random, re, zipfile, math
from collections import Counter,defaultdict
from pathlib import Path
from rapidfuzz import fuzz, process
from prepare import convert, read_rows, dump, sha
from pytrio_budget import MODEL, digest, normalize, estimate
from sft_plan import checked_template
from sft_examples import additions,probes

ROOT=Path(__file__).resolve().parent
TASK=('Extract drug events from the supplied text. Return only {"events":[{"drug":[],"indication":[],"effect":[],'
      '"status":"reported"}]}. Use exact original strings, never translate. Keep distinct events separate. '
      'Include treatment reasons and outcomes, not background or unrelated people. Keep negated and uncertain events: '
      'status is reported, negated, speculated or both. Do not infer causality. Use [] for missing fields. '
      'Target * means all drugs. If nothing matches, return {"events":[]}.')
DECODE=dict(temperature=0,max_tokens=192,seed=42,num_samples=1)
SEED=712
BATCH=64
def messages(text,target):
    return [dict(role='system',content=TASK),dict(role='user',content=compact(dict(target=target,text=text)))]
def compact(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'))
def prompt(text,target):
    msg=messages(text,target)
    if any(x in (text+target) for x in ('<|','</think>','<think>')):raise ValueError("Reserved token")
    return ''.join('<|im_start|>'+m['role']+'\n'+m['content']+'<|im_end|>\n' for m in msg)+'<|im_start|>assistant\n<think>\n\n</think>\n\n'
def encode(item,tok):
    text,target=item['text'],item['target']
    for e in item['events']:
        if not all(v and v in text for k in ('drug','indication','effect') for v in e[k]):raise ValueError('Nonverbatim reference')
        if target!='*' and target not in e['drug']:raise ValueError("Wrong target")
    head=prompt(text,target)
    reply=compact(dict(events=item['events']))+'<|im_end|>'
    ids=tok.encode(head,add_special_tokens=False).ids
    seq=tok.encode(head+reply,add_special_tokens=False).ids
    if (seq[:len(ids)]!=ids or seq[-1]!=tok.token_to_id('<|im_end|>') or
        tok.decode(seq[len(ids):],skip_special_tokens=False)!=reply):raise ValueError('Tokenizer boundary')
    w=[0.]*(len(ids)-1)+[1.]*(len(seq)-len(ids))
    return dict(model_input=seq[:-1],target_tokens=seq[1:],weights=w)
def project(row):
    t,_,events=convert(row)
    anns=[e for a in row['annotations'] for e in a['events']]
    out=[]
    for e,r in zip(events,anns,strict=True):
        if not any(e.values()):continue
        key=(int(bool(r.get('Negated',{}).get('value')))+2*int(bool(r.get('Speculated',{}).get('value'))))
        e['status']=('reported','negated','speculated','both')[key]
        out.append(e)
    return t,out
def trial(text,target,events,source,group):
    return dict(text=text,target=target,events=events,source=source,group=group)
def group(r):return r['id'].split('_')[0]
def tag(s):return hashlib.sha256(s.encode('utf8')).hexdigest()
def near(s,held):
    return bool(process.extractOne(normalize(s),held,scorer=fuzz.ratio,score_cutoff=92))
def candidates(train,held):
    kept,removed=[],Counter()
    for r in train:
        text,labels=project(r)
        if near(text,held):
            removed['near_held_out']+=1
            continue
        if not labels:
            removed['no_projectable_fields']+=1
            continue
        kept.append((r,text,labels))
    drugs=sorted({d for _,_,es in kept for e in es for d in e['drug'] if len(d)>4 and d.isascii()})
    pool=defaultdict(list)
    def add(x):pool[normalize(x['text']),x['target']].append(x)
    rng=random.Random(SEED)
    for r,text,labels in kept:
        def ins(target,ev,kind):
            add(trial(text,target,ev,kind,group(r)))
        ins('*',labels,'phee')
        targets=sorted({term for e in labels for term in e['drug']})
        # Targeted examples emphasize disambiguation instead of duplicating every single-drug sentence.
        if len(targets)>1 or (targets and int(tag(r['id'])[:6],16)%4==0):
            for target in targets:ins(target,[e for e in labels if target in e['drug']],'phee_target')
        if int(tag(r['id']+'absent')[:6],16)%10==0:
            target=rng.choice(drugs)
            if target.casefold() not in text.casefold():ins(target,[],'absent_target')
    for i,(text,target,events,lang) in enumerate(additions()):
        if near(text,held):raise ValueError("Synthetic overlaps held out")
        add(trial(text,target,events,'synthetic_'+lang,'train-synthetic-'+str(i)))
    final=[]
    for items in pool.values():
        if len({digest(x['events']) for x in items})!=1:
            removed['conflicting_prompts']+=len(items)
        else:
            final.append(items[0])
            removed['duplicates']+=len(items)-1
    rng.shuffle(final)
    return final,dict(removed)
def get_eval(rows,split):
    out=[]
    for r in rows:
        t,events=project(r)
        out.append(trial(t,'*',events,split,group(r)))
    return out
def requests(cases,split,tok):
    rows,refs=[],[]
    for i,c in enumerate(cases):
        prefix=prompt(c['text'],c['target'])
        case=f"{split}-{i+1:04d}"
        data=dict(case_id=case,text=c['text'],target=c['target'],prompt=prefix,decode=DECODE.copy())
        rows.append(dict(data,input_sha256=digest(data)))
        refs.append(dict(case_id=case,events=c['events'],group=c['group']))
    return rows,refs
def build(archive,tokdir,out):
    tok=checked_template(tokdir)
    if sha(archive)!=json.loads((ROOT/'model/metrics.json').read_text('utf8'))['archive_sha256']:
        raise ValueError("Unexpected archive")
    with zipfile.ZipFile(archive) as z:
        tr,dev,test=[read_rows(z,k) for k in ('train','dev','test')]
    docs=[{group(r) for r in rows} for rows in (tr,dev,test)]
    if sum(map(len,docs))!=len(set.union(*docs)):raise ValueError('Source collision')
    challenge=[trial(t,x,e,'probe','probe-'+str(i%12)) for i,(t,x,e) in enumerate(probes())]
    hold=[normalize(r['context']) for r in dev+test]+[normalize(r['text']) for r in challenge]
    train,removed=candidates(tr,hold)
    if {normalize(x['text']) for x in train}&set(hold):raise ValueError('Data overlap')
    lens,targets=[],[]
    for row in train:
        d=encode(row,tok)
        lens.append(len(d['weights']))
        targets.append(int(sum(d['weights'])))
    # Sample by document, without seeing labels. One passage from each of 128 distinct sources.
    groups=defaultdict(list)
    for r in test:groups[group(r)].append(r)
    chosen=[min(groups[g],key=lambda r:tag("subset-"+r['id'])) for g in sorted(groups,key=lambda g:tag("r5-"+g))[:128]]
    sample_ids=[test.index(r) for r in chosen]
    selections=dict(test=get_eval(test,'test'),probe=challenge,
                    dev=get_eval(sorted(dev,key=lambda r:tag("dev-"+r['id']))[:64],'dev'))
    report=dict(model=MODEL,decode=DECODE,seed=SEED,rank=16,epochs=1,batch=BATCH,
                steps=math.ceil(len(train)/BATCH),learning_rate=0.0001,source_sha256=sha(archive),
                training_rows=len(train),counts=dict(Counter(x['source'] for x in train)),
                train_unique_texts=len({normalize(x['text']) for x in train}),excluded=removed,
                held_out_similarity='normalized RapidFuzz ratio >=92, lexical only',
                train_tokens=sum(lens),supervised_tokens=sum(targets),max_train=max(lens),
                max_target=max(targets),empty=sum(not x['events'] for x in train),
                status_counts=dict(Counter(e['status'] for row in train for e in row['events'])),
                train_sha256=digest(train),splits={},tariff='CNY per 1M. PyTRIO 64k 4B training 4.54, input 0.8, output 3.4. No cache discount.')
    material={}
    for name,cases in selections.items():
        qs,refs=requests(cases,name,tok)
        for r in cases:encode(r,tok)
        material[name]=qs,refs
    qs,refs=material['test']
    material['panel']=([qs[i] for i in sample_ids]+material['probe'][0],[refs[i] for i in sample_ids]+material['probe'][1])
    for name,(qs,refs) in material.items():
        lengths=[len(tok.encode(x['prompt'],add_special_tokens=False).ids) for x in qs]
        report['splits'][name]=dict(n=len(qs),inputs=digest(qs),answers=digest(refs),
            prefill=sum(lengths),max_prefill=max(lengths),max_answer=max(len(tok.encode(compact({'events':r['events']})).ids) for r in refs))
    for label,names in [('fast',['panel','dev']),('full',['test','probe','dev'])]:
        n=sum(report['splits'][k]['n'] for k in names)
        inp=sum(report['splits'][k]['prefill'] for k in names)
        report[label]=estimate(sum(lens),inp,n,DECODE['max_tokens'])
    out.mkdir(parents=True,exist_ok=False)
    for folder in ['inputs','scorer','training','results']:(out/folder).mkdir()
    dump(out/'training/train.local.jsonl',train)
    for k,(q,a) in material.items():
        dump(out/f'inputs/{k}.local.jsonl',q)
        dump(out/f'scorer/{k}.local.jsonl',a)
    (out/'manifest.json').write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding='utf8')
    print(json.dumps(report,indent=2))
if __name__=='__main__':
    a=argparse.ArgumentParser()
    for key in ('archive','tokenizer','out'):a.add_argument(key,type=Path)
    args=a.parse_args()
    build(args.archive,args.tokenizer,args.out)
