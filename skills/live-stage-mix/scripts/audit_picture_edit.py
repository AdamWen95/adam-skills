"""Check a picture-only repair between two local, constant-frame-rate MP4 exports."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
from audit_audio_edit import compare_pcm, inspect, packets
from core import media


def protected_mask(windows, count):
    protected = bytearray([1]) * count
    end = 0
    for a, b in sorted(windows):
        if not end <= a < b <= count:
            raise ValueError("允许改动的帧区间越界、重叠或为空")
        protected[a:b] = bytes(b - a)
        end = b
    if not any(protected) or all(protected):
        raise ValueError("需同时保留可修改帧和受保护帧")
    return protected


def presentation_order(path, video):
    # Packet order is decode order. B-frames can be displayed on the other side of a cut.
    rows = sorted(packets(path, "v:0"), key=lambda row: row[0])
    step, remainder = divmod(int(video["duration_ts"]), len(rows))
    if remainder or step <= 0 or any(
        pts != i * step or duration != step
        for i, (pts, _, duration, _, _) in enumerate(rows)
    ):
        raise ValueError("需要从零起算、每帧时长相同且时间戳连续的视频")
    return rows, step


def decoded_frames(path, count):
    # Decode continuously through both joins. Reused packets can still depend on changed pictures.
    raw = media("-v", "error", "-xerror", "-noautorotate", "-f", "mov", "-i", path,
                "-map", "0:v:0", "-an", "-fps_mode", "passthrough",
                "-f", "framehash", "-hash", "sha256", "-", binary=True, timeout=600)
    frames = []
    for line in raw.splitlines():
        if not line or line.startswith(b"#"):
            continue
        fields = [part.strip() for part in line.split(b",")]
        if len(fields) < 6 or fields[0] != b"0" or len(fields[5]) != 64:
            raise ValueError("无法读取逐帧解码摘要")
        frames.append((int(fields[2]), int(fields[3]), fields[5]))
    if len(frames) != count or any(a[0] >= b[0] for a, b in zip(frames, frames[1:])):
        raise ValueError("解码帧数或显示顺序异常")
    return frames


def audit(before, after, windows):
    v1, a1 = inspect(before)
    v2, a2 = inspect(after)
    if v1 != v2 or a1 != a2:
        raise ValueError("两版流参数、起点、时基或时长不同，无法按同一时间线严格核对")
    old, step = presentation_order(before, v1)
    new, other_step = presentation_order(after, v2)
    if len(new) != len(old) or other_step != step:
        raise ValueError("两版帧数或帧率不同")
    protected = protected_mask(windows, len(old))
    audio = packets(before, "a:0")
    if audio != packets(after, "a:0"):
        raise ValueError("原音轨的包内容、时间戳、时长或标记发生变化")
    pcm = compare_pcm(before, after, int(a1["duration_ts"]), [])
    if pcm["changed_samples"] or len(set(pcm["decoded_samples"])) != 1:
        raise ValueError("从片头解码的音频采样有变化")
    packet_changes = [i for i, (x, y) in enumerate(zip(old, new)) if protected[i] and x != y]
    first = decoded_frames(before, len(old))
    second = decoded_frames(after, len(new))
    if any(x[:2] != y[:2] for x, y in zip(first, second)):
        raise ValueError("解码帧的时间戳或时长有变化")
    changed = [i for i, (x, y) in enumerate(zip(first, second)) if x[2] != y[2]]
    outside = [i for i in changed if protected[i]]
    issues = []
    if not changed:
        issues.append("未检测到画面变化，请核对版本")
    if packet_changes:
        issues.append("保护区内视频包发生变化")
    if outside:
        issues.append("保护区内解码画面发生变化")
    return dict(before=before.name, after=after.name, frames=len(old),
                fps=str(1 / (step * Fraction(v1["time_base"]))),
                allowed_frames=sorted(windows), protected_frames=sum(protected),
                identical_audio_packets=len(audio), identical_pcm_samples=pcm["duration_samples"],
                changed_frames=len(changed),
                changed_bounds=[changed[0], changed[-1]+1] if changed else None,
                outside_packets=len(packet_changes), first_outside_packet=next(iter(packet_changes), None),
                outside_frames=len(outside), first_outside_frame=next(iter(outside), None),
                issues=issues, needs_visual_review=True)


def main():
    parser = argparse.ArgumentParser(description="严格比对只改局部画面的两版 MP4 和全片原声")
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    parser.add_argument("--allow-frames", nargs=2, type=int, action="append", required=True,
                        metavar=("IN", "OUT"), help="按显示顺序从 0 数帧，含起点、不含终点，可重复")
    args = parser.parse_args()
    paths = [p.resolve(strict=True) for p in (args.before, args.after)]
    if any(not p.is_file() or p.suffix.lower() != ".mp4" for p in paths) or paths[0].samefile(paths[1]):
        parser.error("请提供两个不同的本地 MP4 文件")
    result = audit(*paths, args.allow_frames)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
    return int(bool(result["issues"]))


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, KeyError, ValueError, RuntimeError, TypeError, ArithmeticError,
            subprocess.TimeoutExpired) as exc:
        raise SystemExit(f"核验未通过，{exc}") from exc
