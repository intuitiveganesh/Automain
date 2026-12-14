"""Recordings, cost ledger, scorecard and provider balance alert (W5). Contract: ARCHITECTURE-R4.md, Ops.

Money is integers only: rates in millipaise per unit (operator-set, no defaults), balances in paise.
LLM tokens are priced per 1,000 tokens (one token costs well under 1 millipaise); each such line's cost is
units × rate ÷ 1000, floored to whole millipaise (the loss is under 1 millipaise per line).
Provider costs, prices and margin are operator-only; workspace members see quality numbers only.
Never log or audit the S3 secret, a presigned link, a phone number or a transcript.
"""
import hashlib
import hmac
import os
import re
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Request
from pydantic import Field

from core import PREFIX, Input, audit, member, now, require, rows, tx
from identity import operator
from reports import nearest_rank

router = APIRouter()
KEEP = 90 * 86400  # recordings are hidden after 90 days (the bucket expires them too)
LINK = 1800  # presigned playback links last 30 minutes
GATE = {"p50_ms": 900, "p95_ms": 1600}  # go-live reply delay target
# usage field from call.completed -> cost item, grouped by the provider whose prepaid balance pays for it.
USAGE = {"stt_seconds": "stt_second", "llm_input_tokens": "llm_input_1k_tokens", "llm_output_tokens": "llm_output_1k_tokens",
         "tts_characters": "tts_character", "telephony_seconds": "telephony_second",
         "whatsapp_utility": "whatsapp_utility", "whatsapp_marketing": "whatsapp_marketing"}
PROVIDERS = {"telephony": ("telephony_second",), "stt_tts": ("stt_second", "tts_character"),
             "llm": ("llm_input_1k_tokens", "llm_output_1k_tokens"), "whatsapp": ("whatsapp_utility", "whatsapp_marketing")}
PER_1K = {"llm_input_1k_tokens", "llm_output_1k_tokens"}
Item = Literal["stt_second", "llm_input_1k_tokens", "llm_output_1k_tokens", "tts_character", "telephony_second",
               "whatsapp_utility", "whatsapp_marketing"]
S3 = ("VOICE_S3_BUCKET", "VOICE_S3_REGION", "VOICE_S3_KEY_ID", "VOICE_S3_SECRET")
BUCKET = r"[a-z0-9][a-z0-9-]{1,61}[a-z0-9]"  # no dots: virtual-hosted HTTPS needs a plain bucket name
REGION = r"[a-z]{2}(-[a-z]+)+-[0-9]"


class Rates(Input):
    rates: dict[Item, int | None]  # None removes a rate; calls then count as unpriced


class Balance(Input):
    balance_paise: int = Field(ge=0, le=10**12)


def alert_paise():
    value = os.getenv("VOICE_BALANCE_ALERT_PAISE", "50000")
    if not re.fullmatch(r"[0-9]{1,12}", value):
        raise ValueError("VOICE_BALANCE_ALERT_PAISE must be whole paise, for example 50000 for ₹500")
    return int(value)


def s3():
    """The playback bucket settings, or None when playback is off (not all four set, or malformed)."""
    config = dict(zip(("bucket", "region", "key_id", "secret"), (os.getenv(k, "") for k in S3)))
    valid = re.fullmatch(BUCKET, config["bucket"]) and re.fullmatch(REGION, config["region"]) and \
        re.fullmatch(r"[A-Z0-9]{16,128}", config["key_id"]) and config["secret"]
    return config if valid else None


def check():
    """Fail at startup on a bad threshold or a half-configured bucket, never inside a call's transaction."""
    alert_paise()
    if any(os.getenv(k) for k in S3) and not s3():
        raise ValueError("Set all of " + ", ".join(S3) + " with a plain bucket name and an AWS region, or none")


def media_src():
    """The CSP media-src for recording playback, or '' so the policy stays unchanged when playback is off."""
    config = s3()
    return f"media-src 'self' https://{config['bucket']}.s3.{config['region']}.amazonaws.com; " if config else ""


