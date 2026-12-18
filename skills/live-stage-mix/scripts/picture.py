"""Picture EDL, titles and transition inspection reel."""
import logging
import re
from core import clock, media
from relay_video import add_lyrics, render_relay, overlay_credit

HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709
WrapStyle: 2

[V4+ Styles]
Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,Shadow,Alignment,MarginL,MarginR,MarginV,Encoding
Style: Title,Noto Serif SC,122,&H08E7F0F5,&H0,&H90000000,&HA0000000,0,0,0,0,100,100,34,0,1,0.7,2,5,55,55,0,1
Style: Singer,Microsoft JhengHei,45,&H06E8F3F8,&H0,&H64000000,&H70000000,0,0,0,0,100,100,15,0,1,1.8,2.0,5,55,55,0,1
Style: Stage,Microsoft JhengHei,37,&H29EBF1F5,&H0,&H69090706,&H76050505,0,0,0,0,100,100,1.2,0,1,1.6,1.8,1,83,65,138,1
Style: Check,Microsoft JhengHei,34,&H00FFFFFF,&H0,&H550B0B0B,&H60000000,0,0,0,0,100,100,0,0,3,12,0,8,65,65,55,1

[Events]
Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text
"""


def stamp(t):
    return clock(round(t,2))[1:-1]


def cue(start,end,style,cmd,text):
    clean=re.sub(r"[{}\\\r\n]"," ",text)
    return f"Dialogue: 0,{stamp(start)},{stamp(end)},{style},,0,0,0,,{{{cmd}}}{clean}\n"


def lettering(p,stages,show_title=True,lyric_offset=0):
    txt=HEADER
    if show_title:
        end=p.cfg.get("title_end",7.6)
        if "title_start" in p.cfg:
            begin=p.cfg["title_start"]
            txt+=cue(begin,end,"Title",r"\pos(977,465)\fad(1650,1450)",p.cfg["song"])
            txt+=cue(begin+1.12,end,"Singer",r"\pos(967,602)\fad(1150,1450)",p.cfg["artist"])
        elif end<5:
            # Clear the title before the source's own songwriting credits enter.
            txt+=cue(.08,end,"Title",r"\pos(977,468)\fad(1100,950)",p.cfg["song"])
            txt+=cue(.78,end,"Singer",r"\pos(967,600)\fad(920,950)",p.cfg["artist"])
        else:
            txt+=cue(1.0,end,"Title",r"\pos(977,496)\fad(1750,1550)",p.cfg["song"])
            txt+=cue(2.5,end,"Singer",r"\pos(967,623)\fad(1400,1550)",p.cfg["artist"])
    t=0
    for i,s in enumerate(stages):
        d=s["end"]-s["start"]
        delay=s.get("label_delay",8.2 if i==0 and d>14 else .65) if show_title else .65
        # Clear solo labels before the picture becomes a group portrait.
        first_split = min((c.show/p.fps-t for c in getattr(p, "choruses", ()) if c.clip == i), default=float("inf"))
        if first_split <= delay+.4:
            t += d
            continue
        if s.get("show_label",True):
            txt+=cue(t+delay,t+min(d-.3,delay+4.8,first_split),"Stage",r"\fad(800,900)",s["label"])
        elif p.cfg.get("lyric_file") and i and show_title:
            year=re.match(r"^\d{4}",s["label"])
            if year:
                txt+=cue(t+.76,t+min(3.72,first_split),"Year",r"\fad(560,820)",year[0])
        t+=d
    return add_lyrics(p,txt,cue,lyric_offset,t) if stages else txt


def encoder():
    try:
        media("-loglevel","error","-f","lavfi","-i","color=s=1920x1080:d=0.2",
              "-c:v","h264_nvenc","-preset","p6","-f","null","-",timeout=20)
        return ["-c:v","h264_nvenc","-preset","p6","-rc","vbr","-cq","17","-b:v","0"]
    except RuntimeError:
        logging.warning("NVENC test failed. Using libx264.")
        return ["-c:v","libx264","-preset","medium","-crf","17"]


def output_options(enc):
    return [*enc,"-pix_fmt","yuv420p","-color_primaries","bt709","-color_trc","bt709",
            "-colorspace","bt709","-color_range","tv","-movflags","+faststart",
            "-c:a","aac","-ar","48000","-ac","2","-b:a","320k","-map_metadata","-1"]


def titles(p,enc):
    asset=p.root/"edit"/"opening.ass"
    asset.write_text(lettering(p,[]),encoding="utf-8-sig")
    dest=p.tests/(p.name+"_片头字卡_无声排版预览.mp4")
    length=max(8.4,p.cfg.get("title_end",7.6)+.8)
    media("-f","lavfi","-i",f"color=c=0x090B10:s=1920x1080:r={p.fps}:d={length}",
          "-vf","ass=opening.ass","-an",*enc,"-pix_fmt","yuv420p","-movflags","+faststart",
          dest,cwd=asset.parent)
    return dest


def render(p,stages,wav,dest,folder,enc,trial=False,lyric_offset=0,*,credit_xy=None):
    if trial:
        credit_xy=None
    ass=folder/"labels.ass"
    ass.write_text(lettering(p,stages,not trial,lyric_offset),encoding="utf-8-sig")
    if getattr(p, "choruses", ()) or p.cfg.get("lyric_file") or any(s.get("video_fade_frames") for s in stages):
        return render_relay(p,stages,wav,dest,folder,enc,trial,output_options,credit_xy=credit_xy)
    inputs=[]; filters=[]; outputs=[]; duration=0
    for n,s in enumerate(stages):
        key=s["id"]; v=p.info[key][0]
        if v.get("color_transfer") in ["smpte2084","arib-std-b67"]:
            raise ValueError("HDR 素材请先单独映射到 SDR BT.709")
        inputs+=["-i",p.files[key]]
        frames=round((s["end"]-s["start"])*p.fps)
        duration+=frames/p.fps
        interlace="bwdif=mode=send_frame:deint=interlaced," if v.get("field_order") not in ("progressive","unknown",None) else ""
        # Both streams share container zero. Carry source offset through trimming.
        # fps start_time converts timestamp gaps at the head to frame holds.
        bright=float(s.get("brightness",0)); contrast=float(s.get("contrast",1))
        sat=float(s.get("saturation",1))
        if not (-.15<=bright<=.15 and .8<=contrast<=1.2 and .8<=sat<=1.2):
            raise ValueError("请检查校色参数范围")
        colour=f"eq=brightness={bright}:contrast={contrast}:saturation={sat},"
        filters.append(f"[{n}:{v['index']}]{interlace}fps={p.fps}:start_time=0,"
                       f"trim=start_frame={round(s['start']*p.fps)}:end_frame={round(s['end']*p.fps)},"
                       "setpts=PTS-STARTPTS,scale=1920:1080:force_original_aspect_ratio=decrease:"
                       "force_divisible_by=2:reset_sar=1:flags=lanczos:out_color_matrix=bt709:out_range=tv,"
                       f"pad=1920:1080:(ow-iw)/2:(oh-ih)/2,setsar=1,format=yuv420p,{colour}"
                       f"settb=AVTB[v{n}]")
        outputs.append(f"[v{n}]")
    fade="" if trial else f"fade=in:st=0:d=1.65,fade=out:st={duration-1.9}:d=1.9,"
    filters.append("".join(outputs)+f"concat=n={len(stages)}:v=1:a=0[joined]")
    source=overlay_credit(filters,"joined",credit_xy)
    filters.append(f"[{source}]{fade}ass=labels.ass[out]")
    media("-copyts","-start_at_zero",*inputs,"-i",wav,"-filter_complex",";".join(filters),
          "-map","[out]","-map",f"{len(stages)}:a:0","-r",p.fps,*output_options(enc),dest,cwd=folder)


def check_reel(p,video,cuts,dest,folder,enc):
    txt=HEADER
    args=[]; outputs=[]; filters=[]
    for n,t in enumerate(cuts):
        a,b=p.stages[n:n+2]
        label=f"{n+1:02}    {a['label']}   →   {b['label']}     /     正片 {clock(t)}"
        txt+=cue(n*10,n*10+10,"Check","",label)
        args+=["-threads",2,"-ss",f"{t-5:.8f}","-t","10","-i",video]
        filters+=[f"[{n}:v]trim=end_frame={10*p.fps},setpts=PTS-STARTPTS[v{n}]",
                  f"[{n}:a]atrim=end_sample=480000,asetpts=PTS-STARTPTS,"
                  f"afade=t=in:d=0.025,afade=t=out:st=9.965:d=0.035[a{n}]"]
        outputs.append(f"[v{n}][a{n}]")
    (folder/"check.ass").write_text(txt,encoding="utf-8-sig")
    filters.append("".join(outputs)+f"concat=n={len(cuts)}:v=1:a=1[video][a];[video]ass=check.ass[v]")
    media(*args,"-filter_complex",";".join(filters),"-map","[v]","-map","[a]",
          *output_options(enc),dest,cwd=folder)
