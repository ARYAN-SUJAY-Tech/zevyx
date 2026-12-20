import base64
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import licensing
from app.core.config import Settings
from app.main import create_app

# The suite never uses the real signing key: the product's public key is
# replaced for the test process only.
SIGNING_KEY = Ed25519PrivateKey.generate()
licensing.PUBLIC_KEY = base64.b64encode(SIGNING_KEY.public_key().public_bytes_raw()).decode()


def license_key(*, agents=None, days=365, key=SIGNING_KEY, **claims) -> str:
    payload = {
        "iss": licensing.ISSUER,
        "aud": licensing.AUDIENCE,
        "jti": f"lic-{uuid.uuid4().hex[:8]}",
        "sub": "Test Company",
        "plan": "business",
        "agents": agents,
        "exp": int((datetime.now(UTC) + timedelta(days=days)).timestamp()),
        **claims,
    }
    return licensing.KEY_PREFIX + jwt.encode(payload, key, algorithm="EdDSA")


class UnavailableDatabase:
    async def dispose(self) -> None:
        return None

    def connect(self):
        @asynccontextmanager
        async def connection():
            raise RuntimeError("simulated database outage")
            yield  # pragma: no cover

        return connection()


@pytest.fixture
def test_settings() -> Settings:
    return Settings(
        app_env="test",
        log_level="CRITICAL",
        database_url="postgresql+asyncpg://test:test@127.0.0.1:1/test",
    )


@pytest.fixture
def client(test_settings: Settings, monkeypatch: pytest.MonkeyPatch):
    import app.main as main_module

    def fake_resources(settings: Settings):
        return UnavailableDatabase(), None

    monkeypatch.setattr(main_module, "create_database_resources", fake_resources)
    application = create_app(test_settings)

    @application.get("/test-error")
    async def test_error_route():
        raise RuntimeError("sensitive database connection detail")

    with TestClient(application) as test_client:
        yield test_client
