const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

class FakeClassList {
  constructor(owner) {
    this.owner = owner;
    this.values = new Set();
  }

  setFromString(value) {
    this.values = new Set(String(value || "").split(/\s+/).filter(Boolean));
  }

  contains(value) {
    return this.values.has(value);
  }

  toggle(value, force) {
    const enabled = force === undefined ? !this.values.has(value) : Boolean(force);
    if (enabled) {
      this.values.add(value);
    } else {
      this.values.delete(value);
    }
    this.owner._className = [...this.values].join(" ");
    return enabled;
  }
}

class FakeElement {
  constructor(tagName, document) {
    this.tagName = String(tagName || "div").toUpperCase();
    this.ownerDocument = document;
    this.parentElement = null;
    this.children = [];
    this.dataset = {};
    this.classList = new FakeClassList(this);
    this._className = "";
    this.textContent = "";
    this.scrollTop = 0;
    this.value = "";
    this.checked = false;
    this.open = false;
    this.disabled = false;
    this.selectionStart = 0;
    this.selectionEnd = 0;
    this.selectionDirection = "none";
    this.replaceCount = 0;
  }

  get className() {
    return this._className;
  }

  set className(value) {
    this._className = String(value || "");
    this.classList.setFromString(this._className);
  }

  get options() {
    return this.children;
  }

  appendChild(child) {
    child.parentElement = this;
    this.children.push(child);
    return child;
  }

  append(...children) {
    for (const child of children) {
      this.appendChild(child);
    }
  }

  replaceChildren(...children) {
    this.replaceCount += 1;
    this.children = [];
    for (const child of children) {
      this.appendChild(child);
    }
  }

  addEventListener() {}
  setAttribute() {}

  cloneNode() {
    const clone = new FakeElement(this.tagName, this.ownerDocument);
    clone.className = this.className;
    clone.textContent = this.textContent;
    clone.value = this.value;
    return clone;
  }

  contains(target) {
    for (let current = target; current; current = current.parentElement) {
      if (current === this) {
        return true;
      }
    }
    return false;
  }

  closest(selector) {
    for (let current = this; current; current = current.parentElement) {
      if (current.matches(selector)) {
        return current;
      }
    }
    return null;
  }

  matches(selector) {
    if (selector === "[data-task-id]") {
      return Boolean(this.dataset.taskId);
    }
    if (selector.startsWith(".")) {
      return this.classList.contains(selector.slice(1));
    }
    return this.tagName === selector.toUpperCase();
  }

  querySelectorAll(selector) {
    const selectors = selector.split(",").map((item) => item.trim());
    const matches = [];
    const visit = (node) => {
      for (const child of node.children) {
        if (selectors.some((item) => child.matches(item))) {
          matches.push(child);
        }
        visit(child);
      }
    };
    visit(this);
    return matches;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] || null;
  }

  focus() {
    this.ownerDocument.activeElement = this;
  }

  setSelectionRange(start, end, direction) {
    this.selectionStart = start;
    this.selectionEnd = end;
    this.selectionDirection = direction;
  }
}

function loadLedger(fetchImpl = null) {
  const document = {
    activeElement: null,
    querySelector: () => null,
    createElement(tagName) {
      return new FakeElement(tagName, document);
    },
  };
  const window = {
    addEventListener() {},
    clearInterval() {},
    clearTimeout() {},
    setInterval() { return 1; },
    setTimeout() { return 1; },
  };
  const context = vm.createContext({
    console,
    Date,
    Intl,
    JSON,
    Math,
    Set,
    String,
    URLSearchParams,
    document,
    window,
    fetch: fetchImpl || (async () => ({ ok: true, json: async () => ({ counts: { unread: 0 } }) })),
  });
  const source = fs.readFileSync(path.join(__dirname, "..", "static", "js", "task_ledger.js"), "utf8");
  vm.runInContext(source, context, { filename: "task_ledger.js" });
  return { context, document };
}

