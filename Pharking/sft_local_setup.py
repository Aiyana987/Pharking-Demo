"""Stage the public model artifacts, never remote code. Verify every file before use."""
import concurrent.futures,hashlib,json,re,shutil,time
from urllib.request import Request,urlopen
from pathlib import Path

ROOT=Path(__file__).resolve().parent/'.local/experiments/R5/alternate'
MODEL=ROOT/'Qwen3.5-4B'
BASE='https://modelscope.cn/'
def setup():
    MODEL.mkdir(exist_ok=True,parents=True)
    manifest=ROOT/'models.json'
    if not manifest.exists():
        with urlopen(BASE+'api/v1/models/Qwen/Qwen3.5-4B/repo/files?Revision=master&Recursive=true',timeout=20) as r:
            manifest.write_text(json.dumps(json.load(r)['Data']['Files']),encoding='utf8')
    def get(item):
        fname=item['Name']
        if item['Path']!=fname or not re.fullmatch(r'(?:model[\w.-]*\.safetensors(?:\.index\.json)?|(?:tokenizer|tokenizer_config|config|vocab)\.json|merges\.txt|chat_template\.jinja|LICENSE)',fname):
            return
        dest=MODEL/fname
        partial=MODEL/(fname+'.part')
        size=item['Size']
        if not dest.exists():
            for attempt in range(3):
                offset=partial.stat().st_size if partial.exists() else 0
                if offset==size:break
                if shutil.disk_usage(ROOT).free < size-offset+3*1024**3:raise OSError('Storage reserve')
                try:
                    url=BASE+'models/Qwen/Qwen3.5-4B/resolve/master/'+fname
                    req=Request(url,headers={'Range':'bytes='+str(offset)+'-'} if offset else {})
                    with urlopen(req,timeout=60) as r:
                        if offset and (r.status!=206 or not r.headers.get('Content-Range','').startswith('bytes '+str(offset)+'-')):
                            raise ValueError('Server does not support safe resume')
                        with partial.open('ab') as f:
                            while block:=r.read(1024**2):
                                if f.tell()+len(block)>size:raise ValueError('Unexpected length')
                                f.write(block)
                    if partial.stat().st_size==size:break
                except OSError as ex:
                    print('Waiting',fname,type(ex).__name__,getattr(ex,'code',None),flush=True)
                    if attempt==2:raise
                    time.sleep(3)
        candidate=dest if dest.exists() else partial
        with candidate.open('rb') as f:
            if candidate.stat().st_size!=size or hashlib.file_digest(f,'sha256').hexdigest()!=item['Sha256']:
                raise ValueError('Model integrity failure')
        if candidate!=dest:candidate.replace(dest)
        print('Verified',fname,flush=True)
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(get,json.loads(manifest.read_text('utf8'))))
    if not (MODEL/'model.safetensors.index.json').exists():raise ValueError('Missing model index')
    shards=set(json.loads((MODEL/'model.safetensors.index.json').read_text('utf8'))['weight_map'].values())
    if not shards or any(Path(x).name!=x or not (MODEL/x).is_file() for x in shards):
        raise ValueError('Missing weight shard')
    print('PUBLIC MODEL READY',len(shards),flush=True)

if __name__=='__main__':
    try:setup()
    except Exception as exc:
        print('Setup stopped',type(exc).__name__,flush=True)
        raise SystemExit(1)
