"""CPU baseline: a compact averaged perceptron for English PHEE span detection."""
from pathlib import Path
import re, gzip, json, random
from collections import Counter, defaultdict

TAGS = ('O','B-D','I-D','B-E','I-E','B-I','I-I')
PATH = Path(__file__).resolve().parent/'model'/'phee.json.gz'
def tokens(s):
    return [(m.start(),m.end(),m.group()) for m in re.finditer(r"[A-Za-zÀ-ž]+|\d+(?:\.\d+)?|[^\s]",s)]

def features(ts):
    ws = ['<s>']*2+[re.sub(r'\d+','#',t[2].lower()) for t in ts]+['</s>']*2
    return [('1','w'+v,'l'+l,'r'+r,'L'+ll,'R'+rr,'lr'+l+'|'+r,'ll'+ll+'|'+l,'rr'+r+'|'+rr,
             'p'+v[:3],'s2'+v[-2:],'s3'+v[-3:],'s4'+v[-4:],'s5'+v[-5:],
             'sh'+str(t[2].isupper())+str(t[2].istitle())+str(t[2].isdigit()))
            for i,t in enumerate(ts) for ll,l,v,r,rr in [ws[i:i+5]]]

def tagged(text,gold):
    ts=tokens(text)
    labels=[0]*len(ts)
    for k,a,b in sorted(gold, key=lambda x: (x[0]!='D',x[1])):
        ix=[i for i,(l,r,_) in enumerate(ts) if a<=l and r<=b]
        if not ix or any(labels[i] for i in ix):continue
        labels[ix[0]]=TAGS.index('B-'+k)
        for i in ix[1:]:labels[i]=TAGS.index('I-'+k)
    return features(ts),labels

def train(rows,epochs=5):
    rng=random.Random(29)
    samples=[tagged(*r) for r in rows]
    counts=Counter(f for seq,_ in samples for fs in seq for f in fs)
    samples=[([tuple(f for f in fs if counts[f]>=2) for fs in seq],ys) for seq,ys in samples]
    w=defaultdict(dict)
    total=Counter()
    last=Counter()
    t=0
    for epoch in range(epochs):
        rng.shuffle(samples)
        for seq,ys in samples:
            p=q=0
            for fs,y in zip(seq,ys):
                t+=1
                x=fs+('h'+str(p),'H'+str(q)+str(p),'hw'+str(p)+fs[1])
                scores=[0.]*7
                for f in x:
                    for j,v in w[f].items():scores[j]+=v
                pred=max(range(7),key=scores.__getitem__)
                if y!=pred:
                    for f in x:
                        for j,delta in ((y,1),(pred,-1)):
                            old=w[f].get(j,0)
                            total[f,j]+=(t-last[f,j])*old
                            last[f,j]=t
                            w[f][j]=old+delta
                q,p=p,pred
    return {f:[(j,round((total[f,j]+(t-last[f,j])*v)/t,3)) for j,v in row.items()] for f,row in w.items() if row}

def predict(text,w):
    ts=tokens(text)
    spans=[]
    p=q=0
    for (a,b,_),fs in zip(ts,features(ts)):
        scores=[0.]*7
        for f in fs+('h'+str(p),'H'+str(q)+str(p),'hw'+str(p)+fs[1]):
            for j,v in w.get(f,()):scores[j]+=v
        pred=max(range(7),key=scores.__getitem__)
        tag=TAGS[pred]
        if pred:
            if tag.startswith('I-') and p and TAGS[p][-1]==tag[-1]:
                spans[-1]=(tag[-1],spans[-1][1],b)
            else:spans.append((tag[-1],a,b))
        q,p=p,pred
    return spans

def load(path=PATH):
    with gzip.open(path,'rt',encoding='utf8') as f:return json.load(f)

def evaluate(rows,w):
    scores={k:Counter() for k in ['D','I','E','all']}
    for text,gold in rows:
        pred=set(predict(text,w))
        for k,c in scores.items():
            p={x for x in pred if k in ('all',x[0])}
            g={x for x in gold if k in ('all',x[0])}
            c.update(tp=len(g&p),pred=len(p),gold=len(g))
    return {k:dict(c,precision=round(c['tp']/max(c['pred'],1),4),recall=round(c['tp']/max(c['gold'],1),4),
                   f1=round(2*c['tp']/max(c['gold']+c['pred'],1),4)) for k,c in scores.items()}
