"""Unit tests for the wake-word gate (pure logic, no audio/model deps)."""

from __future__ import annotations

import pytest

from speech_to_speech.wake_word import (
    WakeConfig,
    apply_wake_gate,
    canonicalize,
    parse_phrases,
)


@pytest.fixture
def cfg() -> WakeConfig:
    return WakeConfig.from_args(
        require_wake_word=True,
        wake_phrases="hey voxera,hello voxera,hi voxera",
        sleep_phrases="stop voxera,goodbye voxera,bye voxera",
    )


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Hey, Voxera.", "hey voxera"),
        ("hey vox era", "hey voxera"),
        ("hello voxira", "hello voxera"),
        ("HEY VAXERA", "hey voxera"),
        # Whisper's most common mishearings of the coined word.
        ("Hey, Boxer.", "hey voxera"),
        ("hello boxer", "hello voxera"),
        ("hey box era", "hey voxera"),
        ("they voxera zone", "they voxera zone"),
    ],
)
def test_canonicalize_folds_spelling_variants(raw: str, expected: str) -> None:
    assert canonicalize(raw) == expected


def test_parse_phrases_dedupes_drops_empties_and_sorts_longest_first() -> None:
    # Duplicates collapse, blank entries drop, longer phrases sort first.
    assert parse_phrases("hi voxera, hey voxera, hey voxera, ") == ["hey voxera", "hi voxera"]


def test_asleep_wake_phrase_only_wakes_without_forwarding(cfg: WakeConfig) -> None:
    r = apply_wake_gate("Hey Voxera", awake=False, cfg=cfg)
    assert r.awake is True
    assert r.forward_text is None
    assert r.transition == "woke"


def test_asleep_wake_phrase_misheard_as_boxer_still_wakes(cfg: WakeConfig) -> None:
    # The exact failure seen in the UI: STT rendered "Hey Voxera" as "Hey, Boxer."
    r = apply_wake_gate("Hey, Boxer.", awake=False, cfg=cfg)
    assert r.awake is True
    assert r.transition == "woke"


def test_asleep_wake_phrase_with_content_forwards_remainder(cfg: WakeConfig) -> None:
    r = apply_wake_gate("hello voxera turn on the lights", awake=False, cfg=cfg)
    assert r.awake is True
    assert r.forward_text == "turn on the lights"
    assert r.transition == "woke"


def test_asleep_non_wake_is_ignored(cfg: WakeConfig) -> None:
    r = apply_wake_gate("what time is it", awake=False, cfg=cfg)
    assert r.awake is False
    assert r.forward_text is None
    assert r.transition == "none"


def test_word_boundary_prevents_false_wake(cfg: WakeConfig) -> None:
    # "they voxera" contains "voxera" but not the phrase "hey voxera".
    r = apply_wake_gate("they voxera", awake=False, cfg=cfg)
    assert r.awake is False
    assert r.transition == "none"


def test_awake_forwards_normal_speech_unchanged(cfg: WakeConfig) -> None:
    r = apply_wake_gate("What is the weather?", awake=True, cfg=cfg)
    assert r.awake is True
    assert r.forward_text == "What is the weather?"
    assert r.transition == "none"


def test_awake_sleep_phrase_goes_idle(cfg: WakeConfig) -> None:
    r = apply_wake_gate("stop voxera", awake=True, cfg=cfg)
    assert r.awake is False
    assert r.forward_text is None
    assert r.transition == "slept"


def test_awake_sleep_phrase_wins_over_content(cfg: WakeConfig) -> None:
    r = apply_wake_gate("thanks, stop voxera", awake=True, cfg=cfg)
    assert r.awake is False
    assert r.transition == "slept"


def test_empty_transcript_is_noop(cfg: WakeConfig) -> None:
    r = apply_wake_gate("", awake=True, cfg=cfg)
    assert r.awake is True
    assert r.forward_text is None
    assert r.transition == "none"


def test_gating_disabled_forwards_everything() -> None:
    off = WakeConfig.from_args(False, "hey voxera", "stop voxera")
    r = apply_wake_gate("anything at all", awake=False, cfg=off)
    assert r.awake is True
    assert r.forward_text == "anything at all"
    assert r.transition == "none"
