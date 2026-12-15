"""Prepaid service. Test-mode gateway and offline practice orders have disjoint settlement paths."""
import hashlib
import hmac
import json
import os

import httpx
from fastapi import APIRouter, HTTPException, Request

import solutions
from core import (PREFIX, Input, Label, audit, member, now, once, one, record,
                  require, rows, tx, uid)

router = APIRouter()


class Purchase(Input):
    item: Label


class Practice(Input):
    success: bool


def mode():
    if os.getenv("VOICE_GATEWAY", "practice") == "practice":
        return "practice"
    require(os.getenv("VOICE_GATEWAY") == "razorpay-test" and os.getenv("VOICE_RZP_KEY", "").startswith("rzp_test_")
            and os.getenv("VOICE_RZP_SECRET") and os.getenv("VOICE_RZP_WEBHOOK"),
            "Test gateway is not configured", 503)
    return "razorpay-test"


def funds(db, space):
    grants = rows(db, """SELECT * FROM grants WHERE space=? AND expires>?
                          ORDER BY item='Pack',expires,source""", space, now())
    active = bool(grants and grants[0]["item"] != "Pack")
    return {"grants": grants, "active": active,
            "remaining": sum(g["remaining"] for g in grants) if active else 0}


def debit(db, space, call, seconds, partial=False):
    """Take seconds from eligible grants. Practice calls need the full balance. A live call has already happened,
    so partial=True takes what is there and returns the seconds it could not cover (pilot accounting rule)."""
    available = funds(db, space)
    require(partial or available["remaining"] >= seconds, "Insufficient time or expired plan", 402)
    taken = left = min(seconds, available["remaining"])
    for g in available["grants"]:
        if not left:
            break
        take = min(left, g["remaining"])
        db.execute("UPDATE grants SET remaining=remaining-? WHERE space=? AND source=?", (take, space, g["source"]))
        left -= take
    db.execute("INSERT INTO ledger VALUES(?,?,?,?)", (space, "call/"+call, -taken, now()))
    return seconds - taken


def settle(db, order, payment, paise, currency, captured):
    sid, ident = order["space"], order["id"]
    require(order["paise"] == paise and currency == "INR", "Currency or amount mismatch", 409)
    if order["status"] == "paid":
        require(not captured or order["payment"] == payment, "Review second capture", 409)
        return
    if not captured:
        db.execute("UPDATE orders SET status='failed' WHERE id=?", (ident,))
        return
    require(isinstance(payment, str) and payment, "Missing payment reference", 400)
    db.execute("UPDATE orders SET payment=?,status='paid',paid_at=? WHERE id=?", (payment, now(), ident))
    if order["item"] != "Pack":
        for grant in funds(db, sid)["grants"]:
            if grant["item"] != "Pack":
                db.execute("INSERT INTO ledger VALUES(?,?,?,?)",
                           (sid, "replace/"+grant["source"], -grant["remaining"], now()))
        db.execute("UPDATE grants SET expires=? WHERE space=? AND item!='Pack' AND expires>?", (now(), sid, now()))
    db.execute("INSERT INTO grants VALUES(?,?,?,?,?)",
               (sid, ident, order["item"], order["seconds"], now()+order["days"]*86400))
    db.execute("INSERT INTO ledger VALUES(?,?,?,?)", (sid, "order/"+ident, order["seconds"], now()))
    audit(db, sid, order["gateway"], "payment.credited", ident)


@router.post(PREFIX+"/orders")
def create_order(space: str, request: Request, body: Purchase):
    with tx() as db:
        user = member(db, request, space, True)

        def insert():
            require(body.item in solutions.plans(), "Unknown plan", 422)
            if body.item == "Pack":
                require(funds(db, space)["active"], "Renew a base plan first", 409)
            gateway = mode()
            ident = uid()
            db.execute("""INSERT INTO orders(space,id,item,paise,seconds,days,gateway,status,created)
                          VALUES(?,?,?,?,?,?,?,?,?)""",
                       (space, ident, body.item, *solutions.prices()[body.item], gateway, "pending", now()))
            audit(db, space, user["id"], "order.created", ident)
            return {"id": ident}

        return once(db, request, space, user["id"], "purchase", body.model_dump(), insert)


@router.post(PREFIX+"/orders/{ident}/practice")
def practice(space: str, ident: str, request: Request, data: Practice):
    with tx() as db:
        member(db, request, space, True)
        order = record(db, "orders", space, ident)
        require(mode() == order["gateway"] == "practice", "Practice settlement disabled", 403)
        settle(db, order, "practice_"+ident, order["paise"], "INR", data.success)
        return record(db, "orders", space, ident)


@router.post(PREFIX+"/orders/{ident}/checkout")
def checkout(space: str, ident: str, request: Request):
    with tx() as db:
        member(db, request, space, True)
        order = record(db, "orders", space, ident)
        require(mode() == order["gateway"] == "razorpay-test", "Gateway disabled", 403)
        require(order["status"] in ("pending", "failed"), "Check order status before retry", 409)
        if not order["external"]:
            db.execute("UPDATE orders SET status='creating' WHERE id=?", (ident,))
    key = os.environ["VOICE_RZP_KEY"]
    external = order["external"]
    if not external:
        # No DB transaction spans I/O. Never create another order on an ambiguous timeout.
        try:
            reply = httpx.post("https://api.razorpay.com/v1/orders", auth=(key, os.environ["VOICE_RZP_SECRET"]),
                               json={"amount": order["paise"], "currency": "INR", "receipt": ident},
                               timeout=6, trust_env=False)
            obj = reply.raise_for_status().json()
            external = obj["id"]
            if not external.startswith("order_") or obj["amount"] != order["paise"] or obj["currency"] != "INR":
                raise ValueError()
        except (httpx.HTTPError, AttributeError, ValueError, KeyError, TypeError):
            with tx() as db:
                db.execute("UPDATE orders SET status='review' WHERE id=?", (ident,))
            raise HTTPException(502, "Check gateway receipt before retrying") from None
        with tx() as db:
            db.execute("UPDATE orders SET external=?,status='pending' WHERE id=?", (external, ident))
    return {"order_id": external, "key": key, "amount": order["paise"], "currency": "INR"}


@router.post("/api/razorpay/webhook")
async def webhook(request: Request):
    require(mode() == "razorpay-test", "Disabled", 404)
    raw = bytearray()
    async for chunk in request.stream():
        require(len(raw)+len(chunk) <= 262144, "Payload too large", 413)
        raw.extend(chunk)
    expected = hmac.new(os.environ["VOICE_RZP_WEBHOOK"].encode(), raw, hashlib.sha256).hexdigest()
    signature = request.headers.get("X-Razorpay-Signature", "")
    require(hmac.compare_digest(expected.encode(), signature.encode()), "Invalid signature", 401)
    try:
        event = json.loads(raw)
        kind = event["event"]
        if kind not in ("payment.captured", "payment.failed"):
            return {"ignored": True}
        p = event["payload"]["payment"]["entity"]
        require(p["status"] == kind.split(".")[1], "Unexpected status", 400)
        with tx() as db:
            order = one(db, "SELECT * FROM orders WHERE gateway='razorpay-test' AND external=?", p["order_id"])
            settle(db, order, p["id"], p["amount"], p["currency"], kind == "payment.captured")
        return {"received": True}
    except (KeyError, TypeError, ValueError):
        raise HTTPException(400, "Malformed notification") from None

