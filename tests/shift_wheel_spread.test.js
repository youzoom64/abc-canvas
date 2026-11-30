const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const gesture = require(path.join(__dirname, "..", "static", "js", "wheel_gesture.js"));

test("Shift wheel uses horizontal delta when Chrome remaps the wheel axis", () => {
  assert.equal(gesture.spreadDelta({ shiftKey: true, deltaX: -120, deltaY: 0, deltaMode: 0 }), -120);
  assert.ok(gesture.spreadFactor({ shiftKey: true, deltaX: -120, deltaY: 0 }, 0.0015) > 1);
});

test("Shift wheel keeps vertical delta when the device still reports it", () => {
  assert.equal(gesture.spreadDelta({ shiftKey: true, deltaX: 0, deltaY: 100, deltaMode: 0 }), 100);
  assert.ok(gesture.spreadFactor({ shiftKey: true, deltaX: 0, deltaY: 100 }, 0.0015) < 1);
});

test("wheel delta is normalized and clamped across device delta modes", () => {
  assert.equal(gesture.spreadDelta({ shiftKey: true, deltaX: 20, deltaY: 0, deltaMode: 1 }), 160);
  assert.equal(gesture.spreadDelta({ shiftKey: true, deltaX: -2, deltaY: 0, deltaMode: 2 }), -160);
  assert.equal(gesture.spreadFactor({ shiftKey: true, deltaX: 0, deltaY: 0 }), 1);
});

test("Canvas Shift wheel is wired to the normalized gesture and accepts root nodes", () => {
  const interactions = fs.readFileSync(path.join(__dirname, "..", "static", "js", "interactions.js"), "utf8");
  const explorer = fs.readFileSync(path.join(__dirname, "..", "static", "js", "explorer.js"), "utf8");
  const app = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");

  assert.match(interactions, /powanWheelGesture\.spreadFactor\(event, ZOOM_STEP\)/);
  assert.match(interactions, /spreadSelectedNestedPowansFromParentCenter\(spreadFactor\)/);
  assert.match(explorer, /parent\s*\?\s*powanPlacement\.parentWorldArea\(parent\)\s*:\s*powanPlacement\.rootWorldArea\(\)/);
  assert.match(explorer, /parent\?\.id \|\| null/);
  assert.ok(app.indexOf("/static/js/wheel_gesture.js") < app.indexOf("/static/js/interactions.js"));
});
