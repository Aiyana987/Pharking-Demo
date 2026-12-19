"""Source spans are immutable. Everything here is a text-level proposal for review."""
import re
from hashlib import sha256
from functools import lru_cache
from collections import Counter
import tagger

LABELS={'indication':'用药原因','event':'事件线索','negated':'明确否定','unclear':'待补证据'}
# Explicit examples are evidence of a text mention, not of a real observation.
# Scope this guard to the sentence. Leave ambiguous adjacent material for review.
EXAMPLE_CONTEXT = re.compile(
    r'(?:问卷|访谈提纲|调查表)(?:中的?|的)?(?:举例|例句|示例|范例)|'
    r'(?:虚构|模拟|假设)(?:的)?(?:情景|场景|病例|案例)|'
    r'\b(?:fictional|hypothetical|simulated)\s+(?:patient|case|scenario|example|vignette)\b|'
    r'\b(?:questionnaire|survey)\s+(?:example|template|item)\b', re.I)
NON_ENTITY = re.compile(r'(?:denied|denies|deny|denying|without|absent|neither|never|not|hypothetical|fictional|simulated)', re.I)
EXAMPLES=[
    {'name':'用药记录中的症状与否定', 'target':'阿莫西林','text':
     '患者因肺炎开始口服阿莫西林。\n给药两天后，患者出现皮疹，未出现呼吸困难或头晕。\n停药后皮疹逐渐消退。\n既往病史中提及头痛，与本次治疗的时间关系不清。'},
    {'name':'A patient on amoxicillin','target':'amoxicillin','text':
     'A 46-year-old woman was prescribed amoxicillin for pneumonia.\nTwo days later, she developed a rash. She denied nausea and vomiting.\nThe patient also reported dizziness, but the timing was unclear.'},
    {'name':'联合用药与不同患者','target':'','text':
     '患者甲因头痛服用了药物 A。服药后出现恶心，但未出现皮疹。\n患者乙联合应用药物 B 和药物 C 后出现头晕。现有记录无法区分两药与头晕的关系。'},
    {'name':'Multiple findings in one sentence','target':'ziprasidone','text':
     'A patient being treated with ziprasidone for bipolar depression developed severe akathisia. The patient did not report headache.'}
]
EXAMPLES.append({'name':'两位患者的用药归属','target':'阿莫西林',
                 'text':'患者甲曾经使用阿莫西林。\n患者乙报告皮疹，否认恶心。\n病历没有提供患者乙的用药信息。'})
