"""Wake-word gating for the speech-to-speech pipeline.

A Siri-style gate that keeps the assistant idle until the user says a wake
phrase ("Hey Voxera") and puts it back to idle on a sleep phrase ("Stop
Voxera"). Detection reuses the existing STT transcript — there is no dedicated
wake-word engine — so the logic here is pure text matching and is fully unit
testable without any audio/model dependencies.

The single entry point is :func:`apply_wake_gate`, called from both trigger
sites that turn a transcript into an LLM request:

* realtime mode — ``RealtimeService._on_transcription_completed``
* legacy modes  — ``TranscriptionNotifier.process``

Matching is tolerant of casing/punctuation (STT emits "Hey, Voxera.") and of
Whisper's inconsistent spelling of the coined brand word ("voxera" / "vox era"
/ "voxira" / "vaxera"): all such variants are canonicalised to ``voxera``
before matching.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

# Non-alphanumeric run → single space (keeps digits/letters, drops punctuation).
_NON_ALNUM_RE = re.compile(r"[^0-9a-z]+")
# Spelling variants of the coined brand word, all collapsed to a canonical
# "voxera" so a configured phrase like "hey voxera" still matches however Whisper
# renders it. Whisper doesn't know "Voxera" and maps it to the nearest real
# words, so we accept a v/b/f onset ("voxera", "boxer", "foxera"), an optional
# space ("vox era", "box era"), an optional inner vowel, and an optional trailing
# vowel: voxera / vox era / voxira / vaxera / boxer / boxera / box era.
_BRAND_RE = re.compile(r"[vbf][oa]x[ ]?[ei]?r[ao]?")

Transition = Literal["woke", "slept", "none"]


def normalize(text: str) -> str:
    """Lowercase, replace punctuation with spaces, collapse whitespace."""
    return _NON_ALNUM_RE.sub(" ", text.lower()).strip()


def canonicalize(text: str) -> str:
    """Normalize, then fold brand-word spelling variants to ``voxera``."""
    return _BRAND_RE.sub("voxera", normalize(text))


def parse_phrases(csv: str) -> list[str]:
    """Parse a comma-separated phrase list into canonicalised, deduped phrases.

    Empty entries are dropped. Longer phrases sort first so that, when several
    match, the most specific one wins (and yields the shortest remainder).
    """
    seen: list[str] = []
    for raw in csv.split(","):
        phrase = canonicalize(raw)
        if phrase and phrase not in seen:
            seen.append(phrase)
    seen.sort(key=len, reverse=True)
    return seen


# Default steering prompt for the on-wake greeting (see WakeConfig.greeting_prompt).
DEFAULT_GREETING_PROMPT = (
    "The user just activated you with the wake word and hasn't asked anything yet. "
    "Greet them warmly and briefly in one short sentence, then invite them to ask how "
    "you can help. Keep it natural and conversational."
)


@dataclass
class WakeConfig:
    """Compiled wake-word settings shared by both gate sites."""

    require_wake_word: bool = False
    wake_phrases: list[str] = field(default_factory=list)
    sleep_phrases: list[str] = field(default_factory=list)
    # When True, a bare wake phrase (no request) triggers a short spoken greeting
    # instead of silently starting to listen. greeting_prompt steers the LLM.
    greeting_enabled: bool = True
    greeting_prompt: str = DEFAULT_GREETING_PROMPT

    @classmethod
    def from_args(
        cls,
        require_wake_word: bool,
        wake_phrases: str,
        sleep_phrases: str,
        greeting_enabled: bool = True,
        greeting_prompt: str = DEFAULT_GREETING_PROMPT,
    ) -> "WakeConfig":
        return cls(
            require_wake_word=bool(require_wake_word),
            wake_phrases=parse_phrases(wake_phrases),
            sleep_phrases=parse_phrases(sleep_phrases),
            greeting_enabled=bool(greeting_enabled),
            greeting_prompt=greeting_prompt or DEFAULT_GREETING_PROMPT,
        )


@dataclass
class WakeGateResult:
    """Outcome of gating one transcript.

    ``forward_text`` is the text to send to the LLM, or ``None`` to suppress the
    turn entirely (no reply). ``awake`` is the new gate state.
    """

    awake: bool
    forward_text: str | None
    transition: Transition = "none"


def _find_phrase(canonical_text: str, phrases: list[str]) -> tuple[int, int] | None:
    """Return (start, end) of the earliest matching phrase, or None.

    Phrases are word-boundary matched against the already-canonicalised text so
    "hey voxera" doesn't fire on "they voxera" and a bare "voxera" doesn't match
    inside a longer word.
    """
    best: tuple[int, int] | None = None
    for phrase in phrases:
        m = re.search(rf"\b{re.escape(phrase)}\b", canonical_text)
        if m and (best is None or m.start() < best[0]):
            best = (m.start(), m.end())
    return best


def apply_wake_gate(transcript: str, awake: bool, cfg: WakeConfig) -> WakeGateResult:
    """Decide whether a transcript should reach the LLM, updating gate state.

    When gating is disabled the transcript is always forwarded unchanged.
    """
    if not cfg.require_wake_word:
        return WakeGateResult(awake=True, forward_text=transcript, transition="none")

    canonical = canonicalize(transcript)
    if not canonical:
        return WakeGateResult(awake=awake, forward_text=None, transition="none")

    if awake:
        # A sleep phrase anywhere ends the session; it wins over content so
        # "thanks, stop voxera" reliably goes idle.
        if _find_phrase(canonical, cfg.sleep_phrases) is not None:
            return WakeGateResult(awake=False, forward_text=None, transition="slept")
        # Otherwise forward the original transcript (preserve casing/punctuation
        # for the LLM), staying awake.
        return WakeGateResult(awake=True, forward_text=transcript, transition="none")

    # Asleep: only a wake phrase does anything.
    match = _find_phrase(canonical, cfg.wake_phrases)
    if match is None:
        return WakeGateResult(awake=False, forward_text=None, transition="none")

    # One-shot: forward any content that follows the wake phrase in the same
    # utterance ("hey voxera what's the weather" -> "what's the weather").
    remainder = canonical[match[1] :].strip()
    return WakeGateResult(
        awake=True,
        forward_text=remainder or None,
        transition="woke",
    )
