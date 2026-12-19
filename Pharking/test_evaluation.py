"""Invented fixtures only. No cloud account or data download is required."""
import json
import unittest
from pathlib import Path
from paired_eval import compare, parse
from pytrio_budget import MODEL, DECODE, digest, estimate
from audit_scenarios import probe
import engine


class Paired(unittest.TestCase):
    def setUp(self):
        self.inputs, self.gold = [], []
        for number in range(2):
            r = dict(case_id=str(number), model=MODEL, decode=DECODE, text="X x Y y", prompt=f"prompt {number}")
            self.inputs.append(dict(r, input_sha256=digest(r)))
            self.gold.append(dict(case_id=str(number), events=[] if number else [
                dict(drug=["X"], indication=[], effect=["x"]), dict(drug=["Y"], indication=[], effect=["y"])
            ]))
        self.manifest = dict(input_manifest_sha256=digest(self.inputs), reference_sha256=digest(self.gold))
        self.a = [self.result(i, None) for i in range(2)]
        self.b = [self.result(i, "fixture") for i in range(2)]

    def result(self, i, adapter):
        return {k:self.inputs[i][k] for k in ("case_id", "model", "input_sha256", "decode")} | dict(
            adapter=adapter, output=json.dumps(dict(events=self.gold[i]["events"])))

    def report(self):
        return compare(self.inputs, self.gold, self.a, self.b, "fixture", self.manifest)

    def test_published_costs(self):
        data = json.loads((Path(__file__).parent / "model/budget.json").read_text("utf8"))
        for s in data["scenarios"]:
            self.assertEqual(s, estimate(data["train_positions"], s["input_tokens_per_pass"], s["cases"]))
        self.assertEqual(5.11, data["scenarios"][-1]["budget_with_reserve_cny"])
        with self.assertRaises(ValueError):
            estimate(100, 200, -1)

    def test_review_regressions(self):
        data = probe()
        self.assertEqual(16, data["n"])
        self.assertEqual([], [r["case_id"] for r in data["cases"] if not r["passed"]])
        # A disclaimer on one sentence must not suppress an adjacent observation.
        segs = engine.index(["问卷示例：用药物甲后出现头晕。患者实际服用药物甲后出现恶心。"])
        rows, _ = engine.extract(segs, "药物甲")
        self.assertEqual(["unclear", "event"], [r["kind"] for r in rows])
        self.assertTrue(rows[0]["caution"])
        self.assertFalse(rows[1]["caution"])

    def test_retrieval_summary(self):
        root = Path(__file__).parent
        audit = json.loads((root / "model/review-audit.json").read_text("utf8"))
        self.assertEqual(engine.h((root / "engine.py").read_text("utf8")), audit["engine_sha256_lf_normalized"])
        missed = sum(audit.get(k, 0) for k in ("missing_drug_only", "missing_term_only",
                                              "missing_both", "both_found_but_not_paired"))
        self.assertEqual(audit["unique_reference_pairs"], audit["pairs_found"] + missed)

    def test_wrong_grouping_and_order(self):
        self.a.reverse()
        self.b[0]["output"] = json.dumps({"events":[dict(drug=["X"], indication=[], effect=["y"]),
                                                  dict(drug=["Y"], indication=[], effect=["x"])]})
        report = self.report()
        self.assertEqual(["0"], report["no_longer_exact"])
        self.assertEqual(1, report["lora"]["fields"]["effect"]["f1"])
        self.assertEqual(.5, report["lora"]["exact_rate"])

    def test_missing_and_invalid_never_increase_exact(self):
        self.a.pop(0)
        self.b[1]["output"] = "not JSON"
        result = self.report()
        self.assertFalse(result["complete_and_grounded"])
        self.assertEqual(2, result["base"]["fields"]["drug"]["missed"])
        self.assertEqual(.5, result["lora"]["format_rate"])
        self.assertEqual(["0"], result["newly_exact"])
        self.assertEqual(["1"], result["no_longer_exact"])
        self.assertEqual({"0":"missing"}, result["base"]["failed"])

    def test_ungrounded_error_and_empty(self):
        self.b[0]["output"] = self.b[0]["output"].replace('"x"', '"absent"')
        del self.b[1]["output"]
        self.b[1]["error"] = "timeout"
        report = self.report()
        self.assertEqual({"0":"unquoted", "1":"error"}, report["lora"]["failed"])
        self.assertEqual(0, report["lora"]["exact_rate"])
        self.assertEqual([], parse('{"events":[]}'))
        for raw in ['{"events":[],"events":[]}', '{"events":[{}]}',
                    '{"events":[{"drug":[],"indication":[],"effect":[]}]}']:
            with self.assertRaises(ValueError):
                parse(raw)

    def test_mismatch_is_rejected(self):
        for key, value in dict(decode={}, model="other", adapter=None, input_sha256="-", case_id="2").items():
            self.b[0] = dict(self.result(0, "fixture"), **{key:value})
            with self.assertRaises(ValueError):
                self.report()
        self.b[0] = self.b[1]
        with self.assertRaises(ValueError):
            self.report()
        self.b[0] = self.result(0, "fixture")
        self.inputs[0]["text"] = "modified"
        with self.assertRaises(ValueError):
            self.report()


if __name__ == "__main__":
    unittest.main()
