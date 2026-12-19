"""Only self-written text, temporary in-memory SQLite and a socket-free HTTP adapter."""
import csv
from importlib.util import find_spec
from io import BytesIO, StringIO
import json
import sqlite3
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import server
from harness import trigger
from harness.adapters import message_request
from harness.contract import compact, parse
from harness.drill import act, reviewed, sample
from harness.example import event
from harness.loop import Policy, candidates, official, threshold
from harness.review_store import install, operate, transaction
from harness.workbench import Handler, export, seed_practice


class Flow(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        install(self.db)

    def created(self, text, **kwargs):
        return operate(self.db, dict(op="create", text=text, **kwargs))["doc"]

    def edit(self, doc, idx, kind, note=""):
        return act(self.db, doc, "edit", row=doc["rows"][idx]["id"], kind=kind, note=note)

    def populate(self):
        first = reviewed(self.db, "阿莫西林")
        second = reviewed(self.db, "布洛芬")
        last = reviewed(self.db, "阿司匹林", correct=False)
        return first, second, last

    def test_yes_correct_no_pending_and_unresolved(self):
        doc = self.created(sample("布洛芬"))
        self.assertEqual(official(doc)["records"], [])
        with self.assertRaisesRegex(ValueError, "理由"):
            self.edit(doc, 0, "event")
        doc = self.edit(doc, 0, "event", "核实原文写有新发皮疹")["doc"]
        self.assertEqual(official(doc)["records"][0]["review"], "corrected")
        doc = self.edit(doc, 1, "event")["doc"]
        doc = act(self.db, doc, "ignore", row=doc["rows"][2]["id"], note="不属于本条")["doc"]
        result = self.edit(doc, 3, "unclear", "仍待核对")
        self.assertEqual([r["review"] for r in official(result["doc"])["records"]], ["corrected","confirmed"])
        self.assertEqual(len(result["loop"]["document"]["withheld"]), 1)
        self.assertEqual(result["history"][-1]["before"]["kind"], "unclear")
        self.assertEqual(result["history"][-1]["after"]["kind"], "event")
        self.assertEqual(result["history"][-1]["reviewer"], "演练复核员")

    def test_negative_cannot_be_promoted(self):
        d = self.created("阿司匹林后未出现头痛。")
        d = self.edit(d, 0, "negated")["doc"]
        self.assertTrue(official(d)["records"][0]["evidence_only"])
        r = self.edit(d, 0, "event", "故意测试错误升格")
        self.assertFalse(official(r["doc"])["records"])
        self.assertEqual(act(self.db, r["doc"], "consent", allow=True)["loop"]["counts"]["samples"], 0)

    def test_manual_and_reopen(self):
        doc = self.created("服用制剂松后新发耳鸣。")
        result = act(self.db, doc, "add", drug="制剂松", term="耳鸣", kind="event", ds=1, ts=1, note="补录原句")
        d = result["doc"]
        self.assertEqual(official(d)["records"][0]["review"], "corrected")
        self.assertEqual(result["loop"]["document"]["corrections"], 1)
        self.assertEqual(result["loop"]["counts"]["samples"], 0)
        again = act(self.db, d, "reset", row=d["rows"][0]["id"])["doc"]
        self.assertEqual(official(again)["records"], [])

    def test_consent_separate_from_publication(self):
        r = reviewed(self.db, "布洛芬", consent=False)
        self.assertEqual(len(official(r["doc"])["records"]), 4)
        self.assertEqual(r["loop"]["document"]["hold"], "no_consent")
        self.assertEqual(r["loop"]["counts"]["samples"], 0)
        approved = act(self.db, r["doc"], "consent", allow=True)
        self.assertEqual(approved["loop"]["document"]["accepted_fixes"], 1)
        cancelled = act(self.db, approved["doc"], "consent", allow=False)
        self.assertEqual(len(official(cancelled["doc"])["records"]), 4)
        self.assertEqual(cancelled["loop"]["counts"]["samples"], 0)

    def test_deny_bad_actor_revision_and_scope(self):
        d = self.created("阿司匹林后出现头痛。", scope="safety")
        with self.assertRaises(ValueError):
            operate(self.db, dict(op="edit", row=d["rows"][0]["id"], doc=d["id"], kind="event", rev=0))
        actual = self.edit(d, 0, "event")["doc"]
        with self.assertRaises(ValueError):
            self.edit(d, 0, "event")
        with self.assertRaises(ValueError):
            act(self.db, actual, "consent", allow=True)
        self.assertEqual(len(server.history(self.db, d["id"])), 1)

    def test_csv_json_are_version_bound(self):
        d = self.created("阿司匹林后出现头痛。阿司匹林后出现皮疹。")
        d = self.edit(d, 0, "event", "=1+1")["doc"]
        path = f"/verified/{d['id']}/{d['rev']}"
        content = export(self.db, path+".csv")[0].decode("utf-8-sig")
        self.assertIn("'=1+1", content)
        self.assertEqual([r["字段"] for r in csv.DictReader(StringIO(content))], ["头痛"])
        self.assertEqual(len(json.loads(export(self.db, path+".json")[0])["records"]), 1)
        self.assertEqual(len(json.loads(export(self.db, "/export/"+d["id"]+".json")[0])["document"]["rows"]), 2)
        self.edit(d, 1, "event")
        with self.assertRaises(ValueError):
            export(self.db, path+".json")

    def test_actual_harness_replay_to_formal_and_pool(self):
        text = "服用布洛芬后新发皮疹。"
        key = message_request(dict(target="*", text=text), "sft")["binding"]
        output = compact(dict(events=[dict(drug=["布洛芬"], indication=["皮疹"], effect=[], status="reported")]))
        d = self.created(text, extractor="sft", replies={key:output})
        self.assertEqual(d["rows"][0]["kind"], "indication")
        changed = self.edit(d, 0, "event", "新发症状，不是治疗原因")
        self.assertEqual(official(changed["doc"])["records"][0]["kind"], "event")
        result = act(self.db, changed["doc"], "consent", allow=True)
        self.assertEqual(result["loop"]["counts"]["fixes"], 1)
        c = candidates([result["doc"]])[0][0]
        self.assertEqual(c["output"]["events"][0]["effect"], ["皮疹"])

    def test_ambiguous_reply_and_missing_response_block_reuse(self):
        text = "服用阿司匹林后出现头痛，随访提到头痛。"
        key = message_request(dict(target="*", text=text), "flagship")["binding"]
        reply = compact(dict(events=[event(["阿司匹林"], ["头痛"])]))
        for replies in ({key:reply}, {}):
            d = self.created(text, extractor="flagship", replies=replies)
            self.assertTrue(d["bridge_blocked"])
            self.assertFalse(d["rows"])
            with self.assertRaises(ValueError):
                act(self.db, d, "consent", allow=True)

    def test_idempotent_threshold_and_rehearsal(self):
        a, b, c = self.populate()
        self.assertIsNone(a["loop"]["job"])
        self.assertIsNone(b["loop"]["job"])
        self.assertEqual(b["loop"]["gaps"], dict(samples=4, sources=1, fixes=0, fix_sources=0))
        job = c["loop"]["job"]
        self.assertEqual(job["state"], "awaiting_approval")
        self.assertEqual(job["manifest"]["request"]["records"], 12)
        self.assertNotIn("皮疹", compact(job))
        for _ in range(2):
            step = act(self.db, c["doc"], "rehearse", job_id=job["id"])["loop"]
            self.assertEqual(step["job"]["id"], job["id"])
            self.assertEqual(len(step["history"]), 1)
            self.assertEqual(step["used"], 0)
            self.assertFalse(step["rehearsal"]["training_started"])
            self.assertFalse(step["rehearsal"]["upload_allowed"])
        with self.assertRaises(ValueError):
            act(self.db, c["doc"], "run_training", job_id=job["id"])
        with transaction(self.db):
            request = trigger.prepare_job(self.db, job["id"])
        self.assertFalse(request["execution_allowed"])
        self.assertNotIn("演练复核员", compact(request))
        self.assertNotIn("原文明确写有", compact(request))
        self.assertEqual(sum(parse(x["messages"][-1]["content"])["events"][0]["status"] == "negated"
                             for x in request["examples"]), 3)

    def test_unrelated_arrivals_revoke_and_reauthorize(self):
        a, _, c = self.populate()
        job = c["loop"]["job"]["id"]
        extra = reviewed(self.db, "华法林", correct=False)
        self.assertEqual(extra["loop"]["job"]["id"], job)
        self.assertEqual(extra["loop"]["next_batch"]["counts"]["samples"], 4)
        withdrawn = act(self.db, a["doc"], "consent", allow=False)
        self.assertIsNone(withdrawn["loop"]["job"])
        self.assertEqual(withdrawn["loop"]["history"][0]["state"], "invalidated")
        with self.assertRaises(ValueError):
            act(self.db, a["doc"], "rehearse", job_id=job)
        new_job = act(self.db, withdrawn["doc"], "consent", allow=True)["loop"]["job"]
        self.assertNotEqual(job, new_job["id"])

    def test_one_source_cannot_trigger(self):
        rows = [dict(source=str(i//4), fix=i<2) for i in range(12)]
        self.assertFalse(threshold(rows)["eligible"])
        self.assertEqual(threshold(rows)["gaps"]["fix_sources"], 1)
        with self.assertRaises(ValueError):
            Policy(samples=0)

    def test_dedup_and_conflict(self):
        a = reviewed(self.db, "布洛芬")
        b = reviewed(self.db, "布洛芬")
        self.assertEqual(b["loop"]["counts"]["samples"], 4)
        self.assertEqual(b["loop"]["counts"]["sources"], 1)
        changed = self.edit(b["doc"], 0, "indication", "用于冲突检查")
        c = act(self.db, changed["doc"], "consent", allow=True)
        self.assertEqual(c["loop"]["counts"]["samples"], 3)
        self.assertEqual(c["loop"]["held"]["conflict"], 2)
        self.assertEqual(c["loop"]["counts"]["fixes"], 0)

    def test_rollback_when_queue_write_fails(self):
        d = self.created("阿司匹林后出现头痛。")
        with patch.object(trigger, "reconcile", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                self.edit(d, 0, "event")
        self.assertEqual(server.get(self.db, d["id"]), d)
        self.assertEqual(server.history(self.db, d["id"]), [])

    def test_frozen_batch_rechecks_consent_even_before_reconcile(self):
        a, _, c = self.populate()
        with transaction(self.db):
            changed = dict(a["doc"], consent=False)
            self.db.execute("UPDATE docs SET doc=? WHERE id=?", (compact(changed), changed["id"]))
            with self.assertRaises(ValueError):
                trigger.prepare_job(self.db, c["loop"]["job"]["id"])

    def test_practice_flow_labels_and_exports(self):
        seed_practice(self.db)
        first = operate(self.db, dict(op="read"))
        d = first["doc"]
        self.assertEqual(first["loop"]["counts"]["samples"], 8)
        changed = self.edit(d, 0, "event", "原文写有新发皮疹")
        row_id = d["rows"][0]["id"]
        self.assertEqual(changed["loop"]["document"]["correction_status"][row_id], "no_consent")
        result = act(self.db, changed["doc"], "consent", allow=True)
        self.assertEqual(result["loop"]["document"]["correction_status"][row_id], "frozen")
        body, _, name = export(self.db, f"/verified/{d['id']}/{result['doc']['rev']}.json", practice=True)
        self.assertTrue(name.startswith("demo-"))
        self.assertTrue(json.loads(body)["demo"])

    def test_duplicate_or_repeat_consent_does_not_churn_frozen_job(self):
        a, _, c = self.populate()
        job = c["loop"]["job"]["id"]
        repeat = act(self.db, a["doc"], "consent", allow=True)
        self.assertEqual(repeat["doc"]["rev"], a["doc"]["rev"])
        dup = reviewed(self.db, "布洛芬")
        self.assertEqual(dup["loop"]["job"]["id"], job)
        self.assertEqual(len(dup["loop"]["history"]), 1)
        self.assertIn("duplicate", dup["loop"]["document"]["correction_status"].values())
        self.assertEqual(dup["loop"]["next_batch"]["counts"]["samples"], 0)

    def test_updated_labels_invalidate_frozen_job(self):
        a, _, c = self.populate()
        job = c["loop"]["job"]["id"]
        change = self.edit(a["doc"], 0, "unclear", "重开待核")
        self.assertFalse(change["doc"]["consent"])
        self.assertIsNone(change["loop"]["job"])
        self.assertEqual(change["loop"]["history"][0]["state"], "invalidated")
        with self.assertRaises(ValueError):
            act(self.db, change["doc"], "rehearse", job_id=job)

    def test_simulated_receipt_releases_next_frozen_batch(self):
        _, _, c = self.populate()
        first = c["loop"]["job"]
        for drug in ("华法林", "二甲双胍", "奥美拉唑"):
            latest = reviewed(self.db, drug)
        self.assertEqual(latest["loop"]["job"]["id"], first["id"])
        self.assertTrue(latest["loop"]["next_batch"]["eligible"])
        with transaction(self.db):
            state = trigger.accept_receipt(self.db, dict(job_id=first["id"], state="succeeded",
                payload_digest=first["manifest"]["request"]["payload_digest"], run_id="mock-only"))
        self.assertNotEqual(state["job"]["id"], first["id"])
        self.assertEqual(state["job"]["manifest"]["counts"]["samples"], 12)
        self.assertEqual(state["used"], 12)
        self.assertFalse(state["execution_allowed"])

    def test_ocr_review_and_unread_restrictions(self):
        d = self.created("阿司匹林后出现头痛。")
        d["segs"][0]["method"] = "ocr"
        d["empty_pages"] = [2]
        with self.db:
            self.db.execute("UPDATE docs SET doc=? WHERE id=?", (compact(d), d["id"]))
        with self.assertRaisesRegex(ValueError, "理由"):
            self.edit(d, 0, "event")
        approved = self.edit(d, 0, "event", "识别文字与原图一致")["doc"]
        self.assertTrue(official(approved)["incomplete"])
        with self.assertRaises(ValueError):
            act(self.db, approved, "consent", allow=True)

    def test_only_matching_simulated_success_advances_watermark(self):
        a, _, c = self.populate()
        job = c["loop"]["job"]
        fake = dict(job_id=job["id"], payload_digest=job["manifest"]["request"]["payload_digest"],
                    state="succeeded", run_id="unit-test-in-memory")
        with transaction(self.db):
            for bad in (dict(fake, state="failed"), dict(fake, payload_digest="bad")):
                with self.assertRaises(ValueError):
                    trigger.accept_receipt(self.db, bad)
            self.assertFalse(self.db.execute("SELECT count(*) FROM pv_used").fetchone()[0])
            state = trigger.accept_receipt(self.db, fake)
            self.assertEqual(state["used"], 12)
            self.assertFalse(state["job"])
            self.assertEqual(state["counts"]["samples"], 0)
            with self.assertRaises(ValueError):
                trigger.accept_receipt(self.db, fake)
        later = reviewed(self.db, "华法林")
        self.assertEqual(later["loop"]["counts"]["samples"], 4)
        self.assertFalse(later["loop"]["job"])


class Http(unittest.TestCase):
    def request(self, method, path, payload=None, *, practice=False, site="same-origin"):
        content = compact(payload).encode() if payload else b""
        raw = (f"{method} {path} HTTP/1.0\r\nHost: 127.0.0.1:19434\r\nContent-Type: application/json\r\n"
               f"Sec-Fetch-Site: {site}\r\n"
               f"Content-Length: {len(content)}\r\n\r\n").encode()+content
        body = BytesIO()
        fake = SimpleNamespace(makefile=lambda *a: BytesIO(raw), sendall=body.write)
        Handler(fake, ("127.0.0.1", 1), SimpleNamespace(database=":memory:",server_port=19434,practice=practice))
        return body.getvalue().split(b"\r\n\r\n",1)

    def test_connected_entry_and_mode(self):
        for practice in (True, False):
            head, out = self.request("GET", "/healthz", practice=practice)
            self.assertIn(b"200 OK", head)
            info = json.loads(out)
            self.assertEqual(info["app"], "Pharking Harness")
            self.assertEqual(info["practice"], practice)
            self.assertFalse(info["execution_allowed"])
        with patch("harness.workbench.CONNECTED") as page:
            page.is_file.return_value = True
            page.read_bytes.return_value = b"connected"
            for path in ("/ui", "/ui/"):
                head, out = self.request("GET", path, site="none")
                self.assertIn(b"200 OK", head)
                self.assertIn(b"connect-src 'self'", head)
                self.assertEqual(out, b"connected")
            page.is_file.return_value = False
            self.assertIn(b"404", self.request("GET", "/ui")[0])
        self.assertIn(b"403", self.request("POST", "/api", {"op":"read"}, site="cross-site")[0])
        for op in ("preview", "create"):
            self.assertIn(b"400", self.request("POST", "/api", {"op":op}, practice=True)[0])

    def test_bundled_frontend_is_served_by_workbench(self):
        from harness.workbench import CONNECTED
        head, body = self.request("GET", "/ui", site="none")
        self.assertIn(b"200 OK", head)
        self.assertIn(b"text/html", head)
        self.assertEqual(body, CONNECTED.read_bytes())
        page = body.decode("utf-8")
        for token in ("/healthz", "/api", "线索核对", "反馈与训练", "导出记录",
                      "核定字段", "完整记录", "复验批次并演练交接"):
            self.assertTrue(token in page, f"连接页面缺少 {token}")

    def test_both_launch_modes_open_the_connected_page(self):
        from harness import workbench
        with (patch.object(server, "LocalServer") as make_server,
              patch.object(workbench, "DATABASE"), patch("webbrowser.open") as open_page,
              patch("builtins.print"),
              patch.object(workbench, "connect", side_effect=lambda path: sqlite3.connect(":memory:"))):
            http = make_server.return_value.__enter__.return_value
            http.server_port = 19434
            for practice in (True, False):
                argv = ["workbench", "--open"] + (["--practice", "--port", "0"] if practice else [])
                with patch("sys.argv", argv):
                    workbench.main()
                make_server.assert_called_with(("127.0.0.1", 0 if practice else 19434), Handler)
                self.assertIs(http.practice, practice)
                open_page.assert_called_once_with("http://127.0.0.1:19434/ui")
                open_page.reset_mock()

    def test_connected_actions_to_rehearsal_and_revoke(self):
        from harness.workbench import connect as new_db
        from contextlib import closing
        def connect(_):
            return new_db("file:pv_ui_contract?mode=memory&cache=shared")
        def call(op, doc=None, **args):
            request = dict(op=op, reviewer="复核演练", **args)
            if doc:
                request.update(doc=doc["id"], rev=doc["rev"])
            status, data = self.request("POST", "/api", request, practice=True)
            self.assertIn(b"200 OK", status)
            return json.loads(data)
        with closing(connect(None)) as db, patch("harness.workbench.connect", side_effect=connect):
            install(db)
            seed_practice(db)
            state = call("read")
            self.assertEqual(state["loop"]["counts"]["samples"], 8)
            d = state["doc"]
            row = d["rows"][0]["id"]
            changed = call("edit", d, row=row, kind="event", note="原文中出现新发皮疹")
            self.assertEqual(changed["loop"]["document"]["approved"], 4)
            old = dict(op="edit", doc=d["id"], rev=d["rev"], row=row, kind="event", note="旧版本", reviewer="乙")
            self.assertIn(b"400", self.request("POST", "/api", old, practice=True)[0])
            ready = call("consent", changed["doc"], allow=True)
            job = ready["loop"]["job"]
            self.assertEqual(job["state"], "awaiting_approval")
            trial = call("rehearse", ready["doc"], job_id=job["id"])
            self.assertEqual(trial["loop"]["rehearsal"]["verified"], 12)
            self.assertFalse(trial["loop"]["rehearsal"]["training_started"])
            revoked = call("consent", ready["doc"], allow=False)
            self.assertEqual(revoked["loop"]["history"][0]["state"], "invalidated")
            self.assertIsNone(revoked["loop"]["job"])
            self.assertEqual(revoked["loop"]["document"]["approved"], 4)

    def test_connected_source_and_both_exports(self):
        from harness.workbench import connect as new_db
        from contextlib import closing
        def connect(_):
            return new_db("file:pv_ui_source?mode=memory&cache=shared")
        with closing(connect(None)) as db, patch("harness.workbench.connect", side_effect=connect):
            install(db)
            article = dict(op="create", text="服用布洛芬后未出现头晕。", name="自写", citation="独立样例", extent="摘要")
            _, out = self.request("POST", "/api", article)
            state = json.loads(out)
            self.assertEqual(state["library"][0]["citation"], "独立样例")
            d = state["doc"]
            state = json.loads(self.request("POST", "/api", dict(op="edit", doc=d["id"], rev=d["rev"],
                               row=d["rows"][0]["id"], kind="negated", reviewer="测试员"))[1])
            d = state["doc"]
            verified = f"/verified/{d['id']}/{d['rev']}"
            report = json.loads(self.request("GET", verified+".json")[1])
            self.assertEqual(report["extent"], "摘要")
            self.assertEqual(report["records"][0]["term"]["location"], "粘贴文本")
            self.assertTrue(report["records"][0]["evidence_only"])
            text = self.request("GET", verified+".csv")[1].decode("utf-8-sig")
            row = next(csv.DictReader(StringIO(text)))
            self.assertEqual(row["文献出处"], "独立样例")
            self.assertEqual(row["仅作否定证据"], "True")
            self.assertIn("history", json.loads(self.request("GET", "/export/"+d["id"]+".json")[1]))

    def test_connected_zip_preview_selected_member_and_duplicate_save(self):
        import base64
        import zipfile
        from contextlib import closing
        from harness.workbench import connect as new_db
        def connect(_):
            return new_db("file:pv_ui_import?mode=memory&cache=shared")
        def call(payload):
            head, body = self.request("POST", "/api", payload)
            self.assertIn(b"200 OK", head)
            return json.loads(body)
        buf = BytesIO()
        with zipfile.ZipFile(buf, "w") as bundle:
            bundle.writestr("文献甲.md", "阿司匹林后出现头痛。")
            bundle.writestr("文献乙.txt", "阿莫西林后出现皮疹。")
        preview = dict(op="preview", name="两篇自写材料.zip", data=base64.b64encode(buf.getvalue()).decode())
        with closing(connect(None)) as db, patch("harness.workbench.connect", side_effect=connect):
            install(db)
            listing = call(preview)
            self.assertEqual(listing["files"], [])
            self.assertEqual(len(listing["members"]), 2)
            item = call(dict(preview, member=listing["members"][1]["index"]))["files"][0]
            self.assertEqual(item["name"], "文献乙.txt")
            self.assertEqual(item["blocks"][0]["method"], "native")
            create = dict(op="create", preview_id=item["id"], name="自写材料乙", citation="自写文献", scope="all")
            d = call(create)["doc"]
            self.assertEqual(d["source"]["archive"], preview["name"])
            self.assertEqual(d["segs"][0]["location"], item["blocks"][0]["location"])
            self.assertEqual(d["rows"][0]["term"]["text"], "皮疹")
            self.assertEqual(len(call(create)["library"]), 1)
            d = call(dict(op="edit", doc=d["id"], row=d["rows"][0]["id"], kind="event",
                          rev=d["rev"], reviewer="复核员乙"))["doc"]
            out = json.loads(self.request("GET", f"/verified/{d['id']}/{d['rev']}.json")[1])
            self.assertEqual(out["file"], item["name"])
            self.assertEqual(out["archive"], preview["name"])
            self.assertEqual(out["citation"], "自写文献")

    @unittest.skipUnless(find_spec("defusedxml"), "Office 解析需安装项目的 defusedxml 依赖")
    def test_office_locations_and_embedded_object_refusal(self):
        import base64
        from zipfile import ZipFile
        uri = "http://schemas.openxmlformats.org/"

        def rel(kind, part):
            return (f'<Relationships xmlns="{uri}package/2006/relationships">'
                    f'<Relationship Id="rId1" Type="{uri}officeDocument/2006/relationships/{kind}" '
                    f'Target="{part}"/></Relationships>')

        def preview(ext, embedded=None):
            buf = BytesIO()
            ppt = ext == "pptx"
            part = "ppt/presentation.xml" if ppt else "word/document.xml"
            mime = "presentationml.presentation" if ppt else "wordprocessingml.document"
            with ZipFile(buf, "w") as z:
                z.writestr("[Content_Types].xml", f'<Types xmlns="{uri}package/2006/content-types">'
                           '<Default Extension="xml" ContentType="application/xml"/>'
                           '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                           f'<Override PartName="/{part}" ContentType="application/vnd.openxmlformats-officedocument.'
                           f'{mime}.main+xml"/></Types>')
                z.writestr("_rels/.rels", rel("officeDocument", part))
                if ppt:
                    z.writestr(part, f'<p:presentation xmlns:p="{uri}presentationml/2006/main" '
                               f'xmlns:r="{uri}officeDocument/2006/relationships">'
                               '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst></p:presentation>')
                    z.writestr("ppt/_rels/presentation.xml.rels", rel("slide", "slides/slide1.xml"))
                    z.writestr("ppt/slides/slide1.xml", f'<p:sld xmlns:p="{uri}presentationml/2006/main" '
                               f'xmlns:a="{uri}drawingml/2006/main"><p:cSld><p:spTree><p:sp><p:txBody>'
                               '<a:p><a:r><a:t>阿司匹林后出现头痛。</a:t></a:r></a:p>'
                               '</p:txBody></p:sp></p:spTree></p:cSld></p:sld>')
                    if embedded is not None:
                        z.writestr("ppt/embeddings/" + embedded, b"example" if embedded else b"")
                else:
                    z.writestr(part, f'<w:document xmlns:w="{uri}wordprocessingml/2006/main"><w:body>'
                               '<w:p><w:r><w:t>布洛芬后出现皮疹。</w:t></w:r></w:p></w:body></w:document>')
            status, data = self.request("POST", "/api", dict(op="preview", name=f"自写.{ext}",
                                        data=base64.b64encode(buf.getvalue()).decode()))
            self.assertIn(b"200 OK", status)
            return json.loads(data)["files"][0]

        for ext, loc, text in (("docx", "第 1 段", "布洛芬后出现皮疹。"), ("pptx", "幻灯片 1", "阿司匹林后出现头痛。")):
            item = preview(ext)
            self.assertIsNone(item["error"])
            self.assertEqual(item["blocks"][0]["location"], loc)
            self.assertEqual(item["blocks"][0]["text"], text)
        blocked = preview("pptx", "example.bin")
        self.assertIsNone(blocked["id"])
        self.assertIn("嵌入对象", blocked["error"])
        empty = preview("pptx", "")
        if empty["error"]:  # Newer parsers may allow empty directories.
            self.assertIsNone(empty["id"])
            self.assertIn("重选文字版 PDF", empty["error"])
        else:
            self.assertEqual(empty["blocks"][0]["location"], "幻灯片 1")

    def test_http_without_listening(self):
        def connect(_):
            return sqlite3.connect("file:pv_http_drill?mode=memory&cache=shared", uri=True)

        with connect(None) as db:
            install(db)
            with patch("harness.workbench.connect", side_effect=connect):
                self.assertIn(b"/loop.js", self.request("GET","/")[1])
                self.assertIn(b"rehearse", self.request("GET","/loop.js")[1])
                _, out = self.request("POST", "/api", dict(op="create", text="布洛芬后出现头晕。"))
                d = json.loads(out)["doc"]
                _, out = self.request("POST", "/api", dict(op="edit", doc=d["id"], rev=0, row=d["rows"][0]["id"],
                                                             kind="event", reviewer="测试员"))
                self.assertEqual(json.loads(out)["loop"]["document"]["approved"], 1)
                hdr, out = self.request("GET",f"/verified/{d['id']}/1.json")
                self.assertIn(b"200 OK", hdr)
                self.assertEqual(len(json.loads(out)["records"]), 1)
                self.assertIn(b"404", self.request("GET", "/feedback/not-a-batch")[0])
                self.assertIn(b"400", self.request("POST","/api", dict(op="train"))[0])
        db.close()
