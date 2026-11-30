var canvasBrowserTabId = "";
var canvasBrowserTabSequence = 0;
var canvasBrowserTabPollTimer = null;
var canvasBrowserTabRegisterTimer = null;
var canvasBrowserTabPollInFlight = false;
var canvasBrowserTabRegisterInFlight = false;
var canvasBrowserTabChannel = null;
const CANVAS_TAB_REQUEST_TIMEOUT_MS = 10000;
const CANVAS_TAB_REGISTER_INTERVAL_MS = 30000;

async function canvasBrowserTabFetch(url, options = {}) {
  const controller = typeof AbortController === "function" ? new AbortController() : null;
  const timeoutId = controller
    ? window.setTimeout(() => controller.abort(), CANVAS_TAB_REQUEST_TIMEOUT_MS)
    : null;
  try {
    return await fetch(url, {
      ...options,
      cache: "no-store",
      ...(controller ? { signal: controller.signal } : {}),
    });
  } finally {
    if (timeoutId !== null) {
      window.clearTimeout(timeoutId);
    }
  }
}

function canvasBrowserTabCurrentTarget() {
  return {
    project: String(projectName || "").trim(),
    file: String(documentName || "project.powan").trim() || "project.powan",
  };
}

async function registerCanvasBrowserTab() {
  const target = canvasBrowserTabCurrentTarget();
  if (!canvasBrowserTabId || !target.project || canvasBrowserTabRegisterInFlight) {
    return null;
  }
  canvasBrowserTabRegisterInFlight = true;
  try {
    const response = await canvasBrowserTabFetch("/api/canvas-tabs/register", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tabId: canvasBrowserTabId, ...target }),
    });
    if (!response.ok) {
      throw new Error(`canvas tab register failed: ${response.status}`);
    }
    const data = await response.json();
    if (data.duplicateTabIds?.length) {
      logEvent("warn", "canvas-tab-duplicates-detected", {
        project: target.project,
        tabId: canvasBrowserTabId,
        duplicateTabIds: data.duplicateTabIds,
      });
    }
    canvasBrowserTabChannel?.postMessage({
      type: "registered",
      tabId: canvasBrowserTabId,
      project: target.project,
      file: target.file,
    });
    return data;
  } finally {
    canvasBrowserTabRegisterInFlight = false;
  }
}

function canvasBrowserTabCommandUrl(command) {
  const value = String(command?.url || "").trim();
  if (!value.startsWith("/canvas?")) {
    return "";
  }
  return value;
}

function canvasBrowserTabOpenConversation(command) {
  const nodeId = String(command?.nodeId || "").trim();
  if (!nodeId || !nodeById(nodeId)) {
    return false;
  }
  applySelection([nodeId], { primaryId: nodeId, reason: "canvas-tab-reuse-target-node" });
  const conversationId = normalizeConversationId(command?.conversationId);
  if (conversationId !== null) {
    openPowanConversationHistoryItem({ nodeId, conversationId });
  } else {
    openConversationPanel(nodeId, { reason: "canvas-tab-reuse-target-conversation" });
  }
  powanExplorer.focusViewportOnNode(nodeId, "canvas-tab-reuse-target-focus");
  return true;
}

function applyCanvasBrowserTabCommand(command) {
  if (command?.type !== "navigate") {
    return;
  }
  const targetProject = String(command.project || "").trim();
  const targetFile = String(command.file || "project.powan").trim() || "project.powan";
  const targetUrl = canvasBrowserTabCommandUrl(command);
  if (!targetProject || !targetUrl) {
    return;
  }
  try {
    window.focus();
  } catch (_error) {
    // Chrome may refuse focus without a user gesture; navigation still succeeds.
  }
  if (targetProject !== projectName || targetFile !== documentName) {
    window.location.replace(targetUrl);
    return;
  }
  const opened = canvasBrowserTabOpenConversation(command);
  const nextUrl = new URL(targetUrl, window.location.origin);
  window.history.replaceState({}, "", `${nextUrl.pathname}${nextUrl.search}`);
  logEvent("info", "canvas-tab-reused", {
    tabId: canvasBrowserTabId,
    project: targetProject,
    file: targetFile,
    nodeId: String(command.nodeId || ""),
    conversationOpened: opened,
  });
}

