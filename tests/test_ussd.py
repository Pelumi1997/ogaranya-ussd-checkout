def test_health(client):
    assert client.get('/health').json()['status'] == 'ok'


def test_catalog_prices(client):
    p = client.get('/api/v1/catalog').json()
    assert len(p) == 3
    assert p[0]['price_display'] == 'NGN 7,500.00'


def test_checkout_creates_unique_order_and_pending_payment(client, shop, admin_headers):
    flow = shop()
    assert flow[0]['state'] == 'MAIN'
    assert flow[1]['state'] == 'CATALOG'
    assert flow[2]['state'] == 'QUANTITY'
    assert flow[3]['state'] == 'CONFIRM'
    assert 'NGN 15,000.00' in flow[3]['message']
    assert flow[4]['state'] == 'END'
    assert flow[4]['order_ref'].startswith('OGA-')
    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert len(orders) == 1
    assert orders[0]['status'] == 'PENDING_PAYMENT'
    assert orders[0]['amount_kobo'] == 1500000


def test_duplicate_confirmation_request_does_not_create_second_order(client, shop, admin_headers):
    order = shop()[-1]
    repeat = client.post('/api/v1/ussd', json={
        'session_id':'sid_demo_1', 'msisdn':'+2348012345678', 'input':'1',
        'request_id':'step_4_sid_demo_1'
    }).json()
    assert order == repeat
    assert len(client.get('/api/v1/admin/orders', headers=admin_headers).json()) == 1


def test_closed_session_does_not_create_more_orders(client, shop, admin_headers):
    shop()
    res = client.post('/api/v1/ussd', json={
        'session_id':'sid_demo_1', 'msisdn':'+2348012345678', 'input':'1',
        'request_id':'another_confirm'
    }).json()
    assert res['state'] == 'END'
    assert len(client.get('/api/v1/admin/orders', headers=admin_headers).json()) == 1


def test_invalid_item_quantity_and_cancel(client):
    s='session_invalid'
    phone='+2348012345678'
    def step(i):
        return client.post('/api/v1/ussd', json={'session_id':s,'msisdn':phone,'input':i}).json()
    step('')
    step('1')
    assert 'Invalid item' in step('42')['message']
    step('2')
    assert 'Quantity must' in step('21')['message']
    step('3')
    assert 'NGN 12,600.00' in step('')['message']
    res=step('2')
    assert res['state']=='MAIN'
    assert 'cancelled' in res['message']


def test_number_bound_to_ussd_session(client):
    data={'session_id':'session_number', 'msisdn':'+2348012345678','input':''}
    assert client.post('/api/v1/ussd',json=data).status_code==200
    data['msisdn']='+2348011111111'
    assert client.post('/api/v1/ussd',json=data).status_code==409


def test_track_by_correct_phone(client, shop):
    result=shop()[-1]
    def track(session, phone):
        def call(value):
            return client.post('/api/v1/ussd', json={'session_id':session,'msisdn':phone,'input':value}).json()
        call('')
        call('2')
        return call(result['order_ref'])
    own=track('track_1','+2348012345678')
    other=track('track_2','+2348099999999')
    assert 'PENDING_PAYMENT' in own['message']
    assert 'No matching order' in other['message']


def test_escape_and_return_to_menu(client):
    phone='+2348012345678'
    sid='go_back_demo'
    def call(v):
        return client.post('/api/v1/ussd',json={'session_id':sid,'msisdn':phone,'input':v}).json()
    call('')
    assert call('1')['state']=='CATALOG'
    assert call('9')['state']=='MAIN'
    assert call('0')['state']=='END'


def test_bad_phone_and_session_rejected(client):
    assert client.post('/api/v1/ussd',json={'session_id':'abc', 'msisdn':'abc','input':''}).status_code==422
    assert client.post('/api/v1/ussd',json={'session_id':'bad space','msisdn':'+2348012345678','input':''}).status_code==422


def test_browser_and_static_assets(client):
    page = client.get("/")
    assert page.status_code == 200
    assert "Ogaranya | USSD Payments" in page.text
    assert "Orders and payments" in page.text
    assert "res.cloudinary.com/duxajkrou" in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/styles.css").status_code == 200


def test_quantity_nine_is_not_a_menu_command(client, shop, admin_headers):
    steps = shop(session='qty_nine', inputs=('', '1', '1', '9', '1'))
    assert steps[3]['state'] == 'CONFIRM'
    assert '9 x Rice, 2kg' in steps[3]['message']
    assert 'NGN 67,500.00' in steps[3]['message']
    assert steps[4]['state'] == 'END'
    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert orders[0]['quantity'] == 9
    assert orders[0]['amount_kobo'] == 6750000


def test_quantity_back_command_uses_double_zero(client):
    session = 'qty_back'
    phone = '+2348012345678'

    def step(value):
        res = client.post('/api/v1/ussd', json={
            'session_id': session, 'msisdn': phone, 'input': value
        })
        assert res.status_code == 200
        return res.json()

    step('')
    step('1')
    quantity_prompt = step('1')
    assert quantity_prompt['state'] == 'QUANTITY'
    assert '00. Main menu' in quantity_prompt['message']
    assert step('00')['state'] == 'MAIN'
    assert step('1')['state'] == 'CATALOG'
