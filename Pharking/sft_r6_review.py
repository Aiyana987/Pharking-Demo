"""Offline comparison and replay of frozen extraction replies. No HTTP, writes to the
workbench, model calls, or changes to labels. References enter only after replay.
"""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path

from harness.adapters import message_request
from harness.pipeline import run
from sft_alt_score import verified_alternate
from sft_compare import frozen, paired, read, score, summarize, units, validate, MODEL as SMALL
from sft_freeze import digest, messages
from sft_r6 import CLOUD, MODEL, R5, R6, inputs, plan, sent_before
from sft_r6_fit import check_base, sampler
from sft_r6_score import strip_fence
from sft_run import verified_manifest

ROOT = Path(__file__).resolve().parent
LABELS = {'small':'4B 微调', 'large':'35B 微调', 'flash':'DeepSeek Flash',
          'clean':'35B 原版 · 仅去代码框', 'base':'35B 原版 · 原样', 'cpu':'传统算法'}
RATES = {'small':(.8, 3.4), 'large':(.8, 6.44), 'flash':(1., 4.)}


def sources():
    items = inputs(plan())
    check_base(items)
    qs = frozen(R5, 'panel')
    ids = {q['case_id'] for q in qs}
    small, _, _, _, old = verified_alternate(qs)
    large = sampler()
    groups = {'small':old, 'cpu':read(R5/'results/cpu-panel.local.jsonl'),
              'flash':read(R5/'results/flash-panel.local.jsonl')}
    for key, role, model in [('base','base',MODEL), ('large','lora',large)]:
        sent, rows = sent_before(items, role, model)
        digests = {q['case_id']:q['token_digest'] for q in items}
        logs = read(CLOUD/(role+'.sent.jsonl'))
        if (sent != set(digests) or len(rows) != len(items)
                or any(r['digest'] != digests[r['case_id']] for r in logs)
                or any('output' not in r or 'error' in r for r in rows)):
            raise ValueError('Incomplete R6 records')
        groups[key] = [r for r in rows if r['case_id'] in ids]
    groups['clean'] = [strip_fence(r) for r in groups['base']]
    return qs, groups, {'small':small, 'large':large}


def replay(q, answer, transport='local'):
    """Bind only the exact prompt. No label or model score goes to the tool."""
    if (answer['case_id'] != q['case_id'] or answer['input_sha256'] != q['input_sha256']
            or 'error' in answer or answer['role'] != 'lora'):
        raise ValueError('Wrong replay binding')
    payload = dict(target=q['target'], text=q['text'])
    request = message_request(payload, 'sft')
    if request['messages'] != messages(**payload):
        raise ValueError('Changed extraction messages')
    doc = dict(id=q['case_id'], blocks=[dict(location=q['case_id'], method='native', text=q['text'])])
    report = run(doc, q['target'], role='sft', replies={request['binding']:answer['output']},
                 transport=transport)
    row, = report['rows']
    job, = report['plan']['requests'].values()
    if (job['input'] != payload or job['binding'] != request['binding']
            or report['training_allowed'] or report['submission_allowed']
            or report['execution'] != 'offline_reply_replay' or row['queue'] == 'blocked'):
        raise ValueError('Review failed or unsafe')
    evidence = row['draft']['evidence']
    if len(evidence) != len(job['answer']['events']):
        raise ValueError('Lost events')
    for event in evidence:
        for terms in event['mentions'].values():
            for term in terms:
                for hit in term['origin_hits']:
                    a, b = hit['page_range']
                    if q['text'][a:b] != term['verbatim']:
                        raise ValueError('Anchor drift')
    return {'queue':row['queue'], 'events':[
        {'values':raw, 'queue':ev['queue'], 'flags':ev['flags']}
        for raw, ev in zip(job['answer']['events'], evidence, strict=True)]}


def caution_routes(review, reference):
    """Partition exact scoring pairs, never inflate a count for duplicate mentions."""
    caution = units(reference['events'])['caution']
    routes = defaultdict(set)
    for event in review['events']:
        for pair in units([event['values']])['reported'] & caution:
            routes[pair].add(event['queue'])
    # Count an error as flagged only if every occurrence is flagged.
    counts = Counter()
    for queues in routes.values():
        if queues == {'review_status_conflict'}:
            counts['conflict'] += 1
        elif queues <= {'review_context', 'review_status_conflict'}:
            counts['context'] += 1
        else:
            counts['ordinary'] += 1
    return counts


