"""Render a static, self-authored review example. Contains no actual case or submitted report."""
from html import escape
from pathlib import Path
import json
from pv_intake import example

def render():
    obj=example()
    source=obj['source']['text']
    snippets=[]
    marks={}
    for e in obj['evidence']:
        for k in ['drug','effect']:
            for m in e['mentions'][k]:
                a,b=m['source_ranges'][0]
                marks[a]=(b,'drug' if k=='drug' else e['model_status'])
    end=0
    for a,(b,label) in sorted(marks.items()):
        snippets+=[escape(source[end:a]),f'<mark class="{label}">{escape(source[a:b])}</mark>']
        end=b
    snippets.append(escape(source[end:]))
    return '''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Pharking · 文献病例预审</title>
<style>
*{box-sizing:border-box}body{margin:0;color:#183934;background:#f4f5f0;font:15px/1.65 "Microsoft YaHei",sans-serif}main{max-width:1080px;margin:auto;padding:28px 32px 46px}
header,aside{display:flex;gap:16px;justify-content:space-between;align-items:center;flex-wrap:wrap}header{border-bottom:1px solid #b5c7c0;padding-bottom:12px}
small,.label{font:600 12px/1.5 Consolas,monospace;letter-spacing:1px;color:#4c6c64}
h1{font-size:30px;letter-spacing:1px;margin:26px 0 4px}h2{font-size:18px;margin:0 0 10px}p{margin:6px 0;color:#49655f}
section{border:1px solid #ccdbd5;background:#fffefa;border-radius:12px;padding:20px;margin:16px 0}blockquote{font-size:22px;margin:15px 0 4px;line-height:1.9}mark{border-radius:4px;padding:2px 4px;color:#12332c}.reported{background:#bde9d7}.drug{background:#d8e5f3}.negated{background:#f8ddc3}
.tag{font-size:13px;color:#8b4517;background:#ffebd7;border-radius:5px;padding:5px 10px}article{display:grid;grid-template-columns:1fr 1fr;gap:16px}article section{margin:0}
b{color:#086956}table{border-collapse:collapse;width:100%;text-align:left;font-size:14px}td,th{border-bottom:1px solid #dbe5e0;padding:9px;vertical-align:top}th{background:#eff4ef}
a{color:#006c61;text-underline-offset:4px}footer{font-size:13px}strong{font-size:18px}summary{cursor:pointer}pre{overflow:auto;max-height:400px;background:#17352f;color:#f6f7f2;padding:14px;font-size:13px}
@media(max-width:700px){main{padding:18px 12px}article{grid-template-columns:1fr}h1{font-size:24px}section{padding:14px}blockquote{font-size:18px}td,th{padding:6px;overflow-wrap:anywhere}}
@media print{main{padding:0}section{break-inside:avoid}details{display:none}body{font-size:12px}td,th{font-size:12px}}
</style></head><body><main>
<header><strong>Pharking</strong><small>PV LITERATURE INTAKE　 /　 01</small><span class="tag">自写演示　·　仅供人工复核</span></header>
<h1>一段随访记录，哪些信息值得录入？</h1>
<p>当前状态　<b>待补充原文与病例信息</b>　 · 　未生成正式个例安全性报告</p>
<section><aside><span class="label">01　原文证据</span><small>示例第 1 句　/　中文</small></aside>
<blockquote>'''+''.join(snippets)+'''</blockquote>
<p>蓝色标出产品原词，绿色标出待核事件，橙色保留明确否定的提及。请结合上下文核实主体。</p></section>
<article><section><h2>头晕　·　候选事件</h2><p>原文记载用药后发生。先核实是哪位患者、何时发生、结局和严重性。时间先后本身不能确定药物角色或因果。</p></section>
<section><h2>耳鸣　·　否定证据</h2><p>保留“同时否认耳鸣”供追溯。系统不把它作为已发生事件预填。如果其他段落有相反描述，交给复核人核实日期和患者。</p></section></article>
<section><h2>02　接收前核查</h2>
<table><thead><tr><th>核查对象</th><th>当前证据</th><th>复核动作</th></tr></thead><tbody>
<tr><td>患者</td><td>片段未识别</td><td>回看全文，区分个案、病例系列与他人病史。</td></tr>
<tr><td>报告者</td><td>片段未识别</td><td>核实原始来源和文献作者信息，避免默认指定报告人。</td></tr>
<tr><td>药品</td><td>制剂癸</td><td>核实实际产品及其角色，暂不指定怀疑药物。</td></tr>
<tr><td>事件或其他观察</td><td>头晕待核</td><td>确认是否属于该患者，检查其他证据与随访。</td></tr></tbody></table>
<p>继续核对文献出处，与既有个例查重，判断属于新个例还是随访。最终由授权人员依据适用规则处理。</p></section>
<section><h2>03　ICH E2B(R3) 字段参考</h2>
<table><thead><tr><th>候选信息</th><th>可能关联的数据项</th><th>仍需核对</th></tr></thead><tbody>
<tr><td>制剂癸</td><td>G.k.2.2</td><td>药品原名、产品编码与药物角色 G.k.1 分开。</td></tr>
<tr><td>用药原因</td><td>G.k.7.r.1</td><td>原文缺失，保持未提取。按接收方规则复核语言和编码。</td></tr>
<tr><td>头晕</td><td>E.i.1.1a / E.i.1.1b</td><td>核实原始表述及语言，按需准备英文翻译 E.i.1.2。</td></tr>
<tr><td>事件编码</td><td>E.i.2.1a / E.i.2.1b</td><td>由获授权词典和复核流程确认 MedDRA 版本与 LLT 编码。</td></tr>
<tr><td>文献出处</td><td>C.4.r.1</td><td>示例无真实文献，禁止补造。</td></tr></tbody></table>
<p>以上仅为字段提示。尚未做接收方 XML、业务规则、正式编码及系统联调验证。模型状态仅表示原文陈述方式。</p></section>
<details><summary>查看内部复核数据与原文位置</summary><pre>'''+escape(json.dumps(obj,ensure_ascii=False,indent=2))+'''</pre></details>
<footer><p>示例来自用户提供的演示句，未使用真实患者数据。适用要求应按目标地区、报告类型和接收系统确认。</p>
<a href="https://ich.org/guidelines/e2b/">ICH E2B(R3)</a> 　·　 <a href="https://www.fda.gov/media/81904/download">字段实施指南</a>　 ·　 <a href="https://www.cdr-adr.org.cn/drug_1/ICHzd_1/ICH_E2B/202611/W020261130546514040919.pdf#page=7">ICH E2D(R1) §2.2</a> 　·　 <a href="https://www.cdr-adr.org.cn/drug_1/ICHzd_1/ICH_E2B/201911/t20191122_46834.html">中国区域实施指南</a></footer></main></body></html>'''
if __name__=='__main__':
    parent=Path(__file__).resolve().parent.parent
    (parent/'Pharking-PV-Intake.html').write_text(render(),encoding='utf8')
    (parent/'Pharking-PV-Intake.json').write_text(json.dumps(example(),ensure_ascii=False,indent=2),encoding='utf8')
