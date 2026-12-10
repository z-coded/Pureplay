"""End-to-end and performance run for the Chapter 5 cases that need a full-size video.

It drives the real FastAPI app (fake sign-in, in-memory store), uploads a generated
45-minute, ~800 MB video in 8 MB parts with an interruption at 40 %, runs the real job
flow with FFmpeg (the analyser is scripted, so no ML models or GPU are needed), then
checks the outputs, the report, privacy rules and request latency.

    python -m backend.e2e_performance --workdir D:/pureplay-e2e --out docs/testing/E2E_RESULTS.json

Results are printed and written as JSON. Large files are kept under --workdir.
"""

import argparse
import hashlib
import json
import platform
import shutil
import statistics
import subprocess
import time
from pathlib import Path
from unittest.mock import Mock

from fastapi.testclient import TestClient

from backend.cloud_api import MAX_UPLOAD_BYTES, PART_BYTES, create_app, read_json, write_json
from backend.cut_media import make_chunks, probe, render_part, run
from backend.jobflow import run_job
from backend.store import MemoryStore
from backend.subtitles import parse_vtt

USERS = {"alice": {"uid": "alice", "email_verified": True, "email": "alice@example.test"},
         "bob": {"uid": "bob", "email_verified": True, "email": "bob@example.test"}}
DURATION = 45 * 60
SWEAR_AT = (600.0, 601.5)          # spoken profanity, also a subtitle cue
NUDITY_AT = (1300.0, 1306.0)       # visual finding
BOUNDARY_AT = (1199.0, 1201.0)     # spans the 1200 s chunk boundary (IT-11)


def household(uid):
    return [{"id": f"guardian_{uid}", "type": "guardian", "name": "Parent",
             "policy": {"nudity": 0.8, "profanity": 0.9}},
            {"id": "kid", "type": "child", "name": "Sam", "policy": {"nudity": 0.3, "profanity": 0.4}}]


def make_source(directory):
    """45-minute 640x360 video with a tone and a SubRip track, encoded at ~2.3 Mbit/s."""
    source = directory / "long_source.mkv"
    if source.exists():
        return source
    srt = directory / "long.srt"
    srt.write_text("1\n00:00:05,000 --> 00:00:07,000\nWelcome to the film\n\n"
                   "2\n00:05:00,000 --> 00:05:02,000\nThat was bullshit\n\n"
                   "3\n00:10:00,000 --> 00:10:01,500\nWhat the fuck is that\n\n"
                   "4\n00:30:00,000 --> 00:30:02,000\nAfter the removed scene\n\n"
                   "5\n00:44:50,000 --> 00:44:52,000\nThe end\n", encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"testsrc2=s=640x360:r=25:d={DURATION}",
                    "-f", "lavfi", "-i", f"sine=frequency=440:duration={DURATION}",
                    "-i", str(srt), "-map", "0:v", "-map", "1:a", "-map", "2:s",
                    "-c:v", "libx264", "-preset", "ultrafast", "-b:v", "2300k", "-maxrate", "2300k",
                    "-bufsize", "4600k", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
                    "-c:s", "srt", str(source)], check=True)
    return source


class Harness:
    def __init__(self, root):
        self.root = root / "jobs"
        shutil.rmtree(self.root, ignore_errors=True)
        self.root.mkdir(parents=True)
        self.store = MemoryStore()
        for uid in USERS:
            self.store.update_user(uid, {"uid": uid, "email": USERS[uid]["email"], "profiles": household(uid)})
        self.submitted = []
        self.client = TestClient(create_app(self.root, Mock(), self.submitted.append, self.verify,
                                            ["https://pureplay.example"], self.store))

    @staticmethod
    def verify(token):
        if token not in USERS:
            raise ValueError("bad token")
        return USERS[token]

    @staticmethod
    def auth(uid="alice"):
        return {"Authorization": f"Bearer {uid}"}

    def send_part(self, upload_id, source, number, size):
        with source.open("rb") as handle:
            handle.seek(number * PART_BYTES)
            part = handle.read(min(PART_BYTES, size - number * PART_BYTES))
        headers = {**self.auth(), "X-Part-SHA256": hashlib.sha256(part).hexdigest()}
        response = self.client.put(f"/api/uploads/{upload_id}/parts/{number}", content=part, headers=headers)
        assert response.status_code == 200, response.text
        return len(part)