def presign(host, key, region, key_id, secret, at, expires=LINK):
    """AWS Signature Version 4 query-string authentication for one S3 GET. Local math only, no network."""
    stamp = datetime.fromtimestamp(at, timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    scope = f"{stamp[:8]}/{region}/s3/aws4_request"
    path = "/" + quote(key.lstrip("/"), safe="/-_.~")
    query = "&".join(f"{k}={quote(v, safe='-_.~')}" for k, v in sorted({
        "X-Amz-Algorithm": "AWS4-HMAC-SHA256", "X-Amz-Credential": f"{key_id}/{scope}", "X-Amz-Date": stamp,
        "X-Amz-Expires": str(expires), "X-Amz-SignedHeaders": "host"}.items()))
    canonical = f"GET\n{path}\n{query}\nhost:{host}\n\nhost\nUNSIGNED-PAYLOAD"
    text = f"AWS4-HMAC-SHA256\n{stamp}\n{scope}\n" + hashlib.sha256(canonical.encode()).hexdigest()
    signing = ("AWS4" + secret).encode()
    for part in (stamp[:8], region, "s3", "aws4_request"):
        signing = hmac.new(signing, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(signing, text.encode(), hashlib.sha256).hexdigest()
    return f"https://{host}{path}?{query}&X-Amz-Signature={signature}"


def plain(value):
    return value.model_dump() if hasattr(value, "model_dump") else value


def record(db, space, call_id, usage, recording, latency):
    """Store a live call's recording key, latency and cost lines. Runs inside the call.completed transaction;
    W3 has validated the three optional parts. An item with no operator rate gets no cost line: it is kept as
    unpriced so the scorecard can count it."""
    usage, recording, latency, at = plain(usage), plain(recording), plain(latency), now()
    if recording:
        db.execute("INSERT INTO call_recordings VALUES(?,?,?,?)", (space, call_id, recording["key"], at))
    if latency:
        db.execute("INSERT INTO call_latency VALUES(?,?,?,?,?)",
                   (space, call_id, latency["p50_ms"], latency["p95_ms"], latency["turns"]))
    if usage:
        rates = {r["item"]: r["millipaise"] for r in rows(db, "SELECT item,millipaise FROM cost_rates")}
        for field, item in USAGE.items():
            units = usage.get(field) or 0
            if units and item in rates:
                db.execute("INSERT INTO call_costs VALUES(?,?,?,?,?,?)",
                           (space, call_id, item, units, units * rates[item] // (1000 if item in PER_1K else 1), at))
            elif units:
                db.execute("INSERT INTO call_unpriced VALUES(?,?,?,?)", (space, call_id, item, units))
        alert(db, "control-plane")


def balances(db):
    """Each recorded provider balance with an estimate: the balance less ledger costs for its items since then."""
    threshold, out = alert_paise(), []
    for b in rows(db, "SELECT provider,balance_paise,set_at FROM provider_balances ORDER BY provider"):
        items = PROVIDERS[b["provider"]]
        spent = db.execute(f"""SELECT coalesce(sum(millipaise),0) FROM call_costs
                              WHERE at>=? AND item IN ({','.join('?' * len(items))})""",
                           (b["set_at"], *items)).fetchone()[0]
        estimate = b["balance_paise"] - -(-spent // 1000)  # costs rounded up to whole paise
        out.append({**b, "spent_millipaise": spent, "estimate_paise": estimate, "low": estimate < threshold})
    return out


def alert(db, actor):
    """Audit ops.balance_low for each low provider, at most once per provider per IST day."""
    day = (now() + 19800) // 86400 * 86400 - 19800
    for b in balances(db):
        if b["low"] and not db.execute("""SELECT 1 FROM audit WHERE space IS NULL AND event='ops.balance_low'
                                          AND target=? AND at>=?""", (b["provider"], day)).fetchone():
            audit(db, None, actor, "ops.balance_low", b["provider"])


def card(db, space, days, money):
    """Scorecard for one workspace (or every workspace when space is None) over the last `days` days.
    money=True adds provider cost, price and margin per minute: operators only."""
    since, where = now() - days * 86400, "(? IS NULL OR c.space=?)"
    calls = rows(db, f"""SELECT c.outcome,l.direction FROM calls c
                     LEFT JOIN live_calls l ON l.space=c.space AND l.call_id=c.id WHERE {where} AND c.created>=?""",
                 space, space, since)
    live = [c for c in calls if c["direction"]]
    outbound = sum(c["direction"] == "outbound" for c in live)
    unreached = db.execute("""SELECT count(*) FROM live_audience WHERE (? IS NULL OR space=?) AND state='unreached'
                              AND updated>=?""", (space, space, since)).fetchone()[0]
    delays = rows(db, f"""SELECT x.p50_ms,x.p95_ms FROM call_latency x JOIN calls c ON c.space=x.space AND
                      c.id=x.call_id WHERE {where} AND c.created>=?""", space, space, since)
    p50 = nearest_rank([d["p50_ms"] for d in delays], 50)
    p95 = nearest_rank([d["p95_ms"] for d in delays], 95)

    def counted(group):
        found = {}
        for c in group:
            found[c["outcome"]] = found.get(c["outcome"], 0) + 1
        return dict(sorted(found.items(), key=lambda kv: (-kv[1], kv[0])))

    result = {
        "days": days, "since": since,
        "live": {"calls": len(live), "inbound": len(live) - outbound, "outbound": outbound, "unreached": unreached,
                 "answer_rate": round(outbound / (outbound + unreached), 4) if outbound + unreached else None,
                 "outcomes": counted(live)},
        "practice": {"calls": len(calls) - len(live), "outcomes": counted([c for c in calls if not c["direction"]])},
        # p50: the median of per-call medians; p95: the 95th percentile of per-call p95s (nearest rank).
        "delay": {"calls": len(delays), "p50_ms": p50, "p95_ms": p95, "gate": GATE,
                  "p50_pass": None if p50 is None else p50 <= GATE["p50_ms"],
                  "p95_pass": None if p95 is None else p95 <= GATE["p95_ms"],
                  "pass": None if p50 is None else p50 <= GATE["p50_ms"] and p95 <= GATE["p95_ms"]},
    }
    if money:
        cost = db.execute(f"""SELECT coalesce(sum(x.millipaise),0) FROM call_costs x JOIN calls c
                              ON c.space=x.space AND c.id=x.call_id WHERE {where} AND c.created>=?""",
                          (space, space, since)).fetchone()[0]
        billed = db.execute(f"""SELECT coalesce(-sum(g.delta),0) FROM ledger g JOIN live_calls l ON l.space=g.space
                                AND g.event='call/'||l.call_id JOIN calls c ON c.space=l.space AND c.id=l.call_id
                                WHERE {where} AND c.created>=?""", (space, space, since)).fetchone()[0]
        unpriced = db.execute(f"""SELECT count(DISTINCT x.space||'/'||x.call_id) FROM call_unpriced x JOIN calls c
                                  ON c.space=x.space AND c.id=x.call_id WHERE {where} AND c.created>=?""",
                              (space, space, since)).fetchone()[0]
        per_minute = cost * 60 // billed if billed else None
        plans = []
        for p in rows(db, f"""SELECT c.item plan,count(*) orders,sum(c.paise) paise,sum(c.seconds) seconds
                          FROM orders c WHERE {where} AND c.status='paid' AND c.paid_at>=? AND c.seconds>0
                          GROUP BY c.item ORDER BY c.item""", space, space, since):
            price = p["paise"] * 1000 * 60 // p["seconds"]
            plans.append({**p, "price_millipaise_per_minute": price,
                          "margin_millipaise_per_minute": None if per_minute is None else price - per_minute})
        result["money"] = {"cost_millipaise": cost, "billed_seconds": billed, "unpriced_calls": unpriced,
                           "cost_millipaise_per_minute": per_minute, "plans": plans}
    return result


def period(days):
    require(days in (7, 30, 90), "Choose 7, 30 or 90 days", 422)
    return days


@router.get(PREFIX+"/scorecard")
def scorecard(request: Request, space: str, days: int = 7):
    with tx(False) as db:
        member(db, request, space)
        return card(db, space, period(days), False)


@router.get(PREFIX+"/calls/{ident}/recording")
def recording(request: Request, space: str, ident: str):
    with tx(False) as db:
        member(db, request, space)
        found = rows(db, "SELECT key FROM call_recordings WHERE space=? AND call_id=? AND at>?",
                     space, ident, now() - KEEP)
    config = s3()
    require(config, "Recording playback is not set up on this server", 409)
    require(found, "No recording for this call", 404)
    at, host = now(), f"{config['bucket']}.s3.{config['region']}.amazonaws.com"
    return {"url": presign(host, found[0]["key"], config["region"], config["key_id"], config["secret"], at),
            "expires": at + LINK}


@router.get("/api/operator/scorecard")
def operator_scorecard(request: Request, days: int = 7):
    with tx(False) as db:
        operator(db, request)
        days = period(days)
        spaces = rows(db, "SELECT id,name FROM spaces ORDER BY rowid")
        return {**card(db, None, days, True), "workspaces": [{**s, **card(db, s["id"], days, True)} for s in spaces]}


@router.get("/api/operator/costs")
def costs(request: Request):
    with tx(False) as db:
        operator(db, request)
        rates = {r["item"]: r for r in rows(db, "SELECT item,millipaise,updated FROM cost_rates")}
        return {"rates": [rates.get(i, {"item": i, "millipaise": None, "updated": None}) for i in USAGE.values()],
                "balances": balances(db), "alert_paise": alert_paise(), "providers": list(PROVIDERS)}


@router.put("/api/operator/costs/rates")
def set_rates(request: Request, data: Rates):
    with tx() as db:
        actor = operator(db, request)
        current = {r["item"]: r["millipaise"] for r in rows(db, "SELECT item,millipaise FROM cost_rates")}
        for item, value in data.rates.items():
            require(value is None or 0 <= value <= 10**9, "Rates are whole millipaise, 0 to 1,000,000,000", 422)
            if current.get(item) == value:
                continue  # the form sends every item; only changes are written and audited
            if value is None:
                db.execute("DELETE FROM cost_rates WHERE item=?", (item,))
            else:
                db.execute("INSERT OR REPLACE INTO cost_rates VALUES(?,?,?)", (item, value, now()))
            audit(db, None, actor, "ops.rate", f"{item}={'none' if value is None else value}")
        return {"saved": len(data.rates)}


@router.put("/api/operator/costs/balances/{provider}")
def set_balance(request: Request, provider: str, data: Balance):
    with tx() as db:
        actor = operator(db, request)
        require(provider in PROVIDERS, "Unknown provider", 404)
        db.execute("INSERT OR REPLACE INTO provider_balances VALUES(?,?,?,?)",
                   (provider, data.balance_paise, now(), actor))
        audit(db, None, actor, "ops.balance", f"{provider}={data.balance_paise}")
        alert(db, actor)
        return next(b for b in balances(db) if b["provider"] == provider)
