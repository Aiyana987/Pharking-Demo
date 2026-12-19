"""Optional, single-request Chat Completions adapter for the local Pharking app."""
from http.client import HTTPConnection, HTTPSConnection, HTTPException
import re
import secrets
import threading
import time
from urllib.parse import urlsplit

import engine
from harness.adapters import message_request
from harness.contract import compact, parse, string, verify_events, MAX_TEXT

SAMPLE = {"target": "*", "text": "The patient received Tablet A for vertigo and subsequently reported flushing."}
MAX_BYTES = 256 * 1024
SLOTS = threading.BoundedSemaphore(3)


class ModelError(ValueError):
    """Only fixed, user-safe messages. Never include network traces or upstream responses."""


def endpoint(address):
    if (not string(address, 500) or not address.isascii() or re.search(r"[\s\\?#@%\x00-\x1f\x7f]", address)):
        raise ModelError("请填写不含密钥、查询参数或片段的服务地址。")
    try:
        url = urlsplit(address)
        host, port = url.hostname, url.port
    except ValueError:
        raise ModelError("地址或端口无效。") from None
    local = host in ("127.0.0.1", "::1", "localhost")
    if (not host or port == 0 or url.netloc.endswith(":")
            or not re.fullmatch(r"[a-z0-9._-]+|::1", host)
            or not re.fullmatch(r"[/a-zA-Z0-9._~-]*", url.path) or ".." in url.path.split("/")):
        raise ModelError("服务地址无效，请核对主机和路径。")
    if url.scheme != "https" and not (local and url.scheme == "http"):
        raise ModelError("远程接口仅接受 HTTPS。本机可使用 http://127.0.0.1:端口/v1。")
    path = url.path.rstrip("/") or "/v1"
    if not path.endswith("/chat/completions"):
        path += "/chat/completions"
    return url.scheme, host, port, path, local


def complete(cfg, q):
    scheme, host, port, path, local = endpoint(cfg.get("url"))
    model, key = cfg.get("model"), cfg.get("key", "")
    if not string(model, 160) or not re.fullmatch(r"[^\s\x00-\x1f\x7f]+", model):
        raise ModelError("请填写服务商提供的模型 ID。")
    if (not isinstance(key, str) or not re.fullmatch(r"[!-~]{0,1024}", key)
            or (not local and not key) or (key and (key in model or key in cfg["url"]))):
        raise ModelError("请在独立的密钥栏填写 API Key，勿添加 Bearer 前缀。")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = message_request(q, "flagship")
    body = compact(dict(model=model, messages=request["messages"], stream=False)).encode("utf8")
    # Explicit destination only. No redirects, environment credentials or automatic retries.
    client = (HTTPSConnection if scheme == "https" else HTTPConnection)(host, port, timeout=65)
    if not SLOTS.acquire(blocking=False):
        raise ModelError("已有多个请求进行中，请稍后操作。")
    try:
        client.request("POST", path, body=body, headers=headers)
        res = client.getresponse()
        if not 200 <= res.status < 300:
            hint = {400: "请检查模型名、路径和 Chat Completions 支持。",
                    401: "请检查密钥。", 402: "请检查服务商余额。", 403: "请检查模型权限。",
                    404: "请检查服务地址和模型名。", 429: "请检查调用频率或额度。"}.get(res.status)
            if 300 <= res.status < 400:
                hint = "未跟随重定向，请直接填写最终地址。"
            raise ModelError(f"服务返回 HTTP {res.status}。{hint or '请查看服务商状态。'}")
        raw = res.read(MAX_BYTES+1)
    except TimeoutError:
        raise ModelError("等待模型超时，可能已计费。请先核对服务商记录，系统不会自动重试。") from None
    except (HTTPException, OSError, UnicodeError):
        raise ModelError("连接失败或响应中断，请核对地址、网络和证书。未自动重试。") from None
    finally:
        client.close()
        SLOTS.release()
    if len(raw) > MAX_BYTES:
        raise ModelError("响应过长，请缩短片段。")
    try:
        reply = parse(raw.decode("utf8"))
        choice = reply["choices"][0]
        content = choice["message"]["content"].strip()
        if not isinstance(content, str) or choice.get("finish_reason") not in (None, "stop"):
            raise ValueError()
        fenced = re.fullmatch(r"\x60{3}(?:json)?\s*(.*?)\s*\x60{3}", content, re.S | re.I)
        if fenced:
            content = fenced[1]
        events = verify_events(**q, output=content, role="flagship")["events"]
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError):
        raise ModelError("已连接，但返回的事件结构、目标药物或原文引词未通过核对。没有写入记录。") from None
    usage = reply.get("usage")
    tokens = usage.get("total_tokens") if type(usage) is dict else None
    return events, tokens if type(tokens) == int and tokens >= 0 else None


