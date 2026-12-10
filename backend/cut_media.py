"""Timestamp planning and real A/V cuts. No ML dependencies or synthetic output."""
import json
import math
import re
import subprocess
import tempfile
from pathlib import Path


def run(command, timeout=600):
    result = subprocess.run(command, capture_output=True, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{command[0]} failed: {result.stderr.decode(errors='replace')[-1600:]}")
    return result.stdout


IMAGE_SUBTITLE_CODECS = {"hdmv_pgs_subtitle", "dvd_subtitle", "dvb_subtitle", "xsub"}
CHUNK_SECONDS = 120.0
CHUNK_OVERLAP = 2.0
VISUAL_REASONS = {"nudity", "kissing"}
SPEECH_REASONS = {"swearing", "toxic_speech"}


def _tag_seconds(stream):
    tags = {key.upper(): value for key, value in (stream.get("tags") or {}).items()}
    match = re.fullmatch(r"(\d+):(\d{2}):(\d{2}(?:\.\d+)?)", str(tags.get("DURATION", "")).strip())
    if not match:
        return 0
    hours, minutes, seconds = match.groups()
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def probe(path):
    data = json.loads(run(["ffprobe", "-v", "error", "-show_streams",
                           "-show_format", "-of", "json", str(path)], timeout=30))
    videos = [s for s in data["streams"] if s["codec_type"] == "video"]
    audios = [s for s in data["streams"] if s["codec_type"] == "audio"]
    if not videos:
        raise ValueError("No video stream found")
    # Matroska/WebM leave the stream duration empty and keep it in a DURATION tag; the
    # container duration can be longer when the audio outlasts the picture.
    duration = float(videos[0].get("duration") or _tag_seconds(videos[0])
                     or data["format"].get("duration", 0))
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Video duration is invalid")
    audio = audios[0] if audios else {}
    subtitles = [{"index": position, "codec": s.get("codec_name"),
                  "language": (s.get("tags") or {}).get("language"),
                  "text": s.get("codec_name") not in IMAGE_SUBTITLE_CODECS}
                 for position, s in enumerate(x for x in data["streams"] if x["codec_type"] == "subtitle")]
    return {
        "subtitles": subtitles,
        "width": videos[0].get("width"),
        "height": videos[0].get("height"),
        "duration": duration,
        "has_audio": bool(audios),
        "video_codec": videos[0].get("codec_name"),
        "audio_codec": audio.get("codec_name"),
        "audio_channels": audio.get("channels"),
        "audio_sample_rate": audio.get("sample_rate"),
    }


_RANK = {"mild": 0, "moderate": 1, "severe": 2}


def _interval(event, start, end):
    """One padded finding; score, severity and labels travel with it."""
    score = event.get("score")
    return {"start": start, "end": end, "reasons": [event["reason"]],
            "score": None if score is None else float(score),
            "severity": event.get("severity", "moderate"),
            "labels": sorted(set(event.get("labels") or []))}


def _absorb(target, interval):
    target["end"] = max(target["end"], interval["end"])
    target["reasons"] = sorted(set(target["reasons"] + interval["reasons"]))
    scores = [s for s in (target.get("score"), interval.get("score")) if s is not None]
    target["score"] = max(scores) if scores else None
    if _RANK.get(interval["severity"], 1) > _RANK.get(target["severity"], 1):
        target["severity"] = interval["severity"]
    target["labels"] = sorted(set(target["labels"]) | set(interval["labels"]))


def plan_cuts(duration, events, padding=0.35, merge_gap=0.4, minimum_keep=0.25):
    """All timestamps refer to the source. Short safe gaps are removed too."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid duration")
    intervals = []
    for event in events:
        start, end = float(event["start"]), float(event["end"])
        if not all(map(math.isfinite, (start, end))) or end < start:
            raise ValueError("Invalid detection interval")
        start, end = max(0, start - padding), min(duration, end + padding)
        if end > start:
            intervals.append(_interval(event, start, end))
    merged = []
    for interval in sorted(intervals, key=lambda item: item["start"]):
        if merged and interval["start"] <= merged[-1]["end"] + max(merge_gap, minimum_keep):
            _absorb(merged[-1], interval)
        else:
            merged.append(interval)
    if merged:
        if merged[0]["start"] < minimum_keep:
            merged[0]["start"] = 0
        if duration - merged[-1]["end"] < minimum_keep:
            merged[-1]["end"] = duration
    keep, cursor = [], 0.0
    for interval in merged:
        if interval["start"] > cursor:
            keep.append({"start": cursor, "end": interval["start"]})
        cursor = interval["end"]
    if cursor < duration:
        keep.append({"start": cursor, "end": duration})
    output_cursor = 0.0
    for interval in keep:
        interval["output_start"] = output_cursor
        output_cursor += interval["end"] - interval["start"]
        interval["output_end"] = output_cursor
    return {"removed_intervals": merged, "kept_intervals": keep,
            "original_duration": duration, "output_duration": output_cursor,
            "removed_seconds": duration - output_cursor}


def make_chunks(duration, size=CHUNK_SECONDS, overlap=CHUNK_OVERLAP):
    """Analysis chunks. Each chunk owns [start, core_end) and reads `overlap`
    seconds past it, so an event on a boundary is seen whole by one chunk."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid duration")
    chunks, start = [], 0.0
    while start < duration - 1e-6:
        core_end = min(duration, start + size)
        chunks.append({"index": len(chunks), "start": start, "core_end": core_end,
                       "end": min(duration, core_end + overlap)})
        start = core_end
    return chunks


