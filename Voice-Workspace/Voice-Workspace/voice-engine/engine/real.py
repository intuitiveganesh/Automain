"""Real provider adapters: Plivo (telephony), LiveKit (media), Sarvam (speech), Gemini and OpenAI (brain).

UNVERIFIED AGAINST THE LIVE APIS. Every endpoint, field and header here was written from memory of the vendors'
public REST documentation and has never been called: no accounts or keys exist yet. Check each one against the
vendor's current docs and a sandbox account before any live use. Tests never construct a network call here.
Keys are passed in from settings and never logged.
"""
import asyncio
import base64
import hashlib
import hmac
import io
import json
import queue
import threading
import time
import wave
from array import array
from urllib.parse import parse_qsl, urlsplit

import httpx

from .config import LANGUAGES


def client(timeout=15):
    return httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False)


def plivo_v3(url, params, nonce, token):
    """Plivo signature V3 for a POST (unverified, from plivo-python's validate_v3_signature as remembered):
    base64 HMAC-SHA256 with the auth token over the URL (sorted query, if any, then "."), every form parameter as
    key then value sorted by key with no separators, then "." and the nonce. Unlike V2 it covers the body."""
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}{parts.path}"
    query = sorted(parse_qsl(parts.query, keep_blank_values=True))
    if query:
        base += "?" + "&".join(f"{k}={v}" for k, v in query) + ("." if params else "")
    base += "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), f"{base}.{nonce}".encode(), hashlib.sha256).digest()).decode()


def plivo_valid(url, headers, params, token):
    """The nonce if X-Plivo-Signature-V3 (one of its comma-separated values) matches, else None."""
    nonce = headers.get("x-plivo-signature-v3-nonce", "")
    given = [s.strip() for s in headers.get("x-plivo-signature-v3", "").split(",")]
    expected = plivo_v3(url, params, nonce, token).encode()
    return nonce if nonce and any(hmac.compare_digest(expected, s.encode()) for s in given) else None


class Plivo:
    """Unverified: Plivo Voice API, Call create, Call delete and Request delete, and V3 webhook signatures."""

    def __init__(self, auth_id, auth_token, caller_id):
        self.api = f"https://api.plivo.com/v1/Account/{auth_id}/Call/"
        self.auth, self.token, self.caller, self.http = (auth_id, auth_token), auth_token, caller_id, client()

    def place_call(self, call_id, to, answer_url, hangup_url, time_limit):
        res = self.http.post(self.api, auth=self.auth, json={
            "from": self.caller.lstrip("+"), "to": to.lstrip("+"), "answer_url": answer_url, "answer_method": "POST",
            "hangup_url": hangup_url, "hangup_method": "POST", "ring_timeout": 30, "time_limit": time_limit})
        res.raise_for_status()
        return res.json()["request_uuid"]

    def hang_up(self, provider_id, ringing=False):
        # A call not yet answered is cancelled by its request id (Request/), a connected one by its call id.
        api = self.api.replace("/Call/", "/Request/") if ringing else self.api
        res = self.http.delete(api + provider_id + "/", auth=self.auth)
        if res.status_code != 404:  # already over
            res.raise_for_status()

    def verify(self, url, headers, params):
        return plivo_valid(url, headers, params, self.token)


