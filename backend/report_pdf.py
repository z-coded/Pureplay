"""Per-video PDF report (Module 9), built with ReportLab from the result record."""

from datetime import datetime, timezone

REASON_LABELS = {"nudity": "Nudity", "kissing": "Kissing", "swearing": "Swearing",
                 "toxic_speech": "Toxic speech"}


def _clock(seconds):
    seconds = max(0, float(seconds))
    minutes, secs = divmod(seconds, 60)
    hours, minutes = divmod(int(minutes), 60)
    return f"{hours:d}:{minutes:02d}:{secs:04.1f}" if hours else f"{minutes:d}:{secs:04.1f}"


def report_rows(result):
    """Rows for the interval table, shared with the timeline in the browser."""
    verdict = result["guardrail_verdict"]
    rows = []
    for item in verdict.get("timeline", []):
        rows.append([
            f"{_clock(item['start'])} - {_clock(item['end'])}",
            _clock(item["output_at"]) if item.get("output_at") is not None else "-",
            item["action"],
            (item.get("severity") or "-").capitalize(),
            item.get("reasoning") or ", ".join(REASON_LABELS.get(r, r) for r in item["reasons"]),
        ])
    return rows


def build_report(result, job, destination):
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.lib.units import mm
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

    styles = getSampleStyleSheet()
    verdict = result["guardrail_verdict"]
    policy = result.get("policy", {})
    story = []

    def heading(text):
        story.append(Spacer(1, 4 * mm))
        story.append(Paragraph(text, styles["Heading2"]))

    def table(rows, widths, header=True):
        element = Table(rows, colWidths=[w * mm for w in widths], repeatRows=1 if header else 0)
        style = [("GRID", (0, 0), (-1, -1), 0.4, colors.grey),
                 ("FONTSIZE", (0, 0), (-1, -1), 8.5),
                 ("VALIGN", (0, 0), (-1, -1), "TOP")]
        if header:
            style += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
                      ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
        element.setStyle(TableStyle(style))
        story.append(element)

    created = datetime.fromtimestamp(job["created_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    story.append(Paragraph("PurePlay video filtering report", styles["Title"]))
    table([
        ["Video", job.get("filename", "video")],
        ["Uploaded", created],
        ["Profile", job.get("profile_name") or policy.get("profile_id", "-")],
        ["Profile policy", f"{policy.get('profile_type', '-')} profile, {policy.get('policy_version', '-')}"],
        ["Filtering mode", "Blur and bleep" if verdict.get("mode") == "blur" else "Remove scenes (cut)"],
        ["Status", "Verified - guardian review required" if verdict.get("verification_passed")
         else "Not verified - do not share"],
    ], [45, 125], header=False)

    heading("Summary")
    counts = {}
    for item in verdict.get("timeline", []):
        for reason in item["reasons"]:
            counts[reason] = counts.get(reason, 0) + 1
    table([
        ["Input duration", _clock(verdict["original_duration"])],
        ["Output duration", _clock(verdict["output_duration"])],
        ["Removed", f"{verdict.get('removed_seconds', 0):.1f} s"],
        ["Blurred", f"{verdict.get('obscured_seconds', 0):.1f} s"],
        ["Bleeped", f"{verdict.get('bleeped_seconds', 0):.1f} s"],
        ["Findings by reason", ", ".join(f"{REASON_LABELS.get(k, k)}: {v}" for k, v in sorted(counts.items()))
         or "None"],
        ["Findings by severity", ", ".join(f"{k}: {v}" for k, v in sorted(
            (verdict.get("summary") or {}).get("by_severity", {}).items())) or "None"],
    ], [45, 125], header=False)

    heading("Filtered intervals")
    rows = report_rows(result)
    if rows:
        cell = styles["BodyText"].clone("cell", fontSize=8, leading=10)
        rows = [row[:4] + [Paragraph(row[4], cell)] for row in rows]
        table([["Source time", "Output at", "Action", "Severity", "Reasoning"], *rows],
              [32, 20, 22, 18, 78])
    else:
        story.append(Paragraph("No interval reached the profile's thresholds.", styles["BodyText"]))

    heading("Subtitles")
    subs = result.get("subtitles") or {}
    story.append(Paragraph(
        f"Source: {subs.get('source', 'none')}. Masked words: {subs.get('masked_words', 0)}. "
        f"Dropped cues: {subs.get('dropped_cues', 0)}. Cues in output: {subs.get('cue_count', 0)}."
        + (f" {subs['note']}." if subs.get("note") else ""), styles["BodyText"]))

    heading("Verification")
    check = result.get("verification", {})
    story.append(Paragraph(
        f"Render checks (duration, audio stream, full decode) passed. Second scan of the output: "
        f"{'no findings' if check.get('passed') else str(check.get('residual_event_count', 0)) + ' findings'}"
        f" over {check.get('sampled_frames', 0)} sampled frames.", styles["BodyText"]))

    heading("Models and thresholds")
    models = result.get("models", {})
    table([["Component", "Model / setting"],
           ["Visual filtering", "on" if policy.get("visual", True) else "off for this profile"],
           ["Audio filtering", "on" if policy.get("audio", True) else "off for this profile"],
           ["Nudity", f"{models.get('nudity', '-')}; threshold {policy.get('nudity_threshold', '-')}"],
           ["Kissing", f"{models.get('kissing', '-')}; "
                       + (f"threshold {policy.get('kissing_threshold')}" if policy.get("kissing") else "off for this profile")],
           ["Speech", models.get("speech", "-")],
           ["Profanity", f"{models.get('profanity', '-')}; "
                         f"toxicity threshold {policy.get('toxicity_threshold', '-')}"]], [45, 125])

    heading("Known limits")
    for warning in verdict.get("warnings", []):
        story.append(Paragraph("- " + warning, styles["BodyText"]))

    SimpleDocTemplate(str(destination), pagesize=A4, title="PurePlay filtering report",
                      leftMargin=20 * mm, rightMargin=20 * mm).build(story)
    return destination
