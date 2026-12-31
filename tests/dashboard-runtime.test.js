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
