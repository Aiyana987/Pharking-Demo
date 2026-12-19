"""Opt-in, local-only use. Expert edits are feedback, not automatically a safe training target."""
from collections import defaultdict
import json
import engine
from prepare import example
import re

def reference_hints(current,documents):
    """Surface reviewed similar contexts. Keep demo feedback and real feedback apart."""
    def grams(text):
        tokens=re.sub(r'[^\w]','',text.casefold())
        return {tokens[i:i+2] for i in range(len(tokens)-1)}
    def key(r):
        return (r['drug']['text'].casefold(),r['term']['text'].casefold())
    def evidence(d,r):
        a=r['drug']['sid'];b=r['term']['sid']
        return ' '.join(d['segs'][i-1]['text'] for i in sorted({a,b}))
    bank=defaultdict(list)
    for other in documents:
        if current['demo']!=other['demo'] or current['source_hash']==other['source_hash']:continue
        if not other['demo'] and not other['consent']:continue
        for r in other['rows']:
            if r['status'] not in ('corrected','ignored'):continue
            txt=evidence(other,r)
            bank[key(r)].append((grams(txt),{'doc':other['id'],'title':other['name'],'text':txt,'sid':r['term']['sid'],
                                  'kind':r['kind'],'excluded':r['status']=='ignored','baseline':r['original'],
                                  'note':r.get('review_note','')}))
    hints={}
    for row in current['rows']:
        context=grams(evidence(current,row));best=.35
        for ref,meta in bank[key(row)]:
            score=len(context&ref)/max(1,len(context|ref))
            if score>best:
                best=score;hints[row['id']]=dict(meta,similarity=round(score*100))
    return hints

MIN_ITEMS,MIN_DOCS,MIN_FIXES=12,3,2
def make_batch(documents):
    buckets=defaultdict(list); blocked=set()
    for d in documents:
        if not d.get('consent') or d['demo'] or d['scope']!='all':continue
        rows=d['rows']
        for r in rows:
            key=(d['id'],r['term']['sid'],r['drug']['text'].lower())
            buckets[key].append((d,r))
            if (r['status']=='pending' or r['drug']['sid']!=r['term']['sid'] or
               (r['status']!='ignored' and r['kind']=='unclear') or r.get('caution')):
                blocked.add(key)
    out={};conflicts=set()
    for key,items in buckets.items():
        if key in blocked:continue
        d=items[0][0];s=d['segs'][key[1]-1]
        labels=defaultdict(list);correction=False;target=items[0][1]['drug']['text']
        if len({r['drug']['a'] for _,r in items})>1:continue
        for _,r in items:
            engine.verify(r['term'],d['segs']);engine.verify(r['drug'],d['segs'])
            correction |= r['status'] in ('corrected','ignored') or r['manual']
            if r['status']!='ignored':
                labels[r['kind']].append(r['term']['text'])
        # Abstentions, multiple events, and multiple mentions of a target are not silently merged.
        if len(labels['event'])>1 or len(labels['indication'])>1:continue
        events=([{'drug':[target],'indication':labels['indication'],'effect':labels['event']}]
                if labels['indication'] or labels['event'] else [])
        data=example(s['text'],target,events)
        stamp=engine.h(json.dumps(data['messages'][:-1],ensure_ascii=False))
        if stamp in out and out[stamp]['data']!=data:conflicts.add(stamp)
        out[stamp]={'data':data,'source':d['source_hash'],'fix':correction}
    rows=[out[k] for k in sorted(out) if k not in conflicts]
    n=len(rows);groups=len({r['source'] for r in rows});fix=sum(r['fix'] for r in rows)
    ready=n>=MIN_ITEMS and groups>=MIN_DOCS and fix>=MIN_FIXES
    stats=dict(items=n,groups=groups,fixes=fix,minimum=[MIN_ITEMS,MIN_DOCS,MIN_FIXES],blocked=len(blocked),
               conflicts=len(conflicts),eligible=ready,version=engine.h(json.dumps(rows,sort_keys=True))[:16] if n else '')
    return stats,rows

def stage(db,documents):
    stats,rows=make_batch(documents)
    # Changing a correction or withdrawing consent invalidates all previous candidates.
    db.execute('DELETE FROM pending WHERE version<>?',(stats['version'] if stats['eligible'] else '',))
    if stats['eligible']:
        db.execute('INSERT OR IGNORE INTO pending VALUES(?,?,datetime("now"))',
                   (stats['version'],json.dumps(rows,ensure_ascii=False)))
    return stats
