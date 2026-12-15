# Your Brand voice workspace

A standalone web and mobile web pilot for a small admissions or reception team. The same FastAPI process serves both layouts and saves business records in SQLite. Keep this instance separate from any existing automation services. It uses no production database, workflow credentials, sample passwords or real phone numbers.

**Scope** · This app is the multi-business layer: accounts, consent, agents and their profiles, documents, campaigns, follow-ups, billing and reports. Live calls run on the Control Plane voice agent, which fetches each agent's profile and calls the app's tools ([CONTROL_PLANE.md](CONTROL_PLANE.md)); the bundled `voice-engine/` is for practice and testing. The whole system is described in [ARCHITECTURE.md](../ARCHITECTURE.md) and the working rules in [GUIDELINES.md](../GUIDELINES.md).

## Run locally

From the extracted folder, use Python 3.12.

```bash
cd saas
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python run_local.py
```

On Windows PowerShell use `.venv\Scripts\Activate.ps1` for activation. The first start prompts privately for a temporary setup code. Use a random, unique value. Open [the local workspace](http://127.0.0.1:8100) and select **Create an account**. Supply the setup code and a separate password of at least 12 characters. The first account is also the platform operator. Once registered the bootstrap code no longer grants access. Restart without it. Keep credentials out of Git and chat.

For a non-interactive first run inject `VOICE_SETUP_CODE` from the operator's secret store. To use a separate container, run `docker compose -f compose.yaml up --build` **from saas/** with that variable set for initial registration. The container binds to loopback and uses its own named volume. It does not import the parent Compose project. The two run modes use separate databases.

## Try it in ten minutes

1. Create a business and choose Admissions for a 250-minute trial. Open AI agents, configure the greeting and the approved FAQ response, then save. Future edits increment the agent version. Completed calls preserve their original answers.
2. Add a fictional lead with a unique reference. Select voice and WhatsApp independently. Record the source and date for any granted opt-in. Setting or changing the phone number of a lead with an opt-in also needs evidence and adds a consent record; clearing it does not.
3. Choose Calls → Test call → Marathi → Callback. The simulated 91-second call creates an open task and deducts exactly 91 seconds. Open the call, change the assigned team member or next step and mark the task complete. A booked outcome is an example and does not hold a calendar slot.
4. Queue a campaign draft with selected eligible leads. Run up to ten scripted calls per batch. A changed opt-in excludes the contact at run time. An insufficient balance rolls the entire batch back. Each simulated campaign call uses 91 seconds and creates a callback.
5. Open Automations. Simulate a failed action and retry it. Inspect the call and the updated status. Disabling a rule or withdrawing WhatsApp consent suppresses the corresponding pending delivery.
6. Under Billing choose Add minutes. Simulate failure, open the same order again and simulate success. One pack adds 3,000 seconds once. No card or bank details are needed.
7. Under Settings invite a staff member by email. The app displays a one-time code for 24 hours and does not send email. Share the code privately. In a second browser session register with the invited email and code, or join through the account menu. Refresh to see changes from another session.
8. Switch businesses from the workspace name. The operator can use Platform admin to suspend practice and staging dispatch for any business. A hold stays in effect if the owner resumes their local controls.

## What runs

| Area | Implementation | Limits |
|---|---|---|
| Identity | scrypt hashes, hashed session tokens, 12-hour HttpOnly cookies, invite codes, origin checks, login throttling, optional TOTP two-factor sign-in, session list and revocation, password reset and change (see [Security](#security)) | No email verification or SSO. Two-factor sign-in is optional, also for owners and the operator. Any signed-in user can own a new trial business. |
| Team | Workspace-scoped owner and staff memberships, immediate revocation, owner reassignment of tasks | Staff share that business’s lead, call and task records. The operator sees business metadata and counters only unless also a member. |
| Agents | Templates, preferences, versioned edits, immutable call snapshots | LiveKit, Bolna, OmniDimension and model choices are metadata. No hosted-engine provisioning. |
| Voice | Practice transcripts, optional explicit Control Plane simulator command, and an off-by-default live pilot ([CONTROL_PLANE.md](CONTROL_PLANE.md)) | No phone calls unless the live switch is set for one workspace. No inbound SIP, recordings or real-time audio in this app. The simulator uses the separate configured draft, not the local FAQ. |
| CRM | Leads, consent history, tasks, owners, due times in IST, search and stale-edit checks | Single small-business snapshot. No automatic refresh, bulk import or scheduling service. |
| Billing | Per-second grants, expiry, replacements, order history, idempotent captures, test gateway | Test credits only. No live payments, refunds, mandates, tax invoices or automatic renewal. |
| Actions | Transactional queue, suppression, retry budget, optional signed staging delivery | Practice delivery updates queue status. External delivery requires a separate staging receiver. |
| Mobile | Responsive layout, bottom navigation and manifest | Requires a network connection to the same server. No native iOS or Android binary or offline queue. |

### Access and data boundaries

The API derives the user from the session cookie and checks the membership inside each business transaction. A workspace identifier is never proof of membership. Owner-only operations include agent changes, subscription purchases, settings, invitations, campaign dispatch and delivery review. The operator cannot read an unrelated workspace snapshot. Practice controls are intentionally visible. Use fictional data only.

`VOICE_DB` overrides `saas/data/pilot.sqlite3`. Use one process and persistent local storage for this pilot. SQLite serialises writers and uses WAL. Back up with `python backup.py TARGET_DIR` (see [Backups and restore](#backups-and-restore)). Do not copy only the main file while writers are active.

For private staging behind a TLS reverse proxy set `VOICE_HTTPS=1` and `VOICE_ORIGIN` to the exact HTTPS origin without a trailing slash. Serve at the root of a dedicated hostname and restrict access to the pilot team. Set `VOICE_HOSTS` to that hostname so other `Host` headers are refused, and add retention controls at deployment. Body and rate limits are built in (see [Security](#security)). The supplied local server and Compose binding are loopback only. The mobile layout is available on another device only when both devices have access to a shared server.

## Security

**Two-factor sign-in.** Under Settings → Security a signed-in user turns on TOTP (RFC 6238: SHA-1, 30-second steps, 6 digits, one step of clock drift either way). The server makes a random 160-bit secret and shows it once, as a base32 key and an `otpauth://` link; there is no QR code. It is active only after the user enters a code from their app. Ten single-use recovery codes are then shown once and stored as SHA-256 digests. A code from the same or an earlier 30-second step than the last one accepted is refused, so a code cannot be replayed. Turning it off needs a current code or a recovery code. Turning it on or off signs out the user's other sessions. With two-factor on, a correct password returns `{"mfa": true}` and a five-minute HttpOnly `voice_mfa` cookie instead of a session; `POST /api/login/mfa` with a code finishes sign-in. Every code attempt goes through the login throttle (25 per five minutes per client address, and per account). Owners and the operator are not forced to enroll in this pilot; Settings shows them a prompt. Users without two-factor sign in exactly as before.

The TOTP secret is stored **unencrypted** in the `mfa` table. The server must read it to check each code, so it cannot be hashed, and encrypting it would only help with a key kept outside this database, which this single-host pilot does not have. Anyone with a copy of the database or a backup can generate codes. Protect both like the password hashes, and add a key held in a secret store before live use.

**Sessions.** Each new session records its sign-in time and a short device label such as "Firefox on Windows", keyed by the session digest; the token itself is never stored. `GET /api/sessions` lists the caller's own sessions and marks this device. Sessions from before this release appear as "Earlier sign-in". Changing a password signs out the other sessions; resetting one signs out all of them.

**Two-factor limits.** A sign-in ends after 5 wrong codes and an account gets at most 30 wrong codes a day. Turning two-factor on needs the current password.

**Password reset.** "Forgot password?" on the sign-in page posts an email to `/api/password/forgot`. The reply is the same whether or not the account exists, and requests are throttled by client and by email. A new request replaces any earlier link. The link `{VOICE_ORIGIN}/?reset=<token>` works once, for 30 minutes (without `VOICE_ORIGIN` the log shows only the path `/?reset=<token>`, to open on the app's own address: links are never built from the client's `Host` header); only its digest is stored. Setting the new password (12–128 characters) signs out every session; two-factor sign-in stays on. By default the link is **written to the server log only** (the one place a token is logged) and the page says so: the operator passes it on privately. To send email instead, set all of `VOICE_SMTP_HOST`, `VOICE_SMTP_PORT`, `VOICE_SMTP_USER`, `VOICE_SMTP_PASSWORD` and `VOICE_SMTP_FROM`. The server then uses STARTTLS with certificate checks and never sends without it, and it requires `VOICE_ORIGIN` so a forged `Host` header cannot redirect the link. Delivery runs after the reply, so failures are only logged (without the link).

**Limits.** API requests over 64 KB get 413; the signed webhooks (payments, Control Plane events, WhatsApp) are exempt by exact path and keep their own 256 KB checks. Mutating API requests are rate limited per client with a sliding one-minute window: 120 by default, set with `VOICE_RATE_LIMIT`. The client is the session if the cookie belongs to a live session, otherwise the client address, so made-up cookies do not get fresh budgets. Over the limit the reply is 429 with `Retry-After`. Counts are kept **in memory per process**: they reset on restart and are not shared between processes. Behind a reverse proxy every signed-out client shares the proxy's address, so add a limit at the proxy too. `VOICE_HOSTS` (comma separated, for example `pilot.example.test`) turns on Starlette's `TrustedHostMiddleware`, which answers 400 to any other `Host` header.

### Backups and restore

`python backup.py TARGET_DIR` copies `VOICE_DB` with SQLite's backup API to `TARGET_DIR/pilot-<UTC time>.sqlite3` (owner-only file permissions). It then opens the copy read-only and runs `PRAGMA integrity_check` and a row count of every table, compared with counts taken from the same snapshot as the copy. It exits non-zero on any failure, refuses a target inside the repository, and never deletes old backups: it prints a note when older ones are present, so prune them by your own retention policy. It is safe while the server runs. Backups contain password hashes and two-factor secrets: keep them private.

To restore:

1. Stop the server.
2. Move the current database and any `-wal` and `-shm` files next to it into a separate folder. Do not delete them until the restore is checked.
3. Copy the chosen backup to the `VOICE_DB` path (default `saas/data/pilot.sqlite3`).
4. Check it: `python -c "import sqlite3,sys; print(sqlite3.connect(sys.argv[1]).execute('PRAGMA integrity_check').fetchone()[0])" PATH`. It must print `ok`.
5. Start the server and sign in. Sessions and reset links created after the backup no longer work, so users sign in again.

## Solutions catalog

Languages, call outcomes, actions, plans and agent templates are data, not code. `solutions/default.json` holds the general catalog. Each file in `solutions/packs/<id>.json` adds an industry: extra languages, extra or changed outcomes (next step, due offset in seconds, priority flag), agent templates, practice prompts and fictional sample leads. A pack cannot add actions, which need delivery code, or change plans, which carry prices. The server validates every catalog file at startup and refuses to start on a bad one. `VOICE_SOLUTIONS` points at an alternate catalog folder. Shipped packs: clinic, real estate, customer support desk, payment reminders, and D2C and e-commerce (cash-on-delivery confirmation, delivery changes and cart reminders; cancellations and returns are priority follow-ups). A pack may also ship up to 10 message rules (`rules`: name, outcome, action, template, delay) for actions the default catalog already has. Their outcomes, actions and placeholders are checked at startup. A new workspace gets them **paused**, and a pack cannot make one active. The D2C pack ships "Checkout link on WhatsApp" for "Wants cart link" (see [Checkout links](#checkout-links)). Like any rule, a paused WhatsApp rule means only active matching rules queue WhatsApp. So a new D2C workspace queues no WhatsApp jobs until the owner turns that rule on or deletes it.

Campaign calls run only inside the catalog's calling hours in IST: 9:00–21:00 by default (TRAI telemarketing hours) and 8:00–19:00 for the payment-reminders pack (RBI recovery-call hours). A pack can set its own window. Outside it, running a campaign batch returns 409. `VOICE_CALLING_HOURS=start-end` overrides the window for every workspace, for operator testing only.

An owner picks an industry when creating a workspace and can later edit its languages and outcomes under Settings. The four built-in outcomes stay because calls and campaigns use them. Edits are version-checked. Existing calls keep their recorded language and outcome.

## Approved answers and escalation

Each agent holds up to 50 approved answers (question, answer, keywords) and escalation rules (keywords, and whether to escalate when nothing matches). In a test call, type what the caller says. The simulator picks the answer whose keywords the caller uses most, the first in the list on a tie; a Devanagari keyword also matches with a suffix, so फीस matches फीसबद्दल. An escalation keyword wins over any answer and turns the call into Escalated with a Human handoff task. The call detail shows the answer used or the reason for escalation. These are deterministic practice rules, not AI: live answers will come from the external voice engine. Each call keeps a copy of the agent as it was, so later edits do not change past calls.

**Live transfer to staff** (owner-only, under the agent's settings, live calls only). An optional staff number (E.164), the IST hours it is staffed (blank: the workspace's calling hours) and whether the staff member first hears a short summary. When a live call escalates inside those hours, the voice engine tells the caller it is connecting them, rings the number and bridges the call; if nobody answers, it promises a call back as before. The number is stored apart from the agent's config, so a call's agent copy never holds it, and the browser only ever sees it masked; a blank number on save keeps the saved one. Practice calls never transfer. In call detail a live call shows "Transferred to staff (m:ss)" or "Transfer not answered". A transferred call stays `Escalated`; its follow-up is "Note the outcome of the transferred call" (due in an hour) instead of Human handoff, and the staff leg is recorded but not billed: only the caller leg's connected seconds are debited. Details: [CONTROL_PLANE.md](CONTROL_PLANE.md#warm-transfer).

## Set up from your documents

Under an agent's settings, **Set up from your documents** (owner-only to change; staff can view the list and test search) holds up to 20 documents per agent, each up to 200 KB of text: pasted text, or a .txt, .md, .csv or .html file the browser reads as text (HTML is reduced to its visible text). The text is split into overlapping chunks of about 500 characters and indexed with SQLite FTS5. **Test what the agent finds** shows the top matches for a caller's question; the Control Plane's `search_knowledge` tool uses the same search. Search is deterministic full-text ranking (bm25), scoped to the workspace and the agent; each word of the question is quoted, so text such as `AND`, `NEAR` or `*` is searched as words, never as query syntax. Deleting a document removes it and its index entries. The upload endpoint alone accepts request bodies up to 256 KB; every other API request keeps the 64 KB limit.

**LMS course catalogs.** There is no specific LMS integration. Export the catalog from your LMS as CSV or text and add it as a file.

**Web pages** (off by default). With `VOICE_FETCH_URLS=1` owners can also add a public page by address. The server reads it once: https on port 443 only, no user name in the address, and the host must resolve only to public addresses (private, loopback, link-local, multicast, reserved and carrier-grade NAT ranges are refused, including IPv4 inside IPv6). The request goes to the address that was checked, with the name kept for the certificate, so a DNS change between check and connect cannot reach an internal host. Up to 3 redirects, each checked the same way; 8 seconds; 2 MB; `text/html` or `text/plain` only.

**Draft with AI** (off by default). The owner can ask an AI model to draft the agent from its documents: a prompt for the live profile (static part and per-call part using only the contract's slots), an opening line per workspace language, facts and approved answers. It is a **suggestion only**: the reply is checked against strict limits and refused if anything is off, nothing is saved, and the owner ticks the parts to use, applies them to the agent form and saves as usual. The prompt and facts are shown to copy until the live profile editor takes them. Set `VOICE_DRAFT_PROVIDER` (`anthropic`, `gemini` or `openai`) and `VOICE_DRAFT_KEY`; `VOICE_DRAFT_MODEL` overrides the default model (`claude-sonnet-5-5`, `gemini-2.5-flash`, `gpt-5-mini`). Drafting sends up to 60,000 characters of the agent's documents to that provider, so add only material you may share with it. Document text is marked as reference material and instructions inside it are not to be followed; the strict check is the real guard. Each workspace gets 10 drafts an hour (failed ones count). The key and document text are never logged or audited; the audit records `agent.drafted` with the agent ID.

## Do not contact

Staff can mark a lead "Do not contact" in the lead editor. It blocks the lead from new campaigns, excludes it from campaign batches already drafted, stops WhatsApp jobs from being queued, and suppresses WhatsApp jobs already queued. It does not change the recorded opt-ins or consent history, and inbound practice calls still work. Setting and clearing it is audited. An API update that omits `dnc` leaves the flag as it is. A flag the contact set themselves, by replying STOP on WhatsApp, also replaces one staff set; the lead editor shows "Set by the contact’s STOP reply" or "Set by staff". Only an owner can clear the contact's own STOP, and only with evidence of renewed consent, which is kept in the consent history (403 for staff, 422 without evidence). Staff can still edit the rest of the lead.

## Message rules

Under Automations an owner writes rules: when a call ends with an outcome (or any outcome), queue an action such as WhatsApp after a delay, with a message template. Placeholders are `{name}`, `{business}`, `{agent}`, `{next_step}`, `{due}` (IST) and `{checkout_link}` (WhatsApp rules only; the stored message and staging payload show `[checkout link]`, see [Checkout links](#checkout-links)); anything else in braces without spaces is rejected, and templates are never run as format strings. Once an action has a rule, active or paused, only active matching rules queue it, so pausing a rule sends fewer messages; an action without any rules keeps the plain one-job-per-call behaviour. The first matching rule by creation order wins. WhatsApp still needs the contact's opt-in when queuing, and delivery is suppressed if consent is withdrawn, the action is turned off, or the rule is deactivated or removed. The rendered message is shown on the queued job and included in the signed staging payload as `message`. That message contains the contact's name, so the staging receiver gets personal data: review it as a data-sharing point before any live use. Nothing is sent to WhatsApp from this app unless live WhatsApp is configured (see below); then a WhatsApp rule also names an approved Meta template, its language and the placeholders that fill its body, in order.

## Checkout links

For a customer who asks for their cart link on a call (the D2C pack's "Wants cart link"), a WhatsApp rule can send the lead's own checkout link.

- **Allowed store addresses.** Under Settings → Store web addresses, the owner lists up to 5 hosts, for example `shop.example.test` (`PUT /store-hosts` with `{"hosts": [...]}`, owner only). Each host is a plain ASCII DNS name with no scheme, path, port or IP address. With no host set, no link can be saved. **A host also allows all its subdomains**, so enter the store's own domain. A shared platform domain that hosts many shops would allow a link to any shop on that platform.
- **The lead's link.** Owner and staff set it in the lead form's "Checkout link" field or as `checkout_link` in the lead API. Leaving it out keeps the link, and `""` or `null` clears it. The lead's version check applies as usual. A link is accepted only if it starts with `https://`, its host is an allowed host or a subdomain of one (`pay.shop.example.test` passes, `shop.example.test.evil.test` does not), its host is plain ASCII (lookalike letters such as the Kelvin sign are refused before lowercasing), it has no user name, password or port, it contains no spaces or hidden characters, and it is at most 500 characters. Saving the same link again is not re-checked, so a change to the hosts does not block other edits to the lead. The link is personal data: the audit log names only the lead (`lead.link_set`, `lead.link_cleared`), and the link is never logged or echoed in an error.
- **Sending.** `{checkout_link}` can be a Meta template body value. Only WhatsApp rules may use it. Only the Meta send carries the link. The stored message, the queue and the n8n staging payload show `[checkout link]` instead, so the link never reaches the staging receiver or its Google Sheet. The sender reads the lead's link **at send time**, so a link staff change or clear after the call is honoured. Every delivery path (live sender, practice delivery, n8n staging) checks it against the current hosts just before it goes out. If the lead has no link, the job fails with "No checkout link on the lead". If the link no longer passes, it fails with "Checkout link not sent: …". Nothing is sent and the staff follow-up "Send the checkout link" stays open. Failed jobs follow the usual retry schedule.
- **Unchanged safety.** WhatsApp opt-in, do not contact and STOP replies, review on unclear Meta replies, and live WhatsApp being off by default all apply as before. The D2C rule starts paused and has no Meta template until the owner adds an approved one.

## Reports

**Reports** (under Operations, for owners and staff) shows counts for a range of IST calendar days: presets for 7 days, 30 days and this month, or two chosen dates. `from` and `to` are both included. Without them the range is the last 7 days ending today. A range may cover at most 92 days, and a start after the end is refused. Every number is counted by SQL or Python from stored rows when the page loads. Nothing is estimated, sampled or decided by an AI model. Campaign results, WhatsApp job counts and money figures are returned to owners only, as in the workspace snapshot. `/reports.csv` has one row per number: `Metric`, `Day or group` (an IST day, a name, or empty for a total) and `Value`. It uses the inbox export's formula neutralising and a UTF-8 byte order mark.

A call belongs to the IST day of `calls.created`, the time it was recorded. For a live call that is when the Control Plane reported it, not when it started.

| Metric | Exact definition |
|---|---|
| `calls.practice`, `calls.live` per day | Calls recorded that day. A call is live if it has a `live_calls` row. Otherwise it is practice, including practice campaign calls. |
| `calls.total` | All calls in the range. |
| `calls.by_outcome`, `calls.by_language` | Calls grouped by their stored outcome or language, largest first. A name that is no longer in the workspace's list is still counted and is marked `current: false` (shown as *Removed*). |
| `calls.escalated`, `calls.escalation_rate` | Calls with outcome `Escalated`, and that count divided by `calls.total`, rounded to 4 decimals. Empty when there are no calls. |
| `followups.created` | Follow-up tasks whose call is in the range. One task is made per call whose outcome has a next step. |
| `followups.resolved`, `followups.open` | Of those, tasks marked completed now, and tasks not completed now. |
| `followups.overdue` | Of the open ones, tasks whose due time is at or before the time of the request. This is the inbox's overdue rule. |
| `followups.median_seconds`, `followups.p90_seconds` | Seconds from the call to the moment its task was last marked completed. The median is the middle value, or the mean of the two middle values. The 90th percentile uses the nearest-rank method: the value at position ⌈0.9 × n⌉ in ascending order. Empty when nothing was measured. |
| `followups.measured` | The resolved tasks that have a resolution time. Times are kept in `task_resolutions` from this release on: a task is stamped when it changes from open to completed, editing a completed task keeps the stamp, and reopening it removes the stamp. Tasks completed before this release count as resolved but are not measured. |
| `campaign.*` per campaign | Campaigns created in the range, with each audience row as it stands now. `audience`: contacts. `queued`: not attempted yet. `dialed`: in state dialing, review or done. `done`: a call was recorded. `unreached`: dialed but no call recorded yet (dialing or review). `excluded`: skipped. |
| `campaign.excluded.<reason>` | Excluded rows by the reason stored for a live run (`no_opt_in`, `do_not_contact`, `no_phone`, `paused`, `campaign_stopped`, `phone_changed`, `outside_hours`). A practice run does not store a reason, so its rows appear as `not_recorded`. |
| `whatsapp.jobs` by status | WhatsApp action jobs whose call is in the range, grouped by current status (for example queued, sent, delivered, read, failed, review). |
| `minutes.used_seconds` per day | The sum of seconds debited by `call/` ledger rows on that IST day. This is what was charged, which can be less than the call's length when a live call ran past the balance. Expiry and plan replacement rows (`replace/`) are not usage. |
| `money.seconds_bought` (owners) | Seconds credited by `order/` ledger rows in the range, from paid orders. Trial minutes are not included. |
| `money.paid_orders`, `money.paid_paise` (owners) | Orders with status `paid` and `paid_at` in the range: their number and the sum of their `paise`. |

The balance itself still comes from grants, never from summing these ledger rows (see [Routes and accounting](#routes-and-accounting)).

## Routes and accounting

Inspect `/openapi.json` for typed request bodies. Browser mutations require `X-Voice-Client: web` and same-origin access. A signed gateway callback uses its own authentication. Supply an `Idempotency-Key` on call creation, campaign creation and transitions, and order creation. A retry with different input under the same key fails.

| Route | Purpose |
|---|---|
| `/api/signup`, `/api/login`, `/api/logout`, `/api/me`, `/api/join` | Identity, membership list and invite acceptance |
| `/api/login/mfa`, `/api/mfa/{setup,confirm,disable}` | Two-factor sign-in and enrollment |
| `/api/sessions`, `/api/sessions/{id}/revoke`, `/api/sessions/revoke-others` | The caller's own sessions |
| `/api/password/{forgot,reset,change}` | Password reset link, reset, and change while signed in |
| `/api/spaces` | Create a trial workspace |
| `/api/spaces/{space}` | Read the current role-scoped snapshot |
| `/agents`, `/leads`, `/tasks/{id}` under the workspace | Create and update records |
| `/calls` and `/calls/{id}` | Run a local simulation or read its transcript |
| `/campaigns` and `/campaigns/{id}/{run,pause,cancel}` | Manage practice batches |
| `/settings`, `/invitations`, `/members/{id}/revoke` | Configure integrations and access |
| `/jobs/{id}/practice` | Local delivery result |
| `/jobs/{id}/review` | Owner settles a live WhatsApp job in review: `sent` or `resend` |
| `/campaigns/{id}/review/{lead}` | Owner settles a live dial result in review: `called` or `not_called` |
| `/rules`, `/rules/{id}` (PUT, DELETE with `?version=`), `/rules/preview` | Owner message rules, deletion, and a side-effect-free template preview |
| `/store-hosts` (PUT) | Owner sets the web addresses checkout links may use (see [Checkout links](#checkout-links)) |
| `/api/whatsapp/webhook` (GET, POST) | Meta verification and signed WhatsApp status and inbound events, only when live WhatsApp is on |
| `/inbox`, `/inbox.csv` | Follow-up inbox with state, priority, owner, language and search filters; CSV of the same rows |
| `/reports`, `/reports.csv` with `?from=YYYY-MM-DD&to=YYYY-MM-DD` | Counts for a range of IST days (see [Reports](#reports)) and the same numbers as a CSV |
| `/tasks/{id}/draft` | Copy-only follow-up message in the call's language. Nothing is sent |
| `/orders`, `/orders/{id}/practice`, `/orders/{id}/checkout` | Order creation and disjoint settlement paths |
| `/api/operator`, `/api/operator/{space}` | Operator health summary and reasoned holds |

The catalog stores INR paise and whole seconds. A 30-day Reception trial includes 6,000 seconds and Admissions includes 15,000. A test renewal immediately replaces unused base minutes. Unexpired packs carry over and require an active base subscription. The ledger records credits, replacements and debits. Expiry is computed from each grant at read time. Read the balance from eligible grants instead of summing ledger rows. All times persist as UTC epoch seconds.

## Staging boundaries

**Keep the default practice mode for local use.** Nothing below is needed for a local walkthrough. Never reuse live credentials or point the staging worker at a live workflow.

### Razorpay test

Inject `VOICE_GATEWAY=razorpay-test`, `VOICE_RZP_KEY` with a test key ID, `VOICE_RZP_SECRET` and a separate `VOICE_RZP_WEBHOOK`. Configure a test webhook to `/api/razorpay/webhook` for `payment.captured` and `payment.failed`. The checkout page loads the vendor script only after the owner starts test checkout. The server verifies the raw-body signature, external order ID, amount, currency and captured status. A client redirect never issues credit. The order and grant transaction rejects another payment against a paid order. Treat orders in creating or review as reconciliation work. Check the receipt in the test gateway before retrying. There is no automated recovery for an ambiguous create response.

Reference links include [Orders](https://razorpay.com/docs/api/orders/create/), [webhook validation](https://razorpay.com/docs/webhooks/validate-test/) and [payment events](https://razorpay.com/docs/webhooks/payments/).

### Voice Control Plane

Use only a dedicated sandbox. The CLI requires `VOICE_CP_SPACE` equal to the local workspace ID, `VOICE_CP_TENANT` mapped by the operator, `VOICE_CP_URL` pointing to the sandbox service root and `VOICE_CP_SECRET` containing a sandbox caller key. The assumed draft profile is `assistant@draft`. Set `VOICE_CP_PROFILE` to the provider’s draft identifier if different. Run `python connectors.py SPACE_ID --cp-sim PRACTICE_CALL_ID` for an existing LiveKit preference. The adapter posts a stable idempotency key to `/v1/calls` with `channel=sim`, `test=true`, an empty recipient and no owner approval. It checks the returned tenant and channel, then audits the correlation. This command may use vendor resources even without a phone number. Run the same command again to read that call’s status with GET. Reopen the call details to see the last checked state. No remote transcript, contact or tool arguments are retained. It does not replace the practice transcript or meter the result.

#### Live calls (pilot, off by default)

`VOICE_LIVE_CALLS=1` plus the same `VOICE_CP_*` binding switches that one workspace to live calls. Campaign runs post a real outbound intent per eligible lead instead of simulating. Each lead needs opt-in, no do-not-contact flag, a phone number, calling hours and a minute of balance. Signed `call.completed` events at `/api/control-plane/events` record real calls through the same path as practice calls and debit the connected seconds. Signed `call.failed` events, and a dial timeout (`VOICE_CP_DIAL_TIMEOUT`, default 1800 s), mark unanswered calls unreached without recording or billing anything. Payloads, signing and idempotency are in [CONTROL_PLANE.md](CONTROL_PLANE.md), a proposed contract to confirm with the Control Plane owners before live use.

### n8n staging receiver

Bind `VOICE_N8N_SPACE`, `VOICE_N8N_URL` and `VOICE_N8N_SECRET` to one test endpoint and workspace. Run `python connectors.py SPACE_ID --n8n-once` to claim at most one due action. The job lease is 90 seconds. Validate `X-Voice-Signature` as `sha256=` plus the hex HMAC-SHA256 over `X-Voice-Time`, a literal dot and the raw request bytes. Validate timestamp freshness and workspace. `practice` is `true` for practice calls and `false` for live calls; send practice payloads only to test destinations. Deduplicate by `action_id` and reply with `{"accepted":"<action_id>"}` after durable acceptance. Return the same acknowledgement for a duplicate. Payload version 2 keeps the version 1 fields (`event`, `version`, `practice`, `workspace_id`, `call_id`, `lead_id`, `outcome`, `action_id`, `action`, and `message` when a rule wrote one) and adds `workspace_name`, `lead_name`, `lead_reference`, `language`, `agent_name`, `call_at` and `call_seconds`, `next_step` and `next_due` (IST ISO 8601, `null` without a next step). For a `crm` action it also carries `phone` when the lead has a number, has opted in to calls and is not marked do not contact; no other action gets the number. **This sends personal data to the receiver** (the lead's name and reference, and for the CRM the phone number): review it as a data-sharing point before any live use. No transcript or credential is included. Ready-made n8n workflows that deliver these to Google Sheets, HubSpot, Google Calendar and staff email are in [../n8n](../n8n/README.md). The worker treats an acknowledgement as staging acceptance, not proof of downstream delivery. After a failure retries become due at 1, 5, 20 and 60 minutes. The fifth failed dispatch is terminal. No scheduler is bundled.

### Live WhatsApp (Meta Cloud API)

Off unless every setting is present: `VOICE_WHATSAPP=meta`, `VOICE_WA_SPACE` (the one workspace it serves), `VOICE_WA_TOKEN` (a system-user access token), `VOICE_WA_PHONE_ID` (digits), `VOICE_WA_APP_SECRET` and `VOICE_WA_VERIFY` (at least 16 characters each), and optionally `VOICE_WA_API` (HTTPS, default `https://graph.facebook.com/v21.0`). If anything is missing or unsafe, practice delivery works as before and the webhook returns 404. Settings shows whether it is on.

Business-initiated messages must use a template approved in WhatsApp Manager. In the rule editor give its exact name, language code (for example `en`, `hi`, `mr`) and the body values in order, from `name`, `business`, `agent`, `next_step`, `due` and `checkout_link`. Whether Meta accepts a link as a body value of your template, or wants a URL button instead, depends on how the template was approved: check it in WhatsApp Manager. The rule's own message stays as the readable preview; Meta sends the template.

Run `python whatsapp.py SPACE_ID --send-once` to send at most one due WhatsApp job, or `python whatsapp.py SPACE_ID --loop [--every 20]` to keep sending (see [Run the sender as a service](#run-the-sender-as-a-service)). It re-checks consent, do not contact, the rule, the action, pause and holds, then needs the lead's phone number and the rule's template; without them the job fails with a reason and nothing is sent. No database transaction is open during the request. A message ID from Meta marks the job `sent`; only the webhook marks it `delivered` or `read`. A clear 4xx, or a connection that never opened, fails on the usual retry schedule. A timeout, a 5xx or any unclear reply puts the job in `review`, and so does a send interrupted past its 90-second lease: Meta has no idempotency key, so these are never retried automatically. Check WhatsApp Manager, then the owner resolves the job in the queue: **Mark sent**, or **Allow resend**, which puts it back in the queue for the sender and notes it in the audit log. Nothing is resent without that choice. With live WhatsApp on, the practice and n8n paths skip WhatsApp jobs.

#### Run the sender as a service

`python whatsapp.py SPACE_ID --loop --every 20` runs the same send every 20 seconds (5 to 3600), at most one job per tick, so at most three messages a minute at the default. It logs one line per tick that did something (`sent`, `review`, `failed`, `suppressed`, or `error` with the exception's kind only), never message text, numbers or tokens; idle ticks are not logged. SIGINT or SIGTERM stops it after the current tick, with exit status 0. If live WhatsApp is off or bound to another workspace it says so and exits at once, also with status 0, so a service manager does not restart it in a loop. Run one sender per workspace, on the same host as the database.

[`deploy/com.example.voice-whatsapp.plist`](deploy/com.example.voice-whatsapp.plist) is a launchd example; nothing installs it. It reads the `VOICE_WHATSAPP` and `VOICE_WA_*` settings from `~/.config/voice/whatsapp.env`, which you create with `chmod 600` (the token stays out of the plist), and restarts the sender after a crash but not after a clean stop. Edit the paths, then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.example.voice-whatsapp.plist` to start it and `launchctl bootout gui/$(id -u)/com.example.voice-whatsapp` to stop it. On Linux the same command works as a systemd service with `Restart=on-failure` and `EnvironmentFile=`.

Point Meta's webhook at `/api/whatsapp/webhook` with the verify token and subscribe to `messages`. The server checks `X-Hub-Signature-256` over the raw body (at most 256 KB), applies events only for the configured phone number ID and workspace, and ignores repeats. Status events only move a job forward (sent, delivered, read); a failed status puts it back on the retry schedule. An inbound text or button reply of exactly `stop`, `unsubscribe`, `बंद` or `थांबवा` (trimmed, any case) from a lead's number sets do not contact for that lead and audits it. Other inbound messages are only counted; their content and sender are not stored. Reference: [Cloud API messages](https://developers.facebook.com/docs/whatsapp/cloud-api/reference/messages) and [webhooks](https://developers.facebook.com/docs/whatsapp/cloud-api/webhooks).

## Verification

From `saas/` run the following.

```bash
python -m unittest -v
node --check static/app.js
node --check static/checkout.js
node tests/client.mjs
```

The Python tests use temporary databases and mock outbound requests. The Node 22+ test exercises the JavaScript handlers against a disposable local HTTP server using a minimal DOM substitute. For real browser layout and two-session testing, install Playwright and Chromium in a development environment and run `python tests/browser_smoke.py`. Set `CHROME_BIN` if using a compatible system executable. These tests do not exercise external accounts.

### Before a live pilot

1. Validate the separately versioned Control Plane and Studio against a staging tenant. Map numbers, approved profiles, consent, protected contacts, calling hours and tenant-specific routing. Support inbound and outbound lifecycles, connected-time reservations and reconciliation before live metering.
2. Separate trial and commercial entitlements. Replace practice endpoints in any live deployment. Add verified identity, required two-factor sign-in for operators and owners with an encrypted secret store, shared rate limits, privacy and retention controls, plus scoped reporting and audit export.
3. Exercise Razorpay test checkout and webhook delivery end to end. Implement refunds, settlement review, tax documents and credit adjustments before enabling real collections.
4. Validate a signed n8n staging workflow against test destinations, including duplicate suppression, receipt capture and rollback. Maintain an independently versioned staging workflow.
5. Verify responsive layouts, a restore from `backup.py`, recovery and load before release. Move to PostgreSQL with scoped row policies and pagination before multi-instance rollout. Keep any existing deployment independent until approved.