EXAMPLES.extend([
    {'name':'反馈演练 ① · 问卷例句','target':'阿莫西林','text':'患者使用阿莫西林后出现皮疹。\n以上文字摘自研究的随访问卷范例，未记录真实病例。'},
    {'name':'反馈演练 ② · 新材料','target':'阿莫西林','text':'患者使用阿莫西林后出现轻微皮疹。\n这句话来自访谈提纲中的虚构情景。'}
])
# Small local vocabularies augment explicit targets; the English tagger supplies open vocabulary candidates.
DRUGS='阿莫西林|阿司匹林|布洛芬|对乙酰氨基酚|二甲双胍|奥美拉唑|青霉素|阿奇霉素|华法林|头孢曲松|氯吡格雷|胰岛素|利伐沙班|氨氯地平|齐拉西酮|西替利嗪|左氧氟沙星|泼尼松|地塞米松|卡马西平|甲氨蝶呤|万古霉素|环丙沙星|多西环素|氟西汀|氯氮平|aspirin|ibuprofen|amoxicillin|metformin|acetaminophen|paracetamol|penicillin|warfarin|insulin|azathioprine|ziprasidone'
TERMS='过敏性休克|过敏反应|斑丘疹|荨麻疹|瘙痒|皮疹|呼吸困难|静坐不能|偏头痛|头痛|头晕|眩晕|恶心|呕吐|腹痛|腹泻|胃痛|胃肠道出血|消化道出血|出血|发热|发烧|高热|咳嗽|胸痛|胸闷|心悸|水肿|乏力|嗜睡|失眠|低血压|高血压|低血糖|糖尿病|肺炎|支气管炎|双相抑郁|抑郁症|抑郁|肝功能异常|肾功能异常|肝损伤|肾损伤|中性粒细胞减少|血小板减少|癫痫|贫血|感染|背痛|关节痛|心力衰竭|rash|nausea|vomiting|headache|migraine|dizziness|akathisia|bipolar depression|depression|pneumonia|fever|dyspnea|diarrhea|anaphylaxis|urticaria|bleeding|hypotension|hypertension|fatigue|chest pain|cough|insomnia|diabetes|epilepsy|pruritus'
NEG=r'未见|未发生|未出现|否认|没有|无明显|不伴|未报告|(?:^|[，、； ])无|\b(?:no|not|never|without|denie[sd]|absent|neither)\b'
UNCERTAIN=r'不能排除|未排除|无法排除|不排除|尚不明确|可能|疑似|不清|既往|家族史|尚不能|无从判断|未明确|无法确定|背景介绍|有研究|风险|如出现|若出现|可引起|\b(?:possible|possibly|unclear|uncertain|suspected|could|might|risk|history of|can cause|may|if|whether)\b|not ruled out|cannot rule out'
PATIENT_CHANGE=r'另一(?:名|位)?患者|患者[甲乙丙丁一二三四1234AB]|第[二三四]例|另一例|家属|母亲|父亲|其子|(?:another|second|other) patient|patient [12AB]\b|mother|father|sister|brother'
def h(s):return sha256(s.encode()).hexdigest()

def index(pages):
    items=[]
    for p,page in enumerate(pages,1):
        for m in re.finditer(r'.+?(?:[。！？!?]+|\.(?=\s|$)|\n+|$)',page,re.S):
            s=m.group().strip()
            if not s:continue
            a=m.start()+len(m.group())-len(m.group().lstrip())
            for j in range(0,len(s),900):
                t=s[j:j+900]
                items.append(dict(id=len(items)+1,page=p,text=t,start=a+j,hash=h(t),fragment=len(s)>900))
    return items

def words(pattern,text):
    return [(m.start(),m.end(),m.group()) for m in re.finditer(pattern,text,re.I)]
def vocab(s):
    return '|'.join((r'(?<![A-Za-z])'+re.escape(x)+r'(?![A-Za-z])' if x.isascii() else re.escape(x))
                    for x in sorted(s.split('|'),key=len,reverse=True))
DR=re.compile(vocab(DRUGS)+r'|(?:药物?|制剂)\s*[A-Z甲乙丙丁](?![a-z])|\bdrug\s+[A-Z]\b',re.I)
TE=re.compile(vocab(TERMS),re.I)
def disjoint(arr,a,b):return all(b<=x or a>=y for x,y,*_ in arr)
def add(arr,a,b,s):
    if a>=0 and b>a and disjoint(arr,a,b):arr.append((a,b,s[a:b]))
def locate(s,term):
    pat=re.escape(term)
    if term.isascii():pat=r'(?<![a-zA-Z])'+pat+r'(?![a-zA-Z])'
    return words(pat,s)
@lru_cache(maxsize=1)
def model():return tagger.load()

