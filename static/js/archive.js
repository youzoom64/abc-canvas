var archiveModal = document.querySelector("#archiveModal");
var archiveButton = document.querySelector("#archiveButton");
var archiveCloseButton = document.querySelector("#archiveCloseButton");
var archiveRefreshButton = document.querySelector("#archiveRefreshButton");
var archiveSearchInput = document.querySelector("#archiveSearchInput");
var archiveCounts = document.querySelector("#archiveCounts");
var archiveStatus = document.querySelector("#archiveStatus");
var archiveList = document.querySelector("#archiveList");
var archiveWorldButton = document.querySelector("#archiveWorldButton");
var archiveBanner = document.querySelector("#archiveBanner");
var archiveBannerText = document.querySelector("#archiveBannerText");
var archiveBannerRestoreButton = document.querySelector("#archiveBannerRestoreButton");
var archiveBannerCloseButton = document.querySelector("#archiveBannerCloseButton");
var archiveRows = [];
var archiveTemporaryWorldId = "";

async function archiveApi(path, options = {}) {
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = data?.detail;
    const message = typeof detail === "string"
      ? detail
      : detail?.status === "blocked"
        ? "実行中の作業があるためアーカイブできません。"
        : JSON.stringify(detail || data);
    throw new Error(message || `archive request failed: ${response.status}`);
  }
  return data;
}

function archiveWorldRootForNode(node) {
  if (!node || !doc?.nodes) {
    return null;
  }
  const byId = new Map(doc.nodes.map((item) => [item.id, item]));
  let current = node;
  const seen = new Set();
  while (current) {
    if (seen.has(current.id)) {
      return null;
    }
    seen.add(current.id);
    const parent = byId.get(current.parent);
    if (!parent) {
      return current;
    }
    current = parent;
  }
  return null;
}

function archiveNodeIsTemporarilyVisible(node) {
  const worldId = archivedWorldIdForNode(node);
  return Boolean(worldId && temporarilyShownArchivedWorldIds.has(worldId));
}

function purgeArchivedRuntimeState() {
  if (!doc?.nodes) {
    return;
  }
  const visibleIds = new Set(activeNodes().map((node) => node.id));
  for (const nodeId of [...powanFaceTouchedAtById.keys()]) {
    if (!visibleIds.has(nodeId)) {
      powanFaceTouchedAtById.delete(nodeId);
    }
  }
  for (const nodeId of [...runningPowanRuns.keys()]) {
    if (!visibleIds.has(nodeId)) {
      runningPowanRuns.delete(nodeId);
    }
  }
  for (const [nodeId, timer] of [...conversationBackgroundSpeakingTimers.entries()]) {
    if (!visibleIds.has(nodeId)) {
      window.clearTimeout(timer);
      conversationBackgroundSpeakingTimers.delete(nodeId);
      conversationBackgroundSpeakingMouthOpenByNode.delete(nodeId);
    }
  }
  conversationTabs = conversationTabs.filter((tab) => !tab.nodeId || visibleIds.has(tab.nodeId));
  const tabIds = new Set(conversationTabs.map((tab) => tab.id));
  for (const tabId of [...conversationTabStates.keys()]) {
    if (!tabIds.has(tabId)) {
      conversationTabStates.delete(tabId);
    }
  }
  if (conversationNodeId && !visibleIds.has(conversationNodeId)) {
    conversationNodeId = null;
    conversationActiveSessionId = null;
    conversationViewingSessionId = null;
  }
}

function archivePerformanceSnapshot() {
  const totalNodes = doc?.nodes?.length || 0;
  const activeNodeCount = activeNodes().length;
  return {
    totalNodes,
    activeNodes: activeNodeCount,
    archivedNodes: totalNodes - activeNodeCount,
    renderedNodes: getWorldLayer().querySelectorAll(".node, .nested-meaning, .nested-preview-meaning").length,
    faceClockTargets: activeNodeCount,
    runningStateTargets: [...runningPowanRuns.keys()].filter((nodeId) => Boolean(nodeById(nodeId))).length,
    conversationTabTargets: conversationTabs.filter((tab) => tab.nodeId && nodeById(tab.nodeId)).length,
  };
}

function archiveSetStatus(text, isError = false) {
  if (!archiveStatus) {
    return;
  }
  archiveStatus.textContent = text || "";
  archiveStatus.classList.toggle("error", Boolean(isError));
}

