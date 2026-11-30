var taskLedgerButton = document.querySelector("#taskLedgerButton");
var taskLedgerUnreadBadge = document.querySelector("#taskLedgerUnreadBadge");
var taskLedgerTasksTab = document.querySelector("#taskLedgerTasksTab");
var taskLedgerReportsTab = document.querySelector("#taskLedgerReportsTab");
var taskLedgerReportsTabBadge = document.querySelector("#taskLedgerReportsTabBadge");
var taskLedgerTasksView = document.querySelector("#taskLedgerTasksView");
var taskLedgerReportsView = document.querySelector("#taskLedgerReportsView");
var taskLedgerModal = document.querySelector("#taskLedgerModal");
var taskLedgerCloseButton = document.querySelector("#taskLedgerCloseButton");
var taskLedgerRefreshButton = document.querySelector("#taskLedgerRefreshButton");
var taskLedgerStatusFilter = document.querySelector("#taskLedgerStatusFilter");
var taskLedgerUserAchievementFilter = document.querySelector("#taskLedgerUserAchievementFilter");
var taskLedgerQueryFilter = document.querySelector("#taskLedgerQueryFilter");
var taskLedgerCurrentProjectFilter = document.querySelector("#taskLedgerCurrentProjectFilter");
var taskLedgerProjectFilter = document.querySelector("#taskLedgerProjectFilter");
var taskLedgerAgentFilter = document.querySelector("#taskLedgerAgentFilter");
var taskLedgerDateFromFilter = document.querySelector("#taskLedgerDateFromFilter");
var taskLedgerDateToFilter = document.querySelector("#taskLedgerDateToFilter");
var taskLedgerArchiveToggleButton = document.querySelector("#taskLedgerArchiveToggleButton");
var taskLedgerArchiveDelay = document.querySelector("#taskLedgerArchiveDelay");
var taskLedgerPagination = document.querySelector("#taskLedgerPagination");
var taskLedgerPreviousPageButton = document.querySelector("#taskLedgerPreviousPageButton");
var taskLedgerNextPageButton = document.querySelector("#taskLedgerNextPageButton");
var taskLedgerPageText = document.querySelector("#taskLedgerPageText");
var taskLedgerCounts = document.querySelector("#taskLedgerCounts");
var taskLedgerStatus = document.querySelector("#taskLedgerStatus");
var taskLedgerList = document.querySelector("#taskLedgerList");
var taskLedgerDetail = document.querySelector("#taskLedgerDetail");
var taskLedgerRows = [];
var taskLedgerSelectedTaskId = "";
var taskLedgerRefreshTimer = null;
var taskLedgerQueryTimer = null;
var taskLedgerActiveView = "tasks";
var taskLedgerArchiveView = "active";
var taskLedgerPage = 1;
var taskLedgerPageCount = 0;
var taskLedgerArchiveCount = 0;
var taskLedgerNormalStatusFilter = taskLedgerStatusFilter?.value || "open";
var taskLedgerNormalUserAchievementFilter = taskLedgerUserAchievementFilter?.value || "all";
var taskLedgerRefreshGeneration = 0;
var taskReportReadFilter = document.querySelector("#taskReportReadFilter");
var taskReportIssuerFilter = document.querySelector("#taskReportIssuerFilter");
var taskReportProjectFilter = document.querySelector("#taskReportProjectFilter");
var taskReportStatusFilter = document.querySelector("#taskReportStatusFilter");
var taskReportQueryFilter = document.querySelector("#taskReportQueryFilter");
var taskReportMarkSelectedButton = document.querySelector("#taskReportMarkSelectedButton");
var taskReportMarkVisibleButton = document.querySelector("#taskReportMarkVisibleButton");
var taskReportCounts = document.querySelector("#taskReportCounts");
var taskReportStatus = document.querySelector("#taskReportStatus");
var taskReportList = document.querySelector("#taskReportList");
var taskReportDetail = document.querySelector("#taskReportDetail");
var taskReportRows = [];
var taskReportSelectedTaskId = "";
var taskReportCheckedTaskIds = new Set();
var taskReportQueryTimer = null;
var taskReportBadgeTimer = null;
var taskLedgerListSignature = "";
var taskLedgerDetailSignature = "";
var taskLedgerRenderedTaskId = "";
var taskReportListSignature = "";
var taskReportDetailSignature = "";
var taskReportRenderedTaskId = "";
var taskReportCurrentCounts = { unread: 0, read: 0, all: 0 };
var taskReportCurrentCodexCounts = { unread: 0, read: 0, all: 0 };
var taskReportReadPendingTaskIds = new Set();
var taskReportReadFailedTaskIds = new Set();

const TASK_LEDGER_STATUS_LABELS = {
  queued: "指示待ち",
  running: "実行中",
  stalled: "停滞",
  completed_unreviewed: "成果判定待ち",
  failed: "失敗",
  cancelled: "中止",
  accepted: "収受済み",
  returned: "差し戻し",
};

const TASK_LEDGER_FINAL_REPORT_STATUSES = new Set(["completed_unreviewed", "accepted"]);

function taskLedgerElement(tag, className = "", text = "") {
  const element = document.createElement(tag);
  if (className) {
    element.className = className;
  }
  if (text !== "") {
    element.textContent = String(text);
  }
  return element;
}

function taskLedgerStatusLabel(status) {
  return TASK_LEDGER_STATUS_LABELS[String(status || "")] || String(status || "不明");
}

function taskLedgerPrimaryState(task) {
  const status = String(task?.status || "");
  if (task?.archivedAt) {
    return { key: "archived", label: "アーカイブ済み", className: "archived" };
  }
  if (status === "failed") {
    return { key: "failed", label: "失敗", className: "failed" };
  }
  if (status === "cancelled") {
    return { key: "cancelled", label: "中止", className: "cancelled" };
  }
  if (status === "returned") {
    return { key: "returned", label: "差し戻し", className: "returned" };
  }
  if (status === "queued") {
    return { key: "queued", label: "待機中", className: "queued" };
  }
  if (status === "running") {
    return { key: "running", label: "作業中", className: "running" };
  }
  if (status === "stalled") {
    return { key: "stalled", label: "停滞", className: "stalled" };
  }
  if (task?.userAchieved) {
    return { key: "archive_wait", label: "達成済み・アーカイブ待ち", className: "archive_wait" };
  }
  if (status === "accepted") {
    return { key: "accepted", label: "Codex収受済み", className: "accepted" };
  }
  if (status === "completed_unreviewed" && task?.reportAvailable) {
    return { key: "achievement_pending", label: "報告あり・成果判定待ち", className: "achievement_pending" };
  }
  return { key: status || "unknown", label: taskLedgerStatusLabel(status), className: status || "unknown" };
}

