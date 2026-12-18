"""Exercise the installed duet workflow on generated performances, never personal media."""
import csv
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

import numpy as np
import soundfile as sf

import test_live_stage_mix as common


def band(audio, hz, radius=3):
    mono = audio.mean(axis=1)
    spectrum = np.abs(np.fft.rfft(mono*np.hanning(len(mono)))) / len(mono)
    mask = abs(np.fft.rfftfreq(len(mono), 1/48000)-hz) <= radius
    return float(np.max(spectrum[mask]))


def csv_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


class Chorus(unittest.TestCase):
    invoke = common.StageMix.invoke

    def setUp(self):
        common.StageMix.setUp(self)
        self.assertIn("Installed", self.invoke(common.REPO/"skills.cmd", "install", common.NAME))
        self.initial = common.snapshot(self.skill)
        self.mix = self.skill/"scripts"/"live_mix.py"
        self.project = self.workspace/"duet"
        self.analysis = self.project/"analysis"
        self.config = self.project/"edit"/"project.json"

    def cli(self, action, *args, **opts):
        return self.invoke(sys.executable, self.mix, action, self.project.name, *args, **opts)

    def save(self):
        self.config.write_text(json.dumps(self.cfg, ensure_ascii=False), encoding="utf8")

    def fixtures(self, count=2):
        self.cli("new", "--artist", "示例歌手", "--song", "星河")
        stems = self.config.parent/"vocals"
        stems.mkdir()
        args = []
        t = np.arange(13*48000)/48000
        for i, colour in enumerate(("red", "blue", "green", "magenta")[:count]):
            # A unique backing per performance catches accidental stacking of full mixes.
            song = .16*np.sin(2*np.pi*(300+300*i)*t) + .06*np.sin(2*np.pi*((167+i*47)*t+1.73*t*t))
            backing = .12*np.sin(2*np.pi*(131+732*i)*t)
            sf.write(stems/f"v{i}.wav", song, 48000, subtype="FLOAT")
            track = self.workspace/f"mix{i}.wav"
            sf.write(track, song+backing, 48000, subtype="FLOAT")
            source = self.workspace/f"show {i}.mp4"
            card = (f"color=c={colour}:s=640x360:r={25+5*(i%2)}:d=13,"
                    "drawbox=x=16:y=0:w=103:h=360:color=white@0.6:t=fill,"
                    "drawbox=x=540:y=0:w=72:h=360:color=black@0.7:t=fill")
            if i == 1:
                card += ",drawbox=x=0:y=0:w=iw:h=ih:color=white:t=fill:enable='between(t,5.12,5.44)'"
            self.invoke("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", card,
                        "-i", track, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "192k", source)
            args.extend(("--take", f"Show {i}", source))
        self.cli("import", *args)
        self.cfg = json.loads(self.config.read_text(encoding="utf8"))
        self.cfg["title_end"] = 2.4
        for i, stage in enumerate(self.cfg["stages"]):
            stage.update(start=1, end=11 if i == 0 else 9, section="Test", show_label=False)
        self.cfg["choruses"] = [dict(in_s=2, out_s=9.4, reveal_s=3, hide_s=9.12, feather=120, fade_frames=5,
                                      parts=[dict(id="stage02", start=3.2, vocal="v1.wav", gain_db=-5),
                                             dict(id="stage01", vocal="v0.wav")])]
        self.save()

    def decode(self, target, t, video=False):
        options = ["-an", "-frames:v", "1", "-vf", "scale=960:540,format=rgb24", "-f", "rawvideo"] if video else [
            "-vn", "-t", "0.6", "-ar", "48000", "-ac", "2", "-f", "f32le"]
        # A single JPEG has no seek index. Read its first and only frame directly.
        seek = ["-ss", str(t)] if t else []
        data = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *seek, "-i", target,
                               *options, "-"], stdout=subprocess.PIPE, check=True, timeout=30).stdout
        return (np.frombuffer(data, np.uint8).reshape(540,960,3).astype(float) if video
                else np.frombuffer(data, "<f4").reshape(-1,2))

    def test_installed_chorus(self):
        self.fixtures()
        self.cfg["stages"][0].update(video_fade_frames=6, fade=.12, instrumental=True)
        self.cfg.update(lyric_file="lyrics.csv", lyric_style="shaded")
        self.config.with_name("lyrics.csv").write_text("in_s,out_s,text\n3.6,7.2,同一句\n", encoding="utf8")
        self.save()
        originals = common.snapshot(self.project/"sources")
        self.cli("check")
        self.assertEqual(len(csv_rows(self.analysis/"chorus-draft.csv")), 2)
        self.cli("listen", "--chorus")
        preview, = (self.project/"tests").rglob("*.wav")
        sound, sr = sf.read(preview, always_2d=True)
        self.assertEqual((sr, len(sound)), (48000, 3*355200+2*21600))
        self.assertEqual(float(np.max(np.abs(sound[355200:376800]))), 0.)
        a, b, mix = [sound[n*376800+48000:n*376800+96000] for n in range(3)]
        self.assertGreater(band(a,300), .01)
        self.assertGreater(band(b,600), .01)
        self.assertLess(band(a,600)+band(b,300), .0001)
        ratio = 20*np.log10(band(mix,600)/band(mix,300))
        self.assertAlmostEqual(ratio, -5., delta=.5)
        print("Audition guest/lead dB", round(float(ratio),3))
        self.cli("finish")
        film, = (self.project/"output").iterdir()
        q = json.loads((self.analysis/"quality.json").read_text(encoding="utf8"))
        sync = json.loads((self.analysis/"sync.json").read_text(encoding="utf8"))
        self.assertEqual((sync["flags"], sync["dissolve_frames"]), ([],6))
        self.assertAlmostEqual(q["master"]["duration_s"], 18, delta=.04)
        self.assertEqual(sync["choruses"][0]["ids"], ["stage02", "stage01"])
        self.assertEqual(sync["choruses"][0]["show_frame"], 75)
        self.assertEqual(sync["lyrics"]["line_count"], 1)
        self.assertEqual((self.analysis/"lyrics.srt").read_text(encoding="utf-8-sig").count("同一句"), 1)
        self.assertEqual(q["watermark"]["text"], "AdamWen")
        self.assertGreaterEqual(q["watermark"]["sample_count"], 9)
        preview_img = self.analysis/"chorus-preview-01.jpg"
        self.assertTrue(preview_img.is_file())
        # Last cell must show the return to the red host, not an unused tile.
        cells = self.decode(preview_img, 0, True)
        self.assertGreater(cells[450,735,0], 190)
        self.assertLess(cells[450,735,1], 35)
        rows = csv_rows(self.analysis/"chorus-timeline.csv")
        self.assertEqual([r["ID"] for r in rows], ["stage02", "stage01"])
        self.assertAlmostEqual(float(rows[0]["分屏原片入点_s"]), 4.2)
        self.assertAlmostEqual(float(rows[1]["原片入点_s"]), 3)
        self.assertIn("stage02", csv_rows(self.analysis/"timeline.csv")[0]["合唱组"])

        # Guest is audible before the split. Only the lead backing is present.
        for t in (2.28, 6.1):
            audio = self.decode(film, t)
            self.assertGreater(min(band(audio,300),band(audio,600),band(audio,131)), .005)
            self.assertLess(band(audio,863), .001)
            self.assertAlmostEqual(20*np.log10(band(audio,600)/band(audio,300)), -5., delta=.55)
        self.assertLess(band(self.decode(film, 1.25), 600), .001)
        self.assertLess(band(self.decode(film, 9.43), 600), .0015)
        self.assertGreater(band(self.decode(film, 12), 863), .01)
        for t in (2.6, 9.24):
            self.assertGreater(self.decode(film, t, True)[190,245,0], 200)
        # The guest's timed flash must not be delayed by the 1 s reveal.
        self.assertGreater(self.decode(film, 4, True)[190,245].min(), 215)
        image = self.decode(film, 5, True)
        self.assertGreater(image[190,245,2], 215)
        self.assertGreater(image[190,715,0], 215)
        ramp = image[190,449:511,0]
        self.assertGreater(np.count_nonzero((ramp > 15) & (ramp < 235)), 28)
        self.assertLess(np.max(np.abs(np.diff(ramp))), 24)
        self.assertEqual(common.snapshot(self.project/"sources"), originals)
        self.assertEqual(common.snapshot(self.skill), self.initial)
        self.cli("finish", failure="已有同名正片")
        print("Duet", q["master"], sync["choruses"])

    def test_guest_only_and_multiple_groups(self):
        self.fixtures(4)
        self.cfg["stages"] = self.cfg["stages"][:1]
        self.cfg["watermark"] = False
        one = self.cfg["choruses"][0]
        one.update(in_s=1, out_s=5, reveal_s=1.4, hide_s=4.8, layout="rows", feather=64)
        one["parts"][1].pop("vocal")
        one["parts"].append(dict(id="stage03", start=4, vocal="v2.wav"))
        filters = self.invoke("ffmpeg", "-hide_banner", "-filters")
        shift = " rubberband " in filters
        if shift:
            one["parts"][0].update(start=3, end=7.16, semitones=1)
        two = dict(in_s=5.6, out_s=9.4, parts=[dict(id="stage01"), dict(id="stage04", start=5, vocal="v3.wav")])
        self.cfg["choruses"].append(two)
        self.save()
        self.assertIn("主场含伴奏", self.cli("listen", "--chorus"))
        self.cli("finish")
        film, = (self.project/"output").iterdir()
        table = csv_rows(self.analysis/"chorus-timeline.csv")
        self.assertEqual(len(table), 5)
        if shift:
            self.assertAlmostEqual(float(table[0]["速度倍率"]), 1.04)
            self.assertEqual(float(table[0]["移调半音"]), 1)
            self.assertGreater(band(self.decode(film, 2.45), 600*2**(1/12), 5), .004)
            self.assertGreater(self.decode(film, 3.12, True)[90,440].min(), 210)
        frame = self.decode(film, 3.8, True)
        self.assertEqual([int(frame[y,430].argmax()) for y in (90,270,450)], [2,0,1])
        self.assertGreater(band(self.decode(film, 7), 1200), .008)
        self.assertLess(band(self.decode(film, 7), 900), .001)
        self.assertEqual(common.snapshot(self.skill), self.initial)
        print("Timed three-stage, two-stage", shift, len(table))

    def test_four_panels_and_single_lead_tools(self):
        self.fixtures(4)
        self.cfg["stages"] = self.cfg["stages"][:1]
        self.cfg["watermark"] = False
        # The last recording has only a partial vocal export with a nonzero source origin.
        short = self.config.parent/"vocals"/"part.wav"
        body, rate = sf.read(short.with_name("v3.wav"), start=2*48000, frames=8*48000)
        sf.write(short, body, rate, subtype="FLOAT")
        event = dict(in_s=2, out_s=8, fade_frames=0, feather=0,
                     parts=[dict(id="stage04", vocal="part.wav", start=3, stem_zero_s=2, gain_db=-7),
                            dict(id="stage03", vocal="v2.wav", start=2),
                            dict(id="stage01"), dict(id="stage02", vocal="v1.wav", start=4)])
        self.cfg["choruses"] = [event]
        self.save()
        self.cli("finish")
        film, = (self.project/"output").iterdir()
        frame = self.decode(film, 5, True)
        self.assertGreater(min(frame[160,120,0], frame[160,120,2]), 180)
        self.assertEqual([int(frame[160,x].argmax()) for x in (360,600,840)], [1,0,2])
        audio = self.decode(film, 5)
        self.assertGreater(min(band(audio,hz) for hz in (300,600,900,1200)), .004)
        self.assertLess(max(band(audio,hz) for hz in (863,1595,2327)), .001)
        shifts = csv_rows(self.analysis/"chorus-timeline.csv")
        self.assertAlmostEqual(float(shifts[0]["人声零点_s"]), 2.)
        self.assertEqual(len(csv_rows(self.analysis/"timeline.csv")), 1)
        focus = self.mix.with_name("focus.py")
        self.invoke(sys.executable, focus, film, "--at", "5")
        self.invoke(sys.executable, focus, film, "--at", "5", "--snap", failure="单主场")
        covers = self.mix.with_name("cover.py")
        result = self.invoke(sys.executable, covers, "frames", film, "--pick", "1", "4")
        self.assertTrue((Path(result.splitlines()[0])/"ref-01.png").is_file())
        self.assertEqual(common.snapshot(self.skill), self.initial)

    def test_rejected_configurations(self):
        self.fixtures()
        base = self.cfg["choruses"][0]
        bad = [
            (dict(reveal_s=1.4), "分屏须在"),
            (dict(out_s=11), "跨越换场"),
            (dict(fade_frames=-1), "淡入淡出"),
            (dict(feather=83), "融合宽度"),
            (dict(layout="other"), "layout"),
            (dict(parts=base["parts"]*2), "重复叠唱"),
            (dict(parts=[dict(id="stage01"),dict(id="stage77", start=1)]), "未导入"),
            (dict(parts=[dict(id="stage01"),dict(id="stage02", start=1)]), "独立的真实人声"),
        ]
        for change, message in bad:
            with self.subTest(message=message):
                self.cfg["choruses"] = [{**base, **change}]
                self.save()
                self.cli("check", failure=message)
        for change, message in ((dict(end=12.8), "速度"), (dict(x=2), "取景"),
                                (dict(vocal="v0.wav"), "独立人声"), (dict(vocal="../v1.wav"), "真实人声"),
                                (dict(stem_zero_s=4), "完整覆盖"), (dict(gain_db=40), "音量"),
                                (dict(start=8), "超过原片")):
            with self.subTest(change=change):
                self.cfg["choruses"] = [dict(base, parts=[dict(base["parts"][0], **change), base["parts"][1]])]
                self.save()
                self.cli("check", failure=message)
        self.cfg["choruses"] = [base, base]
        self.save()
        self.cli("check", failure="重叠")
        self.cfg["choruses"] = [base]
        self.save()
        shutil.copyfile(self.workspace/"mix1.wav", self.config.parent/"vocals"/"v1.wav")
        self.cli("listen", "--chorus", failure="与原混音近乎相同")
        self.assertEqual(list((self.project/"output").iterdir()), [])
        self.assertEqual(common.snapshot(self.skill), self.initial)


if __name__ == "__main__":
    unittest.main()
