"""The call lifecycle and the signed events back to the app (CONTROL_PLANE.md in the app).

queued -> dialing -> live -> completed, or -> failed (no_answer, busy, failed, cancelled). A test or sim intent
is stored as simulated and never reaches telephony, media, speech or the Brain, and sends no event (nor a warm
transfer). Each call
gets exactly one terminal event, written in the same transaction as its state change and delivered afterwards on
a background thread (never on the web server's event loop); undelivered events are retried periodically. In fake
mode events are withheld unless VOICE_ENGINE_FAKE_EVENTS=1.
Logs carry call and event ids only: never a key, a phone number, audio or what was said.
"""
import hashlib
import hmac
import json
import logging
import math
import secrets
import threading
import time
from array import array

import httpx
from fastapi import HTTPException

from . import agent
from .config import LANGUAGES
from .real import wav

log = logging.getLogger("voice-engine")
RETRY_SECONDS = 300  # how often undelivered events are sent again
BACKOFF = (1, 2, 4, 8, 16, 32)  # seconds between callback attempts; the same event id every time
FAILED = {"busy": "busy", "no-answer": "no_answer", "timeout": "no_answer", "cancel": "cancelled"}  # Plivo CallStatus
BODY_LIMIT = 250_000  # the app refuses events over 256 KB
IST = 19800  # seconds east of UTC
# What the caller hears while a staff number rings: two seconds, a soft 0.2 s tone then quiet, as 16 kHz mono WAV.
HOLD = wav(array("h", (int(1500 * math.sin(2 * math.pi * 440 * i / 16000)) for i in range(3200))).tobytes()
           + bytes(2 * (32000 - 3200)), 16000)


def thread(work):
    threading.Thread(target=work, daemon=True).start()


def fit(transcript):
    """The app's limits: at most 500 lines of at most 2000 characters, and the whole event under 256 KB."""
    lines = [{"speaker": line["speaker"], "text": line["text"][:2000]} for line in transcript[:500]]
    while lines and len(json.dumps(lines, ensure_ascii=False).encode()) > BODY_LIMIT - 2000:
        lines.pop()
    return lines


def advance(db, ident, before, after, **values):
    """Move a call from one of the `before` states to `after`; False if another path already moved it."""
    sets = "".join(f",{k}=?" for k in values)
    return db.execute(f"UPDATE calls SET state=?{sets} WHERE id=? AND state IN ({','.join('?' * len(before))})",
                      (after, *values.values(), ident, *before)).rowcount == 1


