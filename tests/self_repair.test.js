const test = require("node:test");
const assert = require("node:assert/strict");
const { runDiagnostics, repairVerifiedSafeIssues } = require("../self_repair.js");

function makeStorage(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    get length() { return values.size; },
    key(index) { return [...values.keys()][index] ?? null; },
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(String(key), String(value)); },
    removeItem(key) { values.delete(key); },
    values
  };
}

test("healthy FFEDOGE collections pass integrity checks", () => {
  const storage = makeStorage({
    ffedoge_memories: "[]",
    ffedoge_business_tasks: '[{"task":"test","done":false}]'
  });
  const report = runDiagnostics({ storage, isSecureContext: true, crypto: { subtle: {}, getRandomValues() {} } });
  assert.equal(report.summary.status, "healthy");
  assert.equal(report.summary.repairable_records, 0);
});

test("malformed supported collection is repairable but not changed during diagnosis", () => {
  const storage = makeStorage({ ffedoge_business_tasks: "{broken" });
  const report = runDiagnostics({ storage, isSecureContext: true, crypto: { subtle: {}, getRandomValues() {} } });
  assert.equal(report.repairable.length, 1);
  assert.equal(storage.getItem("ffedoge_business_tasks"), "{broken");
});

test("repair requires explicit approval and preserves exact original", () => {
  const storage = makeStorage({ ffedoge_business_tasks: "{broken" });
  const report = runDiagnostics({ storage, isSecureContext: true, crypto: { subtle: {}, getRandomValues() {} } });
  const denied = repairVerifiedSafeIssues(report, { storage, confirm: () => false });
  assert.equal(denied.repaired, 0);
  assert.equal(storage.getItem("ffedoge_business_tasks"), "{broken");

  const approved = repairVerifiedSafeIssues(report, { storage, confirm: () => true });
  assert.equal(approved.repaired, 1);
  assert.equal(storage.getItem("ffedoge_business_tasks"), "[]");
  const quarantine = [...storage.values.entries()].find(([key]) => key.startsWith("ffedoge_repair_quarantine_"));
  assert.ok(quarantine);
  assert.equal(JSON.parse(quarantine[1]).original_raw, "{broken");
});

test("authentication and recovery records are never included in automatic repairs", () => {
  const storage = makeStorage({
    ffedoge_auth_hash: "{broken",
    ffedoge_recovery_history: "{broken",
    ffedoge_custom_unknown: "{broken"
  });
  const report = runDiagnostics({ storage, isSecureContext: true, crypto: { subtle: {}, getRandomValues() {} } });
  assert.equal(report.repairable.length, 0);
  assert.ok(report.issues.some(x => x.includes("ffedoge_custom_unknown")));
});

test("changed data is not overwritten after diagnostics", () => {
  const storage = makeStorage({ ffedoge_business_tasks: "{broken" });
  const report = runDiagnostics({ storage, isSecureContext: true, crypto: { subtle: {}, getRandomValues() {} } });
  storage.setItem("ffedoge_business_tasks", '[{"task":"new"}]');
  const result = repairVerifiedSafeIssues(report, { storage, confirm: () => true });
  assert.equal(result.repaired, 0);
  assert.equal(storage.getItem("ffedoge_business_tasks"), '[{"task":"new"}]');
});
