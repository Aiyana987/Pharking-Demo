"""CLI defaults to the built-in example. No filename, credentials or URL options."""
import argparse
import sys
from .adapters import message_request
from .sources import prepare
from .contract import compact, parse
from .example import DOC, fixtures
from .pipeline import run, revise


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--transport", choices=["local", "stdio"], default="local")
    p.add_argument("--role", choices=["cpu", "sft", "flagship"], default="cpu")
    p.add_argument("--stdin", action="store_true", help="read one JSON object with doc, target and optional replies")
    p.add_argument("--full", action="store_true", help="write full review JSON to stdout")
    p.add_argument("--requests", action="store_true", help="print offline model messages only")
    args = p.parse_args()
    if args.requests and (args.role == "cpu" or args.full):
        p.error("--requests 仅用于模型接口，不能与 --full 同用")
    try:
        if args.stdin:
            data = parse(sys.stdin.buffer.read().decode("utf-8-sig"))
            if type(data) is not dict or set(data) - {"doc", "target", "replies"}:
                raise ValueError("wrapper")
        else:
            data = dict(doc=DOC, replies={} if args.role == "cpu" else fixtures(args.role))
        if args.requests:
            plan = prepare(data["doc"], data.get("target"))
            requests = [message_request(r["input"], args.role) for r in plan["requests"].values()]
            sys.stdout.buffer.write((compact(requests) + "\n").encode("utf-8"))
            return 0 if requests else 1
        report = run(**data, role=args.role, transport=args.transport)
        if not args.stdin:
            report = revise(report, 1, event=1, reviewer="示例复核员", decision="pending",
                            note="皮疹出现两次，请核对原句与随访是否重复。", feedback=True)
            report["example_only"] = True
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, IndexError):
        p.error("输入不符合接口要求，请核对来源、分段、目标药或回复。")
    plan = report["plan"]
    if args.full:
        sys.stdout.buffer.write((compact(report) + "\n").encode("utf-8"))
    else:
        mode = "本机规则" if args.role == "cpu" else ("本地回复" if args.stdin else "手写模拟回复")
        print(f"{args.role} · {mode} · {args.transport} · 仅人工复核")
        print(f"{len(plan['windows'])} 个片段，{len(plan['requests'])} 次独立抽取，未读块 {plan['unread']}")
        for row in report["rows"]:
            lanes = [e["queue"] for e in row.get("draft", {}).get("evidence", [])]
            print(row["window"], row["queue"], row.get("reason") or ", ".join(lanes))
        print(f"修订 {len(report['revisions'])} 条，反馈候选 {len(report['feedback_candidates'])} 条")
    return 1 if any(row["queue"] == "blocked" for row in report["rows"]) or not report["rows"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
