"""Offline reward ordering checks. No simulator, model loader or expression evaluation.

Supply a JSON list of samples to rank() or to this script. Each sample identifies
a run, suite, integer index, exact condition, boolean passed label, and features.
Measure features on the same pre-outcome window for all runs. Only the caller
can verify the provenance and units of precomputed features.
"""
from __future__ import annotations

import argparse
from collections import defaultdict
import json
import math
from numbers import Real
from pathlib import Path
import re
import sys

FEATURES = {
    "yaw_mae": "实际偏航角速度与指令的平均绝对误差（rad/s）",
    "vx_mae": "实际纵向速度与指令的平均绝对误差（m/s）",
    "joint_peak": "各帧最大关节跟踪误差的峰值（rad）",
    "tilt_mean": "机身倾角绝对值的均值（°）",
    "speed_xy_mean": "平面速率均值（m/s）",
    "yaw_abs_mean": "偏航角速度绝对值的均值（rad/s）",
}
VERDICTS = ("反例", "可研究", "证据不足")


def _require(ok, message):
    if not ok:
        raise ValueError(message)


def _number(x):
    _require(isinstance(x, Real) and not isinstance(x, bool), "数值必须是有限实数")
    try:
        x = float(x)
    except OverflowError as exc:
        raise ValueError("数值超出浮点数范围") from exc
    _require(math.isfinite(x), "数值必须是有限实数")
    return x


def _name(value):
    _require(isinstance(value, str) and value.strip() and value.isprintable(), "名称必须是非空单行文本")
    return value


def extract_features(columns: dict) -> dict:
    """Compute scalar proxies on one fixed window, after removing terminal frames."""
    required = ("vx", "vx_cmd", "w", "w_cmd", "error", "tilt", "speed_xy")
    _require(isinstance(columns, dict) and set(required) <= columns.keys(), "窗口缺少运动信号")
    signals = {k: [_number(v) for v in columns[k]] for k in required}
    n = len(signals["vx"])
    _require(n and all(len(x) == n for x in signals.values()), "窗口各列必须等长且非空")
    _require(min(signals["speed_xy"]) >= 0, "平面速率不能为负")

    def mean_abs(values):
        return _number(math.fsum(abs(v) for v in values) / n)

    def mae(key):
        return mean_abs(a - b for a, b in zip(signals[key], signals[key + "_cmd"]))

    return dict(yaw_mae=mae("w"), vx_mae=mae("vx"),
                joint_peak=max(map(abs, signals["error"])), tilt_mean=mean_abs(signals["tilt"]),
                speed_xy_mean=mean_abs(signals["speed_xy"]), yaw_abs_mean=mean_abs(signals["w"]))


def validate_config(config: dict) -> None:
    _require(isinstance(config, dict) and set(config) == {"window", "min_groups", "candidates"},
             "配置需要 window、min_groups 和 candidates")
    _name(config["window"])
    _require(type(config["min_groups"]) is int and config["min_groups"] >= 1, "最少工况数应为正整数")
    _require(isinstance(config["candidates"], list) and config["candidates"], "请至少指定一个奖励候选")
    seen, labels = set(), set()
    for c in config["candidates"]:
        _require(isinstance(c, dict) and set(c) == {"id", "label", "epsilon", "weights"},
                 "每个候选需要 id、label、epsilon 和 weights")
        cid = _name(c["id"])
        _require(re.fullmatch(r"[a-zA-Z0-9_-]+", cid) and cid not in seen, "候选标识重复或格式错误")
        seen.add(cid)
        label = " ".join(_name(c["label"]).split())
        _require(label not in labels, f"候选显示名重复 {label!r}")
        labels.add(label)
        _require(_number(c["epsilon"]) >= 0, "平局容差不能为负")
        weights = c["weights"]
        _require(isinstance(weights, dict) and weights and weights.keys() <= FEATURES.keys(),
                 "权重只能使用已定义的运动特征")
        numbers = [_number(w) for w in weights.values()]
        _require(any(numbers), "权重不能全为零")


