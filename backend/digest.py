"""Weekly guardian digest (Module 9): stored in Firestore and emailed if SMTP is set."""

import time
from collections import Counter
from datetime import datetime, timezone
from email.message import EmailMessage

WEEK = 7 * 24 * 60 * 60


def build_digest(uid, videos, activity, now=None):
    now = now or time.time()
    reasons, severities, profiles = Counter(), Counter(), Counter()
    for video in videos:
        profiles.update([video.get("profile_name") or "unknown profile"])
        for item in ((video.get("ai_analysis") or {}).get("timeline") or []):
            reasons.update(item.get("reasons", []))
            severities.update([item.get("severity", "moderate")])
    statuses = Counter(v.get("status", "Unknown") for v in videos)
    return {
        "uid": uid,
        "week_ending": datetime.fromtimestamp(now, timezone.utc).date().isoformat(),
        "uploads": len(videos),
        "statuses": dict(statuses),
        "findings": dict(reasons),
        "severities": dict(severities),
        "profiles": dict(profiles),
        "videos": [{"id": v.get("id"), "title": v.get("title") or v.get("file_name"), "status": v.get("status"),
                    "findings": len(((v.get("ai_analysis") or {}).get("timeline") or []))} for v in videos],
        "pin_failures": sum(1 for a in activity if a.get("action") == "pin_failed"),
        "approvals": sum(1 for a in activity if a.get("action") == "approve"),
        "created_at": now,
    }


def digest_text(digest):
    findings = ", ".join(f"{k}: {v}" for k, v in sorted(digest["findings"].items())) or "none"
    statuses = ", ".join(f"{k}: {v}" for k, v in sorted(digest["statuses"].items())) or "none"
    severity = ", ".join(f"{k}: {v}" for k, v in sorted(digest.get("severities", {}).items())) or "none"
    return (f"Your PurePlay week ending {digest['week_ending']}\n\n"
            f"Videos uploaded: {digest['uploads']}\n"
            f"Video status: {statuses}\n"
            f"Filtered findings: {findings}\n"
            f"By severity: {severity}\n"
            f"Videos you approved: {digest['approvals']}\n"
            f"Wrong PIN attempts: {digest['pin_failures']}\n\n"
            "Open PurePlay to review pending videos. Automated filtering can miss content; "
            "please review videos before sharing them with a child.\n")


def smtp_sender(environ):
    """Return send(to, subject, body) when SMTP settings exist, else None."""
    host = environ.get("SMTP_HOST", "").strip()
    if not host:
        return None
    import smtplib

    def send(to, subject, body, attachments=()):
        message = EmailMessage()
        message["From"] = environ["SMTP_FROM"]
        message["To"] = to
        message["Subject"] = subject
        message.set_content(body)
        for name, data in attachments:
            message.add_attachment(data, maintype="application", subtype="pdf", filename=name)
        with smtplib.SMTP(host, int(environ.get("SMTP_PORT", "587")), timeout=30) as server:
            server.starttls()
            if environ.get("SMTP_USER"):
                server.login(environ["SMTP_USER"], environ["SMTP_PASSWORD"])
            server.send_message(message)

    return send


MAX_ATTACHED_REPORTS = 10


def run_weekly(store, send=None, now=None, report_for=None):
    """Create one digest per guardian who had activity in the last week.

    `report_for(video_id)` returns the bytes of that video's PDF report (or
    None); up to ten reports are attached to the email (report FR-8.3).
    """
    now = now or time.time()
    since = now - WEEK
    week = datetime.fromtimestamp(now, timezone.utc).strftime("%G-W%V")
    sent = 0
    for user in store.list_users():
        uid = user.get("uid")
        if not uid or user.get("suspended") or user.get("digest_opt_out"):
            continue
        videos = store.list_videos(uid, since=since)
        activity = store.list_activity(uid, since=since)
        if not videos and not activity:
            continue
        digest = build_digest(uid, videos, activity, now)
        store.save_digest(uid, week, digest)
        if send and user.get("email"):
            attachments = []
            for video in videos[:MAX_ATTACHED_REPORTS]:
                data = report_for(video.get("id")) if report_for and video.get("id") else None
                if data:
                    attachments.append((f"pureplay-report-{video['id'][:8]}.pdf", data))
            send(user["email"], "Your weekly PurePlay summary", digest_text(digest), attachments)
            sent += 1
    return sent
