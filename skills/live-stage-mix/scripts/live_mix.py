"""Edit local song projects under the caller's working directory."""
import argparse
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import shutil
import sys

# The installer verifies the whole skill tree. Keep Python caches out of it.
sys.dont_write_bytecode = True
from core import Project, clock, probe_file, project_path, save, write_rows
from sound import analyze
from mastering import check, listen, finish
from watermark import DEFAULT as WATERMARK_DEFAULT

RATES = (24, 25, 30, 50, 60)
MEDIA = {".mp4", ".mkv", ".mov", ".webm", ".m4v", ".ts"}
AREAS = ("edit", "sources", "analysis", "cache", "logs", "research", "tests", "output")


def digest(path):
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def local_project(name, new=False):
    if not re.fullmatch(r"[\w-]{1,72}", name) or name.casefold() in {"tools", "research", "scripts"}:
        raise ValueError("目录名请用字母、汉字、数字、下划线或连字符。")
    root = project_path(name)
    if root.is_reserved():
        raise ValueError("请使用工作区中的普通项目文件夹。")
    if new:
        if root.exists():
            raise FileExistsError("同名项目已经存在。修订时请另建版本并保留原件。")
        return root
    if not root.is_dir():
        raise ValueError("项目不存在，请检查项目目录名。")
    for area in AREAS:
        folder = root / area
        if folder.resolve() != folder or folder.is_symlink():
            raise ValueError(f"项目目录重定向，停止写入 {area}")
    return root


def inventory(root, takes):
    """Validate real A/V first. The same upload under two names is not two shows."""
    if not 2 <= len(takes) <= 12:
        raise ValueError("本入口一次导入 2–12 场，每场一个有音画的独立文件。")
    seen = set()
    entries = []
    for i, (label, filename) in enumerate(takes, 1):
        if not label.strip() or any(ch in label for ch in "\r\n{}\\"):
            raise ValueError("请填写有效的舞台名称。")
        file = Path(filename).resolve(strict=True)
        if not file.is_file() or file.suffix.lower() not in MEDIA:
            raise ValueError(f"不支持的原片 {file.name}")
        v, a, duration = probe_file(file)
        if not 5 <= duration <= 660:
            raise ValueError(f"{file.name} 请截成带前后余量的单曲再分析（5–660 秒）。")
        if v.get("color_transfer") in ("smpte2084", "arib-std-b67"):
            raise ValueError("请先把 HDR 原片映射成 SDR 工作副本。")
        key = f"stage{i:02}"
        hash_ = digest(file)
        if hash_ in seen:
            raise ValueError(f"原片内容完全相同，请按演出去重 {file.name}")
        seen.add(hash_)
        stored = file if file.parent == root/"sources" else root/"sources"/(key + file.suffix.lower())
        if stored != file and stored.exists():
            raise FileExistsError(f"不会覆盖 {stored.name}")
        if stored in [e[1] for e in entries]:
            raise ValueError("源文件与复制目标冲突。")
        row = dict(id=key, label=label, file=stored.name, original=file.name, year_evidence="",
                   url="", permission="", duration=duration, dimensions=f"{v['width']}x{v['height']}",
                   fps=v["avg_frame_rate"], audio=a["codec_name"], channels=a["channels"], sha256=hash_)
        entries.append((file, stored, row))
    return entries


def setup(root, args):
    fresh = args.command == "new"
    config = root / "edit" / "project.json"
    if fresh:
        title = args.song.strip()
        if not title or not args.artist.strip():
            raise ValueError("歌手和歌名不能为空")
        # Preserve punctuation in the caption even when it cannot appear in a Windows filename.
        safe = re.sub(r"[^\w .（）-]+", "_", title).strip(" ._")[:80].strip(" .") or args.project
        cfg = dict(song=title, artist=args.artist.strip(), output_name=safe, fps=args.fps,
                   target_lufs=-15, reference="stage01", stages=[], lyric_style="clean",
                   watermark=WATERMARK_DEFAULT.copy())
    else:
        if config.resolve() != config or not config.is_file():
            raise ValueError("仅能向本入口新建的空工程导入")
        cfg = json.loads(config.read_text(encoding="utf-8-sig"))
        if cfg.get("stages") != [] or (root/"edit/local.json").exists() or (root/"sources.csv").exists():
            raise ValueError("已有剪辑或素材清单，拒绝覆盖。")
    entries = inventory(root, args.take) if args.take else []
    if fresh:
        root.mkdir()
        for area in AREAS:
            (root/area).mkdir()
        save(config, cfg)
    if entries:
        # Keep original names outside the project untouched. Pre-existing files in
        # this song's sources/ can be indexed in place after permitted acquisition.
        for src, dst, row in entries:
            if src != dst:
                with src.open("rb") as source, dst.open("xb") as target:
                    shutil.copyfileobj(source, target)
                if digest(dst) != row["sha256"]:
                    raise OSError(f"原片复制校验失败 {dst.name}")
            end = math.floor(row["duration"] * cfg["fps"]) / cfg["fps"]
            cfg["stages"].append(dict(id=row["id"], label=row["label"], file=dst.name, start=0,
                                      end=end, section="", fade=0, video_fade_frames=0, transition=""))
        write_rows(root/"sources.csv", [e[2] for e in entries])
        save(config, cfg)
    print(root)
    print(f"已索引 {len(entries)} 场。完整原片范围仅供分析，请按乐句填写剪辑入出点。")


