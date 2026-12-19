"""Generate the local, offline score explainer from aggregate measures only."""
from html import escape
import json
import os
from pathlib import Path

LABELS={'cpu':'本地传统算法与规则','base':'通义千问 4B · 原版',
        'lora':'通义千问 4B · 微调后','flash':'DeepSeek Flash'}

GLOSSARY=[
    ('原词、组合、陈述状态','原词是文中实际写出的文字。组合要把药名和对应结果配对。严格评分还要求正确区分原文直接陈述、明确否定、推测以及否定与推测并存。'),
    ('精确率、召回率、F1','精确率看列出来的有多少正确。召回率看参考里应该找出的有多少被找到。F1 是两者的调和平均数，只要其中一项偏低，综合分就会受到影响。这里先合计各段的组合数再算分。'),
    ('整段匹配、漏项、多列项','整段已评分的原词、组合和状态全部匹配，才算整段对上。漏项是参考里有、系统没有的组合。多列项是系统列出、参考里没有的组合。写错状态可能同时造成一漏一多。'),
    ('待补、无效、空答案','待补表示关系或状态尚不明确。无效包括结构不合格、引用原文找不到、目标药不符或缺失回答。空答案表示没有提取到事件，也可能漏了信息，仍需核查。'),
    ('用药原因和结果','“为止痛服药，随后头晕”里，止痛是用药原因，头晕是结果线索。结果也可能是症状改善，不能自动认定为不良反应。'),
    ('每百段增删项、耗时中位数','增删项按参考答案估算要删掉和补上的组合数，包含用药原因，改状态算一删一加。它不能直接换算成人工用时。耗时中位数是把所有请求按用时排序后取中间值，受排队及网络影响。'),
    ('百分点与重采样区间','从 30% 到 40% 是增加 10 个百分点。按文献来源反复抽样 1,000 次，重新计算模型差距，取中间 95% 的范围。范围跨过零时，要谨慎判断哪个更好。'),
    ('PHEE、开发题、评测题','PHEE 是药物相关事件抽取的公开英文标注数据集。开发题用来检查程序能否运行，正式评测题用于比较版本。另列的 24 段中英文自写题只检查特定错误。'),
    ('R4、R5、CPU、4B','R4 指第四版工作台，R5 是第五轮实验。CPU 是电脑的中央处理器。4B 表示模型约有 40 亿个参数。千问的 Qwen3.5 是模型系列及版本名。'),
    ('SFT、LoRA、训练步、损失','SFT 是监督微调，用输入和示范答案训练。LoRA 是低秩适配，保留原模型，只训练一小部分附加参数。一步是一次参数更新。损失衡量训练时预测与示范的差距，下降并不保证新文献上得分提高。'),
    ('PyTRIO、DeepSeek Flash、API、SDK','PyTRIO 提供这次小模型训练和推理服务。DeepSeek Flash 是另一个独立的对照模型。API 是程序调用服务的接口，SDK 是厂商封装这些调用的开发工具包。两家的密钥分开使用。'),
    ('推理、token、种子、缓存','推理是让已训练的模型生成回答。token 是模型处理和计费的小段文字。随机种子帮助复现实验。缓存能复用部分计算，可能影响价格。估算仍需用平台账单核对。'),
    ('PV、ICSR、ICH E2B(R3)','PV 指药物警戒，ICSR 指个例安全性报告。ICH 是人用药品技术要求国际协调理事会。E2B(R3) 是个例安全性报告电子交换规范的第三次修订。这里测量文献抽取，未检测正式监管报文。'),
    ('JSON、CSV 和模型字段','JSON 是结构化文本，CSV 是表格文件。target 是目标药，* 代表全部。text 是原文，events 是事件列表，drug 是药品，indication 是用药原因，effect 是结果，status 是陈述状态。'),
    ('reported、negated、speculated、both','依次表示原文未标否定或推测、明确否定、推测、否定与推测并存。reported 只描述文字的陈述方式，不能说明已正式上报或已有因果结论。')
]

def count_lines(scores):
    lines=['| 版本 | 应找 | 列出 | 对上 | 漏掉 | 多列 | 整段全对 |','|---|---:|---:|---:|---:|---:|---:|']
    for k,label in LABELS.items():
        if k not in scores:continue
        s=scores[k]
        m=s['status_pairs']
        lines.append(f"| {label} | {m['gold']} | {m['predicted']} | {m['tp']} | {m['missed']} | {m['extra']} | {s['fully_correct_pairs']}/{s['cases']} |")
    return lines

def guide_data(report):
    groups={}
    for split in ('test','probe'):
        scores=report[split]['scores']
        groups[split]={}
        for role,label in LABELS.items():
            if role not in scores:continue
            s=scores[role]
            m=s['status_pairs']
            if m['tp']+m['missed']!=m['gold'] or m['tp']+m['extra']!=m['predicted']:
                raise ValueError('Inconsistent strict totals')
            groups[split][role]=dict(name=label,n=s['cases'],exact=s['fully_correct_pairs'],
                caution=s['caution_as_reported'],invalid=s['cases']-s['valid'],
                **{k:m[k] for k in ('gold','predicted','tp','missed','extra')})
    return groups

def publish(report,dest,*,alternate=False):
    glossary=''.join('<details><summary>'+escape(term)+'</summary><p>'+escape(note)+'</p></details>' for term,note in GLOSSARY)
    template=Path(__file__).with_name('sft_guide.html').read_text('utf8')
    output=template.replace('<!--GLOSSARY-->',glossary).replace('/*SCORES*/null',json.dumps(guide_data(report),ensure_ascii=False))
    if alternate:
        output=output.replace('通义千问 4B · 微调后','4B 微调权重 · 兼容接口')
        output=output.replace('<nav id="tabs"', '''<aside style="border-left:3px solid #bb7235;padding:10px 15px;margin:12px 0;background:#ffefda;font-size:14px">
        微调组使用 PyTRIO 兼容接口，请求路径与权重回执一致，响应未逐字回显权重路径。原版使用原生接口。公开题有 10 段未返回，按失败计入。切换自写题可查看另一组结果。</aside><nav id="tabs"''')
        output=output.replace('<section><h2>看一个例子', '''<section><h2>四组结果放在一起看</h2>
        <p>公开英文文献共 128 段。彩条长度表示严格综合分。右边是把否定或推测当作普通陈述的组数，越少越好。</p>
        <div id="overview"></div><small>另做了只整理原版输出格式的诊断。详见独立评测报告。结果不代表临床有效性。</small></section><section><h2>看一个例子''')
        output=output.replace("el('split').onchange=paint;", """el('overview').innerHTML=Object.values(groups.test).map(t=>{
          const rate=pct(2*t.tp,t.gold+t.predicted);
          return '<div style="margin:12px 0"><div class="spread"><span>'+t.name+'</span><span><b style="font-size:18px;display:inline">'+rate+'</b>　误判 '+t.caution+' 组</span></div><div class="bar" style="height:10px"><i style="width:'+rate+'"></i></div></div>'
        }).join('');el('split').onchange=paint;""")
    tmp=dest.with_suffix('.'+str(os.getpid())+'.tmp')
    tmp.write_text(output,encoding='utf8')
    os.replace(tmp,dest)
    return dest

if __name__=='__main__':
    root=Path(__file__).resolve().parent
    path=root/'.local/experiments/R5/results/panel-metrics.json'
    print(publish(json.loads(path.read_text('utf8')),root.parent/'Pharking-读懂评测.html'))
