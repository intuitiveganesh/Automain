# Developer handoff

The runnable project is under `saas/`. Treat the four standalone HTML files under `mockups/` as design references. Keep their fictional data separate from the API. The first working path is an admissions callback followed by a staff task, an automation action and a practice balance change.

| Area | Source |
|---|---|
| Startup, routes and origin policy | `saas/run_local.py` and `saas/app.py` |
| Scoped storage and idempotency | `saas/core.py` and `saas/schema.sql` |
| Sessions, membership and operator controls | `saas/identity.py` |
| Agents, contacts, tasks and campaign batches | `saas/business.py` |
| Practice credits and test payment handling | `saas/billing.py` |
| Signed staging delivery and voice simulator bridge | `saas/connectors.py` |
| Responsive web app and test checkout | `saas/static/` |
| Backend, client and browser tests | `saas/tests/` |

The neutral export uses `VOICE_` environment variables and `X-Voice-` request headers. Staging receivers must use matching headers. The staging voice adapter defaults to `assistant@draft`. Use a configured sandbox draft for integration tests. The separate voice service, live SIP, vendor credentials and n8n workflows are outside this package.

## Suggested starting prompt for Codex or Claude Code

> Read START-HERE.md, saas/README.md, the schema, tests and all four mockups. Work in the local project. First run the existing Python tests and Node client integration test. Compare the call desk design with the real API-backed app. Implement the first missing workflow end to end, starting with a filterable follow-up inbox and agent assignment. Retain the current workspace isolation, opt-in checks, stale-edit protection and idempotency. Use only fictional data and mocked providers. Add tests for unauthorized access and for the happy path. Check desktop and phone layouts. Report changed files, actual test results and remaining gaps. Leave deployments, outbound calls, external messages, payment collection and remote pushes disabled.

## Release boundaries

- Calls and bookings in the local app are scripted. Production telephony and calendar integration require separate validation.
- Credits in the default environment have no cash value. Razorpay is test-only. The billing lab includes sample economics beyond the server implementation.
- The call desk includes draft messages, triage and CSV export as design examples. They are not all wired to the server.
- Do not expose this single-process pilot to the public. Review account recovery, role policies, data retention, backups, performance and operational controls first.
