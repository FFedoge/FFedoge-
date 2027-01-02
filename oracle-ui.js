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
      status.counts.completed + " completed • " +
      status.counts.source_records + " source records • " +
      status.counts.findings + " findings • " +
      status.counts.reports + " reports.");
    document.getElementById("oracleWorkerStatus").textContent =
      "Research worker: " + (status.worker === "not_configured"
        ? "NOT CONFIGURED — assignments are saved but not executed." : status.worker);
    document.getElementById("oracleSourceStatus").textContent =
      status.source_acquisition === "public_metadata_discovery"
        ? "Public metadata discovery: AVAILABLE (Crossref, OpenAlex, Grants.gov). Full-text retrieval and independent verification: NOT CONFIGURED."
        : "Live source acquisition: NOT CONFIGURED.";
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


function renderOracleReport(report, target) {
  const body = report.body || {};
  const card = document.createElement("article");
  card.className = "entry";
  card.append(oracleText("h4", report.title + " — v" + report.version));
  card.append(oracleText("p", body.executive_summary || "Preliminary report.", "status"));
  card.append(oracleText("h4", "Research objective"));
  card.append(oracleText("p", body.objective || ""));
  if (body.scope) {
    card.append(oracleText("h4", "Scope"));
    card.append(oracleText("p", body.scope));
  }
  card.append(oracleText("h4", "Method"));
  card.append(oracleText("p", body.method || ""));
  card.append(oracleText("h4", "Findings"));
  const groups = body.findings || {};
  Object.entries(groups).forEach(([kind, items]) => {
    if (!Array.isArray(items) || !items.length) return;
    card.append(oracleText("h5", kind.replaceAll("_", " ").toUpperCase()));
    items.forEach(item => card.append(oracleText("p",
      item.statement + " • " + item.confidence + " confidence • " +
      (item.source_ids || []).length + " linked source(s)" +
      (item.rationale ? " • " + item.rationale : ""))));
  });
  card.append(oracleText("h4", "Source register"));
  const sources = body.source_register || [];
  if (!sources.length) card.append(oracleText("p", "No source records.", "status"));
  sources.forEach(source => {
    const link = document.createElement("a");
    link.href = source.url; link.target = "_blank"; link.rel = "noopener noreferrer";
    link.textContent = source.title + " — " + source.url;
    card.append(link);
    card.append(oracleText("p", (source.publisher || "Publisher not supplied") +
      " • " + source.source_type + " • " + source.retrieval_status +
      (source.published_at ? " • Published: " + source.published_at : "") +
      (source.accessed_at ? " • Metadata accessed: " + source.accessed_at : ""), "status"));
  });
  card.append(oracleText("h4", "Conflicts and unknowns"));
  (body.conflicts_and_unknowns || []).forEach(item => card.append(oracleText("p", "• " + item)));
  card.append(oracleText("h4", "Quality assessment"));
  card.append(oracleText("p", JSON.stringify(body.quality_assessment || report.quality_checks || {}), "status"));
  target.append(card);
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
      box.append(oracleText("p", "Source ID: " + source.id, "status"));
      box.append(oracleText("p", "Publisher: " + (source.publisher || "not supplied") +
        " • Type: " + source.source_type + " • Status: " + source.retrieval_status, "status"));
      if (source.content_excerpt) box.append(oracleText("blockquote", source.content_excerpt));
    });
    box.append(oracleText("h3", "Findings (" + data.findings.length + ")"));
    if (!data.findings.length) box.append(oracleText("p", "No findings recorded yet.", "status"));
    data.findings.forEach(finding => box.append(
      oracleText("p", finding.classification + ": " + finding.statement + " • " +
        finding.confidence + " confidence • Sources: " + (finding.source_ids || []).join(", "))
    ));
    box.append(oracleText("h3", "Reports (" + data.reports.length + ")"));
    if (!data.reports.length) box.append(oracleText("p", "No report generated yet. Report synthesis is not connected.", "status"));
    data.reports.forEach(report => {
      renderOracleReport(report, box);
      const saveMemory = oracleText("button", "OWNER APPROVAL: SAVE REPORT TO MEMORY CENTER");
      saveMemory.className = "secondary";
      saveMemory.onclick = async () => {
        saveMemory.disabled = true;
        try {
          await memoryRequest("/memory/items", {
            method: "POST",
            body: JSON.stringify({
              title: "ORACLE — " + report.title + " — " + assignment.objective.slice(0, 90),
              content: JSON.stringify(report.body, null, 2),
              kind: "Research",
              project: "ORACLE",
              source: "Owner-approved ORACLE preliminary report",
              confidence: "preliminary-unverified"
            })
          });
          oracleStatus("Report saved to Memory Center with its preliminary/unverified status.");
          saveMemory.textContent = "SAVED TO MEMORY CENTER";
        } catch (error) {
          oracleStatus("Memory save failed: " + error.message);
          saveMemory.disabled = false;
        }
      };
      box.append(saveMemory);
    });
    const actions = document.createElement("div");
    actions.className = "card";
    actions.append(oracleText("h3", "BUILD THE EVIDENCE RECORD"));
    actions.append(oracleText("p", "Add sources you have actually inspected and research notes. ORACLE stores these as owner-supplied and unverified; it does not claim to have fetched or checked them.", "status"));
    actions.append(oracleText("p", "Provider discovery sends the assignment objective and scope to public Crossref, OpenAlex, and Grants.gov metadata services. Do not include confidential or sensitive details in the research question.", "warn status"));
    const discover = oracleText("button", "DISCOVER SCHOLARLY SOURCES");
    discover.onclick = async () => {
      discover.disabled = true;
      oracleStatus("Searching Crossref and OpenAlex metadata indexes…");
      try {
        const result = await memoryRequest("/oracle/assignments/" + encodeURIComponent(id) + "/discover", {method:"POST", body:"{}"});
        oracleStatus(result.notice + " New records: " + result.discovered +
          (result.warnings && result.warnings.length ? " Warnings: " + result.warnings.join(" ") : ""));
        await viewOracleAssignment(id); await loadOracle();
      } catch (error) { oracleStatus("Discovery failed: " + error.message); }
      finally { discover.disabled = false; }
    };
    actions.append(discover);
    const grants = oracleText("button", "SEARCH OFFICIAL GRANTS.GOV");
    grants.className = "secondary";
    grants.onclick = async () => {
      grants.disabled = true;
      oracleStatus("Searching official Grants.gov posted and forecasted opportunities…");
      try {
        const result = await memoryRequest("/oracle/assignments/" + encodeURIComponent(id) + "/grants/discover", {method:"POST", body:"{}"});
        oracleStatus(result.notice + " New records: " + result.discovered +
          " • Matching opportunities: " + result.hit_count +
          (result.warnings && result.warnings.length ? " Warnings: " + result.warnings.join(" ") : ""));
        await viewOracleAssignment(id); await loadOracle();
      } catch (error) { oracleStatus("Grants.gov search failed: " + error.message); }
      finally { grants.disabled = false; }
    };
    actions.append(grants);
    const sourceDetails = document.createElement("details");
    sourceDetails.append(oracleText("summary", "ADD A SOURCE RECORD"));
    const sourceForm = document.createElement("form");
    const sourceFields = [
      ["title", "Source title", "text"], ["publisher", "Publisher / organization", "text"],
      ["url", "Public HTTPS URL", "url"], ["excerpt", "Relevant excerpt or notes", "textarea"]
    ];
    const sourceInputs = {};
    sourceFields.forEach(([key, label, type]) => {
      sourceForm.append(oracleText("label", label));
      const field = document.createElement(type === "textarea" ? "textarea" : "input");
      if (type !== "textarea") field.type = type;
      field.required = key !== "publisher" && key !== "excerpt";
      if (key === "excerpt") field.maxLength = 15000;
      if (key === "url") field.placeholder = "https://…";
      sourceInputs[key] = field;
      sourceForm.append(field);
    });
    const sourceType = document.createElement("select");
    ["primary","official","academic","secondary","tertiary","news","other"].forEach(value => {
      const option = document.createElement("option"); option.value = value; option.textContent = value;
      sourceType.append(option);
    });
    sourceInputs.source_type = sourceType;
    sourceForm.append(oracleText("label", "Source type"));
    sourceForm.append(sourceType);
    const saveSource = oracleText("button", "SAVE UNVERIFIED SOURCE");
    saveSource.type = "submit";
    sourceForm.append(saveSource);
    sourceForm.onsubmit = async event => {
      event.preventDefault(); saveSource.disabled = true;
      try {
        const payload = Object.fromEntries(Object.entries(sourceInputs).map(([key, field]) => [key, field.value]));
        const result = await memoryRequest("/oracle/assignments/" + encodeURIComponent(id) + "/sources", {
          method: "POST", body: JSON.stringify(payload)
        });
        oracleStatus(result.notice || "Source saved.");
        await viewOracleAssignment(id); await loadOracle();
      } catch (error) { oracleStatus(error.message); }
      finally { saveSource.disabled = false; }
    };
    sourceDetails.append(sourceForm);
    actions.append(sourceDetails);

    const findingDetails = document.createElement("details");
    findingDetails.append(oracleText("summary", "RECORD A FINDING"));
    const findingForm = document.createElement("form");
    const findingStatement = document.createElement("textarea");
    findingStatement.required = true; findingStatement.maxLength = 5000;
    findingStatement.placeholder = "Record one specific claim, estimate, interpretation, assumption, or lead.";
    const findingClass = document.createElement("select");
    [["fact_claim","Fact claim (still unverified)"],["estimate","Estimate"],["interpretation","Interpretation"],["assumption","Assumption"],["unverified_lead","Unverified lead"]].forEach(([value,label]) => {
      const option = document.createElement("option"); option.value = value; option.textContent = label; findingClass.append(option);
    });
    const findingConfidence = document.createElement("select");
    ["low","medium","high"].forEach(value => { const option = document.createElement("option"); option.value = value; option.textContent = value + " confidence"; findingConfidence.append(option); });
    const findingRationale = document.createElement("textarea");
    findingRationale.maxLength = 3000; findingRationale.placeholder = "Why do you assess it this way? What remains uncertain?";
    const findingSources = document.createElement("input");
    findingSources.placeholder = "Source IDs, comma-separated (optional)";
    const saveFinding = oracleText("button", "SAVE FINDING");
    saveFinding.type = "submit";
    findingForm.append(oracleText("label","Finding statement"), findingStatement,
      oracleText("label","Classification"), findingClass,
      oracleText("label","Confidence"), findingConfidence,
      oracleText("label","Rationale / limitations"), findingRationale,
      oracleText("label","Linked source IDs"), findingSources, saveFinding);
    findingForm.onsubmit = async event => {
      event.preventDefault(); saveFinding.disabled = true;
      try {
        const source_ids = findingSources.value.split(",").map(value => value.trim()).filter(Boolean);
        const result = await memoryRequest("/oracle/assignments/" + encodeURIComponent(id) + "/findings", {
          method: "POST", body: JSON.stringify({
            statement: findingStatement.value, classification: findingClass.value,
            confidence: findingConfidence.value, rationale: findingRationale.value, source_ids
          })
        });
        oracleStatus(result.notice || "Finding saved.");
        await viewOracleAssignment(id);
      } catch (error) { oracleStatus(error.message); }
      finally { saveFinding.disabled = false; }
    };
    findingDetails.append(findingForm);
    actions.append(findingDetails);

    const generate = oracleText("button", "GENERATE PRELIMINARY REPORT");
    generate.onclick = async () => {
      generate.disabled = true;
      try {
        const result = await memoryRequest("/oracle/assignments/" + encodeURIComponent(id) + "/reports", {method:"POST", body:"{}"});
        oracleStatus(result.notice || "Preliminary report generated.");
        await viewOracleAssignment(id);
      } catch (error) { oracleStatus(error.message); }
      finally { generate.disabled = false; }
    };
    actions.append(generate);
    box.append(actions);
  } catch (error) {
    box.textContent = "Could not load assignment: " + error.message;
  }
}
