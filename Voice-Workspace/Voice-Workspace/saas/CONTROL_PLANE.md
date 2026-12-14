# Control Plane live voice contract

> **Proposed. Confirm with the Control Plane owners before live use.** This is what `saas/live.py` implements today. It has only been exercised against mocked HTTP in `tests/test_live_voice.py`. No real Control Plane has been called.

## Switches

Everything is off unless all of these are set. If any is missing or invalid, campaigns use the practice simulator and the event, profile and tool endpoints return 404.

| Variable | Meaning |
|---|---|
| `VOICE_LIVE_CALLS=1` | Turns live calling on |
| `VOICE_CP_SPACE` | The one local workspace ID bound to the Control Plane. Events always land here. |
| `VOICE_CP_TENANT` | Control Plane tenant mapped to that workspace, `[a-zA-Z0-9_-]{1,64}` |
| `VOICE_CP_URL` | Service root, fixed `https://` URL with no credentials, query or fragment |
| `VOICE_CP_SECRET` | At least 16 characters. Used as the Bearer key for intents and as the HMAC key for events. |
| `VOICE_CP_PROFILE` | Optional, default `assistant@draft`. Must match `[a-zA-Z0-9_-]{1,64}@draft`, the same rule as the simulator. Used for a campaign intent only when the campaign's agent has no live profile (see [Profile and slots](#profile-and-slots)). |
| `VOICE_CP_DIAL_TIMEOUT` | Optional, default `1800`. Whole seconds, at least 300, that an audience row may stay `dialing` with no event. |

Settings shows "Live calling: On" only when the workspace is bound and the flag is set.

## Outbound: call intent (app → Control Plane)

`POST {VOICE_CP_URL}/v1/calls` with `Authorization: Bearer {VOICE_CP_SECRET}`, JSON body, 8 s timeout, no redirects and no proxy from the environment.

```json
{
  "tenant": "sandbox",
  "direction": "outbound",
  "channel": "pstn",
  "to": "+910000012345",
  "test": false,
  "owner_approved": true,
  "reason": "campaign",
  "profile": "assistant@draft",
  "language": "English",
  "intent_id": "5f0c1a2b3c4d5e6f7a8b9c0d",
  "idempotency_key": "voice:{workspace_id}:{campaign_id}:{lead_id}",
  "slots": {"lead_name": "Sample Lead", "lead_reference": "l-1",
            "last_calls_summary": "Last calls: 14 Dec 2026 Callback; 10 Dec 2026 Booked."},
  "transfer": {"number": "+910000000777", "hours": {"start": 9, "end": 18}, "announce": true,
               "caller": {"name": "Sample Lead", "reference": "l-1"}}
}
```

- `transfer` is optional and sent only when the campaign's agent has a staff number (see [Warm transfer](#warm-transfer)).

### Profile and slots

- `profile` is `"<agent id>@live"` when the campaign's agent has a published live profile, so the engine fetches it from the app ([below](#agent-profile-control-plane--app)); otherwise it is `VOICE_CP_PROFILE`. Either way it matches `[a-zA-Z0-9_-]{1,64}@(draft|live)`.
- `slots` is always sent and fills the profile's per-call prompt slots: `lead_name` and `lead_reference` of the lead, and `last_calls_summary`, the IST dates and outcomes of the lead's last two calls (`""` when there are none). It never carries transcripts or anything said on a call. The other slots (`business`, `language`, `programme`, `call_script`) come from the profile and the intent's `language`.

- One intent per eligible lead. A campaign run sends up to ten intents, one after another.
- `idempotency_key` is stable per campaign and lead. The Control Plane must return the original call for a repeated key and never dial twice.
- `intent_id` is 24 lowercase hex characters. The completion event must send it back.
- **Accepted** means HTTP 2xx and a JSON object with `tenant_id` equal to the tenant, `test` exactly `false`, `channel` equal to `"pstn"`, `call_id` matching `c_[a-zA-Z0-9_-]{1,96}` and `state` matching `[a-zA-Z0-9_.-]{1,48}`. The app stores `call_id` on the audience row.
- **Anything else** (timeout, network error, non-2xx, a different body) puts the audience row in `review`. The app never retries it, because the call may have been placed. An operator checks the Control Plane by `idempotency_key` before doing anything. Then the workspace owner settles the row under Campaigns → Resolve (`POST /api/spaces/{space}/campaigns/{campaign}/review/{lead}` with `{"resolution": "called"}` or `"not_called"`, owner only, `Idempotency-Key` required, audited): **Mark called** makes it `done` with no call recorded and nothing billed; **Mark not called** makes it `excluded` with reason `owner_resolved`. Nothing is dialled again. Repeating the same answer changes nothing; a different answer, or a row not in review, gets 409. A later `call.completed` for an owner-resolved row is still recorded and billed.
- No database transaction is open during the HTTP call. Rows are marked `dialing` and committed first. A row left in `dialing` with no `call_id`, for example after a crash, is also reconciliation work.

