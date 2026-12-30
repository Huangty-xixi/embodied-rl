"""V3 · offline only, Python 3.10+."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

import motion
from trend import assess, need, SIGNALS, CHECKS


def _unique(pairs):
    data={}
    for k,v in pairs:
        need(k not in data, f"重复字段 {k}")
        data[k]=v
    return data


def read(path):
    def bad(value):
        raise ValueError("非法数值 "+value)
    return json.loads(Path(path).read_text(encoding="utf-8-sig"),object_pairs_hook=_unique,parse_constant=bad)


def save(path,obj):
    Path(path).write_text(json.dumps(obj,allow_nan=False,ensure_ascii=False,indent=2)+"\n",encoding="utf8")


def _commands(frames):
    start=frames[0]["t"]
    return [(p["t"]-start,p.get("cmd_vx_m_s"),p.get("cmd_wz_rad_s")) for p in frames]


def _aligned(a,b):
    return len(a)==len(b) and all(
        x==y or (x is not None and y is not None and abs(x-y)<=1e-6)
        for left,right in zip(a,b) for x,y in zip(left,right))


def prepare(study,through=None):
    # Exclude later checkpoints before any evaluation, reference selection or comparison.
    fixed={k:v for k,v in study.items() if k!="points"}
    if through is not None and (fixed.get("capability") or {}).get("available_at",0)>through:
        fixed.pop("capability",None)
    if through is not None:
        # Free-form caveats may describe the last point in a retrospective dataset.
        fixed["limits"]=["分段复核已隐藏整批事后说明。解读前另核对测评口径与适用范围。"]
    fixed["points"]=[]
    traces=[]
    windows={}
    mode=None
    for point in study["points"]:
        if through is not None and point["step"]>through:
            continue
        p={k:v for k,v in point.items() if k!="traces"}
        need(not ("traces" in point and "cases" in point),"同一保存点只输入 traces 或 cases")
        if mode is None:
            mode="traces" in point
        need(mode==("traces" in point),"同一组不能混合动作时序与汇总指标")
        if "traces" in point:
            p["cases"]={}
            for cid,data in point["traces"].items():
                need("thresholds" not in data,"逐例不能改识别条件，请用全组 thresholds")
                report=motion.summarize({**data,"thresholds":study.get("thresholds",{})})
                commands=_commands(data["frames"])
                duration,ref,world=windows.setdefault(cid,(report["duration_s"],commands,report["world_checked"]))
                report["matched_foot_frames"]=world==report["world_checked"]
                report["matched_duration"]=abs(duration-report["duration_s"])<=1e-6
                report["matched_commands_and_time"]=_aligned(ref,commands)
                traces.append({"step":p["step"],"case":cid,**report})
                values=report["metrics"]
                p["cases"][cid]={k:values.get(k) for k in study["metrics"]}
                if (report["quality"]=="gap_or_short" or not report["matched_duration"]
                        or not report["matched_commands_and_time"] or not report["matched_foot_frames"]):
                    p["comparable"]=False
        fixed["points"].append(p)
    return fixed,traces


def review_one(study,through=None):
    s,traces=prepare(study,through)
    r=assess(s)
    if traces:
        r["traces"]=traces
    warnings=[]
    cap=s.get("capability")
    if cap and cap["available_at"]<=s["points"][-1]["step"]:
        for field,part in (("leg_trainable","腿"),("wheel_trainable","轮")):
            if cap.get(field) is False:
                warnings.append({"step":cap["available_at"],"field":field,
                                 "message":f"同输入下不能直接学习新{part}目标。若只练其他部分，不据此判失败。",
                                 "evidence":cap["evidence"],"sources":cap["sources"]})
    r["capability_checks"]=warnings
    return r


def evaluate(data,through=None):
    need(data.get("schema")==3,"需要 schema 3")
    studies=data["studies"]
    need(isinstance(studies,list) and studies,"缺少实验序列")
    need(len({s["id"] for s in studies})==len(studies),"实验编号重复")
    result=[]
    for s in studies:
        if through is not None and not any(p["step"]<=through for p in s["points"]):
            continue
        result.append(review_one(s,through))
    need(result,"截止轮次前没有可用数据")
    return {"schema":3,"through":through,"studies":result}


def print_report(data):
    lines=["# 训练动作离线评审","",
        "每个点只和同组第一份记录比较。正反馈表示该时点目标有改善且未检出所列退步。"
        "保护、终止和实机安全仍须单独确认。单个保存点不能说明趋势。",""]
    for s in data["studies"]:
        lines += [f"## {s['version']} · {s['title']}", "", s["goal"],"",s["protocol"],""]
        for w in s.get("capability_checks",[]):
            lines += [f"- 第 {w['step']} 轮已有结构证据。{w['message']} {w['evidence']}"]
        for row in s["timeline"]:
            names=lambda k:"、".join(s["metrics"][a]["name"] for a in row.get(k,[]))
            bits=[f"第 {row['step']} 轮 {row['label']}，{SIGNALS[row['signal']]}"]
            if row["signal"] not in ("unknown","proxy"):
                if names("gains"):
                    bits.append("改善项为"+names("gains"))
                if names("risks"):
                    bits.append("退步项为"+names("risks"))
            if row["positive_streak"]>=2:
                bits.append(f"连续 {row['positive_streak']} 个保存点优于起始值")
            if row.get("previous_losses"):
                bits.append("比上一点退步的是"+names("previous_losses"))
            bits.append(row["advice"])
            lines.append("- "+"，".join(bits))
            if row["signal"] in ("advance","trade","risk"):
                for k in [*row["gains"],*row["risks"]]:
                    v=row["metrics"][k]
                    spec=s["metrics"][k]
                    if spec.get("binary"):
                        values=f"{v['before_count']}/{v['n']} → {v['after_count']}/{v['n']}"
                    else:
                        values=f"{v['n']} 题均值 {v['before']:.4g} → {v['after']:.4g} {spec['unit']}"
                    extra=""
                    if k in row["risks"]:
                        worst=v["worst"]
                        extra=(f"。退步 {len(v['lost'])} 题，变化最大的一题为 {worst['case']}"
                               f"（{worst['before']:.4g} → {worst['after']:.4g}）")
                    lines.append(f"  - {spec['name']}，{values}{extra}")
        b=s["backtest"]
        if s.get("family")!="proxy":
            lines += ["","末点核对结果为"+CHECKS[b["check"]] + "。"]
        if "first_step" in b:
            lines += ["",f"事后核对，首次信号比末点早 {b['lead']} 轮，"
                      f"同工况同指标仍退步 {b['n_same']}/{b['n_first']} 项。"]
            if b.get("unresolved_metrics"):
                lines.append("末点缺测，无法判定恢复的指标包括 "+
                             "、".join(s["metrics"][k]["name"] for k in b["unresolved_metrics"])+"。")
        lines += ["",*["- "+x for x in s.get("limits",[])],""]
    return "\n".join(lines)


def action_text(kind,out):
    if kind=="actions":
        return (f"# 相同输入下的输出对比\n\n共 {out['frames']} 帧，绝对容差 {out['atol']}。"
                f"腿目标有 {out['leg_changed']} 帧改变，轮目标有 {out['wheel_changed']} 帧改变。"
                "相同输出不证明网络被冻结，需另查参数和结构。\n")
    contact=out["contact"]
    states={"unknown":"缺少可靠的换步证据","alternating":"观察到不同腿先后换位",
            "reposition":"观察到单次或未形成交替的换位","no_step":"未检出满足条件的换步",
            "unload_only":"观察到卸载，未证实换步","lift_only":"观察到抬高，未证实换步"}
    lines=["# 动作证据","",f"{out['frames']} 帧，时长 {out['duration_s']:.3f} 秒。"
           f"{states[contact['state']]}。"]
    if out["missing_for_steps"]:
        lines.append("缺测项包括 "+"、".join(out["missing_for_steps"])+"。")
    if out["quality"]=="gap_or_short":
        lines.append("时长不足或采样间隔过大，暂停判定。")
    m=out["metrics"]
    if "lift_diagonal_run" in m:
        lines.append(f"只看持续离地且另有轮承重，两对对角腿最长轮流抬起 {m['lift_diagonal_run']} 组，"
                     f"纯左右侧最长轮流抬起 {m['lift_side_run']} 组。这里还没有检查落地换位。")
        if m["lift_diagonal_run"]>=4 and m.get("diagonal_run",0)<4:
            lines.append("有交替抬腿节奏，完整对角换位证据不足。请分开核对起落承重、位移和时窗边界。")
    if "steps" in m:
        lifts=contact["simultaneous_lifts"]
        frame="机身与世界坐标均复核" if contact["world_checked"] else "仅核对机身坐标"
        lines.extend(["", f"单轮换位 {m['steps']} 次，其中 {m['recovered_steps']} 次跨过了短暂接触抖动。"
                      f"承重稳定后仍保留位移的有 {m['retained_steps']} 次。{frame}。",
                      f"左前和右后同时抬起 {len(lifts['FL+RR'])} 次，右前和左后 {len(lifts['FR+RL'])} 次。"
                      "同步抬起单独统计，不等同于完成两次交替。",
                      f"连续左右换位最长 {m['side_run']} 组，连续对角换位最长 {m['diagonal_run']} 组。"
                      +("检测到至少四组连续交替。" if m["repeated_alternation"] else "未达到连续四组交替。"),
                      f"前腿单独看最长 {m['front_run']} 组，后腿单独看最长 {m['rear_run']} 组。"
                      "前后腿分开统计时允许另一端同时动，不计作整车交替。",
                      "另查实际偏航、漂移和左右方向，才能评估转弯。",""])
    for event in contact.get("events",[]):
        lines.append(f"- {event['leg']} 在 {event['begin_s']:.3f} 秒开始卸载，"
                     f"离地且卸载 {event['lift_ms']:.1f} 毫秒，换位 {event['shift_mm']:.1f} 毫米。")
    lines += ["","逐项数值的单位见字段名。",""]
    lines.extend(f"- {key} · {x:.5g}" for key,x in out["metrics"].items())
    return "\n".join(lines)+"\n"


def main():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd", required=True)
    for mode in ("history","trace","actions"):
        arg=sub.add_parser(mode)
        arg.add_argument("input",type=Path)
        arg.add_argument("--out",type=Path,required=True,help="new output directory")
        if mode=="history":
            arg.add_argument("--through",type=int,help="only checkpoints at or before this step")
            arg.add_argument("--study",help="only this study id, e.g. one recipe and one task")
    args=p.parse_args()
    data=read(args.input)
    need(isinstance(data,dict),"根节点应为 JSON 对象")
    if args.cmd=="history":
        if args.study is not None:
            data["studies"]=[s for s in data["studies"] if s["id"]==args.study]
            need(len(data["studies"])==1,"请指定一个已有且唯一的实验编号")
        out=evaluate(data,args.through)
    elif args.cmd=="trace":
        out=motion.summarize(data)
    else:
        need(data.get("same_inputs") is True and data.get("same_units") is True,
             "必须核对输入、关节顺序和动作单位一致")
        out=motion.paired_actions(data["before"],data["after"],atol=data.get("atol",3e-6))
    args.out.mkdir(parents=True,exist_ok=False)
    save(args.out/"review.json",out)
    md=print_report(out) if args.cmd=="history" else action_text(args.cmd,out)
    (args.out/"review.md").write_text(md,encoding="utf8")
    print(args.out/"review.json")


if __name__=="__main__":
    try:
        main()
    except (ValueError,KeyError,TypeError,OSError,IndexError,OverflowError,AttributeError) as e:
        print(f"未完成离线核验 · {e}",file=sys.stderr)
        sys.exit(2)