function archiveMatchesSearch(item, query) {
  if (!query) {
    return true;
  }
  const haystack = [item.title, item.role, item.agentName, item.reportSummary, item.statusText]
    .join("\n")
    .toLocaleLowerCase("ja-JP");
  return haystack.includes(query.toLocaleLowerCase("ja-JP"));
}

function archiveItemButton(label, className, onClick) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = className;
  button.textContent = label;
  button.addEventListener("click", onClick);
  return button;
}

function renderArchiveList() {
  if (!archiveList) {
    return;
  }
  archiveList.innerHTML = "";
  const query = archiveSearchInput?.value?.trim() || "";
  const rows = archiveRows.filter((item) => archiveMatchesSearch(item, query));
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "archive-empty";
    empty.textContent = query ? "検索に一致するアーカイブはありません。" : "アーカイブはまだありません。";
    archiveList.appendChild(empty);
    return;
  }
  for (const item of rows) {
    const article = document.createElement("article");
    article.className = `archive-item archive-item-${item.state}`;
    const head = document.createElement("div");
    head.className = "archive-item-head";
    const title = document.createElement("strong");
    title.textContent = item.title || "名前のないポワン";
    const badge = document.createElement("span");
    badge.className = `archive-state archive-state-${item.state}`;
    badge.textContent = item.statusText || (item.state === "archived" ? "アーカイブ済み" : "保留中");
    head.append(title, badge);
    const meta = document.createElement("div");
    meta.className = "archive-item-meta";
    meta.textContent = `${item.nodeCount || 1}ポワン / ${item.archivedAt || item.achievedAt || "日時不明"} / ${item.archivedBy || item.agentName || "担当不明"}`;
    const report = document.createElement("p");
    report.className = "archive-item-report";
    report.textContent = item.reportSummary || "最終報告要約なし";
    const actions = document.createElement("div");
    actions.className = "archive-item-actions";
    if (item.state === "archived") {
      actions.append(
        archiveItemButton("一時表示", "archive-show-button", () => showArchivedWorldTemporarily(item.worldId)),
        archiveItemButton("復元", "archive-restore-button", () => restoreArchivedWorld(item.worldId, item.title)),
      );
    }
    article.append(head, meta, report, actions);
    archiveList.appendChild(article);
  }
}