def merge_chunk_results(results):
    """Combine chunk analyses. Events are kept whole (duplicates in the overlap
    merge later in planning); transcript segments are kept only by the chunk
    whose core contains their start, so captions are not duplicated."""
    events, segments, sampled, languages = [], [], 0, []
    for chunk in sorted(results, key=lambda item: item["chunk"]["start"]):
        events += chunk["events"]
        sampled += chunk["sampled_frames"]
        if chunk.get("language"):
            languages.append(chunk["language"])
        for segment in chunk.get("segments", []):
            if chunk["chunk"]["start"] <= segment["start"] < chunk["chunk"]["core_end"]:
                segments.append(segment)
    language = max(set(languages), key=languages.count) if languages else None
    return {"events": events, "segments": segments, "sampled_frames": sampled, "language": language}


def _merge(duration, events, padding, merge_gap):
    intervals = []
    for event in events:
        start, end = float(event["start"]), float(event["end"])
        if not all(map(math.isfinite, (start, end))) or end < start:
            raise ValueError("Invalid detection interval")
        start, end = max(0, start - padding), min(duration, end + padding)
        if end > start:
            intervals.append(_interval(event, start, end))
    merged = []
    for interval in sorted(intervals, key=lambda item: item["start"]):
        if merged and interval["start"] <= merged[-1]["end"] + merge_gap:
            _absorb(merged[-1], interval)
        else:
            merged.append(interval)
    return merged


def plan_obscure(duration, events, padding=0.35, merge_gap=0.4):
    """Blur-and-bleep plan: the timeline is unchanged; visual findings are
    blurred and speech findings are muted under a tone."""
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("Invalid duration")
    visual = [e for e in events if e["reason"] in VISUAL_REASONS]
    speech = [e for e in events if e["reason"] not in VISUAL_REASONS]
    blur = _merge(duration, visual, padding, merge_gap)
    bleep = _merge(duration, speech, padding, merge_gap)
    return {"mode": "blur", "blur_intervals": blur, "bleep_intervals": bleep, "black_intervals": [],
            "removed_intervals": [], "kept_intervals": [
                {"start": 0.0, "end": duration, "output_start": 0.0, "output_end": duration}],
            "original_duration": duration, "output_duration": duration, "removed_seconds": 0.0,
            "obscured_seconds": sum(i["end"] - i["start"] for i in blur),
            "bleeped_seconds": sum(i["end"] - i["start"] for i in bleep)}


def map_time(t, kept_intervals):
    """Source time -> output time. A time inside a removed interval maps to the
    point where the cut was made."""
    output = 0.0
    for interval in kept_intervals:
        if t < interval["start"]:
            return interval["output_start"]
        if t <= interval["end"]:
            return interval["output_start"] + (t - interval["start"])
        output = interval["output_end"]
    return output