class PlivoLiveKit(Plivo):
    """Plivo for the caller leg, and the staff leg of a warm transfer through LiveKit SIP: an outbound SIP trunk
    (LIVEKIT_SIP_TRUNK_ID, for example over Plivo Zentrunk) rings the staff number into a briefing room, and
    MoveParticipant bridges the answered leg into the caller's room. UNVERIFIED: the Twirp methods
    CreateSIPParticipant (sip_trunk_id, sip_call_to, room_name, participant_identity, ringing_timeout,
    wait_until_answered), MoveParticipant and RemoveParticipant, the sip.call and roomAdmin grants, and where a
    failed call's SIP status code appears in the error (read here from meta.sip_status_code)."""
    # SIP status codes for a call that was not answered: busy, declined, or no answer.
    SIP = {"486": "busy", "600": "busy", "603": "declined", "408": "no-answer", "480": "no-answer", "487": "no-answer"}

    def __init__(self, auth_id, auth_token, caller_id, url, key, secret, trunk):
        super().__init__(auth_id, auth_token, caller_id)
        self.lk, self.key, self.secret, self.trunk = url.replace("wss://", "https://", 1), key, secret, trunk

    def twirp(self, method, body, token, timeout=15):
        return self.http.post(f"{self.lk}/twirp/livekit.{method}", json=body, timeout=timeout,
                              headers={"Authorization": "Bearer " + token})

    def admin(self, room):
        return livekit_token(self.key, self.secret, "voice-engine", {"roomAdmin": True, "room": room})

    def dial_staff(self, call_id, to, room, ring_timeout):
        token = livekit_token(self.key, self.secret, "voice-engine", {"roomAdmin": True, "room": room},
                              sip={"call": True})
        res = self.twirp("SIP/CreateSIPParticipant", {
            "sip_trunk_id": self.trunk, "sip_call_to": to, "room_name": room, "participant_identity": "staff-" + call_id,
            "ringing_timeout": f"{ring_timeout}s", "wait_until_answered": True}, token, timeout=ring_timeout + 15)
        if res.is_success:
            return "answered"
        try:
            code = str(res.json().get("meta", {}).get("sip_status_code", ""))
        except ValueError:
            code = ""
        return self.SIP.get(code, "failed")

    def transfer(self, call_id, room, to_room):
        self.twirp("RoomService/MoveParticipant", {"room": room, "identity": "staff-" + call_id,
                                                   "destination_room": to_room}, self.admin(room)).raise_for_status()

    def drop_staff(self, call_id, room):
        for where in (room, call_id):  # the briefing room, or the caller's room after a bridge
            res = self.twirp("RoomService/RemoveParticipant", {"room": where, "identity": "staff-" + call_id},
                             self.admin(where))
            if res.status_code != 404:  # not there
                res.raise_for_status()


def livekit_token(key, secret, identity, grants, ttl=3600, sip=None):
    """A LiveKit access token: an HS256 JWT with the API key as issuer, the video grants and, for SIP calls, the
    sip grants (unverified)."""
    def part(data):
        return base64.urlsafe_b64encode(json.dumps(data, separators=(",", ":")).encode()).rstrip(b"=")
    stamp = int(time.time())
    claims = {"iss": key, "sub": identity, "nbf": stamp, "exp": stamp + ttl, "video": grants}
    if sip:
        claims["sip"] = sip
    head = part({"alg": "HS256", "typ": "JWT"}) + b"." + part(claims)
    mac = hmac.new(secret.encode(), head, hashlib.sha256).digest()
    return (head + b"." + base64.urlsafe_b64encode(mac).rstrip(b"=")).decode()


class LiveKit:
    """Unverified: LiveKit server API (Twirp RoomService/CreateRoom) and LiveKit SIP. The SIP inbound trunk takes
    the call Plivo dials to sip:{room}@LIVEKIT_SIP_HOST and a dispatch rule puts it in that room (see README)."""

    def __init__(self, url, key, secret, sip_host):
        self.url, self.key, self.secret, self.sip_host, self.http = url, key, secret, sip_host, client()

    def create_room(self, room):
        token = livekit_token(self.key, self.secret, "voice-engine", {"roomCreate": True})
        res = self.http.post(self.url.replace("wss://", "https://", 1) + "/twirp/livekit.RoomService/CreateRoom",
                             json={"name": room, "empty_timeout": 120, "max_participants": 4},
                             headers={"Authorization": "Bearer " + token})
        res.raise_for_status()

    def sip_uri(self, room):
        return f"sip:{room}@{self.sip_host}"

    def connect(self, room):
        token = livekit_token(self.key, self.secret, "agent-" + room,
                              {"roomJoin": True, "room": room, "canPublish": True, "canSubscribe": True})
        return LiveKitChannel(self.url, token)


