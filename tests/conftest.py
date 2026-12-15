"""Test setup: a throwaway SQLite database and log file, configured before the app is imported."""
import os
import sys
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_tmp = tempfile.mkdtemp(prefix="agora-webhooks-test-")
os.environ.update({
    "DATABASE_URL": f"sqlite:///{_tmp}/test.db",
    "LOG_FILE": f"{_tmp}/test.log",
    "LOG_LEVEL": "WARNING",
    "NCS_SECRET": "",
    "NCS_SECRETS": "",
    "DASHBOARD_USERNAME": "",
    "DASHBOARD_PASSWORD": "",
})
os.chdir(ROOT)  # templates/ and static/ are resolved relative to the working directory
sys.path.insert(0, ROOT)


@pytest.fixture(scope="session")
def client():
    from fastapi.testclient import TestClient
    import main
    with TestClient(main.app) as c:
        yield c
