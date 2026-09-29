"""Runtime-switchable REPLY-language selector.

This holds the language the ASSISTANT should reply in — NOT the language the user
speaks. Speech transcription (STT) is always auto-detected so users can speak any
language; this selector only controls the reply/output language. It is read fresh
each turn by the LLM handlers (to instruct the model to reply in this language) and
by the Qwen3 TTS handler (to pick a synthesis language). The UI changes it live via
``GET /v1/stt_language`` without restarting the backend.

``"auto"`` means "reply in whatever language the user spoke" (the LLM follows the
transcript; the auto-detected ``language_code`` from STT makes that reliable).

``resolve_for_whisper()`` is retained for backward compatibility but is no longer
used to force the STT language (faster-whisper always auto-detects now).

The value is a single string guarded by a lock (writes are rare, reads frequent).
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

AUTO = "auto"

# Languages the UI exposes. Values are ISO-639-1 codes (plus the "auto" sentinel).
SUPPORTED = {"en", "ar", "te", "ta", "ml", "hi", AUTO}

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
    "malayalam": "ml",
    "ml": "ml",
    "hindi": "hi",
    "hi": "hi",
    "auto": AUTO,
    "auto-detect": AUTO,
    "": AUTO,
}

# Human-readable names for the fixed languages, used to instruct the LLM to
# reply in the selected language (see LLM handlers). No entry for AUTO.
_LANGUAGE_NAMES = {
    "en": "english",
    "ar": "arabic",
    "te": "telugu",
    "ta": "tamil",
    "ml": "malayalam",
    "hi": "hindi",
}

# Languages the Qwen3-TTS synthesizer is known to handle. A selected language
# outside this set degrades to "auto" so synthesis never breaks (it then
# auto-detects from the already-correct-language reply text). Verify/extend this
# against the installed faster-qwen3-tts / mlx-audio build.
_QWEN3_SUPPORTED = {"en", "ar"}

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
            logger.info("Reply language switched to: %s", key)


def get_language() -> str:
    with _lock:
        return _lang


def resolve_for_whisper() -> str | None:
    """Return a Whisper-ready language value: None for 'auto', else the code."""
    lang = get_language()
    return None if lang == AUTO else lang


def language_name() -> str | None:
    """Human-readable name of the current fixed language, or None when 'auto'.

    Used by the LLM handlers to instruct the model to reply in the selected
    language. Returns None for 'auto' (let the model follow the input language).
    """
    lang = get_language()
    if lang == AUTO:
        return None
    return _LANGUAGE_NAMES.get(lang)


def resolve_for_qwen3() -> str:
    """Return a Qwen3-TTS language value: 'auto' for auto or unsupported languages,
    else the ISO code. Unsupported languages fall back to 'auto' so synthesis
    keeps working (auto-detecting from the reply text)."""
    lang = get_language()
    if lang == AUTO or lang not in _QWEN3_SUPPORTED:
        return AUTO
    return lang