def upload_with_interruption(h, source, mode):
    size = source.stat().st_size
    started = time.perf_counter()
    start = h.client.post("/api/uploads", headers=h.auth(), json={
        "filename": source.name, "size": size, "profile_id": "kid", "mode": mode})
    assert start.status_code == 201, start.text
    upload_id = start.json()["upload_id"]
    parts = -(-size // PART_BYTES)
    stop_at = int(parts * 0.4)
    for number in range(stop_at):
        h.send_part(upload_id, source, number, size)
    # Connection drops here. The client asks the server what it already has and resumes.
    state = h.client.get(f"/api/uploads/{upload_id}", headers=h.auth()).json()
    assert state["received"] == list(range(stop_at)), "Server lost received parts"
    early = h.client.post(f"/api/uploads/{upload_id}/complete", headers=h.auth())
    assert early.status_code == 409, "Incomplete upload was accepted"
    resent = 0
    for number in range(parts):
        if number not in state["received"]:
            h.send_part(upload_id, source, number, size)
            resent += 1
    done = h.client.post(f"/api/uploads/{upload_id}/complete", headers=h.auth())
    assert done.status_code == 202, done.text
    elapsed = time.perf_counter() - started
    job_id = done.json()["job_id"]
    assembled = h.root / job_id / ("input" + source.suffix)
    assert assembled.stat().st_size == size
    return job_id, {"bytes": size, "parts": parts, "interrupted_after_part": stop_at,
                    "parts_resent_after_resume": resent, "parts_sent_twice": resent - (parts - stop_at),
                    "seconds": round(elapsed, 1), "mb_per_second": round(size / 1048576 / elapsed, 1),
                    "early_complete_rejected": early.status_code}


def scripted_analyse(stats):
    """Stands in for the GPU models: reports fixed findings, as a chunk would see them."""
    events = [{"start": SWEAR_AT[0], "end": SWEAR_AT[1], "reason": "swearing", "score": 0.95,
               "severity": "severe", "labels": ["fuck"]},
              {"start": NUDITY_AT[0], "end": NUDITY_AT[1], "reason": "nudity", "score": 0.91,
               "severity": "severe", "labels": ["female_breast_exposed"]},
              {"start": BOUNDARY_AT[0], "end": BOUNDARY_AT[1], "reason": "kissing", "score": 0.8,
               "severity": "mild", "labels": ["kissing"]}]

    def analyse(path, chunks, policy, label):
        stats.setdefault("calls", []).append({"label": label, "chunks": len(chunks)})
        results = []
        for chunk in chunks:
            found = []
            if label == "source":
                # Each chunk reports every event that touches it, overlap included,
                # exactly like the real analyser does near a boundary.
                found = [e for e in events if e["start"] < chunk["end"] and e["end"] > chunk["start"]]
            results.append({"chunk": chunk, "events": found, "segments": [],
                            "sampled_frames": int((chunk["end"] - chunk["start"]) * 2), "language": "en"})
        return results
    return analyse


def parallel_render(parts_dir, workers):
    from concurrent.futures import ThreadPoolExecutor

    def render(path, jobs, has_audio):
        parts_dir.mkdir(exist_ok=True)
        with ThreadPoolExecutor(workers) as pool:
            done = list(pool.map(lambda job: render_part(path, job, has_audio, parts_dir), jobs))
        return [name for files in done for name in files]
    return render


def process(h, job_id, workers):
    directory = h.root / job_id
    job = read_json(directory / "job.json")
    source = directory / ("input" + job["extension"])
    stats = {}
    started = time.perf_counter()
    write_json(directory / "status.json", {"status": "processing"})
    result = run_job(source, directory, job, job["policy"], scripted_analyse(stats),
                     parallel_render(directory / "parts", workers))
    elapsed = time.perf_counter() - started
    write_json(directory / "result.json", result)
    write_json(directory / "status.json", {"status": "complete"})
    shutil.rmtree(directory / "parts", ignore_errors=True)
    return result, {"seconds": round(elapsed, 1),
                    "realtime_factor": round(DURATION / elapsed, 1), "analyser_calls": stats["calls"]}


def av_sync(path):
    out = run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,start_time,duration",
               "-of", "json", str(path)])
    streams = {s["codec_type"]: s for s in json.loads(out)["streams"] if s["codec_type"] in ("video", "audio")}
    start_gap = abs(float(streams["video"].get("start_time", 0)) - float(streams["audio"].get("start_time", 0)))
    end_gap = abs(float(streams["video"]["start_time"]) + float(streams["video"]["duration"])
                  - float(streams["audio"]["start_time"]) - float(streams["audio"]["duration"]))
    return {"start_offset_ms": round(start_gap * 1000, 1), "end_offset_ms": round(end_gap * 1000, 1)}


