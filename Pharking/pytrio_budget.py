"""Local preparation only. No network, credentials, SDK calls or actual charges."""
import argparse
import hashlib
import json
import math
import zipfile
from decimal import Decimal
from pathlib import Path

from prepare import convert, dump, example, read_rows
from sft_plan import checked_template, encoded, format_pair, sha

ROOT = Path(__file__).resolve().parent
MODEL = "Qwen/Qwen3.5-4B"
DECODE = {"temperature": 0, "max_tokens": 128, "num_samples": 1}
RATES = {"train": "4.54", "prefill": "0.80", "cached": "0.30", "sample": "3.40"}


def digest(obj):
    raw = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def estimate(train_tokens, prompt_tokens, count, cap=128, reserve_percent=20):
    """One epoch, two inference passes, no cache discount or retries."""
    if any(type(x) is not int or x <= 0 for x in (train_tokens, prompt_tokens, count, cap)):
        raise ValueError("Expected positive integer token counts, limits and sample sizes")
    if type(reserve_percent) is not int or reserve_percent < 0:
        raise ValueError("Invalid reserve")
    def price(tokens, field):
        return Decimal(tokens) * Decimal(RATES[field]) / 1_000_000

    train = price(train_tokens, "train")
    prefill = price(2 * prompt_tokens, "prefill")
    sample = price(2 * count * cap, "sample")
    total = train + prefill + sample
    return {
        "cases": count, "input_tokens_per_pass": prompt_tokens, "output_limit_each": cap,
        "train_cny": float(train), "prefill_both_cny": float(prefill),
        "sample_both_at_limit_cny": float(sample), "total_at_limit_cny": float(total),
        "reserve_percent": reserve_percent,
        "budget_with_reserve_cny": math.ceil(total * (100 + reserve_percent)) / 100
    }


def normalize(text):
    return " ".join(text.casefold().split())


def build(archive, train_path, tokenizer_dir, save=None):
    metrics = json.loads((ROOT / "model/metrics.json").read_text("utf8"))
    plan = json.loads((ROOT / "model/preflight.json").read_text("utf8"))
    if sha(archive) != metrics["archive_sha256"] or sha(train_path) != plan["sha256"]:
        raise ValueError("Source changed. Rebuild and verify local preparation before costing.")
    if plan["candidate_model"] != MODEL or plan["epochs_proposal"] != 1:
        raise ValueError("This tariff is for one Qwen3.5-4B 64k epoch only")
    tok = checked_template(tokenizer_dir)
    train_contexts = set()
    tokens = empty = chinese = n = 0
    for row in train_path.read_text("utf8").splitlines():
        item = json.loads(row)
        n += 1
        tokens += len(encoded(item, tok)["model_input"])
        text = json.loads(item["messages"][1]["content"])["text"]
        train_contexts.add(normalize(text))
        chinese += any("\u4e00" <= ch <= "\u9fff" for ch in text)
        empty += not json.loads(item["messages"][2]["content"])["events"]
    if (tokens, n, empty) != (plan["one_epoch_shifted_tokens"], plan["deduplicated_count"], plan["empty_output_count"]):
        raise ValueError("Candidate statistics do not match preflight")
    with zipfile.ZipFile(archive) as z:
        test = read_rows(z, "test")
        seen_docs = {i["id"].split("_")[0] for split in ("train", "dev") for i in read_rows(z, split)}
    if len(test) != metrics["splits"]["test"]["texts"]:
        raise ValueError("Unexpected test count")
    blind, gold, lengths = [], [], []
    skipped_events = 0
    for index, row in enumerate(test, 1):
        text, _, events = convert(row)
        if normalize(text) in train_contexts or row["id"].split("_")[0] in seen_docs:
            raise ValueError("Candidate text or source group overlaps test")
        # The rendered prompt is built without any annotation, even the target is fixed.
        prefix, _ = format_pair(example(text, "*", []))
        request = dict(case_id=f"test-{index:04d}", text=text, prompt=prefix,
                       model=MODEL, decode=DECODE.copy())
        blind.append(dict(request, input_sha256=digest(request)))
        # Some PHEE events have only out-of-scope fields. Retain the case and
        # count these annotations without rewarding an all-empty event object.
        projected = [e for e in events if any(e.values())]
        skipped_events += len(events) - len(projected)
        gold.append(dict(case_id=request["case_id"], events=projected))
        lengths.append(len(tok.encode(prefix, add_special_tokens=False).ids))
    report = {
        "basis": "Local estimate only, no cloud calls. One LoRA epoch. Two passes. No cache discount, retries or unrelated jobs.",
        "date": "2026-12-19", "tariff": "https://pytrio.com/home/pricing",
        "billing": "https://docs.pytrio.com/guide/resources/prefill-cache",
        "model": MODEL, "context": "64k", "cny_per_million": RATES,
        "candidate_sha256": plan["sha256"], "train_positions": tokens, "candidates": n,
        "distinct_normalized_texts": len(train_contexts), "empty_outputs": empty,
        "examples_with_cjk_ideographs": chinese, "test_cases_without_events": sum(not x["events"] for x in gold),
        "events_without_selected_fields_omitted": skipped_events,
        "input_manifest_sha256": digest(blind), "reference_sha256": digest(gold),
        "scenarios": [estimate(tokens, sum(lengths[:k]), k, DECODE["max_tokens"]) for k in (32, 128, len(test))],
    }
    if save:
        # Local data remains untracked. Never put the answer file next to the provider's input.
        save.mkdir(parents=True, exist_ok=False)
        for subdir, rows in (("inputs", blind), ("scorer", gold)):
            (save / subdir).mkdir()
            dump(save / subdir / "test.local.jsonl", rows)
        (save / "manifest.json").write_text(json.dumps(report, indent=2) + "\n", "utf8")
    return report


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", type=Path)
    cli.add_argument("candidate", type=Path)
    cli.add_argument("tokenizer_dir", type=Path)
    cli.add_argument("--freeze", help="New local batch name under .local/experiments")
    args = cli.parse_args()
    if args.freeze is not None and not args.freeze.isalnum():
        cli.error("Use a new alphanumeric name")
    dest = ROOT / ".local/experiments" / args.freeze if args.freeze else None
    print(json.dumps(build(args.archive, args.candidate, args.tokenizer_dir, dest), indent=2))
