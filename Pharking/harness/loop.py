"""R4 review decisions -> verified literature fields -> local, consent-gated R5 batch."""
from collections import defaultdict, Counter
from dataclasses import dataclass, asdict
import csv
import io
import json
import re
import unicodedata

import engine
import learning

from .adapters import message_request
from .contract import compact, verify_events


@dataclass(frozen=True)
class Policy:
    samples: int = learning.MIN_ITEMS
    sources: int = learning.MIN_DOCS
    fixes: int = learning.MIN_FIXES
    fix_sources: int = 2

    def __post_init__(self):
        if any(type(v) is not int or v < 1 for v in asdict(self).values()):
            raise ValueError("触发门槛须为正整数")


DEFAULT = Policy()


def digest(obj):
    return engine.h(json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":")))


def normalized(s):
    return " ".join(unicodedata.normalize("NFKC", s).casefold().split())


def source_group(d):
    # A new filename, id, whitespace or page break does not make a new source.
    return engine.h("".join(normalized(s["text"]).replace(" ", "") for s in d["segs"]))


def anchor(ref, d):
    engine.verify(ref, d["segs"])
    seg = d["segs"][ref["sid"] - 1]
    return dict(**ref, page=seg["page"], location=seg.get("location", f"第 {seg['page']} 块"),
                method=seg.get("method", "unknown"), sentence=seg["text"],
                page_range=[seg["start"] + ref["a"], seg["start"] + ref["b"]])


def final_row(d, r):
    """Only the live, reviewed row can reach this output. Never emit an affirmative negation."""
    if r["status"] not in ("confirmed", "corrected") or r["kind"] not in ("negated", "indication", "event"):
        return None
    drug, term = (anchor(r[k], d) for k in ("drug", "term"))
    if not r.get("reviewer") or (r["status"] == "corrected" and not r.get("review_note")):
        return None
    if r["kind"] != "negated":
        s = term["sentence"]
        kind, _ = engine.classify(s, term["a"], term["b"], "")
        if (r["original"] == "negated" or kind == "negated"
                or r.get("model_status") in ("negated", "both")
                or r.get("negation_conflict")):
            return None
        if r["kind"] == "event" and (r.get("model_status") == "speculated"
                                     or re.search(engine.UNCERTAIN, s, re.I)):
            return None
    if (r.get("caution") or drug["method"] == "ocr" or term["method"] == "ocr") and not r.get("review_note"):
        return None
    return dict(id=r["id"], kind=r["kind"], review=r["status"], reviewer=r["reviewer"],
                reviewed_at=r["reviewed_at"], reason=r.get("review_note", ""),
                drug=drug, term=term, evidence_only=r["kind"] == "negated")


def official(d):
    records = [v for r in d["rows"] if (v := final_row(d, r)) is not None]
    source = d.get("source") or {}
    return dict(format="pharking.verified-fields.v1", submission_allowed=False,
                purpose="reviewed_literature_fields", source_id=d["id"], source_hash=d["source_hash"],
                revision=d["rev"], name=d["name"], citation=source.get("citation"),
                file=source.get("file"), archive=source.get("archive"), extent=source.get("extent"),
                file_sha256=source.get("sha256"), scope=d["scope"], target=d["target"] or "*",
                demo=d["demo"], unread=d["empty_pages"], incomplete=bool(d["empty_pages"] or source.get("incomplete")),
                warnings=source.get("warnings", []), records=records, omitted=len(d["rows"])-len(records))


def official_csv(report):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)

    def write(values):
        writer.writerow(["'"+x if isinstance(x, str) and x.lstrip().startswith(("=", "+", "-", "@")) else x
                         for x in values])

    write(["文献编号", "文献名", "版本", "演示", "未完整读取", "条目编号", "药物", "字段", "核定分类",
           "复核状态", "复核人", "复核时间", "复核理由", "药物位置", "药物块内起点", "药物块内终点",
           "字段位置", "字段块内起点", "字段块内终点", "药物原句", "字段原句",
           "文献出处", "原文范围", "文件名", "ZIP 来源", "药物读取方式", "字段读取方式", "仅作否定证据"])
    for row in report["records"]:
        dr, term = row["drug"], row["term"]
        write([report["source_id"], report["name"], report["revision"], report["demo"], report["incomplete"],
               row["id"], dr["text"], term["text"], engine.LABELS[row["kind"]], row["review"],
               row["reviewer"], row["reviewed_at"], row["reason"], dr["location"], *dr["page_range"],
               term["location"], *term["page_range"], dr["sentence"], term["sentence"],
               report["citation"], report["extent"], report["file"], report["archive"],
               dr["method"], term["method"], row["evidence_only"]])
    return stream.getvalue().encode("utf-8-sig")


def _hold(d):
    if d["demo"]:
        return "demo"
    if d["scope"] != "all" or d["empty_pages"] or (d.get("source") or {}).get("incomplete"):
        return "incomplete"
    if d.get("bridge_blocked"):
        return "unresolved_extraction"
    if not d["rows"] or any(r["status"] == "pending" for r in d["rows"]):
        return "review_pending"
    if not d["consent"]:
        return "no_consent"
    return None