def pdf_text(path):
    try:
        from pypdf import PdfReader
    except ImportError:
        return None
    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def check_outputs(h, job_id, result, mode):
    directory = h.root / job_id
    verdict = result["guardrail_verdict"]
    output = probe(directory / "output.mp4")
    checks = {"mode": mode, "verification_passed": verdict["verification_passed"],
              "findings": len(verdict["timeline"]), "summary": verdict["summary"],
              "output_duration": round(output["duration"], 2),
              "expected_duration": round(result["edit_plan"]["output_duration"], 2),
              "av_sync": av_sync(directory / "output.mp4"),
              "subtitle_streams_in_mp4": len(output["subtitles"])}
    assert abs(output["duration"] - result["edit_plan"]["output_duration"]) <= 0.5
    # IT-11: the boundary kissing event is one interval, not two.
    kiss = [i for i in verdict["timeline"] if "kissing" in i["reasons"]]
    checks["boundary_event_intervals"] = len(kiss)
    assert len(kiss) == 1, kiss
    assert all(i.get("severity") and i.get("reasoning") for i in verdict["timeline"])
    # FT-14 / IT-12: the swear cue is masked; in cut mode later cues move back by the removed time.
    cues = parse_vtt((directory / "output.vtt").read_text(encoding="utf-8"))
    joined = " ".join(c["text"] for c in cues)
    assert "fuck" not in joined.lower() and "bullshit" not in joined.lower(), joined
    assert "That was b*******" in joined, joined          # listed word masked in a cue
    if mode == "cut":                                      # cue inside a removed scene is dropped
        assert "What the" not in joined, joined
    else:                                                  # word-list match is masked in place
        assert "What the f*** is that" in joined, joined
    checks["subtitle_cues"] = [c["text"] for c in cues]
    after = next(c for c in cues if c["text"] == "After the removed scene")
    removed_before = sum(i["end"] - i["start"] for i in result["edit_plan"]["removed_intervals"]
                         if i["end"] <= 1800)
    expected = 1800 - removed_before
    checks["subtitle_retiming_error_s"] = round(abs(after["start"] - expected), 3)
    assert checks["subtitle_retiming_error_s"] <= 0.2
    # UT-14/15/16: the PDF exists, is served to the owner only, and lists the intervals.
    job = read_json(directory / "job.json")
    report = h.client.get(f"/api/reports/{job_id}?token={job['playback_token']}")
    assert report.status_code == 200 and report.content.startswith(b"%PDF")
    assert "attachment" in report.headers["content-disposition"]
    checks["report_bytes"] = len(report.content)
    text = pdf_text(directory / "report.pdf")
    if text is not None:
        for needle in ("Severe", "Kissing" if mode == "blur" else "Removed", "Sam"):
            assert needle.lower() in text.lower(), needle
        checks["report_text_checked"] = True
    assert h.client.get(f"/api/reports/{job_id}?token=wrong").status_code == 404
    assert h.client.get(f"/api/jobs/{job_id}", headers=h.auth("bob")).status_code == 404
    assert h.client.delete(f"/api/jobs/{job_id}", headers=h.auth("bob")).status_code == 404
    checks["other_user_blocked"] = True
    return checks


