import os
import tempfile

# paths.py resolves the data folder at import, so point it somewhere harmless first
os.environ["MAGNUM_HOME"] = tempfile.mkdtemp(prefix="magnum-tests-")

import pytest

from magnum import paths
from magnum.config import Config
from magnum.store import Store


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A fresh data folder for one test."""
    monkeypatch.setattr(paths, "DATA", tmp_path)
    monkeypatch.setattr(paths, "CONFIG_FILE", tmp_path / "config.json")
    monkeypatch.setattr(paths, "DB_FILE", tmp_path / "magnum.db")
    for name in ("templates", "research", "photos", "sites", "bin"):
        monkeypatch.setattr(paths, name.upper(), tmp_path / name)
    paths.ensure_dirs()
    return tmp_path


@pytest.fixture
def store(home):
    db = Store(home / "magnum.db")
    yield db
    db.close()


@pytest.fixture
def config():
    return Config(configured=True)