def common_ids(groups):
    return set.intersection(*[
        {r['case_id'] for r in rows if 'output' in r and 'error' not in r}
        for rows in groups.values()])


def fee(rows, role):
    """Yuan per 1,000 fragments, based on the rates used at experimental design."""
    a, b = RATES[role]
    if not rows or not all(type(r.get(k)) is int and r[k] >= 0
                           for r in rows for k in ('input_tokens','output_tokens')):
        raise ValueError('Missing usage')
    return sum(a*r['input_tokens'] + b*r['output_tokens'] for r in rows) / (1000*len(rows))


def compare(transport='local'):
    qs, groups, weights = sources()
    common = common_ids(groups)
    by_q = {q['case_id']:q for q in qs}
    replayed = {}
    for k in weights:
        replayed[k] = {}
        for row in groups[k]:
            if 'output' not in row or 'error' in row:
                continue
            i = row['case_id']
            if i in replayed[k]:
                raise ValueError('Duplicate reply')
            replayed[k][i] = replay(by_q[i], row, transport)

    refs = read(R5/'scorer/panel.local.jsonl')
    if digest(refs) != verified_manifest()['splits']['panel']['answers']:
        raise ValueError('Reference changed')
    by_ref = {r['case_id']:r for r in refs}
    details = {}
    for k, rows in groups.items():
        role = 'lora' if k in weights else 'base' if k == 'clean' else k
        details[k] = score(qs, refs, rows, role, weights.get(k),
                           base_model=SMALL if k == 'small' else MODEL)
    info = {'panels':{}, 'rates':{}, 'replay':{}, 'transport':transport, 'common':len(common)}
    for key in RATES:
        info['rates'][key] = fee([r for r in groups[key] if r['case_id'] in common], key)
    for name, prefix, matched in [('公开英文','test-',False), ('共同返回的英文','test-',True),
                                   ('自写中英文难例','probe-',False)]:
        sub = {k:[x for x in rows if x['case_id'].startswith(prefix)
                  and (not matched or x['case_id'] in common)] for k, rows in details.items()}
        delta = paired(sub['small'], sub['large'])
        info['panels'][name] = dict(size=len(sub['small']), delta=delta['delta_F1_points'],
                                    interval=delta['group_bootstrap_95'], methods={
            k:summarize(sub[k], output_rate=3.4 if k == 'small' else 6.44) for k in LABELS})
    for key, answers in replayed.items():
        counts = Counter()
        for i, row in answers.items():
            counts[row['queue']] += 1
            if i.startswith('test-'):
                bad = caution_routes(row, by_ref[i])
                counts.update(bad)
                counts['bad_cases'] += bool(bad)
                counts['conflict_cases'] += bool(bad['conflict'])
        if sum(counts[k] for k in ['conflict','context','ordinary']) != sum(
                r['unsafe'] for r in details[key] if r['case_id'].startswith('test-')):
            raise ValueError('Safety counts do not reconcile')
        info['replay'][key] = dict(counts)
    # The offline demonstration contains only the team's synthetic probes.
    probes = []
    for q in qs:
        i = q['case_id']
        if not i.startswith('probe-'):
            continue
        case = dict(id=i, text=q['text'], target=q['target'], expected=by_ref[i]['events'], answers={})
        for key in ['small','large','flash','clean']:
            result = next(x for x in details[key] if x['case_id']==i)
            reply = next((r for r in groups[key] if r['case_id']==i), None)
            valid = result['valid']
            events = validate(reply, q) if valid else []
            case['answers'][key] = dict(perfect=result['perfect'], valid=valid, events=events,
                                        error=result['error'], review=replayed.get(key,{}).get(i))
        probes.append(case)
    if len(probes) != 24 or len(qs) != 152:
        raise ValueError('Wrong panel')
    return info, probes


