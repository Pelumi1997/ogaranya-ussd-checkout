# ruff: noqa: E402
import os
from pathlib import Path

# Safe test-only secrets to let the global ASGI app import before fixtures run.
os.environ.setdefault("ADMIN_API_KEY", "test-admin-key-not-for-production-12345")
os.environ.setdefault("PAYMENT_WEBHOOK_SECRET", "test-payment-secret-not-for-production-12345")
os.environ.setdefault("USSD_PROVIDER_TOKEN", "test-provider-token-not-for-production-12345")

import pytest
from fastapi.testclient import TestClient

from ogaranya.api import create_app
from ogaranya.config import Settings


@pytest.fixture
def settings(tmp_path: Path):
    return Settings(
        admin_api_key="test-admin-key-not-for-production-12345",
        payment_webhook_secret="test-payment-secret-not-for-production-12345",
        ussd_provider_token="test-provider-token-not-for-production-12345",
        db_file=tmp_path / "app.sqlite3",
        enable_sandbox=True,
    )


@pytest.fixture
def client(settings):
    with TestClient(create_app(settings)) as api:
        yield api


@pytest.fixture
def admin_headers(settings):
    return {"X-Admin-Key": settings.admin_api_key}


@pytest.fixture
def shop(client):
    def process(session="sid_demo_1", phone="+2348012345678", inputs=("", "1", "1", "2", "1")):
        results = []
        for index, user_input in enumerate(inputs):
            res = client.post(
                "/api/v1/ussd",
                json={"session_id": session, "msisdn": phone, "input": user_input, "request_id": f"step_{index}_{session}"},
            )
            assert res.status_code == 200, res.text
            results.append(res.json())
        return results
    return process
