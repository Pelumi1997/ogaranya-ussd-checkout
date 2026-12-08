import hashlib
import hmac
import json


def _signed(client, settings, payload):
    raw=json.dumps(payload, separators=(',',':')).encode()
    signature=hmac.new(settings.payment_webhook_secret.encode(),raw,hashlib.sha256).hexdigest()
    return client.post('/api/v1/payments/webhook',content=raw,headers={
        'Content-Type':'application/json','X-Payment-Signature':'sha256='+signature
    })


def test_admin_and_signature_are_required(client, shop):
    shop()
    assert client.get('/api/v1/admin/orders').status_code==401
    assert client.get('/api/v1/admin/orders',headers={'X-Admin-Key':'wrong'}).status_code==401
    assert client.post('/api/v1/payments/webhook',json={}).status_code==401


def test_signed_webhook_pays_order_and_queues_messages(client, shop, admin_headers, settings):
    order=shop()[-1]
    payload={'event_id':'evt_0001','payment_ref':order['payment_ref'],'amount_kobo':1500000,'status':'succeeded'}
    response=_signed(client,settings,payload)
    assert response.status_code==200, response.text
    assert response.json()['payment_status']=='PAID'
    metrics=client.get('/api/v1/admin/metrics',headers=admin_headers).json()
    assert metrics['total_orders']==1
    assert metrics['paid']==1
    queued=client.get('/api/v1/admin/outbox',headers=admin_headers).json()
    assert {x['event_kind'] for x in queued}=={'ORDER_CREATED','PAYMENT_CONFIRMED','MERCHANT_PAID_ORDER'}
    assert all(x['delivery_status']=='QUEUED' for x in queued)


def test_duplicate_webhook_is_idempotent(client, shop, admin_headers, settings):
    order=shop()[-1]
    payload={'event_id':'evt_0002','payment_ref':order['payment_ref'],'amount_kobo':1500000,'status':'succeeded'}
    assert _signed(client,settings,payload).json()['result']=='updated'
    assert _signed(client,settings,payload).json()['result']=='duplicate'
    assert len(client.get('/api/v1/admin/outbox',headers=admin_headers).json())==3
    payload['status']='failed'
    assert _signed(client,settings,payload).status_code==409


def test_mismatched_amount_rejected(client, shop, settings, admin_headers):
    order=shop()[-1]
    event={'event_id':'evt_amount','payment_ref':order['payment_ref'],'amount_kobo':99,'status':'succeeded'}
    assert _signed(client,settings,event).status_code==422
    assert client.get('/api/v1/admin/metrics',headers=admin_headers).json()['paid']==0


def test_failed_payment_opens_exception_then_success_resolves(client, shop, settings, admin_headers):
    order=shop()[-1]
    def event(event_id,status):
        return _signed(client,settings,{'event_id':event_id,'payment_ref':order['payment_ref'],'amount_kobo':1500000,'status':status})
    assert event('evt_failed','failed').json()['payment_status']=='PAYMENT_FAILED'
    assert client.get('/api/v1/admin/metrics',headers=admin_headers).json()['open_exceptions']==1
    assert event('evt_success','succeeded').json()['payment_status']=='PAID'
    assert client.get('/api/v1/admin/metrics',headers=admin_headers).json()['open_exceptions']==0
    assert client.get('/api/v1/admin/exceptions',headers=admin_headers).json()[0]['status']=='RESOLVED'
    assert event('evt_late_failed','failed').json()['result']=='ignored_paid_final'
    assert client.get('/api/v1/admin/metrics',headers=admin_headers).json()['paid']==1


def test_pending_event_does_not_complete_payment(client, shop, settings):
    order=shop()[-1]
    event={'event_id':'evt_pending','payment_ref':order['payment_ref'],'amount_kobo':1500000,'status':'pending'}
    assert _signed(client,settings,event).json()['result']=='pending_recorded'


def test_admin_sandbox_simulator(client, shop, admin_headers):
    order=shop()[-1]
    r=client.post('/api/v1/sandbox/payments/'+order['payment_ref']+'/simulate',json={'status':'succeeded'},headers=admin_headers)
    assert r.status_code==200
    assert r.json()['payment_status']=='PAID'


def test_disable_sandbox(client, settings, shop, admin_headers):
    from dataclasses import replace

    from fastapi.testclient import TestClient

    from ogaranya.api import create_app
    shop()
    with TestClient(create_app(replace(settings, enable_sandbox=False))) as other:
        r=other.post('/api/v1/sandbox/payments/anything/simulate',json={'status':'succeeded'},headers=admin_headers)
        assert r.status_code==404


def test_unsigned_and_tampered_payload_rejected(client, shop, settings):
    ref=shop()[-1]['payment_ref']
    body=json.dumps({'event_id':'evt_sec','payment_ref':ref,'amount_kobo':1500000,'status':'succeeded'}).encode()
    wrong=hmac.new(settings.payment_webhook_secret.encode(),body,hashlib.sha256).hexdigest()
    corrupted=body.replace(b'1500000',b'1500001')
    r=client.post('/api/v1/payments/webhook',content=corrupted,headers={'X-Payment-Signature':wrong})
    assert r.status_code==401


def test_sandbox_failure_then_success_is_final(client, shop, admin_headers):
    order = shop()[-1]
    endpoint = '/api/v1/sandbox/payments/' + order['payment_ref'] + '/simulate'

    def simulate(status):
        result = client.post(endpoint, json={'status': status}, headers=admin_headers)
        assert result.status_code == 200, result.text
        return result.json()

    assert simulate('failed')['payment_status'] == 'PAYMENT_FAILED'
    assert client.get('/api/v1/admin/metrics', headers=admin_headers).json()['open_exceptions'] == 1
    assert simulate('succeeded')['payment_status'] == 'PAID'
    assert simulate('failed')['result'] == 'ignored_paid_final'

    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert orders[0]['status'] == 'PAID'
    metrics = client.get('/api/v1/admin/metrics', headers=admin_headers).json()
    assert metrics['paid'] == 1
    assert metrics['open_exceptions'] == 0
    events = client.get('/api/v1/admin/payment-events', headers=admin_headers).json()
    assert any(event['processing_result'] == 'ignored_paid_final' for event in events)
    outbox = client.get('/api/v1/admin/outbox', headers=admin_headers).json()
    assert len(outbox) == 4
    failed_notice = next(item for item in outbox if item['event_kind'] == 'PAYMENT_FAILED')
    assert failed_notice['delivery_status'] == 'CANCELLED'
    assert all(item['delivery_status'] == 'QUEUED' for item in outbox
               if item['event_kind'] != 'PAYMENT_FAILED')
