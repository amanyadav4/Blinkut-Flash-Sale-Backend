import os
import time
import json
import hmac
import hashlib
import uuid
import httpx

from fastapi import FastAPI, Request, Header, HTTPException
from pydantic import BaseModel
from shared.common import r, publish, event_json

app = FastAPI(title="Mock Payments Service")

SECRET = os.getenv(
    "PAYMENT_WEBHOOK_SECRET",
    "whsec_aiopen_r2_test"
)

CHECKOUT = os.getenv(
    "CHECKOUT_URL",
    "http://checkout:8000"
)

# Release a processing lock only if we own it.
unlock_script = r.register_script("""
if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1])
end
return 0
""")


class Charge(BaseModel):
    order_id: str
    reservation_id: str


@app.post("/internal/payments/charge")
def charge(b: Charge):

    key = f"payment:{b.order_id}"

    r.set(key, "PENDING", nx=True, ex=604800)

    return {
        "payment_id": "pay_" + b.order_id,
        "status": r.get(key)
    }


@app.post("/api/payments/webhook")
async def webhook(
    req: Request,
    x_signature: str = Header(default="")
):

    raw = await req.body()

    # Validate signature format.
    try:
        parts = dict(
            item.split("=", 1)
            for item in x_signature.split(",")
        )

        ts = parts["t"]
        sig = parts["v1"]
        timestamp = int(ts)

    except (ValueError, KeyError):
        raise HTTPException(400, "malformed signature")

    # Reject stale webhook requests.
    if abs(int(time.time()) - timestamp) > 300:
        raise HTTPException(401, "stale signature")

    expected = hmac.new(
        SECRET.encode(),
        (ts + ".").encode() + raw,
        hashlib.sha256
    ).hexdigest()

    if not hmac.compare_digest(expected, sig):
        raise HTTPException(401, "bad signature")

    # Validate webhook payload.
    try:
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):
        raise HTTPException(400, "invalid JSON")

    if not isinstance(body, dict):
        raise HTTPException(400, "invalid payload")

    oid = body.get("order_id")
    status = body.get("status")
    eid = body.get("event_id")

    if (
        not isinstance(oid, str)
        or not oid
        or not isinstance(eid, str)
        or not eid
        or status not in ("paid", "failed")
    ):
        raise HTTPException(400, "bad payload")

    try:
        uuid.UUID(oid)
    except ValueError:
        raise HTTPException(400, "invalid order ID")

    event_key = f"webhook:{eid}"
    payment_key = f"payment:{oid}"
    lock_key = f"payment-lock:{oid}"
    lock_token = str(uuid.uuid4())

    fingerprint = hashlib.sha256(
        f"{oid}:{status}".encode()
    ).hexdigest()

    # Serialize callbacks for the same order.
    acquired = r.set(
        lock_key,
        lock_token,
        nx=True,
        ex=60
    )

    if not acquired:
        raise HTTPException(
            503,
            "payment processing in progress",
            headers={"Retry-After": "1"}
        )

    try:

        # Check whether this event already succeeded.
        previous = r.get(event_key)

        if previous:
            if previous != fingerprint:
                raise HTTPException(
                    409,
                    "event ID already used"
                )

            return {
                "received": True,
                "duplicate": True,
                "payment_status": r.get(payment_key)
            }

        current = r.get(payment_key)

        if current is None:
            raise HTTPException(404, "payment not found")

        target = "PAID" if status == "paid" else "FAILED"

        # Do not overwrite a completed payment.
        if current in ("PAID", "FAILED", "REFUNDED"):

            if current != target and not (current == "REFUNDED" and status == "paid"):
                raise HTTPException(
                    409,
                    "conflicting payment status"
                )

            r.setex(event_key, 604800, fingerprint)

            return {
                "received": True,
                "duplicate": True,
                "payment_status": r.get(payment_key)
            }

        action = "paid" if status == "paid" else "failed"

        url = (
            CHECKOUT
            + f"/internal/orders/{oid}/{action}"
        )

        # Process the callback before recording success.
        try:

            async with httpx.AsyncClient(
                timeout=8
            ) as client:

                response = await client.post(url)
                response.raise_for_status()
                order = response.json()
                if status == "paid" and order.get("status") in ("REFUND_REQUIRED", "REFUNDED"):
                    # Mock provider: one durable refund marker per order.
                    # Do not expire this marker while callbacks can be replayed.
                    r.set(f"refund:{oid}", "COMPLETED", nx=True)
                    refund_response = await client.post(
                        CHECKOUT + f"/internal/orders/{oid}/refunded"
                    )
                    refund_response.raise_for_status()
                    if refund_response.json().get("status") != "REFUNDED":
                        raise HTTPException(503, "refund reconciliation pending")
                    target = "REFUNDED"
                elif order.get("status") != ("CONFIRMED" if status == "paid" else "PAYMENT_FAILED"):
                    raise HTTPException(503, "unexpected order state")

        except httpx.HTTPError:
            raise HTTPException(
                503,
                "callback needs retry",
                headers={"Retry-After": "1"}
            )

        # Persist payment state and event deduplication.
        with r.pipeline(transaction=True) as pipe:

            pipe.setex(payment_key, 604800, target)
            pipe.setex(event_key, 604800, fingerprint)
            pipe.xadd("blinkut:events", {"data":event_json("PaymentWebhookProcessed",oid,{"order_id":oid,"status":status,"webhook_event_id":eid})})
            pipe.execute()

        return {
            "received": True,
            "duplicate": False,
            "payment_status": target
        }

    finally:
        unlock_script(
            keys=[lock_key],
            args=[lock_token]
        )


@app.get("/health")
def health():
    return {
        "status": "ok",
        "service": "payments"
    }
