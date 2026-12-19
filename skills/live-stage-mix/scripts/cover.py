"""Prepare concert stills or encode an already composed cover. No image generation here."""
import argparse
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from tempfile import TemporaryDirectory, mkdtemp
from subprocess import TimeoutExpired

# focus selects the project's or installed skill's copy of core.
sys.dont_write_bytecode = True
from focus import read_timeline, seconds
from core import clock, media, probe_file, save


LAYOUTS = {
    "horizontal": (1920, 1080, "封面"),
    "vertical": (1080, 1920, "封面（竖版）"),
    "horizontal-4x3": (1920, 1440, "封面（横版4比3）"),
    "vertical-3x4": (1440, 1920, "封面（竖版3比4）"),
}
SHEET_ROWS = 5


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def project_for(path):
    workspace = Path.cwd().resolve()
    skill = Path(__file__).resolve().parents[1]
    film = path.resolve(strict=True)
    root = next((p for p in film.parents if (p/"edit").is_dir() and (p/"output").is_dir()), None)
    if (not root or root == workspace or not root.is_relative_to(workspace)
            or root.is_relative_to(skill) or skill.is_relative_to(root)
            or not film.is_relative_to(root/"output") or not film.is_file() or film.suffix.lower() != ".mp4"):
        raise ValueError("请从歌曲目录上级的工作区运行，指定歌曲项目 output 内的正片 MP4")
    for part in ("cache", "output", "sources", "edit", "edit/cover", "analysis"):
        folder = root/part
        if folder.is_symlink() or folder.resolve() != folder:
            raise ValueError(f"工程目录不能重定向 {part}")
    return root, film


def inside(path, parent):
    if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(parent):
        raise ValueError(f"文件缺失或超出指定目录 {path.name}")
    return path.resolve()


def timeline(root, film, custom):
    table = custom or film.parent/"timeline.csv"
    if custom is None and not table.is_file():
        table = root/"analysis/timeline.csv"
    table = inside(table, root)
    video, _, duration = probe_file(film)
    fps = float(Fraction(video["avg_frame_rate"]))
    rows = read_timeline(table, duration, fps)
    if len(rows) > 36:
        raise ValueError("封面选帧最多支持 36 段正式时间表")
    for i, row in enumerate(rows, 1):
        name = row["原片"]
        if (row["序号"] != str(i) or not name or name != Path(name).name
                or any(c in name for c in "/\\:") or "草案" in row.get("状态", "")):
            raise ValueError(f"第 {i} 段的序号、文件名或正式时间表状态无效")
    return rows


def take_frame(file, at, small):
    scale = "scale=384:216:force_original_aspect_ratio=decrease,pad=384:216:(ow-iw)/2:(oh-ih)/2"
    filters = ["-vf", scale] if small else []
    data = media("-v", "error", "-xerror", "-ss", f"{at:.6f}", "-i", file,
                 "-map", "0:V:0", "-frames:v", 1, *filters, "-c:v", "png",
                 "-f", "image2pipe", "-", binary=True, timeout=45)
    if not data.startswith(b"\x89PNG\r\n\x1a\n"):
        raise ValueError(f"{file.name} 在 {clock(at)} 未解出画面")
    return data


def choices(root, rows, picks):
    if picks and len(picks) > 36:
        raise ValueError("一次最多提取 36 张参考帧")
    jobs = picks or [(str(i), None) for i in range(1, len(rows) + 1)]
    selected = []
    for number, stamp in jobs:
        i = int(number)
        if not 1 <= i <= len(rows):
            raise ValueError("序号超出正式时间表")
        row = rows[i - 1]
        start = seconds(row["原片入点"])
        end = seconds(row["原片出点_不含"])
        times = ([seconds(stamp)] if stamp is not None else
                 [round(start + (end-start)*fraction, 3) for fraction in (0.2, 0.5, 0.8)])
        if any(not start <= t < end or not start <= seconds(clock(t)) < end for t in times):
            raise ValueError(f"第 {i} 段请填写原片时间，入点含、出点不含")
        inside(root/"sources"/row["原片"], root/"sources")
        selected.append(dict(clip=i, stage=row["舞台"], source=row["原片"],
                             source_times=[clock(t) for t in times]))
    return selected


def frames(root, film, sha, args):
    rows = timeline(root, film, args.timeline)
    entries = choices(root, rows, args.pick)
    work = Path(mkdtemp(prefix="cover-", dir=root/"cache"))
    with TemporaryDirectory(dir=work) as tmp:
        scratch = Path(tmp)
        for j, item in enumerate(entries):
            src = inside(root/"sources"/item["source"], root/"sources")
            if args.pick:
                item["image"] = f"ref-{j+1:02}.png"
                data = take_frame(src, seconds(item["source_times"][0]), False)
                (work/item["image"]).write_bytes(data)
                continue
            page, slot = divmod(j, SHEET_ROWS)
            item.update(image=f"sheet-{page+1:02}.jpg", row=slot+1)
            for k, stamp in enumerate(item["source_times"]):
                data = take_frame(src, seconds(stamp), True)
                (scratch/f"{slot*3+k:02}.png").write_bytes(data)
            if slot == SHEET_ROWS-1 or j == len(entries)-1:
                # A short last page must never pick up images from a prior page.
                media("-v", "error", "-xerror", "-i", "%02d.png", "-vf",
                      f"tile=3x{slot+1}:padding=3:margin=3", "-frames:v", 1,
                      "-q:v", 2, "-update", 1, work/item["image"], cwd=scratch, timeout=30)
    save(work/"index.json", dict(film=film.name, sha256=sha, entries=entries))
    print(work)
    print(f"共 {len(entries)} 行，涉及 {len({x['source'] for x in entries})} 份原片。请看图并核对实际场次。")


