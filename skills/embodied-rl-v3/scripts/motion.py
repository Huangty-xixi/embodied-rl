"""Offline FL/FR/RL/RR time series, SI units, body x forward y left z up."""
from __future__ import annotations

import math
from bisect import bisect_left
from statistics import fmean
from trend import finite, need

LEGS=("FL","FR","RL","RR")
DEFAULTS={"unload_n":1., "support_n":5., "lift_m":.003, "shift_m":.01,
          "flight_s":.030, "support_s":.020, "max_gap_s":.015, "alternation_s":.8,
          "transition_s":.050}


def _valid(v, width):
    return finite(v) if width==1 else (isinstance(v,list) and len(v)==width and all(finite(x) for x in v))


def _series(rows,key,width=1):
    col=[r.get(key) for r in rows]
    for v in col:
        need(v is None or _valid(v,width),f"{key} 维数或数值有误")
    return col if all(v is not None for v in col) else None


def _spans(flags):
    start=None
    for i,x in enumerate(flags+[False]):
        if x and start is None:
            start=i
        if not x and start is not None:
            yield start,i
            start=None


def _angles(angles):
    return sum(math.remainder(b-a,2*math.pi) for a,b in zip(angles,angles[1:]))


def _integral(t,x):
    return sum((b-a)*v for a,b,v in zip(t,t[1:],x))


def _duration(t,start,stop):
    # Count the span of observed samples only, never extrapolate across the window edge.
    return t[stop-1]-t[start]


def _can_observe(t,cfg):
    # The two transitions require distinct samples even on an ideal input.
    i=0
    for span in (cfg["support_s"],cfg["flight_s"],cfg["support_s"]):
        if i>=len(t):
            return False
        start=t[i]
        while i<len(t) and t[i]-start+1e-9<span:
            i+=1
        if i==len(t):
            return False
        i+=1
    return True


def _cycles(candidates,cfg):
    """Group overlapping flights *before* filtering on landing or displacement.

    An incomplete landing cannot turn one diagonal bouncing together into two
    single-leg steps. A rejected flight also breaks any chain across that gap.
    """
    groups=[]
    for e in sorted(candidates,key=lambda x:x["lift_begin_s"]):
        if not groups or e["lift_begin_s"]>groups[-1]["lift_end_s"]+1e-9:
            groups.append({"lift_begin_s":e["lift_begin_s"],"lift_end_s":e["lift_end_s"],
                           "begin_s":e["begin_s"],"legs":[],"indices":[],"complete":True,
                           "common_start_s":e["lift_begin_s"],"common_end_s":e["lift_end_s"]})
        g=groups[-1]
        if e["leg"] in g["legs"] or e["reasons"]:
            g["complete"]=False
        if not e["reasons"]:
            g["indices"].append(e["index"])
        g["legs"].append(e["leg"])
        g["begin_s"]=min(g["begin_s"],e["begin_s"])
        g["common_start_s"]=max(g["common_start_s"],e["lift_begin_s"])
        g["common_end_s"]=min(g["common_end_s"],e["lift_end_s"])
        g["overlap_ms"]=max(0.,g["common_end_s"]-g["common_start_s"])*1000
        g["lift_end_s"]=max(g["lift_end_s"],e["lift_end_s"])
        g["end_s"]=max(g.get("end_s",-math.inf),e.get("end_s",e["unload_end_s"]))
    pairs=[]
    longest={"side":0,"diagonal":0}
    count=0
    for i,g in enumerate(groups):
        legs=set(g["legs"])
        g["legs"]=sorted(legs)
        g["pattern"]=None
        if g["complete"]:
            if legs<={"FL","RL"} or legs<={"FR","RR"}:
                g["pattern"]="side"
            elif (legs in ({"FL","RR"},{"FR","RL"})
                  and g["overlap_ms"]+1e-6>=1000*cfg["flight_s"]):
                g["pattern"]="diagonal"
        prev=groups[i-1] if i else None
        adjacent=(prev is not None and g["complete"] and prev["complete"]
                  and legs.isdisjoint(prev["legs"])
                  and 0<=g["begin_s"]-prev["end_s"]<=cfg["alternation_s"]+1e-9)
        if adjacent:
            # Compatibility field contains one representative per group.
            pairs.append([prev["indices"][0],g["indices"][0]])
        pattern=g["pattern"]
        if pattern:
            flip=(adjacent and prev["pattern"]==pattern and
                  (pattern=="diagonal" or prev["legs"][0][1]!=g["legs"][0][1]))
            count=count+1 if flip else 1
            longest[pattern]=max(longest[pattern],count)
        else:
            count=0
        g["run_length"]=count
    return groups,pairs,longest


