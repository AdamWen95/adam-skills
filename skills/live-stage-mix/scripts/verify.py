"""Checks on decoded deliverables, including measured post-AAC peak, never source guesses."""
import json
import re
import numpy as np
import soundfile as sf
from scipy.signal import correlate, correlation_lags
from core import RATE, media, probe_file


def loudness(path):
    result=media("-i",path,"-vn","-af","loudnorm=I=-15:LRA=12:TP=-1.5:print_format=json","-f","null","-")
    data=json.loads(result[result.rindex("{"):result.rindex("}")+1])
    return {name:float(data["input_"+name]) for name in ("i","tp","lra")}


def inspect_video(p,path,duration,cues=(),master=None,measure=True):
    v,a,d=probe_file(path)
    if (v["codec_name"],v["width"],v["height"],a["codec_name"],a["sample_rate"],a["channels"])!=(
            "h264",1920,1080,"aac","48000",2):
        raise ValueError("封装/采样参数错误")
    af,vf=float(a["duration"]),float(v["duration"])
    if max(abs(af-duration),abs(vf-duration),abs(af-vf),abs(d-duration))>1/p.fps+.005:
        raise ValueError(f"声画流时长不一致: {af}, {vf}, {duration}")
    if abs(float(a["start_time"])-float(v["start_time"]))>1/p.fps:
        raise ValueError("首帧时间戳偏差过大")
    result=media("-xerror","-i",path,"-vf","blackdetect=d=0.08:pix_th=0.08:pic_th=0.99",
                 "-af","silencedetect=n=-55dB:d=0.22","-f","null","-")
    black=re.findall(r"black_start:([\d.]+) black_end:([\d.]+)",result)
    silence=re.findall(r"silence_start: ([\d.]+)",result)
    issues=[f"黑场 {x}~{y}" for x,y in black if float(x)>2 and float(y)<duration-2]
    issues += [f"静音 {x}" for x in silence if .4<float(x)<duration-1.6]
    report={"duration_s":d,"video_s":vf,"audio_s":af,"black":black,"silence_start":silence,
            "flags":issues,"needs_listening":True,"cuts":[]}
    if measure:
        report.update(loudness(path))
        if not -16<=report["i"]<=-14 or report["tp"]> -1:
            issues.append("AAC 实测响度或真峰不在目标内")
    for t in cues:
        raw=media("-ss",f"{t-1:.8f}","-t","2","-i",path,"-vn","-ar",RATE,"-ac",2,
                  "-f","f32le","-",binary=True)
        a=np.frombuffer(raw,dtype="<f4").reshape((-1,2))
        if len(a)!=2*RATE:
            raise ValueError("切点音频长度异常")
        levels=10*np.log10(np.mean(a.reshape((2,RATE,2))**2,axis=(1,2))+1e-12)
        jump=round(float(levels[1]-levels[0]),3)
        check={"time_s":float(t),"rms_delta_1s_db":jump}
        if abs(jump)>6: issues.append(f"{t:.3f} s 切点前后 1 秒能量差 {jump} dB")
        if master:
            ref=sf.read(master,start=round((t-1)*RATE),frames=2*RATE,dtype="float32")[0]
            corr=correlate(a.mean(axis=1),ref.mean(axis=1),mode="full",method="fft")
            lag=int(correlation_lags(len(a),len(ref))[np.argmax(corr)])
            check["aac_vs_master_ms"]=round(lag*1000/RATE,2)
            if abs(lag)>RATE*.012:
                issues.append(f"{t:.3f} s AAC 相对母带偏移超 12 ms")
        report["cuts"].append(check)
    return report
