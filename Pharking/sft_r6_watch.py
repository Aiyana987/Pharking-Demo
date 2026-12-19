"""Offline viewer. Reads only counters and aggregate scores, with no access to cloud APIs."""
from datetime import datetime
from html import escape
import json
import os
from pathlib import Path
import time
from filelock import FileLock, Timeout

ROOT=Path(__file__).resolve().parent
R6=ROOT/'.local/experiments/R6'
CLOUD=R6/'cloud'
FIT=CLOUD/'verified'
DEST=ROOT.parent/'Pharking-35B.html'

def records(path):
    if not path.exists():return []
    rows=[]
    for line in path.read_bytes().splitlines(keepends=True):
        if line.endswith(b'\n'):rows.append(json.loads(line))
    return rows

def snapshot():
    trace=records(FIT/'trace.jsonl')
    done=[r for r in trace if 'loss' in r]
    pending=[r for r in trace if 'started' in r]
    if [r['step'] for r in done]!=list(range(1,len(done)+1)):raise ValueError('Check steps')
    complete=(FIT/'fit.done').exists()
    if complete and (len(done)!=82 or sum(x['positions'] for x in done)!=1039444):raise ValueError('Check completion')
    replies=records(CLOUD/'lora.responses.local.jsonl')
    count=sum('output' in r and 'error' not in r for r in replies)
    started=pending[0]['started'] if pending else None
    errors=[r for r in records(CLOUD/'errors.jsonl') if r['stage'] in ('verified','lora') and r['at']>=(started or 0)]
    try:
        with FileLock(str(CLOUD/'r6.lock'),timeout=0):active=False
    except Timeout:active=True
    finished=complete and count==160
    stopped=not active and not finished
    status=('同题复测完成' if finished else '等待核查' if stopped else
            '正在复测' if complete else '正在保存权重' if len(done)==82 else '训练中' if done else '等待第一步回执')
    return dict(done=done,started=started,pending=pending,status=status,active=active,finished=finished,
                count=count,complete=complete,stopped=stopped,error=errors[-1]['error'] if errors else '')

def table(path):
    if not path.exists():return ''
    results=json.loads(path.read_text('utf8'))
    out=''
    for group,methods in results.items():
        out+=f'<h3>{escape(group)}</h3><div class="scroll"><table><tr><th>方法</th><th>严格综合分</th><th>对上 / 应找</th><th>错误肯定</th><th>增删项</th></tr>'
        for title,s in methods.items():
            m=s['status_pairs']
            value='—' if m['f1'] is None else f"{m['f1']:.2%}"
            out+=f"<tr><td>{escape(title)}</td><td>{value}</td><td>{m['tp']} / {m['gold']}</td><td>{s['caution_as_reported']}</td><td>{s['pair_edits']}</td></tr>"
        out+='</table></div>'
    return out

def render(s):
    now=datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    done=s['done']
    total=len(done)
    positions=sum(x['positions'] for x in done)
    chart=''
    if done:
        top=max(.01,max(x['loss'] for x in done))*1.1
        coords=[(10+780*(x['step']-1)/81,142-130*x['loss']/top) for x in done]
        points=' '.join(f'{x:.1f},{y:.1f}' for x,y in coords)
        x,y=coords[-1]
        chart=f'''<h3>最近一步训练损失　{done[-1]['loss']:.4f}</h3>
        <svg viewBox="0 0 800 156" width="100%" role="img" aria-label="训练损失曲线">
        <path d="M10 12H790 M10 77H790 M10 142H790" stroke="#d6e1da" fill="none"/>
        <polyline points="{points}" fill="none" stroke="#0f7970" stroke-width="3" />
        <circle cx="{x:.1f}" cy="{y:.1f}" r="5" fill="#d27035"/></svg>
        <small>横轴为第 1 至 82 步。损失衡量训练样本上的拟合程度，文献识别能力需要另测。</small>'''
    report=R6/'results/R6-paired.json'
    paired=s['finished'] and report.exists()
    display=report if paired else R6/'results/R6-base.json'
    state='已核对回执' if s['complete'] else '待保存'
    refresh='' if paired or s['stopped'] else '<meta http-equiv="refresh" content="15">'
    hint=('进程已停止。保留已完成记录，请核查再继续。'+escape(s['error']) if s['stopped'] else
          '已完成训练和复测。' if paired else '每 15 秒刷新。训练时请保持电脑联网、唤醒，勿重复启动。')
    return f'''<!doctype html><html lang="zh-CN"><meta charset="utf-8">{refresh}
    <meta name="viewport" content="width=device-width,initial-scale=1"><title>Pharking · 35B 实验进度</title>
    <style>body{{font:16px/1.65 "Segoe UI","Microsoft YaHei",sans-serif;background:#f5f6f1;color:#132e31;margin:0}}
    main{{max-width:880px;padding:clamp(14px,3vw,34px);margin:auto}}h1,h2,h3,p{{margin:8px 0 14px}}
    h1{{font-size:clamp(25px,5vw,40px)}}small,footer{{color:#536761}}header{{color:#08736c;font-weight:650}}
    section{{background:white;border-radius:15px;padding:clamp(14px,3vw,28px);margin:22px 0;border:1px solid #dce6df}}
    .meter{{height:13px;background:#dfebe6;border-radius:10px;overflow:hidden}}i{{height:100%;display:block;background:#147e73}}
    .nums{{display:flex;gap:18px;justify-content:space-between;flex-wrap:wrap;margin:20px 0}}b{{display:block;font-size:23px}}
    .scroll{{overflow:auto}}table{{width:100%;border-collapse:collapse;font-size:15px;white-space:nowrap}}
    th,td{{padding:9px;text-align:right;border-bottom:1px solid #dce6df}}th{{background:#eef4ef}}th:first-child,td:first-child{{text-align:left}}
    h3{{margin-top:24px;font-size:18px}}footer{{font-size:14px}}em{{font-style:normal;color:#a45122}}</style>
    <main><header>Pharking　/　实验 R6　·　PyTRIO</header><h1>Qwen4-35B-A3B</h1>
    <small>本机记录更新于 {now}　·　{hint}</small><section>
    <h2>{s['status']}　{total} / 82 步　<em>{total/82:.1%}</em></h2>
    <div class="meter"><i style="width:{total/82:.3%}"></i></div>
    <div class="nums"><div>已完成训练位置<b>{positions:,}</b></div><div>训练费估算<b>¥{positions*6.44/1e6:.3f}</b></div>
    <div>推理权重<b>{state}</b></div><div>复测返回<b>{s['count']} / 160</b></div></div>
    <small>5,234 条训练样本，按已收到参数更新回执的步数计进度。费用按每百万训练位置 ¥6.44 计算，不含推理，实际以账单为准。</small>
    {chart}</section><section><h2>{'微调前后同题对照' if paired else '原版基线 · 暂无微调后得分'}</h2>
    <p>8 条开发样例不计分。其余 152 条分两组。原样评分要求能直接读取结构化回答，去代码框的对照只剥离最外层标记。</p>
    {table(display)}<p>综合分 F1 = 2 × 对上数 ÷（应找数 + 列出数）。药名、结果原词、陈述状态均须匹配。</p>
    <footer>错误肯定指把否定或推测当作普通陈述。增删项包含用药原因，不能直接换算成人工时间。两批材料均为回归测试。</footer>
    </section></main></html>'''

def publish():
    s=snapshot()
    tmp=DEST.with_suffix('.'+str(os.getpid())+'.tmp')
    tmp.write_text(render(s),encoding='utf8')
    tmp.replace(DEST)
    return s

if __name__=='__main__':
    print(publish()['status'])
