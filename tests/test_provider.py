def test_provider_unauthenticated_rejected(client):
    r=client.post('/api/v1/ussd/provider', data={'sessionId':'id-123','phoneNumber':'+2348012345678','text':''})
    assert r.status_code==401


def test_cumulative_provider_session_and_duplicate_call(client, settings, admin_headers):
    base={'sessionId':'provider_1','phoneNumber':'+2348012345678'}
    hdr={'X-Provider-Token': settings.ussd_provider_token}
    def call(text):
        return client.post('/api/v1/ussd/provider',data={**base,'text':text},headers=hdr)
    assert call('').text.startswith('CON Welcome')
    assert call('1').text.startswith('CON Select an item')
    assert call('1*1').text.startswith('CON Rice, 2kg')
    assert 'NGN 7,500.00' in call('1*1*1').text
    end=call('1*1*1*1').text
    assert end.startswith('END Order OGA-')
    assert call('1*1*1*1').text==end
    assert len(client.get('/api/v1/admin/orders',headers=admin_headers).json())==1


def test_provider_skipped_step_fails_safely(client, settings):
    hdr={'X-Provider-Token':settings.ussd_provider_token}
    data={'sessionId':'provider_2','phoneNumber':'+2348012345678','text':''}
    client.post('/api/v1/ussd/provider',data=data,headers=hdr)
    data['text']='1*1'
    assert client.post('/api/v1/ussd/provider',data=data,headers=hdr).status_code==409


def test_provider_quantity_nine(client, settings, admin_headers):
    base = {'sessionId': 'provider_qty9', 'phoneNumber': '+2348012345678'}
    headers = {'X-Provider-Token': settings.ussd_provider_token}

    def step(text):
        resp = client.post('/api/v1/ussd/provider', data={**base, 'text': text}, headers=headers)
        assert resp.status_code == 200, resp.text
        return resp.text

    assert step('').startswith('CON Welcome')
    step('1')
    step('1*1')
    choice = step('1*1*9')
    assert '9 x Rice, 2kg' in choice and choice.startswith('CON Your basket:')
    assert 'NGN 67,500.00' in choice
    assert step('1*1*9*1').startswith('END Order OGA-')
    orders = client.get('/api/v1/admin/orders', headers=admin_headers).json()
    assert len(orders) == 1 and orders[0]['quantity'] == 9