### Checks before each intent

Each lead must pass all of these. The first four are checked for the whole batch:

1. The workspace is not paused by its owner or held by the operator (409 otherwise).
2. The time is inside the workspace's calling hours in IST (409 otherwise).
3. The campaign's agent is active (403 otherwise).
4. The lead has voice opt-in, has no do-not-contact flag and has a phone number. A lead that fails is marked `excluded` with reason `no_opt_in`, `do_not_contact` or `no_phone`.
5. The balance covers one minute for this call and one minute for each call already dialing in the workspace. If even the first lead is not covered, the run returns 402 and nothing changes. Otherwise the remaining leads stay queued.

The audience row stays `dialing` until a `call.completed` or `call.failed` event arrives, or until the dial timeout (below).

## Inbound: signed events (Control Plane → app)

`POST /api/control-plane/events`. This path skips the browser `X-Voice-Client` check because it authenticates itself.

| Header | Value |
|---|---|
| `Content-Type` | `application/json` |
| `X-Voice-Time` | Unix seconds when signed. It must be within ±300 s of the app clock. |
| `X-Voice-Signature` | `sha256=` + lowercase hex HMAC-SHA256 with key `VOICE_CP_SECRET` over `X-Voice-Time`, a literal `.`, then the raw body bytes. The app compares in constant time. |

The app rejects a body over 256 KB with 413. A bad or stale signature gets 401, a malformed or unknown-field payload gets 422, and a tenant mismatch gets 403.

```json
{
  "id": "evt_01",
  "version": 1,
  "type": "call.completed",
  "data": {
    "call_id": "c_abc123",
    "tenant": "sandbox",
    "direction": "inbound",
    "number": "+910000012345",
    "language": "English",
    "outcome": "Callback",
    "transcript": [{"speaker": "agent", "text": "Hello"}, {"speaker": "caller", "text": "What are the fees?"}],
    "seconds": 120,
    "started_at": 1765700000,
    "intent_id": null
  }
}
```

| Field | Rule |
|---|---|
| `id` | Event ID, `[A-Za-z0-9_-]{1,100}`, unique for every event |
| `version` | `1` |
| `type` | `call.completed` and `call.failed` (below) are processed. Any other type is recorded and answered with `{"ignored": true}`. |
| `call_id` | Remote call ID, `c_[a-zA-Z0-9_-]{1,96}` |
| `tenant` | Must equal `VOICE_CP_TENANT` |
| `direction` | `inbound` or `outbound` |
| `number` | E.164 number of the other party: the caller for inbound calls, the callee for outbound |
| `language`, `outcome` | Names from the workspace's catalog. Anything else is recorded as `Escalated`, with the reason stored. |
| `transcript` | Up to 500 lines of `{speaker: "agent" or "caller", text: ≤2000 chars}` |
| `seconds` | Connected seconds, 1–86400. This is what gets billed. |
| `started_at` | Unix seconds |
| `intent_id` | Optional. Required for campaign calls: the `intent_id` from the intent. |
| `transfer` | Optional, only when a warm transfer was tried: `{"attempted": bool, "connected": bool, "seconds": 0–86400}`. `seconds` is the staff leg's connected time. `connected: true` needs `attempted: true` (422 otherwise). |
| `usage` | Optional: `{stt_seconds, llm_input_tokens, llm_output_tokens, tts_characters, telephony_seconds, whatsapp_utility, whatsapp_marketing}`, each a non-negative integer; an omitted count is 0. For the cost ledger. |
| `recording` | Optional: `{"key": "..."}`, the recording's storage key, `[a-zA-Z0-9/_.-]{1,200}`. Never a URL. |
| `latency` | Optional: `{"p50_ms", "p95_ms", "turns"}`, all three required, non-negative integers. For the scorecard. |

