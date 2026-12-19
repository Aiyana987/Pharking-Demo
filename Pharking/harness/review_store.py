"""Isolated R4-compatible review store. All new decisions pass through one transaction."""
from contextlib import contextmanager
import json

import engine
import learning
import server
from .contract import compact, string
from .loop import DEFAULT, official
from .pipeline import run
from . import trigger


def install(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS docs(id TEXT PRIMARY KEY, doc TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS history(doc TEXT, seq INTEGER, item TEXT, PRIMARY KEY(doc,seq));
    """)
    trigger.install(db)


@contextmanager
def transaction(db):
    if db.in_transaction:
        raise RuntimeError("不能嵌套复核事务")
    if db.execute("PRAGMA temp_store").fetchone()[0] != 2:
        db.execute("PRAGMA temp_store=MEMORY")
    with db:
        db.execute("BEGIN IMMEDIATE")
        # The frozen R4 save hook also computes a legacy snapshot. Isolate it in memory.
        db.execute("CREATE TEMP TABLE IF NOT EXISTS pending(version TEXT PRIMARY KEY,batch TEXT,created TEXT)")
        yield
        db.execute("DELETE FROM temp.pending")


def _one_hit(mention, doc):
    if len(mention["origin_hits"]) != 1:
        return None
    hits = mention["origin_hits"][0]["segments"]
    if len(hits) != 1:
        return None
    span = dict(**hits[0], text=mention["verbatim"])
    engine.verify(span, doc["segs"])
    return span


def _bridge(doc, role, replies):
    """Map only independently anchored fields to R4. Keep unsplittable groups in the report."""
    if doc["scope"] != "all":
        raise ValueError("模型复核请选全部字段")
    report = run(doc, role=role, replies=replies)
    rows, notes, seen = [], [], set()
    for row in report["rows"]:
        w = report["plan"]["windows"][row["window"]-1]
        sid = w["parts"][0]["sid"] if w["parts"] else 1
        if row["queue"] == "blocked":
            notes.append([sid, "抽取被拦截，请核实原文和回复"])
            continue
        for item in row["draft"]["evidence"]:
            mentions = item["mentions"]
            if (len(mentions["drug"]) != 1 or len(mentions["effect"]) > 1
                    or len(mentions["indication"]) > 1 or not (mentions["effect"] or mentions["indication"])):
                notes.append([sid, "多项分组或缺字段，请手工核对并补录"])
                continue
            dr = _one_hit(mentions["drug"][0], doc)
            for field in ("indication", "effect"):
                for mention in mentions[field]:
                    term = _one_hit(mention, doc)
                    if (not dr or not term or (term["sid"] == dr["sid"] and
                            max(term["a"], dr["a"]) < min(term["b"], dr["b"]))):
                        notes.append([sid, "原词重复、重叠或跨句，请指定位置补录"])
                        continue
                    rid = engine.h(compact([dr, term]))[:16]
                    if rid in seen:
                        notes.append([sid, "同一位置重复抽取，请核实是否冲突"])
                        for prior in rows:
                            if prior["id"] == rid:
                                prior.update(kind="unclear", original="unclear", caution="多次抽取，须核对各次状态")
                                prior["negation_conflict"] |= item["model_status"] in ("negated", "both")
                        continue
                    seen.add(rid)
                    status = item["model_status"]
                    kind = "indication" if field == "indication" else "event"
                    if status == "negated":
                        kind = "negated" if field == "effect" else "unclear"
                    elif status != "reported" or item["queue"] in ("review_status_conflict", "review_context"):
                        kind = "unclear"
                    caution = "请核对原文语境和归属" if (kind == "unclear" or dr["sid"] != term["sid"]
                              or "verify_ocr" in item["flags"]) else ""
                    rows.append(dict(id=rid, drug=dr, term=term, kind=kind, original=kind, status="pending",
                                     reason=f"{role} · {status}", caution=caution, manual=False,
                                     model_status=status, negation_conflict="possible_negation" in item["flags"]))
    if len(rows) > 800:
        raise ValueError("候选超过 800 项，请分篇处理")
    doc.update(rows=rows, bridge_blocked=bool(notes), extraction=report,
               run=dict(notes=notes[:250], note_total=len(notes), log=[], counts={}))


def _apply(db, p):
    op = p["op"]
    if op not in {"edit", "ignore", "reset", "undo", "add", "consent", "source", "compare"}:
        raise ValueError("不支持该操作")
    before = server.get(db, p["doc"])
    if op == "consent":
        if type(p.get("allow")) is not bool:
            raise ValueError("请明确确认或撤回本地复用")
        if p["allow"] is before["consent"] and type(p.get("rev")) is int and p["rev"] == before["rev"]:
            return before["id"]
    if op == "consent" and p.get("allow") is True:
        if before["empty_pages"] or before.get("bridge_blocked"):
            raise ValueError("未读或无法定位的内容仍待核查，不能授权复用")
    needs_actor = op in {"edit", "ignore", "reset", "undo", "add", "consent"}
    if needs_actor and not string(p.get("reviewer"), 80):
        raise ValueError("请填写复核人代号")
    note = server.validate_text(p.get("note", ""), 320)
    if op in {"add", "edit", "ignore"}:
        row = next((r for r in before["rows"] if r["id"] == p.get("row")), None)
        if op == "edit" and (row is None or p.get("kind") not in engine.LABELS):
            raise ValueError("请选择条目和复核分类")
        ocr = row and any(before["segs"][row[k]["sid"]-1].get("method") == "ocr" for k in ("drug","term"))
        if (op != "edit" or row["original"] != p["kind"] or row.get("caution") or ocr) and not note:
            raise ValueError("改判、补录、排除、识别页或有歧义时，请填写复核理由")
    doc_id = server.mutate(db, p)
    d = server.get(db, doc_id)
    event = json.loads(db.execute("SELECT item FROM history WHERE doc=? AND seq=?",
                                  (doc_id, d["rev"])).fetchone()[0])
    if needs_actor:
        event["reviewer"] = p["reviewer"].strip()
    if op in ("edit", "add", "ignore"):
        row = next(r for r in d["rows"] if r["id"] == event["after"]["id"])
        row.update(reviewer=event["reviewer"], reviewed_at=event["time"])
        event["after"] = row
    if op == "source":
        d["consent"] = False
    db.execute("UPDATE history SET item=? WHERE doc=? AND seq=?", (compact(event), doc_id, d["rev"]))
    db.execute("UPDATE docs SET doc=? WHERE id=?", (compact(d), doc_id))
    return doc_id


def _library_entry(doc):
    source = doc.get("source") or {}
    return dict(**server.summary(doc), citation=source.get("citation", ""), file=source.get("file", ""),
                extent=source.get("extent", "范围未注明"), consent=doc["consent"],
                incomplete=bool(doc["empty_pages"] or source.get("incomplete")))


def operate(db, p, policy=DEFAULT):
    """Same interface as R4 /api plus an optional extraction replay and a dry-run rehearsal."""
    if type(p) is not dict or type(p.get("op")) is not str:
        raise ValueError("参数错误")
    op = p["op"]
    with transaction(db):
        doc_id = p.get("doc")
        if op == "create":
            new = server.create(p)
            # R4 applies source_fields to previews only. Preserve the same citation
            # and extent when the connected UI submits a pasted passage.
            if "text" in p and "sample" not in p and "pdf" not in p and "source" not in new:
                fields = server.previews.source_fields(p, dict(name=new["name"]))
                new["source"] = dict(**fields, file="", archive=None, format="text", incomplete=False,
                                     warnings=[], blocks=[dict(location="粘贴文本", method="native", error=None)])
                for seg in new["segs"]:
                    seg.update(location="粘贴文本", method="native")
            if "extractor" in p:
                _bridge(new, p["extractor"], p.get("replies"))
            doc_id = new["id"]
            if not db.execute("SELECT 1 FROM docs WHERE id=?", (doc_id,)).fetchone():
                server.insert(db, new)
        elif op not in ("read", "rehearse"):
            doc_id = _apply(db, p)
        documents = list(server.docs(db))
        if not documents:
            if op != "read":
                raise ValueError("无可复核文献")
            server.insert(db, server.create({"sample": 0}))
            documents = list(server.docs(db))
        d = server.get(db, doc_id) if doc_id else documents[0]
        loop = trigger.reconcile(db, documents, policy)
        summary = loop.pop("per_doc")[d["id"]]
        formal = official(d)
        approved = {record["id"] for record in formal["records"]}
        summary.update(approved=len(approved), withheld=[r["id"] for r in d["rows"]
                       if r["status"] in ("confirmed", "corrected") and r["id"] not in approved])
        loop["document"] = summary
        if op == "rehearse":
            loop["rehearsal"] = trigger.rehearsal(db, p["job_id"], policy)
        return dict(doc=d, library=[_library_entry(x) for x in documents], history=server.history(db, d["id"]),
                    hints=learning.reference_hints(d, documents),
                    samples=[x["name"] for x in engine.EXAMPLES], loop=loop)
