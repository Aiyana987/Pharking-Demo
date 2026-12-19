"""Transactional, single-flight, offline post-training outbox. No worker or network transport."""
import json
from datetime import datetime, timezone
import server
from .contract import compact
from .loop import DEFAULT, candidates, digest, sft_record, threshold


def install(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS pv_jobs (
            id TEXT PRIMARY KEY, state TEXT NOT NULL, created TEXT NOT NULL,
            manifest TEXT NOT NULL, closed TEXT, reason TEXT
        );
        CREATE UNIQUE INDEX IF NOT EXISTS pv_one_active ON pv_jobs(state)
            WHERE state='awaiting_approval';
        CREATE TABLE IF NOT EXISTS pv_used (
            sample TEXT PRIMARY KEY, job TEXT NOT NULL, receipt TEXT NOT NULL
        );
    """)


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _version(sample):
    # Corrections to the answer count as new content. Reauthorising identical text does not.
    return digest([sample["key"], sample["label"]])


def _ref(sample):
    # Bind the frozen batch to this exact source revision and every reviewed row.
    return digest(sample)


def _active(db):
    row = db.execute("SELECT id,created,manifest FROM pv_jobs WHERE state='awaiting_approval'").fetchone()
    if not row:
        return None
    manifest = json.loads(row[2])
    if digest(manifest) != row[0]:
        raise ValueError("任务摘要不一致，已停止交接")
    return dict(id=row[0], created=row[1], state="awaiting_approval", manifest=manifest)


def _preview(samples):
    records = [sft_record(s) for s in samples]
    return dict(format="pharking.posttrain.request.v1", operation="sft", mode="dry_run",
                execution_allowed=False, upload_allowed=False, submission_allowed=False,
                payload_digest=digest(records), records=len(records),
                gates=["training_rights_and_privacy", "source_and_holdout_isolation",
                       "token_and_cost_budget", "explicit_run_approval",
                       "paired_evaluation_before_release"])


def _inventory(db, documents):
    samples, per_doc, held = candidates(documents)
    used = {x[0] for x in db.execute("SELECT sample FROM pv_used")}
    pending = [s for s in samples if _version(s) not in used]
    for sample in samples:
        if _version(sample) in used:
            links = per_doc[sample["doc"]]["correction_status"]
            for rid in sample["rows"]:
                if rid in links:
                    links[rid] = "consumed"
    return pending, per_doc, held, len(samples)-len(pending)


def reconcile(db, documents, policy=DEFAULT):
    """Call within the review write transaction. All reads are from this transaction."""
    if not db.in_transaction:
        raise RuntimeError("请在复核写事务内触发")
    pending, per_doc, held, used = _inventory(db, documents)
    status = threshold(pending, policy)
    current = _active(db)
    available = {_ref(s) for s in pending}
    if current:
        frozen = current["manifest"]
        if (not set(frozen["refs"]) <= available or frozen["minimum"] != status["minimum"]):
            db.execute("UPDATE pv_jobs SET state='invalidated',closed=?,reason=? WHERE id=?",
                       (_now(), "source_consent_label_or_policy_changed", current["id"]))
            current = None
    if not current and status["eligible"]:
        # The preview materialises and validates the real SFT message format locally.
        # Only hashes and counts enter the queue. No patient text in this table.
        manifest = dict(refs=[_ref(s) for s in pending], counts=status["counts"],
                        minimum=status["minimum"], request=_preview(pending))
        job_id = digest(manifest)
        db.execute("""INSERT INTO pv_jobs VALUES(?, 'awaiting_approval', ?, ?, NULL, NULL)
                      ON CONFLICT(id) DO UPDATE SET state='awaiting_approval',closed=NULL,reason=NULL
                      WHERE pv_jobs.state='invalidated'""",
                   (job_id, _now(), compact(manifest)))
        current = _active(db)
    frozen_refs = set(current["manifest"]["refs"]) if current else set()
    waiting = []
    for sample in pending:
        if _ref(sample) not in frozen_refs:
            waiting.append(sample)
        else:
            links = per_doc[sample["doc"]]["correction_status"]
            for rid in sample["rows"]:
                if rid in links:
                    links[rid] = "frozen"
    history = [dict(id=i, state=state, created=created, closed=closed, reason=reason)
               for i, state, created, closed, reason in db.execute(
                   "SELECT id,state,created,closed,reason FROM pv_jobs ORDER BY rowid DESC LIMIT 10")]
    return dict(**status, execution_allowed=False, per_doc=per_doc, held=held, used=used,
                job=current, next_batch=threshold(waiting, policy), history=history)


def prepare_job(db, job_id, policy=DEFAULT):
    """Re-resolve a frozen job from the live, authorised source set. In-process use only."""
    if not db.in_transaction:
        raise RuntimeError("请在同一事务内复核授权")
    current = _active(db)
    if not current or job_id != current["id"]:
        raise ValueError("任务不存在或已失效")
    manifest = current["manifest"]
    inventory = {_ref(s): s for s in _inventory(db, server.docs(db))[0]}
    if not set(manifest["refs"]) <= inventory.keys():
        raise ValueError("来源或许可已变更")
    samples = [inventory[key] for key in manifest["refs"]]
    state = threshold(samples, policy)
    if (not state["eligible"] or state["minimum"] != manifest["minimum"]
            or _preview(samples) != manifest["request"]):
        raise ValueError("任务复验失败")
    return dict(job_id=job_id, **manifest["request"], examples=[sft_record(s) for s in samples])


def rehearsal(db, job_id, policy=DEFAULT):
    """Local consumer. Never returns original text to the browser or advances a training watermark."""
    request = prepare_job(db, job_id, policy)
    examples = request.pop("examples")
    if request["mode"] != "dry_run" or request["execution_allowed"] is not False:
        raise ValueError("实训入口关闭")
    return dict(**request, verified=len(examples), result="validated_offline", training_started=False)


def accept_receipt(db, receipt, policy=DEFAULT):
    """Future trusted worker boundary. No HTTP/CLI route. Never called by preview or rehearsal.

    The caller must authenticate a real training receipt outside this module.
    Only simulated in tests against a separate in-memory database.
    """
    if (type(receipt) is not dict or set(receipt) != {"job_id", "payload_digest", "run_id", "state"}
            or receipt["state"] != "succeeded" or not isinstance(receipt["run_id"], str)
            or not receipt["run_id"].strip()):
        raise ValueError("无有效的训练成功回执")
    request = prepare_job(db, receipt["job_id"], policy)
    docs = list(server.docs(db))
    if request["payload_digest"] != receipt["payload_digest"]:
        raise ValueError("训练回执与批次不匹配")
    refs = set(_active(db)["manifest"]["refs"])
    for sample in _inventory(db, docs)[0]:
        if _ref(sample) in refs:
            db.execute("INSERT INTO pv_used VALUES(?,?,?)", (_version(sample), request["job_id"], digest(receipt)))
    db.execute("UPDATE pv_jobs SET state='consumed',closed=? WHERE id=?", (_now(), request["job_id"]))
    return reconcile(db, docs, policy)
