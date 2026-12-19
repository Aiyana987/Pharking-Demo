"""End-to-end, ephemeral example using actual R4 review actions. No worker, files or network."""
from contextlib import closing
import sqlite3

from .review_store import install, operate
from .loop import official


def act(db, doc, op, **fields):
    return operate(db, dict(doc=doc["id"], rev=doc["rev"], reviewer="演练复核员", op=op, **fields))


def sample(drug, correct=True):
    phrase = "新发" if correct else "出现"
    return (f"服用{drug}后{phrase}皮疹。服用{drug}后出现恶心。"
            f"服用{drug}后未出现头痛。服用{drug}后出现头晕。")


def reviewed(db, drug, correct=True, consent=True):
    doc = operate(db, dict(op="create", text=sample(drug, correct)))["doc"]
    for row in doc["rows"]:
        fix = row["kind"] == "unclear"
        step = act(db, doc, "edit", row=row["id"], kind="event" if fix else row["kind"],
                   note="原文明确写有新发皮疹，核为事件线索" if fix else "")
        doc = step["doc"]
    return act(db, doc, "consent", allow=True) if consent else step


def main():
    with closing(sqlite3.connect(":memory:")) as db:
        install(db)
        print("自写材料 · 内存复核库 · 无实训入口")
        for i, drug in enumerate(["阿莫西林", "布洛芬", "阿司匹林"], 1):
            response = reviewed(db, drug, correct=i <= 2)
            doc, loop = response["doc"], response["loop"]
            counts = loop["counts"]
            print(f"第 {i} 篇核定 {len(official(doc)['records'])} 条，累计 {counts['samples']} 个样本，"
                  f"{counts['sources']} 个来源，{counts['fixes']} 个纠错，{counts['fix_sources']} 个纠错来源，"
                  + ("已触发" if loop["job"] else "积累中"))
        job = loop["job"]["id"]
        trial = act(db, doc, "rehearse", job_id=job)["loop"]["rehearsal"]
        print(f"已复验 {trial['verified']} 条，实际训练启动 = {trial['training_started']}")
        same = act(db, doc, "read")["loop"]
        print("重复刷新，任务数 =", len(same["history"]))
        withdrawn = act(db, doc, "consent", allow=False)
        print("撤销一篇授权，原任务状态 =", withdrawn["loop"]["history"][0]["state"])
        again = act(db, withdrawn["doc"], "consent", allow=True)
        print("重新授权后按新版本冻结 =", again["loop"]["job"]["id"] != job)


if __name__ == "__main__":
    main()
