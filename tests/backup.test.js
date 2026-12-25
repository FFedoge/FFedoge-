"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");
const { webcrypto } = require("node:crypto");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const start = html.indexOf("function backupProtectedKey");
const end = html.indexOf("function addItem", start);
assert.notEqual(start, -1, "backup implementation must be present");
assert.notEqual(end, -1, "backup implementation must end before addItem");
const backupSource = html.slice(start, end);

function createHarness(initialData) {
  const values = new Map(Object.entries(initialData));
  const elements = new Map();
  for (const id of ["backupPassword", "backupPasswordConfirm", "restoreFile", "restorePassword", "backupStatus"]) {
    elements.set(id, { value: "", files: [], textContent: "" });
  }
  const downloads = [];
  const blobs = new Map();
  let reloadCount = 0;
  const getElement = id => {
    if (!elements.has(id)) elements.set(id, { value: "", files: [], textContent: "" });
    return elements.get(id);
  };
  const localStorage = {
    get length() { return values.size; },
    key(index) { return [...values.keys()][index] ?? null; },
    getItem(key) { return values.has(key) ? values.get(key) : null; },
    setItem(key, value) { values.set(key, String(value)); },
    removeItem(key) { values.delete(key); }
  };
  const document = {
    body: { appendChild() {} },
    createElement() {
      return {
        click() { downloads.push({ blob: blobs.get(this.href), filename: this.download }); },
        remove() {}
      };
    },
    getElementById: getElement
  };
  class FileReader {
    readAsText(file) {
      Promise.resolve().then(() => {
        this.result = file.contents;
        this.onload();
      });
    }
  }
  const context = {
    PREFIX: "ffedoge_",
    BACKUP_FORMAT: "FFEDOGE-ENCRYPTED-BACKUP",
    BACKUP_ITERATIONS: 600000,
    BACKUP_PROTECTED_KEYS: new Set([
      "ffedoge_auth_salt", "ffedoge_auth_hash", "ffedoge_auth_failures",
      "ffedoge_auth_locked_until", "ffedoge_recovery_history",
      "ffedoge_recovery_last_known_good", "ffedoge_recovery_status"
    ]),
    TextEncoder,
    TextDecoder,
    Uint8Array,
    Blob,
    crypto: webcrypto,
    $: getElement,
    btoa: value => Buffer.from(value, "binary").toString("base64"),
    atob: value => Buffer.from(value, "base64").toString("binary"),
    localStorage,
    document,
    setText(id, value) { getElement(id).textContent = value; },
    FileReader,
    URL: {
      createObjectURL(blob) {
        const url = "blob:test-" + blobs.size;
        blobs.set(url, blob);
        return url;
      },
      revokeObjectURL() {}
    },
    setTimeout() {},
    confirm() { return true; },
    alert() {},
    location: { reload() { reloadCount++; } }
  };
  vm.createContext(context);
  vm.runInContext(
    backupSource + "\nglobalThis.backupTest={exportBackup,restoreBackup,decryptBackup};",
    context
  );
  return {
    api: context.backupTest,
    downloads,
    elements,
    localStorage,
    values,
    get reloadCount() { return reloadCount; }
  };
}

const startingData = {
  "ffedoge_notes": JSON.stringify([{ text: "private backup fixture" }]),
  "ffedoge_preferences": JSON.stringify({ theme: "dark" }),
  "ffedoge_auth_salt": "0123456789abcdef0123456789abcdef",
  "ffedoge_auth_hash": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
  "ffedoge_auth_failures": "2",
  "ffedoge_auth_locked_until": "1798156800000",
  "ffedoge_recovery_history": JSON.stringify([{ id: "keep-recovery" }]),
  "ffedoge_recovery_last_known_good": "keep-last-good",
  "ffedoge_recovery_status": "keep-status",
  "ffedoge_recovery_future_key": "keep-future-recovery-key",
  "unrelated_key": "untouched"
};

async function createEncryptedDownload(harness) {
  harness.elements.get("backupPassword").value = "correct horse battery";
  harness.elements.get("backupPasswordConfirm").value = "correct horse battery";
  await harness.api.exportBackup();
  assert.equal(harness.downloads.length, 1, harness.elements.get("backupStatus").textContent);
  assert.match(harness.downloads[0].filename, /^FFEDOGE-CORE-Backup-.*\.json$/);
  return JSON.parse(await harness.downloads[0].blob.text());
}

test("backup download contains ciphertext, not the original JSON records", async () => {
  const harness = createHarness(startingData);
  const envelope = await createEncryptedDownload(harness);

  assert.equal(envelope.format, "FFEDOGE-ENCRYPTED-BACKUP");
  assert.equal(envelope.kdf, "PBKDF2-SHA-256");
  assert.equal(envelope.iterations, 600000);
  assert.equal(envelope.cipher, "AES-256-GCM");
  assert.equal("data" in envelope, false);
  assert.equal(JSON.stringify(envelope).includes("private backup fixture"), false);
  const decrypted = JSON.parse(JSON.stringify(await harness.api.decryptBackup(envelope, "correct horse battery")));
  assert.deepEqual(Object.keys(decrypted).sort(), ["ffedoge_notes", "ffedoge_preferences"]);
  assert.equal(harness.elements.get("backupStatus").textContent.startsWith("Encrypted backup"), true);
});

test("backup creation rejects short or mismatched passwords without downloading", async () => {
  const harness = createHarness(startingData);
  harness.elements.get("backupPassword").value = "short";
  harness.elements.get("backupPasswordConfirm").value = "short";
  await harness.api.exportBackup();
  assert.equal(harness.downloads.length, 0);
  assert.match(harness.elements.get("backupStatus").textContent, /at least 8 characters/);

  harness.elements.get("backupPassword").value = "long enough password";
  harness.elements.get("backupPasswordConfirm").value = "different password";
  await harness.api.exportBackup();
  assert.equal(harness.downloads.length, 0);
  assert.match(harness.elements.get("backupStatus").textContent, /do not match/);
});