async function pollCanvasBrowserTabCommands() {
  if (!canvasBrowserTabId || canvasBrowserTabPollInFlight) {
    return;
  }
  const target = canvasBrowserTabCurrentTarget();
  if (!target.project) {
    return;
  }
  canvasBrowserTabPollInFlight = true;
  try {
    const params = new URLSearchParams({
      after: String(canvasBrowserTabSequence),
      project: target.project,
      file: target.file,
    });
    const response = await canvasBrowserTabFetch(
      `/api/canvas-tabs/${encodeURIComponent(canvasBrowserTabId)}/commands?${params}`,
    );
    if (!response.ok) {
      throw new Error(`canvas tab poll failed: ${response.status}`);
    }
    const data = await response.json();
    for (const command of data.commands || []) {
      canvasBrowserTabSequence = Math.max(canvasBrowserTabSequence, Number(command.sequence || 0));
      applyCanvasBrowserTabCommand(command);
    }
    canvasBrowserTabSequence = Math.max(canvasBrowserTabSequence, Number(data.latestSequence || 0));
  } catch (error) {
    logEvent("debug", "canvas-tab-poll-error", { message: error.message });
  } finally {
    canvasBrowserTabPollInFlight = false;
  }
}

function recoverCanvasBrowserTabRegistration(reason = "canvas-tab-register-recover") {
  registerCanvasBrowserTab()
    .then((data) => {
      if (!data) {
        return;
      }
      logEvent("debug", reason, {
        tabId: canvasBrowserTabId,
        project: data.project || projectName,
      });
      pollCanvasBrowserTabCommands().catch((error) => {
        logEvent("debug", "canvas-tab-recover-poll-error", { message: error.message });
      });
    })
    .catch((error) => {
      logEvent("debug", "canvas-tab-register-recover-error", { reason, message: error.message });
    });
}

function closeCanvasBrowserTabRegistration() {
  if (canvasBrowserTabPollTimer) {
    window.clearInterval(canvasBrowserTabPollTimer);
    canvasBrowserTabPollTimer = null;
  }
  if (canvasBrowserTabRegisterTimer) {
    window.clearInterval(canvasBrowserTabRegisterTimer);
    canvasBrowserTabRegisterTimer = null;
  }
  if (!canvasBrowserTabId) {
    return;
  }
  const payload = new Blob([JSON.stringify({ tabId: canvasBrowserTabId })], { type: "application/json" });
  navigator.sendBeacon(`/api/canvas-tabs/${encodeURIComponent(canvasBrowserTabId)}/close`, payload);
}

function startCanvasBrowserTabRegistry() {
  if (canvasBrowserTabId) {
    return;
  }
  canvasBrowserTabId = globalThis.crypto?.randomUUID?.() || `canvas-tab-${Date.now()}-${Math.random()}`;
  if (typeof BroadcastChannel === "function") {
    canvasBrowserTabChannel = new BroadcastChannel("abc-canvas-browser-tabs");
    canvasBrowserTabChannel.addEventListener("message", (event) => {
      const message = event.data || {};
      if (message.type === "registered" && message.project === projectName && message.tabId !== canvasBrowserTabId) {
        logEvent("debug", "canvas-tab-project-peer", { tabId: message.tabId, project: message.project });
      }
    });
  }
  registerCanvasBrowserTab().catch((error) => {
    logEvent("warn", "canvas-tab-register-error", { message: error.message });
  });
  canvasBrowserTabPollTimer = window.setInterval(pollCanvasBrowserTabCommands, 1000);
  canvasBrowserTabRegisterTimer = window.setInterval(
    () => recoverCanvasBrowserTabRegistration("canvas-tab-periodic-register"),
    CANVAS_TAB_REGISTER_INTERVAL_MS,
  );
  window.addEventListener("online", () => recoverCanvasBrowserTabRegistration("canvas-tab-online-register"));
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") {
      recoverCanvasBrowserTabRegistration("canvas-tab-visible-register");
    }
  });
  window.addEventListener("pagehide", closeCanvasBrowserTabRegistration, { once: true });
}
