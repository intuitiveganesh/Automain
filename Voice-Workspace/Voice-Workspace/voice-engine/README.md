# Voice engine (pilot)

> **Practice and testing only.** Live calls run on the Control Plane agent, which fetches its profile from the app at every call start (`GET /api/control-plane/agents/{agent}/profile`) and calls the app's tool gateway (see [../saas/CONTROL_PLANE.md](../saas/CONTROL_PLANE.md)). This bundled engine is not the live agent.

The Control Plane side of the app's live voice contract ([../saas/CONTROL_PLANE.md](../saas/CONTROL_PLANE.md)): it takes call intents from the app, places and runs the call, and posts a signed `call.completed` or `call.failed` event back. Architecture: **Plivo** (telephony) → **LiveKit** (media, SIP) → **Sarvam** (Hindi, Marathi and English speech) → **Gemini or OpenAI** (the conversation).

**Status.** Off unless configured: `VOICE_ENGINE_MODE` has no default and the service refuses to start without it. *Fake* mode uses fake providers that never dial or call a vendor, talks only to an app on this machine, and sends that app no events unless `VOICE_ENGINE_FAKE_EVENTS=1` (the app bills every event as a real call). *Live* mode needs every vendor key and refuses to start without them. Free-form AI answers are off unless `VOICE_ENGINE_BRAIN=answers` (an owner decision is pending). **Every real adapter is unverified against the live API**: they were written from memory of the vendors' REST docs, no account or key exists yet, and tests never call them.

## Run it

Python 3.12, from this folder:

```bash
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python -r requirements.txt
.venv/bin/python -m unittest            # 89 tests (84 engine + 5 with the app in-process), no network
VOICE_ENGINE_APP_SOURCE=<path to an app saas/ folder> .venv/bin/python -m unittest tests.test_with_app  # another app copy
VOICE_ENGINE_MODE=fake VOICE_ENGINE_TENANT=sandbox VOICE_ENGINE_SECRET=<same as the app's VOICE_CP_SECRET> \
VOICE_ENGINE_APP_URL=http://127.0.0.1:8133 VOICE_ENGINE_PROFILES=profiles.example.json \
.venv/bin/python -m engine              # fake mode on 127.0.0.1:8132
```

Live mode also needs `uv pip install -r requirements-livekit.txt` (the LiveKit SDK, used only to join rooms).

## Endpoints

| Route | Auth | Purpose |
|---|---|---|
| `POST /v1/calls` | `Authorization: Bearer VOICE_ENGINE_SECRET` | Accept a call intent (body below). 201 new, 200 for a repeated idempotency key with the same body, 409 for the same key with a different body. 401 bad key, 403 other tenant or no owner approval, 409 inactive profile, 413 over 16 KB, 422 malformed, unknown field, bad number, a number outside `VOICE_ENGINE_ALLOWED_PREFIXES`, unknown profile or language. |
| `GET /v1/calls/{call_id}` | Bearer | `call_id`, `tenant_id`, `test`, `channel`, `direction`, `state`, plus `reason` when failed and `outcome`, `seconds` when completed. |
| `POST /plivo/{call_id}/{token}/answer` | Plivo signature + per-call token | The callee picked up: starts the agent and answers Plivo with XML that dials `sip:{call_id}@LIVEKIT_SIP_HOST`. Asked again for a live call it dials the same room and starts nothing; for a call that is over it answers `<Hangup/>`. |
| `POST /plivo/{call_id}/{token}/hangup` | same | Before an answer: `call.failed`. During the call: ends it. |
| `POST /plivo/inbound`, `POST /plivo/inbound/hangup` | Plivo signature | A caller rang the Plivo number (only with `VOICE_ENGINE_INBOUND_PROFILE`; otherwise a short message and hang-up). One call per Plivo `CallUUID` (unique index): a repeat dials the same room and starts nothing. |
| `GET /health` | none | `{"mode": "fake"}` or `live`. |

