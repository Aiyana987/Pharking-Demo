"""Diagnostic for local candidate retrieval, independent of generative model scoring."""
import argparse
from collections import Counter
import json
from pathlib import Path
import zipfile

import engine
from prepare import convert, read_rows, sha

ROOT = Path(__file__).resolve().parent


def audit(archive):
    metrics = json.loads((ROOT / "model/metrics.json").read_text("utf8"))
    if sha(archive) != metrics["archive_sha256"] or sha(engine.tagger.PATH) != metrics["cpu_model"]["sha256"]:
        raise ValueError("Local model or archive mismatch")
    with zipfile.ZipFile(archive) as z:
        cases = read_rows(z, "test")
    agg = Counter(texts=len(cases))
    for item in cases:
        text, _, events = convert(item)
        # A retrieval target is an exact text pair co-occurring in an annotated event.
        # Ignore event polarity and indication here. Repeated surface forms count once per text.
        expected = {(d, t) for e in events for d in e["drug"] for t in e["effect"]}
        segments = engine.index([text])
        rows, _ = engine.extract(segments, "")
        for r in rows:
            for key in ("drug", "term"):
                engine.verify(r[key], segments)
        proposed = {(r["drug"]["text"], r["term"]["text"]) for r in rows}
        # Diagnose where the literal pair disappeared before a human saw it.
        mentions = [engine.mentions(s["text"], []) for s in segments]
        drugs = {d[2] for ds, _, _ in mentions for d in ds}
        terms = {t[2] for _, ts, _ in mentions for t in ts}
        for d, t in expected - proposed:
            if d not in drugs and t not in terms:
                agg["missing_both"] += 1
            elif d not in drugs:
                agg["missing_drug_only"] += 1
            elif t not in terms:
                agg["missing_term_only"] += 1
            else:
                agg["both_found_but_not_paired"] += 1
        agg.update(texts_with_candidates=int(bool(rows)), rows=len(rows),
                   unclear_rows=sum(r["kind"]=="unclear" for r in rows),
                   texts_with_reference_pairs=int(bool(expected)), unique_reference_pairs=len(expected),
                   pairs_found=len(proposed & expected), texts_all_pairs_found=int(bool(expected) and expected <= proposed),
                   texts_no_pair_found=int(bool(expected) and expected.isdisjoint(proposed)))
    return {
        "scope":"English PHEE test, target omitted. All candidate rows including unclear and negated. Exact drug/effect strings per annotated event, deduplicated per input. Retrieval only. No polarity, causality, precision or time-saving claim.",
        "weights_sha256":metrics["cpu_model"]["sha256"], "engine_sha256_lf_normalized":
            engine.h((ROOT / "engine.py").read_text("utf8")),
        **agg,
        "surface_pair_recall": round(agg["pairs_found"]/agg["unique_reference_pairs"], 5),
        "unclear_row_share": round(agg["unclear_rows"]/max(1,agg["rows"]), 5)
    }


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    print(json.dumps(audit(cli.parse_args().archive), indent=2))
