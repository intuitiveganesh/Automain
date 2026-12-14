# n8n workflows for post-call actions

The app (`saas/connectors.py`, `run_job`) posts one signed `call.completed` event per queued action. These workflows receive it, check it, and write it to one destination:

```
App ──signed POST──> Voice: post-call entry ──> Google Sheets row        (sheets, and every practice payload)
                     (verify, dedupe, route)  ─> HubSpot contact and note (crm)
                                              ─> Google Calendar booking  (calendar, Booked only)
                                              ─> staff email              (email)
```

No vendor account was used to build them. Credentials are placeholders (`REPLACE_ME`). Everything below marked **unverified** has not run against a real Google, HubSpot or mail account.

## Files

| File | What it does |
| --- | --- |
| `workflows/entry.json` | **Voice: post-call entry**. Webhook `POST /webhook/voice-post-call` (Raw Body on, answers from a Respond node) → *Verify signature* (Code) → *Route* (Switch) → one sub-workflow → *Mark accepted* (Code) → `{"accepted":"<action_id>"}` |
| `workflows/sheets.json` | **Voice: Google Sheets row**. Appends one row. Tab `Calls` for live payloads, tab `Practice` for anything else |
| `workflows/crm.json` | **Voice: HubSpot contact and note**. Upserts the contact by `voice_reference`, then adds a note with the outcome and next step |
| `workflows/calendar.json` | **Voice: Google Calendar booking**. A 30-minute event at `next_due`, only when the outcome is `Booked` and a due time exists; any other outcome is accepted with no event |
| `workflows/email.json` | **Voice: staff email**. One plain-text email to `VOICE_STAFF_EMAIL`. Never to the lead: the payload carries no lead address |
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

Then *Route* sends, first match wins: rejected → error answer; already accepted → *Mark accepted* (no write); `practice` true → Sheets (Practice tab) whatever the action; `sheets`, `crm`, `calendar`, `email` → that sub-workflow; anything else (today `whatsapp`) → 422.

A sub-workflow that fails (vendor error, timeout, missing setting) goes to *Respond failed* (502), so the app marks the job failed and retries at 1, 5, 20 and 60 minutes. `{"accepted": action_id}` is sent only after the write succeeded.

### Replay protection: n8n workflow static data

Accepted action ids are kept in the entry workflow's static data (`$getWorkflowStaticData('global').accepted`, id → time), added by *Mark accepted* only after the write succeeded, and pruned after 7 days (app retries end after about 90 minutes). A request whose `action_id` is already there gets the same `{"accepted": ...}` answer and writes nothing, as the app's contract asks. This covers both a captured request replayed inside the 300 s window and an app retry after a lost answer.

Limits of static data (why a Postgres table is the production choice, see the later list):
- It is saved when an execution ends, and only for production (active workflow) executions, not editor test runs.
- Two copies of the same request arriving at the same moment can both pass, because neither execution sees the other's mark yet. The app sends one job at a time with a 90 s lease, so this needs an attacker with a captured request.
- If n8n stops between the destination write and the end of the execution, the retry writes again (one duplicate row, note, event or email).
- Re-importing or deleting the entry workflow forgets the ids. In queue mode with several workers the same race applies.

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
node ../n8n/test/harness.mjs                       # Code-node JavaScript against real run_job requests
.venv/bin/python ../n8n/test/fixture.py e2e        # needs Docker; pulls n8nio/n8n:1.123.108, uses port 5679
N8N_RUNNERS_ENABLED=true .venv/bin/python ../n8n/test/fixture.py e2e   # same, with n8n task runners
```

`fixture.py` builds a fictional workspace (two leads, `+910000012345` for one; a live Booked call, a practice Callback call and a live Callback call; actions calendar, crm, email, sheets and whatsapp) and lets the real `run_job` sign 14 requests. *Live* is simulated by adding a `live_calls` row, which is all `run_job` reads for `practice`. `calendar` and `email` are switched on directly in the database because they are not catalog actions.

- **Harness**: 11 checks pass. Valid requests verify and are acknowledged with their id; practice payloads route to the practice sheet only; the phone appears only on `crm` for the opted-in lead; a byte-for-byte replay and an app-style retry are duplicates; tampered body, forged signature, wrong secret, missing header, 301 s old or ahead, other workspace, mismatched `Idempotency-Key` and missing secret are refused; 299 s old is accepted; a failed write is not remembered; old ids are pruned. Removing the time check or the signature check makes it fail.
- **Container** (n8n 1.123.108, default mode and task-runner mode, 9 checks each): the five workflows imported with the CLI and the entry activated; the Google Sheets, HTTP (HubSpot), Google Calendar and Send Email nodes replaced by Code stubs with the same names that record what reached them. 12 of 14 jobs delivered and acknowledged with their own id, both `whatsapp` jobs answered 422; a replay got the same acknowledgement with no second write; tampered and stale requests got 401; the 4 practice payloads reached only the Sheets node; a calendar event only for Booked; the phone only at the HubSpot nodes; the HubSpot upsert body uses `voice_reference`; with every stub failing the app got 502 and its retry was delivered. The real (unstubbed) workflows also import cleanly into the same n8n version.

## Unverified

- Every vendor call: the Google Sheets append (tab chosen by expression, column mapping), the HubSpot batch upsert by a unique custom property and the note association (type 202), the Google Calendar event times, and SMTP sending. Their node parameters were written from the n8n and vendor docs and were not executed; the Sheets tab expression and the Calendar and email expressions were not evaluated.
- n8n versions other than 1.123.108, and editor (UI) import.
- TLS in front of n8n: the container run posted over plain HTTP on loopback with the app's exact bytes and headers.
- HubSpot behaviour when the same contact is upserted twice at the same time, and HubSpot scopes for notes.
- Static-data replay protection under concurrent or queue-mode load (see its limits above).

## Later

- Replace static data with a Postgres (or Sheet) table: insert `action_id` with a unique key before the write, mark it done after, so concurrent duplicates and crashes mid-write are handled.
- A Google Calendar update or cancel when a booking's task is moved or closed in the app (today only creation).
- Split `lead_name` into HubSpot first and last name if the CRM team wants it.
