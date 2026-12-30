"""Counterexamples found during an independent forward test."""
import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest
from test_v3 import fixture, series, review_one, summarize, paired_actions, P
from review import print_report


class Boundaries(unittest.TestCase):
    def test_null_is_not_nonapplicable(self):
        s=series([([0,0],20),([1,0],20),([1,0],20)])
        for p in s["points"]:
            p["cases"]["1"]["slip"]=None
        self.assertEqual(review_one(s)["timeline"][2]["signal"],"unknown")
        for p in s["points"]:
            del p["cases"]["1"]["slip"]
        self.assertEqual(review_one(s)["timeline"][2]["positive_streak"],2)

    def test_per_goal_streak(self):
        s=series([([0],1),([1],1),([1],1),([0],1)])
        s["metrics"]["extra"]=dict(s["metrics"]["score"])
        for p,y in zip(s["points"],[0,0,1,1]):
            p["cases"]["0"]["extra"]=y
        z=review_one(s)["timeline"][-1]
        self.assertEqual(z["positive_streak"],2)
        self.assertEqual(z["goal_streaks"],{"extra":2})
        self.assertEqual(z["previous_losses"],["score"])

    def test_apples_to_apples(self):
        s=series([([0],1),([1],1)])
        s["id"]="左转-复测"
        s["metrics"]={"steps":dict(s["metrics"]["score"],binary=False)}
        for p in s["points"]:
            del p["cases"]
            p["traces"]={"left":fixture()}
        s["points"][0]["traces"]["left"]["frames"]=fixture()["frames"][:25]
        self.assertEqual(review_one(s)["timeline"][-1]["signal"],"unknown")

    def test_short_window(self):
        t=fixture()
        t["frames"]=t["frames"][:9]
        self.assertEqual(summarize(t)["quality"],"gap_or_short")

    def test_easier_command_is_not_improvement(self):
        s=series([([0],1),([1],1)])
        s["metrics"]={"speed_mae_m_s":dict(s["metrics"]["score"],binary=False,direction="down")}
        for p,speed in zip(s["points"],[.9,.1]):
            del p["cases"]
            p["traces"]={"straight":fixture()}
            for row in p["traces"]["straight"]["frames"]:
                row["cmd_vx_m_s"]=speed
        self.assertEqual(review_one(s)["timeline"][1]["signal"],"unknown")

    def test_long_transition(self):
        t=fixture()
        for i,item in enumerate(t["frames"]):
            if 18<=i<42:
                item["load_n"][0]=2.
        self.assertEqual([e["leg"] for e in summarize(t)["contact"]["events"]],["RR","FR"])

    def test_stable_landing(self):
        t=fixture()
        t["frames"][18]["load_n"][0]=2.
        t["frames"][19]["load_n"][0]=2.
        self.assertEqual(summarize(t)["contact"]["events"][0]["end_s"],.2)
        for row in t["frames"]:
            row["clearance_m"][0]=.012
        self.assertNotIn("FL",[e["leg"] for e in summarize(t)["contact"]["events"]])

    def test_tolerance(self):
        t=fixture()
        for i,item in enumerate(t["frames"]):
            item["feet_xy_m"][0]=.28 if i<13 else .29
        self.assertEqual(summarize(t)["metrics"]["steps"],3)
        for x in [.06,4.,70.]:
            self.assertEqual(paired_actions([[x]*16],[[x+3e-6]*16])["leg_changed"],0)
            self.assertEqual(paired_actions([[x]*16],[[x+3.01e-6]*16])["leg_changed"],1)

    def test_unresolved_in_human_report(self):
        s=series([([1],1),([1],3),([0],3)])
        s["points"][2]["cases"]["0"]["slip"]=None
        self.assertIn("无法判定恢复",print_report({"studies":[review_one(s)]}))

    def test_invalid_thresholds(self):
        for v in [[],dict(fixture(),thresholds=None)]:
            with self.assertRaises(ValueError):
                summarize(v)

    def test_study_and_cutoff_cli(self):
        first=series([([0],1),([1],4),([1],1)])
        first["limits"]=["末点已恢复"]
        other=dict(first,id="other")
        with tempfile.TemporaryDirectory() as d:
            f=Path(d)/"study.json"
            f.write_text(json.dumps({"schema":3,"studies":[first,other]}),encoding="utf-8")
            dest=Path(d)/"out"
            args=[sys.executable,"-B",str(P/"review.py"),"history",str(f),"--out",str(dest),
                  "--through","10","--study","small"]
            subprocess.run(args,capture_output=True,check=True)
            rows=json.loads((dest/"review.json").read_text(encoding="utf8"))["studies"]
            self.assertEqual([r["id"] for r in rows],["small"])
            self.assertEqual(len(rows[0]["timeline"]),2)
            md=(dest/"review.md").read_text(encoding="utf8")
            self.assertNotIn("末点已恢复",md)
            self.assertIn("1 → 4 cm/s",md)
            self.assertIn("0/1 → 1/1",md)


if __name__=="__main__":
    unittest.main()
