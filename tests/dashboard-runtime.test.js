const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");

function firstInlineScript() {
  const html = fs.readFileSync("index.html", "utf8");
  const scripts = [...html.matchAll(/<script\b[^>]*>([\s\S]*?)<\/script>/gi)];
  const match = scripts.find(([, source]) => source.trim().length > 0);
  assert.ok(match, "dashboard must contain a non-empty inline bootstrap script");
  return match[1];
}

test("memory bootstrap initializes on the Render origin", () => {
  const sandbox = {
    location: { hostname: "ffedoge.onrender.com" },
    AbortSignal,
    fetch: () => Promise.reject(new Error("offline test")),
    setText: () => {},
    console,
  };
  const apiOrigin = vm.runInNewContext(firstInlineScript() + "\nMEMORY_API", sandbox);
  assert.equal(apiOrigin, "");
});


test("dashboard controls reference existing handlers and DOM elements", () => {
  const html = fs.readFileSync("index.html", "utf8");
  const ids = [...html.matchAll(/\\bid=["']([^"']+)["']/g)].map((match) => match[1]);
  assert.equal(new Set(ids).size, ids.length, "dashboard element IDs must be unique");

  const idSet = new Set(ids);
  const references = [...html.matchAll(/\\$\\(["']([^"']+)["']\\)|getElementById\\(["']([^"']+)["']\\)/g)]
    .map((match) => match[1] || match[2]);
  const missingIds = [...new Set(references.filter((id) => !idSet.has(id)))];
  assert.deepEqual(missingIds, [], "literal DOM lookups must resolve to dashboard elements");

  const handlers = [...html.matchAll(/\\bonclick\\s*=\\s*["']([^"']+)["']/gi)]
    .map((match) => match[1]);
  const called = new Set(handlers.flatMap((handler) =>
    [...handler.matchAll(/\\b([A-Za-z_$][\\w$]*)\\s*\\(/g)].map((match) => match[1])
  ));
  const builtins = new Set(["if", "confirm", "alert", "setTimeout", "clearTimeout",
    "prompt", "encodeURIComponent", "JSON"]);
  const defined = new Set([...html.matchAll(/(?:async\\s+)?function\\s+([A-Za-z_$][\\w$]*)\\s*\\(/g)]
    .map((match) => match[1]));
  const missingHandlers = [...called].filter((name) => !builtins.has(name) && !defined.has(name));
  assert.deepEqual(missingHandlers, [], "inline button actions must resolve to defined functions");
});

test("server memory API sends same-site credentials and the CSRF token", async () => {
  const calls = [];
  const sandbox = {
    location: { hostname: "ffedoge.onrender.com" },
    AbortSignal,
    fetch: async (url, options) => {
      calls.push({ url, options });
      return { ok: true, json: async () => ({ ok: true }) };
    },
    setText: () => {},
    console,
  };
  const context = vm.createContext(sandbox);
  vm.runInContext(firstInlineScript(), context);
  vm.runInContext('serverMemoryCsrf = "test-csrf-token"', context);
  await vm.runInContext('memoryApi("/memory/items", {method:"POST", body:"{}"})', context);
  const request = calls.at(-1);
  assert.equal(request.url, "/memory/items");
  assert.equal(request.options.credentials, "include");
  assert.equal(request.options.headers["X-FFEDOGE-CSRF"], "test-csrf-token");
  assert.equal(request.options.headers["Content-Type"], "application/json");
  assert.equal(request.options.method, "POST");
});

test("server memory controls are wired to their handlers", () => {
  const html = fs.readFileSync("index.html", "utf8");
  for (const id of [
    "serverMemoryPassword", "serverMemoryTitle", "serverMemorySearch",
    "serverMemoryResults",
  ]) assert.ok(html.includes('id="' + id + '"'), "missing server memory control: " + id);
  for (const handler of [
    'onclick="serverMemoryLogin()"',
    'onclick="serverMemoryLogout()"',
    'onclick="saveServerMemory()"',
    'onclick="searchServerMemories()"',
  ]) assert.ok(html.includes(handler), "missing wired server memory action: " + handler);
  assert.ok(html.includes('archive.onclick=async()=>'));
});

test("memory bootstrap targets the Render API from GitHub Pages", () => {
  const sandbox = {
    location: { hostname: "ffedoge.github.io" },
    AbortSignal,
    fetch: () => Promise.reject(new Error("offline test")),
    setText: () => {},
    console,
  };
  const apiOrigin = vm.runInNewContext(firstInlineScript() + "\nMEMORY_API", sandbox);
  assert.equal(apiOrigin, "https://ffedoge.onrender.com");
});
