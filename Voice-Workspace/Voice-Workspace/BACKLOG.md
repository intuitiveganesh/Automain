# Backlog

Everything still open after release 4, as of 15 December 2026. Code state: `main` = `df46665`, `dev` = `687d96c`. See [ARCHITECTURE.md](ARCHITECTURE.md) for the system and [GUIDELINES.md](GUIDELINES.md) for how work is done: each item goes on its own branch from `dev` with a pull request into `dev`.

Legend · **Owner** = needs the business owner's decision before anything is built · **Build** = can be built once agreed · **Prove** = built, needs a real account or device to prove

## Now: first real call (suggested order)

| # | Item | Type | Needs | Status |
|---|---|---|---|---|
| 1 | Enter provider cost rates (STT, LLM in/out per 1,000 tokens, TTS, telephony, WhatsApp utility and marketing) | Owner | Exact provider prices from the owner | Waiting on prices |
| 2 | Connect the sandbox Control Plane: settings in `~/.voice-sandbox.env` (chmod 600), restart the local app with them | Prove | Sandbox URL, tenant, test secret | Waiting on settings |
| 3 | Decide how the sandbox reaches the app (same machine, or an HTTPS tunnel allowing only `/api/control-plane/*`) | Owner | Exposing a local app needs approval | Open |
| 4 | Confirm whether the Control Plane supports the profile fetch and tool gateway; if not, first call uses intents and events only | Owner | Control Plane team | Open |
| 5 | In the app: protected staff number, one test lead (owner's own second phone, voice opt-in), publish the agent profile | Build | Owner's test phones | Open |
| 6 | Place the first real call and check dialling, billing, follow-up task, cost lines and logs | Prove | Items 1–5 | Open |
| 7 | Measure reply delay against the go-live gate (p50 ≤ 0.9 s, p95 ≤ 1.6 s; `/abc` measures ~2.0–2.6 s) | Prove | Item 6 | Open |

## Owner decisions

| Area | Decision | Notes |
|---|---|---|
| Pricing | Plan prices (now ~₹8–15/min) vs cost (~₹1.6–1.8/min) and market (~₹1.75–5.5/min) | Code never changes prices |
| Billing | Bill the warm-transfer staff leg? | Recorded, not billed today |
| Billing | Bill calls the owner settles by hand ("Mark called")? | Not billed today |
| AI drafting | Approve a provider (Anthropic, Gemini or OpenAI) and sending up to 60,000 characters of business documents to it | Off until `VOICE_DRAFT_*` is set |
| Web pages as sources | Turn on page fetching (`VOICE_FETCH_URLS=1`) | SSRF-guarded, off by default |
| Seat booking | Turn on `reserve_seat` and payment links for seats | Refuses today |
| WhatsApp details | Add a "Details sent" outcome and approve its WhatsApp wording | `send_whatsapp_details` only records the request until then |
| Checkout link | Meta template approval and category (likely marketing), body variable vs URL button, D2C wording | Rule ships paused |
| Practice calls | Should a practice call marked Opted out or Data deletion act on a real lead? | It does today |
| Language | Native-speaker check: 26 Hindi/Marathi compliance practice lines, language-detection word lists, "connecting" lines | |
| Transfer | Do staff hear the transfer summary in English or the caller's language? | English today |
| Holds | A manual "release hold" button for owners | Holds expire by timer today |
| Agent editor | Greetings and approved answers per language in the agent form | Profile already has greetings per language |
| CRM | Clear the phone in HubSpot when a person opts out | Not chosen |
| Data to Control Plane | Confirm sending lead name and reference in intents and slots | Sent today, never transcripts |
| Infrastructure | Postgres for n8n; vendor accounts and keys (SIP, Sarvam, LLM, Meta, S3, SMTP, Razorpay live) | |
| Product scope | College pack (fits the flowchart's Business A) | Offered |
| Product scope | Agency / white-label layer (gap against competitors) | Not built |
| Product scope | Native mobile app (iOS / Android). Cheapest route: wrap the existing web app with Capacitor; a separate native build costs far more | Not built. Today staff use the mobile web layout and "Add to home screen" |

Confirmed on 15 December 2026, no change: at most 3 calls per number in 7 days, at least 4 hours apart, up to 10 protected staff numbers, low-balance alert at ₹500.

## Not proven yet (needs real accounts)

- Real Control Plane and voice agent call (only simulated end to end on a local server).
- Real AI drafting reply; real web page fetch through the pinned connection.
- Real S3 recordings and 30-minute playback links.
- Real Meta WhatsApp sends and webhook; real n8n credentials (Sheets, CRM, calendar, email).
- Razorpay beyond test mode.

## Build backlog (small, can start when wanted)

| Item | Why |
|---|---|
| Callbacks: "mark done" and an optional automatic redial inside calling hours | Callbacks are a read-only list today |
| Knowledge gaps screen for owners (questions the agent could not answer, add as an answer or a document) | Saved today, not shown |
| Skip the recording request when playback is not set up | Avoids a harmless 409 in the browser console |
| Keep the profile's hand-off section in step with the agent's transfer settings | Seeded once today |
| Make tool-call id uniqueness part of the replay key (`call_id` + `id`) | Today the Control Plane must send ids unique across calls |
| Show the "waiting 4 hours" count in campaign reports | Only in the run reply today |
| Count attempts from dial time instead of the last update time | Slightly stricter than needed today |
| Mobile: push notifications for new follow-ups and escalations (web push first, works with "Add to home screen") | Staff on phones only see new work when they open the app |
| Mobile: wording fixes for counts of one ("1 members", "1 calls", "measured on 1 calls", "0 of 1 calls") | Seen in the phone check, also on desktop |
| Agent editor: reconcile prompt length limits (drafter 6,000/1,500 vs profile 8,000/2,000) | Drafts always fit; editor allows more |

## Platform and go-live hardening

| Item | Why |
|---|---|
| Set HSTS at the TLS proxy | The app does not send it |
| Move from one process and SQLite to Postgres and a shared rate limiter | Needed to run more than one server |
| Backups on a schedule with restore drills | `backup.py` exists, no schedule |
| Data retention jobs: recordings 90 days, call data 1 year | Policy in `/abc`, not automated in the app |
| Deploy pipeline with the deploy gate (tests plus scored sim calls) | Described in `/abc`, not in this repo |
| Monitoring and alerting beyond the in-app low-balance banner | No external alerting yet |
| Host the app where staff phones can reach it (HTTPS, behind the TLS proxy) | The mobile layout only works on a phone that can reach the server; today it runs on one Mac |
| Phone check on real devices (iOS Safari, Android Chrome) | Release 4 screens checked only in desktop Chromium at phone width |
| Account recovery, role policies and performance review before any public exposure | From the original handoff |

## Done (for reference)

Release 1–3: platform, voice engine, n8n, catalog and packs (including D2C), inbox, reports, hardening (2FA, sessions), do-not-contact, lead phones, live voice pilot, balance hold until result, inbound language detection, warm transfer, WhatsApp live, checkout links. Release 4: agent profiles, set up from documents, Control Plane bridge and tool gateway, calling rules and compliance outcomes, recordings, cost ledger, scorecard, balance alert and margin view, architecture and guidelines. Phone-width check (390 px) of the 12 release 4 screens and forms: no sideways overflow, no tap targets under 30 px.
