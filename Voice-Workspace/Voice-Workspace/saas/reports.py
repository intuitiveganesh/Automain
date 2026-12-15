"""Reports: counts over an IST date range, computed from stored records only. Nothing is estimated or decided by AI.

Definitions are in README.md under Reports. A day is an IST calendar day; `from` and `to` are both included.
"""
import csv
import io
import statistics
from collections import Counter
from datetime import date, datetime, time, timedelta
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

import solutions
from core import PREFIX, member, now, require, rows, tx
from inbox import IST, cell

router = APIRouter()
MAX_DAYS = 92
DAY = r"^\d{4}-\d{2}-\d{2}$"
From = Annotated[str | None, Query(alias="from", pattern=DAY)]
To = Annotated[str | None, Query(alias="to", pattern=DAY)]
LOCAL_DAY = "date({}+19800,'unixepoch')"  # IST is UTC+5:30 all year


def resolution(db, space, task, was_closed, closed):
    """Keep when a follow-up was resolved. Reopening removes the time; resolving again records a new one."""
    if closed and not was_closed:
        db.execute("INSERT OR REPLACE INTO task_resolutions VALUES(?,?,?)", (space, task, now()))
    elif not closed:
        db.execute("DELETE FROM task_resolutions WHERE space=? AND task=?", (space, task))


def window(start, end):
    """IST days from start to end, both included, as dates and the UTC epoch bounds [low, high)."""
    try:
        last = date.fromisoformat(end) if end else datetime.now(IST).date()
        first = date.fromisoformat(start) if start else last - timedelta(days=6)
        low, high = (int(datetime.combine(d, time(), IST).timestamp()) for d in (first, last + timedelta(days=1)))
    except (ValueError, OverflowError):
        raise HTTPException(422, "Invalid date") from None
    require(first <= last, "The start date is after the end date", 422)
    require((last - first).days < MAX_DAYS, f"Choose at most {MAX_DAYS} days", 422)
    return first, last, low, high


