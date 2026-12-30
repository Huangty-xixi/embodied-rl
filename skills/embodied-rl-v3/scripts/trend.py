"""Paired, chronological reviews. Decisions never depend on a held-out last point."""
from __future__ import annotations

import math
import re
from statistics import fmean

SIGNALS = {
    "reference": "基准",
    "unknown": "证据不足",
    "proxy": "仅训练信号",
    "flat": "未见变化",
    "ceiling": "目标项已满分",
    "advance": "出现正反馈",
    "risk": "出现退步",
    "trade": "有进有退",
}
CHECKS = {
    "no_window": "缺中间点",
    "repeated": "末点同题重现",
    "cleared": "末点未再检出",
    "different": "末点问题换项",
    "late_only": "末点才检出",
    "no_alarm": "未检出退步",
    "insufficient": "不能完整核对",
}


def advice(row):
    """An observation-time recommendation, independent of subsequent checkpoints."""
    if row["signal"] in ("trade", "risk"):
        if row["recurred"]:
            return "同一题连续两次退步，保留对照，优先复查该动作与训练改动"
        return "保留对照，复测退步项，暂缓扩大训练规模"
    if row["signal"]=="advance":
        if row.get("vs_previous") in ("trade","risk"):
            return "仍优于起点，但比上一点有退步，核对变化项"
        if row["positive_streak"]>=2:
            return "同一目标持续优于起点，换种子和工况复核"
        return "有改善，等下一保存点验证能否保持"
    return {"unknown":"先补齐同条件测评", "reference":"保留为对照",
            "flat":"核对目标动作是否出现，以及相关输出能否更新",
            "ceiling":"原题已满，保留原题并单列更难工况",
            "proxy":"补充实际动作测评，训练曲线不能代替动作"}[row["signal"]]


def need(cond, msg):
    if not cond:
        raise ValueError(msg)


def finite(x):
    return type(x) in (float, int) and math.isfinite(x)


def strings(xs):
    return isinstance(xs, list) and all(isinstance(x, str) and x.strip() for x in xs)


def validate(study):
    name = study.get("id", "")
    need(isinstance(name, str) and re.fullmatch(r'[\w.-]+', name), "实验编号只接受文字、数字、下划线、点和短横线")
    for key in ("version", "title", "goal", "protocol"):
        need(isinstance(study.get(key), str) and study[key].strip(), f"{name} 缺少 {key}")
    need(strings(study.get("limits", [])), f"{name} 限制说明须为列表")
    need(study.get("family","motion") in ("motion","proxy"), f"{name} 比较类型不明")
    spec = study["metrics"]
    need(isinstance(spec, dict) and spec, f"{name} 没有指标")
    for k, m in spec.items():
        need(m.get("role") in ("target", "guard", "diagnostic"), f"{name} {k} 指标角色错误")
        need(m.get("direction") in ("up","down"), f"{name} {k} 好坏方向未知")
        need(finite(m.get("epsilon")) and m["epsilon"] >= 0, f"{name} {k} 误差带无效")
        need(isinstance(m.get("name"),str) and m["name"] and isinstance(m.get("unit"),str),
             f"{name} {k} 需要指标名与单位")
        need(type(m.get("binary",False)) is bool, f"{name} {k} 非法 binary")
    cap = study.get("capability")
    if cap is not None:
        need(type(cap.get("available_at")) is int and cap["available_at"] >= 0
             and cap.get("sources") and strings(cap["sources"]) and cap.get("evidence"),
             f"{name} 能力检查缺来源或可知时间")
        for field in ("leg_trainable","wheel_trainable"):
            need(type(cap.get(field)) in (bool,type(None)),f"{name} {field} 状态错误")
    pts = study["points"]
    need(isinstance(pts, list) and pts, f"{name} 没有记录")
    previous = -1
    for p in pts:
        need(type(p.get("step")) is int and p["step"] > previous, f"{name} 轮次须严格递增")
        previous = p["step"]
        need(isinstance(p.get("label"),str) and p["label"] and p.get("sources")
             and strings(p["sources"]), f"{name} {previous} 缺少标签或来源")
        need(isinstance(p.get("cases"),dict) and type(p.get("comparable",True)) is bool,
             f"{name} {previous} 缺工况")
        for c, row in p["cases"].items():
            need(isinstance(c,str) and c and isinstance(row,dict), f"{name} 工况无效")
            for k,v in row.items():
                need(k in spec,f"{name} {k} 指标未声明")
                if v is None:
                    continue
                isbit = spec[k].get("binary",False)
                need((finite(v) or (isbit and type(v) is bool)) and (not isbit or v in (0,1)),
                     f"{name} {c} {k} 非有限数或二元值错误")


def paired(base, point, spec):
    """One metric has one applicable set. Missing cases cannot turn into passes."""
    results = {}
    for key, m in spec.items():
        a,b = ({c:row[key] for c,row in p["cases"].items() if row.get(key) is not None}
               for p in (base,point))
        ids = sorted(a.keys() & b.keys())
        absent = {c for p in (base,point) for c,v in p["cases"].items() if key in v and v[key] is None}
        rec = {"n":len(ids), "missing":sorted(a.keys()-b.keys()), "new":sorted(b.keys()-a.keys()),
               "explicit_null":sorted(absent),
               "same_coverage":bool(ids) and a.keys()==b.keys() and not absent}
        results[key]=rec
        if not ids:
            continue
        mult = 1 if m["direction"]=="up" else -1
        eps = m["epsilon"]
        diff = {c:mult*(b[c]-a[c]) for c in ids}
        gain = fmean(diff.values())
        band=eps+1e-12
        rec.update(before=fmean(a[i] for i in ids), after=fmean(b[i] for i in ids),
                   gain=gain, lost=[i for i in ids if diff[i] < -band],
                   won=[i for i in ids if diff[i] > band])
        worst = min(ids,key=diff.get)
        rec["worst"] = {"case":worst, "before":a[worst],"after":b[worst],"gain":diff[worst]}
        if m.get("binary"):
            rec.update(before_count=int(sum(a[i] for i in ids)),after_count=int(sum(b[i] for i in ids)))
        # A lost pass must stay visible even when net success increases.
        rec["risk"] = gain < -band or (bool(rec["lost"]) and (m.get("binary") or m["role"]=="guard"))
        rec["progress"] = gain > band
    return results


