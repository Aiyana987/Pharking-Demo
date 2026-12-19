"""No external connections: exercise the actual two loopback HTTP boundaries."""
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import model_api as m
import server

TEXT = "After receiving Product R the patient reported shimmering vision and denied cramps."
EVENT = dict(drug=["Product R"], indication=[], effect=["shimmering vision"], status="reported")


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), request))
        self.send_response(self.server.code)
        self.send_header("Location", "/other")
        self.end_headers()
        reply = {"choices": [{"message": {"content": self.server.answer}, "finish_reason": "stop"}],
                 "usage": {"total_tokens": 27}}
        self.wfile.write(json.dumps(reply).encode())


class Compatible(unittest.TestCase):
    def service(self, instance):
        worker = threading.Thread(target=instance.serve_forever, args=(.02,), daemon=True)
        worker.start()
        self.addCleanup(instance.server_close)
        self.addCleanup(instance.shutdown)
        return "127.0.0.1:"+str(instance.server_port)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        old = server.DB
        self.addCleanup(setattr, server, "DB", old)
        server.DB = Path(temp.name)/"preview.sqlite"
        server.setup()
        self.provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
        self.provider.code, self.provider.calls = 200, []
        self.provider.answer = json.dumps(dict(events=[EVENT]))
        self.address = "http://"+self.service(self.provider)+"/v1"
        self.host = self.service(server.LocalServer(("127.0.0.1", 0), server.Handler))
        doc = server.create(dict(text=TEXT+"\nPrivate second sentence.", name="Private title"))
        doc["rows"] = []
        with server.conn(True) as db:
            server.insert(db, doc)
        self.doc = doc
        self.config = dict(url=self.address, model="demo/model", key="test-only-placeholder",
                           action="extract", consent=True, doc=doc["id"], rev=0,
                           first=1, last=1, text=TEXT, target="*")

    def send(self, p, origin=None):
        client = HTTPConnection(self.host, timeout=5)
        try:
            client.request("PATCH", "/model", json.dumps(p), {"Content-Type": "application/json",
                                                             "Origin": origin or "http://"+self.host})
            res = client.getresponse()
            return res.status, json.loads(res.read())
        finally:
            client.close()

    def test_chat_wire_privacy_and_pending_only(self):
        self.provider.answer = '```json\n'+self.provider.answer+'\n```'
        code, out = self.send(self.config)
        self.assertEqual((code, out.get("count"), out.get("tokens")), (200, 1, 27))
        path, auth, payload = self.provider.calls[0]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(auth, "Bearer "+self.config["key"])
        self.assertEqual(set(payload), {"model", "messages", "stream"})
        self.assertFalse(payload["stream"])
        self.assertEqual(json.loads(payload["messages"][1]["content"]), dict(text=TEXT, target="*"))
        self.assertNotIn("Private", str(payload))
        self.assertNotIn(self.config["key"], str(out))
        with server.conn() as db:
            self.assertEqual(server.get(db, self.doc["id"])["rows"], [])
        save = dict(action="save", ticket=out["ticket"], doc=self.doc["id"], consent=True)
        self.assertEqual(self.send(save)[0], 200)
        self.assertEqual(self.send(save)[0], 400)
        self.assertEqual(len(self.provider.calls), 1)
        with server.conn() as db:
            stored = server.get(db, self.doc["id"])
            self.assertNotIn(self.config["key"], str(stored)+str(server.history(db, stored["id"])))
            self.assertEqual(stored["rows"][0]["status"], "pending")
            self.assertEqual(stored["rows"][0]["term"]["text"], "shimmering vision")
            self.assertFalse(stored["consent"])
            self.assertEqual(stored["rev"], 1)
        self.assertEqual(self.send(dict(self.config, rev=1))[1]["count"], 0)

    def test_only_synthetic_connection_test_and_no_key_for_local(self):
        self.provider.answer = '{"events":[]}'
        code, _ = self.send(dict(self.config, action="test", key="", url=self.address+"/chat/completions/"))
        self.assertEqual(code, 200)
        path, auth, payload = self.provider.calls[0]
        self.assertIsNone(auth)
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(json.loads(payload["messages"][1]["content"]), m.SAMPLE)

    def test_consent_origin_text_and_url_guards(self):
        self.assertEqual(self.send(self.config, origin="https://other.invalid")[0], 403)
        for change in (dict(consent=False), dict(text="changed"), dict(rev=1), dict(target="unknown"),
                       dict(last=22), dict(url="http://other.invalid"), dict(url="https://foo:bar@other.invalid"),
                       dict(url="https://test.invalid/v1?key=a"), dict(url="file:///tmp/file"),
                       dict(url="https://test.invalid/v1#x"), dict(key="invalid\nname")):
            self.assertEqual(self.send(dict(self.config, **change))[0], 400)
        self.assertEqual(self.provider.calls, [])
        self.assertEqual(m.endpoint("https://service.invalid")[3], "/v1/chat/completions")
        self.assertEqual(m.endpoint("https://service.invalid/custom/v1/")[3], "/custom/v1/chat/completions")

    def test_stale_receipt(self):
        _, out = self.send(self.config)
        with server.conn(True) as db:
            server.save(db, self.doc, {"rev": 0}, "another tab", None, None)
        self.assertEqual(self.send(dict(action="save", ticket=out["ticket"], doc=self.doc["id"], consent=True))[0], 400)
        self.assertEqual(len(self.provider.calls), 1)

    def test_wrong_quote_duplicate_json_and_incomplete_answer(self):
        for reply in ('not-json', '{"events":[],"events":[]}', '{"events":',
                      json.dumps(dict(events=[dict(EVENT, effect=["invented"])]))):
            self.provider.answer = reply
            code, data = self.send(self.config)
            self.assertEqual(code, 400)
            self.assertNotIn("ticket", data)

    def test_no_redirect_retry_or_error_echo(self):
        self.provider.answer = self.config["key"]
        for code in (302, 401, 429, 500):
            self.provider.code = code
            status, out = self.send(self.config)
            self.assertEqual(status, 400)
            self.assertIn(str(code), out["error"])
            self.assertNotIn(self.config["key"], str(out))
        self.assertEqual(len(self.provider.calls), 4)
        with patch.object(m.HTTPConnection, "request", side_effect=TimeoutError) as call:
            with self.assertRaisesRegex(m.ModelError, "超时"):
                m.complete(self.config, m.SAMPLE)
            call.assert_called_once()

    def test_negation_ambiguous_and_conflicting(self):
        neg = dict(EVENT, effect=["cramps"], status="negated")
        _, rows = m.proposals(self.doc, self.doc["segs"], [neg], "test")
        self.assertEqual(rows[0]["kind"], "negated")
        _, rows = m.proposals(self.doc, self.doc["segs"], [dict(neg, status="reported")], "test")
        self.assertEqual(rows[0]["kind"], "unclear")
        for events in ([EVENT, dict(EVENT, status="negated")], [dict(EVENT, drug=["a","b"])]):
            _, rows = m.proposals(self.doc, self.doc["segs"], events, "test")
            self.assertEqual(rows, [])


if __name__ == "__main__":
    unittest.main()