def nearest_rank(values, percent):
    """The smallest value with at least `percent` % of the values at or below it (nearest-rank percentile).
    The rank is ceil(percent * n / 100), in integers so no floating-point rounding can move it."""
    return sorted(values)[-(-percent * len(values) // 100) - 1] if values else None


def build(db, space, owner, first, last, low, high):
    days = [(first + timedelta(days=i)).isoformat() for i in range((last - first).days + 1)]
    solution = solutions.resolve(db, space)
    calls = rows(db, f"""SELECT {LOCAL_DAY.format('c.created')} day,c.outcome,c.language,l.call_id IS NOT NULL live
                     FROM calls c LEFT JOIN live_calls l ON l.space=c.space AND l.call_id=c.id
                     WHERE c.space=? AND c.created>=? AND c.created<?""", space, low, high)
    daily = {d: {"day": d, "practice": 0, "live": 0} for d in days}
    for c in calls:
        daily[c["day"]]["live" if c["live"] else "practice"] += 1

    def groups(key, current):
        counted = Counter(c[key] for c in calls)
        return [{"name": k, "calls": n, "current": k in current}
                for k, n in sorted(counted.items(), key=lambda kv: (-kv[1], kv[0]))]

    escalated = sum(c["outcome"] == "Escalated" for c in calls)
    tasks = rows(db, """SELECT t.closed,t.due,c.created call_at,r.at resolved_at FROM tasks t
                     JOIN calls c ON c.space=t.space AND c.id=t.call
                     LEFT JOIN task_resolutions r ON r.space=t.space AND r.task=t.id
                     WHERE t.space=? AND c.created>=? AND c.created<?""", space, low, high)
    at = now()
    waits = [t["resolved_at"] - t["call_at"] for t in tasks if t["closed"] and t["resolved_at"] is not None]
    campaigns = rows(db, """SELECT c.id,c.name,c.status,c.language,c.created,count(*) audience,
                         sum(a.state='queued') queued,sum(a.state IN ('dialing','review','done')) dialed,
                         sum(a.state='done') done,sum(a.state IN ('dialing','review')) unreached,
                         sum(a.state='excluded') excluded
                         FROM campaigns c JOIN audience a ON a.space=c.space AND a.campaign=c.id
                         WHERE c.space=? AND c.created>=? AND c.created<?
                         GROUP BY c.id ORDER BY c.created,c.rowid""", space, low, high)
    reasons = rows(db, """SELECT a.campaign,coalesce(x.reason,'not_recorded') reason,count(*) n FROM audience a
                       JOIN campaigns c ON c.space=a.space AND c.id=a.campaign
                       LEFT JOIN live_audience x ON x.space=a.space AND x.campaign=a.campaign AND x.lead=a.lead
                       WHERE a.space=? AND a.state='excluded' AND c.created>=? AND c.created<?
                       GROUP BY a.campaign,reason ORDER BY reason""", space, low, high)
    for c in campaigns:
        c["excluded_by"] = {r["reason"]: r["n"] for r in reasons if r["campaign"] == c["id"]}
    whatsapp = rows(db, """SELECT j.status,count(*) n FROM jobs j JOIN calls c ON c.space=j.space AND c.id=j.call
                        WHERE j.space=? AND j.action='whatsapp' AND c.created>=? AND c.created<?
                        GROUP BY j.status ORDER BY j.status""", space, low, high)
    used = {r["day"]: r["seconds"] for r in rows(db, f"""SELECT {LOCAL_DAY.format('at')} day,-sum(delta) seconds
                FROM ledger WHERE space=? AND substr(event,1,5)='call/' AND at>=? AND at<? GROUP BY day""",
                space, low, high)}
    report = {
        "range": {"from": first.isoformat(), "to": last.isoformat(), "days": len(days), "timezone": "Asia/Kolkata"},
        "calls": {"total": len(calls), "practice": sum(d["practice"] for d in daily.values()),
                  "live": sum(d["live"] for d in daily.values()), "escalated": escalated,
                  "escalation_rate": round(escalated / len(calls), 4) if calls else None,
                  "daily": list(daily.values()), "outcomes": groups("outcome", solution["outcomes"]),
                  "languages": groups("language", solution["languages"])},
        "followups": {"created": len(tasks), "resolved": sum(bool(t["closed"]) for t in tasks),
                      "open": sum(not t["closed"] for t in tasks),
                      "overdue": sum(not t["closed"] and t["due"] <= at for t in tasks),
                      "measured": len(waits), "median_seconds": statistics.median(waits) if waits else None,
                      "p90_seconds": nearest_rank(waits, 90)},
        "minutes": {"used_seconds": sum(used.values()),
                    "daily": [{"day": d, "seconds": used.get(d, 0)} for d in days]},
    }
    if owner:  # campaigns, jobs and money are owner-only, as in the snapshot
        report["campaigns"] = campaigns
        report["whatsapp"] = {r["status"]: r["n"] for r in whatsapp}
        bought = db.execute("""SELECT coalesce(sum(delta),0) FROM ledger WHERE space=? AND substr(event,1,6)='order/'
                               AND at>=? AND at<?""", (space, low, high)).fetchone()[0]
        paid = db.execute("""SELECT count(*),coalesce(sum(paise),0) FROM orders WHERE space=? AND status='paid'
                             AND paid_at>=? AND paid_at<?""", (space, low, high)).fetchone()
        report["money"] = {"seconds_bought": bought, "paid_orders": paid[0], "paid_paise": paid[1]}
    return report


def load(request, space, start, end):
    first, last, low, high = window(start, end)
    with tx(False) as db:
        user = member(db, request, space)
        return build(db, space, user["role"] == "owner", first, last, low, high)


@router.get(PREFIX+"/reports")
def report(request: Request, space: str, start: From = None, end: To = None):
    return load(request, space, start, end)


def table(r):
    """One tidy row per number: metric, IST day or group ('' for a total), value."""
    c, f = r["calls"], r["followups"]
    out = [("calls." + k, d["day"], d[k]) for k in ("practice", "live") for d in c["daily"]]
    out += [("calls.total", "", c["total"]), ("calls.escalated", "", c["escalated"]),
            ("calls.escalation_rate", "", "" if c["escalation_rate"] is None else c["escalation_rate"])]
    out += [("calls.by_outcome", g["name"], g["calls"]) for g in c["outcomes"]]
    out += [("calls.by_language", g["name"], g["calls"]) for g in c["languages"]]
    out += [("followups." + k, "", "" if v is None else v) for k, v in f.items()]
    for camp in r.get("campaigns", []):
        out += [("campaign." + k, camp["name"], camp[k]) for k in ("audience", "dialed", "done", "unreached",
                                                                     "queued", "excluded")]
        out += [("campaign.excluded." + k, camp["name"], n) for k, n in camp["excluded_by"].items()]
    out += [("whatsapp.jobs", k, n) for k, n in r.get("whatsapp", {}).items()]
    out += [("minutes.used_seconds", d["day"], d["seconds"]) for d in r["minutes"]["daily"]]
    out += [("money." + k, "", v) for k, v in r.get("money", {}).items()]
    return out


@router.get(PREFIX+"/reports.csv")
def export(request: Request, space: str, start: From = None, end: To = None):
    r = load(request, space, start, end)
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(["Metric", "Day or group", "Value"])
    writer.writerows([cell(v) for v in line] for line in table(r))
    name = f"reports-{r['range']['from']}-to-{r['range']['to']}.csv"
    # The byte order mark lets spreadsheet apps read Hindi and Marathi text as UTF-8.
    return Response("﻿" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
