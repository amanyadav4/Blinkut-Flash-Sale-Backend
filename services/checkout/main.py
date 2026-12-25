import os
import json
import uuid
import httpx

from fastapi import FastAPI, HTTPException, Header
from pydantic import BaseModel
from shared.common import r, publish, event_json


app = FastAPI(title="Checkout Saga Service")

INV = os.getenv(
    "INVENTORY_URL",
    "http://inventory:8000"
)

PAY = os.getenv(
    "PAYMENT_URL",
    "http://payments:8000"
)

ORDER_TTL = 604800


# =====================================================
# ATOMIC ORDER CREATION
# One order per reservation
# =====================================================

create_order_script = r.register_script("""
local existing = redis.call('GET', KEYS[1])

if existing then
    local data = cjson.decode(existing)

    if data.reservation_id ~= ARGV[1] then
        return 'KEY_CONFLICT'
    end

    return 'EXISTING:' .. data.order_id
end

local linked = redis.call('GET', KEYS[2])

if linked then

    local mapping = cjson.encode({
        reservation_id = ARGV[1],
        order_id = linked
    })

    redis.call('SET', KEYS[1], mapping,
        'EX', ARGV[5])

    return 'EXISTING:' .. linked
end

local status = redis.call('HGET', KEYS[3], 'status')

if status ~= 'HELD' then
    return 'INVALID_RESERVATION'
end

local deadline = tonumber(
    redis.call('HGET', KEYS[3], 'expires_at') or '0'
)

local now = redis.call('TIME')

local current = tonumber(now[1]) +
                tonumber(now[2]) / 1000000

if current >= deadline then
    return 'INVALID_RESERVATION'
end

redis.call('SET', KEYS[4], ARGV[3],
    'EX', ARGV[5])

redis.call('SET', KEYS[2], ARGV[2],
    'EX', ARGV[5])

redis.call('SET', KEYS[1], ARGV[4],
    'EX', ARGV[5])

redis.call('XADD',KEYS[5],'*','data',ARGV[6])
return 'CREATED:' .. ARGV[2]
""")


# =====================================================
# ATOMIC ORDER STATE TRANSITION
# =====================================================

transition_script = r.register_script("""
local raw = redis.call('GET', KEYS[1])

if not raw then
    return 'NOT_FOUND'
end

local order = cjson.decode(raw)

if order.status == ARGV[1] then
    return 'EXISTING'
end

if order.status ~= 'PAYMENT_PENDING' and not (order.status == 'REFUND_REQUIRED' and ARGV[1] == 'REFUNDED') then
    return 'CONFLICT'
end

order.status = ARGV[1]
order.payment_status = ARGV[2]

redis.call('SET', KEYS[1],
    cjson.encode(order), 'EX', ARGV[3])

redis.call('XADD',KEYS[2],'*','data',ARGV[4])
return 'CHANGED'
""")


# =====================================================
# REQUEST MODEL
# =====================================================

class Checkout(BaseModel):
    reservation_id: str


# =====================================================
# LOAD ORDER
# =====================================================

def load_order(oid):

    raw = r.get(f"order:{oid}")

    if not raw:
        raise HTTPException(
            status_code=404,
            detail="order not found"
        )

    return json.loads(raw)


# =====================================================
# PAYMENT INITIATION
# =====================================================

def initiate_payment(order):

    try:

        response = httpx.post(
            PAY + "/internal/payments/charge",
            json={
                "order_id": order["id"],
                "reservation_id": order["reservation_id"]
            },
            timeout=5
        )

        response.raise_for_status()

    except httpx.HTTPError:

        # Preserve order for a safe retry.
        raise HTTPException(
            status_code=503,
            detail="payment initiation pending; retry checkout",
            headers={"Retry-After": "1"}
        )


# =====================================================
# CHECKOUT API
# =====================================================

@app.post("/api/checkout")
def checkout(
    b: Checkout,
    idempotency_key: str = Header(
        alias="Idempotency-Key"
    )
):

    if not idempotency_key.strip():

        raise HTTPException(
            status_code=400,
            detail="idempotency key required"
        )

    rid = b.reservation_id
    oid = str(uuid.uuid4())

    idem_key = f"checkout-idem:{idempotency_key}"
    link_key = f"reservation-order:{rid}"

    order = {
        "id": oid,
        "status": "PAYMENT_PENDING",
        "reservation_id": rid,
        "payment_status": "PENDING"
    }

    # Corrected mapping.
    # Existing order mapping is handled atomically in Lua.

    mapping = {
        "reservation_id": rid,
        "order_id": oid
    }

    result = create_order_script(
        keys=[
            idem_key,
            link_key,
            f"reservation:{rid}",
            f"order:{oid}", "blinkut:events"
        ],
        args=[
            rid,
            oid,
            json.dumps(order),
            json.dumps(mapping),
            ORDER_TTL, event_json("CheckoutStarted",oid,{"order_id":oid,"reservation_id":rid})
        ]
    )

    # Idempotency key reused for another reservation.

    if result == "KEY_CONFLICT":

        raise HTTPException(
            status_code=409,
            detail="idempotency key used for another reservation"
        )

    # Reservation missing, released or expired.

    if result == "INVALID_RESERVATION":

        raise HTTPException(
            status_code=409,
            detail="reservation invalid or expired"
        )

    # Return existing order for duplicate requests.

    if result.startswith("EXISTING:"):

        existing_id = result.split(":", 1)[1]

        existing = load_order(existing_id)

        if existing["status"] == "PAYMENT_PENDING":
            initiate_payment(existing)

        return load_order(existing_id)

    # Ensure the Lua script returned a valid result.

    if not result.startswith("CREATED:"):

        raise HTTPException(
            status_code=500,
            detail="unexpected order creation result"
        )

    initiate_payment(order)

    return load_order(oid)


