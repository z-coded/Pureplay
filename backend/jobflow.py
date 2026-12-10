"""End-to-end job flow shared by the Modal orchestrator and local mode.

`analyse(source, chunk)` and `render(source, part_job, plan_meta)` are injected:
Modal fans them out over up to four containers, local mode runs them in turn.
"""

import time
from pathlib import Path

if __package__:
    from .cut_media import (concat_parts, make_chunks, map_time, merge_chunk_results,
                            plan_cuts, plan_obscure, probe, render_jobs)
    from .explain import confidence_word, describe, modality
    from .report_pdf import build_report
    from .subtitles import build_subtitles
else:
    from cut_media import (concat_parts, make_chunks, map_time, merge_chunk_results,
                           plan_cuts, plan_obscure, probe, render_jobs)
    from explain import confidence_word, describe, modality
    from report_pdf import build_report
    from subtitles import build_subtitles

MAX_DURATION_SECONDS = 60 * 60
PIPELINE_VERSION = "pureplay-v3"
MODELS = {"nudity": "NudeNet 3.4.2 (320n)", "kissing": "VideoMAE Kinetics-400 (CC-BY-NC-4.0)",
          "speech": "OpenAI Whisper base", "profanity": "English word list v1 + Detoxify original"}


def build_plan(duration, events, mode):
    return plan_obscure(duration, events) if mode == "blur" else {**plan_cuts(duration, events), "mode": "cut"}


def timeline(plan):
    """One entry per filtered interval, with its position in the output."""
    items = []
    if plan["mode"] == "blur":
        for action, key in (("Blurred", "blur_intervals"), ("Blacked out", "black_intervals"),
                            ("Bleeped", "bleep_intervals")):
            for i in plan.get(key, []):
                items.append(_explained(i, action, i["start"]))
    else:
        for i in plan["removed_intervals"]:
            items.append(_explained(i, "Removed", map_time(i["start"], plan["kept_intervals"])))
    return sorted(items, key=lambda item: item["start"])


def summarise(flags):
    """Counts by category, by severity and by type, for dashboards and the digest."""
    by_reason, by_severity, by_type = {}, {}, {}
    for item in flags:
        for reason in item["reasons"]:
            by_reason[reason] = by_reason.get(reason, 0) + 1
        by_severity[item["severity"]] = by_severity.get(item["severity"], 0) + 1
        by_type[item["type"]] = by_type.get(item["type"], 0) + 1
    return {"by_reason": by_reason, "by_severity": by_severity, "by_type": by_type}


def _explained(interval, action, output_at):
    item = {"start": interval["start"], "end": interval["end"], "output_at": output_at,
            "action": action, "reasons": interval["reasons"], "score": interval.get("score"),
            "severity": interval.get("severity", "moderate"), "labels": interval.get("labels", []),
            "type": "visual" if set(interval["reasons"]) & {"nudity", "kissing"} else "audio"}
    if len({modality(r) for r in interval["reasons"]}) > 1:
        item["type"] = "visual+audio"
    item["confidence"] = confidence_word(item["score"])
    item["reasoning"] = describe(item)
    return item


