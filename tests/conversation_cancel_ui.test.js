const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const interactions = fs.readFileSync(path.join(__dirname, "..", "static", "js", "interactions.js"), "utf8");
const state = fs.readFileSync(path.join(__dirname, "..", "static", "js", "state.js"), "utf8");
const index = fs.readFileSync(path.join(__dirname, "..", "static", "index.html"), "utf8");

test("chat cancel button uses actionable targets separately from displayed work state", () => {
  assert.match(index, /id="cancelConversationButton"[^>]*>キャンセル<\/button>/);
  assert.match(state, /var runningPowanRuns = new Map\(\);/);
  assert.match(state, /var cancellablePowanTargets = new Map\(\);/);
  assert.match(state, /"conversation-cancel-target-"/);
  assert.match(interactions, /for \(const target of data\.cancelTargets \|\| \[\]\)/);
  assert.match(interactions, /applyRunningAgentRuns\(data\.workStates \|\| \[\], reason\)/);
  assert.doesNotMatch(interactions, /applyRunningAgentRuns\(data\.activeRuns/);
  assert.match(interactions, /function visibleConversationCancelTarget\(\)/);
  assert.match(interactions, /\[\.\.\.cancellablePowanTargets\.values\(\)\]\.filter/);
  assert.doesNotMatch(interactions, /cancellablePowanTargets.*runningPowanRuns/);
  assert.match(interactions, /visibleConversationId === targetConversationId/);
  assert.match(interactions, /\|\| visibleConversationCancelTarget\(\)/);
  assert.match(interactions, /updateConversationCancelButton\(\);\s*\n}/);
});

test("actionable cancellation dispatches to the explicit run or task endpoint", () => {
  assert.match(interactions, /function requestCancelPowanTarget\(cancelTarget, nodeId, reason\)/);
  assert.match(interactions, /\/api\/management\/v1\/runs\/\$\{encodeURIComponent\(targetId\)\}\/cancel/);
  assert.match(interactions, /\/api\/management\/v1\/tasks\/\$\{encodeURIComponent\(targetId\)\}\/cancel/);
  assert.match(interactions, /targetKind === "run"/);
  assert.match(interactions, /\? \{ project: projectName, file: documentName, reason \}/);
  assert.match(interactions, /: \{ reason \}/);
  assert.match(interactions, /conversation-cancel-target-selected/);
  assert.match(interactions, /conversation-cancel-target-result/);
  assert.match(interactions, /targetKind,\s*targetId,\s*project: projectName,\s*nodeId,\s*conversationId,\s*reason/);
  assert.match(interactions, /サーバーが実行停止を確認できませんでした/);
});

test("cancellation is idempotent in the UI and clears matching queued sends", () => {
  assert.match(state, /var conversationCancelInFlight = false;/);
  assert.match(interactions, /if \(conversationCancelInFlight\) \{\s*return;/);
  assert.match(interactions, /cancelConversationButton\.textContent = conversationCancelInFlight \? "キャンセル中…"/);
  assert.match(interactions, /function cancelQueuedConversationSends\(nodeId, tabId, conversationId\)/);
  assert.match(interactions, /conversationQueuedSends = remaining;/);
  assert.match(interactions, /request\.controller\.abort\(\);/);
});

test("successful cancellation is persisted with a timestamp before run refresh", () => {
  assert.match(interactions, /function persistConversationCancellation\(nodeId, text\)/);
  assert.match(interactions, /JSON\.stringify\(\{ role: "system", text \}\)/);
  assert.match(interactions, /実行をキャンセルしました（\$\{cancelledAt\}）/);
  assert.match(interactions, /await refreshRunningAgentRuns\("conversation-cancel-completed"\)/);
});

test("run-backed pending chat survives request-state sync without being duplicated", () => {
  assert.match(
    interactions,
    /function syncVisibleConversationRequestState\(\)[\s\S]*conversationPendingMessage\.dataset\.pendingKey[\s\S]*startsWith\("run:"\)/,
  );
  assert.match(interactions, /ensureConversationPendingMessage\(text, `run:\$\{dbRun\.id \|\| ""\}`\)/);
});
