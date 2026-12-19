"""A minimal offline Pharking test runner for one user and one short fragment."""
import hashlib, json, os, secrets, socket, subprocess, sys, time, urllib.request, urllib.error
from contextlib import contextmanager
from pathlib import Path
ROOT=Path(__file__).resolve().parent
BASE=ROOT/'Qwen3.5-4B-Q8_0-head.gguf'
ADAPTER=ROOT/'Pharking-R5-F32.gguf'
SERVER=ROOT/'llama-vulkan/llama-server.exe'
TASK=('Extract drug events from the supplied text. Return only {"events":[{"drug":[],"indication":[],"effect":[],'
      '"status":"reported"}]}. Use exact original strings, never translate. Keep distinct events separate. '
      'Include treatment reasons and outcomes, not background or unrelated people. Keep negated and uncertain events: '
      'status is reported, negated, speculated or both. Do not infer causality. Use [] for missing fields. '
      'Target * means all drugs. If nothing matches, return {"events":[]}.')
EXAMPLES=[('药物C','会诊单写道：“药物C相关的咯血？尚不能确定。”'),
          ('*','The patient received Tablet A for vertigo and subsequently reported flushing.'),
          ('*','用药记录写明患者使用制剂蓝，随后出现皮疹，否认恶心。')]
def prompt(target,text):
    if any(x in text+target for x in ('<|','</think>','<think>')) or not text.strip():
        raise ValueError('请输入普通文本。')
    msg=json.dumps(dict(target=target,text=text),ensure_ascii=False,separators=(',',':'))
    return '<|im_start|>system\n'+TASK+'<|im_end|>\n<|im_start|>user\n'+msg+'<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n'
def gpu_used():
    try:
        return int(subprocess.check_output(['nvidia-smi','--query-gpu=memory.used','--format=csv,noheader,nounits'],timeout=10).splitlines()[0].strip())
    except Exception:return None
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def request(url,token,body=None,timeout=240):
    api=urllib.request.build_opener(urllib.request.ProxyHandler({}))
    data=json.dumps(body,ensure_ascii=False).encode() if body is not None else None
    req=urllib.request.Request(url,data=data,headers={'Content-Type':'application/json','Authorization':'Bearer '+token})
    with api.open(req,timeout=timeout) as r:return json.load(r)
@contextmanager
def model(layers=99, context=2048, test=False):
    check=json.loads((ROOT/'verified.json').read_text(encoding='utf8'))
    if sha(ADAPTER)!=check['local_adapter'] or sha(BASE)!=check['local_base']:
        raise RuntimeError('文件校验未通过。')
    with socket.socket() as s:
        s.bind(('127.0.0.1',0))
        port=s.getsockname()[1]
    service='http://127.0.0.1:'+str(port)
    token=secrets.token_hex(32)
    args=[str(SERVER),'-m',str(BASE),'--lora',str(ADAPTER),'--offline','--no-webui',
          '--device','Vulkan0','-sm','none','-ngl',str(layers),'-c',str(context),
          '-b','128','-ub','64','-np','1','--cache-ram','0','--host','127.0.0.1','--port',str(port)]
    logpath=ROOT/'startup-test.log' if test else Path(os.devnull)
    with logpath.open('wb') as log:
        env={k:v for k,v in os.environ.items() if not k.upper().startswith(('LLAMA_','HF_','PYTRIO_','OPENAI_'))}
        env['LLAMA_API_KEY']=token
        p=subprocess.Popen(args,cwd=ROOT,env=env,stdout=log,stderr=subprocess.STDOUT,
                           stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW if test else 0)
        try:
            deadline=time.monotonic()+270
            while time.monotonic()<deadline:
                if p.poll() is not None:raise RuntimeError('本地模型进程启动失败 '+str(p.returncode))
                try:
                    if request(service+'/health',token,timeout=3).get('status')=='ok':break
                except (OSError,TimeoutError):pass
                time.sleep(.8)
            else:raise TimeoutError('加载超时')
            def ask(target,text,scale=1):
                msg=prompt(target,text)
                tokens=request(service+'/tokenize',token,dict(content=msg,add_special=False,parse_special=True))['tokens']
                if len(tokens)>context-200:raise ValueError('片段过长，请分段。')
                body=dict(prompt=tokens,n_predict=192,temperature=0,seed=42,cache_prompt=False,
                          stop=['<|im_end|>'],lora=[dict(id=0,scale=scale)],stream=False)
                reply=request(service+'/completion',token,body)
                return reply['content'],reply.get('timings',{}),len(tokens)
            if test:
                adapters=request(service+'/lora-adapters',token)
                if len(adapters)!=1 or float(adapters[0]['scale'])!=1.0:
                    raise RuntimeError('未确认微调权重已加载')
                print('Adapter count and scale verified',flush=True)
            yield ask
        finally:
            if p.poll() is None:
                p.terminate()
                try:p.wait(timeout=12)
                except subprocess.TimeoutExpired:p.kill();p.wait()

