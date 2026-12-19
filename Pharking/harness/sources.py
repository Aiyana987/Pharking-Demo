"""Read one R4 preview item or one saved document. No disk access."""
import engine
from .contract import check_input, compact, MAX_TEXT, string


def _slices(raw, budget, overlap):
    start = 0
    while start < len(raw):
        end = min(len(raw), start + budget)
        if end < len(raw):
            # Prefer a natural break in the last third of the window.
            stops = [raw.rfind(c, start + 2 * budget // 3, end) for c in "。！？!?\n"]
            dot = raw.rfind(". ", start + 2 * budget // 3, end)
            end = max(*stops, dot) + 1 or end
        if raw[start:end].strip():
            yield start, end
        if end == len(raw):
            break
        start = end - overlap


def prepare(doc, target=None, *, budget=640, overlap=48):
    if (type(budget) is not int or type(overlap) is not int
            or not 32 <= budget <= MAX_TEXT or not 0 <= overlap <= budget // 3):
        raise ValueError("budget")
    sid = doc.get("source_id") or doc.get("id")
    if not string(sid, 256) or doc.get("error"):
        raise ValueError("source")
    target = doc.get("target", "") if target is None else target
    if target == "":
        target = "*"
    check_input(dict(target=target, text="x"))
    # A complete literal target must fit on at least one side of every cut.
    overlap = max(overlap, len(target)-1)
    if overlap > budget // 3:
        raise ValueError("increase_budget_for_target")
    source = doc if "blocks" in doc else doc.get("source") or {}
    blocks = source.get("blocks")
    if blocks is None and "segs" in doc:
        blocks = [dict(location=f"第 {i} 页/块", method="unknown")
                  for i in range(1, doc["pages"] + 1)]
    if not isinstance(blocks, list) or not blocks:
        raise ValueError("blocks")
    pages = []
    for i, b in enumerate(blocks, 1):
        method = b["method"]
        if method not in ("native", "ocr", "unread", "unknown") or not string(b["location"], 512):
            raise ValueError("provenance")
        pages.append(dict(page=i, location=b["location"], method=method, error=b.get("error"),
                          unread=method == "unread" or i in doc.get("empty_pages", [])))
    if "blocks" in doc:
        raw = [b.get("text", "") for b in blocks]
        if any(type(s) is not str for s in raw):
            raise ValueError("text")
        segments = engine.index(raw)
        source_hash = engine.h(compact(raw))
    else:
        raw, segments, source_hash = None, doc["segs"], doc.get("source_hash")
    if len(segments) > 2600:
        raise ValueError("segment_limit")
    by_page = [[] for _ in pages]
    previous = (0, 0)
    for i, seg in enumerate(segments, 1):
        page, start, s = seg["page"], seg["start"], seg["text"]
        if (type(page) is not int or not 1 <= page <= len(pages) or type(start) is not int
                or start < 0 or (page, start) < previous or type(seg["id"]) is not int or seg["id"] != i
                or not string(s, 900) or engine.h(s) != seg["hash"]):
            raise ValueError("segment")
        meta = pages[page-1]
        if any(seg.get(k, meta[k]) != meta[k] for k in ("method", "location")):
            raise ValueError("segment_origin")
        previous = page, start + len(s)
        by_page[page-1].append(seg)

    jobs, windows = {}, []
    for meta, segs in zip(pages, by_page):
        if not segs:
            meta["unread"] = True
        if meta["unread"]:
            continue
        if raw is not None:
            runs = [(0, raw[meta["page"]-1], segs)]
        else:
            # R4 discarded the inter-sentence whitespace. Never guess it.
            runs = []
            for seg in segs:
                if runs and runs[-1][0] + len(runs[-1][1]) == seg["start"]:
                    base, s, group = runs[-1]
                    group.append(seg)
                    runs[-1] = base, s + seg["text"], group
                else:
                    runs.append((seg["start"], seg["text"], [seg]))
        for base, s, group in runs:
            for a, b in _slices(s, budget, overlap):
                text = s[a:b]
                q = dict(target=target, text=text)
                key = engine.h(compact(q))
                parts = []
                for seg in group:
                    x = seg["start"]
                    lo, hi = max(base+a, x), min(base+b, x+len(seg["text"]))
                    if hi > lo:
                        parts.append(dict(sid=seg["id"], segment_start=x, segment_hash=seg["hash"],
                                          fragment=seg["fragment"], window_range=[lo-base-a, hi-base-a]))
                ref = dict(**meta, source_id=sid, start=base+a, end=base+b, parts=parts,
                           window=len(windows)+1, request_id=key, split=a > 0 or b < len(s))
                windows.append(ref)
                jobs.setdefault(key, dict(input=q, windows=[], target_present=target == "*" or target in text)
                                )["windows"].append(ref["window"])
    for i, ref in enumerate(windows):
        ref["neighbors"] = [other["window"] for j in (i-1, i+1) if 0 <= j < len(windows)
                            and (other := windows[j])["page"] == ref["page"]]
        ref["overlaps"] = []
        for n in ref["neighbors"]:
            other = windows[n-1]
            lo, hi = max(ref["start"], other["start"]), min(ref["end"], other["end"])
            if lo < hi:
                ref["overlaps"].append(dict(window=n, page_range=[lo, hi]))
    return dict(source_id=sid, source_hash=source_hash, file_sha256=source.get("sha256"),
                citation=source.get("citation"), extent=source.get("extent"), language=doc.get("language"),
                warnings=source.get("warnings", []), pages=pages, target=target, budget=budget,
                overlap=overlap, windows=windows, requests=jobs,
                unread=[p["page"] for p in pages if p["unread"]])
