"""Frame centred dissolves with real source handles, plus timed sung-line captions."""
import csv
from pathlib import Path
import math
import re
from core import media,clock
from PIL import Image
import numpy as np

LYRIC_STYLE = ("Style: Lyric,Noto Serif SC,68,&H00E9F5FE,&H0,&H70000000,&H92000000,"
               "0,0,0,0,100,100,5,0,1,1.05,1.35,5,55,55,0,1")
YEAR_STYLE = ("Style: Year,Microsoft JhengHei,35,&H38EBF1F5,&H0,&H74090706,&H75050505,"
              "0,0,0,0,100,100,4,0,1,1.2,1,1,83,65,144,1")


def read_lines(p):
    name=p.cfg.get("lyric_file")
    if not name:
        return []
    if not re.fullmatch(r"[\w-]+\.csv",name):
        raise ValueError("歌词表路径无效")
    duration=sum(s["end"]-s["start"] for s in p.stages)
    events=[]
    with (p.root/"edit"/name).open(encoding="utf-8-sig",newline="") as f:
        for row in csv.DictReader(f):
            a,b=float(row["in_s"]),float(row["out_s"])
            line=row["text"].strip()
            if not 0<=a<b<=duration+.001 or (events and events[-1][1]>a):
                raise ValueError(f"歌词时码越界或重叠，第 {len(events)+1} 句")
            if not line or re.search(r"[\\{}\n\r]",line):
                raise ValueError(f"请检查第 {len(events)+1} 句文本")
            events.append((a,b,line))
    if not events:
        raise ValueError("歌词文件为空")
    return events


def export_srt(p,dest):
    events=read_lines(p)
    blocks=[]
    for n,(a,b,line) in enumerate(events):
        times=(clock(a)+" --> "+clock(b)).replace(".",",")
        blocks.append(f"{n+1}\n{times}\n{line}\n")
    dest.write_text("\n".join(blocks),encoding="utf-8-sig")


def live_caption(line, duration, last):
    # Match the measured glyph heights of the 1080p cut, not nominal ASS point sizes.
    latin=all(not ch.isalpha() or ch.isascii() for ch in line)
    face=r"\fnGeorgia\fs74\b0\fsp0" if latin else r"\fnNoto Serif SC\fs84\b1\fsp4"
    fade_in,fade_out=(180,350) if last else (115,105)
    half=round(duration*500)
    return (r"\pos(960,958)"+face+r"\1c&HEEFAFF&\3a&H4D&\4a&H40&\bord1.5\shad1.8"
            +rf"\fad({min(half,fade_in)},{min(half,fade_out)})")


def add_lyrics(p,base,cue,offset,length):
    events=read_lines(p)
    if not events:
        return base
    base=base.replace("[Events]",LYRIC_STYLE+"\n"+YEAR_STYLE+"\n\n[Events]")
    for a,b,line in events:
        if b<=offset or a>=offset+length:
            continue
        t0=max(0,a-offset)
        t1=min(length,b-offset)
        if t1-t0<.06:
            continue
        layout=(live_caption(line,t1-t0,b==events[-1][1]) if p.cfg.get("lyric_style")
                else r"\pos(962,983)\fad(95,105)")
        base+=cue(t0,t1,"Lyric",layout,line)
    return base


def shade(out):
    # Feather the bottom caption background in both directions, preserving corners.
    y,x=np.ogrid[:1080,:1920]
    def smooth(a):
        z=np.clip(a,0,1)
        return z*z*(3-2*z)
    opacity=smooth((y-737)/198)*(1-.42*smooth((np.abs(x-960)-691)/270))
    rgba=np.empty((1080,1920,4),dtype=np.uint8)
    rgba[:,:,:3]=[6,8,12]
    rgba[:,:,3]=np.rint(opacity*255).astype(np.uint8)
    Image.fromarray(rgba).save(out)


def shade_alpha(p,clips):
    """Fade shade in ahead of the first lyric and out during long instrumental breaks."""
    runs=[]
    for a,b,_ in read_lines(p):
        if not runs or a-runs[-1][1]>8:
            runs.append([a,b])
        else:
            runs[-1][1]=b
    length=sum(s["end"]-s["start"] for s in clips)
    # Encode the very small opacity envelope in the filter graph; do not alter
    # the underlying shots, including source credits and the end applause.
    expr=[]
    for start,end in runs:
        first=max(0,start-3.8)
        last=min(length,end+.28)
        expr.append(f"clip((T-{first:.3f})/1.25,0,1)*clip(({last+1.5:.3f}-T)/1.5,0,1)")
    return f"color=white:s=16x16:r={p.fps}:d={length:.4f},format=gray,geq=lum='255*("+"+".join(expr)+")'"


