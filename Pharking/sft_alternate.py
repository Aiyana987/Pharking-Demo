"""Evaluate a saved R5 sampler via the official completions route, separate from SDK scores."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import time

from filelock import FileLock
from sft_compare import read, frozen
from sft_freeze import DECODE, MODEL
from sft_resume import safe_error
from sft_run import R5, guard, load, write, verified_manifest

ALT=R5/'alternate'
Q35='Qwen/Qwen4-35B-A3B'
URL='https://pytrio.com/api/openai/v1/completions'

def remaining(qs,previous):
    approved={q['case_id'] for q in qs}
    sent={r['case_id'] for r in previous if r['event']=='send'}
    if not sent.issubset(approved):raise ValueError('Unknown input')
    return [q for q in qs if q['case_id'] not in sent]

def select():
    verified_manifest()
    guard('lora',10,R5/'cloud',True)
    qs=frozen(R5,'panel')
    base=read(R5/'results/base-panel.local.jsonl')
    if [(q['case_id'],q['input_sha256']) for q in qs]!=[(r['case_id'],r['input_sha256']) for r in base]:
        raise ValueError('Wrong panel')
    rows=remaining(qs,read(R5/'results/lora-panel.local.attempts'))
    adapter=load(R5/'cloud/sampler.json')['path']
    # Snapshot the selection before any network call. No references or generated text.
    stamp=dict(model=MODEL,sampler_hash=hashlib.sha256(adapter.encode()).hexdigest(),
               inputs={x['case_id']:x['input_sha256'] for x in rows},route='pytrio_completions')
    marker=ALT/'selection.json'
    if not marker.exists():write(marker,stamp)
    if load(marker)!=stamp:raise ValueError('Mixing another run')
    return rows,adapter

def credentials():
    from pytrio.config.config import auth_state,configuration,normalize_base_url,DEFAULT_BASE_URL
    if normalize_base_url(configuration.base_url)!=normalize_base_url(DEFAULT_BASE_URL):
        raise RuntimeError('Wrong endpoint')
    if not auth_state.api_key.strip():raise ValueError('Official login required')
    return auth_state.api_key.strip()

def response(client,key,adapter,q):
    r=client.post(URL,headers={'Authorization':'Bearer '+key},
                  json=dict(model=adapter,prompt=q['prompt'],temperature=0,seed=DECODE['seed'],
                            max_tokens=DECODE['max_tokens'],stop=['<|im_end|>'],stream=False))
    r.raise_for_status()
    obj=r.json()
    c=obj['choices'][0]
    if not isinstance(c['text'],str):raise ValueError('No answer')
    usage=obj.get('usage') or {}
    return dict(output=c['text'],finish=c.get('finish_reason'),echoed_weight=obj.get('model')==adapter,
                input_tokens=usage.get('prompt_tokens'),output_tokens=usage.get('completion_tokens'))

def online(rows,adapter):
    import httpx
    key=credentials()
    log=ALT/'requests.jsonl'
    result=ALT/'responses.local.jsonl'
    # Never replay a submitted request, even if its completion status is unknown.
    todo=remaining(rows,read(log) if log.exists() else [])
    if not todo:return
    if len(rows)>152:raise ValueError('Panel limit')
    print('UNSENT',len(todo),flush=True)
    def ask(q):
        start=time.monotonic()
        row=dict(case_id=q['case_id'],input_sha256=q['input_sha256'])
        try:row.update(response(client,key,adapter,q))
        except Exception as exc:row['error']=safe_error(exc)
        row['elapsed_ms']=round((time.monotonic()-start)*1000)
        return row
    with httpx.Client(timeout=httpx.Timeout(80,connect=15),follow_redirects=False) as client,ThreadPoolExecutor(max_workers=3) as pool:
        batches=[todo[:1]]+[todo[i:i+3] for i in range(1,len(todo),3)]
        n=0
        for batch in batches:
            pending=[]
            for q in batch:
                write(log,dict(event='send',case_id=q['case_id'],at=time.time()),'a')
                pending.append(pool.submit(ask,q))
            failed=False
            for f in as_completed(pending):
                row=f.result()
                write(result,row,'a')
                if 'error' in row:
                    print('UNAVAILABLE',row['error'],flush=True)
                    failed=True
                else:n+=1
            print('RECEIVED',n,len(todo),flush=True)
            if failed:return False
    return True

def backup(adapter):
    import pytrio
    import tarfile
    import shutil
    credentials()
    run=load(R5/'cloud/run.json')['run']
    with pytrio.RestClient() as api:
        cps=api.list_checkpoints(run).result(timeout=35).checkpoints
        cp,=[c for c in cps if c.path==adapter and c.training_run_id in (None,run) and c.base_model in (None,MODEL)]
        if cp.size_bytes and cp.size_bytes>1500*1024**2:raise ValueError('Unexpected size')
        archive=ALT/'adapter.tar'
        if not archive.exists():api.download_checkpoint(cp.checkpoint_id,archive,resume=True).result(timeout=300)
    dest=ALT/'adapter'
    dest.mkdir(exist_ok=True)
    with tarfile.open(archive,'r:*') as tf:
        for name in ('adapter_config.json','adapter_model.safetensors'):
            entry,=[e for e in tf.getmembers() if e.isfile() and Path(e.name).name==name]
            if not 0<entry.size<=1500*1024**2:raise ValueError('Invalid member')
            tmp=dest/(name+'.part')
            with tf.extractfile(entry) as source,tmp.open('wb') as target:shutil.copyfileobj(source,target)
            tmp.replace(dest/name)
    conf=load(dest/'adapter_config.json')
    if conf.get('r')!=16 or conf.get('peft_type')!='LORA':raise ValueError('Wrong adapter')
    write(ALT/'backup.done',dict(model=MODEL,rank=conf['r'],size=(dest/'adapter_model.safetensors').stat().st_size),'w')
    print('BACKUP READY',flush=True)

def capabilities():
    import pytrio
    credentials()
    models=pytrio.ServiceClient(display_name='Pharking availability check').get_server_capabilities().supported_models
    info=[dict(model=x.model_name,train=x.training.available,sample=x.sampling.available,context=x.max_context_length)
          for x in models if x.model_name in (MODEL,Q35)]
    write(ALT/'availability.json',info,'w')
    print('AVAILABILITY',info,flush=True)

def main(action):
    ALT.mkdir(exist_ok=True)
    with FileLock(str(R5/'cloud/trio.lock'),timeout=0):
        rows,adapter=select()
        if action=='check':print('Offline selection',len(rows));return
        if action=='available':return capabilities()
        if action=='backup':return backup(adapter)
        ok=online(rows,adapter)
        if ok is False:
            print('Stopping cloud evaluation. Backing up the existing adapter.',flush=True)
            backup(adapter)
            raise SystemExit(2)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('mode',choices=['check','available','backup','online'],default='check',nargs='?')
    p.add_argument('--temporary',action='store_true')
    a=p.parse_args()
    if a.temporary:
        import getpass,os,sys
        if not sys.stdin.isatty():raise SystemExit('Interactive input required')
        os.environ['PYTRIO_API_KEY']=getpass.getpass('Pharking PyTRIO temporary input: ').strip()
    try:main(a.mode)
    except Exception as exc:
        print('STOP',safe_error(exc),flush=True)
        raise SystemExit(1)
