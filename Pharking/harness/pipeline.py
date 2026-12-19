"""Host-controlled extraction, validation and human-only review."""
from copy import deepcopy
from datetime import datetime, timezone
import re
import engine
import pv_intake
from .adapters import extract, message_request
from .client import stdio_verify
from .contract import compact, FIELDS, ROLES, string, verify_events
from .sources import prepare

VERIFY = {"local": verify_events, "stdio": stdio_verify}
SAFE_CODES = {"format", "terms", "status", "unquoted", "target", "duplicate_key", "empty_event",
              "arguments", "invalid_json", "invalid_number", "missing_response", "too_many_anchors",
              "protocol", "allowlist", "capabilities", "tool_mismatch", "tool_error", "line_limit",
              "invalid_response"}


def _trace_call(log, key, name, call):
    for attempt in (1, 2):
        entry = dict(request_id=key, action=name, attempt=attempt)
        log.append(entry)
        try:
            result = call()
        except (TimeoutError, BrokenPipeError) as exc:
            entry["error"] = type(exc).__name__
            if attempt == 1:
                continue
        except Exception as exc:
            code = str(exc) if type(exc) is ValueError else ""
            entry["error"] = code if code in SAFE_CODES else "operation_failed"
        else:
            entry["ok"] = True
            return result
        return None


def _map_mentions(ref, ev):
    flags = ev["flags"]
    segments = set()
    for terms in ev["mentions"].values():
        for mention in terms:
            hits = []
            for a, b in mention["source_ranges"]:
                spans = []
                for part in ref["parts"]:
                    x, y = part["window_range"]
                    left, right = max(a, x), min(b, y)
                    if left < right:
                        segments.add(part["sid"])
                        start = ref["start"] - part["segment_start"]
                        spans.append(dict(sid=part["sid"], a=start+left, b=start+right))
                lo, hi = ref["start"] + a, ref["start"] + b
                shared = [o["window"] for o in ref["overlaps"]
                          if o["page_range"][0] <= lo and hi <= o["page_range"][1]]
                if shared:
                    flags.append("check_overlap_duplicate")
                hits.append(dict(page_range=[lo, hi], segments=spans, also_in_windows=shared))
                if len(spans) != 1:
                    flags.append("check_segment_boundaries")
            mention["origin_hits"] = hits
    if len(segments) > 1:
        flags.append("check_cross_segment_or_repeat")


def _guard(text, ref, ev, many):
    flags, status = ev["flags"], ev["model_status"]
    if many:
        flags.append("check_grouping_and_patient")
    if re.search(engine.PATIENT_CHANGE, text, re.I):
        flags.append("patient_boundary")
    if engine.EXAMPLE_CONTEXT.search(text):
        flags.append("example_context")
    if ref["split"] or any(p["fragment"] for p in ref["parts"]):
        flags.append("partial_context")
    if ref["neighbors"]:
        flags.append("inspect_adjacent_windows")
    if ref["method"] == "ocr":
        flags.append("verify_ocr")
    if ref["error"]:
        flags.append("partial_read")
    if status not in ("negated", "both"):
        for m in ev["mentions"]["effect"]:
            for a, b in m["source_ranges"]:
                # Check nearby negation independently of the extraction.
                left = re.split(r"[。！？!?\n]|\.\s", text[:a])[-1]
                right = re.split(r"[。！？!?\n]|\.\s", text[b:])[0]
                phrase = left + text[a:b] + right
                kind, _ = engine.classify(phrase, len(left), len(left)+b-a, "")
                clause = re.split(r"[，；,;]|\bbut\b|但是|然而|但", left, flags=re.I)[-1]
                if (kind == "negated" or re.search(engine.NEG + r"|未发现|未记录|未诉|不伴有|否定", clause, re.I)
                        or re.match(r"\s*(?:未见|未发生|未出现|被否认|was not|were not|did not)", right, re.I)):
                    flags.append("possible_negation")
                if status == "reported" and re.search(engine.UNCERTAIN, phrase, re.I):
                    flags.append("possible_speculation")
    ev["flags"] = list(dict.fromkeys(flags))
    if status in ("negated", "both"):
        ev["review_hints_only"] = {}
    elif "possible_negation" in flags or "possible_speculation" in flags:
        ev.update(queue="review_status_conflict", review_hints_only={})
    elif any(flag in flags for flag in ("patient_boundary", "example_context", "partial_context",
                                        "check_cross_segment_or_repeat", "confirm_grouping_no_auto_pairing",
                                        "partial_read", "check_segment_boundaries", "check_overlap_duplicate")):
        ev["review_hints_only"] = {}
        if status == "reported":
            ev["queue"] = "review_context"