function taskLedgerFormatTime(value) {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return new Intl.DateTimeFormat("ja-JP", {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(date);
}

function taskLedgerSetStatus(text, error = false) {
  if (!taskLedgerStatus) {
    return;
  }
  taskLedgerStatus.textContent = text || "";
  taskLedgerStatus.classList.toggle("error", Boolean(error));
}

function taskLedgerCountsText(counts = {}, tasks = []) {
  const primaryCounts = {};
  for (const task of Array.isArray(tasks) ? tasks : []) {
    const key = taskLedgerPrimaryState(task).key;
    primaryCounts[key] = (primaryCounts[key] || 0) + 1;
  }
  return [
    `待機中 ${primaryCounts.queued || 0}`,
    `実行中 ${primaryCounts.running || 0}`,
    `停滞 ${primaryCounts.stalled || 0}`,
    `成果判定待ち ${primaryCounts.achievement_pending || 0}`,
    `達成・整理待ち ${primaryCounts.archive_wait || 0}`,
    `アーカイブ ${primaryCounts.archived || 0}`,
    `失敗 ${primaryCounts.failed || 0}`,
    `中止 ${primaryCounts.cancelled || 0}`,
    `差し戻し ${primaryCounts.returned || 0}`,
  ].join(" / ");
}

function taskLedgerBuildQuery() {
  const primaryFilter = taskLedgerStatusFilter?.value || "open";
  let status = "open";
  let userAchievement = taskLedgerUserAchievementFilter?.value || "all";
  if (primaryFilter === "active") {
    status = "running,stalled,queued";
  } else if (primaryFilter === "stalled") {
    status = "stalled";
  } else if (primaryFilter === "achievement_pending") {
    status = "completed_unreviewed,accepted";
    if (userAchievement === "all") {
      userAchievement = "unconfirmed";
    }
  } else if (primaryFilter === "achieved") {
    status = "all";
    if (userAchievement === "all") {
      userAchievement = "achieved";
    }
  } else if (primaryFilter === "terminal_problem") {
    status = "failed,cancelled,returned";
  } else if (primaryFilter === "all") {
    status = "all";
  }
  const params = new URLSearchParams({
    status,
    userAchievement,
    view: taskLedgerArchiveView,
    page: String(taskLedgerPage),
    limit: "100",
    query: taskLedgerQueryFilter?.value?.trim() || "",
    agentId: taskLedgerAgentFilter?.value?.trim() || "",
    dateFrom: taskLedgerDateFromFilter?.value || "",
    dateTo: taskLedgerDateToFilter?.value ? `${taskLedgerDateToFilter.value}T23:59:59.999` : "",
  });
  const projectFilter = taskLedgerCurrentProjectFilter?.checked && projectName
    ? projectName
    : (taskLedgerProjectFilter?.value?.trim() || "");
  if (projectFilter) {
    params.set("project", projectFilter);
  }
  return params.toString();
}

function taskLedgerSetArchiveView(nextView) {
  const cleanView = nextView === "archive" ? "archive" : "active";
  if (cleanView === taskLedgerArchiveView) {
    return;
  }
  if (cleanView === "archive") {
    taskLedgerNormalStatusFilter = taskLedgerStatusFilter?.value || "open";
    taskLedgerNormalUserAchievementFilter = taskLedgerUserAchievementFilter?.value || "all";
    if (taskLedgerStatusFilter) {
      taskLedgerStatusFilter.value = "all";
    }
    if (taskLedgerUserAchievementFilter) {
      taskLedgerUserAchievementFilter.value = "all";
    }
  } else {
    if (taskLedgerStatusFilter) {
      taskLedgerStatusFilter.value = taskLedgerNormalStatusFilter || "open";
    }
    if (taskLedgerUserAchievementFilter) {
      taskLedgerUserAchievementFilter.value = taskLedgerNormalUserAchievementFilter || "all";
    }
  }
  taskLedgerArchiveView = cleanView;
  taskLedgerPage = 1;
  taskLedgerRefreshGeneration += 1;
  taskLedgerRows = [];
  taskLedgerSelectedTaskId = "";
  taskLedgerListSignature = "";
  renderTaskLedgerList();
  if (taskLedgerDetail) {
    taskLedgerDetail.replaceChildren(taskLedgerElement("div", "task-ledger-empty", "読み込み中..."));
    taskLedgerRenderedTaskId = "";
    taskLedgerDetailSignature = "";
  }
}

function taskLedgerMatchesPrimaryFilter(task, filterValue) {
  const primaryKey = taskLedgerPrimaryState(task).key;
  if (filterValue === "active") {
    return primaryKey === "queued" || primaryKey === "running";
  }
  if (filterValue === "achievement_pending") {
    return primaryKey === "achievement_pending";
  }
  if (filterValue === "achieved") {
    return ["archive_wait", "archived"].includes(primaryKey);
  }
  if (filterValue === "terminal_problem") {
    return ["failed", "cancelled", "returned"].includes(primaryKey);
  }
  if (filterValue === "open") {
    return primaryKey !== "archived";
  }
  return true;
}

function taskLedgerMatchesUserAchievementFilter(task, filterValue) {
  if (filterValue === "achieved") {
    return Boolean(task?.userAchieved);
  }
  if (filterValue === "unconfirmed") {
    return !task?.userAchieved;
  }
  return true;
}

function taskLedgerKeepUserAchievementResultVisible(task, action) {
  if (action !== "user-achievement" || !task) {
    return false;
  }
  let filterChanged = false;
  const primaryFilter = taskLedgerStatusFilter?.value || "open";
  if (!taskLedgerMatchesPrimaryFilter(task, primaryFilter) && taskLedgerStatusFilter) {
    taskLedgerStatusFilter.value = "all";
    filterChanged = true;
  }
  const achievementFilter = taskLedgerUserAchievementFilter?.value || "all";
  if (!taskLedgerMatchesUserAchievementFilter(task, achievementFilter) && taskLedgerUserAchievementFilter) {
    taskLedgerUserAchievementFilter.value = "all";
    filterChanged = true;
  }
  return filterChanged;
}

async function taskLedgerRequest(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({ detail: `HTTP ${response.status}` }));
  if (!response.ok) {
    throw new Error(data.detail || `HTTP ${response.status}`);
  }
  return data;
}

function taskLedgerDataSignature(value) {
  try {
    return JSON.stringify(value);
  } catch (_error) {
    return String(value ?? "");
  }
}

function taskLedgerCaptureListState(container) {
  if (!container) {
    return null;
  }
  const active = document.activeElement;
  const focusedRow = active && container.contains(active) ? active.closest("[data-task-id]") : null;
  return {
    scrollTop: container.scrollTop,
    focusedTaskId: focusedRow?.dataset.taskId || "",
    focusedControl: active?.classList?.contains("task-report-select")
      ? "report-checkbox"
      : active?.classList?.contains("task-row-achievement-check")
        ? "achievement-checkbox"
        : active?.classList?.contains("task-row-restore-button")
          ? "restore"
          : "row",
  };
}

function taskLedgerRestoreListState(container, state) {
  if (!container || !state) {
    return;
  }
  container.scrollTop = state.scrollTop;
  if (!state.focusedTaskId) {
    return;
  }
  const row = [...container.querySelectorAll("[data-task-id]")]
    .find((item) => item.dataset.taskId === state.focusedTaskId);
  const target = state.focusedControl === "report-checkbox"
    ? row?.querySelector(".task-report-select")
    : state.focusedControl === "achievement-checkbox"
      ? row?.querySelector(".task-row-achievement-check")
      : state.focusedControl === "restore"
        ? row?.querySelector(".task-row-restore-button")
        : row;
  target?.focus({ preventScroll: true });
  container.scrollTop = state.scrollTop;
}

function taskLedgerCaptureDetailState(container) {
  if (!container) {
    return null;
  }
  const active = document.activeElement;
  const focusable = [...container.querySelectorAll("button, input, textarea, select, summary")];
  const controls = [...container.querySelectorAll("input, textarea, select")].map((control) => {
    const state = {
      value: control.value,
      checked: Boolean(control.checked),
      selectionStart: null,
      selectionEnd: null,
      selectionDirection: null,
    };
    try {
      state.selectionStart = control.selectionStart;
      state.selectionEnd = control.selectionEnd;
      state.selectionDirection = control.selectionDirection;
    } catch (_error) {
      // selectionStartを持たない入力種別は値とcheckedだけを保持する。
    }
    return state;
  });
  return {
    scrollTop: container.scrollTop,
    detailsOpen: [...container.querySelectorAll("details")].map((details) => details.open),
    controls,
    focusIndex: active && container.contains(active) ? focusable.indexOf(active) : -1,
  };
}

function taskLedgerRestoreDetailState(container, state) {
  if (!container || !state) {
    return;
  }
  [...container.querySelectorAll("details")].forEach((details, index) => {
    if (index < state.detailsOpen.length) {
      details.open = state.detailsOpen[index];
    }
  });
  [...container.querySelectorAll("input, textarea, select")].forEach((control, index) => {
    const saved = state.controls[index];
    if (!saved) {
      return;
    }
    control.value = saved.value;
    if ("checked" in control) {
      control.checked = saved.checked;
    }
    if (saved.selectionStart !== null) {
      try {
        control.setSelectionRange(saved.selectionStart, saved.selectionEnd, saved.selectionDirection || "none");
      } catch (_error) {
        // selection API非対応の入力種別では復元不要。
      }
    }
  });
  container.scrollTop = state.scrollTop;
  if (state.focusIndex >= 0) {
    const focusable = [...container.querySelectorAll("button, input, textarea, select, summary")];
    focusable[state.focusIndex]?.focus({ preventScroll: true });
    container.scrollTop = state.scrollTop;
  }
}

function taskLedgerUpdateSelectedRow(container, selectedTaskId) {
  if (!container) {
    return;
  }
  for (const row of container.querySelectorAll("[data-task-id]")) {
    row.classList.toggle("selected", row.dataset.taskId === selectedTaskId);
  }
}

function taskReportSetStatus(text, error = false) {
  if (!taskReportStatus) {
    return;
  }
  taskReportStatus.textContent = text || "";
  taskReportStatus.classList.toggle("error", Boolean(error));
}

function taskReportSetUnreadCount(userCount, codexCount = 0) {
  const userValue = Math.max(0, Number(userCount || 0));
  const codexValue = Math.max(0, Number(codexCount || 0));
  const userDisplay = userValue > 999 ? "999+" : String(userValue);
  const codexDisplay = codexValue > 999 ? "999+" : String(codexValue);
  const label = `ユーザー報告未読 ${userDisplay} / Codex報告未読 ${codexDisplay}`;
  if (taskLedgerUnreadBadge) {
    taskLedgerUnreadBadge.textContent = label;
    taskLedgerUnreadBadge.hidden = userValue <= 0 && codexValue <= 0;
  }
  if (taskLedgerReportsTabBadge) {
    taskLedgerReportsTabBadge.textContent = label;
    taskLedgerReportsTabBadge.hidden = userValue <= 0 && codexValue <= 0;
  }
}

async function refreshTaskReportBadge() {
  try {
    const data = await taskLedgerRequest("/api/management/v1/reports?read=all&readScope=user&status=all&limit=1");
    taskReportSetUnreadCount(data.globalUserCounts?.unread || 0, data.globalCodexCounts?.unread || 0);
  } catch (_error) {
    // Python側APIの再起動前でもCanvas本体の操作を妨げない。
  }
}

function taskLedgerSwitchView(view) {
  taskLedgerActiveView = view === "reports" ? "reports" : "tasks";
  const reportsActive = taskLedgerActiveView === "reports";
  if (taskLedgerTasksView) {
    taskLedgerTasksView.hidden = reportsActive;
  }
  if (taskLedgerReportsView) {
    taskLedgerReportsView.hidden = !reportsActive;
  }
  taskLedgerTasksTab?.classList.toggle("selected", !reportsActive);
  taskLedgerReportsTab?.classList.toggle("selected", reportsActive);
  if (reportsActive) {
    refreshTaskReports({ keepSelection: true });
  } else {
    refreshTaskLedger({ keepSelection: true });
  }
}

function taskReportCountsText(userCounts = {}, codexCounts = {}) {
  return [
    `ユーザー: 未読 ${userCounts.unread || 0} / 既読 ${userCounts.read || 0}`,
    `Codex: 未読 ${codexCounts.unread || 0} / 既読 ${codexCounts.read || 0}`,
    `対象 ${userCounts.all || 0}`,
  ].join(" / ");
}

function taskReportBuildQuery() {
  const params = new URLSearchParams({
    read: taskReportReadFilter?.value || "unread",
    readScope: "user",
    status: taskReportStatusFilter?.value || "all",
    query: taskReportQueryFilter?.value?.trim() || "",
    limit: "300",
  });
  if (taskReportIssuerFilter?.value) {
    params.set("issuerThreadId", taskReportIssuerFilter.value);
  }
  if (taskReportProjectFilter?.value) {
    params.set("project", taskReportProjectFilter.value);
  }
  return params.toString();
}

function taskReportFillSelect(select, rows, valueKey, labelBuilder) {
  if (!select) {
    return;
  }
  const current = select.value;
  const options = (rows || []).map((row) => ({
    value: String(row?.[valueKey] || ""),
    label: labelBuilder(row),
  })).filter((option) => option.value);
  const currentOptions = [...select.options].slice(1).map((option) => ({
    value: option.value,
    label: option.textContent,
  }));
  if (taskLedgerDataSignature(currentOptions) === taskLedgerDataSignature(options)) {
    return;
  }
  const focused = document.activeElement === select;
  const first = select.options[0]?.cloneNode(true) || taskLedgerElement("option", "", "すべて");
  select.replaceChildren(first);
  for (const item of options) {
    const option = document.createElement("option");
    option.value = item.value;
    option.textContent = item.label;
    select.appendChild(option);
  }
  if ([...select.options].some((option) => option.value === current)) {
    select.value = current;
  }
  if (focused) {
    select.focus({ preventScroll: true });
  }
}

function renderTaskReportList() {
  if (!taskReportList) {
    return;
  }
  const signature = taskLedgerDataSignature(taskReportRows);
  if (signature === taskReportListSignature) {
    taskLedgerUpdateSelectedRow(taskReportList, taskReportSelectedTaskId);
    return;
  }
  const state = taskLedgerCaptureListState(taskReportList);
  taskReportList.replaceChildren();
  if (!taskReportRows.length) {
    taskReportList.appendChild(taskLedgerElement("div", "task-ledger-empty", "該当する報告はありません。"));
    taskReportListSignature = signature;
    taskLedgerRestoreListState(taskReportList, state);
    return;
  }
  for (const report of taskReportRows) {
    const failedReport = taskReportIsFailed(report);
    const row = taskLedgerElement(
      "div",
      `task-ledger-row ${failedReport ? "report-failed" : report.userReportRead ? "report-read" : "report-unread"}`,
    );
    row.tabIndex = 0;
    row.setAttribute("role", "button");
    row.dataset.taskId = report.taskId;
    row.classList.toggle("selected", report.taskId === taskReportSelectedTaskId);

    const checkbox = document.createElement("input");
    checkbox.type = "checkbox";
    checkbox.className = "task-report-select";
    checkbox.checked = taskReportCheckedTaskIds.has(report.taskId);
    checkbox.setAttribute("aria-label", `${report.agentName || report.agentId}の報告を選択`);
    checkbox.addEventListener("click", (event) => event.stopPropagation());
    checkbox.addEventListener("change", () => {
      if (checkbox.checked) {
        taskReportCheckedTaskIds.add(report.taskId);
      } else {
        taskReportCheckedTaskIds.delete(report.taskId);
      }
    });

    const main = taskLedgerElement("span", "task-ledger-row-main");
    main.appendChild(taskLedgerElement(
      "div",
      "task-ledger-row-title",
      `${failedReport ? "失敗 / " : ""}${report.project} / ${report.agentName || report.agentId}`,
    ));
    main.appendChild(taskLedgerElement("div", "task-ledger-row-instruction", report.instructionPreview || report.instruction || "（指示本文なし）"));
    main.appendChild(taskLedgerElement("div", "task-ledger-row-response", report.reportSummary || report.reportError || "（報告本文なし）"));
    main.appendChild(taskLedgerElement(
      "div",
      "task-ledger-row-meta",
      `${report.issuerLabel || "発行者不明"} / ユーザー: 報告${report.userReportRead ? "既読" : "未読"} / Codex: 報告${report.codexReportRead ? "既読" : "未読"} / ${report.taskId}`,
    ));
    const time = taskLedgerElement("span", "task-ledger-row-time", taskLedgerFormatTime(report.reportUpdatedAt));
    row.append(checkbox, main, time);
    row.addEventListener("click", () => selectTaskReport(report.taskId));
    row.addEventListener("dblclick", () => openTaskLedgerConversation(report));
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectTaskReport(report.taskId);
      }
    });
    taskReportList.appendChild(row);
  }
  taskReportListSignature = signature;
  taskLedgerRestoreListState(taskReportList, state);
}