def _flights(t,load,raised,j,cfg):
    """Keep one sustained high phase per unloading, including near-ground dips."""
    for a,b in _spans([x<=cfg["unload_n"] for x in load]):
        if _duration(t,a,b)+1e-9<cfg["flight_s"]:
            continue
        lifts=[(a+i,a+k) for i,k in _spans([row[j] for row in raised[a:b]])]
        if lifts:
            u,v=max(lifts,key=lambda span:_duration(t,*span))
            if _duration(t,u,v)+1e-9>=cfg["flight_s"]:
                yield a,b,u,v


def _lift_rhythm(t,flights,support,cfg):
    """Audit the visible lift sequence, independent of the landing rules.

    Especially useful when persistent chatter prevents stable touchdown
    confirmation. Never grant step or repeated-alternation credit here.
    """
    intervals=[]
    for j,leg in enumerate(LEGS):
        for _,_,a,b in flights[j]:
            supported=all(any(row) for row in support[a:b])
            intervals.append(dict(leg=leg,index=len(intervals),begin_s=t[a],unload_end_s=t[b-1],
                                  lift_begin_s=t[a],lift_end_s=t[b-1],
                                  reasons=[] if supported else ["lost_support"]))
    groups,_,best=_cycles(intervals,cfg)
    # Do not expose the temporary indices as if they referenced landed steps.
    for g in groups:
        del g["indices"]
    return dict(longest=best,groups=groups)


def _contacts(t,cols,cfg):
    f,h,xy=cols["load_n"],cols["clearance_m"],cols["feet_xy_m"]
    world=cols["world_feet_xy_m"]
    details={}
    candidates=[]
    events=[]
    overlaps={}
    rhythm=None
    if h and f:
        support=[[x>=cfg["support_n"] and z<cfg["lift_m"] for x,z in zip(row,zrow)]
                 for row,zrow in zip(f,h)]
        raised=[[x<=cfg["unload_n"] and z>=cfg["lift_m"] for x,z in zip(row,zrow)]
                for row,zrow in zip(f,h)]
        flights=[list(_flights(t,[r[j] for r in f],raised,j,cfg)) for j in range(4)]
        rhythm=_lift_rhythm(t,flights,support,cfg)
        for j,k in ((0,3),(1,2)):
            overlaps[LEGS[j]+"+"+LEGS[k]]=[
                [t[a],t[b-1]] for a,b in _spans([r[j] and r[k] for r in raised])
                if _duration(t,a,b)+1e-9>=cfg["flight_s"]]
    for j,leg in enumerate(LEGS):
        z=[x[j] for x in h] if h else None
        load=[x[j] for x in f] if f else None
        foot=details[leg]={}
        if z:
            foot["max_clearance_mm"]=max(z)*1000
            foot["elevated_ms"]=max((1000*_duration(t,a,b) for a,b in
                                     _spans([v>=cfg["lift_m"] for v in z])),default=0.)
        if load:
            foot["unloaded_ms"]=max((1000*_duration(t,a,b) for a,b in
                                     _spans([v<=cfg["unload_n"] for v in load])),default=0.)
        if not (z and load and xy):
            continue
        stable=[(a,b-1) for a,b in _spans([row[j] for row in support])
                if _duration(t,a,b)+1e-9>=cfg["support_s"]]
        starts=[a for a,b in stable]
        ends=[b for a,b in stable]
        other=[any(row[k] for k in range(4) if k!=j) for row in support]
        seen=set()
        for a,b,u,v in flights[j]:
            flight=_duration(t,u,v)
            reasons=[]
            e={"leg":leg,"begin_s":t[a],"unload_end_s":t[b-1],"lift_begin_s":t[u],
               "lift_end_s":t[v-1],"lift_ms":flight*1000,"peak_mm":max(z[u:v])*1000,
               "reasons":reasons}
            candidates.append(e)
            # Search whole stable runs. A single force spike is not a landing.
            left=bisect_left(ends,a)-1
            right=bisect_left(starts,b)
            if left<0:
                reasons.append("no_stable_pre")
            if right==len(stable):
                reasons.append("no_stable_post")
            if reasons:
                continue
            pre0,pre=stable[left]
            post,post1=stable[right]
            e.update(pre_s=t[pre],end_s=t[post],pre_support_ms=(t[pre]-t[pre0])*1000,
                     post_support_ms=(t[post1]-t[post])*1000,
                     launch_delay_ms=(t[a]-t[pre])*1000,landing_delay_ms=(t[post]-t[b-1])*1000)
            if max(t[a]-t[pre],t[post]-t[b-1])>cfg["transition_s"]+1e-9:
                reasons.append("long_transition")
                continue
            if not all(other[pre+1:post]):
                reasons.append("lost_support")
            if (pre,post) in seen:
                reasons.append("same_landing")
            seen.add((pre,post))
            e["recovered"]=any(not cfg["unload_n"]<load[k]<cfg["support_n"]
                               for k in (*range(pre+1,a),*range(b,post)))
            settled=bisect_left(t,t[post]+cfg["support_s"]-1e-9,post,post1+1)
            e["settled_s"]=t[settled]
            axes=slice(2*j,2*j+2)
            for prefix,points in (("",xy),("world_",world)):
                if points is None:
                    continue
                shift=math.dist(points[pre][axes],points[post][axes])
                e[prefix+"shift_mm"]=shift*1000
                e[prefix+"settled_shift_mm"]=math.dist(points[pre][axes],points[settled][axes])*1000
                if shift+1e-12<cfg["shift_m"]:
                    reasons.append("small_world_shift" if prefix else "small_body_shift")
            e["retained"]=all(e[k]+1e-9>=cfg["shift_m"]*1000 for k in
                              ("settled_shift_mm","world_settled_shift_mm") if k in e)
            if not reasons:
                events.append(e)
    events.sort(key=lambda e:e["begin_s"])
    for i,event in enumerate(events):
        event["index"]=i
    groups,alternates,longest=_cycles(candidates,cfg)
    # An assisting hind leg can co-lift with a foreleg. Check each axle
    # separately without claiming the whole chassis alternated.
    axles={}
    for name,prefix in (("front","F"),("rear","R")):
        subset=[e for e in candidates if e["leg"].startswith(prefix)]
        axle_groups,_,runs=_cycles(subset,cfg)
        best=runs["side"]
        end=next((i+1 for i,g in enumerate(axle_groups) if best and g["run_length"]==best),0)
        axles[name]={"run":best,"indices":[g["indices"][0] for g in axle_groups[end-best:end]]}
    if not (h and f and xy):
        state="unknown"
    elif alternates:
        state="alternating"
    elif events:
        state="reposition"
    elif any(v.get("elevated_ms",0)+1e-6>=1000*cfg["flight_s"] for v in details.values()):
        state="lift_only"
    elif any(v.get("unloaded_ms",0)+1e-6>=1000*cfg["flight_s"] for v in details.values()):
        state="unload_only"
    else:
        state="no_step"
    return {"state":state,"per_leg":details,"events":events,"alternating_pairs":alternates,
            "groups":groups,"axles":axles,"simultaneous_lifts":overlaps,"longest":longest,
            "lift_rhythm":rhythm,
            "world_checked":world is not None,"rejected":[e for e in candidates if e["reasons"]]}


