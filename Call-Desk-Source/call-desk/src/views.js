// Views render the fixture data and escaped editable fields. Events live in app.js.
const esc = text => String(text).replaceAll("&", "&amp;").replaceAll("<", "&lt;")
  .replaceAll(">", "&gt;").replaceAll('"', "&quot;").replaceAll("'", "&#39;");
const colors = ["", "blue", "orange", "gray"];
const pages = [
  ["inbox", "Inbox", "inbox"], ["agents", "Agents", "agents"],
  ["costs", "Costs", "usage"], ["setup", "Setup", "settings"]
];

function shell(data, page) {
  const open = data.rows.filter(row => !row.done).length;
  const brand = esc(config.brand);
  document.title = config.brand + " • " + config.product;
  $("logo").innerHTML = icon("logo") + `<span class="wrap">${brand}</span>`;
  $("head").innerHTML = `
    <div class="line workspace">
      <span class="mobile">${icon("logo")}</span><span class="desk">${icon("building")}</span>
      <span class="wrap"><span class="mobile brand">${brand}</span>${esc(data.business)}</span>
    </div>
    <div class="line"><span class="pill blue">Demo</span>
      <span class="av gray desk">${icon("person")}</span>
    </div>`;
  $("nav").innerHTML = pages.map(([key, name, symbol]) => `
    <button data-action="navigate" data-value="${key}" ${key === page ? 'class="on" aria-current="page"' : ""}>
      ${icon(symbol)}${name}${key === "inbox" ? `<span class="topcount">${open}</span>` : ""}
    </button>`).join("");
}

function inbox(data, state) {
  const total = data.rows.length;
  const done = data.rows.filter(row => row.done).length;
  const metrics = [
    ["all", "All calls", total, "blue", "phone"],
    ["open", "To do", total - done, "orange", "time"],
    ["done", "Resolved", done, "", "check"]
  ];
  const priorityOn = state.filter === "priority";
  return `
    <div class="${state.detail ? "hide" : ""}">
      <div class="row"><h1>Call inbox</h1>
        <button class="primary" data-action="simulate" data-value="0">${icon("plus")}Test call</button>
      </div>
      <div class="metrics">${metrics.map(([key, label, count, tone, symbol]) => `
        <button class="metric ${state.filter === key ? "active" : ""}" data-action="filter"
          data-value="${key}" aria-pressed="${state.filter === key}">
          <span><small>${label}</small><span class="num">${count}</span></span>
          <span class="av pill ${tone}">${icon(symbol)}</span>
        </button>`).join("")}
      </div>
    </div>
    <div class="grid ${state.detail ? "show" : ""}">
      <div class="card list">
        <div class="tools"><label>${icon("search")}<input type="search" aria-label="Search calls"
          placeholder="Search caller, topic or language" id="q" value="${esc(state.query)}"></label></div>
        <div class="extras">
          <button aria-pressed="${priorityOn}" data-action="filter" data-value="${priorityOn ? "all" : "priority"}">
            ${icon("star")}Priority (${data.rows.filter(priority).length})
          </button>
          <button id="exportBtn" data-action="export">Export CSV</button>
        </div>
        <div id="rows"></div>
      </div>
      <div class="detail" id="detail"></div>
    </div>`;
}

function avatar(row) {
  const initials = scenarios[row.scenario].caller.split(" ").map(s => s[0]).join("");
  return `<span class="av pill ${colors[row.scenario % 4]}" aria-hidden="true">${initials}</span>`;
}

function badge(row) {
  const tone = row.done ? "" : row.owner ? "blue" : "orange";
  const text = row.done ? "Resolved" : row.owner ? "Assigned · " + team[row.owner] : "Needs follow-up";
  return `<span class="pill ${tone}">${text}</span>`;
}

function callRow(row, selected) {
  const s = scenarios[row.scenario];
  return `<button class="call ${selected ? "chosen" : ""}" data-action="choose" data-value="${row.id}">
    ${avatar(row)}
    <span class="stretch">
      <span class="row"><b>${s.caller}</b><small>${row.time}</small></span>
      <span class="desc">${s.topic}</span>
      <span class="row">${badge(row)}<small>${s.language}</small></span>
    </span>
  </button>`;
}

