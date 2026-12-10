"""Planning, subtitle, policy, report and digest tests, plus a real FFmpeg render
of the whole job flow with a scripted analyser (no ML models needed)."""

import shutil
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

from backend.cut_media import (make_chunks, map_time, merge_chunk_results, plan_cuts, plan_obscure,
                               probe, render_jobs, render_part, run)
from backend.digest import build_digest, digest_text, run_weekly
from backend.jobflow import run_job, timeline
from backend.policy import PinLocked, check_pin, hash_pin, resolve_policy
from backend.report_pdf import build_report
from backend.speech_policy import mask_text, toxicity_events
from backend.store import MemoryStore
from backend.subtitles import censor_cues, parse_vtt, write_vtt

HAS_FFMPEG = shutil.which("ffmpeg") is not None


class PlanningTest(unittest.TestCase):
    def test_chunks_cover_video_with_overlap(self):
        chunks = make_chunks(250)
        self.assertEqual([(c["start"], c["core_end"], c["end"]) for c in chunks],
                         [(0, 120, 122), (120, 240, 242), (240, 250, 250)])

    def test_chunk_merge_keeps_boundary_event_once_and_dedupes_captions(self):
        chunks = make_chunks(300)
        event = {"start": 119, "end": 121, "reason": "nudity"}
        results = [
            {"chunk": chunks[0], "events": [event], "sampled_frames": 488, "language": "en",
             "segments": [{"start": 10, "end": 12, "text": "a"}, {"start": 121, "end": 122, "text": "b"}]},
            {"chunk": chunks[1], "events": [event], "sampled_frames": 488, "language": "en",
             "segments": [{"start": 121, "end": 122, "text": "b"}]},
            {"chunk": chunks[2], "events": [], "sampled_frames": 240, "language": None, "segments": []},
        ]
        merged = merge_chunk_results(results)
        self.assertEqual([s["text"] for s in merged["segments"]], ["a", "b"])
        plan = plan_cuts(300, merged["events"])
        self.assertEqual(len(plan["removed_intervals"]), 1)
        self.assertAlmostEqual(plan["output_duration"] + plan["removed_seconds"], 300)

    def test_obscure_plan_keeps_timeline_and_splits_visual_from_speech(self):
        plan = plan_obscure(10, [{"start": 1, "end": 2, "reason": "nudity"},
                                 {"start": 5, "end": 5.5, "reason": "swearing"}], padding=0)
        self.assertEqual(plan["output_duration"], 10)
        self.assertEqual([i["reasons"] for i in plan["blur_intervals"]], [["nudity"]])
        self.assertEqual([i["reasons"] for i in plan["bleep_intervals"]], [["swearing"]])
        self.assertEqual([t["action"] for t in timeline(plan)], ["Blurred", "Bleeped"])

    def test_map_time_moves_times_to_output(self):
        plan = plan_cuts(10, [{"start": 2, "end": 4, "reason": "kissing"}], padding=0)
        kept = plan["kept_intervals"]
        self.assertEqual([map_time(t, kept) for t in (1, 3, 5, 10)], [1, 2, 3, 8])
        self.assertEqual(timeline({**plan, "mode": "cut"})[0]["output_at"], 2)

    def test_render_jobs_split_on_chunk_cores(self):
        chunks = make_chunks(300)
        plan = plan_cuts(300, [{"start": 100, "end": 130, "reason": "nudity"}], padding=0)
        jobs = render_jobs({**plan, "mode": "cut"}, chunks)
        self.assertEqual([j["pieces"] for j in jobs], [[[0, 100]], [[130, 240]], [[240, 300]]])
        blur = render_jobs(plan_obscure(300, [{"start": 100, "end": 130, "reason": "nudity"}], padding=0), chunks)
        self.assertEqual(blur[0]["blur"], [[100, 120]])
        self.assertEqual(blur[1]["blur"], [[120, 130]])


