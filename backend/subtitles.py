"""Subtitle censoring: text tracks from the source, or captions from Whisper.

Image-based tracks (PGS, DVD, DVB) cannot be read as text; they are dropped
and the report says so. Text burned into the picture is not handled.
"""

import re
import tempfile
from pathlib import Path

if __package__:
    from .cut_media import map_time, run
    from .speech_policy import mask_text
else:
    from cut_media import map_time, run
    from speech_policy import mask_text

TIME = r"(?:(\d+):)?(\d{1,2}):(\d{2})[.,](\d{3})"
CUE_TIMING = re.compile(TIME + r"\s*-->\s*" + TIME)
CENSORED_SPEECH = "[censored speech]"
MIN_CUE_SECONDS = 0.2


def _seconds(h, m, s, ms):
    return int(h or 0) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def parse_vtt(text):
    cues = []
    for block in re.split(r"\r?\n\s*\r?\n", text.replace("﻿", "")):
        lines = [line for line in block.strip().splitlines()]
        for index, line in enumerate(lines):
            match = CUE_TIMING.search(line)
            if match:
                groups = match.groups()
                body = "\n".join(lines[index + 1:]).strip()
                body = re.sub(r"<[^>]+>", "", body)  # drop styling tags
                if body:
                    cues.append({"start": _seconds(*groups[:4]), "end": _seconds(*groups[4:]), "text": body})
                break
    return cues


def _stamp(seconds):
    milliseconds = max(0, round(seconds * 1000))
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    secs, ms = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}.{ms:03d}"


def write_vtt(cues):
    blocks = ["WEBVTT", ""]
    for number, cue in enumerate(cues, start=1):
        blocks += [str(number), f"{_stamp(cue['start'])} --> {_stamp(cue['end'])}", cue["text"], ""]
    return "\n".join(blocks)


def cues_from_transcript(segments):
    return [{"start": float(s["start"]), "end": float(s["end"]), "text": s["text"].strip()}
            for s in segments if s.get("text", "").strip() and float(s["end"]) > float(s["start"])]


def extract_text_track(source, subtitle_streams):
    """Return (cues, note). Uses the first text track; notes dropped image tracks."""
    text_tracks = [s for s in subtitle_streams if s["text"]]
    image_tracks = [s for s in subtitle_streams if not s["text"]]
    note = (f"{len(image_tracks)} image-based subtitle track(s) could not be read and were removed"
            if image_tracks else None)
    if not text_tracks:
        return None, note
    with tempfile.TemporaryDirectory() as temporary:
        output = Path(temporary) / "track.vtt"
        run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", str(source),
             "-map", f"0:s:{text_tracks[0]['index']}", "-f", "webvtt", str(output)], timeout=300)
        return parse_vtt(output.read_text(encoding="utf-8", errors="replace")), note


def _overlaps(cue, intervals):
    return any(cue["start"] < i["end"] and cue["end"] > i["start"] for i in intervals)


def censor_cues(cues, plan, mask=True):
    """Mask listed words, hide toxic speech, and move cues to the output timeline.

    Cut mode drops cues fully inside a removed interval and re-times the rest;
    blur mode keeps the timeline unchanged.
    """
    toxic = [i for i in plan.get("bleep_intervals", []) + plan.get("removed_intervals", [])
             if "toxic_speech" in i.get("reasons", [])]
    result, masked_words, dropped = [], 0, 0
    for cue in cues:
        text, count = mask_text(cue["text"]) if mask else (cue["text"], 0)
        masked_words += count
        if _overlaps(cue, toxic):
            text = CENSORED_SPEECH
        start, end = cue["start"], cue["end"]
        if plan.get("mode") != "blur":
            if any(i["start"] <= start and end <= i["end"] for i in plan["removed_intervals"]):
                dropped += 1
                continue
            start, end = map_time(start, plan["kept_intervals"]), map_time(end, plan["kept_intervals"])
        if end - start < MIN_CUE_SECONDS:
            dropped += 1
            continue
        result.append({"start": start, "end": end, "text": text})
    return result, {"masked_words": masked_words, "dropped_cues": dropped, "cue_count": len(result)}


def build_subtitles(source, metadata, transcript_segments, plan, destination, mask=True):
    """Write the censored WebVTT file. Returns a summary for the result/report."""
    cues, note = extract_text_track(source, metadata.get("subtitles", []))
    origin = "embedded track"
    if cues is None:
        cues, origin = cues_from_transcript(transcript_segments), "generated from speech"
    censored, summary = censor_cues(cues, plan, mask)
    Path(destination).write_text(write_vtt(censored), encoding="utf-8")
    return {**summary, "source": origin, "note": note, "available": bool(censored)}
