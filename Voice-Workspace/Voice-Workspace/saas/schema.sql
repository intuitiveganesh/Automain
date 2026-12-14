PRAGMA journal_mode=WAL;
BEGIN;
CREATE TABLE IF NOT EXISTS users(
 id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT NOT NULL, password TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
 digest TEXT PRIMARY KEY, user TEXT REFERENCES users, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS attempts(
 bucket TEXT PRIMARY KEY, tries INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS spaces(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
 actions TEXT DEFAULT '["sheets","whatsapp"]', created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS operators(user TEXT PRIMARY KEY REFERENCES users);
CREATE TABLE IF NOT EXISTS holds(
 space TEXT PRIMARY KEY REFERENCES spaces, actor TEXT REFERENCES operators(user), reason TEXT NOT NULL, at INTEGER);
CREATE TABLE IF NOT EXISTS team(
 space TEXT REFERENCES spaces, user TEXT REFERENCES users, role TEXT CHECK(role IN ('owner','staff')),
 PRIMARY KEY(space,user));
CREATE TABLE IF NOT EXISTS invitations(
 digest TEXT PRIMARY KEY, space TEXT REFERENCES spaces, email TEXT NOT NULL, expires INTEGER NOT NULL,
 UNIQUE(space,email));
CREATE TABLE IF NOT EXISTS agents(
 space TEXT REFERENCES spaces, id TEXT, version INTEGER NOT NULL, config TEXT NOT NULL,
 PRIMARY KEY(space,id));
CREATE TABLE IF NOT EXISTS leads(
 space TEXT REFERENCES spaces, id TEXT, name TEXT NOT NULL, reference TEXT NOT NULL,
 voice INTEGER NOT NULL, whatsapp INTEGER NOT NULL, note TEXT NOT NULL,
 version INTEGER NOT NULL, updated INTEGER NOT NULL,
 PRIMARY KEY(space,id), UNIQUE(space,reference));
CREATE TABLE IF NOT EXISTS consent(
 space TEXT, lead TEXT, voice INTEGER, whatsapp INTEGER, evidence TEXT NOT NULL,
 actor TEXT REFERENCES users, at INTEGER, FOREIGN KEY(space,lead) REFERENCES leads(space,id));
CREATE TABLE IF NOT EXISTS campaigns(
 space TEXT REFERENCES spaces, id TEXT, name TEXT, agent TEXT, language TEXT,
 status TEXT, created INTEGER, PRIMARY KEY(space,id), FOREIGN KEY(space,agent) REFERENCES agents(space,id));
CREATE TABLE IF NOT EXISTS audience(
 space TEXT, campaign TEXT, lead TEXT, state TEXT DEFAULT 'queued', PRIMARY KEY(space,campaign,lead),
 FOREIGN KEY(space,campaign) REFERENCES campaigns(space,id), FOREIGN KEY(space,lead) REFERENCES leads(space,id));
CREATE TABLE IF NOT EXISTS calls(
 space TEXT, id TEXT, lead TEXT, agent TEXT, revision INTEGER, snapshot TEXT, campaign TEXT,
 language TEXT, outcome TEXT, transcript TEXT, seconds INTEGER CHECK(seconds>0), created INTEGER,
 PRIMARY KEY(space,id), UNIQUE(space,campaign,lead),
 FOREIGN KEY(space,lead) REFERENCES leads(space,id), FOREIGN KEY(space,agent) REFERENCES agents(space,id),
 FOREIGN KEY(space,campaign) REFERENCES campaigns(space,id));
CREATE TABLE IF NOT EXISTS simulation_links(
 space TEXT, call_id TEXT, tenant TEXT NOT NULL, remote TEXT UNIQUE, state TEXT NOT NULL,
 checked INTEGER NOT NULL, PRIMARY KEY(space,call_id),
 FOREIGN KEY(space,call_id) REFERENCES calls(space,id));
CREATE TABLE IF NOT EXISTS tasks(
 space TEXT, id TEXT, call TEXT, owner TEXT, note TEXT, due INTEGER, closed INTEGER DEFAULT 0,
 version INTEGER DEFAULT 1, PRIMARY KEY(space,id), UNIQUE(space,call),
 FOREIGN KEY(space,call) REFERENCES calls(space,id), FOREIGN KEY(space,owner) REFERENCES team(space,user));
CREATE TABLE IF NOT EXISTS jobs(
 space TEXT, id TEXT, call TEXT, action TEXT, status TEXT DEFAULT 'queued', attempts INTEGER DEFAULT 0,
 due INTEGER, lease TEXT, PRIMARY KEY(space,id), UNIQUE(space,call,action),
 FOREIGN KEY(space,call) REFERENCES calls(space,id));
CREATE TABLE IF NOT EXISTS orders(
 space TEXT REFERENCES spaces, id TEXT PRIMARY KEY, item TEXT, paise INTEGER, seconds INTEGER, days INTEGER,
 gateway TEXT, external TEXT UNIQUE, payment TEXT UNIQUE, status TEXT, created INTEGER, paid_at INTEGER);
CREATE TABLE IF NOT EXISTS grants(
 space TEXT REFERENCES spaces, source TEXT, item TEXT, remaining INTEGER CHECK(remaining>=0), expires INTEGER,
 PRIMARY KEY(space,source));
CREATE TABLE IF NOT EXISTS ledger(
 space TEXT REFERENCES spaces, event TEXT, delta INTEGER, at INTEGER, PRIMARY KEY(space,event));
CREATE TABLE IF NOT EXISTS requests(
 space TEXT REFERENCES spaces, user TEXT REFERENCES users, operation TEXT, key TEXT, fingerprint TEXT, result TEXT,
 PRIMARY KEY(space,user,operation,key));
CREATE TABLE IF NOT EXISTS audit(
 space TEXT REFERENCES spaces, actor TEXT, event TEXT, target TEXT, at INTEGER);
-- Solutions catalog: the workspace's industry pack and its own language and outcome edits.
CREATE TABLE IF NOT EXISTS solutions(
 space TEXT PRIMARY KEY REFERENCES spaces, pack TEXT NOT NULL, config TEXT NOT NULL, version INTEGER NOT NULL DEFAULT 1);
-- End solutions catalog.
-- Knowledge base: which approved answer a practice call reached, or why it went to a person.
CREATE TABLE IF NOT EXISTS call_insights(
 space TEXT, call TEXT, matched TEXT, reason TEXT, PRIMARY KEY(space,call),
 FOREIGN KEY(space,call) REFERENCES calls(space,id));
-- End knowledge base.
-- Message rules: which action and message to queue after a call outcome.
CREATE TABLE IF NOT EXISTS rules(
 space TEXT REFERENCES spaces, id TEXT, name TEXT NOT NULL, outcome TEXT NOT NULL, action TEXT NOT NULL,
 template TEXT NOT NULL, delay INTEGER NOT NULL, active INTEGER NOT NULL, version INTEGER NOT NULL,
 PRIMARY KEY(space,id));
CREATE TABLE IF NOT EXISTS job_messages(
 space TEXT, job TEXT, rule TEXT, body TEXT NOT NULL, PRIMARY KEY(space,job),
 FOREIGN KEY(space,job) REFERENCES jobs(space,id));
-- End message rules.
-- Do not contact: the person asked not to be contacted. Blocks campaign calls and WhatsApp.
CREATE TABLE IF NOT EXISTS do_not_contact(
 space TEXT, lead TEXT, actor TEXT REFERENCES users, at INTEGER NOT NULL, PRIMARY KEY(space,lead),
 FOREIGN KEY(space,lead) REFERENCES leads(space,id));
-- End do not contact.
-- Lead phone numbers, E.164. Shown masked in the app; only live adapters read them in full.
CREATE TABLE IF NOT EXISTS lead_phones(
 space TEXT, lead TEXT, phone TEXT NOT NULL, updated INTEGER NOT NULL, PRIMARY KEY(space,lead),
 FOREIGN KEY(space,lead) REFERENCES leads(space,id));
CREATE INDEX IF NOT EXISTS lead_phones_phone ON lead_phones(space, phone);
-- End lead phone numbers.
-- Live voice through the Control Plane (pilot). Off unless VOICE_LIVE_CALLS=1 and the bridge is bound.
-- Signed event ids already processed, so a replayed event is not applied twice.
CREATE TABLE IF NOT EXISTS cp_events(
 id TEXT PRIMARY KEY, space TEXT REFERENCES spaces, type TEXT NOT NULL, at INTEGER NOT NULL);
-- A recorded call that came from a real Control Plane call. One local call per remote call id.
CREATE TABLE IF NOT EXISTS live_calls(
 space TEXT, call_id TEXT, tenant TEXT NOT NULL, remote TEXT NOT NULL, direction TEXT NOT NULL,
 started INTEGER NOT NULL, PRIMARY KEY(space,call_id), UNIQUE(tenant,remote),
 FOREIGN KEY(space,call_id) REFERENCES calls(space,id));
-- Live campaign dispatch per audience row: an outbound intent (dialing, review, done) or an exclusion reason.
CREATE TABLE IF NOT EXISTS live_audience(
 space TEXT, campaign TEXT, lead TEXT, intent TEXT UNIQUE, state TEXT NOT NULL, reason TEXT, remote TEXT,
 updated INTEGER NOT NULL, PRIMARY KEY(space,campaign,lead),
 FOREIGN KEY(space,campaign,lead) REFERENCES audience(space,campaign,lead));
-- End live voice.
-- Live WhatsApp (Meta Cloud API): a rule's approved template, the values to fill it, the last send per job and
-- inbound message IDs (for replay protection and a count; no content or sender is kept).
CREATE TABLE IF NOT EXISTS wa_templates(
 space TEXT, rule TEXT, name TEXT NOT NULL, language TEXT NOT NULL, params TEXT NOT NULL, PRIMARY KEY(space,rule),
 FOREIGN KEY(space,rule) REFERENCES rules(space,id) ON DELETE CASCADE);
CREATE TABLE IF NOT EXISTS wa_values(
 space TEXT, job TEXT, vals TEXT NOT NULL, PRIMARY KEY(space,job), FOREIGN KEY(space,job) REFERENCES jobs(space,id));
CREATE TABLE IF NOT EXISTS wa_sends(
 space TEXT, job TEXT, message TEXT UNIQUE, reason TEXT, at INTEGER NOT NULL, PRIMARY KEY(space,job),
 FOREIGN KEY(space,job) REFERENCES jobs(space,id));
CREATE TABLE IF NOT EXISTS wa_inbound(
 space TEXT REFERENCES spaces, message TEXT, at INTEGER NOT NULL, PRIMARY KEY(space,message));
-- End live WhatsApp.
-- Hardening: two-factor sign-in, session details and password reset. Tokens and codes are stored as digests only.
CREATE TABLE IF NOT EXISTS mfa(
 user TEXT PRIMARY KEY REFERENCES users, secret TEXT NOT NULL, active INTEGER NOT NULL,
 last_step INTEGER NOT NULL DEFAULT 0, created INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS recovery_codes(
 user TEXT REFERENCES users, digest TEXT, PRIMARY KEY(user,digest));
CREATE TABLE IF NOT EXISTS mfa_pending(
 digest TEXT PRIMARY KEY, user TEXT REFERENCES users, expires INTEGER NOT NULL, failures INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS session_details(
 digest TEXT PRIMARY KEY REFERENCES sessions ON DELETE CASCADE, id TEXT UNIQUE NOT NULL,
 created INTEGER NOT NULL, device TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS password_resets(
 digest TEXT PRIMARY KEY, user TEXT REFERENCES users, expires INTEGER NOT NULL);
-- End hardening.
-- Reports: when a follow-up was resolved, for response times. Reopening it removes the row.
CREATE TABLE IF NOT EXISTS task_resolutions(
 space TEXT, task TEXT, at INTEGER NOT NULL, PRIMARY KEY(space,task),
 FOREIGN KEY(space,task) REFERENCES tasks(space,id));
-- End reports.
-- Warm transfer: an agent's staff number for live calls (E.164, shown masked; hours IST, NULL = the workspace's
-- calling hours) and what a live call's transfer did (staff leg seconds; the caller leg stays the billed time).
CREATE TABLE IF NOT EXISTS agent_transfers(
 space TEXT, agent TEXT, number TEXT NOT NULL, hours_start INTEGER, hours_end INTEGER, announce INTEGER NOT NULL,
 updated INTEGER NOT NULL, PRIMARY KEY(space,agent), FOREIGN KEY(space,agent) REFERENCES agents(space,id));
CREATE TABLE IF NOT EXISTS live_transfers(
 space TEXT, call_id TEXT, attempted INTEGER NOT NULL, connected INTEGER NOT NULL, seconds INTEGER NOT NULL,
 PRIMARY KEY(space,call_id), FOREIGN KEY(space,call_id) REFERENCES calls(space,id));
-- End warm transfer.
-- Checkout links: the store's allowed web addresses (owner-set JSON list of hosts) and each lead's checkout link.
-- The link is personal data: never logged and never put in audit text.
CREATE TABLE IF NOT EXISTS store_hosts(
 space TEXT PRIMARY KEY REFERENCES spaces, hosts TEXT NOT NULL, updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS lead_links(
 space TEXT, lead TEXT, link TEXT NOT NULL, updated INTEGER NOT NULL, PRIMARY KEY(space,lead),
 FOREIGN KEY(space,lead) REFERENCES leads(space,id));
-- End checkout links.
-- W1 agent profiles: the profile the Control Plane fetches per call (ARCHITECTURE-R4.md). One draft and one live row
-- per agent; revision is the draft's edit counter, or the live row's publish number in profile_revisions.
-- source is the revision a rollback copied. Never holds the staff number.
CREATE TABLE IF NOT EXISTS agent_profiles(
 space TEXT, agent TEXT, stage TEXT CHECK(stage IN ('draft','live')), revision INTEGER NOT NULL, profile TEXT NOT NULL,
 actor TEXT REFERENCES users, updated INTEGER NOT NULL, PRIMARY KEY(space,agent,stage),
 FOREIGN KEY(space,agent) REFERENCES agents(space,id));
CREATE TABLE IF NOT EXISTS profile_revisions(
 space TEXT, agent TEXT, revision INTEGER, profile TEXT NOT NULL, actor TEXT REFERENCES users, source INTEGER,
 published INTEGER NOT NULL, PRIMARY KEY(space,agent,revision), FOREIGN KEY(space,agent) REFERENCES agents(space,id));
-- End W1.
-- W5 ops: recording keys, operator cost rates (millipaise per unit, none by default), per-call cost lines,
-- usage with no rate (unpriced), reply latency, and prepaid provider balances (paise) for the low-balance alert.
CREATE TABLE IF NOT EXISTS call_recordings(
 space TEXT, call_id TEXT, key TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(space,call_id),
 FOREIGN KEY(space,call_id) REFERENCES calls(space,id));
CREATE TABLE IF NOT EXISTS cost_rates(
 item TEXT PRIMARY KEY, millipaise INTEGER NOT NULL CHECK(millipaise>=0), updated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS call_costs(
 space TEXT, call_id TEXT, item TEXT, units INTEGER NOT NULL, millipaise INTEGER NOT NULL, at INTEGER NOT NULL,
 PRIMARY KEY(space,call_id,item), FOREIGN KEY(space,call_id) REFERENCES calls(space,id));
CREATE INDEX IF NOT EXISTS call_costs_at ON call_costs(item,at);
CREATE TABLE IF NOT EXISTS call_unpriced(
 space TEXT, call_id TEXT, item TEXT, units INTEGER NOT NULL, PRIMARY KEY(space,call_id,item),
 FOREIGN KEY(space,call_id) REFERENCES calls(space,id));
CREATE TABLE IF NOT EXISTS call_latency(
 space TEXT, call_id TEXT, p50_ms INTEGER NOT NULL, p95_ms INTEGER NOT NULL, turns INTEGER NOT NULL,
 PRIMARY KEY(space,call_id), FOREIGN KEY(space,call_id) REFERENCES calls(space,id));
CREATE TABLE IF NOT EXISTS provider_balances(
 provider TEXT PRIMARY KEY, balance_paise INTEGER NOT NULL, set_at INTEGER NOT NULL, actor TEXT REFERENCES operators(user));
-- End W5.
-- W3 control plane bridge: Control Plane tool calls. The result of each tool call id (a repeat returns it), the
-- details a caller gave, the once-per-call WhatsApp details mark (the "Details sent" outcome's message rule sends
-- the message), callbacks shown in the inbox and questions the agent could not answer. Caller questions and
-- details are personal data: never logged or put in audit text.
CREATE TABLE IF NOT EXISTS cp_tool_calls(
 space TEXT REFERENCES spaces, id TEXT, call_id TEXT NOT NULL, tool TEXT NOT NULL, result TEXT NOT NULL,
 at INTEGER NOT NULL, PRIMARY KEY(space,id));
CREATE TABLE IF NOT EXISTS lead_details(
 space TEXT, lead TEXT, profession TEXT, experience TEXT, goal TEXT, interest TEXT, notes TEXT,
 updated INTEGER NOT NULL, PRIMARY KEY(space,lead), FOREIGN KEY(space,lead) REFERENCES leads(space,id));
CREATE TABLE IF NOT EXISTS whatsapp_details(
 space TEXT, call_id TEXT, lead TEXT NOT NULL, at INTEGER NOT NULL, PRIMARY KEY(space,call_id),
 FOREIGN KEY(space,lead) REFERENCES leads(space,id));
CREATE TABLE IF NOT EXISTS callbacks(
 space TEXT, id TEXT, lead TEXT NOT NULL, agent TEXT NOT NULL, call_id TEXT NOT NULL, at INTEGER NOT NULL,
 who TEXT NOT NULL CHECK(who IN ('ai','human')), created INTEGER NOT NULL, PRIMARY KEY(space,id),
 FOREIGN KEY(space,lead) REFERENCES leads(space,id), FOREIGN KEY(space,agent) REFERENCES agents(space,id));
CREATE INDEX IF NOT EXISTS callbacks_due ON callbacks(space,at);
CREATE TABLE IF NOT EXISTS knowledge_gaps(
 space TEXT, id TEXT, agent TEXT NOT NULL, call_id TEXT NOT NULL, question TEXT NOT NULL, created INTEGER NOT NULL,
 PRIMARY KEY(space,id), FOREIGN KEY(space,agent) REFERENCES agents(space,id));
-- End W3.
-- W4 calling rules: owner-set staff numbers campaigns never dial (E.164, shown masked, at most 10), and data
-- deletion requests the owner completes by hand (the app never deletes on its own; actor = who marked it done).
CREATE TABLE IF NOT EXISTS protected_numbers(
 space TEXT REFERENCES spaces, id TEXT, phone TEXT NOT NULL, label TEXT NOT NULL, updated INTEGER NOT NULL,
 PRIMARY KEY(space,id), UNIQUE(space,phone));
CREATE TABLE IF NOT EXISTS deletion_requests(
 space TEXT, id TEXT, lead TEXT NOT NULL, source TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('open','done')),
 created INTEGER NOT NULL, closed INTEGER, actor TEXT REFERENCES users, PRIMARY KEY(space,id),
 FOREIGN KEY(space,lead) REFERENCES leads(space,id));
-- End W4.
-- W2 knowledge sources: an agent's own material (pasted text, files read as text, fetched pages) for search and
-- AI drafting. chunks is the full-text index: words is the folded, tokenized text; text is what search returns.
CREATE TABLE IF NOT EXISTS knowledge_sources(
 space TEXT, id TEXT, agent TEXT NOT NULL, kind TEXT NOT NULL CHECK(kind IN ('text','file','url')),
 title TEXT NOT NULL, body TEXT NOT NULL, chars INTEGER NOT NULL, actor TEXT NOT NULL, created INTEGER NOT NULL,
 PRIMARY KEY(space,id), FOREIGN KEY(space,agent) REFERENCES agents(space,id));
CREATE INDEX IF NOT EXISTS agent_sources ON knowledge_sources(space,agent);
CREATE VIRTUAL TABLE IF NOT EXISTS source_chunks USING fts5(
 words, text UNINDEXED, space UNINDEXED, agent UNINDEXED, source UNINDEXED);
-- End W2.
CREATE INDEX IF NOT EXISTS history ON calls(space,created DESC);
CREATE INDEX IF NOT EXISTS due_jobs ON jobs(status,due);
CREATE INDEX IF NOT EXISTS pending ON tasks(space,closed,due);
CREATE INDEX IF NOT EXISTS financials ON orders(space,created);
PRAGMA user_version=1;
COMMIT;
