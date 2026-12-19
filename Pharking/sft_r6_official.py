"""Continue R6 only after verified pre-training expiry and local official tokenizer parity."""
from importlib import import_module
from pathlib import Path
import sys
import time

from sft_r6 import CLOUD, MANIFEST, MODEL, NAME, R5, connection, inputs, plan, read, load, sha, write, digest, infer
from sft_r6_fit import check_base, data_for_training, guard_new, sampler
from sft_freeze import compact, messages
from sft_run import verified_manifest, fit_steps, as_datum

DEST=CLOUD/'verified'
OFFICIAL={
    'encoding_qwen4.py':'eb8360a87317b04d53d219b6fdad84424c97af352f7787ede0148855c4cb439b',
    'tokenization_qwen4.py':'90acaf772ae289794cd66414b96daf338ec5620443393ff81db9bd74d7da799f',
    'tiktoken.model':'0962a705e31bbe4a227efd28017240ad97378a5aeb16ea0fa0b818048dda7315',
    'tokenizer_config.json':'905ca410d792e6ac350c8b3047f49ea51ab5e9a2e83f054226a68cf458112d15'}

def parity(p,items):
    sys.path.insert(0,str(Path(__file__).resolve().parent/'.local/trio35-sdk'))
    folder=Path.home()/'.cache/modelscope/models/Qwen--Qwen4-35B-A3B/snapshots/master'
    if any(sha(folder/name)!=value for name,value in OFFICIAL.items()):
        raise ValueError('Unverified tokenizer')
    sys.path.insert(0,str(folder.parent))
    try:
        module=import_module('master.tokenization_qwen4')
        if Path(module.__file__).resolve()!=folder/'tokenization_qwen4.py':
            raise ValueError('Wrong tokenizer module')
        cls=module.Qwen4Tokenizer
    finally:
        sys.path.remove(str(folder.parent))
    tok=cls.from_pretrained(str(folder),local_files_only=True)
    if len(tok)!=248320:raise ValueError('Incorrect vocabulary')
    def ids(text):return tok.model.encode(text,allowed_special='all')
    if not all(digest(ids(q['prompt']))==q['token_digest'] for q in items):
        raise ValueError('Evaluation token mismatch')
    data=data_for_training(p,items)
    rows=read(R5/'training/train.local.jsonl')
    if digest(rows)!=p['source']:raise ValueError('Changed examples')
    for row,seq in zip(rows,data,strict=True):
        prefix=tok.apply_chat_template(messages(row['text'],row['target']),tokenize=True,
            add_generation_prompt=True,enable_thinking=False,reasoning_effort='off',return_dict=False)
        answer=ids(compact({'events':row['events']})+'<|im_end|>')
        expected=list(prefix)+answer
        if (seq['model_input']!=expected[:-1] or seq['target_tokens']!=expected[1:]
            or seq['weights']!=[0.]*(len(prefix)-1)+[1.]*len(answer)):
            raise ValueError('Training token mismatch')
    return tok,data

def previous(cloud):
    first=load(cloud/'fit.started')
    retry=load(cloud/'recover.started')
    run=load(cloud/'run.json')
    trace=read(cloud/'trace.jsonl')
    if (first['manifest']!=MANIFEST or retry['manifest']!=MANIFEST or run['model']!=MODEL or
        len(trace)!=1 or trace[0].get('step')!=1 or 'loss' in trace[0] or 'started' not in trace[0]):
        raise ValueError('Prior training progress uncertain')
    if any((cloud/n).exists() for n in ['fit.done','sampler-receipt.json','lora.sent.jsonl']):
        raise ValueError('Previously trained')
    return {retry['previous_expired'],run['run']},trace[0]['started']

def verify_old(t,existing):
    ids,started=previous(CLOUD)
    if len(ids)!=2 or {x.training_run_id for x in existing}!=ids:
        raise ValueError('Check all existing runs')
    with t.RestClient() as api:
        for run in ids:
            job=api.get_training_run(run).result(timeout=45)
            saves=api.list_checkpoints(run).result(timeout=45).checkpoints
            if (job.status!='EXPIRED' or job.base_model!=MODEL or job.lora_rank!=16 or saves
                    or job.last_request_time.timestamp()>=started):
                raise ValueError('Cannot establish expiry before first batch')
            write(DEST/'reconciled.jsonl',dict(run=run,status=job.status,updated=job.last_request_time.timestamp(),
                                              first_local_batch=started,checkpoints=len(saves)),'a')

def run():
    p=plan()
    items=inputs(p)
    check_base(items)
    DEST.mkdir(exist_ok=True)
    guard_new(DEST)
    previous(CLOUD)
    tok,data=parity(p,items)
    m=verified_manifest()
    t,svc,cap,existing=connection()
    verify_old(t,existing)
    if cap.training.max_batch_size<64 or cap.training.max_tokens_per_request<64*p['max_length']:
        raise ValueError('Check capacity')
    as_datum(data[0],t)
    write(DEST/'fit.started',dict(manifest=MANIFEST,model=MODEL,at=time.time(),n=len(data),positions=p['train_positions']))
    tc=svc.create_lora_training_client(base_model=MODEL,rank=m['rank'],seed=m['seed'],display_name=NAME+' verified tokenizer')
    write(DEST/'run.json',dict(run=tc.training_run_cuid,model=tc.model_id,at=time.time()))
    if tc.model_id!=MODEL:raise ValueError('Unexpected model')
    # Use the exact locally checked official tokenizer for the SDK vocabulary check.
    tc.get_tokenizer=lambda:tok
    fit_steps(t,tc,data,m,DEST)
    saved=tc.save_weights_for_sampler(name='pharking-r6-final').result(timeout=900)
    write(DEST/'sampler-receipt.json',dict(path=saved.path,model=saved.model))
    done=[x for x in read(DEST/'trace.jsonl') if 'loss' in x]
    if (saved.model!=MODEL or saved.path!='trio://'+tc.training_run_cuid+'/sampler_weights/pharking-r6-final'
        or [x['step'] for x in done]!=list(range(1,83))
        or sum(x['positions'] for x in done)!=p['train_positions']
        or sum(x['supervised'] for x in done)!=p['answer_positions']):
        raise ValueError('Check completion')
    write(DEST/'fit.done',dict(manifest=MANIFEST,at=time.time(),receipt_sha=sha(DEST/'sampler-receipt.json')))
    infer(items,'lora',sampler())

if __name__=='__main__':
    p=plan()
    tok,data=parity(p,inputs(p))
    print('Parity verified',len(tok),len(data))