function renderTaskReportDetail(report, { preserveState = false } = {}) {
  if (!taskReportDetail) {
    return;
  }
  const signature = taskLedgerDataSignature(report);
  const sameReport = taskReportRenderedTaskId === report.taskId;
  if (sameReport && signature === taskReportDetailSignature) {
    return;
  }
  const state = preserveState && sameReport ? taskLedgerCaptureDetailState(taskReportDetail) : null;
  taskReportDetail.replaceChildren();
  const head = taskLedgerElement("div", "task-ledger-detail-head");
  const heading = taskLedgerElement("div");
  heading.appendChild(taskLedgerElement("h2", "", report.agentName || report.agentId));
  heading.appendChild(taskLedgerElement("div", "task-ledger-detail-meta", `${report.project} / ${report.file} / ${report.taskId}`));
  const failedReport = taskReportIsFailed(report);
  const receiptBadges = taskLedgerElement("div", "task-ledger-row-badges");
  receiptBadges.append(
    taskLedgerElement(
      "span",
      `task-report-state-badge ${failedReport ? "failed" : report.userReportRead ? "read" : "unread"}`,
      failedReport ? "失敗" : `ユーザー: 報告${report.userReportRead ? "既読" : "未読"}`,
    ),
    taskLedgerElement(
      "span",
      `task-report-state-badge ${failedReport ? "failed" : report.codexReportRead ? "read" : "unread"}`,
      failedReport ? "未読対象外" : `Codex: 報告${report.codexReportRead ? "既読" : "未読"}`,
    ),
  );
  head.append(
    heading,
    receiptBadges,
  );
  taskReportDetail.appendChild(head);
  taskReportDetail.appendChild(taskLedgerSection("指示", report.instruction));
  taskReportDetail.appendChild(taskLedgerSection("報告結果", report.reportText || "（本文なし）"));
  if (report.reportError) {
    taskReportDetail.appendChild(taskLedgerSection("エラー", report.reportError, "error"));
  }
  const meta = [
    `発行者: ${report.issuerLabel || "不明"} ${report.issuerThreadId ? `(${report.issuerThreadId})` : ""}`,
    `終了: ${taskLedgerFormatTime(report.reportCompletedAt || report.completedAt)}`,
    `報告更新: ${taskLedgerFormatTime(report.reportUpdatedAt)}`,
    `判定: ${report.decision || "未判定"}${report.decisionReason ? ` / ${report.decisionReason}` : ""}`,
    failedReport
      ? "ユーザー報告確認: 失敗状態のため未読対象外"
      : report.userReportRead
      ? `ユーザー報告確認: 既読 / ${taskLedgerFormatTime(report.userReportReadAt)} / ${report.userReportReadBy || "Canvasユーザー"}`
      : "ユーザー報告確認: 未読",
    failedReport
      ? "Codex報告確認: 失敗状態のため未読対象外"
      : report.codexReportRead
      ? `Codex報告確認: 既読 / ${taskLedgerFormatTime(report.codexReportReadAt)} / ${report.codexReportReadBy || "不明"} / ${report.codexReportReadThreadId || "スレッド不明"}`
      : "Codex報告確認: 未読",
  ].join("\n");
  taskReportDetail.appendChild(taskLedgerSection("報告情報", meta));
  const actions = taskLedgerElement("div", "task-ledger-actions");
  actions.appendChild(taskLedgerActionButton("会話へ移動", () => openTaskLedgerConversation(report)));
  if (!failedReport) {
    actions.appendChild(taskLedgerActionButton(
      "ユーザー側を報告既読にする",
      () => markTaskReportsRead([report.taskId]),
      Boolean(report.userReportRead),
    ));
  }
  taskReportDetail.appendChild(actions);
  taskReportRenderedTaskId = report.taskId;
  taskReportDetailSignature = signature;
  taskLedgerRestoreDetailState(taskReportDetail, state);
}

