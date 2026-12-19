'use strict';
const $=s=>document.querySelector(s);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const labels={indication:'用药原因',event:'事件线索',negated:'明确否定',unclear:'待补证据'};
const states={pending:'待复核',confirmed:'已确认',corrected:'已修订',ignored:'已排除'};
let data,d,view='review',active,filter='all',busy=false,toastTimer;
const ic=(k)=>'<span class="glyph"><svg width="19" height="19" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="'+({
  file:'M5 3h9l5 5v13H5z M14 3v6h5 M9 13h6 M9 17h4',
  list:'M9 5h12M9 12h12M9 19h12M3 4l1 1 2-2M3 11l1 1 2-2M3 18l1 1 2-2',
  library:'M3 4h4v16H3z M10 4h3v16h-3z M16 5l3-1 3 15-3 1z',
  export:'M12 3v12m-5-5 5 5 5-5M4 16v5h16v-5',
  add:'M12 4v16M4 12h16',history:'M4 6v5h5 M4 11a8 8 0 1 1 1 5 M12 7v5l3 2'
})[k]+'"/></svg></span>';
const btn=(op,s,c='',x='')=>'<button type="button" class="'+c+'" data-op="'+op+'" '+x+'>'+s+'</button>';
const tag=(s,cl='')=>'<span class="tag '+cl+'">'+esc(s)+'</span>';
const head=(s,t='')=>'<div class="head row"><h2>'+s+'</h2>'+t+'</div>';
const sid=i=>'S'+String(i).padStart(2,'0');
const nowRow=()=>d.rows.find(r=>r.id===active);
const done=()=>d.rows.filter(r=>r.status!=='pending').length;
function toast(s){
 let t=$('#toast');t.textContent=s;t.className='show';clearTimeout(toastTimer);toastTimer=setTimeout(()=>t.className='',3000)
}
function modal(title,s){
 $('#dialog').innerHTML=head(esc(title),btn('close','关闭','sm'))+'<div class="pad"><div id="error" role="alert" class="err"></div>'+s+'</div>';
 if(!$('#modal').open)$('#modal').showModal();
}
async function api(p){
 if(busy)throw Error('正在处理上一条操作');busy=true;
 try{
 const r=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({doc:d?.id,rev:d?.rev,...p})});
 const a=await r.json();if(!r.ok)throw Error(a.error||'服务返回错误');
 data=a;d=a.doc;
 }finally{busy=false}
}
function err(e){
 if($('#modal').open)$('#error').textContent=e.message;
 else if(!d)$('#main').textContent='未能打开本地服务。'+e.message;
 else toast(e.message)
}
function scrollToSelected(){
 const item=$('.item.sel'),line=$('.sent.active');
 for(const el of [item,line])if(el){
   const p=el.parentElement,delta=el.getBoundingClientRect().top-p.getBoundingClientRect().top;
   if(delta<0||delta+el.offsetHeight>p.clientHeight)p.scrollTop+=delta-12;
 }
}
function render(){
 document.querySelectorAll('nav button').forEach(b=>b.classList.toggle('on',b.dataset.op===view));
 $('#main').innerHTML=view==='review'?review():view==='learning'?learning():platform();
 if(view==='review')scrollToSelected()
}
function ranges(s,r){
 if(!r)return esc(s.text);
 const arr=[r.drug,r.term].filter(f=>f.sid===s.id).sort((a,b)=>a.a-b.a);
 let x=Array.from(s.text),start=0,out='';
 for(let f of arr){
   out+=esc(x.slice(start,f.a).join(''))+'<mark class="'+(f===r.drug?'drug':'focus')+'">'+esc(f.text)+'</mark>';
   start=f.b
 }return out+esc(x.slice(start).join(''))
}
function sourcePanel(r){
 let p=0;
 return '<div class="box">'+head(ic('file')+'原文证据','<span class="sub">'+d.pages+(d.source?' 区块　':' 页　')+d.segs.length+' 句</span>')+
 '<div class="legend"><span><b style="background:#9cdfc8"></b>药物</span><span><b style="background:#ffc39f"></b>当前字段</span><span style="margin-left:auto">'+(r?'证据 '+[...new Set([sid(r.drug.sid),sid(r.term.sid)])].join(' · '):'选择记录定位原文')+'</span></div>'+
 '<div class="source">'+d.segs.map(s=>{
  const newpage=p!==s.page&&(s.location||d.pages>1)?'<div class="page">'+esc(s.location||'PAGE '+s.page)+(s.method==='ocr'?' · OCR 待校对':'')+'</div>':'';p=s.page;
  return newpage+'<div class="sent '+(r&&(s.id===r.drug.sid||s.id===r.term.sid)?'active':'')+'" id="s'+s.id+'"><span class="sid">'+sid(s.id)+'</span><span class="text">'+ranges(s,r)+'</span></div>'
 }).join('')+'</div>'+
 '<div class="row bottom wrap">'+btn('log','查看执行轨迹 ↗','linebtn')+'<span class="mono quiet">DOC / '+esc(d.source_hash.slice(0,10))+'</span></div></div>'+
 (d.source?.warnings?.length?'<details class="callout warn"><summary>导入提醒 · '+d.source.warnings.length+'</summary>'+d.source.warnings.map(x=>'<p>'+esc(x)+'</p>').join('')+'</details>':'')+
 (d.empty_pages.length?'<div class="callout warn">未提取到文字的区块：'+d.empty_pages.join('、')+'。请核实扫描件。</div>':'')+
 (d.run.note_total?'<div class="callout warn" style="margin-top:13px">'+btn('notes','还有 '+d.run.note_total+' 条原文提示待检查 →','linebtn')+'<div>可能包含漏提、主体变化或上下文不足的线索。</div></div>':'')
}
function match(r,f){return f==='all'||(f==='pending'&&r.status==='pending')||(f==='done'&&r.status!=='pending')||(f==='risk'&&(r.caution||r.kind==='unclear'))}
function options(kind){return Object.entries(labels).map(([k,v])=>'<option value="'+k+'" '+(kind===k?'selected':'')+'>'+v+'</option>').join('')}
function item(r){
 const sel=r.id===active;
 const h=data.hints?.[r.id];
 const prior=h?(h.excluded?'排除该项':labels[h.kind]):'';
 return '<div class="item '+(sel?'sel':'')+'" data-id="'+r.id+'"><div class="row">'+
 '<button class="btnitem" data-op="select" type="button"><span class="dr">'+esc(r.drug.text)+'</span><span class="arrow">→</span><b class="term">'+esc(r.term.text)+'</b></button>'+
 tag(labels[r.kind],r.kind)+tag(states[r.status],r.status==='pending'?'pending':'ok')+'</div>'+
 '<div class="sub"><span class="sid">'+sid(r.term.sid)+'</span>　'+esc(r.status==='ignored'?'保留排除记录，导出含状态':r.manual?'人工补录':(r.original!==r.kind?'原判为'+labels[r.original]+' · 已人工改判':r.reason))+'</div>'+
 (h?(sel?'<div class="callout memory"><span>'+(d.demo?'模拟反馈':'历史修订')+' · 上次选了「'+prior+'」</span><p>'+esc(h.text)+'</p>同药同词，原句字组重合 '+h.similarity+'%，请核对当前上下文。'+btn('prior','查看旧记录 ↗','linebtn')+'</div>':'<div class="sub">有相似修订，点击查看</div>'):'')+
 (sel?((r.caution?'<div class="sub" style="color:#a04a16">注意 · '+esc(r.caution)+'</div>':'')+
 (h?.note?'<p class="sub">上次理由　'+esc(h.note)+'</p>':'')+
 '<input id="reviewNote" aria-label="复核理由" style="width:100%;margin-top:8px" maxlength="320" placeholder="复核理由（可选），可供下次查阅" value="'+esc(r.review_note||'')+'">'+
 '<div class="edit"><select id="kind" aria-label="修改分类">'+options(r.kind)+'</select>'+
 btn('edit',r.status==='ignored'?'恢复并确认':'确认并继续','pri')+
 (r.status!=='ignored'?btn('ignore','排除'):'')+(r.status!=='pending'?btn('undo','撤回','linebtn'):'')+'</div>'):'')+'</div>'
}
function review(){
 if(!nowRow()||!match(nowRow(),filter))active=d.rows.find(r=>match(r,filter))?.id;
 const r=nowRow(),n=d.rows.length,k=done();
 const list=d.rows.filter(x=>match(x,filter));
 return '<div class="doc"><div><div class="intro"><span class="mini">REVIEW　/　文献工作台</span>'+ (d.demo?tag('模拟文本','warm'):tag('本地导入','ok'))+'</div><h1>'+esc(d.name)+'</h1>'+
 (!d.demo&&typeof editSource==='function'?'<div class="sub">'+esc([d.source?.archive,d.source?.file,d.source?.citation||'出处未知',d.source?.extent||'范围未注明'].filter(Boolean).join(' · '))+'　'+btn('sourceEdit','编辑来源','sm')+'</div>':'')+
 '<div class="sub">目标药物　'+esc(d.target||'自动发现')+'　·　'+({all:'所有字段',safety:'事件与否定',indication:'用药原因'})[d.scope]+'　·　'+esc(d.created.slice(0,16).replace('T',' '))+'</div></div>'+
 '<div class="tools">'+btn('library',ic('library')+'文献库')+btn('import',ic('add')+'导入文献','pri')+btn('export',ic('export')+'导出')+'</div></div>'+
 '<div class="workspace"><div>'+sourcePanel(r)+'</div><div class="box">'+head(ic('list')+'复核清单','<div class="tools"><span class="sub">已处理 '+k+' / '+n+'</span><div class="progress"><div style="width:'+100*k/Math.max(n,1)+'%"></div></div>'+btn('add','＋ 补录','sm')+'</div>')+
 '<div class="filters">'+Object.entries({all:'全部',pending:'待复核',risk:'需留意',done:'已处理'}).map(([f,v])=>btn('filter',v+' '+d.rows.filter(x=>match(x,f)).length,filter===f?'on':'','data-filter="'+f+'"')).join('')+'</div>'+
 '<div class="queue">'+(list.length?list.map(item).join(''):'<div class="empty">'+(n?'当前分类没有记录':'未找到可靠候选，请检查原文或手工补录。')+'</div>')+'</div>'+
 '<div class="row bottom wrap">'+btn('history',ic('history')+'修改历史 '+data.history.length,'linebtn')+btn('learning',d.consent?'已允许入池 ↗':'反馈与训练 →','linebtn')+'</div></div></div>'
}
function learning(){
 const a=data.stats,m=data.metrics.cpu_model.test,f=data.metrics.splits.train,pre=data.preflight;
 const pct=v=>(100*v).toFixed(1)+'%';
 return '<div class="doc"><div><div class="mini">LEARNING　/　LOCAL ONLY</div><h1>反馈与训练</h1><p class="sub">当前文献 · '+esc(d.name)+'</p></div>'+btn('review','← 返回复核')+'</div>'+
 '<div class="grid"><section class="box">'+head('本地候选池',tag(a.eligible?'快照已准备':'积累中',a.eligible?'ok':'warm'))+
 '<div class="pad"><div class="stats">'+['有效样本','来源文本','含修订样本'].map((v,i)=>'<div><small>'+v+'</small><span class="score">'+[a.items,a.groups,a.fixes][i]+'</span> / '+a.minimum[i]+'</div>').join('')+'</div>'+
 '<p>每次复核都会保留修改历史。整篇复核并允许本地复用后，程序筛除跨句、归属不清、重复和冲突记录。撤回或修改会重新计算资格。</p>'+
 '<div class="callout">'+(d.demo?'当前是模拟样例。修改可保存，不能计作专家反馈。':d.scope!=='all'?'局部字段不入池，请用全部字段重新导入。':d.consent?'已授权用于本地候选池。':done()!==d.rows.length||!d.rows.length?'请先逐条复核，并补录遗漏的字段。':'当前记录已处理，请核实未遗漏字段及复用许可。')+'</div>'+
 '<p class="formend">'+btn('consent',d.consent?'撤销本地复用':'核实并允许本地复用','',d.demo||d.scope!=='all'||!done()||done()<d.rows.length?'disabled':'')+'</p>'+
 '<h3>下一轮后训练</h3><p class="sub">门槛仅为工程演示，达到后自动生成本地候选快照。实际训练还需检查授权、来源隔离和费用。模型更新不会覆盖人工决定。</p>'+
 (a.eligible?'<p><a class="bt" href="/feedback/'+a.version+'" download>下载本地候选 JSONL</a></p><p class="callout warn">含原文，仅供本地核验。撤回许可会使链接失效，已下载的副本需自行处理。</p>':'')+
 '<div class="history"><div>01　自动整理反馈 '+tag(a.items+' 条可用','ok')+'<div class="sub">'+a.blocked+' 组需补充 · '+a.conflicts+' 组冲突</div></div><div>02　冻结样本 '+tag(a.eligible?'就绪 · '+a.version:'条件未满足')+'</div><div>03　PyTRIO 云端训练 '+tag('关闭 · 未外发')+'</div><div>04　配对评测及人工发布 '+tag('未启动')+'</div></div></div></section>'+
 '<section class="box">'+head('英文词段识别',tag('CPU 已训练','ok'))+'<div class="pad"><p>本地小模型从英文中标出药名、用药原因和事件词段。中文使用词表与上下文规则。关系、否定和跨句提示由程序生成。</p>'+
 '<div class="mini">PHEE　/　独立测试集 968 条文本</div><table><thead><tr><th>字段</th><th>精确率</th><th>召回率</th><th>F1</th></tr></thead><tbody>'+
 Object.entries({D:'药物',I:'用药原因',E:'结果词段',all:'整体（微平均）'}).map(([k,v])=>'<tr><td>'+v+'</td><td>'+pct(m[k].precision)+'</td><td>'+pct(m[k].recall)+'</td><td><b>'+pct(m[k].f1)+'</b></td></tr>').join('')+
 '</tbody></table><div class="callout warn">仅评估英文原文中词段位置和类别同时正确的情况。上述数字不代表关系判断、多语种、端到端效果或 SFT 成绩。</div>'+
 '<h3>指令微调数据准备</h3><p>'+f.sft_sources.toLocaleString()+' 条字段完整的训练文本，生成 '+f.sft_examples.toLocaleString()+' 条全量与指定药名指令。加上 '+pre.synthetic_count+' 条自写补充，移除冲突后保留 '+pre.deduplicated_count.toLocaleString()+' 条。开发集及测试集独立保留。</p><p class="sub">Qwen3.5-4B 本地预检 · 一轮 '+pre.one_epoch_shifted_tokens.toLocaleString()+' 个训练位置，含 '+pre.supervised_tokens.toLocaleString()+' 个有监督目标。云端未运行，计费待核。反例及中文样本偏少。</p><p class="sub">数据来源　<a class="link" href="https://zenodo.org/records/7689970" target="_blank" rel="noreferrer">PHEE · Sun et al. ↗</a></p><p class="sub">CPU 权重指纹　'+data.metrics.cpu_model.sha256.slice(0,16)+'</p></div></section></div>'
}
function platform(){
 let cid=d.demo&&d.name===data.samples[0]?'PV-01':d.demo&&d.name===data.samples[4]?'PV-02':'';
 return '<div class="doc"><div><div class="mini">EVIDENCE　/　独立查证</div><h1>平台对照</h1><div class="sub">同一材料，同一药名，逐条比对证据和结果。</div></div>'+btn('review','← 返回复核')+'</div><div class="grid">'+
 '<section class="box">'+head('核验材料',tag(cid||'选择样例'))+'<div class="pad"><p>选择自写样例，与 AStudio 侧独立运行的工具输出按编号对齐。再次打开样例会保留先前记录。</p><div class="tools">'+btn('platformcase','PV-01　否定与用药','', 'data-ex="0"')+btn('platformcase','PV-02　患者归属','','data-ex="4"')+'</div>'+
 (cid?'<h3>文本 · '+cid+'</h3>'+d.segs.map(s=>'<p><span class="num">'+sid(s.id)+'</span>　'+esc(s.text)+'</p>').join('')+
 '<h3>本地初判 · 起始句 S02</h3>'+ (d.rows.filter(r=>r.term.sid===2).map(r=>'<p>'+esc(r.term.text)+'　'+tag(labels[r.original]||'手工',r.original)+'</p>').join('')||'<p>本地未建立药物关联，请人工检查。</p>'):'')+
 '</div></section><section class="box">'+head('AStudio / Spark-X2.6',tag('手动导入','warm'))+'<div class="pad"><p class="callout warn">此处核对证据文字和判断差异。平台来源、完整执行轨迹和模型身份须另查真实平台记录。</p>'+
 (cid?'<form id="platformForm"><label>粘贴平台返回的 JSON<textarea id="platformJson" required placeholder="case_id、target、items（含 term、status、evidence、reason）"></textarea></label><div class="err" id="platformError"></div><button class="pri">校验并保存对照</button></form>':'<p>先选择左侧样例。</p>')+
 (d.external?'<h3>导入结果 · 引文匹配通过</h3><div class="history">'+d.external.items.map(t=>{
 const rr=d.rows.find(r=>r.term.sid===2&&r.term.text===t.term);return '<div>'+esc(t.term)+'　'+tag(labels[t.kind],t.kind)+'　'+tag(!rr?'本地无候选':rr.original===t.kind?'标签一致':'分歧 · 待复核',rr&&rr.original===t.kind?'ok':'warm')+'<p>'+esc(t.reason)+'</p><div class="sub">'+t.refs.map(x=>sid(x.sid)+' '+esc(x.quote)).join('<br>')+'</div></div>'}).join('')+'</div>':'')+'</div></section></div>'
}
function legacyImport(){
 modal('导入文献','<form id="importForm"><label>文献标题（可选）<input name="name" maxlength="150" placeholder="默认取文本开头或文件名"></label><label>粘贴多语言原文<textarea name="text" maxlength="120000" placeholder="粘贴摘要、段落或病例片段。中英文优先，其他语言须人工检查。"></textarea></label><label>或选择 TXT / 文字 PDF（文件优先）<input type="file" name="upload" accept=".txt,.pdf"></label><div class="formrow"><label>目标药名（可选）<input name="target" placeholder="原文名称，多个以逗号分隔" maxlength="150"></label><label>提取范围<select name="scope"><option value="all">全部字段</option><option value="safety">事件、否定及待补项</option><option value="indication">用药原因及待补项</option></select></label></div><div class="callout">请只导入有使用权的去标识材料。文件在本机处理，文字和修改记录以明文保存在本地数据库。PDF 暂不含扫描件 OCR 和表格结构恢复。</div><div class="row formend">'+btn('samples','使用内置样例','linebtn')+'<button class="pri">开始提取 →</button></div></form>')
}
function openAdd(){
 const s=nowRow()?.term.sid||1,ds=nowRow()?.drug.sid||s;
 const fields=(t,text,id)=>'<div class="fields"><label>句号<select name="'+t+'s">'+d.segs.map(x=>'<option value="'+x.id+'" '+(x.id===id?'selected':'')+'>'+sid(x.id)+'</option>').join('')+'</select></label><label>'+text+'<input required name="'+(t==='d'?'drug':'term')+'" maxlength="180" '+(t==='d'?'value="'+esc(nowRow()?.drug.text||'')+'"':'')+'></label><label>起点<input name="'+t+'a" type="number" min="0" placeholder="自动"></label></div>';
 modal('补录遗漏字段','<form id="addForm"><p class="sub">先选证据句，再逐字填入药名和字段。重复词需指定起点，从 0 数起。</p><div class="callout formend" id="quotes"></div><br>'+fields('d','原文药名',ds)+fields('t','原文字段',s)+'<label>字段类型<select name="kind">'+options('event')+'</select></label><label>复核备注<input name="note" maxlength="320"></label><button class="pri">校验原文并保存</button></form>');
 const update=()=>{$('#quotes').innerHTML=[...new Set([$('#addForm').elements.ds.value,$('#addForm').elements.ts.value])].map(i=>sid(i)+'　'+esc(d.segs[i-1].text)).join('<br>')};update();$('#addForm').onchange=update;
}
function openLog(){
 const alias={scan:'检索候选',read_context:'补读上文',verify_span:'原文校验',abstain:'停止关联',filter:'目标过滤'};
 modal('执行轨迹','<p>本地词段模型与确定性调度记录。此轨迹未调用云端模型或 AStudio。</p><div class="callout">'+Object.entries(d.run.counts).map(([k,n])=>alias[k]+' '+n).join('　')+'</div><br><div class="history">'+d.run.log.map(x=>'<div><span class="code">'+sid(x.sid)+' / '+x.tool+'</span><strong>'+alias[x.tool]+'</strong><div>'+esc(x.why)+'</div></div>').join('')+'</div><p class="sub">最多显示前 500 次动作。</p>')
}
function openSamples(){modal('打开模拟样例','<p class="sub">自写材料与正式记录隔离。反馈演练中，先在 ① 查看第二句并排除问卷例句，再打开 ② 查看历史修订提示。模拟反馈不进入训练池。</p><div class="library">'+data.samples.map((x,i)=>btn('sample',esc(x),'','data-ex="'+i+'"')).join('')+'</div>')}
async function run(op,b,el){
 if(busy)return;
 if(['review','learning','platform'].includes(op)){view=op;render();return}
 if(op==='select'){active=el.closest('.item').dataset.id;return render()}
 if(op==='close')return $('#modal').close();
 if(op==='about')return modal('本机运行 · 可断网使用','<p>Pharking 帮助你把文献中的药名、用药原因和事件线索整理成可查证的表格。请逐条核对；术语、否定、患者归属和事件可能漏识别或错配。</p><p>英文使用本地平均感知机和规则，中文采用词表与规则。证据定位基于提取出的文本。其他语种仅保留文本及人工补录，自动识别未经验证。</p><p>默认在本机处理，资料明文保存。使用模型接入时，测试样例或你确认的选段会发往指定服务，可能计费。只处理获授权的脱敏资料。</p>'+btn('log','本篇执行记录','pri'))
 if(op==='filter'){filter=b.dataset.filter;return render()}
 if(op==='library')return modal('文献库','<div class="row"><p class="sub">保存于此设备 · '+data.library.length+' 篇</p>'+btn('samples','＋ 模拟样例','linebtn')+'</div><br><div class="library">'+data.library.map(x=>btn('doc','<b>'+esc(x.name)+'</b><div class="sub">'+(x.demo?'模拟 · ':'')+x.done+' / '+x.n+' 已处理　'+x.created.slice(0,16).replace('T',' ')+'</div>',d.id===x.id?'on':'','data-doc="'+x.id+'"')).join('')+'</div>')
 if(op==='samples')return openSamples()
 if(op==='prior'){
    const h=data.hints[active];
    modal('历史修订 · '+h.title,'<p>'+sid(h.sid)+'　'+esc(h.text)+'</p><p>初判　'+esc(labels[h.baseline]||'手工补录')+'　→　复核　'+esc(h.excluded?'排除':labels[h.kind])+'</p><p class="callout">对相同药名和字段词的证据句计算相邻两字符集合的交并比，超过 35% 才提示。相似度不代表正确概率。历史决定不会替你改写当前结果。</p>'+btn('doc','打开旧文献','linebtn','data-doc="'+h.doc+'"'));return
 }
 if(op==='import')return typeof openImport==='function'?openImport():legacyImport()
 if(op==='sourceEdit')return editSource()
 if(op==='add')return openAdd()
 if(op==='log')return openLog()
 if(op==='notes')return modal('原文覆盖提示','<p class="sub">提示保留在导出中。以下最多展示 250 条，可随时补录。</p><div class="history">'+d.run.notes.map(([i,why])=>'<div><b>'+sid(i)+'　'+esc(why)+'</b><p>'+esc(d.segs[i-1].text)+'</p></div>').join('')+'</div>')
 if(op==='export')return modal('导出复核结果','<p>'+esc(d.name)+'</p><p>包含全部 '+d.rows.length+' 条候选，其中 '+(d.rows.length-done())+' 条仍待复核。已排除的行保留状态，原文覆盖提示单独标记。</p><p class="callout">CSV 便于继续整理。JSON 还包含原文、操作历史、平台导入和执行轨迹，请妥善保管。</p><br><div class="tools"><a class="bt pri" href="/export/'+d.id+'.csv" download>下载 CSV</a><a class="bt" href="/export/'+d.id+'.json" download>下载完整 JSON</a></div>')
 if(op==='history')return modal('修改历史',data.history.length?'<div class="history">'+data.history.map(x=>'<div><small>'+x.time.slice(0,19).replace('T',' ')+'　#'+x.seq+'</small><strong>'+esc(x.what)+'　'+esc(x.after?.term?.text||'')+'</strong>'+(x.after?.kind?esc([labels[x.before?.kind],states[x.before?.status]].filter(Boolean).join(' · ')||'新增')+' → '+labels[x.after.kind]+' · '+states[x.after.status]:'')+'<p class="sub">'+esc(x.note)+'</p></div>').join('')+'</div>':'暂无人工修改。')
 if(op==='consent'&&!d.consent)return modal('允许本地复用','<p>请确认有权复用这篇材料，已检查过整篇内容并补齐遗漏，且没有患者身份信息。此操作只允许用于本地相似修订提示与候选池，不授权云端上传。</p>'+btn('optin','已完成核实，允许本地复用','pri'))
 if(['consent','optin'].includes(op)){await api({op:'consent',allow:op==='optin'});$('#modal').close();render();return}
 if(['doc','sample','platformcase'].includes(op)){
    const i=+b.dataset.ex,old=data.library.find(x=>x.demo&&x.name===data.samples[i])
    await api(op==='doc'?{op:'read',doc:b.dataset.doc}:old?{op:'read',doc:old.id}:{op:'create',sample:i})
    active=null;filter='all';view=op==='platformcase'?'platform':'review';$('#modal').close();render();return
 }
 if(['edit','ignore','undo','reset'].includes(op)){
    const next=d.rows.findIndex(r=>r.id===active);
    await api({op,row:active,kind:$('#kind').value,note:op==='undo'?'':$('#reviewNote').value});
    if(['edit','ignore'].includes(op)){
      const arr=d.rows.slice(next+1).concat(d.rows.slice(0,next))
      active=arr.find(x=>x.status==='pending'&&match(x,filter))?.id||active
    }
    render();toast('已保存到本地');return
 }
}
document.addEventListener('click',e=>{
 const b=e.target.closest('[data-op]'),it=e.target.closest('.item')
 if(!b&&(!it||e.target.closest('select,input')))return
 run(b?.dataset.op||'select',b,b||it).catch(err)
})
document.addEventListener('change',e=>{if(e.target.id==='kind')$('[data-op="edit"]').textContent=e.target.value===nowRow().kind?'确认并继续':'保存改判'})
document.addEventListener('submit',async e=>{
 e.preventDefault();if(busy)return;
 const f=e.target,v=Object.fromEntries(new FormData(f)),b=f.querySelector('button:not([type=button])'),txt=b.textContent;
 try{b.disabled=true;b.textContent='处理中…'
 if(f.id==='importForm'){
   const file=v.upload;delete v.upload
   if(file?.size){
     if(file.size>8*1024**2)throw Error('文件不能大于 8 MB')
     if(!v.name)v.name=file.name.slice(0,150)
     if(/\.pdf$/i.test(file.name)){
       v.text='';v.pdf=await new Promise((ok,fail)=>{const r=new FileReader();r.onload=()=>ok(r.result.split(',')[1]);r.onerror=()=>fail(Error('文件读取失败'));r.readAsDataURL(file)})
     }else if(/\.txt$/i.test(file.name))v.text=await file.text()
     else throw Error('请选择 TXT 或文字 PDF')
   }
   if(!v.text.trim()&&!v.pdf)throw Error('请先输入文献或选择文件。')
   await api({...v,op:'create'});active=null;filter='all';view='review'
 }else if(f.id==='sourceEdit'){
   await api({...v,op:'source'})
 }else if(f.id==='addForm'){
   for(let k of ['ds','ts','da','ta'])v[k]=v[k]===''?null:+v[k]
   await api({...v,op:'add'});active=d.rows.at(-1).id;filter='all'
 }else if(f.id==='platformForm'){
   const evidence=JSON.parse($('#platformJson').value.trim().replace(/^```(?:json)?\s*|\s*```$/gi,''))
   await api({op:'compare',evidence})
 }
 $('#modal').close();render();toast('已保存')
 }catch(x){if(f.id==='platformForm')$('#platformError').textContent=x.message;else err(x)}
 finally{b.disabled=false;b.textContent=txt}
})
api({op:'read'}).then(render).catch(err)
