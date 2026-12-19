"""Run an isolated, loopback-only edition of R4 with verified outputs and dry-run jobs."""
import argparse
from contextlib import closing
from pathlib import Path
import re
import sqlite3
from urllib.parse import urlsplit

import server
from .contract import compact, parse
from .loop import official, official_csv
from .review_store import install, operate

HERE = Path(__file__).resolve().parent
DATABASE = HERE / "runtime" / "pv.sqlite3"
CONNECTED = HERE / "Pharking-Connected.html"


def connect(path):
    return sqlite3.connect(path, timeout=12, uri=isinstance(path, str) and path.startswith("file:"))


def seed_practice(db):
    """Synthetic, temporary sandbox. One final correction and a local opt-in cross the gate."""
    from .drill import act, reviewed, sample
    reviewed(db, "阿莫西林")
    reviewed(db, "布洛芬", correct=False)
    doc = operate(db, dict(op="create", name="演练 ③ · 复核最后一条线索", text=sample("阿司匹林")))["doc"]
    for row in doc["rows"][1:]:
        doc = act(db, doc, "edit", row=row["id"], kind=row["kind"])["doc"]


def export(db, path, *, practice=False):
    match = re.fullmatch(r"/verified/([a-f0-9]{20,32})/(\d+)\.(csv|json)", path)
    if match:
        doc_id, revision, fmt = match.groups()
        doc = server.get(db, doc_id)
        if practice:
            doc["demo"] = True
        if revision != str(doc["rev"]):
            raise ValueError("文献已变更，刷新后再导出")
        data = official(doc)
        if not data["records"]:
            raise ValueError("暂无可导出的核定条目")
        body = official_csv(data) if fmt == "csv" else compact(data).encode()
        prefix = "demo" if doc["demo"] else "verified"
        name = f"{prefix}-{doc_id}-r{revision}.{fmt}"
    else:
        match = re.fullmatch(r"/export/([a-f0-9]{20,32})\.(csv|json)", path)
        if not match:
            raise ValueError("无此导出")
        doc_id, fmt = match.groups()
        doc = server.get(db, doc_id)
        if practice:
            doc["demo"] = True
        body = (server.table(doc) if fmt == "csv" else
                compact(dict(document=doc, history=server.history(db, doc_id))).encode())
        name = ("demo-" if doc["demo"] else "") + f"audit-{doc_id}.{fmt}"
    return body, ("text/csv; charset=utf-8" if fmt == "csv" else "application/json"), name


def preview(request):
    result = server.previews.preview(request)
    for item in result["files"]:
        if (item.get("name", "").lower().endswith(".pptx")
                and item.get("error") == "不读取宏、外链或嵌入对象"):
            # The frozen parser also rejects empty ppt/embeddings/ directories.
            # Preserve the refusal and never rewrite a supplied archive.
            item["error"] += "。部分演示文稿仅含空的嵌入目录也会被拒绝。请核对原件，可重选文字版 PDF。"
    return result


class Handler(server.Handler):
    def do_GET(self):
        path = urlsplit(self.path).path
        if not self.allow(landing=path in ("/", "/graph", "/ui", "/ui/")):
            return self.reply({}, status=403)
        if path in ("/ui", "/ui/"):
            if not CONNECTED.is_file():
                return self.reply(dict(error="未安装新版页面，可使用根地址的兼容工作台"), status=404)
            return self.reply(CONNECTED.read_bytes(), "text/html; charset=utf-8")
        if path == "/":
            page = (server.HOME / "web" / "index.html").read_text("utf-8")
            if getattr(self.server, "practice", False):
                page = page.replace("<body>", '<body data-practice="yes">')
            page = page.replace("</body>", '<script src="/loop.js"></script></body>')
            return self.reply(page.encode(), "text/html; charset=utf-8")
        if path == "/loop.js":
            return self.reply((HERE / "loop.js").read_bytes(), "text/javascript; charset=utf-8")
        if path in server.ASSETS:
            return super().do_GET()
        if path == "/healthz":
            return self.reply(dict(app="Pharking Harness", mode="dry_run", execution_allowed=False,
                                   practice=getattr(self.server, "practice", False)))
        if path.startswith(("/verified/", "/export/")):
            try:
                with closing(connect(self.server.database)) as db:
                    db.execute("BEGIN")
                    body, content_type, name = export(db, path, practice=getattr(self.server, "practice", False))
                return self.reply(body, content_type, file=name)
            except ValueError as exc:
                return self.reply(dict(error=str(exc)), status=409)
            except sqlite3.Error:
                return self.reply(dict(error="本地复核库不可用"), status=503)
        return self.reply({}, status=404)

    def do_POST(self):
        if not self.allow() or self.path != "/api" or self.headers.get_content_type() != "application/json":
            return self.reply({}, status=403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 0 < size <= 12*1024**2:
                raise ValueError("请拆分输入")
            request = parse(self.rfile.read(size).decode("utf-8"))
            if type(request) is not dict:
                raise ValueError("请求应为对象")
            if getattr(self.server, "practice", False) and request.get("op") in ("create","preview"):
                raise ValueError("演练使用独立的自写材料，请在常规入口导入文献")
            if request.get("op") == "preview":
                return self.reply(preview(request))
            with closing(connect(self.server.database)) as db:
                result = operate(db, request)
            return self.reply(result)
        except (UnicodeError, TypeError, KeyError, AttributeError, IndexError, RecursionError):
            return self.reply(dict(error="参数或编码错误"), status=400)
        except ValueError as exc:
            return self.reply(dict(error=str(exc)), status=400)
        except Exception:
            return self.reply(dict(error="操作未完成，请刷新核对当前版本"), status=500)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=19434)
    parser.add_argument("--practice", action="store_true", help="isolated, in-memory synthetic review exercise")
    parser.add_argument("--open", action="store_true", help="open the local review page in your default browser")
    args = parser.parse_args()
    with server.LocalServer(("127.0.0.1", args.port), Handler) as http:
        http.practice = args.practice
        if not args.practice:
            DATABASE.parent.mkdir(exist_ok=True)
        http.database = "file:pv_practice?mode=memory&cache=shared" if args.practice else DATABASE
        with closing(connect(http.database)) as db:
            install(db)
            if args.practice:
                seed_practice(db)
            operate(db, dict(op="read"))
            address = f"http://127.0.0.1:{http.server_port}/" + ("ui" if CONNECTED.is_file() else "")
            print(f"Pharking · 本机复核  {address}  · 实训关闭", flush=True)
            if args.open:
                import webbrowser
                webbrowser.open(address)
            try:
                http.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
