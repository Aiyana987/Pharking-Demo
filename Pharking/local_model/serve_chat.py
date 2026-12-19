"""Optional local Chat Completions server for the Pharking workbench."""
import os, json, subprocess, secrets, time, sys
from contextlib import contextmanager
from run_q8 import ROOT, BASE, SERVER, ADAPTER, sha, request

@contextmanager
def serve(port=19439, bf16=False):
    receipt=json.loads((ROOT/('verified-bf16.json' if bf16 else 'verified.json')).read_text('utf8'))
    base=ROOT/'Qwen3.5-4B-BF16-head.gguf' if bf16 else BASE
    if sha(ADAPTER)!=receipt['local_adapter'] or sha(base)!=receipt['local_base']:
        raise RuntimeError('文件校验失败。')
    token=secrets.token_hex(16)
    env={k:v for k,v in os.environ.items() if not k.upper().startswith(('LLAMA_', 'HF_', 'PYTRIO_', 'OPENAI_'))}
    env['LLAMA_API_KEY']=token
    url=f'http://127.0.0.1:{port}'
    args=[str(SERVER),'-m',str(base),'--lora',str(ADAPTER),'--offline','--no-webui','--device','Vulkan0',
          '-sm','none','-ngl','19' if bf16 else '99','-c','2048','-b','128','-ub','64','-np','1','--cache-ram','0',
          '--host','127.0.0.1','--port',str(port),'--reasoning','off','--temp','0','--seed','42','--alias','Pharking-4B']
    import socket
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        s.bind(('127.0.0.1',port))
    p=subprocess.Popen(args,cwd=ROOT,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            if p.poll() is not None:raise RuntimeError('启动失败，请核对端口、显存和模型文件。')
            try:
                if request(url+'/health',token,timeout=2).get('status')=='ok':break
            except OSError:pass
            time.sleep(0.7)
        else:raise TimeoutError('模型启动超时。')
        adapters=request(url+'/lora-adapters',token)
        if len(adapters)!=1 or float(adapters[0]['scale'])!=1.0:raise RuntimeError('未确认增量权重。')
        yield url+'/v1', token
    finally:
        if p.poll() is None:
            p.terminate()
            try:p.wait(timeout=10)
            except subprocess.TimeoutExpired:p.kill();p.wait()

if __name__=='__main__':
    try:
        bf16='--bf16' in sys.argv
        print('正在加载本机 Pharking 4B（'+('BF16 混合加载' if bf16 else '8 位底座')+' + R5 微调参数）…',flush=True)
        with serve(bf16=bf16) as (url,token):
            print('在工作台点「模型接入」，依次填写下列三个值。')
            print('服务地址  '+url+'\n模型名    Pharking-4B\n临时密钥  '+token,flush=True)
            print('本机服务仅供当前用户使用。请勿将临时密钥截图分享。')
            input('请保持本窗口开启。使用完毕按回车释放显存并停用密钥。\n')
    except KeyboardInterrupt:pass
