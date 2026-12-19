"""Score the frozen R6 panel offline, preserving the original answers and separate format diagnostic."""
import json
import re
from sft_r6 import CLOUD, MODEL, R5, R6, inputs, plan, sent_before
from sft_r6_fit import sampler, check_base
from sft_compare import frozen, read, score, summarize, paired
from sft_run import digest, verified_manifest

def strip_fence(row):
    """Remove a single outer Markdown code block only. Do not extract substrings or rewrite JSON."""
    match=re.fullmatch(r'\s*\x60{3}(?:json)?[ \t]*\r?\n(.+?)\r?\n\x60{3}\s*',
                       row.get('output',''),flags=re.S|re.I)
    if not match or '\x60\x60\x60' in match[1]:return row
    return {**row,'output':match[1]}

def pct(v):
    return '—' if v is None else f'{v:.2%}'

def result_table(rows):
    lines=['| 组别 | 通过格式与原词检查 | 对上 / 应找 | 多列 | 漏掉 | 精确率 | 召回率 | 综合分 F1 | 整段匹配 | 错误肯定 | 增删项 |',
           '|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
    for name,d in rows.items():
        m=d['status_pairs']
        lines.append(f"| {name} | {d['valid']}/{d['cases']} | {m['tp']}/{m['gold']} | {m['extra']} | {m['missed']} | {pct(m['precision'])} | {pct(m['recall'])} | {pct(m['f1'])} | {d['fully_correct_pairs']}/{d['cases']} | {d['caution_as_reported']} | {d['pair_edits']} |")
    return lines

def evaluate():
    items=inputs(plan())
    check_base(items)
    qs=frozen(R5,'panel')
    refs=read(R5/'scorer/panel.local.jsonl')
    if digest(refs)!=verified_manifest()['splits']['panel']['answers']:
        raise ValueError('Reference mismatch')
    ids={q['case_id'] for q in qs}
    lines=['# Pharking R6 · Qwen4-35B-A3B 文献抽取对照','',
           '8 条试跑不计分。152 条回归评测沿用 R5，含 128 段公开英文、24 段自写中英文。35B 评测统一使用 PyTRIO 文本续写接口，温度 0，种子 42，单次最多 192 个输出单位。','',
           '主成绩保留原始回答。第二行诊断只移除整段包裹的 Markdown 代码框，原词、语义和字段不做修复。回答需通过结构检查且原词能在文中定位。缺失按失败计。','',
           '严格匹配要求同组药名、结果原词和陈述状态均正确。精确率为列出的组合中正确的比例，召回率为应找组合中找到的比例。F1 综合分为两倍对上数除以应找数与列出数之和。错误肯定指把否定或推测当普通陈述。增删项包括用药原因，改状态算一删一加，不能换算成人工用时。','']
    results={}
    charges={}
    details={}
    roles=[('base','35B 原版',None)]
    if (CLOUD/'lora.responses.local.jsonl').exists():
        roles.append(('lora','35B 微调',sampler()))
        root=CLOUD/'verified' if (CLOUD/'verified/fit.done').exists() else CLOUD
        steps=[r for r in read(root/'trace.jsonl') if 'loss' in r]
        if ([r['step'] for r in steps]!=list(range(1,83)) or
            sum(r['positions'] for r in steps)!=1039444 or sum(r['supervised'] for r in steps)!=166658):
            raise ValueError('Check verified training totals')
        lines+=['本次监督微调共 5,234 条，82 步，1,039,444 个训练位置中有 166,658 个回答监督位置。训练按每百万位置 ¥6.44 估算约 ¥6.69。初始化或超时的额外扣费须另行核账。','']
    for role,label,adapter in roles:
        sent,rows=sent_before(items,role,adapter or MODEL)
        actual=[r for r in rows if 'output' in r and 'error' not in r]
        if not all(isinstance(r.get('input_tokens'),int) and isinstance(r.get('output_tokens'),int) for r in actual):
            raise ValueError('Missing usage')
        x=sum(r['input_tokens'] for r in actual)
        y=sum(r['output_tokens'] for r in actual)
        echoes=sum(r.get('echoed_model',False) for r in actual)
        charges[role]=(.8*x+6.44*y)/1e6
        lines.append(f"- {label}含试跑发出 {len(sent)} 条，正常返回 {len(actual)} 条，模型标识逐字回显 {echoes} 条。输入 {x:,}、输出 {y:,} 个计费单位，按未命中缓存估算 ¥{charges[role]:.5f}。")
        panel=[r for r in rows if r['case_id'] in ids]
        for normalize in [False,True]:
            name=label+(' · 仅去代码框' if normalize else ' · 原样')
            details[name]=score(qs,refs,[strip_fence(r) if normalize else r for r in panel],
                                role,adapter,base_model=MODEL)
    for role,label in [('cpu','传统算法'),('flash','DeepSeek Flash')]:
        details[label]=score(qs,refs,read(R5/('results/'+role+'-panel.local.jsonl')),role)
    for prefix,title in [('test-','公开英文'),('probe-','自写中英文难例')]:
        subset={name:[v for v in seq if v['case_id'].startswith(prefix)] for name,seq in details.items()}
        stats={name:summarize(v,output_rate=6.44) for name,v in subset.items()}
        results[title]=stats
        lines+=['','## '+title,'',*result_table(stats),'']
        if len(roles)==2:
            for suffix in ['原样','仅去代码框']:
                delta=paired(subset['35B 原版 · '+suffix],subset['35B 微调 · '+suffix])
                lo,hi=delta['group_bootstrap_95']
                lines.append(f"- {suffix}的综合分变化为 {delta['delta_F1_points']:+.2f} 个百分点。按来源重采样的 95% 区间为 [{lo:.2f}, {hi:.2f}] 个百分点。整段改对 {len(delta['corrected'])} 段，改错 {len(delta['regressions'])} 段。")
    lines+=['','上述是文献片段抽取回归测试。数据集曾用于前一轮诊断，不能当作全新盲测。分数不能证明临床效果、监管报文合规或服务端实际执行路径。','']
    dest=R6/'results'
    dest.mkdir(exist_ok=True)
    stem='R6-paired' if len(roles)==2 else 'R6-base'
    (dest/(stem+'.md')).write_text('\n'.join(lines),encoding='utf8')
    (dest/(stem+'.json')).write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding='utf8')
    print(stem,charges)
    for label,stats in results.items():
        print(label,[(k,pct(d['status_pairs']['f1']),d['caution_as_reported']) for k,d in stats.items()])

if __name__=='__main__':evaluate()
