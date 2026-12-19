"""R6 paid stages, one frozen panel. Training and inference never read reference answers."""
import argparse
import getpass
import logging
import os
from pathlib import Path
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from importlib.metadata import version

from filelock import FileLock
import httpx
from sft_alternate import URL, credentials
from sft_compare import read, validate, frozen
from sft_freeze import DECODE, digest, sha
from sft_next import R5, R6, MODEL, FILES, encode
from sft_run import load, verified_manifest, write
from sft_resume import safe_error

CLOUD = R6/'cloud'
MANIFEST = '13aeb58f5c94d7cfc90145997d8f5c614a8688ef8f451077016c811601a584c9'
NAME = 'Pharking R6 Qwen4 35B'
ROUTE = 'pytrio_completions'

def plan():
    if sha(R6/'preflight.json') != MANIFEST:
        raise ValueError('R6 plan changed')
    p = load(R6/'preflight.json')
    if p['model'] != MODEL or p['source'] != verified_manifest()['train_sha256'] or p['estimate_with_margin_CNY']>8.56:
        raise ValueError('Plan mismatch')
    return p

def inputs(p):
    result = []
    for name in ('pilot','panel'):
        items=read(R6/(name+'.local.jsonl'))
        if digest(items)!=p['splits'][name]['sha256']:
            raise ValueError('Panel changed')
        qs=frozen(R5,'dev')[:8] if name=='pilot' else frozen(R5,'panel')
        for item,q in zip(items,qs,strict=True):
            if (q['case_id'],q['input_sha256'])!=(item['case_id'],item['source_hash']) or item['decode']!=DECODE:
                raise ValueError('Input drift')
            result.append({**item,'split':name,'text':q['text'],'target':q['target']})
    if len({x['case_id'] for x in result})!=160:
        raise ValueError('Duplicate case')
    return result

def official_sdk():
    sys.path.insert(0,str(Path(__file__).resolve().parent/'.local/trio35-sdk'))
    import pytrio as trio
    from pytrio.config.config import DEFAULT_BASE_URL
    if version('pytrio')!='0.2.13' or DEFAULT_BASE_URL.rstrip('/')!='https://pytrio.com':
        raise ValueError('Invalid service environment')
    credentials()
    return trio

def remote_status():
    trio=official_sdk()
    folder=CLOUD/'verified' if (CLOUD/'verified/fit.started').exists() else CLOUD
    run=load(folder/'run.json')['run'] if (folder/'run.json').exists() else None
    if not run and not (CLOUD/'recover.started').exists() and (CLOUD/'remote.jsonl').exists():
        known={j['run'] for snap in read(CLOUD/'remote.jsonl') for j in snap['jobs']}
        if len(known)==1:run=next(iter(known))
    with trio.RestClient() as api:
        runs=([api.get_training_run(run).result(timeout=40)] if run else
              api.list_training_runs(limit=20).result(timeout=40).training_runs)
    info=[dict(run=r.training_run_id,status=r.status,rank=r.lora_rank,
               updated=r.last_request_time.isoformat(),corrupted=r.corrupted)
          for r in runs if r.base_model==MODEL]
    print('REMOTE', info,flush=True)
    write(CLOUD/'remote.jsonl',dict(at=time.time(),jobs=info),'a')

def connection():
    trio=official_sdk()
    observe_initialization()
    svc=trio.ServiceClient(display_name=NAME)
    models=svc.get_server_capabilities().supported_models
    found=[m for m in models if m.model_name==MODEL]
    if len(found)!=1 or not (found[0].sampling.available and found[0].training.available):
        raise RuntimeError('model unavailable')
    cap=found[0]
    with trio.RestClient() as client:
        page=client.list_training_runs(limit=20).result(timeout=45)
        existing=[r for r in page.training_runs if r.base_model==MODEL]
    status=dict(model=MODEL,training=cap.training.model_dump(),sampling=cap.sampling.model_dump(),
                context=cap.max_context_length,recent_same_model=len(existing))
    print('SERVICE',status,flush=True)
    write(CLOUD/'service.jsonl',dict(status,at=time.time()),'a')
    return trio,svc,cap,existing

def observe_initialization():
    """Write only operation names. Never persist HTTP data, credentials, or SDK messages."""
    class Progress(logging.Handler):
        def emit(self,record):
            if (CLOUD/'run.json').exists():return
            for prefix,stage in [('Created training run','registered'),
                                 ('Sending Actor event submit','init_send'),
                                 ('Received Actor event submit','init_ack'),
                                 ('Actor heartbeat failed','heartbeat_error'),
                                 ('Server is at capacity','capacity'),
                                 ('HTTP Request:','http_response')]:
                if str(record.msg).startswith(prefix):
                    entry=dict(stage=stage,at=time.time())
                    if stage=='http_response' and isinstance(record.args,tuple):
                        entry['code']=next((n for n in record.args if type(n) is int and 100<=n<=599),None)
                    if stage=='registered' and record.args and str(record.args[0]).startswith('run_'):
                        entry['run']=record.args[0]
                    write(CLOUD/'initialization.jsonl',entry,'a')
                    break
    tracking=Progress()
    for name in ('pytrio.client.service','pytrio.transport.actor.event.submit','pytrio.runtime.service',
                 'pytrio.transport.control.actor_capacity','httpx'):
        logger=logging.getLogger(name)
        logger.handlers=[tracking]
        logger.propagate=False
        logger.setLevel(logging.DEBUG if name.startswith('pytrio') else logging.INFO)
    logging.disable(logging.NOTSET)

