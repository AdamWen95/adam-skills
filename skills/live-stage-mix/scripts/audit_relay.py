"""Test both sides and all intermediate images of each relay dissolve."""
from pathlib import Path
from datetime import datetime
import argparse
import json
import numpy as np
import sys
sys.dont_write_bytecode = True
from audit_cuts import frames, mono, ncc, window, sound_match, compare_title
from core import Project, media, project_path, save
from relay_video import read_lines,spans


def audit_captions(p,film):
    lines=read_lines(p)
    if not lines:
        # A film without a lyric track has no cue frames to sample.
        return {"line_count":0,"midpoint_visible":0,"status":"not_requested"}
    frames_at={round((a+b)*p.fps/2):i for i,(a,b,_) in enumerate(lines)}
    if len(frames_at)!=len(lines):
        raise ValueError("歌词中点重合")
    expr="+".join("eq(n\\,"+str(t)+")" for t in frames_at)
    data=media("-v","error","-i",film,"-an","-vf",
               f"select='{expr}',crop=1400:90:260:944,format=gray",
               "-fps_mode","passthrough","-f","rawvideo","-",binary=True)
    points=np.frombuffer(data,dtype=np.uint8).reshape(-1,90,1400)
    if len(points)!=len(lines):
        raise ValueError("歌词中点有丢帧")
    # Black lower field permits testing that each cue was physically rendered.
    # SRT correctness and line breaks are checked separately.
    counts=[int((frame>135).sum()) for frame in points]
    if not all(t>300 for t in counts):
        raise ValueError(f"有歌词未在中点显现 {counts}")
    return {"line_count":len(lines),"midpoint_visible":sum(t>300 for t in counts),
            "min_lit_pixels":min(counts)}


def area(f):
    # Same centre crop as the hard-cut check, restricted above the lyric background.
    return f.reshape(64,172)[:50].ravel()


def assess(p,dest,*,only_master=False,credit_xy=None):
    records=p.analysis if only_master else dest
    q=json.loads((records/"quality.json").read_text(encoding="utf8"))
    if p.cfg!=q["config"]: raise ValueError("不是同一版工程参数")
    f=p.fps
    film=dest/p.master_name
    reel=dest/p.review_name
    cuts=q["cuts"]
    all_spans=spans(p,p.stages)
    requests={k:set() for k in p.files}
    probes=[]
    for i,t in enumerate(cuts):
        n=all_spans[i][3]
        a,b=p.stages[i:i+2]
        A=all_spans[i][1]
        B=all_spans[i+1][0]
        for step in sorted({-2*f,2*f,-n-1,n,*range(-n,n)}):
            keys=[]
            if step<n:keys.append((a["id"],A+step))
            if step>=-n:keys.append((b["id"],B+step))
            for key,x in keys: requests[key].add(x)
            probes.append((i,step,round(t*f)+step,(10*i+5)*f+step,n,keys))
    groups, summed, panels = [], None, {}
    if p.cfg.get("choruses"):
        if not p.choruses or not only_master or not (dest/"mix.wav").is_file():
            raise ValueError("分屏验证需要同批次的合唱混音和画面参数，请用 live_mix.py finish")
        from split_screen import audit_windows
        groups, summed, panels = audit_windows(p, dest, film, [x[2] for x in probes], credit_xy)
    v=frames(film,[x[2] for x in probes]) if probes else {}
    if not only_master:
        w=frames(reel,[x[3] for x in probes])
        b=mono(reel)
    raw={k:frames(p.files[k],frameset,f) for k,frameset in requests.items() if frameset}
    audio={k:mono(file) for k,file in p.files.items() if requests[k]}
    a=mono(film)
    detail=[]; issues=[]
    for i,step,y,z,n,keys in probes:
        k,x=keys[0]
        pix=area(raw[k][x])
        if len(keys)==2:
            k2,x2=keys[1]
            frac=(step+n+.5)/(2*n)
            alpha=.5-.5*np.cos(np.pi*frac)
            pix=(1-alpha)*pix+alpha*area(raw[k2][x2])
        source_score=round(ncc(pix,area(v[y])),5)
        r=dict(cut=i+1,offset_frames=step,master_frame=y,stage_frames=keys,picture_ncc=source_score)
        if not only_master:
            r.update(check_frame=z,reel_ncc=round(ncc(area(v[y]),area(w[z])),5))
        if any(c.show <= y < c.hide for c in p.choruses):
            # This probe contains multiple cameras. The source-panel check above replaces
            # the comparison to an unrelated uncropped solo image at the same timestamp.
            del r["picture_ncc"]
            r["panel_mae"] = panels[y]
        elif p.cfg.get("title_start",1)<=y/f<=p.cfg.get("title_end",7.6) and len(keys)==1:
            r["with_title"]=compare_title(p,p.files[k],x,y,v[y])
            r["plain_ncc"]=source_score
            r["picture_ncc"]=r["with_title"][3]
            if int(np.argmax(r["with_title"]))!=3: issues.append((i+1,step,"title lag"))
        if abs(step)==2*f:
            mixed = any(c.first/f < y/f+.6 and c.last/f > y/f-.6 for c in p.choruses)
            ref = window(summed, y/f) if mixed else window(audio[k],x/f)
            r["raw_audio"]=sound_match(ref,window(a,y/f))
            if mixed:
                r["audio_reference"]="chorus_mix"
            if not only_master:
                r["check_audio"]=sound_match(window(a,y/f),window(b,z/f))
            if any(abs(r[t]["lag_ms"])>12 or r[t]["correlation"]<.94 for t in ("raw_audio","check_audio") if t in r):
                issues.append((i+1,step,"sound"))
        if ("picture_ncc" in r and not r["picture_ncc"]>=.95) or (not only_master and not r["reel_ncc"]>=.96):
            issues.append((i+1,step,"picture"))
        detail.append(r)
    at=[r for r in detail if "raw_audio" in r]
    lags=[abs(r[k]["lag_ms"]) for r in at for k in ["raw_audio","check_audio"] if k in r]
    lags.extend(abs(g["audio"]["lag_ms"]) for g in groups)
    report={"checked":datetime.now().isoformat(timespec='seconds'),"samples":len(detail),
            "dissolve_frames":sum(len(x[-1])==2 for x in probes),
            "audio_windows":len(at)+len(groups),"max_added_lag_ms":max(lags),
            "min_picture_ncc":min((r["picture_ncc"] for r in detail if "picture_ncc" in r), default=None),
            "lyrics":audit_captions(p,film),"flags":issues}
    if groups:
        report["choruses"]=groups
        report["needs_listening"]=True
    if not only_master: report["min_reel_ncc"]=min(r["reel_ncc"] for r in detail)
    print(json.dumps(report,ensure_ascii=False)[:800])
    report["frame_details"]=detail
    save(records/"sync.json",report)
    if issues: raise ValueError("换场同步检查有待复核项")


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("folder",type=Path)
    ap.add_argument("--only-master",action="store_true",help="Audit a standalone film with QC under analysis/.")
    opt=ap.parse_args()
    p=Project(opt.project)
    p.inspect()
    dest=project_path(opt.folder)
    if not dest.is_relative_to(p.output):
        ap.error("只能检查当前歌曲 output 目录下的成片")
    assess(p,dest,only_master=opt.only_master)
