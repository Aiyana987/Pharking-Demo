"""Prepare the text-only BF16 GGUF for the same, separately verified LoRA."""
import json,sys
from pathlib import Path
import local_r5_pack as p
name='Qwen3.5-4B-BF16.gguf'
expected='9e6e2841a75f503ccb330831832fd7861266e187e0dbf149a954219ccb8c197a'
p.BASE=p.ROOT/name
p.OUT=p.ROOT/'Qwen3.5-4B-BF16-head.gguf'
v=json.loads((p.ROOT/'verified.json').read_text('utf8'))
assert p.sha(p.BASE)==expected
assert p.sha(p.LORA)==v['local_adapter']
print('Verified upstream base and R5 adapter.',flush=True)
shapes,meta=p.header(p.BASE,32)
assert meta[4]==30 and meta[3]==1271398400
assert shapes==p.header(p.ROOT/'Qwen3.5-4B-Q8_0.gguf')[0]
if not p.OUT.exists():p.untie(meta)
reader=p.gguf.GGUFReader(str(p.OUT))
assert len(reader.tensors)==427
assert {t.name:tuple(map(int,t.shape)) for t in reader.tensors}==shapes
out=dict(v,base=expected,local_base=p.sha(p.OUT))
(p.ROOT/'verified-bf16.json').write_text(json.dumps(out,indent=2),encoding='utf8')
print('BF16 ready',p.OUT.stat().st_size,flush=True)
