"""Prepare a text-only Q8_0 Qwen3.5-4B and a separate Pharking LoRA for llama.cpp.
Offline only. Files are specific to the verified Qwen archive and this R5 run.
"""
from pathlib import Path
import json, hashlib, sys, os, re, shutil, struct
ROOT=Path(__file__).resolve().parent
sys.path.insert(0,str(ROOT/'gguf-lib'))
import numpy as np
from safetensors import safe_open
import gguf

BASE=ROOT/'Qwen3.5-4B-Q8_0.gguf'
OUT=ROOT/'Qwen3.5-4B-Q8_0-head.gguf'
LORA=ROOT/'Pharking-R5-F32.gguf'
BASE_SHA='10cc391b403021dd11c614679d2fd92f611c3681d29e29651b717316965d61e1'
ADAPTER_SHA='3ff4353a0e6cc8355b251716f9f360032b861d02627e22cd38cf8daf25f1d1a6'
MB=1024**2
LAYERS={
 'linear_attn.in_proj_a':'ssm_alpha','linear_attn.in_proj_b':'ssm_beta',
 'linear_attn.in_proj_qkv':'attn_qkv','linear_attn.in_proj_z':'attn_gate',
 'linear_attn.out_proj':'ssm_out','self_attn.q_proj':'attn_q','self_attn.k_proj':'attn_k',
 'self_attn.v_proj':'attn_v','self_attn.o_proj':'attn_output',
 'mlp.down_proj':'ffn_down','mlp.up_proj':'ffn_up','mlp.gate_proj':'ffn_gate'
}
def check(cond,msg):
    if not cond:raise ValueError(msg)
