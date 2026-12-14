# Release 4: dynamic agents on the Control Plane

Status: **contract for parallel build.** Every workstream builds against this file. Change it only through the integrator.

## Decision

The SaaS app is the multi-business layer (accounts, consent, campaigns, leads, inbox, billing, reports). The **Control Plane voice agent described in `/abc`** is the brain that runs live calls. The app stops being a second, weaker agent:

- The agent editor produces a **profile** the Control Plane fetches at every call start (prompt template with per-call slots, voices, models, tools on/off, hand-off, limits).
- Owners set agents up **from their own documents**: AI drafts, the owner approves, the draft is published to live.
- The Control Plane calls the app's **tool gateway** during calls; calling rules stay in code.
- The bundled `voice-engine/` stays for **practice and testing only**.

Principles: contract first; one module per bounded context; new tables only (`user_version` stays 1); every live path is off unless env-configured; tenant isolation through `member()` and the bound `VOICE_CP_SPACE`; personal data (phones, links, transcripts, caller questions) never logged or audited; no AI decides a counted result at run time (AI drafting is a suggestion the owner approves).

## Workstreams and ownership

| ID | Item | Owns (new) | May touch (small, marked hunks) |
|---|---|---|---|
| W1 | Agent profile, draft/live, publish, history, export | `profiles.py`, `tests/test_profiles.py` | `schema.sql`, `app.py` (router), `static/app.js`, `tests/client.mjs`, `business.py` (seed draft on agent create) |
| W2 | Set up from documents: sources, search, AI draft | `sources.py`, `drafter.py`, `tests/test_sources.py`, `tests/test_drafter.py` | `schema.sql`, `app.py`, `static/app.js`, `tests/client.mjs`, `README.md` |
| W3 | Control Plane bridge: profile fetch, tool gateway, intent slots, events v1 extras | `cp_tools.py`, `tests/test_cp_tools.py` | `live.py`, `CONTROL_PLANE.md`, `app.py`, `schema.sql`, `voice-engine/README.md` |
| W4 | Calling rules and compliance outcomes | `guard.py`, `tests/test_guard.py` | `live.py` (`prepare` only), `business.py` (practice campaign + `record_call` hook), `solutions/*.json`, `schema.sql`, `static/app.js` |
| W5 | Recordings, cost ledger, scorecard, balance alert, margin | `ops.py`, `tests/test_ops.py` | `schema.sql`, `app.py` (router + CSP `media-src`), `static/app.js`, `reports.py` |

Put each `schema.sql` block after `-- End checkout links.` between `-- <W#> ...` and `-- End <W#>.` comments. Put each `app.js` addition in one block marked `// --- W# <name> ---` / `// --- end W# ---`, with only one-line hooks elsewhere. The integrator resolves the overlaps.

## Cross-workstream functions (stubs exist in the base; the owner replaces the body, keeps the signature)

```python
# profiles.py (W1)
def export(db, space, agent, stage) -> dict | None      # contract profile JSON below, or None if that stage does not exist
def enabled_tools(db, space, agent) -> set[str]         # tools switched on in the LIVE profile; empty set if none

# sources.py (W2)
def search(db, space, agent, query, limit=3) -> list[dict]   # [{"source": id, "title": str, "text": str ≤ 600 chars}]

# guard.py (W4)
def block_reason(db, space, lead, phone) -> str | None  # 'protected' | 'attempts' | 'spacing' | None; never raises for a normal lead
def opt_out(db, space, lead, scope, actor) -> None      # scope 'voice' | 'all'; audited
def deletion_request(db, space, lead, source) -> None   # do-not-contact + an open request for the owner; never deletes data

# ops.py (W5)
def record(db, space, call_id, usage, recording, latency) -> None  # all three may be None; called inside the call.completed transaction
```

## Profile JSON (`voice.profile/1`), served to the Control Plane

```json
{
  "schema": "voice.profile/1",
  "agent": "<agent id>", "stage": "live", "revision": 3, "updated": 1765700000,
  "languages": ["Hindi", "English", "Marathi"],
  "greeting": {"Hindi": "...", "English": "..."},
  "prompt": {"static": "Role, rules, facts. Cached.", "dynamic": "Caller {{lead_name}} asked about {{programme}}. {{last_calls_summary}}"},
  "voices": {"Hindi": ["sarvam:bulbul-v2:anushka"], "English": ["sarvam:bulbul-v2:anushka"]},
  "models": {"stt": "sarvam:saarika-v2", "llm": ["gemini:flash-lite", "openai:gpt-mini"], "tts": "sarvam", "cache": true},
  "tools": {"next_batches": true, "search_knowledge": true, "save_lead_details": true, "reserve_seat": false,
            "send_whatsapp_details": true, "schedule_callback": true, "transfer_to_human": true,
            "note_unanswered": true, "opt_out": true, "data_deletion_request": true,
            "machine_answered": true, "end_call": true},
  "handoff": {"enabled": true, "hours": {"start": 10, "end": 19}, "announce": true},
  "limits": {"max_seconds": 480, "wrap_up_seconds": 40, "silence_seconds": 7, "no_voice_seconds": 12, "reply_tokens": 160},
  "facts": ["Next batch starts 5 January. Fee ₹40,000."],
  "outcomes": ["Callback", "Booked", "Answered", "Escalated", "Voicemail", "Opted out", "Data deletion"]
}
```

