"""Local GPU demo backend for PurePlay.

Run with:
    python -m uvicorn backend.local_app:app --host 127.0.0.1 --port 8000
"""

import os
import re
import tempfile
import uuid
from pathlib import Path

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

try:
    from backend.filtered_pipeline import FilteringPipeline
    from backend.policy import resolve_policy
except ModuleNotFoundError:  # Allow running directly from the backend folder.
    from filtered_pipeline import FilteringPipeline
    from policy import resolve_policy

OUTPUT_DIR = Path(os.environ.get(
    "PUREPLAY_OUTPUT_DIR", Path(tempfile.gettempdir()) / "pureplay-local-outputs"))
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
MAX_LOCAL_UPLOAD_BYTES = 1024 * 1024 * 1024
LOCAL_EXTENSIONS = {".mp4", ".webm", ".avi", ".mkv"}
RUNS = {}

app = FastAPI(title="PurePlay Local GPU API", version="1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173", "http://127.0.0.1:5173",
        "http://localhost:4173", "http://127.0.0.1:4173",
        "http://localhost:4174", "http://127.0.0.1:4174",
    ],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.middleware("http")
async def log_sample_upload(request, call_next):
    if request.method == "POST" and request.url.path == "/api/samples/run":
        size = request.headers.get("content-length", "unknown")
        print(f"[PurePlay][upload][request] content_length={size}", flush=True)
    response = await call_next(request)
    if request.method == "POST" and request.url.path == "/api/samples/run":
        print(f"[PurePlay][upload][response] status={response.status_code}", flush=True)
    return response


@app.get("/api/health")
def health():
    return {"status": "online", "mode": "local", "service": "PurePlay Local GPU API"}


def process_sample(run_id, source, workdir, filename, mode="blur"):
    state = RUNS[run_id]
    output = workdir / "output.mp4"

    def on_progress(stage, progress, message):
        state.update({"stage": stage, "progress": progress, "message": message})

    try:
        policy = resolve_policy({"type": "child"}, {}, mode)
        result = FilteringPipeline(progress_callback=on_progress, run_id=run_id).process(
            str(source), workdir, policy=policy,
            job={"created_at": __import__("time").time(), "filename": filename})
        output_url = f"/api/results/{run_id}"
        intervals = result["guardrail_verdict"]["timeline"]
        result.update({
            "media_path": output_url,
            "subtitles_path": f"/api/results/{run_id}/subtitles",
            "report_path": f"/api/results/{run_id}/report",
            "flag_count": len(intervals),
            "flagged_scene_count": len(intervals),
            "status": "sample_processed",
            "source_path": filename,
            "output_path": output_url,
            "censored_video_url": output_url,
        })
        state.update({"status": "complete", "stage": "complete", "progress": 100,
                      "message": "Inference complete", "result": result})
        print(f"[PurePlay][run={run_id}][complete] flags={len(intervals)} output={output}", flush=True)
    except Exception as exc:
        state.update({"status": "failed", "stage": "failed", "error": str(exc),
                      "message": f"Inference failed: {exc}"})
        print(f"[PurePlay][run={run_id}][failed] {type(exc).__name__}: {exc}", flush=True)
        output.unlink(missing_ok=True)
    finally:
        __import__("shutil").rmtree(workdir / "parts", ignore_errors=True)
        source.unlink(missing_ok=True)


@app.post("/api/samples/run")
async def run_sample(background_tasks: BackgroundTasks, video: UploadFile = File(...),
                     mode: str = "blur"):
    if not video.filename:
        raise HTTPException(400, "A video file is required")
    suffix = Path(video.filename).suffix.lower()
    if suffix not in LOCAL_EXTENSIONS:
        raise HTTPException(400, "Supported formats: MP4, WebM, AVI and MKV")
    if mode not in {"blur", "cut"}:
        raise HTTPException(400, "Mode must be 'blur' or 'cut'")

    print(f"[PurePlay][upload][start] filename={Path(video.filename).name}", flush=True)
    content = await video.read(MAX_LOCAL_UPLOAD_BYTES + 1)
    if len(content) > MAX_LOCAL_UPLOAD_BYTES:
        raise HTTPException(413, "Maximum upload size is 1 GB")

    run_id = uuid.uuid4().hex
    source = OUTPUT_DIR / f"{run_id}_input{suffix}"
    workdir = OUTPUT_DIR / run_id
    workdir.mkdir()
    source.write_bytes(content)
    print(f"[PurePlay][upload][complete] bytes={len(content)} run={run_id}", flush=True)
    RUNS[run_id] = {"run_id": run_id, "status": "processing", "stage": "queued",
                    "progress": 0, "message": "Upload received; starting inference"}
    background_tasks.add_task(process_sample, run_id, source, workdir, Path(video.filename).name, mode)
    return {"run_id": run_id, **RUNS[run_id]}


@app.get("/api/samples/runs/{run_id}")
def sample_run_status(run_id: str):
    if not re.fullmatch(r"[0-9a-f]{32}", run_id) or run_id not in RUNS:
        raise HTTPException(404, "Inference run not found")
    return RUNS[run_id]


def result_file(result_id, name, media_type):
    if not re.fullmatch(r"[0-9a-f]{32}", result_id):
        raise HTTPException(404, "File not found")
    path = OUTPUT_DIR / result_id / name
    if not path.is_file():
        raise HTTPException(404, "File not found")
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, no-store"})


@app.get("/api/results/{result_id}")
def get_result(result_id: str):
    return result_file(result_id, "output.mp4", "video/mp4")


@app.get("/api/results/{result_id}/subtitles")
def get_subtitles(result_id: str):
    return result_file(result_id, "output.vtt", "text/vtt")


@app.get("/api/results/{result_id}/report")
def get_report(result_id: str):
    return result_file(result_id, "report.pdf", "application/pdf")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.local_app:app", host="127.0.0.1", port=8000, reload=False)
