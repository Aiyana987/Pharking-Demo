"""Local interactive launcher. The two official providers run in separate child processes."""
import os
import json
import time
import threading
import subprocess
import sys
import queue
from pathlib import Path
import tkinter as tk
from tkinter import ttk
import webbrowser

ROOT=Path(__file__).resolve().parent
DIR=ROOT/'.local/experiments/R5'
TOK=ROOT.parent.parent/'work/pv2/qwen'
CHANNEL={'trio':'PYTRIO_API_KEY','flash':'DEEPSEEK_API_KEY'}
STEPS={'trio':('pilot','base','fit','lora'),'flash':('flash',)}
LABEL={'pilot':'8 条开发样例','base':'原版评测','fit':'一次微调','lora':'微调版评测','flash':'Flash 对照'}
def environment(channel,key):
    env={k:v for k,v in os.environ.items() if k.upper() not in CHANNEL.values()}
    if key:env[CHANNEL[channel]]=key
    return env
def stages(channel,cloud,recover=False):
    from sft_resume import allowed
    if channel=='trio' and (cloud.parent/'alternate/requests.jsonl').exists():
        raise RuntimeError('已切换到兼容接口评测，原生恢复已停用，以免重复计费。')
    for s in STEPS[channel]:
        if (cloud/(s+'.done')).exists():continue
        if (cloud/(s+'.started')).exists() and not (recover and allowed(s,cloud)):raise RuntimeError('已有训练记录，禁止重新开训。请核对任务号和账单。')
        yield s
