// Runs the exact Code-node JavaScript and Postgres queries from workflows/entry.json against signed requests from
// the app's real connectors.run_job (fixture.py capture). The queries run in a throwaway postgres:16 container
// (no published port), removed at the end. Usage, from this folder: node harness.mjs [path/to/python]
import assert from 'node:assert/strict';
import {createHmac, randomBytes} from 'node:crypto';
import {execFile, execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';
import {promisify} from 'node:util';

const here = new URL('.', import.meta.url).pathname;
const python = process.argv[2] || process.env.PYTHON || `${here}../../saas/.venv/bin/python`;
const fixture = JSON.parse(execFileSync(python, [`${here}fixture.py`, 'capture'], {stdio: ['ignore', 'pipe', 'ignore']}));
const entry = JSON.parse(readFileSync(`${here}../workflows/entry.json`, 'utf8'));
const param = name => entry.nodes.find(n => n.name === name).parameters;
const AsyncFunction = (async () => {}).constructor;
const require = createRequire(import.meta.url);

// ---- Postgres: the receiver's claim table, with the workflow's own queries ----
const PG = 'voice-pg-harness';
const docker = (...args) => execFileSync('docker', args, {stdio: ['pipe', 'pipe', 'ignore']}).toString();
try { docker('rm', '-f', PG); } catch {}
docker('run', '-d', '--name', PG, '-e', 'POSTGRES_PASSWORD=' + randomBytes(12).toString('hex'), 'postgres:16-alpine');
process.on('exit', () => { try { docker('rm', '-f', PG); } catch {} });
const psql = ['exec', '-i', PG, 'psql', '-U', 'postgres', '-tAq', '-v', 'ON_ERROR_STOP=1'];
const sql = text => execFileSync('docker', psql, {input: text, stdio: ['pipe', 'pipe', 'ignore']}).toString().trim();
for (let i = 0; ; i++) {
  try { if (sql('SELECT 1') === '1') break; } catch { if (i > 60) throw new Error('postgres did not start'); }
  await new Promise(r => setTimeout(r, 500));
}
sql(readFileSync(`${here}../schema.sql`, 'utf8'));
const lit = s => `'${String(s).replace(/'/g, "''")}'`;
// pg-promise in the n8n Postgres node substitutes $1 with the escaped value; PREPARE does the same here.
const statement = (name, id) => `PREPARE q(text) AS ${param(name).query}; EXECUTE q(${lit(id)});`;
const query = (name, id) => sql(statement(name, id));
const queryAsync = (name, id) => new Promise((ok, fail) => {
  const child = execFile('docker', psql, (err, out) => err ? fail(err) : ok(out.trim()));
  child.stdin.end(statement(name, id));
});
const row = id => sql(`SELECT attempts, claimed_at IS NOT NULL, done_at IS NOT NULL, coalesce(done_at::text, '')
                       FROM voice_deliveries WHERE action_id = ${lit(id)}`);

// ---- Code node: one n8n execution of "Verify signature" with the Webhook item, as n8n provides it ----
let env = {VOICE_N8N_SECRET: fixture.secret, VOICE_N8N_SPACE: fixture.space};
async function verify(item) {
  const fn = new AsyncFunction('$input', '$env', 'require', param('Verify signature').jsCode);
  const helpers = {getBinaryDataBuffer: async (i, key) => Buffer.from(item.binary[key].data, 'base64')};
  const out = await fn.call({helpers}, {first: () => item, all: () => [item]}, env, require);
  assert.equal(out.length, 1);
  return out[0].json;
}
const webhook = (headers, body) => ({
  json: {headers: Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v])), body: {}},
  binary: {data: {data: body, mimeType: 'application/json'}},
});
const sign = (ts, raw) => 'sha256=' + createHmac('sha256', fixture.secret).update(ts + '.').update(raw).digest('hex');
// The Route switch after a successful claim, as data: first matching output wins.
const route = j => j.practice ? 'practice' : j.action;

