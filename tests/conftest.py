import os
import tempfile

os.environ["FREEVOX_DATA"] = tempfile.mkdtemp(prefix="freevox-test-")
os.environ.setdefault("FREEVOX_THREADS", "2")
os.environ["FREEVOX_SMTP_HOST"] = ""  # ignore any .env in the project folder

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, main, models  # noqa: E402


def pytest_collection_modifyitems(items):
    if models.missing():
        for i in items:
            if "real_models" in i.keywords:
                i.add_marker(pytest.mark.skip(reason="models not downloaded: python -m app.models"))


@pytest.fixture(scope="session")
def app():
    with TestClient(main.app) as c:
        yield c


def _account(email):
    auth._attempts.clear()
    c = TestClient(main.app)
    assert c.post("/api/auth/signup", json={"email": email, "password": "correct horse"}).status_code == 200
    return c


@pytest.fixture(scope="session")
def ana(app):
    return _account("ana@example.com")


@pytest.fixture(scope="session")
def ben(app):
    return _account("ben@example.com")
