"""Standalone end-to-end walkthrough using a disposable local database."""
import uuid
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from ogaranya.api import create_app
from ogaranya.config import load_settings


def run() -> None:
    with TemporaryDirectory(prefix="ogaranya-smoke-") as folder:
        settings = replace(load_settings(), db_file=Path(folder) / "temporary.sqlite3")
        with TestClient(create_app(settings)) as client:
            print("\nOGARANYA  |  PAYMENT FLOW CHECK")
            print("=" * 56)
            sid = "smoke_" + uuid.uuid4().hex[:12]
            customer = "+2348012345678"
            for entry in ["", "1", "1", "2", "1"]:
                result = client.post(
                    "/api/v1/ussd",
                    json={"session_id": sid, "msisdn": customer, "input": entry,
                          "request_id": "req_" + uuid.uuid4().hex},
                )
                result.raise_for_status()
                print(f"USSD STATE: {result.json()['state']}")
            order = result.json()
            print(f"ORDER REFERENCE: {order['order_ref']}")
            print(f"PAYMENT REFERENCE: {order['payment_ref']}")
            headers = {"X-Admin-Key": settings.admin_api_key}
            before = client.get("/api/v1/admin/metrics", headers=headers).json()
            assert before["pending"] == 1
            print("ORDER STATUS BEFORE CALLBACK: PENDING_PAYMENT")
            endpoint = f"/api/v1/sandbox/payments/{order['payment_ref']}/simulate"
            first = client.post(endpoint, json={"status": "succeeded"}, headers=headers)
            first.raise_for_status()
            assert first.json()["payment_status"] == "PAID"
            print("SANDBOX PAYMENT EVENT: succeeded")
            print("ORDER STATUS AFTER CALLBACK: PAID")
            notifications = client.get("/api/v1/admin/outbox", headers=headers).json()
            assert len(notifications) == 3
            print(f"OUTBOX ITEMS QUEUED: {len(notifications)}")
            assert all(n["delivery_status"] == "QUEUED" for n in notifications)
            stale = client.post(endpoint, json={"status": "failed"}, headers=headers)
            assert stale.status_code == 200
            assert stale.json()["payment_status"] == "PAID"
            print("STALE FAILURE AFTER SUCCESS: ignored_paid_final")
            metrics = client.get("/api/v1/admin/metrics", headers=headers).json()
            assert metrics["paid"] == 1 and metrics["payment_failed"] == 0
            print("FINAL RESULT: PASS | 1 paid order | no duplicate notifications")
            print("=" * 56)
            print("Payment events were processed in the test database.\n")


if __name__ == "__main__":
    run()