def verify(target,text,raw):
    from contract import verify_events
    return verify_events(target=target,text=text,output=raw,role='sft')

def smoke(layers):
    data={'layers':layers,'context':2048,'gpu_before_MiB':gpu_used(),'samples':[]}
    start=time.monotonic()
    with model(layers,test=True) as ask:
        data.update(load_seconds=round(time.monotonic()-start,2),gpu_loaded_MiB=gpu_used())
        for target,text in EXAMPLES:
            out,t,n=ask(target,text)
            try:events=verify(target,text,out);passed=True
            except ValueError:events=None;passed=False
            row=dict(target=target,text=text,output=out,original_terms_valid=passed,
                     input_tokens=n,timing=t,gpu_used_MiB=gpu_used())
            data['samples'].append(row)
            print('SFT',json.dumps(row,ensure_ascii=False),flush=True)
        raw,_,_=ask(*EXAMPLES[0],scale=0)
        data['base_output']=raw
        data['adapter_changes_output']=raw!=data['samples'][0]['output']
    data['gpu_after_MiB']=gpu_used()
    (ROOT/'smoke.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    print('Done',data['gpu_before_MiB'],data['gpu_loaded_MiB'],data['gpu_after_MiB'],data['adapter_changes_output'])

def interactive():
    print('Pharking 4B · 8 位本地文献抽取\n正在校验文件并加载显卡，首次启动和第一条推理可能需要一两分钟。',flush=True)
    layers=99
    with model(layers) as ask:
        print('输入一段已脱敏文献，空行使用示例，输入 /exit 退出。结果仅用于人工复核。')
        while True:
            text=input('\n文献片段 > ').strip()
            if text=='/exit':break
            if text:target=input('目标药名（回车查全部） > ').strip() or '*'
            else:
                target,text=EXAMPLES[0]
                print(text)
            try:
                print('正在本机抽取…',flush=True)
                raw,_,_=ask(target,text)
                obj=verify(target,text,raw)
                if not obj['events']:print('未提取到事件，请人工核查。')
                for item in obj['events']:
                    status={'reported':'普通陈述','negated':'否定','speculated':'推测','both':'否定和推测并存'}[item['status']]
                    fields=[('药名','drug'),('用药原因','indication'),('结果词','effect')]
                    print(status+'　'+'　'.join(label+' '+('、'.join(item[key]) or '未提及') for label,key in fields))
                print('请对照原文检查漏项、否定、推测与药名完整性。')
            except ValueError as ex:print('输入或输出未通过校验，需人工复核。',str(ex))
if __name__=='__main__':
    if len(sys.argv)>1 and sys.argv[1]=='--smoke':smoke(int(sys.argv[2]) if len(sys.argv)>2 else 99)
    else:
        try:interactive()
        except (KeyboardInterrupt,EOFError):pass