def _review(plan, ref, q, obj, role):
    events = obj["events"]
    supported = [e for e in events if e["status"] != "unresolved"]
    draft = pv_intake.intake(q["text"], dict(events=supported), source_id=plan["source_id"],
                             location=ref["location"], language=plan["language"], citation=plan["citation"],
                             model_id=role, target=q["target"])
    if events and not supported:
        draft["issues"].remove("nothing_extracted_does_not_rule_out_case")
    if plan["unread"]:
        draft["issues"].append("incomplete_document")
    validated = iter(draft["evidence"])
    evidence = []
    for i, event in enumerate(events, 1):
        if event["status"] == "unresolved":
            mentions = {k: [pv_intake.anchors(q["text"], t) for t in event[k]] for k in FIELDS}
            flags = ["cpu_unresolved"]
            if any(m["choose_occurrence"] for vals in mentions.values() for m in vals):
                flags.append("resolve_repeated_text")
            if len(event["drug"]) > 1 or len(event["effect"]) > 1:
                flags.append("confirm_grouping_no_auto_pairing")
            if not event["drug"]:
                flags.append("product_missing")
            item = dict(model_status="unresolved", queue="manual_unresolved", mentions=mentions,
                        review_hints_only={}, flags=flags)
        else:
            item = next(validated)
        item["local_event"] = i
        _map_mentions(ref, item)
        _guard(q["text"], ref, item, len(events) > 1)
        evidence.append(item)
    draft["evidence"] = evidence
    return draft


def run(doc, target=None, *, role="cpu", replies=None, transport="local", budget=640, overlap=48):
    if role not in ROLES or transport not in VERIFY or (replies is not None and type(replies) is not dict):
        raise ValueError("route")
    plan = prepare(doc, target, budget=budget, overlap=overlap)
    log, rows, answers = [], [], {}
    for key, request in plan["requests"].items():
        q = request["input"]
        if role != "cpu":
            request["binding"] = message_request(q, role)["binding"]
        raw = _trace_call(log, key, "extract."+role, lambda: extract(q, role, replies or {}))
        if raw is not None:
            answers[key] = _trace_call(log, key, transport+".verify_events",
                                       lambda: VERIFY[transport](**q, role=role, output=raw))
        if answers.get(key) is None:
            request["error"] = log[-1].get("error", "missing_response")
        else:
            request["answer"] = answers[key]
    for ref in plan["windows"]:
        key = ref["request_id"]
        r = plan["requests"][key]
        row = dict(window=ref["window"], request_id=key, queue="blocked")
        if "error" in r:
            row["reason"] = r["error"]
        else:
            draft = _trace_call(log, key, "pv_intake",
                                lambda: _review(plan, ref, r["input"], r["answer"], role))
            log[-1]["window"] = ref["window"]
            if draft is None:
                row["reason"] = log[-1]["error"]
            else:
                row.update(queue="review" if draft["evidence"] else "verify_empty", draft=draft)
        rows.append(row)
    return dict(format="pharking.harness.v1", purpose="human_review_only",
                execution="local_rules" if role == "cpu" else "offline_reply_replay",
                submission_allowed=False, training_allowed=False, role=role, transport=transport,
                plan=plan, rows=rows, trace=log, revisions=[], feedback_candidates=[])


def revise(report, window, *, reviewer, note, decision="pending", event=None, feedback=False):
    """Return a new review snapshot. Original evidence stays unchanged."""
    if (type(window) is not int or not 1 <= window <= len(report["rows"])
            or decision not in ("pending", "exclude", "retain_for_review", "correct")
            or not string(reviewer, 80) or not string(note, 1200) or type(feedback) is not bool):
        raise ValueError("revision")
    row = report["rows"][window-1]
    evidence = row.get("draft", {}).get("evidence", [])
    if event is not None and (type(event) is not int or not 1 <= event <= len(evidence)):
        raise ValueError("event")
    copy = deepcopy(report)
    history = copy["revisions"]
    change = dict(rev=len(history)+1, time=datetime.now(timezone.utc).isoformat(),
                  source_id=report["plan"]["source_id"], window=window, request_id=row["request_id"],
                  event=event, reviewer=reviewer, note=note, decision=decision)
    history.append(change)
    if feedback:
        copy["feedback_candidates"].append(dict(rev=change["rev"], training_allowed=False))
    return copy
