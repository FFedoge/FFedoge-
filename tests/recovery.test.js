"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const { webcrypto } = require("node:crypto");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const start = html.indexOf("// FFEDOGE local recovery snapshots.");
const end = html.indexOf("// Local PIN shield.", start);
assert.notEqual(start, -1, "recovery implementation must be present");
assert.notEqual(end, -1, "recovery implementation must end before PIN setup");
const recoverySource = html.slice(start, end);

function createHarness(initialData = {}) {
  const values = new Map(Object.entries(initialData));
  const elements = new Map([
    ["recoverySnapshotSelect", { value: "" }],
    ["recoveryIntegrity", { textContent: "" }],
    ["recoveryStatus", { textContent: "" }]
  ]);
  let reloadCount = 0;
  let scheduledCount = 0;
  const localStorage = {
    get length() { return values.size; },
    key(index) { return [...values.keys()][index] ?? null; },
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); }
  };
  const context = {
    PREFIX: "ffedoge_",
    TextEncoder,
    TextDecoder,
    Uint8Array,
    crypto: webcrypto,
    window: { crypto: webcrypto },
    localStorage,
    $: id => elements.get(id) || null,
    setText(id, value) {
      const element = elements.get(id);
      if (element) element.textContent = value;
    },
    recordSecurityEvent(event, detail) {
      const key = "ffedoge_security_events";
      const events = JSON.parse(localStorage.getItem(key) || "[]");
      events.unshift({ event, detail, at: new Date().toISOString() });
      localStorage.setItem(key, JSON.stringify(events.slice(0, 100)));
    },
    confirm() { return true; },
    setTimeout() { scheduledCount++; },
    location: { reload() { reloadCount++; } }
  };
  vm.createContext(context);
  vm.runInContext(
    recoverySource + "\nglobalThis.recoveryTest={collectRecoveryData,validateRecoveryData,createRecoverySnapshot,loadRecoveryHistory,recoverySnapshotValid,runRecoveryIntegrityCheck,restoreSelectedRecoverySnapshot};",
    context
  );
  return {
    api: context.recoveryTest,
    elements,
    localStorage,
    values,
    get reloadCount() { return reloadCount; },
    get scheduledCount() { return scheduledCount; }
  };
}

const authData = {
  ffedoge_auth_salt: "0123456789abcdef0123456789abcdef",
  ffedoge_auth_hash: "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  ffedoge_auth_failures: "3",
  ffedoge_auth_locked_until: "1798156800000"
};

function canonical(data) {
  return JSON.stringify(Object.fromEntries(Object.entries(data).sort(([a], [b]) => a.localeCompare(b))));
}

test("recovery snapshots retain raw authentication values without parsing them as JSON", async () => {
  const harness = createHarness({
    ...authData,
    ffedoge_notes: JSON.stringify({ text: "recovery fixture" }),
    unrelated_key: "ignored"
  });

  const snapshot = await harness.api.createRecoverySnapshot("manual");
  assert.ok(snapshot);
  assert.deepEqual(JSON.parse(JSON.stringify(snapshot.data)), {
    ...authData,
    ffedoge_notes: JSON.stringify({ text: "recovery fixture" }),
    ffedoge_security_events: harness.localStorage.getItem("ffedoge_security_events")
  });
  assert.equal((await harness.api.recoverySnapshotValid(snapshot)), true);
});

test("recovery validation enforces raw authentication formats and JSON application data", () => {
  const harness = createHarness();
  assert.equal(harness.api.validateRecoveryData({
    ...authData,
    ffedoge_notes: JSON.stringify({ text: "valid" })
  }).valid, true);

  for (const [key, value] of Object.entries({
    ffedoge_auth_salt: "not-a-salt",
    ffedoge_auth_hash: "abcd",
    ffedoge_auth_failures: "5",
    ffedoge_auth_locked_until: "1.5",
    ffedoge_notes: "{broken"
  })) {
    const invalid = harness.api.validateRecoveryData({ ...authData, [key]: value });
    assert.equal(invalid.valid, false, key + " should be rejected");
    assert.ok(invalid.errors.some(error => error.startsWith(key + ":")), key + " should identify its invalid key");
  }
  assert.equal(harness.api.validateRecoveryData([]).valid, false);
});

