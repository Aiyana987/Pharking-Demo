"""Independent offline evaluation of a different transport. Never touch native logs."""
import json
from pathlib import Path
from sft_compare import read,score,summarize,frozen,digest,paired,MODEL,decoding
from sft_alternate import ALT,R5
from sft_run import verified_manifest,load
from sft_value import wrap_one
from sft_guide import LABELS
def pct(x):return '—' if x is None else f'{x:.2%}'
from hashlib import sha256

def verified_alternate(qs):
    """Validate R5 request provenance without running scoring or exposing the reference file."""
    by={x['case_id']:x for x in qs}
    weight=load(R5/'cloud/sampler-receipt.json')['path']
    stamp=load(ALT/'selection.json')
    if (stamp['sampler_hash']!=sha256(weight.encode()).hexdigest() or stamp['model']!=MODEL
            or stamp.get('route')!='pytrio_completions'):raise ValueError('Sampler drift')
    native={r['case_id'] for r in read(R5/'results/lora-panel.local.attempts') if r['event']=='send'}
    sent=[r['case_id'] for r in read(ALT/'requests.jsonl') if r['event']=='send']
    if set(sent)&native or len(sent)!=len(set(sent)) or not set(sent)<=set(stamp['inputs']):raise ValueError('Duplicate sends')
    raw=read(ALT/'responses.local.jsonl')
    if len({r['case_id'] for r in raw})!=len(raw):raise ValueError('Duplicate responses')
    if not native<=by.keys() or stamp['inputs']!={k:v['input_sha256'] for k,v in by.items() if k not in native}:
        raise ValueError('Selection changed')
    out=[]
    for r in raw:
        k=r['case_id']
        if k not in sent or stamp['inputs'][k]!=r['input_sha256'] or by[k]['input_sha256']!=r['input_sha256']:
            raise ValueError('Changed input')
        out.append(dict(r,role='lora',model=MODEL,adapter=weight,decode=decoding('lora')))
    return weight, native, sent, raw, out