test("task detail survives unchanged and changed automatic refreshes", () => {
  const { context, document } = loadLedger();
  const detail = document.createElement("article");
  context.taskLedgerDetail = detail;
  const task = {
    taskId: "task-1",
    agentId: "agent-1",
    agentName: "担当",
    project: "project",
    file: "project.powan",
    status: "running",
    instruction: "調査する",
    conversation: { messages: [{ role: "assistant", text: "作業中" }] },
  };

  context.renderTaskLedgerDetail(task);
  const originalReplaceCount = detail.replaceCount;
  const textarea = detail.querySelector("textarea");
  const conversation = detail.querySelector("details");
  detail.scrollTop = 240;
  conversation.open = true;
  textarea.value = "入力途中の追加指示";
  textarea.setSelectionRange(3, 8, "forward");
  textarea.focus();

  context.renderTaskLedgerDetail({ ...task }, { preserveState: true });
  assert.equal(detail.replaceCount, originalReplaceCount, "同じ内容ならDOMを再構築しない");
  assert.equal(document.activeElement, textarea);

  context.renderTaskLedgerDetail({ ...task, status: "completed_unreviewed" }, { preserveState: true });
  const nextTextarea = detail.querySelector("textarea");
  assert.equal(detail.replaceCount, originalReplaceCount + 1, "内容変更時だけ再構築する");
  assert.equal(detail.scrollTop, 240);
  assert.equal(detail.querySelector("details").open, true);
  assert.equal(nextTextarea.value, "入力途中の追加指示");
  assert.equal(nextTextarea.selectionStart, 3);
  assert.equal(nextTextarea.selectionEnd, 8);
  assert.equal(document.activeElement, nextTextarea);
});

test("task and report lists preserve scroll and focused row across data changes", () => {
  const { context, document } = loadLedger();
  const taskList = document.createElement("div");
  context.taskLedgerList = taskList;
  context.taskLedgerRows = [
    { taskId: "task-1", project: "p", agentId: "a", file: "f", status: "running", updatedAt: "2026-01-01" },
    { taskId: "task-2", project: "p", agentId: "b", file: "f", status: "queued", updatedAt: "2026-01-01" },
  ];
  context.renderTaskLedgerList();
  taskList.scrollTop = 90;
  const focusedTaskRow = taskList.querySelectorAll("[data-task-id]")[1];
  focusedTaskRow.focus();
  context.taskLedgerRows = context.taskLedgerRows.map((row, index) => index ? { ...row, status: "running" } : row);
  context.renderTaskLedgerList();
  assert.equal(taskList.scrollTop, 90);
  assert.equal(document.activeElement.dataset.taskId, "task-2");

  const reportList = document.createElement("div");
  context.taskReportList = reportList;
  context.taskReportRows = [
    { taskId: "report-1", project: "p", agentId: "a", userReportRead: false, codexReportRead: false, reportUpdatedAt: "2026-01-01" },
  ];
  context.renderTaskReportList();
  reportList.scrollTop = 70;
  const checkbox = reportList.querySelector(".task-report-select");
  checkbox.focus();
  context.taskReportRows = [{ ...context.taskReportRows[0], userReportRead: true }];
  context.renderTaskReportList();
  assert.equal(reportList.scrollTop, 70);
  assert.equal(document.activeElement.classList.contains("task-report-select"), true);
});