Rules:
- Slots are a fixed list: `business`, `language`, `lead_name`, `lead_reference`, `programme`, `call_script`, `last_calls_summary`. Any other `{{name}}` is rejected on save. Slot values are filled per call by the Control Plane from the intent (below).
- Languages and outcomes come from the workspace catalog. Voice and model ids match `^[a-z0-9][a-z0-9:._-]{0,63}$`.
- The tool names are exactly the twelve above. `end_call` cannot be switched off. `reserve_seat` stays off until payments for seats are approved by the owner.
- The staff number is **never** in the profile; it stays in `agent_transfers` and goes only in the intent's `transfer` (existing).
- Limits: `max_seconds` 60–900, `wrap_up_seconds` 10–120 and below `max_seconds`, `silence_seconds` 3–30, `no_voice_seconds` 5–30, `reply_tokens` 40–400.
- Storage: `agent_profiles(space, agent, stage, revision, profile, actor, updated)` keyed `(space, agent, stage)`, plus `profile_revisions` for every publish. Publishing is owner-only, needs `Idempotency-Key` and the draft's revision, copies draft → live, and is audited `profile.published`.

## Control Plane endpoints on the app (W3)

All are signed like the existing events: headers `X-Voice-Time` (±300 s) and `X-Voice-Signature: sha256=<hex>`, HMAC-SHA256 with `VOICE_CP_SECRET`, constant-time compare, 404 when live calling is off, bound space `VOICE_CP_SPACE` only.

1. `GET /api/control-plane/agents/{agent}/profile?stage=live|draft` — signed message is `X-Voice-Time + "." + "GET " + path + "?" + query` (empty body). Returns the profile JSON; 404 if that stage does not exist.
2. `POST /api/control-plane/tools` — signed message is `X-Voice-Time + "." + raw body` (same as events). Body ≤ 32 KB, strict fields:
   ```json
   {"id": "tool_01", "version": 1, "tenant": "sandbox", "call_id": "c_abc", "agent": "<agent id>",
    "intent_id": "5f0c...", "number": "+910000012345", "tool": "schedule_callback", "args": {"at": 1765710000, "who": "human"}}
   ```
   Lead: the intent's lead when `intent_id` is given, else the lead with that `number` (created with no opt-in if none, like inbound calls). The tool must be on in the agent's live profile (403 otherwise). A repeated `id` returns the stored result. Reply `{"ok": true, "result": {...}}` or `{"ok": false, "say": "<safe line>"}`.
3. Intent additions (`POST /v1/calls`): `profile` becomes `"<agent>@live"` when the campaign's agent has a live profile (else `VOICE_CP_PROFILE`), plus `"slots": {"lead_name", "lead_reference", "last_calls_summary"}` where the summary is dates and outcomes of the last two calls only, never transcripts.
4. `call.completed` optional fields: `usage` `{stt_seconds, llm_input_tokens, llm_output_tokens, tts_characters, telephony_seconds, whatsapp_utility, whatsapp_marketing}` (non-negative integers), `recording` `{"key": "^[a-zA-Z0-9/_.-]{1,200}$"}`, `latency` `{"p50_ms", "p95_ms", "turns"}`. W3 validates them and passes them to `ops.record`.

## Tool behaviour (app side)

| Tool | App effect |
|---|---|
| `next_batches` | Returns the live profile's `facts` |
| `search_knowledge` | `sources.search`; nothing found → `{"found": false, "say": "A counsellor will confirm that."}` |
| `save_lead_details` | Stores `{profession, experience, goal, interest, notes}` (each ≤ 200 chars) for the lead |
| `reserve_seat` | Off; if called returns `ok: false` with a counsellor line |
| `send_whatsapp_details` | Once per call, only with WhatsApp opt-in and no do-not-contact; marks the call so the "Details sent" outcome's message rule sends it |
| `schedule_callback` | Stores a callback for the lead, moved inside calling hours; shown in the inbox |
| `transfer_to_human` | Says whether staff are available now (agent's transfer hours); else stores a human callback |
| `note_unanswered` | Stores the question (≤ 300 chars) as a knowledge gap for the agent's owner |
| `opt_out` | `guard.opt_out` |
| `data_deletion_request` | `guard.deletion_request` |
| `machine_answered` | Acknowledged; the outcome comes in `call.completed` as `Voicemail` |
| `end_call` | Acknowledged; the outcome comes in `call.completed` |

## Calling rules (W4, enforced in code)

- **Protected numbers** (owner-set staff numbers, at most 10, shown masked): campaigns never dial them (excluded `protected`); live campaigns refuse to start until at least one is set (fail-safe).
- **Attempts:** at most 3 campaign attempts per lead in 7 days (excluded `attempts`) and at least 4 hours between attempts (left queued, reason `spacing`).
- **Outcomes** `Voicemail`, `Opted out` and `Data deletion` join the default catalog and every pack. `Opted out` applies do-not-contact; `Data deletion` opens a request the owner completes by hand (the app never deletes on its own).

## Ops (W5)

- Recordings: key stored per call; playback through 30-minute presigned S3 GET links (stdlib SigV4) when `VOICE_S3_BUCKET`, `VOICE_S3_REGION`, `VOICE_S3_KEY_ID`, `VOICE_S3_SECRET` are set; hidden after 90 days.
- Cost ledger: operator-set `cost_rates` (none by default), `call_costs` lines per provider at `call.completed`.
- Scorecard: owners see answer rate, outcomes and reply delay p50/p95 against the gate (900 / 1600 ms); operators also see cost per minute, price per minute and margin. Prices are **not** changed: that is the owner's decision.
- Balance alert: operator records prepaid top-ups per provider; the estimate subtracts ledger costs since then and warns operators below `VOICE_BALANCE_ALERT_PAISE` (default ₹500).
