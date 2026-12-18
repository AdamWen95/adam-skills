"""Per-show audio, beat and harmony measurements. No external soundtrack input."""
import numpy as np
import pyloudnorm as pyln
import soundfile as sf
from core import RATE, media, save, write_rows

NOTES = "C C# D Eb E F F# G Ab A Bb B".split()
METER = pyln.Meter(RATE)


def read_audio(p,s):
    """Use source timestamps on both streams, with zero at container start."""
    key=s["id"]
    duration=p.info[key][2]
    if duration>1200:
        raise ValueError(f"{key} 超过 20 分钟，请先保留完整单曲和前后余量")
    wav = p.cache / (key+".wav")
    media("-copyts","-start_at_zero","-i",p.files[key],"-map","0:a:0","-vn","-af",
          "aresample=48000:async=1:first_pts=0","-ar",RATE,"-ac","2","-c:a","pcm_f32le",wav)
    a,sr=sf.read(wav,always_2d=True,dtype="float32")
    if sr!=RATE or len(a)<round(s["end"]*RATE)-1:
        raise ValueError(f"{key} 音频不足")
    lufs=METER.integrated_loudness(a)
    if not np.isfinite(lufs):
        raise ValueError(f"{key} 无有效响度")
    return a,float(lufs)


def harmonic_profile(chroma):
    profiles=[]
    for mode,template in [("maj",[6.35,2.23,3.48,2.33,4.38,4.09,2.52,5.19,2.39,3.66,2.29,2.88]),
                          ("min",[6.33,2.68,3.52,5.38,2.60,3.53,2.54,4.75,3.98,2.69,3.34,3.17])]:
        for i,note in enumerate(NOTES):
            score = np.corrcoef(np.roll(template,i),chroma.mean(axis=1))[0,1]
            profiles.append((float(score),note+":"+mode))
    return sorted(profiles,reverse=True)[:2]


def analyze(p):
    import librosa as lr
    from scipy.spatial.distance import cdist
    from scipy.ndimage import uniform_filter1d
    from scipy.signal import find_peaks
    sr,hop = 22050,1024
    # Four feature frames per second for DTW. Bound memory for unusually long takes.
    step=5
    dt=hop*step/sr
    summary,features={},{}
    for s in p.takes.values():
        key=s["id"]
        a,lufs=read_audio(p,s)
        y=lr.resample(a.mean(axis=1),orig_sr=RATE,target_sr=sr)
        del a
        if len(y)>sr*660:
            raise ValueError("单曲对齐最长 11 分钟，请缩短原片头尾")
        rms=lr.feature.rms(y=y,frame_length=4096,hop_length=hop)[0]
        db=lr.amplitude_to_db(rms,ref=1.)
        music=np.flatnonzero(db>max(-58,float(np.percentile(db,90))-36))
        env=lr.onset.onset_strength(y=y,sr=sr,hop_length=hop)
        tempi=lr.feature.tempo(onset_envelope=env,sr=sr,hop_length=hop,ac_size=12,aggregate=None)
        chroma=lr.feature.chroma_cqt(y=y,sr=sr,hop_length=hop)
        smooth=uniform_filter1d(chroma,9,axis=1,mode="nearest")
        features[key]=lr.util.normalize(smooth[:,::step],norm=2)
        valleys=set(find_peaks(-uniform_filter1d(db,5),distance=round(.55*sr/hop),prominence=4)[0])
        templates=[]
        for i,note in enumerate(NOTES):
            for third,mode in [(4,"maj"),(3,"min")]:
                v=np.zeros(12); v[[i,(i+third)%12,(i+7)%12]]=[1.,.8,.85]
                templates.append((note+":"+mode,v/np.linalg.norm(v)))
        rows=[]
        for i in sorted(set(range(0,min(chroma.shape[1],len(db)),11))|valleys):
            if i>=chroma.shape[1]:
                continue
            c=smooth[:,i]
            scores=sorted([(float(t@c/(np.linalg.norm(c)+1e-8)),ch) for ch,t in templates],reverse=True)
            rows.append({"time_s":round(i*hop/sr,3),"rms_db":round(float(db[i]),2),
                         "local_bpm_est":round(float(tempi[min(i,len(tempi)-1)]),1),
                         "chord_est":scores[0][1] if db[i]>-52 else "",
                         "chord_margin":round(scores[0][0]-scores[1][0],3),"quiet_dip":int(i in valleys)})
        write_rows(p.analysis/(key+"-music.csv"),rows)
        summary[key]={"lufs_i":lufs,"active_s":[round(int(t)*hop/sr,3) for t in (music[0],music[-1])],
                      "bpm_est":round(float(np.median(tempi)),1),"key_candidates":harmonic_profile(chroma)}
    ref=features[p.cfg["reference"]]
    for key,f in features.items():
        if key==p.cfg["reference"]:
            continue
        # Compare in all 12 keys on decimated features, only warp the feature index.
        # Audio and picture retain original speed and pitch.
        opts=[]
        for shift in range(-6,6):
            cost=cdist(ref[:,::4].T,np.roll(f[:,::4],shift,axis=0).T,"sqeuclidean")
            dist,path=lr.sequence.dtw(C=cost)
            opts.append((float(dist[-1,-1]/len(path)),shift))
        opts.sort()
        shift=opts[0][1]
        dist,path=lr.sequence.dtw(C=cdist(ref.T,np.roll(f,shift,axis=0).T,"sqeuclidean"))
        summary[key].update(feature_shift_to_reference=shift,shift_margin=opts[1][0]-opts[0][0],
                            dtw_cost=float(dist[-1,-1]/len(path)))
        write_rows(p.analysis/(key+"-dtw.csv"),[
            {"reference_s":round(x*dt,3),"source_s":round(y*dt,3)} for x,y in path[::-1]])
    save(p.analysis/"music.json",summary)
    return summary