def report(info):
    lines = ['# Pharking · 两轮微调与复核流程实测', '',
             '同一批文献片段按来源分组。8 条开发试跑不计成绩。这里的 4B 为 Qwen3.5-4B，35B 为 Qwen4-35B-A3B。两者底座及分词方式不同，不能单独归因于模型大小。DeepSeek 对照按接口返回的 Flash 名称记录。', '',
             '匹配要求药名、结果原词、陈述状态全部对上。综合分 F1 = 2 × 匹配数 ÷（应找数 + 列出数）。错误肯定是把否定或推测当成普通陈述。增删项包含用药原因，状态变更算一删一加。整段匹配还要求所有计分原词和用药原因一致。', '',
             '4B 有 10 条未返回，全部题按缺失计。共同返回组按正常收到回答筛选，仍保留格式错误。仅去代码框只移除包裹整段回答的 Markdown 标记。测试集已经用于开发诊断，不能外推到新文献或真实人工节时。']
    for name, panel in info['panels'].items():
        lines.extend(['', f"## {name} · {panel['size']} 段", '',
                      '| 方法 | 综合分 | 对上 / 应找 | 多列 | 漏掉 | 错误肯定 | 增删项 | 整段匹配 |',
                      '|---|---:|---:|---:|---:|---:|---:|---:|'])
        for key, label in LABELS.items():
            s = panel['methods'][key]
            m = s['status_pairs']
            lines.append(f"| {label} | {m['f1']:.2%} | {m['tp']} / {m['gold']} | {m['extra']} | {m['missed']} | {s['caution_as_reported']} | {s['pair_edits']} | {s['fully_correct_pairs']} |")
        lo, hi = panel['interval']
        lines.extend(['', f"35B 微调减去 4B 微调为 {panel['delta']:+.2f} 个百分点。按来源重采样 1,000 次，95% 区间为 [{lo:.2f}, {hi:.2f}] 个百分点。区间跨过零时无法确认稳定的领先关系。"])
    lines.extend(['', '## 同一批输入的推理费', '',
                  f"仅用共同返回的 {info['common']} 段。按实验时冻结的无缓存费率，Flash 用空闲价。按每百万输入与输出单位分别计算，实际费用以平台账单为准。未计初始化、训练、失败、部署或复核。", ''])
    for key, rate in info['rates'].items():
        a, b = RATES[key]
        lines.append(f"- {LABELS[key]}每千段约 ¥{rate:.4f}，输入单价 ¥{a:.2f}，输出单价 ¥{b:.2f}。")
    how = '通过模型上下文协议（MCP）的本机子进程' if info['transport']=='stdio' else '通过本机函数'
    lines.extend(['', '## 真实回复进入复核流程', '',
                  f"逐条核对原输入、抽取消息、回答绑定和原文位置，{how}调用 verify_events，再生成待复核记录。复核工具不接收标准答案。评分器在处理之后对照参考，按药名与结果组合去重。", '',
                  '| 微调模型 | 有提取的片段 | 空结果待查 | 公开英文错误肯定 | 明确提示冲突 | 仅提示语境 | 普通复核 |',
                  '|---|---:|---:|---:|---:|---:|---:|'])
    for key, counts in info['replay'].items():
        c = Counter(counts)
        total = c['conflict'] + c['context'] + c['ordinary']
        lines.append(f"| {LABELS[key]} | {c['review']} | {c['verify_empty']} | {total} 组，涉及 {c['bad_cases']} 段 | {c['conflict']} 组，涉及 {c['conflict_cases']} 段 | {c['context']} | {c['ordinary']} |")
    lines.extend(['', '提示冲突只用于排序，未改写任何预测。每条结果仍需人工核对。原始计分按药名与结果词组合统计，同段可有多组，复核工具保留原始事件分组。上述回放不代表新文献在线推理、正式个例上报或临床验证。', '',
                  '两个微调请求都使用各自保存回执的权重路径，返回字段未逐字回显完整路径。只能核实本地请求和返回记录。35B 的训练前后使用同一接口。4B 的原版与微调版接口不同。', ''])
    return '\n'.join(lines)


def publish(info, probes):
    template = (ROOT/'web/r6-review.html').read_text('utf-8')
    data = json.dumps(dict(info=info, probes=probes, labels=LABELS), ensure_ascii=False,
                      allow_nan=False, separators=(',', ':')).replace('<', r'\u003c')
    page = template.replace('/*FROZEN_REVIEW*/null', data)
    (ROOT.parent/'Pharking-R6-Review.html').write_text(page, encoding='utf-8')
    (R6/'results/R6-review.md').write_text(report(info), encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--stdio', action='store_true', help='Verify every saved SFT answer via local MCP')
    args = parser.parse_args()
    info, probes = compare('stdio' if args.stdio else 'local')
    publish(info, probes)
    print('Returned across all models:', info['common'], 'cost:', info['rates'], 'review:', info['replay'])
    for label, batch in info['panels'].items():
        print(label, batch['size'], batch['delta'], batch['interval'])
        for key, stats in batch['methods'].items():
            print(key, stats['status_pairs']['f1'], stats['pair_edits'], stats['caution_as_reported'])
