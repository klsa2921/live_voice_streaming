import base64
import io
import ipaddress
import os
import re
import socket
import unicodedata
from typing import Optional
from urllib.parse import urlparse

import requests  # type: ignore[import-untyped]
from PIL import Image

# Image URLs can be model/client-supplied, so fetching one is an SSRF surface.
# By default we allow only http(s) and refuse hosts that resolve to a private,
# loopback, link-local or otherwise non-public address (e.g. cloud metadata at
# 169.254.169.254, or 127.0.0.1). Set ALLOW_PRIVATE_IMAGE_HOSTS=1 to opt out
# (e.g. a trusted internal image store).
_ALLOW_PRIVATE_IMAGE_HOSTS = bool(os.environ.get("ALLOW_PRIVATE_IMAGE_HOSTS"))

SMART_PUNCT_TRANSLATION = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
    }
)

# Non-letter/number characters to keep (mirrors the old allowlist) so common
# punctuation, currency and math symbols survive for natural speech.
_KEEP_EXTRA = set(".,!?;:'\"-()/@#%&*+=$€£¥₹₽¢[]{}<>~`^|…—–") | {"\\"}
_KEEP_WHITESPACE = set(" \t\n\r")


def remove_unspeechable(text: str) -> str:
    """Keep speechable text: letters, COMBINING MARKS, digits, whitespace and common
    punctuation/symbols; drop emoji, pictographs and control characters.

    Uses Unicode general categories so it is script-agnostic. Critically it keeps the
    Mark categories (Mn/Mc/Me) — Indic dependent vowel signs and viramas (Telugu,
    Hindi, Tamil, ...) and Arabic harakat — which the previous \\w-based allowlist
    silently stripped, corrupting the text (Telugu example: tap-pa-kunda lost its
    vowel signs).
    """
    text = text.translate(SMART_PUNCT_TRANSLATION)
    out = []
    for ch in text:
        cat = unicodedata.category(ch)
        if (
            cat[0] in ("L", "M", "N")  # letters, marks (combining vowel signs), numbers
            or cat == "Zs"  # unicode spaces
            or ch in _KEEP_WHITESPACE
            or ch in _KEEP_EXTRA
        ):
            out.append(ch)
        # else: symbols (emoji/pictographs So/Sk), control/format (C*) -> dropped
    return "".join(out)


# Markdown -> speech cleanup. The chat UI can render markdown, but TTS reads the
# literal characters aloud ("asterisk asterisk important"), so strip the markup
# before synthesis while keeping the words.
_MD_IMAGE_LINK = re.compile(r"!?\[([^\]]*)\]\([^)]*\)")      # [text](url) / ![alt](url) -> text/alt
_MD_HEADING = re.compile(r"(?m)^[ \t]{0,3}#{1,6}[ \t]*")     # leading # heading markers
_MD_BLOCKQUOTE = re.compile(r"(?m)^[ \t]{0,3}>[ \t]?")       # leading blockquote markers
_MD_BULLET = re.compile(r"(?m)^([ \t]*)[-*+][ \t]+")         # bullet list markers (keep indent)
# Ordered-list marker glued to the following word: ensure a space after "N." /
# "N)" so the digit isn't fused to the next token once emphasis markers are
# stripped (e.g. "2.**foo" -> "2. foo"). The lookahead `[^\s\d]` skips decimals
# like "3.14" (separator followed by a digit) and leaves already-spaced markers
# ("1. foo") untouched, so a TTS that can read the digit still gets a clean "N.".
_MD_ORDERED_GLUED_AFTER = re.compile(r"(\d{1,2}[.)])(?=[^\s\d])")
# ...and glued to a PRECEDING sentence terminator ("...bhāṣa.4." -> "...bhāṣa. 4.").
# Lookbehind is restricted to punctuation so it won't split "MP3." or "COVID19.".
_MD_ORDERED_GLUED_BEFORE = re.compile(r"(?<=[.!?:;)\]])(\d{1,2}[.)])(?=\s)")
# Emphasis/strikethrough markers + inline-code backticks. Matched as whole runs
# (longest alternative first: ** before *, __ before _) so a boundary-adjacent
# pair is never split into a lone marker.
_MD_MARKER_RUN = re.compile(r"\*\*|__|~~|\*|_|`+")
_MULTISPACE = re.compile(r"[ \t]{2,}")
# A space left in front of punctuation reads as an odd pause; pull it back onto
# the word ("world !" -> "world!").
_SPACE_BEFORE_PUNCT = re.compile(r"[ \t]+([,.!?;:…])")


