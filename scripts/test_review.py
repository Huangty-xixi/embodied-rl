"""Regression tests for decisions, integrity and portability, using synthetic trials."""
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import review
import study

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.raw = review.read_json(EXAMPLES / "study.json")
        self.plan = review.read_json(EXAMPLES / "plan.json")

    def test_plan_and_results_are_distinct(self):
        self.assertFalse(study.preflight(self.raw)["ready"])
        self.assertTrue(study.preflight(self.plan)["ready"])
        self.raw["matrix"] = self.plan["matrix"]
        data = review.evaluate(self.raw)
        self.assertTrue(data["plan_ready"])
        self.assertEqual(data["coverage"][1]["measured"], 0)
        self.assertEqual(data["coverage"][1]["status"], "有题未测")
        self.assertEqual(data["runs"]["trial-c"]["status"], "证据不足")

    def test_tied_pass_count_masks_new_guard(self):
        data = review.evaluate(self.raw)
        a, b = data["runs"]["reference"], data["runs"]["trial-b"]
        self.assertEqual(a["passed"], b["passed"])
        self.assertEqual(b["lost"], ["bend:3"])
        self.assertEqual(b["gained"], ["bend:0"])
        self.assertEqual(b["new_guards"], ["bend:3"])
        self.assertEqual(b["status"], "出现退步")
        self.assertEqual(data["screens"][0]["summary"]["pairs"], 13)
        self.assertEqual(data["screens"][0]["candidates"][1]["worse"], 3)

    def test_locked_without_future_outcomes(self):
        a=study.analyze(self.raw)["recurring"]
        self.assertEqual((a["hits"],a["missed"],a["guard_missed"]),(3,1,1))
        self.raw["runs"][-1]["results"] = {}
        b=study.analyze(self.raw)["recurring"]
        self.assertEqual(a["locked"],b["locked"])
        self.assertLess(b["seen"],b["expected"])
        self.raw["discovery"].reverse()
        with self.assertRaises(ValueError):
            study.analyze(self.raw)

    def test_joint_baseline_failure(self):
        self.raw.pop("windows")
        self.raw["targets"]=self.raw["targets"][:1]
        r = self.raw["runs"]
        r[0]["checks"]["停车"]=False
        r[1]["results"]=copy.deepcopy(r[0]["results"])
        data = review.evaluate(self.raw)
        self.assertEqual(data["runs"]["trial-a"]["status"], "基础项未通过")
        self.assertEqual(data["runs"]["trial-c"]["status"], "值得独立复测")

    def test_cannot_hide_negative_samples(self):
        w = self.raw["windows"][0]
        w["exclusions"]=[]
        for name, idx in (("trial-b",3),("trial-a",4)):
            sample=next(x for x in w["samples"] if x["run"]==name and x["index"]==idx)
            w["samples"].remove(sample)
            w["exclusions"].append({"run":name,"case":f"bend:{idx}","reason":"缺帧"})
        rank=review.evaluate(self.raw)["screens"][0]
        self.assertTrue(rank["issues"])
        self.assertTrue(all(r["verdict"]!="可研究" for r in rank["candidates"]))

    def test_cannot_relabel_or_mask_data(self):
        for change in ({"case":"bend:0","suite":"other"},{"passed":True},{"condition":{"speed":0.8}}):
            raw = copy.deepcopy(self.raw)
            raw["windows"][0]["samples"][0].update(change)
            with self.assertRaises(ValueError):
                review.evaluate(raw)

    def test_validation(self):
        for update in ({"guard":True},{"passed":"True"},{"completed":False},{"condition":{"a":0}},
                       {"offset_s":float("inf")},{"unknown":1}):
            raw = copy.deepcopy(self.raw)
            raw["runs"][0]["results"]["bend:3"].update(update)
            with self.assertRaises(ValueError):
                study.analyze(raw)
        with self.assertRaises(ValueError):
            study.loads('{"a":1,"a":2}')
        self.raw["runs"][0]["matrix_hash"]="wrong"
        with self.assertRaises(ValueError):
            study.analyze(self.raw)

    def test_history_roundtrip_and_corruption(self):
        result=review.evaluate(self.raw)
        with tempfile.TemporaryDirectory(prefix="offline review ") as temp:
            root=Path(temp)
            target=root/"private"/"经验.jsonl"
            review.write_bundle(result,root/"审阅 一",target)
            review.write_bundle(result,root/"two",target)
            self.assertEqual(len(review.read_memory(target)),1)
            self.assertIn("停车",target.read_text(encoding="utf-8"))
            with self.assertRaises(ValueError):
                review.write_bundle(result,root/"two",target)
            target.write_text('{"wrong":true}\n',encoding="utf-8")
            saved=target.read_bytes()
            with self.assertRaises(ValueError):
                review.remember(target, review.record(result))
            self.assertEqual(saved,target.read_bytes())

    def test_dynamic_text_cannot_break_page(self):
        self.raw["project"]="</script><script>fake()</script>"
        result=review.evaluate(self.raw)
        page = review.render_html(result)
        self.assertNotIn(self.raw["project"],page)
        embedded=page.split('type="application/json">')[1].split("</script>")[0]
        self.assertEqual(result, json.loads(embedded))

    def test_cli_outside_checkout(self):
        with tempfile.TemporaryDirectory() as folder:
            for name,code in [("study",3),("plan",0)]:
                cmd=[sys.executable,"-B",str(Path(review.__file__).resolve()),"preflight",
                     str(EXAMPLES / f"{name}.json")]
                res=subprocess.run(cmd,cwd=folder,capture_output=True)
                self.assertEqual(res.returncode,code,res.stderr)
                self.assertIn("专项覆盖",res.stdout.decode("utf-8"))


if __name__=="__main__":
    unittest.main()
