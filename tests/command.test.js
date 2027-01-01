"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");
const start = html.indexOf("function parseHoloTaskCommand(raw){");
const end = html.indexOf("/* Functional holographic console:", start);
assert.notEqual(start, -1, "task command parser must exist");
assert.notEqual(end, -1, "task command helpers must end before console initialization");
const context = {};
vm.createContext(context);
vm.runInContext(
  html.slice(start, end) +
    "\nglobalThis.taskCommands={parseHoloTaskCommand,resolveHoloTaskIndex};",
  context
);
const { parseHoloTaskCommand: parse, resolveHoloTaskIndex: resolve } = context.taskCommands;
const plain = value => JSON.parse(JSON.stringify(value));

test("add task accepts add, create, new, optional article, and preserves description case", () => {
  assert.deepEqual(plain(parse("Add task Call the Grant Office")), {
    type: "add",
    task: "Call the Grant Office"
  });
  assert.deepEqual(plain(parse("create a task Prepare the budget")), {
    type: "add",
    task: "Prepare the budget"
  });
  assert.deepEqual(plain(parse("new tasks Draft the application")), {
    type: "add",
    task: "Draft the application"
  });
});

test("incomplete add and completion commands return useful help states", () => {
  assert.equal(parse("add task").type, "add-help");
  assert.equal(parse("complete task").type, "complete-help");
  assert.equal(parse("finish the task").type, "complete-help");
});

test("completion accepts numeric, hash, named-number, ordinal, and done aliases", () => {
  for (const command of ["complete task 1", "finish task #1", "mark task number 1 done", "done task first", "complete the task 1st", "complete task 1 as done"]) {
    const parsed = plain(parse(command));
    assert.equal(parsed.type, "complete", command);
    assert.equal(parsed.mode, "index", command);
    assert.equal(parsed.index, 0, command);
  }
  assert.equal(parse("complete task second").index, 1);
  assert.equal(parse("complete task third").index, 2);
  assert.equal(parse("complete task fourth").index, 3);
  assert.equal(parse("complete task fifth").index, 4);
});

test("completion accepts an exact task name without losing capitalization", () => {
  assert.deepEqual(plain(parse("complete task Call the Grant Office")), {
    type: "complete",
    mode: "name",
    name: "Call the Grant Office"
  });
});

test("task number resolves against the full displayed list, including completed rows", () => {
  const tasks = [
    { task: "Already done", done: true },
    { task: "Call the grant office", done: false }
  ];
  assert.deepEqual(plain(resolve(parse("complete task 2"), tasks)), { index: 1 });
  assert.deepEqual(plain(resolve(parse("complete task Call the Grant Office"), tasks)), { index: 1 });
});

test("name resolution rejects missing and duplicate names instead of choosing the wrong task", () => {
  const tasks = [
    { task: "Call the grant office", done: false },
    { task: "Call the grant office", done: false }
  ];
  assert.deepEqual(plain(resolve(parse("complete task Call the grant office"), tasks)), { error: "ambiguous" });
  assert.deepEqual(plain(resolve(parse("complete task 99"), tasks)), { error: "not-found" });
  assert.deepEqual(plain(resolve(parse("complete task Missing task"), tasks)), { error: "not-found" });
  assert.deepEqual(plain(resolve(parse("complete task 1"), null)), { error: "invalid" });
});

test("unrelated commands are not misclassified as task commands", () => {
  assert.equal(parse("show tasks"), null);
  assert.equal(parse("open business"), null);
});
