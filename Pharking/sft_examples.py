"""Self-authored text-only extraction probes, fictitious substances. No real patient data."""
import random

def event(drug="",reason="",effect="",status="reported"):
    return dict(drug=[drug] if drug else [],indication=[reason] if reason else [],
                effect=[effect] if effect else [],status=status)


def additions():
    """Training examples only. Distinct from challenge, demos and previous regression tests."""
    rng=random.Random(589)
    pools=[
        (['制剂'+x for x in '甲乙丙丁戊己庚辛壬癸']+['研究药'+x for x in 'ABCDE'],
         '鼻炎 失眠 咳嗽 头痛 发热 腹泻 关节痛'.split(),
         '口干 乏力 视力模糊 头晕 心悸 腹痛 耳鸣 皮疹'.split(),
         ['为缓解{i}，受试者接受{d}，复诊时自述{e}。','{e}见于一位因{i}使用{d}的患者。','开始{d}治疗的原因仅记为{i}。','使用{d}以后，未观察到{e}。','在接受{d}的受试者中可能出现{e}。','随访表记录{d}后发生{e}，同时否认{f}。','个案甲使用了{d}。另一名受访者报告{e}。','本节比较{d}与{b}的批号及包装。','甲使用{d}后有{e}，乙用{b}后有{f}。','病历记载使用{d}后出现{e}。','筛查时的{e}早于任何用药，未接受{d}。','与{b}无关的用药记录中，{d}用于{i}。']),
        (['Agent '+x for x in 'BCDEFGHJKL']+['Study drug '+x for x in 'XYZ'],
         'rhinitis insomnia cough headache fever diarrhea pain'.split(),
         ['fatigue','dry mouth','blurred vision','dizziness','palpitations','abdominal pain','tinnitus','rash'],
         ['While receiving {d} for {i}, the participant reported {e}.','A case of {e} was documented following {d} therapy for {i}.','The stated indication for {d} was {i}.','The record explicitly rules out {e} following {d}.','A possible association of {d} with {e} was discussed.','The patient on {d} reported {e} but specifically denied {f}.','The first person used {d}. A different person had {e}.','The appendix lists lot numbers for {d} and {b}.','One case showed {e} after {d}. Another showed {f} after {b}.','The patient developed {e} after starting {d}.','Baseline {e} preceded all treatment. The participant never received {d}.','Only the participant on {d} received treatment for {i}. The other arm used {b}.'])]
    for lang,(drugs,reasons,effects,phrases) in zip(('zh','en'),pools):
        for k,template in enumerate(phrases):
            for j in range(14 if lang=='zh' else 6):
                d,b=rng.sample(drugs,2)
                e,f=rng.sample(effects,2)
                i=rng.choice(reasons)
                t=template.format(d=d,b=b,e=e,f=f,i=i)
                target='*' if j%2==0 else d
                ev=event
                labels=[[ev(d,i,e)],[ev(d,i,e)],[ev(d,i)],[ev(d,'',e,'negated')],
                        [ev(d,'',e,'speculated')],[ev(d,'',e),ev(d,'',f,'negated')],
                        [],[],[ev(d,'',e),ev(b,'',f)],[ev(d,'',e)],[],[ev(d,i)]][k]
                if k==9 and j%3==0:target=b
                if k==11:target=d
                yield t,target,[x for x in labels if target=='*' or target in x['drug']],lang


def probes():
    # Held out by entire narrative, never used to optimize the training examples.
    E=event
    return [
      ('周一：药物A。周三复查，患者新发指尖麻木。','*',[E('药物A','','指尖麻木')]),
      ('病例索引里提到药物B，全文只给出了检索式。','*',[]),
      ('会诊单写道：“药物C相关的咯血？尚不能确定。”','药物C',[E('药物C','','咯血','speculated')]),
      ('病例27否认服用药物D期间有胸闷。','*',[E('药物D','','胸闷','negated')]),
      ('药物E组的终点定为耳聋发生率，目前尚未入组。','*',[]),
      ('配偶诉头晕；患者本人仅在既往用药栏勾选药物F。','药物F',[]),
      ('此次因偏头痛开具药物G，随访信息缺失。','*',[E('药物G','偏头痛')]),
      ('同一篇病例系列分别记述药物H后的呃逆和药物J后的低血压。','药物J',[E('药物J','','低血压')]),
      ('撤下药物K前一直有发热，作者推测两者相关。','*',[E('药物K','','发热','speculated')]),
      ('纳入标准为“曾用药物L后发生水肿”，没有提供病例。','*',[]),
      ('药物M服用记录：第4日，出现复视。','药物N',[]),
      ('药物P治疗哮喘期间，观察到震颤。','*',[E('药物P','哮喘','震颤')]),
      ('Chart 88 lists therapy with Tablet A for vertigo, followed by flushing.','*',[E('Tablet A','vertigo','flushing')]),
      ('A bibliographic search included Capsule B and neuropathy as keywords.','*',[]),
      ('An episode of jaundice was tentatively attributed to Tablet C.','*',[E('Tablet C','','jaundice','speculated')]),
      ('With Tablet D, there was no evidence of bradycardia.','Tablet D',[E('Tablet D','','bradycardia','negated')]),
      ('In the protocol, fever is an exclusion criterion for the Capsule E arm.','*',[]),
      ('The child took Tablet F. It was her caregiver who had vertigo.','*',[]),
      ('Reason for prescribing Tablet G: eczema. Outcome data unavailable.','*',[E('Tablet G','eczema')]),
      ('The series links Capsule H to tremor and Tablet J to syncope.','Capsule H',[E('Capsule H','','tremor')]),
      ('Swelling might have resulted from exposure to Capsule K.','*',[E('Capsule K','','Swelling','speculated')]),
      ('This training vignette asks whether Tablet L could lead to anemia. No case is described.','Tablet L',[]),
      ('An episode of diplopia followed Capsule M.','Tablet N',[]),
      ('Patient 4: Tablet P was started for gout. New complaint after treatment: pruritus.','*',[E('Tablet P','gout','pruritus')])]
