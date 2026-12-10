"""PurePlay Cloud API. No ML imports; deployed by modal_app.py.

Every rule that matters is enforced here, not in the browser: identity,
suspension, quotas, policy resolution, guardian PINs, approvals and admin
actions. The browser may only read its own Firestore records (see
firestore.rules); all writes that affect safety go through this API.
"""

import hashlib
import json
import re
import secrets
import shutil
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

try:
    from .policy import MODES, PinLocked, check_pin, hash_pin, resolve_policy
except ImportError:
    from policy import MODES, PinLocked, check_pin, hash_pin, resolve_policy

MB = 1024 * 1024
PART_BYTES = 8 * MB
MAX_UPLOAD_BYTES = 1024 * MB
MAX_STORED_BYTES = 20 * 1024 * MB
ACCOUNT_STORAGE_BYTES = 3 * 1024 * MB
DAILY_JOBS = 10
# Forgot-PIN reset needs a sign-in (password or Google) this recent.
RECENT_SIGN_IN_SECONDS = 5 * 60
JOB_DEADLINE_SECONDS = 2 * 60 * 60
UPLOAD_EXPIRY_SECONDS = 24 * 60 * 60
EXTENSIONS = {".mp4": "video/mp4", ".webm": "video/webm",
              ".avi": "video/x-msvideo", ".mkv": "video/x-matroska"}
ACTIVE = {"queued", "processing"}


