"""Runtime-switchable STT engine selector.

The realtime pipeline is built ONCE at startup with a single STT handler, so the
engine can't normally be changed without a restart. `SwitchableSTTHandler` loads
several engines and, per utterance, dispatches to whichever one this selector
currently points at. The realtime session handler updates the selector when the
client sends `session.update` with `audio.input.transcription.model`, giving the
UI a live engine toggle.

The value is a single string guarded by a lock (writes are rare, reads frequent).
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger(__name__)

# Canonical engine names (must match SwitchableSTTHandler's registry keys).
FASTER_WHISPER = "faster-whisper"
PARAKEET = "parakeet-tdt"

# Accept a few friendly aliases the UI might send.
_ALIASES = {
    "whisper": FASTER_WHISPER,
    "faster-whisper": FASTER_WHISPER,
    "faster_whisper": FASTER_WHISPER,
    "fasterwhisper": FASTER_WHISPER,
    "parakeet": PARAKEET,
    "parakeet-tdt": PARAKEET,
    "parakeet_tdt": PARAKEET,
    "nvidia/parakeet-tdt-0.6b-v3": PARAKEET,
}

_lock = threading.Lock()
_engine = FASTER_WHISPER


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
        return
    with _lock:
        if key != _engine:
            _engine = key
            logger.info("STT engine switched to: %s", key)


def get_engine() -> str:
    with _lock:
        return _engine
