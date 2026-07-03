"""Runtime-switchable transcription-language selector.

Mirrors ``stt_selector`` but for the *language* the STT engine transcribes in.
The realtime pipeline is built ONCE at startup, so the language would normally be
fixed for the whole process. Instead, STT handlers read this module at the top of
each ``process()`` call, so the UI can change transcription language live (via the
``GET /v1/stt_language`` endpoint) without restarting the backend.

``"auto"`` means let the model auto-detect per utterance. ``resolve_for_whisper()``
maps that to ``None`` for faster-whisper's ``transcribe(language=...)`` kwarg.

The value is a single string guarded by a lock (writes are rare, reads frequent).
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

AUTO = "auto"

# Languages the UI exposes. Values are ISO-639-1 codes (plus the "auto" sentinel).
SUPPORTED = {"en", "ar", "te", "ta", AUTO}

# A few friendly aliases the UI (or a human) might send.
_ALIASES = {
    "english": "en",
    "en": "en",
    "arabic": "ar",
    "ar": "ar",
    "telugu": "te",
    "te": "te",
    "tamil": "ta",
    "ta": "ta",
    "auto": AUTO,
    "auto-detect": AUTO,
    "": AUTO,
}

_lock = threading.Lock()
_lang = "en"


def canonical(name: str | None) -> str | None:
    """Map an incoming name/alias to a canonical language code, or None if unknown."""
    if name is None:
        return None
    return _ALIASES.get(str(name).strip().lower())


def set_language(name: str | None) -> None:
    """Set the active language from a name/alias. Unknown names are ignored."""
    global _lang
    key = canonical(name)
    if key is None:
        return
    with _lock:
        if key != _lang:
            _lang = key
            logger.info("STT language switched to: %s", key)


def get_language() -> str:
    with _lock:
        return _lang


def resolve_for_whisper() -> str | None:
    """Return a Whisper-ready language value: None for 'auto', else the code."""
    lang = get_language()
    return None if lang == AUTO else lang