function taskReportApplyReadResult(report) {
  if (!report?.taskId) {
    return;
  }
  const index = taskReportRows.findIndex((item) => item.taskId === report.taskId);
  const previous = index >= 0 ? taskReportRows[index] : null;
  if (index >= 0) {
    taskReportRows[index] = { ...previous, ...report };
  }
  if (previous && !previous.userReportRead && report.userReportRead) {
    taskReportCurrentCounts = {
      ...taskReportCurrentCounts,
      unread: Math.max(0, Number(taskReportCurrentCounts.unread || 0) - 1),
      read: Number(taskReportCurrentCounts.read || 0) + 1,
    };
    if (taskReportCounts) {
      taskReportCounts.textContent = taskReportCountsText(taskReportCurrentCounts, taskReportCurrentCodexCounts);
    }
  }
  renderTaskReportList();
  if (taskReportSelectedTaskId === report.taskId) {
    renderTaskReportDetail(taskReportRows[index] || report, { preserveState: true });
  }
}

async function markTaskReportReadOnOpen(report, { retry = false } = {}) {
  if (!report?.taskId || report.userReportRead || taskReportReadPendingTaskIds.has(report.taskId)) {
    return;
  }
  if (taskReportReadFailedTaskIds.has(report.taskId) && !retry) {
    return;
  }
  if (retry) {
    taskReportReadFailedTaskIds.delete(report.taskId);
  }
  taskReportReadPendingTaskIds.add(report.taskId);
  try {
    const data = await taskLedgerRequest(`/api/management/v1/reports/${encodeURIComponent(report.taskId)}/user-read`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ readerLabel: "Canvasユーザー" }),
    });
    if (!data.report?.userReportRead) {
      throw new Error("ユーザー側の報告既読状態を確認できませんでした");
    }
    taskReportReadFailedTaskIds.delete(report.taskId);
    taskReportApplyReadResult(data.report);
    await refreshTaskReportBadge();
    taskReportSetStatus("報告を開いたためユーザー側を報告既読にしました。Codex側の報告確認と最終結果は変更していません。");
  } catch (error) {
    taskReportReadFailedTaskIds.add(report.taskId);
    taskReportSetStatus(`報告は表示しましたが、既読の保存に失敗しました: ${error.message}`, true);
  } finally {
    taskReportReadPendingTaskIds.delete(report.taskId);
  }
}

async function markTaskLedgerUserReadOnOpen(task) {
  if (
    !task?.taskId
    || !task.reportAvailable
    || taskReportIsFailed(task)
    || task.userReportRead
    || taskReportReadPendingTaskIds.has(task.taskId)
  ) {
    return task;
  }
  taskReportReadPendingTaskIds.add(task.taskId);
  try {
    const data = await taskLedgerRequest(`/api/management/v1/reports/${encodeURIComponent(task.taskId)}/user-read`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ readerLabel: "Canvasユーザー" }),
    });
    if (!data.report?.userReportRead) {
      throw new Error("ユーザー側の報告既読状態を確認できませんでした");
    }
    const index = taskLedgerRows.findIndex((item) => item.taskId === task.taskId);
    const updatedTask = index >= 0 ? { ...taskLedgerRows[index], ...data.report } : { ...task, ...data.report };
    if (index >= 0) {
      taskLedgerRows[index] = updatedTask;
      taskLedgerListSignature = "";
      renderTaskLedgerList();
    }
    if (taskLedgerSelectedTaskId === task.taskId) {
      renderTaskLedgerDetail(updatedTask, { preserveState: true });
    }
    await refreshTaskReportBadge();
    return updatedTask;
  } catch (error) {
    taskLedgerSetStatus(`報告は表示しましたが、ユーザー側の報告既読保存に失敗しました: ${error.message}`, true);
    return task;
  } finally {
    taskReportReadPendingTaskIds.delete(task.taskId);
  }
}