def _example(d, rows, source):
    """One target and complete sentence per example. Do not expand ambiguous products."""
    first = rows[0]
    sentence = d["segs"][first["term"]["sid"]-1]
    text, target = sentence["text"], first["drug"]["text"]
    if (sentence.get("fragment") or re.search(engine.PATIENT_CHANGE, text, re.I)
            or engine.EXAMPLE_CONTEXT.search(text) or len(engine.locate(text, target)) != 1
            or any(m.group().casefold() != target.casefold() for m in engine.DR.finditer(text))):
        return None
    if any(r.get("caution") or r["drug"]["sid"] != sentence["id"]
           or r["drug"]["text"] != target or r["status"] == "ignored"
           or text.count(r["term"]["text"]) != 1 or final_row(d, r) is None for r in rows):
        return None
    fields = defaultdict(list)
    for r in rows:
        fields[r["kind"]].append(r["term"]["text"])
    if any(len(terms) > 1 for terms in fields.values()):
        return None
    events = []
    if fields["event"] or fields["indication"]:
        events.append(dict(drug=[target], indication=fields["indication"], effect=fields["event"], status="reported"))
    if fields["negated"]:
        events.append(dict(drug=[target], indication=[], effect=fields["negated"], status="negated"))
    q = dict(target=target, text=text)
    answer = dict(events=events)
    try:
        verify_events(**q, role="sft", output=compact(answer))
    except ValueError:
        return None
    identity = digest([normalized(text), normalized(target)])
    label = digest([{k: [normalized(x) for x in v] if isinstance(v, list) else v for k, v in e.items()}
                    for e in events])
    return dict(key=identity, label=label, source=source, doc=d["id"], rev=d["rev"],
                rows=[r["id"] for r in rows], fix=any(r["status"] == "corrected" for r in rows),
                input=q, output=answer)


def candidates(documents):
    """Return only reusable material. Unauthorised edits stay in the source's own review log."""
    held = Counter()
    pool = defaultdict(list)
    per_doc = {}
    # server.docs returns newest first. Prefer the oldest equally valid copy so a
    # duplicate import cannot displace an already frozen, still authorised source.
    for d in reversed(list(documents)):
        hold = _hold(d)
        # The original review row and immutable edit history carry the evidence and notes.
        # Until consent this is only a local index of row ids, never a reusable training example.
        fixes = {r["id"]: hold or "quality_review" for r in d["rows"] if r["status"] == "corrected"}
        stats = per_doc[d["id"]] = dict(corrections=len(fixes), correction_status=fixes,
                                         hold=hold, accepted=0, accepted_fixes=0, excluded=0)
        if hold:
            held[hold] += 1
            continue
        source = source_group(d)
        groups = defaultdict(list)
        for r in d["rows"]:
            groups[r["term"]["sid"]].append(r)
        for rows in groups.values():
            item = _example(d, rows, source)
            if item:
                pool[item["key"]].append(item)
            else:
                stats["excluded"] += 1
                held["ambiguous_or_excluded"] += 1
    samples = []
    for key, copies in sorted(pool.items()):
        if len({x["label"] for x in copies}) != 1:
            held["conflict"] += len(copies)
            for c in copies:
                per_doc[c["doc"]]["excluded"] += 1
                links = per_doc[c["doc"]]["correction_status"]
                for rid in c["rows"]:
                    if rid in links:
                        links[rid] = "conflict"
            continue
        # An identical corrected example is more informative than a confirmed copy.
        chosen = min(copies, key=lambda x: not x["fix"])
        samples.append(chosen)
        for c in copies:
            links = per_doc[c["doc"]]["correction_status"]
            for rid in c["rows"]:
                if rid in links:
                    links[rid] = "eligible" if c is chosen else "duplicate"
            if c is not chosen:
                held["duplicate"] += 1
                per_doc[c["doc"]]["excluded"] += 1
        stats = per_doc[chosen["doc"]]
        stats["accepted"] += 1
        stats["accepted_fixes"] += int(chosen["fix"])
    return samples, per_doc, dict(held)


def metrics(samples):
    fixes = [s for s in samples if s["fix"]]
    return dict(samples=len(samples), sources=len({s["source"] for s in samples}),
                fixes=len(fixes), fix_sources=len({s["source"] for s in fixes}))


def threshold(samples, policy=DEFAULT):
    counts = metrics(samples)
    minimum = asdict(policy)
    gaps = {k: max(0, minimum[k] - counts[k]) for k in minimum}
    return dict(counts=counts, minimum=minimum, gaps=gaps, eligible=not any(gaps.values()))


def sft_record(sample):
    """Only the target, original sentence and reviewed answer go in training messages."""
    q, output = sample["input"], compact(sample["output"])
    verify_events(**q, role="sft", output=output)
    messages = message_request(q, "sft")["messages"]
    return dict(messages=messages+[dict(role="assistant", content=output)])