// One receiver run, as the entry workflow wires it: verify → claim → (done: 200, busy: 409) or route → write →
// Mark done (200) or, when the write fails, Release claim (502). Writes are counted per action id.
const counts = new Map(), writes = new Proxy({}, {get: (_, id) => counts.get(id)});  // a Map: no prototype keys
async function receive(req, write = 'ok') {
  const verdict = await verify(webhook(req.headers, req.body));
  if (verdict.verdict !== 'ok') return {verdict, status: verdict.status};
  const id = verdict.action_id, claim = query('Claim action', id);
  if (claim !== 'claimed') return {verdict, claim, status: claim === 'done' ? 200 : 409};
  counts.set(id, (counts.get(id) || 0) + 1);
  if (write === 'fail') return {verdict, claim, path: route(verdict), status: 502, released: query('Release claim', id)};
  return {verdict, claim, path: route(verdict), status: 200, done: query('Mark done', id)};
}

const results = [];
const test = async (name, fn) => { await fn(); results.push(name); console.log('ok -', name); };
const reqs = fixture.requests;
const payload = r => JSON.parse(Buffer.from(r.body, 'base64'));
const now = () => Math.floor(Date.now() / 1000);
const resign = (r, ts, raw = Buffer.from(r.body, 'base64')) =>
  ({headers: {...r.headers, 'X-Voice-Time': String(ts), 'X-Voice-Signature': sign(ts, raw)}, body: raw.toString('base64')});
// A request the app would sign for another job: same payload, new action id.
const fresh = (r, id) => {
  const raw = Buffer.from(JSON.stringify({...payload(r), action_id: id}));
  return resign({headers: {...r.headers, 'Idempotency-Key': id}, body: raw.toString('base64')}, now(), raw);
};

