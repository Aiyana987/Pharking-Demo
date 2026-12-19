"""Pharking. Loopback workbench with an explicit, opt-in model connection."""
import argparse, base64, csv, io, json, os, socket, sqlite3, threading, time, uuid, webbrowser
from http.client import HTTPConnection
from contextlib import contextmanager
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import engine as eng
import learning
import previews
import model_api

HOME=Path(__file__).resolve().parent
DB=Path(os.environ.get('PHARKING_DB',str(HOME/'.local'/'review.sqlite3')))
ASSETS={'/':'index.html','/ui.css':'ui.css','/ui.js':'ui.js','/imports.js':'imports.js','/graph':'graph.html'}
ASSETS.update({'/models.js':'models.js','/models.css':'models.css'})
def instance_id(database=None):
    return eng.h(str(HOME)+'\n'+str((database or DB).resolve()))[:24]

def same_instance(port,database=None):
    """Only reuse a listening server belonging to this installation and library."""
    sock=HTTPConnection('127.0.0.1',port,timeout=1.5)
    try:
        sock.request('GET','/healthz')
        res=sock.getresponse()
        return res.status==200 and json.loads(res.read(512))=={'app':'Pharking','instance':instance_id(database)}
    except Exception:
        return False
    finally:
        sock.close()
def pack(v):return json.dumps(v,ensure_ascii=False,separators=(',',':'))
def now():return datetime.now().astimezone().isoformat(timespec='seconds')
def uid():return uuid.uuid4().hex[:20]
@contextmanager
def conn(write=False):
    db=sqlite3.connect(DB,timeout=12)
    try:
        if write:db.execute('BEGIN IMMEDIATE')
        yield db
        db.commit()
    except Exception:
        db.rollback();raise
    finally:db.close()
