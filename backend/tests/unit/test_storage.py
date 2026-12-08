import hashlib
from pathlib import Path

import pytest

from threx.core.config import get_settings
from threx.sources.storage import LocalFileStorage, get_artifact_storage

CONTENT = b"id,name\n1,Acme\n"
SHA = hashlib.sha256(CONTENT).hexdigest()


def _files(root: Path) -> list[Path]:
    return [p for p in root.rglob("*") if p.is_file()]


def test_save_writes_the_bytes_and_returns_a_relative_uri(tmp_path: Path):
    uri = LocalFileStorage(tmp_path).save(SHA, CONTENT)

    assert uri == f"local:{SHA[:2]}/{SHA}"
    assert (tmp_path / SHA[:2] / SHA).read_bytes() == CONTENT


def test_saving_twice_keeps_one_file(tmp_path: Path):
    storage = LocalFileStorage(tmp_path)

    assert storage.save(SHA, CONTENT) == storage.save(SHA, CONTENT)
    assert len(_files(tmp_path)) == 1


def test_a_failed_write_leaves_no_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    def fail(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr("threx.sources.storage.os.replace", fail)

    with pytest.raises(OSError, match="disk full"):
        LocalFileStorage(tmp_path).save(SHA, CONTENT)
    assert _files(tmp_path) == []


def test_the_storage_folder_comes_from_the_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setenv("THREX_STORAGE_DIR", str(tmp_path))
    get_settings.cache_clear()
    try:
        get_artifact_storage().save(SHA, CONTENT)
    finally:
        get_settings.cache_clear()

    assert (tmp_path / SHA[:2] / SHA).exists()
