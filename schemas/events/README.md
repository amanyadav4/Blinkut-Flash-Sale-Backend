# Event schemas

Common envelope: `event_id` (UUID), `event_type`, `occurred_at` (UTC ISO-8601), `aggregate_id`, `aggregate_version`, `correlation_id`.

- InventoryReserved / InventoryConfirmed / InventoryReleased: reservation_id, store_id, product_id, qty. Ordering key: `store_id:product_id`.
- CheckoutStarted: order_id, reservation_id.
- OrderConfirmed / OrderPaymentFailed: order_id, reservation_id.
- PaymentWebhookProcessed: order_id, status.

Consumers deduplicate by event_id and process stream order. Redis Streams is the append-only event backbone in this starter.