def summarize(trace):
    """Return motion evidence, never infer load or contact from pose alone."""
    cfg=dict(DEFAULTS)
    need(isinstance(trace,dict) and isinstance(trace.get("thresholds",{}),dict),"动作与阈值应为 JSON 对象")
    for k,v in trace.get("thresholds",{}).items():
        need(k in cfg and finite(v) and (v>0 or (k=="unload_n" and v==0)),"阈值无效 "+k)
        cfg[k]=v
    need(cfg["unload_n"]<cfg["support_n"],"卸载和承重阈值次序错误")
    rows=trace["frames"]
    need(isinstance(rows,list) and len(rows)>=2 and all(isinstance(x,dict) for x in rows),"至少两帧")
    t=_series(rows,"t")
    need(t and all(i<j for i,j in zip(t,t[1:])),"时间须为严格递增的秒数")
    gap=max(b-a for a,b in zip(t,t[1:]))
    duration=t[-1]-t[0]
    widths={"load_n":4,"clearance_m":4,"feet_xy_m":8,"world_feet_xy_m":8,"slip_m_s":4,"xy_m":2,"roll_rad":1,
            "pitch_rad":1,"yaw_rad":1,"vx_m_s":1,"cmd_vx_m_s":1,"cmd_wz_rad_s":1,"wz_rad_s":1}
    cols={k:_series(rows,k,n) for k,n in widths.items()}
    if any(cols[k] for k in ("load_n","clearance_m","feet_xy_m","world_feet_xy_m","slip_m_s")):
        need(trace.get("order")==list(LEGS),"请先按 FL FR RL RR 排列所有轮腿数据")
    if any(r.get("world_feet_xy_m") is not None for r in rows):
        need(cols["world_feet_xy_m"] is not None,"世界坐标必须覆盖完整时窗或整段省略")
    if cols["load_n"]:
        need(min(min(x) for x in cols["load_n"])>=0,"法向载荷不能为负")
    required=("load_n","clearance_m","feet_xy_m")
    missing=[k for k in required if cols[k] is None]
    report={"frames":len(rows),"duration_s":duration,"max_gap_s":gap,"thresholds":cfg,
            "missing_for_steps":missing,"metrics":{},"detector":"stable-contact-v3.1",
            "world_checked":cols["world_feet_xy_m"] is not None}
    m=report["metrics"]
    if gap>cfg["max_gap_s"]+1e-9 or not _can_observe(t,cfg):
        report.update(contact={"state":"unknown"},quality="gap_or_short")
        return report
    report["quality"]="partial" if missing else "sampled"
    rep=report["contact"]=_contacts(t,cols,cfg)
    if rep["lift_rhythm"] is not None:
        m["lift_diagonal_run"]=rep["lift_rhythm"]["longest"]["diagonal"]
        m["lift_side_run"]=rep["lift_rhythm"]["longest"]["side"]
    if rep["state"]!="unknown":
        m["steps"]=len(rep["events"])
        m["recovered_steps"]=sum(e["recovered"] for e in rep["events"])
        m["retained_steps"]=sum(e["retained"] for e in rep["events"])
        m["front_run"]=rep["axles"]["front"]["run"]
        m["rear_run"]=rep["axles"]["rear"]["run"]
        m["side_run"]=rep["longest"]["side"]
        m["diagonal_run"]=rep["longest"]["diagonal"]
        m["repeated_alternation"]=int(max(m["side_run"],m["diagonal_run"])>=4)
        m["alternating"]=int(bool(rep["alternating_pairs"]))
        m["legs_repositioned"]=len(set(e["leg"] for e in rep["events"]))
    if cols["clearance_m"]:
        m["max_lift_mm"]=max(d["max_clearance_mm"] for d in rep["per_leg"].values())
    xy=cols["feet_xy_m"]
    if xy:
        for side,i in (("left",0),("right",2)):
            series=[x[i]-x[i+4] for x in xy]
            m[side+"_wheelbase_cm"]=100*fmean(series)
            m[side+"_shorten_cm"]=100*(series[0]-min(series))
        m["rear_offset_cm"]=100*fmean(abs(x[4]-x[6]) for x in xy)
        m["rear_offset_max_cm"]=100*max(abs(x[4]-x[6]) for x in xy)
    pos=cols["xy_m"]
    if pos:
        m["peak_drift_cm"]=100*max(math.dist(pos[0],v) for v in pos)
        m["end_drift_cm"]=100*math.dist(pos[0],pos[-1])
    v=cols["vx_m_s"]
    if v:
        m["mean_vx_m_s"]=_integral(t,v)/duration
        m["peak_abs_vx_m_s"]=max(map(abs,v))
        if cols["cmd_vx_m_s"]:
            m["speed_mae_m_s"]=_integral(t,[abs(x-y) for x,y in zip(v,cols["cmd_vx_m_s"])])/duration
    if cols["yaw_rad"]:
        m["yaw_deg"]=math.degrees(_angles(cols["yaw_rad"]))
    if cols["cmd_wz_rad_s"]:
        m["cmd_yaw_deg"]=math.degrees(_integral(t,cols["cmd_wz_rad_s"]))
    if cols["cmd_wz_rad_s"] and cols["wz_rad_s"]:
        m["turn_mae_rad_s"]=_integral(t,[abs(a-b) for a,b in
            zip(cols["cmd_wz_rad_s"],cols["wz_rad_s"])])/duration
    if cols["roll_rad"] and cols["pitch_rad"]:
        m["max_tilt_deg"]=math.degrees(max(math.acos(max(-1.,min(1.,math.cos(a)*math.cos(b))))
            for a,b in zip(cols["roll_rad"],cols["pitch_rad"])))
    if cols["slip_m_s"] and cols["load_n"]:
        for j,leg in enumerate(LEGS):
            forces=[v[j] for v in cols["load_n"]]
            denom=_integral(t,forces)
            if denom>0:
                m[leg+"_slip_cm_s"]=100*_integral(t,[abs(s[j])*q for s,q in
                    zip(cols["slip_m_s"],forces)])/denom
    return report


def paired_actions(earlier,later,*,atol=3e-6):
    """Requires the caller to verify identical observation and action coordinates."""
    need(finite(atol) and atol>=0 and len(earlier)==len(later)>0,"对照动作数或精度无效")
    out={"frames":len(earlier),"atol":atol}
    for label,lo,hi in [("leg",0,12),("wheel",12,16)]:
        errs=[]
        changed=0
        for a,b in zip(earlier,later):
            need(_valid(a,16) and _valid(b,16),"每帧必须有 12 关节和 4 轮，均为有限数")
            errs.append(max(abs(a[j]-b[j]) for j in range(lo,hi)))
            # Allow one unit of input rounding near a nonzero difference threshold.
            if any(abs(a[j]-b[j])>atol+(max(math.ulp(a[j]),math.ulp(b[j]),math.ulp(atol))
                   if atol else 0.) for j in range(lo,hi)):
                changed+=1
        out[label+"_changed"]=changed
        out[label+"_peak"]=max(errs)
    return out
