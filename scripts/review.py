"""Embodied RL, offline review. JSON in, reports and optionally a local ledger out."""
from __future__ import annotations

import argparse
import html
import json
import os
from pathlib import Path
import sys
from datetime import datetime, timezone

import screen
from study import analyze, digest, loads, preflight, require

VERSION = "1.0.0"
ROOT = Path(__file__).resolve().parents[1]


def encode(obj, *, pretty=False):
    return json.dumps(obj, indent=2 if pretty else None, ensure_ascii=False, allow_nan=False)


def read_json(file):
    return loads(Path(file).read_text(encoding="utf-8-sig"))


def rank_window(study, block):
    """Keep feature records and labels tied to the declared run and test."""
    samples, config = block["samples"], block["config"]
    rows = {r["id"]: r["results"] for r in study["runs"]}
    eligible = {(name, cid) for name, run in rows.items() for cid, r in run.items() if r is not None}
    omitted, used = [], set()
    for row in block.get("exclusions", []):
        key = (row["run"], row["case"])
        require(key in eligible and key not in used and isinstance(row["reason"], str)
                and row["reason"].strip(), "窗口排除记录无效")
        used.add(key)
        omitted.append(row)
    for row in samples:
        cid = str(row["suite"]) + ":" + str(row["index"])
        require(row.get("case", cid) == cid, f"工况编号与套件或索引不符 {cid}")
        key = (row["run"], cid)
        require(key in eligible and key not in used, f"样本不在工况表中，或重复 {key}")
        require(rows[key[0]][cid]["passed"] is row["passed"], f"标签与验收冲突 {key}")
        require(digest(study["matrix"][cid]) == digest(row["condition"]), f"样本工况不符 {key}")
        used.add(key)
    issues = []
    if omitted:
        issues.append(f"该窗口排除了 {len(omitted)} 条，不能把剩余样本的正序外推到全集")
    if eligible - used:
        issues.append(f"有 {len(eligible - used)} 条样本未解释缺失")
    if len(eligible) < len(rows) * len(study["matrix"]):
        issues.append("有批次未完成全部工况")
    result = screen.rank(samples, config, issues=issues)
    result["excluded"] = omitted
    return result


def evaluate(study):
    result = analyze(study)
    result["version"] = VERSION
    result["screens"] = [rank_window(study, block) for block in study.get("windows", [])]
    names = [b["window"] for b in result["screens"]]
    require(len(names) == len(set(names)), "筛选窗口重名")
    result["actions"] = recommendations(result)
    return result


def recommendations(result):
    actions = []
    missing = [c["name"] for c in result["coverage"] if not c["matched"]]
    if missing:
        actions.append("先给「" + "、".join(missing) + "」补直接测评，旧成绩只能作迁移或回归证据。")
    if any(t["status"] in ("有题未测", "部分实测") for t in result["coverage"]):
        actions.append("专项已有计划但成绩不齐。先核对配对记录，不能把列入计划当成已经测过。")
    if any(row["missing"] or row["missing_checks"] for row in result["runs"].values()):
        actions.append("补齐缺项或重建证据对应关系。缺测不能算通过。")
    r = result["recurring"]
    if r["locked"]:
        actions.append(f"把早期样本共同未过的 {len(r['locked'])} 项作为快速检查，保留完整复测和未参与选型的新工况。")
    if any(row["new_guards"] for row in result["runs"].values()):
        actions.append("出现新的保护触发。对齐首个异常帧，分别核对输入变化、反馈、动作和保护条件。保留原保护阈值。")
    if any(c["worse"] for screen_result in result["screens"] for c in screen_result["candidates"]):
        actions.append("候选存在失败得分更高的反例。先查反例的时间窗与运动状态，再判断是否保留该项。")
    if any(row["status"] == "值得独立复测" for row in result["runs"].values()):
        actions.append("从同一起点、同预算、不同随机种子做独立复核，记录旧能力与针对性目标。")
    if not actions:
        actions.append("对照相同起点的物理指标，确认目标改善能否在独立样本复现。")
    return actions


