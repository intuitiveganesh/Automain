# n8n workflows for post-call actions

The app (`saas/connectors.py`, `run_job`) posts one signed `call.completed` event per queued action. These workflows receive it, check it, and write it to one destination:

```
App ──signed POST──> Voice: post-call entry ──> Google Sheets row        (sheets, and every practice payload)
                     (verify, claim, route)   ─> HubSpot contact and note (crm)
                                              ─> Google Calendar booking  (calendar, Booked only)
                                              ─> staff email              (email)
```

The receiver needs a **Postgres database** for its delivery claims (table in `schema.sql`). Most production n8n installs already run on Postgres; the table can live there or in a separate database. No vendor account was used to build the workflows. Credentials are placeholders (`REPLACE_ME`). Everything below marked **unverified** has not run against a real Google, HubSpot or mail account.

## Files

| File | What it does |
| --- | --- |
| `workflows/entry.json` | **Voice: post-call entry**. Webhook `POST /webhook/voice-post-call` (Raw Body on, answers from a Respond node) → *Verify signature* (Code) → *Claim action* (Postgres) → *Route* (Switch) → one sub-workflow → *Mark done* (Postgres) → `{"accepted":"<action_id>"}` |
| `workflows/sheets.json` | **Voice: Google Sheets row**. Appends one row. Tab `Calls` for live payloads, tab `Practice` for anything else |
| `workflows/crm.json` | **Voice: HubSpot contact and note**. Upserts the contact by `voice_reference`, then adds a note with the outcome and next step |
| `workflows/calendar.json` | **Voice: Google Calendar booking**. A 30-minute event at `next_due`, only when the outcome is `Booked` and a due time exists; any other outcome is accepted with no event |
| `workflows/email.json` | **Voice: staff email**. One plain-text email to `VOICE_STAFF_EMAIL`. Never to the lead: the payload carries no lead address |
| `schema.sql` | The `voice_deliveries` claim table (run once) |
| `test/fixture.py` | Builds a fictional workspace and gets signed requests from the real `run_job` (`capture`), or runs them through a local n8n container (`e2e`) |
| `test/harness.mjs` | Runs the Code-node JavaScript, read straight from `entry.json`, against those requests |

## What the entry workflow checks

*Verify signature* runs before anything is written. It reads the **raw request bytes** (Webhook option *Raw Body*), not n8n's parsed JSON, and refuses the request when:

| Check | Answer |
| --- | --- |
| `VOICE_N8N_SECRET` (16+ characters) or `VOICE_N8N_SPACE` is not set | 500 |
| `X-Voice-Signature` is not `sha256=` plus the hex HMAC-SHA256 of `X-Voice-Time` + `.` + raw body, compared in constant time (`crypto.timingSafeEqual`) | 401 |
| `X-Voice-Time` is more than 300 s old, or more than 300 s ahead | 401 |
| the body is not JSON, `event` is not `call.completed` or `version` is not `2` | 400 |
| `workspace_id` is not `VOICE_N8N_SPACE` | 403 |
| `Idempotency-Key` differs from `action_id` | 400 |
| not practice and the action is not `sheets`, `crm`, `calendar` or `email` (today `whatsapp`) | 422 |

Then *Claim action* takes the action id in Postgres (below), and *Route* sends, first match wins: already done → `{"accepted": action_id}` with no write; claimed by another execution that is still writing → 409; `practice` true → Sheets (Practice tab) whatever the action; `sheets`, `crm`, `calendar`, `email` → that sub-workflow.

After the write succeeds, *Mark done* records it and the answer is `{"accepted": action_id}`. A sub-workflow that fails (vendor error, timeout, missing setting) goes to *Release claim* and *Respond failed* (502), so the app marks the job failed and retries at 1, 5, 20 and 60 minutes.

### Replay protection: a Postgres claim per action id

`schema.sql`:

