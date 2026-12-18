"""Choose one clear, stable credit position across the whole cut and render an RGBA layer."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


DEFAULT = {"text": "AdamWen", "opacity": .35, "position": "auto"}
POSITIONS = {
    "top-right": (1., 0.), "top-left": (0., 0.), "top-center": (.5, 0.),
    "upper-right": (.75, 0.), "upper-left": (.25, 0.),
    "right": (1., .5), "left": (0., .5),
    "bottom-right": (1., 1.), "bottom-left": (0., 1.), "bottom-center": (.5, 1.),
    "upper-middle": (.5, .22), "center": (.5, .5),
}


@dataclass(frozen=True)
class Placement:
    layer: Image.Image
    xy: tuple[int, int]
    report: dict


def options(value, canvas=(1920, 1080)):
    if value is False:
        return None
    if not isinstance(canvas, (tuple,list)) or len(canvas)!=2 or any(type(n) is not int or not 64<=n<=16384 for n in canvas):
        raise ValueError("水印画布尺寸无效")
    if not isinstance(value, dict) or value.keys() - {"text", "opacity", "position", "avoid"}:
        raise ValueError("watermark 应为 false 或包含 text、opacity、position、avoid 的对象")
    cfg = {**DEFAULT, "avoid": [], **value}
    text, alpha = cfg["text"], cfg["opacity"]
    if not isinstance(text, str) or not text.strip() or len(text) > 64 or not text.isprintable():
        raise ValueError("水印需要 1–64 个可打印的单行字符")
    if type(alpha) not in (int, float) or not 0 < alpha <= 1 or round(255*alpha)==0:
        raise ValueError("水印 opacity 需在 0 到 1 之间且 8 位透明通道可见，关闭请用 false")
    if not isinstance(cfg["position"], str) or cfg["position"] not in ("auto", *POSITIONS):
        raise ValueError("水印 position 无效")
    areas = cfg["avoid"]
    if not isinstance(areas, list) or len(areas) > 64:
        raise ValueError("watermark.avoid 应为最多 64 个矩形")
    for rect in areas:
        if not isinstance(rect, list) or len(rect) != 4 or not all(type(n) is int for n in rect):
            raise ValueError("每处避让区用 [x,y,宽,高] 四个整数表示")
        x, y, w, h = rect
        if not (0 <= x < x+w <= canvas[0] and 0 <= y < y+h <= canvas[1]):
            raise ValueError("水印避让区超出成片或面积为零")
    return cfg


def artwork(cfg, canvas):
    scale = min(canvas)/1080
    size = round(54*scale*3)
    pad = max(2, round(10*scale))
    font = ImageFont.truetype("seguisb.ttf", size)
    label = cfg["text"]
    missing = bytes(font.getmask("\U0010ffff"))
    if any(not ch.isspace() and bytes(font.getmask(ch)) == missing for ch in set(label)):
        raise ValueError("水印字体不含指定字形，请改用支持该文案的专用排版")
    left, top, right, bottom = font.getbbox(label)
    if right-left > canvas[0]*2.25:
        raise ValueError("水印文案过宽，请缩短文案")
    ink = Image.new("L", (right-left+8, bottom-top+8))
    ImageDraw.Draw(ink).text((4-left, 4-top), label, fill=255, font=font)
    bounds = ink.getbbox()
    if not bounds:
        raise ValueError("水印字形为空")
    ink = ink.crop(bounds)
    ink = ink.resize((round(ink.width/3), round(ink.height/3)), Image.Resampling.LANCZOS)
    mask = Image.new("L", (ink.width+2*pad, ink.height+2*pad))
    mask.paste(ink, (pad, pad))
    blur = mask.filter(ImageFilter.MaxFilter(2*max(1, round(2*scale))+1))
    blur = blur.filter(ImageFilter.GaussianBlur(2.6*scale))
    shadow = Image.new("RGBA", mask.size)
    shadow.putalpha(blur.point(lambda p: round(p*cfg["opacity"]*.17/.35)))
    white = Image.new("RGBA", mask.size, "white")
    white.putalpha(mask.point(lambda p: round(p*cfg["opacity"])))
    return Image.alpha_composite(shadow, white), pad


def intersects(a, b):
    x, y, w, h = a
    u, v, r, s = b
    return x < u+r and u < x+w and y < v+s and v < y+h


def detail(frame, rect, canvas):
    """A texture/brightness estimate, not an assertion that a logo was recognised."""
    x, y, w, h = rect
    sx, sy = frame.shape[1]/canvas[0], frame.shape[0]/canvas[1]
    area = frame[int(y*sy):math.ceil((y+h)*sy), int(x*sx):math.ceil((x+w)*sx)]
    crop = area.astype(np.float32)
    edge = np.maximum(np.abs(np.diff(crop, axis=0))[:, :-1], np.abs(np.diff(crop, axis=1))[:-1])
    return float((edge > 26).mean() + .30*(edge > 75).mean() + .20*(crop > 208).mean())


def plan(value, canvas, frames, *, reserved=()):
    """frames are small, final-aspect grayscale images. Rectangles use full output pixels."""
    cfg = options(value, canvas)
    if cfg is None:
        return None
    width, height = canvas
    layer, pad = artwork(cfg, canvas)
    mx, my = (round(n*min(canvas)/1080)-pad for n in (76, 56))
    free_x, free_y = width-2*mx-layer.width, height-2*my-layer.height
    if min(mx, my, free_x, free_y) < 0:
        raise ValueError("成片过小或文案过长，无法留出水印安全边距")
    manual = cfg["position"] != "auto"
    boxes = {}
    for name, (x, y) in POSITIONS.items():
        if manual and name != cfg["position"]:
            continue
        # Overlay on 4:2:0 must start on an even pixel.
        box = (2*round((mx+free_x*x)/2), 2*round((my+free_y*y)/2), *layer.size)
        if not any(intersects(box, area) for area in (*reserved, *cfg["avoid"])):
            boxes[name] = box
    if not boxes:
        raise ValueError("水印位置与保留区冲突，请检查 position 或 avoid，也可按用户要求关闭")
    scores = {name: [] for name in boxes}
    count = 0
    for frame in frames:
        if frame.ndim != 2 or min(frame.shape) < 64:
            raise ValueError("水印选位需要灰度样帧")
        count += 1
        for name, rect in boxes.items():
            scores[name].append(detail(frame, rect, canvas))
    if not count and not manual:
        raise ValueError("自动水印选位缺少样帧")
    # A persistent logo on even one short stage matters. Avoid chasing individual moving heads.
    rank = {k: round(.65*max(v)+.35*float(np.mean(v)), 5) if v else 0. for k,v in scores.items()}
    clean = [k for k,score in rank.items() if score < .075]
    chosen = clean[0] if clean else min(rank, key=rank.get)
    x,y,w,h = boxes[chosen]
    report = dict(text=cfg["text"], opacity=cfg["opacity"], position=chosen,
                  ink_xywh=[x+pad, y+pad, w-2*pad, h-2*pad], sample_count=count,
                  scores=rank, all_busy=not bool(clean), manual=manual)
    return Placement(layer, (x,y), report)


def sample(p):
    from core import media
    for stage in p.stages:
        key = stage["id"]
        duration = stage["end"]-stage["start"]
        n = min(6, max(3, math.ceil(duration/5)))
        for sec in np.linspace(stage["start"]+.45, stage["end"]-.45, n):
            raw = media("-v","error","-ss",f"{sec:.6f}","-i",p.files[key],
                        "-map",f"0:{p.info[key][0]['index']}","-frames:v",1,
                        "-vf","scale=640:360:force_original_aspect_ratio=decrease:reset_sar=1:"
                        "flags=area,pad=640:360:(ow-iw)/2:(oh-ih)/2,format=gray",
                        "-f","rawvideo","-",binary=True,timeout=45)
            if len(raw) != 640*360:
                raise ValueError(f"水印选位缺少 {key} 在 {sec:.2f} 秒的画面")
            yield np.frombuffer(raw, dtype=np.uint8).reshape(360,640)
    for event in getattr(p, "choruses", ()):
        from split_screen import samples
        yield from samples(p, event)


def prepare_credit(p, work):
    cfg = p.cfg.get("watermark", False)
    if cfg is False:
        return None
    # These areas are painted later by the title / year / lyric layers of this workspace.
    widths = []
    for field, font, size, spacing in (("song","NotoSerifSC-VF.ttf",122,34), ("artist","msjh.ttc",45,15)):
        label = p.cfg[field]
        face = ImageFont.truetype(font, size)
        widths.append(math.ceil(face.getlength(label)) + spacing*len(label))
    half = min(960, math.ceil(max(widths)/2) + 40)
    reserved = [(960-half, 334, 2*half, 360)]
    if p.cfg.get("lyric_file"):
        from relay_video import read_lines
        serif = ImageFont.truetype("NotoSerifSC-VF.ttf", 62)
        english = ImageFont.truetype("georgia.ttf", 64)
        lines = read_lines(p)
        width = max((english if line.isascii() else serif).getlength(line)+5*len(line)
                    for _, _, line in lines)
        half = min(960, math.ceil(width/2) + 50)
        reserved.append((960-half, 900, 2*half, 180))
    if p.cfg.get("lyric_file") or any(s.get("show_label",True) for s in p.stages):
        reserved.append((0, 780, 860, 152))
    credit = plan(cfg, (1920,1080), sample(p), reserved=reserved)
    credit.layer.save(work/"credit.png")
    print("水印",credit.report["position"],credit.report["ink_xywh"],
          "选定区域可能有干扰，请看抽帧。" if credit.report["all_busy"] else "请看抽帧复核。")
    return credit

def preview_credit(p,film):
    """One decoded thumbnail per segment for visual sign-off, outside output/."""
    from core import media
    picks = []
    start = 0
    for s in p.stages:
        n = round((s["end"]-s["start"])*p.fps)
        picks.append(start+n//2)
        start += n
    for event in getattr(p, "choruses", ()):
        picks.append((event.show+event.hide)//2)
    picks = sorted(set(picks))
    select = "+".join(f"eq(n,{i})" for i in picks)
    raw = media("-v","error","-i",film,"-an",
                "-vf",f"select='{select}',scale=640:360:flags=area,format=rgb24",
                "-fps_mode","passthrough","-f","rawvideo","-",binary=True)
    frames = np.frombuffer(raw,dtype=np.uint8).reshape(len(picks),360,640,3)
    sheet = Image.new("RGB",(1280,360*((len(picks)+1)//2)))
    for i, frame in enumerate(frames):
        sheet.paste(Image.fromarray(frame),(640*(i%2),360*(i//2)))
    sheet.save(p.analysis/"watermark-preview.jpg",quality=94)
