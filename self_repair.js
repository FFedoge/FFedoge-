(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  if (root) root.FFEDOGESelfRepair = api;
  if (root && root.document) {\n    let storage = null;\n    try { storage = root.localStorage; } catch (_) {}\n    api.mount(root.document, storage);\n  }
})(typeof window !== "undefined" ? window : null, function () {
  "use strict";

  const LOG_KEY = "ffedoge_self_repair_log";
  const DEFAULTS = Object.freeze({
    memories: [],
    business_tasks: [],
    opportunities: [],
    income_entries: [],
    creative_projects: [],
    ideas: [],
    home_leads: [],
    contractors: [],
    mined_records: []
  });
  const MAX_LOG_ENTRIES = 100;

  function safeParse(raw) {
    try { return { valid: true, value: JSON.parse(raw) }; }
    catch (_) { return { valid: false, value: null }; }
  }

  function isExpectedType(key, value) {
    const name = key.slice("ffedoge_".length);
    if (Object.prototype.hasOwnProperty.call(DEFAULTS, name)) return Array.isArray(value);
    return true;
  }

  function readLog(storage) {
    const raw = storage.getItem(LOG_KEY);
    if (raw === null) return [];
    const parsed = safeParse(raw);
    return parsed.valid && Array.isArray(parsed.value) ? parsed.value : [];
  }

  function runDiagnostics(options) {
    const storage = options.storage;
    const now = options.now || (() => new Date().toISOString());
    const checks = [];
    const repairable = [];
    const issues = [];

    let storageAvailable = false;
    const probe = "ffedoge_self_repair_probe";
    try {
      storage.setItem(probe, "ok");
      storageAvailable = storage.getItem(probe) === "ok";
      storage.removeItem(probe);
    } catch (_) {
      try { storage.removeItem(probe); } catch (_) {}
    }
    checks.push({
      id: "browser-storage",
      label: "Browser storage",
      status: storageAvailable ? "pass" : "fail",
      detail: storageAvailable ? "Local storage can be read and written." : "Local storage is blocked or full."
    });
    if (!storageAvailable) issues.push("Browser storage is unavailable; no repairs can be applied.");

    const keys = [];
    try {
      for (let i = 0; i < storage.length; i += 1) {
        const key = storage.key(i);
        if (key && key.startsWith("ffedoge_") && key !== LOG_KEY) keys.push(key);
      }
    } catch (_) {
      issues.push("FFEDOGE data keys could not be enumerated.");
    }

    let malformedCount = 0;
    for (const key of keys) {
      // Authentication and recovery metadata are intentionally excluded from repair.
      if (/^ffedoge_(auth_|recovery_|repair_quarantine_)/.test(key)) continue;
      const raw = storage.getItem(key);
      const parsed = safeParse(raw);
      if (!parsed.valid) {
        malformedCount += 1;
        const name = key.slice("ffedoge_".length);
        if (Object.prototype.hasOwnProperty.call(DEFAULTS, name)) {
          repairable.push({ key, raw, replacement: DEFAULTS[name], reason: "Invalid JSON in a supported collection." });
        } else {
          issues.push("Unrecognized damaged record requires owner review: " + key);
        }
      } else if (!isExpectedType(key, parsed.value)) {
        malformedCount += 1;
        const name = key.slice("ffedoge_".length);
        repairable.push({ key, raw, replacement: DEFAULTS[name], reason: "Collection has an unexpected data type." });
      }
    }
    checks.push({
      id: "local-data-integrity",
      label: "FFEDOGE local data",
      status: malformedCount === 0 ? "pass" : (repairable.length === malformedCount ? "warning" : "fail"),
      detail: malformedCount === 0 ? keys.length + " FFEDOGE data records parsed successfully." :
        malformedCount + " damaged record(s) found; " + repairable.length + " have a supported recovery path."
    });

    const secure = !!(options.isSecureContext);
    checks.push({
      id: "secure-context",
      label: "Secure browser context",
      status: secure ? "pass" : "warning",
      detail: secure ? "HTTPS or a trusted local context is active." : "Use the official HTTPS dashboard for browser cryptography and secure sign-in."
    });

    const cryptoReady = !!(options.crypto && options.crypto.subtle && options.crypto.getRandomValues);
    checks.push({
      id: "web-crypto",
      label: "Browser cryptography",
      status: cryptoReady ? "pass" : "warning",
      detail: cryptoReady ? "Web Crypto API is available." : "Web Crypto API is unavailable; encrypted backup operations may fail."
    });

    return {
      created_at: now(),
      checks,
      repairable,
      issues,
      summary: {
        checked_records: keys.length,
        repairable_records: repairable.length,
        issue_count: issues.length,
        status: checks.some(x => x.status === "fail") ? "attention" :
          (checks.some(x => x.status === "warning") ? "review" : "healthy")
      }
    };
  }

  function repairVerifiedSafeIssues(report, options) {
    if (!report || !Array.isArray(report.repairable)) throw new Error("Run diagnostics before requesting a repair.");
    const storage = options.storage;
    const confirmRepair = options.confirm || (() => false);
    if (!report.repairable.length) return { repaired: 0, skipped: 0, message: "No supported repairs are pending." };
    if (!confirmRepair(report.repairable.length)) return { repaired: 0, skipped: report.repairable.length, message: "Repair cancelled. No data was changed." };

    let repaired = 0;
    const failures = [];
    for (const item of report.repairable) {
      const current = storage.getItem(item.key);
      if (current !== item.raw) {
        failures.push(item.key + " changed after diagnostics; left untouched.");
        continue;
      }
      const quarantineKey = "ffedoge_repair_quarantine_" + Date.now() + "_" + repaired;
      try {
        // Preserve the exact original bytes before applying the deterministic default.
        storage.setItem(quarantineKey, JSON.stringify({
          source_key: item.key,
          captured_at: new Date().toISOString(),
          original_raw: item.raw,
          reason: item.reason
        }));
        storage.setItem(item.key, JSON.stringify(item.replacement));
        repaired += 1;
      } catch (error) {
        try { storage.removeItem(quarantineKey); } catch (_) {}
        failures.push(item.key + " could not be repaired: " + error.message);
      }
    }

    const log = readLog(storage);
    log.unshift({
      at: new Date().toISOString(),
      action: "safe-local-data-repair",
      repaired,
      failed: failures.length,
      details: failures
    });
    try { storage.setItem(LOG_KEY, JSON.stringify(log.slice(0, MAX_LOG_ENTRIES))); }
    catch (_) { failures.push("Repair history could not be saved."); }

    return {
      repaired,
      skipped: report.repairable.length - repaired,
      failures,
      message: repaired + " record(s) repaired; originals preserved in local quarantine."
    };
  }

  function mount(document, storage) {
    if (!document || !storage) return;
    const runButton = document.getElementById("runSelfDiagnostics");
    const repairButton = document.getElementById("repairSafeIssues");
    const status = document.getElementById("selfRepairStatus");
    const summary = document.getElementById("selfRepairSummary");
    const history = document.getElementById("selfRepairHistory");
    if (!runButton || !repairButton || !status || !summary || !history) return;

    let latestReport = null;
    const renderHistory = () => {
      const entries = readLog(storage);
      history.textContent = entries.length ? entries.slice(0, 10).map(x =>
        x.at + " — " + x.action + ": " + x.repaired + " repaired, " + x.failed + " failed"
      ).join("\n") : "No repair history recorded.";
    };
    const renderReport = report => {
      summary.textContent = report.checks.map(x =>
        "[" + x.status.toUpperCase() + "] " + x.label + " — " + x.detail
      ).join("\n") + (report.issues.length ? "\n\nOwner review required:\n" + report.issues.join("\n") : "");
      repairButton.disabled = report.repairable.length === 0;
    };

    runButton.addEventListener("click", () => {
      latestReport = runDiagnostics({
        storage,
        isSecureContext: !!document.defaultView.isSecureContext,
        crypto: document.defaultView.crypto
      });
      renderReport(latestReport);
      status.textContent = "Diagnostics complete: " + latestReport.summary.status.toUpperCase() +
        ". " + latestReport.summary.repairable_records + " supported repair(s) available.";
      renderHistory();
    });

    repairButton.addEventListener("click", () => {
      if (!latestReport) {
        status.textContent = "Run diagnostics first.";
        return;
      }
      const result = repairVerifiedSafeIssues(latestReport, {
        storage,
        confirm: count => document.defaultView.confirm(
          "FFEDOGE will preserve " + count + " damaged original record(s) in local quarantine, then initialize only supported collections. Continue?"
        )
      });
      status.textContent = result.message + (result.failures && result.failures.length ? " " + result.failures.join(" ") : "");
      latestReport = runDiagnostics({
        storage,
        isSecureContext: !!document.defaultView.isSecureContext,
        crypto: document.defaultView.crypto
      });
      renderReport(latestReport);
      renderHistory();
    });

    renderHistory();
  }

  return { runDiagnostics, repairVerifiedSafeIssues, mount, DEFAULTS };
});
