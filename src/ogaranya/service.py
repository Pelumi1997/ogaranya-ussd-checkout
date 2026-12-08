"""USSD order creation and payment processing."""
import hashlib
import json
import sqlite3
import uuid

from fastapi import HTTPException

from .schemas import PaymentEvent, UssdRequest


def money(kobo: int) -> str:
    return f"NGN {kobo // 100:,}.{kobo % 100:02d}"


def response(session_id: str, message: str, state: str, **extra: str) -> dict:
    return {
        "session_id": session_id,
        "message": message,
        "continue_session": state != "END",
        "state": state,
        **extra,
    }


MAIN = (
    "Welcome to Ogaranya\n"
    "1. Shop products\n"
    "2. Track an order\n"
    "3. View basket\n"
    "0. Exit"
)


MAX_BASKET_ITEMS = 5


def _basket(session: sqlite3.Row) -> list[dict[str, int]]:
    basket = json.loads(session["cart_json"] or "[]")
    if not basket and session["state"] == "CONFIRM" and session["product_id"]:
        # A session saved before basket support was introduced.
        basket = [{"product_id": session["product_id"], "quantity": session["quantity"]}]
    return basket


def _basket_text(con: sqlite3.Connection, basket: list[dict[str, int]]) -> str:
    lines = ["Your basket:"]
    total = 0
    for number, item in enumerate(basket, start=1):
        product = con.execute(
            "SELECT title, unit_kobo FROM products WHERE id = ? AND enabled = 1",
            (item["product_id"],),
        ).fetchone()
        if not product:
            raise HTTPException(409, "An item in the basket is no longer available")
        subtotal = product["unit_kobo"] * item["quantity"]
        total += subtotal
        lines.append(f"{number}. {item['quantity']} x {product['title']} - {money(subtotal)}")
    lines += [
        f"Total: {money(total)}",
        "1. Confirm order",
        "2. Cancel basket",
        "3. Add another item",
        "4. Remove an item",
        "9. Main menu",
    ]
    return "\n".join(lines)


def _catalog(con: sqlite3.Connection) -> str:
    products = con.execute(
        "SELECT id, title, unit_kobo FROM products WHERE enabled = 1 ORDER BY id"
    ).fetchall()
    lines = ["Select an item:"]
    for product in products:
        lines.append(f"{product['id']}. {product['title']} - {money(product['unit_kobo'])}")
    return "\n".join(lines + ["9. Main menu", "0. Exit"])


def _enqueue(
    con: sqlite3.Connection, order_id: str, recipient: str, kind: str, message: str
) -> None:
    con.execute(
        "INSERT OR IGNORE INTO outbox(order_id, recipient, event_kind, message) "
        "VALUES (?, ?, ?, ?)",
        (order_id, recipient, kind, message),
    )


def _new_order(con: sqlite3.Connection, session: sqlite3.Row) -> tuple[str, str]:
    basket = _basket(session)
    if not basket:
        raise HTTPException(409, "Basket is empty")

    lines = []
    merchants = set()
    for item in basket:
        product = con.execute(
            "SELECT * FROM products WHERE id = ? AND enabled = 1", (item["product_id"],)
        ).fetchone()
        if product is None:
            raise HTTPException(409, "An item in the basket is no longer available")
        merchants.add(product["merchant_id"])
        subtotal = product["unit_kobo"] * item["quantity"]
        lines.append((product, item["quantity"], subtotal))
    if len(merchants) != 1:
        raise HTTPException(409, "A basket must contain items from one merchant")

    amount = sum(line[2] for line in lines)
    first, first_quantity, _ = lines[0]
    order_id = uuid.uuid4().hex
    order_ref = "OGA-" + uuid.uuid4().hex[:10].upper()
    payment_ref = "PAY-" + uuid.uuid4().hex[:12].upper()
    con.execute(
        "INSERT INTO orders(id, order_ref, merchant_id, product_id, msisdn, quantity, "
        "amount_kobo, status, payment_ref) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            order_id, order_ref, first["merchant_id"], first["id"],
            session["msisdn"], first_quantity, amount, "PENDING_PAYMENT", payment_ref,
        ),
    )
    for product, quantity, subtotal in lines:
        con.execute(
            "INSERT INTO order_items(order_id, product_id, quantity, unit_kobo, amount_kobo) "
            "VALUES (?, ?, ?, ?, ?)",
            (order_id, product["id"], quantity, product["unit_kobo"], subtotal),
        )
    con.execute(
        "INSERT INTO payment_intents(payment_ref, order_id, amount_kobo, status) "
        "VALUES (?, ?, ?, 'PENDING_PAYMENT')",
        (payment_ref, order_id, amount),
    )
    _enqueue(
        con, order_id, session["msisdn"], "ORDER_CREATED",
        f"Order {order_ref} created for {money(amount)}. Await payment confirmation.",
    )
    return order_ref, payment_ref