def evaluate_alt():
    m=verified_manifest()
    qs=frozen(R5,'panel')
    refs=read(R5/'scorer/panel.local.jsonl')
    if digest(refs)!=m['splits']['panel']['answers']:raise ValueError('Invalid answers')
    by={x['case_id']:x for x in qs}
    weight,native,sent,raw,out=verified_alternate(qs)
    groups={'cpu':read(R5/'results/cpu-panel.local.jsonl'),'base':read(R5/'results/base-panel.local.jsonl'),
            'flash':read(R5/'results/flash-panel.local.jsonl'),'lora':out}
    detail={role:score(qs,refs,items,role,weight if role=='lora' else None) for role,items in groups.items()}
    detail['fixed']=score(qs,refs,[wrap_one(r,by[r['case_id']]) for r in groups['base']],'base')
    labels={**LABELS,'fixed':'原版仅整理输出格式（事后诊断）','lora':'微调权重请求 · 兼容接口'}
    ok={r['case_id'] for r in raw if 'output' in r and 'error' not in r}
    missed=len(sent)-len(ok)
    unknown=len(native)+missed
    returned=sum(r.get('echoed_weight') is True for r in raw)
    token_in=sum(r.get('input_tokens') or 0 for r in raw)
    token_out=sum(r.get('output_tokens') or 0 for r in raw)
    lines=['# Pharking ｜ 已保存权重的替代接口评测','',
      f'固定 152 题中，兼容接口已返回 {len(ok)} 条。原生接口 {len(native)} 条没有返回，兼容接口 {missed} 条未收到正常回答，未发出 {len(qs)-len(sent)-len(native)} 条。两条路径没有重复发送同一道正式题。','',
      f'请求中的模型路径与本次训练保存回执一致。响应模型字段逐字回显该路径 {returned} 次。接口按原始文本提示续写，温度 0，种子 42，最多 192 个输出单位。原版使用原生接口传入分词编号，传输方式不同。真实效果还需同一路径对照确认。','',
      '对上要求药名、结果原词及陈述状态一致。漏掉指参考有、模型未给出，多列表示模型给出但参考里没有。综合分 F1 = 2 × 对上 ÷（参考应找 + 模型列出）。严谨起见，未返回计作失败，同时列出实际返回子集的同题结果。','']
    data={}
    full={}
    for prefix,desc in [('test-','公开英文文献'),('probe-','自写中英文难例')]:
        for matched in (False,True):
            ids={k for k in by if k.startswith(prefix) and (not matched or k in ok)}
            if not ids:continue
            title=desc+(' · 仅共同返回题' if matched else ' · 全部题')
            subset={k:[d for d in v if d['case_id'] in ids] for k,v in detail.items()}
            metrics={k:summarize(v) for k,v in subset.items()}
            data[title]=metrics
            if not matched:full[prefix[:-1]]=dict(scores=metrics)
            lines += [f'## {title}（{len(ids)} 段）','',
                      '| 方法 | 应找 | 列出 | 对上 | 漏掉 | 多列 | 精确率 | 召回率 | 综合分 | 整段匹配 | 否定或推测当作已发生 | 格式无效或缺失 |',
                      '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
            for k in ['cpu','base','fixed','flash','lora']:
                s=metrics[k]; g=s['status_pairs']
                lines.append(f"| {labels[k]} | {g['gold']} | {g['predicted']} | {g['tp']} | {g['missed']} | {g['extra']} | {pct(g['precision'])} | {pct(g['recall'])} | {pct(g['f1'])} | {s['fully_correct_pairs']}/{len(ids)} | {s['caution_as_reported']} | {len(ids)-s['valid']} |")
            lines.append('')
            if matched and prefix=='test-':
                for k in ['base','fixed','flash']:
                    d=paired(subset[k],subset['lora'])
                    a,b=d['group_bootstrap_95']
                    lines.append(f"- 对比{labels[k]}，综合分变化 {d['delta_F1_points']:+.2f} 个百分点，按来源重采样的 95% 区间 [{a:.2f}, {b:.2f}]。整段从错到对 {len(d['corrected'])} 段，从对到错 {len(d['regressions'])} 段。")
                lines.append('')
    if ok and all(r.get('input_tokens') for r in raw):
        lines+=[f'兼容接口成功返回用量为输入 {token_in:,}、输出 {token_out:,} 个计费单位。按未命中缓存估计 ¥{(.8*token_in+3.4*token_out)/1e6:.5f}。超时和账单另核。','']
    if ok:
        lines+=['## 复核工作量和推理费','',
                '增删项按匹配参考所需的组合变化估算，包含用药原因。状态改错算一删一加。不能据此换算人工节时。','']
        for split,label in [('test','公开英文'),('probe','自写中英文')]:
            g=full[split]['scores']
            lines.append(f"- {label}全部题中，微调组需增删 {g['lora']['pair_edits']} 项，Flash 需增删 {g['flash']['pair_edits']} 项。")
        lines+=['','仅按共同返回题的记录估算每千段推理费。假设缓存未命中，Flash 采用空闲价。每百万输入与输出分别按小模型 ¥0.80 和 ¥3.40、Flash ¥1 和 ¥4。未计未知扣费、训练、部署与人工。','']
        cost={}
        for role in ('cpu','base','lora','flash'):
            if role=='cpu':continue
            records=[r for r in groups[role] if r['case_id'] in ok and 'output' in r]
            if len(records)!=len(ok) or not all(r.get('input_tokens') and r.get('output_tokens') is not None for r in records):continue
            x=sum(r['input_tokens'] for r in records)
            y=sum(r['output_tokens'] for r in records)
            cost[role]=(x+4*y if role=='flash' else .8*x+3.4*y)/1000/len(ok)
            lines.append(f'- {labels[role]}，{len(ok)} 段，输入 {x:,}、输出 {y:,}，约 ¥{cost[role]:.4f} / 千段。')
        if 'flash' in cost and 'lora' in cost and cost['flash']>cost['lora']:
            gap=cost['flash']-cost['lora']
            lines+=['',f"按这批片段长度和请求配比，每千段相差 ¥{gap:.4f}。仅靠推理价差，约需 {4.4577/gap/10:.2f} 万段才能抵消一次 ¥4.46 的训练费用。",'']
    lines+=['本次有服务未返回的题，子集可能有选择偏差。不能单凭这次对照宣布胜出或推断真实业务节时、合规或临床效果。']
    path=R5/'results/R5-alternate.md'
    path.write_text('\n'.join(lines)+'\n',encoding='utf8')
    (ALT/'scores.json').write_text(json.dumps(data,ensure_ascii=False,indent=2),encoding='utf8')
    if len(ok)==142 and len(qs)==152 and sum(i.startswith('test-') for i in ok)==118:
        from sft_guide import publish
        publish(full,Path(__file__).resolve().parent.parent/'Pharking-四组实测.html',alternate=True)
    print('Returned',len(ok),'uncertain',unknown,'summaries',len(data))

if __name__=='__main__':evaluate_alt()
