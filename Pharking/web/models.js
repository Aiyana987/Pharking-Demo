/* Optional model panel shared by both workbench shells. No browser storage. */
(() => {
  'use strict';
  const box = document.createElement('dialog');
  box.id = 'pk-model';
  box.setAttribute('aria-labelledby', 'pk-title');
  box.innerHTML = `
    <div class="pk-titlebar">
      <div><small>PHARKING &nbsp; / &nbsp; CHAT COMPLETIONS</small><h2 id="pk-title">模型接入</h2></div>
      <button id="pk-close" aria-label="关闭模型接入">关闭</button>
    </div>
    <div class="pk-grid">
      <section>
        <h3>连接兼容 OpenAI 的服务</h3>
        <label>服务地址 <small>Base URL</small><input id="pk-url" type="url" autocomplete="off" placeholder="https://api.openai.com/v1" maxlength="500" spellcheck="false"></label>
        <label>模型名 <small>Model ID</small><input id="pk-name" autocomplete="off" placeholder="填写服务商提供的模型 ID" maxlength="160" spellcheck="false"></label>
        <label>密钥 <small>API Key</small><input type="password" id="pk-key" autocomplete="off" maxlength="1024" placeholder="本机无鉴权服务可留空" spellcheck="false"></label>
        <p>密钥仅在当前页面使用。修改地址、清除或刷新后需重新填写。</p>
        <div class="pk-actions"><button id="pk-test">测试连接</button><button id="pk-clear">清除配置</button></div>
        <p>测试只发一条自写英文例句。每次请求都可能计费，失败不会自动重试。</p>
        <output id="pk-check" role="status"></output>
      </section>
      <section>
        <h3>从当前文献提取</h3>
        <p id="pk-doc"></p>
        <div class="pk-actions"><label>起始句<select id="pk-first"></select></label><label>结束句<select id="pk-last"></select></label></div>
        <p class="pk-line" id="pk-range"></p>
        <div id="pk-text" tabindex="0"></div>
        <p id="pk-dest"></p>
        <label class="pk-consent"><input type="checkbox" id="pk-consent">我有权发送上述脱敏选段和目标药名，确认交给指定服务处理。</label>
        <button class="pk-primary" id="pk-run">发送选段并提取</button>
        <output role="status" id="pk-state"></output>
      </section>
    </div>
    <section id="pk-results" hidden>
      <h3>模型建议</h3>
      <div id="pk-items"></div>
      <p id="pk-note"></p>
      <button class="pk-primary" id="pk-save">加入待复核</button>
    </section>`;
  document.body.append(box);
  const el = id => box.querySelector('#pk-'+id);
  const url = el('url'), key = el('key'), model = el('name'), first = el('first'), last = el('last');
  let doc, ticket, waiting = false, valid = false;
  const textOf = (id, value) => {el(id).textContent=value};
  const note = (id, value, error=false) => {
    textOf(id, value);
    el(id).classList.toggle('pk-error', error);
  };
  const controls = () => {
    for (const c of box.querySelectorAll('input,select,button')) c.disabled=waiting;
    el('run').disabled=waiting || !valid || !el('consent').checked;
    el('save').disabled=waiting || !ticket;
  };
  const reset = () => {
    ticket=null;
    el('results').hidden=true;
    el('items').replaceChildren();
    el('consent').checked=false;
    note('state','');
    controls();
  };
  function destination(){
    const dest=url.value.trim().replace(/\/+$/,'');
    try {
      const u=new URL(dest);
      if (u.username || u.password || u.search || u.hash || !/^https?:$/.test(u.protocol)) throw Error();
      const path=u.pathname==='/'?'/v1':u.pathname;
      textOf('dest','发送至 '+u.origin+path+(path.endsWith('/chat/completions')?'':'/chat/completions'));
    } catch {
      textOf('dest','请填写服务地址。可使用本机地址，如 http://127.0.0.1:8080/v1。');
    }
  }
  for(const c of [url,key,model]) c.addEventListener('input', () => {
    if (c===url) key.value='';
    reset(); destination(); note('check','');
  });
  function clearConfig(){
    url.value=key.value=model.value='';
    reset(); destination(); note('check','配置已清除。默认本地处理。');
  }
  function preview(){
    const content=doc.segs.slice(+first.value-1,+last.value).map(s=>s.text).join('\n');
    const length=Array.from(content).length;
    textOf('text',content);
    textOf('range','目标药名 '+(doc.target||'全部')+'　·　'+length+' / 1,200 字符');
    valid=length>0 && length<=1200;
    reset();
    if(!valid) note('state','请缩短选段至 1,200 个字符以内。',true);
  }
  function ranges(end){
    last.replaceChildren();
    for(const s of doc.segs.slice(+first.value-1,+first.value+19)){
      last.add(new Option('第 '+s.id+' 句',String(s.id)));
    }
    if (end && [...last.options].some(o=>+o.value===end)) last.value=String(end);
    preview();
  }
  function show(){
    if(!d || busy) return toast('请等待文献读取完成。');
    doc=d;
    textOf('doc',doc.name+'　·　共 '+doc.segs.length+' 句');
    first.replaceChildren();
    for(const s of doc.segs) first.add(new Option('第 '+s.id+' 句　'+s.text.slice(0,20),String(s.id)));
    const row=nowRow();
    const start=row?Math.min(row.drug.sid,row.term.sid):1;
    first.value=String(start);
    ranges(row?Math.max(row.drug.sid,row.term.sid):start);
    destination();
    box.showModal();
    box.scrollTop=0;
    (url.value?first:url).focus();
  }
  function mount(){
    const target=document.querySelector('header .utility') || document.querySelector('header .top');
    if(!target || document.getElementById('pk-open')) return;
    const open=document.createElement('button');
    open.id='pk-open';
    open.type='button';
    open.textContent='模型接入';
    open.onclick=show;
    if(target.classList.contains('utility')) target.prepend(open);
    else target.insertBefore(open,target.querySelector('.status'));
  }
  async function send(payload){
    const r=await fetch('/model',{method:'PATCH',headers:{'Content-Type':'application/json'},
      mode:'same-origin',cache:'no-store',redirect:'error',body:JSON.stringify({...payload,consent:true})});
    const data=await r.json();
    if(!r.ok) throw Error(data.error||'本机服务拒绝请求，请重新打开工作台。');
    return data;
  }
  function results(data){
    const states={reported:'文中提及',negated:'否定',speculated:'推测',both:'否定且存疑'};
    const items=el('items');
    items.replaceChildren();
    for(const item of data.items){
      const row=document.createElement('div');
      const name=document.createElement('strong');
      name.textContent=item.drug+(item.term?' → '+item.term:'');
      const info=document.createElement('span');
      info.textContent=(item.field==='indication'?'用药原因':item.field==='effect'?'结果词':'缺字段')+
        ' · '+states[item.status]+' · '+(item.note||('待核对为「'+labels[item.kind]+'」'));
      row.append(name,info);
      items.append(row);
    }
    ticket=data.ticket;
    el('save').hidden=!ticket;
    textOf('save','加入待复核（'+data.count+'）');
    textOf('note',ticket?'只加入可定位的新条目。已有记录保持不变，本篇复用许可将撤销。预览有效期 10 分钟。':
      '没有可加入的新条目。请根据原文核对是否漏项。');
    el('results').hidden=false;
    el('results').scrollIntoView({block:'nearest'});
  }
  async function act(action){
    if(waiting) return;
    const id=action==='test'?'check':'state';
    if(action!=='save' && (!url.value.trim()||!model.value.trim())) return note(id,'请先填写服务地址与模型名。',true);
    if(action==='extract' && (!valid||!el('consent').checked)) return;
    if(action==='save' && !ticket) return;
    const cfg={url:url.value.trim(),key:key.value.trim(),model:model.value.trim()};
    const payload=action==='save'?{action,doc:doc.id,ticket}:action==='test'?{action,...cfg}:
      {action,...cfg,doc:doc.id,rev:doc.rev,first:+first.value,last:+last.value,text:el('text').textContent,target:doc.target||'*'};
    waiting=true;
    if(action==='extract') reset();
    controls();
    note(id, action==='save'?'正在写入本机待复核队列…':'正在等待模型返回，请勿重复发送…');
    try{
      const data=await send(payload);
      const usage=data.tokens==null?'':' · 服务报告用量 '+data.tokens+' tokens';
      if(action==='test') return note(id,'连接成功，样例输出通过格式与原词核对'+usage);
      if(action==='extract'){
        note(id,'已核对原词，新增候选 '+data.count+' 项'+usage);
        results(data);
        return;
      }
      ticket=null;
      try{
        await api({op:'read',doc:doc.id});
        view='review';filter='all';active=data.first;
        render();box.close();
        toast('已加入 '+data.added+' 项待复核，请逐条核对原文。');
      } catch {
        note(id,'记录已写入，请刷新页面查看。',true);
      }
    } catch(e){
      note(id,e instanceof TypeError?'连接中断，请核对记录后再操作。':e.message,true);
    } finally {
      waiting=false;
      controls();
    }
  }
  first.onchange=()=>ranges();
  last.onchange=preview;
  el('clear').onclick=clearConfig;
  el('consent').onchange=controls;
  for(const [id,action] of [['test','test'],['run','extract'],['save','save']]) el(id).onclick=()=>act(action);
  el('close').onclick=()=>box.close();
  box.addEventListener('cancel',e=>{if(waiting)e.preventDefault()});
  box.addEventListener('keydown',e=>e.stopPropagation());
  box.addEventListener('close',()=>{reset();textOf('text','');first.replaceChildren();doc=null});
  window.addEventListener('pagehide',clearConfig);
  mount();
  new MutationObserver(mount).observe(document.querySelector('header'),{childList:true,subtree:true});
})();
