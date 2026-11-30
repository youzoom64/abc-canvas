const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const geometry = require(path.join(__dirname, "..", "static", "js", "multi_drag.js"));

test("selected descendants are removed from the movement root set", () => {
  const parents = { parent: null, child: "parent", grandchild: "child", peer: null };
  assert.deepEqual(
    geometry.normalizeRootIds(["parent", "child", "grandchild", "peer", "peer"], (id) => parents[id]),
    ["parent", "peer"],
  );
});

test("a cyclic legacy parent graph cannot trap root normalization", () => {
  const parents = { a: "b", b: "a", c: null };
  assert.deepEqual(geometry.normalizeRootIds(["a", "c"], (id) => parents[id]), ["a", "c"]);
});

test("the strictest selected-node bounds clamp one shared screen delta", () => {
  const entries = [
    { screenBounds: { minX: -80, maxX: 200, minY: -50, maxY: 100 } },
    { screenBounds: { minX: -20, maxX: 40, minY: -90, maxY: 30 } },
  ];
  assert.deepEqual(geometry.clampScreenDelta(entries, { x: 100, y: -70 }), {
    x: 40,
    y: -50,
    bounds: { minX: -20, maxX: 40, minY: -50, maxY: 30 },
  });
});

test("incompatible bounds stop movement instead of deforming relative placement", () => {
  const entries = [
    { screenBounds: { minX: 20, maxX: 30, minY: -10, maxY: 10 } },
    { screenBounds: { minX: -30, maxX: -20, minY: -10, maxY: 10 } },
  ];
  const delta = geometry.clampScreenDelta(entries, { x: 25, y: 8 });
  assert.equal(delta.x, 0);
  assert.equal(delta.y, 8);
});

test("world nodes receive the same screen delta through viewport scale", () => {
  const delta = { x: 60, y: -20 };
  assert.deepEqual(geometry.positionForEntry({ startX: 100, startY: 80, screenScale: 2 }, delta), {
    x: 130,
    y: 70,
  });
  assert.deepEqual(geometry.positionForEntry({ startX: 250, startY: 180, screenScale: 2 }, delta), {
    x: 280,
    y: 170,
  });
});

test("different nested layers convert one screen delta into their own local scales", () => {
  const delta = { x: 30, y: 15 };
  assert.deepEqual(geometry.positionForEntry({ startX: 10, startY: 20, screenScale: 0.5 }, delta), {
    x: 70,
    y: 50,
  });
  assert.deepEqual(geometry.positionForEntry({ startX: 40, startY: 60, screenScale: 1.5 }, delta), {
    x: 60,
    y: 70,
  });
});

test("Canvas integration preserves selection, groups history, and disables reparenting", () => {
  const world = fs.readFileSync(path.join(__dirname, "..", "static", "js", "world.js"), "utf8");
  const selection = fs.readFileSync(path.join(__dirname, "..", "static", "js", "selection.js"), "utf8");
  const autoReload = fs.readFileSync(path.join(__dirname, "..", "static", "js", "auto_reload.js"), "utf8");
  const app = fs.readFileSync(path.join(__dirname, "..", "static", "app.js"), "utf8");
  const start = world.indexOf("function beginMultiDrag");
  const finish = world.indexOf("function finishMultiDrag");
  const finishEnd = world.indexOf("function beginPointerIntent", finish);
  const finishSource = world.slice(finish, finishEnd);

  assert.ok(start >= 0 && finish > start);
  assert.match(world, /shouldPreserveMultiSelectionForDrag/);
  assert.match(world, /const selectionIds = selectedNodeIds\(\)/);
  assert.match(selection, /if \(event\?\.shiftKey\)/);
  assert.match(selection, /event\?\.ctrlKey \|\| event\?\.metaKey/);
  assert.match(selection, /function updateSelectionMarquee/);
  assert.match(selection, /applySelection\(next,/);
  assert.match(world, /normalizeRootIds/);
  assert.match(world, /Number\.parseFloat\(element\.style\.left\)/);
  assert.match(world, /Number\.parseFloat\(element\.style\.top\)/);
  assert.match(world, /powanWorkspace\.size - layout\.width - startX/);
  assert.match(world, /powanWorkspace\.size - layout\.height - startY/);
  assert.match(world, /recordHistory\("multi-drag-start"/);
  assert.match(world, /syncChildCoordinatesFromWorld/);
  assert.match(world, /syncChildCoordinatesFromNested/);
  assert.match(world, /finishMultiDrag\(\{ cancel: true, reason: "multi-drag-pointercancel" \}\)/);
  assert.match(world, /event\.key !== "Escape" \|\| !multiDrag/);
  assert.doesNotMatch(finishSource, /\.attach\(|\.detach\(/);
  assert.match(autoReload, /drag \|\| nestedDrag \|\| multiDrag \|\| pointerIntent/);
  assert.ok(app.indexOf("/static/js/multi_drag.js") < app.indexOf("/static/js/world.js"));
});
