# Order and payment flow

The USSD menu handles orders. Payment processing runs separately so the customer session does not need to stay open while a bank or payment provider confirms a transaction.

## Checkout

1. A customer starts a session. The service stores the session ID, phone number and current menu position.
2. The customer selects a product and quantity, then can add more products before checkout. At the quantity prompt, `9` is a quantity; `00` returns to the menu.
3. The server calculates each item's price from the product table and keeps the basket in the session. It supports up to five different products per basket and 20 units of each. The customer cannot provide the final price.
4. Once the customer confirms, the service stores the line items and creates one order with one payment reference. Existing one-product orders remain readable.
5. The order stays pending until a payment update arrives.

## Payment callbacks

The callback is signed with HMAC SHA-256. The service checks the signature and payment amount before processing the event. Each event ID is recorded so retries do not duplicate the same payment or messages.

A successful payment closes the order as paid. A delayed failure cannot reverse an already paid order. A failure on a pending order creates a review item; a later verified success resolves it and cancels any unsent failure message.

## Messages

Customer and merchant messages are saved in the outbox. Delivery is separate from order processing. This allows an SMS provider to be connected without changing the checkout flow.

## API endpoints

| Method | Route | Use |
| --- | --- | --- |
| GET | `/health` | Health check |
| GET | `/api/v1/catalog` | Available products |
| POST | `/api/v1/ussd` | Browser USSD test menu (sandbox mode only) |
| POST | `/api/v1/ussd/provider` | Provider form callback |
| POST | `/api/v1/payments/webhook` | Signed payment event |
| POST | `/api/v1/sandbox/payments/{payment_ref}/simulate` | Test payment event |
| GET | `/api/v1/admin/orders` | Order list |
| GET | `/api/v1/admin/metrics` | Order totals |
| GET | `/api/v1/admin/outbox` | Queued messages |
| GET | `/api/v1/admin/exceptions` | Payment review items |
| GET | `/api/v1/admin/payment-events` | Payment event log |

Admin routes need `X-Admin-Key`. The provider route uses `X-Provider-Token`, and the payment callback uses `X-Payment-Signature`.

## Before connecting real providers

Replace the sample merchant and catalogue, implement each provider's authentication rules, verify payment status and settlement with the provider, use HTTPS and managed secrets, and add delivery workers and monitoring. SQLite is used for the local setup; a managed database is preferable when several workers write transactions concurrently.
