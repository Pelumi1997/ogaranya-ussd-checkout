import hashlib
import hmac
import json
from dataclasses import replace

from fastapi.testclient import TestClient

from ogaranya.api import create_app
from ogaranya.db import connect


def _shop(client, values, sid='multi_123'):
    outputs = []
    for i, value in enumerate(values):
        r = client.post('/api/v1/ussd', json={
            'session_id': sid,
            'msisdn': '+2348012345678',
            'input': value,
            'request_id': f'{sid}_{i}_req',
        })
        assert r.status_code == 200, r.text
        outputs.append(r.json())
    return outputs


def _signed(client, secret, order, event_id, status, amount):
    payload = {'event_id': event_id, 'payment_ref': order['payment_ref'],
               'amount_kobo': amount, 'status': status}
    raw = json.dumps(payload, separators=(',', ':')).encode()
    signature = hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
    return client.post('/api/v1/payments/webhook', content=raw,
                       headers={'Content-Type': 'application/json',
                                'X-Payment-Signature': 'sha256=' + signature})


def test_multiple_distinct_products_share_one_order_and_one_payment(client, admin_headers):
    # 2 rice, then 3 palm oil, then checkout.
    flow = _shop(client, ['', '1', '1', '2', '3', '2', '3', '1'])
    assert flow[3]['state'] == 'CONFIRM'
    assert flow[4]['state'] == 'CATALOG'
    assert '2 x Rice, 2kg' in flow[6]['message']
    assert '3 x Palm oil, 1L' in flow[6]['message']
    assert 'NGN 27,600.00' in flow[6]['message']
    assert flow[7]['state'] == 'END'
    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert len(orders) == 1
    assert orders[0]['amount_kobo'] == 2760000
    assert orders[0]['quantity'] == 5
    assert [(item['product_id'], item['quantity']) for item in orders[0]['items']] == [(1, 2), (2, 3)]
    assert len(client.get('/api/v1/admin/outbox', headers=admin_headers).json()) == 1


def test_basket_remove_then_checkout(client, admin_headers):
    # 9 is a valid quantity, then a second product is added.
    flow = _shop(client, ['', '1', '1', '9', '3', '3', '2', '4', '1', '1'], sid='remove_123')
    assert flow[3]['state'] == 'CONFIRM'
    assert flow[7]['state'] == 'REMOVE_ITEM'
    assert flow[8]['state'] == 'CONFIRM'
    assert 'Rice, 2kg' not in flow[8]['message']
    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert len(orders) == 1
    assert orders[0]['amount_kobo'] == 620000
    assert len(orders[0]['items']) == 1
    assert orders[0]['items'][0]['title'] == 'Beans, 1kg'


def test_adding_product_twice_merges_quantity(client, admin_headers):
    _shop(client, ['', '1', '1', '2', '3', '1', '3', '1'], sid='merge_123')
    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert len(orders) == 1
    assert orders[0]['amount_kobo'] == 3750000
    assert len(orders[0]['items']) == 1
    assert orders[0]['items'][0]['quantity'] == 5


def test_basket_can_be_cancelled_without_making_order(client, admin_headers):
    flow = _shop(client, ['', '1', '1', '9', '2', '3'], sid='cancel_123')
    assert flow[4]['state'] == 'MAIN'
    assert 'empty' in flow[5]['message']
    assert client.get('/api/v1/admin/orders', headers=admin_headers).json() == []


def test_basket_payment_security_duplicates_and_outbox(client, settings, admin_headers):
    order = _shop(client, ['', '1', '1', '2', '3', '2', '3', '1'], sid='paymulti_123')[-1]
    wrong = _signed(client, settings.payment_webhook_secret, order, 'wrong_sum', 'succeeded', 99)
    assert wrong.status_code == 422
    failed = _signed(client, settings.payment_webhook_secret, order, 'multi_failed', 'failed', 2760000)
    assert failed.status_code == 200
    assert failed.json()['payment_status'] == 'PAYMENT_FAILED'
    paid = _signed(client, settings.payment_webhook_secret, order, 'multi_paid', 'succeeded', 2760000)
    assert paid.status_code == 200 and paid.json()['payment_status'] == 'PAID'
    duplicate = _signed(client, settings.payment_webhook_secret, order, 'multi_paid', 'succeeded', 2760000)
    assert duplicate.json()['result'] == 'duplicate'
    late = _signed(client, settings.payment_webhook_secret, order, 'multi_failed_late', 'failed', 2760000)
    assert late.json()['result'] == 'ignored_paid_final'
    assert _signed(client, settings.payment_webhook_secret, order, 'multi_paid', 'failed', 2760000).status_code == 409

    outbox = client.get('/api/v1/admin/outbox', headers=admin_headers).json()
    assert len(outbox) == 4  # one order message, one cancelled failure, two success messages
    states = {item['event_kind']: item['delivery_status'] for item in outbox}
    assert states == {
        'ORDER_CREATED': 'QUEUED', 'PAYMENT_FAILED': 'CANCELLED',
        'PAYMENT_CONFIRMED': 'QUEUED', 'MERCHANT_PAID_ORDER': 'QUEUED'
    }
    metrics = client.get('/api/v1/admin/metrics', headers=admin_headers).json()
    assert metrics['paid'] == 1 and metrics['open_exceptions'] == 0
    assert metrics['queued_notifications'] == 3  # excludes the cancelled failure notice