def render_jobs(plan, chunks):
    """Split rendering into independent parts (one per analysis chunk core) so
    workers can render them in parallel and the parts concatenate in order."""
    jobs = []
    for chunk in chunks:
        low, high = chunk["start"], chunk["core_end"]
        if plan.get("mode") == "blur":
            pieces = [(low, high)]
        else:
            pieces = [(max(low, k["start"]), min(high, k["end"])) for k in plan["kept_intervals"]
                      if k["end"] > low and k["start"] < high]
            pieces = [p for p in pieces if p[1] - p[0] >= 0.04]
        if not pieces:
            continue

        def inside(intervals):
            return [[max(low, i["start"]), min(high, i["end"])] for i in intervals
                    if i["end"] > low and i["start"] < high]

        jobs.append({"index": chunk["index"], "pieces": [list(p) for p in pieces],
                     "blur": inside(plan.get("blur_intervals", [])),
                     "black": inside(plan.get("black_intervals", [])),
                     "bleep": inside(plan.get("bleep_intervals", []))})
    return jobs


def _enable(intervals, offset):
    return "+".join(f"between(t,{max(0, a - offset):.3f},{max(0, b - offset):.3f})" for a, b in intervals)


def render_piece(source, destination, start, end, has_audio, blur=(), black=(), bleep=()):
    """Render source [start, end) to H.264/AAC, applying blur, black-out and
    bleep intervals given in source time."""
    filters = ["scale=-2:'min(720,ih)'", "scale=trunc(iw/2)*2:trunc(ih/2)*2", "setsar=1"]
    local = lambda items: [(a, b) for a, b in items if b > start and a < end]
    if local(blur):
        filters.append(f"boxblur=luma_radius='min(w,h)/12':luma_power=3:chroma_radius='min(cw,ch)/12':"
                       f"chroma_power=3:enable='{_enable(local(blur), start)}'")
    if local(black):
        filters.append(f"drawbox=x=0:y=0:w=iw:h=ih:color=black:t=fill:enable='{_enable(local(black), start)}'")
    command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-ss", f"{start:.3f}", "-i", str(source),
               "-t", f"{end - start:.3f}"]
    if has_audio and local(bleep):
        gate = _enable(local(bleep), start)
        graph = (f"[0:v:0]{','.join(filters)}[v];"
                 f"[0:a:0]aresample=48000:async=1:first_pts=0,volume=0:enable='{gate}'[speech];"
                 f"sine=frequency=1000:sample_rate=48000,volume=0.2,volume=0:enable='not({gate})'[tone];"
                 f"[speech][tone]amix=inputs=2:duration=first:normalize=0[a]")
        command += ["-filter_complex", graph, "-map", "[v]", "-map", "[a]"]
    else:
        command += ["-map", "0:v:0", "-map", "0:a:0?", "-vf", ",".join(filters)]
        if has_audio:
            command += ["-af", "aresample=48000:async=1:first_pts=0"]
    command += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "21", "-pix_fmt", "yuv420p",
                "-r", "30", "-threads", "2"]
    if has_audio:
        command += ["-c:a", "aac", "-ar", "48000", "-ac", "2"]
    run(command + [str(destination)], timeout=1500)


def render_part(source, part_job, has_audio, directory):
    """Render one part job (all pieces of one chunk) and return the piece files."""
    outputs = []
    for number, (start, end) in enumerate(part_job["pieces"]):
        destination = Path(directory) / f"part{part_job['index']:04d}_{number:03d}.mp4"
        render_piece(source, destination, start, end, has_audio,
                     blur=part_job["blur"], black=part_job["black"], bleep=part_job["bleep"])
        outputs.append(str(destination))
    return outputs