```sql
CREATE TABLE IF NOT EXISTS voice_deliveries (
  action_id  text PRIMARY KEY,           -- the app's job id: the unique key lets only one execution claim it
  claimed_at timestamptz,                -- set while a write is in flight; NULL after a failed write
  done_at    timestamptz,                -- set once the destination write succeeded; never cleared
  attempts   integer NOT NULL DEFAULT 1  -- how many times it was claimed
);
```

*Claim action* is one statement: `INSERT ... ON CONFLICT (action_id) DO UPDATE ... WHERE done_at IS NULL AND (claimed_at IS NULL OR claimed_at < now() - 300 s)`, then answers `claimed`, `done` or `busy`. The primary key makes Postgres serialise two executions for the same id: exactly one gets `claimed`. Only that one writes.

| Claim | Meaning | Answer | Stored row |
| --- | --- | --- | --- |
| `claimed` | new id, a released claim, or a claim older than 300 s that never finished | write, then *Mark done* (`done_at = now()`), 200 | changed |
| `done` | already delivered: a replay or an app retry after a lost answer | 200 `{"accepted": id}`, no write | unchanged |
| `busy` | another execution is writing it now | 409, no write; the app retries later | unchanged |

Action ids are table keys, not JavaScript object keys, so ids like `__proto__` or `constructor` are ordinary values. Rows hold ids and times only. Keep them at least as long as the app retries (about 90 minutes); pruning old done rows (for example after 30 days) is safe.

Earlier versions kept ids in n8n workflow static data. Each execution saves its whole copy when it ends, so two overlapping deliveries for different ids could erase each other's mark and a retry wrote again. That happened with normal traffic, reproduced in a container (below), and is why static data is no longer used.

### Time limits

The app gives up on a request after 6 s and retries after 1 minute. The two HubSpot calls have a 2.5 s timeout each, so the CRM path usually answers inside 6 s. The Google Sheets, Google Calendar and Send Email nodes have no timeout setting, so a slow vendor can take longer. That is now safe: the slow write still finishes and is marked done, and the app's retry gets `done` (or `busy` while it is still writing), with no second write. Every workflow also has a 120 s execution timeout.

### What can still write twice

- A write that succeeded at the vendor but reported failure (for example a HubSpot timeout after HubSpot saved the note): the claim is released and the retry writes again.
- n8n stops, or *Mark done* fails, after the vendor write: the claim stays open, the next retries get 409, and after 300 s a retry claims it and writes again.
- A write that hangs for more than 300 s: a retry may claim it while the first is still running. The HubSpot timeouts rule this out for the CRM; for Google and SMTP it depends on their own client timeouts.

## Set up

### 1. n8n environment

| Variable | Value |
| --- | --- |
| `NODE_FUNCTION_ALLOW_BUILTIN` | `crypto` (the Code node needs it for the HMAC) |
| `N8N_BLOCK_ENV_ACCESS_IN_NODE` | `false` (Code nodes and expressions read the settings below from env) |
| `VOICE_N8N_SECRET` | the same value as the app's `VOICE_N8N_SECRET`; at least 16 characters, random, from your secret store |
| `VOICE_N8N_SPACE` | the app workspace id, the same as the app's `VOICE_N8N_SPACE` |
| `VOICE_SHEET_ID` | the Google spreadsheet id (from its URL) |
| `VOICE_CALENDAR_ID` | the Google calendar id (a staff calendar, for example `primary` of a shared staff account) |
| `VOICE_STAFF_EMAIL` | the staff address that gets the email |
| `VOICE_EMAIL_FROM` | the sender address your SMTP account may use |

Also create the claim table: `psql "$DATABASE_URL" -f schema.sql` (any Postgres 12 or later; tested on 16).

Recommended, because n8n keeps each execution's input, which here includes names and, for the CRM, phone numbers: `EXECUTIONS_DATA_PRUNE=true` with a short `EXECUTIONS_DATA_MAX_AGE` (hours), or `EXECUTIONS_DATA_SAVE_ON_SUCCESS=none`.