test("restoring an older snapshot replaces data and makes the restored state last known good", async () => {
  const harness = createHarness({
    ...authData,
    ffedoge_notes: JSON.stringify({ revision: "old" })
  });
  const older = await harness.api.createRecoverySnapshot("manual");
  harness.localStorage.setItem("ffedoge_notes", JSON.stringify({ revision: "new" }));
  harness.localStorage.setItem("ffedoge_new_record", JSON.stringify({ newer: true }));
  harness.elements.get("recoverySnapshotSelect").value = older.id;

  await harness.api.restoreSelectedRecoverySnapshot();

  assert.equal(harness.localStorage.getItem("ffedoge_notes"), JSON.stringify({ revision: "old" }));
  assert.equal(harness.localStorage.getItem("ffedoge_new_record"), null);
  for (const [key, value] of Object.entries(authData)) assert.equal(harness.localStorage.getItem(key), value);
  const lastGood = JSON.parse(harness.localStorage.getItem("ffedoge_recovery_last_known_good"));
  assert.equal(lastGood.source, "post-restore");
  assert.equal(await harness.api.recoverySnapshotValid(lastGood), true);
  assert.equal(canonical(lastGood.data), canonical(harness.api.collectRecoveryData()));
  assert.match(harness.elements.get("recoveryIntegrity").textContent, /matches current data/);
  assert.equal(harness.reloadCount, 0);
  assert.equal(harness.scheduledCount, 1);
});

test("failed restoration rolls back current data to the pre-restore snapshot", async () => {
  const harness = createHarness({
    ...authData,
    ffedoge_notes: JSON.stringify({ revision: "old" })
  });
  const older = await harness.api.createRecoverySnapshot("manual");
  harness.localStorage.setItem("ffedoge_notes", JSON.stringify({ revision: "current" }));
  harness.localStorage.setItem("ffedoge_new_record", JSON.stringify({ current: true }));
  harness.elements.get("recoverySnapshotSelect").value = older.id;

  const originalSetItem = harness.localStorage.setItem;
  let failed = false;
  harness.localStorage.setItem = (key, value) => {
    if (!failed && key === "ffedoge_notes" && value === older.data.ffedoge_notes) {
      failed = true;
      throw new Error("simulated storage failure");
    }
    originalSetItem(key, value);
  };

  await harness.api.restoreSelectedRecoverySnapshot();

  assert.equal(failed, true);
  assert.match(harness.elements.get("recoveryStatus").textContent, /Restore failed: simulated storage failure/);
  assert.equal(harness.localStorage.getItem("ffedoge_notes"), JSON.stringify({ revision: "current" }));
  assert.deepEqual(
    JSON.parse(JSON.stringify(harness.api.collectRecoveryData())),
    JSON.parse(harness.localStorage.getItem("ffedoge_recovery_last_known_good")).data
  );
  assert.equal(harness.reloadCount, 0);
  const safetySnapshot = harness.api.loadRecoveryHistory().find(item => item.source === "pre-restore");
  assert.ok(safetySnapshot);
  assert.equal(await harness.api.recoverySnapshotValid(safetySnapshot), true);
});

test("integrity check reports a verified last-good snapshot after a normal snapshot", async () => {
  const harness = createHarness({ ffedoge_notes: JSON.stringify({ safe: true }) });
  await harness.api.createRecoverySnapshot("manual");
  assert.equal(await harness.api.runRecoveryIntegrityCheck(), true);
  assert.match(harness.elements.get("recoveryIntegrity").textContent, /matches current data/);
});
