from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))


def tree_digest(folder: Path) -> dict[str, tuple[str, int]]:
    """Отпечаток папки: для каждого файла SHA-256 и время изменения."""
    result = {}
    for path in sorted(folder.rglob("*")):
        if path.is_file():
            result[path.relative_to(folder).as_posix()] = (
                hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mtime_ns)
    return result


@pytest.fixture(scope="session")
def samples(tmp_path_factory) -> Path:
    from make_samples import make_samples

    folder = tmp_path_factory.mktemp("samples")
    make_samples(folder)
    return folder
