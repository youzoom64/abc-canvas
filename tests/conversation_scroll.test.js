const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");

const scroll = require(path.join(__dirname, "..", "static", "js", "conversation_scroll.js"));

class FakeMessage {
  constructor(log, id, top, height = 80) {
    this.log = log;
    this.dataset = id ? { messageId: String(id) } : {};
    this.contentTop = top;
    this.height = height;
  }

  getBoundingClientRect() {
    const top = this.contentTop - this.log.scrollTop;
    return { top, bottom: top + this.height };
  }
}

class FakeLog {
  constructor({ clientHeight = 180, scrollTop = 0, rows = [] } = {}) {
    this.clientHeight = clientHeight;
    this.scrollTop = scrollTop;
    this.messages = rows.map((row) => new FakeMessage(this, ...row));
  }

  get scrollHeight() {
    return this.messages.reduce((height, message) => Math.max(height, message.contentTop + message.height), 0);
  }

  getBoundingClientRect() {
    return { top: 0, bottom: this.clientHeight };
  }

  querySelectorAll(selector) {
    assert.equal(selector, ".conversation-message");
    return this.messages;
  }
}

test("bottom tolerance follows only while the reader is near the bottom", () => {
  const log = new FakeLog({ clientHeight: 100, scrollTop: 370, rows: [[1, 0, 500]] });
  assert.equal(scroll.isAtBottom(log), true, "30px away is inside the tolerance");
  log.scrollTop = 360;
  assert.equal(scroll.isAtBottom(log), false, "40px away disables following");
});

test("visible message anchor survives a full rerender with older rows prepended", () => {
  const before = new FakeLog({
    clientHeight: 160,
    scrollTop: 120,
    rows: [[1, 0, 100], [2, 100, 100], [3, 200, 100], [4, 300, 100]],
  });
  const snapshot = scroll.capture(before);
  assert.equal(snapshot.atBottom, false);
  assert.equal(snapshot.anchor.messageId, 2);
  assert.equal(snapshot.anchor.offset, -20);

  const after = new FakeLog({
    clientHeight: 160,
    scrollTop: 0,
    rows: [[-1, 0, 80], [1, 80, 100], [2, 180, 100], [3, 280, 100], [4, 380, 100]],
  });
  scroll.restore(after, snapshot);
  assert.equal(after.scrollTop, 200, "the same message remains at the same viewport offset");
});

test("stream growth below the viewport does not move an anchored reader", () => {
  const log = new FakeLog({
    clientHeight: 160,
    scrollTop: 120,
    rows: [[1, 0, 100], [2, 100, 100], [3, 200, 100], [4, 300, 80]],
  });
  const snapshot = scroll.capture(log);
  log.messages[3].height = 600;
  scroll.restore(log, snapshot);
  assert.equal(log.scrollTop, 120);
});

test("new database messages are detected without treating a plain rerender as new", () => {
  const before = new FakeLog({ clientHeight: 100, scrollTop: 50, rows: [[10, 0, 80], [11, 80, 80]] });
  const snapshot = scroll.capture(before);
  const unchanged = new FakeLog({ clientHeight: 100, scrollTop: 0, rows: [[10, 0, 80], [11, 80, 80]] });
  const updated = new FakeLog({ clientHeight: 100, scrollTop: 0, rows: [[10, 0, 80], [11, 80, 80], [12, 160, 80]] });
  assert.equal(scroll.containsNewerMessage(unchanged, snapshot), false);
  assert.equal(scroll.containsNewerMessage(updated, snapshot), true);
});

test("separate tab snapshots restore independently", () => {
  const tabA = new FakeLog({ clientHeight: 100, scrollTop: 40, rows: [[1, 0, 100], [2, 100, 100]] });
  const tabB = new FakeLog({ clientHeight: 100, scrollTop: 120, rows: [[20, 0, 100], [21, 100, 100], [22, 200, 100]] });
  const snapshotA = scroll.capture(tabA);
  const snapshotB = scroll.capture(tabB);
  tabA.scrollTop = 0;
  tabB.scrollTop = 0;
  scroll.restore(tabA, snapshotA);
  scroll.restore(tabB, snapshotB);
  assert.equal(tabA.scrollTop, 40);
  assert.equal(tabB.scrollTop, 120);
});

test("Canvas integration does not force-follow received messages and exposes the jump button", () => {
  const interactions = fs.readFileSync(path.join(__dirname, "..", "static", "js", "interactions.js"), "utf8");
  const index = fs.readFileSync(path.join(__dirname, "..", "static", "index.html"), "utf8");
  assert.match(interactions, /appendConversationMessage\(role, text, \{ messageId \}\)/);
  assert.doesNotMatch(interactions, /appendConversationMessage\(role, text, \{ forceFollow: true, messageId \}\)/);
  assert.match(interactions, /captureConversationScrollSnapshot\(\)/);
  assert.match(interactions, /restoreConversationAfterRender\(scrollSnapshot/);
  assert.match(interactions, /conversationNewMessageButton\.addEventListener\("click"/);
  assert.match(index, /id="conversationNewMessageButton"/);
});