### 2. Import

With the n8n CLI, which keeps the workflow ids the entry workflow points at:

```bash
n8n import:workflow --separate --input=workflows/
n8n update:workflow --id=voicePostCallIn1 --active=true   # then restart n8n
```

Importing from the editor instead gives the workflows new ids: open the entry workflow and re-select the sub-workflow in each of *Google Sheets*, *HubSpot CRM*, *Google Calendar* and *Staff email* (Execute Workflow nodes). Activate only the entry workflow; the others run when it calls them.

### 3. Credentials to create in n8n

Open each node marked with a missing credential and pick the new one:

| Node | Credential type | Notes |
| --- | --- | --- |
| Entry → *Claim action*, *Mark done*, *Release claim* | Postgres | The database holding `voice_deliveries`. The user needs `SELECT`, `INSERT` and `UPDATE` on it |
| Sheets → *Append row* | Google Sheets OAuth2 API | The spreadsheet needs tabs `Calls` and `Practice`, each with this header row: `call_at, workspace_name, lead_reference, lead_name, language, outcome, next_step, next_due, agent_name, call_seconds, action, message, action_id, call_id` |
| HubSpot → *Upsert contact*, *Add note* | HubSpot App Token (private app) | Scopes `crm.objects.contacts.read` and `crm.objects.contacts.write` (check notes access in your HubSpot tier). Create the contact property `voice_reference` (single-line text) with **unique values** on: the upsert matches on it |
| Calendar → *Create event* | Google Calendar OAuth2 API | |
| Email → *Email staff* | SMTP | |

### 4. Point the app at the webhook

In the app's environment (see `saas/README.md`, *n8n staging receiver*):

```bash
VOICE_N8N_SPACE=<workspace id>
VOICE_N8N_URL=https://<your n8n host>/webhook/voice-post-call   # the production URL, workflow active; HTTPS only
VOICE_N8N_SECRET=<same secret as n8n>
python connectors.py <workspace id> --n8n-once                  # sends at most one due action
```

The app refuses a non-HTTPS URL, so n8n must sit behind TLS. Turn on, in the app's Settings, the actions you want delivered. The catalog has `sheets` and `crm` today; `calendar` and `email` are not catalog actions yet (owner decision, see below), so those two workflows receive nothing until they are added. `whatsapp` jobs get 422 here and keep retrying until dead: turn WhatsApp off for the workspace bound to n8n, or configure live WhatsApp, which keeps those jobs away from n8n.

## Personal data each destination receives

The payload (version 2) carries the lead's name and reference, the language, outcome, next step and due time, the agent name, call time and length, the workspace name and any rule message. The phone number is in it only for a `crm` action when the lead has a number, opted in to calls and is not marked do not contact.

| Destination | Personal data written |
| --- | --- |
| Google Sheets (`Calls`, `Practice`) | lead name and reference, and the call details above; rule message text (it contains the name). Never the phone, even when present |
| HubSpot | contact `firstname` (the full name), `voice_reference`, `phone` when sent; a note with outcome, language, length, agent, workspace, next step and due, and the rule message |
| Google Calendar | event title with the next step, lead name and reference; description with call time, agent and workspace |
| Staff email | lead name and reference, outcome, language, length, agent, call time, next step and due, rule message |
| n8n itself | the whole payload in execution history (see the pruning setting above) |

Practice payloads (`practice: true`) only reach the `Practice` tab, never HubSpot, the calendar or email.

## How it was proven (no vendor accounts)

From `saas/`, with the app's venv:

```bash
node ../n8n/test/harness.mjs                       # needs Docker: runs a throwaway postgres:16 container
.venv/bin/python ../n8n/test/fixture.py e2e        # needs Docker: n8nio/n8n:1.123.108 on port 5679 plus postgres:16
N8N_RUNNERS_ENABLED=true .venv/bin/python ../n8n/test/fixture.py e2e   # same, with n8n task runners
```

