"""Model files: release manifest, checksum checks and the download script.

No real model files or network are needed: downloads use a mock transport.
"""

import hashlib
import json

import httpx
import pytest

from fetch_models import fetch_models
from services import la_forecast_service as la
from services import model_files

CONTENT = b"pretend this is a pickled model"
DIGEST = hashlib.sha256(CONTENT).hexdigest()


def manifest_for(name="model.pkl", sha256=DIGEST):
    return {"repository": "owner/repo", "release_tag": "models-test",
            "files": [{"name": name, "sha256": sha256, "bytes": len(CONTENT)}]}


# ---------- the committed manifest ----------

def test_manifest_lists_exactly_the_available_horizons():
    manifest = model_files.load_manifest()
    listed = {entry["name"] for entry in manifest["files"]}
    available = {info["model_file"] for info in la.METADATA["horizons"].values() if info.get("available")}
    assert listed == available == {"learning_alliance_v2_24h.pkl"}


def test_manifest_entries_are_well_formed():
    manifest = model_files.load_manifest()
    assert manifest["release_tag"] and manifest["repository"].count("/") == 1
    for entry in manifest["files"]:
        assert len(entry["sha256"]) == 64 and int(entry["sha256"], 16) >= 0
        assert entry["bytes"] > 0


def test_local_model_file_matches_the_manifest_when_present():
    manifest = model_files.load_manifest()
    for entry in manifest["files"]:
        path = la.MODEL_DIR / entry["name"]
        if not path.exists():
            pytest.skip("trained .pkl model files not present")
        model_files.verify(path, manifest)  # raises on mismatch


def test_download_url_points_at_the_release_asset():
    url = model_files.download_url("model.pkl", manifest_for())
    assert url == "https://github.com/owner/repo/releases/download/models-test/model.pkl"


# ---------- verify() ----------

def test_verify_accepts_a_matching_file(tmp_path):
    path = tmp_path / "model.pkl"
    path.write_bytes(CONTENT)
    model_files.verify(path, manifest_for())


def test_verify_refuses_a_changed_file(tmp_path):
    path = tmp_path / "model.pkl"
    path.write_bytes(CONTENT + b"tampered")
    with pytest.raises(model_files.ModelFileInvalid, match="failed its checksum"):
        model_files.verify(path, manifest_for())


def test_verify_refuses_a_file_not_in_the_manifest(tmp_path):
    path = tmp_path / "other.pkl"
    path.write_bytes(CONTENT)
    with pytest.raises(model_files.ModelFileInvalid, match="not listed"):
        model_files.verify(path, manifest_for())


# ---------- the forecast service refuses a bad file before unpickling ----------

def test_service_refuses_a_model_file_that_fails_its_checksum(tmp_path, monkeypatch):
    name = "learning_alliance_v2_24h.pkl"
    (tmp_path / name).write_bytes(b"not the released file")
    monkeypatch.setattr(la, "MODEL_DIR", tmp_path)

    def must_not_unpickle(path):
        raise AssertionError("an unverified file must never be unpickled")

    monkeypatch.setattr(la.joblib, "load", must_not_unpickle)
    la.get_models.cache_clear()
    try:
        with pytest.raises(la.ModelFileCorrupt, match="failed its checksum"):
            la.get_models()
    finally:
        la.get_models.cache_clear()


# ---------- fetch_models() ----------

def client_serving(body, calls):
    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=body)
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_downloads_and_verifies_a_missing_file(tmp_path):
    calls = []
    result = fetch_models(manifest_for(), tmp_path, client_serving(CONTENT, calls))

    assert result == {"model.pkl": "downloaded"}
    assert (tmp_path / "model.pkl").read_bytes() == CONTENT
    assert calls == ["https://github.com/owner/repo/releases/download/models-test/model.pkl"]


def test_skips_a_file_already_present_and_valid(tmp_path):
    (tmp_path / "model.pkl").write_bytes(CONTENT)
    calls = []
    result = fetch_models(manifest_for(), tmp_path, client_serving(CONTENT, calls))

    assert result == {"model.pkl": "present"}
    assert calls == []


def test_replaces_a_present_file_with_the_wrong_checksum(tmp_path):
    (tmp_path / "model.pkl").write_bytes(b"old or damaged")
    result = fetch_models(manifest_for(), tmp_path, client_serving(CONTENT, []))

    assert result == {"model.pkl": "downloaded"}
    assert (tmp_path / "model.pkl").read_bytes() == CONTENT


def test_a_bad_download_is_refused_and_nothing_is_written(tmp_path):
    with pytest.raises(model_files.ModelFileInvalid, match="failed its checksum"):
        fetch_models(manifest_for(), tmp_path, client_serving(b"wrong bytes", []))

    assert list(tmp_path.iterdir()) == []  # no target file, no leftover .part file


def test_http_errors_are_raised(tmp_path):
    client = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(404)))
    with pytest.raises(httpx.HTTPStatusError):
        fetch_models(manifest_for(), tmp_path, client)
    assert list(tmp_path.iterdir()) == []


def test_committed_manifest_is_valid_json_on_disk():
    json.loads(model_files.MANIFEST_PATH.read_text())
