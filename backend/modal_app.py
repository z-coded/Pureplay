"""Deploy from the repository root: python -m modal deploy backend/modal_app.py

Only the Modal SDK is required on your laptop. Model loading, image builds and
video processing run on Modal.

Required secret `pureplay-config`:
  FIREBASE_PROJECT_ID, ALLOWED_ORIGINS, FIREBASE_SERVICE_ACCOUNT_JSON
Optional (weekly digest email): SMTP_HOST, SMTP_PORT, SMTP_USER, SMTP_PASSWORD, SMTP_FROM
"""

import os
from pathlib import Path

import modal

BACKEND = Path(__file__).parent
app = modal.App("pureplay-ai")
media_volume = modal.Volume.from_name("pureplay-media", create_if_missing=True)
settings = modal.Secret.from_name("pureplay-config", required_keys=[
    "FIREBASE_PROJECT_ID", "ALLOWED_ORIGINS", "FIREBASE_SERVICE_ACCOUNT_JSON",
])
JOBS = Path("/media/jobs")
ANALYSIS_WORKERS = 4

api_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("fastapi==0.149.0", "google-auth[requests]>=2.38,<3",
                 "cachecontrol>=0.14,<1", "cryptography>=44", "firebase-admin>=6.6,<8")
    .add_local_file(BACKEND / "cloud_api.py", "/opt/pureplay/cloud_api.py")
    .add_local_file(BACKEND / "policy.py", "/opt/pureplay/policy.py")
    .add_local_file(BACKEND / "store.py", "/opt/pureplay/store.py")
    .add_local_file(BACKEND / "digest.py", "/opt/pureplay/digest.py")
)


def excluded_backend_file(path):
    path = Path(path)
    return "__pycache__" in path.parts or "clips" in path.parts or path.suffix != ".py"


worker_base_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "libgl1", "libglib2.0-0")
    .pip_install("torch==2.8.0", "torchvision==0.23.0",
                 index_url="https://download.pytorch.org/whl/cpu")
    .pip_install("nudenet==3.4.2", "onnxruntime>=1.20,<2", "numpy>=1.26,<3",
                 "opencv-python-headless>=4.8,<5", "Pillow>=10,<12",
                 "openai-whisper==20250625", "transformers==4.57.1", "huggingface-hub==0.36.0",
                 "detoxify==0.5.2", "reportlab>=4.2,<5", "firebase-admin>=6.6,<8",
                 "fastapi==0.149.0")
    .env({"PYTHONPATH": "/opt/pureplay", "OMP_NUM_THREADS": "2", "MKL_NUM_THREADS": "2"})
    .run_commands(
        "python -c \"import whisper; whisper.load_model('base', device='cpu')\"",
        "python -c \"from huggingface_hub import snapshot_download; "
        "snapshot_download('MCG-NJU/videomae-base-finetuned-kinetics', "
        "revision='488eb9a0565f257b32866000305c8178965eb9f6', "
        "local_dir='/opt/models/videomae', "
        "allow_patterns=['*.json','*.safetensors','README.md'])\"",
        "python -c \"from detoxify import Detoxify; Detoxify('original', device='cpu')\"",
    )
)
worker_image = worker_base_image.add_local_dir(BACKEND, "/opt/pureplay", ignore=excluded_backend_file)


@app.cls(image=worker_image, cpu=2, memory=8192, timeout=1800, max_containers=ANALYSIS_WORKERS,
         scaledown_window=60, volumes={"/media": media_volume})
class ChunkAnalyzer:
    @modal.enter()
    def load(self):
        from filtered_pipeline import Analyzer
        self.analyzer = Analyzer()

    @modal.method()
    def analyse(self, path, chunk, policy, has_audio):
        media_volume.reload()
        return self.analyzer.analyse_chunk(path, chunk, policy, has_audio)


@app.function(image=worker_image, cpu=2, memory=4096, timeout=1800, max_containers=ANALYSIS_WORKERS,
              scaledown_window=60, volumes={"/media": media_volume})
def render_part(path, part_job, has_audio, directory):
    from cut_media import render_part as render
    media_volume.reload()
    outputs = render(path, part_job, has_audio, directory)
    media_volume.commit()
    return outputs


@app.function(image=worker_image, cpu=1, memory=4096, timeout=2 * 60 * 60, max_containers=4,
              volumes={"/media": media_volume}, secrets=[settings], retries=0)