test("task list and detail show report read state separately from task outcome", () => {
  const { context, document } = loadLedger();
  context.taskLedgerList = document.createElement("div");
  context.taskLedgerRows = [
    { taskId: "task-unread", project: "p", agentId: "a", file: "f", status: "completed_unreviewed", reportAvailable: true, userReportRead: false, codexReportRead: false },
    { taskId: "task-read", project: "p", agentId: "b", file: "f", status: "accepted", reportAvailable: true, userReportRead: true, codexReportRead: true },
    { taskId: "task-none", project: "p", agentId: "c", file: "f", status: "running", reportAvailable: false },
  ];
  context.renderTaskLedgerList();

  assert.deepEqual(
    context.taskLedgerList.querySelectorAll(".task-report-state-badge").map((badge) => badge.textContent),
    ["ユーザー未確認", "Codex既読"],
  );
  assert.deepEqual(
    context.taskLedgerList.querySelectorAll(".task-status-badge").map((badge) => badge.textContent),
    ["報告あり・成果判定待ち", "Codex収受済み", "作業中"],
  );

  context.taskLedgerDetail = document.createElement("article");
  context.renderTaskLedgerDetail({
    taskId: "task-read",
    project: "p",
    file: "f",
    agentId: "b",
    status: "accepted",
    instruction: "確認する",
    reportAvailable: true,
    userReportRead: true,
    userReportReadAt: "2026-07-11T04:15:01.123",
    userReportReadBy: "Canvasユーザー",
    codexReportRead: true,
    codexReportReadAt: "2026-07-11T04:15:02.123",
    codexReportReadBy: "Codex",
    codexReportReadThreadId: "thread-codex",
  });
  const sections = context.taskLedgerDetail.querySelectorAll("section");
  assert.equal(sections[0].querySelector("h3").textContent, "報告確認（最終結果とは別）");
  assert.match(sections[0].querySelector("pre").textContent, /ユーザー報告確認: 既読/);
  assert.match(sections[0].querySelector("pre").textContent, /Codex報告確認: 既読.*Codex.*thread-codex/);
  assert.equal(context.taskLedgerDetail.querySelector(".task-status-badge").textContent, "Codex収受済み");
  assert.deepEqual(
    context.taskLedgerDetail.querySelectorAll(".task-report-state-badge").map((badge) => badge.textContent),
    ["Codex既読"],
  );
});

test("failed tasks are shown as failures instead of unread reports", () => {
  const { context, document } = loadLedger();
  context.taskLedgerList = document.createElement("div");
  context.taskLedgerRows = [{
    taskId: "task-failed",
    project: "p",
    agentId: "a",
    file: "f",
    status: "failed",
    reportStatus: "failed",
    reportAvailable: true,
    userReportRead: false,
    codexReportRead: false,
    errorText: "failed safely",
  }];
  context.renderTaskLedgerList();
  assert.equal(context.taskLedgerList.querySelector(".task-status-badge").textContent, "失敗");
  assert.equal(context.taskLedgerList.querySelector(".task-report-state-badge"), null);
  assert.equal(context.taskLedgerList.textContent.includes("未読"), false);

  context.taskLedgerDetail = document.createElement("article");
  context.renderTaskLedgerDetail({
    ...context.taskLedgerRows[0],
    instruction: "失敗する試験",
  });
  const taskReportInfo = context.taskLedgerDetail.querySelectorAll("section")[0].querySelector("pre").textContent;
  assert.equal(taskReportInfo.includes("報告: 未読"), false);
  assert.match(taskReportInfo, /失敗状態として管理/);

  context.taskReportList = document.createElement("div");
  context.taskReportDetail = document.createElement("article");
  context.taskReportRows = [{
    ...context.taskLedgerRows[0],
    reportError: "failed safely",
    reportSummary: "failed safely",
  }];
  context.renderTaskReportList();
  assert.equal(context.taskReportList.querySelector(".task-ledger-row").classList.contains("report-failed"), true);
  assert.match(context.taskReportList.querySelector(".task-ledger-row-title").textContent, /失敗 \/ p/);
  context.renderTaskReportDetail(context.taskReportRows[0]);
  assert.equal(context.taskReportDetail.querySelector(".task-report-state-badge").textContent, "失敗");
  assert.equal(context.taskReportDetail.querySelectorAll("button").length, 1);
});

test("user final achievement is shown separately and requires a report", () => {
  const { context, document } = loadLedger();
  context.taskLedgerList = document.createElement("div");
  context.taskLedgerRows = [
    {
      taskId: "task-achieved",
      project: "p",
      agentId: "a",
      file: "f",
      status: "completed_unreviewed",
      reportAvailable: true,
      reportRead: false,
      userAchieved: true,
      userAchievementEligible: true,
    },
    {
      taskId: "task-unconfirmed",
      project: "p",
      agentId: "b",
      file: "f",
      status: "accepted",
      reportAvailable: true,
      reportRead: true,
      userAchieved: false,
      userAchievementEligible: true,
    },
  ];
  context.renderTaskLedgerList();
  assert.deepEqual(
    context.taskLedgerList.querySelectorAll(".task-row-achievement-check").map((check) => check.checked),
    [true, false],
  );

  context.taskLedgerDetail = document.createElement("article");
  context.renderTaskLedgerDetail({
    taskId: "task-achieved",
    project: "p",
    file: "f",
    agentId: "a",
    status: "completed_unreviewed",
    instruction: "確認する",
    reportAvailable: true,
    userAchieved: true,
    userAchievedAt: "2026-07-11T05:00:00.000",
    userAchievedBy: "Owner",
  });
  assert.equal(context.taskLedgerDetail.querySelector(".task-user-achievement-check"), null);
  const achievementSection = context.taskLedgerDetail.querySelectorAll("section")
    .find((section) => section.querySelector("h3")?.textContent === "ユーザー達成");
  assert.ok(achievementSection);
  assert.match(achievementSection.querySelector("pre").textContent, /Owner/);

  context.renderTaskLedgerDetail({
    taskId: "task-running",
    project: "p",
    file: "f",
    agentId: "b",
    status: "running",
    instruction: "実行中",
    reportAvailable: false,
    userAchieved: false,
  });
  assert.equal(context.taskLedgerDetail.querySelector(".task-user-achievement-check"), null);
});

