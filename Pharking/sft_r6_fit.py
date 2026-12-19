"""Single-run Qwen4 training. Never resume a paid optimiser by restarting this script."""
from collections import Counter
import math
import time
from tokenizers import Tokenizer
from sft_r6 import (CLOUD,NAME,MANIFEST,MODEL,R5,R6,FILES,encode,connection,
                    sent_before,read,sha,load,write,verified_manifest,digest)
from sft_run import fit_steps,as_datum

def data_for_training(p,items):
    from transformers.utils.chat_template_utils import _compile_jinja_template
    folder=R6/'tokenizer/tokenizer-compat'
    if any(sha(folder/f)!=h for f,h in FILES.items()):
        raise ValueError('Tokenizer drift')
    tok=Tokenizer.from_file(str(folder/'tokenizer.json'))
    template=_compile_jinja_template((folder/'chat_template.jinja').read_text('utf8'))
    if tok.token_to_id('<|im_end|>')!=248046:raise ValueError('End token changed')
    for q in items:
        if encode(tok,template,dict(q,input_sha256=q['source_hash']))['token_digest']!=q['token_digest']:
            raise ValueError('Prompt drift')
    training=read(R5/'training/train.local.jsonl')
    if len(training)!=p['n'] or digest(training)!=p['source']:
        raise ValueError('Wrong input')
    status=Counter()
    data=[]
    for row in training:
        for event in row['events']:
            status[event['status']]+=1
            if any(not v or v not in row['text'] for k in ('drug','effect','indication') for v in event[k]):
                raise ValueError('Unquoted training field')
            if row['target']!='*' and row['target'] not in event['drug']:
                raise ValueError('Target mismatch')
        data.append(encode(tok,template,row,True))
    if (status!=dict(reported=4319,speculated=604,negated=99,both=6)
        or sum(len(x['weights']) for x in data)!=p['train_positions']
        or sum(sum(x['weights']) for x in data)!=p['answer_positions']
        or max(len(x['weights']) for x in data)!=p['max_length']):
        raise ValueError('Unexpected training statistics')
    return data

def guard_new(cloud):
    if any((cloud/n).exists() for n in ('fit.started','run.json','trace.jsonl','sampler-receipt.json','fit.done')):
        raise ValueError('Training previously attempted. Inspect existing job only.')

def check_base(items):
    sent,rows=sent_before(items,'base',MODEL)
    lengths={x['case_id']:x['token_count'] for x in items}
    if (len(sent)!=len(items) or len(rows)!=len(items) or any(
            'error' in r or not isinstance(r.get('output'),str) or r.get('input_tokens')!=lengths[r['case_id']]
            or r.get('echoed_model') is not True for r in rows)):
        raise ValueError('Check baseline coverage, model and prompt lengths')

def sampler():
    folder=CLOUD/'verified' if (CLOUD/'verified/fit.started').exists() else CLOUD
    done=load(folder/'fit.done')
    saved=load(folder/'sampler-receipt.json')
    run=load(folder/'run.json')
    if (done['manifest']!=MANIFEST or run['model']!=MODEL or saved['model']!=MODEL
        or done['receipt_sha']!=sha(folder/'sampler-receipt.json')
        or saved['path']!='trio://'+run['run']+'/sampler_weights/pharking-r6-final'):
        raise ValueError('Sampler receipt mismatch')
    return saved['path']

def expired_before_init(cloud):
    if any((cloud/n).exists() for n in ('run.json','trace.jsonl','sampler-receipt.json','fit.done','recover.started')):
        raise ValueError('Cannot prove that training did not start')
    old=load(cloud/'fit.started')
    if old['manifest']!=MANIFEST or old['model']!=MODEL:
        raise ValueError('Unrelated attempt')
    jobs=[r for snap in read(cloud/'remote.jsonl') for r in snap['jobs']]
    if len({r['run'] for r in jobs})!=1 or jobs[-1]['status']!='EXPIRED':
        raise ValueError('Previous run is not expired')
    return jobs[-1]['run']

def verify_expired(t,old_id,existing):
    if len(existing)!=1 or existing[0].training_run_id!=old_id:
        raise ValueError('Unexpected additional job')
    with t.RestClient() as api:
        job=api.get_training_run(old_id).result(timeout=45)
        saves=api.list_checkpoints(old_id).result(timeout=45).checkpoints
    if job.status!='EXPIRED' or job.base_model!=MODEL or job.lora_rank!=16 or saves:
        raise ValueError('Inspect prior job')

def train_once(p,items,recover=False):
    if recover:old_id=expired_before_init(CLOUD)
    else:guard_new(CLOUD)
    check_base(items)
    m=verified_manifest()
    if (m['batch'],m['rank'],m['steps'],m['seed'],m['learning_rate'],m['epochs'])!=(64,16,82,712,.0001,1):
        raise ValueError('Changed settings')
    data=data_for_training(p,items)
    t,svc,cap,existing=connection()
    if recover:
        verify_expired(t,old_id,existing)
        print('RECOVERY previous job expired before initialisation, no checkpoints',flush=True)
    elif existing:raise ValueError('Verify existing 35B jobs first')
    limit=cap.training
    if (math.ceil(len(data)/m['batch'])!=m['steps'] or (limit.max_batch_size and limit.max_batch_size<m['batch'])
        or (limit.max_tokens_per_request and limit.max_tokens_per_request<m['batch']*p['max_length'])
        or (limit.max_seq_len and limit.max_seq_len<p['max_length'])):raise ValueError('Service limits')
    as_datum(data[0],t)
    if recover:expired_before_init(CLOUD)
    else:guard_new(CLOUD)
    write(CLOUD/('recover.started' if recover else 'fit.started'),dict(manifest=MANIFEST,model=MODEL,at=time.time(),estimated_CNY=p['train_CNY'],
                                  previous_expired=old_id if recover else None,
                                  config={k:m[k] for k in ('rank','seed','batch','steps','epochs','learning_rate')}))
    tc=svc.create_lora_training_client(base_model=MODEL,rank=m['rank'],seed=m['seed'],display_name=NAME+(' recovery' if recover else ''))
    write(CLOUD/'run.json',dict(run=tc.training_run_cuid,model=tc.model_id,at=time.time()))
    if tc.model_id!=MODEL:raise ValueError('Verify actual model')
    print('TRAINING REGISTERED',tc.training_run_cuid,flush=True)
    fit_steps(t,tc,data,m,CLOUD)
    saved=tc.save_weights_for_sampler(name='pharking-r6-final').result(timeout=900)
    write(CLOUD/'sampler-receipt.json',dict(path=saved.path,model=saved.model))
    completed=[x for x in read(CLOUD/'trace.jsonl') if 'loss' in x]
    if (saved.path!='trio://'+tc.training_run_cuid+'/sampler_weights/pharking-r6-final' or saved.model!=MODEL
        or [x['step'] for x in completed]!=list(range(1,83)) or sum(x['positions'] for x in completed)!=p['train_positions']
        or sum(x['supervised'] for x in completed)!=p['answer_positions']):
        raise ValueError('Inspect training receipt')
    write(CLOUD/'fit.done',dict(manifest=MANIFEST,at=time.time(),receipt_sha=sha(CLOUD/'sampler-receipt.json')))
    print('SAVED',len(completed),flush=True)
