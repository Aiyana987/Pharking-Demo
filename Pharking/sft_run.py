"""Pharking R5. Offline by default. No workbench database, evaluation references, or online fallback."""
import argparse, json, math, os, time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from importlib.metadata import version
from jinja2.sandbox import ImmutableSandboxedEnvironment
from sft_freeze import compact, encode, checked_template, digest, messages, prompt, MODEL, DECODE, sha
from sft_plan import as_datum
from sft_compare import frozen, read, validate, decoding
from sft_resume import resumable,allowed,safe_error,log_event
from filelock import FileLock,Timeout

R5=Path(__file__).resolve().parent/'.local/experiments/R5'
FIXED='c2a122195bb98db8c6aa3731da80596753a1b2c81970fa59662a13d849e7b37f'
COSTS={'pilot':.04,'fit':4.50,'base':.20,'lora':.20,'extend':1.40,'flash':.65}
# Conservative pre-authorized limits for these fixed inputs only. No automated retries.
def write(path,obj,mode='x'):
    with path.open(mode,encoding='utf8',newline='\n') as f:
        f.write(compact(obj)+'\n')
        f.flush()
        os.fsync(f.fileno())
def load(path):return json.loads(path.read_text('utf8'))
def verified_manifest():
    if sha(R5/'manifest.json')!=FIXED:raise ValueError('R5 manifest changed')
    m=load(R5/'manifest.json')
    if m['model']!=MODEL or m['decode']!=DECODE:raise ValueError('Configuration drift')
    return m
def pilot_only(root,m):
    marker=root/'cloud/pilot-only-development.json'
    if not marker.exists():return False
    decision=load(marker)
    log=root/'results/base-dev.local.jsonl'
    if (decision['panel']!=m['splits']['panel']['inputs'] or sha(log)!=decision['dev_log_sha']
        or (decision['kept'],decision['unknown'],decision['unused'])!=(8,8,48)):
        raise ValueError('Unresolved submission: verify development log and panel')
    rows=read(log)
    dev=frozen(root,'dev')
    if (len(rows)!=16 or len(dev)!=64 or any(
            r['case_id']!=q['case_id'] or r['input_sha256']!=q['input_sha256']
            or r['role']!='base' or r['adapter'] is not None or r['model']!=MODEL or r['decode']!=DECODE
            for r,q in zip(rows,dev[:16],strict=True))
        or any('output' not in r or 'error' in r for r in rows[:8])
        or any('output' in r or r.get('error')!='TimeoutError' for r in rows[8:])):
        raise ValueError('Unresolved submission: development request states changed')
    return True
def verify_training(tok,m,template=None,service_tok=None):
    data=read(R5/'training/train.local.jsonl')
    if digest(data)!=m['train_sha256']:raise ValueError('Training material changed')
    n=0
    for r in data:
        text,target=r['text'],r['target']
        p=prompt(text,target)
        if template is not None and template.render(messages=messages(text,target),enable_thinking=False,add_generation_prompt=True)!=p:
            raise ValueError('Chat template mismatch')
        enc=encode(r,tok)
        if service_tok is not None:
            ids=service_tok.encode(p+compact({'events':r['events']})+'<|im_end|>',add_special_tokens=False)
            if list(ids)!=enc['model_input']+[enc['target_tokens'][-1]]:raise ValueError('Provider tokenizer differs')
        n+=len(enc['weights'])
        yield enc
    if n!=m['train_tokens']:raise ValueError('Unexpected size')
def local(tokdir,m,tok):
    import pytrio as t
    template=ImmutableSandboxedEnvironment(trim_blocks=True,lstrip_blocks=True).from_string((tokdir/'chat_template.jinja').read_text('utf8'))
    n=0
    for obj in verify_training(tok,m,template):
        datum=as_datum(obj,t)
        if len(datum.model_input.to_ints())!=len(obj['weights']):raise ValueError('SDK datum changed')
        n+=1
    for split in m['splits']:frozen(R5,split)
    params(t,tok)
    print('LOCAL PASS',version('pytrio'),n,'training examples',m['train_tokens'],'training positions. No cloud requests.')
def params(t,tok):
    return t.SamplingParams(max_tokens=DECODE['max_tokens'],seed=DECODE['seed'],temperature=0,stop=[tok.token_to_id('<|im_end|>')])
