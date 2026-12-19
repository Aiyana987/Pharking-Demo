"""Rebuild the self-contained jury report from local, frozen experiments. No model calls."""
from pathlib import Path
import json
import statistics
import math

from sft_r6_review import (sources, common_ids, fee, score, read, R5, MODEL, SMALL, summarize,
                           digest, verified_manifest, validate)

ROOT = Path(__file__).resolve().parent
LABELS = {"q8": "本地 4B · Q8", "small": "云端 4B · 微调", "large": "云端 35B · 微调",
          "clean": "云端 35B · 原版¹", "flash": "DeepSeek Flash", "cpu": "传统算法"}


def build():
    qs, groups, weights = sources()
    groups.pop("base")
    local = read(R5/"local_q8_repeat_01/answers.local.jsonl")
    first = read(R5/"local_q8/answers.local.jsonl")
    if len(local) != 152 or [x["case_id"] for x in local] != [x["case_id"] for x in first]:
        raise ValueError("Local run mismatch")
    groups["q8"] = local
    weights["q8"] = local[0]["adapter"]
    refs = read(R5/"scorer/panel.local.jsonl")
    if digest(refs) != verified_manifest()["splits"]["panel"]["answers"]:
        raise ValueError("Reference mismatch")
    common = common_ids(groups)
    if len(common) != 142:
        raise ValueError("Incomplete matched set")
    info = {"repeat": sum(a["output"] == b["output"] for a,b in zip(first,local)),
            "labels": LABELS, "metrics": {}, "cases": []}
    cases = {q["case_id"]: dict(text=q["text"], target=q["target"], models={})
             for q in qs if q["case_id"].startswith("probe-")}
    for row in refs:
        if row["case_id"] in cases:
            cases[row["case_id"]]["reference"] = row["events"]
    for k in LABELS:
        role = "lora" if k in weights else "base" if k=="clean" else k
        detail = score(qs,refs,groups[k],role,weights.get(k),
                       base_model=SMALL if k in ("q8","small") else MODEL)
        matched = [r for r in groups[k] if r["case_id"] in common]
        times = sorted(r["elapsed_ms"] for r in matched)
        info["metrics"][k] = obj = dict(ms=statistics.median(times),p95=times[math.ceil(.95*len(times))-1],
             cost=None if k in ("q8","cpu") else fee(matched,"large" if k=="clean" else k))
        for name,prefix,paired in [("public","test-",False),("common","test-",True),("probes","probe-",False)]:
            rows = [x for x in detail if x["case_id"].startswith(prefix) and (not paired or x["case_id"] in common)]
            counts = summarize(rows)
            obj[name] = dict(n=len(rows), valid=counts["valid"], correct=counts["fully_correct_pairs"],
                             unsafe=counts["caution_as_reported"], edits=counts["pair_edits"],**counts["status_pairs"])
        by_id = {r["case_id"]:r for r in groups[k]}
        results = {r["case_id"]:r for r in detail}
        for q in qs:
            i = q["case_id"]
            if i in cases:
                r = results[i]
                events = validate(by_id[i], q) if r["valid"] else []
                cases[i]["models"][k] = dict(events=events,valid=r["valid"],exact=r["perfect"])
    info["cases"] = [dict(id=i,**c) for i,c in cases.items()]
    if len(info["cases"]) != 24:
        raise ValueError("Unexpected demonstration set")
    return info


def publish(info):
    template = (ROOT/"web/judge-template.html").read_text("utf8")
    raw = json.dumps(info,ensure_ascii=False,separators=(",",":"),allow_nan=False).replace("<",r"\u003c")
    content = template.replace("/*JUDGE_DATA*/null",raw)
    (ROOT/"web/judge.html").write_text(content,encoding="utf8")
    (ROOT.parent/"Pharking-Judge.html").write_text(content,encoding="utf8")
    stats = {k:v for k,v in info.items() if k!="cases"}
    (ROOT/"model/judge.json").write_text(json.dumps(stats,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


if __name__=="__main__":
    publish(build())