There are no other fields, including at the top level. In particular the payload cannot name a workspace: the workspace is always `VOICE_CP_SPACE`.

### Idempotency and replay

- **Event ID:** an event ID that was already processed gets `{"received": id, "duplicate": true}` and changes nothing. The ID is stored in the same transaction as the event's effect, so an event that failed can be sent again.
- **Remote call:** a second `call.completed` for the same `tenant` and `call_id`, even under a new event ID, returns the existing local call with `"duplicate": true`.
- A success reply is `{"received": id, "call": local_call_id}`. Retry only on a timeout or a 5xx response.

### What the app does with a completed call

1. **Finds the lead.**
   - With `intent_id`: the intent's lead and campaign in the bound workspace. The direction must be `outbound`. An unknown intent gets 422. An intent that is already done, or is linked to another `call_id`, gets 409.
   - Without `intent_id`: the lead whose stored phone equals `number` in the bound workspace (the most recently updated if there are several). If there is none, the app creates a lead with that phone and **no** voice or WhatsApp opt-in. An outbound call without an intent is also escalated, with a reason.
2. **Files the call.** Campaign calls go under the campaign's agent. Other calls go under the workspace's oldest active agent.
3. **Records it like a practice call.** It uses the same function as practice calls: the call with the agent snapshot, a follow-up task for the workspace owner, the queued actions under the message rules and consent, the insight, and the audit entry `live.completed`.
4. **Bills the connected seconds.** If the balance is short, the call is still recorded, the available seconds are debited, and `billing.shortfall` is audited with target `{call_id}/{missing_seconds}`. *This is a pilot accounting rule; confirm it with the business owner.*
5. **Closes the campaign row.** A campaign completion marks its audience row `done`. When no rows are queued or dialing, a running campaign becomes `done`.
6. **Passes the extras on.** In the same transaction, after the call is recorded and billed, the app calls `ops.record(db, workspace, local_call_id, usage, recording, latency)` with each object as a plain dict, or `None` when it was not sent. If that fails, nothing of the event is kept and it can be sent again. A duplicate completion does not call it again.
7. **Records a warm transfer.** A `transfer` is stored with the call (`live_transfers`) and shown in call detail. When it connected, the follow-up task is "Note the outcome of the transferred call", due in an hour, instead of the outcome's own (Human handoff for `Escalated`); otherwise the task is unchanged. Only the call's `seconds` (the caller leg) is billed; the staff leg's seconds are recorded, not billed.

n8n deliveries for live calls carry `"practice": false`.

### Unanswered calls: `call.failed`

Sent once for a campaign intent whose call never connected. Same endpoint, headers, signature, time window, body limit and event-ID replay protection as `call.completed`.

```json
{
  "id": "evt_02",
  "version": 1,
  "type": "call.failed",
  "data": {"call_id": "c_abc123", "tenant": "sandbox", "intent_id": "5f0c1a2b3c4d5e6f7a8b9c0d", "reason": "no_answer"}
}
```

| Field | Rule |
|---|---|
| `call_id` | Remote call ID, as above. It must match the `call_id` the intent was accepted with, if any (409 otherwise). |
| `tenant` | Must equal `VOICE_CP_TENANT` (403 otherwise) |
| `intent_id` | Required. The intent's ID; an unknown intent gets 422. |
| `reason` | `no_answer`, `busy`, `failed` or `cancelled` |

No other fields. The app marks the audience row `unreached` with the reason, records **no** call, debits nothing and closes a running campaign when nothing is queued or dialing. The reply is `{"received": id, "intent": intent_id, "reason": reason}`. A second `call.failed` for an intent that is already unreached, under a new event ID, returns the stored reason with `"duplicate": true` and changes nothing. A `call.failed` for an intent that already completed gets 409.

### Dial timeout

