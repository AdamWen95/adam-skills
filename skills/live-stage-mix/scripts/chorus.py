"""Concurrent performances on a single, immutable lead timeline."""
from __future__ import annotations

import csv
from dataclasses import dataclass
import hashlib
import math
from pathlib import Path
import re

import numpy as np
import soundfile as sf

from core import RATE, clock, media, write_rows


@dataclass(frozen=True)
class Part:
    key: str
    lead: bool
    start: float
    end: float
    tempo: float
    semitones: float
    gain: float
    x: float
    y: float
    vocal: Path | None
    zero: float


@dataclass(frozen=True)
class Chorus:
    clip: int
    first: int
    last: int
    show: int
    hide: int
    fade: int
    feather: int
    layout: str
    parts: tuple[Part, ...]


def number(obj, name, default=None):
    n = obj.get(name, default)
    if type(n) not in (int, float) or not math.isfinite(n):
        raise ValueError(f"合唱 {name} 需要有限数值")
    return float(n)


def fingerprint(file):
    with file.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def register_guests(p):
    """A singer may only appear in the split. Resolve those IDs from the import list."""
    events = p.cfg["choruses"]
    if not isinstance(events, list) or len(events) > 36:
        raise ValueError("choruses 请按成片顺序填写，最多 36 组")
    unknown = set()
    for event in events:
        if not isinstance(event, dict) or event.keys() - {
            "in_s", "out_s", "reveal_s", "hide_s", "fade_frames", "feather", "parts", "layout"
        }:
            raise ValueError("合唱段含未知字段或格式无效")
        parts = event.get("parts")
        if not isinstance(parts, list) or not 2 <= len(parts) <= 4:
            raise ValueError("每组分屏合唱需要 2–4 个舞台")
        ids = [v.get("id") if isinstance(v, dict) else None for v in parts]
        if not all(isinstance(k, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", k) for k in ids):
            raise ValueError("合唱场次 ID 无效")
        if len(set(ids)) != len(ids):
            raise ValueError("同一场不能重复叠唱")
        unknown.update(set(ids) - p.files.keys())
    if not unknown:
        return
    book = p.root/"sources.csv"
    if not book.is_file() or book.resolve() != book:
        raise ValueError("找不到合唱场次，请检查导入表 sources.csv")
    with book.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            key = row["id"]
            if key not in unknown:
                continue
            name = row["file"]
            if not name or name != Path(name).name or any(c in name for c in "/\\:"):
                raise ValueError(f"{key} 导入表中的源文件名无效")
            file = p.sources/name
            if (file.resolve() != file or file.parent != p.sources or file in p.files.values()
                    or not file.is_file() or fingerprint(file) != row["sha256"]):
                raise ValueError(f"{key} 合唱原片与导入表不符")
            p.files[key] = file
            p.takes[key] = dict(id=key, label=row["label"], file=file.name, end=0, url=row["url"])
            unknown.remove(key)
    if unknown:
        raise ValueError("未导入的合唱场次 " + ", ".join(sorted(unknown)))


def parse_part(p, spec, host, origin, length, known):
    key = spec["id"]
    lead = key == host["id"]
    allowed = {"id", "x", "y", "vocal", "stem_zero_s"}
    if not lead:
        allowed.update({"start", "end", "gain_db", "semitones"})
    if spec.keys() - allowed:
        raise ValueError(f"{key} 声部字段不适用。主场时码与速度随原段。")
    start = origin if lead else number(spec, "start")
    end = start + length if lead else number(spec, "end", start + length)
    speed = (end - start)/length
    video, _, duration = p.info[key]
    if not 0 <= start < end <= min(float(video.get("duration", duration)), duration) + 1e-6:
        raise ValueError(f"{key} 合唱入出点超过原片")
    if (video.get("color_transfer") in ("smpte2084", "arib-std-b67")
            or video.get("field_order") not in ("progressive", "unknown", None)):
        raise ValueError("分屏需使用逐行 SDR 原片")
    pitch = number(spec, "semitones", 0)
    gain = number(spec, "gain_db", 0 if lead else -5)
    if not .92-1e-8 <= speed <= 1.08+1e-8 or abs(pitch) > 2 or not -24 <= gain <= 3:
        raise ValueError(f"{key} 合唱速度、移调或音量超出范围，请缩短或重选乐句")
    x, y = number(spec, "x", .5), number(spec, "y", .5)
    if not 0 <= x <= 1 or not 0 <= y <= 1:
        raise ValueError(f"{key} 分屏取景 x、y 应在 0–1 之间")
    zero = number(spec, "stem_zero_s", 0)
    vocal = None
    if not lead or "vocal" in spec:
        name = spec.get("vocal")
        if not isinstance(name, str) or not re.fullmatch(r"[\w -]+\.wav", name, re.I):
            raise ValueError(f"{key} 需要 edit/vocals 下独立的真实人声 WAV，禁止叠加第二套原声")
        vocal = p.root/"edit"/"vocals"/name
        if vocal.resolve() != vocal or not vocal.is_file() or vocal.is_reserved():
            raise ValueError(f"{key} 人声文件不存在或重定向")
        info = sf.info(vocal)
        if (info.samplerate != RATE or info.channels not in (1, 2) or info.format not in ("WAV", "WAVEX", "RF64")
                or not 0 <= zero <= start or round((end-zero)*RATE) > info.frames):
            raise ValueError(f"{key} 人声须为 48 kHz 单声道或立体声，且完整覆盖唱段")
        signature = fingerprint(vocal)
        if signature in known:
            raise ValueError("各场必须使用独立人声，不能重复同一声轨")
        known.add(signature)
    elif "stem_zero_s" in spec:
        raise ValueError("主场未配置 vocal 时不能设置 stem_zero_s")
    return Part(key, lead, start, end, speed, pitch, gain, x, y, vocal, zero)


def plan(p):
    """Quantize output boundaries once. Keep sub-frame vocal anchors in seconds."""
    events = []
    fps = p.fps
    stops = np.cumsum([round((s["end"]-s["start"])*fps) for s in p.stages]).tolist()
    for item in p.cfg.get("choruses", []):
        first = round(number(item, "in_s")*fps)
        last = round(number(item, "out_s")*fps)
        show = round(number(item, "reveal_s", first/fps)*fps)
        hide = round(number(item, "hide_s", last/fps)*fps)
        fade = item.get("fade_frames", 6)
        feather = item.get("feather", 96)
        layout = item.get("layout", "columns")
        if not 0 <= first <= show < hide <= last <= stops[-1] or last-first < fps:
            raise ValueError("合唱至少一秒且不能越界，分屏须在合唱区间内")
        if events and first < events[-1].last:
            raise ValueError("合唱段重叠或未按时间排序")
        if type(fade) is not int or not 0 <= fade <= fps or hide-show <= 2*fade:
            raise ValueError("分屏淡入淡出帧数无效，请保留完整展示区")
        if (layout not in ("columns", "rows") or type(feather) is not int
                or not 0 <= feather <= 240 or feather % 4):
            raise ValueError("分屏 layout 选 columns 或 rows，融合宽度 feather 为 0–240 内 4 的倍数")
        clip = next(i for i, end in enumerate(stops) if first < end)
        host = p.stages[clip]
        base = stops[clip-1] if clip else 0
        # Keep waveform joins and temporal video dissolves independent from simultaneous vocals.
        for edge, distance, visible in ((clip-1, first-base, show-base), (clip, stops[clip]-last, stops[clip]-hide)):
            if 0 <= edge < len(stops)-1:
                outgoing = p.stages[edge]
                if (distance < math.ceil(max(.009, outgoing["fade"]/2)*fps)
                        or visible < outgoing.get("video_fade_frames", 0)//2):
                    raise ValueError("合唱跨越换场或侵入接点余量，请在同一主场段内留出过渡")
        if not any(v["id"] == host["id"] for v in item["parts"]):
            raise ValueError("分屏必须包含当前位置的主场")
        origin = host["start"] + (first-base)/fps
        known = set()
        parts = tuple(parse_part(p, v, host, origin, (last-first)/fps, known) for v in item["parts"])
        events.append(Chorus(clip, first, last, show, hide, fade, feather, layout, parts))
    return events


def timetable(p, filename, gains=None):
    rows = []
    for i, event in enumerate(p.choruses, 1):
        f = p.fps
        for j, part in enumerate(event.parts, 1):
            visible = lambda at: part.start+(at-event.first)*part.tempo/f
            rows.append({"合唱组":i, "主时间线段":event.clip+1, "声部":"主场及伴奏" if part.lead else "独立人声",
                         "布局":event.layout, "屏序":j, "舞台":p.takes[part.key]["label"], "ID":part.key,
                         "原片":p.files[part.key].name, "音源":p.files[part.key].name if part.lead else part.vocal.name,
                         "人声文件":part.vocal.name if part.vocal else "", "人声零点_s":part.zero,
                         "原片入点_s":round(part.start, 6), "原片出点_不含_s":round(part.end, 6),
                         "成片合唱入点":clock(event.first/f), "成片合唱出点_不含":clock(event.last/f),
                         "成片分屏入点":clock(event.show/f), "成片分屏出点_不含":clock(event.hide/f),
                         "分屏原片入点_s":round(visible(event.show), 6),
                         "分屏原片出点_不含_s":round(visible(event.hide), 6),
                         "速度倍率":round(part.tempo, 8), "移调半音":part.semitones, "微调_dB":part.gain,
                         "母带前增益_dB":gains[i-1][part.key] if gains else "",
                         "取景x":part.x, "取景y":part.y, "融合宽度_px":event.feather, "显隐帧":event.fade})
    if rows:
        write_rows(p.analysis/filename, rows)


def stereo(a):
    # Match the equal-power mono -> stereo matrix applied by FFmpeg in sound.read_audio.
    return np.repeat(a * math.sqrt(.5), 2, axis=1) if a.shape[1] == 1 else a


def voice(part, samples, original):
    a = round((part.start-part.zero)*RATE)
    b = round((part.end-part.zero)*RATE)
    if abs(part.tempo-1) < 1e-8:
        b = a + samples
    raw, _ = sf.read(part.vocal, start=a, stop=b, dtype="float32", always_2d=True)
    if len(raw) != b-a or not np.isfinite(raw).all() or np.max(np.abs(raw)) < 1e-5:
        raise ValueError(f"{part.key} 人声区间不足、静音或采样无效")
    if original is not None:
        # Catch accidentally supplying the same full stereo mix as its own vocal.
        offset = round(part.start*RATE)
        base = original[offset:offset+len(raw):8].mean(axis=1)
        test = raw[::8].mean(axis=1)
        if len(base) == len(test) and np.std(base) and np.std(test) and np.corrcoef(base, test)[0,1] > .99999:
            raise ValueError(f"{part.key} 人声与原混音近乎相同，请核实分轨")
    if abs(part.tempo-1) < 1e-8 and not part.semitones:
        return stereo(raw)
    # Carry neighbouring audio through Rubber Band and discard its handles after stretching.
    pad = min(a, RATE//2)
    graph = (f"atrim=start_sample={a-pad}:end_sample={b+RATE//2},asetpts=PTS-STARTPTS,"
             f"rubberband=tempo={part.tempo:.12f}:pitch={2**(part.semitones/12):.12f}:formant=preserved,"
             f"atrim=start_sample={round(pad/part.tempo)}:end_sample={round(pad/part.tempo)+samples}")
    data = media("-v", "error", "-i", part.vocal, "-af", graph, "-f", "f32le", "-", binary=True)
    changed = np.frombuffer(data, dtype="<f4").reshape(-1, raw.shape[1])
    if len(changed) != samples or not np.isfinite(changed).all():
        raise ValueError(f"{part.key} 伸缩后人声长度异常，请增加原片余量")
    return stereo(changed)


def rms(a):
    return float(np.sqrt(np.mean(a*a, dtype=np.float64)))


def combine(p, event, tracks, levels):
    """One original lead mix, optionally a lead vocal for metering/listening, never summed twice."""
    lead = next(part for part in event.parts if part.lead)
    size = (event.last-event.first)*(RATE//p.fps)
    start = round(lead.start*RATE)
    bed = tracks[lead.key][start:start+size]
    if len(bed) != size:
        raise ValueError("合唱主场声音不完整")

    def matched(key):
        return float(np.median(list(levels.values())) - levels[key]) + float(p.takes[key].get("match_gain_db", 0))

    gains = {lead.key: round(matched(lead.key), 4)}
    solo = voice(lead, size, None) * 10**(gains[lead.key]/20) if lead.vocal else bed
    isolated = {lead.key: solo}
    extra = np.zeros_like(bed)
    for part in event.parts:
        if part.lead:
            continue
        v = voice(part, size, tracks[part.key])
        if rms(v) < 1e-6:
            raise ValueError("声部过弱，请复核分轨和字头")
        # A supplied lead stem is a level reference only. Otherwise keep each show's full-take match.
        baseline = 20*math.log10(rms(solo)/rms(v)) if lead.vocal else matched(part.key)
        gain = baseline + part.gain
        if abs(baseline) > 24:
            raise ValueError("人声电平相差过大，请查分轨增益或漏唱")
        v = v * 10**(gain/20)
        for previous in isolated.values():
            a, b = previous[::8].mean(axis=1), v[::8].mean(axis=1)
            if np.std(a) and np.std(b) and abs(np.corrcoef(a, b)[0,1]) > .99999:
                raise ValueError("合唱声部近乎重复或反相，请复核实际来源")
        isolated[part.key] = v
        gains[part.key] = round(gain, 4)
        extra += v
    # No step at punch-in/out, and no modification to samples outside this interval.
    ramp = np.sin(np.linspace(0, np.pi/2, round(RATE*.08), dtype="float32"))[:, None]**2
    extra[:len(ramp)] *= ramp
    extra[-len(ramp):] *= ramp[::-1]
    return extra, isolated, gains


def overlays(p, tracks, levels):
    audio, solos, gains = [], [], []
    for event in p.choruses:
        extra, isolated, matched = combine(p, event, tracks, levels)
        audio.append((event.first*(RATE//p.fps), extra))
        solos.append(isolated)
        gains.append(matched)
    return audio, solos, gains


def audition(p, arr, parts):
    """Write one lead / guest(s) / final mix comparison per event at a shared level."""
    folder = p.tests/p.stamp
    folder.mkdir()
    silence = np.zeros((round(.45*RATE), 2), dtype="float32")
    for i, (event, solos) in enumerate(zip(p.choruses, parts, strict=True), 1):
        a, b = event.first*(RATE//p.fps), event.last*(RATE//p.fps)
        lead = next(part for part in event.parts if part.lead)
        order = [key + (" 主场含伴奏" if key == lead.key and lead.vocal is None else " 人声") for key in solos]
        pieces = [*solos.values(), arr[a:b]]
        blocks = []
        for part in pieces:
            sample = part.copy()
            fade = np.linspace(0, 1, 480, dtype="float32")[:, None]
            sample[:480] *= fade
            sample[-480:] *= fade[::-1]
            blocks.extend((sample, silence))
        track = np.concatenate(blocks[:-1])
        track *= min(1., .92/max(1e-6, float(np.max(np.abs(track)))))
        target = folder/f"chorus-{i:02}.wav"
        sf.write(target, track, RATE, subtype="FLOAT")
        print(target, " → ".join([*order, "合唱（母带前）"]), "每段", round((b-a)/RATE, 3), "秒，间隔 0.45 秒")