def selection(doc, p):
    start, end = p.get("first"), p.get("last")
    if type(p.get("rev")) != int or doc["rev"] != p["rev"]:
        raise ModelError("当前文献已更新，请刷新后重选原文。")
    if type(start) != int or type(end) != int or not 1 <= start <= end <= len(doc["segs"]) or end-start >= 20:
        raise ModelError("请选取连续的 1 至 20 句。")
    parts = doc["segs"][start-1:end]
    text = "\n".join(s["text"] for s in parts)
    if len(text) > MAX_TEXT or text != p.get("text") or p.get("target") != (doc["target"] or "*"):
        raise ModelError("预览和文献不一致或超过 1,200 个字符，请重新选择。")
    return parts, dict(text=text, target=p["target"])


def anchor(parts, term):
    matches = []
    for s in parts:
        i = s["text"].find(term)
        if i >= 0:
            if matches or s["text"].find(term, i+1) != -1:
                return None
            matches.append(engine.span(s, i, i+len(term)))
    return matches[0] if matches else None


def proposals(doc, parts, events, model):
    """Never produce a cross product of drugs and effects or overwrite a human decision."""
    rows, report, indexed = [], [], {}
    known = {(r["drug"]["sid"], r["drug"]["a"], r["drug"]["b"],
              r["term"]["sid"], r["term"]["a"], r["term"]["b"]): r["kind"] for r in doc["rows"]}
    for event in events:
        status = event["status"]
        for field in ("indication", "effect"):
            for term in event[field]:
                entry = dict(drug="、".join(event["drug"]) or "未定位药物", term=term, status=status,
                             field=field, note="")
                report.append(entry)
                if (doc["scope"] == "safety" and field != "effect") or (doc["scope"] == "indication" and field != "indication"):
                    entry["note"] = "超出文献提取范围"
                    continue
                dr = anchor(parts, event["drug"][0]) if len(event["drug"]) == 1 else None
                tr = anchor(parts, term)
                if not dr or not tr or (dr["sid"] == tr["sid"] and max(dr["a"], tr["a"]) < min(dr["b"], tr["b"])):
                    entry["note"] = "药物或字段无法唯一定位，需手工核对"
                    continue
                pair = (dr["sid"], dr["a"], dr["b"], tr["sid"], tr["a"], tr["b"])
                kind = "indication" if field == "indication" else "event"
                if status == "negated" and field == "effect":
                    kind = "negated"
                elif status != "reported":
                    kind = "unclear"
                if pair in known:
                    entry["note"] = "已有相同条目" if known[pair] == kind else "与已有分类不同，保留原记录"
                    continue
                if pair in indexed:
                    indexed[pair]["note"] = entry["note"] = "同一位置多次抽取，需手工核对"
                    continue
                indexed[pair] = entry
                original = doc["segs"][tr["sid"]-1]["text"]
                rule, _ = engine.classify(original, tr["a"], tr["b"], "")
                neg = rule == "negated" or status in ("negated", "both")
                if kind == "event" and rule in ("negated", "unclear"):
                    kind = "unclear"
                entry["kind"] = kind
                reason = f"API · {model} · {status}"
                rows.append((entry, dict(id=secrets.token_hex(10), drug=dr, term=tr, kind=kind, original=kind,
                                         status="pending", reason=reason, manual=False, model_status=status,
                                         negation_conflict=neg, caution="模型建议，须核对语境、归属及否定",
                                         source_model=model, source_type="chat_completions")))
        if not (event["indication"] or event["effect"]):
            report.append(dict(drug="、".join(event["drug"]), term="", field="", status=status, note="缺少字段"))
    return report, [row for entry, row in rows if not entry["note"]]


class Drafts:
    """Short-lived local preview receipts. No API key or remote raw response is retained."""
    def __init__(self):
        self.lock = threading.Lock()
        self.items = {}

    def issue(self, doc, rows):
        with self.lock:
            self.items = {k: v for k, v in self.items.items() if v[0] > time.monotonic()}
            if len(self.items) >= 32:
                self.items.pop(next(iter(self.items)))
            ticket = secrets.token_urlsafe(24)
            self.items[ticket] = (time.monotonic()+600, doc["id"], doc["rev"], doc["source_hash"], rows)
            return ticket

    def take(self, doc, ticket):
        with self.lock:
            item = self.items.get(ticket) if isinstance(ticket, str) else None
            if (not item or item[0] < time.monotonic() or
                    item[1:4] != (doc["id"], doc["rev"], doc["source_hash"])):
                raise ModelError("预览已失效或文献已更新，请刷新核对。")
            del self.items[ticket]
            return item[4]