function selectTaskReport(taskId) {
  const sameReport = taskReportSelectedTaskId === taskId;
  taskReportSelectedTaskId = taskId;
  taskLedgerUpdateSelectedRow(taskReportList, taskId);
  const report = taskReportRows.find((item) => item.taskId === taskId);
  if (report) {
    renderTaskReportDetail(report, { preserveState: sameReport });
    void markTaskReportReadOnOpen(report, { retry: true });
  }
}

async function refreshTaskReports({ keepSelection = true } = {}) {
  if (!taskLedgerModal || taskLedgerModal.hidden || taskLedgerActiveView !== "reports") {
    return;
  }
  taskReportSetStatus("更新中...");
  try {
    const data = await taskLedgerRequest(`/api/management/v1/reports?${taskReportBuildQuery()}`);
    taskReportRows = Array.isArray(data.reports) ? data.reports : [];
    taskReportCurrentCounts = { unread: 0, read: 0, all: 0, ...(data.userCounts || data.counts || {}) };
    taskReportCurrentCodexCounts = { unread: 0, read: 0, all: 0, ...(data.codexCounts || {}) };
    const visibleTaskIds = new Set(taskReportRows.map((report) => report.taskId));
    taskReportCheckedTaskIds = new Set([...taskReportCheckedTaskIds].filter((taskId) => visibleTaskIds.has(taskId)));
    taskReportCounts.textContent = taskReportCountsText(taskReportCurrentCounts, taskReportCurrentCodexCounts);
    taskReportSetUnreadCount(data.globalUserCounts?.unread || 0, data.globalCodexCounts?.unread || 0);
    taskReportFillSelect(taskReportIssuerFilter, data.facets?.issuers || [], "threadId", (item) => `${item.label} (${item.count})`);
    taskReportFillSelect(taskReportProjectFilter, data.facets?.projects || [], "project", (item) => `${item.project} (${item.count})`);
    if (!keepSelection || !taskReportRows.some((report) => report.taskId === taskReportSelectedTaskId)) {
      taskReportSelectedTaskId = taskReportRows[0]?.taskId || "";
    }
    renderTaskReportList();
    if (taskReportSelectedTaskId) {
      const report = taskReportRows.find((item) => item.taskId === taskReportSelectedTaskId);
      if (report) {
        renderTaskReportDetail(report, { preserveState: true });
        void markTaskReportReadOnOpen(report);
      }
    } else if (taskReportDetail) {
      taskReportDetail.replaceChildren(taskLedgerElement("div", "task-ledger-empty", "該当する報告はありません。"));
      taskReportRenderedTaskId = "";
      taskReportDetailSignature = "";
    }
    taskReportSetStatus(`${data.matchedCount || 0}件中 ${data.count || 0}件を表示`);
  } catch (error) {
    taskReportSetStatus(`報告受信箱を取得できません: ${error.message}`, true);
  }
}

async function markTaskReportsRead(taskIds) {
  const ids = [...new Set((taskIds || []).filter(Boolean))];
  if (!ids.length) {
    taskReportSetStatus("既読にする報告を選んでください。", true);
    return;
  }
  taskReportSetStatus("既読を保存中...");
  try {
    const data = await taskLedgerRequest("/api/management/v1/reports/user-read", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ taskIds: ids, readerLabel: "Canvasユーザー" }),
    });
    for (const taskId of ids) {
      taskReportCheckedTaskIds.delete(taskId);
    }
    await refreshTaskReports({ keepSelection: true });
    await refreshTaskReportBadge();
    taskReportSetStatus(`${data.changedCount || 0}件をユーザー側の報告既読にしました。Codex側の報告確認と最終結果は変更していません。`);
  } catch (error) {
    taskReportSetStatus(`既読の保存に失敗しました: ${error.message}`, true);
  }
}

function renderTaskLedgerList() {
  if (!taskLedgerList) {
    return;
  }
  const signature = taskLedgerDataSignature(taskLedgerRows);
  if (signature === taskLedgerListSignature) {
    taskLedgerUpdateSelectedRow(taskLedgerList, taskLedgerSelectedTaskId);
    return;
  }
  const state = taskLedgerCaptureListState(taskLedgerList);
  taskLedgerList.replaceChildren();
  if (!taskLedgerRows.length) {
    taskLedgerList.appendChild(taskLedgerElement("div", "task-ledger-empty", "該当する指示はありません。"));
    taskLedgerListSignature = signature;
    taskLedgerRestoreListState(taskLedgerList, state);
    return;
  }
  for (const task of taskLedgerRows) {
    const row = taskLedgerElement("div", "task-ledger-row");
    row.role = "button";
    row.tabIndex = 0;
    row.dataset.taskId = task.taskId;
    row.classList.toggle("selected", task.taskId === taskLedgerSelectedTaskId);
    row.classList.toggle("archive-wait", Boolean(task.userAchieved && !task.archivedAt));
    row.classList.toggle("archived", Boolean(task.archivedAt));

    const achievementLabel = taskLedgerElement("label", "task-row-achievement-control");
    const confirmTerminal = ["failed", "cancelled"].includes(task.status);
    achievementLabel.title = confirmTerminal ? "確認済みにしてアーカイブへ移す（実行結果は変更しません）" : task.userAchievementDisabledReason || (task.userAchieved ? "達成を解除" : "ユーザー達成として確定");
    const achievementCheckbox = taskLedgerElement("input", "task-row-achievement-check");
    achievementCheckbox.type = "checkbox";
    achievementCheckbox.checked = confirmTerminal ? Boolean(task.userAcknowledged) : Boolean(task.userAchieved);
    achievementCheckbox.disabled = confirmTerminal ? Boolean(task.archivedAt) : !task.userAchievementEligible;
    achievementCheckbox.setAttribute("aria-label", confirmTerminal ? "確認済みにしてアーカイブ" : task.userAchieved ? "ユーザー達成を解除" : "ユーザー達成として確定");
    achievementCheckbox.addEventListener("click", (event) => event.stopPropagation());
    achievementCheckbox.addEventListener("change", (event) => {
      event.stopPropagation();
      if (confirmTerminal) {
        runTaskLedgerAction(task.taskId, "acknowledgement", {actorLabel: "Canvasユーザー"});
        return;
      }
      runTaskLedgerAction(task.taskId, "user-achievement", {
        achieved: achievementCheckbox.checked,
        actorLabel: "Canvasユーザー",
      });
    });
    achievementLabel.addEventListener("click", (event) => event.stopPropagation());
    achievementLabel.append(achievementCheckbox, taskLedgerElement("span", "task-row-achievement-label", confirmTerminal ? "確認" : "達成"));

    const badges = taskLedgerElement("span", "task-ledger-row-badges");
    const primaryState = taskLedgerPrimaryState(task);
    badges.appendChild(taskLedgerElement("span", `task-status-badge ${primaryState.className}`, primaryState.label));
    for (const reportState of taskLedgerReportStates(task)) {
      badges.appendChild(taskLedgerElement("span", `task-report-state-badge ${reportState.className}`, reportState.label));
    }
    const main = taskLedgerElement("span", "task-ledger-row-main");
    main.appendChild(taskLedgerElement("div", "task-ledger-row-title", `${task.project} / ${task.agentName || task.agentId}`));
    main.appendChild(taskLedgerElement("div", "task-ledger-row-instruction", task.instructionPreview || task.instruction || "（指示本文なし）"));
    if (task.responseSummary || task.errorText) {
      main.appendChild(taskLedgerElement("div", "task-ledger-row-response", task.errorText || task.responseSummary));
    }
    main.appendChild(taskLedgerElement("div", "task-ledger-row-meta", `${task.file} / ${task.taskId}`));
    const time = taskLedgerElement("span", "task-ledger-row-time", taskLedgerFormatTime(task.archivedAt || task.updatedAt));
    row.append(achievementLabel, badges, main, time);
    if (task.archivedAt) {
      const restoreButton = taskLedgerActionButton("通常一覧へ戻す", (event) => {
        event?.stopPropagation?.();
        runTaskLedgerAction(task.taskId, "restore", { actorLabel: "Canvasユーザー" });
      });
      restoreButton.classList.add("task-row-restore-button");
      restoreButton.addEventListener("click", (event) => event.stopPropagation());
      row.appendChild(restoreButton);
    }
    row.addEventListener("click", () => selectTaskLedgerTask(task.taskId));
    row.addEventListener("dblclick", () => openTaskLedgerConversation(task));
    row.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        selectTaskLedgerTask(task.taskId);
      }
    });
    taskLedgerList.appendChild(row);
  }
  taskLedgerListSignature = signature;
  taskLedgerRestoreListState(taskLedgerList, state);
}

