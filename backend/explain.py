"""Severity, confidence and plain-language reasons for each finding.

Used by the timeline, the PDF report and the dashboards (report FR-5.4,
FR-7.3, FR-8.1, FR-8.2). Severity is one of mild, moderate or severe.
"""

SEVERITIES = ("mild", "moderate", "severe")
VISUAL = {"nudity", "kissing"}

# Word-list tiers. Anything listed in speech_policy.TERMS but not here is moderate.
SEVERE_WORDS = {"fuck", "fucks", "fucked", "fucking", "fucker", "fuckers", "motherfucker",
                "motherfuckers", "motherfucking", "cunt", "cunts"}
MILD_WORDS = {"damn", "goddamn", "piss", "pissed"}

LABELS = {
    "nudity": "Explicit visual content (nudity)",
    "kissing": "Kissing scene",
    "swearing": "Profanity",
    "toxic_speech": "Toxic speech",
}


def modality(reason):
    return "visual" if reason in VISUAL else "audio"


def max_severity(*values):
    ranked = [SEVERITIES.index(v) for v in values if v in SEVERITIES]
    return SEVERITIES[max(ranked)] if ranked else "mild"


def word_severity(word):
    word = word.lower()
    if word in SEVERE_WORDS:
        return "severe"
    if word in MILD_WORDS:
        return "mild"
    return "moderate"


def score_severity(reason, score, labels=()):
    """Severity from a model score. Kissing is always mild."""
    score = float(score or 0)
    if reason == "kissing":
        return "mild"
    if reason == "toxic_speech":
        if "severe_toxicity" in labels or "threat" in labels or score >= 0.9:
            return "severe"
        return "moderate" if score >= 0.75 else "mild"
    if reason == "nudity":
        if score >= 0.75:
            return "severe"
        return "moderate" if score >= 0.5 else "mild"
    return "moderate"


def confidence_word(score):
    if score is None:
        return None
    score = float(score)
    return "high" if score >= 0.8 else "medium" if score >= 0.5 else "low"


def describe(item):
    """Plain-language explanation of one timeline item."""
    reasons = item.get("reasons") or []
    severity = item.get("severity", "mild")
    parts = []
    for reason in reasons:
        place = "in the picture" if reason in VISUAL else "in the audio"
        label = LABELS.get(reason, reason.replace("_", " ").capitalize())
        if reason == "swearing":
            parts.append(f"{severity.capitalize()} profanity identified {place} (word list match)")
        else:
            confidence = confidence_word(item.get("score"))
            text = f"{label} detected {place}"
            if confidence:
                text += f", {confidence} confidence ({float(item['score']):.2f})"
            if reason == "toxic_speech" and item.get("labels"):
                text += f": {', '.join(sorted(item['labels'])).replace('_', ' ')}"
            parts.append(text)
    return "; ".join(parts) + "."