class Engine:
    def __init__(self, settings, store, telephony, media, speech, brains, http=None, spawn=thread,
                 sleep=time.sleep, clock=time.time):
        self.settings, self.store, self.telephony, self.media, self.speech, self.brains = (
            settings, store, telephony, media, speech, brains)
        self.http = http or httpx.Client(timeout=8, follow_redirects=False, trust_env=False)
        self.spawn, self.sleep, self.clock = spawn, sleep, clock
        self.ended = set()  # live calls the caller has hung up on
        if hasattr(telephony, "engine"):
            telephony.engine = self

    # --- intents from the app -----------------------------------------------------------------------------
    def create(self, intent):
        """Accept an intent once per idempotency key. Returns (new, view)."""
        s = self.settings
        if intent.tenant != s.tenant:
            raise HTTPException(403, "Unknown tenant")
        profile = s.profiles.get(intent.profile)
        if not profile:
            raise HTTPException(422, "Unknown profile")
        if not profile["active"]:
            raise HTTPException(409, "Profile is not active")
        language = intent.language or profile["languages"][0]
        if language not in profile["languages"] or language not in LANGUAGES:
            raise HTTPException(422, "Language not set up for this profile")
        dry = intent.test or intent.channel == "sim"
        if not dry and not intent.owner_approved:
            raise HTTPException(403, "Live calls need owner approval")
        if not dry and not intent.to:
            raise HTTPException(422, "A live call needs an E.164 number")
        if intent.to and not intent.to.startswith(s.prefixes):
            raise HTTPException(422, "Number outside the allowed prefixes")
        request = intent.model_dump(exclude={"transfer"} if intent.transfer is None else set())  # same digest as before
        digest = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        ident = "c_" + ("fake_" if s.mode == "fake" else "") + secrets.token_hex(12)
        with self.store.tx() as db:
            db.execute("""INSERT OR IGNORE INTO calls(id,tenant,idem,request,direction,channel,test,number,language,
                          profile,intent,token,state,created) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                       (ident, intent.tenant, intent.idempotency_key, digest, intent.direction, intent.channel,
                        int(intent.test), intent.to, language, intent.profile, intent.intent_id,
                        secrets.token_urlsafe(18), "simulated" if dry else "queued", int(self.clock())))
            row = dict(db.execute("SELECT * FROM calls WHERE tenant=? AND idem=?",
                                  (intent.tenant, intent.idempotency_key)).fetchone())
        if row["request"] != digest:
            raise HTTPException(409, "Idempotency key already used for a different request")
        new = row["id"] == ident
        if new and intent.transfer and not dry:  # a test or sim call never transfers, so keeps no staff number
            with self.store.tx() as db:
                db.execute("INSERT INTO transfers VALUES(?,?)", (ident, intent.transfer.model_dump_json()))
        log.info("call %s %s", row["id"], "accepted" if new else "repeated")
        if new and not dry:
            self.spawn(lambda: self.dial(ident))
        return new, self.view(row)

    def view(self, row):
        out = {"call_id": row["id"], "tenant_id": row["tenant"], "test": bool(row["test"]), "channel": row["channel"],
               "direction": row["direction"], "state": row["state"]}
        if row["state"] == "failed":
            out["reason"] = row["reason"]
        if row["state"] == "completed":
            out.update(outcome=row["outcome"], seconds=row["seconds"])
        return out

    def hook(self, row, kind):
        return f"{self.settings.public_url}/plivo/{row['id']}/{row['token']}/{kind}"

    # --- telephony lifecycle ---------------------------------------------------------------------------------
    def move(self, ident, before, after, **values):
        with self.store.tx() as db:
            return advance(db, ident, before, after, **values)

    def dial(self, ident):
        row = self.store.call(ident)
        try:
            self.media.create_room(ident)
            if not self.move(ident, ["queued"], "dialing"):
                return
            provider = self.telephony.place_call(ident, row["number"], self.hook(row, "answer"),
                                                 self.hook(row, "hangup"), self.settings.max_seconds + 30)
            with self.store.tx() as db:
                db.execute("UPDATE calls SET provider=COALESCE(provider,?) WHERE id=?", (provider, ident))
            log.info("call %s dialing", ident)
        except Exception as error:  # vendor refused or unreachable: the app hears call.failed
            log.warning("call %s could not be placed: %s", ident, type(error).__name__)
            self.fail(ident, "failed")

    def answered(self, ident, provider=None):
        """The phone was picked up: start the conversation. True also for a call already live (the provider asked
        again), without a second conversation; False if the call is not waiting for an answer."""
        if not self.move(ident, ["dialing"], "live", answered=self.clock()):
            return self.store.call(ident)["state"] == "live"
        if provider:
            with self.store.tx() as db:
                db.execute("UPDATE calls SET provider=? WHERE id=?", (provider, ident))
        log.info("call %s answered", ident)
        self.spawn(lambda: self.converse(ident))
        return True

    def hung_up(self, ident, status):
        """The provider's hang-up report. Before an answer it fails the call; during the call it ends it."""
        row = self.store.call(ident)
        if not row:
            return
        if row["state"] in ("queued", "dialing"):
            self.fail(ident, FAILED.get(status, "failed"))
        elif row["state"] == "live":
            self.ended.add(ident)

    def inbound(self, provider, caller):
        """A caller rang the Plivo number: a live call under the inbound profile, answered now. Once per provider
        call id: a repeated request gets the same call and starts nothing."""
        s = self.settings
        profile = s.profiles[s.inbound_profile]
        ident = "c_" + ("fake_" if s.mode == "fake" else "") + secrets.token_hex(12)
        with self.store.tx() as db:
            db.execute("""INSERT OR IGNORE INTO calls(id,tenant,request,direction,channel,test,number,language,profile,
                          token,state,provider,created,answered) VALUES(?,?,'',?,?,0,?,?,?,?,'live',?,?,?)""",
                       (ident, s.tenant, "inbound", "pstn", caller, profile["languages"][0], s.inbound_profile,
                        secrets.token_urlsafe(18), provider, int(self.clock()), self.clock()))
            known = db.execute("SELECT id FROM calls WHERE provider=? AND direction='inbound'", (provider,)).fetchone()["id"]
        if known != ident:
            log.info("call %s inbound repeated", known)
            return known
        self.media.create_room(ident)
        log.info("call %s inbound", ident)
        self.spawn(lambda: self.converse(ident))
        return ident

    def converse(self, ident):
        row = self.store.call(ident)
        profile = self.settings.profiles[row["profile"]]
        try:
            channel = self.media.connect(ident)
            try:
                result = agent.converse(profile, row["language"], channel, self.speech, self.brains[profile["model"]],
                                        lambda: ident in self.ended, clock=self.clock,
                                        max_seconds=self.settings.max_seconds, silence=self.settings.silence_seconds,
                                        brain_answers=self.settings.brain_answers,
                                        transfer=lambda reason, transcript, say, language: self.transfer(
                                            row, channel, reason, transcript, say, language),
                                        detect=row["direction"] == "inbound")
                if result.transfer and result.transfer["connected"]:
                    self.bridged(row, channel, result.transfer)
            finally:
                channel.close()
        except Exception as error:  # media never connected
            log.warning("call %s media failed: %s", ident, type(error).__name__)
            result = agent.Result(reason="Media failed: " + type(error).__name__, ended="error")
        provider = self.store.call(ident)["provider"]
        if ident not in self.ended and provider:
            try:
                self.telephony.hang_up(provider)
            except Exception as error:
                log.warning("call %s hang-up failed: %s", ident, type(error).__name__)
        if result.transfer:
            self.drop_staff(ident)  # nobody is left on the staff line
        self.finish(ident, result)

    # --- warm transfer -------------------------------------------------------------------------------------------
    def transfer_config(self, row):
        """The call's transfer: from the intent for outbound calls, from the profile for inbound ones."""
        if row["direction"] == "inbound":
            return self.settings.profiles[row["profile"]]["transfer"]
        with self.store.tx() as db:
            found = db.execute("SELECT config FROM transfers WHERE call=?", (row["id"],)).fetchone()
        return json.loads(found["config"]) if found else None

    def bridged(self, row, channel, tried):
        """After the bridge the agent stays in the room and says nothing, until the caller hangs up, someone leaves
        the room or the call's time limit. When staff leave first the caller is then hung up (by the caller's
        normal end of call in converse), with no call-back promise: they have just spoken to the team."""
        ident = row["id"]
        while ident not in self.ended and self.clock() < row["answered"] + self.settings.max_seconds:
            channel.listen(1)  # what caller and staff say is not heard or kept
            if channel.left():
                log.info("call %s: a party left after the transfer", ident)
                break
        tried["until"] = self.clock()  # the staff leg ends here

    def transfer(self, row, channel, reason, transcript, say, language):
        """On escalation: tell the caller they are being connected, hold, ring the staff number, brief whoever
        answers with agent.summary() (when `announce`) and bridge. None when there is no transfer to try: none
        configured, transfers off, a number outside the allowed prefixes, or outside its hours. Otherwise
        {attempted, connected, since}; any failure is a transfer that did not connect."""
        ident, s = row["id"], self.settings
        config = self.transfer_config(row)
        if not config or not s.transfers:
            return None
        if not config["number"].startswith(s.prefixes):
            log.warning("call %s transfer skipped: staff number outside the allowed prefixes", ident)
            return None
        hour = int(self.clock() + IST) // 3600 % 24
        if not config["hours"]["start"] <= hour < config["hours"]["end"] or ident in self.ended:
            return None  # outside its hours, or the caller has already gone
        say(agent.CONNECTING.get(language, agent.CONNECTING["English"]))  # the call's language, detected or switched
        room, tried, status = ident + "-staff", {"attempted": False, "connected": False, "since": None}, "error"
        if ident in self.ended:  # gone during the connecting line: nobody to connect
            log.info("call %s transfer not tried: caller gone", ident)
            return tried
        tried["attempted"] = True
        try:
            self.media.create_room(room)
            status = self.ring(ident, channel, config["number"], room)
            if status == "answered":
                tried["since"] = self.clock()
                if config["announce"] and ident not in self.ended:
                    staff = self.media.connect(room)
                    try:
                        staff.play(self.speech.speak(agent.summary(language, reason, transcript,
                                                                   config.get("caller")), language))
                    finally:
                        staff.close()
                if ident not in self.ended:
                    self.telephony.transfer(ident, room, ident)
                    tried["connected"], status = True, "connected"
        except Exception as error:
            log.warning("call %s transfer failed: %s", ident, type(error).__name__)
        log.info("call %s transfer %s", ident, status)
        return tried

    def ring(self, ident, channel, number, room):
        """Ring the staff number on a worker thread while the caller hears hold audio. The dial result."""
        done = {}

        def dial():
            try:
                done["status"] = self.telephony.dial_staff(ident, number, room, self.settings.ring_seconds)
            except Exception as error:
                done["error"] = error
        worker = threading.Thread(target=dial, daemon=True)
        worker.start()
        try:
            channel.play(HOLD)
            while worker.is_alive() and ident not in self.ended:
                channel.play(HOLD)
        finally:
            worker.join()  # even when hold audio fails, so a leg answered late is still there to drop
        if "error" in done:
            raise done["error"]
        return done["status"]

    def drop_staff(self, ident):
        try:
            self.telephony.drop_staff(ident, ident + "-staff")
        except Exception as error:
            log.warning("call %s staff leg not ended: %s", ident, type(error).__name__)

    # --- terminal events ---------------------------------------------------------------------------------------
    def finish(self, ident, result):
        row, end = self.store.call(ident), self.clock()
        seconds = max(1, min(86400, math.ceil(end - row["answered"])))
        language = result.language or row["language"]  # detected or changed during the call
        reason = "; ".join(filter(None, [result.reason, *result.notes])) or None
        data = {"call_id": ident, "tenant": row["tenant"], "direction": row["direction"], "number": row["number"],
                "language": language, "outcome": result.outcome, "transcript": fit(result.transcript),
                "seconds": seconds, "started_at": int(row["answered"]), "intent_id": row["intent"]}
        if tried := result.transfer:  # staff leg seconds, from the staff answer to the end; not billed separately
            data["transfer"] = {"attempted": tried["attempted"], "connected": tried["connected"],
                                "seconds": min(86400, math.ceil(tried.get("until", end) - tried["since"]))
                                if tried["since"] else 0}
        self.close(ident, ["live"], "completed", "call.completed", data,
                   outcome=result.outcome, reason=reason, ended=end, seconds=seconds, language=language)
        self.ended.discard(ident)

    def fail(self, ident, reason):
        row = self.store.call(ident)
        if not row["intent"]:
            # The contract's call.failed is for campaign intents only: anything else just ends here.
            self.move(ident, ["queued", "dialing"], "failed", reason=reason, ended=self.clock())
            return
        # Exactly the fields CONTROL_PLANE.md lists for call.failed; the app refuses any other field, and no number is sent.
        data = {"call_id": ident, "tenant": row["tenant"], "intent_id": row["intent"], "reason": reason}
        self.close(ident, ["queued", "dialing"], "failed", "call.failed", data, reason=reason, ended=self.clock())

    def close(self, ident, before, after, kind, data, **values):
        event = "evt_" + secrets.token_hex(12)
        body = json.dumps({"id": event, "version": 1, "type": kind, "data": data}, ensure_ascii=False,
                          separators=(",", ":")).encode()
        with self.store.tx() as db:
            if not advance(db, ident, before, after, **values):
                return
            withheld = self.settings.mode == "fake" and not self.settings.fake_events
            db.execute("INSERT INTO events VALUES(?,?,?,?,?,0,NULL,?,?)", (event, ident, kind, body,
                       "withheld" if withheld else "pending", int(time.time()), int(time.time())))
        log.info("call %s %s", ident, after)
        if not withheld:
            self.spawn(lambda: self.deliver(event))

    def sign(self, body):
        stamp = str(int(time.time()))  # the app checks this against its own clock, so never the call clock
        mac = hmac.new(self.settings.secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
        return {"Content-Type": "application/json", "X-Voice-Time": stamp, "X-Voice-Signature": "sha256=" + mac}

    def deliver(self, event):
        """POST one event, signed afresh on each attempt. Retries only a timeout, a connection that never
        opened, or a 5xx, with backoff; a delivered event's body is cleared."""
        with self.store.tx() as db:  # claim it, so a periodic retry never sends it twice at once
            row = db.execute("SELECT * FROM events WHERE id=? AND state IN ('pending','undelivered')", (event,)).fetchone()
            if row:
                db.execute("UPDATE events SET state='sending' WHERE id=?", (event,))
        if not row:
            return None
        body, status, attempts = row["body"], 0, row["attempts"]
        for wait in (*BACKOFF, None):
            attempts += 1
            try:
                status = self.http.post(self.settings.app_url + "/api/control-plane/events", content=body,
                                        headers=self.sign(body)).status_code
                if status < 500:
                    break
            except (httpx.TimeoutException, httpx.ConnectError) as error:
                status = 0
                log.warning("event %s attempt %d: %s", event, attempts, type(error).__name__)
            except httpx.HTTPError as error:
                status = 0
                log.warning("event %s not sent: %s", event, type(error).__name__)
                break
            if wait is not None:
                self.sleep(wait)
        state = "delivered" if 200 <= status < 300 else "rejected" if 300 <= status < 500 else "undelivered"
        with self.store.tx() as db:
            db.execute("UPDATE events SET state=?,attempts=?,status=?,updated=?,body=CASE WHEN ?='delivered' "
                       "THEN NULL ELSE body END WHERE id=?", (state, attempts, status, int(time.time()), state, event))
        log.info("event %s %s (HTTP %s)", event, state, status or "none")
        return state

    def retry(self):
        """Send every undelivered event again under its own id. Run periodically."""
        with self.store.tx() as db:
            pending = [r["id"] for r in db.execute("SELECT id FROM events WHERE state='undelivered'")]
        for event in pending:
            self.deliver(event)

    def recover(self):
        """At start-up: calls caught mid-flight by a restart go to review (check the provider by call id before
        acting) and are hung up if they may still be ringing or connected; events whose delivery was cut short
        become undelivered, for the periodic retry."""
        with self.store.tx() as db:
            ringing = [dict(r) for r in db.execute(
                "SELECT id,state,provider FROM calls WHERE state IN ('dialing','live') AND provider IS NOT NULL")]
            stuck = db.execute("UPDATE calls SET state='review' WHERE state IN ('queued','dialing','live')").rowcount
            db.execute("UPDATE events SET state='undelivered' WHERE state IN ('pending','sending')")
        if stuck:
            log.warning("%d calls were in flight at start-up and need review", stuck)
        for row in ringing:  # best effort: nobody is left on a line the engine no longer runs
            try:
                self.telephony.hang_up(row["provider"], ringing=row["state"] == "dialing")
            except Exception as error:
                log.warning("call %s hang-up at start-up failed: %s", row["id"], type(error).__name__)