function taskLedgerReportStates(task) {
  if (!task?.reportAvailable) {
    return [];
  }
  if (taskReportIsFailed(task)) {
    return [];
  }
  const states = [];
  if (!task.userReportRead) {
    states.push({ label: "ユーザー未確認", className: "unread" });
  }
  if (task.codexReportRead) {
    states.push({ label: "Codex既読", className: "read" });
  }
  return states;
}

function taskReportIsFailed(report) {
  return report?.status === "failed" || report?.reportStatus === "failed";
}

function taskLedgerReportInfo(task) {
  if (task?.userAcknowledged) return `確認済み / ${taskLedgerFormatTime(task.userAcknowledgedAt)}（実行結果は ${task.status === 'failed' ? '失敗' : '中止'} のまま保存）`;
  if (!task?.reportAvailable) {
    return "報告: なし";
  }
  if (taskReportIsFailed(task)) {
    return "報告確認: 失敗状態として管理";
  }
  return [
    task.userReportRead
      ? `ユーザー報告確認: 既読 / ${taskLedgerFormatTime(task.userReportReadAt) || "不明"} / ${task.userReportReadBy || "Canvasユーザー"}`
      : "ユーザー報告確認: 未読",
    task.codexReportRead
      ? `Codex報告確認: 既読 / ${taskLedgerFormatTime(task.codexReportReadAt) || "不明"} / ${task.codexReportReadBy || "不明"} / ${task.codexReportReadThreadId || "スレッド不明"}`
      : "Codex報告確認: 未読",
  ].join("\n");
}

function taskLedgerSection(title, text, className = "") {
  const section = taskLedgerElement("section", "task-ledger-section");
  section.appendChild(taskLedgerElement("h3", "", title));
  section.appendChild(taskLedgerElement("pre", `task-ledger-text ${className}`.trim(), text || "（なし）"));
  return section;
}

function taskLedgerConversationSection(conversation) {
  const section = taskLedgerElement("section", "task-ledger-section");
  const messages = Array.isArray(conversation?.messages) ? conversation.messages : [];
  const details = taskLedgerElement("details", "task-ledger-conversation");
  const summary = taskLedgerElement("summary", "", `会話 ${messages.length}件を表示`);
  details.appendChild(summary);
  const text = messages.map((message) => `[${message.role}] ${message.text || ""}`).join("\n\n");
  details.appendChild(taskLedgerElement("pre", "task-ledger-text", text || "会話を取得できませんでした。"));
  section.appendChild(details);
  return section;
}

function taskLedgerActionButton(label, action, disabled = false) {
  const button = taskLedgerElement("button", "", label);
  button.type = "button";
  button.disabled = disabled;
  button.addEventListener("click", action);
  return button;
}

function renderTaskLedgerDetail(task, { preserveState = false } = {}) {
  if (!taskLedgerDetail) {
    return;
  }
  const signature = taskLedgerDataSignature(task);
  const sameTask = taskLedgerRenderedTaskId === task.taskId;
  if (sameTask && signature === taskLedgerDetailSignature) {
    return;
  }
  const state = preserveState && sameTask ? taskLedgerCaptureDetailState(taskLedgerDetail) : null;
  taskLedgerDetail.replaceChildren();
  const head = taskLedgerElement("div", "task-ledger-detail-head");
  const heading = taskLedgerElement("div");
  heading.appendChild(taskLedgerElement("h2", "", task.agentName || task.agentId));
  heading.appendChild(taskLedgerElement("div", "task-ledger-detail-meta", `${task.project} / ${task.file} / ${task.taskId}`));
  const badges = taskLedgerElement("div", "task-ledger-detail-badges");
  const primaryState = taskLedgerPrimaryState(task);
  badges.appendChild(taskLedgerElement("span", `task-status-badge ${primaryState.className}`, primaryState.label));
  for (const reportState of taskLedgerReportStates(task)) {
    badges.appendChild(taskLedgerElement("span", `task-report-state-badge ${reportState.className}`, reportState.label));
  }
  head.append(heading, badges);
  taskLedgerDetail.appendChild(head);
  taskLedgerDetail.appendChild(taskLedgerSection("報告確認（最終結果とは別）", taskLedgerReportInfo(task)));
  taskLedgerDetail.appendChild(taskLedgerSection(
    "ユーザー達成",
    task.userAchieved
      ? [
          `達成: ${taskLedgerFormatTime(task.userAchievedAt) || "日時不明"} / ${task.userAchievedBy || "操作者不明"}`,
          task.archivedAt
            ? `アーカイブ: ${taskLedgerFormatTime(task.archivedAt)}`
            : (task.archiveDueAt ? `アーカイブ予定: ${taskLedgerFormatTime(task.archiveDueAt)}` : "自動アーカイブなし"),
        ].join("\n")
      : (task.userAchievementDisabledReason || "行内チェックボックスで達成を確定できます"),
  ));
  taskLedgerDetail.appendChild(taskLedgerSection("指示", task.instruction));

  const output = task.agentRun?.outputText || task.responseSummary || "";
  taskLedgerDetail.appendChild(taskLedgerSection("実行結果", output));
  if (task.errorText) {
    taskLedgerDetail.appendChild(taskLedgerSection("エラー", task.errorText, "error"));
  }
  if (task.status === "stalled") {
    taskLedgerDetail.appendChild(taskLedgerSection(
      "停滞状態",
      [
        task.statusReason || "heartbeatまたは進捗が一定時間ありません。",
        `最終heartbeat: ${taskLedgerFormatTime(task.heartbeatAt) || "なし"}`,
        `停滞判定: ${taskLedgerFormatTime(task.stalledAt) || "不明"}`,
        `閾値: ${task.stallThresholdSeconds || 0}秒`,
        task.stalledRecovery || "再判定または停止を選べます。",
      ].join("\n"),
      "error",
    ));
  }
  if (task.decision) {
    taskLedgerDetail.appendChild(taskLedgerSection(
      task.decision === "achieved" ? "達成判定" : "未達判定",
      `${task.decisionBy || "判定者不明"} / ${taskLedgerFormatTime(task.decidedAt)}\n${task.decisionReason || "（理由なし）"}`,
    ));
  }
  if (task.conversation) {
    taskLedgerDetail.appendChild(taskLedgerConversationSection(task.conversation));
  }

  const actionText = taskLedgerElement("textarea", "task-ledger-action-input");
  actionText.placeholder = "判定理由、差し戻し理由、または追加指示を入力";
  const actions = taskLedgerElement("div", "task-ledger-actions");
  actions.appendChild(taskLedgerActionButton("会話へ移動", () => openTaskLedgerConversation(task)));
  actions.appendChild(taskLedgerActionButton(
    "停止",
    () => runTaskLedgerAction(task.taskId, "cancel", { reason: actionText.value.trim() || "Canvasの指示台帳から停止" }),
    !["running", "stalled", "queued"].includes(task.status),
  ));
  actions.appendChild(taskLedgerActionButton(
    "再判定",
    () => runTaskLedgerAction(task.taskId, "reconcile", {}),
    task.status !== "stalled",
  ));
  actions.appendChild(taskLedgerActionButton(
    "達成として収受",
    () => runTaskLedgerAction(task.taskId, "accept", {
      reviewerLabel: "Canvasユーザー",
      reason: actionText.value.trim(),
    }),
    task.status !== "completed_unreviewed",
  ));
  actions.appendChild(taskLedgerActionButton(
    "未達として差し戻す",
    () => {
      const reason = actionText.value.trim();
      if (!reason) {
        taskLedgerSetStatus("差し戻し理由を入力してください。", true);
        actionText.focus();
        return;
      }
      runTaskLedgerAction(task.taskId, "return", { reviewerLabel: "Canvasユーザー", reason });
    },
    !["completed_unreviewed", "failed", "accepted", "returned"].includes(task.status),
  ));
  actions.appendChild(taskLedgerActionButton(
    "同じ担当へ追加指示",
    () => {
      const text = actionText.value.trim();
      if (!text) {
        taskLedgerSetStatus("追加指示を入力してください。", true);
        actionText.focus();
        return;
      }
      runTaskLedgerAction(task.taskId, "followups", { text, reviewerLabel: "Canvasユーザー", waitForReply: false, displayInCanvas: true });
    },
  ));
  taskLedgerDetail.append(actionText, actions);
  taskLedgerRenderedTaskId = task.taskId;
  taskLedgerDetailSignature = signature;
  taskLedgerRestoreDetailState(taskLedgerDetail, state);
}