test("primary task state combines execution, user read receipt, and user achievement", () => {
  const { context } = loadLedger();
  const cases = [
    [{ status: "queued" }, "待機中"],
    [{ status: "running" }, "作業中"],
    [{ status: "stalled" }, "停滞"],
    [{ status: "completed_unreviewed", reportAvailable: true, userReportRead: false, codexReportRead: true }, "報告あり・成果判定待ち"],
    [{ status: "completed_unreviewed", reportAvailable: true, userReportRead: true, codexReportRead: false }, "報告あり・成果判定待ち"],
    [{ status: "completed_unreviewed", reportAvailable: true, userReportRead: true, userAchieved: true }, "達成済み・アーカイブ待ち"],
    [{ status: "accepted", reportAvailable: true, userReportRead: false, codexReportRead: true }, "Codex収受済み"],
    [{ status: "accepted", reportAvailable: true, userReportRead: true, codexReportRead: true }, "Codex収受済み"],
    [{ status: "accepted", reportAvailable: true, userReportRead: true, userAchieved: true }, "達成済み・アーカイブ待ち"],
    [{ status: "failed", reportAvailable: true, userReportRead: true, userAchieved: true }, "失敗"],
    [{ status: "cancelled", reportAvailable: true, userReportRead: true, userAchieved: true }, "中止"],
    [{ status: "returned", reportAvailable: true, userReportRead: true, userAchieved: true }, "差し戻し"],
  ];
  assert.deepEqual(
    cases.map(([task]) => context.taskLedgerPrimaryState(task).label),
    cases.map(([, label]) => label),
  );

  const achieved = { status: "completed_unreviewed", reportAvailable: true, userReportRead: true, userAchieved: true };
  assert.equal(context.taskLedgerPrimaryState(achieved).label, "達成済み・アーカイブ待ち");
  assert.equal(context.taskLedgerPrimaryState({ ...achieved, userAchieved: false }).label, "報告あり・成果判定待ち");
  assert.equal(context.taskLedgerPrimaryState({ ...achieved, userAchieved: false, userReportRead: false }).label, "報告あり・成果判定待ち");
});

test("primary state counts use the same composed state as list badges", () => {
  const { context } = loadLedger();
  const text = context.taskLedgerCountsText({}, [
    { status: "running" },
    { status: "stalled" },
    { status: "completed_unreviewed", reportAvailable: true, userReportRead: false },
    { status: "completed_unreviewed", reportAvailable: true, userReportRead: true },
    { status: "completed_unreviewed", reportAvailable: true, userReportRead: true, userAchieved: true },
  ]);
  assert.match(text, /実行中 1/);
  assert.match(text, /停滞 1/);
  assert.match(text, /成果判定待ち 2/);
  assert.match(text, /達成・整理待ち 1/);
  assert.equal(
    context.taskLedgerCountsText({ accepted: 99 }, []),
    "待機中 0 / 実行中 0 / 停滞 0 / 成果判定待ち 0 / 達成・整理待ち 0 / アーカイブ 0 / 失敗 0 / 中止 0 / 差し戻し 0",
  );
});

