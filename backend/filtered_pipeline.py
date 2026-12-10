"""PurePlay analysis models: NudeNet, VideoMAE, Whisper and Detoxify.

`Analyzer.analyse_chunk` scans one time range of a video with the thresholds of
the job's resolved policy. Model confidence is not a child-safety probability;
guardian review is required. VideoMAE weights: MCG-NJU/videomae-base-finetuned-
kinetics, CC-BY-NC-4.0.
"""
import os
import subprocess
import tempfile
from collections import deque
from pathlib import Path

import numpy as np
import torch
from nudenet import NudeDetector
from transformers import VideoMAEImageProcessor, VideoMAEForVideoClassification

if __package__:
    from .cut_media import probe, render_part, run
    from .jobflow import run_job
    from .policy import resolve_policy
    from .explain import score_severity
    from .speech_policy import speech_events, toxicity_events
else:
    from cut_media import probe, render_part, run
    from jobflow import run_job
    from policy import resolve_policy
    from explain import score_severity
    from speech_policy import speech_events, toxicity_events

MODEL_ID = "MCG-NJU/videomae-base-finetuned-kinetics"
MODEL_REVISION = "488eb9a0565f257b32866000305c8178965eb9f6"
MODEL_PATH = os.environ.get("PUREPLAY_VIDEOMAE_MODEL_PATH", "/opt/models/videomae")
SAMPLE_FPS = 4
# Interval between nudity checks (report FR-3.3, default 0.5 s); a multiple of 1/SAMPLE_FPS.
FRAME_INTERVAL = float(os.environ.get("PUREPLAY_FRAME_INTERVAL", "0.5"))
NUDITY_EVERY = max(1, round(FRAME_INTERVAL * SAMPLE_FPS))
# Speech clean-up before Whisper (report FR-3.4): keep timing, cut rumble and
# steady noise, even out loudness. None of these filters shift the timeline.
AUDIO_FILTER = "aresample=async=1:first_pts=0,highpass=f=80,afftdn=nf=-25,dynaudnorm=f=150:g=15"
WINDOW_FRAMES = 16
STRIDE_FRAMES = 8
FRAME = 320
NUDITY_CLASSES = {
    "FEMALE_GENITALIA_EXPOSED", "MALE_GENITALIA_EXPOSED",
    "FEMALE_BREAST_EXPOSED", "BUTTOCKS_EXPOSED", "ANUS_EXPOSED",
}