def write_json(path, data):
    path = Path(path)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(data), encoding="utf-8")
    temporary.replace(path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def firebase_verifier(project_id):
    import cachecontrol
    import requests
    from google.auth.transport.requests import Request as GoogleRequest
    from google.oauth2 import id_token

    # ID tokens are checked against Google's public signing certificates.
    project_id = project_id.strip()
    if not project_id:
        raise RuntimeError("FIREBASE_PROJECT_ID must be set")
    request = GoogleRequest(session=cachecontrol.CacheControl(requests.Session()))

    def verify(token):
        claims = id_token.verify_firebase_token(token, request, audience=project_id)
        uid = claims.get("sub")
        if claims.get("iss") != f"https://securetoken.google.com/{project_id}":
            raise ValueError("Invalid Firebase token issuer")
        if not isinstance(uid, str) or not 1 <= len(uid) <= 128:
            raise ValueError("Invalid Firebase user ID")
        auth_time = claims.get("auth_time")
        if not isinstance(auth_time, (int, float)) or auth_time > time.time():
            raise ValueError("Invalid Firebase authentication time")
        return {**claims, "uid": uid}

    return verify


# ------------------------------------------------------------------ request bodies
class UploadStart(BaseModel):
    filename: str = Field(min_length=1, max_length=200)
    size: int = Field(gt=0)
    profile_id: str = Field(min_length=1, max_length=200)
    mode: str = "blur"
    title: str = Field(default="", max_length=200)


class PinBody(BaseModel):
    profile_id: str = Field(min_length=1, max_length=200)
    pin: str = Field(default="", max_length=6)
    current_guardian_pin: str = Field(default="", max_length=6)


class SuspendBody(BaseModel):
    suspended: bool
    reason: str = Field("", max_length=300)


class AdminBody(BaseModel):
    admin: bool
    reason: str = Field("", max_length=300)


class StatusBody(BaseModel):
    status: str
    reason: str = Field("", max_length=300)


class SettingsBody(BaseModel):
    nsfwThreshold: float = Field(ge=0.25, le=0.9)
    profanityThreshold: float = Field(ge=0.3, le=0.95)


def create_app(root, volume, submit_job, verify_token, origins, store, clock=time.time):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    uploads = root / "_uploads"
    uploads.mkdir(exist_ok=True)
    if not origins or "*" in origins:
        raise RuntimeError("Set explicit ALLOWED_ORIGINS")

    api = FastAPI(title="PurePlay Cloud API", version="2.0")

    # Registered before CORS so CORS wraps it: an unexpected error still reaches the
    # browser as a readable 500 instead of looking like a network failure.
    @api.middleware("http")
    async def readable_errors(request: Request, call_next):
        try:
            return await call_next(request)
        except Exception as error:
            print(f"Unhandled error on {request.method} {request.url.path}: {error!r}", flush=True)
            return JSONResponse({"detail": "The PurePlay service hit an internal error. "
                                           "Try again in a minute; if it persists, contact the administrator."},
                                status_code=500)

    api.add_middleware(
        CORSMiddleware, allow_origins=origins,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Part-SHA256"],
        expose_headers=["Accept-Ranges", "Content-Range", "Content-Disposition"],
    )

    # ------------------------------------------------------------ identity
    def current_user(request: Request):
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise HTTPException(401, "Sign in with your Firebase account first")
        try:
            claims = verify_token(token)
        except Exception:
            raise HTTPException(401, "Login expired or invalid; sign in again") from None
        record = store.get_user(claims["uid"])
        if record is None:
            # First request from an account without a record (e.g. registered while the
            # database was unavailable): create the same record sign-up would have made.
            email = claims.get("email", "")
            record = {"id": claims["uid"], "uid": claims["uid"], "email": email,
                      "display_name": claims.get("name") or email.split("@")[0],
                      "role": "guardian", "suspended": False,
                      "created_at": datetime.fromtimestamp(clock(), timezone.utc).isoformat()}
            store.update_user(claims["uid"], record)
        if record.get("suspended"):
            raise HTTPException(403, "This account is suspended")
        provider = (claims.get("firebase") or {}).get("sign_in_provider")
        return {"uid": claims["uid"], "email": claims.get("email", ""),
                "admin": claims.get("admin") is True,
                "verified": claims.get("email_verified") is True or provider == "google.com",
                "auth_time": claims.get("auth_time"), "record": record}

    def admin_user(user=Depends(current_user)):
        if not user["admin"]:
            raise HTTPException(403, "Administrator access required")
        return user

    # ------------------------------------------------------------ jobs on disk
    def job_dirs():
        return [p for p in root.iterdir() if re.fullmatch(r"[0-9a-f]{32}", p.name)]

    def get_job(job_id):
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise HTTPException(404, "Job not found")
        volume.reload()
        directory = root / job_id
        if not (directory / "job.json").is_file():
            raise HTTPException(404, "Job not found")
        return directory, read_json(directory / "job.json")

    def owned_job(job_id, user):
        directory, job = get_job(job_id)
        if job["uid"] != user["uid"]:
            raise HTTPException(404, "Job not found")
        return directory, job

    def job_status(directory, job):
        path = directory / "status.json"
        state = read_json(path) if path.exists() else {"status": "queued"}
        if state["status"] in ACTIVE and clock() - job["created_at"] > JOB_DEADLINE_SECONDS:
            return {"status": "failed", "error": "Job exceeded the 2-hour processing limit"}
        return state

    def usage(uid):
        stored, today, active = 0, 0, False
        day_start = clock() - 24 * 60 * 60
        for directory in job_dirs():
            path = directory / "job.json"
            if not path.is_file():
                continue
            job = read_json(path)
            if job["uid"] != uid:
                continue
            stored += sum(p.stat().st_size for p in directory.rglob("*") if p.is_file())
            today += job["created_at"] >= day_start
            active = active or job_status(directory, job)["status"] in ACTIVE
        for meta in uploads.glob("*/upload.json"):
            upload = read_json(meta)
            if upload["uid"] == uid:
                stored += sum(p.stat().st_size for p in meta.parent.glob("part_*"))
        return {"stored_bytes": stored, "jobs_today": today, "active_job": active}

    def total_stored():
        return sum(p.stat().st_size for p in root.rglob("*") if p.is_file())

    def sweep_uploads():
        for meta in uploads.glob("*/upload.json"):
            if clock() - read_json(meta)["created_at"] > UPLOAD_EXPIRY_SECONDS:
                shutil.rmtree(meta.parent, ignore_errors=True)

    def links(job_id, job):
        token = job["playback_token"]
        return {"media_path": f"/api/media/{job_id}?token={token}",
                "subtitles_path": f"/api/subtitles/{job_id}?token={token}",
                "report_path": f"/api/reports/{job_id}?token={token}"}

    # ------------------------------------------------------------ general
    @api.get("/api/health")
    def health():
        return {"status": "online", "mode": "jobs", "service": "PurePlay Cloud API",
                "pipeline": "pureplay-v3"}

    @api.get("/api/me")
    def me(user=Depends(current_user)):
        volume.reload()
        pins = store.get_pins(user["uid"])
        return {"uid": user["uid"], "admin": user["admin"], "email_verified": user["verified"],
                "usage": usage(user["uid"]),
                "limits": {"max_upload_bytes": MAX_UPLOAD_BYTES, "part_bytes": PART_BYTES,
                           "account_storage_bytes": ACCOUNT_STORAGE_BYTES, "daily_jobs": DAILY_JOBS,
                           "max_duration_seconds": 3600, "extensions": sorted(EXTENSIONS)},
                "pins": {pid: True for pid in (pins.get("profiles") or {})},
                "pin_locked_until": pins.get("locked_until", 0)}

    # ------------------------------------------------------------ resumable upload
    @api.post("/api/uploads", status_code=201)
    def start_upload(body: UploadStart, user=Depends(current_user)):
        if not user["verified"]:
            raise HTTPException(403, "Verify your email address before uploading videos")
        extension = Path(body.filename).suffix.lower()
        if extension not in EXTENSIONS:
            raise HTTPException(400, "Supported formats: MP4, WebM, AVI and MKV")
        if body.size > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "Maximum upload size is 1 GB")
        if body.mode not in MODES:
            raise HTTPException(400, "Mode must be 'blur' or 'cut'")
        profiles = (user["record"].get("profiles") or [])
        profile = next((p for p in profiles if p.get("id") == body.profile_id), None)
        if profile is None:
            raise HTTPException(400, "Unknown profile; reload the page and try again")
        volume.reload()
        sweep_uploads()
        used = usage(user["uid"])
        if used["active_job"]:
            raise HTTPException(409, "A video is already queued or processing for this account")
        if used["jobs_today"] >= DAILY_JOBS:
            raise HTTPException(429, f"Daily limit of {DAILY_JOBS} videos reached; try again tomorrow")
        if used["stored_bytes"] + body.size > ACCOUNT_STORAGE_BYTES:
            raise HTTPException(507, "Your 3 GB storage is full; delete old videos first")
        if total_stored() + body.size > MAX_STORED_BYTES:
            raise HTTPException(507, "Service storage is full; try again later")
        upload_id = uuid.uuid4().hex
        policy = resolve_policy(profile, store.get_settings(), body.mode)
        (uploads / upload_id).mkdir()
        write_json(uploads / upload_id / "upload.json", {
            "uid": user["uid"], "email": user["email"], "filename": Path(body.filename).name,
            "title": body.title or Path(body.filename).stem, "extension": extension,
            "size": body.size, "policy": policy, "created_at": clock(),
            "profile_name": str(profile.get("name") or "")[:60],
            "part_count": -(-body.size // PART_BYTES)})
        volume.commit()
        return {"upload_id": upload_id, "part_bytes": PART_BYTES, "received": []}

    def own_upload(upload_id, user):
        if not re.fullmatch(r"[0-9a-f]{32}", upload_id):
            raise HTTPException(404, "Upload not found")
        meta = uploads / upload_id / "upload.json"
        if not meta.is_file():
            raise HTTPException(404, "Upload not found or expired; start again")
        upload = read_json(meta)
        if upload["uid"] != user["uid"]:
            raise HTTPException(404, "Upload not found")
        return meta.parent, upload

    def received(directory):
        return sorted(int(p.name[5:]) for p in directory.glob("part_*") if p.name[5:].isdigit())

    @api.get("/api/uploads/{upload_id}")
    def upload_state(upload_id: str, user=Depends(current_user)):
        volume.reload()
        directory, upload = own_upload(upload_id, user)
        return {"upload_id": upload_id, "part_bytes": PART_BYTES, "part_count": upload["part_count"],
                "received": received(directory)}

    @api.put("/api/uploads/{upload_id}/parts/{number}")
    async def upload_part(upload_id: str, number: int, request: Request, user=Depends(current_user)):
        directory, upload = own_upload(upload_id, user)
        if not 0 <= number < upload["part_count"]:
            raise HTTPException(400, "Part number out of range")
        expected = (upload["size"] - number * PART_BYTES if number == upload["part_count"] - 1
                    else PART_BYTES)
        data = bytearray()
        async for chunk in request.stream():
            data += chunk
            if len(data) > PART_BYTES:
                raise HTTPException(413, "Part is larger than 8 MB")
        if len(data) != expected:
            raise HTTPException(400, f"Part {number} should be {expected} bytes")
        checksum = request.headers.get("x-part-sha256", "").lower()
        if not secrets.compare_digest(checksum, hashlib.sha256(data).hexdigest()):
            raise HTTPException(400, "Part checksum does not match; resend it")
        temporary = directory / f"part_{number:05d}.tmp"
        temporary.write_bytes(data)
        temporary.replace(directory / f"part_{number:05d}")
        volume.commit()
        return {"received": number}

    @api.delete("/api/uploads/{upload_id}")
    def abort_upload(upload_id: str, user=Depends(current_user)):
        directory, _ = own_upload(upload_id, user)
        shutil.rmtree(directory)
        volume.commit()
        return {"deleted": True}

    @api.post("/api/uploads/{upload_id}/complete", status_code=202)
    def complete_upload(upload_id: str, user=Depends(current_user)):
        volume.reload()
        directory, upload = own_upload(upload_id, user)
        have = received(directory)
        if have != list(range(upload["part_count"])):
            missing = sorted(set(range(upload["part_count"])) - set(have))
            raise HTTPException(409, f"Missing parts: {missing[:10]}")
        if usage(user["uid"])["active_job"]:
            raise HTTPException(409, "A video is already queued or processing for this account")
        job_id = uuid.uuid4().hex
        job_dir = root / job_id
        job_dir.mkdir()
        source = job_dir / ("input" + upload["extension"])
        try:
            with source.open("wb") as output:
                for number in have:
                    with (directory / f"part_{number:05d}").open("rb") as part:
                        shutil.copyfileobj(part, output, 1024 * 1024)
            if source.stat().st_size != upload["size"]:
                raise HTTPException(400, "Assembled file size does not match the upload")
            job = {"uid": user["uid"], "email": upload["email"], "created_at": clock(),
                   "extension": upload["extension"], "filename": upload["filename"],
                   "title": upload["title"], "size": upload["size"], "policy": upload["policy"],
                   "profile_name": upload.get("profile_name", ""),
                   "playback_token": secrets.token_urlsafe(32)}
            write_json(job_dir / "job.json", job)
            shutil.rmtree(directory)
            volume.commit()
            now = clock()
            store.put_video(job_id, {
                "id": job_id, "user_id": user["uid"], "user_email": upload["email"],
                "title": upload["title"], "file_name": upload["filename"],
                "file_size": upload["size"], "mime_type": EXTENSIONS[upload["extension"]],
                "status": "Processing", "mode": upload["policy"]["mode"],
                "profile_id": upload["policy"]["profile_id"], "profile_name": upload.get("profile_name", ""),
                "ai_analysis": None,
                "uploaded_at": datetime.fromtimestamp(now, timezone.utc).isoformat(),
                "uploaded_at_epoch": now, **links(job_id, job)})
            store.log(user["uid"], "upload", {"video_id": job_id, "file": upload["filename"],
                                              "size": upload["size"], "mode": upload["policy"]["mode"],
                                              "profile_id": upload["policy"]["profile_id"],
                                              "profile_name": upload.get("profile_name", "")})
            submit_job(job_id)
        except Exception:
            if not (job_dir / "job.json").exists():
                shutil.rmtree(job_dir, ignore_errors=True)
                volume.commit()
            raise
        return {"job_id": job_id, "status": "queued"}

    # ------------------------------------------------------------ job status and files
    @api.get("/api/jobs/{job_id}")
    def status(job_id: str, user=Depends(current_user)):
        directory, job = owned_job(job_id, user)
        state = job_status(directory, job)
        if state["status"] == "complete":
            return {"job_id": job_id, "status": "complete",
                    "result": {**read_json(directory / "result.json"), **links(job_id, job)}}
        return {"job_id": job_id, **state}

    def token_file(job_id, token, name, media_type, download=None):
        directory, job = get_job(job_id)
        if not secrets.compare_digest(token, job["playback_token"]):
            raise HTTPException(404, "File not found")
        if job_status(directory, job)["status"] != "complete" or not (directory / name).is_file():
            raise HTTPException(404, "File is not ready")
        headers = {"Cache-Control": "private, no-store"}
        return FileResponse(directory / name, media_type=media_type, headers=headers,
                            filename=download, content_disposition_type="attachment")\
            if download else FileResponse(directory / name, media_type=media_type, headers=headers)

    @api.get("/api/media/{job_id}")
    def media(job_id: str, token: str = ""):
        return token_file(job_id, token, "output.mp4", "video/mp4")

    @api.get("/api/subtitles/{job_id}")
    def subtitles(job_id: str, token: str = ""):
        return token_file(job_id, token, "output.vtt", "text/vtt")

    @api.get("/api/reports/{job_id}")
    def report(job_id: str, token: str = ""):
        return token_file(job_id, token, "report.pdf", "application/pdf",
                          download=f"pureplay-report-{job_id[:8]}.pdf")

    def remove_job(job_id, directory, job, actor, reason=""):
        if job_status(directory, job)["status"] in ACTIVE:
            raise HTTPException(409, "Wait for processing to finish before deleting")
        shutil.rmtree(directory)
        volume.commit()
        store.delete_video(job_id)
        store.log(actor, "delete", {"video_id": job_id, "owner": job["uid"], "file": job.get("filename"),
                                    **({"reason": reason} if reason else {})})
        return {"deleted": True}

    @api.delete("/api/jobs/{job_id}")
    def delete(job_id: str, user=Depends(current_user)):
        directory, job = owned_job(job_id, user)
        return remove_job(job_id, directory, job, user["uid"])

    # ------------------------------------------------------------ guardian review
    @api.post("/api/videos/{job_id}/approve")
    def approve(job_id: str, user=Depends(current_user)):
        directory, job = owned_job(job_id, user)
        if job_status(directory, job)["status"] != "complete":
            raise HTTPException(409, "Processing has not finished")
        result = read_json(directory / "result.json")
        if result.get("guardrail_verdict", {}).get("verification_passed") is not True:
            raise HTTPException(409, "This output has not passed verification")
        video = store.get_video(job_id) or {}
        if video.get("status") == "Flagged":
            raise HTTPException(409, "An administrator flagged this video")
        now = datetime.fromtimestamp(clock(), timezone.utc).isoformat()
        store.update_video(job_id, {"status": "Approved", "guardian_approved_at": now,
                                    "guardian_approved_by": user["uid"]})
        store.log(user["uid"], "approve", {"video_id": job_id})
        return {"status": "Approved"}

    @api.post("/api/videos/{job_id}/unapprove")
    def unapprove(job_id: str, user=Depends(current_user)):
        owned_job(job_id, user)
        store.update_video(job_id, {"status": "Pending", "guardian_approved_at": None,
                                    "guardian_approved_by": None})
        store.log(user["uid"], "unapprove", {"video_id": job_id})
        return {"status": "Pending"}

    # ------------------------------------------------------------ guardian PINs
    def profile_exists(user, profile_id):
        return any(p.get("id") == profile_id for p in user["record"].get("profiles") or [])

    def guardian_id(user):
        return f"guardian_{user['uid']}"

    def verify_or_raise(user, pins, profile_id, pin):
        try:
            ok, updated = check_pin(pins, profile_id, pin, clock())
        except PinLocked as locked:
            raise HTTPException(429, str(locked)) from None
        store.save_pins(user["uid"], updated)
        if not ok:
            store.log(user["uid"], "pin_failed", {"profile_id": profile_id})
            raise HTTPException(403, "Incorrect PIN")
        return updated

    @api.post("/api/pins/verify")
    def verify_pin(body: PinBody, user=Depends(current_user)):
        if not profile_exists(user, body.profile_id):
            raise HTTPException(404, "Profile not found")
        verify_or_raise(user, store.get_pins(user["uid"]), body.profile_id, body.pin)
        return {"ok": True}

    @api.post("/api/pins/set")
    def set_pin(body: PinBody, user=Depends(current_user)):
        if not profile_exists(user, body.profile_id):
            raise HTTPException(404, "Profile not found")
        pins = store.get_pins(user["uid"])
        profiles = dict(pins.get("profiles") or {})
        # Once a guardian PIN exists, every PIN change needs it.
        if guardian_id(user) in profiles:
            pins = verify_or_raise(user, pins, guardian_id(user), body.current_guardian_pin)
        try:
            profiles[body.profile_id] = hash_pin(body.pin)
        except ValueError as error:
            raise HTTPException(400, str(error)) from None
        store.save_pins(user["uid"], {**pins, "profiles": profiles})
        store.log(user["uid"], "pin_set", {"profile_id": body.profile_id})
        return {"ok": True}

    @api.post("/api/pins/clear")
    def clear_pin(body: PinBody, user=Depends(current_user)):
        pins = store.get_pins(user["uid"])
        profiles = dict(pins.get("profiles") or {})
        if guardian_id(user) in profiles:
            pins = verify_or_raise(user, pins, guardian_id(user), body.current_guardian_pin)
        profiles.pop(body.profile_id, None)
        store.save_pins(user["uid"], {**pins, "profiles": profiles})
        store.log(user["uid"], "pin_cleared", {"profile_id": body.profile_id})
        return {"ok": True}

    @api.post("/api/pins/reset")
    def reset_pins(user=Depends(current_user)):
        """Forgot PIN: the account owner proves who they are by signing in again.

        A child on the device does not know the account password, so a fresh
        sign-in is what stands in for the PIN here. All household PINs and the
        failure counter are cleared; the next guardian unlock sets a new PIN.
        """
        auth_time = user.get("auth_time")
        if not isinstance(auth_time, (int, float)) or clock() - auth_time > RECENT_SIGN_IN_SECONDS:
            raise HTTPException(401, "Confirm your account password again to reset the PIN")
        store.save_pins(user["uid"], {"profiles": {}, "failures": 0, "locked_until": 0})
        store.log(user["uid"], "pin_reset", {})
        return {"ok": True}

    # ------------------------------------------------------------ administrator
    @api.post("/api/admin/users/{uid}/suspend")
    def suspend(uid: str, body: SuspendBody, user=Depends(admin_user)):
        if uid == user["uid"]:
            raise HTTPException(400, "You cannot suspend your own account")
        store.update_user(uid, {"suspended": body.suspended})
        store.set_disabled(uid, body.suspended)
        store.log(user["uid"], "suspend" if body.suspended else "reinstate",
                  {"target": uid, "reason": body.reason.strip()})
        return {"uid": uid, "suspended": body.suspended}

    @api.post("/api/admin/users/{uid}/admin")
    def grant_admin(uid: str, body: AdminBody, user=Depends(admin_user)):
        if uid == user["uid"] and not body.admin:
            raise HTTPException(400, "You cannot remove your own administrator role")
        store.set_admin_claim(uid, body.admin)
        store.update_user(uid, {"role": "admin" if body.admin else "guardian"})
        store.log(user["uid"], "grant_admin" if body.admin else "revoke_admin",
                  {"target": uid, "reason": body.reason.strip()})
        return {"uid": uid, "admin": body.admin}

    @api.post("/api/admin/videos/{job_id}/status")
    def set_status(job_id: str, body: StatusBody, user=Depends(admin_user)):
        if body.status not in {"Flagged", "Pending", "Approved"}:
            raise HTTPException(400, "Status must be Flagged, Pending or Approved")
        if store.get_video(job_id) is None:
            raise HTTPException(404, "Video not found")
        if body.status == "Approved":
            directory, job = get_job(job_id)
            if (job_status(directory, job)["status"] != "complete" or read_json(directory / "result.json")
                    .get("guardrail_verdict", {}).get("verification_passed") is not True):
                raise HTTPException(409, "Only verified output can be approved")
        if body.status == "Flagged" and not body.reason.strip():
            raise HTTPException(400, "Give a reason for withholding the video")
        fields = {"status": body.status, "flagged_by": user["uid"] if body.status == "Flagged" else None,
                  "admin_reason": body.reason.strip() or None, "admin_actor": user["uid"]}
        if body.status == "Approved":
            fields.update({"guardian_approved_at": datetime.fromtimestamp(clock(), timezone.utc).isoformat(),
                           "guardian_approved_by": user["uid"]})
        store.update_video(job_id, fields)
        store.log(user["uid"], {"Flagged": "flag", "Pending": "unflag", "Approved": "admin_approve"}[body.status],
                  {"video_id": job_id, "reason": body.reason.strip()})
        return {"status": body.status}

    @api.delete("/api/admin/videos/{job_id}")
    def admin_delete(job_id: str, reason: str = "", user=Depends(admin_user)):
        reason = reason.strip()[:300]
        try:
            directory, job = get_job(job_id)
        except HTTPException:
            if store.get_video(job_id) is None:
                raise
            store.delete_video(job_id)  # record without files (failed or legacy upload)
            store.log(user["uid"], "delete", {"video_id": job_id, "reason": reason})
            return {"deleted": True}
        return remove_job(job_id, directory, job, user["uid"], reason)

    @api.put("/api/admin/settings")
    def save_settings(body: SettingsBody, user=Depends(admin_user)):
        settings = body.model_dump()
        store.save_settings(settings)
        store.log(user["uid"], "settings", settings)
        return settings

    return api
