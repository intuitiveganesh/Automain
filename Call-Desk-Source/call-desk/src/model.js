// Pure functions for the demo. No network access or browser APIs.
function sample(scenario, id, time = "Just now") {
  return {
    id, scenario, time,
    done: [3, 4, 6].includes(scenario),
    owner: [0, 2, 0, 1, 1, 3, 1, 0][scenario],
    due: scenarios[scenario].due,
    outcome: ""
  };
}

function defaults() {
  return {
    rows: times.map((time, i) => sample(i, i + 1, time)),
    enabled: agents.map(a => a.enabled),
    greetings: agents.map(a => a.greeting),
    business: config.sampleBusiness,
    facts: "Reception opens at 9 am on weekdays. Use Gate 2, next to the book shop.",
    costs: [2499, 300, 6, 500, 250]
  };
}

function addSample(data, agent, consent) {
  if (!data.enabled[agent] || (agent === 2 && !consent)) return;
  const nextId = data.rows.reduce((max, row) => Math.max(row.id, max), 0) + 1;
  const row = sample(agents[agent].scenario, nextId);
  row.owner = 0;
  data.rows.unshift(row);
  return row;
}

function priority(row) {
  return !row.done && scenarios[row.scenario].priority;
}

function matching(rows, filter, query) {
  const search = query.trim().toLowerCase();
  return rows.filter(row => {
    if (filter === "open" && row.done) return false;
    if (filter === "done" && !row.done) return false;
    if (filter === "priority" && !priority(row)) return false;
    const s = scenarios[row.scenario];
    return [s.caller, s.topic, s.language, s.intent, agents[s.agent].name, team[row.owner]]
      .join(" ").toLowerCase().includes(search);
  });
}

function draft(row, business) {
  if (row.draft != null) return row.draft;
  const s = scenarios[row.scenario];
  const first = s.caller.split(" ")[0];
  if (s.language === "Marathi") {
    const body = row.done ? "आणखी काही मदत हवी असल्यास आम्हाला कळवा."
      : row.scenario === 0 ? "शनिवारच्या गणिताच्या वर्गाबद्दल तुमची विनंती नोंदवली आहे. आम्ही चारनंतर फोन करू."
      : "सुट्टीच्या दिवशी वर्ग सुरू आहेत का ते तपासून उद्या कळवू.";
    return `नमस्कार ${first}, ${business} शी संपर्क साधल्याबद्दल धन्यवाद. ${body}`;
  }
  if (s.language === "Hindi") {
    const body = row.scenario === 4 ? "कल की ट्रायल क्लास में आने की पुष्टि के लिए धन्यवाद।"
      : row.done ? "अगर कोई और सवाल हो तो हमें बताएं।"
      : "हम साइंस कोर्स की फीस किस्तों में भरने के विकल्प जाँचकर आपको बताएँगे।";
    return `नमस्ते ${first}, ${business} से बात करने के लिए धन्यवाद। ${body}`;
  }
  const body = row.scenario === 3 ? "Please use Gate 2, next to the book shop."
    : row.scenario === 6 ? "Reception opens at 9 am on weekdays."
    : row.done ? "Let us know if you need anything else."
    : row.scenario === 1 ? "We’ll check whether you can visit tomorrow at 10 am and confirm before you travel."
    : "We’ll check for a counselling slot after 5 pm on Friday and get back to you.";
  return `Hi ${first}, thanks for speaking with ${business}. ${body}`;
}

function estimate(values) {
  if (values.length !== 5 || values.some(x => !Number.isFinite(x) || x < 0 || x > 1e6)) return null;
  const [price, minutes, rate, fixed, other] = values;
  const cost = minutes * rate + fixed + other;
  const contribution = price - cost;
  return { cost, contribution, margin: price ? contribution / price * 100 : null };
}

function csvFilename(brand) {
  const slug = brand.trim().toLowerCase().replace(/[^\p{L}\p{M}\p{N}]+/gu, "-").replace(/^-|-$/g, "");
  return (slug || "call-desk") + "-calls.csv";
}

function csvCell(value) {
  const text = String(value);
  // Quote delimiters and neutralise spreadsheet formulas in editable fields.
  const safe = /^\s*[=+@-]/.test(text) ? "'" + text : text;
  return '"' + safe.replaceAll('"', '""') + '"';
}

function csvFor(rows) {
  const headings = ["Caller", "Topic", "Language", "Agent", "Intent", "Priority follow-up",
    "Summary", "Status", "Owner", "Due", "Next step or outcome"];
  const records = rows.map(row => {
    const s = scenarios[row.scenario];
    return [s.caller, s.topic, s.language, agents[s.agent].name, s.intent,
      priority(row) ? "Yes" : "No", s.summary, row.done ? "Resolved" : "Open",
      team[row.owner], row.done ? "" : row.due, row.outcome || s.action];
  });
  return "\uFEFF" + [headings, ...records].map(line => line.map(csvCell).join(",")).join("\r\n");
}
