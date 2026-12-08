"""USSD endpoints, payment callbacks and order administration."""
import hashlib
import hmac
import json
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import parse_qs

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from .config import Settings, load_settings
from .db import connect, initialize, transaction
from .schemas import PaymentEvent, SimulatePayment, UssdRequest
from .service import handle_ussd, money, process_payment_event

STATIC = Path(__file__).resolve().parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    configuration = settings or load_settings()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        initialize(configuration.db_file)
        yield

    app = FastAPI(
        title="Ogaranya USSD Checkout API",
        version="0.1.0",
        description="USSD orders, payment events and merchant notifications.",
        lifespan=lifespan,
    )
    app.state.settings = configuration
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    def require_admin(x_admin_key: str | None = Header(default=None)) -> None:
        if not x_admin_key or not hmac.compare_digest(x_admin_key, configuration.admin_api_key):
            raise HTTPException(401, "Valid X-Admin-Key required")

    def require_ussd_provider(x_provider_token: str | None = Header(default=None)) -> None:
        if not x_provider_token or not hmac.compare_digest(
            x_provider_token, configuration.ussd_provider_token
        ):
            raise HTTPException(401, "Valid X-Provider-Token required")

    @app.get("/", response_class=HTMLResponse, include_in_schema=False)
    def home() -> str:
        return (STATIC / "index.html").read_text(encoding="utf-8")

    @app.get("/health")
    def health():
        with connect(configuration.db_file) as con:
            con.execute("SELECT 1").fetchone()
        return {"status": "ok", "payment_mode": "sandbox" if configuration.enable_sandbox else "external_adapter_only"}

    @app.get("/api/v1/catalog")
    def catalog():
        with connect(configuration.db_file) as con:
            rows = con.execute(
                "SELECT id, title, unit_kobo, merchant_id FROM products WHERE enabled = 1 ORDER BY id"
            ).fetchall()
        return [
            {**dict(row), "price_display": money(row["unit_kobo"])} for row in rows
        ]

    @app.post("/api/v1/ussd")
    def ussd_customer(payload: UssdRequest):
        # The browser endpoint is for local testing. Live traffic must come
        # through the authenticated USSD provider adapter.
        if not configuration.enable_sandbox:
            raise HTTPException(404, "Browser USSD simulator disabled")
        with transaction(configuration.db_file) as con:
            return handle_ussd(con, payload)

    @app.post(
        "/api/v1/ussd/provider",
        response_class=PlainTextResponse,
        dependencies=[Depends(require_ussd_provider)],
    )
    async def ussd_provider(request: Request):
        """Africa's Talking-like cumulative form text: '', '1', '1*2', '1*2*3'."""
        body = (await request.body()).decode("utf-8", errors="strict")
        fields = parse_qs(body, keep_blank_values=True)
        session_id = fields.get("sessionId", [""])[0]
        msisdn = fields.get("phoneNumber", [""])[0]
        cumulative = fields.get("text", [""])[0]
        steps = cumulative.split("*") if cumulative else []
        if len(steps) > 30:
            raise HTTPException(422, "USSD session exceeded allowed length")
        try:
            payload = UssdRequest(session_id=session_id, msisdn=msisdn, input="")
        except ValueError as exc:
            raise HTTPException(422, "Invalid USSD provider fields") from exc

        with transaction(configuration.db_file) as con:
            existing = con.execute(
                "SELECT provider_path, last_response, msisdn FROM sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            old_steps = json.loads(existing["provider_path"]) if existing else []
            if existing and existing["msisdn"] != msisdn:
                raise HTTPException(409, "USSD phone mismatch")
            if steps == old_steps:
                if existing and existing["last_response"]:
                    result = json.loads(existing["last_response"])
                else:
                    result = handle_ussd(con, payload)
            elif len(steps) == len(old_steps) + 1 and steps[:-1] == old_steps:
                payload = UssdRequest(
                    session_id=session_id, msisdn=msisdn, input=steps[-1],
                    request_id="provider-" + hashlib.sha256(cumulative.encode()).hexdigest(),
                )
                result = handle_ussd(con, payload)
                con.execute(
                    "UPDATE sessions SET provider_path = ? WHERE session_id = ?",
                    (json.dumps(steps), session_id),
                )
            else:
                raise HTTPException(409, "Provider session path out of sync")
        return ("CON " if result["continue_session"] else "END ") + result["message"]

    def verify_signature(raw: bytes, supplied: str | None) -> None:
        expected = hmac.new(
            configuration.payment_webhook_secret.encode(), raw, hashlib.sha256
        ).hexdigest()
        if not supplied or not hmac.compare_digest(expected, supplied.removeprefix("sha256=")):
            raise HTTPException(401, "Invalid payment webhook signature")

    @app.post("/api/v1/payments/webhook")
    async def payment_callback(request: Request, x_payment_signature: str | None = Header(None)):
        raw = await request.body()
        verify_signature(raw, x_payment_signature)
        try:
            payload = PaymentEvent.model_validate_json(raw)
        except ValueError as exc:
            raise HTTPException(422, "Invalid payment event payload") from exc
        with transaction(configuration.db_file) as con:
            return process_payment_event(con, payload)

    @app.post(
        "/api/v1/sandbox/payments/{payment_ref}/simulate",
        dependencies=[Depends(require_admin)],
    )
    def sandbox_payment(payment_ref: str, payload: SimulatePayment):
        if not configuration.enable_sandbox:
            raise HTTPException(404, "Sandbox simulator disabled")
        with transaction(configuration.db_file) as con:
            row = con.execute(
                "SELECT amount_kobo FROM payment_intents WHERE payment_ref = ?", (payment_ref,)
            ).fetchone()
            if not row:
                raise HTTPException(404, "Payment reference not found")
            event = PaymentEvent(
                event_id="evt_" + uuid.uuid4().hex,
                payment_ref=payment_ref,
                amount_kobo=row["amount_kobo"],
                status=payload.status,
            )
            return process_payment_event(con, event)

    @app.get("/api/v1/admin/orders", dependencies=[Depends(require_admin)])
    def orders():
        with connect(configuration.db_file) as con:
            rows = con.execute(
                "SELECT o.id, o.order_ref, o.payment_ref, o.msisdn, o.amount_kobo, "
                "o.status, o.created_at FROM orders o "
                "ORDER BY o.created_at DESC, o.rowid DESC"
            ).fetchall()
            items = con.execute(
                "SELECT oi.order_id, p.id AS product_id, p.title, oi.quantity, "
                "oi.unit_kobo, oi.amount_kobo FROM order_items oi "
                "JOIN products p ON p.id = oi.product_id "
                "ORDER BY oi.rowid"
            ).fetchall()
        grouped = {}
        for item in items:
            grouped.setdefault(item["order_id"], []).append(dict(item))
        return [
            {
                **{key: value for key, value in dict(row).items() if key != "id"},
                "items": grouped.get(row["id"], []),
                "product": ", ".join(item["title"] for item in grouped.get(row["id"], [])),
                "quantity": sum(item["quantity"] for item in grouped.get(row["id"], [])),
                "amount_display": money(row["amount_kobo"]),
            }
            for row in rows
        ]

    @app.get("/api/v1/admin/metrics", dependencies=[Depends(require_admin)])
    def metrics():
        with connect(configuration.db_file) as con:
            statuses = con.execute(
                "SELECT status, COUNT(*) AS count FROM orders GROUP BY status"
            ).fetchall()
            outbox_count = con.execute(
                "SELECT COUNT(*) FROM outbox WHERE delivery_status = 'QUEUED'"
            ).fetchone()[0]
            review_count = con.execute(
                "SELECT COUNT(*) FROM exceptions WHERE status = 'OPEN'"
            ).fetchone()[0]
        counts = {row["status"]: row["count"] for row in statuses}
        return {
            "total_orders": sum(counts.values()),
            "paid": counts.get("PAID", 0),
            "pending": counts.get("PENDING_PAYMENT", 0),
            "payment_failed": counts.get("PAYMENT_FAILED", 0),
            "queued_notifications": outbox_count,
            "open_exceptions": review_count,
        }

    @app.get("/api/v1/admin/outbox", dependencies=[Depends(require_admin)])
    def outbox():
        with connect(configuration.db_file) as con:
            rows = con.execute(
                "SELECT id, recipient, event_kind, message, delivery_status, created_at "
                "FROM outbox ORDER BY id DESC LIMIT 100"
            ).fetchall()
        return [dict(row) for row in rows]

    @app.get("/api/v1/admin/exceptions", dependencies=[Depends(require_admin)])
    def exceptions():
        with connect(configuration.db_file) as con:
            rows = con.execute(
                "SELECT e.id, o.order_ref, e.reason, e.status, e.created_at "
                "FROM exceptions e JOIN orders o ON o.id = e.order_id "
                "ORDER BY e.id DESC LIMIT 100"
            ).fetchall()
        return [dict(row) for row in rows]

    @app.get("/api/v1/admin/payment-events", dependencies=[Depends(require_admin)])
    def payment_events():
        with connect(configuration.db_file) as con:
            rows = con.execute(
                "SELECT event_id, payment_ref, requested_status, processing_result, received_at "
                "FROM payment_events ORDER BY received_at DESC, rowid DESC LIMIT 100"
            ).fetchall()
        return [dict(row) for row in rows]

    return app


# Uvicorn imports this for normal local execution.
app = create_app()
