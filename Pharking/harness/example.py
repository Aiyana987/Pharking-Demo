"""Invented passages and hand-authored responses. No model predictions."""
from .adapters import message_request
from .contract import compact

TEXT = "🧾 服用阿莫西林后出现皮疹，未出现恶心。随访又提及皮疹。"
EN = "After aspirin the patient developed a headache."
MULTI = "患者甲合用布洛芬和阿司匹林后可能头晕、乏力。患者乙未出现头晕。"
BENEFIT = "使用制剂蓝后疼痛缓解。"


def block(location, text, method="native", error=None):
    return dict(location=location, text=text, method=method, error=error)


DOC = dict(id="self-written-04", citation="自写演示材料，无真实病例", extent="正文节选",
           warnings=["第 3 页未读"], error=None, blocks=[
               block("第 1 页", TEXT), block("第 2 页", EN, "ocr"),
               block("第 3 页", "", "unread", "自写未读标记"),
               block("第 4 页", TEXT), block("段落 5", MULTI), block("段落 6", BENEFIT)])


def event(drug, effect, status="reported"):
    return dict(drug=drug, indication=[], effect=effect, status=status)


def fixtures(role):
    examples = {
        TEXT: [event(["阿莫西林"], ["皮疹"]), event(["阿莫西林"], ["恶心"], "negated")],
        EN: [event(["aspirin"], ["headache"])],
        MULTI: [event(["布洛芬", "阿司匹林"], ["头晕", "乏力"], "speculated")],
        BENEFIT: [event(["制剂蓝"], ["疼痛缓解"])]}
    return {message_request(dict(target="*", text=s), role)["binding"]: compact(dict(events=events))
            for s, events in examples.items()}
