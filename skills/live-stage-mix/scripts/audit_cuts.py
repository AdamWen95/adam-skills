"""Verify the encoded timeline against its source frames, source sound and check reel."""
import argparse
import json
from pathlib import Path
import sys
sys.dont_write_bytecode = True

import numpy as np
from scipy.signal import correlate, correlation_lags
from core import Project, media, project_path, save
from picture import lettering


def frames(file, indices, output_fps=None):
    # Sample the centre to keep stage IDs and the check-reel labels out of the comparison.
    ids = sorted(set(indices))
    spans=[]
    for i in ids:
        if spans and i == spans[-1][1]+1:
            spans[-1][1]=i
        else:
            spans.append([i,i])
    expr="+".join(f"between(n\\,{a}\\,{b})" if b>a else f"eq(n\\,{a})" for a,b in spans)
    # Frame numbers in the edit are on the delivery clock, even for 30/60 Hz sources.
    # Resample the raw timestamps without scaling the duration or speeding up the audio.
    clock=f"fps={output_fps}:start_time=0," if output_fps else ""
    video=media("-v","error","-copyts","-start_at_zero","-i",file,"-an","-vf",
        f"{clock}select='{expr}',scale=192:108:flags=area,format=gray,crop=172:64:10:22",
        "-fps_mode","passthrough","-f","rawvideo","-",binary=True)
    samples=np.frombuffer(video,dtype=np.uint8).reshape((-1,64*172)).astype("float32")
    if len(samples)!=len(ids):
        raise ValueError(f"{file} 缺少抽查帧")
    return dict(zip(ids,samples))


def mono(file):
    raw=media("-v","error","-copyts","-start_at_zero","-i",file,"-vn",
              "-af","aresample=24000:async=1:first_pts=0","-ac",1,"-f","f32le","-",binary=True)
    return np.frombuffer(raw,dtype="<f4")


def window(a,at):
    i=round(at*24000)
    return a[i-14400:i+14400]


def ncc(a,b):
    return float(np.corrcoef(a,b)[0,1])


def compare_title(p,src,x,y,expected):
    # A title changes centre pixels. Reconstruct the intended overlay at master
    # time, keeping the original score and testing neighbouring frames for drift.
    ass=p.cache/"audit-overlay.ass"
    ass.write_text(lettering(p,p.stages),encoding="utf-8-sig")
    fx=(f"fps={p.fps}:start_time=0,trim=start_frame={x-3}:end_frame={x+4},setpts=(N+{y-3})/({p.fps}*TB),"
        "scale=1920:1080:force_original_aspect_ratio=decrease:force_divisible_by=2:reset_sar=1,"
        "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,ass=audit-overlay.ass,"
        "scale=192:108:flags=area,format=gray,crop=172:64:10:22")
    data=media("-v","error","-copyts","-start_at_zero","-i",src,"-an","-vf",fx,"-frames:v",7,"-fps_mode","passthrough",
               "-f","rawvideo","-",binary=True,cwd=p.cache)
    scores=[round(ncc(f,expected),5) for f in np.frombuffer(data,dtype=np.uint8).reshape((7,-1))]
    return scores


def sound_match(source,encoded):
    r=correlate(source,encoded,mode="full",method="fft")
    peak=correlation_lags(len(source),len(encoded))[np.argmax(r)]
    return {"lag_ms":round(float(peak)/24,4),"correlation":round(ncc(source,encoded),5)}


def audit(p,folder):
    q=json.loads((folder/"quality.json").read_text(encoding="utf-8"))
    cuts=q["cuts"]
    main=folder/p.master_name
    review=folder/p.review_name
    if q["config"]["stages"]!=p.stages:
        raise ValueError("当前配置与这版输出不符")
    fps=p.fps
    if any(v.get("field_order") not in (None,"unknown","progressive") for v,_,_ in p.info.values()):
        raise ValueError("请先将隔行原片转换为逐行视频再做对应帧对照")
    pairs=[]
    for i,cut in enumerate(cuts):
        for delta in [-2*fps,-1,0,2*fps]:
            s=p.stages[i+(delta>=0)]
            pairs.append((s["id"],round((s["start"] if delta>=0 else s["end"])*fps)+delta,
                          round(cut*fps)+delta, (10*i+5)*fps+delta))
    v=frames(main,[t for _,_,t,_ in pairs])
    w=frames(review,[t for _,_,_,t in pairs])
    a=mono(main); b=mono(review)
    rows=[]
    for k,path in p.files.items():
        src=frames(path,[x for key,x,_,_ in pairs if key==k],fps)
        ref=mono(path)
        for key,x,y,z in pairs:
            if k!=key:
                continue
            row={"stage":k,"source_fps":p.info[k][0]["avg_frame_rate"],"source_seconds":x/fps,
                 "source_frame_at_output_fps":x,"master_frame":y,"check_frame":z,
                 "picture_ncc":round(ncc(src[x],v[y]),5),"reel_ncc":round(ncc(v[y],w[z]),5)}
            if row["picture_ncc"]<.95 and p.cfg.get("title_start",1)<=y/fps<=p.cfg.get("title_end",7.6):
                scores=compare_title(p,path,x,y,v[y])
                row["raw_picture_ncc"]=row["picture_ncc"]
                row["title_overlay_ncc_minus3_to_plus3"]=scores
                row["picture_ncc"]=scores[3]
                row["best_frame_delta"]=int(np.argmax(scores))-3
            if (z//fps)%10 in [3,7]:
                row["raw_audio"]=sound_match(window(ref,x/fps),window(a,y/fps))
                row["reel_audio"]=sound_match(window(a,y/fps),window(b,z/fps))
            rows.append(row)
    rows.sort(key=lambda r:r["master_frame"])
    problems=[r for r in rows if r["picture_ncc"]<.95 or r.get("best_frame_delta",0) or r["reel_ncc"]<.96 or any(
        abs(r[t]["lag_ms"])>12 or r[t]["correlation"]<.94 for t in ("raw_audio","reel_audio") if t in r)]
    report={"fps":fps,"samples":rows,"flags":problems,"limit":"检查导出引入的偏移，不能证明原片拍摄口型同步"}
    save(folder/"sync.json",report)
    print("frame pairs",len(rows),"min NCC",min(r["picture_ncc"] for r in rows),
          "min reel NCC",min(r["reel_ncc"] for r in rows))
    print("audio windows",sum("raw_audio" in r for r in rows),"max |lag| ms",
          max(abs(r[t]["lag_ms"]) for r in rows for t in ["raw_audio","reel_audio"] if t in r))
    print("flags",problems)
    if problems: raise ValueError("请核实标注的时间窗")


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("project")
    ap.add_argument("folder",type=Path)
    ap.add_argument("--config")
    opt=ap.parse_args()
    p=Project(opt.project,opt.config);p.inspect()
    dest=project_path(opt.folder)
    if not dest.is_relative_to(p.output):
        ap.error("只能检查当前歌曲 output 目录下的成片")
    audit(p,dest)
