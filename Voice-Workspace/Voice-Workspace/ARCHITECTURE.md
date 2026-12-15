# Architecture

Status: as built on `platform-baseline` (release 4, December 2026). This document describes the whole system. The wire contract with the Control Plane is in [saas/CONTROL_PLANE.md](saas/CONTROL_PLANE.md). How to work on the code is in [GUIDELINES.md](GUIDELINES.md).

## 1. What the product is

A multi-business (B2B2C) AI voice platform. The **platform owner** runs one instance. **Businesses** (a college, a clinic, a D2C store) each get a workspace. Each one sets up **AI agents** (admissions counsellor, receptionist, order confirmation) that talk to its **customers** (students and parents, patients, shoppers) by phone and WhatsApp.

Design rule, from the voice agent design in `/abc`: **the brain is ours, the voice is rented.** Rules, state, data and prompts live in our code. Speech, language models and telephony are paid-per-use providers behind switchable adapters.

## 2. System context

```
 Business owners and staff (browser)            Platform operator (browser)
            │  Studio: agents, documents, leads, campaigns, inbox, reports, billing, settings
            ▼
 ┌──────────────────────── SaaS app (saas/, FastAPI + SQLite) ─────────────────────────┐
 │ accounts · workspaces · consent · campaigns · inbox · billing · reports · audit      │
 │ agent profiles (draft/live) · knowledge sources · calling rules · cost ledger        │
 └───┬───────────────▲──────────────────────────┬─────────────────┬──────────────┬──────┘
     │ call intents   │ signed: profile fetch,   │ signed actions  │ templates    │ orders
     │ (Bearer)       │ tool calls, call events  │                 │              │
     ▼                │                          ▼                 ▼              ▼
 CONTROL PLANE + VOICE AGENT (described in /abc)   n8n (n8n/)       Meta WhatsApp   Razorpay (test)
 LiveKit worker · STT → LLM → TTS · SIP trunk      Sheets, CRM,     Cloud API
 recordings → S3                                   calendar, email
     │
     ▼
 Customers' phones (PSTN, WhatsApp calls)
```

| Part | Where | Role |
|---|---|---|
| SaaS app | `saas/` | The multi-business layer and the source of truth for agents, leads, consent, rules and money |
| Control Plane and voice agent | outside this repo, designed in `/abc` | Places and takes calls, runs the conversation, calls the app's tools, reports each call |
| Bundled voice engine | `voice-engine/` | **Practice and testing only.** Same adapter shape, fakes by default |
| n8n workflows | `n8n/` | Post-call actions: Google Sheets, CRM, calendar, email |
| Mockups | `mockups/` | Design references with fictional data, not wired to the API |

## 3. SaaS app modules (bounded contexts)

| Context | Module | Owns |
|---|---|---|
| Platform | `app.py` | Routers, CSRF and origin check, security headers, CSP, signed-path exemptions |
| | `core.py` | DB connection and transactions, `member()` access check, `once()` idempotency, audit, phone helpers |
| | `limits.py` | Body size limit (64 KB; 256 KB for document upload) and per-client rate limit |
| | `backup.py` | Verified SQLite backup |
| Identity | `identity.py`, `security.py` | Setup code, invitations, sessions, roles (owner, staff, operator), TOTP 2FA, password reset, platform hold |
| Catalog | `solutions.py`, `solutions/` | Industry packs as data: languages, outcomes, actions, plans, templates, sample leads, calling hours |
| Business | `business.py` | Agents, leads, consent, do-not-contact, tasks, practice calls, campaigns, `record_call` (shared by practice and live) |
| Agent brain config | `profiles.py` | Agent **profile** (`voice.profile/1`): prompt template with slots, voices, models, tools, hand-off, limits; draft → publish, revisions, rollback |
| Knowledge | `knowledge.py` | Deterministic approved-answer matching for practice calls |
| | `sources.py` | The agent's documents, FTS5 chunks, safe search, SSRF-guarded page fetch |
| | `drafter.py` | AI draft of an agent from its documents: a suggestion only, the owner applies it |
| Calling rules | `guard.py` | Protected numbers, attempt and spacing limits, opt-out, deletion requests |
| Live voice | `live.py` | Call intents to the Control Plane, signed events, balance hold, dial timeout, warm-transfer data, owner review of unclear intents |
| | `cp_tools.py` | Signed profile fetch and the tool gateway used during calls |
| Automation | `automation.py` | Message rules: outcome → action and message, checkout links |
| | `connectors.py` | Signed delivery to n8n and the practice simulator bridge |
| | `whatsapp.py` | Meta WhatsApp Cloud API sender and webhook |
| Work | `inbox.py` | Follow-up inbox, callbacks, CSV export, message drafts |
| Money | `billing.py` | Prepaid minutes, orders, Razorpay test gateway, ledger |
| | `ops.py` | Recordings, cost ledger, scorecard, provider balances, operator margin view |
| Insight | `reports.py` | Counts over IST date ranges from stored records only |
| UI | `static/app.js` | One vanilla JS file (no build step), evaluated by `tests/client.mjs` |

