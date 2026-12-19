"""Bounded evidence reader. Only two synthetic documents are visible. No expected answers."""
import argparse,json
from pathlib import Path
import hashlib
def run(action,case_id,sid=None):
    docs=json.loads((Path(__file__).parent/'cases.json').read_text(encoding='utf8'))
    if action=='list':return list(docs)
    if case_id not in docs:raise ValueError('unknown case')
    doc=docs[case_id]
    s=doc['sentences']
    if action=='start':return dict(case_id=case_id,target=doc['target'],sid=2,text=s[1],total=len(s))
    if action!='read' or sid is None or sid<1 or sid>len(s):raise ValueError('unknown sentence')
    return dict(case_id=case_id,sid=sid,text=s[sid-1],text_hash=hashlib.sha256(s[sid-1].encode()).hexdigest())
if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('action',choices=['start','read','list'])
    p.add_argument('case_id',nargs='?')
    p.add_argument('sid',type=int,nargs='?')
    a=p.parse_args()
    print(json.dumps(run(a.action,a.case_id,a.sid),ensure_ascii=False))
