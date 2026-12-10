"""English profanity word list plus optional Detoxify scoring.

The word list is whole-token matching; Detoxify scores whole transcript
segments for contextual toxicity (insults, threats, identity attacks).
"""
import re

try:
    from .explain import score_severity, word_severity
except ImportError:
    from explain import score_severity, word_severity

# Deliberately configurable policy vocabulary, not a claimed toxicity model.
TERMS = {
    "fuck", "fucks", "fucked", "fucking", "fucker", "fuckers",
    "motherfucker", "motherfuckers", "motherfucking",
    "shit", "shits", "shitty", "bullshit", "bitch", "bitches",
    "bastard", "bastards", "asshole", "assholes", "arsehole",
    "cunt", "cunts", "dick", "dicks", "cock", "cocks",
    "pussy", "piss", "pissed", "damn", "goddamn", "whore", "slut",
}
TOXICITY_LABELS = ("toxicity", "severe_toxicity", "obscene", "threat", "insult", "identity_attack")


LEET = str.maketrans({"0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s"})
TOKEN = re.compile(r"[A-Za-z0-9@$*]+")


def _squeeze(word):
    """Collapse repeated letters: 'fuuuck' -> 'fuck', 'bullshit' -> 'bulshit'."""
    return re.sub(r"(.)\1+", r"\1", word)


SQUEEZED = {_squeeze(term): term for term in TERMS}


def listed_word(token):
    """Return the listed word a token stands for, or None.

    Handles case, leetspeak (sh1t), stretched letters (fuuuck) and masked
    spellings that keep the first and last letter (f**k, sh*t).
    """
    word = token.lower().translate(LEET)
    if not word or not word[0].isalpha():
        return None
    if word in TERMS:
        return word
    if "*" in word:
        pattern = re.compile("^" + re.escape(word).replace(r"\*", "[a-z]") + "$")
        matches = [t for t in TERMS if pattern.match(t)]
        return min(matches, key=len) if matches and word[-1] != "*" else None
    if not word.isalpha():
        return None
    return SQUEEZED.get(_squeeze(word))


def contains_profanity(text):
    return any(listed_word(token) for token in TOKEN.findall(text))


def mask_text(text):
    """Keep the first letter of each listed word and star out the rest."""
    count = 0

    def replace(match):
        nonlocal count
        word = match.group(0)
        if listed_word(word):
            count += 1
            return word[0] + "*" * (len(word) - 1)
        return word

    return TOKEN.sub(replace, text), count


def _first_listed(text):
    for token in TOKEN.findall(text):
        word = listed_word(token)
        if word:
            return word
    return None


def speech_events(transcript):
    events = []
    for segment in transcript.get("segments", []):
        words = segment.get("words") or []
        flagged = [(word, _first_listed(word.get("word", ""))) for word in words]
        flagged = [(word, listed) for word, listed in flagged if listed]
        if flagged:
            for word, listed in flagged:
                events.append({"start": word["start"], "end": word["end"], "reason": "swearing",
                               "severity": word_severity(listed), "labels": [listed]})
        else:
            listed = _first_listed(segment.get("text", ""))
            if listed:
                events.append({"start": segment["start"], "end": segment["end"], "reason": "swearing",
                               "severity": word_severity(listed), "labels": [listed]})
    return events


def toxicity_events(segments, scorer, threshold):
    """Flag whole segments whose highest Detoxify label reaches the threshold.

    `scorer(texts)` returns {label: [score per text]} like Detoxify.predict.
    """
    texts = [s.get("text", "").strip() for s in segments]
    indexed = [(i, t) for i, t in enumerate(texts) if t]
    if not indexed:
        return []
    scores = scorer([t for _, t in indexed])
    events = []
    for position, (index, _) in enumerate(indexed):
        label_scores = {label: float(scores[label][position]) for label in TOXICITY_LABELS if label in scores}
        top = max(label_scores.values())
        if top >= threshold:
            segment = segments[index]
            labels = sorted(label for label, value in label_scores.items() if value >= threshold)
            events.append({"start": segment["start"], "end": segment["end"],
                           "reason": "toxic_speech", "score": round(top, 3), "labels": labels,
                           "severity": score_severity("toxic_speech", top, labels)})
    return events
