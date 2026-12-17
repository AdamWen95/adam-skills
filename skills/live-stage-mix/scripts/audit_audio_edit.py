"""Strict, read-only comparison of two local MP4 exports after an audio-only revision."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys
import tempfile

import numpy as np

# focus selects the workspace or installed copy of core without writing .pyc files.
sys.dont_write_bytecode = True
from focus import seconds
from core import RATE, media

VIDEO_FIELDS = ("codec_name", "width", "height", "pix_fmt", "color_range", "color_space",
                "color_transfer", "color_primaries", "sample_aspect_ratio", "field_order",
                "time_base", "start_pts", "duration_ts", "extradata_hash", "side_data_list")
AUDIO_FIELDS = ("codec_name", "profile", "sample_rate", "channels", "channel_layout",
                "time_base", "start_pts", "duration_ts", "extradata_hash")


def inspect(path):
    data = json.loads(media("-show_streams", "-show_data_hash", "sha256", "-of", "json",
                            "-f", "mov", path, probe=True, timeout=40))
    streams = data["streams"]
    by_type = {s["codec_type"]: s for s in streams}
    if len(streams) != 2 or set(by_type) != {"audio", "video"}:
        raise ValueError("仅支持单画面、单音轨的本地 MP4")
    video, audio = by_type["video"], by_type["audio"]
    if (video["codec_name"] != "h264" or audio["codec_name"] != "aac"
            or audio.get("profile") != "LC" or int(audio["sample_rate"]) != RATE or audio["channels"] != 2
            or Fraction(audio["time_base"]) != Fraction(1, RATE)
            or any(s["start_pts"] != 0 or not s.get("extradata_hash") for s in streams)):
        raise ValueError("需使用从零起算的 H.264、48 kHz 双声道 AAC-LC 成片")
    return ({k: video.get(k) for k in VIDEO_FIELDS}, {k: audio.get(k) for k in AUDIO_FIELDS})


def packets(path, stream):
    data = json.loads(media("-select_streams", stream, "-show_data_hash", "sha256",
                            "-show_entries", "packet=pts,dts,duration,flags,data_hash",
                            "-of", "json", "-f", "mov", path, probe=True, timeout=180))
    rows = [(p["pts"], p["dts"], p["duration"], p["flags"], p["data_hash"])
            for p in data["packets"]]
    if not rows or any(not row[-1] for row in rows):
        raise ValueError("缺少媒体包或摘要")
    return rows


def allowed_ranges(requested, count):
    ranges = []
    for first, last in requested:
        a, b = round(first * RATE), round(last * RATE)
        if not 0 <= a < b <= count:
            raise ValueError("允许改动的时间范围无效或超过音频时长")
        ranges.append((a, b))
    ranges.sort()
    if any(left[1] > right[0] for left, right in zip(ranges, ranges[1:])):
        raise ValueError("允许区间重叠，请先合并")
    return ranges


def decode(path, sink, samples):
    # Decode from the beginning, including the decoder's state across both transitions.
    cmd = ["ffmpeg", "-v", "error", "-xerror", "-nostdin", "-f", "mov", "-i", str(path),
           "-map", "0:a:0", "-c:a", "pcm_f32le", "-f", "f32le", "-"]
    result = subprocess.run(cmd, stdout=sink, stderr=subprocess.PIPE, timeout=300,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode:
        raise RuntimeError(result.stderr.decode("utf-8", errors="replace")[-1200:])
    size = sink.seek(0, 2)
    # Some decoders expose the unused end of the final 1024-sample AAC-LC packet.
    if size % 8 or not samples <= size // 8 < samples + 1024:
        raise ValueError("解码采样数与音轨时长不符")
    sink.seek(0)
    return size // 8


def compare_pcm(before, after, samples, windows):
    first = last = outside = None
    changed = leaked = 0
    # Avoid keeping two full concerts in RAM. Both scratch streams are always closed.
    with tempfile.TemporaryFile() as old, tempfile.TemporaryFile() as new:
        lengths = [decode(before, old, samples), decode(after, new, samples)]
        for offset in range(0, samples, RATE):
            n = min(RATE, samples-offset)
            x, y = [np.frombuffer(stream.read(n*8), dtype="<f4").reshape(n, 2)
                    for stream in (old, new)]
            if not (np.isfinite(x).all() and np.isfinite(y).all()):
                raise ValueError("解码出现非有限值")
            diff = np.any(x != y, axis=1)
            indices = np.flatnonzero(diff)
            if not len(indices):
                continue
            changed += len(indices)
            if first is None:
                first = offset + int(indices[0])
            last = offset + int(indices[-1]) + 1
            for a, b in windows:
                if a < offset+n and b > offset:
                    diff[max(0, a-offset):min(n, b-offset)] = False
            other = np.flatnonzero(diff)
            leaked += len(other)
            if len(other) and outside is None:
                outside = offset + int(other[0])
    return dict(decoded_samples=lengths, duration_samples=samples, changed_samples=changed,
                changed_bounds_s=None if first is None else [first/RATE, last/RATE],
                outside_samples=leaked, first_outside_s=None if outside is None else outside/RATE,
                protected_samples=samples-sum(b-a for a, b in windows))


def audit(before, after, requested):
    v1, a1 = inspect(before)
    v2, a2 = inspect(after)
    if v1 != v2:
        raise ValueError("视频流参数或时基发生变化")
    if a1 != a2:
        raise ValueError("音频流参数、起点或时长发生变化")
    samples = int(a1["duration_ts"])
    windows = allowed_ranges(requested, samples)
    left, right = packets(before, "v:0"), packets(after, "v:0")
    if left != right:
        raise ValueError("视频包内容或时间戳发生变化")
    video_count = len(left)
    left, right = packets(before, "a:0"), packets(after, "a:0")
    if len(left) != len(right) or any(x[:4] != y[:4] for x, y in zip(left, right)):
        raise ValueError("音频包时间戳、时长或标记发生变化")
    pcm = compare_pcm(before, after, samples, windows)
    issues = []
    if not pcm["changed_samples"]:
        issues.append("未检测到声音变化，请确认比较文件")
    if pcm["outside_samples"]:
        issues.append("允许区间外的解码声音发生变化")
    if not pcm["protected_samples"]:
        issues.append("没有可验证的保护区间")
    return dict(before=before.name, after=after.name, sample_rate=RATE,
                allowed_samples=windows, identical_video_packets=video_count,
                audio_packets=len(left), changed_audio_packets=sum(x != y for x, y in zip(left, right)),
                **pcm, issues=issues, needs_listening=True)


def main():
    parser = argparse.ArgumentParser(description="检查只修声音的两个同时间线 MP4，报告受保护区间的差异")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--allow", type=seconds, nargs=2, action="append", required=True,
                        metavar=("IN", "OUT"), help="可重复，起点含、终点不含，单位秒或分:秒")
    args = parser.parse_args()
    files = [file.resolve(strict=True) for file in (args.before, args.after)]
    if any(not p.is_file() or p.suffix.lower() != ".mp4" for p in files):
        parser.error("请明确提供两份本地 MP4")
    if files[0].samefile(files[1]):
        parser.error("请提供不同文件")
    result = audit(*files, args.allow)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return int(bool(result["issues"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, RuntimeError, TypeError, ArithmeticError,
            subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"核验未通过：{exc}") from exc