def _prepare(sample, config):
    _require(isinstance(sample, dict), "样本需为对象")
    _require(sample.get("window", config["window"]) == config["window"], "样本与配置的测量窗口不一致")
    run = _name(sample["run"])
    suite = _name(sample["suite"])
    index = sample["index"]
    _require(type(index) is int and index >= 0, "样本序号应为非负整数")
    _require(type(sample["passed"]) is bool, "样本缺少布尔通过标签")
    condition = sample["condition"]
    _require(isinstance(condition, dict) and condition, "缺少配对工况")
    for k, v in condition.items():
        _name(k)
        if isinstance(v, str):
            _name(v)
        elif type(v) is not bool:
            _number(v)
    key = (suite, json.dumps(condition, sort_keys=True, ensure_ascii=False, allow_nan=False))
    features = sample["features"]
    _require(isinstance(features, dict) and features.keys() <= FEATURES.keys(), "存在未定义特征")
    values = {k: _number(v) for k, v in features.items()}
    _require(all(v >= 0 for v in values.values()), "误差和幅值不能为负")
    scores = {}
    for c in config["candidates"]:
        value = math.fsum(values[k] * w for k, w in c["weights"].items())
        _require(math.isfinite(value) and abs(value) <= sys.float_info.max / 2, "候选分值溢出")
        scores[c["id"]] = value
    return key, dict(run=run, index=index, passed=sample["passed"], scores=scores)


def _compare(candidate, groups, minimum, complete):
    cid = candidate["id"]
    eps = candidate["epsilon"]
    by_group, worst = [], None
    for group in groups:
        better = worse = ties = 0
        for good in group["passed"]:
            for bad in group["failed"]:
                success_score = good["scores"][cid]
                failure_score = bad["scores"][cid]
                delta = success_score - failure_score
                if delta > eps:
                    better += 1
                elif delta < -eps:
                    worse += 1
                else:
                    ties += 1
                if worst is None or delta < worst["delta"]:
                    worst = dict(suite=group["suite"], condition=group["condition"], delta=delta,
                                 passed_run=good["run"], failed_run=bad["run"],
                                 passed_index=good["index"], failed_index=bad["index"],
                                 passed_score=success_score, failed_score=failure_score)
        by_group.append(dict(group=group["id"], better=better, worse=worse, ties=ties,
                             win_rate=better / (better + worse + ties)))
    counts = {k: sum(g[k] for g in by_group) for k in ("better", "worse", "ties")}
    rate = math.fsum(g["win_rate"] for g in by_group) / len(groups) if groups else None
    if counts["worse"]:
        verdict, reason = "反例", "至少一对给失败轨迹的分数更高"
    elif not complete:
        verdict, reason = "证据不足", "样本未核全或没有可用配对"
    elif len(groups) < minimum:
        verdict, reason = "证据不足", f"可比工况少于 {minimum} 个"
    elif counts["ties"]:
        verdict, reason = "证据不足", "存在未能区分成败的平局"
    else:
        verdict, reason = "可研究", "当前配对中成功轨迹均得分更高"
    return dict(**candidate, **counts, verdict=verdict, reason=reason, group_win_rate=rate,
                worst_pair=worst, by_group=by_group)


def _coverage_issues(buckets):
    """Check the observed matrix. A local index can differ but must not be reused ambiguously."""
    runs, indexed, conflicts = set(), {}, set()
    observed = 0
    for (suite, condition), rows in buckets.items():
        runs.update(rows)
        observed += len(rows)
        for row in rows.values():
            key = (suite, row["index"])
            if indexed.setdefault(key, condition) != condition:
                conflicts.add(key)
    if conflicts:
        suite, number = min(conflicts)
        yield f"跨批次发现 {len(conflicts)} 处同套件同序号工况冲突，首处为 {suite} #{number}"
    missing = len(runs) * len(buckets) - observed
    if missing:
        for (suite, _), rows in buckets.items():
            if len(rows) < len(runs):
                absent = min(runs - rows.keys())
                reference = min(rows)
                index = rows[reference]["index"]
                yield (f"按已出现的批次和工况并集核对，缺少 {missing} 个批次与工况组合。"
                       f"例如 {absent} 缺少与 {reference} 的 {suite} #{index} 相同的工况")
                break


def rank(samples: list[dict], config: dict, *, issues=()) -> dict:
    """Compare every success/failure pair within exactly matching suite and condition."""
    validate_config(config)
    _require(isinstance(samples, list), "输入必须是样本数组")
    problems = list(issues)
    buckets, seen = defaultdict(dict), set()
    for i, sample in enumerate(samples):
        try:
            key, row = _prepare(sample, config)
            identity = (key[0], row["run"], row["index"])
            _require(identity not in seen and row["run"] not in buckets[key], "同工况重复批次或序号重复")
            seen.add(identity)
            buckets[key][row["run"]] = row
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            problems.append(f"样本 {i} 已排除，缺字段或数据无效（{exc}）")

    problems.extend(_coverage_issues(buckets))
    groups = []
    for (suite, condition), rows in buckets.items():
        good = [r for r in rows.values() if r["passed"]]
        bad = [r for r in rows.values() if not r["passed"]]
        if good and bad:
            groups.append(dict(id=len(groups), suite=suite, condition=json.loads(condition),
                               passed=good, failed=bad, pairs=len(good) * len(bad)))
    if not groups:
        problems.append("无同工况的成功和失败配对，不能判断候选方向")
    results = [_compare(c, groups, config["min_groups"], not problems) for c in config["candidates"]]
    summary = dict(traces=len(seen), groups=len(buckets), matched_groups=len(groups),
                   pairs=sum(g["pairs"] for g in groups),
                   counts={v: sum(r["verdict"] == v for r in results) for v in VERDICTS})
    return dict(window=config["window"], min_groups=config["min_groups"], summary=summary,
                candidates=results, groups=groups, issues=problems)