def concat_parts(parts, destination, expected_duration, has_audio, subtitles=None):
    """Join rendered parts, optionally mux a WebVTT track, then check the output."""
    if not parts:
        raise ValueError("No playable content remains after filtering")
    with tempfile.TemporaryDirectory() as temporary:
        manifest = Path(temporary) / "parts.txt"
        manifest.write_text("\n".join(f"file '{Path(p).as_posix()}'" for p in parts), encoding="utf-8")
        command = ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0",
                   "-i", str(manifest)]
        if subtitles:
            command += ["-i", str(subtitles), "-map", "0:v", "-map", "0:a?", "-map", "1:0",
                        "-c:v", "copy", "-c:a", "copy", "-c:s", "mov_text",
                        "-metadata:s:s:0", "language=eng", "-metadata:s:s:0", "title=PurePlay censored"]
        else:
            command += ["-c", "copy"]
        run(command + ["-movflags", "+faststart", str(destination)], timeout=1500)
    actual = probe(destination)
    tolerance = max(0.5, 0.05 * len(parts))
    if abs(actual["duration"] - expected_duration) > tolerance:
        Path(destination).unlink(missing_ok=True)
        raise RuntimeError("Rendered duration does not match the plan")
    if actual["has_audio"] != has_audio:
        Path(destination).unlink(missing_ok=True)
        raise RuntimeError("Audio stream was lost during rendering")
    run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i", str(destination), "-f", "null", "-"],
        timeout=1500)
    return actual


def render_cuts(source, destination, plan, progress_callback=None):
    """Re-encode each kept interval, then concatenate identical streams.

    Input-side accurate seeking and the same duration for A/V avoid keyframe-only
    cuts. Per-segment encoding bounds FFmpeg memory on a long cut list.
    """
    if not plan["kept_intervals"] or plan["output_duration"] < 0.5:
        raise ValueError("No playable content remains after filtering")
    metadata = probe(source)
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        segment_count = len(plan["kept_intervals"])
        for index, interval in enumerate(plan["kept_intervals"]):
            if progress_callback:
                progress_callback(
                    75 * index / segment_count,
                    f"Rendering kept segment {index + 1}/{segment_count}",
                )
            command = ["ffmpeg", "-nostdin", "-v", "error", "-y",
                       "-ss", str(interval["start"]), "-i", str(source),
                       "-t", str(interval["end"] - interval["start"]),
                       "-map", "0:v:0", "-map", "0:a:0?",
                       "-vf", "scale=trunc(iw/2)*2:trunc(ih/2)*2,setsar=1",
                       "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                       "-pix_fmt", "yuv420p", "-threads", "2"]
            if metadata["has_audio"]:
                command += ["-af", "aresample=async=1:first_pts=0",
                            "-c:a", "aac", "-ar", "48000", "-ac", "2"]
            run(command + [str(root / f"part{index:04d}.mp4")])
            if progress_callback:
                progress_callback(
                    75 * (index + 1) / segment_count,
                    f"Rendered kept segment {index + 1}/{segment_count}; "
                    f"audio={'AAC' if metadata['has_audio'] else 'absent'}",
                )
        manifest = root / "parts.txt"
        manifest.write_text("\n".join(
            f"file 'part{i:04d}.mp4'" for i in range(len(plan["kept_intervals"]))),
            encoding="utf-8")
        if progress_callback:
            progress_callback(82, "Concatenating rendered A/V segments")
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "concat",
             "-safe", "1", "-i", str(manifest), "-c", "copy", "-movflags",
             "+faststart", str(destination)])
        if progress_callback:
            progress_callback(90, "Checking output streams and duration")
    actual = probe(destination)
    tolerance = max(0.25, 0.08 * len(plan["kept_intervals"]))
    if abs(actual["duration"] - plan["output_duration"]) > tolerance:
        Path(destination).unlink(missing_ok=True)
        raise RuntimeError("Rendered duration does not match the cut plan")
    if actual["has_audio"] != metadata["has_audio"]:
        Path(destination).unlink(missing_ok=True)
        raise RuntimeError("Audio stream was lost during rendering")
    if progress_callback:
        progress_callback(95, f"Output audio codec: {actual.get('audio_codec') or 'none'}")
    # Decode the whole output to detect corrupt render results.
    run(["ffmpeg", "-nostdin", "-v", "error", "-xerror", "-i",
         str(destination), "-f", "null", "-"])
    if progress_callback:
        progress_callback(100, "Output audio/video decode integrity check passed")
    return actual
