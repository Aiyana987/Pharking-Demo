"""Offline-only PyTRIO datum preflight. No API keys, remote calls or SDK imports."""
from pathlib import Path
import argparse, json, hashlib, statistics, math
from prepare import example,dump

# Self-authored synthetic training supplements, kept separate from all acceptance tests.
# No patient, condition or treatment assertion is real.
EXTRA=[
('论文回顾了试验方法，未列出任何个体反应。','*',[]),
('研究收集了药品甲的销售批次。','药品甲',[]),
('用药期间，受访者否认耳鸣。','试药B',[]),
('对照组无人使用试剂M。','试剂M',[]),
('资料中写明口服试药X后没有腹痛。','试药X',[]),
('示例中药品K被用于治疗牙痛。','药品K',[('药品K','牙痛','')]),
('参与者因失眠服用试药Z，随后诉口干。','试药Z',[('试药Z','失眠','口干')]),
('病例甲服用制剂R；病例乙在观察期诉耳鸣。','制剂R',[]),
('口服片剂Y后次日出现腹胀，无发热。','*',[('片剂Y','','腹胀')]),
('A study evaluated the shelf life of Compound L.','Compound L',[]),
('No change in vision was noted after Agent X.','Agent X',[]),
('An investigator collected information on adherence.','*',[]),
('The participant denied insomnia on Compound B.','Compound B',[]),
('The first patient took Tablet H. The second had tinnitus.','Tablet H',[]),
('Drug V was given for anemia.','Drug V',[('Drug V','anemia','')]),
('A woman on Compound D for bronchitis reported abdominal pain.','Compound D',[('Compound D','bronchitis','abdominal pain')]),
('No dyspnea occurred with Drug R; insomnia was reported.','Drug R',[('Drug R','','insomnia')]),
('An unrelated case mentions Agent Z.','Drug F',[])]
def supplement():
    for s,t,ev in EXTRA:
        yield example(s,t,[{k:([v] if v else []) for k,v in zip(('drug','indication','effect'),triple)} for triple in ev])

def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def checked_template(tokdir):
    from tokenizers import Tokenizer
    for name,checksum in [('tokenizer.json','5f9e4d4901a92b997e463c1f46055088b6cca5ca61a6522d1b9f64c4bb81cb42'),
                           ('chat_template.jinja','a4aee8afcf2e0711942cf848899be66016f8d14a889ff9ede07bca099c28f715')]:
        if sha(tokdir/name)!=checksum:raise ValueError('Unknown tokenizer/template version, revalidate before use')
    return Tokenizer.from_file(str(tokdir/'tokenizer.json'))
def format_pair(item):
    m=item['messages']
    assert [q['role'] for q in m]==['system','user','assistant']
    if any('<|' in msg['content'] or '</think>' in msg['content'] for msg in m):raise ValueError('Reserved token in sample')
    x=json.loads(m[1]['content'])
    assert set(x)=={'text','target'}
    y=json.loads(m[2]['content'])
    assert set(y)=={'events'} and isinstance(y['events'],list)
    for e in y['events']:
        assert set(e)=={'drug','indication','effect'}
        for vs in e.values():assert isinstance(vs,list) and all(v and v in x['text'] for v in vs)
        assert x['target']=='*' or x['target'].casefold() in [a.casefold() for a in e['drug']]
    # Pinned Qwen3.5 text-only non-thinking template. The sampler must use the same rendered prefix.
    head=''.join('<|im_start|>'+z['role']+'\n'+z['content'].strip()+'<|im_end|>\n' for z in m[:2])
    return head+'<|im_start|>assistant\n<think>\n\n</think>\n\n',m[2]['content'].strip()+'<|im_end|>'

def encoded(item,tok):
    prefix,answer=format_pair(item)
    p=tok.encode(prefix,add_special_tokens=False).ids
    tokens=tok.encode(prefix+answer,add_special_tokens=False).ids
    if tokens[:len(p)]!=p: raise ValueError('Token boundary crosses the answer')
    weights=[0.]*(len(p)-1)+[1.]*(len(tokens)-len(p))
    assert tokens[-1]==tok.token_to_id('<|im_end|>') and len(weights)==len(tokens)-1 and sum(weights)>0
    assert tok.decode(tokens[len(p):],skip_special_tokens=False)==answer
    return {'model_input':tokens[:-1],'target_tokens':tokens[1:],'weights':weights}
def as_datum(obj,trio):
    """Adapter only. Verify service tokenizer equality before submitting a batch."""
    return trio.Datum(model_input=trio.ModelInput.from_ints(obj['model_input']),
                      loss_fn_inputs={'target_tokens':obj['target_tokens'],'weights':obj['weights']})
def preflight(data,tokdir):
    tok=checked_template(tokdir)
    f=data/'train.local.jsonl'
    marks=json.loads((data/'data-report.json').read_text('utf8'))
    if sha(f)!=marks['splits']['train']['sha256'] or marks['group_overlap'] or marks['normalized_context_overlap']:
        raise ValueError('Unexpected input or overlap')
    samples=[json.loads(line) for line in f.read_text('utf8').splitlines()]
    extra=list(supplement())
    dump(data/'synthetic.local.jsonl',extra)
    # Each prompt contributes at most once. Shuffle deterministically, preserve the source files.
    distinct={};conflicts=set()
    for row in samples+extra:
        key=json.dumps(row['messages'][:2],sort_keys=True)
        if key in distinct and distinct[key]!=row:conflicts.add(key)
        distinct[key]=row
    pool=[v for k,v in distinct.items() if k not in conflicts]
    import random
    random.Random(76).shuffle(pool)
    inputs=[];outputs=[];empty=0
    for row in pool:
        obj=encoded(row,tok)
        inputs.append(len(obj['weights']))
        outputs.append(int(sum(obj['weights'])))
        empty+=not json.loads(row['messages'][-1]['content'])['events']
    dump(data/'sft-candidate.local.jsonl',pool)
    stats={'candidate_model':'Qwen/Qwen3.5-4B','rank_proposal':8,'epochs_proposal':1,'cloud_enabled':False,
        'source_count':len(samples),'synthetic_count':len(extra),'deduplicated_count':len(pool),
        'conflicting_prompts_removed':len(conflicts),'empty_output_count':empty,'one_epoch_shifted_tokens':sum(inputs),'supervised_tokens':sum(outputs),
        'max_shifted_tokens':max(inputs),'p95_shifted_tokens':sorted(inputs)[int(len(inputs)*.95)],
        'sha256':sha(data/'sft-candidate.local.jsonl'),'preflight':'local only; no SDK calls; cost and rights not checked'}
    (data/'preflight.json').write_text(json.dumps(stats,indent=2),encoding='utf-8')
    print(json.dumps(stats,indent=2))
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('data',type=Path)
    p.add_argument('tokenizer_dir',type=Path)
    a=p.parse_args()
    preflight(a.data,a.tokenizer_dir)
