"""Build just the multi-camera windows and overlay them on the unchanged lead clock."""
from __future__ import annotations

import math

import numpy as np

from core import media


def panel(p, event, part, index, width, height):
    """Map BOTH streams from the vocal onset, even if the picture is only revealed later."""
    fps = p.fps
    video = p.info[part.key][0]
    seek = max(0, math.floor(part.start)-2)
    args = ["-threads", 2, "-ss", seek, "-t", f"{part.end-seek+1:.6f}", "-i", p.files[part.key]]
    take = p.stages[event.clip] if part.lead else p.takes[part.key]
    bright, contrast, sat = (float(take.get(k, default)) for k, default in
                             (("brightness", 0), ("contrast", 1), ("saturation", 1)))
    if not (-.15 <= bright <= .15 and .8 <= contrast <= 1.2 and .8 <= sat <= 1.2):
        raise ValueError("请检查分屏校色范围")
    chain = (f"[{index}:{video['index']}]settb=AVTB,setpts=(PTS-{part.start:.9f}/TB)/{part.tempo:.12f},"
             f"fps={fps}:start_time=0,trim=start_frame={event.show-event.first}:end_frame={event.hide-event.first},"
             f"settb=1/{fps},setpts=N,"
             f"scale={width}:{height}:force_original_aspect_ratio=increase:force_divisible_by=2:"
             "reset_sar=1:flags=lanczos:out_color_matrix=bt709:out_range=tv,"
             f"crop={width}:{height}:(iw-ow)*{part.x:.9f}:(ih-oh)*{part.y:.9f},setsar=1,format=yuv420p,"
             f"eq=brightness={bright}:contrast={contrast}:saturation={sat}")
    return args, chain


def stack(p, event, first_input, prefix, canvas=(1920, 1080)):
    """Only adjacent edge strips overlap. Chroma planes use their own W/H coordinates."""
    width, height = canvas
    columns = event.layout == "columns"
    extent = width if columns else height
    count = len(event.parts)
    blend = event.feather
    if width % 2 or height % 2 or extent % (2*count) or extent//count <= blend:
        raise ValueError("分屏宽高应按偶数像素均分，并为融合区留出空间")
    cell = extent//count
    pos = "(X+0.5)/W" if columns else "(Y+0.5)/H"
    weight = f"(0.5-0.5*cos(PI*{pos}))"
    args, fx, stripes = [], [], []
    for i, part in enumerate(event.parts):
        left = blend//2 if i else 0
        right = blend//2 if i+1 < count else 0
        size = cell + left + right
        w, h = (size, height) if columns else (width, size)
        src, chain = panel(p, event, part, first_input+i, w, h)
        args.extend(src)
        tag = f"{prefix}p{i}"
        crops = [("L", 0, 2*left), ("C", 2*left, cell-left-right), ("R", size-2*right, 2*right)]
        crops = [(key, offset, span) for key, offset, span in crops if span]
        if len(crops) == 1:
            fx.append(f"{chain}[{tag}C]")
        else:
            fx.append(f"{chain},split={len(crops)}" + "".join(f"[{tag}raw{k}]" for k, _, _ in crops))
            for k, offset, span in crops:
                crop = f"{span}:{height}:{offset}:0" if columns else f"{width}:{span}:0:{offset}"
                fx.append(f"[{tag}raw{k}]crop={crop}[{tag}{k}]")
        if left:
            fx.append(f"[{prefix}p{i-1}R][{tag}L]blend=all_expr='A+(B-A)*{weight}':shortest=1[{tag}seam]")
            stripes.append(f"[{tag}seam]")
        stripes.append(f"[{tag}C]")
    join = "hstack" if columns else "vstack"
    fx.append("".join(stripes)+f"{join}=inputs={len(stripes)}:shortest=1,setsar=1[{prefix}split]")
    return args, fx


def overlay_all(p, inputs, graph):
    source = "solo"
    for i, event in enumerate(p.choruses):
        prefix = f"duet{i}"
        args, fx = stack(p, event, inputs.count("-i"), prefix)
        inputs.extend(args)
        graph.extend(fx)
        fade = ""
        if event.fade:
            fade = (f"fade=t=in:s=0:n={event.fade}:alpha=1,"
                    f"fade=t=out:s={event.hide-event.show-event.fade}:n={event.fade}:alpha=1,")
        graph.append(f"[{prefix}split]format=yuva420p,{fade}settb=1/{p.fps},setpts=N+{event.show}[{prefix}layer]")
        dest = "joined" if i+1 == len(p.choruses) else prefix+"done"
        graph.append(f"[{source}][{prefix}layer]overlay=eof_action=pass:repeatlast=0:format=yuv420:"
                     f"enable='between(n,{event.show},{event.hide-1})'[{dest}]")
        source = dest