test("version-3 restore decrypts backup and preserves authentication, recovery, and local-only records", async () => {
  const harness = createHarness(startingData);
  const envelope = await createEncryptedDownload(harness);
  const protectedBefore = Object.fromEntries(
    [...harness.values].filter(([key]) => key.startsWith("ffedoge_auth_") || key.startsWith("ffedoge_recovery_"))
  );
  harness.localStorage.setItem("ffedoge_notes", JSON.stringify([{ text: "newer local data" }]));
  harness.localStorage.setItem("ffedoge_new_record", JSON.stringify({ value: "remove on restore" }));
  harness.elements.get("restoreFile").files = [{ contents: JSON.stringify(envelope) }];
  harness.elements.get("restorePassword").value = "correct horse battery";

  await harness.api.restoreBackup();

  assert.equal(harness.localStorage.getItem("ffedoge_notes"), startingData.ffedoge_notes);
  assert.equal(harness.localStorage.getItem("ffedoge_preferences"), startingData.ffedoge_preferences);
  assert.equal(harness.localStorage.getItem("ffedoge_new_record"), JSON.stringify({ value: "remove on restore" }));
  assert.equal(harness.localStorage.getItem("ffedoge_recovery_future_key"), "keep-future-recovery-key");
  assert.equal(harness.localStorage.getItem("unrelated_key"), "untouched");
  for (const [key, value] of Object.entries(protectedBefore)) {
    assert.equal(harness.localStorage.getItem(key), value, key + " must remain unchanged");
  }
  assert.equal(harness.reloadCount, 1);
  assert.match(harness.elements.get("backupStatus").textContent, /^Restore complete/);
});

test("version-2 plaintext restore skips protected data and keeps local-only records", async () => {
  const harness = createHarness(startingData);
  harness.localStorage.setItem("ffedoge_local_only", JSON.stringify({ value: "keep local data" }));
  const backup = {
    app: "FFEDOGE",
    version: 2,
    exportedAt: "2024-01-01T00:00:00.000Z",
    data: {
      ffedoge_notes: JSON.stringify([{ text: "legacy backup fixture" }]),
      ffedoge_business_tasks: JSON.stringify([{ task: "legacy task" }]),
      ffedoge_auth_hash: "legacy-pin-hash",
      ffedoge_recovery_history: "legacy-recovery-history",
      ffedoge_recovery_future_key: "legacy-recovery-key"
    }
  };
  const protectedBefore = Object.fromEntries(
    [...harness.values].filter(([key]) => key.startsWith("ffedoge_auth_") || key.startsWith("ffedoge_recovery_"))
  );
  harness.elements.get("restoreFile").files = [{ contents: JSON.stringify(backup) }];

  await harness.api.restoreBackup();

  assert.equal(harness.localStorage.getItem("ffedoge_notes"), backup.data.ffedoge_notes);
  assert.equal(harness.localStorage.getItem("ffedoge_business_tasks"), backup.data.ffedoge_business_tasks);
  assert.equal(harness.localStorage.getItem("ffedoge_local_only"), JSON.stringify({ value: "keep local data" }));
  for (const [key, value] of Object.entries(protectedBefore)) {
    assert.equal(harness.localStorage.getItem(key), value, key + " must remain unchanged");
  }
  assert.equal(harness.localStorage.getItem("ffedoge_recovery_future_key"), "keep-future-recovery-key");
  assert.equal(harness.reloadCount, 1);
  assert.match(harness.elements.get("backupStatus").textContent, /^Restore complete/);
});

test("wrong password and corrupted ciphertext fail without changing stored data", async () => {
  const harness = createHarness(startingData);
  const envelope = await createEncryptedDownload(harness);
  const before = new Map(harness.values);
  harness.elements.get("restoreFile").files = [{ contents: JSON.stringify(envelope) }];
  harness.elements.get("restorePassword").value = "wrong password";

  await harness.api.restoreBackup();

  assert.deepEqual(harness.values, before);
  assert.equal(harness.reloadCount, 0);
  assert.match(harness.elements.get("backupStatus").textContent, /Incorrect password or backup file is corrupted/);

  const corrupted = { ...envelope, ciphertext: envelope.ciphertext.slice(0, -4) + "AAAA" };
  harness.elements.get("restoreFile").files = [{ contents: JSON.stringify(corrupted) }];
  harness.elements.get("restorePassword").value = "correct horse battery";

  await harness.api.restoreBackup();

  assert.deepEqual(harness.values, before);
  assert.equal(harness.reloadCount, 0);
  assert.match(harness.elements.get("backupStatus").textContent, /Restore failed/);
});

test("restore rolls back existing records when a storage write fails", async () => {
  const harness = createHarness(startingData);
  const envelope = await createEncryptedDownload(harness);
  const before = new Map(harness.values);
  let writeFailed = false;
  const setItem = harness.localStorage.setItem;
  harness.localStorage.setItem = (key, value) => {
    if (!writeFailed && key === "ffedoge_preferences") {
      writeFailed = true;
      throw new Error("simulated storage write failure");
    }
    setItem(key, value);
  };
  harness.elements.get("restoreFile").files = [{ contents: JSON.stringify(envelope) }];
  harness.elements.get("restorePassword").value = "correct horse battery";

  await harness.api.restoreBackup();

  assert.equal(writeFailed, true);
  assert.deepEqual(harness.values, before);
  assert.equal(harness.reloadCount, 0);
  assert.match(harness.elements.get("backupStatus").textContent, /Restore failed: simulated storage write failure/);
});
