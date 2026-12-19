"""Score two offline batches on exactly the same frozen prompts. No model calls."""
from collections import Counter
import argparse
import json
from pathlib import Path

from pytrio_budget import DECODE, MODEL, ROOT, digest

FIELDS = ("drug", "indication", "effect")


def unique_keys(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate JSON key")
    return obj


def read(path):
    return [json.loads(row, object_pairs_hook=unique_keys)
            for row in path.read_text("utf8").splitlines() if row.strip()]


def parse(raw):
    if not isinstance(raw, str) or len(raw) > 65536:
        raise ValueError("Expected a raw JSON response")
    obj = json.loads(raw, object_pairs_hook=unique_keys)
    if not isinstance(obj, dict) or set(obj) != {"events"} or not isinstance(obj["events"], list):
        raise ValueError("Expected one events list")
    for event in obj["events"]:
        if not isinstance(event, dict) or set(event) != set(FIELDS):
            raise ValueError("Missing or unknown event field")
        for values in event.values():
            if not isinstance(values, list) or not all(isinstance(v, str) and v.strip() for v in values):
                raise ValueError("Malformed terms")
        if not any(event.values()):
            raise ValueError("Return an empty array for no event")
    return obj["events"]


def canonical(events):
    # Preserve event grouping and repeated values. JSON array order does not matter.
    return sorted(tuple(tuple(sorted(e[k])) for k in FIELDS) for e in events)


def metrics(count):
    g, p, hit = count["gold"], count["predicted"], count["tp"]
    return dict(gold=g, predicted=p, tp=hit, missed=g-hit, extra=p-hit,
                precision=round(hit/p, 5) if p else None, recall=round(hit/g, 5) if g else None,
                f1=round(2*hit/(g+p), 5) if g+p else None)


def score(inputs, gold, rows, adapter):
    indexed = {}
    for row in rows:
        case = row["case_id"]
        if case not in inputs or case in indexed:
            raise ValueError(f"Unexpected or duplicate case {case}")
        if any(row.get(k) != inputs[case][k] for k in ("input_sha256", "model", "decode")):
            raise ValueError(f"Different prompt, model or decoding for {case}")
        if "adapter" not in row or row["adapter"] != adapter:
            raise ValueError(f"Wrong adapter for {case}")
        if set(row) not in ({"case_id","input_sha256","model","decode","adapter","output"},
                            {"case_id","input_sha256","model","decode","adapter","error"}):
            raise ValueError(f"Expected one output or error for {case}")
        indexed[case] = row
    results = {}
    counters = {k:Counter() for k in FIELDS}
    for case, item in inputs.items():
        ref = gold[case]
        row = indexed.get(case)
        pred = []
        status = "missing"
        if row is not None:
            status = "error"
            if "output" in row:
                try:
                    pred = parse(row["output"])
                except (ValueError, RecursionError):
                    status = "invalid_json_or_schema"
                else:
                    status = "ok"
                    if any(v not in item["text"] for e in pred for vs in e.values() for v in vs):
                        status = "unquoted"
        if status == "ok" and canonical(pred) == canonical(ref):
            status = "exact"
        results[case] = status
        for key in FIELDS:
            expected = Counter(t for e in ref for t in e[key])
            actual = Counter(t for e in pred for t in e[key])
            counters[key].update(gold=sum(expected.values()), predicted=sum(actual.values()),
                                 tp=sum((expected & actual).values()))
    counts = Counter(results.values())
    valid = counts["ok"] + counts["exact"] + counts["unquoted"]
    return {"adapter":adapter, "cases":len(inputs), "status_counts":dict(counts),
            "format_rate":round(valid/len(inputs), 5), "exact_rate":round(counts["exact"]/len(inputs), 5),
            "fields":{k:metrics(c) for k,c in counters.items()},
            "failed":{i:s for i,s in results.items() if s not in ("ok","exact")}}, results


def compare(blind, refs, baseline, candidate, adapter, manifest):
    if not isinstance(adapter,str) or not adapter.strip() or adapter.lower() in ("base","none","null"):
        raise ValueError("Missing distinct sampler adapter identifier")
    if (digest(blind) != manifest["input_manifest_sha256"] or digest(refs) != manifest["reference_sha256"]):
        raise ValueError("Changed evaluation material")
    inputs = {r["case_id"]:r for r in blind}
    gold = {r["case_id"]:r["events"] for r in refs}
    if not inputs or len(inputs)!=len(blind) or len(gold)!=len(refs) or inputs.keys()!=gold.keys():
        raise ValueError("Incomplete evaluation manifest")
    for request in blind:
        frozen = {k:v for k,v in request.items() if k!="input_sha256"}
        if (request["model"]!=MODEL or request["decode"]!=DECODE or digest(frozen)!=request["input_sha256"]):
            raise ValueError("Invalid frozen input")
    a, x = score(inputs, gold, baseline, None)
    b, y = score(inputs, gold, candidate, adapter)
    return {"scope":"Verbatim field values and event grouping, no offsets or causality. Metadata alone does not verify execution.",
            "frozen_inputs":digest(blind), "base":a, "lora":b,
            "complete_and_grounded":not a["failed"] and not b["failed"],
            "newly_exact":[i for i in inputs if x[i]!="exact" and y[i]=="exact"],
            "no_longer_exact":[i for i in inputs if x[i]=="exact" and y[i]!="exact"]}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("batch", type=Path)
    cli.add_argument("base", type=Path)
    cli.add_argument("lora", type=Path)
    cli.add_argument("--adapter", required=True)
    args = cli.parse_args()
    # Compare against the checked-in fingerprint, not one supplied by a model operator.
    manifest = json.loads((ROOT / "model/budget.json").read_text("utf8"))
    report = compare(read(args.batch / "inputs/test.local.jsonl"),
                     read(args.batch / "scorer/test.local.jsonl"),
                     read(args.base), read(args.lora), args.adapter, manifest)
    print(json.dumps(report, ensure_ascii=False, indent=2))
