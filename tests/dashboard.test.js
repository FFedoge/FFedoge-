const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const assert = require("node:assert/strict");

const html = fs.readFileSync(path.join(__dirname, "..", "index.html"), "utf8");

test("agent activity summaries use actual line breaks, not literal slash-n text", () => {
  const agentUiStart = html.indexOf("async function loadAgentAudit");
  const agentUiEnd = html.indexOf("async function saveMemory", agentUiStart);
  assert.notEqual(agentUiStart, -1, "agent audit UI should exist");
  assert.notEqual(agentUiEnd, -1, "memory UI should follow agent UI");
  const agentUi = html.slice(agentUiStart, agentUiEnd);
  assert.doesNotMatch(agentUi, /\\\\n/, "agent UI should not contain double-escaped newline sequences");
});

test("mobile job submission ignores repeated taps while a request is pending", () => {
  assert.match(html, /id="queueAgentJobButton"/);
  assert.match(html, /if\(button&&button\.disabled\)return/);
  assert.match(html, /finally\{if\(button\)button\.disabled=false\}/);
});

test("dashboard tells the owner queued jobs wait for a worker", () => {
  assert.match(html, /background agent worker is not connected yet/);
  assert.match(html, /queued jobs will wait until that worker is deployed/);
});

test("agent role selection updates the default least-privilege capability preset", () => {
  assert.match(html, /onchange="syncAgentCapabilitiesForRole\(\)"/);
  assert.match(html, /researcher:\["memory\.read","tasks\.read","code\.read","audit\.read"\]/);
  assert.match(html, /operator:\["memory\.read","tasks\.read","tasks\.write","tasks\.execute","audit\.read"\]/);
  assert.match(html, /maintainer:\["memory\.read","memory\.write","tasks\.read","tasks\.write","tasks\.execute","code\.read","code\.write","code\.submit","deploy\.request","audit\.read"\]/);
});

test("voice dictation supports both Intelligence Center messages and captured ideas", () => {
  assert.match(html, /startVoice\('capturedText','captureVoiceStatus'\)/);
  assert.match(html, /function startVoice\(targetId="question",statusId="voiceStatus"\)/);
  assert.match(html, /window\.SpeechRecognition\|\|window\.webkitSpeechRecognition/);
  assert.match(html, /window\.isSecureContext/);
  assert.match(html, /Voice captured\. Review the text and edit it before saving or sending\./);
});

test("agent job instructions support voice dictation before queueing", () => {
  assert.match(html, /startVoice\('agentJobInstructions','agentVoiceStatus'\)/);
  assert.match(html, /id="agentVoiceStatus"/);
  assert.match(html, /id="queueAgentJobButton"/);
  assert.match(html, /if\(!confirm\("Queue this job\?/);
  assert.match(html, /combined\.length>10000/);
  assert.match(html, /let voiceError=false/);
});

test("agent dictation is clearly a reviewed task assignment, not live chat", () => {
  assert.match(html, /This is an assigned task, not live chat/);
  const start = html.indexOf('function startVoice(targetId="question",statusId="voiceStatus")');
  const end = html.indexOf("function runSecurityAudit()", start);
  assert.notEqual(start, -1);
  assert.notEqual(end, -1);
  const voiceHandler = html.slice(start, end);
  assert.doesNotMatch(voiceHandler, /queueAgentJob\(|sendMessage\(/);
  assert.match(voiceHandler, /rec\.onerror=/);
  assert.match(voiceHandler, /rec\.onend=/);
});