def compare(base, point, spec, proxy=False):
    comp = paired(base, point, spec)
    targets = [k for k in spec if spec[k]["role"]=="target"]
    required = [k for k in spec if spec[k]["role"]!="diagnostic"]
    incomplete = [k for k in required if not comp[k]["same_coverage"]]
    ok = all(p.get("comparable",True) for p in (point,base))
    exact = set(base["cases"])==set(point["cases"])
    risks = [k for k in required if comp[k]["same_coverage"] and comp[k].get("risk")]
    gains = [k for k in targets if comp[k]["same_coverage"] and comp[k].get("progress")]
    if not ok or not targets or not exact:
        status="unknown"
    elif proxy:
        status="proxy"
    elif risks:
        # Failing to reach speed can censor the stopping time. That cannot cancel
        # a documented failure to reach speed or a loss on a separate complete metric.
        status="trade" if gains else "risk"
    elif incomplete:
        status="unknown"
    elif gains:
        status="advance"
    elif all(spec[k].get("binary") and comp[k]["after"]==(1 if spec[k]["direction"]=="up" else 0)
             for k in targets):
        status="ceiling"
    else:
        status="flat"
    return {"signal":status, "incomplete":incomplete, "matched_cases":exact,
            "same_protocol":ok,"risks":risks,"gains":gains,"metrics":comp}


def review_points(study):
    """Use only the baseline, this point and earlier points. No future range scaling."""
    validate(study)
    spec=study["metrics"]
    prev=None
    out=[]
    streaks={}
    for p in study["points"]:
        row={"step":p["step"],"label":p["label"],"sources":p["sources"],"case_count":len(p["cases"])}
        cap=study.get("capability")
        if cap and cap["available_at"]<=p["step"]:
            row["capability"]=cap
        if prev is None:
            row["signal"]="reference"
        else:
            proxy=study.get("family")=="proxy"
            row.update(compare(study["points"][0],p,spec,proxy))
            delta=compare(prev,p,spec,proxy)
            row["vs_previous"]=delta["signal"]
            row["previous_losses"]=delta["risks"] if delta["signal"] in ("trade","risk") else []
        if row["signal"]=="advance":
            streaks={k:streaks.get(k,0)+1 for k in row["gains"]}
        else:
            streaks={}
        row["goal_streaks"]=streaks
        row["positive_streak"]=max(streaks.values(),default=0)
        if out:
            again=evidence_pairs(out[-1]) & evidence_pairs(row)
            row["recurred"]=[list(pair) for pair in sorted(again)]
        else:
            row["recurred"]=[]
        row["advice"]=advice(row)
        out.append(row)
        prev=p
    return out


def evidence_pairs(row):
    # This is a follow-up of the *same symptom in the same case*, not just another bad total.
    if row["signal"] not in ("risk","trade"):
        return set()
    return {(metric,c) for metric in row["risks"] for c in row["metrics"][metric]["lost"]}


def retrospective(rows,confirm=False):
    """Compare first prior alert to a reserved endpoint. These flags are not training decisions."""
    r={"check":"no_window"}
    if len(rows)<3:
        return r
    end=rows[-1]
    earlier=[p for p in rows[1:-1] if p["signal"] not in ("unknown","proxy")]
    if not earlier or end["signal"] in ("unknown","proxy"):
        return {"check":"insufficient"}
    def alarms(p):
        if confirm:
            return {tuple(x) for x in p["recurred"]}
        return evidence_pairs(p)
    first=next((p for p in earlier if alarms(p)),None)
    actual=evidence_pairs(end)
    advances=[p for p in earlier if p["signal"]=="advance"]
    r={"check":"late_only" if actual else "no_alarm", "end_step":end["step"],
       "end_signal":end["signal"],"first_positive":advances[0]["step"] if advances else None}
    if advances:
        r["positive_held"]=(end["signal"]=="advance"
                            and bool(set(end["gains"]).intersection(advances[0]["gains"])))
    if not first:
        return r
    early=alarms(first)
    matched=early & actual
    unresolved={k for k,c in early if not end["metrics"][k]["same_coverage"]}
    r.update(check="repeated" if matched else "insufficient" if unresolved else "different" if actual else "cleared",
             first_step=first["step"],first_label=first["label"],lead=end["step"]-first["step"],
             n_first=len(early),n_same=len(matched),same=[list(x) for x in sorted(matched)],
             unresolved_metrics=sorted(unresolved),n_final=len(actual))
    return r


def assess(study):
    rows=review_points(study)
    keys=("id","version","title","goal","protocol","limits","metrics","family")
    return {**{k:study[k] for k in keys if k in study},"timeline":rows,
            "backtest":retrospective(rows),
            "confirmed":retrospective(rows,True) if len(rows)>=4 else {"check":"no_window"}}