When a campaign runs and when the workspace snapshot loads, rows still `dialing` more than `VOICE_CP_DIAL_TIMEOUT` seconds after their last update become `unreached` with reason `timeout`. A row the Control Plane never accepted (no remote call id) stops holding balance at once. A row it did accept may still be a live call, so it keeps holding its minute until its `call.completed` or `call.failed` arrives, or until `VOICE_CP_HOLD_MAX` seconds (default 7200, at least 300) have passed since it timed out with no result. A later `call.failed` replaces `timeout` with the real reason.

A `call.completed` that arrives for an `unreached` row (timed out or failed) is still recorded and billed, because the call happened, and the row becomes `done`.

## Agent profile (Control Plane → app)

`GET /api/control-plane/agents/{agent}/profile?stage=live` (or `stage=draft` for test calls). The engine fetches it at every call start. Signed like the events, with the same headers, key and ±300 s window, but over the request line instead of a body:

```
message   = X-Voice-Time + "." + "GET " + path + "?" + query
signature = "sha256=" + hex(HMAC-SHA256(VOICE_CP_SECRET, message))
```

Example (Python, `secret` is `VOICE_CP_SECRET`):

```python
import hashlib, hmac, time
path, query = "/api/control-plane/agents/5f0c1a2b3c4d5e6f7a8b9c0d/profile", "stage=live"
ts = str(int(time.time()))
sig = "sha256=" + hmac.new(secret.encode(), (ts + ".GET " + path + "?" + query).encode(), hashlib.sha256).hexdigest()
# GET {app}{path}?{query} with headers X-Voice-Time: ts, X-Voice-Signature: sig
```

`query` is exactly what is sent after `?`, and it must be `stage=live` or `stage=draft` and nothing else (422). The signature binds the method, path and query, so a signature for one agent or stage does not fetch another. Sign the plain path exactly as above, with no percent-encoding. The reply is the `voice.profile/1` JSON from [ARCHITECTURE-R4.md](ARCHITECTURE-R4.md), as stored. 401 for a bad or stale signature; 404 when live calling is off, when the agent is not in `VOICE_CP_SPACE`, or when that stage has no profile. The staff number is never in the profile.

## Tool gateway (Control Plane → app)

`POST /api/control-plane/tools`, signed exactly like the events (`X-Voice-Time + "." + raw body`). It skips the browser header check and the browser rate limit, like the events. Body at most 32 KB (413).

```json
{"id": "tool_01", "version": 1, "tenant": "sandbox", "call_id": "c_abc123", "agent": "5f0c1a2b3c4d5e6f7a8b9c0d",
 "intent_id": "5f0c1a2b3c4d5e6f7a8b9c0d", "number": "+910000012345",
 "tool": "schedule_callback", "args": {"at": 1765710000, "who": "human"}}
```

| Field | Rule |
|---|---|
| `id` | Tool call ID, `[A-Za-z0-9_-]{1,100}`, **unique across all calls**, not numbered per call (for example the call ID plus a counter). A repeated ID returns the stored reply and changes nothing. The ID is stored in the same transaction as the tool's effect, so a call that failed can be sent again. |
| `version` | `1` |
| `tenant` | Must equal `VOICE_CP_TENANT` (403 otherwise) |
| `call_id` | Remote call ID, `c_[a-zA-Z0-9_-]{1,96}` |
| `agent` | An agent of `VOICE_CP_SPACE` (422 otherwise) |
| `intent_id` | Optional: the campaign intent. It must belong to that agent's campaign (422) and to this call if the intent already has a call (409). |
| `number` | Required, E.164: the other party |
| `tool` | One of the twelve below |
| `args` | The tool's arguments, below. Unknown arguments get 422. |

No other fields; the payload cannot name a workspace. **Lead:** the intent's lead when `intent_id` is given, else the lead with that `number` in the bound workspace, else a new lead with that number and **no** opt-in (as for inbound calls). **Gate:** the tool must be switched on in the agent's live profile (`profiles.enabled_tools`), else 403; `end_call` is always allowed. **Reply:** `{"ok": true, "result": {...}}`, or `{"ok": false, "say": "<line to say>"}` when the app refuses.