# =====================================================
# GET ORDER STATUS API
# =====================================================

@app.get("/api/orders/{oid}")
def get_order(oid: str):

    return load_order(oid)


# =====================================================
# UPDATE ORDER STATE
# =====================================================

def update_order(oid, status, payment_status):
    old=load_order(oid)
    event={"CONFIRMED":"OrderConfirmed","PAYMENT_FAILED":"OrderPaymentFailed","REFUND_REQUIRED":"RefundRequired","REFUNDED":"OrderRefunded"}[status]

    result = transition_script(
        keys=[
            f"order:{oid}", "blinkut:events"
        ],
        args=[
            status,
            payment_status,
            ORDER_TTL, event_json(event,oid,{"order_id":oid,"reservation_id":old["reservation_id"]})
        ]
    )

    if result == "NOT_FOUND":

        raise HTTPException(
            status_code=404,
            detail="order not found"
        )

    if result == "CONFLICT":

        raise HTTPException(
            status_code=409,
            detail="conflicting order status"
        )

    order = load_order(oid)

    return order


# =====================================================
# SUCCESSFUL PAYMENT CALLBACK
# =====================================================

@app.post("/internal/orders/{oid}/paid")
def paid(oid: str):

    order = load_order(oid)

    # Already confirmed: return existing order.

    if order["status"] in ("CONFIRMED", "REFUND_REQUIRED", "REFUNDED"):

        return order

    # Reject conflicting order state.

    if order["status"] != "PAYMENT_PENDING":

        raise HTTPException(
            status_code=409,
            detail="order cannot be confirmed"
        )

    rid = order["reservation_id"]

    # Confirm inventory atomically.

    try:

        response = httpx.post(
            INV + f"/internal/reservations/{rid}/confirm",
            timeout=5
        )

        if response.status_code == 409:
            # Only a definitive expired/released reservation warrants refund.
            detail = response.json().get("detail", "")
            if detail in ("cannot confirm reservation: EXPIRED",
                          "cannot confirm reservation: RELEASED"):
                return update_order(oid, "REFUND_REQUIRED", "PAID")
            raise HTTPException(503, "inventory state needs reconciliation")
        if response.status_code == 404:
            raise HTTPException(503, "reservation missing; reconciliation required")

        response.raise_for_status()

    except httpx.HTTPError:

        raise HTTPException(
            status_code=503,
            detail="inventory confirmation pending",
            headers={"Retry-After": "1"}
        )

    return update_order(
        oid,
        "CONFIRMED",
        "PAID"
    )


# =====================================================
# FAILED PAYMENT CALLBACK
# =====================================================

@app.post("/internal/orders/{oid}/failed")
def failed(oid: str):

    order = load_order(oid)

    # Already failed: return existing order.

    if order["status"] == "PAYMENT_FAILED":

        return order

    # Do not cancel a confirmed order.

    if order["status"] != "PAYMENT_PENDING":

        raise HTTPException(
            status_code=409,
            detail="order cannot be cancelled"
        )

    rid = order["reservation_id"]

    # Release reserved inventory.

    try:

        response = httpx.post(
            INV + f"/internal/reservations/{rid}/release",
            timeout=5
        )

        response.raise_for_status()

        released = response.json()

        if released.get("status") not in (
            "RELEASED",
            "EXPIRED"
        ):

            raise HTTPException(
                status_code=409,
                detail="reservation cannot be released"
            )

    except httpx.HTTPError:

        raise HTTPException(
            status_code=503,
            detail="inventory release pending",
            headers={"Retry-After": "1"}
        )

    return update_order(
        oid,
        "PAYMENT_FAILED",
        "FAILED"
    )


# =====================================================
# HEALTH CHECK
# =====================================================

@app.get("/health")
def health():

    return {
        "status": "ok",
        "service": "checkout"
    }

@app.post("/internal/orders/{oid}/refunded")
def refunded(oid: str):
    order = load_order(oid)
    if order["status"] == "REFUNDED":
        return order
    if order["status"] != "REFUND_REQUIRED":
        raise HTTPException(409, "refund not required")
    if r.get(f"refund:{oid}") != "COMPLETED":
        raise HTTPException(409, "refund not recorded")
    return update_order(oid, "REFUNDED", "REFUNDED")