class Analyzer:
    def __init__(self, log=print):
        from huggingface_hub import snapshot_download

        self.log = log
        torch.set_num_threads(2)
        self.nudity = NudeDetector()
        model_path = MODEL_PATH
        if not Path(model_path).is_dir():
            model_path = snapshot_download(MODEL_ID, revision=MODEL_REVISION,
                                           allow_patterns=["*.json", "*.safetensors", "README.md"])
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self.processor = VideoMAEImageProcessor.from_pretrained(model_path, local_files_only=True)
        self.action = VideoMAEForVideoClassification.from_pretrained(
            model_path, local_files_only=True).to(self.device).eval()
        self.kissing_id = next(int(key) for key, value in self.action.config.id2label.items()
                               if value.lower() == "kissing")
        self._whisper = None
        self._detoxify = None

    @property
    def whisper(self):
        if self._whisper is None:
            import whisper
            self._whisper = whisper.load_model("base", device=str(self.device))
        return self._whisper

    def toxicity(self, texts):
        if self._detoxify is None:
            from detoxify import Detoxify
            self._detoxify = Detoxify("original", device=str(self.device))
        return self._detoxify.predict(texts)

    def kissing(self, frames, threshold):
        inputs = self.processor(list(frames), return_tensors="pt", do_center_crop=False,
                                size={"height": 224, "width": 224}).to(self.device)
        with torch.inference_mode():
            probabilities = self.action(**inputs).logits.softmax(-1)[0]
        score = float(probabilities[self.kissing_id])
        return score, score >= threshold or int(probabilities.argmax()) == self.kissing_id

    def scan_visuals(self, source, start, length, policy):
        events, window, sampled = [], deque(maxlen=WINDOW_FRAMES), 0
        end = start + length
        visual = policy.get("visual", True)
        kissing_on = visual and policy["kissing"]
        command = ["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{start:.3f}", "-i", str(source),
                   "-t", f"{length:.3f}", "-an", "-vf",
                   f"fps={SAMPLE_FPS},scale={FRAME}:{FRAME}:force_original_aspect_ratio=decrease,"
                   f"pad={FRAME}:{FRAME}:(ow-iw)/2:(oh-ih)/2", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
        last_window_end = 0

        def window_event(first, last, frames):
            score, flagged = self.kissing(frames, policy["kissing_threshold"])
            if flagged:
                events.append({"start": start + first / SAMPLE_FPS, "end": min(end, start + last / SAMPLE_FPS),
                               "reason": "kissing", "score": round(score, 3), "labels": ["kissing"],
                               "severity": "mild"})

        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
            try:
                while True:
                    raw = process.stdout.read(FRAME * FRAME * 3)
                    if not raw:
                        break
                    if len(raw) != FRAME * FRAME * 3:
                        raise RuntimeError("Truncated decoded frame")
                    frame = np.frombuffer(raw, dtype=np.uint8).reshape(FRAME, FRAME, 3)
                    timestamp = start + sampled / SAMPLE_FPS
                    window.append(frame)
                    if visual and sampled % NUDITY_EVERY == 0:
                        for detection in self.nudity.detect(frame[:, :, ::-1].copy()):
                            if (detection["class"] in NUDITY_CLASSES
                                    and detection["score"] >= policy["nudity_threshold"]):
                                score = round(float(detection["score"]), 3)
                                events.append({"start": max(start, timestamp - 0.5),
                                               "end": min(end, timestamp + 0.5), "reason": "nudity",
                                               "score": score, "labels": [detection["class"].lower()],
                                               "severity": score_severity("nudity", score)})
                    sampled += 1
                    if (kissing_on and len(window) == WINDOW_FRAMES
                            and (sampled - WINDOW_FRAMES) % STRIDE_FRAMES == 0):
                        window_event(sampled - WINDOW_FRAMES, sampled, window)
                        last_window_end = sampled
                if kissing_on and window and last_window_end != sampled:
                    frames = list(window) + [window[-1]] * (WINDOW_FRAMES - len(window))
                    window_event(max(0, sampled - WINDOW_FRAMES), sampled, frames)
                if process.wait(timeout=60):
                    errors.seek(0)
                    raise RuntimeError("Video decoding failed: " + errors.read().decode(errors="replace")[-500:])
            finally:
                process.stdout.close()
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if sampled < max(1, int(length * SAMPLE_FPS) - 2):
            raise RuntimeError("Visual scan did not cover the full chunk")
        return events, sampled

    def transcribe(self, source, start, length):
        with tempfile.TemporaryDirectory() as temporary:
            audio = Path(temporary) / "speech.wav"
            # Decoding failures propagate; they are never treated as silence.
            run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y", "-ss", f"{start:.3f}",
                 "-i", str(source), "-t", f"{length:.3f}", "-map", "0:a:0", "-vn",
                 "-af", AUDIO_FILTER, "-ac", "1", "-ar", "16000", str(audio)])
            transcript = self.whisper.transcribe(str(audio), word_timestamps=True,
                                                 fp16=self.device.type == "cuda", temperature=0)
        for segment in transcript.get("segments", []):
            segment["start"] += start
            segment["end"] += start
            for word in segment.get("words") or []:
                word["start"] += start
                word["end"] += start
        return transcript

    def analyse_chunk(self, source, chunk, policy, has_audio):
        length = chunk["end"] - chunk["start"]
        events, sampled = self.scan_visuals(source, chunk["start"], length, policy)
        segments, language = [], None
        if has_audio:
            transcript = self.transcribe(source, chunk["start"], length)
            language = transcript.get("language")
            segments = [{"start": s["start"], "end": s["end"], "text": s.get("text", "")}
                        for s in transcript.get("segments", [])]
            if policy.get("audio", True):
                events += speech_events(transcript)
                events += toxicity_events(segments, self.toxicity, policy["toxicity_threshold"])
        self.log(f"[PurePlay] chunk {chunk['index']} {chunk['start']:.0f}-{chunk['end']:.0f}s: "
                 f"{len(events)} findings, {sampled} frames")
        return {"chunk": chunk, "events": events, "segments": segments,
                "sampled_frames": sampled, "language": language}


class FilteringPipeline:
    """Sequential runner for local development (no Modal fan-out)."""

    def __init__(self, progress_callback=None, run_id="local"):
        self.progress_callback = progress_callback or (lambda *a: None)
        self.analyzer = Analyzer(log=lambda message: print(message, flush=True))
        self.run_id = run_id

    def process(self, source, workdir, policy=None, job=None):
        policy = policy or resolve_policy({"type": "child"}, {}, "blur")
        job = job or {"created_at": __import__("time").time(), "filename": Path(source).name}
        workdir = Path(workdir)
        workdir.mkdir(parents=True, exist_ok=True)
        parts_dir = workdir / "parts"
        parts_dir.mkdir(exist_ok=True)

        def analyse(path, chunks, current_policy, label):
            has_audio = probe(path)["has_audio"]
            results = []
            for chunk in chunks:
                self.progress_callback(label, chunk["index"], f"Analysing chunk {chunk['index'] + 1}/{len(chunks)}")
                results.append(self.analyzer.analyse_chunk(path, chunk, current_policy, has_audio))
            return results

        def render(path, part_jobs, has_audio):
            parts = []
            for part in part_jobs:
                parts += render_part(path, part, has_audio, parts_dir)
            return parts

        return run_job(source, workdir, job, policy, analyse, render,
                       progress=lambda stage, percent, message: self.progress_callback(stage, percent, message))