| Tool | `args` | App effect and `result` |
|---|---|---|
| `next_batches` | none | `{"facts": [...]}` from the live profile (`[]` without one) |
| `search_knowledge` | `query` (1–300 chars) | `sources.search` (up to 3): `{"found": true, "results": [{"source", "title", "text"}]}`; nothing found: `{"found": false, "say": "A counsellor will confirm that."}`. The query is not stored. |
| `save_lead_details` | any of `profession`, `experience`, `goal`, `interest`, `notes` (each ≤ 200 chars) | Stored for the lead; fields not sent keep their saved value. `{"saved": [names]}` |
| `reserve_seat` | ignored | Off until the owner approves seat payments: `ok: false`, "A counsellor will help you reserve a seat." |
| `send_whatsapp_details` | none | Only with WhatsApp opt-in and no do-not-contact (else `ok: false`). Marks the call once (`{"marked": true}`; again for the same call: `"duplicate": true`). The message itself is sent by the message rule for the call's outcome (for example a "Details sent" outcome rule), which checks consent again at send time. |
| `schedule_callback` | `at` (Unix seconds), `who` (`ai` or `human`) | Stored for the lead, moved to now if in the past, then to the next opening of the workspace's calling hours (IST). Shown in the inbox. `{"at", "who"}` |
| `transfer_to_human` | none | `{"available": true}` inside the agent's transfer hours (its own, else the workspace's calling hours); otherwise, or with no staff number, a human callback at the next opening: `{"available": false, "callback_at"}`. The staff number is never returned. |
| `note_unanswered` | `question` (1–300 chars) | Stored as a knowledge gap for the agent, listed for the owner (`knowledge_gaps` in the workspace snapshot). Never logged or audited. `{"noted": true}` |
| `opt_out` | `scope` (`voice`, default, or `all`) | `guard.opt_out(db, workspace, lead, scope, "control-plane")`. `{"opted_out": scope}` |
| `data_deletion_request` | none | `guard.deletion_request(db, workspace, lead, "call")`: do-not-contact and an open request for the owner; nothing is deleted. `{"recorded": true}` |
| `machine_answered` | none | `{"acknowledged": true}`; the outcome comes in `call.completed` as `Voicemail` |
| `end_call` | `outcome` (optional, ≤ 40 chars, ignored) | `{"acknowledged": true}`; the outcome comes in `call.completed` |

## Warm transfer

Off unless an owner sets a staff number on an agent (`PUT /api/spaces/{space}/agents/{agent}` with `transfer: {"number": E.164, "hours": {"start", "end"} or null, "announce": bool}`; omitted keeps the saved transfer, `null` removes it, and an omitted `number` keeps the saved number). The full number is kept in `agent_transfers`, apart from the agent's config, so call snapshots never hold it; the workspace snapshot shows it masked like lead phones.

**Outbound.** A campaign intent carries `transfer` with exactly what the engine needs: `number`, `hours` (the agent's own, else the workspace's calling hours, so the engine never needs the workspace's settings), `announce`, and `caller` (`name` and `reference` of the lead, for the staff member's summary). Nothing else about the lead is sent. No transaction is open while it is posted, as for every intent.

**Inbound.** The app sends no intent for inbound calls: the engine takes the transfer from its profiles file (`transfer` in the inbound profile, hours required there), copied by hand like the rest of the profile.

**On the Control Plane side** (the voice engine): only on escalation by the approved-answer rules, only inside the hours, only for a number inside the engine's destination prefix allowlist, and never for `test` or `sim` intents. The caller hears "Connecting you to a member of our team. Please stay on the line." and hold audio while the staff number rings (25 s by default); the staff member hears a deterministic summary (caller name and reference if sent, language, escalation reason, the caller's last words; nothing generated by AI and nothing the caller did not say or the app did not send), then the two are bridged. When staff hang up first, the engine hangs up the caller (no call-back promise). A caller who has already hung up is never connected and staff are not rung. On no answer, busy, decline or any error the caller hears the usual call-back line ("A member of our team will call you back soon.") and the call is reported as today. Either way the outcome is `Escalated` and the event carries `transfer`.

**Deploy order.** An app without this field refuses a `call.completed` that has `transfer` (422), so deploy the app before an engine that can transfer.

## Not covered yet

- Cancelling dialing calls when a campaign is paused or cancelled.
- Real-time status and per-call reservations on the Control Plane side.
- Marking a callback done, and dialling it automatically: callbacks are a list in the inbox for staff.