def mentions(s,targets):
    drugs=[];terms=[];used=False
    for t in targets:
        for a,b,_ in locate(s,t):add(drugs,a,b,s)
    for m in DR.finditer(s):add(drugs,m.start(),m.end(),s)
    for m in TE.finditer(s):
        if disjoint(drugs,m.start(),m.end()):terms.append((m.start(),m.end(),m.group(),''))
    if re.search(r'[A-Za-z]{3}',s):
        used=True
        for k,a,b in tagger.predict(s,model()):
            v=s[a:b]
            if NON_ENTITY.fullmatch(v):continue
            if len(v)<3 or re.fullmatch(r'(severe|acute|mild|new|medical|therapy|patient|treatment|case|this|reported|drug|was|were|after|daily|developed|patients|given|days|later|effects|side effects|mg|oral|following|administration|dose|there|adverse|took|reaction|diagnosis|women|man|woman|child|treated|either|both|and|the|medication)',v,re.I):continue
            if k=='D':
                if disjoint(terms,a,b):add(drugs,a,b,s)
            elif disjoint(drugs,a,b) and disjoint(terms,a,b):
                terms.append((a,b,v,k))
    if re.search('[一-龥]',s):
        if not drugs:
            for m in re.finditer(r'(?:服用|接受|口服|应用|注射|给予|使用)(?:了)?([\u4e00-\u9fff]{2,11}?)(?=治疗|后|[，。；、\d\s]|$)',s):
                if not re.fullmatch(r'(?:持续|连续|约|第)?[一二两三四五六七八九十百数半几多]+(?:个)?(?:分钟|小时|日|天|周|月|年|次|片|粒|疗程)(?:余|左右)?|本药|此药|该药|上述药物|药物|药品',m[1]) and disjoint(terms,*m.span(1)):
                    add(drugs,*m.span(1),s)
        for m in re.finditer(r'(出现|发生|主诉|伴有|否认|用于治疗|缓解|因)([\u4e00-\u9fff]{2,10}?)(?=开始|服用|入院|接受|[，。；、]|$)',s):
            a,b=m.span(2)
            if disjoint(drugs+terms,a,b) and not re.search('患者|服药|上述|不清|治疗|症状|病史',m[2]):
                terms.append((a,b,s[a:b],'I' if m[1] in ('因','用于治疗','缓解') else ''))
    return sorted(drugs),sorted(terms),used

def classify(s,a,b,hint):
    before=s[:a];after=s[b:]
    left=re.split(r'[,;，；。]|\bbut\b|但是|然而|但',before,flags=re.I)[-1]
    clause=left+s[a:b]+re.split('[，；。;,]',after)[0]
    if re.search(r'不能排除|无法排除|不排除|未排除|不能确定|not ruled out|cannot rule out|not excluded|未必',clause,re.I):
        return 'unclear','含推测或未排除'
    if re.search(NEG,left[-52:],re.I) or re.search(r'(?:后|亦|均|仍|并|未发现|患者)无(?:明显)?$',left) or re.match(r'\s*(?:was |were )?(?:absent|denied|not observed|未发生|未出现)',after,re.I):
        return 'negated','原文明确否定，不能计作已发生'
    if re.search(r'既往|病史显示|曾出现|以往|previously|prior history|past medical history',s,re.I):
        return 'unclear','既往记录，需核对所属治疗时段'
    if re.search(UNCERTAIN,clause,re.I) or re.search(r'时间.{0,5}不清|timing.{0,10}unclear|attribution.{0,8}unclear|背景|综述|未说明',s,re.I):
        return 'unclear','既往、背景或归属不清'
    if re.search(r'因(?:患有|患)?(?:持续性|严重|慢性)?$|用于(?:缓解|治疗)?$|(?:缓解|治疗|针对|控制)$|\b(?:for|to treat|to relieve|due to|because of)(?:\s+[\w-]+){0,2}\s*$',left,re.I) or re.match(r'患者.{0,10}(?:服用|治疗)',after) or hint=='I':
        return 'indication','治疗目的或用药背景'
    if re.search(r'出现|发生|伴有|引起|导致|主诉|不良反应|药后|用药期间|给药后|\b(develop\w*|experienc\w*|report\w*|onset|induced|after|following|associated|presented|during|complained)\b',s,re.I) or hint=='E':
        return 'event','原文提及事件，因果待判'
    return 'unclear','缺少事件或用药语境'

def span(seg,a,b):
    text=seg['text'][a:b]
    if not (0<=a<b<=len(seg['text'])) or h(seg['text'])!=seg['hash']: raise ValueError('引文或版本失配')
    return {'sid':seg['id'],'a':a,'b':b,'text':text}
