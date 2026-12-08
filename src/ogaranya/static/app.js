(() => {
  const byId = (name) => document.getElementById(name);
  const phone = '+2348012345678';
  let sessionId;
  let sessionClosed = true;

  const logo = byId('brand-image');
  logo.addEventListener('error', () => {
    const backup = 'https://www.ogaranya.com/assets/img/ogaranya-logo.png';
    if (logo.src !== backup) logo.src = backup;
    else logo.style.display = 'none';
  });

  async function request(path, options = {}) {
    const response = await fetch(path, options);
    const body = await response.json().catch(() => ({}));
    if (!response.ok) throw new Error(body.detail || `Request failed (${response.status})`);
    return body;
  }

  function jsonPost(data, extraHeaders = {}) {
    return {
      method: 'POST',
      headers: {'Content-Type': 'application/json', ...extraHeaders},
      body: JSON.stringify(data)
    };
  }

  function safeText(value) {
    return String(value).replace(/[&<>"']/g, (char) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
    }[char]));
  }

  function setNotice(message, kind = '') {
    const notice = byId('admin-alert');
    notice.textContent = message;
    notice.className = `feedback ${kind}`;
  }

  function setMenuState(enabled) {
    byId('ussd-input').disabled = !enabled;
    byId('ussd-send').disabled = !enabled;
  }

  async function sendMenu(text) {
    if (!sessionId || sessionClosed) return;
    setMenuState(false);
    byId('ussd-output').textContent = 'Checking...';

    try {
      const result = await request('/api/v1/ussd', jsonPost({
        session_id: sessionId,
        msisdn: phone,
        input: text,
        request_id: crypto.randomUUID()
      }));

      byId('ussd-output').textContent = result.message;
      byId('session-state').textContent = result.continue_session ? 'Active' : 'Closed';
      sessionClosed = !result.continue_session;
      setMenuState(!sessionClosed);

      if (result.payment_ref) {
        byId('ussd-help').textContent = `Payment reference: ${result.payment_ref}`;
        if (byId('admin-key').value.trim()) await loadOrders();
      }
    } catch (error) {
      byId('ussd-output').textContent = `Could not process the request: ${error.message}`;
      setMenuState(true);
    }

    byId('ussd-input').value = '';
    if (!sessionClosed) byId('ussd-input').focus();
  }

  function newSession() {
    sessionId = `ussd_${crypto.randomUUID().replaceAll('-', '')}`;
    sessionClosed = false;
    setMenuState(true);
    byId('ussd-help').textContent = '9 for main menu (00 when entering a quantity). Add more items before checkout. 0 to exit.';
    sendMenu('');
  }

  byId('ussd-start').addEventListener('click', newSession);
  byId('ussd-send').addEventListener('click', () => sendMenu(byId('ussd-input').value.trim()));
  byId('ussd-input').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') sendMenu(byId('ussd-input').value.trim());
  });

  function adminHeaders() {
    return {'X-Admin-Key': byId('admin-key').value.trim()};
  }

  function paymentButtons(order) {
    const ref = safeText(order.payment_ref);
    if (order.status === 'PAID') {
      return '<span class="payment-note">Payment confirmed</span>';
    }

    const pay = `<button class="action-btn" type="button" data-ref="${ref}" data-status="succeeded">Mark paid</button>`;
    if (order.status === 'PAYMENT_FAILED') {
      return pay + '<span class="payment-note">Failed, awaiting review</span>';
    }
    return pay + `<button class="action-btn fail" type="button" data-ref="${ref}" data-status="failed">Mark failed</button>`;
  }

  async function loadOrders() {
    if (!byId('admin-key').value.trim()) {
      setNotice('Enter your admin key first.', 'error');
      byId('admin-key').focus();
      return;
    }

    const button = byId('load-data');
    button.disabled = true;
    button.textContent = 'Loading...';

    try {
      const options = {headers: adminHeaders()};
      const [orders, totals, messages, issues] = await Promise.all([
        request('/api/v1/admin/orders', options),
        request('/api/v1/admin/metrics', options),
        request('/api/v1/admin/outbox', options),
        request('/api/v1/admin/exceptions', options)
      ]);

      byId('metric-total').textContent = totals.total_orders;
      byId('metric-paid').textContent = totals.paid;
      byId('metric-pending').textContent = totals.pending;
      byId('metric-errors').textContent = totals.open_exceptions;

      if (orders.length) {
        byId('orders').innerHTML = orders.map((order) => `
          <tr>
            <td><b>${safeText(order.order_ref)}</b><br><small>${safeText(order.payment_ref)}</small></td>
            <td>${order.items.length
              ? order.items.map((item) => `${safeText(item.title)} × ${item.quantity}`).join('<br>')
              : safeText(order.product)}</td>
            <td>${safeText(order.amount_display)}</td>
            <td><span class="pill ${safeText(order.status)}">${safeText(order.status.replaceAll('_', ' '))}</span></td>
            <td>
              ${paymentButtons(order)}
            </td>
          </tr>`).join('');
      } else {
        byId('orders').innerHTML = '<tr><td colspan="5" class="empty">No orders yet. Create one using the customer menu.</td></tr>';
      }

      byId('outbox').innerHTML = messages.length
        ? messages.map((item) => `<article><b>${safeText(item.event_kind)} (${safeText(item.delivery_status)})</b><span>${safeText(item.message)}</span></article>`).join('')
        : 'No messages queued.';
      byId('exceptions').innerHTML = issues.length
        ? issues.map((item) => `<article><b>${safeText(item.order_ref)} (${safeText(item.status)})</b><span>${safeText(item.reason)}</span></article>`).join('')
        : 'No payment issues.';

      setNotice(orders.length ? `${orders.length} order${orders.length === 1 ? '' : 's'} loaded.` : 'Connected. There are no orders yet.', 'ok');
    } catch (error) {
      setNotice(error.message, 'error');
    } finally {
      button.disabled = false;
      button.textContent = 'Load orders';
    }
  }

  byId('load-data').addEventListener('click', loadOrders);
  byId('admin-key').addEventListener('keydown', (event) => {
    if (event.key === 'Enter') loadOrders();
  });

  byId('orders').addEventListener('click', async (event) => {
    const target = event.target.closest('button[data-ref]');
    if (!target) return;
    target.disabled = true;

    try {
      await request(
        `/api/v1/sandbox/payments/${encodeURIComponent(target.dataset.ref)}/simulate`,
        jsonPost({status: target.dataset.status}, adminHeaders())
      );
      await loadOrders();
    } catch (error) {
      setNotice(error.message, 'error');
      target.disabled = false;
    }
  });

  newSession();
})();
