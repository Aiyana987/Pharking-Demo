"""Publish only aggregate metrics from complete local R5 logs. No network or document text."""
import os
import json
import math
from pathlib import Path
from sft_compare import evaluate,read
from sft_guide import GLOSSARY,count_lines,publish

NAMES={'cpu':'R4 传统算法与规则','base':'原版 Qwen3.5-4B','lora':'LoRA Qwen3.5-4B','flash':'DeepSeek Flash 官方接口'}
def percent(x):
    return '—' if x is None else f'{100*x:.2f}%'
def summary(path):
    cloud=path/'cloud'
    dest=path/'results'
    manifest=json.loads((path/'manifest.json').read_text('utf8'))
    adapter=None
    roles=['cpu']
    for role in ['base','lora','flash']:
        if (cloud/(role+'.done')).exists():roles.append(role)
    if 'lora' in roles:adapter=json.loads((cloud/'sampler.json').read_text('utf8'))['path']
    lines=['# Pharking ｜ 四组同题评测','',
           '按同一批文段比较。严格匹配要求药名、结果原词、事件对应和陈述状态都对。待补项在候选里保留，严格状态判定不算对。每个数字仅针对表中材料。','',
           '先看有多少组对上。精确率 = 对上 ÷ 列出。召回率 = 对上 ÷ 应找。综合分 F1 = 2 × 对上 ÷（列出 + 应找）。一段可以有多组，所以整段匹配率单独计算。下方附术语表。','']
    overview=None
    for name,title,active in [('panel','首轮共同题',roles),('test','完整英文测试划分',(['cpu','base','lora'] if (cloud/'extend.done').exists() else ['cpu']))]:
        result=evaluate(path,name,active,adapter)
        if name=='panel':overview=result
        target=dest/f'{name}-metrics.json'
        tmp=target.with_suffix('.'+str(os.getpid())+'.tmp')
        tmp.write_text(json.dumps(result,indent=2),encoding='utf8')
        os.replace(tmp,target)
        for dataset in ['test','probe']:
            if dataset not in result:continue
            r=result[dataset]
            n=r['scores']['cpu']['cases']
            heading='自写中英文难例' if dataset=='probe' else title
            lines+=['## '+heading+' · '+str(n)+' 段','',*count_lines(r['scores']),'',
                '| 版本 | 药物与结果 F1 | 含状态 F1 | 含状态精确率 | 含状态召回率 | 用药原因 F1 | 整段匹配 | 否定或推测误报为普通陈述 | 无效或缺失 |',
                '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
            for role,label in NAMES.items():
                if role not in active:
                    lines+=['| '+label+' | '+('未纳入' if role=='flash' and name=='test' else '待实测')+' | — | — | — | — | — | — | — |']
                    continue
                s=r['scores'][role]
                vals=[s['pairs']['f1'],s['status_pairs']['f1'],s['status_pairs']['precision'],
                      s['status_pairs']['recall'],s['reasons']['f1']]
                lines.append('| '+' | '.join([label,*map(percent,vals),f"{s['fully_correct_pairs']}/{n}",str(s['caution_as_reported']),str(n-s['valid'])])+' |')
            if 'lora' in active:
                failures=r['scores']['lora']['errors'].get('provider_error',0)
                if failures:
                    lines+=['',f'**服务未返回有效回答的 {failures} 段按失败纳入分母。** 这些失败不能直接归因于模型质量。当前结果仅供排查，不能宣告胜出。']
            lines+=['','| 版本 | 待补组合 | 每百段表格增删项 | 空答案题误报 | 单请求中位耗时 |','|---|---:|---:|---:|---:|']
            for role,s in r['scores'].items():
                negative=f"{s['negative_false_alarms']}/{s['negative_cases']}" if s['negative_cases'] else '无空答案题'
                lines.append(f"| {NAMES[role]} | {s['deferred_pairs'] if role=='cpu' else '—'} | {s['edits_per_100']:.2f} | {negative} | {s.get('median_ms','—')} ms |")
            lines+=['']
            for diff,c in r['diffs'].items():
                other=diff.split('_')[-1]
                bounds=c['group_bootstrap_95']
                lines.append(f"- 与{NAMES[other]}相比，微调版严格 F1 变化 {c['delta_F1_points']:+.2f} 个百分点，来源分组重采样区间 [{bounds[0]:.2f}, {bounds[1]:.2f}]。整段新改对 {len(c['corrected'])}，新改错 {len(c['regressions'])}，增删项减少 {c['fewer_edits']}。")
                if not c['all_valid']:lines.append('  - 存在缺失或无效输出，本次不能宣告胜出。')
                if c['corrected']:lines.append('  - 改对样本号 '+', '.join(c['corrected'][:5]))
                if c['regressions']:lines.append('  - 改错样本号 '+', '.join(c['regressions'][:5]))
            lines.append('')
    lines+=['## 成本与采用标准','',
            '训练预算以一次 82 步计算，约 ¥4.46。原计划两版 4B 的 64 条开发集与 152 条评测，合计含余量约 ¥5.76。Flash 按官方独立结算。','']
    if (cloud/'pilot-only-development.json').exists():
        lines+=['开发试跑保留前 8 条。额外 8 条开发请求超时，计费状态待核，未重发。剩余 48 条开发题跳过。正式 152 条共同题不变。','']
    if (cloud/'fit.done').exists():
        trace=read(cloud/'trace.jsonl')
        done=[r for r in trace if 'loss' in r]
        elapsed=json.loads((cloud/'fit.done').read_text('utf8'))['at']-json.loads((cloud/'fit.started').read_text('utf8'))['at']
        if ([r['step'] for r in done]==list(range(1,manifest['steps']+1))
            and sum(r['positions'] for r in done)==manifest['train_tokens']
            and sum(r['supervised'] for r in done)==manifest['supervised_tokens']):
            lines+=[f"本轮训练已完成 {len(done)} 步，含初始化和保存权重用时 {int(elapsed)//60} 分 {int(elapsed)%60} 秒。处理 {manifest['train_tokens']:,} 个训练位置，其中 {manifest['supervised_tokens']:,} 个用于监督。按冻结的每百万位置 ¥4.54 估算训练费用 ¥{4.54*manifest['train_tokens']/1e6:.4f}。费用请以账单为准。训练完成不能代替评测。",'']
    ldev=dest/'lora-dev.local.jsonl'
    if ldev.exists():
        pending=sum(r.get('error')=='TimeoutError' for r in read(ldev))
        if pending:lines+=[f'微调后另有 {pending} 条开发题超时，计费未核实，未重发。它们不属于正式评测。','']
    attempts=dest/'lora-panel.local.attempts'
    if attempts.exists() and 'lora' not in roles:
        state={e['case_id']:e['event'] for e in read(attempts)}
        ok=sum(v=='ok' for v in state.values())
        uncertain=sum(v=='unknown' for v in state.values())
        left=manifest['splits']['panel']['n']-len(state)
        lines+=[f'生成报告时，微调后的正式评测正常返回 {ok} 条，状态不明 {uncertain} 条，未发出 {left} 条。对照尚未收齐，暂不计算微调后的得分。','']
    costs={}
    for role in roles[1:]:
        rows=read(dest/f'{role}-panel.local.jsonl')
        if len(rows)!=manifest['splits']['panel']['n'] or any('error' in x or not x.get('input_tokens') for x in rows):continue
        x=sum(a['input_tokens'] for a in rows)
        y=sum(a['output_tokens'] for a in rows)
        cost=(x+4*y if role=='flash' else .8*x+3.4*y)/1e6
        costs[role]=cost*1000/len(rows)
        lines.append(f"- {NAMES[role]} 实测用量为输入 {x}、输出 {y} token。按未命中缓存、Flash 空闲价估算 152 段 ¥{cost:.5f}，折算每千段 ¥{costs[role]:.4f}，仍需对账。")
    if 'flash' in costs and 'lora' in costs:
        gap=costs['flash']-costs['lora']
        lines.append((f"- 只按本次推理价差，约 {math.ceil(4457.6898/gap):,} 段收回一次训练费用。" if gap>0 else '- 微调版按当前用量未节省推理费用。'))
    lines+=['','原版与微调版使用同一个底座和解码设置。Flash 是独立服务，不设随机种子。主张改进前先确认漏检、错误陈述和无效输出没有增加，再核对人工改表量。','',
            '每百段增删项按需要删掉的多余组合与需要补上的缺失组合相加。改状态算一删一加。无效输出按没有提取结果处理，空题失败另计。此数值并非实测操作次数或节省的分钟数。','',
            '首轮英文 128 段包含在 968 段里。公开集有既往开发诊断记录。24 条自写题仅作回归检查。不能用这里的得分推断临床有效性。']
    lines+=['','## 术语速查','']
    for title,note in GLOSSARY:lines+=[f'**{title}**　{note}','']
    if (dest/'R5-alternate.md').is_file():
        lines[1:1]=['','本页保留原生接口的记录。另见 [兼容接口四组对照](R5-alternate.md)，两者不混算。']
    target=dest/'R5-report.md'
    tmp=target.with_suffix('.'+str(os.getpid())+'.tmp')
    tmp.write_text('\n'.join(lines)+'\n',encoding='utf8')
    os.replace(tmp,target)
    if path.resolve()==Path(__file__).resolve().parent/'.local/experiments/R5':
        publish(overview,Path(__file__).resolve().parent.parent/'Pharking-读懂评测.html')
        from sft_value import publish_value
        publish_value(path)
    return target
if __name__=='__main__':
    print(summary(Path(__file__).resolve().parent/'.local/experiments/R5'))
