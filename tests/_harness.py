"""Shared isolated TestClient harness (FastMCP session manager runs once per process)."""
import atexit
import os
import tempfile
from pathlib import Path

from fastapi.testclient import TestClient

from twiggy.main import app

_folder = None
_client = None


def get_client() -> TestClient:
    global _folder, _client
    if _client is not None:
        return _client
    _folder = tempfile.TemporaryDirectory()
    os.environ["TWIGGY_DB"] = str(Path(_folder.name) / "test.db")
    os.environ["MODEL_KEY"] = ""
    os.environ["MODEL_URL"] = ""
    os.environ["MODEL_NAME"] = ""
    _client = TestClient(app, base_url="http://127.0.0.1:8000").__enter__()

    def _cleanup():
        global _folder, _client
        if _client is not None:
            _client.__exit__(None, None, None)
            _client = None
        if _folder is not None:
            _folder.cleanup()
            _folder = None

    atexit.register(_cleanup)
    return _client