test("stalled task exposes reason, heartbeat, reconcile, and cancel controls", () => {
  const { context, document } = loadLedger();
  context.taskLedgerDetail = document.createElement("article");
  context.renderTaskLedgerDetail({
    taskId: "task-stalled",
    project: "p",
    file: "project.powan",
    agentId: "agent-stalled",
    status: "stalled",
    instruction: "長時間処理",
    statusReason: "300秒進捗なし",
    heartbeatAt: "2026-07-11T10:00:00.000",
    stalledAt: "2026-07-11T10:05:00.000",
    stallThresholdSeconds: 300,
    stalledRecovery: "heartbeat受信で自動復帰",
  });
  assert.equal(context.taskLedgerDetail.querySelector(".task-status-badge").textContent, "停滞");
  const buttons = context.taskLedgerDetail.querySelectorAll("button").map((button) => button.textContent);
  assert.ok(buttons.includes("再判定"));
  assert.ok(buttons.includes("停止"));
  const sections = context.taskLedgerDetail.querySelectorAll("section");
  assert.ok(sections.some((section) => section.querySelector("h3")?.textContent === "停滞状態"));
});

test("primary state filter maps to server filters and then checks the composed state", () => {
  const { context } = loadLedger();
  context.taskLedgerStatusFilter = { value: "achievement_pending" };
  context.taskLedgerUserAchievementFilter = { value: "all" };
  const pendingQuery = new URLSearchParams(context.taskLedgerBuildQuery());
  assert.equal(pendingQuery.get("status"), "completed_unreviewed,accepted");
  assert.equal(pendingQuery.get("userAchievement"), "unconfirmed");
  assert.equal(context.taskLedgerMatchesPrimaryFilter({
    status: "accepted",
    reportAvailable: true,
    userReportRead: true,
    userAchieved: false,
  }, "achievement_pending"), false);
  assert.equal(context.taskLedgerMatchesPrimaryFilter({
    status: "completed_unreviewed",
    reportAvailable: true,
    userReportRead: false,
    userAchieved: false,
  }, "achievement_pending"), true);

  context.taskLedgerStatusFilter = { value: "achieved" };
  const achievedQuery = new URLSearchParams(context.taskLedgerBuildQuery());
  assert.equal(achievedQuery.get("status"), "all");
  assert.equal(achievedQuery.get("userAchievement"), "achieved");
});