function details(row, business) {
  const s = scenarios[row.scenario];
  const controls = row.done ? '<button data-action="reopen">Reopen task</button>' : `
    <button data-action="assign">${icon("person")}${row.owner ? "Edit task" : "Assign"}</button>
    <button class="primary" data-action="resolve">${icon("check")}Resolve</button>`;
  return `
    <button class="plain back" data-action="back">Back to inbox</button>
    <div class="card panel flow">
      <div class="row">
        <div class="line">${avatar(row)}<div><h2>${s.caller}</h2><small>${s.topic}</small></div></div>
        ${badge(row)}
      </div>
      <div class="strip">${icon("phone")}${s.agent === 2 ? "Requested callback" : "Incoming"}
        · ${s.duration} · ${s.language} · ${row.time}</div>
      <div class="summary">
        <h3>${icon("star")}Call summary</h3>
        <div class="tags"><span class="pill">${s.intent}</span>
          ${priority(row) ? '<span class="pill orange">Priority</span>' : ""}</div>
        <p>${s.summary}</p>
        <div class="strip">${icon("agents")}${agents[s.agent].name}</div>
      </div>
      <div class="flow step">
        <div class="label">${row.done ? "Outcome" : "Next step"}</div>
        <h3 class="wrap">${esc(row.outcome || s.action)}</h3>
        <div class="strip wrap">${icon("person")}${team[row.owner]}
          ${row.done ? "" : icon("time") + esc(row.due)}</div>
      </div>
      <div class="act">${controls}</div>
      <details class="t" id="excerpt"><summary>Transcript excerpt</summary>
        ${s.excerpt.map((line, i) => `<p><b>${i === 1 ? "AI" : "Caller"}</b> · ${line}</p>`).join("")}
      </details>
      <details class="t" id="draftPanel">
        <summary>WhatsApp draft · ${s.language}</summary>
        <p class="sub">Preview only. Nothing is sent.</p>
        <textarea aria-label="WhatsApp draft" id="draft" rows="5">${esc(draft(row, business))}</textarea>
        <div class="act"><button data-action="closeDraft">Close draft</button>
          <button class="primary" data-action="copy">Copy message</button></div>
      </details>
    </div>
    <p class="foot">Simulated calls · Changes stay in this browser.</p>`;
}

function agentPage(data) {
  return `<h1>AI agents</h1>
    <p class="sub">Three templates for ${esc(data.business)}. All activity is simulated.</p>
    <div class="agentgrid">${agents.map((agent, i) => `
      <div class="card panel">
        <div class="row"><span class="av pill ${colors[i]}">${icon(agent.icon)}</span>
          <span class="pill ${data.enabled[i] ? "" : "gray"}">${data.enabled[i] ? "Enabled in demo" : "Paused"}</span>
        </div>
        <h2>${agent.name}</h2><p>${agent.description}</p>
        <div class="summary wrap"><div class="label">Greeting</div>${esc(data.greetings[i])}</div>
        <div class="act"><button data-action="agent" data-value="${i}">Configure</button>
          <button class="primary" data-action="simulate" data-value="${i}">Test call</button></div>
      </div>`).join("")}</div>`;
}

function costPage(data) {
  const labels = ["Monthly price collected (₹)", "Billable minutes", "Combined cost per minute (₹)",
    "Monthly fixed delivery costs (₹)", "Other usage, including WhatsApp (₹)"];
  return `<h1>Plan calculator</h1>
    <p class="sub">Monthly estimates per business. Edit the assumptions to test a price.</p>
    <div class="panel card flow usage">
      <div class="summary" id="calc" aria-live="polite"></div>
      ${labels.map((t, i) => `<label>${t}<input type="number" min="0" max="1000000"
        step="any" inputmode="decimal" name="cost" value="${data.costs[i]}"></label>`).join("")}
      <small>Include telephony, speech, AI, number rental and support.
        Excludes taxes, acquisition and company overhead.</small>
      <button data-action="restore">Restore example</button>
    </div>`;
}

function setup(data) {
  return `<h1>Business setup</h1><p class="sub">Preview onboarding with fictional details only.</p>
    <form class="card panel usage flow" id="profile">
      <label>Business name<input name="business" required maxlength="32" value="${esc(data.business)}"></label>
      <label>Approved answers<textarea name="facts" rows="4" maxlength="600">${esc(data.facts)}</textarea></label>
      <small>The business name appears in new drafts. Test conversations are scripted and do not use saved answers.</small>
      <button class="primary">Save profile</button>
      <div class="t"><h3>Before going live</h3>
        <p class="sub">Verify the number, routing and team access. Test permissions and escalation.
          This demo has no phone, WhatsApp or CRM connection.</p>
        <button type="button" data-action="reset">Reset demo</button>
      </div>
    </form>`;
}
