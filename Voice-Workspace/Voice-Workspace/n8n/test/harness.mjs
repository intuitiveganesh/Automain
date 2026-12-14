// Runs the exact Code-node JavaScript from workflows/entry.json against signed requests from the app's real
// connectors.run_job (fixture.py capture). Usage, from this folder: node harness.mjs [path/to/python]
import assert from 'node:assert/strict';
import {createHmac} from 'node:crypto';
import {execFileSync} from 'node:child_process';
import {readFileSync} from 'node:fs';
import {createRequire} from 'node:module';

const here = new URL('.', import.meta.url).pathname;
const python = process.argv[2] || process.env.PYTHON || `${here}../../saas/.venv/bin/python`;
const fixture = JSON.parse(execFileSync(python, [`${here}fixture.py`, 'capture'], {stdio: ['ignore', 'pipe', 'ignore']}));
const entry = JSON.parse(readFileSync(`${here}../workflows/entry.json`, 'utf8'));
const code = name => entry.nodes.find(n => n.name === name).parameters.jsCode;
const AsyncFunction = (async () => {}).constructor;
const require = createRequire(import.meta.url);

// One n8n execution of a Code node: the Webhook item (headers lower-cased by Node, raw body as binary "data"),
// the env, persisted workflow static data and earlier node output, as n8n provides them.
let staticData = {};
let env = {VOICE_N8N_SECRET: fixture.secret, VOICE_N8N_SPACE: fixture.space};
async function run(name, item, earlier = {}) {
  const fn = new AsyncFunction('$input', '$env', '$getWorkflowStaticData', '$', 'require', code(name));
  const helpers = {getBinaryDataBuffer: async (i, key) => Buffer.from(item.binary[key].data, 'base64')};
  const out = await fn.call({helpers}, {first: () => item, all: () => [item]}, env, () => staticData,
                            node => ({first: () => earlier[node]}), require);
  assert.equal(out.length, 1);
  return out[0].json;
}
const webhook = (headers, body) => ({
  json: {headers: Object.fromEntries(Object.entries(headers).map(([k, v]) => [k.toLowerCase(), v])), body: {}},
  binary: {data: {data: body, mimeType: 'application/json'}},
});
const sign = (ts, raw) => 'sha256=' + createHmac('sha256', fixture.secret).update(ts + '.').update(raw).digest('hex');
// The Route switch, as data: first matching output wins.
const route = j => j.verdict !== 'ok' ? j.verdict : j.practice ? 'practice'
  : ['sheets', 'crm', 'calendar', 'email'].includes(j.action) ? j.action : 'unsupported action';
// One full receiver run: verify, route, pretend the destination write succeeded, mark accepted.
async function receive(req, write = true) {
  const item = webhook(req.headers, req.body);
  const verdict = await run('Verify signature', item);
  const path = route(verdict);
  if (path === 'reject' || path === 'unsupported action' || (!write && path !== 'duplicate')) return {verdict, path};
  return {verdict, path, reply: await run('Mark accepted', item, {'Verify signature': {json: verdict}})};
}

const results = [];
const test = async (name, fn) => { await fn(); results.push(name); console.log('ok -', name); };
const reqs = fixture.requests;
const payload = r => JSON.parse(Buffer.from(r.body, 'base64'));
const resign = (r, ts, raw = Buffer.from(r.body, 'base64')) =>
  ({headers: {...r.headers, 'X-Voice-Time': String(ts), 'X-Voice-Signature': sign(ts, raw)}, body: raw.toString('base64')});
const now = () => Math.floor(Date.now() / 1000);

await test('every request from run_job verifies, routes and is acknowledged with its action id', async () => {
  assert.equal(reqs.length, 14);
  for (const r of reqs) {
    const p = payload(r), {verdict, path, reply} = await receive(r);
    assert.equal(verdict.verdict, 'ok', JSON.stringify(verdict));
    assert.equal(verdict.version, 2);
    assert.equal(path, p.practice ? 'practice' : p.action === 'whatsapp' ? 'unsupported action' : p.action);
    if (path !== 'unsupported action') assert.deepEqual(reply, {accepted: p.action_id});
  }
});
await test('practice payloads route only to the practice sheet, whatever their action', async () => {
  const practice = reqs.map(payload).filter(p => p.practice);
  assert.deepEqual(practice.map(p => p.action).sort(), ['calendar', 'crm', 'email', 'sheets']);
  assert.ok(practice.every(p => route({...p, verdict: 'ok'}) === 'practice'));
});
await test('the phone number reaches only the crm route of an opted-in lead', async () => {
  const all = reqs.map(payload), withPhone = all.filter(p => 'phone' in p);
  assert.equal(withPhone.length, 2);
  assert.ok(withPhone.every(p => p.action === 'crm' && p.lead_reference === 'DA-001' && p.phone === '+910000012345'));
  assert.ok(all.some(p => p.action === 'crm' && p.lead_reference === 'DA-002' && !('phone' in p)));  // no opt-in
});
await test('a replay of an accepted request, byte for byte, is acknowledged and writes nothing', async () => {
  const r = reqs[3], {verdict, path, reply} = await receive(r, false);
  assert.equal(verdict.verdict, 'duplicate');
  assert.equal(path, 'duplicate');  // goes straight to Mark accepted, never to a destination
  assert.deepEqual(reply, {accepted: payload(r).action_id});
});
await test('an app retry (new time and signature, same action id) is a duplicate too', async () => {
  assert.equal((await receive(resign(reqs[0], now()), false)).verdict.verdict, 'duplicate');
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
  staticData = {};
  for (const [age, want] of [[301, 'reject'], [-301, 'reject'], [299, 'ok']]) {
    const v = (await receive(resign(reqs[2], now() - age), false)).verdict;
    assert.equal(v.verdict, want, `age ${age}`);
    if (want === 'reject') assert.equal(v.error, 'stale timestamp');
  }
});
await test('another workspace, a mismatched Idempotency-Key or a missing secret is rejected', async () => {
  env = {...env, VOICE_N8N_SPACE: 'some-other-workspace'};
  assert.equal((await receive(reqs[2])).verdict.status, 403);
  env = {...env, VOICE_N8N_SPACE: fixture.space};
  assert.equal((await receive({...reqs[2], headers: {...reqs[2].headers, 'Idempotency-Key': 'x'}})).verdict.status, 400);
  env = {VOICE_N8N_SPACE: fixture.space};
  assert.equal((await receive(reqs[2])).verdict.status, 500);
  env = {VOICE_N8N_SECRET: fixture.secret, VOICE_N8N_SPACE: fixture.space};
});
await test('a request whose destination write failed is not remembered, so the retry is delivered', async () => {
  staticData = {};
  assert.equal((await receive(reqs[4], false)).path, 'unsupported action');
  assert.equal((await receive(reqs[3], false)).path, 'sheets');       // write failed: Mark accepted never ran
  assert.equal((await receive(resign(reqs[3], now()))).path, 'sheets');  // retry goes to the destination again
  assert.equal((await receive(resign(reqs[3], now()), false)).path, 'duplicate');
});
await test('accepted ids older than seven days are pruned from static data', async () => {
  staticData = {accepted: {old: now() - 8 * 86400, recent: now() - 86400}};
  await receive(reqs[0], false);
  assert.deepEqual(Object.keys(staticData.accepted), ['recent']);
});
console.log(`${results.length} harness checks passed`);