Plivo webhooks must carry a valid **signature V3** (`X-Plivo-Signature-V3`, HMAC-SHA256 with the auth token over the public URL, every POST parameter and the nonce, so the body cannot be swapped) and a nonce never seen before (`X-Plivo-Signature-V3-Nonce`, remembered for 7 days); anything else gets 401. Handlers only read the request on the event loop; SQLite, vendor calls and event delivery run in worker threads, so a slow app or vendor never stalls other webhooks.

The intent body is exactly what `saas/live.py` (campaign calls) and `saas/connectors.py` (the sim command) send: `tenant`, `direction` (`outbound`), `channel` (`pstn` or `sim`), `to` (E.164, or empty for sim), `test`, `owner_approved`, `reason`, `profile`, optional `language` and `intent_id`, `idempotency_key`, and an optional `transfer` (below). **`test: true` or `channel: "sim"` never reaches telephony, media, speech or the Brain**: the call is stored as `simulated`, nothing else happens and no event is sent (a sim event would be billed by the app as a real call).

### Call states and events

`queued → dialing → live → completed`, or `failed` with reason `no_answer`, `busy`, `failed` or `cancelled` (from Plivo's `CallStatus`). `review` marks calls caught mid-flight by a restart: at start-up the engine also tries to hang up any that were `dialing` (cancel by request id) or `live` (by call id), logging only the error type if that fails; check Plivo by call id before acting. Each call gets one terminal event, written in the same transaction as its state change (an outbox) and then posted to `{VOICE_ENGINE_APP_URL}/api/control-plane/events`:

- Headers `X-Voice-Time` (Unix seconds) and `X-Voice-Signature` = `sha256=` + hex HMAC-SHA256 with the shared secret over time, `.`, raw body. Signed afresh on every attempt, with the same event id.
- `call.completed` data is exactly the contract's fields: `call_id`, `tenant`, `direction`, `number`, `language`, `outcome`, `transcript` (trimmed to 500 lines of 2,000 characters and under 256 KB), `seconds` (connected, rounded up, at least 1), `started_at` (when the call was answered), `intent_id`.
- When a warm transfer was tried, `call.completed` data also has `transfer`: `{"attempted": true, "connected": true|false, "seconds": n}`, where `seconds` is the staff leg's connected time (staff answer until a party leaves or the call ends, rounded up; 0 if staff never answered). `attempted` is false only when the caller hung up during the connecting line, before staff were rung. `seconds` at the top level stays the caller leg's connected time, which the app bills. No transfer tried, no `transfer` field.
- `call.failed` data is exactly `call_id`, `tenant`, `intent_id`, `reason` (no number), and is sent only for campaign intents; a call without an intent that never connects just ends. The app (integration branch `integration/next`) marks the campaign row `unreached` with that reason; this branch's older `saas/` copy still ignores it.
- Delivery runs on a background thread, never inside a web request. Retries on a timeout, a connection that never opened, or a 5xx: 7 attempts with 1, 2, 4, 8, 16 and 32 s between them. A 3xx or 4xx is final (`rejected`). An event still undelivered is sent again at start-up and then every 5 minutes, always under its own id. A delivered event's body is cleared from the database. In fake mode without `VOICE_ENGINE_FAKE_EVENTS=1` events are stored as `withheld` and never sent.

## Settings

Secrets only from the environment. Logs carry call and event ids, states and HTTP status codes only: never a key, a phone number, audio or what was said. The uvicorn access log is off because webhook paths carry per-call tokens.

| Variable | Needed | Meaning |
|---|---|---|
| `VOICE_ENGINE_MODE` | yes | `fake` or `live`; no default |
| `VOICE_ENGINE_FAKE_EVENTS` | no | `1` lets fake mode send events to the (loopback) app, which bills them like real calls |
| `VOICE_ENGINE_BRAIN` | no | `off` (default): unmatched questions get the fallback answer. `answers`: the guarded Brain answers them |
| `VOICE_ENGINE_ALLOWED_PREFIXES` | no | Comma-separated destination prefixes a call may dial, default `+91`; others get 422 |
| `VOICE_ENGINE_TENANT` | yes | The app's `VOICE_CP_TENANT` |
| `VOICE_ENGINE_SECRET` | yes | The app's `VOICE_CP_SECRET` (16+ characters): Bearer key for intents and HMAC key for events |
| `VOICE_ENGINE_APP_URL` | yes | App root for events: `https://`, or `http://` only on 127.0.0.1/localhost. Fake mode accepts only a loopback host |
| `VOICE_ENGINE_PROFILES` | yes | Profiles file (below) |
| `VOICE_ENGINE_DB` | no | SQLite file, default `data/engine.sqlite3` |
| `VOICE_ENGINE_PUBLIC_URL` | live | Public `https://` root Plivo calls back on; also the URL webhook signatures are checked against |
| `VOICE_ENGINE_INBOUND_PROFILE` | no | Profile for inbound calls; inbound is off without it |
| `VOICE_ENGINE_MAX_SECONDS` | no | Longest call, default 600 (30–3600). Plivo also gets this + 30 s as a hard limit |
| `VOICE_ENGINE_SILENCE_SECONDS` | no | Silence that ends the call, default 10 (2–60) |
| `VOICE_ENGINE_TRANSFER_RING_SECONDS` | no | How long a staff number rings in a warm transfer, default 25 (5–60) |
| `VOICE_ENGINE_HOST`, `VOICE_ENGINE_PORT` | no | Default 127.0.0.1:8132 |
| `VOICE_ENGINE_APP_SOURCE` | tests only | The app's `saas/` folder for `tests/test_with_app.py`, default `../saas` |
| `PLIVO_AUTH_ID`, `PLIVO_AUTH_TOKEN`, `PLIVO_FROM_NUMBER` | live | Plivo account and the caller ID to dial from |
| `LIVEKIT_URL`, `LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, `LIVEKIT_SIP_HOST` | live | LiveKit project (`wss://…`), API key pair and its SIP host |
| `LIVEKIT_SIP_TRUNK_ID` | live, for transfers | LiveKit outbound SIP trunk that rings staff numbers. Without it live mode never tries a warm transfer (fake mode always may) |
| `SARVAM_API_KEY` | live | Sarvam; optional `SARVAM_STT_MODEL` (default `saarika:v2.5`), `SARVAM_TTS_MODEL` (`bulbul:v2`), `SARVAM_SPEAKER` (`anushka`) |
| `GEMINI_API_KEY` / `OPENAI_API_KEY` | live, per model used | Only for the models the profiles name; optional `GEMINI_MODEL` (default `gemini-2.5-flash`), `OPENAI_MODEL` (`gpt-4o-mini`) |

### Profiles

The intent names a `profile` (the app's `VOICE_CP_PROFILE`, default `assistant@draft`). The profiles file maps each name to the app's saved agent config (`name`, `provider`, `model` `Gemini` or `OpenAI`, `active`, `greeting`, `answer`, `knowledge`, `escalation`) plus the workspace's `languages` and `outcomes` names; `outcomes` must include `Escalated` and every language must be English, Hindi or Marathi. Optional, engine only: `greetings`, one greeting per language of the profile (at most 300 characters each), used to open calls in that language and, on inbound calls, also to greet in the profile's second language (below). The app has no such field yet. An optional `transfer` (`number` E.164, `hours` `{start, end}` in IST, `announce`, default true) is the warm transfer for **inbound** calls; `hours` is required here because the engine does not know the workspace's calling hours. For example `"transfer": {"number": "+910000000777", "hours": {"start": 9, "end": 18}, "announce": true}`; the example file has none, so copying it never rings anyone. See [profiles.example.json](profiles.example.json) (fictional). The engine refuses to start on an invalid file. **Today the file is copied by hand from the app**: edits in the app do not reach the engine until it is updated and the engine restarted.

## The conversation and which parts are AI

`engine/agent.py`, per answered call, in the call's language (next section):

1. Say the profile's greeting for that language (`greetings`, else `greeting`); an inbound call also says the greeting for the profile's second language when `greetings` has one, each in its own voice. Then each caller turn is heard (Sarvam speech-to-text), its language checked, and handled in this order:
2. **Escalation rules (deterministic).** An escalation keyword, or no matching answer when "escalate when unanswered" is on, hands the call to a person (so do a Brain `HANDOFF` and a Brain failure, step 5). With no warm transfer to try, the agent says the app's own call-back line and ends the call as `Escalated`. A warm transfer is below.
3. **Goodbye (deterministic).** A goodbye word of any of the profile's languages ends the call with a farewell in the call's language ("ok bye" ends a Hindi call). Word lists: English `bye`, `goodbye`; Hindi `अलविदा`, `बाय`; Marathi `बाय`, `निरोप` (to confirm).
4. **Approved answers (deterministic).** The answer whose keywords the caller uses most is said word for word. Matching is `engine/knowledge.py`, a byte-for-byte copy of `saas/knowledge.py` (a test fails if they drift), so it behaves exactly like the app's practice calls, including Devanagari suffixes (फीस matches फीसबद्दल).
5. **Unmatched questions.** By default (`VOICE_ENGINE_BRAIN=off`) the agent says the profile's fallback answer and keeps listening. **With `VOICE_ENGINE_BRAIN=answers` the Brain (AI)** answers instead, inside a system prompt built from the agent: the approved answers, the fallback answer, "never invent fees, prices, dates, times, names, offers or policies", "write every number in digits", and "reply HANDOFF when unsure". `HANDOFF`, an error or a timeout escalates. The reply is replaced by the fallback answer when it is empty, over 400 characters, or has any digit, number word (English, Hindi or Marathi, such as fifty, पचास, पन्नास, thousand, हज़ार, lakh), currency or percentage word or symbol (rupees, Rs, ₹, percent, %, टक्के, discount) that the approved text does not have. This is strict on purpose: a common Hindi word such as एक ("one", also "a") is enough to fall back.
6. The call also ends on silence (`VOICE_ENGINE_SILENCE_SECONDS`), the caller hanging up, or `VOICE_ENGINE_MAX_SECONDS`. A speech or media failure ends it as `Escalated`, keeping the transcript so far.
7. **Outcome (AI suggests, code decides).** An escalated call is `Escalated`. Otherwise the Brain suggests one outcome name; it is kept only if it is exactly one of the workspace's names, else `Escalated`.

### Which language a call runs in

`engine/language.py`, deterministic: no AI call decides it.

- **Inbound calls** start in the inbound profile's first language, greet (above), and take their language from the caller's **first confident turn among the first three** ("Hello?" or "हॅलो" first is fine). If none of the three is clear, the call keeps the first language and the call's `reason` in the engine says why, for example `Language unsure (too short); kept English` (fixed text, never the caller's words).
- **Outbound calls** keep the intent's language and transcribe in it, as before; they are not detected from the first turns and never use the speech provider's language identification, so only the word check below can change them.
- **One change, either direction.** Any call changes language at most once, and only after **two caller turns in a row** clearly in the same other language of the profile; an unsure turn breaks the row, and it never changes back. The reason records `Language changed from English to Hindi`.
- From then on the handoff and farewell lines, the Brain's "reply in" language (if on) and the speech voice follow the call's language, and `call.completed` carries it as `language`. Approved answers have one text each in the app, so they are said word for word, in the call's voice.
- **A turn's language**: on inbound calls, the speech adapter's language identification when it has one (`detect_language`; the Sarvam adapter asks its speech-to-text with `language_code=unknown` on every inbound turn, unverified) and it names a language of the profile and the turn has at least two words in letters (digits do not count); otherwise the check below. The provider alone never moves a call between Hindi and Marathi: when it names one of them and the words say the other, or the call is already in the other and the words do not agree, that turn is unsure. Only the profile's languages are ever picked.
- **The check** (word lists in `engine/language.py`, to confirm with a Hindi and a Marathi speaker): fewer than two words in Latin or Devanagari script is *too short*; both scripts with the smaller one over a third of the words is *mixed*. Devanagari: Marathi marker words (आहे, नाही, मला, मी, तुम्ही, काय, किती, सांगा, पाहिजे, आणि, बद्दल, …) against Hindi ones (है, नहीं, मुझे, मैं, आप, क्या, कितनी, चाहिए, बताइए, और, में, …); one side only decides, both or neither is unsure, except that Devanagari with no marker words is the profile's only Devanagari language if it has just one. Words both languages use (का, की, तो, हो, जी, हां) are left out. Latin: two or more Hinglish words (hai, nahi, kya, mujhe, aap, kitni, chahiye, batao, …) make it Hindi, one is *mixed*, none is English; English words and names (main, me, hi, to, mere, matlab, abhi) are left out. Romanised Marathi (mala, ahe) is read as English for now.

The AI parts are therefore the free-form answers in step 5 (only with `VOICE_ENGINE_BRAIN=answers`) and the outcome suggestion in step 7, which is on in both settings. Approved answers and escalation rules always win.

## Warm transfer

Off unless configured: outbound calls take it from the intent, inbound calls from the inbound profile.

```json
"transfer": {"number": "+910000000777", "hours": {"start": 9, "end": 18}, "announce": true,
             "caller": {"name": "Sample Lead", "reference": "l-1"}}
```

`number` E.164; `hours` IST, start inclusive, end exclusive (the app sends its default, the workspace's calling hours, when the owner sets none); `announce` whether the staff member hears the summary; `caller` optional, the name and reference the app holds for the lead (outbound only). Malformed fields get 422. The intent's transfer is stored with the call (`transfers` table) only for a call that will really be placed: **a `test` or `sim` intent never transfers** and keeps no staff number.

On escalation (step 2), in this order:

1. **Is there one to try?** Not when the caller has already hung up, when none is configured, when transfers are off (live mode without `LIVEKIT_SIP_TRUNK_ID`), when the staff number is outside `VOICE_ENGINE_ALLOWED_PREFIXES` (the same allowlist as callees; logged without the number), or outside its hours. Then the call ends exactly as before: the call-back line, `Escalated`, no `transfer` field.
2. **Connect.** The agent says "Connecting you to a member of our team. Please stay on the line." in the caller's language (Hindi and Marathi to confirm), and plays hold audio (a soft 0.2 s tone every 2 s, generated in code) while `Telephony.dial_staff` rings the staff number into a briefing room `{call_id}-staff` for up to `VOICE_ENGINE_TRANSFER_RING_SECONDS`.
3. **Brief.** When `announce` is on, the agent joins the briefing room and says `agent.summary()`: "Call transfer from the AI assistant. Caller: {name}. Reference: {reference}. Language: {language}. Reason: {escalation reason}. Last question: {the caller's last words}." Deterministic, no AI: only what the app sent and what this call produced; an unknown name says "Caller name not known." and an unknown reference is left out. It is spoken with the call language's voice (to confirm with the owner: staff may want English).
4. **Bridge.** `Telephony.transfer` moves the staff leg into the caller's room. The agent stays in the room and says nothing (what is said is not transcribed or kept) until the caller hangs up, someone leaves the room (`Channel.left()`), or `VOICE_ENGINE_MAX_SECONDS` from the answer. **When staff hang up first, the engine hangs up the caller at once**, with no call-back promise (they have just spoken to the team), so nobody sits on dead air or is billed for it. The staff leg is then ended (`drop_staff`).
5. **Not connected.** No answer, busy, declined, an error, or a failed briefing or bridge: the staff leg is ended, the caller hears the usual call-back line and the call ends `Escalated`, so the app creates its Human handoff task. A caller who hung up while staff rang is not bridged and hears nothing more. If hold audio fails while staff ring, the engine still waits for the dial result, so a late answer is ended too.

The outcome stays `Escalated` either way; the event's `transfer` field says what happened.

## Real wiring (runbook, unverified)

```
outbound: app campaign run -> POST /v1/calls -> Plivo Call API -> callee answers
          -> Plivo answer_url (this service) -> <Dial><User>sip:{call_id}@LIVEKIT_SIP_HOST</User></Dial>
inbound:  caller -> Plivo number -> Plivo application answer_url /plivo/inbound -> same <Dial>
both:     LiveKit SIP inbound trunk -> dispatch rule -> room {call_id} <- agent (this process) joins,
          hears the phone participant, Sarvam STT -> rules / answers / Brain -> Sarvam TTS -> track
          end -> Plivo hang-up -> signed event -> app /api/control-plane/events
```

1. **Plivo.** Buy or port an Indian number; complete Plivo's KYC and any TRAI/DLT registration Plivo requires for outbound calling. Set `PLIVO_FROM_NUMBER`. For inbound, create a Plivo application with answer URL `{PUBLIC_URL}/plivo/inbound` and hangup URL `{PUBLIC_URL}/plivo/inbound/hangup` (POST) and attach the number. Outbound calls carry their own per-call answer and hangup URLs.
2. **LiveKit.** Create a project (LiveKit Cloud or self-hosted with the SIP service). Create a SIP **inbound trunk** that accepts calls from Plivo's SIP signalling addresses (and, if possible, digest auth), and a **dispatch rule** that puts each call in the room named by the dialled SIP user, which is the engine's `call_id`. In LiveKit's terms this is probably a callee-based rule with an empty or matching room prefix: confirm, because the engine creates and joins the room `{call_id}`. Set `LIVEKIT_URL`, the API key pair, and `LIVEKIT_SIP_HOST` (the project's SIP domain). An alternative, not built, is LiveKit's outbound trunk dialling through Plivo's SIP trunking (Zentrunk) with `CreateSIPParticipant`, which would replace the Plivo Call API leg.
3. **Warm transfer (staff leg).** `real.PlivoLiveKit` keeps Plivo for the caller leg and rings staff through a LiveKit **outbound SIP trunk** (`LIVEKIT_SIP_TRUNK_ID`, for example over Plivo Zentrunk): Twirp `SIP/CreateSIPParticipant` into `{call_id}-staff` with `ringing_timeout` and `wait_until_answered`, then `RoomService/MoveParticipant` into the caller's room, and `RoomService/RemoveParticipant` to end it. The SIP status of a failed dial (486/600 busy, 603 declined, 408/480/487 no answer, else failed) is read from the error's `meta.sip_status_code`.
4. **Agent worker.** In this pilot the agent runs in a thread of this service per call. It needs the optional LiveKit SDK; turn-taking is a plain loudness check (0.8 s of quiet ends a turn) and there is no barge-in.
5. **Sarvam and the Brain.** Set `SARVAM_API_KEY` and the key for each model the profiles name. The engine asks Sarvam for 16 kHz WAV so it can be played into LiveKit unchanged.
6. **Public URL.** Serve this service behind TLS at `VOICE_ENGINE_PUBLIC_URL` (Plivo webhooks) and give the app that root as `VOICE_CP_URL`. Plivo webhooks are checked with signature V3 over that public URL and the POST parameters, a one-time nonce, and (outbound) the per-call path token.
7. **The app.** Set `VOICE_LIVE_CALLS=1` and the `VOICE_CP_*` binding with the same tenant and secret as here.

### Against the app locally

The engine sends events to `http://127.0.0.1:<port>` (loopback http is allowed). The app only posts intents to an `https://` `VOICE_CP_URL` with certificate checks and `trust_env=False`, so a plain local engine cannot receive the app's intents without a TLS endpoint whose certificate the app's httpx trusts. Two ways that work today:

- **In-process (tested):** `tests/test_with_app.py` runs the real app and this engine as TestClients: a campaign run in the app posts intents through `saas/live.py`, the fake call runs, and the app's own event handler verifies the signature and records the call.
- **Two processes, engine to app:** start the app on 8133 with `VOICE_LIVE_CALLS=1` and the `VOICE_CP_*` binding, start the engine with `VOICE_ENGINE_MODE=fake VOICE_ENGINE_FAKE_EVENTS=1 VOICE_ENGINE_APP_URL=http://127.0.0.1:8133`, and post an intent to the engine with curl (as the app would). The app records the call. Without an `intent_id` the app files it as an outbound call without a campaign, escalated with that reason.

In fake mode call ids start `c_fake_` and every call says the default script ("What are the fees?", "Thank you, bye"). **The app bills fake calls like real ones** (1 second each), which is why fake mode withholds events unless `VOICE_ENGINE_FAKE_EVENTS=1` and talks only to a loopback app: use it only with a practice workspace.

## Data

Its own SQLite file (`VOICE_ENGINE_DB`). `calls`: id, tenant, idempotency key and a hash of the intent, direction, channel, test flag, the full number (needed to dial and to report), language, profile, intent id, the per-call webhook token, state, reason, outcome, provider call id, times and connected seconds. `events`: id, call, type, body (until delivered), state, attempts, last HTTP status. `transfers`: the intent's transfer per outbound call, including the full staff number and the caller's name and reference. No audio is stored. There is no purge yet: numbers stay in `calls` (see later list).

## Unverified

Everything in `engine/real.py`: the warm transfer's LiveKit SIP calls above (method and field names, grants, error shape, whether removing a SIP participant hangs up the staff phone, and that LiveKit's `participant_disconnected` fires in the caller's room when the staff leg hangs up, which is how `LiveKitChannel.left()` sees it), hold audio and the summary through LiveKit; Plivo Call create/delete fields, the number format without `+`, `time_limit`, `CallStatus` values, cancelling a ringing call with `Request/{request_uuid}`, and signature V3 (rebuilt from memory of plivo-python's `validate_v3_signature`: URL, then each POST parameter as key then value sorted by key, then `.` and the nonce); LiveKit's Twirp `CreateRoom`, the JWT grant names, SIP trunk and dispatch rule behaviour, and the Python SDK calls (`Room`, `AudioStream`, `AudioSource`, `capture_frame`, `wait_for_playout`); Sarvam's endpoints, model names, speakers, `speech_sample_rate` and response fields, including language identification (`language_code=unknown` in, `language_code` out) and whether it is as accurate as a fixed language; Gemini `generateContent` and OpenAI Chat Completions fields and default model names. The loudness threshold and turn timings are guesses. The whole contract is itself a proposal (CONTROL_PLANE.md).

