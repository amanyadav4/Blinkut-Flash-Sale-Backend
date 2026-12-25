# Blinkut Flash Sale Backend

FastAPI microservices for flash-sale reservation and checkout. Five application services, Nginx gateway, Redis Streams broker and Redis authoritative state. PostgreSQL is provisioned for a future SQL outbox migration; it is not the authoritative store in this version.

## Quick start (Windows PowerShell)
Open this directory in VS Code. Stop the old project's Compose stack first (do not delete its volumes). Use a fresh project name to avoid legacy reservation records.

```powershell
Copy-Item .env.example .env
$env:COMPOSE_PROJECT_NAME = 'blinkut_final'
docker compose up -d --build
docker compose ps
python .\tests\verify.py
```
The test takes at least 125 seconds due to reservation expiry. Gateway: http://localhost:8080. `/docs` exposes catalog Swagger only; see `docs/API_CONTRACT.md` for other endpoints. The default credentials are development-only. Do not expose this deployment to the internet.

## Architecture
Client -> Nginx -> catalog / inventory / checkout / payments. Checkout calls inventory and mock payments. Inventory uses Redis Lua to reserve and transition stock atomically, with a sorted-set deadline reaper. Checkout uses Lua to enforce one order per reservation and idempotency keys. Payments verify timestamped HMAC and serialize callbacks per order. Expired reservations lead to an idempotent mock refund. Redis Streams carries events to the notification consumer, which recovers pending messages and dead-letters malformed messages after three attempts.

Inventory and checkout mutations append events in the same Redis script; payment completion appends in a Redis transaction. This is a Redis-based atomic event log, not a PostgreSQL transactional outbox. Redis scripts do not roll back on runtime errors; keys must retain their expected types. AOF and named volume provide local persistence, not multi-node durability. Catalog is a two-second cached read model; only reservation responses are authoritative.

## Testing
`python tests/verify.py` covers concurrent reservations, checkout keys, webhook replay, signature rejection, failed payment and late-payment refund. `TEST_REQUESTS` changes reservation load (default 1000). `TEST_TTL` must match server TTL. `loadtest/flash_sale.js` is an optional k6 benchmark. Fresh store IDs are required for setup; existing store/product pairs are rejected to prevent resetting active reservations.

Previous local iteration evidence (user-reported, not a test of this exact archive): 10,000 reservation requests, 1,000 accepted, 9,000 sold out, zero observed oversell, 327.49 RPS; 11/11 checkout/payment checks; malformed notification retried three times and moved to DLQ. Re-run verification on this archive before submission.

## Limitations / remaining production work
- No verified 500-store/50,000-unit full-scale benchmark or latency SLO; no HA or disaster recovery test.
- PostgreSQL SQL outbox is a design extension only; no SQL dispatcher. No Prometheus/Grafana or distributed tracing.
- Mock payment/refund and notification delivery; provider reconciliation and autonomous callback retry are not implemented. Payment event IDs across different orders can race; locks are time-limited. No exactly-once external delivery guarantee.
- Evaluation tokens and per-token throttling are basic; checkout ownership, service authentication, global admission control, TLS and production secrets management are not complete.
- Nearest-store selection, restock and Kubernetes bonus features are not implemented. Terminal reservation/refund records need retention policies.
- This archive was syntax checked, not executed in Docker by the authoring environment. CI and local integration tests are supplied to verify it.

## GitHub
Create an empty repository on GitHub, then run `git init`, `git add .`, `git commit -m "Blinkut flash sale backend"`, `git branch -M main`, `git remote add origin <repository-url>`, `git push -u origin main`. Never commit `.env`. GitHub Actions runs the integration suite on push.