class SubtitleTest(unittest.TestCase):
    VTT = ("WEBVTT\n\n1\n00:00:00.500 --> 00:00:01.500\nHello <i>there</i>\n\n"
           "2\n00:00:02.500 --> 00:00:03.500\nWhat the hell\n\n"
           "00:00:05.000 --> 00:00:06.000\nThat is bullshit\n")

    def test_parse_and_write_round_trip(self):
        cues = parse_vtt(self.VTT)
        self.assertEqual([c["text"] for c in cues], ["Hello there", "What the hell", "That is bullshit"])
        self.assertEqual(parse_vtt(write_vtt(cues)), cues)

    def test_cut_mode_masks_drops_and_retimes(self):
        plan = {**plan_cuts(10, [{"start": 2, "end": 4, "reason": "nudity"}], padding=0), "mode": "cut"}
        cues, summary = censor_cues(parse_vtt(self.VTT.replace("hell", "damn")), plan)
        self.assertEqual([c["text"] for c in cues], ["Hello there", "That is b*******"])
        self.assertEqual((cues[1]["start"], cues[1]["end"]), (3, 4))
        self.assertEqual((summary["dropped_cues"], summary["masked_words"]), (1, 2))

    def test_blur_mode_keeps_timing_and_hides_toxic_speech(self):
        plan = plan_obscure(10, [{"start": 0.5, "end": 1.5, "reason": "toxic_speech"}], padding=0)
        cues, _ = censor_cues(parse_vtt(self.VTT), plan)
        self.assertEqual(cues[0]["text"], "[censored speech]")
        self.assertEqual(cues[2]["start"], 5)

    def test_mask_text(self):
        self.assertEqual(mask_text("Shit! A cocktail glass."), ("S***! A cocktail glass.", 1))

    def test_toxicity_events_use_threshold(self):
        segments = [{"start": 0, "end": 2, "text": "you are lovely"}, {"start": 2, "end": 4, "text": "you idiot"},
                    {"start": 4, "end": 5, "text": "  "}]
        scorer = lambda texts: {"toxicity": [0.1 if "lovely" in t else 0.9 for t in texts],
                                "insult": [0.0 for _ in texts]}
        events = toxicity_events(segments, scorer, 0.8)
        self.assertEqual([(e["start"], e["reason"]) for e in events], [(2, "toxic_speech")])


class PolicyTest(unittest.TestCase):
    def test_profile_type_defaults_and_clamping(self):
        child = resolve_policy({"type": "child", "policy": {"nudity": 0.01}}, {}, "blur")
        self.assertEqual((child["nudity_threshold"], child["kissing"]), (0.25, True))
        guardian = resolve_policy({"type": "guardian", "policy": {"nudity": "x"}}, {}, "cut")
        self.assertEqual((guardian["nudity_threshold"], guardian["kissing"]), (0.8, False))
        with self.assertRaises(ValueError):
            resolve_policy({"type": "child"}, {}, "pixelate")

    def test_pin_lockout(self):
        pins = {"profiles": {"g": hash_pin("1234")}}
        ok, pins = check_pin(pins, "g", "1234", now=0)
        self.assertTrue(ok)
        for _ in range(5):
            ok, pins = check_pin(pins, "g", "9999", now=0)
            self.assertFalse(ok)
        with self.assertRaises(PinLocked):
            check_pin(pins, "g", "1234", now=10)
        self.assertTrue(check_pin(pins, "g", "1234", now=400)[0])


class DigestTest(unittest.TestCase):
    def test_weekly_digest_is_stored_and_sent(self):
        store, sent = MemoryStore(), []
        now = time.time()
        store.update_user("alice", {"uid": "alice", "email": "a@example.com"})
        store.update_user("quiet", {"uid": "quiet", "email": "q@example.com"})
        store.put_video("v1", {"user_id": "alice", "status": "Pending", "uploaded_at_epoch": now - 60,
                               "ai_analysis": {"timeline": [{"reasons": ["nudity", "swearing"]}]}})
        store.log("alice", "pin_failed")
        self.assertEqual(run_weekly(store, lambda *a: sent.append(a), now=now), 1)
        digest = next(iter(store.digests.values()))
        self.assertEqual((digest["uploads"], digest["findings"], digest["pin_failures"]),
                         (1, {"nudity": 1, "swearing": 1}, 1))
        self.assertIn("Wrong PIN attempts: 1", sent[0][2])
        self.assertIn("Videos uploaded: 0", digest_text(build_digest("x", [], [], now)))