def locate(p, starts):
    """Map each reference marker separately. Retain ambiguity rather than averaging an entire song."""
    import numpy as np
    seconds = sorted(set(starts))
    ref = p.cfg["reference"]
    report = p.analysis/"alignment-input.json"
    if not report.exists():
        raise ValueError("缺少分析记录，请先运行 analyze。")
    prev = json.loads(report.read_text(encoding="utf-8"))
    if prev["reference"] != ref or prev["hashes"] != hashes(p):
        raise ValueError("参考场次或原片已换，请重新 analyze。")
    if not all(math.isfinite(t) and 0 <= t <= p.info[ref][2] for t in seconds):
        raise ValueError("乐句秒数必须在参考原片内。")
    rows = [dict(reference_s=t, reference_time=clock(t)) for t in seconds]
    for key in p.takes:
        if key == ref:
            continue
        x, y = np.loadtxt(p.analysis/f"{key}-dtw.csv", delimiter=",", skiprows=1).T
        for t, row in zip(seconds, rows):
            if t < x[0] or t > x[-1]:
                row[key+"_s"] = ""
                row[key+"_span_s"] = "超出对齐范围"
                continue
            j = int(np.argmin(abs(x-t)))
            candidates = y[x == x[j]]
            row[key+"_s"] = round(float(np.median(candidates)), 2)
            row[key+"_span_s"] = f"{min(candidates):.2f}–{max(candidates):.2f}"
    path = p.analysis/"phrase-map.csv"
    write_rows(path, rows)
    print(path, len(rows), "个乐句参考点。跨度大或多句映射到同一秒时请回原片核对。")


def hashes(p):
    return {key:digest(file) for key, file in p.files.items()}


def run():
    parser = argparse.ArgumentParser(description="本地多舞台原声接力。在当前工作目录读写歌曲项目。")
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("new", "import", "analyze", "locate", "check", "listen", "finish"):
        opt = sub.add_parser(name)
        opt.add_argument("project", help="当前工作目录下的歌曲文件夹名称")
        if name == "new":
            opt.add_argument("--song", required=True)
            opt.add_argument("--artist", required=True)
            opt.add_argument("--fps", type=int, choices=RATES, default=25)
        if name in {"new", "import"}:
            opt.add_argument("--take", nargs=2, metavar=("LABEL", "FILE"), action="append",
                             required=name=="import", help="每场重复一次。文件位于 sources 下时原地索引。")
        if name == "locate":
            opt.add_argument("seconds", type=float, nargs="+", help="参考文件中的秒数")
        if name == "listen":
            which = opt.add_mutually_exclusive_group(required=True)
            which.add_argument("--cut", type=int, help="换场序号，从 1 开始")
            which.add_argument("--chorus", action="store_true", help="逐组试听主场、各客场独立人声与合唱")
            opt.add_argument("--side", type=float, default=18, help="两边各取秒数，限制在相邻片段内")
    args = parser.parse_args()
    root = local_project(args.project, args.command=="new")
    if args.command in {"new", "import"}:
        return setup(root, args)
    if (root/"edit/local.json").exists():
        raise ValueError("这是既有专用工程，请按其维护入口操作。")
    cfg = root / "edit" / "project.json"
    if cfg.resolve()!=cfg or not cfg.is_file():
        raise ValueError("没有可用的 edit/project.json。")
    if not json.loads(cfg.read_text(encoding="utf-8-sig")).get("stages"):
        raise ValueError("请先用 import 一次导入各场独立原片。")
    p = Project(root, "project.json")
    if p.cfg.get("join_plan"):
        raise ValueError("已有分轨接点，请使用该版本的专用渲染入口。")
    print(p.root, args.command, flush=True)
    p.inspect()
    if args.command == "analyze":
        summary = analyze(p)
        save(p.analysis/"alignment-input.json", dict(reference=p.cfg["reference"], hashes=hashes(p)))
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    elif args.command == "locate":
        locate(p, args.seconds)
    else:
        check(p)
        if args.command=="listen":
            listen(p, args.cut, args.side)
        elif args.command=="finish":
            finish(p)


if __name__ == "__main__":
    try:
        run()
    except (ValueError, OSError, RuntimeError, KeyError, TypeError) as exc:
        if logging.getLogger().handlers:
            logging.exception("操作失败")
        raise SystemExit(f"未完成：{exc}") from exc