test("achievement updates keep the selected task visible across refresh and uncheck", async () => {
  let serverTask = {
    taskId: "task-keep",
    project: "project",
    file: "project.powan",
    agentId: "agent-keep",
    agentName: "表示維持担当",
    status: "completed_unreviewed",
    instruction: "達成後も表示する",
    reportAvailable: true,
    userReportRead: true,
    codexReportRead: true,
    userAchieved: false,
    updatedAt: "2026-07-11T06:00:00.000",
  };
  const requests = [];
  const fetchImpl = async (url, options = {}) => {
    requests.push({ url, options });
    if (url.endsWith("/tasks/task-keep/user-achievement")) {
      const body = JSON.parse(options.body || "{}");
      serverTask = {
        ...serverTask,
        userAchieved: Boolean(body.achieved),
        updatedAt: body.achieved ? "2026-07-11T06:01:00.000" : "2026-07-11T06:02:00.000",
      };
      return { ok: true, json: async () => ({ task: { ...serverTask } }) };
    }
    if (url.includes("/tasks?") && !url.includes("/reports")) {
      return { ok: true, json: async () => ({ tasks: [{ ...serverTask }], counts: {} }) };
    }
    if (url.endsWith("/tasks/task-keep")) {
      return { ok: true, json: async () => ({ task: { ...serverTask } }) };
    }
    return { ok: true, json: async () => ({ counts: { unread: 0 } }) };
  };
  const { context, document } = loadLedger(fetchImpl);
  context.taskLedgerModal = { hidden: false };
  context.taskLedgerList = document.createElement("div");
  context.taskLedgerDetail = document.createElement("article");
  context.taskLedgerStatus = document.createElement("div");
  context.taskLedgerCounts = document.createElement("div");
  context.taskLedgerStatusFilter = { value: "open" };
  context.taskLedgerUserAchievementFilter = { value: "unconfirmed" };
  context.taskLedgerRows = [{ ...serverTask }];
  context.taskLedgerSelectedTaskId = serverTask.taskId;
  context.renderTaskLedgerList();
  context.taskLedgerList.scrollTop = 88;

  await context.runTaskLedgerAction(serverTask.taskId, "user-achievement", { achieved: true });

  assert.equal(context.taskLedgerStatusFilter.value, "open", "達成後も通常一覧に24時間残す");
  assert.equal(context.taskLedgerUserAchievementFilter.value, "all", "達成を除外する最終結果フィルターを解除する");
  assert.equal(context.taskLedgerSelectedTaskId, serverTask.taskId);
  assert.equal(context.taskLedgerRows.length, 1);
  assert.equal(context.taskLedgerRows[0].userAchieved, true);
  assert.equal(context.taskLedgerList.querySelector("[data-task-id]").dataset.taskId, serverTask.taskId);
  assert.equal(context.taskLedgerList.querySelector("[data-task-id]").classList.contains("selected"), true);
  assert.equal(context.taskLedgerList.scrollTop, 88);
  assert.match(context.taskLedgerStatus.textContent, /表示を「すべて」に切り替えました/);

  await context.refreshTaskLedger({ keepSelection: true });
  assert.equal(context.taskLedgerSelectedTaskId, serverTask.taskId, "自動更新相当の再読込後も選択を維持する");
  assert.equal(context.taskLedgerRows[0].userAchieved, true);

  context.taskLedgerStatusFilter.value = "achieved";
  context.taskLedgerUserAchievementFilter.value = "achieved";
  await context.runTaskLedgerAction(serverTask.taskId, "user-achievement", { achieved: false });
  assert.equal(context.taskLedgerStatusFilter.value, "all", "解除後に達成専用フィルターから追い出さない");
  assert.equal(context.taskLedgerUserAchievementFilter.value, "all");
  assert.equal(context.taskLedgerSelectedTaskId, serverTask.taskId);
  assert.equal(context.taskLedgerRows[0].userAchieved, false);
  assert.equal(requests.filter((request) => request.url.endsWith("/user-achievement")).length, 2);
});

test("global unread badges explain that the count is global", () => {
  const { context, document } = loadLedger();
  context.taskLedgerUnreadBadge = document.createElement("span");
  context.taskLedgerReportsTabBadge = document.createElement("span");

  context.taskReportSetUnreadCount(15, 7);
  assert.equal(context.taskLedgerUnreadBadge.textContent, "ユーザー報告未読 15 / Codex報告未読 7");
  assert.equal(context.taskLedgerReportsTabBadge.textContent, "ユーザー報告未読 15 / Codex報告未読 7");
  assert.equal(context.taskLedgerUnreadBadge.hidden, false);

  context.taskReportSetUnreadCount(0, 0);
  assert.equal(context.taskLedgerUnreadBadge.hidden, true);
  assert.equal(context.taskLedgerReportsTabBadge.hidden, true);
});

test("report detail preserves scroll and focused action when refreshed", () => {
  const { context, document } = loadLedger();
  const detail = document.createElement("article");
  context.taskReportDetail = detail;
  const report = {
    taskId: "report-1",
    agentId: "agent-1",
    agentName: "担当",
    project: "project",
    file: "project.powan",
    instruction: "調査する",
    reportText: "結果",
    userReportRead: false,
    codexReportRead: false,
  };

  context.renderTaskReportDetail(report);
  detail.scrollTop = 180;
  const secondButton = detail.querySelectorAll("button")[1];
  secondButton.focus();
  context.renderTaskReportDetail({ ...report, userReportRead: true }, { preserveState: true });
  assert.equal(detail.scrollTop, 180);
  assert.equal(document.activeElement, detail.querySelectorAll("button")[1]);
});