async function refreshArchiveList() {
  if (!projectName || !documentName) {
    return;
  }
  archiveSetStatus("読み込み中...");
  try {
    const data = await archiveApi(
      `/api/management/v1/archives?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
    );
    archiveRows = [...(data.pending || []), ...(data.archives || [])];
    if (archiveCounts) {
      archiveCounts.textContent = `アーカイブ ${data.count || 0} / 保留 ${data.pendingCount || 0}`;
    }
    archiveSetStatus("");
    renderArchiveList();
  } catch (error) {
    archiveSetStatus(`取得できません: ${error.message}`, true);
  }
}

function openArchiveModal() {
  if (!archiveModal) {
    return;
  }
  archiveModal.hidden = false;
  refreshArchiveList();
  archiveSearchInput?.focus();
}

function closeArchiveModal() {
  if (archiveModal) {
    archiveModal.hidden = true;
  }
}

function showArchiveBanner(worldId, title) {
  archiveTemporaryWorldId = worldId;
  if (!archiveBanner) {
    return;
  }
  archiveBanner.hidden = false;
  archiveBannerText.textContent = `「${title || "この世界"}」はアーカイブ中です。一時表示しています。`;
}

function hideArchiveBanner({ hideWorld = true } = {}) {
  if (hideWorld && archiveTemporaryWorldId) {
    temporarilyShownArchivedWorldIds.delete(archiveTemporaryWorldId);
    archiveTemporaryWorldId = "";
    openParentId = null;
    childEditParentId = null;
    render();
  }
  if (archiveBanner) {
    archiveBanner.hidden = true;
  }
}

function showArchivedWorldTemporarily(worldId) {
  const root = nodeByIdIncludingArchived(worldId);
  if (!root?.archived) {
    archiveSetStatus("アーカイブ世界が見つかりません。", true);
    return;
  }
  temporarilyShownArchivedWorldIds.add(worldId);
  closeArchiveModal();
  openParentId = null;
  childEditParentId = null;
  render();
  applySelection([worldId], { primaryId: worldId, reason: "archive-temporary-show" });
  powanExplorer.focusViewportOnNode(worldId, "archive-temporary-show-focus");
  showArchiveBanner(worldId, root.title || root.body);
  logEvent("info", "archive-world-temporary-show", { worldId, performance: archivePerformanceSnapshot() });
}

function showDirectArchivedTarget(nodeId) {
  const node = nodeByIdIncludingArchived(nodeId);
  const worldId = archivedWorldIdForNode(node);
  if (!worldId) {
    return false;
  }
  showArchivedWorldTemporarily(worldId);
  if (nodeId !== worldId && nodeById(nodeId)) {
    applySelection([nodeId], { primaryId: nodeId, reason: "archive-direct-target" });
    powanExplorer.focusViewportOnNode(nodeId, "archive-direct-target-focus");
  }
  return true;
}

async function restoreArchivedWorld(worldId, title = "この世界") {
  if (!window.confirm(`「${title}」を通常キャンバスへ復元しますか？`)) {
    return;
  }
  archiveSetStatus("復元中...");
  try {
    await archiveApi(`/api/management/v1/worlds/${encodeURIComponent(worldId)}/restore`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project: projectName, file: documentName, actorLabel: "Canvasユーザー" }),
    });
    temporarilyShownArchivedWorldIds.delete(worldId);
    archiveTemporaryWorldId = "";
    if (archiveBanner) {
      archiveBanner.hidden = true;
    }
    await loadDocument(documentName);
    await refreshArchiveList();
    archiveSetStatus("復元しました。");
  } catch (error) {
    archiveSetStatus(`復元できません: ${error.message}`, true);
  }
}

async function archiveSelectedWorld() {
  const selected = nodeById(selectedId);
  const root = archiveWorldRootForNode(selected);
  if (!root) {
    window.alert("アーカイブする最上位世界を選択してください。");
    return;
  }
  if (!window.confirm(`「${root.title || root.body || "この世界"}」と全子孫をアーカイブしますか？\n削除はされず、一覧から復元できます。`)) {
    return;
  }
  try {
    const before = archivePerformanceSnapshot();
    await archiveApi(`/api/management/v1/worlds/${encodeURIComponent(root.id)}/archive`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ project: projectName, file: documentName, actorLabel: "Canvasユーザー", reason: "Canvasから手動アーカイブ" }),
    });
    await loadDocument(documentName);
    const after = archivePerformanceSnapshot();
    logEvent("info", "archive-world-manual-complete", { worldId: root.id, before, after });
    openArchiveModal();
  } catch (error) {
    window.alert(`アーカイブできませんでした。\n${error.message}`);
  }
}

function syncArchiveControls() {
  if (archiveWorldButton) {
    archiveWorldButton.disabled = !nodeById(selectedId);
  }
}

async function handleTaskAchievementArchiveResult(data) {
  const result = data?.archive;
  if (!result) {
    return;
  }
  if (result.status === "archived") {
    const before = archivePerformanceSnapshot();
    await loadDocument(documentName);
    const after = archivePerformanceSnapshot();
    taskLedgerSetStatus("達成した世界をアーカイブしました。アーカイブ一覧から確認・復元できます。");
    logEvent("info", "archive-world-achievement-complete", { worldId: result.worldId, before, after });
  } else if (result.status === "pending") {
    taskLedgerSetStatus("達成済みですが実行中の作業があるため、終了後の自動アーカイブを保留しています。");
  }
}

archiveButton?.addEventListener("click", openArchiveModal);
archiveCloseButton?.addEventListener("click", closeArchiveModal);
archiveRefreshButton?.addEventListener("click", refreshArchiveList);
archiveSearchInput?.addEventListener("input", renderArchiveList);
archiveWorldButton?.addEventListener("click", archiveSelectedWorld);
archiveBannerRestoreButton?.addEventListener("click", () => {
  const root = nodeByIdIncludingArchived(archiveTemporaryWorldId);
  restoreArchivedWorld(archiveTemporaryWorldId, root?.title || root?.body || "この世界");
});
archiveBannerCloseButton?.addEventListener("click", () => hideArchiveBanner({ hideWorld: true }));
archiveModal?.addEventListener("click", (event) => {
  if (event.target === archiveModal) {
    closeArchiveModal();
  }
});
