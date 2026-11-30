const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const feedback = require(path.join(__dirname, "..", "static", "js", "drop_feedback.js"));

class FakeClassList {
  constructor() {
    this.values = new Set();
  }

  add(...names) {
    names.forEach((name) => this.values.add(name));
  }

  remove(...names) {
    names.forEach((name) => this.values.delete(name));
  }

  contains(name) {
    return this.values.has(name);
  }
}

class FakeElement {
  constructor(id = "", classes = ["node"]) {
    this.dataset = id ? { id } : {};
    this.classList = new FakeClassList();
    classes.forEach((name) => this.classList.add(name));
    this.style = {};
    this.hidden = false;
    this.textContent = "";
    this.isConnected = true;
    this.rect = { left: 100, top: 80, width: 120, height: 70 };
    this._className = classes.join(" ");
  }

  get className() {
    return this._className;
  }

  set className(value) {
    this._className = String(value || "");
  }

  closest(selector) {
    if (!selector.includes(".node") && !selector.includes(".nested-meaning")) {
      return null;
    }
    return this.classList.contains("node") || this.classList.contains("nested-meaning") || this.classList.contains("nested-preview-meaning")
      ? this
      : null;
  }

  getBoundingClientRect() {
    return this.rect;
  }

  setAttribute() {}
}

class FakeDocument {
  constructor(targets = []) {
    this.targets = targets;
    this.created = [];
    this.body = {
      appendChild: (element) => this.created.push(element),
    };
  }

  createElement() {
    return new FakeElement("", []);
  }

  querySelectorAll(selector) {
    if (selector === ".multi-dragging") {
      return this.targets.filter((target) => target.classList.contains("multi-dragging"));
    }
    return this.targets.filter((target) => ["drop-target", "drop-target-accept", "drop-target-reject"]
      .some((name) => target.classList.contains(name)));
  }
}

test("accepted feedback uses the same valid target selected by drop logic", () => {
  const source = new FakeElement("source");
  const invalid = new FakeElement("invalid", ["nested-meaning"]);
  const accepted = new FakeElement("accepted", ["nested-preview-meaning"]);
  const decision = feedback.decide(
    [source, invalid, accepted],
    "source",
    (target) => target.dataset.id === "accepted",
  );
  assert.equal(decision.status, "accepted");
  assert.equal(decision.target, accepted);
  assert.equal(decision.label, "ここに入れる");
});

test("an invalid target is rejected while empty space has no feedback", () => {
  const invalid = new FakeElement("invalid");
  const rejected = feedback.decide([invalid], "source", () => false);
  assert.equal(rejected.status, "rejected");
  assert.equal(rejected.target, invalid);
  assert.equal(rejected.label, "ここには入れない");
  assert.deepEqual(feedback.decide([], "source", () => false), {
    status: "none",
    target: null,
    label: "",
  });
});

test("moving inside the current parent has no rejection but other destinations still work", () => {
  const parent = new FakeElement("parent");
  const other = new FakeElement("other");
  assert.equal(feedback.decide([parent], "child", () => false, "parent").status, "none");
  assert.equal(feedback.decide([other, parent], "child", () => true, "parent").target, other);
  assert.equal(feedback.decide([other, parent], "child", () => false, "parent").status, "rejected");
});

test("source, duplicate and hidden elements are not presented as destinations", () => {
  const source = new FakeElement("source");
  const hidden = new FakeElement("hidden");
  hidden.classList.add("hidden-meaning");
  const valid = new FakeElement("valid");
  assert.deepEqual(feedback.candidateElements([source, source, hidden, valid, valid], "source"), [valid]);
});

test("switching accepted targets clears the previous target immediately", () => {
  const first = new FakeElement("first");
  const second = new FakeElement("second", ["nested-meaning"]);
  const document = new FakeDocument([first, second]);
  feedback.show(document, { status: "accepted", target: first, label: "ここに入れる" });
  assert.equal(first.classList.contains("drop-target-accept"), true);
  assert.equal(first.classList.contains("drop-target"), true);
  assert.equal(document.created[0].hidden, false);
  assert.equal(document.created[1].textContent, "ここに入れる");

  feedback.show(document, { status: "accepted", target: second, label: "ここに入れる" });
  assert.equal(first.classList.contains("drop-target-accept"), false);
  assert.equal(second.classList.contains("drop-target-accept"), true);
  assert.equal(document.created[0].style.width, "136px");
});

test("rejected state and cleanup leave no feedback classes or overlays", () => {
  const target = new FakeElement("target", ["nested-preview-meaning"]);
  const document = new FakeDocument([target]);
  feedback.show(document, { status: "accepted", target, label: "ここに入れる" });
  feedback.show(document, { status: "rejected", target, label: "ここには入れない" });
  assert.equal(target.classList.contains("drop-target-reject"), false);
  assert.equal(target.classList.contains("drop-target-accept"), false);
  assert.equal(document.created[1].textContent, "");
  feedback.clear(document);
  assert.equal(target.classList.contains("drop-target-reject"), false);
  assert.equal(document.created[0].hidden, true);
  assert.equal(document.created[1].hidden, true);
});

test("multi drag suppresses nesting feedback", () => {
  const first = new FakeElement("first");
  const second = new FakeElement("second");
  first.classList.add("multi-dragging");
  second.classList.add("multi-dragging");
  assert.equal(feedback.multiDragActive(null, new FakeDocument([first, second])), true);
  assert.equal(feedback.multiDragActive({ entries: [{}, {}] }, new FakeDocument()), true);
  assert.equal(feedback.multiDragActive({ entries: [{}] }, new FakeDocument()), false);
});

test("Canvas integration shares the decision with attach and cleans interruption paths", () => {
  const world = fs.readFileSync(path.join(__dirname, "..", "static", "js", "world.js"), "utf8");
  const app = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");
  const css = fs.readFileSync(path.join(__dirname, "..", "static", "style.css"), "utf8");
  assert.match(world, /function dropDecisionAtPoint\(/);
  assert.match(world, /return decision\.status === "accepted" \? decision\.target : null/);
  assert.match(world, /powanDropFeedback\.show\(document, decision\)/);
  assert.match(world, /pointercancel[\s\S]*?clearDropTargets\(\)/);
  assert.match(world, /if \(multiDrag \|\| globalThis\.powanDropFeedback/);
  assert.match(app, /\/static\/js\/drop_feedback\.js/);
  assert.match(css, /\.drop-feedback-ring\.accepted/);
  assert.match(css, /\.drop-feedback-ring\.rejected/);
  assert.match(css, /body\.multi-drag-active \.drop-feedback-ring/);
});
