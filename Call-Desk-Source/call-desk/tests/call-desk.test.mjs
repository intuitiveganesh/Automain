import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { runInNewContext, Script } from "node:vm";

const read = file => readFileSync(new URL("../" + file, import.meta.url), "utf8");
const app = ["config", "fixtures", "icons", "model", "views"].map(name => read("src/" + name + ".js")).join("\n");
const run = expression => runInNewContext(app + "\n" + expression);
const { defaults, matching, scenarios, priority, draft, estimate, csvFor, csvCell,
  csvFilename, addSample, details, setup, config } = run(
  "({ defaults, matching, scenarios, priority, draft, estimate, csvFor, csvCell, csvFilename, addSample, details, setup, config })"
);

test("filters partition the seeded inbox and exclude resolved calls from priority", () => {
  const { rows } = defaults();
  assert.equal(rows.length, 7);
  assert.equal(matching(rows, "open", "").length, 4);
  assert.equal(matching(rows, "done", "").length, 3);
  assert.equal(matching(rows, "priority", "").length, 3);
  rows[0].done = true;
  assert.equal(rows.filter(priority).length, 2);
  assert.equal(matching(rows, "all", "hInDi").length, 2);
  assert.equal(matching(rows, "priority", "marathi").length, 0);
  assert.equal(matching(rows, "all", "riya")[0].id, 2);
});

test("callbacks require an enabled agent and simulated permission", () => {
  const data = defaults();
  assert.equal(addSample(data, 2, true), undefined);
  data.enabled[2] = true;
  assert.equal(addSample(data, 2, false), undefined);
  const row = addSample(data, 2, true);
  assert.equal(row.scenario, 7);
  assert.equal(row.owner, 0);
  assert.equal(row.id, 8);
  assert.equal(data.rows[0], row);
  assert.equal(new Set(data.rows.map(r => r.id)).size, data.rows.length);
});

test("each sample has a localised draft that respects user edits", () => {
  const data = defaults();
  data.enabled[2] = true;
  addSample(data, 2, true);
  const starts = { Marathi: "नमस्कार", Hindi: "नमस्ते", English: "Hi " };
  for (const row of data.rows) {
    const text = draft(row, "Sample tenant");
    assert.ok(text.startsWith(starts[scenarios[row.scenario].language]));
    assert.ok(text.includes("Sample tenant"));
    row.draft = "";
    assert.equal(draft(row, "Sample tenant"), "");
  }
});

test("editable fields render as literal text", () => {
  const data = defaults();
  data.business = '"><img src=x>';
  data.facts = "</textarea><img src=x>";
  data.rows[0].draft = "</textarea><img src=x>";
  assert.doesNotMatch(setup(data), /<img/);
  assert.doesNotMatch(details(data.rows[0], data.business), /<img/);
});

test("export respects the filtered list and escapes cells", () => {
  const records = matching(defaults().rows, "priority", "Hindi");
  const csv = csvFor(records);
  assert.ok(csv.startsWith("\uFEFF"));
  assert.equal(csv.split("\r\n").length, 2);
  assert.match(csv, /Zoya Shaikh/);
  assert.doesNotMatch(csv, /Nikhil Patil/);
  assert.equal(csvCell('A, "B"'), '"A, ""B"""');
  assert.equal(csvCell("=2+2"), '"\'=2+2"');
  assert.equal(csvFilename("[Sample Brand]"), "sample-brand-calls.csv");
  assert.equal(csvFilename("..."), "call-desk-calls.csv");
});

test("the brand setting drives both headers, title and CSV", () => {
  const dom = { logo: {}, head: {}, nav: {} };
  const source = app.replace(JSON.stringify(config.brand), JSON.stringify("Test Studio"));
  const result = runInNewContext(source + '\nshell(defaults(),"inbox");csvFilename(config.brand)', {
    $: id => dom[id], document: dom
  });
  assert.match(dom.logo.innerHTML, /Test Studio/);
  assert.match(dom.head.innerHTML, /Test Studio/);
  assert.match(dom.title, /Test Studio/);
  assert.equal(result, "test-studio-calls.csv");
});

test("cost calculator covers losses, zero revenue and invalid inputs", () => {
  const sample = estimate(defaults().costs);
  assert.equal(sample.cost, 2550);
  assert.equal(sample.contribution, -51);
  assert.equal(estimate([0, 1, 1, 0, 0]).margin, null);
  assert.equal(estimate([100, 3, 10, 10, 10]).margin, 50);
  assert.equal(estimate([100, -1, 10, 10, 10]), null);
  assert.equal(estimate([100, NaN, 10, 10, 10]), null);
});

test("both self-contained mockups embed current source, brand and every view", () => {
  for (const device of ["Desktop", "Mobile"]) {
    const html = read("mockups/Call-Desk-" + device + ".html");
    const payload = JSON.parse(html.match(/^const appSource = (.*);$/m)[1]);
    assert.doesNotMatch(payload, /<script src=|<link rel="stylesheet"/);
    for (const file of ["config", "fixtures", "model", "icons", "views", "app"]) {
      const source = read("src/" + file + ".js");
      assert.ok(payload.includes(source.replace(/<\/script/gi, "<\\/script")));
      new Script(source);
    }
    assert.ok(payload.includes(read("src/styles.css")));
    assert.ok(payload.includes(JSON.stringify(config.brand)));
    for (const key of ["inbox", "detail", "draft", "priority", "task", "test", "agents", "costs", "setup"]) {
      assert.ok(html.includes('option value="' + key + '"'));
    }
    new Script(html.split("<script>")[1].split("</script>")[0]);
  }
});
