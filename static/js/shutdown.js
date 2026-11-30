function setPowerButtonsDisabled(disabled) {
  if (shutdownButton) {
    shutdownButton.disabled = disabled;
  }
  if (restartButton) {
    restartButton.disabled = disabled;
  }
  if (codexKillAllButton) {
    codexKillAllButton.disabled = disabled;
  }
}

function clearLocalCodexRunState(reason = "codex-kill-all-local-clear") {
  const touchedNodeIds = new Set();
  for (const request of conversationActiveRequests.values()) {
    request.cancelRequested = true;
    if (request.nodeId) {
      touchedNodeIds.add(request.nodeId);
    }
    if (request.soundOwner) {
      stopInputWaitingSound(reason, request.soundOwner);
    }
    if (request.pendingMessage?.isConnected) {
      setConversationMessageText(request.pendingMessage, "system", "Codexを全部切りました");
      request.pendingMessage.classList.remove("pending");
    }
    request.controller?.abort?.();
  }
  for (const nodeId of runningPowanRuns.keys()) {
    touchedNodeIds.add(nodeId);
  }
  conversationActiveRequests.clear();
  runningPowanRuns.clear();
  conversationPendingMessage = null;
  conversationRequestAbortController = null;
  conversationRequestNodeId = null;
  conversationRequestTabId = null;
  conversationRequestConversationId = null;
  conversationRequestWaitingText = "";
  conversationCancelRequested = false;
  conversationCancelInFlight = false;
  cancellablePowanRuns.clear();
  for (const tabId of conversationTabStates.keys()) {
    clearConversationTabRunningStatus(tabId);
  }
  schedulePowanFaceRefresh([...touchedNodeIds], reason);
  renderConversationTabs();
  stopConversationWorkPolling();
  setConversationSending(false);
  updateConversationCancelButton();
}

async function cancelAllCodexRuns() {
  if (!projectName || !documentName) {
    return;
  }
  if (codexKillAllButton) {
    codexKillAllButton.disabled = true;
  }
  saveState.textContent = "codex stopping";
  logEvent("warn", "codex-kill-all-button-click", { projectName, documentName });
  const response = await fetch(
    `/api/agent-runs/cancel-all?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
    { method: "POST" },
  );
  const data = await response.json().catch(() => ({ detail: `cancel all failed: ${response.status}` }));
  if (!response.ok) {
    logEvent("warn", "codex-kill-all-request-failed", { status: response.status, detail: data.detail || "" });
    saveState.textContent = "codex stop failed";
    if (codexKillAllButton) {
      codexKillAllButton.disabled = false;
    }
    return;
  }
  clearLocalCodexRunState("codex-kill-all");
  logEvent("info", "codex-kill-all-request-sent", data);
  saveState.textContent = `codex stopped ${data.cancelledRuns || 0}`;
  await refreshRunningAgentRuns("codex-kill-all-refresh");
  if (codexKillAllButton) {
    codexKillAllButton.disabled = false;
  }
}

async function shutdownApplication() {
  setPowerButtonsDisabled(true);
  saveState.textContent = "stopping";
  logEvent("info", "shutdown-button-click", { projectName, documentName });
  await flushLogQueue();
  const response = await fetch("/api/shutdown", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: "canvas-button" }),
  });
  if (!response.ok) {
    logEvent("warn", "shutdown-request-failed", { status: response.status });
    saveState.textContent = "stop failed";
    setPowerButtonsDisabled(false);
    return;
  }
  logEvent("info", "shutdown-request-sent", await response.json());
  saveState.textContent = "stopping";
  await flushLogQueue();
}

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function reloadWhenRestarted() {
  logEvent("info", "restart-reload-wait-start", { projectName, documentName });
  await flushLogQueue();
  await sleep(900);
  for (let attempt = 0; attempt < 60; attempt += 1) {
    try {
      const response = await fetch(`/canvas?restart=${Date.now()}`, { cache: "no-store" });
      if (response.ok) {
        logEvent("info", "restart-reload-ready", { attempt: attempt + 1 });
        await flushLogQueue();
        window.location.reload();
        return;
      }
    } catch (error) {
      // The server is expected to disappear briefly while restarting.
    }
    await sleep(500);
  }
  saveState.textContent = "restart pending";
  logEvent("warn", "restart-reload-timeout", { attempts: 60 });
  await flushLogQueue();
}

async function restartApplication() {
  setPowerButtonsDisabled(true);
  saveState.textContent = "restarting";
  logEvent("info", "restart-button-click", { projectName, documentName });
  await flushLogQueue();
  const response = await fetch("/api/restart", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: "canvas-button" }),
  });
  if (!response.ok) {
    logEvent("warn", "restart-request-failed", { status: response.status });
    saveState.textContent = "restart failed";
    setPowerButtonsDisabled(false);
    return;
  }
  logEvent("info", "restart-request-sent", await response.json());
  saveState.textContent = "restarting";
  await flushLogQueue();
  reloadWhenRestarted();
}

if (shutdownButton) {
  shutdownButton.disabled = false;
  shutdownButton.addEventListener("click", () => shutdownApplication().catch((error) => {
    saveState.textContent = "stop failed";
    logEvent("error", "shutdown-error", { message: error.message });
    console.error(error);
    setPowerButtonsDisabled(false);
  }));
}

if (restartButton) {
  restartButton.disabled = false;
  restartButton.addEventListener("click", () => restartApplication().catch((error) => {
    saveState.textContent = "restart failed";
    logEvent("error", "restart-error", { message: error.message });
    console.error(error);
    setPowerButtonsDisabled(false);
  }));
}

if (codexKillAllButton) {
  codexKillAllButton.disabled = false;
  codexKillAllButton.addEventListener("click", () => cancelAllCodexRuns().catch((error) => {
    saveState.textContent = "codex stop failed";
    logEvent("error", "codex-kill-all-error", { message: error.message });
    console.error(error);
    codexKillAllButton.disabled = false;
  }));
}
