/* ORACLE owner console. This manages persisted assignments only; no fake worker activity. */
let oracleAssignments = [];

function oracleStatus(message, target = "oracleSystemStatus") {
  const node = document.getElementById(target);
  if (node) node.textContent = message;
}

function oracleText(tag, value, className) {
  const node = document.createElement(tag);
  node.textContent = value == null ? "" : String(value);
  if (className) node.className = className;
  return node;
}

async function loadOracle() {
  const list = document.getElementById("oracleAssignmentList");
  if (!memoryToken()) {
    oracleStatus("Sign in through Memory Center first. ORACLE uses the same authenticated owner session.");
    document.getElementById("oracleWorkerStatus").textContent = "Research worker: not configured.";
    document.getElementById("oracleSourceStatus").textContent = "Source acquisition: not configured.";
    if (list) list.replaceChildren(oracleText("p", "Sign in through Memory Center, then return here.", "status"));
    return;
  }
  oracleStatus("Checking ORACLE database connection…");
  try {
    const results = await Promise.all([
      memoryRequest("/oracle/status"),
      memoryRequest("/oracle/assignments?limit=50")
    ]);
    const status = results[0];
    oracleStatus("Authenticated storage: " + status.persistence + ". Assignments: " +
      status.counts.total + " total; " + status.counts.active + " queued/active; " +
      status.counts.completed + " completed.");
    document.getElementById("oracleWorkerStatus").textContent =
      "Research worker: " + (status.worker === "not_configured"
        ? "NOT CONFIGURED — assignments are saved but not executed." : status.worker);
    document.getElementById("oracleSourceStatus").textContent =
      "Live source acquisition: " + (status.source_acquisition === "not_configured"
        ? "NOT CONFIGURED." : "Connected.");
    oracleAssignments = Array.isArray(results[1].assignments) ? results[1].assignments : [];
    renderOracleAssignments();
  } catch (error) {
    oracleStatus("ORACLE unavailable: " + error.message);
    document.getElementById("oracleWorkerStatus").textContent = "Research worker status could not be checked.";
    document.getElementById("oracleSourceStatus").textContent = "Source acquisition status could not be checked.";
    if (list) list.replaceChildren(oracleText("p", error.message, "bad"));
  }
}

function renderOracleAssignments() {
  const list = document.getElementById("oracleAssignmentList");
  if (!list) return;
  list.replaceChildren();
  if (!oracleAssignments.length) {
    list.append(oracleText("p", "No research assignments saved yet.", "status"));
    return;
  }
  oracleAssignments.forEach(item => {
    const card = document.createElement("div");
    card.className = "entry";
    card.append(oracleText("strong", item.objective || "Untitled research"));
    card.append(oracleText("p", "Status: " + item.status + " • Stage: " +
      item.current_stage + " • Depth: " + item.depth, "status"));
    const view = oracleText("button", "VIEW DETAILS");
    view.className = "secondary";
    view.onclick = () => viewOracleAssignment(item.id);
    card.append(view);
    if (["queued", "paused", "failed"].includes(item.status)) {
      const next = item.status === "paused" || item.status === "failed" ? "queued" : "paused";
      const action = oracleText("button", next === "queued" ? "REQUEUE" : "PAUSE");
      action.className = "secondary";
      action.onclick = () => transitionOracleAssignment(item.id, next);
      card.append(action);
    }
    if (!["completed", "cancelled"].includes(item.status)) {
      const cancel = oracleText("button", "CANCEL");
      cancel.className = "danger";
      cancel.onclick = () => transitionOracleAssignment(item.id, "cancelled");
      card.append(cancel);
    }
    list.append(card);
  });
}

async function createOracleAssignment() {
  const objective = document.getElementById("oracleObjective").value.trim();
  const scope = document.getElementById("oracleScope").value.trim();
  const depth = document.getElementById("oracleDepth").value;
  const button = document.getElementById("oracleCreateButton");
  button.disabled = true;
  oracleStatus("Saving assignment…", "oracleCreateStatus");
  try {
    if (!memoryToken()) throw new Error("Sign in through Memory Center before saving a private assignment.");
    const key = window.crypto && crypto.randomUUID
      ? crypto.randomUUID()
      : "oracle-" + Date.now() + "-" + Math.random().toString(36).slice(2);
    const result = await memoryRequest("/oracle/assignments", {
      method: "POST",
      body: JSON.stringify({ objective, scope, depth, idempotency_key: key })
    });
    document.getElementById("oracleObjective").value = "";
    document.getElementById("oracleScope").value = "";
    oracleStatus(result.notice || "Assignment saved.", "oracleCreateStatus");
    await loadOracle();
    if (result.assignment) await viewOracleAssignment(result.assignment.id);
  } catch (error) {
    oracleStatus(error.message, "oracleCreateStatus");
  } finally {
    button.disabled = false;
  }
}

async function transitionOracleAssignment(id, status) {
  try {
    const result = await memoryRequest("/oracle/assignments/" + encodeURIComponent(id) + "/transition", {
      method: "POST", body: JSON.stringify({ status })
    });
    oracleStatus("Assignment status changed to " + result.assignment.status + ".");
    await loadOracle();
    await viewOracleAssignment(id);
  } catch (error) {
    oracleStatus(error.message);
  }
}

async function viewOracleAssignment(id) {
  const box = document.getElementById("oracleAssignmentDetail");
  if (!box) return;
  box.textContent = "Loading assignment…";
  try {
    const data = await memoryRequest("/oracle/assignments/" + encodeURIComponent(id));
    const assignment = data.assignment;
    box.replaceChildren();
    box.append(oracleText("h3", assignment.objective));
    box.append(oracleText("p", "Status: " + assignment.status + " • Stage: " +
      assignment.current_stage + " • Depth: " + assignment.depth, "status"));
    if (assignment.scope) box.append(oracleText("p", "Scope: " + assignment.scope));
    box.append(oracleText("p", "Created: " + new Date(assignment.created_at).toLocaleString(), "muted"));
    box.append(oracleText("h3", "Sources (" + data.sources.length + ")"));
    if (!data.sources.length) box.append(oracleText("p", "No sources collected. Source acquisition is not connected yet.", "status"));
    data.sources.forEach(source => {
      const link = document.createElement("a");
      link.href = source.url;
      link.target = "_blank";
      link.rel = "noopener noreferrer";
      link.textContent = source.title + " — " + source.url;
      box.append(link);
    });
    box.append(oracleText("h3", "Findings (" + data.findings.length + ")"));
    if (!data.findings.length) box.append(oracleText("p", "No findings recorded yet.", "status"));
    data.findings.forEach(finding => box.append(
      oracleText("p", finding.classification + ": " + finding.statement)
    ));
    box.append(oracleText("h3", "Reports (" + data.reports.length + ")"));
    if (!data.reports.length) box.append(oracleText("p", "No report generated yet. Report synthesis is not connected.", "status"));
    data.reports.forEach(report => box.append(oracleText("p", report.title + " — version " + report.version)));
  } catch (error) {
    box.textContent = "Could not load assignment: " + error.message;
  }
}