await test('every request from run_job verifies, is claimed, routed, written once and acknowledged', async () => {
  assert.equal(reqs.length, 14);
  for (const r of reqs) {
    const p = payload(r), res = await receive(r);
    if (!p.practice && p.action === 'whatsapp') {
      assert.deepEqual([res.status, res.verdict.error], [422, 'unsupported action']);
      continue;
    }
    assert.equal(res.claim, 'claimed', JSON.stringify(res));
    assert.equal(res.path, p.practice ? 'practice' : p.action);
    assert.deepEqual([res.status, res.done, writes[p.action_id]], [200, p.action_id, 1]);
  }
});
await test('practice payloads route only to the practice sheet, whatever their action', async () => {
  const practice = reqs.map(payload).filter(p => p.practice);
  assert.deepEqual(practice.map(p => p.action).sort(), ['calendar', 'crm', 'email', 'sheets']);
  assert.ok(practice.every(p => route(p) === 'practice'));
});
await test('the phone number reaches only the crm route of an opted-in lead', async () => {
  const all = reqs.map(payload), withPhone = all.filter(p => 'phone' in p);
  assert.equal(withPhone.length, 2);
  assert.ok(withPhone.every(p => p.action === 'crm' && p.lead_reference === 'DA-001' && p.phone === '+910000012345'));
  assert.ok(all.some(p => p.action === 'crm' && p.lead_reference === 'DA-002' && !('phone' in p)));  // no opt-in
});
await test('a byte-for-byte replay is answered 200 with no write and no change to its stored row', async () => {
  const r = reqs[3], id = payload(r).action_id, before = row(id), res = await receive(r);
  assert.deepEqual([res.claim, res.status, writes[id]], ['done', 200, 1]);
  assert.equal(row(id), before);
});
await test('an app retry (new time and signature, same action id) is answered 200 with no write', async () => {
  const res = await receive(resign(reqs[0], now()));
  assert.deepEqual([res.claim, res.status, writes[payload(reqs[0]).action_id]], ['done', 200, 1]);
});
await test('a tampered body is rejected', async () => {
  const raw = Buffer.from(reqs[8].body, 'base64').toString().replace('"outcome":"Callback"', '"outcome":"Booked"');
  const v = (await receive({headers: reqs[8].headers, body: Buffer.from(raw).toString('base64')})).verdict;
  assert.deepEqual([v.verdict, v.status, v.error], ['reject', 401, 'bad signature']);
});
await test('a forged signature, a wrong secret and a missing header are rejected', async () => {
  const r = reqs[1], bad = {...r.headers, 'X-Voice-Signature': 'sha256=' + '0'.repeat(64)};
  assert.equal((await receive({...r, headers: bad})).verdict.error, 'bad signature');
  const {'X-Voice-Signature': _, ...none} = r.headers;
  assert.equal((await receive({...r, headers: none})).verdict.error, 'missing or malformed signature');
  env = {...env, VOICE_N8N_SECRET: 'another-secret-of-enough-length'};
  assert.equal((await receive(resign(r, now()))).verdict.error, 'bad signature');
  env = {...env, VOICE_N8N_SECRET: fixture.secret};
});
await test('timestamps older (or further ahead) than 300 s are rejected; 299 s old is accepted', async () => {
  for (const [age, want] of [[301, 'reject'], [-301, 'reject'], [299, 'ok']]) {
    const v = (await receive(resign(reqs[2], now() - age))).verdict;
    assert.equal(v.verdict, want, `age ${age}`);
    if (want === 'reject') assert.equal(v.error, 'stale timestamp');
  }
});
await test('another workspace, a mismatched Idempotency-Key or a missing secret is rejected', async () => {
  env = {...env, VOICE_N8N_SPACE: 'some-other-workspace'};
  assert.equal((await receive(reqs[2])).status, 403);
  env = {...env, VOICE_N8N_SPACE: fixture.space};
  assert.equal((await receive({...reqs[2], headers: {...reqs[2].headers, 'Idempotency-Key': 'x'}})).status, 400);
  env = {VOICE_N8N_SPACE: fixture.space};
  assert.equal((await receive(reqs[2])).status, 500);
  env = {VOICE_N8N_SECRET: fixture.secret, VOICE_N8N_SPACE: fixture.space};
});
await test('a failed write releases its claim, so the retry writes once and later repeats do not', async () => {
  const id = 'harness-fail-1';
  assert.deepEqual([(await receive(fresh(reqs[3], id), 'fail')).status, row(id)], [502, '1|f|f|']);
  assert.deepEqual([(await receive(fresh(reqs[3], id))).status, writes[id]], [200, 2]);
  assert.deepEqual([(await receive(fresh(reqs[3], id))).claim, writes[id]], ['done', 2]);
  assert.match(row(id), /^2\|t\|t\|/);
});
await test('an in-flight claim answers 409 with no write; after 300 s it may be taken again', async () => {
  const id = 'harness-stuck-1';
  assert.equal(query('Claim action', id), 'claimed');          // a write that never finished
  assert.deepEqual([(await receive(fresh(reqs[3], id))).status, writes[id]], [409, undefined]);
  sql(`UPDATE voice_deliveries SET claimed_at = now() - interval '299 seconds' WHERE action_id = ${lit(id)}`);
  assert.equal((await receive(fresh(reqs[3], id))).status, 409);
  sql(`UPDATE voice_deliveries SET claimed_at = now() - interval '301 seconds' WHERE action_id = ${lit(id)}`);
  assert.deepEqual([(await receive(fresh(reqs[3], id))).status, writes[id]], [200, 1]);
});
await test('20 simultaneous claims of one action id: exactly one is claimed', async () => {
  const states = await Promise.all(Array.from({length: 20}, () => queryAsync('Claim action', 'harness-burst-1')));
  assert.deepEqual([states.filter(s => s === 'claimed').length, states.filter(s => s === 'busy').length], [1, 19]);
});
await test("the reviewer's race: A claimed, B claimed, A done, B done last; both retries are answered with no write",
  async () => {
    const [a, b] = ['harness-race-A', 'harness-race-B'];
    assert.deepEqual([query('Claim action', a), query('Claim action', b)], ['claimed', 'claimed']);
    assert.deepEqual([query('Mark done', a), query('Mark done', b)], [a, b]);
    assert.deepEqual([(await receive(fresh(reqs[11], a))).claim, (await receive(fresh(reqs[11], b))).claim], ['done', 'done']);
    assert.deepEqual([writes[a], writes[b]], [undefined, undefined]);
  });
await test('ids like __proto__ and constructor are ordinary keys: claimed once, then done', async () => {
  for (const id of ['__proto__', 'constructor', 'toString']) {
    assert.deepEqual([(await receive(fresh(reqs[3], id))).status, writes[id]], [200, 1]);
    assert.deepEqual([(await receive(fresh(reqs[3], id))).claim, writes[id]], ['done', 1]);
  }
});
console.log(`${results.length} harness checks passed`);