def sample(t,client,tok,x):
    ids=tok.encode(x['prompt'],add_special_tokens=False).ids
    future=client.sample(prompt=t.ModelInput.from_ints(ids),num_samples=1,sampling_params=params(t,tok))
    # Waiting on the existing future does not submit a second paid request.
    r=future.result(timeout=360)
    seq=r.sequences[0]
    return dict(output=seq.text,input_tokens=r.input_tokens,output_tokens=r.output_tokens,stop_reason=seq.stop_reason)
def flash(x,client=None):
    import httpx
    # Public DeepSeek endpoint only. Do not read OpenAI-compatible proxy settings.
    body=dict(model='deepseek-flash',messages=messages(x['text'],x['target']),max_tokens=DECODE['max_tokens'],
              temperature=0,thinking={'type':'disabled'},stream=False)
    post=client.post if client is not None else httpx.post
    r=post('https://api.deepseek.com/chat/completions',json=body,
           headers={'Authorization':'Bearer '+os.environ['DEEPSEEK_API_KEY']},timeout=httpx.Timeout(90,connect=18),follow_redirects=False)
    r.raise_for_status()
    obj=r.json()
    if obj['model'].lower() not in ('deepseek-flash','deepseek-v4.1-flash-1214'):raise ValueError('Unexpected model')
    seq=obj['choices'][0]
    return dict(output=seq['message']['content'],input_tokens=obj['usage']['prompt_tokens'],
                output_tokens=obj['usage']['completion_tokens'],stop_reason=seq['finish_reason'],
                actual_model=obj['model'],provider_request=obj['id'],provider_seed=None,
                cache_hit=obj['usage'].get('prompt_cache_hit_tokens'),at=time.time())
def run_group(role,rows,adapter,invoke,out):
    def once(x):
        start=time.perf_counter()
        result=dict(case_id=x['case_id'],input_sha256=x['input_sha256'],role=role,
                    model='deepseek-flash' if role=='flash' else MODEL,adapter=adapter,decode=decoding(role))
        try:result.update(invoke(x))
        except Exception as exc:result.update(error=type(exc).__name__)
        result['elapsed_ms']=round(1000*(time.perf_counter()-start),2)
        return result
    with ThreadPoolExecutor(max_workers=8) as pool:
        for i in range(0,len(rows),8):
            batch=list(pool.map(once,rows[i:i+8]))
            for result in batch:write(out,result,'a')
            print(role,i+len(batch),len(rows),flush=True)
            if any('error' in x for x in batch):raise RuntimeError('Call failed. Reconcile logs before any retry.')
def train(t,svc,tok,m,cloud):
    tc=svc.create_lora_training_client(base_model=MODEL,rank=m['rank'],seed=m['seed'],display_name='Pharking R5 SFT')
    write(cloud/'run.json',dict(run=tc.training_run_cuid,model=tc.model_id))
    data=list(verify_training(tok,m,service_tok=tc.get_tokenizer()))
    if math.ceil(len(data)/m['batch'])!=m['steps']:raise ValueError('Unexpected batch count')
    fit_steps(t,tc,data,m,cloud)
    saved=tc.save_weights_for_sampler(name='pharking-r5-final').result(timeout=600)
    write(cloud/'sampler-receipt.json',dict(path=saved.path,model=saved.model))
    if not saved.path or saved.model!=MODEL:raise ValueError('Verify sampler identity')
    write(cloud/'sampler.json',dict(path=saved.path,model=saved.model))

def fit_steps(t,tc,data,m,cloud):
    # The fixed SFT schedule has no dependency on previous loss values. Queue one
    # following update on the same client, never another model, epoch or optimizer.
    def submit(step,i):
        batch=data[i:i+m['batch']]
        start=time.perf_counter()
        lr=m['learning_rate']*min(step/4,1)*(.1+.9*.5*(1+math.cos(math.pi*max(0,step-4)/(m['steps']-4))))
        write(cloud/'trace.jsonl',dict(step=step,started=time.time(),lr=lr,count=len(batch)),'a')
        fw=tc.forward_backward([as_datum(x,t) for x in batch],loss_fn='cross_entropy',auto_shift=False)
        opt=tc.optim_step(t.AdamParams(learning_rate=lr))
        return step,batch,start,fw,opt
    def collect(pending):
        step,batch,start,fw,opt=pending
        result=fw.result(timeout=600)
        opt.result(timeout=600)
        loss=total=0
        for b,y in zip(batch,result.loss_fn_outputs,strict=True):
            for w,logp in zip(b['weights'],y['logprobs'].tolist(),strict=True):
                if w:loss-=logp;total+=1
        if not total or not math.isfinite(loss):raise ValueError('Non-finite training loss')
        record=dict(step=step,loss=loss/total,seconds=time.perf_counter()-start,
                    positions=sum(len(b['weights']) for b in batch),supervised=total)
        write(cloud/'trace.jsonl',record,'a')
        print(compact(record),flush=True)
    pending=None
    for step,i in enumerate(range(0,len(data),m['batch']),1):
        following=submit(step,i)
        if pending is not None:collect(pending)
        pending=following
    if pending is None:raise ValueError('Empty training input')
    collect(pending)
