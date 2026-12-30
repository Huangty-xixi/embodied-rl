import copy
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

P=pathlib.Path(__file__).resolve().parents[1]/"scripts"
sys.path.insert(0,str(P))
from review import evaluate, review_one, read
from motion import summarize, paired_actions, LEGS
from trend import review_points


def series(levels):
    s={"version":"T","title":"测试","id":"small","goal":"转向","protocol":"同条件",
       "metrics":{"score":{"name":"完成","role":"target","direction":"up","unit":"通过率",
                           "epsilon":0,"binary":True},
                  "slip":{"name":"横滑","role":"guard","direction":"down","unit":"cm/s","epsilon":1}},
       "points":[]}
    for step,(score,slip) in enumerate(levels):
        s["points"].append({"label":str(step),"sources":["file.csv"],"step":step*10,
            "cases":{str(i):{"score":y,"slip":slip} for i,y in enumerate(score)}})
    return s


def fixture():
    rows=[]
    for i in range(90):
        z=[0.]*4
        f=[50.]*4
        xy=[.3,.2,.3,-.2,-.3,.2,-.3,-.2]
        for j,a in ((0,10),(3,31),(1,50)):
            if a<=i<a+8:
                z[j]=.018
                f[j]=.3
            if i>a+4:
                xy[2*j]+=.035
        rows.append({"t":i/100,"load_n":f,"clearance_m":z,"feet_xy_m":xy,"slip_m_s":[.02]*4,
                     "vx_m_s":.1,"cmd_vx_m_s":.25,"yaw_rad":(i/100+3.14)%(2*3.141592653589793)-3.141592653589793})
    return {"order":list(LEGS),"frames":rows}


class MotionTests(unittest.TestCase):
    def test_sequence(self):
        out=summarize(fixture())
        self.assertEqual(out["contact"]["state"],"alternating")
        self.assertEqual(out["metrics"]["steps"],3)
        self.assertEqual(out["metrics"]["legs_repositioned"],3)
        self.assertAlmostEqual(out["metrics"]["RL_slip_cm_s"],2)
        self.assertAlmostEqual(out["metrics"]["speed_mae_m_s"],.15)
        self.assertAlmostEqual(out["metrics"]["yaw_deg"],50.99324376,5)

    def test_missing_or_gaps(self):
        t=fixture()
        del t["frames"][4]["load_n"]
        self.assertNotIn("steps",summarize(t)["metrics"])
        del t["frames"][2]
        self.assertEqual(summarize(t)["quality"],"gap_or_short")

    def test_standing_skid(self):
        t=fixture()
        for row in t["frames"]:
            row["clearance_m"]=[0.]*4
            row["slip_m_s"]=[.2]*4
        o=summarize(t)
        self.assertEqual(o["contact"]["state"],"unload_only")
        self.assertEqual(o["metrics"]["steps"],0)

    def test_no_relocating(self):
        t=fixture()
        for row in t["frames"]:
            row["feet_xy_m"]=t["frames"][0]["feet_xy_m"]
        self.assertEqual(summarize(t)["contact"]["state"],"lift_only")

    def test_jump_or_chatter(self):
        for mode in ("all","jitter"):
            t=fixture()
            for i,row in enumerate(t["frames"]):
                free=i%7==0 if mode=="jitter" else max(row["clearance_m"])>0
                row["load_n"]=[0 if free else 50.]*4
                row["clearance_m"]=[.02 if free else 0.]*4
            self.assertEqual(summarize(t)["metrics"]["steps"],0)

    def test_bad_series(self):
        for key,v in (("load_n",[-1.]*4),("clearance_m",[0.]*3),("t",0),("pitch_rad",float('nan'))):
            tr=fixture()
            tr["frames"][3][key]=v
            with self.assertRaises(ValueError):
                summarize(tr)
        t=fixture()
        t['order'].reverse()
        with self.assertRaises(ValueError):
            summarize(t)

    def test_paired_actions(self):
        a=[[0.]*16,[1.]*16]
        b=copy.deepcopy(a)
        b[0][4]=1.e-6
        b[1][14]=.4
        res=paired_actions(a,b)
        self.assertEqual((res["leg_changed"],res["wheel_changed"]),(0,1))
        with self.assertRaises(ValueError):
            paired_actions(a,b[:1])

    def test_trace_to_trend(self):
        s=series([([0],1),([1],1)])
        s["metrics"]={"alternating":s["metrics"]["score"]}
        for i,p in enumerate(s["points"]):
            del p["cases"]
            t=fixture()
            if not i:
                for r in t["frames"]:
                    r["feet_xy_m"]=t["frames"][0]["feet_xy_m"]
            p["traces"]={"turn":t}
        self.assertEqual(review_one(s)["timeline"][1]["signal"],"advance")
        del t["frames"][7]["load_n"]
        self.assertEqual(review_one(s)["timeline"][1]["signal"],"unknown")