def do_work(channel,key,post):
    if not (TOK/'tokenizer.json').exists():raise RuntimeError('未找到分词资源。')
    env=environment(channel,key)
    for s in stages(channel,DIR/'cloud',recover=True):
        post('正在执行'+LABEL[s]+'，请勿关闭窗口。')
        args=[sys.executable,'-B','-X','utf8',str(ROOT/'sft_run.py'),str(TOK),'--stage',s,
              '--limit','1' if channel=='flash' else '10','--confirm','R5-'+s]
        if (DIR/'cloud'/(s+'.started')).exists():args.append('--resume')
        child=subprocess.Popen(args,env=env,cwd=ROOT,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL,text=True,encoding='utf8',errors='replace',
                               creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
        last='请确认官方登录、账户余额及服务连接。'
        root_cause=None
        for line in child.stdout:
            if line.startswith('SAFE_ERROR '):
                code=line.split()[1]
                if code=='uncertain' and root_cause in ('TimeoutError','ReadTimeout'):
                    last='等待已发出的请求超时，是否计费未知。已保留成功结果，未重发超时项。'
                    continue
                root_cause=code
                last={'HTTP_402':'服务返回余额不足','HTTP_401':'密钥未通过验证','HTTP_429':'请求限流',
                      'balance':'余额不足','busy':'同一渠道已有任务执行','ConnectError':'连接失败，已保留进度',
                      'uncertain':'调用状态不明，请先核账','pilot_format':'原版输出格式不稳定，暂停开训',
                      'tokenizer':'分词结果不匹配'}.get(code,'错误类型 '+code)
            # Never display provider exception bodies, prompts, credentials or response text.
            if line.startswith(('base ','lora ','flash ')):
                parts=line.split()
                if len(parts)==3 and all(x.isdigit() for x in parts[1:]):post(f'{LABEL[s]} · {parts[1]} / {parts[2]}')
            if line.startswith('{"step":'):
                record=json.loads(line)
                post(f"微调进度 {int(record['step'])} / 82 · 损失 {float(record['loss']):.3f}")
            for needle,reason in [('Tokenizer differs','分词校验未通过'),('tokenizer differs','分词校验未通过'),
                                  ('Review base prompt','原版格式未通过，已暂停训练'),('Unauthorized','官方认证失败'),
                                  ('capacity','服务容量不足'),('quota','请核实可用额度'),('Verify 64k','请核查标准 64k 模型权限'),
                                  ('login required','尚未登录 PyTRIO'),('Already attempted','先前已发起，禁止重复提交')]:
                if needle in line:last=reason
        if child.wait()!=0:raise RuntimeError(LABEL[s]+'已暂停。'+last+' 请联系总控核对，勿重复提交。')
    post('本渠道执行完成，结果已在本地保存。')
def main():
    app=tk.Tk()
    app.title("Pharking   /   R5 断点恢复")
    app.geometry('765x570')
    app.minsize(740,540)
    body=ttk.Frame(app,padding=22);body.pack(fill='both',expand=True)
    ttk.Label(body,text='Pharking    /    R5 断点恢复',font=('Microsoft YaHei UI',16,'bold')).pack(anchor='w')
    ttk.Label(body,text='仅限官方渠道。请勿输入赛事中转密钥。点击按钮才会发起按量计费请求。').pack(anchor='w',pady=6)
    ttk.Label(body,text='仅发送冻结的公开研究样本与自写文本。不会发送工作台里的文件或评测参考答案。',wraplength=680).pack(anchor='w')
    pending=queue.Queue()
    active=set()
    def panel(channel,title,desc,action,url):
        box=ttk.LabelFrame(body,text=title,padding=12);box.pack(fill='x',pady=(14,0))
        ttk.Label(box,text=desc,wraplength=670).pack(anchor='w')
        bar=ttk.Frame(box);bar.pack(fill='x',pady=6)
        ttk.Button(bar,text='打开官网 ↗',command=lambda:webbrowser.open(url)).pack(side='left')
        field=ttk.Entry(bar,show='●',width=40)
        field.pack(side='left',padx=8,expand=True,fill='x')
        state=tk.StringVar(value='等待官方密钥。' if channel=='flash' else '已用官方 CLI 登录时可留空。')
        def begin():
            key=field.get().strip()
            field.delete(0,'end')
            if channel=='flash' and not key:key=os.getenv(CHANNEL[channel],'')
            if channel=='trio' and not key:
                from pytrio.config.config import auth_state
                if not auth_state.api_key.strip():
                    state.set('尚未登录。请使用 PyTRIO 官方密钥。')
                    return
                key=os.environ.get(CHANNEL[channel],'')
            if channel=='flash' and not key:
                state.set('请输入 DeepSeek 官方密钥。')
                return
            active.add(channel)
            btn.configure(state='disabled')
            field.configure(state='disabled')
            def worker():
                try:do_work(channel,key,lambda msg:pending.put((state,msg,None)))
                except RuntimeError as ex:pending.put((state,str(ex),None))
                except Exception:pending.put((state,'运行暂停，请总控核实，不要重复提交。',None))
                finally:pending.put((state,None,(channel,btn,field)))
            threading.Thread(target=worker,daemon=False).start()
        btn=ttk.Button(bar,text=action,command=begin);btn.pack(side='right')
        ttk.Label(box,textvariable=state,wraplength=660,foreground='#086451').pack(anchor='w')
        if channel=='trio' and (DIR/'alternate/requests.jsonl').exists():
            btn.configure(state='disabled')
            field.configure(state='disabled')
            state.set('已切换到兼容接口评测。为避免重复计费，原生恢复已停用。请查看四组实测。')
        elif (DIR/'cloud'/(STEPS[channel][-1]+'.done')).exists():
            btn.configure(state='disabled')
            field.configure(state='disabled')
            state.set('已经完成，无需重复启动。')
        elif (channel=='trio' and (DIR/'cloud/pilot-only-development.json').exists()
              and not (DIR/'cloud/base.done').exists() and not (DIR/'cloud/fit.started').exists()):
            state.set('已保留试跑结果。恢复时跳过超时开发题，核对断点后处理 152 条正式评测。')
    panel('trio','01    PyTRIO 官方  ·  Qwen3.5-4B',
          '从已保存的进度继续原版评测、一次 LoRA 和微调版评测。快速方案预计 ¥5.76，按 ¥10 控制请求预算。','恢复 PyTRIO','https://pytrio.com/')
    panel('flash','02    DeepSeek 官方  ·  Flash 1214',
          '只补连接失败与未发送的题。成功的原始回答一律保留，预算仍为 ¥1。','续跑 Flash','https://platform.deepseek.com/api_keys')
    ttk.Label(body,text='本窗口不保存输入的密钥。按量结算以官方账单为准，脚本不充值。执行期间请勿关闭。',wraplength=680).pack(anchor='w',pady=(15,6))
    info=tk.StringVar(value='两路可单独运行。完成或遇到异常后，回到总控对话即可。')
    ttk.Label(body,textvariable=info,wraplength=675).pack(anchor='w')
    def update():
        while not pending.empty():
            state,msg,channel=pending.get()
            if msg:state.set(msg)
            if channel:
                name,btn,field=channel
                active.discard(name)
                if not (DIR/'cloud'/(STEPS[name][-1]+'.done')).exists():
                    btn.configure(state='normal')
                    field.configure(state='normal')
        app.after(300,update)
    def close():
        if active:info.set('仍有任务在执行，请不要关闭窗口。')
        else:app.destroy()
    app.protocol('WM_DELETE_WINDOW',close)
    update()
    app.mainloop()
if __name__=='__main__':main()
