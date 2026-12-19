"""Offline counterfactual only. Never overwrite or repair official experiment outputs."""
import json
from pathlib import Path
from paired_eval import unique_keys
from sft_compare import read, frozen, digest, score, summarize, validate
from sft_guide import LABELS

def wrap_one(row,q):
    """Try one non-empty verbatim result string -> list, and recheck the full record."""
    if 'output' not in row or 'error' in row:return row
    try:
        obj=json.loads(row['output'],object_pairs_hook=unique_keys)
        changed=False
        for e in obj['events']:
            term=e['effect']
            if isinstance(term,str) and term.strip() and term in q['text']:
                e['effect']=[term]
                changed=True
        if not changed:return row
        new=dict(row,output=json.dumps(obj,ensure_ascii=False))
        validate(new,q)
        return new
    except (KeyError,ValueError,TypeError,RecursionError):return row

def analyze(p):
    qs=frozen(p,'panel')
    refs=read(p/'scorer/panel.local.jsonl')
    manifest=json.loads((p/'manifest.json').read_text('utf8'))
    if digest(refs)!=manifest['splits']['panel']['answers']:raise ValueError('References changed')
    by_id={q['case_id']:q for q in qs}
    out={}
    for role in LABELS:
        if role!='cpu' and not (p/f'cloud/{role}.done').exists():continue
        adapter=json.loads((p/'cloud/sampler.json').read_text('utf8'))['path'] if role=='lora' else None
        raw=read(p/f'results/{role}-panel.local.jsonl')
        if len(raw)!=len(qs):raise ValueError('Incomplete panel')
        alt=[wrap_one(r,by_id[r['case_id']]) for r in raw]
        versions=[]
        for predictions in [raw,alt]:
            detail=score(qs,refs,predictions,role,adapter)
            cases=[c for c in detail if c['case_id'].startswith('test-')]
            if len(cases)!=128:raise ValueError('Panel definition changed')
            s=summarize(cases)
            versions.append(dict(valid=s['valid'],exact=s['fully_correct_pairs'],errors=s['caution_as_reported'],
                                 edits=s['pair_edits'],**s['status_pairs']))
        out[role]=versions
    return out

def publish_value(p):
    scores=analyze(p)
    lines=['# Pharking ｜ 改一下输出格式能解决多少问题？','',
           '只在已完成的 128 段公开英文评测上做事后诊断。不改变正式成绩，也不用于选择训练参数。没有新增云端调用。','',
           '如果模型把结果原词写成一个字符串，而约定格式要求一个列表，就把已经存在于原文的非空字符串装进单元素列表。其余字词、陈述状态、药名和归属一律不改。重新通过全部校验才计入。','',
           '| 方法 | 版本 | 可读且引文有效 | 对上 / 应找 | 漏掉 | 多列 | 综合分 F1 | 整段匹配 | 否定或推测当普通陈述 | 估计增删项 |',
           '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    for role,versions in scores.items():
        for tag,v in zip(['原样','只改容器'],versions):
            lines.append(f"| {LABELS[role]} | {tag} | {v['valid']}/128 | {v['tp']} / {v['gold']} | {v['missed']} | {v['extra']} | {v['f1']:.2%} | {v['exact']}/128 | {v['errors']} | {v['edits']} |")
    lines+=['','综合分 F1 = 2 × 对上 ÷（列出 + 应找），对上要求药名、结果和陈述状态一致。格式有效不等于内容正确。增删项包含用药原因及带状态结果，不能当作节约的分钟数。','']
    if 'lora' in scores and 'base' in scores:
        a,b=scores['base'],scores['lora']
        lines+=[f"在同样处理格式后，微调版比原版多对上 {b[1]['tp']-a[1]['tp']:+d} 组，综合分差 {100*(b[1]['f1']-a[1]['f1']):+.2f} 个百分点。差距仍可能包含其他输出错误，不能全部归因于医学理解。",'']
    target=p/'results/R5-format-check.md'
    target.write_text('\n'.join(lines),encoding='utf8')
    return target

if __name__=='__main__':
    print(publish_value(Path(__file__).resolve().parent/'.local/experiments/R5'))
