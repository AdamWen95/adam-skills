"""Locate a reported moment in one rendered CFR film. Write only to a fresh cache directory."""
from pathlib import Path
from datetime import datetime
import argparse
import csv
import json
import math
import re
import sys

import numpy as np
from PIL import Image, ImageDraw

sys.dont_write_bytecode=True
from core import RATE, clock, media, probe_file, project_path, save, write_rows
from fractions import Fraction


def seconds(text):
    parts=text.strip().replace("：",":").split(":")
    if not 1<=len(parts)<=3 or not all(re.fullmatch(r"\d+",v) for v in parts[:-1]):
        raise ValueError("请给出秒数、分:秒或时:分:秒")
    if not re.fullmatch(r"\d+(?:\.\d+)?",parts[-1]):
        raise ValueError("秒数格式无效")
    total=0
    for i,v in enumerate(parts):
        if i and float(v)>=60:
            raise ValueError("分、秒的进位无效")
        total=total*60+float(v)
    return total


def read_timeline(path,duration,fps):
    with path.open(encoding="utf-8-sig",newline="") as fp:
        rows=list(csv.DictReader(fp))
    if not rows or (len(rows)==1 and not rows[0].get("合唱组")):
        raise ValueError("这份时间表中没有换场")
    first=0
    for row in rows:
        a=seconds(row['时间线入点'])
        b=seconds(row['时间线出点_不含'])
        source=seconds(row['原片出点_不含'])-seconds(row['原片入点'])
        if abs(a-first)>.003 or b<=a or abs(source-(b-a))>1/fps+.003:
            raise ValueError("时间表出现时码缺口或变速，不能按同速回推")
        first=b
    if abs(first-duration)>1/fps+.005:
        raise ValueError("成片与时间表总长不一致，请核对版本")
    return rows


def find_cut(path,duration,fps,time):
    rows=read_timeline(path,duration,fps)
    if len(rows) == 1:
        return None
    i=min(range(1,len(rows)),key=lambda j:abs(seconds(rows[j]['时间线入点'])-time))
    t=seconds(rows[i]['时间线入点'])
    pos=next(row for row in rows if seconds(row['时间线出点_不含'])>time)
    at=seconds(pos['原片入点'])+time-seconds(pos['时间线入点'])
    return dict(number=i,cut_s=t,delta_s=round(t-time,4),
                outgoing=[rows[i-1]['舞台'],rows[i-1]['原片出点_不含']],
                incoming=[rows[i]['舞台'],rows[i]['原片入点']],
                nominal_source_at_report=[pos['原片'],clock(at)])


def sheet(film,fps,count,center,work):
    # Read consecutive output frames, not independent seeks to nearby keyframes.
    n=round(center*fps)
    start=max(0,n-12)
    last=min(count,n+13)
    w,h=384,216
    data=media("-v","error","-ss",f"{start/fps:.9f}","-i",film,"-an","-frames:v",last-start,
               "-vf",f"scale={w}:{h}:flags=area,format=rgb24","-f","rawvideo","-",binary=True)
    frames=np.frombuffer(data,dtype=np.uint8).reshape((-1,h,w,3))
    if len(frames)!=last-start:
        raise ValueError("没有取到预期帧数，请先核对成片时间基")
    image=Image.new("RGB",(5*w,math.ceil(len(frames)/5)*(h+23)),(13,16,19))
    draw=ImageDraw.Draw(image)
    for j,frame in enumerate(frames):
        x=j%5*w;y=j//5*(h+23)
        image.paste(Image.fromarray(frame),(x,y))
        colour=(255,199,109) if j+start==n else (202,211,220)
        if j+start==n:
            draw.rectangle((x,y,x+w-1,y+h-1),outline=colour,width=2)
        draw.text((x+7,y+h+4),f"{clock((start+j)/fps)}   #{start+j}",fill=colour)
    image.save(work/"frames.jpg",quality=94)
    return [start,last-1]


