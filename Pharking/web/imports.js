'use strict';
// Each top-level input or selected member keeps a separate draft and a retry button.
function sourceInputs(item){
 return '<label>文献题名<input name="name" maxlength="150" value="'+esc(item.title||item.name)+'"></label>'+
 '<label>文献出处<input name="citation" maxlength="500" value="'+esc(item.citation)+'" placeholder="未知，可填作者、期刊、年份或 DOI"></label>'+
 '<label>原文范围<select name="extent">'+['范围未注明','摘要','正文节选','全文'].map(x=>'<option '+(x===item.extent?'selected ':'')+(x==='全文'&&(item.incomplete||item.blocks?.some(b=>b.error))?'disabled':'')+'>'+x+'</option>').join('')+'</select></label>'
}
function editSource(){
 modal('编辑文献来源','<form id="sourceEdit">'+sourceInputs(d.source||{name:d.name})+
 '<p class="sub">只修改书目信息，保留原始出处、引文和修改历史。</p><div class="formend"><button class="pri">保存来源</button></div></form>')
}
function openImport(){
 modal('导入文献','<form id="importForm">'+
 '<label id="dropDocs" class="dropzone"><strong>将文献拖到这里，或点选文件</strong><span>PDF · TXT · Markdown · DOCX · PPTX · PNG · JPEG · ZIP</span>'+
 '<input type="file" id="filePicker" multiple accept=".txt,.md,.markdown,.pdf,.docx,.pptx,.png,.jpg,.jpeg,.zip"></label>'+
 '<p class="sub">每份最多 8 MB。本机逐项预览，扫描页尝试本地 OCR。选中后确认才写入文献库。</p>'+
 '<div id="drafts" aria-live="polite"></div>'+
 '<div id="pasteArea"><label>文献题名（可选）<input name="pasteName" maxlength="150" placeholder="留空使用正文开头"></label><label>或粘贴多语言原文<textarea name="text" maxlength="120000" placeholder="粘贴摘要、段落或已去标识的病例片段"></textarea></label></div>'+
 '<div class="formrow"><label>目标药名（可选）<input name="target" maxlength="150" placeholder="留空自动查找"></label><label>提取范围<select name="scope"><option value="all">全部字段</option><option value="safety">事件、否定及待补项</option><option value="indication">用药原因及待补项</option></select></label></div>'+
 '<div class="row formend">'+btn('samples','使用内置样例','linebtn')+'<button class="pri" id="saveDrafts">开始提取 →</button></div></form>')
 const f=$('#importForm'), picker=$('#filePicker'),zone=$('#dropDocs'),list=$('#drafts'),save=$('#saveDrafts')
 let chain=Promise.resolve(),waiting=0,writing=false,files=new Set()
 const alive=()=>f.isConnected&&$('#modal').open
 function sync(){
   const ready=[...files].filter(x=>x.item?.id&&!x.saved&&x.card.querySelector('.picked')?.checked)
   f.querySelector('#pasteArea').hidden=files.size>0
   save.disabled=writing||waiting>0||(files.size>0&&!ready.length)
   save.textContent=writing?'正在保存…':waiting?'解析中 · '+waiting:files.size?'导入所选 '+ready.length+' 篇':'开始提取 →'
   return ready
 }
 function action(el,label,run){
   const b=document.createElement('button');b.type='button';b.className='sm';b.textContent=label
   b.onclick=()=>{if(!writing)run()};el.append(b)
 }
 function remove(x){
   x.controller?.abort();files.delete(x);x.card.remove()
   if(x.checkbox){x.checkbox.disabled=false;x.checkbox.checked=false}
   sync()
 }
 function read(file){
   return new Promise((ok,fail)=>{
    const r=new FileReader();r.onload=()=>ok(r.result.split(',')[1]);r.onerror=()=>fail(Error('读取失败'));r.readAsDataURL(file)
   })
 }
 function show(x){
   const card=x.card, it=x.item
   card.innerHTML='<div class="row"><strong>'+esc(x.label)+'</strong><span class="actions"></span></div>'
   const menu=card.querySelector('.actions')
   if(!x.saved)action(menu,'移除',()=>remove(x))
   const content=document.createElement('div');card.append(content)
   if(x.saved){content.textContent='已存入文献库';return}
   if(x.error){
    content.innerHTML='<p class="err">'+esc(x.error)+'</p>';action(menu,'重试',()=>enqueue(x));return
   }
   if(x.members){
     content.innerHTML='<p class="sub">选择要预览的文献，每个成员单独建档。</p>'
     for(const m of x.members){
       let el=document.createElement('label');el.className='member'
       el.innerHTML='<input type="checkbox" '+(m.error?'disabled':'')+'><span>'+esc(m.name)+(m.error?' · '+esc(m.error):'')+'</span>'
       content.append(el);el.querySelector('input').onchange=e=>{
         if(e.target.checked){e.target.disabled=!!add(x.file,m,e.target);e.target.checked=e.target.disabled}
       }
     }
     return
   }
   if(!it){content.textContent='等待本地解析…';return}
   const total=it.blocks.length, ocr=it.blocks.filter(b=>b.method==='ocr').length
   const meta=it.metadata||{}
   content.innerHTML='<label class="member"><input type="checkbox" checked class="picked"><b>选择此篇</b>　'+total+' 个区块 · '+ocr+' 个 OCR</label>'+
    it.warnings.map(t=>'<div class="sub">'+esc(t)+'</div>').join('')+
    '<details open><summary>原文预览与出处</summary><div class="previewText">'+it.blocks.map(b=>'<p><b>'+esc(b.location)+' · '+({ocr:'OCR',unread:'未读',native:'原文'})[b.method]+'</b><br>'+esc(b.text||b.error)+'</p>').join('')+'</div>'+
    '<small>作者 '+esc(meta.author||'未知')+' · 期刊 '+esc(meta.journal||'未知')+' · 年份 '+esc(meta.year||'未知')+' · DOI '+esc(meta.doi||'未知')+'</small>'+
    sourceInputs(it)+'</details><p class="saveError err"></p>'
   content.querySelector('.picked').onchange=sync
   action(menu,'重新解析',()=>enqueue(x))
 }
 function enqueue(x){
   x.item=null;x.error=null;x.members=null;waiting++;show(x);sync()
   chain=chain.then(async()=>{
    try{
     if(!alive()||!files.has(x))return
     if(!x.file.size||x.file.size>8388608)throw Error('文件为空或超过 8 MB')
     const encoded=await read(x.file)
     if(!alive()||!files.has(x))return
     x.controller=new AbortController()
     const res=await fetch('/api',{method:'POST',headers:{'Content-Type':'application/json'},signal:x.controller.signal,
       body:JSON.stringify({op:'preview',name:x.file.name,data:encoded,member:x.member?.index})})
     const out=await res.json()
     if(!res.ok)throw Error(out.error||'预览失败')
     x.members=out.members;x.item=out.files[0]
     if(x.item?.error)throw Error([x.item.error,...x.item.warnings].join(' · '))
    }catch(e){x.error=e.message}
    finally{waiting--;if(alive()){if(files.has(x))show(x);sync()}}
   })
 }
 function add(file,member,checkbox){
   if(writing)return
   if(files.size>=32){$('#error').textContent='每轮最多 32 项，请先导入已选文件。';return}
   const x={file,member,checkbox,card:document.createElement('section'),label:member?file.name+' / '+member.name:file.name}
   files.add(x);x.card.className='draft';list.append(x.card);enqueue(x)
   return x
 }
 picker.onchange=()=>{for(const file of picker.files)add(file);picker.value=''}
 zone.ondragover=e=>{e.preventDefault();zone.classList.add('over')}
 zone.ondragleave=()=>zone.classList.remove('over')
 zone.ondrop=e=>{e.preventDefault();zone.classList.remove('over');for(const file of e.dataTransfer.files)add(file)}
 $('#modal').addEventListener('close',()=>{for(const x of files)x.controller?.abort()},{once:true})
 f.onsubmit=async e=>{
   e.stopPropagation();e.preventDefault()
   if(waiting||writing||busy)return
   const selected=sync(),common={op:'create',scope:f.elements.scope.value,target:f.elements.target.value}
   const raw=f.elements.text.value
   if(!files.size&&!raw.trim()){err(Error('请先粘贴文字或选择文件'));return}
   if(files.size&&!selected.length)return
   const partial=selected.filter(x=>x.item.blocks.some(b=>b.error))
   if(partial.length&&!window.confirm(partial.length+' 篇文献含未读内容。仅保存可读部分，保留未读标记，不能作为全文或整篇训练材料。继续导入所选文献？'))return
   writing=true;sync();$('#error').textContent=''
   try{
    if(!files.size)await api({...common,text:raw,name:f.elements.pasteName.value})
    for(const x of selected){
     if(!alive())break
     try{
       const val=k=>x.card.querySelector('[name="'+k+'"]').value
       await api({...common,preview_id:x.item.id,name:val('name'),citation:val('citation'),extent:val('extent')})
       x.saved=true;show(x)
     }catch(e){x.card.querySelector('.saveError').textContent=e.message}
    }
    active=null;filter='all';view='review';render()
    if(alive()&&[...files].some(x=>x.error||selected.includes(x)&&!x.saved)){
      $('#error').textContent='成功项已保存。请重试失败项或关闭窗口。';return
    }
    if(alive())$('#modal').close()
    toast('已保存到本地文献库')
   }catch(e){err(e)}
   finally{writing=false;sync()}
 }
}