def sha(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def permutation(width):
    return np.arange(32*width).reshape(16,2,width).transpose(1,0,2).reshape(-1)
def convert(target,a,b):
    # Qwen3.5 grouped -> tiled V heads per llama.cpp b13510 conversion/qwen.py.
    if target=='lm_head':return 'output.weight',a,b
    number,kind=re.fullmatch(r'model\.language_model\.layers\.(\d+)\.(.+)',target).groups()
    name=LAYERS[kind]
    if name=='attn_qkv':
        b=np.concatenate([b[:4096],b[4096:][permutation(128)]])
    if name=='attn_gate':b=b[permutation(128)]
    if name in ('ssm_beta','ssm_alpha'):b=b[permutation(1)]
    if name=='ssm_out':a=a[:,permutation(128)]
    return 'blk.'+number+'.'+name+'.weight',a,b
def pack_lora(shapes):
    source=ROOT/'Pharking-R5-LoRA'
    cfg=json.loads((source/'adapter_config.json').read_text('utf8'))
    st=source/'adapter_model.safetensors'
    check(sha(st)==ADAPTER_SHA and cfg['r']==16 and cfg['lora_alpha']==32 and
          cfg['bias']=='none' and not cfg.get('use_rslora') and not cfg.get('fan_in_fan_out'),'adapter config')
    check(len(cfg['target_modules'])==249 and len(cfg['rank_pattern'])==24,'target coverage')
    tmp=LORA.with_suffix('.partial')
    writer=gguf.GGUFWriter(tmp,'qwen35')
    writer.add_type(gguf.GGUFType.ADAPTER)
    writer.add_name('Pharking R5 Qwen3.5-4B 82 steps')
    writer.add_string(gguf.Keys.Adapter.TYPE,'lora')
    writer.add_float32(gguf.Keys.Adapter.LORA_ALPHA,32.0)
    names=set()
    with safe_open(str(st),framework='numpy') as sf:
        check(len(sf.keys())==498,'unexpected tensor count')
        for target in cfg['target_modules']:
            prefix='base_model.model.'+target+'.lora_'
            a,b=(sf.get_tensor(prefix+x+'.weight') for x in ('A','B'))
            rank=cfg['rank_pattern'].get(target,cfg['r'])
            alpha=cfg['alpha_pattern'].get(target,cfg['lora_alpha'])
            name,a,b=convert(target,a,b)
            check(a.shape[0]==rank==b.shape[1] and alpha/rank==2,'scale')
            check(name not in names and shapes[name]==(a.shape[1],b.shape[0]),name)
            names.add(name)
            # llama.cpp uses a single global alpha divided by the actual rank.
            # Fold per-layer alpha into B for rank-48 projections.
            b=b*np.float32(alpha/cfg['lora_alpha'])
            for suffix,val in [('a',a),('b',b)]:
                check(val.dtype==np.float32 and np.isfinite(val).all(),'bad tensor')
                writer.add_tensor(name+'.lora_'+suffix,np.ascontiguousarray(val))
        writer.write_header_to_file()
        writer.write_kv_data_to_file()
        writer.write_tensors_to_file()
        writer.close()
    verify_adapter(tmp,st,cfg)
    tmp.replace(LORA)
    print('Verified all 249 updates, including the independent language head and 24 rank-48 projections.',flush=True)

def verify_adapter(tmp,st,cfg):
    # Compare independent gather/scatter permutations and effective scaling on every factor.
    r=gguf.GGUFReader(str(tmp))
    actual={t.name:t.data for t in r.tensors}
    check(len(actual)==498 and r.fields['adapter.lora.alpha'].contents()==32.,'metadata')
    with safe_open(str(st),framework='numpy') as sf:
        for target in cfg['target_modules']:
            prefix='base_model.model.'+target+'.lora_'
            name='output.weight' if target=='lm_head' else 'blk.'+target.split('.')[3]+'.'+LAYERS['.'.join(target.split('.')[4:])]+'.weight'
            a=actual[name+'.lora_a']
            b=actual[name+'.lora_b']
            def reverse(x,width):
                return x.reshape(2,16,width,-1).transpose(1,0,2,3).reshape(x.shape)
            if '.ssm_out.' in name:a=reverse(a.T,128).T
            if '.ssm_beta.' in name or '.ssm_alpha.' in name:b=reverse(b,1)
            if '.attn_gate.' in name:b=reverse(b,128)
            if '.attn_qkv.' in name:b=np.concatenate([b[:4096],reverse(b[4096:],128)])
            check(np.array_equal(a,sf.get_tensor(prefix+'A.weight')),'factor A')
            check(np.allclose(b*(32/a.shape[0]),sf.get_tensor(prefix+'B.weight')*2,rtol=2e-7,atol=1e-10),'factor B')

def header(p, file_type=7):
    r=gguf.GGUFReader(str(p))
    check(r.fields['general.architecture'].contents()=='qwen35' and
          r.fields['general.file_type'].contents()==file_type,'unexpected Qwen 3.5 file type')
    shapes={t.name:tuple(map(int,t.shape)) for t in r.tensors}
    check(len(shapes)==426 and 'output.weight' not in shapes,'wrong base')
    emb=next(t for t in r.tensors if t.name=='token_embd.weight')
    check(shapes['token_embd.weight']==(2560,248320),'unexpected vocabulary')
    shapes['output.weight']=shapes['token_embd.weight']
    end=max(t.field.offset+sum(x.nbytes for x in t.field.parts) for t in r.tensors)
    return shapes, (int(r.data_offset),int(end),int(emb.data_offset),int(emb.n_bytes),int(emb.tensor_type),int(r.alignment))

def copy_amount(f,g,n):
    h=hashlib.sha256()
    while n:
        block=f.read(min(4*MB,n))
        check(bool(block),'short read')
        if g:g.write(block)
        h.update(block)
        n-=len(block)
    return h.hexdigest()

def untie(meta):
    # Copy existing Q8 bytes exactly. The output projection shares the original embedding
    # weights, but its trained LoRA is output-only. It needs a separately named tensor.
    data_start,end,emb_start,emb_size,qtype,align=meta
    tmp=OUT.with_suffix('.partial')
    payload=BASE.stat().st_size-data_start
    offset=(payload+align-1)//align*align
    name=b'output.weight'
    entry=struct.pack('<Q',len(name))+name+struct.pack('<IQQIQ',2,2560,248320,qtype,offset)
    new_offset=(end+len(entry)+align-1)//align*align
    with BASE.open('rb') as f,tmp.open('wb') as g:
        header=bytearray(f.read(end))
        check(struct.unpack_from('<Q',header,8)[0]==426,'count')
        struct.pack_into('<Q',header,8,427)
        g.write(header);g.write(entry);g.write(bytes(new_offset-g.tell()))
        f.seek(data_start)
        body=copy_amount(f,g,payload)
        g.write(bytes(offset-payload))
        f.seek(emb_start)
        embed=copy_amount(f,g,emb_size)
    with tmp.open('rb') as f:
        f.seek(new_offset)
        check(copy_amount(f,None,payload)==body,'base was changed')
        f.seek(new_offset+offset)
        check(copy_amount(f,None,emb_size)==embed,'output differs from original embedding')
    tmp.replace(OUT)
    print('Verified unmodified base tensors and byte-identical untied output head.',flush=True)

if __name__=='__main__':
    if sys.argv[1:]==['--adapter-only']:
        # For preview use only the architecture and tensor shape table. Never infer from partial data.
        shapes,meta=header(BASE if BASE.exists() else BASE.with_suffix('.gguf.download'))
        pack_lora(shapes)
    elif sys.argv[1:]==[]:
        check(sha(BASE)==BASE_SHA,'base checksum')
        shapes,meta=header(BASE)
        pack_lora(shapes)
        untie(meta)
        (ROOT/'verified.json').write_text(json.dumps(dict(base=BASE_SHA,adapter=ADAPTER_SHA,local_base=sha(OUT),local_adapter=sha(LORA)),indent=2),encoding='utf8')
    else:raise SystemExit(2)
