"""File storage behind a small interface (architecture.md section 9).

Files are stored under their SHA-256, so identical bytes are written only once.
"""

import os
import tempfile
from pathlib import Path
from typing import Protocol

from threx.core.config import get_settings


class ArtifactStorage(Protocol):
    def save(self, sha256: str, content: bytes) -> str:
        """Store the bytes and return their storage URI. Safe to call again."""
        ...


class LocalFileStorage:
    """Stores files in a local folder, as `<root>/<first 2 hex>/<sha256>`.

    The URI (`local:<first 2 hex>/<sha256>`) is relative to the root, so the
    folder can be moved without changing any database row.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    def save(self, sha256: str, content: bytes) -> str:
        relative = f"{sha256[:2]}/{sha256}"
        target = self.root / relative
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            # Write to a temporary file first, so a crash never leaves a partial
            # file under the final name.
            handle, temporary = tempfile.mkstemp(dir=target.parent, suffix=".tmp")
            try:
                with os.fdopen(handle, "wb") as file:
                    file.write(content)
                os.replace(temporary, target)
            finally:
                Path(temporary).unlink(missing_ok=True)
        return f"local:{relative}"


def get_artifact_storage() -> ArtifactStorage:
    return LocalFileStorage(get_settings().storage_dir)
