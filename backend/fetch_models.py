"""Download the trained model files the API needs, and verify them.

The .pkl files are not stored in Git. This script downloads each file listed
in ml/models/release_manifest.json from its GitHub Release and checks its
SHA-256 before putting it in place. Files already present with the right
checksum are left alone, so it is safe to run again.

Run from the project root (used when building the production image):

    python backend/fetch_models.py
"""

import sys
import tempfile
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent))

from services.model_files import (  # noqa: E402
    PROJECT_ROOT,
    ModelFileInvalid,
    download_url,
    load_manifest,
    sha256_of,
    verify,
)

MODEL_DIR = PROJECT_ROOT / "ml" / "models"


def fetch_models(manifest: dict, model_dir: Path = MODEL_DIR,
                 client: httpx.Client | None = None) -> dict:
    """Make sure every manifest file is in model_dir with the right checksum.

    Returns {file name: "present" | "downloaded"}. Raises ModelFileInvalid if a
    download does not match its checksum (nothing is written in that case).
    """
    own_client = client is None
    client = client or httpx.Client(follow_redirects=True, timeout=120)
    results = {}
    try:
        for entry in manifest["files"]:
            target = model_dir / entry["name"]
            if target.exists() and sha256_of(target) == entry["sha256"]:
                results[entry["name"]] = "present"
                continue

            response = client.get(download_url(entry["name"], manifest))
            response.raise_for_status()

            # Write to a temporary file first; only a verified file is moved in place
            with tempfile.NamedTemporaryFile(dir=model_dir, delete=False,
                                             prefix=f".{entry['name']}.", suffix=".part") as tmp:
                tmp.write(response.content)
                tmp_path = Path(tmp.name)
            try:
                actual = sha256_of(tmp_path)
                if actual != entry["sha256"]:
                    raise ModelFileInvalid(
                        f"Downloaded {entry['name']} failed its checksum "
                        f"(expected {entry['sha256'][:12]}…, got {actual[:12]}…)."
                    )
                tmp_path.replace(target)
            finally:
                tmp_path.unlink(missing_ok=True)
            verify(target, manifest)
            results[entry["name"]] = "downloaded"
    finally:
        if own_client:
            client.close()
    return results


def main() -> int:
    manifest = load_manifest()
    try:
        results = fetch_models(manifest)
    except (ModelFileInvalid, httpx.HTTPError) as exc:
        print(f"Model download failed: {exc}", file=sys.stderr)
        return 1
    for name, status in results.items():
        print(f"{name}: {status} (checksum verified)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
