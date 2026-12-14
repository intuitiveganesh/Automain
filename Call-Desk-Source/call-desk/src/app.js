const $ = id => document.getElementById(id);
const dataViews = { inbox, agents: agentPage, costs: costPage, setup };
let toastTimer;

function loadData() {
  if (document.body.dataset.preview) return defaults();
  try {
    const saved = JSON.parse(localStorage.getItem(config.storageKey));
    if (saved?.rows?.length && saved.greetings && saved.enabled && saved.costs) return saved;
  } catch { /* Local storage may be disabled for file URLs. */ }
  return defaults();
}

let data = loadData();
let state = { page: "inbox", filter: "all", query: "", detail: false, id: data.rows[0].id };
const selected = () => data.rows.find(row => row.id === state.id);
const visibleRows = () => matching(data.rows, state.filter, state.query);

function notice(text) {
  $("toast").textContent = text;
  $("toast").hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => $("toast").hidden = true, 2700);
}

function save(message) {
  if (document.body.dataset.preview) { if (message) notice(message); return; }
  try {
    localStorage.setItem(config.storageKey, JSON.stringify(data));
    if (message) notice(message);
  } catch {
    notice("Browser storage unavailable. Changes are temporary.");
  }
}

function render() {
  shell(data, state.page);
  $("app").innerHTML = dataViews[state.page](data, state);
  if (state.page === "inbox") refreshList();
  if (state.page === "costs") calculate(false);
}

function navigate(page, filter = "all") {
  Object.assign(state, { page, filter, query: "", detail: false });
  render();
  window.scrollTo(0, 0);
}

function refreshList() {
  const rows = visibleRows();
  const active = rows.find(row => row.id === state.id) || rows[0];
  if (active) state.id = active.id;
  $("exportBtn").disabled = !rows.length;
  $("exportBtn").textContent = `Export CSV (${rows.length})`;
  $("rows").innerHTML = rows.map(row => callRow(row, row === active)).join("") ||
    '<div class="empty">No matching calls.<br><button class="plain" data-action="navigate" data-value="inbox">Show all calls</button></div>';
  $("detail").innerHTML = active ? details(active, data.business) : "";
}

function choose(id) {
  state.id = id;
  state.detail = true;
  render();
  if (matchMedia("(max-width:870px)").matches) window.scrollTo(0, 0);
}

function dialog(title, fields, submit) {
  const modal = $("modal");
  modal.innerHTML = `<div class="row"><h2 id="dialog-title">${esc(title)}</h2>
    <button class="x" aria-label="Close" data-action="close">${icon("close")}</button>
    </div><form class="flow">${fields}</form>`;
  modal.querySelector("form").onsubmit = event => {
    event.preventDefault();
    if (submit(new FormData(event.target)) !== false) modal.close();
  };
  modal.showModal();
}

function assign() {
  const row = selected();
  dialog("Assign follow-up", `
    <label>Team member<select name="who">${team.slice(1).map((name, i) =>
      `<option value="${i + 1}" ${row.owner === i + 1 ? "selected" : ""}>${name}</option>`).join("")}
    </select></label>
    <label>Due time<input required pattern=".*\\S.*" maxlength="38" name="due"
      value="${esc(row.due === "Answered" ? "Today, 5 pm" : row.due)}"></label>
    <button class="primary">Save task</button>`, form => {
    row.owner = Number(form.get("who"));
    row.due = form.get("due").trim();
    state.query = "";
    save("Task assigned to " + team[row.owner]);
    render();
  });
}

function resolveCall() {
  const row = selected();
  dialog("Resolve follow-up", `
    <label>Outcome<select name="note">
      <option>Callback completed</option><option>Visit confirmed by staff</option>
      <option>Question answered</option><option>Customer declined</option>
      <option>Unable to reach caller</option>
    </select></label><button class="primary">Save outcome</button>`, form => {
    row.done = true;
    row.outcome = form.get("note");
    row.owner ||= 1;
    save("Outcome saved");
    navigate("inbox", state.filter);
  });
}

function reopen() {
  const row = selected();
  row.done = false;
  row.outcome = "";
  if (row.due === "Answered") row.due = "Today, 5 pm";
  save("Task reopened");
  navigate("inbox", "open");
}

function simulate(index) {
  dialog("Simulate a call", `
    <small>Choose a scripted example. No phone call is placed.</small>
    <label>Agent<select name="agent" id="agent">${agents.map((agent, i) =>
      `<option value="${i}" ${i === index ? "selected" : ""}>${agent.name}</option>`).join("")}
    </select></label><div id="scene" class="summary wrap"></div>
    <button id="run" class="primary">Add to inbox</button>`, form => {
    const row = addSample(data, Number(form.get("agent")), form.has("consent"));
    if (!row) return false;
    save("Sample call added");
    Object.assign(state, { page: "inbox", filter: "all", query: "" });
    choose(row.id);
  });
  function setScene() {
    const i = Number($("agent").value);
    $("run").disabled = !data.enabled[i];
    $("scene").innerHTML = !data.enabled[i] ? "Agent paused. Enable it under Agents to test." : `
      <b>AI greeting</b><p>${esc(data.greetings[i])}</p>
      <div class="test-caller"><b>Caller</b><p>${scenarios[agents[i].scenario].excerpt[0]}</p></div>
      ${i === 2 ? '<label class="permission"><input type="checkbox" name="consent" required> Simulate verified permission for this callback</label>' : ""}`;
  }
  $("agent").onchange = setScene;
  setScene();
}