def prepare(p):
    tracks={}; levels={}
    for s in p.takes.values():
        tracks[s["id"]],levels[s["id"]]=read_audio(p,s)
    # Match levels on complete takes, never normalize individual vocal phrases.
    base=float(np.median(list(levels.values())))
    for key in tracks:
        # Differing applause and spoken intros bias the full-song reading.
        # A small, auditioned offset applies to the entire performance.
        offset=float(p.takes[key].get("match_gain_db",0))
        if not -3<=offset<=3:
            raise ValueError(f"{key} 的额外电平微调须在 ±3 dB 内")
        tracks[key] *= 10**((base-levels[key]+offset)/20)
    return tracks,levels


def segment(track,start,end):
    lo,hi=round(start*RATE),round(end*RATE)
    return track[lo:hi].copy()


def join(a,b,tracks,mode):
    """Center overlap on the picture cut. Keep timeline length unchanged."""
    left,right=tracks[a["id"]],tracks[b["id"]]
    x,y=round(a["end"]*RATE),round(b["start"]*RATE)
    r=min(round(a["fade"]*RATE/2),len(left)-x,y)
    if mode=="dip" or r<240:
        r=round(.009*RATE)
        ramp=np.linspace(0,1,r,dtype=np.float32)[:,None]
        return np.concatenate((left[x-r:x]*(1-ramp),right[y:y+r]*ramp)),"9 ms 淡出入"
    theta=np.linspace(0,np.pi/2,r*2,dtype=np.float32)[:,None]
    return (left[x-r:x+r]*np.cos(theta)+right[y-r:y+r]*np.sin(theta),
            f"{2000*r/RATE:.1f} ms 等功率叠化")


def boundary_loss(arr,ix):
    # Artifact metric only. Cannot judge whether lyrics are intact.
    x=arr[ix-RATE:ix+RATE].mean(axis=1)
    env=np.sqrt(np.mean(x.reshape(-1,960)**2,axis=1)+1e-12)
    db=20*np.log10(env+1e-7)
    slopes=np.abs(np.diff(x))
    transient=np.max(slopes[RATE-120:RATE+120])/(np.percentile(slopes,99.9)+1e-7)
    return float(np.max(np.abs(np.diff(db[46:54])))+transient)


def assemble(stages,tracks,choices,*,voices=()):
    parts=[segment(tracks[s["id"]],s["start"],s["end"]) for s in stages]
    out=np.concatenate(parts)
    for start, audio in voices:
        out[start:start+len(audio)] += audio
    times=np.cumsum([len(a) for a in parts])[:-1]
    methods=[]; losses=[]
    for i,ix in enumerate(times):
        audio,desc=join(stages[i],stages[i+1],tracks,choices[i])
        r=len(audio)//2
        out[ix-r:ix+r]=audio
        losses.append(boundary_loss(out,ix))
        methods.append(desc)
    methods.append("尾声 1.6 秒淡出")
    for start,length in [(True,.32),(False,1.6)]:
        n=round(length*RATE)
        ramp=np.sin(np.linspace(0,np.pi/2,n,dtype=np.float32))[:,None]
        if start: out[:n]*=ramp
        else: out[-n:]*=ramp[::-1]
    return out,methods,losses,times/RATE


def master(p,arr,folder,headroom=-2.0):
    path=folder/"master.wav"
    gain=p.cfg["target_lufs"]-METER.integrated_loudness(arr)
    raw=folder/"mix.wav"
    sf.write(raw,arr,RATE,subtype="FLOAT")
    # Limiter at 4x rate for intersample peaks, then measure the encoded AAC separately.
    for attempt in range(3):
        fx=(f"volume={gain:.5f}dB,aresample=192000,"
            f"alimiter=limit={10**(headroom/20):.7f}:level=false:latency=1:attack=5:release=80,aresample=48000")
        media("-i",raw,"-af",fx,"-c:a","pcm_f32le",path,cwd=folder)
        a,sr=sf.read(path,always_2d=True,dtype="float32")
        loudness=METER.integrated_loudness(a)
        if not np.isfinite(loudness) or abs(len(a)-len(arr))>2:
            raise ValueError("母带长度或响度异常")
        if abs(loudness-p.cfg["target_lufs"])<.18:
            return path
        gain+=p.cfg["target_lufs"]-loudness
    raise RuntimeError("母带响度未收敛，请检查素材动态")
