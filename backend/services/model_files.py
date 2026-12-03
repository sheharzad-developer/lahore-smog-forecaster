"""Integrity checks for the trained model files.

The .pkl files are not stored in Git. In production they are downloaded
from a GitHub Release (backend/fetch_models.py). Loading a pickle runs code,
so every model file listed in ml/models/release_manifest.json is checked
against its SHA-256 before it is loaded; a mismatch is refused.
"""

import hashlib
import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MANIFEST_PATH = PROJECT_ROOT / "ml" / "models" / "release_manifest.json"


class ModelFileInvalid(RuntimeError):
    """A model file is missing from the manifest or fails its checksum."""


def load_manifest(path: Path = MANIFEST_PATH) -> dict:
    return json.loads(path.read_text())


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def expected_sha256(name: str, manifest: dict) -> str:
    for entry in manifest["files"]:
        if entry["name"] == name:
            return entry["sha256"]
    raise ModelFileInvalid(f"{name} is not listed in release_manifest.json, so it cannot be verified.")


def verify(path: Path, manifest: dict) -> None:
    """Raise ModelFileInvalid unless the file matches its manifest checksum."""
    expected = expected_sha256(path.name, manifest)
    actual = sha256_of(path)
    if actual != expected:
        raise ModelFileInvalid(
            f"{path.name} failed its checksum (expected {expected[:12]}…, got {actual[:12]}…)."
        )


def download_url(name: str, manifest: dict) -> str:
    return (f"https://github.com/{manifest['repository']}/releases/download/"
            f"{manifest['release_tag']}/{name}")