async function refreshTaskLedger({ keepSelection = true } = {}) {
  if (!taskLedgerModal || taskLedgerModal.hidden) {
    return;
  }
  const refreshGeneration = ++taskLedgerRefreshGeneration;
  const requestedArchiveView = taskLedgerArchiveView;
  const requestedPage = taskLedgerPage;
  const requestedQuery = taskLedgerBuildQuery();
  taskLedgerSetStatus("更新中...");
  try {
    const data = await taskLedgerRequest(`/api/management/v1/tasks?${requestedQuery}`);
    if (
      refreshGeneration !== taskLedgerRefreshGeneration
      || requestedArchiveView !== taskLedgerArchiveView
      || requestedPage !== taskLedgerPage
    ) {
      return;
    }
    if (requestedArchiveView === "archive" && data.archiveView !== "archive") {
      throw new Error("実行中サーバーがアーカイブ一覧APIに未対応です。ABC Canvasを安全に再起動してください。");
    }
    const primaryFilter = taskLedgerStatusFilter?.value || "open";
    const fetchedTasks = Array.isArray(data.tasks) ? data.tasks : [];
    taskLedgerPageCount = Number(data.pageCount || 0);
    taskLedgerArchiveCount = Number(data.archiveCount ?? (requestedArchiveView === "archive" ? data.total : 0) ?? 0);
    if (taskLedgerPageCount > 0 && taskLedgerPage > taskLedgerPageCount) {
      taskLedgerPage = taskLedgerPageCount;
      return refreshTaskLedger({ keepSelection });
    }
    taskLedgerRows = requestedArchiveView === "archive"
      ? fetchedTasks.filter((task) => Boolean(task.archivedAt))
      : fetchedTasks.filter((task) => taskLedgerMatchesPrimaryFilter(task, primaryFilter));
    taskLedgerCounts.textContent = requestedArchiveView === "archive"
      ? `アーカイブ ${Number(data.total || 0)} / このページ ${taskLedgerRows.length}`
      : taskLedgerCountsText(data.counts || {}, taskLedgerRows);
    if (taskLedgerArchiveToggleButton) {
      taskLedgerArchiveToggleButton.textContent = requestedArchiveView === "archive"
        ? "通常一覧へ戻る"
        : `アーカイブを表示（${taskLedgerArchiveCount}）`;
    }
    if (taskLedgerPagination) {
      taskLedgerPagination.hidden = requestedArchiveView !== "archive";
    }
    if (taskLedgerPageText) {
      taskLedgerPageText.textContent = `${taskLedgerPageCount ? taskLedgerPage : 0} / ${taskLedgerPageCount}ページ`;
    }
    if (taskLedgerPreviousPageButton) {
      taskLedgerPreviousPageButton.disabled = taskLedgerPage <= 1;
    }
    if (taskLedgerNextPageButton) {
      taskLedgerNextPageButton.disabled = taskLedgerPageCount === 0 || taskLedgerPage >= taskLedgerPageCount;
    }
    if (!keepSelection || !taskLedgerRows.some((task) => task.taskId === taskLedgerSelectedTaskId)) {
      taskLedgerSelectedTaskId = taskLedgerRows[0]?.taskId || "";
    }
    renderTaskLedgerList();
    taskLedgerSetStatus(`${Number(data.total || 0)}件中 ${taskLedgerRows.length}件を表示`);
    if (taskLedgerSelectedTaskId) {
      await selectTaskLedgerTask(taskLedgerSelectedTaskId, { rerenderList: false, preserveState: true, showLoading: false });
    } else if (taskLedgerDetail) {
      taskLedgerDetail.replaceChildren(taskLedgerElement("div", "task-ledger-empty", "該当する指示はありません。"));
      taskLedgerRenderedTaskId = "";
      taskLedgerDetailSignature = "";
    }
  } catch (error) {
    if (refreshGeneration !== taskLedgerRefreshGeneration) {
      return;
    }
    taskLedgerSetStatus(`指示台帳を取得できません: ${error.message}`, true);
  }
}

async function selectTaskLedgerTask(taskId, { rerenderList = true, preserveState = false, showLoading = true } = {}) {
  const sameTask = taskLedgerSelectedTaskId === taskId;
  taskLedgerSelectedTaskId = taskId;
  if (rerenderList) {
    taskLedgerUpdateSelectedRow(taskLedgerList, taskId);
  }
  if (showLoading && taskLedgerDetail && !sameTask) {
    taskLedgerDetail.replaceChildren(taskLedgerElement("div", "task-ledger-empty", "詳細を読み込み中..."));
    taskLedgerRenderedTaskId = "";
    taskLedgerDetailSignature = "";
  }
  try {
    const data = await taskLedgerRequest(`/api/management/v1/tasks/${encodeURIComponent(taskId)}`);
    renderTaskLedgerDetail(data.task, { preserveState: sameTask || preserveState });
    await markTaskLedgerUserReadOnOpen(data.task);
  } catch (error) {
    taskLedgerSetStatus(`詳細を取得できません: ${error.message}`, true);
  }
}