def verify(ref,segs):
    i=ref['sid']
    if type(i)!=int or i<1 or i>len(segs):raise ValueError('无效来源句号')
    if span(segs[i-1],ref['a'],ref['b'])!=ref:raise ValueError('引文和原文不一致')

def extract(segs,target,scope='all'):
    """Local, bounded controller. No execution of source text or external calls."""
    targets=[t.strip() for t in re.split('[,，;；、]',target) if t.strip()]
    seen={t.casefold() for t in targets}
    rows=[];traces=[];memo={};notes=[];count=Counter()
    def log(s,tool,why):
        count[tool]+=1
        if len(traces)<500:traces.append({'sid':s['id'],'tool':tool,'why':why})
    def read(i):
        if i not in memo:
            s=segs[i];memo[i]=mentions(s['text'],targets)
            d,t,m=memo[i]
            log(s,'scan',('CPU 词段模型 + 规则' if m else '目标词与中文规则')+f' · {len(d)} 个候选药名，{len(t)} 个候选字段')
        return memo[i]
    for i,seg in enumerate(segs):
        s=seg['text'];d,t,_=read(i)
        if not t:
            if d:notes.append((seg['id'],'有药名但未找到目标字段'))
            continue
        source=seg;reason=''
        if not d and i and segs[i-1]['page']==seg['page']:
            prev=segs[i-1];pd=read(i-1)[0]
            if not pd and i>1 and segs[i-2]['page']==seg['page'] and not re.search(PATIENT_CHANGE,prev['text'],re.I):
                prev=segs[i-2];pd=read(i-2)[0]
            if pd and not re.search(PATIENT_CHANGE,s,re.I):
                d=pd;source=prev
                log(seg,'read_context',f'本句无药名，回读 S{prev["id"]:02}。跨句关联须复核')
                reason='跨句候选，需核对是否同一人'
            elif pd:log(seg,'abstain','检测到主体切换，停止沿用上一句药名')
        if not d:
            notes.append((seg['id'],'找到目标词但缺少可归属的药物'));continue
        names={x[2].casefold() for x in d}
        if targets and not seen&names:
            log(seg,'filter','未命中指定药名，保留原文');continue
        if len(d)*len(t)>60:
            notes.append((seg['id'],'候选组合过多，待人工拆分'));continue
        example_context = EXAMPLE_CONTEXT.search(s)
        for x,y,drug in d:
            if seen and drug.casefold() not in seen:continue
            for a,b,term,hint in t:
                kind,why=classify(s,a,b,hint)
                caution=reason
                if len(names)>1 or len(re.findall(PATIENT_CHANGE,s,re.I))>1 or re.search(r'母亲|父亲|家属|mother|father|sister|brother',s,re.I):
                    caution='多药或主体不清，候选连接需逐项核对'
                    if kind!='negated':kind='unclear'
                if seg['fragment']:kind='unclear';caution='长句已分片，需补读'
                if example_context:
                    kind='unclear'
                    why='同句有示例或模拟情景标记，需核对是否实际发生'
                    caution='；'.join(v for v in (caution,'示例语境，待人工确认') if v)
                if scope=='safety' and kind=='indication':continue
                if scope=='indication' and kind not in ('indication','unclear'):continue
                dr=span(source,x,y);ev=span(seg,a,b)
                verify(dr,segs);verify(ev,segs)
                key=(dr['sid'],dr['a'],ev['sid'],ev['a'])
                rows.append({'id':h(str(key))[:16],'drug':dr,'term':ev,'kind':kind,'reason':why,'caution':caution,'manual':False})
                log(seg,'verify_span',f'{drug} × {term} · 原文定位通过 · {LABELS[kind]}')
        if len(rows)>800:raise ValueError('候选超过 800 项，请缩小药名范围或分篇处理。')
    if not rows:notes.insert(0,(1,'未匹配到候选。请检查目标药名、语言或手工补漏。'))
    return rows,dict(log=traces,counts=count,notes=notes[:250],note_total=len(notes))
