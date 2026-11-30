const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const interactions = fs.readFileSync(path.join(__dirname, "..", "static", "js", "interactions.js"), "utf8");
const render = fs.readFileSync(path.join(__dirname, "..", "static", "js", "render.js"), "utf8");
const state = fs.readFileSync(path.join(__dirname, "..", "static", "js", "state.js"), "utf8");

test("run visuals use run identity and ignore an older terminal event", () => {
  assert.match(interactions, /function powanRunIdentity\(run\)/);
  assert.match(interactions, /terminalRunId !== currentRunId/);
  assert.match(interactions, /stale-run-terminal-visual-ignored/);
  assert.match(interactions, /run_terminal_committed/);
});

test("stalled runs stop working animation and use a distinct static face", () => {
  assert.match(interactions, /powanRunIsStalled/);
  assert.match(interactions, /conversation-run-stalled-sound-stop/);
  assert.match(render, /activeRun\?\.status.*=== "running"/);
  assert.match(render, /activeRun\?\.status.*=== "stalled"/);
  assert.match(render, /return "😴"/);
  assert.match(interactions, /tabStalled\s*\? "😴 "/);
  assert.match(interactions, /tabStalled\s*\? "停滞"/);
});

test("canvas refresh consumes the durable DB work-state projection", () => {
  assert.match(interactions, /applyRunningAgentRuns\(data\.workStates \|\| \[\], reason\)/);
  assert.doesNotMatch(interactions, /applyRunningAgentRuns\(data\.activeRuns/);
  assert.match(interactions, /function powanRunHasActiveDisplay/);
  assert.match(interactions, /"running", "stalled", "disconnected"/);
  assert.match(interactions, /const activeNodeIsStalled/);
  assert.match(interactions, /const activeNodeIsDisconnected/);
  assert.match(interactions, /powanRunIsWorking\(runningPowanRuns\.get/);
});

test("an explicit disconnected run state uses the disconnected face", () => {
  assert.match(interactions, /function powanRunIsDisconnected/);
  assert.match(render, /activeRun\?\.status.*=== "disconnected"/);
  assert.match(render, /return "😵"/);
});

test("legacy node disconnected markers are never a canvas state fallback", () => {
  assert.doesNotMatch(state, /node\?\.codexState\?\.disconnected/);
  assert.doesNotMatch(state, /Codexが切断されました。返事は戻りません。/);
  assert.doesNotMatch(interactions, /clearLocalPowanDisconnectedState/);
  assert.match(state, /String\(projected\?\.status \|\| ""\) === "disconnected"/);
});