def handle_ussd(con: sqlite3.Connection, request: UssdRequest) -> dict:
    """Process one USSD input in a caller-controlled DB transaction."""
    existing = con.execute(
        "SELECT * FROM sessions WHERE session_id = ?", (request.session_id,)
    ).fetchone()
    if existing is None:
        con.execute(
            "INSERT INTO sessions(session_id, msisdn, state, last_response) "
            "VALUES (?, ?, 'MAIN', '')",
            (request.session_id, request.msisdn),
        )
        existing = con.execute(
            "SELECT * FROM sessions WHERE session_id = ?", (request.session_id,)
        ).fetchone()
    elif existing["msisdn"] != request.msisdn:
        raise HTTPException(409, "This session belongs to another mobile number")

    if request.request_id:
        cached = con.execute(
            "SELECT response_json FROM session_requests WHERE session_id = ? AND request_id = ?",
            (request.session_id, request.request_id),
        ).fetchone()
        if cached:
            return json.loads(cached["response_json"])

    state = existing["state"]
    value = request.input.strip()
    new_product_id = existing["product_id"]
    new_quantity = existing["quantity"]
    basket = _basket(existing)
    extra: dict[str, str] = {}

    if state == "END":
        result = json.loads(existing["last_response"])
    else:
        if value == "0":
            state, message = "END", "Thank you for using Ogaranya."
        elif value in ("00", "menu") or (value == "9" and state != "QUANTITY"):
            if value == "00" and state in ("CATALOG", "REMOVE_ITEM") and basket:
                state, message = "CONFIRM", _basket_text(con, basket)
            else:
                state, message = "MAIN", MAIN
        elif value == "":
            if existing["last_response"]:
                result = json.loads(existing["last_response"])
                return _cache(con, request, result)
            state, message = "MAIN", MAIN
        elif state == "MAIN":
            if value == "1":
                state, message = "CATALOG", _catalog(con)
            elif value == "2":
                state, message = "TRACK", "Enter your order reference (e.g. OGA-XXXXXXXXXX):\n9. Main menu"
            elif value == "3":
                if basket:
                    state, message = "CONFIRM", _basket_text(con, basket)
                else:
                    message = "Your basket is empty.\n" + MAIN
            else:
                message = "Invalid choice.\n" + MAIN
        elif state == "CATALOG":
            product = con.execute(
                "SELECT id, title FROM products WHERE enabled = 1 AND id = ?",
                (int(value) if value.isdigit() else -1,),
            ).fetchone()
            if product:
                if len(basket) >= MAX_BASKET_ITEMS and all(
                    item["product_id"] != product["id"] for item in basket
                ):
                    message = "Basket is full. Enter 00 to review it.\n" + _catalog(con)
                else:
                    new_product_id = product["id"]
                    state, message = "QUANTITY", f"{product['title']}\nEnter quantity (1-20):\n00. Main menu\n0. Exit"
            else:
                message = "Invalid item.\n" + _catalog(con)
        elif state == "QUANTITY":
            if value.isdigit() and 1 <= int(value) <= 20:
                new_quantity = int(value)
                product = con.execute(
                    "SELECT title, unit_kobo FROM products WHERE id = ?", (new_product_id,)
                ).fetchone()
                if not product:
                    raise HTTPException(409, "Product unavailable")
                previous = next(
                    (item for item in basket if item["product_id"] == new_product_id), None
                )
                if previous and previous["quantity"] + new_quantity > 20:
                    message = "Maximum 20 units per product. Enter a smaller quantity."
                else:
                    if previous:
                        previous["quantity"] += new_quantity
                    else:
                        basket.append({"product_id": new_product_id, "quantity": new_quantity})
                    state, message = "CONFIRM", _basket_text(con, basket)
            else:
                message = "Quantity must be 1-20.\nEnter quantity (1-20):\n00. Main menu\n0. Exit"
        elif state == "CONFIRM":
            if value == "1":
                order_ref, payment_ref = _new_order(con, existing)
                state = "END"
                message = (
                    f"Order {order_ref} received.\n"
                    f"Payment request: {payment_ref}\n"
                    "Payment pending. Confirmation follows after verified payment."
                )
                extra = {"order_ref": order_ref, "payment_ref": payment_ref}
            elif value == "2":
                state, message = "MAIN", "Order cancelled.\n" + MAIN
                new_product_id, new_quantity = None, None
                basket = []
            elif value == "3":
                if len(basket) >= MAX_BASKET_ITEMS:
                    message = "Basket is full.\n" + _basket_text(con, basket)
                else:
                    state, message = "CATALOG", _catalog(con) + "\n00. View basket"
            elif value == "4":
                state, message = "REMOVE_ITEM", _basket_text(con, basket) + "\nEnter item number to remove:"
            else:
                message = "Choose 1 to confirm, 2 to cancel, 3 to add or 4 to remove."
        elif state == "REMOVE_ITEM":
            number = int(value) if value.isdigit() else 0
            if 1 <= number <= len(basket):
                basket.pop(number - 1)
                if basket:
                    state, message = "CONFIRM", _basket_text(con, basket)
                else:
                    state, message = "MAIN", "Basket is now empty.\n" + MAIN
            else:
                message = "Enter an item number from your basket, or 00 to go back."
        elif state == "TRACK":
            order = con.execute(
                "SELECT order_ref, amount_kobo, status FROM orders "
                "WHERE UPPER(order_ref) = ? AND msisdn = ?",
                (value.upper(), request.msisdn),
            ).fetchone()
            state = "END"
            message = (
                f"Order {order['order_ref']}\nTotal: {money(order['amount_kobo'])}"
                f"\nStatus: {order['status']}"
                if order else "No matching order for this phone number."
            )
        else:
            raise HTTPException(409, f"Unsupported session state: {state}")
        result = response(request.session_id, message, state, **extra)
        con.execute(
            "UPDATE sessions SET state = ?, product_id = ?, quantity = ?, cart_json = ?, "
            "last_response = ?, updated_at = CURRENT_TIMESTAMP WHERE session_id = ?",
            (state, new_product_id, new_quantity, json.dumps(basket),
             json.dumps(result), request.session_id),
        )
    return _cache(con, request, result)


