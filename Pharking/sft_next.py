"""R6 local-only budgeting and tokenizer validation. No network or scored answers."""
from pathlib import Path
import json
import sys
from importlib.metadata import version
from tokenizers import Tokenizer
from sft_run import R5, verified_manifest, as_datum
from sft_compare import read, frozen
from sft_freeze import messages, compact, digest, sha, DECODE

R6=R5.parent/'R6'
MODEL='Qwen/Qwen4-35B-A3B'
FILES={'chat_template.jinja':'fa5c7fb06ab489f810663114f507c0473460162d89721c3b6b85081a1b65da4f',
       'tokenizer.json':'acfb8b5f1aefe5b6705cb33f4bd82e0525efcd6c26658f26a15397696983262e'}

def encode(tok,template,q,training=False):
    msgs=messages(q['text'],q['target'])
    options=dict(enable_thinking=False,reasoning_effort='off',tools=[])
    prefix=template.render(messages=msgs,add_generation_prompt=True,**options)
    if not prefix.endswith('<think></think>'):raise ValueError('Unexpected reasoning mode')
    ids=tok.encode(prefix,add_special_tokens=False).ids
    if len(ids)+DECODE['max_tokens']>64000:raise ValueError('Oversize prompt')
    if not training:
        return dict(case_id=q['case_id'],source_hash=q['input_sha256'],prompt=prefix,
                    token_count=len(ids),token_digest=digest(ids),decode=DECODE)
    answer=compact({'events':q['events']})
    rendered=template.render(messages=msgs+[dict(role='assistant',content=answer)],add_generation_prompt=False,**options)
    if rendered!=prefix+answer+'<|im_end|>\n':raise ValueError('Mismatched chat boundaries')
    full=tok.encode(rendered[:-1],add_special_tokens=False).ids
    if (full[:len(ids)]!=ids or full[-1]!=tok.token_to_id('<|im_end|>') or len(full)>64000
        or tok.decode(full[len(ids):],skip_special_tokens=False)!=answer+'<|im_end|>'):
        raise ValueError('Invalid target')
    return dict(model_input=full[:-1],target_tokens=full[1:],
                weights=[0.]*(len(ids)-1)+[1.]*(len(full)-len(ids)))

def prepare():
    from transformers.utils.chat_template_utils import _compile_jinja_template
    sdk=Path(__file__).resolve().parent/'.local/trio35-sdk'
    if sdk.is_dir():sys.path.insert(0,str(sdk))
    import pytrio
    if version('pytrio')!='0.2.13':raise ValueError('Use the separate PyTRIO 0.2.13 install')
    m=verified_manifest()
    rows=read(R5/'training/train.local.jsonl')
    if digest(rows)!=m['train_sha256']:raise ValueError('Training set changed')
    folder=R6/'tokenizer/tokenizer-compat'
    if any(sha(folder/f)!=h for f,h in FILES.items()):raise ValueError('Check Qwen4 tokenizer files')
    tok=Tokenizer.from_file(str(folder/'tokenizer.json'))
    template=_compile_jinja_template((folder/'chat_template.jinja').read_text('utf8'))
    n=masked=maximum=0
    for i,q in enumerate(rows):
        obj=encode(tok,template,q,True)
        if not i:as_datum(obj,pytrio)
        n+=len(obj['weights'])
        maximum=max(maximum,len(obj['weights']))
        masked+=int(sum(obj['weights']))
    splits={}
    count=inputs=0
    for name,batch in [('pilot',frozen(R5,'dev')[:8]),('panel',frozen(R5,'panel'))]:
        items=[encode(tok,template,q) for q in batch]
        splits[name]=dict(size=len(items),sha256=digest(items))
        count+=len(items)
        inputs+=sum(x['token_count'] for x in items)
        (R6/(name+'.local.jsonl')).write_text(''.join(compact(x)+'\n' for x in items),encoding='utf8')
    train=n*6.44/1e6
    paired=2*(inputs*.8+count*DECODE['max_tokens']*6.44)/1e6
    plan=dict(model=MODEL,sdk=version('pytrio'),state='offline_only',template='tokenizer-compat',
              source=m['train_sha256'],n=len(rows),train_positions=n,answer_positions=masked,
              max_length=maximum,splits=splits,input_tokens_per_model=inputs,
              train_CNY=round(train,5),paired_ceiling_CNY=round(paired,5),
              estimate_with_margin_CNY=round((train+paired)*1.2,4),
              pending=['service_token_parity','label_review','budget','pilot','baseline',
                       'train_once','paired_evaluation','negation_regression','human_release'])
    (R6/'preflight.json').write_text(json.dumps(plan,indent=2)+'\n',encoding='utf8')
    print(json.dumps(plan))

if __name__=='__main__':prepare()
