import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("CONFIG_DIR", str(tmp_path))
    from app import config, db, main
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    db.reset_for_tests(tmp_path / "t.db")
    main.set_backend(None)
    main.app.state.no_scheduler = True
    from fastapi.testclient import TestClient
    with TestClient(main.app) as c:
        c.post("/api/setup/demo")
        yield c