class LiveKitChannel:
    """Unverified, and needs the optional LiveKit SDK (requirements-livekit.txt). Joins the room, hears the phone
    participant as 16 kHz mono audio and speaks through a published track. Turn-taking is a plain loudness check."""
    RATE, LOUD, QUIET_END, LONGEST_TURN = 16000, 500, 0.8, 30

    def __init__(self, url, token):
        from livekit import rtc  # optional dependency, imported only in live mode
        self.rtc, self.frames, self.gone = rtc, queue.Queue(), False
        self.loop = asyncio.new_event_loop()
        threading.Thread(target=self.loop.run_forever, daemon=True).start()
        try:
            self.run(self.join(url, token))
        except BaseException:
            self.loop.call_soon_threadsafe(self.loop.stop)
            raise

    def run(self, coroutine, timeout=30):
        return asyncio.run_coroutine_threadsafe(coroutine, self.loop).result(timeout)

    async def join(self, url, token):
        rtc = self.rtc
        self.room = rtc.Room()

        @self.room.on("track_subscribed")
        def heard(track, publication, participant):
            if track.kind == rtc.TrackKind.KIND_AUDIO:
                asyncio.ensure_future(self.pump(track))

        self.room.on("participant_disconnected", lambda participant: self.frames.put(None))
        self.room.on("disconnected", lambda *args: self.frames.put(None))
        await self.room.connect(url, token)
        self.source = rtc.AudioSource(self.RATE, 1)
        track = rtc.LocalAudioTrack.create_audio_track("agent", self.source)
        await self.room.local_participant.publish_track(
            track, rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE))
        for _ in range(100):  # wait up to 10 s for the phone leg, so the caller hears the greeting
            if self.room.remote_participants:
                break
            await asyncio.sleep(0.1)

    async def pump(self, track):
        async for event in self.rtc.AudioStream(track, sample_rate=self.RATE, num_channels=1):
            self.frames.put(bytes(event.frame.data))

    def listen(self, timeout):
        """One turn: starts at the first loud frame and ends after QUIET_END seconds of quiet."""
        audio, quiet, start = bytearray(), 0, time.monotonic()
        while not self.gone:
            try:
                frame = self.frames.get(timeout=0.5)
            except queue.Empty:
                frame = b""
            if frame is None:
                self.gone = True
                break
            samples = array("h", frame[: len(frame) // 2 * 2])
            loud = bool(samples) and (sum(s * s for s in samples) / len(samples)) ** 0.5 > self.LOUD
            if audio or loud:
                audio += frame
                quiet = 0 if loud else quiet + len(samples)
            if audio and (quiet >= self.RATE * self.QUIET_END or len(audio) >= self.RATE * 2 * self.LONGEST_TURN):
                return wav(bytes(audio), self.RATE)
            if not audio and time.monotonic() - start >= timeout:
                return None
        return None

    def play(self, audio):
        with wave.open(io.BytesIO(audio)) as clip:
            if clip.getframerate() != self.RATE or clip.getnchannels() != 1 or clip.getsampwidth() != 2:
                raise ValueError("Speech audio must be 16 kHz mono 16-bit")
            pcm = clip.readframes(clip.getnframes())
        step = self.RATE // 50 * 2  # 20 ms

        async def speak():
            for i in range(0, len(pcm), step):
                chunk = pcm[i:i + step]
                await self.source.capture_frame(self.rtc.AudioFrame(chunk, self.RATE, 1, len(chunk) // 2))
            if hasattr(self.source, "wait_for_playout"):
                await self.source.wait_for_playout()
        self.run(speak(), timeout=120)
        while True:  # drop what the line heard while the agent spoke (echo), but keep a hang-up
            try:
                if self.frames.get_nowait() is None:
                    self.gone = True
            except queue.Empty:
                break

    def left(self):
        """Set by listen() or play() once a participant_disconnected (or the room's disconnect) was seen."""
        return self.gone

    def close(self):
        try:
            self.run(self.room.disconnect(), timeout=10)
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)


def wav(pcm, rate):
    out = io.BytesIO()
    with wave.open(out, "wb") as clip:
        clip.setnchannels(1)
        clip.setsampwidth(2)
        clip.setframerate(rate)
        clip.writeframes(pcm)
    return out.getvalue()


class Sarvam:
    """Unverified: Sarvam AI speech-to-text and text-to-speech REST APIs."""
    API = "https://api.sarvam.ai"

    def __init__(self, key, stt_model="saarika:v2.5", tts_model="bulbul:v2", speaker="anushka"):
        self.headers, self.stt_model, self.tts_model, self.speaker = {"api-subscription-key": key}, stt_model, tts_model, speaker
        self.http = client(20)

    def transcribe(self, audio, language):
        res = self.http.post(self.API + "/speech-to-text", headers=self.headers,
                             files={"file": ("turn.wav", audio, "audio/wav")},
                             data={"model": self.stt_model, "language_code": LANGUAGES[language]})
        res.raise_for_status()
        return res.json()["transcript"]

    def detect_language(self, audio):
        """Unverified: speech-to-text with language_code "unknown" asks Sarvam to identify the language, and the
        response is assumed to carry it as `language_code` (e.g. hi-IN). Returns (text, language name or None)."""
        res = self.http.post(self.API + "/speech-to-text", headers=self.headers,
                             files={"file": ("turn.wav", audio, "audio/wav")},
                             data={"model": self.stt_model, "language_code": "unknown"})
        res.raise_for_status()
        body = res.json()
        code = body.get("language_code")
        return body["transcript"], next((name for name, known in LANGUAGES.items() if known == code), None)

    def speak(self, text, language):
        res = self.http.post(self.API + "/text-to-speech", headers=self.headers, json={
            "text": text, "target_language_code": LANGUAGES[language], "speaker": self.speaker,
            "model": self.tts_model, "speech_sample_rate": LiveKitChannel.RATE})
        res.raise_for_status()
        return base64.b64decode(res.json()["audios"][0])


class Gemini:
    """Unverified: Google Gemini API generateContent."""

    def __init__(self, key, model="gemini-2.5-flash"):
        self.url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        self.headers, self.http = {"x-goog-api-key": key}, client(10)

    def chat(self, system, turns):
        res = self.http.post(self.url, headers=self.headers, json={
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "model" if t["role"] == "assistant" else "user", "parts": [{"text": t["text"]}]}
                         for t in turns],
            "generationConfig": {"temperature": 0.2, "maxOutputTokens": 200}})
        res.raise_for_status()
        return res.json()["candidates"][0]["content"]["parts"][0]["text"]


class OpenAI:
    """Unverified: OpenAI Chat Completions API."""

    def __init__(self, key, model="gpt-4o-mini"):
        self.headers, self.model, self.http = {"Authorization": "Bearer " + key}, model, client(10)

    def chat(self, system, turns):
        res = self.http.post("https://api.openai.com/v1/chat/completions", headers=self.headers, json={
            "model": self.model, "temperature": 0.2, "max_completion_tokens": 200,
            "messages": [{"role": "system", "content": system}]
                        + [{"role": t["role"], "content": t["text"]} for t in turns]})
        res.raise_for_status()
        return res.json()["choices"][0]["message"]["content"]


def build(env):
    """The four live adapters from vendor settings that config.load has already checked are present."""
    brains = {}
    if env.get("GEMINI_API_KEY"):
        brains["Gemini"] = Gemini(env["GEMINI_API_KEY"], env.get("GEMINI_MODEL") or "gemini-2.5-flash")
    if env.get("OPENAI_API_KEY"):
        brains["OpenAI"] = OpenAI(env["OPENAI_API_KEY"], env.get("OPENAI_MODEL") or "gpt-4o-mini")
    return (PlivoLiveKit(env["PLIVO_AUTH_ID"], env["PLIVO_AUTH_TOKEN"], env["PLIVO_FROM_NUMBER"], env["LIVEKIT_URL"],
                         env["LIVEKIT_API_KEY"], env["LIVEKIT_API_SECRET"], env.get("LIVEKIT_SIP_TRUNK_ID", "")),
            LiveKit(env["LIVEKIT_URL"], env["LIVEKIT_API_KEY"], env["LIVEKIT_API_SECRET"], env["LIVEKIT_SIP_HOST"]),
            Sarvam(env["SARVAM_API_KEY"], env.get("SARVAM_STT_MODEL") or "saarika:v2.5",
                   env.get("SARVAM_TTS_MODEL") or "bulbul:v2", env.get("SARVAM_SPEAKER") or "anushka"),
            brains)
