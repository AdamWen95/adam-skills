"""Offline smoke test of a real install with two generated audio/video sources."""
import csv
import hashlib
import json
import os
from pathlib import Path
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
                                              ("vertical", "360x640", "1080,1920", "270,480")):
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
        self.assertEqual(len(outputs), 2)
        self.assertEqual(set(film.parent.iterdir()), {film, *outputs})
        self.assertEqual(sha256(film), original)
        self.assertEqual({p: sha256(p) for p in outputs}, outputs)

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
        for i, stage in enumerate(edit["stages"]):
            stage.update(start=1, end=11, section=f"测试段落 {i+1}")
        edit["stages"][0].update(fade=.12, video_fade_frames=6, instrumental=True)
        edit["lyric_file"] = "lyrics.csv"
        config.write_text(json.dumps(edit), encoding="utf-8")
        lyrics = config.with_name("lyrics.csv")
        lyrics.write_text("in_s,out_s,text\n2,5,字幕甲\n4,6,字幕乙\n", encoding="utf-8")
        run("check", failure="重叠")
        lyrics.write_text("in_s,out_s,text\n2,5,字幕甲\n12,15,字幕乙\n", encoding="utf-8")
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
