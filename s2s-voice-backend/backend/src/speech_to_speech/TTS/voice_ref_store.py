"""Named OmniVoice reference-voice profiles, persisted across restarts.

Each profile is {name, audio clip, transcript}. The UI creates them (name + audio
+ transcript) and picks which one is ACTIVE; `OmniVoiceTTSHandler` clones the
active profile's clip per utterance. When none is active, OmniVoice falls back to
its configured voice.

Profiles are stored under `OMNIVOICE_REF_DIR` (default `/data/voice_refs`, a
mounted docker volume) so they survive restarts:

    <dir>/profiles/<slug>/audio.<ext>
    <dir>/profiles/<slug>/meta.json      -> {name, filename, text, language}
    <dir>/active.txt                     -> slug of the active profile

Reads are lock-guarded; writes are rare. If the directory isn't writable we keep
everything in memory for the session.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import threading
import zipfile
from pathlib import Path, PurePosixPath
from typing import Optional, TypedDict

logger = logging.getLogger(__name__)

_REF_DIR = Path(os.getenv("OMNIVOICE_REF_DIR", "/data/voice_refs"))
_PROFILES_DIR = _REF_DIR / "profiles"
_ACTIVE_PATH = _REF_DIR / "active.txt"


class VoiceRef(TypedDict):
    name: str
    slug: str
    audio: bytes
    filename: str
    text: str


class Profile(TypedDict):
    name: str
    slug: str
    filename: str
    text: str
    audio: bytes
    language: str


_lock = threading.Lock()
_profiles: dict[str, Profile] = {}
_active: Optional[str] = None


def _slugify(name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (name or "").strip().lower()).strip("-")
    return slug or "voice"


def _persist_profile(profile: Profile) -> None:
    try:
        pdir = _PROFILES_DIR / profile["slug"]
        pdir.mkdir(parents=True, exist_ok=True)
        for old in pdir.glob("audio.*"):
            old.unlink(missing_ok=True)
        ext = Path(profile["filename"] or "ref.wav").suffix or ".wav"
        (pdir / f"audio{ext}").write_bytes(profile["audio"])
        (pdir / "meta.json").write_text(
            json.dumps(
                {
                    "name": profile["name"],
                    "filename": profile["filename"],
                    "text": profile["text"],
                    "language": profile["language"],
                    "audio": f"audio{ext}",
                }
            )
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not persist voice profile %r to %s (memory-only): %s", profile["name"], _REF_DIR, e)


def _persist_active() -> None:
    try:
        _REF_DIR.mkdir(parents=True, exist_ok=True)
        if _active:
            _ACTIVE_PATH.write_text(_active)
        elif _ACTIVE_PATH.exists():
            _ACTIVE_PATH.unlink(missing_ok=True)
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not persist active voice profile: %s", e)


def _load_all() -> None:
    global _profiles, _active
    try:
        if _PROFILES_DIR.exists():
            for pdir in _PROFILES_DIR.iterdir():
                meta_path = pdir / "meta.json"
                if not meta_path.exists():
                    continue
                try:
                    meta = json.loads(meta_path.read_text())
                    audio_path = pdir / meta.get("audio", "")
                    if not audio_path.exists():
                        continue
                    _profiles[pdir.name] = {
                        "name": meta.get("name", pdir.name),
                        "slug": pdir.name,
                        "filename": meta.get("filename", audio_path.name),
                        "text": meta.get("text", ""),
                        "audio": audio_path.read_bytes(),
                        "language": meta.get("language", ""),
                    }
                except Exception as e:  # noqa: BLE001
                    logger.warning("Skipping unreadable voice profile %s: %s", pdir, e)
        if _ACTIVE_PATH.exists():
            slug = _ACTIVE_PATH.read_text().strip()
            _active = slug if slug in _profiles else None
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not load voice profiles from %s: %s", _REF_DIR, e)


def save_profile(name: str, audio: bytes, filename: str, text: str, language: str = "") -> dict:
    """Create/replace a named profile and make it active."""
    global _active
    if not audio:
        raise ValueError("audio is required to save a voice profile")
    slug = _slugify(name)
    profile: Profile = {
        "name": name or slug,
        "slug": slug,
        "filename": filename or "ref.wav",
        "text": text or "",
        "audio": audio,
        "language": language or "",
    }
    with _lock:
        _profiles[slug] = profile
        _active = slug
    _persist_profile(profile)
    _persist_active()
    logger.info("Voice profile saved + active: %r (%d bytes)", profile["name"], len(audio))
    return status()


# Voicebox profile export (profile-<name>.voicebox.zip):
#   manifest.json  -> {"version", "profile": {"name", "description", "language"}, "has_avatar"}
#   samples.json   -> {"<file>.wav": "<transcript>", ...}
#   samples/<file>.wav
_MAX_ZIP_BYTES = 50 * 1024 * 1024
_MAX_SAMPLE_BYTES = 30 * 1024 * 1024


def import_voicebox_zip(data: bytes, name: str = "") -> dict:
    """Create/replace a profile from a Voicebox export zip and make it active.

    The zip is read in memory (never extracted to disk), so member paths can't
    escape the profile directory. OmniVoice clones from ONE clip, so when the
    export holds several samples we use the longest one that has a transcript.
    `name` overrides the profile name from the manifest.
    """
    if len(data) > _MAX_ZIP_BYTES:
        raise ValueError(f"zip is larger than {_MAX_ZIP_BYTES // (1024 * 1024)} MB")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as e:
        raise ValueError("not a valid zip file") from e

    with zf:
        members = {info.filename: info for info in zf.infolist() if not info.is_dir()}

        def read_json(member: str) -> dict:
            if member not in members:
                raise ValueError(f"zip is missing {member}")
            try:
                value = json.loads(zf.read(member).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                raise ValueError(f"{member} is not valid JSON") from e
            if not isinstance(value, dict):
                raise ValueError(f"{member} must be a JSON object")
            return value

        manifest = read_json("manifest.json")
        samples = read_json("samples.json")
        meta = manifest.get("profile") or {}

        candidates = []
        for fname, transcript in samples.items():
            # samples.json keys are bare file names; look them up under samples/.
            base = PurePosixPath(str(fname)).name
            member = members.get(f"samples/{base}") or members.get(base)
            if member is None or member.file_size > _MAX_SAMPLE_BYTES:
                continue
            candidates.append((bool(str(transcript or "").strip()), member.file_size, member, str(transcript or "")))
        if not candidates:
            raise ValueError("no usable audio samples found (expected samples/<file>.wav listed in samples.json)")

        _, _, member, transcript = max(candidates, key=lambda c: (c[0], c[1]))
        audio = zf.read(member)

    profile_name = (name or "").strip() or str(meta.get("name") or "").strip() or "voice"
    logger.info(
        "Importing Voicebox profile %r: sample=%s (%d bytes), language=%r, %d sample(s) in zip",
        profile_name, member.filename, len(audio), meta.get("language"), len(samples),
    )
    return save_profile(
        profile_name,
        audio,
        PurePosixPath(member.filename).name,
        transcript.strip(),
        language=str(meta.get("language") or ""),
    )


def set_active(name: str | None) -> dict:
    """Activate a profile by name/slug. Empty/unknown name clears the active profile."""
    global _active
    slug = _slugify(name) if name else None
    with _lock:
        _active = slug if (slug and slug in _profiles) else None
    _persist_active()
    logger.info("Active voice profile: %s", _active or "(none)")
    return status()


def delete_profile(name: str) -> dict:
    global _active
    slug = _slugify(name)
    with _lock:
        _profiles.pop(slug, None)
        if _active == slug:
            _active = None
    try:
        pdir = _PROFILES_DIR / slug
        if pdir.exists():
            for f in pdir.iterdir():
                f.unlink(missing_ok=True)
            pdir.rmdir()
    except Exception as e:  # noqa: BLE001
        logger.warning("Could not remove persisted voice profile %s: %s", slug, e)
    _persist_active()
    logger.info("Voice profile deleted: %s", slug)
    return status()


def get_ref() -> Optional[VoiceRef]:
    """The active profile as a ref for the handler, or None."""
    with _lock:
        if _active is None or _active not in _profiles:
            return None
        p = _profiles[_active]
        return {"name": p["name"], "slug": p["slug"], "audio": p["audio"], "filename": p["filename"], "text": p["text"]}


def list_profiles() -> list[dict]:
    with _lock:
        return [
            {
                "name": p["name"],
                "filename": p["filename"],
                "ref_text": p["text"],
                "language": p["language"],
                "bytes": len(p["audio"]),
                "active": slug == _active,
            }
            for slug, p in _profiles.items()
        ]


def status() -> dict:
    with _lock:
        active_name = _profiles[_active]["name"] if (_active and _active in _profiles) else None
    return {"active": active_name, "profiles": list_profiles()}


_load_all()
if _profiles:
    logger.info("Loaded %d voice profile(s); active=%s", len(_profiles), _active or "(none)")