function editAgent(i) {
  dialog(agents[i].name, `
    <label>Greeting<textarea required name="greeting" maxlength="240">${esc(data.greetings[i])}</textarea></label>
    <label>Demo status<select name="status"><option value="1">Enabled</option>
      <option value="0" ${data.enabled[i] ? "" : "selected"}>Paused</option>
    </select></label><button class="primary">Save agent</button>`, form => {
    data.greetings[i] = form.get("greeting").trim() || agents[i].greeting;
    data.enabled[i] = form.get("status") === "1";
    save("Agent saved");
    render();
  });
}

function calculate(persist = true) {
  const values = Array.from(document.querySelectorAll('input[name="cost"]'), el => el.valueAsNumber);
  const result = estimate(values);
  if (!result) {
    $("calc").textContent = "Enter amounts from 0 to 10,00,000.";
    return;
  }
  data.costs = values;
  if (persist) save();
  const money = n => n.toLocaleString("en-IN", {
    style: "currency", currency: "INR", maximumFractionDigits: 2, minimumFractionDigits: 0
  });
  const { contribution, margin, cost } = result;
  $("calc").innerHTML = `<div class="label">Monthly contribution</div>
    <span class="num ${contribution < 0 ? "cost-negative" : "cost-positive"}">${money(contribution)}</span>
    <div class="infoline">Delivery cost <b>${money(cost)}</b> · Margin
      <b>${margin == null ? "N/A" : margin.toFixed(1) + "%"}</b></div>`;
}

function resetDemo() {
  dialog("Reset demo", `<p>Restore the sample calls, drafts, agents, business and costs in this browser?</p>
    <button class="primary">Reset demo</button>`, () => {
    data = defaults();
    state.id = data.rows[0].id;
    save("Demo reset");
    navigate("inbox");
  });
}

async function copyDraft() {
  const field = $("draft");
  try {
    await navigator.clipboard.writeText(field.value);
    notice("Message copied");
  } catch {
    field.focus();
    field.select();
    notice("Message selected. Use Copy to finish.");
  }
}

function exportCalls() {
  const csv = new Blob([csvFor(visibleRows())], { type: "text/csv;charset=utf-8" });
  const link = document.createElement("a");
  link.href = URL.createObjectURL(csv);
  link.download = csvFilename(config.brand);
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

const actions = {
  navigate, assign, reopen, simulate: value => simulate(Number(value)),
  agent: value => editAgent(Number(value)), resolve: resolveCall,
  closeDraft: () => {
    $("draftPanel").open = false;
    $("draftPanel").querySelector("summary").focus();
  },
  copy: copyDraft, export: exportCalls, reset: resetDemo,
  close: () => $("modal").close(),
  filter: value => navigate("inbox", value),
  choose: value => choose(Number(value)),
  back: () => { state.detail = false; render(); window.scrollTo(0, 0); },
  restore: () => { data.costs = defaults().costs; save(); render(); }
};

document.addEventListener("click", event => {
  const button = event.target.closest("button[data-action]");
  if (button) actions[button.dataset.action](button.dataset.value);
});

$("app").addEventListener("input", ({ target }) => {
  if (target.id === "q") {
    state.query = target.value;
    state.detail = false;
    target.closest(".list").parentNode.classList.remove("show");
    $("app").firstElementChild.classList.remove("hide");
    refreshList();
  }
  if (target.name === "cost") calculate();
  if (target.id === "draft") {
    selected().draft = target.value;
    save();
  }
});

$("app").addEventListener("submit", event => {
  if (event.target.id !== "profile") return;
  event.preventDefault();
  const form = new FormData(event.target);
  data.business = form.get("business").trim() || config.sampleBusiness;
  data.facts = form.get("facts");
  save("Business profile saved");
  render();
});

render();

// The generated gallery sets the initial screen on its isolated document.
function previewScreen(screen) {
  if (["agents", "costs", "setup"].includes(screen)) return navigate(screen);
  if (screen === "priority") return navigate("inbox", "priority");
  if (screen === "test") return simulate(0);
  if (["detail", "draft", "task"].includes(screen)) choose(state.id);
  if (screen === "task") assign();
  if (screen === "draft") {
    $("draftPanel").open = true;
    if (!matchMedia("(max-width:870px)").matches) {
      requestAnimationFrame(() => $("draftPanel").scrollIntoView({ block: "end" }));
    }
  }
}
if (document.body.dataset.preview) previewScreen(document.body.dataset.preview);
