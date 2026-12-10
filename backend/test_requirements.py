"""Tests named after the final report's requirements (Chapter 2, Table 2.28-2.37).

Each test checks the code path that implements one requirement, without the
ML models: findings are supplied as they would come from the analyser.
"""

import hashlib
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.cloud_api import create_app
from backend.cut_media import plan_cuts, plan_obscure, probe, render_part, run
from backend.digest import run_weekly
from backend.explain import describe, score_severity
from backend.jobflow import run_job, summarise, timeline
from backend.policy import resolve_policy
from backend.speech_policy import listed_word, mask_text, speech_events, toxicity_events
from backend.store import MemoryStore
from backend.subtitles import censor_cues


class ProfilePolicyRequirements(unittest.TestCase):
    def test_fr_1_3_and_7_1_child_profile_is_locked_in_child_safe_mode(self):
        loose = {"type": "child", "policy": {"nudity": 0.9, "profanity": 0.95, "kissing": False,
                                             "visual": False, "audio": False}}
        policy = resolve_policy(loose, {}, "blur")
        self.assertEqual((policy["visual"], policy["audio"], policy["kissing"]), (True, True, True))
        self.assertEqual((policy["nudity_threshold"], policy["toxicity_threshold"]), (0.3, 0.4))

    def test_fr_7_1_teen_modalities_can_be_switched_off_separately(self):
        policy = resolve_policy({"type": "teen", "policy": {"visual": False, "kissing": True}}, {}, "blur")
        self.assertEqual((policy["visual"], policy["audio"], policy["kissing"]), (False, True, False))
        policy = resolve_policy({"type": "teen", "policy": {"audio": False}}, {}, "blur")
        self.assertEqual((policy["visual"], policy["audio"]), (True, False))

    def test_fr_7_2_and_6_5_sensitivity_levels_and_child_stricter_than_teen(self):
        high = resolve_policy({"type": "teen", "policy": {"nudity": 0.3, "profanity": 0.4}}, {}, "blur")
        low = resolve_policy({"type": "teen", "policy": {"nudity": 0.7, "profanity": 0.9}}, {}, "blur")
        self.assertLess(high["nudity_threshold"], low["nudity_threshold"])
        child, teen = (resolve_policy({"type": t}, {}, "blur") for t in ("child", "teen"))
        self.assertLess(child["nudity_threshold"], teen["nudity_threshold"])
        self.assertLess(child["toxicity_threshold"], teen["toxicity_threshold"])

    def test_fr_2_2_platform_threshold_is_a_ceiling(self):
        policy = resolve_policy({"type": "guardian"}, {"nsfwThreshold": 0.4, "profanityThreshold": 0.5}, "blur")
        self.assertEqual((policy["nudity_threshold"], policy["toxicity_threshold"]), (0.4, 0.5))


class SpeechRequirements(unittest.TestCase):
    def test_fr_5_3_blacklist_catches_common_variants_but_not_innocent_words(self):
        for variant, word in (("FUUUCK", "fuck"), ("sh1t", "shit"), ("f**k", "fuck"), ("Bullshit", "bullshit")):
            self.assertEqual(listed_word(variant), word, variant)
        for innocent in ("glass", "assess", "cocktail", "Dickens", "class", "Mississippi"):
            self.assertIsNone(listed_word(innocent), innocent)

    def test_fr_5_4_every_speech_finding_has_a_severity(self):
        transcript = {"segments": [{"start": 0, "end": 3, "text": "damn shit fuck", "words": [
            {"word": "damn", "start": 0, "end": 1}, {"word": "shit", "start": 1, "end": 2},
            {"word": "fuck", "start": 2, "end": 3}]}]}
        self.assertEqual([e["severity"] for e in speech_events(transcript)], ["mild", "moderate", "severe"])
        scorer = lambda texts: {"toxicity": [0.95, 0.8, 0.6], "severe_toxicity": [0.0, 0.0, 0.0],
                                "threat": [0.0, 0.0, 0.0], "insult": [0.95, 0.8, 0.6]}
        segments = [{"start": i, "end": i + 1, "text": f"line {i}"} for i in range(3)]
        events = toxicity_events(segments, scorer, 0.5)
        self.assertEqual([e["severity"] for e in events], ["severe", "moderate", "mild"])
        self.assertEqual(events[0]["labels"], ["insult", "toxicity"])

    def test_fr_5_2_and_6_2_mute_covers_the_whole_word(self):
        transcript = {"segments": [{"start": 0, "end": 4, "text": "oh shit", "words": [
            {"word": "oh", "start": 0, "end": 1}, {"word": "shit", "start": 2.2, "end": 2.6}]}]}
        plan = plan_obscure(10, speech_events(transcript))
        bleep = plan["bleep_intervals"][0]
        self.assertLessEqual(bleep["start"], 2.2)
        self.assertGreaterEqual(bleep["end"], 2.6)