def dimensions(path, codec):
    info = json.loads(media("-f", "image2", "-pattern_type", "none",
                            "-show_entries", "stream=width,height,codec_name", "-of", "json",
                            path, probe=True, timeout=20))
    video, = info["streams"]
    if video["codec_name"] != codec or min(video["width"], video["height"]) <= 0:
        raise ValueError("封面图片编码或尺寸无效")
    return video["width"], video["height"]


def export(root, film, sha, args):
    width, height, suffix = LAYOUTS[args.layout]
    master = inside(args.master, root/"edit/cover")
    if master.suffix.lower() != ".png":
        raise ValueError("请使用保存在本歌 edit/cover 下的 PNG 原图")
    w, h = dimensions(master, "png")
    if not math.isclose(w/h, width/height, rel_tol=.005):
        raise ValueError(f"原图 {w}×{h} 与目标画幅不符，请先重新构图")
    name = args.name or f"{film.stem}_{suffix}"
    if (not re.fullmatch(r'[^<>:"/\\|?*\x00-\x1f]+', name)
            or name != name.strip(" .") or name.lower().endswith((".jpg", ".jpeg"))
            or Path(name).is_reserved()):
        raise ValueError("请指定普通的封面文件名，不含路径和扩展名")
    target = film.with_name(name+".jpg")
    if target.exists() or target.is_symlink():
        raise FileExistsError("已有同名封面，请先核对版本，另存可用 --name")
    work = Path(mkdtemp(prefix="cover-", dir=root/"cache"))
    preview = work/"preview.jpg"
    with TemporaryDirectory(dir=work) as temp:
        staged = Path(temp)/"cover.jpg"
        media("-v", "error", "-xerror", "-f", "image2", "-pattern_type", "none", "-i", master,
              "-vf", f"scale={width}:{height}:flags=lanczos:out_range=full,setsar=1",
              "-frames:v", 1, "-q:v", 1, "-pix_fmt", "yuvj444p", "-update", 1, staged, timeout=45)
        if dimensions(staged, "mjpeg") != (width, height):
            raise ValueError("导出尺寸与请求不符")
        media("-v", "error", "-xerror", "-i", staged, "-vf", f"scale={width//4}:{height//4}",
              "-frames:v", 1, "-q:v", 2, "-update", 1, preview, timeout=30)
        if dimensions(preview, "mjpeg") != (width//4, height//4) or digest(film) != sha:
            raise ValueError("缩略图检查失败或正片发生变化，未发布封面")
        data = staged.read_bytes()
        with target.open("xb") as out:
            out.write(data)
        if digest(target) != hashlib.sha256(data).hexdigest():
            raise OSError("JPG 写入校验失败")
    print(target)
    print(f"{width}×{height} JPG，{len(data)} 字节。请同时查看原图与缩略图")
    print(preview)


def run():
    parser = argparse.ArgumentParser(description="从原片选封面帧，或将已设计的封面导出成 JPG。")
    sub = parser.add_subparsers(dest="action", required=True)
    sample = sub.add_parser("frames", help="按成片时间表抽取原片候选图或选中的全尺寸参考图")
    output = sub.add_parser("export", help="只做格式和尺寸转换，保留原图及 MP4")
    for command in (sample, output):
        command.add_argument("film", type=Path, help="已定稿的本歌 output 内 MP4")
    sample.add_argument("--timeline", type=Path, help="当前工程内与定稿配套的时间表")
    sample.add_argument("--pick", nargs=2, action="append", metavar=("CLIP", "SOURCE_TIME"),
                        help="正式时间表序号和原片时间，可多次指定")
    output.add_argument("--layout", choices=LAYOUTS, required=True)
    output.add_argument("--master", type=Path, required=True, help="本歌 edit/cover 下的已排版 PNG")
    output.add_argument("--name", help="自定义 JPG 基名，不含路径和扩展名")
    args = parser.parse_args()
    root, film = project_for(args.film)
    sha = digest(film)
    sums = root/"analysis/SHA256SUMS.txt"
    if film.parent == root/"output" and sums.is_file():
        lines = inside(sums, root).read_text(encoding="utf-8-sig").splitlines()
        if not any(line.split(maxsplit=1) == [sha, film.name] for line in lines):
            raise ValueError("正片与工程 SHA256SUMS.txt 不匹配，请核对版本")
    (root/"cache").mkdir(exist_ok=True)
    if args.action == "frames":
        frames(root, film, sha, args)
    else:
        export(root, film, sha, args)


if __name__ == "__main__":
    try:
        run()
    except (KeyError, ValueError, OSError, RuntimeError, ArithmeticError, TimeoutExpired) as exc:
        raise SystemExit(f"封面操作未完成：{exc}") from exc