def guard(stage,limit,cloud,resume=False):
    if not math.isfinite(limit) or not 0<limit<=(1 if stage=='flash' else 10):raise ValueError('Budget required')
    reserved=sum(v for k,v in COSTS.items() if (k=='flash')==(stage=='flash') and (cloud/(k+'.started')).exists())
    if reserved+(0 if resume else COSTS[stage])>limit:raise ValueError('Insufficient request budget')
    if resume:
        if not allowed(stage,cloud):raise ValueError('Cannot resume this stage')
    elif (cloud/(stage+'.started')).exists():raise ValueError('Already attempted. Check previous run before proceeding.')
    pre={'base':['pilot'],'fit':['base'],'lora':['fit'],'extend':['lora']}.get(stage,[])
    for name in pre:
        if not (cloud/(name+'.done')).exists():raise ValueError('Previous stage missing: '+name)
    if stage=='fit' and any((cloud/n).exists() for n in ('run.json','trace.jsonl','sampler-receipt.json','sampler.json','fit.done')):
        raise ValueError('Existing training record. Never recreate a paid job.')
    if stage=='lora':
        sampler=load(cloud/'sampler.json')
        if not sampler.get('path') or sampler.get('model')!=MODEL or sampler!=load(cloud/'sampler-receipt.json'):
            raise ValueError('Saved weights do not match the training receipt')
