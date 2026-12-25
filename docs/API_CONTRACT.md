# API contract

See FastAPI OpenAPI at `/docs` on catalog service. Public routes are proxied by Nginx:
- `GET /api/stores/{storeId}/products`
- `POST /api/cart/reserve` — `{store_id,product_id,qty}`; 409 sold out; 429 includes Retry-After.
- `POST /api/checkout` — `{reservation_id}` plus `Idempotency-Key`.
- `POST /api/payments/webhook` — raw-body HMAC signature in `X-Signature`.
- `GET /api/orders/{id}` — CONFIRMED after payment and inventory confirm.
- `POST /api/eval/setup` — exact test hook, enabled by `ENABLE_EVAL`.

Webhook body: `{"event_id":"evt-uuid","order_id":"order-uuid","status":"paid"}`. Signature: `t=<unix>,v1=<hex HMAC-SHA256(secret, "<t>.<raw body>")>`.
