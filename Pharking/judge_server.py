"""Optional loopback preview. One in-memory static page, no filesystem browser or inference endpoints."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PAGE = (Path(__file__).resolve().parent/"web"/"judge.html").read_bytes()


class Preview(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass

    def show(self,body):
        if self.path not in ("/", "/index.html"):
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type","text/html; charset=utf-8")
        self.send_header("Content-Length",str(len(PAGE)))
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        if body:
            self.wfile.write(PAGE)

    def do_GET(self):
        self.show(True)

    def do_HEAD(self):
        self.show(False)


if __name__=="__main__":
    with ThreadingHTTPServer(("127.0.0.1",19437),Preview) as http:
        print("Pharking · http://127.0.0.1:19437/",flush=True)
        try:
            http.serve_forever()
        except KeyboardInterrupt:
            pass
