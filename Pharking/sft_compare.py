"""R5: paired, case-complete extraction scoring. Never expose references to predictors."""
import argparse,json,random,time,statistics
from pathlib import Path
from collections import Counter,defaultdict
import engine
from paired_eval import read,unique_keys,metrics
from sft_freeze import compact,DECODE,MODEL,digest,prompt
from prepare import dump
def decoding(role):
    if role=='cpu':return None
    if role=='flash':return dict(DECODE,seed=None,thinking=False)
    return DECODE

def frozen(path,split):
    m=json.loads((path/'manifest.json').read_text('utf8'))
    inputs=read(path/f'inputs/{split}.local.jsonl')
    if not inputs or digest(inputs)!=m['splits'][split]['inputs']:raise ValueError('Changed evaluation inputs')
    for x in inputs:
        if (digest({k:v for k,v in x.items() if k!='input_sha256'})!=x['input_sha256']
                or x['decode']!=DECODE or x['prompt']!=prompt(x['text'],x['target'])):raise ValueError('Invalid input')
    return inputs

def cpu(row):
    segs=engine.index([row['text']])
    rows,_=engine.extract(segs,'' if row['target']=='*' else row['target'])
    events=[]
    for pred in rows:
        k=pred['kind']
        event=dict(drug=[pred['drug']['text']],effect=[],indication=[],
                   status={'unclear':'unresolved','negated':'negated'}.get(k,'reported'))
        event['indication' if k=='indication' else 'effect']=[pred['term']['text']]
        events.append(event)
    return compact(dict(events=events))

def baseline(path,split):
    items=[]
    for x in frozen(path,split):
        start=time.perf_counter()
        out=cpu(x)
        items.append(dict(case_id=x['case_id'],input_sha256=x['input_sha256'],role='cpu',
                          model='R4-perceptron-rules',adapter=None,output=out,
                          elapsed_ms=round(1000*(time.perf_counter()-start),3),decode=None))
    dump(path/f'results/cpu-{split}.local.jsonl',items)

def validate(row,q):
    obj=json.loads(row['output'],object_pairs_hook=unique_keys)
    if type(obj)!=dict or set(obj)!={'events'} or type(obj['events'])!=list:raise ValueError('format')
    statuses={'reported','negated','speculated','both'}
    if row['role']=='cpu':statuses.add('unresolved')
    for e in obj['events']:
        if type(e)!=dict or set(e)!={'drug','indication','effect','status'} or e['status'] not in statuses:raise ValueError('format')
        if not any(e[k] for k in ('drug','indication','effect')):raise ValueError('format')
        for k in ('drug','indication','effect'):
            if type(e[k])!=list:raise ValueError('format')
            for v in e[k]:
                if not isinstance(v,str) or not v.strip():raise ValueError('format')
                if v not in q['text']:raise ValueError('unquoted')
        if q['target']!='*' and q['target'] not in e['drug']:raise ValueError('target')
    return obj['events']

def units(events):
    # An explicit relationship is required. A missing drug cannot generate an invented pair.
    u=defaultdict(set)
    for e in events:
        for kind in ('drug','effect','indication'):
            u['terms'].update((kind,x) for x in e[kind])
        for d in e['drug']:
            u['reasons'].update((d,x) for x in e['indication'])
            for x in e['effect']:
                u['pairs'].add((d,x))
                u['status_pairs'].add((d,x,e['status']))
                if e['status']=='reported':u['reported'].add((d,x))
                if e['status'] in ('negated','speculated','both'):u['caution'].add((d,x))
                if e['status']=='unresolved':u['review'].add((d,x))
    return u

def summarize(cases, *, output_rate=3.4):
    result={'cases':len(cases),'valid':sum(x['valid'] for x in cases),
            'fully_correct_pairs':sum(x['perfect'] for x in cases),
            'negative_cases':sum(x['empty'] for x in cases),
            'negative_false_alarms':sum(x['empty'] and x['alarm'] for x in cases),
            'caution_as_reported':sum(x['unsafe'] for x in cases),
            'deferred_pairs':sum(x['defer'] for x in cases)}
    for key in ('terms','pairs','status_pairs','reported','reasons'):
        c=Counter()
        for x in cases:c.update(x[key])
        result[key]=metrics(c)
    result['pair_edits']=sum(x['edits'] for x in cases)
    result['rows_to_review']=sum(x['suggestions'] for x in cases)
    result['edits_per_100']=round(100*result['pair_edits']/len(cases),2)
    result['correct_per_100']=round(100*result['fully_correct_pairs']/len(cases),2)
    if all(x['usage'] for x in cases):
        result['api_tokens']={key:sum(x['usage'][key] for x in cases) for key in ('input','output')}
        inp,out=result['api_tokens'].values()
        if min(inp,out)>0:
            result['api_estimate_no_cache_cny']=({name:round((inp*prefill+out*sample)/1e6,6)
                for name,prefill,sample in ([('off_peak',1,4),('peak',2,8)] if cases[0]['role']=='flash'
                                              else [('elastic_64k',.8,output_rate)])})
    result['errors']=dict(Counter(x['error'] for x in cases if not x['valid']))
    times=[x['elapsed_ms'] for x in cases if x['elapsed_ms'] is not None]
    if times:result['median_ms']=round(statistics.median(times),2)
    return result