test("opening an unread report saves read state without accepting the task", async () => {
  const requests = [];
  const fetchImpl = async (url, options = {}) => {
    requests.push({ url, options });
    if (url.includes("/reports/report-1/user-read")) {
      return {
        ok: true,
        json: async () => ({
          status: "read",
          changed: true,
          report: {
            taskId: "report-1",
            agentId: "agent-1",
            agentName: "担当",
            project: "project",
            file: "project.powan",
            instruction: "調査する",
            reportText: "結果",
            userReportRead: true,
            codexReportRead: false,
            status: "completed_unreviewed",
            decision: "",
          },
        }),
      };
    }
    return { ok: true, json: async () => ({ counts: { unread: 0 } }) };
  };
  const { context, document } = loadLedger(fetchImpl);
  context.taskReportList = document.createElement("div");
  context.taskReportDetail = document.createElement("article");
  context.taskReportCounts = document.createElement("div");
  context.taskReportCurrentCounts = { unread: 1, read: 0, all: 1 };
  context.taskReportCurrentCodexCounts = { unread: 1, read: 0, all: 1 };
  context.taskReportRows = [{
    taskId: "report-1",
    agentId: "agent-1",
    agentName: "担当",
    project: "project",
    file: "project.powan",
    instruction: "調査する",
    reportText: "結果",
    userReportRead: false,
    codexReportRead: false,
    status: "completed_unreviewed",
    decision: "",
  }];

  context.selectTaskReport("report-1");
  await new Promise((resolve) => setImmediate(resolve));

  const readRequest = requests.find((request) => request.url === "/api/management/v1/reports/report-1/user-read");
  assert.ok(readRequest, "単一報告のユーザー既読APIが呼ばれる");
  assert.equal(readRequest.options.method, "POST");
  assert.equal(context.taskReportRows[0].userReportRead, true);
  assert.equal(context.taskReportRows[0].codexReportRead, false);
  assert.equal(context.taskReportRows[0].status, "completed_unreviewed");
  assert.equal(context.taskReportRows[0].decision, "");
  assert.equal(context.taskReportCounts.textContent, "ユーザー: 未読 0 / 既読 1 / Codex: 未読 1 / 既読 0 / 対象 1");
});

test("opening task detail marks only the user receipt", async () => {
  const requests = [];
  const task = {
    taskId: "task-detail-1",
    agentId: "agent-1",
    agentName: "担当",
    project: "project",
    file: "project.powan",
    instruction: "詳細を確認する",
    status: "completed_unreviewed",
    reportAvailable: true,
    userReportRead: false,
    codexReportRead: false,
    userAchieved: false,
  };
  const fetchImpl = async (url, options = {}) => {
    requests.push({ url, options });
    if (url === "/api/management/v1/tasks/task-detail-1") {
      return { ok: true, json: async () => ({ task }) };
    }
    if (url === "/api/management/v1/reports/task-detail-1/user-read") {
      return {
        ok: true,
        json: async () => ({ report: { ...task, userReportRead: true, codexReportRead: false } }),
      };
    }
    return {
      ok: true,
      json: async () => ({ globalUserCounts: { unread: 0 }, globalCodexCounts: { unread: 1 } }),
    };
  };
  const { context, document } = loadLedger(fetchImpl);
  context.taskLedgerList = document.createElement("div");
  context.taskLedgerDetail = document.createElement("article");
  context.taskLedgerRows = [task];

  await context.selectTaskLedgerTask(task.taskId);

  const userReadRequest = requests.find((request) => request.url === "/api/management/v1/reports/task-detail-1/user-read");
  assert.ok(userReadRequest, "タスク詳細を開くとユーザー既読APIが呼ばれる");
  assert.equal(context.taskLedgerRows[0].userReportRead, true);
  assert.equal(context.taskLedgerRows[0].codexReportRead, false);
});

test("failed automatic read request leaves the report unread", async () => {
  const fetchImpl = async () => ({
    ok: false,
    status: 500,
    json: async () => ({ detail: "write failed" }),
  });
  const { context, document } = loadLedger(fetchImpl);
  context.taskReportList = document.createElement("div");
  context.taskReportDetail = document.createElement("article");
  context.taskReportRows = [{
    taskId: "report-2",
    agentId: "agent-2",
    agentName: "担当",
    project: "project",
    file: "project.powan",
    instruction: "調査する",
    reportText: "結果",
    userReportRead: false,
    codexReportRead: false,
    status: "completed_unreviewed",
  }];

  context.selectTaskReport("report-2");
  await new Promise((resolve) => setImmediate(resolve));

  assert.equal(context.taskReportRows[0].userReportRead, false);
  assert.equal(context.taskReportRows[0].codexReportRead, false);
});
