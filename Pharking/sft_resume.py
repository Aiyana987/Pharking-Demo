"""R5 resumable inference only. Never restart a training run or resend an ambiguous request."""
import json,math,os,time
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor,as_completed
from sft_compare import read,decoding
from sft_freeze import compact,MODEL

RECONNECT={'ConnectError','ConnectTimeout','PoolTimeout'}
INFERENCE={'pilot','base','lora','flash'}
def allowed(stage,cloud):
    if stage not in INFERENCE or (cloud/(stage+'.done')).exists():return False
    if not (cloud/(stage+'.started')).exists():return False
    if stage in ('pilot','base') and any((cloud/n).exists() for n in ['fit.started','run.json','trace.jsonl','sampler.json']):return False
    if stage=='pilot' and (cloud/'base.started').exists():return False
    if stage=='lora' and not (cloud/'fit.done').exists():return False
    return True

def safe_error(exc):
    status=getattr(getattr(exc,'response',None),'status_code',None) or getattr(exc,'status_code',None)
    kind=type(exc).__name__
    if isinstance(status,int):return 'HTTP_'+str(status)
    message=str(exc).casefold()
    for key,words in [('balance',('insufficient balance','insufficient_balance','余额不足','insufficient funds','funds are insufficient')),
                      ('auth',('unauthorized','invalid api key','authentication failed','login required')),
                      ('tokenizer',('tokenizer differs','tokenizer mismatch','chat template mismatch')),
                      ('model_access',('verify 64k','model unavailable')),
                      ('pilot_format',('review base prompt',)),
                      ('uncertain',('unresolved submission','ambiguous completion')),
                      ('busy',('already running',))]:
        if any(v in message for v in words):return key
    return kind if kind.isidentifier() else 'UnknownError'

def log_event(log,**fields):
    with log.open('a',encoding='utf8',newline='\n') as f:
        f.write(compact(dict(at=time.time(),**fields))+'\n')
        f.flush()
        os.fsync(f.fileno())

def publish(out,expected,saved):
    tmp=out.with_name(out.name+'.'+str(os.getpid())+'.tmp')
    with tmp.open('w',encoding='utf8',newline='\n') as f:
        for x in expected:
            if x['case_id'] in saved:f.write(compact(saved[x['case_id']])+'\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp,out)

def resumable(role,rows,adapter,invoke,out,*,all_rows=None,workers=None,backoff=time.sleep,retain_timeouts=False):
    if retain_timeouts and (role!='lora' or not adapter or out.name!='lora-panel.local.jsonl'):
        raise ValueError('Only the saved adapter panel can retain failed rows')
    expected=all_rows or rows
    inputs={x['case_id']:x for x in expected}
    saved={}
    held=set()
    model='deepseek-flash' if role=='flash' else MODEL
    journal=out.with_suffix('.attempts')
    for r in read(out) if out.exists() else []:
        k=r['case_id']
        if k not in inputs or k in saved or r.get('input_sha256')!=inputs[k]['input_sha256']:
            raise ValueError('Wrong previous input or duplicate')
        if (r.get('adapter')!=adapter or r.get('model')!=model or r.get('role')!=role or r.get('decode')!=decoding(role)):
            raise ValueError('Configuration drift')
        if retain_timeouts and r.get('error')=='TimeoutError' and 'output' not in r:
            held.add(k)
        elif 'output' not in r and r.get('error') not in RECONNECT:
            raise ValueError('Ambiguous completion, reconcile before proceeding')
        saved[k]=r
    sent={}
    counts={}
    for entry in read(journal) if journal.exists() else []:
        k=entry['case_id']
        if entry['event']=='send':counts[k]=counts.get(k,0)+1
        sent[k]=entry['event'],entry.get('error')
    if any(sent.get(k)!=('unknown','TimeoutError') or counts.get(k)!=1 for k in held):
        raise ValueError('Timeout not confirmed by the attempt log')
    missing=[q for q in rows if q['case_id'] not in held and 'output' not in saved.get(q['case_id'],{})]
    for x in missing:
        k=x['case_id']
        if sent.get(k,(None,))[0] in ('send','ok','unknown'):raise ValueError('Unresolved submission')
        if counts.get(k,0)>=6:raise ValueError('Connection retry limit')
    def dispatch(q):
        start=time.monotonic()
        r=dict(case_id=q['case_id'],input_sha256=q['input_sha256'],model=model,role=role,decode=decoding(role),adapter=adapter)
        try:r.update(invoke(q))
        except Exception as ex:r['error']=safe_error(ex)
        r['elapsed_ms']=round((time.monotonic()-start)*1000,2)
        return r
    def progress():
        n=sum('output' in saved.get(q['case_id'],{}) for q in rows)
        print(role,n,len(rows),flush=True)
    progress()
    width=workers or (3 if role=='flash' else 8)
    # Use the very next unsent question as a live check; never add another request.
    # If this one times out, no other question in the batch will have been sent.
    first=1 if held and missing else 0
    if first:width=min(width,3)
    groups=([missing[:1]] if first else [])+[missing[i:i+width] for i in range(first,len(missing),width)]
    with ThreadPoolExecutor(max_workers=width) as pool:
        for group in groups:
            for trial in range(3):
                futures=[]
                for x in group:
                    k=x['case_id']
                    if counts.get(k,0)>=6:raise ValueError('Connection retry limit')
                    log_event(journal,event='send',case_id=k)
                    counts[k]=counts.get(k,0)+1
                    futures.append(pool.submit(dispatch,x))
                group=[]
                errors=[]
                for f in as_completed(futures):
                    r=f.result()
                    k=r['case_id']
                    saved[k]=r
                    publish(out,expected,saved)
                    if 'output' in r:log_event(journal,event='ok',case_id=k)
                    else:
                        err=r.get('error','UnknownError')
                        again=err in RECONNECT
                        log_event(journal,event='connect_fail' if again else 'unknown',case_id=k,error=err)
                        if again:group.append(inputs[k])
                        else:errors.append(err)
                progress()
                if errors:
                    print('SAFE_ERROR '+errors[0],flush=True)
                    raise RuntimeError('Ambiguous completion, verify account')
                if not group:break
                if trial<2:backoff(2**(trial+1))
            if group:
                print('SAFE_ERROR ConnectError',flush=True)
                raise RuntimeError('ConnectError')
    if any('output' not in saved.get(q['case_id'],{}) and q['case_id'] not in held for q in rows):
        raise RuntimeError('Incomplete output')
    if held and len(held)>=len(rows):raise RuntimeError('No usable responses')
    return len(held)