def run_job(source, workdir, job, policy, analyse, render, progress=lambda *a: None):
    """Process `source` into workdir/output.mp4, output.vtt and report.pdf."""
    workdir = Path(workdir)
    progress("probe", 2, "Reading media metadata")
    metadata = probe(source)
    if metadata["duration"] > MAX_DURATION_SECONDS + 1:
        raise ValueError("Videos longer than 60 minutes are not supported")
    chunks = make_chunks(metadata["duration"])
    progress("analysis", 5, f"Analysing {len(chunks)} chunk(s)")
    analysis = merge_chunk_results(analyse(source, chunks, policy, "source"))
    mode = policy["mode"]
    plan = build_plan(metadata["duration"], analysis["events"], mode)
    progress("render", 55, "Rendering filtered video")

    def render_all(current_plan):
        parts = render(source, render_jobs(current_plan, chunks), metadata["has_audio"])
        subtitle_file = workdir / "output.vtt"
        subs = build_subtitles(source, metadata, analysis["segments"], current_plan, subtitle_file,
                               mask=policy.get("audio", True))
        output = workdir / "output.mp4"
        concat_parts(parts, output, current_plan["output_duration"], metadata["has_audio"],
                     subtitles=subtitle_file if subs["available"] else None)
        return output, subs

    output, subs = render_all(plan)
    progress("verification", 75, "Scanning the filtered video again")
    output_chunks = make_chunks(plan["output_duration"])
    check = merge_chunk_results(analyse(output, output_chunks, policy, "verification"))
    residual = check["events"]
    if residual and mode == "blur":
        # Blur was not enough for these moments: black them out and check again.
        plan["black_intervals"] = [{"start": max(0, e["start"] - 0.5),
                                    "end": min(plan["output_duration"], e["end"] + 0.5),
                                    "reasons": [e["reason"]], "score": e.get("score"),
                                    "severity": e.get("severity", "moderate"), "labels": e.get("labels", [])}
                                   for e in residual if e["reason"] in {"nudity", "kissing"}]
        extra_bleep = [{"start": e["start"], "end": e["end"], "reasons": [e["reason"]], "score": e.get("score"),
                        "severity": e.get("severity", "moderate"), "labels": e.get("labels", [])}
                       for e in residual if e["reason"] not in {"nudity", "kissing"}]
        plan["bleep_intervals"] = plan["bleep_intervals"] + extra_bleep
        progress("render", 82, "Blacking out moments that were still detected")
        output, subs = render_all(plan)
        check = merge_chunk_results(analyse(output, output_chunks, policy, "verification"))
        residual = check["events"]
    verified = not residual
    if not verified:
        output.unlink(missing_ok=True)
        raise ValueError("The filtered video still contains detected policy violations. "
                         "No playback was published.")
    warnings = [
        "Guardian review required: detection can miss brief scenes, obscured nudity or speech.",
        "Thresholds are starting points and have not been calibrated on your videos.",
        "Profanity coverage is English only; euphemisms and transcription errors may be missed.",
        "Text burned into the picture is not censored.",
    ]
    if analysis["language"] not in (None, "en"):
        warnings.append("Non-English speech detected; the profanity policy does not cover this language.")
    if subs.get("note"):
        warnings.append(subs["note"] + ".")
    flags = timeline(plan)
    verdict = {
        "guardrail_engine": "PurePlay interval policy v3", "decision": "FILTERED_REVIEW_REQUIRED",
        "safety_status": "REVIEW_REQUIRED", "review_required": True, "verification_passed": True,
        "policy_reason": "Filtered output passed a second automated scan. "
                         "A guardian must review it before sharing it with a child.",
        "mode": mode, "timeline": flags, "flags": flags,
        "removed_intervals": plan["removed_intervals"], "removed_seconds": round(plan["removed_seconds"], 2),
        "obscured_seconds": round(plan.get("obscured_seconds", 0), 2),
        "bleeped_seconds": round(plan.get("bleeped_seconds", 0), 2),
        "original_duration": metadata["duration"], "output_duration": plan["output_duration"],
        "audio_present": metadata["has_audio"], "warnings": warnings,
        "summary": summarise(flags),
    }
    result = {
        "success": True, "pipeline_version": PIPELINE_VERSION, "flag_count": len(flags),
        "guardrail_verdict": verdict, "edit_plan": plan, "policy": policy,
        "subtitles": subs, "language": analysis["language"], "models": MODELS,
        "verification": {"passed": True, "residual_event_count": 0,
                         "sampled_frames": check["sampled_frames"],
                         "source_sampled_frames": analysis["sampled_frames"]},
        "completed_at": time.time(),
    }
    progress("report", 95, "Writing the PDF report")
    build_report(result, job, workdir / "report.pdf")
    result["report_available"] = True
    progress("complete", 100, "Done")
    return result
