"""Cloud-only model/render smoke test (uses Modal credits):
    python -m modal run backend/modal_filter_check.py
    python -m modal run backend/modal_filter_check.py --job-id <id>   # rescan an output
"""
import modal

if modal.is_local():
    from modal_app import BACKEND, excluded_backend_file, worker_base_image
    worker_image = worker_base_image.apt_install("espeak-ng").add_local_dir(
        BACKEND, "/opt/pureplay", ignore=excluded_backend_file)
else:
    worker_image = None

app = modal.App("pureplay-filter-check")
media = modal.Volume.from_name("pureplay-media")


def dominant_frequency(samples, rate):
    import numpy as np
    return int(np.fft.rfftfreq(len(samples), 1 / rate)[np.abs(np.fft.rfft(samples)).argmax()])


@app.function(image=worker_image, cpu=2, memory=8192, timeout=1800)
def check():
    import tempfile
    import time
    from pathlib import Path

    import numpy as np

    from cut_media import concat_parts, make_chunks, plan_cuts, plan_obscure, render_jobs, run
    from cut_media import render_part
    from filtered_pipeline import FilteringPipeline
    from jobflow import run_job
    from policy import resolve_policy

    started = time.monotonic()
    report = {}
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        # Red / green / blue scenes with 440 / 880 / 660 Hz tones. Green is "flagged".
        source = root / "source.mp4"
        run(["ffmpeg", "-v", "error", "-y",
             "-f", "lavfi", "-i", "color=red:s=320x240:r=25:d=2",
             "-f", "lavfi", "-i", "color=green:s=320x240:r=25:d=2",
             "-f", "lavfi", "-i", "color=blue:s=320x240:r=25:d=2",
             "-f", "lavfi", "-i", "sine=frequency=440:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=880:duration=2",
             "-f", "lavfi", "-i", "sine=frequency=660:duration=2",
             "-filter_complex", "[0:v][3:a][1:v][4:a][2:v][5:a]concat=n=3:v=1:a=1[v][a]",
             "-map", "[v]", "-map", "[a]", "-c:v", "libx264", "-c:a", "aac",
             "-pix_fmt", "yuv420p", str(source)])
        chunks = make_chunks(6.0, size=2.5)  # force several parts

        def render(plan, name):
            parts_dir = root / f"{name}_parts"
            parts_dir.mkdir()
            parts = []
            for job in render_jobs(plan, chunks):
                parts += render_part(source, job, True, parts_dir)
            output = root / f"{name}.mp4"
            concat_parts(parts, output, plan["output_duration"], True)
            return output

        def pixels(path):
            raw = run(["ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=1:1",
                       "-pix_fmt", "rgb24", "-f", "rawvideo", "-"])
            return np.frombuffer(raw, dtype=np.uint8).reshape(-1, 3)

        def audio(path):
            raw = run(["ffmpeg", "-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", "8000",
                       "-f", "f32le", "-"])
            return np.frombuffer(raw, dtype=np.float32)

        # Cut mode: the green scene and the 880 Hz tone must be gone.
        cut = render(plan_cuts(6, [{"start": 2, "end": 4, "reason": "nudity"}], padding=0), "cut")
        p = pixels(cut)
        assert not np.any((p[:, 1] > p[:, 0]) & (p[:, 1] > p[:, 2])), "Flagged green frames survived"
        samples = audio(cut)
        report["cut_frequencies"] = [dominant_frequency(samples[int(o * 8000):int((o + 1) * 8000)], 8000)
                                     for o in (0.5, 2.5)]
        assert abs(report["cut_frequencies"][0] - 440) <= 2 and abs(report["cut_frequencies"][1] - 660) <= 2

        # Blur mode: same length, 880 Hz speech replaced by the 1 kHz bleep at 2-4 s.
        blur_plan = plan_obscure(6, [{"start": 2.4, "end": 3.6, "reason": "swearing"}], padding=0)
        blurred = render(blur_plan, "blur")
        samples = audio(blurred)
        report["bleep_frequency"] = dominant_frequency(samples[int(2.6 * 8000):int(3.4 * 8000)], 8000)
        report["kept_frequency"] = dominant_frequency(samples[int(0.5 * 8000):int(1.5 * 8000)], 8000)
        assert abs(report["bleep_frequency"] - 1000) <= 3, report
        assert abs(report["kept_frequency"] - 440) <= 2, report

        # Full model pipeline on spoken profanity, with a SubRip track, in both modes.
        spoken = root / "speech.wav"
        run(["espeak-ng", "-s", "140", "-w", str(spoken),
             "Hello friend. This is a fucking test. The video is finished."])
        srt = root / "speech.srt"
        srt.write_text("1\n00:00:01,000 --> 00:00:04,000\nThis is a fucking test.\n", encoding="utf-8")
        speech_video = root / "speech.mkv"
        run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=320x240:r=25:d=12",
             "-i", str(spoken), "-i", str(srt), "-map", "0:v", "-map", "1:a", "-map", "2:s",
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-c:s", "srt",
             "-af", "apad", "-t", "8", str(speech_video)])
        pipeline = FilteringPipeline()
        for mode in ("blur", "cut"):
            result = pipeline.process(speech_video, root / f"speech_{mode}",
                                      policy=resolve_policy({"type": "child"}, {}, mode),
                                      job={"created_at": time.time(), "filename": "speech.mkv"})
            verdict = result["guardrail_verdict"]
            assert verdict["verification_passed"]
            if not any("swearing" in item["reasons"] for item in verdict["timeline"]):
                heard = pipeline.analyzer.transcribe(speech_video, 0, 8)
                raise AssertionError(f"No swearing found. Whisper heard: {heard.get('text')!r}; "
                                     f"timeline: {verdict['timeline']}")
            vtt = (root / f"speech_{mode}" / "output.vtt").read_text(encoding="utf-8")
            # The cue is masked, replaced by "[censored speech]" over a bleep, or dropped with a cut.
            assert "fucking" not in vtt.lower(), vtt
            report[f"{mode}_subtitles"] = vtt.split("\n", 2)[-1].strip()
            assert (root / f"speech_{mode}" / "report.pdf").stat().st_size > 1000
            report[f"{mode}_findings"] = len(verdict["timeline"])

        # A residual finding after rendering must stop publication.
        def fake_analyse(path, chunk_list, policy, label):
            event = {"start": 1, "end": 2, "reason": "swearing"}
            return [{"chunk": c, "events": [event], "segments": [], "sampled_frames": 10,
                     "language": "en"} for c in chunk_list]

        def fake_render(path, jobs, has_audio):
            parts_dir = root / "residual_parts"
            parts_dir.mkdir(exist_ok=True)
            files = []
            for job in jobs:
                files += render_part(path, job, has_audio, parts_dir)
            return files

        workdir = root / "residual"
        workdir.mkdir()
        try:
            run_job(source, workdir, {"created_at": time.time(), "filename": "x"},
                    resolve_policy({"type": "child"}, {}, "cut"), fake_analyse, fake_render)
            raise AssertionError("Residual violation was published")
        except ValueError as exc:
            assert "still contains" in str(exc)
        assert not (workdir / "output.mp4").exists()
        report["residual_violation_rejected"] = True
    report["elapsed_seconds"] = round(time.monotonic() - started, 1)
    return report


@app.local_entrypoint()
def main(job_id: str = ""):
    print(inspect_existing.remote(job_id) if job_id else check.remote())


@app.function(image=worker_image, cpu=2, memory=8192, timeout=1800, volumes={"/media": media})
def inspect_existing(job_id: str):
    """Read-only rescan of a processed output, not its deleted source."""
    import re
    import time

    from cut_media import make_chunks, probe
    from filtered_pipeline import Analyzer
    from cloud_api import read_json

    if not re.fullmatch("[a-f0-9]{32}", job_id):
        raise ValueError("Invalid job ID")
    started = time.monotonic()
    path = f"/media/jobs/{job_id}/output.mp4"
    policy = read_json(f"/media/jobs/{job_id}/job.json")["policy"]
    metadata = probe(path)
    analyzer = Analyzer()
    events = []
    for chunk in make_chunks(metadata["duration"]):
        events += analyzer.analyse_chunk(path, chunk, policy, metadata["has_audio"])["events"]
    return {"artifact": "previously processed output", "duration": metadata["duration"],
            "events": events, "elapsed_seconds": round(time.monotonic() - started, 1)}