def latency(h, job_id, rounds):
    job = read_json(h.root / job_id / "job.json")
    calls = [("GET /api/me", lambda: h.client.get("/api/me", headers=h.auth())),
             ("GET /api/jobs/{id}", lambda: h.client.get(f"/api/jobs/{job_id}", headers=h.auth())),
             ("GET /api/subtitles/{id}",
              lambda: h.client.get(f"/api/subtitles/{job_id}?token={job['playback_token']}")),
             ("GET /api/health", lambda: h.client.get("/api/health"))]
    report = {}
    for name, call in calls:
        times = []
        for _ in range(rounds):
            started = time.perf_counter()
            assert call().status_code == 200
            times.append((time.perf_counter() - started) * 1000)
        times.sort()
        report[name] = {"p50_ms": round(statistics.median(times), 1),
                        "p95_ms": round(times[int(len(times) * 0.95) - 1], 1),
                        "max_ms": round(times[-1], 1)}
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--workdir", default="D:/pureplay-e2e")
    parser.add_argument("--out", default="")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--rounds", type=int, default=200)
    parser.add_argument("--modes", default="cut,blur", help="Comma-separated: cut, blur")
    args = parser.parse_args()
    work = Path(args.workdir)
    work.mkdir(parents=True, exist_ok=True)
    report = {"machine": {"platform": platform.platform(), "python": platform.python_version()},
              "started": time.strftime("%Y-%m-%d %H:%M:%S")}

    started = time.perf_counter()
    source = make_source(work)
    report["source"] = {**{k: probe(source)[k] for k in ("duration", "has_audio")},
                        "bytes": source.stat().st_size, "subtitle_streams": len(probe(source)["subtitles"]),
                        "chunks": len(make_chunks(DURATION)),
                        "generate_seconds": round(time.perf_counter() - started, 1)}
    h = Harness(work)

    # FT-13: oversize file refused before any bytes are sent.
    big = h.client.post("/api/uploads", headers=h.auth(), json={
        "filename": "big.mp4", "size": int(1.2 * 1024 ** 3), "profile_id": "kid", "mode": "blur"})
    report["oversize_upload"] = {"bytes": int(1.2 * 1024 ** 3), "status": big.status_code,
                                 "limit": MAX_UPLOAD_BYTES}
    assert big.status_code == 413

    for mode in args.modes.split(","):
        job_id, upload = upload_with_interruption(h, source, mode)
        result, timing = process(h, job_id, args.workers)
        report[mode] = {"upload": upload, "processing": timing, "checks": check_outputs(h, job_id, result, mode)}
        if mode == "blur":
            report["latency"] = latency(h, job_id, args.rounds)
        # IT-13: deleting the job removes the video, captions and report.
        deleted = h.client.delete(f"/api/jobs/{job_id}", headers=h.auth())
        assert deleted.status_code == 200 and not (h.root / job_id).exists()
        report[mode]["checks"]["deleted_with_job"] = True
        print(json.dumps({mode: report[mode]}, indent=2))

    report["total_seconds"] = round(time.perf_counter() - started, 1)
    report["passed"] = True
    text = json.dumps(report, indent=2)
    print(text)
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