def _replace_marker_run(m: "re.Match[str]") -> str:
    """Drop a markdown marker run, but replace it with a SPACE when it is wedged
    between two non-space characters — otherwise deleting it would fuse the
    neighbouring words ("The**best**option" -> "Thebestoption", "snake_case" ->
    "snakecase"). Markers next to whitespace or a boundary are removed outright, so
    well-formed "one **two** three" stays "one two three" without doubled spaces."""
    s, e, whole = m.start(), m.end(), m.string
    left = whole[s - 1] if s > 0 else ""
    right = whole[e] if e < len(whole) else ""
    if left and not left.isspace() and right and not right.isspace():
        return " "
    return ""


def strip_markdown_for_speech(text: str) -> str:
    """Remove markdown markup so TTS doesn't verbalize it (``**`` etc.).

    Keeps the visible words: link/image text, code contents and emphasized text
    all survive; only the surrounding markers are dropped. Markers wedged between
    two words become a space so the words don't club together. Ordered-list
    numbers are kept but de-glued from the following word. Applied on the TTS
    branch only — the chat transcript keeps the original markdown."""
    if not text:
        return text
    text = _MD_IMAGE_LINK.sub(r"\1", text)
    text = _MD_HEADING.sub("", text)
    text = _MD_BLOCKQUOTE.sub("", text)
    text = _MD_BULLET.sub(r"\1", text)
    text = _MD_ORDERED_GLUED_AFTER.sub(r"\1 ", text)  # before marker strip: catches "2.**foo"
    text = _MD_ORDERED_GLUED_BEFORE.sub(r" \1", text)  # "text.4." -> "text. 4."
    text = _MD_MARKER_RUN.sub(_replace_marker_run, text)  # drop markers; space if between words
    text = _MULTISPACE.sub(" ", text)
    text = _SPACE_BEFORE_PUNCT.sub(r"\1", text)
    return text


WHISPER_LANGUAGE_TO_LLM_LANGUAGE = {
    "en": "english",
    "fr": "french",
    "es": "spanish",
    "zh": "chinese",
    "ja": "japanese",
    "ko": "korean",
    "hi": "hindi",
    "de": "german",
    "pt": "portuguese",
    "pl": "polish",
    "it": "italian",
    "nl": "dutch",
}


def resolve_auto_language(language_code: Optional[str]) -> tuple[Optional[str], Optional[str]]:
    """Strip the ``-auto`` suffix and resolve the human-readable language name.

    Returns ``(clean_code, language_name)``.  ``language_name`` is non-None
    when the code (with or without ``-auto``) maps to a known language.
    """
    if not language_code:
        return language_code, None
    if language_code.endswith("-auto"):
        language_code = language_code[:-5]
    if language_code not in WHISPER_LANGUAGE_TO_LLM_LANGUAGE:
        return language_code, None
    return language_code, WHISPER_LANGUAGE_TO_LLM_LANGUAGE.get(language_code)


def _assert_fetchable_url(image_url: str) -> None:
    """Reject non-http(s) schemes and hosts that resolve to non-public addresses.

    Mitigates SSRF via a client/model-supplied image_url. Note: this resolves the
    host up-front; a determined attacker could still exploit DNS rebinding, so
    keep VLM image input scoped to trusted callers."""
    parsed = urlparse(image_url)
    if parsed.scheme not in ("http", "https"):
        raise ValueError(f"Unsupported image URL scheme: {parsed.scheme!r}")
    host = parsed.hostname
    if not host:
        raise ValueError("Image URL has no host.")
    if _ALLOW_PRIVATE_IMAGE_HOSTS:
        return
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise ValueError(f"Cannot resolve image host {host!r}: {exc}")
    for *_, sockaddr in infos:
        ip = ipaddress.ip_address(sockaddr[0])
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError(f"Refusing to fetch image from non-public address {ip} ({host}).")


def image_url_to_pil(image_url: str) -> Image.Image:
    """Convert an image URL or base64 data URI to a PIL Image.

    Accepts:
    - 'data:image/...;base64,<b64>' data URIs
    - 'https://...`` or ``http://...' URLs (fetched with a 10s timeout)
    """
    if image_url.startswith("data:"):
        _, b64_data = image_url.split(",", 1)
        return Image.open(io.BytesIO(base64.b64decode(b64_data)))
    _assert_fetchable_url(image_url)
    resp = requests.get(image_url, timeout=10)
    resp.raise_for_status()
    return Image.open(io.BytesIO(resp.content))