## 4. Data model

SQLite, one file (`VOICE_DB`), 61 tables plus one FTS5 virtual table (`source_chunks`), all keyed by workspace (`space`) except platform tables. Schema changes are **new tables only**; `PRAGMA user_version` stays `1`.

| Group | Tables |
|---|---|
| Accounts and access | `users`, `sessions`, `session_details`, `attempts`, `operators`, `holds`, `team`, `invitations`, `mfa`, `recovery_codes`, `mfa_pending`, `password_resets` |
| Workspace and catalog | `spaces`, `solutions` |
| Agents | `agents`, `agent_transfers`, `agent_profiles`, `profile_revisions`, `knowledge_sources`, `source_chunks` (FTS5), `knowledge_gaps` |
| People and consent | `leads`, `lead_phones`, `consent`, `do_not_contact`, `lead_links`, `lead_details`, `protected_numbers`, `deletion_requests`, `store_hosts` |
| Calls and campaigns | `campaigns`, `audience`, `calls`, `call_insights`, `simulation_links`, `live_calls`, `live_audience`, `live_transfers`, `cp_events`, `cp_tool_calls`, `callbacks`, `whatsapp_details` |
| Follow-up and actions | `tasks`, `task_resolutions`, `jobs`, `rules`, `job_messages`, `wa_templates`, `wa_values`, `wa_sends`, `wa_inbound` |
| Money | `orders`, `grants`, `ledger`, `cost_rates`, `call_costs`, `call_unpriced`, `provider_balances` |
| Quality | `call_recordings`, `call_latency` |
| Control | `requests` (idempotency results), `audit` |

Personal data: phone numbers live only in `lead_phones`, `protected_numbers` and `agent_transfers` and are shown masked. Checkout links, transcripts, caller questions and slot values are never logged or audited.

## 5. Key flows

### 5.1 Set up an agent
1. Owner creates a workspace from a pack. Agents come from the pack's templates; each agent gets a **draft profile** seeded from its settings.
2. Owner adds documents (pasted text, files, or a web page if `VOICE_FETCH_URLS=1`). They are chunked into FTS5.
3. Optional: **Draft with AI** (only when `VOICE_DRAFT_*` is set). The model sees the documents as untrusted reference text and returns strict JSON. Every part starts unticked; the owner ticks, applies to the form and the profile **draft**, then saves.
4. Owner previews the prompt with a sample caller and **publishes** draft → live (owner only, idempotent, audited). Rollback publishes an old revision as a new one.

