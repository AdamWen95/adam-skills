"""Usage: python scripts/mix.py path/to/project plan|titles|analyze|build."""
import argparse
from datetime import datetime
import logging
import sys
sys.dont_write_bytecode = True
import numpy as np
from core import Project, save
from picture import encoder, titles, render, check_reel
from sound import analyze, prepare, assemble, master
from verify import inspect_video
from relay_video import export_srt


def trial_pair(p,tracks,enc,folder):
    # Pick the most conspicuous level/transient mismatch unless a director specified a pair.
    scores=assemble(p.stages,tracks,["dip"]*len(p.stages))[2]
    idx=int(p.cfg.get("trial_cut",np.argmax(scores)+1))-1
    if not 0<=idx<len(p.stages)-1:
        raise ValueError("trial_cut 超出有效切点")
    a,b=p.stages[idx:idx+2]
    side1=min(18,a["end"]-a["start"])
    side2=min(36-side1,b["end"]-b["start"])
    side1=min(36-side2,a["end"]-a["start"])
    if side1+side2<30:
        raise ValueError("请指定相邻可用片段合计至少 30 秒的试接点")
    stages=[dict(a,start=a["end"]-side1),dict(b,end=b["start"]+side2)]
    results={}
    for method in ["dip","overlap"]:
        sub=folder/method; sub.mkdir()
        arr,methods,risk,cuts=assemble(stages,tracks,[method])
        wav=master(p,arr,sub)
        dst=sub/("试接_"+method+".mp4")
        offset=sum(s["end"]-s["start"] for s in p.stages[:idx+1])-side1
        render(p,stages,wav,dst,sub,enc,trial=True,lyric_offset=offset)
        report=inspect_video(p,dst,side1+side2,cuts,wav)
        results[method]={"first":a["id"],"second":b["id"],"method":methods[0],"risk":risk[0],"qc":report}
    # Only use an overlap on an explicitly verified vocal-free interval.
    selected="dip"
    if a.get("instrumental") and results["overlap"]["risk"]<results["dip"]["risk"]:
        selected="overlap"
    if a.get("auditioned") in ("dip","overlap"):
        selected=a["auditioned"]
    basis="按工程中审听后的选择执行" if "auditioned" in a else "瞬态和能量连续性，仍需要审听"
    save(folder/"trial.json",{"results":results,"suggestion":selected,"basis":basis})
    return idx,selected


def build(p):
    if p.cfg.get("join_plan"):
        raise ValueError("本项目有独立分轨剪辑，请使用本项目 edit/render.py，避免常规导出遗漏分轨过渡")
    p.inspect()
    enc=encoder()
    work=p.cache/p.stamp; work.mkdir()
    tests=p.tests/p.stamp; tests.mkdir()
    tracks,levels=prepare(p)
    idx,suggestion=trial_pair(p,tracks,enc,tests)
    choices=[s.get("auditioned","overlap" if s.get("instrumental") else "dip") for s in p.stages[:-1]]
    choices[idx]=suggestion
    arr,methods,risks,cuts=assemble(p.stages,tracks,choices)
    del tracks
    duration=p.timeline(work/"timeline.csv",methods=methods)
    video=work/p.master_name
    check=work/p.review_name
    for headroom in [-2.,-3.]:
        wav=master(p,arr,work,headroom)
        render(p,p.stages,wav,video,work,enc)
        qc=inspect_video(p,video,duration,cuts,wav)
        if qc["tp"]<=-1:
            break
    if qc["tp"]>-1 or not -16<=qc["i"]<=-14:
        save(work/"failed-audio.json",qc)
        raise ValueError("编码后峰值或响度超限，已保留中间结果供排查")
    check_reel(p,video,cuts,check,work,enc)
    cq=inspect_video(p,check,10*len(cuts),[5+10*i for i in range(len(cuts))],measure=False)
    report={"timestamp":datetime.now().isoformat(),"encoder":enc[1],"levels":levels,
            "cuts":list(cuts),"master":qc,"review":cq,"risks":risks,
            "status":"技术检查完成，待人工审听与核对口型", "config":p.cfg}
    save(work/"quality.json",report)
    dest=p.output/p.stamp; dest.mkdir()
    for path in [video,check,work/"timeline.csv",work/"quality.json"]:
        path.rename(dest/path.name)
    if p.cfg.get("lyric_file"):
        export_srt(p,dest/(p.name+"_繁體歌詞.srt"))
    return dest


def main():
    ap=argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("--config")
    ap.add_argument("command",choices=["titles","plan","analyze","build","all"])
    args=ap.parse_args()
    p=Project(args.project,args.config)
    if p.cfg.get("choruses"):
        raise ValueError("分屏合唱请用 live_mix.py 的 check、listen --chorus 和 finish，批次入口不处理声部。")
    if args.command=="plan":
        dest=p.root/"timeline.csv"
        if (p.output/"timeline.csv").exists():
            dest=p.analysis/"draft.csv"
        print("选段合计（秒）",p.timeline(dest,True),dest)
        print("缺少本地原片",p.inspect(False))
    if args.command=="titles":
        print(titles(p,encoder()))
    if args.command in ["analyze","all"]:
        p.inspect()
        print(analyze(p))
    if args.command in ["build","all"]:
        print(build(p))


if __name__=="__main__":
    try:
        main()
    except Exception as exc:
        logging.exception("失败")
        raise SystemExit(str(exc)) from exc