def process_video(job_id: str):
    import shutil
    import time
    import traceback

    from cloud_api import JOB_DEADLINE_SECONDS, read_json, write_json
    from cut_media import probe
    from jobflow import run_job
    from store import store_from_environment

    store = store_from_environment()
    media_volume.reload()
    directory = JOBS / job_id
    job = read_json(directory / "job.json")
    source = directory / ("input" + job["extension"])
    parts = directory / "parts"

    def progress(stage, percent, message):
        write_json(directory / "status.json", {"status": "processing", "stage": stage,
                                               "percent": percent, "message": message})
        media_volume.commit()

    def analyse(path, chunks, policy, label):
        media_volume.commit()
        has_audio = probe(path)["has_audio"]
        progress(label, 10 if label == "source" else 78,
                 f"{'Analysing' if label == 'source' else 'Verifying'} {len(chunks)} chunk(s) "
                 f"on up to {ANALYSIS_WORKERS} workers")
        return list(ChunkAnalyzer().analyse.starmap(
            [(str(path), chunk, policy, has_audio) for chunk in chunks]))

    def render(path, part_jobs, has_audio):
        parts.mkdir(exist_ok=True)
        media_volume.commit()
        outputs = render_part.starmap([(str(path), part, has_audio, str(parts)) for part in part_jobs])
        files = [name for group in outputs for name in group]
        media_volume.reload()
        return files

    if time.time() - job["created_at"] > JOB_DEADLINE_SECONDS:
        write_json(directory / "status.json", {"status": "failed", "error": "Job expired in queue"})
        media_volume.commit()
        store.update_video(job_id, {"status": "Failed", "error": "Job expired in queue"})
        return
    progress("start", 1, "Starting")
    try:
        result = run_job(source, directory, job, job["policy"], analyse, render, progress)
        write_json(directory / "result.json", result)
        write_json(directory / "status.json", {"status": "complete"})
        analysis = {**result["guardrail_verdict"], "flag_count": result["flag_count"],
                    "subtitles": result["subtitles"],
                    "policy": result["policy"], "models": result["models"],
                    "language": result["language"], "verification": result["verification"]}
        store.update_video(job_id, {"status": "Pending", "ai_analysis": analysis,
                                    "completed_at": time.time()})
        store.log(job["uid"], "processed", {"video_id": job_id, "findings": result["flag_count"],
                                            "profile_id": job["policy"].get("profile_id"),
                                            "profile_name": job.get("profile_name", ""),
                                            "file": job.get("filename")})
        notify(job, f"Your video \"{job.get('title') or job.get('filename')}\" is ready to review",
               f"PurePlay finished filtering \"{job.get('title') or job.get('filename')}\": "
               f"{result['flag_count']} moment(s) were filtered.\n\n"
               "Open PurePlay to watch it, check the timeline and download the PDF report. "
               "It stays out of the child gallery until you approve it.\n")
    except Exception as exc:
        traceback.print_exc()
        detail = getattr(exc, "detail", str(exc)) or type(exc).__name__
        write_json(directory / "status.json", {"status": "failed",
                                               "error": f"Video processing failed: {detail}"})
        for name in ("output.mp4", "output.vtt", "report.pdf"):
            (directory / name).unlink(missing_ok=True)
        store.update_video(job_id, {"status": "Failed", "error": detail[:500]})
        store.log(job["uid"], "failed", {"video_id": job_id, "error": detail[:200],
                                         "profile_id": job["policy"].get("profile_id"),
                                         "file": job.get("filename")})
        notify(job, "PurePlay could not filter your video",
               f"Filtering \"{job.get('title') or job.get('filename')}\" failed: {detail[:300]}\n\n"
               "Nothing was published. You can upload the video again.\n")
    finally:
        source.unlink(missing_ok=True)
        shutil.rmtree(parts, ignore_errors=True)
        media_volume.commit()


def notify(job, subject, body):
    """Processing-complete email (report FR-10.2, CI-2). Never fails the job."""
    try:
        from digest import smtp_sender

        send = smtp_sender(os.environ)
        if send and job.get("email"):
            send(job["email"], subject, body)
    except Exception as exc:  # mail problems must not change the job result
        print(f"[PurePlay] notification email not sent: {type(exc).__name__}")


@app.function(image=api_image, secrets=[settings], schedule=modal.Cron("0 7 * * 1"), timeout=900,
              volumes={"/media": media_volume})
def weekly_digest():
    import sys
    sys.path.insert(0, "/opt/pureplay")
    from digest import run_weekly, smtp_sender
    from store import store_from_environment

    def report_for(video_id):
        path = JOBS / str(video_id) / "report.pdf"
        return path.read_bytes() if path.is_file() else None

    media_volume.reload()
    sent = run_weekly(store_from_environment(), smtp_sender(os.environ), report_for=report_for)
    print(f"[PurePlay] weekly digests emailed: {sent}")


@app.function(image=api_image, cpu=0.5, memory=1024, timeout=300,
              max_containers=1, min_containers=0, scaledown_window=60,
              volumes={"/media": media_volume}, secrets=[settings])
@modal.concurrent(max_inputs=1)
@modal.asgi_app()
def api():
    import sys
    sys.path.insert(0, "/opt/pureplay")
    from cloud_api import create_app, firebase_verifier
    from store import store_from_environment

    return create_app(
        root=str(JOBS), volume=media_volume,
        submit_job=lambda job_id: process_video.spawn(job_id),
        verify_token=firebase_verifier(os.environ["FIREBASE_PROJECT_ID"]),
        origins=[v.strip().rstrip("/") for v in os.environ["ALLOWED_ORIGINS"].split(",") if v.strip()],
        store=store_from_environment(),
    )