def _md(value):
    return re.sub(r"[\\&<>|!\[\]*]", lambda m: f"&#{ord(m[0])};", str(value))


def render(data: dict) -> str:
    s = data["summary"]
    lines = [
        "## 离线奖励筛选", "",
        f"窗口 {_md(data['window'])}，可用 {s['traces']} 条轨迹，覆盖 {s['groups']} 个工况。"
        f"其中 {s['matched_groups']} 个工况有成败对照，共 {s['pairs']} 对。",
        "",
        "只比较同套件、工况字段和值完全相同的不同批次。每个成功样本与每个失败样本各比一次。"
        "成功得分更高的比例先按工况分别计算，再对工况取平均。重复使用的轨迹不能当成独立试验。",
        "",
        "同工况的序号可以不同。同套件同序号若指向不同工况，或某批次缺少已出现的工况，就不能判为可研究。"
        "单独使用样本数组无法发现整批遗漏或所有批次都缺失的工况，需另核对计划表。",
        "",
        "分数为运动特征的加权和。分差绝对值不超过候选容差算平局。失败得分高出容差就记反例。"
        f"资料完整、至少 {data['min_groups']} 个可比工况且每对都正确时才列为可研究，其余为证据不足。",
        "",
        "| 候选 | 计分式 | 平局容差 | 成功更高 | 失败更高 | 平局 | 工况等权正确率 | 判断 |",
        "|---|---|---:|---:|---:|---:|---:|---|",
    ]
    for c in data["candidates"]:
        rate = "—" if c["group_win_rate"] is None else f"{c['group_win_rate']:.1%}"
        formula = " ".join(f"{w:+g}×{k}" for k, w in c["weights"].items())
        lines.append(f"| {_md(c['label'])} | {formula} | {c['epsilon']:g} | {c['better']} | {c['worse']} "
                     f"| {c['ties']} | {rate} | {c['verdict']} |")
    used = dict.fromkeys(k for c in data["candidates"] for k in c["weights"])
    lines.extend(["", "。".join(f"{k} 表示{FEATURES[k]}" for k in used) + "。"])
    lines.append("")
    for c in data["candidates"]:
        if c["verdict"] == "证据不足":
            lines.append(f"- {_md(c['label'])}的{c['reason']}。")
        elif c["worse"]:
            p = c["worst_pair"]
            lines.append(f"- {_md(c['label'])}在 {_md(p['suite'])} 的最大倒序来自"
                         f"成功 {_md(p['passed_run'])} #{p['passed_index']}（{p['passed_score']:.6g}）和"
                         f"失败 {_md(p['failed_run'])} #{p['failed_index']}（{p['failed_score']:.6g}）。")
    lines.extend(f"- {_md(issue)}" for issue in data["issues"])
    lines.extend(["", "通过标签只用于配对。提供预计算特征者需核实信号来源、单位和窗口，排除故障帧及事后结果。"
                  "筛选只能检查现有样本的排序。反例不能证明训练有害，正序也不能证明训练会提速或部署安全。"])
    return "\n".join(lines) + "\n"


def _load_json(path):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            _require(key not in result, f"{path.name} 的 JSON 键重复 {key!r}")
            result[key] = value
        return result

    def invalid_constant(name):
        raise ValueError(f"{path.name} 含非有限数 {name}")

    return json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=unique,
                      parse_constant=invalid_constant)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="按相同工况离线检查奖励候选的排序方向")
    parser.add_argument("samples", type=Path, help="含测量特征的 JSON 样本数组")
    parser.add_argument("--config", type=Path, required=True, help="候选权重 JSON 配置")
    parser.add_argument("--json", action="store_true", help="输出结构化结果")
    args = parser.parse_args()
    try:
        records = _load_json(args.samples)
        config = _load_json(args.config)
        data = rank(records, config)
        print(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2) if args.json else render(data))
    except (OSError, ValueError, OverflowError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