def score(qs,refs,answers,role,adapter=None,*,base_model=MODEL):
    inputs={q['case_id']:q for q in qs}
    gold={r['case_id']:r for r in refs}
    if len(inputs)!=len(qs) or len(gold)!=len(refs) or inputs.keys()!=gold.keys():raise ValueError('Mismatch')
    rows={}
    if role=='lora' and not adapter:raise ValueError('Expected sampler path')
    model={'cpu':'R4-perceptron-rules','base':base_model,'lora':base_model,'flash':'deepseek-flash'}[role]
    for a in answers:
        i=a['case_id']
        if i in rows or i not in inputs or inputs[i]['input_sha256']!=a['input_sha256']:raise ValueError('Pairing')
        if a['role']!=role or a['model']!=model or a['adapter']!=adapter or a['decode']!=decoding(role):
            raise ValueError('Configuration mismatch')
        rows[i]=a
    results=[]
    for i,q in inputs.items():
        row=rows.get(i,{})
        error='missing' if not row else 'provider_error'
        p=[]
        if 'output' in row and 'error' not in row:
            try:p=validate(row,q);error=None
            except (ValueError,TypeError,RecursionError) as exc:error=str(exc) if str(exc) in ('target','unquoted') else 'format'
        r=gold[i]
        a,b=units(r['events']),units(p)
        case=dict(case_id=i,group=r['group'],valid=error is None,error=error,
            role=role,suggestions=len(b['status_pairs'])+len(b['reasons']),
            usage=dict(input=row['input_tokens'],output=row['output_tokens'])
                  if all(type(row.get(k)) is int for k in ('input_tokens','output_tokens')) else None,
            empty=not r['events'],alarm=bool(p),defer=len(b['review']),
            unsafe=len(a['caution']&b['reported']),elapsed_ms=row.get('elapsed_ms'),
            perfect=error is None and a['status_pairs']==b['status_pairs'] and a['reasons']==b['reasons'] and a['terms']==b['terms'],
            edits=len(a['status_pairs']^b['status_pairs'])+len(a['reasons']^b['reasons']))
        for k in ('terms','pairs','status_pairs','reported','reasons'):
            case[k]=dict(gold=len(a[k]),predicted=len(b[k]),tp=len(a[k]&b[k]))
        results.append(case)
    return results

def paired(before,after):
    if [x['case_id'] for x in before]!=[x['case_id'] for x in after]:raise ValueError('Unpaired cases')
    bygroup=defaultdict(list)
    for b,a in zip(before,after):
        bygroup[b['group']].append((b,a))
    def stats(rows):
        return [sum(x['status_pairs'][k] for x in rows) for k in ('tp','predicted','gold')]
    groups=[(stats([p[0] for p in v]),stats([p[1] for p in v])) for v in bygroup.values()]
    def diff(sample):
        def f(j):
            t,p,g=map(sum,zip(*(pair[j] for pair in sample)))
            return 2*t/(p+g) if p+g else 0.
        return round(100*(f(1)-f(0)),3)
    rng=random.Random(401)
    ds=sorted(diff(rng.choices(groups,k=len(groups))) for _ in range(1000))
    return dict(delta_F1_points=diff(groups),group_bootstrap_95=[ds[24],ds[974]],
                all_valid=all(x['valid'] for x in before+after),
                fewer_edits=sum(b['edits']-a['edits'] for b,a in zip(before,after)),
                corrected=[b['case_id'] for b,a in zip(before,after) if not b['perfect'] and a['perfect']],
                regressions=[b['case_id'] for b,a in zip(before,after) if b['perfect'] and not a['perfect']])

def evaluate(path,split,roles,adapter=None):
    qs=frozen(path,split)
    refs=read(path/f'scorer/{split}.local.jsonl')
    manifest=json.loads((path/'manifest.json').read_text('utf8'))
    if digest(refs)!=manifest['splits'][split]['answers']:raise ValueError('Modified reference')
    report={}
    for role in roles:
        answers=read(path/f'results/{role}-{split}.local.jsonl')
        cases=score(qs,refs,answers,role,adapter if role=='lora' else None)
        for key in sorted({x['case_id'].split('-')[0] for x in cases}):
            selection=[x for x in cases if x['case_id'].startswith(key+'-')]
            section=report.setdefault(key,{'scores':{},'diffs':{},'detail':{}})
            section['scores'][role]=summarize(selection)
            section['detail'][role]=selection
    for key,q in report.items():
        for role in ('cpu','base','flash'):
            if role in roles and 'lora' in roles:
                q['diffs']['lora_minus_'+role]=paired(q['detail'][role],q['detail']['lora'])
        del q['detail']
    return report
if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('path',type=Path)
    cli.add_argument('split',choices=['panel','dev','test','probe'])
    cli.add_argument('roles',nargs='+',choices=['cpu','base','lora','flash'])
    cli.add_argument('--adapter')
    a=cli.parse_args()
    if 'cpu' in a.roles:baseline(a.path,a.split)
    result=evaluate(a.path,a.split,a.roles,a.adapter)
    (a.path/f'results/score-{a.split}.json').write_text(json.dumps(result,indent=2),encoding='utf8')
    print(json.dumps(result,indent=2))