`fixture.py` builds a fictional workspace (two leads, `+910000012345` for one; a live Booked call, a practice Callback call and a live Callback call; actions calendar, crm, email, sheets and whatsapp) and lets the real `run_job` sign 14 requests. *Live* is simulated by adding a `live_calls` row, which is all `run_job` reads for `practice`. `calendar` and `email` are switched on directly in the database because they are not catalog actions. Both proofs remove their containers (and network) when they finish; Postgres gets no published port.

- **Harness**: 14 checks pass. It runs the *Verify signature* code and the *Claim action*, *Mark done* and *Release claim* SQL, taken from `entry.json`, against real Postgres. Valid requests are claimed, routed, written once and acknowledged; practice payloads go to the practice sheet only; the phone appears only on `crm` for the opted-in lead. A byte-for-byte replay and an app-style retry are answered 200 with no write and no change to the stored row. Tampered body, forged signature, wrong secret, missing header, 301 s old or ahead, other workspace, mismatched `Idempotency-Key`, missing secret and `whatsapp` are refused; 299 s old is accepted. A failed write releases its claim and the retry writes once. An in-flight claim answers 409 at 299 s and is taken again at 301 s. 20 simultaneous claims of one id give exactly one `claimed`. The reviewer's race order (A, B, A done, B done) leaves both retries as `done`. `__proto__`, `constructor` and `toString` behave like any other id. Removing the time check, the signature check or the claim's in-flight condition makes it fail.
- **Container** (n8n 1.123.108 with postgres:16, default mode and task-runner mode, 12 checks each): the five workflows and a Postgres credential imported with the CLI and the entry activated. The Google Sheets, HTTP (HubSpot), Google Calendar and Send Email nodes are replaced by Code stubs with the same names, which record what reached them and can be made slow or failing. Results:
  - 12 of 14 jobs delivered and acknowledged with their own id; both `whatsapp` jobs answered 422.
  - A replay got the same answer with no second write. Tampered and stale requests got 401.
  - The 4 practice payloads reached only the Sheets node. A calendar event was created only for Booked. The phone reached only the HubSpot nodes, and the upsert body uses `voice_reference`.
  - Overlapping A (3 s write) and B (6 s write, starting 1 s later and finishing last): both got 200, both retries got 200, one write each.
  - The same id sent twice at once got one 200 and one 409, then 200 on retry, with one write.
  - Writes slower than the app's 6 s timeout (7 s): the app saw failures, and its retries were delivered with no second write.
  - With every stub failing, the app got 502 and its retry was delivered.
  - The real (unstubbed) workflows also import cleanly into the same n8n version.
- **The reviewer's race script**, run against both versions in n8n 1.123.108: with static data, A was written twice (`{A: 2, B: 1}`). With the Postgres claim, `{A: 1, B: 1}`; A's retry was answered in 82 ms with no write, and both rows show 1 attempt and done.

## Unverified

- Every vendor call: the Google Sheets append (tab chosen by expression, column mapping), the HubSpot batch upsert by a unique custom property and the note association (type 202), the Google Calendar event times, and SMTP sending. Their node parameters were written from the n8n and vendor docs and were not executed; the Sheets tab expression and the Calendar and email expressions were not evaluated.
- n8n versions other than 1.123.108, and editor (UI) import.
- TLS in front of n8n: the container run posted over plain HTTP on loopback with the app's exact bytes and headers.
- HubSpot behaviour when the same contact is upserted twice at the same time, and HubSpot scopes for notes.
- The claim under n8n queue mode with several workers. It relies only on Postgres, so it should hold, but it was run on a single n8n process.
- n8n Data Tables as the claim store: not evaluated; Postgres was used instead.

## Later

- A scheduled job that prunes done rows in `voice_deliveries` older than 30 days.
- A Google Calendar update or cancel when a booking's task is moved or closed in the app (today only creation).
- Split `lead_name` into HubSpot first and last name if the CRM team wants it.