def record(result):
    r = result["recurring"]
    core = dict(version=result["version"], project=result["project"], input_hash=result["input_hash"],
                matrix_hash=result["matrix_hash"], baseline=result["baseline"],
                outcomes={k: row["status"] for k, row in result["runs"].items()},
                changes={k:{field:s[field] for field in ("lost","gained","failed_checks","missing_checks","new_guards")}
                         for k,s in result["runs"].items()},
                observations=result.get("observations",[]),
                coverage={c["name"]: len(c["matched"]) for c in result["coverage"]},
                recurring=[{"case": c["id"], "count": c["count"], "phase": list(c["phases"])}
                           for c in r["details"] if c["locked"]],
                validation=dict(hits=r["hits"], misses=r["missed"], missed_guards=r["guard_missed"]),
                screening={s["window"]: {c["id"]: [c["label"],c["verdict"]] for c in s["candidates"]}
                           for s in result["screens"]}, actions=result["actions"])
    return {"id": digest(core), "utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), **core}


def read_memory(path):
    if not path.exists():
        return []
    rows = []
    for i, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        if not line.strip():
            continue
        item = loads(line)
        require(isinstance(item, dict) and "id" in item and
                item["id"] == digest({k: v for k, v in item.items() if k not in ("id", "utc")}),
                f"经验库第 {i} 行摘要不符，请先保留原件再核实")
        rows.append(item)
    return rows


def remember(path, item):
    """One local writer; preserve earlier records and deduplicate repeated reviews."""
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    with lock.open("x", encoding="utf-8") as f:
        f.write(str(os.getpid()))
    try:
        history = read_memory(path)
        old = next((r for r in history if r["id"] == item["id"]), None)
        if old:
            return old, False
        prefix = ""
        if path.exists() and path.stat().st_size:
            with path.open("rb") as src:
                src.seek(-1, 2)
                if src.read(1) != b"\n":
                    prefix = "\n"
        with path.open("a", encoding="utf-8", newline="\n") as f:
            f.write(prefix + encode(item) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return item, True
    finally:
        lock.unlink()


def md(s):
    safe = html.escape(str(s)).replace("\n", " ")
    return "".join(f"&#{ord(c)};" if c in "|[]!*\\`" else c for c in safe)


def coverage_md(result):
    lines = ["## 专项覆盖", "", "| 目标 | 命中 / 计划 | 条件未知 | 实测批次 | 通过 / 实测条数 | 结论 |", "|---|---:|---:|---:|---:|---|"]
    for c in result["coverage"]:
        count = str(c["measured_runs"]) if "measured_runs" in c else "—"
        passed = f"{c['successes']}/{c['measured']}" if c.get("measured") else "—"
        lines.append(f"| {md(c['name'])} | {len(c['matched'])}/{c['total']} | {len(c['unknown'])} | {count} | {passed} | {c['status']} |")
    lines.extend(["", "覆盖只检查约定的指令和测试条件。必须再看执行记录和实际行为。"])
    return "\n".join(lines)


def report_md(result):
    rr = result["recurring"]
    lines = [f"# {md(result['project'])} · 离线复盘", "", "独立对照为 " + md(result["baseline"])
             + "。所有比较都来自保存的试次。未运行仿真、训练或硬件。", "", "## 下一步", ""]
    lines.extend(f"- {md(x)}" for x in result["actions"])
    if result.get("observations"):
        lines += ["","## 归档适配器补充观察",""] + [f"- {md(x)}" for x in result["observations"]]
    lines.extend(["", coverage_md(result), "", "## 同场比较", "",
                  "| 批次 | 通过 / 计划 | 缺测 | 保护 | 失去 / 新增通过 | 新增保护 | 判断 |",
                  "|---|---:|---:|---:|---:|---:|---|"])
    for name, s in result["runs"].items():
        lines.append(f"| {md(name)} | {s['passed']}/{result['total_cases']} | {len(s['missing'])} | "
                     f"{len(s['guards'])} | {len(s['lost'])} / {len(s['gained'])} | {len(s['new_guards'])} | {s['status']} |")
    lines += ["", "保护计发生保护的试次。新增与失去都相对指定基准，在双方有结果的同一工况上逐项计算。"]
    for name, s in result["runs"].items():
        for field, label in [("failed_checks", "未通过"), ("missing_checks", "缺少"), ("new_guards", "新增保护")]:
            if s[field]:
                lines.append(f"- {md(name)} {label} " + md("、".join(s[field])))
    lines += ["", "## 快速检查能发现什么", "",
              f"只取 {md('、'.join(rr['discovery']))} 共同失败的 {len(rr['locked'])} 项。"
              f"后续取得 {rr['seen']}/{rr['expected']} 条成绩，命中 {rr['hits']}/{rr['failures']} 次失败，"
              f"漏 {rr['missed']} 次，含 {rr['guard_missed']} 次保护。误报 {rr['false_alarms']} 次。"
              "这是历史回查，同源模型会重复遇到相同工况。", "",
              "| 工况 | 失败次数 | 快查 | 阶段 | 首个记录的现象 |", "|---|---:|---|---|---|"]
    for c in rr["details"]:
        lines.append(f"| {md(c['id'])} | {c['count']} | {'是' if c['locked'] else '否'} | "
                     f"{md('、'.join(c['phases']))} | {md(c['events'][0]['reason'])} |")
    for block in result["screens"]:
        lines += ["", screen.render(block), f"已说明排除 {len(block['excluded'])} 条。"]
    if result["issues"]:
        lines += ["", "## 证据缺口", ""] + [f"- {md(s)}" for s in result["issues"]]
    lines += ["", "## 复核信息", "", f"输入摘要 \x60{result['input_hash']}\x60。",
              "全量逐项比较见 [review.json](review.json)。没有以总奖励替代独立验收。"]
    return "\n".join(lines) + "\n"


def render_html(result):
    template = (ROOT / "assets" / "review.html").read_text(encoding="utf-8")
    payload = encode(result).replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    return template.replace("/*REPORT_JSON*/", payload)


def write_bundle(result, out, ledger=None, html_file=None):
    out = Path(out).resolve()
    require(not out.exists(), "输出目录已经存在，请指定新的目录")
    if ledger:
        ledger = Path(ledger).resolve()
        require(ledger.suffix == ".jsonl" and not ledger.is_relative_to(out), "共享经验库应为报告目录外的 .jsonl 文件")
        read_memory(ledger)
    if html_file:
        html_file = Path(html_file).resolve()
        require(not html_file.exists() and html_file.suffix.lower() == ".html", "请指定未使用的 HTML 路径")
    summary, webpage = report_md(result), render_html(result)
    payload = encode(result, pretty=True)
    out.mkdir(parents=True)
    (out / "review.json").write_text(payload + "\n", encoding="utf-8")
    (out / "review.md").write_text(summary, encoding="utf-8")
    destination = html_file if html_file else out / "review.html"
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as f:
        f.write(webpage)
    item = record(result)
    if ledger:
        item, _ = remember(ledger, item)
    (out / "memory.jsonl").write_text(encode(item) + "\n", encoding="utf-8")
    return destination


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description="Embodied RL • offline evidence review")
    modes = ap.add_subparsers(dest="mode", required=True)
    p = modes.add_parser("preflight", help="check planned coverage only")
    p.add_argument("input", type=Path)
    p = modes.add_parser("audit", help="compare recorded outcomes and reward proxies")
    p.add_argument("input", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--memory", type=Path)
    p.add_argument("--html", type=Path)
    p = modes.add_parser("recall", help="search a local JSONL ledger")
    p.add_argument("ledger", type=Path)
    p.add_argument("query", nargs="?", default="")
    p.add_argument("--project")
    args = ap.parse_args(argv)
    try:
        if args.mode == "recall":
            require(args.ledger.is_file(), "找不到经验库")
            for entry in read_memory(args.ledger):
                if (not args.project or entry["project"] == args.project) and args.query.casefold() in encode(entry).casefold():
                    print(encode(entry, pretty=True))
            return 0
        study = read_json(args.input)
        if args.mode == "preflight":
            result = preflight(study)
            print(coverage_md(result))
            return 0 if result["ready"] else 3
        result = evaluate(study)
        destination = write_bundle(result, args.out, args.memory, args.html)
        print(coverage_md(result))
        print("\n".join(result["actions"]))
        print(destination)
        return 0
    except (ValueError, OSError, TypeError, AttributeError, KeyError, OverflowError) as exc:
        print(f"无法完成复核 — {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