### 5.2 Outbound campaign call (live)
1. Owner runs a campaign. Checks in order: inside calling hours (IST); workspace not paused or held; at least one protected number (fail-safe); agent active; then per lead: opt-in, do-not-contact, phone, not protected, at most 3 attempts per number in 7 days (practice and live campaign calls both count), and at least 4 h since the last (otherwise the lead stays queued); finally the balance must cover one minute per call in flight.
2. Each run takes up to 10 leads (excluded ones count, so it may send fewer intents) to `POST {VOICE_CP_URL}/v1/calls` with `profile: "<agent>@live"` when the agent has a published live profile (else the configured sandbox profile, `VOICE_CP_PROFILE`), slots (lead name, reference, dates and outcomes of the last two calls) and the optional transfer block. No DB transaction is open during the HTTP call.
3. The voice agent fetches `GET /api/control-plane/agents/{agent}/profile?stage=live` (signed) and talks to the caller.
4. During the call it uses tools through `POST /api/control-plane/tools` (signed, idempotent by tool-call id, gated by the live profile's tools).
5. At the end it sends `call.completed` (or `call.failed`). The app records the call through `business.record_call`, bills connected seconds, writes the cost ledger, latency and recording key, applies opt-out or deletion outcomes, creates the follow-up task and queues message rules.

### 5.3 Inbound call
Same as 5.2 from step 3, without an intent. The lead is found by number, or created with **no** opt-in.

### 5.4 Practice call
The app simulates the conversation with `knowledge.py` (approved answers only, no AI, no network) and records it through the same `record_call` and debit function, so practice and live cannot drift. Practice needs the full balance (402 otherwise); live debits what is available and audits any shortfall.

### 5.5 After a call
Message rules turn an outcome into jobs (WhatsApp, Sheets, CRM, calendar, email). The worker re-checks consent and do-not-contact at send time. WhatsApp goes to Meta only when configured; other actions go to n8n with an HMAC signature and Postgres replay protection.

## 6. Tools the voice agent can call

`next_batches`, `search_knowledge`, `save_lead_details`, `reserve_seat` (off until seat payments are approved), `send_whatsapp_details` (once per call, consent-gated; records the request), `schedule_callback` (moved into calling hours), `transfer_to_human`, `note_unanswered`, `opt_out`, `data_deletion_request` (never deletes; the owner completes it), `machine_answered`, `end_call` (always on). Arguments and replies: [CONTROL_PLANE.md](saas/CONTROL_PLANE.md).

## 7. Agent profile contract (`voice.profile/1`)

```json
{
  "schema": "voice.profile/1", "agent": "<id>", "stage": "live", "revision": 3, "updated": 1765700000,
  "languages": ["Hindi", "English"], "greeting": {"Hindi": "...", "English": "..."},
  "prompt": {"static": "Role, rules, facts. Cached.", "dynamic": "Caller {{lead_name}}. {{last_calls_summary}}"},
  "voices": {"Hindi": ["sarvam:bulbul-v2:anushka"]},
  "models": {"stt": "sarvam:saarika-v2", "llm": ["gemini:flash-lite", "openai:gpt-mini"], "tts": "sarvam", "cache": true},
  "tools": {"search_knowledge": true, "reserve_seat": false, "end_call": true, "...": "12 in all"},
  "handoff": {"enabled": true, "hours": {"start": 10, "end": 19}, "announce": true},
  "limits": {"max_seconds": 480, "wrap_up_seconds": 40, "silence_seconds": 7, "no_voice_seconds": 12, "reply_tokens": 160},
  "facts": ["Next batch starts 5 January. Fee ₹40,000."],
  "outcomes": ["Callback", "Booked", "Answered", "Escalated", "Voicemail", "Opted out", "Data deletion"]
}
```

- Slots: `business`, `language`, `lead_name`, `lead_reference`, `programme`, `call_script`, `last_calls_summary`. Any other `{{…}}` is refused on save, including ones split over lines.
- Languages and outcomes come from the workspace catalog; up to 20 own outcomes plus the 3 compliance ones.
- Limits: `max_seconds` 60–900, `wrap_up_seconds` 10–120 and below the maximum, `silence_seconds` 3–30, `no_voice_seconds` 5–30, `reply_tokens` 40–400.
- The staff number is never in a profile. It goes only in a campaign intent's `transfer` block.

## 8. Trust boundaries and security

| Boundary | Control |
|---|---|
| Browser → app | Session cookie; every write needs `X-Voice-Client: web`, a cross-site fetch is refused and `Origin` must match when present (signed server endpoints are exempt); strict CSP, TOTP 2FA, rate and size limits. HSTS must be set at the TLS proxy; the app does not send it |
| Owner vs staff vs operator | `member(db, request, space, owner=…)` inside every transaction; operator routes check `operator()`; owners never see provider costs or margin |
| Workspace isolation | Every query is scoped by `space`; signed Control Plane traffic always lands in `VOICE_CP_SPACE`, and payloads cannot name a workspace |
| Control Plane → app | HMAC-SHA256 over `time + "." + body` (or `"GET " + path + "?" + query`), ±300 s, constant-time compare, strict pydantic models (unknown fields 422), replay tables (`cp_events`, `cp_tool_calls`) |
| App → outside | `httpx` with timeouts, no redirects, `trust_env=False`; secrets only from env; live adapters off unless fully configured |
| Page fetch | https only, port 443, public addresses only (checked after DNS, connection pinned to the checked IP), redirects re-checked, 2 MB, no compression |
| AI drafting | Documents are delimited untrusted text; output is strictly validated; nothing is applied without the owner |
| Calling rules | Hours, do-not-contact, protected numbers, attempts and spacing are code, not AI |
| Writes that matter | `Idempotency-Key` via `once()`, version checks (409 on stale edits), audit rows without personal data |

## 9. Configuration

Everything external is **off** until all of its settings are present. A half-set or invalid group fails at startup or turns that feature off.

| Feature | Settings |
|---|---|
| Core | `VOICE_DB`, `VOICE_SETUP_CODE`, `VOICE_ORIGIN`, `VOICE_HOSTS`, `VOICE_HTTPS`, `VOICE_RATE_LIMIT`, `VOICE_SOLUTIONS`, `VOICE_CALLING_HOURS` (operator test override) |
| Local only | A password-free dev login exists on an unpushed local branch for the owner's machine; it is not part of this code |
| Email | `VOICE_SMTP_HOST`, `VOICE_SMTP_PORT`, `VOICE_SMTP_USER`, `VOICE_SMTP_PASSWORD`, `VOICE_SMTP_FROM` |
| Payments (test) | `VOICE_GATEWAY=razorpay-test`, `VOICE_RZP_KEY`, `VOICE_RZP_SECRET`, `VOICE_RZP_WEBHOOK` |
| Live voice | `VOICE_LIVE_CALLS=1`, `VOICE_CP_SPACE`, `VOICE_CP_TENANT`, `VOICE_CP_URL`, `VOICE_CP_SECRET`, `VOICE_CP_PROFILE`, `VOICE_CP_DIAL_TIMEOUT`, `VOICE_CP_HOLD_MAX` |
| n8n | `VOICE_N8N_SPACE`, `VOICE_N8N_URL`, `VOICE_N8N_SECRET` |
| WhatsApp | `VOICE_WHATSAPP=meta`, `VOICE_WA_SPACE`, `VOICE_WA_TOKEN`, `VOICE_WA_PHONE_ID`, `VOICE_WA_APP_SECRET`, `VOICE_WA_VERIFY`, `VOICE_WA_API` |
| Documents and AI | `VOICE_FETCH_URLS=1`; `VOICE_DRAFT_PROVIDER` (anthropic, gemini, openai), `VOICE_DRAFT_KEY`, `VOICE_DRAFT_MODEL` |
| Recordings | `VOICE_S3_BUCKET`, `VOICE_S3_REGION`, `VOICE_S3_KEY_ID`, `VOICE_S3_SECRET` |
| Alerts | `VOICE_BALANCE_ALERT_PAISE` (default 50000 = ₹500) |

## 10. Money

- Workspaces buy prepaid minutes (plans in the catalog). Every call debits connected seconds through one ledger path. A shortfall is recorded and audited, never hidden.
- A live call in flight holds one minute of balance until its result arrives or the hold limit passes.
- Provider cost is computed from `call.completed` usage × operator-set rates (millipaise; language-model tokens per 1,000). With no rate, usage counts as unpriced. Prices are never changed by code.
- Reference unit cost from `/abc`: about ₹1.6–1.8 per minute. Plan prices today: about ₹8–15 per minute.

## 11. Testing and proof

| Suite | Command (from `saas/`) | Count |
|---|---|---|
| App unit and API tests | `python -m unittest -q` | 321 |
| Browser flows (JS evaluated against a real server) | `node tests/client.mjs` (venv `bin` on `PATH`) | all views and flows |
| Voice engine | `python -m unittest` in `voice-engine/` | 89 |
| n8n harness | see `n8n/README.md` | 14 checks |
| Browser smoke | `tests/browser_smoke.py` (needs Chromium) | optional |

No test makes a real vendor or network call. Data is fictional (`+91 00000…`, `example.test`).

## 12. Not proven yet

- A call with the real Control Plane and voice agent (only simulated, end to end, on a local server).
- A real AI drafting reply and a real web page fetch.
- Real S3 recordings, real Meta WhatsApp sends, real n8n credentials.
- Reply latency against the go-live target (p50 ≤ 0.9 s, p95 ≤ 1.6 s); `/abc` measures about 2.0–2.6 s.

## 13. Open owner decisions

AI drafting provider (sends business documents out); provider cost rates; the ₹500 alert level; attempt rules (3 per 7 days, 4 h apart, 10 protected numbers); seat booking and payments; a "Details sent" outcome and its WhatsApp wording; native-speaker check of the Hindi and Marathi lines; whether practice calls marked Opted out or Data deletion act on real leads; billing of the warm-transfer staff leg; pricing; Postgres for n8n; vendor accounts and keys; agency or white-label layer.

## 14. Known limits

- Single process, single SQLite file: rate limits are per process; scale-out needs Postgres and a shared limiter.
- The UI is one JavaScript file with no build step, by design for the pilot.
- Callbacks are a read-only list (no mark-done, no automatic redial). Knowledge gaps have no screen yet.
