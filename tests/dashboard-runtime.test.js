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