def test_live_mode_does_not_expose_browser_order_endpoint(client, settings):
    live = replace(settings, enable_sandbox=False)
    with TestClient(create_app(live)) as api:
        response = api.post('/api/v1/ussd', json={
            'session_id': 'testlive', 'msisdn': '+2348012345678', 'input': ''
        })
        assert response.status_code == 404
        # The provider endpoint still authenticates requests in live mode.
        assert api.post('/api/v1/ussd/provider', data={
            'sessionId': 'testlive', 'phoneNumber': '+2348012345678', 'text': ''
        }).status_code == 401


def test_legacy_order_item_migration(tmp_path):
    # Start with the older schema, then verify a pre-existing order gets an item row.
    import sqlite3

    from ogaranya.db import SCHEMA, initialize
    path = tmp_path / 'previous.sqlite3'
    old_schema = SCHEMA.replace("    cart_json TEXT NOT NULL DEFAULT '[]',\n", '')
    beginning = old_schema.index('CREATE TABLE IF NOT EXISTS order_items (')
    ending = old_schema.index('CREATE TABLE IF NOT EXISTS payment_intents (', beginning)
    old_schema = old_schema[:beginning] + old_schema[ending:]
    with sqlite3.connect(path) as con:
        con.executescript(old_schema)
        con.execute("INSERT INTO merchants VALUES ('m', 'Merchant', '2348000000000')")
        con.execute("INSERT INTO products(id, merchant_id, title, unit_kobo, enabled) VALUES (1,'m','Rice',750000,1)")
        con.execute("INSERT INTO orders(id, order_ref, merchant_id, product_id, msisdn, quantity, amount_kobo, status, payment_ref) VALUES ('order1','OGA-EXAMPLE','m',1,'2348012345678',2,1500000,'PAID','PAY-EXAMPLE')")
    initialize(path)
    with connect(path) as con:
        old_order = con.execute('SELECT quantity, unit_kobo FROM order_items WHERE order_id = ?', ('order1',)).fetchone()
        assert (old_order['quantity'], old_order['unit_kobo']) == (2, 750000)
        assert 'cart_json' in {r['name'] for r in con.execute('PRAGMA table_info(sessions)')}


def test_provider_multi_item_checkout_and_retry(client, settings, admin_headers):
    headers = {'X-Provider-Token': settings.ussd_provider_token}
    base = {'sessionId': 'provider_multi_basket', 'phoneNumber': '+2348012345678'}
    cumulative = ['', '1', '1*1', '1*1*9', '1*1*9*3', '1*1*9*3*3',
                  '1*1*9*3*3*2', '1*1*9*3*3*2*1']
    replies = []
    for text in cumulative:
        res = client.post('/api/v1/ussd/provider', headers=headers, data={**base, 'text': text})
        assert res.status_code == 200, res.text
        replies.append(res.text)
    assert replies[-1].startswith('END Order OGA-')
    assert '9 x Rice, 2kg' in replies[-2]
    assert '2 x Beans, 1kg' in replies[-2]
    assert 'NGN 73,700.00' in replies[-2]
    assert client.post('/api/v1/ussd/provider', headers=headers, data={**base, 'text': cumulative[-1]}).text == replies[-1]
    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert len(orders) == 1 and orders[0]['amount_kobo'] == 7370000
    assert len(orders[0]['items']) == 2


def test_invalid_webhook_signature_does_not_change_multi_item_order(client, settings, admin_headers):
    order = _shop(client, ['', '1', '1', '2', '3', '2', '3', '1'], sid='unsigned_multi')[-1]
    data = json.dumps({'event_id': 'evt_bad_multi', 'payment_ref': order['payment_ref'],
                       'amount_kobo': 2760000, 'status': 'succeeded'}).encode()
    result = client.post('/api/v1/payments/webhook', content=data,
                         headers={'X-Payment-Signature': 'sha256=' + ('0' * 64)})
    assert result.status_code == 401
    assert client.get('/api/v1/admin/orders', headers=admin_headers).json()[0]['status'] == 'PENDING_PAYMENT'