def interior(event):
    lo, hi = event.show+event.fade, event.hide-event.fade-1
    return sorted({lo, (lo+hi)//2, hi})


def samples(p, event):
    """Check actual panel coverage and score watermark positions on the combined shot."""
    args, fx = stack(p, event, 0, "view")
    indices = sorted({event.show, *interior(event), event.hide-1})
    select = "+".join(f"eq(n,{i-event.show})" for i in indices)
    fx.append(f"[viewsplit]select='{select}',scale=640:360:flags=area,format=gray[thumb]")
    raw = media("-v", "error", "-copyts", "-start_at_zero", "-filter_complex_threads", 4, *args,
                "-filter_complex", ";".join(fx), "-map", "[thumb]", "-fps_mode", "passthrough",
                "-f", "rawvideo", "-", binary=True)
    if len(raw) != len(indices)*640*360:
        raise ValueError("合唱分屏缺帧，请核对各路原片和变速余量")
    return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 360, 640)


def stills(p, film):
    """Decoded before / full split / return frames. Contact sheets stay out of output/."""
    for i, event in enumerate(p.choruses, 1):
        frames = interior(event)
        total = sum(round((s["end"]-s["start"])*p.fps) for s in p.stages)
        # Six views include a transition frame. For a hard cut take another stable
        # frame instead. Let tile pad short grids explicitly rather than emit an empty UV plane.
        entry = event.show + (event.fade//2 if event.fade else (event.hide-event.show)//4)
        picks = sorted({max(0, event.show-1), entry, *frames, min(total-1, event.hide)})
        select = "+".join(f"eq(n,{n})" for n in picks)
        media("-v", "error", "-i", film, "-an", "-vf",
              f"select='{select}',scale=640:360:flags=area,tile=2x{(len(picks)+1)//2}:color=black",
              "-frames:v", 1, "-q:v", 2, p.analysis/f"chorus-preview-{i:02}.jpg")


def audit_windows(p, work, film, cuts, credit_xy):
    """Compare decoded panels to the corresponding source composition and AAC to the pre-master sum."""
    from audit_cuts import mono, sound_match, window
    from relay_video import relay_graph

    # Include the reveal, fade boundary and return as well as every ordinary cut
    # probe that no longer represents a single full-frame camera.
    total = sum(round((s["end"]-s["start"])*p.fps) for s in p.stages)
    visible = {y for y in cuts if any(c.show <= y < c.hide for c in p.choruses)}
    for c in p.choruses:
        visible.update(x for x in (c.show-1, c.show, *interior(c), c.hide-1, c.hide) if 0 <= x < total)
    order = sorted(visible)
    select = "+".join(f"eq(n,{x})" for x in order)
    filters = f"select='{select}',scale=320:180:flags=area,format=gray"
    args, fx = relay_graph(p, p.stages, work, False, credit_xy)
    fx.append(f"[final]{filters}[small]")
    script = work/"verify-split.ffgraph"
    script.write_text(";".join(fx), encoding="utf8")
    tail = ["-fps_mode", "passthrough", "-f", "rawvideo", "-"]
    reference = media("-v", "error", "-copyts", "-start_at_zero", "-filter_complex_threads", 6,
                      *args, "-/filter_complex", script, "-map", "[small]", *tail, cwd=work, binary=True)
    encoded = media("-v", "error", "-i", film, "-an", "-vf", filters, *tail, binary=True)
    if len(reference) != len(encoded) or len(encoded) != len(order)*320*180:
        raise ValueError("分屏同步抽查缺帧")
    expected = np.frombuffer(reference, np.uint8).reshape(-1, 180, 320).astype("float32")
    actual = np.frombuffer(encoded, np.uint8).reshape(-1, 180, 320).astype("float32")
    errors = {}
    for index, y in enumerate(order):
        c = next((c for c in p.choruses if c.show <= y < c.hide), None)
        delta = np.abs(expected[index]-actual[index])
        panels = np.array_split(delta, len(c.parts), axis=int(c.layout == "columns")) if c else [delta]
        errors[y] = [round(float(np.mean(panel)), 3) for panel in panels]
        if max(errors[y]) > 4:
            raise ValueError(f"第 {y} 帧分屏与源画面差异过大 {errors[y]}")
    ref = mono(work/"mix.wav")
    audio = mono(film)
    reports = []
    for c in p.choruses:
        t = max(.61, min((c.first+c.last)/(2*p.fps), total/p.fps-.61))
        result = sound_match(window(ref, t), window(audio, t))
        if abs(result["lag_ms"]) > 12 or not result["correlation"] >= .94:
            raise ValueError(f"合唱母带与 AAC 不匹配 {t:.3f} s {result}")
        reports.append(dict(audio_s=t, audio=result, first_frame=c.first, end_frame=c.last,
                            show_frame=c.show, hide_frame=c.hide, ids=[a.key for a in c.parts],
                            panel_mae={str(n): errors[n] for n in order if c.show-1 <= n <= c.hide}))
    return reports, ref, errors
