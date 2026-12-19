"""Pure, bounded verification tool and standalone MCP stdio server (stdlib only)."""
import json
import sys

VERSION = "2025-11-25"
FIELDS = ("drug", "indication", "effect")
STATES = ["reported", "negated", "speculated", "both"]
ROLES = ["cpu", "sft", "flagship"]
MAX_TEXT = 1200
MAX_OUTPUT = 32768
MAX_LINE = 262144


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate_key")
    return result


def reject_constant(_):
    raise ValueError("invalid_number")


def parse(raw):
    return json.loads(raw, object_pairs_hook=unique, parse_constant=reject_constant)


def string(value, limit):
    return type(value) is str and 0 < len(value) <= limit and bool(value.strip())


def check_input(q):
    if (type(q) is not dict or set(q) != {"target", "text"}
            or not string(q["text"], MAX_TEXT) or not string(q["target"], 150)):
        raise ValueError("invalid_input")
    compact(q).encode("utf-8")


def verify_events(**args):
    if set(args) != {"target", "text", "output", "role"}:
        raise ValueError("arguments")
    text, target, role = args["text"], args["target"], args["role"]
    check_input(dict(target=target, text=text))
    if role not in ROLES or not string(args["output"], MAX_OUTPUT):
        raise ValueError("arguments")
    try:
        obj = parse(args["output"])
    except (json.JSONDecodeError, RecursionError) as exc:
        raise ValueError("invalid_json") from exc
    if (type(obj) is not dict or set(obj) != {"events"}
            or type(obj["events"]) is not list or len(obj["events"]) > 48):
        raise ValueError("format")
    hits = 0
    for event in obj["events"]:
        if type(event) is not dict or set(event) != {*FIELDS, "status"}:
            raise ValueError("format")
        if event["status"] not in STATES + (["unresolved"] if role == "cpu" else []):
            raise ValueError("status")
        if not any(event[k] for k in FIELDS):
            raise ValueError("empty_event")
        for k in FIELDS:
            terms = event[k]
            if type(terms) is not list or len(terms) > 16:
                raise ValueError("terms")
            for term in terms:
                if not string(term, MAX_TEXT) or term not in text:
                    raise ValueError("unquoted")
                hits += sum(text.startswith(term, i) for i in range(len(text)))
                if hits > 512:
                    raise ValueError("too_many_anchors")
        if target != "*" and target not in event["drug"]:
            raise ValueError("target")
    return obj


def schema(properties):
    return dict(type="object", properties=properties, required=list(properties),
                additionalProperties=False)


def bounded(n):
    return dict(type="string", minLength=1, maxLength=n)


event_fields = {k: dict(type="array", maxItems=16, items=bounded(MAX_TEXT)) for k in FIELDS}
event_fields["status"] = dict(type="string", enum=STATES + ["unresolved"])
TOOL = dict(name="verify_events", description="Verify quoted terms, target and event shape in memory.",
            inputSchema=schema(dict(target=bounded(150), text=bounded(MAX_TEXT),
                                    role=dict(type="string", enum=ROLES), output=bounded(MAX_OUTPUT))),
            outputSchema=schema(dict(events=dict(type="array", items=schema(event_fields), maxItems=48))),
            annotations=dict(readOnlyHint=True, destructiveHint=False, openWorldHint=False))


class Session:
    def __init__(self):
        self.phase = "new"
        self.calls = 0

    def handle(self, msg):
        rid = msg.get("id") if isinstance(msg, dict) else None
        if type(rid) not in (str, int):
            rid = None

        def error(code, message):
            return dict(jsonrpc="2.0", id=rid, error=dict(code=code, message=message))

        if (type(msg) is not dict or msg.get("jsonrpc") != "2.0"
                or type(msg.get("method")) is not str or ("id" in msg and rid is None)):
            return error(-32600, "Invalid request")
        method, p = msg["method"], msg.get("params", {})
        if rid is None:
            if method == "notifications/initialized" and self.phase == "waiting" and type(p) is dict:
                self.phase = "ready"
            return None
        if type(p) is not dict:
            return error(-32602, "Invalid params")
        if method == "ping":
            result = {}
        elif method == "initialize" and self.phase == "new":
            info = p.get("clientInfo")
            if (not string(p.get("protocolVersion"), 64) or type(p.get("capabilities")) is not dict
                    or type(info) is not dict or not all(string(info.get(k), 128) for k in ("name", "version"))):
                return error(-32602, "Invalid initialize")
            self.phase = "waiting"
            result = dict(protocolVersion=VERSION, capabilities=dict(tools=dict(listChanged=False)),
                          serverInfo=dict(name="pharking-verify", version="1.0"))
        elif self.phase != "ready":
            return error(-32002, "Not initialized")
        elif method == "tools/list":
            result = dict(tools=[TOOL])
        elif method == "tools/call":
            if (set(p) - {"name", "arguments", "_meta"} or p.get("name") != TOOL["name"]
                    or type(p.get("arguments")) is not dict):
                return error(-32602, "Invalid tool or parameters")
            self.calls += 1
            if self.calls > 64:
                return error(-32000, "Session limit")
            try:
                obj = verify_events(**p["arguments"])
                result = dict(content=[dict(type="text", text=compact(obj))],
                              structuredContent=obj, isError=False)
            except (ValueError, TypeError, RecursionError):
                result = dict(content=[dict(type="text", text="Invalid extraction or arguments")], isError=True)
        else:
            return error(-32601, "Method not found")
        return dict(jsonrpc="2.0", id=rid, result=result)


def serve():
    session = Session()
    while line := sys.stdin.buffer.readline(MAX_LINE + 1):
        if len(line) > MAX_LINE:
            break
        try:
            msg = parse(line.decode("utf-8"))
            compact(msg).encode("utf-8")
            reply = session.handle(msg)
        except (ValueError, RecursionError):
            reply = dict(jsonrpc="2.0", id=None, error=dict(code=-32700, message="Parse error"))
        if reply is not None:
            sys.stdout.buffer.write((compact(reply) + "\n").encode("utf-8"))
            sys.stdout.buffer.flush()


if __name__ == "__main__":
    serve()