class ReviewTests(unittest.TestCase):
    def test_degradation_not_swallowed(self):
        s=series([([1,0,0],1),([0,1,1],1)])
        z=review_one(s)["timeline"][1]
        self.assertEqual(z["signal"],"trade")
        self.assertEqual(z["metrics"]["score"]["lost"],["0"])

    def test_trend_and_future_independence(self):
        s=series([([0],3),([1],2),([1],2),([0],9)])
        r=review_one(s)
        self.assertEqual(r["timeline"][2]["positive_streak"],2)
        self.assertEqual(r["backtest"]["check"],"late_only")
        self.assertFalse(r["backtest"]["positive_held"])
        s["points"][-1]["cases"]["0"]["score"]=float('nan')
        self.assertEqual(review_one(s,20)["timeline"],r["timeline"][:3])

    def test_same_case(self):
        s=series([([1,1],1),([0,1],1),([0,1],1),([1,0],1)])
        self.assertEqual(review_one(s)["backtest"]["check"],"different")
        self.assertEqual(review_one(s)["confirmed"]["check"],"different")
        s["points"][-1]["cases"]["1"]["score"]=1
        self.assertEqual(review_one(s)["backtest"]["check"],"cleared")
        s["points"][-1]["cases"]["0"]["score"]=0
        r=review_one(s)
        self.assertEqual(r["backtest"]["lead"],20)
        self.assertEqual(r["confirmed"]["lead"],10)
        self.assertEqual(r["confirmed"]["n_same"],1)

    def test_missing_not_pass(self):
        s=series([([0,1],1),([1,1],1)])
        del s["points"][-1]["cases"]["1"]["slip"]
        self.assertEqual(review_one(s)["timeline"][-1]["signal"],"unknown")
        s["points"][-1]["cases"]["1"]["score"]=0
        self.assertEqual(review_one(s)["timeline"][-1]["signal"],"risk")
        s["points"][-1]["comparable"]=False
        self.assertEqual(review_one(s)["timeline"][-1]["signal"],"unknown")

    def test_first_risk_censored(self):
        s=series([([1],1),([1],3),([0],3)])
        s['points'][-1]['cases']['0']['slip']=None
        self.assertEqual(review_one(s)["backtest"]["check"],"insufficient")

    def test_not_all_plateaus_bad(self):
        s=series([([1],1),([1],2)])
        self.assertEqual(review_one(s)["timeline"][1]["signal"],"ceiling")
        s["family"]="proxy"
        self.assertEqual(review_one(s)["timeline"][1]["signal"],"proxy")
        self.assertEqual(review_one(s)["backtest"]["check"],"no_window")

    def test_changed_scope(self):
        s=series([([1],1),([1,1],1)])
        self.assertEqual(review_one(s)["timeline"][1]["signal"],"unknown")

    def test_timing(self):
        s=series([([1],1),([1],1)])
        s["capability"]={"available_at":10,"sources":["run.json"],"leg_trainable":False,
                         "wheel_trainable":True,"evidence":"wheel-only"}
        self.assertFalse(review_one(s,0)["capability_checks"])
        self.assertEqual(len(review_one(s)["capability_checks"]),1)
        self.assertEqual(review_one(s)["timeline"][1]["signal"],"ceiling")

    def test_malformed(self):
        s=series([([0],1),([2],1)])
        with self.assertRaises(ValueError):
            review_points(s)
        s=series([([1],1),([1],1)])
        s['points'][1]['step']=0
        with self.assertRaises(ValueError):
            review_points(s)
        with self.assertRaises(ValueError):
            evaluate({"schema":3,"studies":[s,s]})

    def test_cli_no_overwrite(self):
        with tempfile.TemporaryDirectory() as work:
            f=pathlib.Path(work)/"test.json"
            f.write_text('{"a":1,"a":2}',encoding='utf8')
            with self.assertRaises(ValueError):
                read(f)
            for mode,data in [("history",{"schema":3,"studies":[series([([0],1),([1],1)])]}),
                              ("trace",fixture()),("actions",{"same_inputs":True,"same_units":True,
                                 "before":[[0]*16],"after":[[1]*16]})]:
                folder=f.parent/mode
                f.write_text(json.dumps(data),encoding="utf8")
                args=[sys.executable,"-B",str(P/"review.py"),mode,str(f),"--out",str(folder)]
                subprocess.run(args,check=True,capture_output=True)
                self.assertTrue(read(folder/"review.json"))
                self.assertEqual(subprocess.run(args,capture_output=True).returncode,2)


if __name__=="__main__":
    unittest.main()