async function runTaskLedgerAction(taskId, action, body) {
  taskLedgerSetStatus("処理中...");
  try {
    const data = await taskLedgerRequest(`/api/management/v1/tasks/${encodeURIComponent(taskId)}/${action}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}),
    });
    const nextTaskId = data.followup?.taskId || data.followup?.followup?.taskId || data.task?.taskId || taskId;
    const currentTask = taskLedgerRows.find((item) => item.taskId === taskId) || {};
    const resultTask = {
      ...currentTask,
      ...(data.task || {}),
      ...(action === "user-achievement" && !data.task ? { userAchieved: Boolean(body?.achieved) } : {}),
    };
    if (action === "user-achievement" && typeof handleTaskAchievementArchiveResult === "function") {
      await handleTaskAchievementArchiveResult(data);
    }
    const visibilityFilterChanged = taskLedgerKeepUserAchievementResultVisible(resultTask, action);
    taskLedgerSelectedTaskId = nextTaskId;
    await refreshTaskLedger({ keepSelection: true });
    taskLedgerSetStatus(
      action === "followups"
        ? "追加指示を送信しました。"
        : (action === "user-achievement"
          ? (visibilityFilterChanged
            ? "最終結果を更新し、選択中の作業を残すため表示を「すべて」に切り替えました。"
            : "最終結果を更新しました。")
          : "状態を更新しました。"),
    );
  } catch (error) {
    taskLedgerSetStatus(`操作に失敗しました: ${error.message}`, true);
  }
}

async function loadTaskArchiveSettings() {
  if (!taskLedgerArchiveDelay) {
    return;
  }
  try {
    const data = await taskLedgerRequest("/api/management/v1/task-archive-settings");
    taskLedgerArchiveDelay.value = String(data.settings?.delaySeconds ?? 86400);
  } catch (error) {
    taskLedgerSetStatus(`自動整理設定を取得できません: ${error.message}`, true);
  }
}

async function saveTaskArchiveSettings() {
  if (!taskLedgerArchiveDelay) {
    return;
  }
  taskLedgerSetStatus("自動整理設定を保存中...");
  try {
    await taskLedgerRequest("/api/management/v1/task-archive-settings", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        delaySeconds: Number(taskLedgerArchiveDelay.value),
        actorLabel: "Canvasユーザー",
      }),
    });
    await refreshTaskLedger({ keepSelection: true });
    taskLedgerSetStatus("自動整理の猶予時間を保存しました。");
  } catch (error) {
    taskLedgerSetStatus(`自動整理設定の保存に失敗しました: ${error.message}`, true);
    await loadTaskArchiveSettings();
  }
}

async function openTaskLedgerConversation(task) {
  if (!task?.project || !task?.agentId) {
    return;
  }
  await markTaskLedgerUserReadOnOpen(task);
  if (task.project !== projectName || task.file !== documentName) {
    window.location.href = task.canvasUrl || `/canvas?project=${encodeURIComponent(task.project)}&file=${encodeURIComponent(task.file)}&node=${encodeURIComponent(task.agentId)}&conversationId=${encodeURIComponent(task.conversationId || "")}`;
    return;
  }
  closeTaskLedger();
  if (typeof applySelection === "function") {
    applySelection([task.agentId], { primaryId: task.agentId, reason: "task-ledger-open-agent" });
  }
  if (typeof openPowanConversationHistoryItem === "function" && task.conversationId) {
    openPowanConversationHistoryItem({ nodeId: task.agentId, conversationId: task.conversationId });
  } else if (typeof openConversationPanel === "function") {
    openConversationPanel(task.agentId, { reason: "task-ledger-open-conversation" });
  }
  if (typeof powanExplorer !== "undefined" && powanExplorer.focusViewportOnNode) {
    powanExplorer.focusViewportOnNode(task.agentId, "task-ledger-focus-agent");
  }
}

function openTaskLedger() {
  if (!taskLedgerModal) {
    return;
  }
  taskLedgerModal.hidden = false;
  loadTaskArchiveSettings();
  if (taskLedgerActiveView === "reports") {
    refreshTaskReports({ keepSelection: true });
  } else {
    refreshTaskLedger({ keepSelection: true });
  }
  refreshTaskReportBadge();
  if (taskLedgerRefreshTimer) {
    window.clearInterval(taskLedgerRefreshTimer);
  }
  taskLedgerRefreshTimer = window.setInterval(() => {
    if (taskLedgerActiveView === "reports") {
      refreshTaskReports({ keepSelection: true });
    } else {
      refreshTaskLedger({ keepSelection: true });
    }
    refreshTaskReportBadge();
  }, 5000);
}

function closeTaskLedger() {
  if (!taskLedgerModal) {
    return;
  }
  taskLedgerModal.hidden = true;
  if (taskLedgerRefreshTimer) {
    window.clearInterval(taskLedgerRefreshTimer);
    taskLedgerRefreshTimer = null;
  }
}

taskLedgerButton?.addEventListener("click", openTaskLedger);
taskLedgerCloseButton?.addEventListener("click", closeTaskLedger);
taskLedgerTasksTab?.addEventListener("click", () => taskLedgerSwitchView("tasks"));
taskLedgerReportsTab?.addEventListener("click", () => taskLedgerSwitchView("reports"));
taskLedgerRefreshButton?.addEventListener("click", () => {
  if (taskLedgerActiveView === "reports") {
    refreshTaskReports({ keepSelection: true });
  } else {
    refreshTaskLedger({ keepSelection: true });
  }
  refreshTaskReportBadge();
});
function refreshTaskLedgerFromFirstPage() {
  taskLedgerPage = 1;
  refreshTaskLedger({ keepSelection: false });
}

taskLedgerStatusFilter?.addEventListener("change", () => {
  if (taskLedgerArchiveView === "active") {
    taskLedgerNormalStatusFilter = taskLedgerStatusFilter.value || "open";
  }
  refreshTaskLedgerFromFirstPage();
});
taskLedgerUserAchievementFilter?.addEventListener("change", () => {
  if (taskLedgerArchiveView === "active") {
    taskLedgerNormalUserAchievementFilter = taskLedgerUserAchievementFilter.value || "all";
  }
  refreshTaskLedgerFromFirstPage();
});
taskLedgerCurrentProjectFilter?.addEventListener("change", refreshTaskLedgerFromFirstPage);
taskLedgerArchiveDelay?.addEventListener("change", saveTaskArchiveSettings);
taskLedgerArchiveToggleButton?.addEventListener("click", () => {
  taskLedgerSetArchiveView(taskLedgerArchiveView === "archive" ? "active" : "archive");
  refreshTaskLedger({ keepSelection: false });
});
taskLedgerPreviousPageButton?.addEventListener("click", () => {
  if (taskLedgerPage > 1) {
    taskLedgerPage -= 1;
    refreshTaskLedger({ keepSelection: false });
  }
});
taskLedgerNextPageButton?.addEventListener("click", () => {
  if (taskLedgerPage < taskLedgerPageCount) {
    taskLedgerPage += 1;
    refreshTaskLedger({ keepSelection: false });
  }
});
taskLedgerQueryFilter?.addEventListener("input", () => {
  if (taskLedgerQueryTimer) {
    window.clearTimeout(taskLedgerQueryTimer);
  }
  taskLedgerQueryTimer = window.setTimeout(refreshTaskLedgerFromFirstPage, 250);
});
for (const filter of [taskLedgerProjectFilter, taskLedgerAgentFilter, taskLedgerDateFromFilter, taskLedgerDateToFilter]) {
  filter?.addEventListener("input", () => {
    if (taskLedgerQueryTimer) {
      window.clearTimeout(taskLedgerQueryTimer);
    }
    taskLedgerQueryTimer = window.setTimeout(refreshTaskLedgerFromFirstPage, 250);
  });
}
for (const filter of [taskReportReadFilter, taskReportIssuerFilter, taskReportProjectFilter, taskReportStatusFilter]) {
  filter?.addEventListener("change", () => refreshTaskReports({ keepSelection: false }));
}
taskReportQueryFilter?.addEventListener("input", () => {
  if (taskReportQueryTimer) {
    window.clearTimeout(taskReportQueryTimer);
  }
  taskReportQueryTimer = window.setTimeout(() => refreshTaskReports({ keepSelection: false }), 250);
});
taskReportMarkSelectedButton?.addEventListener("click", () => markTaskReportsRead([...taskReportCheckedTaskIds]));
taskReportMarkVisibleButton?.addEventListener("click", () => markTaskReportsRead(taskReportRows.map((report) => report.taskId)));
taskLedgerModal?.addEventListener("pointerdown", (event) => {
  if (event.target === taskLedgerModal) {
    closeTaskLedger();
  }
});
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && taskLedgerModal && !taskLedgerModal.hidden) {
    event.preventDefault();
    closeTaskLedger();
  }
});

refreshTaskReportBadge();
if (taskReportBadgeTimer) {
  window.clearInterval(taskReportBadgeTimer);
}
taskReportBadgeTimer = window.setInterval(refreshTaskReportBadge, 15000);
