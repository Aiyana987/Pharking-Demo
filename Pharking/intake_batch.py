"""Make local intake review files from a completed official run. Reads no answers."""
import argparse,csv,json
from pathlib import Path
from sft_compare import frozen,read,validate,decoding
from sft_freeze import MODEL,compact
from pv_intake import intake

def convert_one(q,r,role,adapter):
    if (q['case_id']!=r['case_id'] or r['input_sha256']!=q['input_sha256'] or r['role']!=role
        or r['adapter']!=adapter or r['decode']!=decoding(role)
        or r['model']!=('deepseek-flash' if role=='flash' else MODEL)):
        raise ValueError('Different experiment')
    base=dict(id=q['case_id'],input_sha256=q['input_sha256'],role=role,submission_allowed=False,target=q['target'])
    if not r.get('output') or 'error' in r:
        return dict(base,queue='blocked',reason='missing_response',original=q['text'])
    try:
        events=validate(r,q)
        doc=intake(q['text'],dict(events=events),source_id=q['case_id'],location='评测片段，待核原始出处',
                   language='en' if q['case_id'].startswith('test-') else None,model_id=r['model'],target=q['target'])
    except (ValueError,RecursionError,TypeError) as exc:
        return dict(base,queue='blocked',original=q['text'],reason=str(exc) if str(exc) in ('target','unquoted') else 'invalid_output')
    return dict(base,queue='review' if events else 'verify_empty',draft=doc)

def cells(row):
    reasons={'unquoted':'原词在材料中不存在','target':'目标药物不匹配','missing_response':'未收到有效回答','invalid_output':'结构或字段错误'}
    queues={'review_mention':'核实事件性质','negative_evidence':'明确否定，仅存证据','review_uncertain':'原文推测，人工核实',
            'review_conflict':'否定与推测并存，人工核实','review_treatment_only':'仅有用药信息，检查上下文'}
    prefix=[row['id'],row['role'],row['target']]
    if row['queue']=='blocked':
        yield prefix+['拦截',reasons[row['reason']]]+['']*5+[row['original']]
        return
    doc=row['draft']
    if not doc['evidence']:
        yield prefix+['核查空结果','不能据此排除病例']+['']*5+[doc['source']['text']]
        return
    for x in doc['evidence']:
        ms=x['mentions']
        terms=[' | '.join(m['verbatim'] for m in ms[k]) for k in ('drug','indication','effect')]
        spans=' / '.join(k+' '+str(m['source_ranges']) for k,v in ms.items() for m in v)
        yield prefix+[queues[x['queue']],'待核对患者、报告者、药物角色与出处',*terms,x['model_status'],spans,doc['source']['text']]

def export(path,role):
    if role not in ('base','flash','lora') or not (path/f'cloud/{role}.done').exists():
        raise ValueError('Requires a completed panel')
    queries=frozen(path,'panel')
    predictions=read(path/f'results/{role}-panel.local.jsonl')
    results={x['case_id']:x for x in predictions}
    if len(results)!=len(predictions) or set(results)!={x['case_id'] for x in queries}:raise ValueError('Unexpected IDs')
    adapter=json.loads((path/'cloud/sampler.json').read_text('utf8'))['path'] if role=='lora' else None
    drafts=[convert_one(q,results[q['case_id']],role,adapter) for q in queries]
    root=path/'intake'
    root.mkdir(exist_ok=True)
    out=root/f'{role}.local.jsonl'
    out.write_text(''.join(compact(r)+'\n' for r in drafts),encoding='utf8')
    with (root/f'{role}-review.csv').open('w',encoding='utf-8-sig',newline='') as f:
        writer=csv.writer(f)
        writer.writerow(['评测片段ID','模型组','目标药品（* 表示全部）','复核队列','核查要求','药品原词','用药原因原词','结果原词','模型陈述状态','原词位置（码点，左闭右开）','原文片段（仅限研究复核）'])
        for row in drafts:
            for vals in cells(row):
                if len(vals)!=11:raise ValueError('Review export alignment')
                writer.writerow([("'"+v if v.lstrip().startswith(('=','+','-','@')) else v) for v in vals])
    return {key:sum(x['queue']==key for x in drafts) for key in ('review','verify_empty','blocked')}

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('role',choices=['base','flash','lora'])
    a=p.parse_args()
    print(export(Path(__file__).resolve().parent/'.local/experiments/R5',a.role))
