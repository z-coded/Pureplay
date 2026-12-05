"""FYP filtering pipeline: pretrained models, timed cuts, output rescan.

Model confidence is not a child-safety probability. Guardian review is required.
VideoMAE weights: MCG-NJU/videomae-base-finetuned-kinetics, CC-BY-NC-4.0.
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
    from .cut_media import probe, plan_cuts, render_cuts, run
    from .speech_policy import speech_events
else:
    from cut_media import probe, plan_cuts, render_cuts, run
    from speech_policy import speech_events

MODEL_ID = "MCG-NJU/videomae-base-finetuned-kinetics"
MODEL_REVISION = "488eb9a0565f257b32866000305c8178965eb9f6"
MODEL_PATH = os.environ.get("PUREPLAY_VIDEOMAE_MODEL_PATH", "/opt/models/videomae")
SAMPLE_FPS = 4
WINDOW_FRAMES = 16
STRIDE_FRAMES = 8
NUDITY_SCORE_THRESHOLD = 0.50
NUDITY_CLASSES = {
    "FEMALE_GENITALIA_EXPOSED", "MALE_GENITALIA_EXPOSED",
    "FEMALE_BREAST_EXPOSED", "BUTTOCKS_EXPOSED", "ANUS_EXPOSED",
}


def format_timecode(seconds):
    milliseconds = max(0, round(float(seconds) * 1000))
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    whole_seconds, milliseconds = divmod(remainder, 1000)
    return f"{hours:02d}:{minutes:02d}:{whole_seconds:02d}.{milliseconds:03d}"


def make_flags(intervals):
    return [
        {
            "flag": index,
            "start_seconds": round(interval["start"], 3),
            "end_seconds": round(interval["end"], 3),
            "start_time": format_timecode(interval["start"]),
            "end_time": format_timecode(interval["end"]),
            "reasons": interval["reasons"],
        }
        for index, interval in enumerate(intervals, start=1)
    ]


class FilteringPipeline:
    def __init__(self, progress_callback=None, run_id="direct"):
        from huggingface_hub import snapshot_download

        self.progress_callback = progress_callback
        self.run_id = run_id
        self._report("model_loading", 0, "Initializing inference models")
        torch.set_num_threads(2)
        self._report("model_loading", 2, "Loading NudeNet detector")
        self.nudity = NudeDetector()
        self._report("model_loading", 4, "NudeNet detector ready")
        model_path = MODEL_PATH
        if not Path(model_path).is_dir():
            self._report("model_loading", 5, f"Downloading VideoMAE checkpoint {MODEL_ID}")
            model_path = snapshot_download(
                MODEL_ID,
                revision=MODEL_REVISION,
                allow_patterns=["*.json", "*.safetensors", "README.md"],
            )
        else:
            self._report("model_loading", 5, f"Using cached VideoMAE checkpoint at {model_path}")
        self.device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
        self._report("model_loading", 7, f"Loading VideoMAE weights onto {self.device}")
        self.processor = VideoMAEImageProcessor.from_pretrained(model_path, local_files_only=True)
        self.action = VideoMAEForVideoClassification.from_pretrained(
            model_path, local_files_only=True).to(self.device).eval()
        self.kissing_id = next(int(key) for key, value in self.action.config.id2label.items()
                               if value.lower() == "kissing")
        self.whisper = None
        self._report("model_loading", 10,
                     f"VideoMAE ready on {self.device}; Whisper will load after visual inference")

    def _report(self, stage, percent, message):
        percent = max(0.0, min(100.0, float(percent)))
        filled = round(percent / 5)
        bar = "#" * filled + "-" * (20 - filled)
        print(f"[PurePlay][run={self.run_id}][{stage}][{percent:5.1f}%] [{bar}] {message}",
              flush=True)
        if self.progress_callback:
            self.progress_callback(stage, round(percent, 1), message)

    def _get_whisper(self, stage, percent):
        if self.whisper is None:
            import whisper

            self._report(stage, percent, "Lazy-loading Whisper base after visual pass")
            self.whisper = whisper.load_model("base", device="cpu")
        self._report(stage, percent, f"Moving Whisper base to {self.device}")
        self.whisper.to(self.device)
        return self.whisper

    def _transcribe(self, audio, stage, progress_start, progress_end):
        model = self._get_whisper(stage, progress_start)
        self._report(stage, progress_start + (progress_end - progress_start) * 0.2,
                     "Transcribing audio with word timestamps")
        try:
            transcript = model.transcribe(
                str(audio), word_timestamps=True,
                fp16=self.device.type == "cuda", temperature=0)
            self._report(stage, progress_end, "Audio transcription complete")
            return transcript
        finally:
            if self.device.type == "cuda":
                self._report(stage, progress_end, "Releasing Whisper GPU memory")
                model.to("cpu")
                torch.cuda.empty_cache()

    def kissing(self, frames):
        # Preserve the full image rather than center-cropping away people.
        inputs = self.processor(list(frames), return_tensors="pt", do_center_crop=False,
                                size={"height": 224, "width": 224})
        inputs = inputs.to(self.device)
        with torch.inference_mode():
            probabilities = self.action(**inputs).logits.softmax(-1)[0]
        score = float(probabilities[self.kissing_id])
        # Starting operating point, explicitly not calibrated on the user's clips.
        return score, score >= 0.10 or int(probabilities.argmax()) == self.kissing_id

    def scan_visuals(self, source, duration, stage, progress_start, progress_end):
        events, window, sampled = [], deque(maxlen=WINDOW_FRAMES), 0
        expected_frames = max(1, int(duration * SAMPLE_FPS))
        last_progress_bucket = 0
        self._report(stage, progress_start, f"Decoding video at {SAMPLE_FPS} sampled fps")
        # A pipe keeps memory bounded and FFmpeg normalizes variable frame rates.
        command = ["ffmpeg", "-nostdin", "-v", "error", "-i", str(source),
                   "-an", "-vf", f"fps={SAMPLE_FPS},scale=320:320:force_original_aspect_ratio=decrease,"
                   "pad=320:320:(ow-iw)/2:(oh-ih)/2", "-pix_fmt", "rgb24",
                   "-f", "rawvideo", "-"]
        last_window_end = 0
        with tempfile.TemporaryFile() as errors:
            process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=errors)
            try:
                while True:
                    raw = process.stdout.read(320 * 320 * 3)
                    if not raw:
                        break
                    if len(raw) != 320 * 320 * 3:
                        raise RuntimeError("Truncated decoded frame")
                    frame = np.frombuffer(raw, dtype=np.uint8).reshape(320, 320, 3)
                    timestamp = sampled / SAMPLE_FPS
                    window.append(frame)
                    # NudeNet at 2 fps across the entire video; no 35-frame cap.
                    if sampled % 2 == 0:
                        detections = self.nudity.detect(frame[:, :, ::-1].copy())
                        for detection in detections:
                            if (detection["class"] in NUDITY_CLASSES
                                    and detection["score"] >= NUDITY_SCORE_THRESHOLD):
                                events.append({"start": max(0, timestamp - 0.5),
                                               "end": min(duration, timestamp + 0.5),
                                               "reason": "nudity",
                                               "score": float(detection["score"])})
                    sampled += 1
                    progress_bucket = min(100, int(sampled / expected_frames * 100) // 5 * 5)
                    if progress_bucket >= last_progress_bucket + 5:
                        last_progress_bucket = progress_bucket
                        progress = progress_start + (progress_end - progress_start) * progress_bucket / 100
                        self._report(stage, progress,
                                     f"Scanned {sampled}/{expected_frames} sampled frames; "
                                     f"{len(events)} candidate flags")
                    if len(window) == WINDOW_FRAMES and (sampled - WINDOW_FRAMES) % STRIDE_FRAMES == 0:
                        score, flagged = self.kissing(window)
                        if flagged:
                            events.append({"start": (sampled - WINDOW_FRAMES) / SAMPLE_FPS,
                                           "end": min(duration, sampled / SAMPLE_FPS),
                                           "reason": "kissing", "score": score})
                        last_window_end = sampled
                if window and last_window_end != sampled:
                    frames = list(window)
                    frames += [frames[-1]] * (WINDOW_FRAMES - len(frames))
                    score, flagged = self.kissing(frames)
                    if flagged:
                        events.append({"start": max(0, (sampled - WINDOW_FRAMES) / SAMPLE_FPS),
                                       "end": duration, "reason": "kissing", "score": score})
                if process.wait(timeout=30):
                    errors.seek(0)
                    raise RuntimeError("Video decoding failed: " + errors.read().decode(errors="replace")[-500:])
            finally:
                process.stdout.close()
                if process.poll() is None:
                    process.kill()
                    process.wait()
        if sampled < max(1, int(duration * SAMPLE_FPS) - 2):
            raise RuntimeError("Visual scan did not cover the full video")
        self._report(stage, progress_end,
                     f"Visual scan complete: {sampled} frames, {len(events)} candidate flags")
        return events, sampled

    def scan(self, source, label="scan", progress_start=10, progress_end=95):
        self._report(f"{label}_probe", progress_start, f"Reading media metadata: {source}")
        metadata = probe(source)
        visual_end = progress_start + (progress_end - progress_start) * 0.72
        events, sampled = self.scan_visuals(
            source, metadata["duration"], f"{label}_visual", progress_start, visual_end)
        language = None
        if metadata["has_audio"]:
            audio_start = visual_end
            self._report(f"{label}_audio", audio_start,
                         f"Extracting audio stream ({metadata.get('audio_codec') or 'unknown codec'})")
            # Decoding failures propagate; they are never treated as silent media.
            # Analyze the same first audio stream that render_cuts publishes.
            with tempfile.TemporaryDirectory() as temporary:
                audio = Path(temporary) / "speech.wav"
                run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-y",
                     "-i", str(source), "-map", "0:a:0", "-vn",
                     "-af", "aresample=async=1:first_pts=0",
                     "-ac", "1", "-ar", "16000", str(audio)])
                transcript = self._transcribe(
                    audio, f"{label}_audio", audio_start, progress_end)
            language = transcript.get("language")
            events += speech_events(transcript)
        else:
            self._report(f"{label}_audio", progress_end, "No audio stream; skipping speech analysis")
        self._report(f"{label}_scan", progress_end,
                     f"Scan complete: {len(events)} total candidate flags")
        return {"events": events, "sampled_frames": sampled,
                "language": language, **metadata}

    def process(self, source, destination, strict_verification=True):
        self._report("pipeline", 0, f"Starting pipeline for {source}")
        initial = self.scan(source, "source", 10, 52)
        self._report("cut_planning", 53,
                     f"Planning cuts from {len(initial['events'])} detected events")
        plan = plan_cuts(initial["duration"], initial["events"])
        self._report("cut_planning", 55,
                     f"Planned {len(plan['removed_intervals'])} flagged scenes; "
                     f"preserving {initial['duration'] - plan['removed_seconds']:.1f}s")
        rendered = render_cuts(
            source, destination, plan,
            progress_callback=lambda percent, message: self._report(
                "render", 56 + percent * 0.23, message))
        self._report("render", 80,
                     f"Rendered output; audio present={rendered['has_audio']} "
                     f"codec={rendered.get('audio_codec') or 'none'}")
        # Scan joins and retained scenes too; cloud processing rejects residual findings.
        verification = self.scan(destination, "verification", 81, 98)
        verification_passed = not verification["events"]
        flags = make_flags(plan["removed_intervals"])
        if strict_verification and not verification_passed:
            Path(destination).unlink(missing_ok=True)
            raise ValueError("The edited video still contains detected policy violations. "
                             "No playback was published; use a shorter clip or manual editing.")
        warnings = [
            "Guardian review required: detection can miss brief scenes, obscured nudity or speech.",
            "NudeNet confidence threshold is provisional and may miss low-confidence exposure.",
            "Kissing threshold is provisional; accuracy has not been measured on your demo clips.",
            "English profanity vocabulary only; euphemisms, transcription errors and other languages may be missed.",
        ]
        if not verification_passed:
            warnings.append("Demo preview only: the output still has automated findings and must not be shared with a child.")
        if initial["language"] not in (None, "en"):
            warnings.append("Non-English speech detected; the profanity policy does not cover this language.")
        self._report("complete", 100,
                     f"Inference complete: {len(flags)} flags, "
                     f"verified={verification_passed}, output={destination}")
        return {
            "success": True,
            "pipeline_version": "cuts-v1",
            "flag_count": len(flags),
            "flags": flags,
            "guardrail_verdict": {
                "guardrail_engine": "PurePlay interval policy v1",
                "decision": "FILTERED_REVIEW_REQUIRED",
                "safety_status": "REVIEW_REQUIRED",
                "policy_reason": (
                    "Filtered output passed a second automated scan. A guardian must review it before sharing with a child."
                    if verification_passed else
                    "Demo preview retained for model evaluation; automated findings remain. "
                    "Do not share this output with a child."
                ),
                "review_required": True,
                "verification_passed": verification_passed,
                "demo_preview": not verification_passed and not strict_verification,
                "removed_seconds": round(plan["removed_seconds"], 2),
                "removed_intervals": plan["removed_intervals"],
                "flags": flags,
                "audio_present": rendered["has_audio"],
                "audio_codec": rendered.get("audio_codec"),
                "original_duration": initial["duration"],
                "output_duration": rendered["duration"],
                "warnings": warnings,
            },
            "edit_plan": plan,
            "verification": {"passed": verification_passed,
                             "residual_event_count": len(verification["events"]),
                             "sampled_frames": verification["sampled_frames"],
                             "audio_present": verification["has_audio"]},
            "models": {"nudity": "NudeNet 320n", "kissing": "VideoMAE Kinetics-400",
                       "speech": "OpenAI Whisper base", "profanity": "English vocabulary v1"},
        }
