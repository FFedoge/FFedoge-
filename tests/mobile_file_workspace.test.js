"use strict";
const test = require("node:test");
const assert = require("node:assert/strict");
const files = require("../mobile_file_workspace.js");

test("accepts supported text files and rejects unsupported types", () => {
  assert.equal(files.validateFile({ name: "notes.md", size: 20 }), null);
  assert.match(files.validateFile({ name: "photo.jpg", size: 20 }), /Unsupported/);
});

test("rejects files larger than 2 MB", () => {
  assert.match(files.validateFile({ name: "large.txt", size: files.MAX_BYTES + 1 }), /2 MB/);
});

test("reads selected text files without uploading them", async () => {
  const result = await files.readFiles([
    { name: "/phone/notes.txt", size: 5, text: async () => "hello" },
    { name: "image.png", size: 10, text: async () => "not used" }
  ]);
  assert.equal(result[0].name, "notes.txt");
  assert.equal(result[0].text, "hello");
  assert.match(result[1].error, /Unsupported/);
});

test("enforces the selection count limit", async () => {
  const tooMany = Array.from({ length: files.MAX_FILES + 1 }, (_, i) => ({
    name: i + ".txt", size: 0, text: async () => ""
  }));
  await assert.rejects(files.readFiles(tooMany), /no more than/);
});