def setup():
    DB.parent.mkdir(parents=True,exist_ok=True)
    with conn() as db:
        db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS docs (id TEXT PRIMARY KEY, doc TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS history(doc TEXT, seq INTEGER, item TEXT, PRIMARY KEY(doc,seq));
        CREATE TABLE IF NOT EXISTS pending(version TEXT PRIMARY KEY,batch TEXT,created TEXT);
        """)
        if db.execute('SELECT count(*) FROM docs').fetchone()[0]==0:
            insert(db,create({'sample':0}))
def get(db,id):
    row=db.execute('SELECT doc FROM docs WHERE id=?',(id,)).fetchone()
    if not row:raise ValueError('没有找到文献，请刷新。')
    return json.loads(row[0])
def docs(db):
    for record, in db.execute('SELECT doc FROM docs ORDER BY rowid DESC'):yield json.loads(record)
def insert(db,d):
    db.execute('INSERT INTO docs VALUES (?,?)',(d['id'],pack(d)))
def validate_text(x,n=150):
    if not isinstance(x,str) or len(x.strip())>n:raise ValueError('输入为空或超过长度限制')
    return x.strip()
def pdf_pages(blob):
    try:
        from pypdf import PdfReader
    except ImportError:raise ValueError('此环境缺少 pypdf，请安装依赖或粘贴文本。')
    try:
        b=base64.b64decode(blob,validate=True)
        if len(b)>8*1024**2 or not b.startswith(b'%PDF'):raise ValueError()
        pdf=PdfReader(io.BytesIO(b))
        if pdf.is_encrypted or len(pdf.pages)>80:raise ValueError()
        pages=[]
        for page in pdf.pages:
            s=(page.extract_text() or '').strip()
            pages.append(s)
            if sum(map(len,pages))>120000:raise ValueError()
        return pages
    except Exception:raise ValueError('PDF 无法读取。请使用 8 MB、80 页、12 万字以内的未加密文字 PDF。')
def create(p):
    source=None
    preview=None
    if 'preview_id' in p:
        if any(key in p for key in ('pdf','text','sample')):
            raise ValueError('请单独确认预览项')
        preview=previews.lookup(p['preview_id'])
        blocks=preview['blocks']
        detected={k:preview[k] for k in ('title','citation','extent','metadata','basis')}
        source=dict(file=preview['name'],format=preview['format'],archive=preview['archive'],
                    sha256=preview['sha256'],detected=detected,warnings=preview['warnings'],
                    incomplete=any(b['error'] for b in blocks),
                    blocks=[{k:b[k] for k in ('location','method','error')} for b in blocks])
        source.update(previews.source_fields(p,dict(name=preview['title'],citation=preview['citation'],
                                                    extent=preview['extent'],incomplete=source['incomplete'])))
    demo='sample' in p
    if demo:
        if type(p['sample'])!=int or not 0<=p['sample']<len(eng.EXAMPLES):raise ValueError('无此样例')
        p=eng.EXAMPLES[p['sample']]
    target=validate_text(p.get('target',''),150)
    scope=p.get('scope','all')
    if scope not in ['all','safety','indication']:raise ValueError('提取范围错误')
    if preview:pages=[b['text'] for b in blocks]
    elif p.get('pdf'):pages=pdf_pages(p['pdf'])
    else:pages=[validate_text(p.get('text',''),120000)]
    if not any(t.strip() for t in pages):raise ValueError('没有读到文字。暂不支持扫描件 OCR，请粘贴可复制的原文。')
    segs=eng.index(pages)
    if preview:
        for s in segs:
            b=blocks[s['page']-1]
            s.update(location=b['location'],method=b['method'])
    if len(segs)>2600:raise ValueError('分句超过 2,600，请按篇拆分。')
    if not segs:raise ValueError('请提供可读文本')
    rows,run=eng.extract(segs,target,scope)
    for r in rows:
        r['status']='pending';r['original']=r['kind']
    src=eng.h(pack(pages))
    demo=demo or any(pages[0].strip()==e['text'].strip() for e in eng.EXAMPLES)
    doc=dict(id=preview['id'] if preview else uid(),source_hash=src,name=source['name'] if source else validate_text(p.get('name','')) or pages[0][:30] or '新文献',
                demo=demo,target=target,scope=scope,created=now(),segs=segs,rows=rows,run=run,rev=0,consent=False,
                pages=len(pages),empty_pages=[i+1 for i,t in enumerate(pages) if not t.strip()])
    if source:
        doc['source']=source
    return doc
def reviewed(d):
    return sum(r['status']!='pending' for r in d['rows'])
def summary(d):
    return {**{k:d[k] for k in ['id','name','demo','created','target','rev']},'n':len(d['rows']),'done':reviewed(d)}
def save(db,d,p,what,before,after):
    if type(p.get('rev'))!=int or p.get('rev')!=d['rev']:raise ValueError('文献在其他页面已更新，请刷新后重试。')
    d['rev']+=1
    event={'seq':d['rev'],'time':now(),'what':what,'before':before,'after':after,'note':validate_text(p.get('note',''),320)}
    db.execute('INSERT INTO history VALUES(?,?,?)',(d['id'],d['rev'],pack(event)))
    db.execute('UPDATE docs SET doc=? WHERE id=?',(pack(d),d['id']))
    learning.stage(db,docs(db))
def manual_ref(d,sid,value,offset=None):
    if type(sid)!=int or not 1<=sid<=len(d['segs']):raise ValueError('请选择有效的证据句')
    seg=d['segs'][sid-1];v=validate_text(value,180)
    if not v:raise ValueError('请填写原文中的药物和目标词')
    a=seg['text'].find(v) if offset is None else offset
    if type(a)!=int or a<0 or seg['text'][a:a+len(v)]!=v:raise ValueError('引文不匹配。请从所选句子逐字复制，保留原文大小写。')
    if offset is None and seg['text'].find(v,a+1)>=0:raise ValueError('同词出现多次，请填写字符起点（从 0 开始）。')
    return eng.span(seg,a,a+len(v))
def mutate(db,p):
    d=get(db,p['doc']);op=p['op']
    if op=='source':
        if d['demo']:
            raise ValueError('模拟样例不可更改来源')
        source=d.setdefault('source',dict(name=d['name'],file='',citation='',extent='范围未注明',
                                         archive=None,format='text',incomplete=bool(d['empty_pages'])))
        before={key:source[key] for key in ('name','citation','extent')}
        update=previews.source_fields(p,source)
        source.update(update)
        d['name']=source['name']
        save(db,d,p,'编辑文献来源',before,update)
        return d['id']
    if op=='compare':
        evidence=p['evidence']
        if not isinstance(evidence,dict):raise ValueError('只接收 JSON 对象。')
        cid=evidence.get('case_id')
        sources=json.loads((HOME/'astudio'/'cases.json').read_text('utf8'))
        if cid not in sources or [s['text'] for s in d['segs']]!=sources[cid]['sentences'] or evidence['target']!=sources[cid]['target']:
            raise ValueError('编号、药名或原文不匹配。请打开对应平台样例。')
        proposed=evidence['items']
        if not isinstance(proposed,list) or not 0<len(proposed)<=25:raise ValueError('缺少有效的 items。')
        result=[]
        for item in proposed:
            term=validate_text(item['term'],90)
            if not term or term not in d['segs'][1]['text'] or item['status'] not in ('event','negated','unclear'):raise ValueError('请逐字引用起始句中的目标词和有效状态。')
            refs=item['evidence']
            if not isinstance(refs,list) or not 1<=len(refs)<=6:raise ValueError('evidence 需包含引文数组。')
            for ref in refs:
                sid=ref['sid'];q=validate_text(ref['quote'],300)
                if not q or type(sid)!=int or not 1<=sid<=len(d['segs']) or q not in d['segs'][sid-1]['text']:
                    raise ValueError('平台引文与原文不匹配，已拦截。')
            if not any(x['sid']==2 and term in x['quote'] for x in refs):raise ValueError('缺少目标词所在引文。')
            if item['status']=='event' and not any(evidence['target'] in x['quote'] for x in refs):raise ValueError('事件缺少目标药物引文。')
            result.append(dict(term=term,kind=item['status'],reason=validate_text(item['reason'],320),refs=refs))
        update={'case_id':cid,'items':result,'provenance':'manual import, authenticity unverified'}
        old=d.get('external');d['external']=update
        save(db,d,p,'导入平台对照',old,update)
        return d['id']
    if op=='consent':
        if p.get('allow') and d.get('source',{}).get('incomplete'):
            raise ValueError('存在未读内容，不能作为整篇复核记录入池')
        if d['demo'] or d['scope']!='all':raise ValueError('样例或部分范围提取不可入池')
        new=p.get('allow') is True
        if new and (not d['rows'] or reviewed(d)<len(d['rows'])):raise ValueError('请完成整篇复核，再确认许可。')
        old=d['consent'];d['consent']=new
        save(db,d,p,'加入本地候选池' if new else '撤销入池',old,new)
        return d['id']
    kind=p.get('kind','unclear')
    if kind not in eng.LABELS:raise ValueError('无效的分类')
    if op=='add':
        drug=manual_ref(d,p['ds'],p['drug'],p.get('da'));term=manual_ref(d,p['ts'],p['term'],p.get('ta'))
        if drug['sid']==term['sid'] and max(drug['a'],term['a'])<min(drug['b'],term['b']): raise ValueError('药名和字段区间不能重叠。')
        if any(r['drug']==drug and r['term']==term for r in d['rows']):raise ValueError('该条记录已存在，请在原条目上修改。')
        new=dict(id=uid(),drug=drug,term=term,kind=kind,original='',reason='人工补录',manual=True,
                 caution='跨句证据' if term['sid']!=drug['sid'] else '',status='corrected')
        new['review_note']=validate_text(p.get('note',''),320)
        d['rows'].append(new);d['consent']=False
        save(db,d,p,'补录',None,new)
    else:
        r=next((r for r in d['rows'] if r['id']==p.get('row')),None)
        if not r:raise ValueError('条目已变更。')
        before=r.copy()
        if op in ('edit','ignore'):r['review_note']=validate_text(p.get('note',''),320)
        if op=='edit':
            r['kind']=kind
            r['status']='corrected' if kind!=r['original'] or r['manual'] else 'confirmed'
        elif op=='ignore':r['status']='ignored'
        elif op=='reset':
            r['kind']=r['original'] or r['kind'];r['status']='pending';r['review_note']=''
        elif op=='undo':
            prev=next((e for e in history(db,d['id']) if isinstance(e['after'],dict) and e['after'].get('id')==r['id']),None)
            if not prev:raise ValueError('没有可撤回的记录。')
            if prev['before'] is None:r['status']='ignored'
            else:r.clear();r.update(prev['before'])
        else:raise ValueError('无效动作')
        d['consent']=False
        save(db,d,p,{'edit':'改判' if r['kind']!=before['kind'] else '复核','reset':'重开','ignore':'排除','undo':'撤回'}[op],before,r)
    return d['id']
def history(db,id):
    return [json.loads(s) for s, in db.execute('SELECT item FROM history WHERE doc=? ORDER BY seq DESC',(id,))]
def state(db,id=None):
    all_docs=list(docs(db))
    d=get(db,id) if id else all_docs[0]
    stats,_=learning.make_batch(all_docs)
    return {'doc':d,'library':[summary(x) for x in all_docs],'history':history(db,d['id']),
            'hints':learning.reference_hints(d,all_docs),
            'samples':[x['name'] for x in eng.EXAMPLES],'stats':stats,
            'preflight':json.loads((eng.tagger.PATH.parent/'preflight.json').read_text('utf8')),
            'metrics':json.loads((eng.tagger.PATH.parent/'metrics.json').read_text('utf8'))}
def table(d):
    out=io.StringIO(newline='');writer=csv.writer(out)
    def write(vals):
        src=d.get('source')
        if src:
            if vals[0]=='文献' and vals[1]=='演示样例':
                vals+=['文件名','ZIP 来源','文件指纹','文献出处','原文范围','药物原件位置','药物识别方式','字段原件位置','字段识别方式','导入提醒']
            else:
                def origin(i):
                    blocks=src.get('blocks',[])
                    if type(i)!=int or not 1<=i<=len(blocks):return ['','']
                    b=blocks[i-1]
                    return [b['location'],b['method']]
                vals+=[src.get('file',''),src.get('archive') or '',src.get('sha256',''),src.get('citation',''),
                       src.get('extent',''),*origin(vals[10]),*origin(vals[15]),' / '.join(src.get('warnings',[])[:8])]
        writer.writerow([("'"+v if isinstance(v,str) and v.lstrip().startswith(('=','+','-','@')) else v) for v in vals])
    write(['文献','演示样例','内容指纹','记录ID','药名','字段','初判','复核分类','复核状态','提示','药物页','药物句','药物起点','药物终点','药物原句','字段页','字段句','字段起点','字段终点','字段原句','复核理由'])
    for r in d['rows']:
        refs=[]
        for ref in (r['drug'],r['term']):
            eng.verify(ref,d['segs'])
            s=d['segs'][ref['sid']-1];refs.extend([s['page'],s['id'],ref['a'],ref['b'],s['text']])
        write([d['name'],d['demo'],d['source_hash'],r['id'],r['drug']['text'],r['term']['text'],eng.LABELS.get(r['original'],'手工'),
               eng.LABELS[r['kind']],r['status'],r['caution'] or r['reason'],*refs,r.get('review_note','')])
    for i,note in d['run']['notes']:
        s=d['segs'][i-1]
        write([d['name'],d['demo'],d['source_hash'],'','','','','','source_note',note,'','','','','',s['page'],i,'','',s['text'],''])
    for num in d['empty_pages']:
        blocks=d.get('source',{}).get('blocks',[])
        reason=blocks[num-1]['error'] if num<=len(blocks) else '无可提取文本'
        write([d['name'],d['demo'],d['source_hash'],'','','','','','empty_page',reason,'','','','','',num,'','','','',''])
    if d['run']['note_total']>len(d['run']['notes']):
        write([d['name'],d['demo'],d['source_hash'],'','','','','','truncated','覆盖提示仅含前 250 条，请核对全文']+['']*11)
    return out.getvalue().encode('utf-8-sig')
def snapshot(db,version):
    row=db.execute('SELECT batch FROM pending WHERE version=?',(version,)).fetchone()
    if not row:raise ValueError('当前快照不可用或已撤销')
    return ''.join(pack(x['data'])+'\n' for x in json.loads(row[0])).encode()
@contextmanager
def model_database(http, *, write=False):
    """Keep both local review libraries and the temporary rehearsal isolated."""
    if not hasattr(http, 'database'):
        with conn(write) as db:
            yield db
        return
    from harness import review_store
    path=http.database
    db=sqlite3.connect(path, timeout=12, uri=isinstance(path,str) and path.startswith('file:'))
    try:
        if write:
            with review_store.transaction(db):
                yield db
                review_store.trigger.reconcile(db,list(docs(db)))
        else:
            yield db
    finally:
        db.close()


def model_action(http, p):
    if type(p)!=dict or p.get('consent') is not True:
        raise model_api.ModelError('请先确认本次操作。')
    action=p.get('action')
    if action=='test':
        events,tokens=model_api.complete(p,model_api.SAMPLE)
        return dict(events=len(events),tokens=tokens)
    if action=='save':
        with model_database(http, write=True) as db:
            doc=get(db,p['doc'])
            rows=http.model_drafts.take(doc,p.get('ticket'))
            if len(doc['rows'])+len(rows)>800:
                raise model_api.ModelError('本篇将超过 800 项，请缩小范围。')
            for row in rows:
                eng.verify(row['drug'],doc['segs'])
                eng.verify(row['term'],doc['segs'])
            doc['rows'].extend(rows)
            doc['consent']=False
            save(db,doc,{'rev':doc['rev']},'模型建议加入待复核',None,
                 dict(model=rows[0]['source_model'],candidates=[r['id'] for r in rows]))
            return dict(added=len(rows),first=rows[0]['id'])
    if action!='extract':
        raise model_api.ModelError('不支持此操作。')
    with model_database(http) as db:
        doc=get(db,p['doc'])
    parts,q=model_api.selection(doc,p)
    # No transaction is held across the request. The receipt binds the result to this revision.
    events,tokens=model_api.complete(p,q)
    report,rows=model_api.proposals(doc,parts,events,p['model'])
    ticket=http.model_drafts.issue(doc,rows) if rows else None
    return dict(items=report,tokens=tokens,ticket=ticket,count=len(rows))


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def reply(self,b,ctype='application/json; charset=utf-8',status=200,file=None):
        if not isinstance(b,bytes):b=pack(b).encode()
        self.send_response(status)
        self.send_header('Content-Type',ctype)
        self.send_header('Content-Length',str(len(b)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; object-src 'none'; base-uri 'none'; style-src 'self' 'unsafe-inline'; script-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'; connect-src 'self'")
        if file:self.send_header('Content-Disposition',f'attachment; filename="{file}"')
        self.end_headers();self.wfile.write(b)
    def allow(self,landing=False):
        port=self.server.server_port
        host=self.headers.get('Host','')
        if host not in [f'127.0.0.1:{port}',f'localhost:{port}']:return False
        # A link from a different site can open the static shell, never the data endpoints.
        if landing and self.headers.get('Sec-Fetch-Mode')=='navigate' and self.headers.get('Sec-Fetch-Dest')=='document':
            return True
        return self.headers.get('Origin','http://'+host)=='http://'+host and self.headers.get('Sec-Fetch-Site','none')!='cross-site'
    def do_PATCH(self):
        if (not self.allow() or self.path!='/model' or self.headers.get_content_type()!='application/json'
                or self.headers.get('Origin')!='http://'+self.headers.get('Host','')):
            return self.reply({},status=403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=32768:
                raise model_api.ModelError('请求过长。')
            payload=model_api.parse(self.rfile.read(n).decode('utf8'))
            result=model_action(self.server,payload)
        except model_api.ModelError as exc:
            return self.reply(dict(error=str(exc)),status=400)
        except (TypeError,ValueError,KeyError,RecursionError):
            return self.reply(dict(error='请检查所选文献、输入参数或刷新页面。'),status=400)
        except Exception:
            return self.reply(dict(error='模型操作未完成。请核对当前记录，未自动重试。'),status=500)
        return self.reply(result)
    def do_GET(self):
        path=urlsplit(self.path).path
        if not self.allow(landing=path in ('/','/graph')):return self.reply({},status=403)
        if path=='/healthz':return self.reply({'app':'Pharking','instance':instance_id()})
        if path in ASSETS:
            f=HOME/'web'/ASSETS[path]
            if f.is_file():return self.reply(f.read_bytes(),{'.css':'text/css','.js':'text/javascript','.html':'text/html'}[f.suffix]+'; charset=utf-8')
        if path.startswith('/feedback/'):
            version=path[10:]
            with conn() as db:
                try:blob=snapshot(db,version)
                except ValueError:return self.reply({},status=404)
            return self.reply(blob,'application/x-ndjson',file='local-candidate-'+version+'.jsonl')
        if path.startswith('/export/'):
            with conn() as db:
                id,_,ext=path[8:].partition('.')
                try:d=get(db,id)
                except ValueError:return self.reply({},status=404)
                if ext=='csv':return self.reply(table(d),'text/csv; charset=utf-8',file='pharking-'+id+'.csv')
                if ext=='json':return self.reply({'document':d,'history':history(db,id)},file='pharking-'+id+'.json')
        return self.reply({},status=404)
    def do_POST(self):
        if not self.allow() or self.path!='/api' or self.headers.get_content_type()!='application/json':
            return self.reply({},status=403)
        try:
            n=int(self.headers.get('Content-Length','0'))
            if not 0<n<=12*1024**2:raise ValueError('内容过大，请拆分')
            p=json.loads(self.rfile.read(n))
            op=p['op']
            if op=='preview':
                return self.reply(previews.preview(p))
            new=create(p) if op=='create' else None
            with conn(op!='read') as db:
                if new:
                    id=new['id']
                    if not db.execute('SELECT 1 FROM docs WHERE id=?',(id,)).fetchone():
                        insert(db,new)
                elif op=='read':id=p.get('doc')
                else:id=mutate(db,p)
                result=state(db,id)
            self.reply(result)
        except (ValueError,TypeError,KeyError,IndexError,AttributeError) as err:
            self.reply({'error':str(err) if type(err)==ValueError else '请求格式错误'},status=400)
        except Exception:
            import traceback;traceback.print_exc()
            self.reply({'error':'处理未完成，原有复核记录保留。请检查本地终端。'},status=500)
class LocalServer(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR can bind two active listeners to one port.
    allow_reuse_address=os.name!='nt'
    def server_bind(self):
        self.model_drafts=model_api.Drafts()
        if os.name=='nt':
            self.socket.setsockopt(socket.SOL_SOCKET,socket.SO_EXCLUSIVEADDRUSE,1)
        super().server_bind()

def start(port,open_browser):
    url='http://127.0.0.1:'+str(port)+'/'
    try:
        http=LocalServer(('127.0.0.1',port),Handler)
    except OSError:
        if not open_browser or not port:raise
        if same_instance(port):
            print('Pharking | already running at',url,flush=True)
            webbrowser.open(url)
            return
        print('Port',port,'is in use. Starting a separate local instance.',flush=True)
        http=LocalServer(('127.0.0.1',0),Handler)
    with http:
        setup()
        url='http://127.0.0.1:'+str(http.server_port)+'/'
        print('Pharking |',url,'| Ctrl+C to stop',flush=True)
        if open_browser:threading.Timer(.45,webbrowser.open,args=(url,)).start()
        try:http.serve_forever()
        except KeyboardInterrupt:pass

if __name__=='__main__':
    ap=argparse.ArgumentParser()
    ap.add_argument('--port',type=int,default=19426)
    ap.add_argument('--open',action='store_true')
    a=ap.parse_args()
    start(a.port,a.open)
