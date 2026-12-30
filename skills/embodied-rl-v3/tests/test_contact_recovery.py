"""Stable-contact regression examples without requiring a simulator."""
import unittest
from test_v3 import LEGS, summarize, review_one, series
from review import action_text


def steps(groups, hz=500, spikes=False, world=True):
    rows=[]
    for i in range(round((.2+.25*len(groups))*hz)+1):
        t=i/hz
        force=[40.]*4
        height=[0.]*4
        xy=[0.]*8
        for n,legs in enumerate(groups):
            elapsed=round(t-(.1+.25*n),6)
            for leg in legs:
                j=LEGS.index(leg)
                if 0<=elapsed<.08:
                    force[j]=0.
                    height[j]=.022
                if spikes and (abs(elapsed+.02)<1e-8 or abs(elapsed-.09)<1e-8):
                    force[j]=0.
                if elapsed>=.04:
                    xy[2*j]+=.028
        row=dict(t=t,feet_xy_m=xy,load_n=force,clearance_m=height)
        if world:
            row["world_feet_xy_m"]=xy.copy()
        rows.append(row)
    return {"order":list(LEGS),"frames":rows}


class StableContacts(unittest.TestCase):
    def test_rate_and_phase(self):
        for hz in (100,200,500):
            tr=steps([["FR"]],hz,True)
            r=summarize(tr)
            self.assertEqual((r["metrics"]["steps"],r["metrics"]["recovered_steps"]),(1,1))
            self.assertEqual(r["metrics"]["retained_steps"],1)
            self.assertIn("稳定",action_text("trace",r))
        for offset in range(5):
            tr=steps([["FR"]],500,True)
            tr["frames"]=tr["frames"][offset::5]
            self.assertEqual(summarize(tr)["metrics"]["steps"],1)

    def test_world_and_settled(self):
        for world in (True,False):
            tr=steps([["FR"]],world=world)
            if world:
                for p in tr["frames"]:
                    p["world_feet_xy_m"]=[0.]*8
            self.assertEqual(summarize(tr)["metrics"]["steps"],0 if world else 1)
        tr=steps([["FR"]])
        for p in tr["frames"]:
            if p["t"]>=.2:
                p["world_feet_xy_m"]=[0.]*8
        m=summarize(tr)["metrics"]
        self.assertEqual((m["steps"],m["retained_steps"]),(1,0))

    def test_incomplete_world(self):
        tr=steps([["FR"]])
        del tr["frames"][0]["world_feet_xy_m"]
        with self.assertRaises(ValueError):
            summarize(tr)

    def test_world_protocol(self):
        study=series([([1],1),([1],1)])
        study["metrics"]={"steps":dict(study["metrics"]["score"],binary=False)}
        for n,p in enumerate(study["points"]):
            del p["cases"]
            p["traces"]={"left":steps([["FR"]],world=bool(n))}
        self.assertEqual(review_one(study)["timeline"][1]["signal"],"unknown")

    def test_support_required_through_transitions(self):
        for spike_t in (.08,.16,.19):
            tr=steps([["FR"]],spikes=True)
            for p in tr["frames"]:
                if p["t"]==spike_t:
                    p["load_n"]=[0.]*4
            c=summarize(tr)["contact"]
            self.assertEqual(c["events"],[])
            self.assertIn("lost_support",c["rejected"][0]["reasons"])

    def test_short_unload_and_tiny_hop(self):
        for mode in (0,1):
            tr=steps([["FR"]],spikes=True)
            for p in tr["frames"]:
                if not mode or p["t"]>.124:
                    p["clearance_m"][1]=.002
            self.assertEqual(summarize(tr)["metrics"]["steps"],0)

    def test_never_bridge_a_long_transition(self):
        tr=steps([["FR"]],spikes=True)
        for p in tr["frames"]:
            if .18<=p["t"]<.24:
                p["load_n"][1]=2.
        self.assertIn("long_transition",summarize(tr)["contact"]["rejected"][0]["reasons"])

    def test_no_boundary_extrapolation(self):
        for start,end in ((.09,.3),(.05,.19)):
            tr=steps([["FR"]])
            tr["frames"]=[p for p in tr["frames"] if start<=p["t"]<=end]
            self.assertEqual(summarize(tr)["metrics"]["steps"],0)

    def test_same_diagonal_and_missing_partner(self):
        tr=steps([["FR","RL"]]*6,spikes=True)
        for i,p in enumerate(tr["frames"]):
            # Only one of the two partners shifts, changing side on each cycle.
            for j in (1,2):
                p["feet_xy_m"][2*j]=sum(.028 for n in range(6)
                    if n%2==j-1 and p["t"]>=.14+.25*n)
        r=summarize(tr)
        self.assertEqual((r["metrics"]["steps"],r["metrics"]["alternating"]),(6,0))
        self.assertEqual(len(r["contact"]["simultaneous_lifts"]["FR+RL"]),6)
        self.assertEqual(r["metrics"]["repeated_alternation"],0)

    def test_no_lookback_or_same_side_credit(self):
        m=summarize(steps([["FR"],["RR"],["FR"],["RR"]]))["metrics"]
        self.assertEqual((m["side_run"],m["repeated_alternation"]),(1,0))
        r=summarize(steps([["FL"],["FR"],["FR"]]))
        self.assertEqual(r["contact"]["alternating_pairs"],[[0,1]])
        tr=steps([["FL"],["RL"],["FR"]])
        for x in tr["frames"]:
            x["feet_xy_m"][4]=0
        self.assertEqual(summarize(tr)["metrics"]["alternating"],0)

    def test_genuine_diagonal_and_side_sequences(self):
        for labels,field in (([["FL","RR"],["FR","RL"]],"diagonal_run"),
                             ([["FL"],["FR"]],"side_run"),
                             ([["FL","RL"],["FR","RR"]],"side_run")):
            r=summarize(steps(labels*3,spikes=True))
            self.assertEqual(r["metrics"][field],6)
            self.assertEqual(r["metrics"]["repeated_alternation"],1)
            self.assertEqual(len(r["contact"]["alternating_pairs"]),5)

    def test_separate_axle_assistance(self):
        r=summarize(steps([["FL"],["FR","RL"]]*4))
        self.assertEqual(r["metrics"]["front_run"],8)
        self.assertEqual(r["metrics"]["rear_run"],1)
        self.assertEqual(r["metrics"]["repeated_alternation"],0)
        c=r["contact"]
        self.assertEqual([c["events"][i]["leg"] for i in c["axles"]["front"]["indices"]],["FL","FR"]*4)

    def test_brief_overlap_is_not_sustained_diagonal(self):
        tr=steps([["FL","RR"],["FR","RL"]]*2)
        # Shift the hind wheels 60 ms later, leaving only ~20 ms overlap.
        for row in reversed(tr["frames"][30:]):
            other=tr["frames"][round(row["t"]*500)-30]
            for k,i in [("load_n",2),("clearance_m",2),("feet_xy_m",4),("world_feet_xy_m",4)]:
                row[k][i:]=other[k][i:]
        r=summarize(tr)
        self.assertEqual(r["metrics"]["steps"],8)
        self.assertEqual(r["metrics"]["diagonal_run"],0)
        self.assertEqual(r["metrics"]["front_run"],4)
        self.assertEqual(r["metrics"]["rear_run"],4)
        self.assertEqual(r["metrics"]["repeated_alternation"],0)

    def test_lift_rhythm_with_no_displacement_is_not_walking(self):
        tr=steps([["FL","RR"],["FR","RL"]]*3)
        for row in tr["frames"]:
            row["feet_xy_m"]=[0.]*8
        result=summarize(tr)
        used=result["metrics"]
        self.assertEqual((used["lift_diagonal_run"],used["steps"],used["repeated_alternation"]),(6,0,0))
        self.assertIn("完整对角换位证据不足",action_text("motion",result))

    def test_lift_rhythm_does_not_require_position(self):
        tr=steps([["FL"],["FR"]]*3)
        for r in tr["frames"]:
            del r["feet_xy_m"],r["world_feet_xy_m"]
        result=summarize(tr)
        self.assertEqual(result["contact"]["state"],"unknown")
        self.assertEqual(result["metrics"]["lift_side_run"],6)
        self.assertNotIn("steps",result["metrics"])

    def test_rhythm_does_not_count_unsupported_or_same_pair(self):
        tr=steps([["FL","RR"]]*5)
        self.assertEqual(summarize(tr)["metrics"]["lift_diagonal_run"],1)
        for r in tr["frames"]:
            if r["clearance_m"][0]>0:
                r["load_n"]=[0.]*4
        self.assertEqual(summarize(tr)["metrics"]["lift_diagonal_run"],0)

    def test_raw_rhythm_survives_long_transition_but_steps_do_not(self):
        tr=steps([["FL","RR"],["FR","RL"]]*3)
        for r in tr["frames"]:
            for n in range(6):
                if .032+.25*n<=r["t"]<.1+.25*n-1e-9:
                    r["load_n"][n%2]=2.
        m=summarize(tr)["metrics"]
        self.assertEqual((m["lift_diagonal_run"],m["diagonal_run"],m["repeated_alternation"]),(6,0,0))

    def test_a_dip_without_contact_is_one_swing(self):
        tr=steps([["FL","RR"],["FR","RL"]]*3)
        tr["frames"][70]["clearance_m"][0]=.002
        r=summarize(tr)
        self.assertEqual((r["metrics"]["lift_diagonal_run"],r["metrics"]["diagonal_run"]),(6,6))
        self.assertEqual(len(r["contact"]["lift_rhythm"]["groups"]),6)

    def test_same_landing_is_never_counted_twice(self):
        tr=steps([["FR"]])
        for x in tr["frames"]:
            if x["t"]==.14:
                x["load_n"][1]=45.
                x["clearance_m"][1]=0.
        r=summarize(tr)
        self.assertEqual(r["metrics"]["steps"],1)
        self.assertIn("same_landing",r["contact"]["rejected"][0]["reasons"])


if __name__=="__main__":
    unittest.main()
