"""Shared local project conventions, timebase and media tool invocation."""
from __future__ import annotations
import csv
from datetime import datetime
import json
import logging
from pathlib import Path
import re
import subprocess as sp

RATE = 48000


def project_path(name):
    """Resolve data relative to the user workspace, never to the installed code."""
    workspace = Path.cwd().resolve()
    skill = Path(__file__).resolve().parents[1]
    root = workspace / name
    if (not root.is_relative_to(workspace) or root == workspace or root.resolve() != root
            or root.is_symlink() or root.is_relative_to(skill) or skill.is_relative_to(root)):
        raise ValueError("请在技能目录外的工作区使用普通歌曲文件夹。")
    return root


def clock(t):
    ms = int(round(t*1000))
    return f"{ms//3600000:02}:{ms//60000%60:02}:{ms//1000%60:02}.{ms%1000:03}"


def write_rows(path, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("'"+v if isinstance(v, str) and v.startswith(("=", "+", "-", "@")) else v)
                             for k, v in row.items()})


def save(path, obj):
    path.write_text(json.dumps(obj, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8")


def media(*args, probe=False, timeout=1200, cwd=None, binary=False):
    cmd = ["ffprobe", "-v", "error"] if probe else ["ffmpeg", "-nostdin", "-hide_banner", "-nostats", "-y"]
    cmd.extend(map(str, args))
    logging.info("%s", sp.list2cmdline(cmd))
    proc = sp.run(cmd, cwd=cwd, stdout=sp.PIPE, stderr=sp.PIPE, timeout=timeout,
                  creationflags=getattr(sp, "CREATE_NO_WINDOW", 0))
    err = proc.stderr.decode("utf-8", errors="replace")
    logging.info("%s", err)
    if proc.returncode:
        raise RuntimeError(f"{cmd[0]} failed ({proc.returncode})\n{err[-1600:]}")
    if binary:
        return proc.stdout
    return proc.stdout.decode("utf8") if probe else err


def probe_file(path):
    info = json.loads(media("-of", "json", "-show_streams", "-show_format", path, probe=True, timeout=35))
    video = next((s for s in info["streams"] if s.get("codec_type") == "video"
                  and not s.get("disposition",{}).get("attached_pic")),None)
    audio = next((s for s in info["streams"] if s.get("codec_type") == "audio"),None)
    if not video or not audio or not info["format"].get("duration"):
        raise ValueError(f"需要同一个文件内有视频和音频，并能读出时长: {path.name}")
    return video, audio, float(info["format"]["duration"])


class Project:
    def __init__(self, root, config=None):
        self.root = project_path(root)
        if config is None:
            # A downloaded source can have different head and tail edits than the public preview.
            config = "local.json" if (self.root / "edit/local.json").is_file() else "project.json"
        if not re.fullmatch(r"[\w-]+\.json", config):
            raise ValueError("请指定 edit 目录中的配置文件名")
        entry = self.root / "edit" / config
        if entry.resolve() != entry:
            raise ValueError("配置文件不能重定向")
        self.cfg = json.loads(entry.read_text(encoding="utf-8-sig"))
        for folder in ["cache","sources","tests","analysis","output","logs"]:
            path = self.root / folder
            if path.resolve() != path:
                raise ValueError(folder)
            path.mkdir(exist_ok=True)
            setattr(self, folder, path)
        logging.basicConfig(filename=self.logs / "mix.log", encoding="utf8", level=logging.INFO,
                            format="%(asctime)s %(message)s", force=True)
        self.name = self.cfg["output_name"]
        self.fps = self.cfg["fps"]
        if not re.fullmatch(r"[\w .（）-]+", self.name) or not self.name.strip(" ."):
            raise ValueError("文件名无效")
        edition=self.cfg.get("edition","")
        if not re.fullmatch(r"[\w（）-]{0,32}",edition):
            raise ValueError("版本名无效")
        self.master_name=f"{self.name}_{edition or '多舞台'}原声接力.mp4"
        self.review_name=f"{self.name}_{edition}换场检查.mp4"
        if self.fps not in [24,25,30,50,60] or not -16 <= self.cfg["target_lufs"] <= -14:
            raise ValueError("请设置常用整数帧率与 -16 至 -14 LUFS 目标")
        self.stages = self.cfg["stages"]
        if any("choruses" in stage or "chorus" in stage for stage in self.stages) or "chorus" in self.cfg:
            raise ValueError("分屏合唱请使用配置顶层的 choruses 数组")
        minimum = 2
        if self.cfg.get("choruses"):
            self.master_name = f"{self.name}_{edition or '多舞台'}分屏合唱.mp4"
            minimum = 1
        if not minimum <= len(self.stages) <= 36:
            raise ValueError(f"请指定 {minimum} 至 36 段主时间线")
        self.files = {}
        self.takes = {}
        for s in self.stages:
            key = s["id"]
            if not re.fullmatch(r"[a-zA-Z0-9_-]+", key):
                raise ValueError("无效的舞台代号")
            file = (self.sources / s["file"]).resolve()
            if key in self.takes:
                original=self.takes[key]
                if any(original.get(k)!=s.get(k) for k in ("file","label","url","bvid","match_gain_db")):
                    raise ValueError("同一场次再次出场时文件和来源必须一致")
                s.setdefault("show_label",False)
            elif file.parent != self.sources or file in self.files.values():
                raise ValueError("不同演出的原片应为 sources 下的不同文件")
            self.takes.setdefault(key,s)
            self.files[key] = file
            if not 0 <= s["start"] < s["end"] <= 18000 or not 0 <= s["fade"] <= 1:
                raise ValueError(f"{key} 时间码或过渡无效")
            if s["end"] - s["start"] < 5:
                raise ValueError(f"{key} 段长小于 5 秒，无法完成换场检查")
            for k in ["start", "end"]:
                s[k] = round(s[k]*self.fps)/self.fps
        if "choruses" in self.cfg:
            from chorus import register_guests
            register_guests(self)
        self.choruses = []
        if self.cfg["reference"] not in self.files:
            raise ValueError("索引场次不存在")
        if len(self.files)<2:
            raise ValueError("原声接力至少需要两场不同演出")
        self.info = {}
        self.stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")

    def inspect(self, require=True):
        rows, missing = [], []
        for s in self.takes.values():
            key = s["id"]
            file = self.files[key]
            if not file.is_file():
                missing.append(file.name)
                continue
            v,a,duration = self.info[key] = probe_file(file)
            end=max((clip["end"] for clip in self.stages if clip["id"]==key), default=0)
            if end > duration + 0.04 or float(v.get("duration",duration)) < end-0.08:
                raise ValueError(f"{key} 出点超过原片")
            if not v["width"] or not v["height"] or int(v.get("nb_frames",100))<2:
                raise ValueError(f"{key} 无有效画面")
            rows.append(dict(id=key,file=file.name,seconds=duration,video=v["codec_name"],
                             resolution=f"{v['width']}x{v['height']}",fps=v["avg_frame_rate"],
                             audio=a["codec_name"],channels=a["channels"],sample_rate=a["sample_rate"],
                             video_start=v.get("start_time"),audio_start=a.get("start_time"),
                             colour=v.get("color_space"),fields=v.get("field_order")))
        if rows:
            write_rows(self.analysis/"media.csv", rows)
        if missing and require:
            raise FileNotFoundError("尚缺这些本地同场原片，未生成成片: " + ", ".join(missing))
        return missing

    def timeline(self, dest, draft=False, methods=None):
        pos = 0
        rows = []
        for i,s in enumerate(self.stages):
            n = round((s["end"]-s["start"])*self.fps)
            url = "https://www.bilibili.com/video/"+s["bvid"]+"/" if s.get("bvid") else s.get("url","")
            rows.append({"序号":i+1, "舞台":s["label"],"片段":s["section"],"来源":url,
                         "原片":s["file"],"原片入点":clock(s["start"]),"原片出点_不含":clock(s["end"]),
                         "时间线入点":clock(pos/self.fps),"时间线出点_不含":clock((pos+n)/self.fps),
                         "设计":s["transition"],"音频过渡":methods[i] if methods else "待原声核定",
                         "状态":("线上画面定位草案，未混音" if s.get("bvid") else "本地入出点草案，未混音")
                         if draft else "已渲染，待审听"})
            if "video_fade_frames" in s:
                dissolve=s["video_fade_frames"]
                rows[-1]["画面过渡"]=(f"叠化 {dissolve} 帧 / {dissolve/self.fps:.2f} 秒" if dissolve else
                                 ("淡黑" if i==len(self.stages)-1 else "切换"))
            if self.choruses:
                rows[-1]["合唱组"] = " / ".join(
                    f"{j} {clock(c.first/self.fps)}–{clock(c.last/self.fps)} " + " + ".join(v.key for v in c.parts)
                    for j, c in enumerate(self.choruses, 1) if c.clip == i)
            pos+=n
        write_rows(dest, rows)
        return pos/self.fps
