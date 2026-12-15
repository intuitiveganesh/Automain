# Engineering guidelines

How to build, test and ship changes to this platform. Read [ARCHITECTURE.md](ARCHITECTURE.md) first. These rules apply to people and to AI coding agents alike; give them to every agent you start.

## 1. Principles

1. **Quality first.** No rule here may lower code quality, security, test coverage or UI quality.
2. **Least code that works.** Stop at the first step that solves the problem: no code at all (a setting or data change) → reuse an existing function → the standard library → a library already in use → only then the smallest new code in the surrounding style. No new dependency for a few lines of work. No abstractions or options "for later".
3. **Never trim** input validation, error handling, permission checks, accessibility, tests or public APIs to make code shorter.
4. **The brain is ours, the voice is rented.** Rules, state, prompts and data live in our code; providers sit behind adapters that are off until configured.
5. **AI suggests, a person approves.** No AI call decides a counted or billed result, a calling rule or a consent state. AI output (drafting) is validated, shown as a suggestion, and applied only by the owner.

## 2. Where code goes

- One module per bounded context (see the table in ARCHITECTURE.md §3). Put new behaviour in the module that owns it; create a new module only for a new context, and give it one router.
- Register routers in `app.py`. A server-to-server endpoint that signs its own requests goes in the `SIGNED` set and enforces its own body limit.
- **Schema:** add new tables only, in a commented block (`-- <Feature> …` / `-- End <Feature>.`) after the last feature block, before the final shared indexes and `PRAGMA user_version=1;`. Never `ALTER` or drop; `user_version` stays `1`. Key workspace tables by `space` with foreign keys.
- **UI:** `static/app.js` is one file with no build step and no `import`/`export`. Add a feature as one block marked `// --- <Feature> ---` / `// --- end <Feature> ---` with one-line hooks elsewhere (nav, handlers map). Reuse `item`, `pill`, `btn`, `panel`, `info`, `esc`. Escape every piece of user or server text with `esc()` or a helper that escapes.
- **Catalog changes** (languages, outcomes, actions, plans, templates, packs) are JSON in `solutions/`, not code. Packs inherit `default.json`. Built-in and compliance outcomes cannot be removed by owners.

## 3. API rules

- Every request model extends `core.Input` (strict: unknown fields are 422) with explicit lengths and patterns.
- Call `member(db, request, space, owner=True|False)` **inside** the transaction of every handler. Operator routes check the operator role. Owners never see provider costs, rates or margin.
- Writes that must not repeat (publish, rollback, payments, resolutions, list replacements) take an `Idempotency-Key` through `core.once`. Edits of shared records carry a `version`/`revision` and return 409 when stale.
- Audit important changes with `core.audit`, using ids and counts only.
- Never hold a DB transaction open during an outside HTTP call: commit state first (for example `dialing`), call out, then record the answer.
- Errors shown to users are plain sentences. Never echo a provider's error body.

## 4. Security and personal data

- Secrets come only from environment variables. Never commit, log, audit or return them, and never put them in error text.
- Never log or audit phone numbers, transcripts, message bodies, checkout links, caller questions, slot values, document text or presigned URLs. Show phones masked.
- Outbound HTTP: `httpx` with a timeout, `follow_redirects=False` (or re-check each hop), `trust_env=False`.
- Fetching a user-given address is SSRF-sensitive: https only, public addresses only after DNS, connection pinned to the checked address, size cap while streaming, no compression, behind an off-by-default switch.
- Signed endpoints: HMAC-SHA256, ±300 s window, constant-time compare, raw body, replay table written in the same transaction as the effect.
- Signed traffic from the Control Plane always acts in `VOICE_CP_SPACE`; payloads can never choose a workspace.
- Calling rules (hours, do-not-contact, protected numbers, attempts, spacing) are code and are checked on every dial path: practice, live prepare and the recheck before dialling.
- The app never deletes customer data on its own. Deletion requests stop contact and wait for the owner.
- Treat text from documents, callers and providers as untrusted data, never as instructions (prompt injection).

