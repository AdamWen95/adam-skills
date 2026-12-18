"""Audio-first rehearsal and single-film delivery."""
from datetime import datetime
import hashlib
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
import soundfile as sf

from core import RATE, save, media
from chorus import audition, overlays, plan, timetable
from split_screen import samples, stills
from sound import assemble, join, master, prepare
from picture import encoder, render
from relay_video import read_lines, spans, export_srt
from verify import inspect_video
from audit_relay import assess
from watermark import options, prepare_credit, preview_credit


def method(s):
    explicit=s.get("auditioned")
    if explicit is not None:
        if explicit not in ("overlap", "dip"):
            raise ValueError("auditioned 只能是 overlap 或 dip。")
        return explicit
    return "overlap" if s.get("instrumental") and s["fade"] else "dip"


def check(p):
    options(p.cfg.get("watermark", False))
    if "lyric_style" in p.cfg and p.cfg["lyric_style"] not in ("clean", "shaded"):
        raise ValueError("lyric_style 请选择 clean 或 shaded")
    if p.cfg.get("lyric_style") and not p.cfg.get("lyric_file"):
        print("本次未配置歌词。需要字幕时请按实际演唱核对 edit/lyrics.csv，并设置 lyric_file。")
    if p.cfg.get("master_file") or any(s.get("sound_curve") for s in p.stages):
        raise ValueError("已有定制接点或固定母版，请使用作品自己的重建入口。")
    all_full = all(s["start"]==0 and p.info[s["id"]][2]-s["end"]<.1 for s in p.stages)
    if all_full and len(p.stages) > 1:
        raise ValueError("仍为整段原片索引，请选定完整乐句和段落，避免重复演唱整曲。")
    for i,s in enumerate(p.stages):
        s.setdefault("video_fade_frames",0)
        if not isinstance(s.get("label"),str) or not s["label"].strip():
            raise ValueError(f"第 {i+1} 段缺少场次名。")
        for key in ("section","transition"):
            s.setdefault(key,"")
        if not s["section"]:
            raise ValueError(f"请为第 {i+1} 段填写 section，核对实际演唱内容。")
        if i==len(p.stages)-1:
            if s["video_fade_frames"]:
                raise ValueError("尾段没有后继画面，video_fade_frames 请设为 0。")
            continue
        if s["id"]==p.stages[i+1]["id"]:
            raise ValueError("相邻两段是同一场，请核对是否应合并。")
        if method(s)=="overlap" and s["fade"]<.01:
            raise ValueError(f"接点 {i+1} 需要实际叠化长度。")
    spans(p,p.stages)
    p.choruses = plan(p)
    if p.choruses:
        timetable(p, "chorus-draft.csv")
        print(f"{len(p.choruses)} 组合唱，先用 listen --chorus 听各声部与合唱。")
    lyrics=read_lines(p)
    if p.cfg.get("lyric_file") and not lyrics:
        raise ValueError("指定了歌词但无法解析")
    length=p.timeline(p.analysis/"draft.csv",draft=True)
    print(f"{len(p.files)} 场，{len(p.stages)-1} 处换场，{length:.3f} 秒，{len(lyrics)} 条歌词。")
    print("静态检查只验证配置、媒体和余量。请试听换气、半字、调性和节拍。")


def check_handles(a,b,tracks):
    r=round(a["fade"]*RATE/2)
    if r<240 or round(b["start"]*RATE)<r or len(tracks[a["id"]])-round(a["end"]*RATE)<r:
        raise ValueError(f"{a['id']} → {b['id']} 叠化前后余量不足，请调整入出点或采用短淡出入。")


def listen(p,cut,side):
    if cut is None:
        if not p.choruses:
            raise ValueError("尚未配置 choruses 合唱段")
        with TemporaryDirectory(dir=p.cache) as tmp:
            p.cache=Path(tmp)
            tracks, levels = prepare(p)
            voices, solos, _ = overlays(p, tracks, levels)
            choices = [method(s) for s in p.stages[:-1]]
            arr, *_ = assemble(p.stages, tracks, choices, voices=voices)
            audition(p, arr, solos)
        return
    if not 1<=cut<len(p.stages) or not math.isfinite(side) or not 1<=side<=30:
        raise ValueError("换场序号从 1 开始。每侧试听长度为 1–30 秒。")
    if p.choruses:
        print("--cut 对比主场换场，不叠加客场人声。分屏段试听请另用 --chorus。")
    left,right=p.stages[cut-1:cut+1]
    with TemporaryDirectory(dir=p.cache) as tmp:
        p.cache=Path(tmp)
        tracks,_=prepare(p)
        a=dict(left,start=max(left["start"],left["end"]-side))
        b=dict(right,end=min(right["end"],right["start"]+side))
        modes=["dip"]
        if left["fade"]:
            check_handles(left,right,tracks)
            modes.append("overlap")
        else:
            print("此处 fade 为 0，仅试听短淡出入。")
        folder=p.tests/p.stamp
        folder.mkdir()
        for mode in modes:
            wav=np.concatenate([tracks[s["id"]][round(s["start"]*RATE):round(s["end"]*RATE)] for s in (a,b)])
            m=round(a["end"]*RATE)-round(a["start"]*RATE)
            data,desc=join(a,b,tracks,mode)
            radius=len(data)//2
            wav[m-radius:m+radius]=data
            edge=np.linspace(0,1,2400,dtype=np.float32)[:,None]
            wav[:2400]*=edge
            wav[-2400:]*=edge[::-1]
            # Same base level for A and B; float preserves peaks without clipping.
            target=folder/f"cut-{cut:02}-{mode}.wav"
            sf.write(target,wav,RATE,subtype="FLOAT")
            print(target,desc,"切点秒数",round(m/RATE,4))


