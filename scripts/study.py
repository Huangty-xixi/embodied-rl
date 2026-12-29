"""Offline, paired evaluation of recorded outcomes. No simulator or model loading."""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _unique(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"JSON 键重复 {key!r}")
        result[key] = value
    return result


def _illegal(value):
    raise ValueError(f"不接受非有限数 {value}")


def loads(value):
    return json.loads(value, object_pairs_hook=_unique, parse_constant=_illegal)


def digest(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False,
                     allow_nan=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _label(label):
    return isinstance(label, str) and label.strip() and label.isprintable()


def _names(values, where):
    require(isinstance(values, list) and all(_label(i) for i in values), f"{where} 需要字符串列表")
    require(len(values) == len(set(values)), f"{where} 不能重复")
    return values


def _finite(v):
    return type(v) in (int, float) and math.isfinite(v)


def _coverage(matrix, target):
    """Count planned tests inside all bounds; no score can infer coverage."""
    name = target["name"]
    bounds = target["bounds"]
    require(_label(name) and isinstance(bounds, dict) and bounds, "专项缺少名称或范围")
    for k, pair in bounds.items():
        require(_label(k) and isinstance(pair, list) and len(pair) == 2
                and all(_finite(v) for v in pair) and pair[0] <= pair[1], f"{name} 的范围无效 {k}")
    matched, unknown = [], []
    for cid, cond in matrix.items():
        if any(k not in cond or not _finite(cond[k]) for k in bounds):
            unknown.append(cid)
        elif all(lo <= cond[k] <= hi for k, (lo, hi) in bounds.items()):
            matched.append(cid)
    return {"name": name, "matched": matched, "unknown": unknown, "total": len(matrix),
            "status": "有覆盖" if matched else ("信息不足" if unknown else "漏测")}


def preflight(study):
    """Works with planned cases and no runs, before any training."""
    require(study.get("schema") == 1 and type(study["schema"]) is int, "仅支持 schema 1")
    require(_label(study["project"]), "缺少项目标识")
    digest(study)
    matrix = study["matrix"]
    require(isinstance(matrix, dict) and matrix, "工况表不能为空")
    for cid, condition in matrix.items():
        require(_label(cid) and isinstance(condition, dict) and condition, "工况缺少编号或条件")
        for k, v in condition.items():
            require(_label(k) and (_finite(v) or _label(v) or type(v) is bool),
                    f"{cid} 的条件 {k} 需要数值、文字或布尔值")
    checks = _names(study["required_checks"], "必查项")
    require(checks, "请指定至少一项需保留的能力")
    targets = study["targets"]
    require(isinstance(targets, list) and targets, "请指定要验证的目标")
    _names([x["name"] for x in targets], "专项")
    cov = [_coverage(matrix, t) for t in targets]
    return {"project": study["project"], "matrix_hash": digest(matrix), "coverage": cov,
            "ready": all(c["matched"] for c in cov)}


def _outcomes(run, matrix, required):
    rid = run["id"]
    checks, results = run["checks"], run["results"]
    require(isinstance(checks, dict) and isinstance(results, dict), f"{rid} 缺少检查或成绩")
    require(all(v is None or type(v) is bool for v in checks.values()), "检查项需为 true/false/null")
    require(not (results.keys() - matrix.keys()), f"{rid} 含未登记的工况")
    if "matrix_hash" in run:
        require(run["matrix_hash"] == digest(matrix), f"{rid} 工况指纹不符")
    passed, failed, guards, missing = [], [], [], []
    for cid in matrix:
        r = results.get(cid)
        if r is None:
            missing.append(cid)
            continue
        require(isinstance(r, dict) and type(r.get("passed")) is bool
                and type(r.get("guard")) is bool, f"{rid}/{cid} 成绩或保护标记无效")
        require(set(r) <= {"passed","guard","completed","phase","reason","offset_s","condition"},
                f"{rid}/{cid} 含未定义结果字段")
        require("completed" not in r or type(r["completed"]) is bool, f"{rid}/{cid} 完成标志无效")
        require(not (r["passed"] and r.get("completed") is False), f"{rid}/{cid} 未完成不能算通过")
        require(not (r["guard"] and r["passed"]), f"{rid}/{cid} 触发保护不能算通过")
        if "condition" in r:
            require(digest(r["condition"]) == digest(matrix[cid]), f"{rid}/{cid} 实际工况与登记不符")
        if r["guard"]:
            guards.append(cid)
        (passed if r["passed"] else failed).append(cid)
        if not r["passed"]:
            require(_label(r.get("phase")) and _label(r.get("reason")), f"{rid}/{cid} 需要失败阶段和现象")
            if r.get("offset_s") is not None:
                require(_finite(r["offset_s"]) and r["offset_s"] >= 0, f"{rid}/{cid} 时间无效")
    return {"id": rid, "passed": len(passed), "failed": failed, "guards": guards,
            "missing": missing, "missing_checks": [k for k in required if checks.get(k) is None],
            "failed_checks": [k for k in required if checks.get(k) is False]}


def _comparison(row, base, coverage):
    unavailable = set(base["missing"]) | set(row["missing"])
    losses = sorted(set(row["failed"]) - set(base["failed"]) - unavailable)
    gains = sorted(set(base["failed"]) - set(row["failed"]) - unavailable)
    new_guards = sorted(set(row["guards"]) - set(base["guards"]) - unavailable)
    old = set(base["guards"])
    closed = sorted(old - set(row["guards"]) - unavailable)
    targets = []
    for target in coverage:
        subset = set(target["matched"])
        targets.append({"name": target["name"], "measured": len(subset - unavailable),
                        "gains": sorted(subset.intersection(gains)), "losses": sorted(subset.intersection(losses))})
    known_failures = set(base["failed_checks"]) | set(base["missing_checks"])
    new_failed_checks = sorted(set(row["failed_checks"]) - known_failures)
    if row["id"] == base["id"]:
        status = "对照"
    elif new_guards or losses or new_failed_checks:
        status = "出现退步"
    elif (row["missing_checks"] or unavailable or base["missing_checks"]
          or any(not s["measured"] for s in targets)):
        status = "证据不足"
    elif row["failed_checks"]:
        status = "基础项未通过"
    elif row["guards"]:
        status = "仍有保护触发"
    elif all(t["gains"] for t in targets):
        status = "值得独立复测"
    else:
        status = "专项未见明确进步"
    return dict(lost=losses, gained=gains, new_guards=new_guards, cleared_guards=closed,
                targets=targets, status=status, new_failed_checks=new_failed_checks)


def _recurring(study, by_id, summary, discovery):
    # Lock from discovery runs only. Never pick examples by looking at the validation rows.
    later = [name for name in by_id if name not in discovery]
    locked = set.intersection(*(set(summary[k]["failed"]) for k in discovery))
    details = []
    n_failed = n_guard = hit = guard_hit = fp = seen = 0
    for cid in study["matrix"]:
        events = []
        for name, run in by_id.items():
            r = run["results"].get(cid)
            if r is None:
                continue
            if name in later:
                seen += 1
                n_failed += int(not r["passed"])
                n_guard += int(r["guard"])
                if cid in locked:
                    hit += int(not r["passed"])
                    guard_hit += int(r["guard"])
                    fp += int(r["passed"])
            if not r["passed"]:
                events.append({"run": name, "phase": r["phase"], "reason": r["reason"],
                               "guard": r["guard"], "offset_s": r.get("offset_s")})
        if events:
            details.append({"id": cid, "locked": cid in locked, "count": len(events),
                            "events": events, "conditions": study["matrix"][cid],
                            "phases": dict(Counter(e["phase"] for e in events))})
    details.sort(key=lambda c: (-c["count"], c["id"]))
    return {"discovery": discovery, "validation": later, "locked": sorted(locked), "seen": seen,
            "expected": len(later) * len(study["matrix"]), "hits": hit, "missed": n_failed - hit,
            "false_alarms": fp, "guard_hits": guard_hit, "guard_missed": n_guard - guard_hit,
            "failures": n_failed, "guards": n_guard, "details": details}


def analyze(study):
    result = preflight(study)
    matrix = study["matrix"]
    raw = study["runs"]
    require(isinstance(raw, list) and raw, "缺少实验结果，只检查计划请用 preflight")
    names = _names([r["id"] for r in raw], "批次")
    by_id = dict(zip(names, raw))
    base = study["baseline"]
    require(base in names, "找不到指定的对照批次")
    discovery = _names(study["discovery"], "早期样本")
    require(discovery and discovery == names[:len(discovery)], "早期样本应为批次列表开头连续几项")
    summary = {k: _outcomes(run, matrix, study["required_checks"]) for k, run in by_id.items()}
    result["plan_ready"] = result.pop("ready")
    for target in result["coverage"]:
        matched = set(target["matched"])
        measured = {name: len(matched - set(s["missing"])) for name,s in summary.items()}
        target["measurements"] = measured
        target["measured_runs"] = sum(n > 0 for n in measured.values())
        target["measured"] = sum(measured.values())
        target["successes"] = target["measured"] - sum(len(set(s["failed"]) & matched) for s in summary.values())
        if matched and not target["measured"]:
            target["status"] = "有题未测"
        elif matched and target["measured"] < len(matched)*len(summary):
            target["status"] = "部分实测"
    for row in summary.values():
        row.update(_comparison(row, summary[base], result["coverage"]))
    issues = []
    for row in summary.values():
        if row["missing_checks"] or row["missing"]:
            issues.append(f"{row['id']} 缺少 {len(row['missing_checks'])} 项能力记录和 {len(row['missing'])} 条成绩")
    for c in result["coverage"]:
        if not c["matched"] or c["unknown"] or c["status"] in ("有题未测", "部分实测"):
            issues.append(f"{c['name']} 命中 {len(c['matched'])} 项，{len(c['unknown'])} 项条件不明")
    recurring = _recurring(study, by_id, summary, discovery)
    if not recurring["validation"]:
        issues.append("只有早期样本，未验证快速检查的漏报率")
    observations = study.get("observations", [])
    require(isinstance(observations, list) and all(_label(s) for s in observations), "补充观察需要单行文字")
    result.update(observations=observations, baseline=base, runs=summary, recurring=recurring, input_hash=digest(study),
                  total_cases=len(matrix), issues=issues)
    return result