## Costs

Per-minute costs to confirm with vendors before any pricing decision: Plivo outbound and inbound per minute to Indian mobiles and the number rental; LiveKit SIP and agent minutes (Cloud) or hosting; Sarvam per audio minute (STT) and per character (TTS); Gemini or OpenAI per token. Nothing here has been measured.

## Contract gaps found

1. **`call.failed`** (resolved on `integration/next`): the app first refused the engine's extra fields with 422; the engine now sends exactly `call_id`, `tenant`, `intent_id`, `reason`, and the app marks the row `unreached`. Tested in-process against that app copy with `VOICE_ENGINE_APP_SOURCE`.
2. **The intent does not name the app's agent or its version.** Every campaign uses the one engine profile named by `VOICE_CP_PROFILE`, and approved answers reach the engine only by copying them into the profiles file.
3. **A repeated idempotency key with a different body** gets 409 here; the contract says "return the original call". The same body does return the original call.
4. **No insight in the event.** The app stores which approved answer was used, or why a call was escalated, for practice calls only; the event has no field for it.
5. `started_at` is not defined in the contract; the engine sends the answer time for completed calls.
6. Resolved: inbound calls detect the caller's language (above); `call.completed` already carried `language`, so the contract is unchanged. The language note stays in the engine's call `reason`: the event has no field for it (gap 4).
7. **Deploy order for warm transfer.** An app without the `transfer` field in its `call.completed` model refuses an event that carries one with 422, which the engine treats as final (`rejected`). Deploy the app before an engine that may transfer.
8. Inbound transfer settings live only in the hand-copied profiles file, like the rest of the profile (gap 2).
