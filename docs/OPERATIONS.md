# Running and checking orders

Start the API with:

```bash
source .venv/bin/activate
python -m uvicorn ogaranya.api:app --host 127.0.0.1 --port 8010 --reload
```

Open `http://127.0.0.1:8010`.

## Order check

Create an order from the USSD menu with `1`, `1`, `2`, `1`. To add another item before checkout, choose `3` at the basket, select the next product and its quantity, then confirm with `1`. Choose `4` to remove an item. Quantity `9` is valid; enter `00` to return to the menu while choosing a quantity. Enter your admin key and press **Load orders**. The new order should appear as pending. Use **Mark paid** for a successful payment or **Mark failed** to check how payment errors are handled.

Once an order is paid, the test controls are hidden because late failed events must not reverse a confirmed payment.

The Messages area shows the queued customer and merchant notices. The Payment issues area shows failed payments and their review status.

## Local configuration

`python scripts/setup_local.py` creates `.env` with random credentials. Do not share it. The admin key is read from this file; it is not your Ogaranya website password.

Local order data is stored in `data/ogaranya.sqlite3`. Stop the server and remove that file if you need to reset the test records. The database is recreated on startup. The files under `data/` are not included in Git.

## Checks

```bash
python -m pytest -q
python -m ruff check .
python scripts/smoke_test.py
```

The test payment buttons do not move money. The message queue does not send SMS without a separate delivery integration.
