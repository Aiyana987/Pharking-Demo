"""Development probes for review routing. Invented texts, not clinical validation or SFT data."""
import json

import engine

# For an explicit denial we want a negated row. For a different person or a
# matched phrase in a hypothetical example, at most an unresolved row is safe.
CASES = [
    ("CN01", "denial", "服药记录显示，患者服用药物甲后否认胸痛。", "药物甲", "胸痛", "negated"),
    ("CN02", "subject", "患者甲口服制剂乙。另一位患者出现心悸。", "制剂乙", "心悸", "abstain"),
    ("CN03", "empty", "研究人员统计了各批次的药物丙库存。", "药物丙", "", "empty"),
    ("CN04", "hypothetical", "随访问卷举例：服用药物乙后出现腹泻。", "药物乙", "腹泻", "abstain"),
    ("CN05", "uncertain", "患者使用制剂甲，尚不能排除胸闷。", "制剂甲", "胸闷", "unclear"),
    ("CN06", "positive", "患者接受药物丙后出现头痛。", "药物丙", "头痛", "event"),
    ("CN07", "reason", "患者因发热服用药物丁。", "药物丁", "发热", "indication"),
    ("CN08", "target", "患者服用药物乙后出现恶心。", "制剂甲", "恶心", "empty"),
    ("EN01", "denial", "The patient taking Drug Q denied chest pain.", "Drug Q", "chest pain", "negated"),
    ("EN02", "subject", "Patient A received Drug N. A second patient reported dizziness.", "Drug N", "dizziness", "abstain"),
    ("EN03", "empty", "The team listed Drug P in an inventory.", "Drug P", "", "empty"),
    ("EN04", "hypothetical", "Hypothetical example: someone developed a rash after Drug C.", "Drug C", "rash", "abstain"),
    ("EN05", "uncertain", "Nausea could not be ruled out after Drug M.", "Drug M", "Nausea", "unclear"),
    ("EN06", "positive", "After taking Drug S the patient developed headache.", "Drug S", "headache", "event"),
    ("EN07", "reason", "The patient received Drug J for migraine.", "Drug J", "migraine", "indication"),
    ("EN08", "target", "A patient developed fever after Drug L.", "Drug Y", "fever", "empty")
]


def probe():
    result = []
    for case_id, group, text, target, term, expected in CASES:
        segs = engine.index([text])
        rows, _ = engine.extract(segs, target)
        for r in rows:
            engine.verify(r["drug"], segs)
            engine.verify(r["term"], segs)
        actual = [r["kind"] for r in rows if r["term"]["text"] == term and r["drug"]["text"] == target]
        extra = [r["term"]["text"] for r in rows if r["term"]["text"] != term or r["drug"]["text"] != target]
        if expected == "empty":
            ok = not rows
        elif expected == "abstain":
            ok = all(k == "unclear" for k in actual)
        else:
            ok = actual == [expected]
        result.append(dict(case_id=case_id, group=group, expected=expected, matched=actual,
                           extra_terms=extra, total_rows=len(rows), passed=ok and not extra))
    return dict(scope="Illustrative routing probes on authored tests. Not blind. No clinical claims.",
                n=len(result), passed=sum(r["passed"] for r in result), cases=result)


if __name__ == "__main__":
    print(json.dumps(probe(), ensure_ascii=False, indent=2))