def ask(client,key,model,q,role):
    request=dict(model=model,prompt=q['prompt'],temperature=0,seed=42,max_tokens=192,
                 stop=['<|im_end|>'],stream=False)
    start=time.monotonic()
    row=dict(case_id=q['case_id'],input_sha256=q['source_hash'],prompt_digest=q['token_digest'],
             role=role,model=MODEL,adapter=None if role=='base' else model,decode=DECODE,route=ROUTE)
    try:
        r=client.post(URL,headers={'Authorization':'Bearer '+key},json=request)
        r.raise_for_status()
        obj=r.json()
        c,=obj['choices']
        if not isinstance(c['text'],str):raise ValueError('Invalid output')
        row.update(output=c['text'],input_tokens=obj['usage']['prompt_tokens'],
                   output_tokens=obj['usage']['completion_tokens'],stop_reason=c.get('finish_reason'),
                   echoed_model=obj.get('model')==model)
        if row['input_tokens']!=q['token_count']:row['error']='token_count'
        try:
            validate(row,q)
            row['valid']=True
        except (ValueError,TypeError,RecursionError):
            row['valid']=False
    except Exception as exc:row['error']=safe_error(exc)
    row['elapsed_ms']=round(1000*(time.monotonic()-start))
    return row

def sent_before(items,role,model):
    requests=CLOUD/(role+'.sent.jsonl')
    path=CLOUD/(role+'.responses.local.jsonl')
    log=read(requests) if requests.exists() else []
    rows=read(path) if path.exists() else []
    by={x['case_id']:x for x in items}
    sent={r['case_id'] for r in log}
    if (len(sent)!=len(log) or not sent<=by.keys() or len({r['case_id'] for r in rows})!=len(rows)
        or any(r['case_id'] not in sent or r['input_sha256']!=by[r['case_id']]['source_hash']
               or r['prompt_digest']!=by[r['case_id']]['token_digest'] or r['role']!=role
               or r['model']!=MODEL or r['decode']!=DECODE or r['route']!=ROUTE
               or r['adapter']!=(None if role=='base' else model) for r in rows)):
        raise ValueError('Mismatched requests')
    return sent,rows

def infer(items,role,model):
    sent,rows=sent_before(items,role,model)
    todo=[x for x in items if x['case_id'] not in sent]
    if not todo:return rows
    key=credentials()
    with httpx.Client(timeout=httpx.Timeout(135,connect=15),follow_redirects=False) as client, ThreadPoolExecutor(max_workers=4) as pool:
        for split in ('pilot','panel'):
            jobs=[x for x in todo if x['split']==split]
            if not jobs:continue
            batches=[jobs[:1]]+[jobs[i:i+4] for i in range(1,len(jobs),4)]
            for batch in batches:
                pending=[]
                for q in batch:
                    write(CLOUD/(role+'.sent.jsonl'),dict(case_id=q['case_id'],at=time.time(),digest=q['token_digest']),'a')
                    pending.append(pool.submit(ask,client,key,model,q,role))
                errors=[]
                for f in as_completed(pending):
                    r=f.result()
                    write(CLOUD/(role+'.responses.local.jsonl'),r,'a')
                    rows.append(r)
                    if r.get('error'):errors.append(r['error'])
                print(role,split,len(rows),'/ 160', 'errors',errors,flush=True)
                if errors:raise RuntimeError('Stop after inference error')
            if split=='pilot':
                pilot={x['case_id'] for x in items[:8]}
                print('PILOT',sum(r.get('valid',False) for r in rows if r['case_id'] in pilot),
                      'valid, matching lengths',sum('output' in r and 'error' not in r for r in rows if r['case_id'] in pilot),flush=True)
    return rows

def main(action):
    p=plan()
    items=inputs(p)
    if action=='check':
        print('FROZEN',len(items),p['train_positions'])
        return
    if action=='base':
        if (CLOUD/'fit.started').exists():raise ValueError('Prior training attempt')
        connection()
        infer(items,'base',MODEL)
    elif action in ('fit','recover'):
        from sft_r6_fit import train_once
        train_once(p,items,recover=action=='recover')
    elif action=='lora':
        from sft_r6_fit import sampler
        infer(items,'lora',sampler())

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['check','base','fit','lora','status','recover'])
    parser.add_argument('--confirm',default='')
    parser.add_argument('--temporary',action='store_true')
    args=parser.parse_args()
    if args.action not in ('check','status') and args.confirm!='R6-'+args.action:
        raise SystemExit('Explicit paid stage required')
    if args.temporary:
        if not sys.stdin.isatty():raise SystemExit('Interactive input required')
        os.environ['PYTRIO_API_KEY']=getpass.getpass('Pharking PyTRIO temporary input: ').strip()
    CLOUD.mkdir(parents=True,exist_ok=True)
    logging.disable(logging.WARNING)
    try:
        if args.action=='check':
            main('check')
        elif args.action=='status':
            remote_status()
        else:
            with FileLock(str(CLOUD/'r6.lock'),timeout=0):main(args.action)
    except Exception as exc:
        import traceback
        location=[f'{Path(f.filename).name}:{f.lineno}' for f in traceback.extract_tb(exc.__traceback__)]
        record=dict(stage=args.action,at=time.time(),error=safe_error(exc),location=location[-6:])
        write(CLOUD/'errors.jsonl',record,'a')
        print('STOP',record,flush=True)
        raise SystemExit(1)