@unittest.skipUnless(HAS_FFMPEG, "FFmpeg is required for render tests")
class JobFlowRenderTest(unittest.TestCase):
    """Real FFmpeg rendering, subtitles and report; the analyser is scripted."""

    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temporary.name)
        cls.source = cls.root / "source.mkv"
        srt = cls.root / "track.srt"
        srt.write_text("1\n00:00:00,500 --> 00:00:01,500\nHello friend\n\n"
                       "2\n00:00:02,500 --> 00:00:03,500\nThis is shit\n\n"
                       "3\n00:00:04,500 --> 00:00:05,500\nGoodbye\n", encoding="utf-8")
        run(["ffmpeg", "-v", "error", "-y",
             "-f", "lavfi", "-i", "color=red:s=320x240:r=25:d=2",
             "-f", "lavfi", "-i", "color=green:s=320x240:r=25:d=2",
             "-f", "lavfi", "-i", "color=blue:s=320x240:r=25:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=660:duration=2",
             "-i", str(srt),
             "-filter_complex", "[0:v][3:a][1:v][4:a][2:v][5:a]concat=n=3:v=1:a=1[v][a]",
             "-map", "[v]", "-map", "[a]", "-map", "6:s", "-c:v", "libx264", "-c:a", "aac",
             "-c:s", "srt", "-pix_fmt", "yuv420p", str(cls.source)])

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def run_flow(self, mode, events, residual=()):
        workdir = self.root / f"{mode}_{len(events)}_{len(residual)}"
        workdir.mkdir()
        calls = []

        def analyse(path, chunks, policy, label):
            calls.append(label)
            found = events if label == "source" else list(residual) if calls.count("verification") == 1 else []
            return [{"chunk": c, "events": found if c["index"] == 0 else [], "segments": [],
                     "sampled_frames": int((c["end"] - c["start"]) * 4), "language": "en"} for c in chunks]

        def render(path, jobs, has_audio):
            parts_dir = workdir / "parts"
            parts_dir.mkdir(exist_ok=True)
            return [name for job in jobs for name in render_part(path, job, has_audio, parts_dir)]

        policy = resolve_policy({"type": "child"}, {}, mode)
        result = run_job(self.source, workdir, {"created_at": time.time(), "filename": "source.mkv"},
                         policy, analyse, render)
        return result, workdir, calls

    @staticmethod
    def frequency(path, start, end):
        raw = run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000",
                   "-f", "f32le", "-"])
        samples = np.frombuffer(raw, dtype=np.float32)[int(start * 8000):int(end * 8000)]
        return int(np.fft.rfftfreq(len(samples), 1 / 8000)[np.abs(np.fft.rfft(samples)).argmax()])

    def test_cut_mode_removes_scene_and_retimes_subtitles(self):
        result, workdir, _ = self.run_flow("cut", [{"start": 2.35, "end": 3.65, "reason": "nudity"}])
        output = probe(workdir / "output.mp4")
        self.assertAlmostEqual(output["duration"], 4.0, delta=0.15)
        self.assertEqual(len(output["subtitles"]), 1)
        self.assertEqual(abs(self.frequency(workdir / "output.mp4", 2.5, 3.5) - 660) <= 3, True)
        cues = parse_vtt((workdir / "output.vtt").read_text(encoding="utf-8"))
        self.assertEqual([c["text"] for c in cues], ["Hello friend", "Goodbye"])
        self.assertAlmostEqual(cues[1]["start"], 2.5, delta=0.05)
        self.assertTrue((workdir / "report.pdf").read_bytes().startswith(b"%PDF"))
        self.assertEqual(result["guardrail_verdict"]["timeline"][0]["action"], "Removed")

    def test_blur_mode_bleeps_speech_and_masks_subtitles(self):
        result, workdir, _ = self.run_flow("blur", [{"start": 2.4, "end": 3.6, "reason": "swearing"},
                                                    {"start": 0.4, "end": 1.0, "reason": "nudity"}])
        output = workdir / "output.mp4"
        self.assertAlmostEqual(probe(output)["duration"], 6.0, delta=0.15)
        self.assertAlmostEqual(self.frequency(output, 2.6, 3.4), 1000, delta=3)
        self.assertAlmostEqual(self.frequency(output, 4.5, 5.5), 660, delta=3)
        vtt = (workdir / "output.vtt").read_text(encoding="utf-8")
        self.assertIn("This is s***", vtt)
        verdict = result["guardrail_verdict"]
        self.assertEqual(verdict["mode"], "blur")
        self.assertAlmostEqual(verdict["output_duration"], 6.0, delta=0.1)
        self.assertEqual(result["subtitles"]["source"], "embedded track")

    def test_blur_residual_is_blacked_out_then_verified(self):
        result, _, calls = self.run_flow("blur", [{"start": 0.4, "end": 1.0, "reason": "nudity"}],
                                         residual=[{"start": 0.5, "end": 0.9, "reason": "nudity"}])
        self.assertEqual(calls, ["source", "verification", "verification"])
        self.assertTrue(any(t["action"] == "Blacked out" for t in result["guardrail_verdict"]["timeline"]))

    def test_cut_residual_fails_closed(self):
        with self.assertRaises(ValueError):
            self.run_flow("cut", [{"start": 2, "end": 3, "reason": "nudity"}],
                          residual=[{"start": 0.5, "end": 0.9, "reason": "kissing"}])

    def test_report_builds_without_findings(self):
        result, workdir, _ = self.run_flow("blur", [])
        build_report(result, {"created_at": time.time(), "filename": "x.mp4"}, workdir / "again.pdf")
        self.assertGreater((workdir / "again.pdf").stat().st_size, 1000)

    def test_probe_uses_video_length_when_audio_runs_longer(self):
        # Matroska has no per-stream duration field; the container length follows the audio.
        clip = self.root / "audio_longer.mkv"
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=160x120:r=25:d=3",
             "-f", "lavfi", "-i", "sine=frequency=300:duration=5", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             "-c:a", "aac", str(clip)])
        self.assertAlmostEqual(probe(clip)["duration"], 3.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