def listen(film,center,duration,work):
    a=max(0,center-4)
    length=min(center+4,duration)-a
    raw=media("-v","error","-ss",a,"-i",film,"-t",length,"-vn","-ar",RATE,"-ac",2,
              "-c:a","pcm_f32le","-f","f32le","-",binary=True)
    wave=np.frombuffer(raw,dtype="<f4").reshape(-1,2)
    if not len(wave):
        raise ValueError("未读取到声音")
    import soundfile as sf
    sf.write(work/"sound.wav",wave,RATE,subtype="FLOAT")
    # Filter the continuous window before binning it. Restarting at 40 ms boundaries
    # would create transients right where we are looking for a weak beat.
    from scipy.signal import butter, sosfiltfilt
    bands = {"rms_dbfs": wave}
    for lo, hi in ((32, 145), (145, 4500), (4500, 14000)):
        sos = butter(3, (lo, hi), btype="bandpass", fs=RATE, output="sos")
        bands[f"band_{lo}_{hi}_dbfs"] = sosfiltfilt(sos, wave, axis=0)
    hop = round(RATE * .04)
    rows = []
    for j in range(0, len(wave), hop):
        row = dict(film_s=round(a+j/RATE, 4), relative_s=round(a+j/RATE-center, 4))
        for key, signal in bands.items():
            part = signal[j:j+hop].astype(np.float64, copy=False)
            row[key] = round(float(10*np.log10(np.mean(part**2)+1e-12)), 2)
        rows.append(row)
    write_rows(work/"energy.csv",rows)
    return round(center-a,4)


def main():
    ap=argparse.ArgumentParser(description="定位此工程本地 MP4 中的原声接点及嘴型")
    ap.add_argument("film",type=Path)
    ap.add_argument("--at",required=True,type=seconds)
    ap.add_argument("--timeline",type=Path,help="可指定该 MP4 对应的时间表")
    ap.add_argument("--snap",action="store_true",help="用实际换场点作中心，最多吸附 5 秒")
    opt=ap.parse_args()
    film=opt.film.resolve(strict=True)
    workspace=Path.cwd().resolve()
    if not film.is_relative_to(workspace) or film.suffix.lower()!=".mp4" or not film.is_file():
        ap.error("请指定本工程中已导出的 MP4")
    project=next((d for d in film.parents if (d/"edit").is_dir() and (d/"output").is_dir()),None)
    if not project or project==workspace or not project.is_relative_to(workspace):
        ap.error("无法确定歌曲工程")
    cache=project_path(project)/"cache"
    if cache.resolve()!=cache:
        ap.error("缓存目录不能重定向")
    video,_,duration=probe_file(film)
    fps=Fraction(video["avg_frame_rate"])
    count=int(video["nb_frames"])
    if (fps.denominator!=1 or int(fps) not in {24,25,30,50,60} or
        Fraction(video["r_frame_rate"])!=fps or abs(count/float(fps)-duration)>1/float(fps)+.005):
        ap.error("此工具只针对本工程导出的恒定整数帧率视频")
    fps=int(fps)
    if not 0<=opt.at<count/fps:
        ap.error("时间超出了成片范围")
    timeline=opt.timeline or (film.parent/"timeline.csv")
    if opt.timeline is None and not timeline.is_file():
        timeline=project/"analysis/timeline.csv"
    report=dict(film=film.name,fps=fps,reported_s=opt.at)
    center=opt.at
    if timeline.is_file():
        if not timeline.resolve().is_relative_to(project):
            ap.error("时间表须来自当前工程")
        report["nearest"]=find_cut(timeline,duration,fps,opt.at)
    elif opt.timeline or opt.snap:
        ap.error("找不到成片对应的正式时间表")
    if opt.snap:
        if report["nearest"] is None:
            ap.error("单主场合唱没有换场，请去掉 --snap 按成片秒数检查")
        if abs(report["nearest"]["delta_s"])>5:
            ap.error("最近的接点相距超过 5 秒，请保留原时间检查")
        center=report["nearest"]["cut_s"]
    center=min(round(center*fps),count-1)/fps
    work=cache/datetime.now().strftime("focus-%Y%m%d-%H%M%S-%f")
    work.mkdir(parents=True)
    report["center_s"]=center
    report["frame_range"]=sheet(film,fps,count,center,work)
    report["listen_center_s"]=listen(film,center,duration,work)
    save(work/"focus.json",report)
    print(json.dumps(report,ensure_ascii=False))
    print(work)


if __name__=="__main__":
    try:
        main()
    except (KeyError,ValueError,RuntimeError,OSError) as e:
        raise SystemExit(f"无法定位：{e}") from e
