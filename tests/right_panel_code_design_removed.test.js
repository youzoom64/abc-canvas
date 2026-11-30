const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const root = path.join(__dirname, "..");
const index = fs.readFileSync(path.join(root, "static", "index.html"), "utf8");
const world = fs.readFileSync(path.join(root, "static", "js", "world.js"), "utf8");
const interactions = fs.readFileSync(path.join(root, "static", "js", "interactions.js"), "utf8");

test("right menu no longer exposes code or design editing controls", () => {
  for (const id of [
    "panelDesignTab",
    "panelCodeTab",
    "panelDesignPane",
    "copyDesignButton",
    "designMarkdownView",
    "codePanel",
    "codeLanguageSelect",
    "closeCodeButton",
    "codeInput",
    "codeEditorHost",
    "openDesignMenuButton",
    "openCodeMenuButton",
  ]) {
    assert.doesNotMatch(index, new RegExp(`id=["']${id}["']`));
  }
  for (const id of ["panelWorldTab", "panelSettingsTab", "panelHistoryTab", "panelGitHistoryTab"]) {
    assert.match(index, new RegExp(`id=["']${id}["']`));
  }
});

test("retired saved tab names fall back to the world panel", () => {
  const match = world.match(/function normalizePanelTab\(tab\) \{[\s\S]*?\n\}/);
  assert.ok(match, "normalizePanelTab must exist");
  const context = {};
  vm.runInNewContext(`${match[0]}; result = [normalizePanelTab("code"), normalizePanelTab("design"), normalizePanelTab("history")];`, context);
  assert.deepEqual(Array.from(context.result), ["world", "world", "history"]);
});

test("removed editors cannot emit blank-value save events", () => {
  assert.doesNotMatch(interactions, /codeInput\.addEventListener/);
  assert.doesNotMatch(interactions, /codeLanguageSelect\.addEventListener/);
  assert.doesNotMatch(interactions, /copyDesignButton\.addEventListener/);
  assert.match(world, /if \(!codeEditorNodeName \|\| !codeLanguageSelect \|\| !codeInput\) \{\s*return;/);
});
