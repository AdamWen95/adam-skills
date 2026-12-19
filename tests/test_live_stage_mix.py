"""Offline smoke test of a real install with two generated audio/video sources."""
import csv
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import unittest


REPO = Path(__file__).resolve().parents[1]
NAME = "live-stage-mix"


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def snapshot(directory):
    return {p.relative_to(directory): sha256(p) if p.is_file() else None
            for p in directory.rglob("*")}


class StageMix(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="adam mix ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.home = self.root / "user"
        self.home.mkdir()
        self.skill = self.home / ".agents" / "skills" / NAME
        self.workspace = self.root / "剪辑 workspace"
        self.workspace.mkdir()
        self.env = dict(os.environ, USERPROFILE=str(self.home), PYTHONUTF8="1",
                        NUMBA_CACHE_DIR=str(self.root / "jit"))
        self.env.pop("PYTHONDONTWRITEBYTECODE", None)
        self.env.pop("PYTHONPATH", None)

    def invoke(self, *args, cwd=None, failure=None):
        result = subprocess.run(args, env=self.env, cwd=cwd or self.workspace, timeout=420,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        output = result.stdout.decode("utf-8", errors="replace")
        if failure is None:
            self.assertEqual(result.returncode, 0, output)
        else:
            self.assertNotEqual(result.returncode, 0, output)
            self.assertIn(failure, output)
        return output

    def make_source(self, index):
        filename = self.workspace / f"测试 {index}.mp4"
        # Vary both pitch and frame rate, and avoid a periodic signal whose
        # correlation peak cannot uniquely identify an audio delay.
        pattern = ("testsrc2", "smptehdbars")[index]
        stream = f"{pattern}=size=640x360:rate={25 + 5*index}:duration=13"
        if index:
            stream += ",drawbox=x=250:y=100:w=100:h=90:color=black:t=fill:enable='lt(mod(t,1),0.5)'"
        audio = (f"aevalsrc=0.23*sin(2*PI*({230+40*index}*t+3*t*t))"
                 "+0.06*sin(2*PI*(396*t+0.2*t*t*t)):s=48000:d=13")
        self.invoke("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", stream,
                    "-f", "lavfi", "-i", audio, "-c:v", "libx264", "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac", filename)
        return filename

    def check_covers(self, film, mix):
        tool = mix.with_name("cover.py")
        project = film.parents[1]
        original = sha256(film)

        def covers(cmd, *args, **opts):
            return self.invoke(sys.executable, tool, cmd, film, *args, **opts).splitlines()

        def size(file):
            return self.invoke("ffprobe", "-v", "error", "-select_streams", "v:0",
                               "-show_entries", "stream=width,height", "-of", "csv=p=0", file).strip()

        sheet = Path(covers("frames")[0])
        self.assertEqual(size(sheet / "sheet-01.jpg"), "1164,441")
        picks = Path(covers("frames", "--pick", "2", "00:03.5", "--pick", "1", "1")[0])
        record = json.loads((picks / "index.json").read_text(encoding="utf-8"))
        self.assertEqual(record["sha256"], original)
        self.assertEqual([item["clip"] for item in record["entries"]], [2, 1])
        self.assertEqual(record["entries"][0]["source_times"], ["00:00:03.500"])
        self.assertEqual(size(picks / "ref-01.png"), "640,360")
        covers("frames", "--pick", "1", "11", failure="出点不含")
        covers("frames", "--pick", "0", "5", failure="序号超出")
        covers("frames", cwd=self.skill, failure="歌曲目录上级")

        # Synthetic test patterns stand in for approved artwork. No generator or network.
        art = project / "edit" / "cover"
        art.mkdir()
        outputs = {}
        for layout, dims, target, preview in (("horizontal", "640x360", "1920,1080", "480,270"),
                                              ("vertical", "360x640", "1080,1920", "270,480"),
                                              ("horizontal-4x3", "640x480", "1920,1440", "480,360"),
                                              ("vertical-3x4", "480x640", "1440,1920", "360,480")):
            png = art / f"{layout}.png"
            self.invoke("ffmpeg", "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                        f"testsrc2=size={dims}:rate=1", "-frames:v", "1", "-update", "1", png)
            fingerprint = sha256(png)
            args = ("--master", png, "--layout", layout)
            lines = covers("export", *args)
            dest = Path(lines[0])
            self.assertEqual(dest.parent, film.parent)
            self.assertEqual(size(dest), target)
            self.assertEqual(size(lines[-1]), preview)
            outputs[dest] = sha256(dest)
            covers("export", *args, failure="同名封面")
            self.assertEqual(sha256(png), fingerprint)
        covers("export", "--master", art / "horizontal.png", "--layout", "vertical", failure="画幅不符")
        covers("export", "--master", art / "vertical.png", "--layout", "vertical",
               "--name", "../escape", failure="封面文件名")
        covers("export", "--master", picks / "ref-01.png", "--layout", "horizontal", failure="超出指定目录")
        covers("export", "--master", art / "horizontal-4x3.png", "--layout", "vertical-3x4",
               failure="画幅不符")
        self.assertEqual(len(outputs), 4)
        self.assertEqual(set(film.parent.iterdir()), {film, *outputs})
        self.assertEqual(sha256(film), original)
        self.assertEqual({p: sha256(p) for p in outputs}, outputs)

    def test_audio_only_revision(self):
        self.assertIn("Installed", self.invoke(REPO / "skills.cmd", "install", NAME))
        original_package = snapshot(self.skill)
        audit = self.skill / "scripts" / "audit_audio_edit.py"
        song = self.workspace / "测试歌曲"
        (song / "edit").mkdir(parents=True)
        output = song / "output"
        output.mkdir()
        first = output / "原始.mp4"
        changed = output / "改声音.mp4"

        def export(file, hz, *, picture=None, gap=False):
            # Two tone bursts with a protected pause. An extra burst in the
            # pause must be detected even if the outer edit boundaries match.
            gate = "between(t,1.60,2.30)+between(t,3.60,4.20)"
            if gap:
                gate += "+between(t,2.70,3.10)"
            source = f"aevalsrc='0.24*sin(2*PI*{hz}*t)*({gate})':s=48000:d=6"
            video = (["-f", "lavfi", "-i", f"color={picture}:size=320x180:rate=25:duration=6"]
                     if picture else ["-i", first])
            self.invoke("ffmpeg", "-nostdin", "-v", "error", "-n", *video,
                        "-f", "lavfi", "-i", source, "-map", "0:v:0", "-map", "1:a:0",
                        "-c:v", "libx264" if picture else "copy", "-ac", "2", "-ar", "48000",
                        "-c:a", "aac", "-b:a", "192k", file)

        export(first, 78, picture="blue")
        export(changed, 850)
        leaked = output / "越界.mp4"
        export(leaked, 850, gap=True)
        other = output / "画面变化.mp4"
        export(other, 850, picture="red")
        unchanged = output / "副本.mp4"
        unchanged.write_bytes(first.read_bytes())
        before = snapshot(output)

        args = (sys.executable, audit, first)
        windows = ("--allow", "00:01.30", "2.58", "--allow", "3.35", "4.44")
        result = json.loads(self.invoke(*args, changed, *windows))
        self.assertEqual(result["identical_video_packets"], 150)
        self.assertEqual(result["outside_samples"], 0)
        self.assertGreater(result["changed_samples"], 0)
        self.assertEqual(result["issues"], [])
        self.assertTrue(result["needs_listening"])
        bad = json.loads(self.invoke(*args, leaked, *windows, failure="允许区间外"))
        self.assertGreater(bad["outside_samples"], 0)
        self.assertTrue(2.58 <= bad["first_outside_s"] < 3.35)
        self.invoke(*args, other, *windows, failure="视频")
        self.invoke(*args, unchanged, *windows, failure="未检测到声音变化")
        self.invoke(*args, changed, "--allow", "0", "6", failure="没有可验证的保护区间")
        self.invoke(*args, changed, "--allow", "5", "7", failure="超过音频时长")
        self.invoke(*args, changed, "--allow", "1", "3", "--allow", "2", "4", failure="区间重叠")
        self.assertEqual(snapshot(output), before)

        def levels(film):
            self.invoke(sys.executable, audit.with_name("focus.py"), film, "--at", "1.96")
            for report in (song / "cache").glob("focus-*/focus.json"):
                if json.loads(report.read_text(encoding="utf-8"))["film"] == film.name:
                    with report.with_name("energy.csv").open(encoding="utf-8-sig") as fp:
                        return min(csv.DictReader(fp), key=lambda row: abs(float(row["film_s"]) - 1.96))
            self.fail("No focus result")

        low, mid = levels(first), levels(changed)
        self.assertAlmostEqual(float(low["rms_dbfs"]), float(mid["rms_dbfs"]), delta=1.5)
        self.assertGreater(float(low["band_32_145_dbfs"]) - float(mid["band_32_145_dbfs"]), 20)
        self.assertGreater(float(mid["band_145_4500_dbfs"]) - float(low["band_145_4500_dbfs"]), 20)
        self.assertLess(float(mid["band_4500_14000_dbfs"]), -35)
        self.assertEqual(snapshot(self.skill), original_package)

    def test_picture_only_revision(self):
        self.assertIn("Installed", self.invoke(REPO / "skills.cmd", "install", NAME))
        original_package = snapshot(self.skill)
        audit = self.skill / "scripts" / "audit_picture_edit.py"

        def export(name, overlay=None, tone=440):
            film = self.workspace / (name + ".mp4")
            # Closed, fixed-size GOPs with B-frames test display order separately
            # from packet order. Constant QP isolates the unaffected groups.
            effect = (["-vf", "drawbox=x=42:y=25:w=80:h=40:color=white:t=fill:"
                              f"enable='{overlay}'"] if overlay else [])
            self.invoke("ffmpeg", "-nostdin", "-v", "error", "-n",
                        "-f", "lavfi", "-i", "testsrc2=size=320x180:rate=25:duration=4",
                        "-f", "lavfi", "-i", f"sine=frequency={tone}:sample_rate=48000:duration=4",
                        *effect, "-c:v", "libx264", "-threads:v", "1", "-bf", "2", "-qp", "18",
                        "-x264-params", "keyint=25:min-keyint=25:scenecut=0:open-gop=0:"
                        "b-adapt=0:rc-lookahead=0:sync-lookahead=0",
                        "-video_track_timescale", "25000", "-c:a", "aac", "-b:a", "192k", "-ac", "2", film)
            return film

        baseline = export("原始")
        one = "between(n,30,41)"
        changed = export("局部画面", one)
        two = export("两处画面", one + "+between(n,79,88)")
        altered_sound = export("音轨改变", one, 660)
        duplicate = self.workspace / "原始副本.mp4"
        duplicate.write_bytes(baseline.read_bytes())
        saved = snapshot(self.workspace)
        args = (sys.executable, audit, baseline)
        window = ("--allow-frames", "25", "50")
        result = json.loads(self.invoke(*args, changed, *window))
        self.assertEqual(result["issues"], [])
        self.assertEqual(result["protected_frames"], 75)
        self.assertEqual(result["identical_pcm_samples"], 4 * 48000)
        self.assertGreater(result["identical_audio_packets"], 0)
        self.assertGreater(result["changed_frames"], 0)
        self.assertEqual((result["outside_packets"], result["outside_frames"]), (0, 0))
        self.assertTrue(result["needs_visual_review"])
        both = json.loads(self.invoke(*args, two, "--allow-frames", "75", "100", *window))
        self.assertEqual(both["protected_frames"], 50)
        self.assertEqual(both["issues"], [])
        leak = json.loads(self.invoke(*args, two, *window, failure="保护区"))
        self.assertGreater(leak["outside_packets"], 0)
        self.assertGreater(leak["outside_frames"], 0)
        self.assertTrue(75 <= leak["first_outside_frame"] < 100)
        self.invoke(*args, altered_sound, *window, failure="原音轨")
        self.invoke(*args, duplicate, *window, failure="未检测到画面变化")
        self.invoke(*args, changed, "--allow-frames", "0", "100", failure="受保护帧")
        self.invoke(*args, changed, "--allow-frames", "50", "101", failure="越界")
        self.invoke(*args, changed, *window, "--allow-frames", "49", "60", failure="重叠")
        self.assertEqual(snapshot(self.workspace), saved)
        self.assertEqual(snapshot(self.skill), original_package)

    def test_watermark_positions(self):
        import numpy as np

        self.assertIn("Installed", self.invoke(REPO / "skills.cmd", "install", NAME))
        before = snapshot(self.skill)
        plan = runpy.run_path(str(self.skill / "scripts" / "watermark.py"))["plan"]
        canvas = (1920, 1080)
        clear = np.zeros((360, 640), dtype=np.uint8)
        right = clear.copy()
        right[17:34, 530:615:2] = 255
        both = right.copy()
        both[17:34, 26:110:2] = 255
        banner = clear.copy()
        banner[:40, ::2] = 255
        for frame, expected in ((clear, "top-right"), (right, "top-left"),
                                (both, "top-center"), (banner, "right")):
            with self.subTest(expected=expected):
                placed = plan({}, canvas, [clear, frame, clear])
                self.assertEqual(placed.report["position"], expected)
                self.assertEqual(placed.report["sample_count"], 3)
                self.assertEqual(placed.layer.mode, "RGBA")
        reserved = [[1450, 0, 470, 180]]
        self.assertEqual(plan({"avoid": reserved}, canvas, [clear]).report["position"], "top-left")
        self.assertIsNone(plan(False, canvas, [clear]))
        for config in ({"opacity": 0}, {"position": "unknown"}, {"avoid": [[0, 0, 2000, 50]]},
                       {"position": "top-right", "avoid": reserved}):
            with self.assertRaises(ValueError):
                plan(config, canvas, [clear])
        self.assertEqual(snapshot(self.skill), before)

    def test_installed_workflow(self):
        def install():
            return self.invoke(REPO / "skills.cmd", "install", NAME)

        self.assertIn("Installed", install())
        before = snapshot(self.skill)
        package = snapshot(REPO / "skills" / NAME)
        self.assertEqual({k: v for k, v in before.items() if k.name != ".adam-install.json"}, package)
        mix = self.skill / "scripts" / "live_mix.py"
        focus = mix.with_name("focus.py")
        song = "night-flight"
        project = self.workspace / song

        def run(command, *args, **kwargs):
            return self.invoke(sys.executable, mix, command, song, *args, **kwargs)

        info = ("--artist", "示例歌手", "--song", "夜航")
        run("new", *info, cwd=self.skill, failure="技能目录外")
        run("new", *info)
        run("new", *info, failure="同名项目")
        run("check", failure="请先用 import")
        sources = [self.make_source(i) for i in range(2)]
        hashes = list(map(sha256, sources))
        take = ("--take", "第一場", sources[0], "--take", "第二場")
        run("import", *take, sources[0], failure="完全相同")
        self.assertEqual(list((project / "sources").iterdir()), [])
        run("import", *take, sources[1])
        run("check", failure="整段原片索引")
        run("analyze")
        run("locate", "3.6", "9.5")
        analysis = project / "analysis"
        with (analysis / "phrase-map.csv").open(encoding="utf-8-sig") as f:
            markers = list(csv.DictReader(f))
        self.assertEqual(len(markers), 2)
        self.assertTrue(all(0 <= float(row["stage02_s"]) <= 13 for row in markers))

        config = project / "edit" / "project.json"
        edit = json.loads(config.read_text(encoding="utf-8"))
        self.assertEqual(edit["watermark"], {"text": "AdamWen", "opacity": .35, "position": "auto"})
        self.assertEqual(edit["lyric_style"], "clean")
        for i, stage in enumerate(edit["stages"]):
            stage.update(start=1, end=11, section=f"测试段落 {i+1}")
        edit["stages"][0].update(fade=.12, video_fade_frames=6, instrumental=True)
        edit["lyric_file"] = "lyrics.csv"
        config.write_text(json.dumps(edit), encoding="utf-8")
        lyrics = config.with_name("lyrics.csv")
        lyrics.write_text("in_s,out_s,text\n2,5,字幕甲\n4,6,字幕乙\n", encoding="utf-8")
        run("check", failure="重叠")
        lyrics.write_text("in_s,out_s,text\n2,5,繁體字幕甲\n12,15,English caption\n", encoding="utf-8")
        run("check")
        run("listen", "--cut", "1", "--side", "2")
        self.assertEqual(len(list((project / "tests").rglob("*.wav"))), 2)
        run("finish")
        film, = (project / "output").iterdir()
        self.assertEqual(film.suffix, ".mp4")
        self.assertEqual(sha256(film), (analysis / "SHA256SUMS.txt").read_text(encoding="utf-8").split()[0])
        quality = json.loads((analysis / "quality.json").read_text(encoding="utf-8"))
        sync = json.loads((analysis / "sync.json").read_text(encoding="utf-8"))
        self.assertEqual(quality["master"]["flags"], [])
        self.assertAlmostEqual(quality["master"]["duration_s"], 20, delta=0.04)
        self.assertEqual(sync["flags"], [])
        self.assertEqual(sync["dissolve_frames"], 6)
        self.assertEqual(sync["lyrics"]["midpoint_visible"], 2)
        srt = (analysis / "lyrics.srt").read_text(encoding="utf-8-sig")
        self.assertIn("00:00:02,000 --> 00:00:05,000\n繁體字幕甲", srt)
        self.assertIn("00:00:12,000 --> 00:00:15,000\nEnglish caption", srt)
        self.assertTrue((analysis / "lyrics-preview-01.jpg").is_file())
        self.assertTrue((analysis / "watermark-preview.jpg").is_file())
        self.assertEqual(quality["watermark"]["text"], "AdamWen")
        self.assertGreater(quality["watermark"]["sample_count"], 0)
        self.invoke(sys.executable, focus, film, "--at", "00:10.32", "--snap")
        record, = (project / "cache").glob("focus-*/focus.json")
        self.assertEqual(json.loads(record.read_text(encoding="utf-8"))["center_s"], 10)
        self.assertTrue(record.with_name("frames.jpg").is_file())
        self.assertTrue(record.with_name("sound.wav").is_file())
        run("finish", failure="已有同名正片")
        self.check_covers(film, mix)
        self.assertEqual(list(map(sha256, sources)), hashes)
        self.assertEqual(snapshot(self.skill), before)
        self.assertIn("Skipped", install())
        print("Verified", quality["encoder"], quality["master"], sync["max_added_lag_ms"], "ms")


if __name__ == "__main__":
    unittest.main()