def _cache(con: sqlite3.Connection, request: UssdRequest, result: dict) -> dict:
    if request.request_id:
        con.execute(
            "INSERT INTO session_requests(session_id, request_id, response_json) "
            "VALUES (?, ?, ?)",
            (request.session_id, request.request_id, json.dumps(result)),
        )
    return result


def process_payment_event(con: sqlite3.Connection, event: PaymentEvent) -> dict:
    """Idempotent payment updates, with no regression after a paid event."""
    digest = hashlib.sha256(event.model_dump_json().encode()).hexdigest()
    previous = con.execute(
        "SELECT payload_hash, processing_result FROM payment_events WHERE event_id = ?",
        (event.event_id,),
    ).fetchone()
    if previous:
        if previous["payload_hash"] != digest:
            raise HTTPException(409, "Event ID already used with different content")
        record = con.execute(
            "SELECT status FROM payment_intents WHERE payment_ref = ?", (event.payment_ref,)
        ).fetchone()
        return {"result": "duplicate", "payment_status": record["status"]}

    payment = con.execute(
        "SELECT i.payment_ref, i.amount_kobo, i.status, o.id AS order_id, o.order_ref, "
        "o.msisdn, o.merchant_id FROM payment_intents i "
        "JOIN orders o ON o.id = i.order_id WHERE i.payment_ref = ?",
        (event.payment_ref,),
    ).fetchone()
    if payment is None:
        raise HTTPException(404, "Payment reference not found")
    if payment["amount_kobo"] != event.amount_kobo:
        raise HTTPException(422, "Payment amount does not match order")

    status = payment["status"]
    if event.status == "pending":
        result = "pending_recorded"
    elif status == "PAID":
        result = "ignored_paid_final"
    elif event.status == "failed" and status == "PAYMENT_FAILED":
        result = "ignored_already_failed"
    else:
        target = "PAID" if event.status == "succeeded" else "PAYMENT_FAILED"
        con.execute(
            "UPDATE payment_intents SET status = ?, updated_at = CURRENT_TIMESTAMP "
            "WHERE payment_ref = ?", (target, event.payment_ref),
        )
        con.execute(
            "UPDATE orders SET status = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
            (target, payment["order_id"]),
        )
        if target == "PAID":
            # Do not send an old failure notice after the payment clears.
            con.execute(
                "UPDATE outbox SET delivery_status = 'CANCELLED' "
                "WHERE order_id = ? AND event_kind = 'PAYMENT_FAILED' "
                "AND delivery_status = 'QUEUED'",
                (payment["order_id"],),
            )
            merchant = con.execute(
                "SELECT notification_msisdn FROM merchants WHERE id = ?",
                (payment["merchant_id"],),
            ).fetchone()
            _enqueue(
                con, payment["order_id"], payment["msisdn"], "PAYMENT_CONFIRMED",
                f"Payment verified for {payment['order_ref']}. Thank you for your order.",
            )
            _enqueue(
                con, payment["order_id"], merchant["notification_msisdn"],
                "MERCHANT_PAID_ORDER", f"Paid order {payment['order_ref']} is ready for fulfilment.",
            )
            con.execute(
                "UPDATE exceptions SET status = 'RESOLVED' WHERE order_id = ?",
                (payment["order_id"],),
            )
        else:
            _enqueue(
                con, payment["order_id"], payment["msisdn"], "PAYMENT_FAILED",
                f"Payment failed for {payment['order_ref']}. Contact support to retry securely.",
            )
            con.execute(
                "INSERT OR IGNORE INTO exceptions(order_id, reason) VALUES (?, ?)",
                (payment["order_id"], "Payment failed; manual review may be required"),
            )
        status = target
        result = "updated"
    con.execute(
        "INSERT INTO payment_events(event_id, payment_ref, payload_hash, requested_status, "
        "processing_result) VALUES (?, ?, ?, ?, ?)",
        (event.event_id, event.payment_ref, digest, event.status, result),
    )
    return {"result": result, "payment_status": status, "payment_ref": event.payment_ref}