class ExplainabilityRequirements(unittest.TestCase):
    EVENTS = [{"start": 1, "end": 2, "reason": "nudity", "score": 0.91, "severity": score_severity("nudity", 0.91),
               "labels": ["female_breast_exposed"]},
              {"start": 5, "end": 5.4, "reason": "swearing", "severity": "severe", "labels": ["fuck"]},
              {"start": 7, "end": 8, "reason": "toxic_speech", "score": 0.81, "severity": "moderate",
               "labels": ["insult"]}]

    def test_fr_8_1_and_7_3_each_flag_has_reasoning_category_and_confidence(self):
        items = timeline(plan_obscure(10, self.EVENTS))
        self.assertEqual([i["type"] for i in items], ["visual", "audio", "audio"])
        self.assertEqual([i["severity"] for i in items], ["severe", "severe", "moderate"])
        self.assertIn("Explicit visual content (nudity) detected in the picture, high confidence (0.91)",
                      items[0]["reasoning"])
        self.assertEqual(items[1]["reasoning"], "Severe profanity identified in the audio (word list match).")
        self.assertIn("insult", items[2]["reasoning"])
        self.assertEqual(items[0]["confidence"], "high")

    def test_fr_8_2_cut_mode_keeps_severity_through_merging(self):
        plan = {**plan_cuts(10, self.EVENTS[:2] + [{"start": 2.2, "end": 2.5, "reason": "kissing",
                                                   "severity": "mild"}]), "mode": "cut"}
        first = timeline(plan)[0]
        self.assertEqual((first["severity"], first["reasons"]), ("severe", ["kissing", "nudity"]))
        self.assertEqual(first["type"], "visual")

    def test_fr_9_4_detections_counted_by_category_and_severity(self):
        summary = summarise(timeline(plan_obscure(10, self.EVENTS)))
        self.assertEqual(summary["by_reason"], {"nudity": 1, "swearing": 1, "toxic_speech": 1})
        self.assertEqual(summary["by_severity"], {"severe": 2, "moderate": 1})

    def test_describe_handles_findings_without_a_score(self):
        self.assertEqual(describe({"reasons": ["kissing"], "severity": "mild", "score": None}),
                         "Kissing scene detected in the picture.")


class SubtitleRequirements(unittest.TestCase):
    def test_fr_7_1_audio_filtering_off_leaves_subtitles_unmasked(self):
        cues = [{"start": 0, "end": 1, "text": "That is bullshit"}]
        plan = plan_obscure(5, [])
        self.assertEqual(censor_cues(cues, plan, mask=False)[0][0]["text"], "That is bullshit")
        self.assertEqual(censor_cues(cues, plan)[0][0]["text"], "That is b*******")
        self.assertEqual(mask_text("sh1t happens"), ("s*** happens", 1))


class DigestRequirements(unittest.TestCase):
    def test_fr_8_3_and_7_4_digest_attaches_reports_and_counts_severity(self):
        store, sent = MemoryStore(), []
        now = time.time()
        store.update_user("alice", {"uid": "alice", "email": "a@example.com"})
        store.update_user("off", {"uid": "off", "email": "o@example.com", "digest_opt_out": True})
        for uid, vid in (("alice", "v1"), ("off", "v2")):
            store.put_video(vid, {"id": vid, "user_id": uid, "status": "Pending", "uploaded_at_epoch": now - 60,
                                  "profile_name": "Sam", "ai_analysis": {"timeline": [
                                      {"reasons": ["nudity"], "severity": "severe"}]}})
        reports = {"v1": b"%PDF-1.4 test"}
        self.assertEqual(run_weekly(store, lambda *a: sent.append(a), now=now, report_for=reports.get), 1)
        to, subject, body, attachments = sent[0]
        self.assertEqual(to, "a@example.com")
        self.assertEqual(attachments, [("pureplay-report-v1.pdf", b"%PDF-1.4 test")])
        self.assertIn("By severity: severe: 1", body)
        digest = next(iter(store.digests.values()))
        self.assertEqual((digest["profiles"], digest["severities"]), ({"Sam": 1}, {"severe": 1}))


@unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is required")
class MediaRequirements(unittest.TestCase):
    def test_fr_3_4_video_without_audio_skips_speech_and_renders(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "silent.mp4"
            run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "color=red:s=160x120:r=25:d=4",
                 "-c:v", "libx264", "-pix_fmt", "yuv420p", str(source)])
            seen = []

            def analyse(path, chunks, policy, label):
                seen.append(label)
                events = [{"start": 1, "end": 2, "reason": "nudity", "score": 0.8}] if label == "source" else []
                return [{"chunk": c, "events": events, "segments": [], "sampled_frames": 16, "language": None}
                        for c in chunks]

            def render(path, jobs, has_audio):
                self.assertFalse(has_audio)
                return [f for job in jobs for f in render_part(path, job, has_audio, root)]

            result = run_job(source, root, {"created_at": time.time(), "filename": "silent.mp4"},
                             resolve_policy({"type": "child"}, {}, "blur"), analyse, render)
            self.assertFalse(result["guardrail_verdict"]["audio_present"])
            self.assertFalse(probe(root / "output.mp4")["has_audio"])
            self.assertEqual(seen, ["source", "verification"])


class ActivityLogRequirements(unittest.TestCase):
    def test_fr_9_3_upload_is_logged_with_the_profile(self):
        with tempfile.TemporaryDirectory() as temporary:
            store = MemoryStore()
            store.update_user("alice", {"uid": "alice", "profiles": [
                {"id": "kid", "type": "child", "name": "Sam", "policy": {}}]})
            client = TestClient(create_app(Path(temporary), Mock(), Mock(),
                                           lambda token: {"uid": "alice", "email_verified": True},
                                           ["https://pureplay.example"], store))
            auth = {"Authorization": "Bearer alice"}
            data = b"demo bytes"
            upload = client.post("/api/uploads", headers=auth, json={
                "filename": "clip.mp4", "size": len(data), "profile_id": "kid", "mode": "blur"}).json()
            client.put(f"/api/uploads/{upload['upload_id']}/parts/0", content=data,
                       headers={**auth, "X-Part-SHA256": hashlib.sha256(data).hexdigest()})
            self.assertEqual(client.post(f"/api/uploads/{upload['upload_id']}/complete",
                                         headers=auth).status_code, 202)
            entry = store.activity[-1]
            self.assertEqual((entry["action"], entry["detail"]["profile_id"], entry["detail"]["profile_name"]),
                             ("upload", "kid", "Sam"))


if __name__ == "__main__":
    unittest.main()