def preview_lyrics(p, film):
    """Keep the editable transcript and a decoded frame per line with the project's checks."""
    events=read_lines(p)
    if not events:
        return
    export_srt(p,p.analysis/"lyrics.srt")
    # Contact sheets are bounded even for a long performance.
    for start in range(0,len(events),40):
        page=events[start:start+40]
        stamps=[round((a+b)*p.fps/2) for a,b,_ in page]
        select="+".join(f"eq(n,{frame})" for frame in stamps)
        grid=f"tile=2x{(len(stamps)+1)//2}:nb_frames={len(stamps)}:padding=3"
        name=f"lyrics-preview-{1+start//40:02}.jpg"
        media("-v","error","-i",film,"-an","-vf",
              f"select='{select}',crop=1920:216:0:864,scale=800:90:flags=lanczos,{grid}",
              "-frames:v",1,"-q:v",2,p.analysis/name)


def finish(p):
    target=p.output/p.master_name
    if target.exists() or target.is_symlink():
        raise FileExistsError("已有同名正片。请另建版本，原片与旧成片均保留。")
    # Keep the release in the same volume and publish it only after stream and
    # frame checks pass. Do not leave trial videos, check reels or loose SRTs.
    with TemporaryDirectory(dir=p.cache) as tmp:
        work=p.cache=Path(tmp)
        dest=work/p.master_name
        credit=prepare_credit(p,work)
        if not credit:
            # Watermark planning normally decodes the split boundaries. Require the
            # same source coverage when the user has explicitly disabled the credit.
            for event in p.choruses:
                samples(p, event)
        enc=encoder()
        tracks,levels=prepare(p)
        choices=[method(s) for s in p.stages[:-1]]
        for i,choice in enumerate(choices):
            if choice=="overlap":
                check_handles(*p.stages[i:i+2],tracks)
        voices, solos, gains = overlays(p, tracks, levels)
        arr,methods,risks,cuts=assemble(p.stages,tracks,choices,voices=voices)
        del tracks, voices, solos
        duration=p.timeline(p.analysis/"timeline.csv",methods=methods)
        for ceiling in (-2.,-3.):
            wav=master(p,arr,work,ceiling)
            render(p,p.stages,wav,dest,work,enc,credit_xy=credit.xy if credit else None)
            qc=inspect_video(p,dest,duration,cuts,wav)
            if qc["tp"]<=-1:
                break
        report=dict(timestamp=datetime.now().isoformat(timespec="seconds"),encoder=enc[1],levels=levels,
                    cuts=list(cuts),risks=risks,config=p.cfg,master=qc)
        if credit:
            report["watermark"]=credit.report
        save(p.analysis/"quality.json",report)
        if qc["flags"]:
            raise ValueError(f"成片质量检查待处理：{qc['flags']}")
        assess(p,work,only_master=True,credit_xy=credit.xy if credit else None)
        if p.choruses:
            timetable(p, "chorus-timeline.csv", gains)
            stills(p, dest)
        preview_lyrics(p,dest)
        if credit:
            preview_credit(p,dest)
        with dest.open("rb") as film:
            digest=hashlib.file_digest(film,"sha256").hexdigest()
        (p.analysis/"labels.ass").write_bytes((work/"labels.ass").read_bytes())
        (p.analysis/"SHA256SUMS.txt").write_text(digest+"  "+dest.name+"\n",encoding="utf8")
        # Link in one filesystem operation. Existing destinations are never replaced.
        try:
            target.hardlink_to(dest)
        except FileExistsError:
            raise
        except OSError:
            with dest.open("rb") as src, target.open("xb") as dst:
                import shutil
                shutil.copyfileobj(src,dst)
            with target.open("rb") as new:
                if hashlib.file_digest(new,"sha256").hexdigest()!=digest:
                    raise OSError("写入后哈希不一致")
        print(target,flush=True)
        print(f"{duration:.3f} s，{qc['i']} LUFS-I，{qc['tp']} dBTP。仍请分段审听成片。")