def execute(args):
    stage=args.stage
    if stage=='lora' and (R5/'alternate/requests.jsonl').exists():
        raise ValueError('Alternate evaluation already started. Native replay disabled.')
    m=verified_manifest()
    tok=checked_template(args.tokenizer)
    if stage=='check':return local(args.tokenizer,m,tok)
    if args.confirm!='R5-'+stage or args.limit is None:raise ValueError('Requires explicit action and expense authorization')
    cloud=R5/'cloud'
    cloud.mkdir(exist_ok=True)
    guard(stage,args.limit,cloud,args.resume)
    short_dev=stage in ('base','lora') and pilot_only(R5,m)
    if stage=='flash':
        if not os.getenv('DEEPSEEK_API_KEY'):raise ValueError('Official account login missing')
    else:
        import pytrio as trio
        from pytrio.config.config import auth_state,configuration,DEFAULT_BASE_URL,normalize_base_url
        if not auth_state.api_key.strip():raise ValueError('PyTRIO login required')
        if normalize_base_url(configuration.base_url)!=normalize_base_url(DEFAULT_BASE_URL):raise ValueError('Check endpoint')
        svc=trio.ServiceClient(display_name='Pharking R5 '+stage)
        available=svc.get_server_capabilities().supported_models
        if not any(x.model_name==MODEL and x.training.available and x.sampling.available and x.max_context_length in (64000,65536) for x in available):
            raise ValueError('Verify 64k model and availability')
    if args.resume:log_event(cloud/'resume.jsonl',stage=stage,event='resume')
    else:write(cloud/(stage+'.started'),dict(stage=stage,at=time.time(),limit=args.limit,reserve=COSTS[stage]))
    if stage=='fit':train(trio,svc,tok,m,cloud)
    else:
        dev=frozen(R5,'dev')
        panel=frozen(R5,'panel')
        for role in (['base','lora'] if stage=='extend' else ['base' if stage=='pilot' else stage]):
            adapter=load(cloud/'sampler.json')['path'] if role=='lora' else None
            if role=='flash':
                import httpx
                with httpx.Client(limits=httpx.Limits(max_connections=3,max_keepalive_connections=3,keepalive_expiry=60)) as conn:
                    resumable(role,panel,None,lambda x:flash(x,conn),R5/'results/flash-panel.local.jsonl')
                continue
            else:
                client=svc.create_sampling_client(base_model=MODEL,model_path=adapter)
                if stage=='lora' and args.resume:
                    # Record the official run identifier locally, without printing it.
                    write(cloud/'sampling-runs.jsonl',dict(at=time.time(),stage=stage,run=client.sampling_run_cuid),'a')
                    try:
                        info=svc.create_rest_client().get_sampler(client.sampling_run_cuid).result(timeout=20)
                    except Exception as exc:
                        log_event(cloud/'sampler-check.jsonl',status='unverified',error_type=type(exc).__name__)
                    else:
                        match=info.base_model==MODEL and info.model_path==adapter
                        log_event(cloud/'sampler-check.jsonl',status='matched' if match else 'mismatch')
                        if not match:raise ValueError('Unexpected remote sampler')
                st=client.get_tokenizer()
                for x in dev+panel+([*frozen(R5,'test')] if stage=='extend' else []):
                    if list(st.encode(x['prompt'],add_special_tokens=False))!=tok.encode(x['prompt'],add_special_tokens=False).ids:raise ValueError('Tokenizer differs')
                def invoke(x):return sample(trio,client,tok,x)
            out=R5/'results'
            if stage=='pilot':
                log=out/'base-dev.local.jsonl'
                resumable(role,dev[:8],adapter,invoke,log,all_rows=dev)
                valid=0
                for r,q in zip(read(log),dev[:8],strict=True):
                    try:validate(r,q);valid+=1
                    except (TypeError,ValueError):pass
                if valid<6:raise RuntimeError('Review base prompt validity before continuing')
            elif stage=='extend':
                rows=read(out/f'{role}-panel.local.jsonl')
                seen={x['case_id'] for x in rows}
                remaining=[q for q in frozen(R5,'test') if q['case_id'] not in seen]
                dest=out/f'{role}-test.local.jsonl'
                for x in rows:
                    if x['case_id'].startswith('test-'):write(dest,x,'a')
                run_group(role,remaining,adapter,invoke,dest)
            else:
                if not short_dev:
                    resumable(role,dev,adapter,invoke,out/f'{role}-dev.local.jsonl')
                elif role=='lora' and not args.resume:
                    resumable(role,dev[:8],adapter,invoke,out/f'{role}-dev.local.jsonl',workers=4)
                elif role=='lora':
                    # Optional development probes have no role in the score. Never
                    # repeat them after an interruption, including uncertain calls.
                    log_event(cloud/'resume.jsonl',stage=stage,event='panel_only_no_dev_replay')
                held=resumable(role,panel,adapter,invoke,out/f'{role}-panel.local.jsonl',workers=6,
                               retain_timeouts=bool(args.resume and role=='lora'))
                if held:log_event(cloud/'resume.jsonl',stage=stage,event='scored_as_failures_not_replayed',count=held)
    write(cloud/(stage+'.done'),dict(at=time.time()))
    if stage in ('base','lora','flash','extend'):
        from sft_report import summary
        try:summary(R5)
        except Exception as exc:
            # The paid work has finished even if the local report could not be refreshed.
            write(cloud/'report-errors.jsonl',dict(stage=stage,error=type(exc).__name__),'a')
        if stage!='extend':
            from intake_batch import export
            try:export(R5,stage)
            except Exception as exc:
                write(cloud/'report-errors.jsonl',dict(stage=stage,task='intake',error=type(exc).__name__),'a')
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('tokenizer',type=Path)
    p.add_argument('--stage',choices=['check',*COSTS],default='check')
    p.add_argument('--confirm')
    p.add_argument('--limit',type=float)
    p.add_argument('--resume',action='store_true')
    options=p.parse_args()
    if options.stage=='check':execute(options)
    else:
        cloud=R5/'cloud'
        cloud.mkdir(exist_ok=True)
        try:
            with FileLock(str(cloud/('flash.lock' if options.stage=='flash' else 'trio.lock')),timeout=0):
                execute(options)
        except Exception as exc:
            code='busy' if isinstance(exc,Timeout) else safe_error(exc)
            log_event(cloud/'errors.jsonl',stage=options.stage,error=code,error_type=type(exc).__name__)
            print('SAFE_ERROR '+code,flush=True)
            raise SystemExit(1)
