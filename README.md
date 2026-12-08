# ogaranya-ussd-checkout

A Python and FastAPI service for USSD shopping, order tracking and payment processing. It handles multi-product baskets, payment callbacks, failed payment recovery and customer and merchant notification queues using SQLite.

## Requirements

Python 3.10 or later.

## Run

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python scripts/setup_local.py
python -m uvicorn ogaranya.api:app --host 127.0.0.1 --port 8010 --reload
```

If `.env` already exists, skip `setup_local.py` to retain your configuration.

Open http://127.0.0.1:8010 for the USSD simulator or http://127.0.0.1:8010/docs for the API documentation.

## Tests

```bash
python -m pytest -q
python scripts/smoke_test.py
```

Payments are simulated and notifications are queued, not sent by SMS. Keep `.env` and local database files private.