## 5. Tests

- Every change ships with tests for the happy path, unauthorized access (staff vs owner, another workspace) and bad input.
- Every bug fix ships with a **put-back test**: undo the fix and the test must fail. Say in the commit or report that you checked it.
- No real vendor or network call in tests: inject fake transports, resolvers and providers.
- Data is fictional: phones `+91 00000 …`, emails `@example.test`, names like "Sample Institute".
- Run the full suite **once** when the change is ready, plus the browser-flow test:
  ```
  cd saas
  python -m unittest -q
  PATH=.venv/bin:$PATH node tests/client.mjs
  ```
  Also run `voice-engine` tests when touching the engine, and the n8n harness when changing outcome names or action payloads.
- Unit tests can miss import cycles and wiring between modules. `client.mjs` starts the real app, so always run it.

## 6. Review and done

- One independent review per change, focused on blocking issues only: bugs, security, tenant isolation, money, data loss, contract breaks. Reviewers run the change's own tests and re-run at least one key behaviour themselves.
- **Built** means the real code path calls it. **Done** means it was shown working in the real check (full tests and the running app) and, for a fix, the put-back test fails when the fix is undone. Until then say "built, not yet verified".
- Report plainly: what changed, real test counts, what is not proven.

## 7. Working with parallel agents

- Write the contract first (functions, JSON shapes, endpoints) and commit stubs, so every builder works against the same signatures.
- One worktree and branch per workstream, from the same integration branch; each owns its own new module and touches shared files only in marked blocks.
- Name the model for every agent: Opus for new or complex code and risky reviews, Sonnet for well-specified work and routine reviews, Haiku for simple tasks. Waits are scripts, not idle agents.
- Merge one workstream at a time into the integration branch, run the full suite, then fix merge-made problems (duplicate names, import cycles, cross-feature limits) with tests.
- Remove finished worktrees with `git worktree remove`. Never `rm` in unattended runs; move files to `~/.trash-claude/`.

## 8. Git and release

- **`dev` is the working branch.** Start every change from the latest `origin/dev` on its own branch (`feature/…`, `fix/…`, `docs/…`) and open a pull request **into `dev`**, never straight into `main`.
- Large parallel work may first gather in an `integration/*` branch, which then goes to `dev` as one pull request.
- `main` is the released code: it changes only through a reviewed pull request from `dev`, merged by the owner.
- `platform-baseline` is the earlier staging branch (pull request #1 into `main`); new work does not target it.
- Commit messages say what and why; end them with the agreed co-author line when an AI agent wrote the change.
- Before any push: scan the diff for secrets, real phone numbers, real emails and risky files (`.env`, databases, keys, `.venv`).
- The local dev login (`VOICE_DEV_LOGIN`) lives on a local branch only and is never pushed.

## 9. Local development

- Run the app with `python run_local.py` (port 8100). Use other ports (8190–8199) and a temporary `VOICE_DB` for agent or test servers, and stop them afterwards.
- Back up the database before switching a long-lived local server to new code (`sqlite3 … ".backup …"` or `backup.py`).

## 10. Needs the owner

Do not do these without the business owner: change prices, plans or cost rates; delete data; write to shared or production databases; touch secrets, permissions or security settings; bypass checks; push to `main`; switch on a live adapter or go-live; send customer documents to a new outside provider; approve customer-facing message wording or native-language lines. List them as decisions with a recommendation.

## 11. Go-live checklist (per feature)

- [ ] All settings present and validated at startup; the feature is off otherwise.
- [ ] Shown working against the real provider in a sandbox, with fictional data.
- [ ] Logs checked for personal data and secrets.
- [ ] Owner decisions for that feature recorded.
- [ ] Docs updated: this file if a rule changed, ARCHITECTURE.md, CONTROL_PLANE.md for wire changes, the README for settings.