def spans(p,clips):
    """Each overlap replaces two equal half-spans. Neither music nor cuts move."""
    halves=[0]
    for clip in clips[:-1]:
        n=clip.get("video_fade_frames",0)
        if not isinstance(n,int) or n%2 or not 0<=n<=2*p.fps:
            raise ValueError("画面叠化帧数必须为偶数，最长两秒")
        halves.append(n//2)
    halves.append(0)
    result=[]
    for i,c in enumerate(clips):
        a=round(p.fps*c["start"])
        b=round(p.fps*c["end"])
        left,right=halves[i:i+2]
        if a<left or b+right>round(p.info[c["id"]][2]*p.fps) or b-a<=left+right:
            raise ValueError(f"第{i+1}段没有足够的叠化余量")
        result.append((a,b,left,right))
    return result


def fade_expression(n):
    # blend's N starts at 1. Smoothstep-like cosine at frame centres.
    return f"0.5-0.5*cos(PI*(N-0.5)/{n})"


def mix_graph(p,clips):
    graph=[];inputs=[];seq=[]
    fmt=f"settb=expr=1/{p.fps},setpts=N"
    for i,(a,b,left,right) in enumerate(spans(p,clips)):
        s=clips[i];key=s["id"];v=p.info[key][0]
        if v.get("color_transfer") in ("smpte2084","arib-std-b67"):
            raise ValueError("请先将 HDR 素材转换成 SDR")
        if v.get("field_order") not in ("progressive","unknown",None):
            raise ValueError("叠化前请先转为逐行素材")
        start=max(0,(a-left)//p.fps-4)
        stop=(b+right)/p.fps+1
        inputs.extend(["-threads","2","-ss",start,"-t",f"{stop-start:.4f}","-i",p.files[key]])
        parts=[]
        if left: parts.append(("head",0,2*left))
        parts.append(("body",2*left,b-a+left-right))
        if right: parts.append(("tail",b-a+left-right,b-a+left+right))
        bright=float(s.get("brightness",0)); contrast=float(s.get("contrast",1))
        sat=float(s.get("saturation",1))
        if not (-.15<=bright<=.15 and .8<=contrast<=1.2 and .8<=sat<=1.2):
            raise ValueError("请检查校色参数范围")
        decode=(f"[{i}:{v['index']}]fps={p.fps}:start_time={start},"
                f"trim=start_frame={a-left-start*p.fps}:end_frame={b+right-start*p.fps},"
                "setpts=PTS-STARTPTS,scale=w=1920:h=1080:force_original_aspect_ratio=decrease:"
                "force_divisible_by=2:reset_sar=1:flags=lanczos:out_color_matrix=bt709:out_range=tv,"
                "pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,"
                f"eq=brightness={bright}:contrast={contrast}:saturation={sat},"
                f"split={len(parts)}")
        graph.append(decode+"".join(f"[s{i}{q}]" for q in range(len(parts))))
        for q,(name,first,last) in enumerate(parts):
            graph.append(f"[s{i}{q}]trim=start_frame={first}:end_frame={last},{fmt}[{name}{i}]")
        if left:
            w=fade_expression(left*2)
            graph.append(f"[tail{i-1}][head{i}]blend=all_expr='A+(B-A)*({w})':shortest=1,{fmt}[x{i}]")
            seq.append(f"[x{i}]")
        seq.append(f"[body{i}]")
    combined = bool(getattr(p, "choruses", ()))
    target = "solo" if combined else "joined"
    graph.append("".join(seq)+f"concat=n={len(seq)}:v=1:a=0,{fmt}[{target}]")
    if combined:
        from split_screen import overlay_all
        overlay_all(p, inputs, graph)
    return inputs,graph


def overlay_credit(graph,source,xy):
    """One project-provided transparent layer, after all cuts and before the film fades."""
    if xy is None:
        return source
    x,y=xy
    if type(x) is not int or type(y) is not int or not (0<=x<1920 and 0<=y<1080):
        raise ValueError("水印坐标超出成片范围")
    graph.append("movie=credit.png:dec_threads=1,format=rgba[credit]")
    graph.append(f"[{source}][credit]overlay=x={x}:y={y}:eof_action=repeat:format=yuv420[credited]")
    return "credited"


def relay_graph(p, clips, folder, trial, credit_xy):
    inputs,graph=mix_graph(p,clips)
    seconds=sum(s["end"]-s["start"] for s in clips)
    use_shade=bool(p.cfg.get("lyric_file")) and p.cfg.get("lyric_style","shaded")=="shaded"
    if use_shade:
        shade(folder/"shade.png")
        mask_index = inputs.count("-i")
        inputs+=["-i","shade.png"]
        if trial:
            graph.append(f"[joined][{mask_index}:v]overlay=eof_action=repeat:format=yuv420[shaded]")
        else:
            # Use a one-dimensional alpha envelope so per-frame operations
            # remain small even on long timelines.
            graph.append(f"[{mask_index}:v]format=rgba,crop=1920:352:0:728,alphaextract[mask]")
            graph.append(shade_alpha(p,clips)+",scale=1920:352[opacity]")
            graph.append("[opacity][mask]blend=all_mode=multiply[attenuated]")
            graph.append(f"color=c=0x06080C:s=1920x352:r={p.fps}:d={seconds:.4f}[rgb]")
            graph.append("[rgb][attenuated]alphamerge[veil]")
            graph.append("[joined][veil]overlay=0:728:eof_action=pass:format=yuv420[shaded]")
        source="shaded"
    else:
        source="joined"
    fade="" if trial else f"fade=in:st=0:d=1.65,fade=out:st={seconds-1.9:.3f}:d=1.9,"
    source=overlay_credit(graph,source,credit_xy)
    graph.append(f"[{source}]{fade}ass=labels.ass[final]")
    return inputs, graph


def render_relay(p,clips,wav,dest,folder,enc,trial,options,*,credit_xy=None):
    inputs, graph = relay_graph(p, clips, folder, trial, credit_xy)
    args=";".join(graph)
    script=folder/"render.ffgraph"
    script.write_text(args,encoding="utf8")
    # Graph on disk avoids Windows command length limits on long concert edits.
    media("-copyts","-start_at_zero","-filter_complex_threads",6,*inputs,"-i",wav,
          "-/filter_complex",script,"-map","[final]","-map",f"{inputs.count('-i')}:a:0",
          "-r",p.fps,*options(enc),dest,cwd=folder,timeout=1500)
