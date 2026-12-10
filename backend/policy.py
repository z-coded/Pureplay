"""Server-side policy resolution and guardian PIN handling.

The browser only says which profile is active. Thresholds come from the
profile stored in Firestore and the administrator's platform limits, never
from values sent with the upload.
"""

import hashlib
import hmac
import math
import re
import secrets
import time

MODES = {"blur", "cut"}
PROFILE_TYPES = {"guardian", "teen", "child"}
# Lower threshold = stricter: a detection scoring at or above it is filtered.
NUDITY_RANGE = (0.25, 0.90)
TOXICITY_RANGE = (0.30, 0.95)
KISSING_THRESHOLD = 0.10
TYPE_DEFAULTS = {
    "child": {"nudity": 0.30, "profanity": 0.40, "kissing": True},
    "teen": {"nudity": 0.50, "profanity": 0.70, "kissing": True},
    "guardian": {"nudity": 0.80, "profanity": 0.90, "kissing": False},
}


def _clamp(value, low, high, default):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return min(high, max(low, number))


def resolve_policy(profile, settings, mode="blur"):
    """Combine a stored profile with the administrator's platform limits.

    The administrator thresholds are an upper bound: a profile can be stricter
    than the platform setting but never looser.
    """
    if mode not in MODES:
        raise ValueError("Mode must be 'blur' or 'cut'")
    profile_type = (profile or {}).get("type", "child")
    if profile_type not in PROFILE_TYPES:
        profile_type = "child"
    defaults = TYPE_DEFAULTS[profile_type]
    stored = (profile or {}).get("policy") or {}
    nudity = _clamp(stored.get("nudity"), *NUDITY_RANGE, defaults["nudity"])
    toxicity = _clamp(stored.get("profanity"), *TOXICITY_RANGE, defaults["profanity"])
    nudity = min(nudity, _clamp(settings.get("nsfwThreshold"), *NUDITY_RANGE, NUDITY_RANGE[1]))
    toxicity = min(toxicity, _clamp(settings.get("profanityThreshold"), *TOXICITY_RANGE, TOXICITY_RANGE[1]))
    kissing = stored.get("kissing")
    kissing = defaults["kissing"] if not isinstance(kissing, bool) else kissing
    visual, audio = stored.get("visual") is not False, stored.get("audio") is not False
    if profile_type == "child":
        # Child-Safe Mode (report FR-7.1, FR-1.3): both modalities always on, kissing
        # filtered, and thresholds never looser than the Child defaults.
        visual = audio = kissing = True
        nudity = min(nudity, defaults["nudity"])
        toxicity = min(toxicity, defaults["profanity"])
    return {
        "profile_id": (profile or {}).get("id"),
        "profile_type": profile_type,
        "mode": mode,
        "nudity_threshold": round(nudity, 3),
        "toxicity_threshold": round(toxicity, 3),
        "visual": visual,
        "audio": audio,
        "kissing": kissing and visual,
        "kissing_threshold": KISSING_THRESHOLD,
        "profanity_word_list": True,
        "policy_version": "policy-v3",
    }


# --------------------------------------------------------------------- PINs
PIN_PATTERN = re.compile(r"\d{4,6}")
MAX_FAILURES = 5
LOCKOUT_SECONDS = 5 * 60


def hash_pin(pin, salt=None):
    if not PIN_PATTERN.fullmatch(pin or ""):
        raise ValueError("PIN must be 4 to 6 digits")
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(pin.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return {"salt": salt.hex(), "hash": digest.hex(), "algorithm": "scrypt-n16384-r8-p1"}


def pin_matches(pin, record):
    if not record or not PIN_PATTERN.fullmatch(pin or ""):
        return False
    expected = hash_pin(pin, bytes.fromhex(record["salt"]))["hash"]
    return hmac.compare_digest(expected, record["hash"])


class PinLocked(Exception):
    def __init__(self, seconds):
        super().__init__(f"Too many wrong PINs. Try again in {seconds} seconds.")
        self.seconds = seconds


def check_pin(pins, profile_id, pin, now=None):
    """Return (ok, updated_pins). Raises PinLocked while locked out.

    `pins` is {"profiles": {id: record}, "failures": int, "locked_until": t}.
    One failure counter covers the whole household, so guessing cannot be
    spread across profiles.
    """
    now = time.time() if now is None else now
    pins = {"profiles": {}, "failures": 0, "locked_until": 0, **(pins or {})}
    if pins["locked_until"] > now:
        raise PinLocked(int(pins["locked_until"] - now) + 1)
    if pin_matches(pin, pins["profiles"].get(profile_id)):
        return True, {**pins, "failures": 0, "locked_until": 0}
    failures = pins["failures"] + 1
    locked_until = now + LOCKOUT_SECONDS if failures >= MAX_FAILURES else 0
    return False, {**pins, "failures": 0 if locked_until else failures, "locked_until": locked_until}
