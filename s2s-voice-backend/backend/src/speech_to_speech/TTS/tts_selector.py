"""Runtime-switchable TTS engine selector.

The realtime pipeline is built ONCE at startup with a single TTS handler, so the
engine can't normally be changed without a restart. `SwitchableTTSHandler` loads
several engines and, per utterance, dispatches to whichever one this selector
currently points at. The `/v1/tts_engine` route updates the selector when the UI's
engine dropdown changes, giving a live toggle.

The value is a single string guarded by a lock (writes are rare, reads frequent).
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

# Canonical engine names (must match SwitchableTTSHandler's registry keys).
KOKORO = "kokoro"
QWEN3 = "qwen3"
OMNIVOICE = "omnivoice"

# Accept a few friendly aliases the UI might send.
_ALIASES = {
    "kokoro": KOKORO,
    "qwen3": QWEN3,
    "qwen3-tts": QWEN3,
    "qwen": QWEN3,
    "omnivoice": OMNIVOICE,
    "omni": OMNIVOICE,
    "omni-voice": OMNIVOICE,
}

_lock = threading.Lock()
_engine = KOKORO
# True only when the pipeline was built with --tts switchable, i.e. the engine can
# actually be changed at runtime. Set by SwitchableTTSHandler at construction.
_switchable = False


def set_switchable(value: bool) -> None:
    global _switchable
    _switchable = bool(value)
    logger.info("TTS runtime switching %s", "ENABLED (--tts switchable)" if value else "disabled")


def is_switchable() -> bool:
    return _switchable


def canonical(name: str | None) -> str | None:
    """Map an incoming name/alias to a canonical engine key, or None if unknown."""
    if not name:
        return None
    return _ALIASES.get(str(name).strip().lower())


def set_engine(name: str | None) -> None:
    """Set the active engine from a name/alias. Unknown names are ignored."""
    global _engine
    key = canonical(name)
    if key is None:
        logger.warning("TTS engine switch ignored: unknown engine name %r", name)
        return
    if not _switchable:
        logger.warning(
            "TTS engine switch to %r requested, but backend is NOT running --tts switchable; "
            "the fixed engine stays active. Set TTS=switchable (or TTS=omnivoice) and restart.",
            key,
        )
    with _lock:
        if key != _engine:
            _engine = key
            logger.info("TTS engine switched to: %s", key)
        else:
            logger.info("TTS engine already set to: %s", key)


def get_engine() -> str:
    with _lock:
        return _engine
