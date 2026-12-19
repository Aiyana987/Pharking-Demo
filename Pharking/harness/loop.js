'use strict';
// Add a review identity and two distinct exports to the isolated R4 entry point.
(() => {
  const strip = document.createElement('div');
  strip.className = 'frame';
  strip.innerHTML = '<div class="row wrap" style="padding-top:14px"><label>复核人代号　' +
    '<input id="actor" maxlength="80" autocomplete="off" placeholder="提交决定前填写"></label>' +
    '<span class="sub">本机独立复核库　·　仅演练后训练流程　·　实训关闭</span></div>';
  $('#main').before(strip);
  const practice = document.body.dataset.practice === 'yes';
  if (practice) {
    $('#actor').value = '演练复核员';
    strip.querySelector('.sub').textContent = '自写材料演练 · 退出即清空 · 不可导入 · 实训关闭';
  }
  const originalApi = api, originalReview = review, originalItem = item;
  api = function (p) {
    return originalApi({...p, reviewer: $('#actor').value.trim()});
  };
  const reasons = {demo:'演示材料不计入训练样本', incomplete:'原文不完整或只提取了部分字段',
    unresolved_extraction:'部分结果无法独立定位，暂缓整篇复用', review_pending:'请完成整篇复核并补漏',
    no_consent:'已保留修订记录，尚未授权本地复用'};
  const actions = {awaiting_approval:'待批准 · 未开训', invalidated:'已作废', consumed:'已收到训练回执'};
  const correctionStatus = {...reasons, quality_review:'未通过样本筛选', duplicate:'重复，已合并',
    conflict:'标注冲突，暂停复用', eligible:'已进入候选池', frozen:'已纳入本轮任务', consumed:'已有成功回执'};
  const titles = {samples:'有效样本', sources:'来源文本', fixes:'纠错样本', fix_sources:'纠错来源'};
  function downloads() {
    const s = data.loop.document, path = '/verified/'+d.id+'/'+d.rev;
    return '<div class="row wrap" style="margin:0 0 14px"><div><strong>' +
      (d.demo || practice?'演示输出':'正式复核输出')+' · '+s.approved+' 条</strong>' +
      '<div class="sub">仅含已核定的文献字段，不作病例上报。否定仅存证。' +
      (s.withheld.length?'另有 '+s.withheld.length+' 条决定待补证据。':'')+'</div></div>' +
      '<div class="tools">'+ (s.approved?
        '<a class="bt pri" href="'+path+'.csv" download>核定 CSV</a>'+
        '<a class="bt" href="'+path+'.json" download>核定 JSON</a>':
        tag('等待核定','warm'))+'</div></div>';
  }
  item = function (row) {
    let html = originalItem(row).replace('复核理由（可选），可供下次查阅','改判、排除或有歧义时须填写理由');
    if (data.loop.document.withheld.includes(row.id)) {
      html = html.replace('class="btnitem"', 'class="btnitem" title="尚未进入核定输出"')
        .replace('<div class="sub">','<div class="sub"><b>暂缓输出 · 请核查否定、推测或待补证据</b>　');
    }
    return html;
  };
  review = function () {
    const guide = practice && d.name.startsWith('演练 ③') && !d.consent ?
      '<div class="callout" style="margin-bottom:12px">'+(done()<d.rows.length?
      '演练 · 复核“新发皮疹”。填写理由，改为“事件线索”并保存改判。':
      '演练 · 请打开“反馈与训练”，核实并允许本地复用，观察任务触发。')+'</div>' : '';
    return guide+originalReview().replace('导出</button>', '完整记录</button>')
      .replace('data-op="import"', practice?'data-op="import" hidden disabled':'data-op="import"')
      .replace('<div class="workspace">', downloads()+'<div class="workspace">');
  };
  learning = function () {
    const l=data.loop, s=l.document, j=l.job, result=l.rehearsal;
    const needed=Object.keys(titles).filter(k=>l.gaps[k]).map(k=>titles[k]+'还差 '+l.gaps[k]);
    const canConsent = d.consent || s.hold === 'no_consent';
    const feedback = d.rows.filter(r=>r.status==='corrected').map(r=>
      '<div><strong>'+sid(r.term.sid)+' · '+esc(r.drug.text)+' → '+esc(r.term.text)+'</strong>'+
      '<p>'+esc(labels[r.original]||'补录')+' → '+esc(labels[r.kind])+'　'+
      tag(correctionStatus[s.correction_status[r.id]])+'</p>'+
      '<p class="sub">'+esc(r.reviewer)+' · '+esc(r.review_note)+'</p></div>').join('');
    const table = Object.keys(titles).map(k=>'<tr><td>'+titles[k]+'</td><td>'+l.counts[k]+
       '</td><td>'+l.minimum[k]+'</td><td>'+l.gaps[k]+'</td></tr>').join('');
    const lane = j ?
      '<p>任务 <b class="mono">'+esc(j.id.slice(0,12))+'</b> · '+j.manifest.request.records+' 条已冻结</p>'+
      '<p>冻结后新到 '+l.next_batch.counts.samples+' 条，留给下一批。撤销相关许可或更改入选内容会使任务失效。</p>'+
      '<button type="button" class="pri" id="rehearse">复验批次并演练交接</button>'+
      (result?'<div class="callout">已逐条校验 '+result.verified+' 条训练消息。未上传，未开训。</div>':''):
      '<p>'+needed.join('，')+'。全部满足时自动冻结一批。</p>';
    return '<div class="doc"><div><h1>反馈与训练</h1><div class="sub">'+esc(d.name)+'</div></div>'+
      btn('review','← 返回复核')+'</div>'+downloads()+'<div class="grid">'+
      '<section class="box">'+head('本篇纠错与复用',tag(d.consent?'已授权本地复用':'未授权',d.consent?'ok':'warm'))+
      '<div class="pad"><p>已修订 '+s.corrections+' 条。按原句汇总后，纳入 '+s.accepted+
      ' 个样本，其中含纠错 '+s.accepted_fixes+' 个。</p><p class="sub">'+
      esc(reasons[s.hold] || '已按原句核对来源、原词和标签。重复、冲突及歧义样本不计入。')+'</p>'+
      (s.excluded?'<p>有 '+s.excluded+' 组未计入，请核对重复、跨句、排除和归属歧义。</p>':'')+
      '<p>'+btn('consent',d.consent?'撤销本地复用':'核实并允许本地复用','',canConsent?'':'disabled')+'</p>'+
      (feedback?'<details><summary>逐条查看纠错去向 · '+s.corrections+'</summary><div class="history">'+feedback+'</div></details>':'')+
      '<h3>库内未使用样本</h3><table><thead><tr><th>条件</th><th>当前</th><th>门槛</th><th>还差</th></tr></thead><tbody>'+
      table+'</tbody></table><p class="sub">按复核结果去重，多次改判只计最终版本。纠错来源单独计数。</p></div></section>'+
      '<section class="box">'+head('后训练任务',tag(j?'已触发 · 待批准':'积累中',j?'ok':'warm'))+
      '<div class="pad">'+lane+'<div class="callout warn">本版只能生成任务和演练交接。实训前仍须核对材料许可、脱敏、评测集隔离与费用。</div>'+
      '<h3>近期任务</h3><div class="history">'+(l.history.map(h=>'<div><strong>'+esc(actions[h.state])+
      '</strong>　'+esc(h.id.slice(0,12))+'<p class="sub">'+esc(new Date(h.created).toLocaleString())+
      (h.reason?' · 来源、许可、标签或门槛变更':'')+'</p></div>').join('')||'<p class="sub">尚未触发任务</p>')+
      '</div></div></section></div>';
  };
  document.addEventListener('click', async event => {
    if (!event.target.closest('#rehearse') || busy || !data.loop.job) return;
    try {
      await api({op:'rehearse',job_id:data.loop.job.id});
      render();
    } catch (error) { err(error); }
  });
  if (d) render();
})();
