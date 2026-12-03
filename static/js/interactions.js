function renderTreePanel() {
  treeList.innerHTML = "";
  rootWorldButton.classList.toggle("current-world", !openParentId);
  const roots = rootNodes();
  if (!roots.length) {
    const empty = document.createElement("div");
    empty.className = "tree-empty";
    empty.textContent = "まだ意味がありません";
    treeList.appendChild(empty);
    return;
  }
  for (const root of roots) {
    appendTreeItem(root, 0);
  }
}

function appendTreeItem(node, depth) {
  const children = meaningChildren(node);
  const isCollapsed = collapsedTreeNodeIds.has(node.id);
  const item = document.createElement("div");
  item.className = "tree-item";
  item.classList.toggle("selected", isNodeSelected(node.id));
  item.classList.toggle("current-world", node.id === openParentId);
  item.classList.toggle("collapsed", isCollapsed);
  item.classList.toggle("has-code", Boolean((node.code || "").trim()));
  item.classList.toggle("focus-ancestor-text", isFocusedAncestor(node.id));
  item.style.setProperty("--depth", String(depth));
  item.dataset.id = node.id;
  item.draggable = true;
  item.addEventListener("contextmenu", (event) => openPowanContextMenu(event, node));
  item.addEventListener("dragstart", (event) => {
    powanExplorer.touchPowan(node.id, "tree-drag-start-touch");
    treeDragSourceId = node.id;
    event.dataTransfer.effectAllowed = "move";
    event.dataTransfer.setData("text/plain", node.id);
    item.classList.add("tree-dragging");
  });
  item.addEventListener("dragend", () => {
    treeDragSourceId = null;
    item.classList.remove("tree-dragging");
    clearTreeDropTargets();
  });
  item.addEventListener("dragover", (event) => {
    if (dataTransferHasAttachmentDrop(event)) {
      event.preventDefault();
      event.dataTransfer.dropEffect = "copy";
      item.classList.add("tree-drop-target");
      return;
    }
    const sourceId = treeDragSourceId;
    if (!isTreeDropAllowed(sourceId, node.id)) {
      return;
    }
    event.preventDefault();
    item.classList.add("tree-drop-target");
  });
  item.addEventListener("dragleave", () => {
    item.classList.remove("tree-drop-target");
  });
  item.addEventListener("drop", (event) => {
    event.preventDefault();
    const file = firstPowanFile(event);
    if (file) {
      treeDragSourceId = null;
      clearTreeDropTargets();
      powanExplorer.importPowanSubtreeFile(file, {
        parentId: node.id,
        reason: "tree-import-powan-file",
      }).catch((error) => {
        saveState.textContent = "import error";
        logEvent("error", "tree-import-powan-file-error", { nodeId: node.id, message: error.message });
        console.error(error);
      });
      return;
    }
    if (dataTransferHasAttachmentDrop(event)) {
      treeDragSourceId = null;
      clearTreeDropTargets();
      importAttachmentsFromDrop(event, {
        parentId: node.id,
        reason: "tree-import-attachment",
      });
      return;
    }
    const sourceId = treeDragSourceId || event.dataTransfer.getData("text/plain");
    treeDragSourceId = null;
    clearTreeDropTargets();
    moveTreeNodeInto(sourceId, node.id);
  });

  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "tree-toggle";
  toggle.disabled = !children.length;
  toggle.textContent = children.length ? (isCollapsed ? ">" : "v") : "";
  toggle.addEventListener("click", (event) => {
    event.stopPropagation();
    powanExplorer.touchPowan(node.id, "tree-toggle-touch");
    if (isCollapsed) {
      collapsedTreeNodeIds.delete(node.id);
      logEvent("debug", "tree-expand", { nodeId: node.id });
    } else {
      collapsedTreeNodeIds.add(node.id);
      logEvent("debug", "tree-collapse", { nodeId: node.id });
    }
    renderTreePanel();
  });

  const label = treeNameEditNodeId === node.id ? renderTreeNameInput(node) : renderTreeNameButton(node);

  item.append(toggle, label);
  treeList.appendChild(item);
  if (isCollapsed) {
    return;
  }
  for (const child of children) {
    appendTreeItem(child, depth + 1);
  }
}

function renderTreeNameButton(node) {
  const label = document.createElement("button");
  label.type = "button";
  label.className = "tree-label";
  label.textContent = meaningName(node);
  label.addEventListener("click", (event) => handleTreeSelectionClick(event, node));
  label.addEventListener("dblclick", () => {
    powanExplorer.touchPowan(node.id, "tree-label-dblclick-touch");
    powanExplorer.closeCodeEditor();
    powanExplorer.enterWorld(node.id);
  });
  return label;
}

function handleTreeSelectionClick(event, node) {
  event.preventDefault();
  event.stopPropagation();
  powanExplorer.touchPowan(node.id, "tree-label-click-touch");
  applySelectionFromEvent(node.id, event, { scope: "tree" });
  refreshSelectionVisuals();
}

function renderTreeNameInput(node) {
  const input = document.createElement("input");
  input.className = "tree-name-input";
  input.value = meaningSurfaceText(node);
  input.placeholder = "名前のないポワン";
  input.draggable = false;
  input.addEventListener("click", (event) => {
    event.stopPropagation();
    powanExplorer.touchPowan(node.id, "tree-name-input-click-touch");
  });
  input.addEventListener("dblclick", (event) => event.stopPropagation());
  input.addEventListener("dragstart", (event) => event.preventDefault());
  input.addEventListener("input", () => {
    powanExplorer.touchPowan(node.id, "tree-name-input-touch");
    powanExplorer.updateMeaning(node.id, { title: input.value }, {
      refreshTree: false,
      reason: "tree-name-input",
    });
    titleInput.value = input.value;
  });
  input.addEventListener("keydown", (event) => {
    event.stopPropagation();
    if (event.key === "Enter") {
      event.preventDefault();
      finishTreeNameEdit();
    }
    if (event.key === "Escape") {
      event.preventDefault();
      finishTreeNameEdit();
    }
  });
  input.addEventListener("blur", () => finishTreeNameEdit());
  return input;
}

function beginTreeNameEdit(nodeId) {
  treeNameEditNodeId = nodeId;
  powanExplorer.touchPowan(nodeId, "tree-name-edit-touch");
  logEvent("debug", "tree-name-edit-start", { nodeId });
  renderTreePanel();
  window.requestAnimationFrame(() => {
    const input = treeList.querySelector(`.tree-item[data-id="${CSS.escape(nodeId)}"] .tree-name-input`);
    if (!input) {
      return;
    }
    input.focus();
    input.select();
  });
}

function finishTreeNameEdit() {
  if (!treeNameEditNodeId) {
    return;
  }
  const nodeId = treeNameEditNodeId;
  treeNameEditNodeId = null;
  powanExplorer.endHistoryGroup();
  logEvent("debug", "tree-name-edit-finish", { nodeId });
  renderTreePanel();
}

function isTreeDropAllowed(sourceId, targetId) {
  return Boolean(sourceId && targetId && sourceId !== targetId && nodeById(sourceId) && nodeById(targetId) && !isDescendant(targetId, sourceId));
}

function clearTreeDropTargets() {
  document.querySelectorAll(".tree-drop-target").forEach((element) => element.classList.remove("tree-drop-target"));
}

function moveTreeNodeInto(sourceId, targetId) {
  if (!isTreeDropAllowed(sourceId, targetId)) {
    logEvent("warn", "tree-drop-rejected", { sourceId, targetId });
    return;
  }
  logEvent("debug", "tree-drop-into", { sourceId, targetId });
  powanExplorer.attach(sourceId, targetId, { placement: "pack" });
}

function moveTreeNodeToRoot(sourceId) {
  const node = nodeById(sourceId);
  if (!node || !node.parent) {
    logEvent("debug", "tree-drop-root-noop", { sourceId });
    return;
  }
  logEvent("debug", "tree-drop-root", { sourceId, oldParentId: node.parent });
  powanExplorer.detach(sourceId);
}

function importAttachmentsFromDrop(event, { parentId = null, dropCenter = null, reason = "attachment-drop" } = {}) {
  attachmentsFromDrop(event).then((attachments) => {
    if (!attachments.length) {
      logEvent("warn", `${reason}-empty`, { parentId });
      return;
    }
    powanExplorer.createAttachmentNodes(attachments, { parentId, dropCenter, reason });
  }).catch((error) => {
    saveState.textContent = "drop error";
    logEvent("error", `${reason}-error`, { parentId, message: error.message });
    console.error(error);
  });
}

function conversationPayloadAttachment(attachment) {
  const payload = {};
  for (const key of ["kind", "source", "name", "mime", "size", "path", "relativePath", "url", "host"]) {
    const value = attachment?.[key];
    if (value !== undefined && value !== null && value !== "") {
      payload[key] = value;
    }
  }
  if (
    payload.kind === "image" &&
    payload.source === "clipboard" &&
    typeof attachment?.previewUrl === "string" &&
    attachment.previewUrl.startsWith("data:image/")
  ) {
    payload.imageDataUrl = attachment.previewUrl;
  }
  payload.pathAvailable = Boolean(payload.path);
  return payload;
}

function conversationAttachmentLine(attachment) {
  const payload = conversationPayloadAttachment(attachment);
  const label = powanAttachments.fileLabel(payload.kind);
  const name = payload.name || payload.host || payload.url || label;
  if (payload.path) {
    return `${label}: ${name}\n  path: ${payload.path}`;
  }
  if (payload.url) {
    return `${label}: ${name}\n  url: ${payload.url}`;
  }
  return `${label}: ${name}\n  path: （ブラウザから取得できない）`;
}

function conversationDisplayText(text, attachments) {
  const parts = [];
  if (text.trim()) {
    parts.push(text.trim());
  }
  if (attachments.length) {
    parts.push(`添付:\n${attachments.map(conversationAttachmentLine).map((line) => `- ${line}`).join("\n")}`);
  }
  return parts.join("\n\n") || "添付を渡す";
}

function createConversationAttachmentChip(attachment, { removable = false, onRemove = null } = {}) {
  const payload = conversationPayloadAttachment(attachment);
  const chip = document.createElement("div");
  chip.className = "conversation-attachment-chip";
  chip.classList.toggle("conversation-attachment-path-missing", payload.source === "file" && !payload.path);
  chip.classList.toggle("has-preview", Boolean(attachment?.previewUrl));
  chip.title = payload.path || payload.url || payload.name || "";
  if (attachment?.previewUrl) {
    const preview = document.createElement("img");
    preview.className = "conversation-attachment-preview";
    preview.alt = payload.name || "添付画像";
    preview.src = attachment.previewUrl;
    chip.append(preview);
    if (globalThis.powanConversationImages) {
      powanConversationImages.wire(preview, payload.path, attachment.previewUrl, openConversationLocalPath);
      preview.style.cursor = "zoom-in";
    }
  } else {
    const kind = document.createElement("span");
    kind.className = "conversation-attachment-kind";
    kind.textContent = powanAttachments.fileLabel(payload.kind);
    chip.append(kind);
  }
  const name = document.createElement("span");
  name.className = "conversation-attachment-name";
  name.textContent = payload.path || payload.url || payload.name || "添付";
  chip.append(name);
  if (removable) {
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "conversation-attachment-remove";
    remove.textContent = "x";
    remove.setAttribute("aria-label", "添付を外す");
    remove.addEventListener("click", () => onRemove?.());
    chip.append(remove);
  }
  return chip;
}

function appendConversationAttachmentViews(message, attachments) {
  if (!attachments?.length) {
    return;
  }
  const list = document.createElement("div");
  list.className = "conversation-message-attachments";
  for (const attachment of attachments) {
    list.append(createConversationAttachmentChip(attachment));
  }
  message.appendChild(list);
}

function renderConversationAttachmentTray() {
  if (!conversationAttachmentTray) {
    return;
  }
  conversationAttachmentTray.innerHTML = "";
  conversationAttachmentTray.hidden = conversationPendingAttachments.length === 0;
  for (const [index, attachment] of conversationPendingAttachments.entries()) {
    const chip = createConversationAttachmentChip(attachment, {
      removable: true,
      onRemove: () => {
      conversationPendingAttachments.splice(index, 1);
      renderConversationAttachmentTray();
      logEvent("debug", "conversation-attachment-remove", { index });
      },
    });
    conversationAttachmentTray.appendChild(chip);
  }
}

function addConversationAttachments(attachments, reason = "conversation-attachment-add") {
  const clean = (attachments || []).filter(Boolean);
  if (!clean.length) {
    logEvent("warn", `${reason}-empty`, {});
    return;
  }
  conversationPendingAttachments.push(...clean);
  renderConversationAttachmentTray();
  logEvent("info", reason, {
    count: clean.length,
    pathCount: clean.filter((attachment) => Boolean(attachment.path)).length,
    kinds: clean.map((attachment) => attachment.kind || "file"),
  });
}

function addConversationAttachmentsFromDrop(event, reason = "conversation-attachment-drop") {
  attachmentsFromDrop(event).then((attachments) => {
    addConversationAttachments(attachments, reason);
  }).catch((error) => {
    saveState.textContent = "drop error";
    logEvent("error", `${reason}-error`, { message: error.message });
    console.error(error);
  });
}

function clipboardImageFiles(event) {
  return [...(event.clipboardData?.items || [])]
    .filter((item) => String(item.type || "").startsWith("image/"))
    .map((item) => item.getAsFile())
    .filter(Boolean);
}

function addConversationAttachmentsFromPaste(event) {
  const files = clipboardImageFiles(event);
  if (!files.length) {
    return false;
  }
  event.preventDefault();
  Promise.all(files.map((file) => powanAttachments.clipboardFileToAttachment(file))).then((attachments) => {
    addConversationAttachments(attachments, "conversation-clipboard-image");
  }).catch((error) => {
    saveState.textContent = "paste error";
    logEvent("error", "conversation-clipboard-image-error", { message: error.message });
    console.error(error);
  });
  return true;
}

function showNodeContextMenu(clientX, clientY) {
  const margin = 8;
  if (selectChildPowansMenuButton) {
    const parent = nodeById(nodeContextMenuNodeId);
    selectChildPowansMenuButton.disabled = !parent || !powanExplorer.childrenOf(parent).length;
  }
  if (bulkCommandMenuButton) {
    const targetIds = selectedNodeIds();
    const groups = bulkCommandGroupsForIds(targetIds);
    bulkCommandMenuButton.disabled = targetIds.length < 2 || !groups.groups.length || bulkCommandSending;
    bulkCommandMenuButton.title = targetIds.length < 2
      ? "複数選択してから使う"
      : groups.groups.length
        ? `${targetIds.length}件へ一括指示`
        : "親ポワンがない選択には使えない";
  }
  nodeContextMenu.hidden = false;
  const rect = nodeContextMenu.getBoundingClientRect();
  const left = Math.min(window.innerWidth - rect.width - margin, Math.max(margin, clientX));
  const top = Math.min(window.innerHeight - rect.height - margin, Math.max(margin, clientY));
  nodeContextMenu.style.left = `${left}px`;
  nodeContextMenu.style.top = `${top}px`;
}

function hideNodeContextMenu() {
  nodeContextMenu.hidden = true;
}

function showWorldContextMenu(clientX, clientY) {
  if (!worldContextMenu) {
    return;
  }
  const margin = 8;
  worldContextMenu.hidden = false;
  worldContextMenuOpen = true;
  const rect = worldContextMenu.getBoundingClientRect();
  const left = Math.min(window.innerWidth - rect.width - margin, Math.max(margin, clientX));
  const top = Math.min(window.innerHeight - rect.height - margin, Math.max(margin, clientY));
  worldContextMenu.style.left = `${left}px`;
  worldContextMenu.style.top = `${top}px`;
}

function hideWorldContextMenu() {
  if (!worldContextMenu) {
    return;
  }
  worldContextMenu.hidden = true;
  worldContextMenuOpen = false;
}

function bulkCommandGroupsForIds(ids) {
  const nodes = uniqueActiveNodeIds(ids).map((id) => nodeById(id)).filter(Boolean);
  const groupsByParent = new Map();
  const skipped = [];
  for (const node of nodes) {
    const parentId = node.parent || null;
    const parent = parentId ? nodeById(parentId) : null;
    if (!parent) {
      skipped.push({
        nodeId: node.id,
        name: meaningName(node),
        reason: parentId ? "missing-parent" : "root-node",
      });
      continue;
    }
    if (!groupsByParent.has(parent.id)) {
      groupsByParent.set(parent.id, {
        parent,
        nodes: [],
      });
    }
    groupsByParent.get(parent.id).nodes.push(node);
  }
  return {
    nodes,
    groups: [...groupsByParent.values()],
    skipped,
  };
}

function isBulkCommandTab(tab = activeConversationTab()) {
  return tab?.kind === "bulk-command";
}

function activeBulkCommandState() {
  const tab = activeConversationTab();
  if (!isBulkCommandTab(tab)) {
    return null;
  }
  return conversationTabState(tab.id);
}

function bulkCommandTargetSummary(nodes) {
  const names = nodes.map(meaningName);
  return `${nodes.length}件: ${names.join(" / ")}`;
}

function historyTextPreview(value, limit = 30) {
  const text = String(value || "").replace(/\s+/g, " ").trim();
  if (!text) {
    return "";
  }
  const chars = [...text];
  return chars.length > limit ? `${chars.slice(0, limit).join("")}...` : text;
}

function historyIsoNow() {
  return new Date().toISOString();
}

function nodeHistoryPath(nodeId) {
  const path = [];
  const seen = new Set();
  let node = nodeById(nodeId);
  while (node && !seen.has(node.id)) {
    seen.add(node.id);
    path.unshift(meaningName(node));
    node = node.parent ? nodeById(node.parent) : null;
  }
  return path.length ? path : ["外側"];
}

function nodeCopyPath(nodeId) {
  const node = nodeById(nodeId);
  if (!node) {
    return "";
  }
  return nodeHistoryPath(node.id).join(" / ");
}

function nodeTreeSortKey(nodeId) {
  const nodes = Array.isArray(doc?.nodes) ? doc.nodes.filter((node) => node && !node.archived) : [];
  const orderById = new Map(nodes.map((node, index) => [node.id, index]));
  const parts = [];
  const seen = new Set();
  let node = nodeById(nodeId);
  while (node && !seen.has(node.id)) {
    seen.add(node.id);
    const siblings = nodes.filter((item) => (item.parent || null) === (node.parent || null));
    const siblingIndex = Math.max(0, siblings.findIndex((item) => item.id === node.id));
    const originalIndex = orderById.get(node.id) ?? siblingIndex;
    parts.unshift(`${String(siblingIndex).padStart(5, "0")}:${String(originalIndex).padStart(5, "0")}:${meaningName(node)}`);
    node = node.parent ? nodeById(node.parent) : null;
  }
  return parts.join("/");
}

function bulkCommandHistoryStorageKey() {
  return `${BULK_COMMAND_HISTORY_STORAGE_PREFIX}:${projectName || "default"}:${documentName || "project.powan"}`;
}

function makeBulkCommandHistoryId() {
  if (typeof crypto !== "undefined" && crypto.randomUUID) {
    return `bulk-${crypto.randomUUID()}`;
  }
  conversationTabSerial += 1;
  return `bulk-${Date.now().toString(36)}-${conversationTabSerial}`;
}

function loadStoredBulkCommandHistories() {
  try {
    const rows = JSON.parse(localStorage.getItem(bulkCommandHistoryStorageKey()) || "[]");
    return Array.isArray(rows) ? rows.filter((row) => row && row.id) : [];
  } catch {
    return [];
  }
}

function saveStoredBulkCommandHistories(rows) {
  const clean = Array.isArray(rows) ? rows.filter((row) => row && row.id).slice(0, 80) : [];
  localStorage.setItem(bulkCommandHistoryStorageKey(), JSON.stringify(clean));
}

function storedBulkCommandHistoryItem(row) {
  const targetIds = Array.isArray(row.targetIds) ? row.targetIds : [];
  const targetNames = Array.isArray(row.targetNames) ? row.targetNames : [];
  const messages = Array.isArray(row.messages)
    ? row.messages.filter((message) => message && typeof message.role === "string").map((message) => ({
      role: message.role,
      text: String(message.text || ""),
      createdAt: message.createdAt || row.updatedAt || row.createdAt || "",
    }))
    : [];
  const lastResultMessage = [...messages].reverse().find((message) => String(message.text || "").startsWith("送信完了:"));
  const lastUserMessage = [...messages].reverse().find((message) => message.role === "user");
  const lastMessage = lastResultMessage || lastUserMessage || messages[messages.length - 1] || null;
  const sortKeys = targetIds.map(nodeTreeSortKey).filter(Boolean).sort();
  const sortKey = sortKeys[0] || "zzzzz";
  return {
    type: "bulk",
    key: `bulk:${row.id}`,
    id: row.id,
    bulkHistoryId: row.id,
    createdAt: row.createdAt || row.updatedAt || "",
    updatedAt: row.updatedAt || row.createdAt || "",
    targetIds,
    targetNames,
    messages,
    title: "一括送信",
    pathText: targetNames.length ? targetNames.join(" / ") : targetIds.join(" / "),
    preview: historyTextPreview(lastMessage?.text || "", 42),
    treeSortKey: `${sortKey}/bulk`,
  };
}

function upsertStoredBulkCommandHistory(item) {
  const rows = loadStoredBulkCommandHistories();
  const index = rows.findIndex((row) => row.id === item.id);
  if (index >= 0) {
    rows[index] = item;
  } else {
    rows.unshift(item);
  }
  rows.sort((left, right) => String(right.updatedAt || "").localeCompare(String(left.updatedAt || "")));
  saveStoredBulkCommandHistories(rows);
}

function saveBulkCommandHistoryToServer(item) {
  if (!projectName || !documentName || !item?.id) {
    return;
  }
  fetch("/api/bulk-conversation-history", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project: projectName,
      file: documentName,
      id: item.id,
      targetIds: item.targetIds || [],
      targetNames: item.targetNames || [],
      messages: item.messages || [],
      createdAt: item.createdAt || "",
      updatedAt: item.updatedAt || "",
    }),
  }).then((response) => {
    if (!response.ok) {
      throw new Error(`bulk history save failed: ${response.status}`);
    }
    return response.json();
  }).then((data) => {
    conversationHistoryBulkServerItems = [
      ...conversationHistoryBulkServerItems.filter((row) => row.id !== data.id),
      storedBulkCommandHistoryItem(data),
    ];
    mergeConversationHistoryItems();
  }).catch((error) => {
    logEvent("warn", "bulk-history-save-error", { message: error.message, bulkHistoryId: item.id });
  });
}

function persistBulkCommandTab(tab = activeConversationTab()) {
  if (!isBulkCommandTab(tab)) {
    return;
  }
  const state = conversationTabState(tab.id);
  if (!state.bulkHistoryId) {
    state.bulkHistoryId = makeBulkCommandHistoryId();
  }
  const now = historyIsoNow();
  state.bulkCreatedAt = state.bulkCreatedAt || now;
  state.bulkUpdatedAt = now;
  const item = {
    id: state.bulkHistoryId,
    projectName,
    documentName,
    createdAt: state.bulkCreatedAt,
    updatedAt: state.bulkUpdatedAt,
    targetIds: Array.isArray(state.bulkTargetIds) ? state.bulkTargetIds : [],
    targetNames: Array.isArray(state.bulkTargetNames) ? state.bulkTargetNames : [],
    messages: Array.isArray(state.bulkMessages) ? state.bulkMessages : [],
  };
  upsertStoredBulkCommandHistory(item);
  saveBulkCommandHistoryToServer(item);
  mergeConversationHistoryItems();
}

function normalizeConversationHistorySession(session) {
  const node = nodeById(session.powanId);
  const path = nodeHistoryPath(session.powanId);
  const fallbackTitle = session.powanTitle || session.powanBody || session.title || session.powanId;
  const preview = historyTextPreview(session.firstUserText || session.lastMessageText || fallbackTitle || "", 42);
  const missingNode = !node;
  return {
    type: "powan",
    key: `powan:${session.powanId}:${session.id}`,
    id: normalizeConversationId(session.id),
    conversationId: normalizeConversationId(session.id),
    nodeId: session.powanId,
    active: Boolean(session.active),
    title: node ? meaningName(node) : fallbackTitle,
    pathText: node ? path.join(" / ") : (session.powanArchived ? "削除済み" : "未配置"),
    preview,
    messageCount: Number(session.messageCount) || 0,
    createdAt: session.createdAt || "",
    updatedAt: session.updatedAt || session.createdAt || "",
    treeSortKey: node ? nodeTreeSortKey(session.powanId) : "zzzzz",
    missingNode,
    powanArchived: Boolean(session.powanArchived),
    restoreAvailable: missingNode,
  };
}

function sortedConversationHistoryItems(items) {
  const list = [...items];
  if (conversationHistorySort === "tree") {
    list.sort((left, right) => {
      const tree = String(left.treeSortKey || "").localeCompare(String(right.treeSortKey || ""), "ja");
      if (tree) {
        return tree;
      }
      return String(right.updatedAt || "").localeCompare(String(left.updatedAt || ""));
    });
    return list;
  }
  list.sort((left, right) => String(right.updatedAt || "").localeCompare(String(left.updatedAt || "")));
  return list;
}

function mergeConversationHistoryItems() {
  const bulkById = new Map();
  for (const item of conversationHistoryBulkServerItems) {
    bulkById.set(item.id, item);
  }
  for (const item of loadStoredBulkCommandHistories().map(storedBulkCommandHistoryItem)) {
    const current = bulkById.get(item.id);
    if (!current || String(item.updatedAt || "") >= String(current.updatedAt || "")) {
      bulkById.set(item.id, item);
    }
  }
  conversationHistoryItems = sortedConversationHistoryItems([...conversationHistoryServerItems, ...bulkById.values()]);
  renderConversationHistoryList();
}

async function requestConversationHistory() {
  const response = await fetch(
    `/api/conversation-history?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `history failed: ${response.status}` }));
    throw new Error(body.detail || `history failed: ${response.status}`);
  }
  return response.json();
}

async function requestBulkConversationHistory() {
  const response = await fetch(
    `/api/bulk-conversation-history?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `bulk history failed: ${response.status}` }));
    throw new Error(body.detail || `bulk history failed: ${response.status}`);
  }
  return response.json();
}

async function refreshConversationHistory({ includeServer = true, reason = "conversation-history-refresh" } = {}) {
  if (!conversationHistoryList || !projectName || !documentName) {
    return;
  }
  conversationHistorySort = conversationHistorySortSelect?.value || conversationHistorySort || "newest";
  if (!includeServer) {
    mergeConversationHistoryItems();
    return;
  }
  conversationHistoryLoading = true;
  renderConversationHistoryList();
  try {
    const [data, bulkData] = await Promise.all([
      requestConversationHistory(),
      requestBulkConversationHistory(),
    ]);
    conversationHistoryServerItems = (data.sessions || []).map(normalizeConversationHistorySession);
    conversationHistoryBulkServerItems = (bulkData.sessions || []).map(storedBulkCommandHistoryItem);
    logEvent("debug", reason, {
      normalCount: conversationHistoryServerItems.length,
      bulkCount: conversationHistoryBulkServerItems.length,
      localBulkCount: loadStoredBulkCommandHistories().length,
    });
  } catch (error) {
    saveState.textContent = "history error";
    logEvent("error", "conversation-history-refresh-error", { message: error.message });
  } finally {
    conversationHistoryLoading = false;
    mergeConversationHistoryItems();
  }
}

function renderConversationHistoryList() {
  if (!conversationHistoryList) {
    return;
  }
  conversationHistoryList.innerHTML = "";
  if (conversationHistoryLoading && !conversationHistoryItems.length) {
    const loading = document.createElement("div");
    loading.className = "conversation-history-loading";
    loading.textContent = "読み込み中";
    conversationHistoryList.appendChild(loading);
    return;
  }
  if (!conversationHistoryItems.length) {
    const empty = document.createElement("div");
    empty.className = "conversation-history-empty";
    empty.textContent = "履歴なし";
    conversationHistoryList.appendChild(empty);
    return;
  }
  for (const item of conversationHistoryItems) {
    const row = document.createElement("div");
    row.className = "conversation-history-entry";
    const button = document.createElement("button");
    button.type = "button";
    button.className = "conversation-history-item";
    if (item.missingNode) {
      button.classList.add("is-missing");
    }
    button.dataset.historyKey = item.key;
    button.title = item.pathText || item.title;
    const title = document.createElement("div");
    title.className = "conversation-history-title";
    const missingLabel = item.missingNode ? " / 復元可" : "";
    title.textContent = item.type === "bulk" ? item.title : `${item.title} #${item.conversationId || "-"}${missingLabel}`;
    const meta = document.createElement("div");
    meta.className = "conversation-history-meta";
    meta.textContent = item.type === "bulk"
      ? `${item.pathText || "対象なし"}`
      : `${item.pathText} / ${item.messageCount}件`;
    const preview = document.createElement("div");
    preview.className = "conversation-history-preview";
    preview.textContent = item.preview || " ";
    button.append(title, meta, preview);
    button.addEventListener("click", () => openConversationHistoryItem(item));
    row.appendChild(button);
    if (item.restoreAvailable) {
      const actions = document.createElement("div");
      actions.className = "conversation-history-actions";
      const restoreButton = document.createElement("button");
      restoreButton.type = "button";
      restoreButton.className = "conversation-history-restore";
      restoreButton.textContent = conversationHistoryRestoreKeys.has(item.key) ? "復元中" : "復元";
      restoreButton.disabled = conversationHistoryRestoreKeys.has(item.key);
      restoreButton.addEventListener("click", () => restoreConversationHistoryItem(item));
      actions.appendChild(restoreButton);
      row.appendChild(actions);
    }
    conversationHistoryList.appendChild(row);
  }
}

async function restoreConversationHistoryItem(item) {
  if (!item?.nodeId || !item?.conversationId || conversationHistoryRestoreKeys.has(item.key)) {
    return;
  }
  conversationHistoryRestoreKeys.add(item.key);
  renderConversationHistoryList();
  saveState.textContent = "restoring";
  try {
    if (documentDirty && typeof saveDocument === "function") {
      await saveDocument({ reason: "conversation-history-restore-preflight-save", auto: true });
    }
    const response = await fetch(
      `/api/conversations/${encodeURIComponent(item.nodeId)}/sessions/${encodeURIComponent(item.conversationId)}/restore-powan`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          project: projectName,
          file: documentName,
        }),
      },
    );
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: `restore failed: ${response.status}` }));
      throw new Error(error.detail || `restore failed: ${response.status}`);
    }
    const data = await response.json();
    const restoredNodeId = data?.node?.id || item.nodeId;
    if (typeof reloadCurrentDocument === "function") {
      await reloadCurrentDocument({
        force: true,
        reason: "conversation-history-restore-reload",
        restoreViewport: false,
        preserveLocalLayouts: true,
      });
    } else {
      await loadDocument(documentName);
    }
    await refreshConversationHistory({ reason: "conversation-history-restore-refresh" });
    if (nodeById(restoredNodeId)) {
      powanExplorer.setSelected(restoredNodeId, "conversation-history-restore-select");
      openPowanConversationHistoryItem({ ...item, nodeId: restoredNodeId, missingNode: false, restoreAvailable: false });
    }
    saveState.textContent = "restored";
    logEvent("info", "conversation-history-restore-complete", {
      nodeId: restoredNodeId,
      conversationId: item.conversationId,
      restoredFrom: data?.restoredFrom || "",
      console: true,
    });
  } catch (error) {
    saveState.textContent = "restore error";
    logEvent("error", "conversation-history-restore-error", {
      nodeId: item.nodeId,
      conversationId: item.conversationId,
      message: error?.message || String(error),
      console: true,
    });
  } finally {
    conversationHistoryRestoreKeys.delete(item.key);
    renderConversationHistoryList();
  }
}

function findOpenPowanConversationHistoryTab(item) {
  return conversationTabs.find((tab) => {
    if (isBulkCommandTab(tab) || tab.nodeId !== item.nodeId) {
      return false;
    }
    const state = conversationTabState(tab.id);
    return normalizeConversationId(state.viewingSessionId) === normalizeConversationId(item.conversationId);
  }) || null;
}

function findOpenBulkConversationHistoryTab(item) {
  return conversationTabs.find((tab) => {
    if (!isBulkCommandTab(tab)) {
      return false;
    }
    const state = conversationTabState(tab.id);
    return state.bulkHistoryId === item.bulkHistoryId;
  }) || null;
}

function openPowanConversationHistoryItem(item) {
  const node = nodeById(item.nodeId);
  if (!node) {
    saveState.textContent = "history missing";
    logEvent("warn", "conversation-history-open-missing-node", { nodeId: item.nodeId, conversationId: item.conversationId });
    return;
  }
  if (activeConversationTabId) {
    rememberConversationTabState(activeConversationTabId);
  }
  const existing = findOpenPowanConversationHistoryTab(item);
  if (existing) {
    switchConversationTab(existing.id, "conversation-history-focus-open-tab");
    return;
  }
  const tab = createConversationTab(item.nodeId, "conversation-history-tab-created");
  const state = conversationTabState(tab.id);
  state.viewingSessionId = normalizeConversationId(item.conversationId);
  state.viewingAllSessions = false;
  openConversationPanel(item.nodeId, { tabMode: "activate", tabId: tab.id, reason: "conversation-history-open" });
}

function openBulkConversationHistoryItem(item) {
  if (activeConversationTabId) {
    rememberConversationTabState(activeConversationTabId);
  }
  const existing = findOpenBulkConversationHistoryTab(item);
  if (existing) {
    showBulkCommandTab(existing, "bulk-history-focus-open-tab");
    return;
  }
  const tab = createConversationTab(null, "bulk-history-tab-created", { kind: "bulk-command" });
  const state = conversationTabState(tab.id);
  state.bulkHistoryId = item.bulkHistoryId;
  state.bulkCreatedAt = item.createdAt || historyIsoNow();
  state.bulkUpdatedAt = item.updatedAt || state.bulkCreatedAt;
  state.bulkTargetIds = Array.isArray(item.targetIds) ? item.targetIds : [];
  state.bulkTargetNames = Array.isArray(item.targetNames) ? item.targetNames : [];
  state.bulkMessages = Array.isArray(item.messages) ? item.messages : [];
  bulkCommandTargetIds = state.bulkTargetIds;
  showBulkCommandTab(tab, "bulk-history-open");
}

function openConversationHistoryItem(item) {
  if (item.type === "bulk") {
    openBulkConversationHistoryItem(item);
  } else {
    openPowanConversationHistoryItem(item);
  }
  logEvent("info", "conversation-history-open-item", {
    type: item.type,
    key: item.key,
    nodeId: item.nodeId || null,
    conversationId: item.conversationId || null,
    bulkHistoryId: item.bulkHistoryId || null,
  });
}

function renderBulkCommandMessages(tab) {
  const state = conversationTabState(tab.id);
  conversationLog.innerHTML = "";
  for (const message of state.bulkMessages || []) {
    appendConversationMessage(message.role, message.text, { preserveScroll: true, notifyNew: false });
  }
  restoreStoredConversationScrollState(state);
}

function appendBulkCommandMessage(role, text, options = {}) {
  const state = activeBulkCommandState();
  if (state) {
    if (!Array.isArray(state.bulkMessages)) {
      state.bulkMessages = [];
    }
    state.bulkMessages.push({ role, text, createdAt: historyIsoNow() });
    persistBulkCommandTab(activeConversationTab());
  }
  return appendConversationMessage(role, text, options);
}

function showBulkCommandTab(tab, reason = "bulk-command-tab-show") {
  if (activeConversationTabId && activeConversationTabId !== tab.id) {
    rememberConversationTabState(activeConversationTabId);
  }
  activeConversationTabId = tab.id;
  tab.nodeId = null;
  tab.kind = "bulk-command";
  conversationNodeId = null;
  conversationActiveSessionId = null;
  conversationViewingSessionId = null;
  conversationViewingAllSessions = false;
  conversationSessionList = [];
  conversationPendingAttachments = [];
  conversationPanel.hidden = false;
  setConversationPanelCollapsed(false, `${reason}-expand`);
  conversationNodeName.textContent = "一括指示";
  conversationInput.value = conversationTabState(tab.id).draft || "";
  conversationInput.placeholder = "選択したポワンに一括で話しかける";
  renderConversationAttachmentTray();
  renderConversationSessions([]);
  renderBulkCommandMessages(tab);
  updateConversationSessionMode();
  renderConversationTabs();
  focusConversationInputIfOpen();
  logEvent("info", reason, {
    tabId: tab.id,
    targetIds: conversationTabState(tab.id).bulkTargetIds || [],
  });
}

function openBulkCommandDialog() {
  const targetIds = selectedNodeIds();
  const grouped = bulkCommandGroupsForIds(targetIds);
  logEvent("info", "bulk-command-tab-open-request", {
    selectedIds: targetIds,
    selectedCount: targetIds.length,
    eligibleCount: grouped.groups.reduce((count, group) => count + group.nodes.length, 0),
    skipped: grouped.skipped,
    groups: grouped.groups.map((group) => ({
      parentId: group.parent.id,
      parentName: meaningName(group.parent),
      childIds: group.nodes.map((node) => node.id),
      childNames: group.nodes.map(meaningName),
    })),
  });
  if (targetIds.length < 2 || !grouped.groups.length) {
    saveState.textContent = "bulk unavailable";
    logEvent("warn", "bulk-command-tab-open-rejected", {
      selectedIds: targetIds,
      selectedCount: targetIds.length,
      skipped: grouped.skipped,
    });
    return;
  }
  const eligibleNodes = grouped.groups.flatMap((group) => group.nodes);
  const names = eligibleNodes.map(meaningName);
  if (activeConversationTabId) {
    rememberConversationTabState(activeConversationTabId);
  }
  const tab = createConversationTab(null, "bulk-command-tab-created", { kind: "bulk-command" });
  const state = conversationTabState(tab.id);
  state.bulkHistoryId = makeBulkCommandHistoryId();
  state.bulkCreatedAt = historyIsoNow();
  state.bulkUpdatedAt = state.bulkCreatedAt;
  state.bulkTargetIds = eligibleNodes.map((node) => node.id);
  state.bulkTargetNames = names;
  state.bulkMessages = [
    {
      role: "system",
      text: `一括指示の対象: ${bulkCommandTargetSummary(eligibleNodes)}`,
      createdAt: state.bulkCreatedAt,
    },
  ];
  if (grouped.skipped.length) {
    state.bulkMessages.push({
      role: "system",
      text: `送らない対象: ${grouped.skipped.map((item) => item.name).join(" / ")}`,
      createdAt: state.bulkCreatedAt,
    });
  }
  bulkCommandTargetIds = state.bulkTargetIds;
  persistBulkCommandTab(tab);
  showBulkCommandTab(tab, "bulk-command-tab-opened");
  logEvent("info", "bulk-command-tab-ready", {
    tabId: tab.id,
    targetIds: state.bulkTargetIds,
    targetNames: names,
    skipped: grouped.skipped,
  });
}

function parseJsonResponseText(text) {
  if (!text) {
    return {};
  }
  try {
    return JSON.parse(text);
  } catch {
    return { raw: text };
  }
}

function shortBulkReplyPreview(result, limit = 30) {
  const text = String(result?.assistantMessage?.text || result?.error || "").replace(/\s+/g, " ").trim();
  if (!text) {
    return "";
  }
  const chars = [...text];
  return chars.length > limit ? `${chars.slice(0, limit).join("")}...` : text;
}

function bulkResultLine(result) {
  const name = result?.meaning || result?.nodeId || "名前のないポワン";
  const status = result?.status || "unknown";
  const preview = shortBulkReplyPreview(result);
  return preview ? `${name}: ${status} / ${preview}` : `${name}: ${status}`;
}

async function sendBulkCommandToSelected() {
  if (bulkCommandSending) {
    logEvent("warn", "bulk-command-submit-ignored-sending", { targetIds: bulkCommandTargetIds });
    return;
  }
  const bulkState = activeBulkCommandState();
  if (!bulkState) {
    logEvent("warn", "bulk-command-submit-no-active-tab", { targetIds: bulkCommandTargetIds });
    return;
  }
  const inputElement = conversationInput;
  const targetIds = bulkState.bulkTargetIds || [];
  const instruction = (inputElement?.value || "").trim();
  if (!instruction) {
    logEvent("warn", "bulk-command-submit-empty", { targetIds });
    return;
  }
  const grouped = bulkCommandGroupsForIds(targetIds);
  const eligibleCount = grouped.groups.reduce((count, group) => count + group.nodes.length, 0);
  if (!eligibleCount) {
    logEvent("warn", "bulk-command-submit-no-targets", {
      targetIds,
      skipped: grouped.skipped,
    });
    return;
  }
  bulkCommandSending = true;
  setConversationSending(true);
  inputElement.value = "";
  bulkState.draft = "";
  appendBulkCommandMessage("user", instruction, { forceFollow: true });
  appendBulkCommandMessage("system", `一括指示を開始: ${eligibleCount}件`, { forceFollow: true });
  saveState.textContent = "bulk sending";
  logEvent("info", "bulk-command-submit-start", {
    targetIds: grouped.nodes.map((node) => node.id),
    eligibleCount,
    skipped: grouped.skipped,
    groupCount: grouped.groups.length,
    instructionLength: instruction.length,
    includeMeaningTree: Boolean(conversationTreeContextInput?.checked),
  });
  const allResults = [];
  try {
    for (const group of grouped.groups) {
      const payload = {
        project: projectName,
        file: documentName,
        instruction: "",
        bulkHistoryId: bulkState.bulkHistoryId || "",
        instructions: group.nodes.map((node) => ({
          childId: node.id,
          title: node.title || "",
          body: node.body || "",
          instruction,
        })),
        includeMeaningTree: Boolean(conversationTreeContextInput?.checked),
        continueAfterChildReplies: false,
      };
      if (bulkState) {
        appendBulkCommandMessage("system", `送信開始: ${meaningName(group.parent)} -> ${group.nodes.map(meaningName).join(" / ")}`);
      }
      logEvent("info", "bulk-command-group-fetch-start", {
        parentId: group.parent.id,
        parentName: meaningName(group.parent),
        childIds: group.nodes.map((node) => node.id),
        childNames: group.nodes.map(meaningName),
        instructionLength: instruction.length,
      });
      const response = await fetch(
        `/api/ai/powans/${encodeURIComponent(group.parent.id)}/actions/command-children`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        },
      );
      const responseText = await response.text();
      const data = parseJsonResponseText(responseText);
      if (!response.ok) {
        logEvent("error", "bulk-command-group-fetch-failed", {
          parentId: group.parent.id,
          status: response.status,
          response: data,
        });
        throw new Error(data?.detail || data?.error || `一括指示に失敗した: ${response.status}`);
      }
      const results = data.results || [];
      allResults.push(...results);
      if (bulkState) {
        const groupLabel = data.detached ? "指示受付" : "送信完了";
        appendBulkCommandMessage(
          "system",
          `${groupLabel}: ${meaningName(group.parent)}\n${results.map(bulkResultLine).join("\n")}`,
        );
      }
      logEvent("info", "bulk-command-group-fetch-complete", {
        parentId: group.parent.id,
        parentName: meaningName(group.parent),
        detached: Boolean(data.detached),
        resultCount: results.length,
        results: results.map((result) => ({
          nodeId: result.nodeId,
          meaning: result.meaning,
          status: result.status,
          conversationId: result.conversationId || null,
          assistantMessageId: result.assistantMessage?.id || null,
          replyPreview: shortBulkReplyPreview(result),
          error: result.error || "",
        })),
      });
    }
    const detached = allResults.some((result) => result.status === "accepted");
    appendBulkCommandMessage(
      "assistant",
      detached
        ? `一括指示を子ポワンへ渡したよ。\n親側の送信はここで完了。${allResults.length}件が受け取った。`
        : `一括指示が完了したよ。\n${allResults.length}件の結果を受け取った。`,
      { forceFollow: true },
    );
    saveState.textContent = "bulk done";
    logEvent("info", "bulk-command-submit-complete", {
      detached,
      resultCount: allResults.length,
      results: allResults.map((result) => ({
        nodeId: result.nodeId,
        status: result.status,
        conversationId: result.conversationId || null,
      })),
    });
    const activeNodeNeedsRefresh = conversationNodeId && targetIds.includes(conversationNodeId);
    if (activeNodeNeedsRefresh) {
      await loadConversationMessages(conversationNodeId);
      logEvent("debug", "bulk-command-active-conversation-refreshed", { nodeId: conversationNodeId });
    }
  } catch (error) {
    appendBulkCommandMessage("system", `一括指示エラー: ${error.message}`, { forceFollow: true });
    saveState.textContent = "bulk error";
    logEvent("error", "bulk-command-submit-error", {
      targetIds,
      message: error.message,
      error: clientErrorLogPayload(error),
    });
    console.error(error);
  } finally {
    bulkCommandSending = false;
    setConversationSending(false);
    persistBulkCommandTab(activeConversationTab());
    if (activePanelTab === "history") {
      refreshConversationHistory({ reason: "bulk-command-refresh-history-after-send" });
    }
  }
}

var conversationLoadSerial = 0;
const CONVERSATION_INITIAL_MESSAGE_LIMIT = 80;
const CONVERSATION_OLDER_MESSAGE_LIMIT = 80;
const CONVERSATION_LONG_MESSAGE_LIMIT = 3600;

function conversationRoleClass(role) {
  if (role === "assistant") {
    return "ai";
  }
  if (role === "user") {
    return "user";
  }
  return "system";
}

function conversationRoleLabel(role) {
  if (role === "assistant" || role === "ai") {
    return "ポワン";
  }
  if (role === "user") {
    return "ユーザー";
  }
  return "システム";
}

function formatConversationText(role, text = "") {
  if (role !== "assistant" && role !== "ai") {
    return text;
  }
  return text.replace(/。(?!\r?\n)/g, "。\n");
}

const CONVERSATION_LINK_PATTERN = /https?:\/\/[^\s<>"'`]+|\b[A-Za-z]:[\\/][^\s<>"'`]*/g;
const CONVERSATION_LINK_TRAILING_PUNCTUATION = ".,!?;:、。)]}）」』】》";

function splitConversationLinkToken(rawToken) {
  let token = rawToken;
  let trailing = "";
  while (
    token.length > 0
    && CONVERSATION_LINK_TRAILING_PUNCTUATION.includes(token[token.length - 1])
  ) {
    trailing = `${token[token.length - 1]}${trailing}`;
    token = token.slice(0, -1);
  }
  return { token, trailing };
}

function conversationLinkKind(value) {
  if (/^https?:\/\//i.test(value)) {
    return "url";
  }
  if (/^[A-Za-z]:[\\/]/.test(value)) {
    return "path";
  }
  return "";
}

function conversationWindowsPathValue(value) {
  return value
    .replace(/\\/g, "/")
    .replace(/^([A-Za-z]:)\/+/, "$1/")
    .replace(/\/{2,}/g, "/");
}

async function openConversationLocalPath(pathText, link) {
  const path = String(pathText || "").trim();
  if (!path) {
    return;
  }
  if (link) {
    link.classList.add("opening");
  }
  try {
    const response = await fetch("/api/local-path/open", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: `open failed: ${response.status}` }));
      throw new Error(error.detail || `open failed: ${response.status}`);
    }
    if (saveState) {
      saveState.textContent = "path opened";
    }
    logEvent("info", "conversation-local-path-opened", { path });
  } catch (error) {
    if (saveState) {
      saveState.textContent = "path open failed";
    }
    logEvent("error", "conversation-local-path-open-error", {
      path,
      message: error?.message || String(error),
    });
  } finally {
    if (link) {
      link.classList.remove("opening");
    }
  }
}

function createConversationTextLink(text, kind) {
  const link = document.createElement("a");
  link.className = kind === "path" ? "conversation-auto-link conversation-local-path-link" : "conversation-auto-link";
  link.textContent = text;
  if (kind === "path") {
    const localPath = conversationWindowsPathValue(text);
    link.href = "#";
    link.dataset.localPath = localPath;
    link.title = "ローカルパスを開く";
    link.addEventListener("click", (event) => {
      event.preventDefault();
      openConversationLocalPath(localPath, link);
    });
  } else {
    link.href = text;
    link.target = "_blank";
    link.rel = "noreferrer noopener";
  }
  return link;
}

function renderConversationMessageText(body, text) {
  body.replaceChildren();
  const parts = globalThis.powanConversationImages?.segments(text) || [{text}];
  for (const part of parts) {
    if (part.path) {
      body.appendChild(powanConversationImages.thumbnail(part.path, openConversationLocalPath));
    } else {
      appendConversationLinkedText(body, part.text);
    }
  }
}

function appendConversationLinkedText(body, text) {
  CONVERSATION_LINK_PATTERN.lastIndex = 0;
  let lastIndex = 0;
  let match = null;
  while ((match = CONVERSATION_LINK_PATTERN.exec(text)) !== null) {
    const rawToken = match[0];
    const { token, trailing } = splitConversationLinkToken(rawToken);
    if (!token) {
      continue;
    }
    if (match.index > lastIndex) {
      body.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
    }
    const kind = conversationLinkKind(token);
    body.appendChild(kind ? createConversationTextLink(token, kind) : document.createTextNode(token));
    if (trailing) {
      body.appendChild(document.createTextNode(trailing));
    }
    lastIndex = match.index + rawToken.length;
  }
  if (lastIndex < text.length) {
    body.appendChild(document.createTextNode(text.slice(lastIndex)));
  }
}

function normalizeConversationId(value) {
  const number = Number(value);
  return Number.isFinite(number) ? number : null;
}

function normalizeConversationMessageId(value) {
  const number = Number(value);
  return Number.isFinite(number) && number > 0 ? number : null;
}

function rememberConversationMessageId(messageId) {
  const normalized = normalizeConversationMessageId(messageId);
  if (normalized !== null) {
    conversationLiveMessageIds.add(normalized);
  }
  return normalized;
}

function conversationHasMessageId(messageId) {
  const normalized = normalizeConversationMessageId(messageId);
  return normalized !== null && conversationLiveMessageIds.has(normalized);
}

function conversationMessageElementById(messageId) {
  const normalized = normalizeConversationMessageId(messageId);
  if (normalized === null) {
    return null;
  }
  return conversationLog.querySelector(`.conversation-message[data-message-id="${CSS.escape(String(normalized))}"]`);
}

function resetConversationMessageIds() {
  conversationLiveMessageIds = new Set();
}

function findOptimisticConversationMessage(role, text = "") {
  const displayText = formatConversationText(role, text);
  return [...conversationLog.querySelectorAll(".conversation-message")]
    .find((message) => !message.dataset.messageId && message.dataset.role === role && message.dataset.copyText === displayText) || null;
}

function nextConversationTabId() {
  conversationTabSerial += 1;
  return `tab-${Date.now().toString(36)}-${conversationTabSerial}`;
}

function conversationTabIndex(tabId) {
  return conversationTabs.findIndex((tab) => tab.id === tabId);
}

function activeConversationTab() {
  return conversationTabs.find((tab) => tab.id === activeConversationTabId) || null;
}

function conversationTabState(tabId) {
  const current = conversationTabStates.get(tabId) || {};
  conversationTabStates.set(tabId, current);
  return current;
}

function conversationTabForNode(nodeId) {
  return conversationTabs.find((tab) => !isBulkCommandTab(tab) && tab.nodeId === nodeId) || null;
}

function clearConversationTabAttention(tabId, reason = "conversation-tab-attention-clear") {
  const state = conversationTabStates.get(tabId);
  if (!state?.attention) {
    return;
  }
  delete state.attention;
  logEvent("debug", reason, { tabId });
}

function flashConversationTabOpening(tabId, nodeId, reason = "conversation-tab-open-flash") {
  if (!tabId || !nodeId) {
    return;
  }
  const state = conversationTabState(tabId);
  const until = Date.now() + 1100;
  state.openFlash = { nodeId, until };
  renderConversationTabs();
  window.setTimeout(() => {
    const latest = conversationTabStates.get(tabId);
    if (!latest?.openFlash || Number(latest.openFlash.until || 0) > Date.now()) {
      return;
    }
    delete latest.openFlash;
    renderConversationTabs();
  }, 1150);
  logEvent("debug", reason, { tabId, nodeId });
}

function markConversationTabAttention(tabId, nodeId, kind = "reply", text = "", detailId = null) {
  if (!tabId || !nodeId) {
    return;
  }
  const state = conversationTabState(tabId);
  state.attention = {
    nodeId,
    kind,
    text: text || (kind === "running" ? "作業中" : "返事あり"),
    detailId,
    updatedAt: historyIsoNow(),
  };
  renderConversationTabs();
  logEvent("debug", "conversation-tab-attention-marked", {
    tabId,
    nodeId,
    kind,
    detailId,
  });
}

function openConversationTabForNode(nodeId, { reason = "conversation-tab-open-for-node" } = {}) {
  const node = nodeById(nodeId);
  if (!node) {
    logEvent("warn", "conversation-tab-open-missing-node", { nodeId, reason });
    return null;
  }
  const existing = conversationTabForNode(node.id);
  const tabMode = existing ? "activate" : "new";
  const tabId = existing?.id || null;
  openConversationPanel(node.id, {
    tabMode,
    tabId,
    reason: existing ? `${reason}-existing-tab` : `${reason}-new-tab`,
  });
  const opened = existing || activeConversationTab();
  if (opened?.id) {
    clearConversationTabAttention(opened.id, "conversation-tab-attention-cleared-open");
    flashConversationTabOpening(opened.id, node.id, "conversation-tab-opened-flash");
  }
  return opened || null;
}

function ensureConversationTabForNode(nodeId, reason = "conversation-tab-ensure") {
  const node = nodeById(nodeId);
  if (!node) {
    return null;
  }
  let tab = conversationTabForNode(nodeId);
  if (!tab) {
    tab = createConversationTab(nodeId, reason);
  }
  const state = conversationTabState(tab.id);
  state.nodeId = nodeId;
  if (conversationPanel?.hidden) {
    conversationPanel.hidden = false;
    setConversationPanelCollapsed(false, "conversation-attention-panel-open");
  }
  return tab;
}

function cloneConversationAttachments(attachments) {
  return Array.isArray(attachments)
    ? attachments.map((attachment) => ({ ...attachment }))
    : [];
}

function createConversationTab(nodeId = null, reason = "conversation-tab-created", options = {}) {
  const tab = {
    id: nextConversationTabId(),
    nodeId,
    kind: options.kind || "powan",
    openedAt: Date.now(),
  };
  conversationTabs.push(tab);
  conversationTabStates.set(tab.id, {});
  logEvent("debug", reason, { tabId: tab.id, nodeId, kind: tab.kind, name: conversationTabLabel(tab) });
  return tab;
}

function rememberConversationTabState(tabId = activeConversationTabId) {
  if (!tabId) {
    return;
  }
  const tab = conversationTabs.find((item) => item.id === tabId);
  if (!tab) {
    return;
  }
  const state = conversationTabState(tabId);
  state.nodeId = tab.nodeId || null;
  state.draft = conversationInput?.value || "";
  state.attachments = cloneConversationAttachments(conversationPendingAttachments);
  state.scrollTop = conversationLog ? conversationLog.scrollTop : 0;
  state.scrollSnapshot = captureConversationScrollSnapshot();
  state.activeSessionId = normalizeConversationId(conversationActiveSessionId);
  state.viewingSessionId = normalizeConversationId(conversationViewingSessionId);
  state.viewingAllSessions = Boolean(conversationViewingAllSessions);
  state.autoFollow = Boolean(conversationAutoFollow);
  state.newMessagesBelow = Boolean(state.newMessagesBelow);
}

function rememberConversationDraft(tabId = activeConversationTabId) {
  if (!tabId) {
    return;
  }
  const state = conversationTabState(tabId);
  state.draft = conversationInput?.value || "";
  state.attachments = cloneConversationAttachments(conversationPendingAttachments);
}

function queuedConversationLabel(send) {
  const target = send?.nodeId ? nodeById(send.nodeId) : null;
  const name = target ? shortConversationTargetName(target) : "ポワン";
  const text = shortWorkText(send?.text || (send?.attachments?.length ? "添付を渡す" : ""), 28);
  return text ? `${name}へ送信待ち / ${text}` : `${name}へ送信待ち`;
}

function conversationRequestKey(nodeId) {
  return String(nodeId || "");
}

function conversationRequestForNode(nodeId) {
  const key = conversationRequestKey(nodeId);
  return key ? conversationActiveRequests.get(key) || null : null;
}

function conversationRequestVisibleInView(request, tabId = activeConversationTabId, nodeId = conversationNodeId) {
  if (!request || !tabId || !nodeId) {
    return false;
  }
  if (request.tabId !== tabId || request.nodeId !== nodeId) {
    return false;
  }
  const requestConversationId = normalizeConversationId(request.conversationId);
  const viewingConversationId = normalizeConversationId(conversationViewingSessionId || conversationActiveSessionId);
  return !requestConversationId || !viewingConversationId || requestConversationId === viewingConversationId;
}

function visibleConversationRequest(tabId = activeConversationTabId, nodeId = conversationNodeId) {
  const request = conversationRequestForNode(nodeId);
  return conversationRequestVisibleInView(request, tabId, nodeId) ? request : null;
}

function syncVisibleConversationRequestState() {
  const request = visibleConversationRequest();
  conversationRequestAbortController = request?.controller || null;
  conversationRequestNodeId = request?.nodeId || null;
  conversationRequestTabId = request?.tabId || null;
  conversationRequestConversationId = request?.conversationId || null;
  conversationRequestWaitingText = request?.waitingText || "";
  if (request) {
    conversationPendingMessage = request.pendingMessage || null;
  } else if (
    !conversationPendingMessage?.isConnected
    || !String(conversationPendingMessage.dataset.pendingKey || "").startsWith("run:")
  ) {
    conversationPendingMessage = null;
  }
  conversationCancelRequested = Boolean(request?.cancelRequested);
  return request;
}

function setConversationTabRunningStatus(tabId, nodeId, text, conversationId = null) {
  if (!tabId || !nodeId) {
    return;
  }
  const state = conversationTabState(tabId);
  state.runningStatus = {
    nodeId,
    conversationId: normalizeConversationId(conversationId),
    text: text || "処理中",
    updatedAt: historyIsoNow(),
  };
}

function clearConversationTabRunningStatus(tabId, nodeId = null) {
  if (!tabId) {
    return;
  }
  const state = conversationTabStates.get(tabId);
  if (!state?.runningStatus) {
    return;
  }
  if (nodeId && state.runningStatus.nodeId !== nodeId) {
    return;
  }
  delete state.runningStatus;
}

function rememberConversationRequestWaitingText(text, request = visibleConversationRequest()) {
  if (!request) {
    return;
  }
  request.waitingText = text || request.waitingText || "処理中";
  setConversationTabRunningStatus(
    request.tabId,
    request.nodeId,
    request.waitingText,
    request.conversationId,
  );
  if (conversationRequestVisibleInView(request)) {
    syncVisibleConversationRequestState();
  }
}

function conversationRequestMatchesView(tabId, nodeId) {
  return Boolean(visibleConversationRequest(tabId, nodeId));
}

function rememberRunningPowanRun(run) {
  if (!run?.powanId) {
    return;
  }
  const current = runningPowanRuns.get(run.powanId);
  const currentId = Number(current?.id || 0);
  const nextId = Number(run?.id || 0);
  if (currentId > 0 && nextId > 0 && nextId < currentId) {
    return;
  }
  runningPowanRuns.set(run.powanId, run);
  if (run.powanId === conversationNodeId && run.codexModel) showConversationUsedModel(run.codexModel, run.codexReasoningEffort, run.status);
  schedulePowanFaceRefresh([run.powanId], "running-powan-run-remembered");
}

function powanRunIdentity(run) {
  if (!run?.powanId) {
    return "";
  }
  return `${run.powanId}:${normalizeConversationId(run.conversationId) || 0}:${Number(run.id || 0)}`;
}

function powanRunIsWorking(run) {
  return String(run?.status || "") === "running" && !powanRunIsDisconnected(run);
}

function powanRunIsStalled(run) {
  return String(run?.status || "") === "stalled";
}

function powanRunIsDisconnected(run) {
  return String(run?.status || "") === "disconnected" || run?.connectionState === "disconnected" || run?.runtime?.connectionState === "disconnected";
}

function powanRunHasActiveDisplay(run) {
  return ["running", "stalled", "disconnected"].includes(String(run?.status || ""));
}

function dbRunningConversationText(run, nodeId) {
  const node = nodeById(nodeId || run?.powanId);
  const name = node ? shortConversationTargetName(node) : "ポワン";
  const task = shortWorkText(run?.userText || "");
  const status = powanRunIsDisconnected(run) ? "接続切れ" : powanRunIsStalled(run) ? "停滞" : "作業中";
  return task ? `${name} / ${status} / ${task}` : `${name} / ${status}`;
}

function conversationEventIsFailure(payload) {
  const kind = String(payload?.kind || "");
  return kind.endsWith("_failed") || kind.endsWith("-failed");
}

function setPendingConversationMessage(message, text) {
  if (!message?.isConnected) {
    return null;
  }
  setConversationMessageText(message, "system", text);
  message.classList.add("pending");
  setInputWaitingMessageAnimation(message, text);
  return message;
}

function ensureConversationPendingMessage(text, key = "") {
  if (conversationPendingMessage?.isConnected) {
    conversationPendingMessage.dataset.pendingKey = key || conversationPendingMessage.dataset.pendingKey || "";
    return setPendingConversationMessage(conversationPendingMessage, text);
  }
  const pending = appendConversationMessage("system", text, { notifyNew: false });
  pending.dataset.pendingKey = key || "";
  conversationPendingMessage = setPendingConversationMessage(pending, text);
  return conversationPendingMessage;
}

function notifyConversationRunStarted(run, reason = "conversation-run-started") {
  const nodeId = run?.powanId;
  if (!nodeId || conversationRunningNotifiedRunIds.has(Number(run.id))) {
    return;
  }
  const tab = ensureConversationTabForNode(nodeId, "conversation-running-tab-created");
  if (!tab) {
    return;
  }
  conversationRunningNotifiedRunIds.add(Number(run.id));
  const state = conversationTabState(tab.id);
  state.activeSessionId = normalizeConversationId(run.conversationId);
  state.viewingSessionId = normalizeConversationId(run.conversationId);
  state.viewingAllSessions = false;
  if (state.autoFollow === undefined) {
    state.autoFollow = true;
  }
  setConversationTabRunningStatus(tab.id, nodeId, dbRunningConversationText(run, nodeId), run.conversationId);
  if (powanRunIsStalled(run) || powanRunIsDisconnected(run)) {
    clearConversationTabAttention(tab.id);
  } else {
    markConversationTabAttention(
      tab.id,
      nodeId,
      "running",
      dbRunningConversationText(run, nodeId),
      run.id,
    );
  }
  if (!activeConversationTabId) {
    openConversationPanel(nodeId, { tabMode: "activate", tabId: tab.id, reason: "conversation-running-auto-open" });
  } else {
    renderConversationTabs();
  }
  logEvent("info", "conversation-running-tab-notified", {
    nodeId,
    tabId: tab.id,
    runId: run.id,
    reason,
  });
}

function notifyConversationRunFinished(nodeId, reason = "conversation-run-finished") {
  const tab = conversationTabForNode(nodeId);
  if (!tab) {
    return;
  }
  clearConversationTabRunningStatus(tab.id, nodeId);
  if (activeConversationTabId === tab.id && conversationNodeId === nodeId) {
    return;
  }
  markConversationTabAttention(tab.id, nodeId, "reply", "返事が届きました", null);
  logEvent("info", "conversation-reply-tab-notified", { nodeId, tabId: tab.id, reason });
}

function restoreConversationTransientStatus(tabId, nodeId, activeRun = null) {
  if (!conversationLog || !tabId || !nodeId) {
    return;
  }
  if (conversationPendingMessage && !conversationPendingMessage.isConnected) {
    conversationPendingMessage = null;
  }
  const request = visibleConversationRequest(tabId, nodeId);
  if (request) {
    request.soundOwner = request.soundOwner || `conversation-request-${request.id}`;
    const state = conversationTabState(tabId);
    const text = state.runningStatus?.text || request.waitingText || "処理中";
    const pending = request.pendingMessage?.isConnected
      ? setPendingConversationMessage(request.pendingMessage, text)
      : ensureConversationPendingMessage(text, `request:${request.id}`);
    request.pendingMessage = pending;
    rememberConversationRequestWaitingText(text, request);
    syncVisibleConversationRequestState();
    startInputWaitingSound(request.soundOwner);
    startConversationWorkPolling(conversationWorkEventSequence);
    return;
  }
  const dbRun = activeRun || (conversationCanEditSession() ? runningPowanRuns.get(nodeId) : null) || null;
  if (dbRun && powanRunHasActiveDisplay(dbRun)) {
    rememberRunningPowanRun(dbRun);
    const text = dbRunningConversationText(dbRun, nodeId);
    const pending = ensureConversationPendingMessage(text, `run:${dbRun.id || ""}`);
    if ((powanRunIsStalled(dbRun) || powanRunIsDisconnected(dbRun)) && pending) {
      pending.classList.remove("pending", "typing-indicator");
      setConversationMessageText(pending, "system", text);
      stopInputWaitingSound("conversation-run-stalled");
    }
    setConversationTabRunningStatus(tabId, nodeId, text, dbRun.conversationId);
  }
  if (conversationCanEditSession()) {
    for (const send of conversationQueuedSends) {
      if (send.tabId !== tabId || send.nodeId !== nodeId) {
        continue;
      }
      send.statusMessage = appendConversationMessage("system", queuedConversationLabel(send), { forceFollow: true });
    }
  }
}

function queueConversationSend(send) {
  conversationQueuedSends.push(send);
  if (activeConversationTabId === send.tabId && conversationNodeId === send.nodeId) {
    send.statusMessage = appendConversationMessage("system", queuedConversationLabel(send), { forceFollow: true });
  }
  conversationInput.value = "";
  conversationPendingAttachments = [];
  renderConversationAttachmentTray();
  rememberConversationDraft(activeConversationTabId);
  setConversationSending(conversationSending);
  logEvent("info", "conversation-send-queued", {
    nodeId: send.nodeId,
    tabId: send.tabId,
    queueLength: conversationQueuedSends.length,
    length: (send.text || "").length,
    attachmentCount: send.attachments?.length || 0,
  });
}

function sendNextQueuedConversation(reason = "conversation-queue-next", nodeId = null) {
  if (!conversationQueuedSends.length) {
    return;
  }
  const index = conversationQueuedSends.findIndex((send) => {
    if (nodeId && send.nodeId !== nodeId) {
      return false;
    }
    return !conversationRequestForNode(send.nodeId);
  });
  if (index < 0) {
    return;
  }
  const [next] = conversationQueuedSends.splice(index, 1);
  window.setTimeout(() => {
    sendConversation({ queuedSend: next }).catch((error) => {
      logEvent("error", "conversation-queued-send-error", {
        nodeId: next?.nodeId || null,
        message: error.message,
        reason,
      });
      console.error(error);
      sendNextQueuedConversation("conversation-queue-error-next", next?.nodeId || null);
    });
  }, 0);
}

async function requestRunningAgentRuns() {
  const response = await fetch(
    `/api/agent-runs/running?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
  );
  if (!response.ok) {
    throw new Error(`running runs load failed: ${response.status}`);
  }
  return response.json();
}

function applyRunningAgentRuns(runs = [], reason = "running-runs-refresh") {
  const previousMap = runningPowanRuns;
  const previousIds = new Set(previousMap.keys());
  const nextMap = new Map();
  for (const run of runs || []) {
    if (run?.powanId && nodeById(run.powanId)) {
      const current = nextMap.get(run.powanId);
      if (!current || Number(run.id || 0) >= Number(current.id || 0)) {
        nextMap.set(run.powanId, run);
      }
    }
  }
  runningPowanRuns = nextMap;
  const visibleRun = runningPowanRuns.get(conversationNodeId);
  if (visibleRun?.codexModel) showConversationUsedModel(visibleRun.codexModel, visibleRun.codexReasoningEffort, visibleRun.status);
  for (const run of nextMap.values()) {
    const previous = previousMap.get(run.powanId);
    if (
      powanRunHasActiveDisplay(run)
      && (!previous || powanRunIdentity(previous) !== powanRunIdentity(run) || previous.status !== run.status)
    ) {
      notifyConversationRunStarted(run, reason);
    }
  }
  const changedIds = new Set([...previousIds, ...runningPowanRuns.keys()]);
  schedulePowanFaceRefresh([...changedIds], reason);
  renderConversationTabs();
  for (const nodeId of previousIds) {
    const previous = previousMap.get(nodeId);
    const next = nextMap.get(nodeId);
    if (powanRunHasActiveDisplay(previous) && (!next || !powanRunHasActiveDisplay(next))) {
      notifyConversationRunFinished(nodeId, reason);
    } else if (powanRunIsWorking(previous) && powanRunIsStalled(next)) {
      finishManagementConversationWaiting(next, "conversation-run-stalled-sound-stop");
    } else if (powanRunIsWorking(previous) && powanRunIsDisconnected(next)) {
      finishManagementConversationWaiting(next, "conversation-run-disconnected-sound-stop");
    }
  }
  const activeNodeWasRunning = conversationNodeId && powanRunIsWorking(previousMap.get(conversationNodeId));
  const activeNodeIsRunning = conversationNodeId && powanRunIsWorking(runningPowanRuns.get(conversationNodeId));
  const activeNodeIsStalled = conversationNodeId && powanRunIsStalled(runningPowanRuns.get(conversationNodeId));
  const activeNodeIsDisconnected = conversationNodeId && powanRunIsDisconnected(runningPowanRuns.get(conversationNodeId));
  if (
    conversationNodeId
      && !conversationRequestForNode(conversationNodeId)
      && !activeNodeIsRunning
      && activeNodeWasRunning
      && !runningPowanConversationReloading
  ) {
    runningPowanConversationReloading = true;
    loadConversationMessages(conversationNodeId).finally(() => {
      runningPowanConversationReloading = false;
    });
  } else if (
    conversationNodeId
      && (activeNodeIsRunning || activeNodeIsStalled || activeNodeIsDisconnected)
      && !conversationRequestForNode(conversationNodeId)
      && !conversationPendingMessage?.isConnected
  ) {
    restoreConversationTransientStatus(activeConversationTabId, conversationNodeId, runningPowanRuns.get(conversationNodeId));
  }
}

async function refreshRunningAgentRuns(reason = "running-runs-refresh") {
  if (!projectName || !documentName) {
    return;
  }
  try {
    const data = await requestRunningAgentRuns();
    const nextCancellableTargets = new Map();
    for (const target of data.cancelTargets || []) {
      const targetKind = String(target?.targetKind || "");
      const targetId = target?.targetId;
      if (!target?.powanId || !nodeById(target.powanId) || !["run", "task"].includes(targetKind) || !targetId) {
        continue;
      }
      nextCancellableTargets.set(`${targetKind}:${targetId}`, target);
    }
    cancellablePowanTargets = nextCancellableTargets;
    // workStates is the durable task_ledger.db projection. activeRuns is only
    // a cancellation subset and must not be the Canvas state authority.
    applyRunningAgentRuns(data.workStates || [], reason);
    updateConversationCancelButton();
  } catch (error) {
    logEvent("debug", "running-runs-refresh-error", { message: error.message, reason });
  }
}

function startRunningAgentRunRefresh() {
  if (!AGENT_FEATURES_ENABLED) {
    return;
  }
  if (runningPowanRefreshTimer) {
    window.clearInterval(runningPowanRefreshTimer);
  }
  refreshRunningAgentRuns("running-runs-refresh-start");
  runningPowanRefreshTimer = window.setInterval(() => {
    refreshRunningAgentRuns("running-runs-refresh-tick");
  }, 1500);
}

function conversationTabLabel(tab) {
  if (isBulkCommandTab(tab)) {
    return "一括送信";
  }
  const node = tab?.nodeId ? nodeById(tab.nodeId) : null;
  return node ? meaningName(node) : "新規タブ";
}

function cleanupConversationTabs() {
  conversationTabs = conversationTabs.filter((tab) => isBulkCommandTab(tab) || !tab.nodeId || nodeById(tab.nodeId));
  const ids = new Set(conversationTabs.map((tab) => tab.id));
  for (const tabId of [...conversationTabStates.keys()]) {
    if (!ids.has(tabId)) {
      conversationTabStates.delete(tabId);
    }
  }
  if (activeConversationTabId && !ids.has(activeConversationTabId)) {
    activeConversationTabId = conversationTabs[0]?.id || null;
  }
}

function renderConversationTabs() {
  if (!conversationTabBar) {
    return;
  }
  cleanupConversationTabs();
  conversationTabBar.innerHTML = "";
  conversationTabBar.hidden = Boolean(conversationPanel?.hidden);
  for (const tab of conversationTabs) {
    const state = conversationTabStates.get(tab.id) || {};
    const openFlashActive = Boolean(state.openFlash && Number(state.openFlash.until || 0) > Date.now());
    if (state.openFlash && !openFlashActive) {
      delete state.openFlash;
    }
    const tabRun = tab.nodeId ? runningPowanRuns.get(tab.nodeId) : null;
    const tabStalled = powanRunIsStalled(tabRun);
    const tabDisconnected = powanRunIsDisconnected(tabRun) || Boolean(tab.nodeId && powanCodexDisconnected(tab.nodeId));
    const tabRunning = !tabDisconnected && (powanRunIsWorking(tabRun) || (Boolean(state.runningStatus) && !tabStalled));
    const tabAttention = Boolean(state.attention);
    const item = document.createElement("div");
    item.className = "conversation-tab";
    item.classList.toggle("active", tab.id === activeConversationTabId);
    item.classList.toggle("blank", !tab.nodeId);
    item.classList.toggle("bulk", isBulkCommandTab(tab));
    item.classList.toggle("running", tabRunning);
    item.classList.toggle("stalled", tabStalled);
    item.classList.toggle("disconnected", tabDisconnected);
    item.classList.toggle("attention", tabAttention);
    item.classList.toggle("reply-ready", tabAttention && state.attention?.kind === "reply");
    item.classList.toggle("error-attention", tabAttention && state.attention?.kind === "error");
    item.classList.toggle("opening", openFlashActive);
    item.role = "tab";
    item.ariaSelected = tab.id === activeConversationTabId ? "true" : "false";
    item.title = tabDisconnected
      ? powanCodexDisconnectedMessage(tab.nodeId)
      : tabStalled
        ? "停滞"
        : tabRunning
          ? "作業中"
          : state.attention?.text || conversationTabLabel(tab);
    const label = document.createElement("button");
    label.type = "button";
    label.className = "conversation-tab-label";
    const marker = tabDisconnected
      ? "😵 "
      : tabStalled
        ? "😴 "
        : tabRunning
          ? "🫨 "
          : state.attention?.kind === "error"
            ? "● "
            : tabAttention
              ? "● "
              : "";
    label.textContent = `${marker}${conversationTabLabel(tab)}`;
    label.addEventListener("click", () => switchConversationTab(tab.id));
    const close = document.createElement("button");
    close.type = "button";
    close.className = "conversation-tab-close";
    close.textContent = "×";
    close.title = "タブを閉じる";
    close.addEventListener("click", (event) => {
      event.stopPropagation();
      closeConversationTab(tab.id);
    });
    item.append(label, close);
    conversationTabBar.appendChild(item);
  }
  const addButton = document.createElement("button");
  addButton.type = "button";
  addButton.className = "conversation-tab-add";
  addButton.textContent = "+";
  addButton.title = "新規タブ";
  addButton.addEventListener("click", () => openBlankConversationTab());
  conversationTabBar.appendChild(addButton);
}

function clearConversationView() {
  conversationNodeId = null;
  conversationActiveSessionId = null;
  conversationViewingSessionId = null;
  conversationViewingAllSessions = false;
  conversationSessionList = [];
  conversationPendingAttachments = [];
  conversationLog.innerHTML = "";
  setConversationNewMessageIndicator(false);
  conversationInput.value = "";
  conversationNodeName.textContent = "新規タブ";
  renderConversationAttachmentTray();
  updateConversationSessionMode();
  renderConversationTabs();
}

function restoreConversationDraftState(tabId) {
  const state = conversationTabStates.get(tabId) || {};
  conversationInput.value = state.draft || "";
  conversationPendingAttachments = cloneConversationAttachments(state.attachments);
  renderConversationAttachmentTray();
  return state;
}

async function restoreConversationScroll(tabId, nodeId, state) {
  if (!state || !conversationLog || activeConversationTabId !== tabId || conversationNodeId !== nodeId) {
    return;
  }
  await Promise.resolve();
  if (activeConversationTabId === tabId && conversationNodeId === nodeId) {
    restoreStoredConversationScrollState(state);
  }
}

function showBlankConversationTab(tab, reason = "conversation-blank-tab") {
  if (activeConversationTabId && activeConversationTabId !== tab.id) {
    rememberConversationTabState(activeConversationTabId);
  }
  activeConversationTabId = tab.id;
  tab.nodeId = null;
  conversationPanel.hidden = false;
  setConversationPanelCollapsed(false, `${reason}-expand`);
  clearConversationView();
  const state = restoreConversationDraftState(tab.id);
  if (Number.isFinite(Number(state.scrollTop))) {
    conversationLog.scrollTop = Number(state.scrollTop);
  }
  syncConversationNewMessageIndicator(state);
  focusConversationInputIfOpen();
  logEvent("debug", reason, { tabId: tab.id });
}

function openBlankConversationTab(reason = "conversation-new-blank-tab") {
  if (activeConversationTabId) {
    rememberConversationTabState(activeConversationTabId);
  }
  const tab = createConversationTab(null, reason);
  showBlankConversationTab(tab, reason);
}

function switchConversationTab(tabId, reason = "conversation-tab-switch") {
  const tab = conversationTabs.find((item) => item.id === tabId);
  if (!tab) {
    return;
  }
  if (activeConversationTabId === tab.id && conversationPanel && !conversationPanel.hidden) {
    clearConversationTabAttention(tab.id, "conversation-tab-attention-cleared-active-click");
    expandConversationPanel(reason);
    renderConversationTabs();
    return;
  }
  clearConversationTabAttention(tab.id, "conversation-tab-attention-cleared-switch");
  if (!tab.nodeId) {
    if (isBulkCommandTab(tab)) {
      showBulkCommandTab(tab, reason);
      return;
    }
    showBlankConversationTab(tab, reason);
    return;
  }
  openConversationPanel(tab.nodeId, { tabMode: "activate", tabId: tab.id, reason });
}

function closeConversationTab(tabId, reason = "conversation-tab-close") {
  const index = conversationTabIndex(tabId);
  if (index < 0) {
    return;
  }
  const wasActive = activeConversationTabId === tabId;
  if (wasActive) {
    rememberConversationTabState(tabId);
  }
  const [closed] = conversationTabs.splice(index, 1);
  conversationTabStates.delete(tabId);
  logEvent("debug", reason, { tabId, nodeId: closed?.nodeId || null, wasActive, remaining: conversationTabs.length });
  if (wasActive) {
    const next = conversationTabs[Math.min(index, conversationTabs.length - 1)];
    activeConversationTabId = null;
    conversationNodeId = null;
    if (next) {
      switchConversationTab(next.id, "conversation-tab-close-switch-next");
    } else {
      clearConversationView();
      conversationPanel.hidden = true;
    }
  } else {
    renderConversationTabs();
  }
}

function conversationCanEditSession() {
  if (isBulkCommandTab(activeConversationTab())) {
    return true;
  }
  if (!conversationNodeId) {
    return false;
  }
  if (conversationViewingAllSessions) {
    return false;
  }
  const activeId = normalizeConversationId(conversationActiveSessionId);
  const viewingId = normalizeConversationId(conversationViewingSessionId);
  return !activeId || !viewingId || activeId === viewingId;
}

function conversationSessionLabel(session) {
  const id = normalizeConversationId(session.id);
  const title = String(session.title || "").trim();
  const base = session.active ? "現在" : "履歴";
  const count = Number.isFinite(Number(session.messageCount)) ? Number(session.messageCount) : 0;
  const name = title || `セッション${id || ""}`;
  return `${base} #${id || "-"} ${name} (${count})`;
}

function renderConversationSessions(sessions = [], selectedId = null) {
  if (!conversationSessionSelect) {
    return;
  }
  conversationSessionSelect.innerHTML = "";
  const selected = selectedId === CONVERSATION_ALL_SESSIONS_VALUE
    ? CONVERSATION_ALL_SESSIONS_VALUE
    : normalizeConversationId(selectedId)
      || normalizeConversationId(conversationViewingSessionId)
      || normalizeConversationId(conversationActiveSessionId);
  if (sessions.length > 1) {
    const allOption = document.createElement("option");
    allOption.value = CONVERSATION_ALL_SESSIONS_VALUE;
    allOption.textContent = `All (${sessions.length})`;
    conversationSessionSelect.appendChild(allOption);
  }
  for (const session of sessions) {
    const option = document.createElement("option");
    option.value = String(session.id);
    option.textContent = conversationSessionLabel(session);
    conversationSessionSelect.appendChild(option);
  }
  if (selected != null) {
    conversationSessionSelect.value = String(selected);
  }
}

function updateConversationSessionMode() {
  const canEdit = conversationCanEditSession();
  if (conversationInput) {
    conversationInput.placeholder = isBulkCommandTab(activeConversationTab())
      ? "選択したポワンに一括で話しかける"
      : !conversationNodeId
      ? "ポワンを選ぶ"
      : canEdit
        ? "ポワンに話しかける"
        : conversationViewingAllSessions
          ? "全会話を表示中"
          : "過去会話を表示中";
  }
  setConversationSending(conversationSending);
}

async function refreshConversationSessions(nodeId, selectedId = null) {
  try {
    const data = await requestConversationSessions(nodeId);
    if (conversationNodeId !== nodeId) {
      logEvent("debug", "conversation-sessions-load-skipped", {
        message: `sessions load skipped: node changed ${nodeId} -> ${conversationNodeId || "none"}`,
        nodeId,
        currentNodeId: conversationNodeId,
      });
      return;
    }
    conversationSessionList = data.sessions || [];
    conversationActiveSessionId = normalizeConversationId(data.activeConversationId);
    renderConversationSessions(conversationSessionList, selectedId);
    renderConversationTabs();
    updateConversationSessionMode();
    logEvent("debug", "conversation-sessions-load-complete", {
      message: `sessions loaded: ${nodeId}, ${(data.sessions || []).length} sessions`,
      nodeId,
      activeConversationId: conversationActiveSessionId,
      selectedConversationId: normalizeConversationId(selectedId),
      count: (data.sessions || []).length,
    });
  } catch (error) {
    logEvent("error", "conversation-sessions-load-error", { nodeId, message: error.message });
  }
}

async function loadConversationMessages(nodeId) {
  const serial = ++conversationLoadSerial;
  try {
    const data = await requestConversationMessages(nodeId);
    if (conversationNodeId !== nodeId || serial !== conversationLoadSerial) {
      logEvent("debug", "conversation-load-skipped", {
        message: `conversation load skipped: stale view for ${nodeId}`,
        nodeId,
        currentNodeId: conversationNodeId,
      });
      return;
    }
    const previousConversationId = normalizeConversationId(conversationViewingSessionId || conversationActiveSessionId);
    conversationActiveSessionId = normalizeConversationId(data.conversationId);
    conversationViewingSessionId = normalizeConversationId(data.conversationId);
    conversationViewingAllSessions = false;
    const sameConversation = previousConversationId === normalizeConversationId(data.conversationId);
    const scrollSnapshot = sameConversation
      ? captureConversationScrollSnapshot()
      : { atBottom: true, scrollTop: 0, latestMessageId: null, newMessagesBelow: false };
    const hadRenderedMessages = sameConversation && conversationLog.querySelectorAll(".conversation-message").length > 0;
    conversationLog.replaceChildren();
    resetConversationMessageIds();
    appendConversationOlderButton(data);
    for (const message of data.messages || []) {
      appendConversationMessage(message.role, message.text || "", {
        messageId: message.id,
        preserveScroll: true,
        notifyNew: false,
      });
    }
    if (data.activeRun) {
      rememberRunningPowanRun(data.activeRun);
    }
    restoreConversationTransientStatus(activeConversationTabId, nodeId, data.activeRun);
    restoreConversationAfterRender(scrollSnapshot, { detectNewMessages: hadRenderedMessages });
    renderConversationTabs();
    refreshConversationSessions(nodeId, data.conversationId);
    logEvent("debug", "conversation-load-complete", {
      message: `conversation loaded: ${nodeId}, ${(data.messages || []).length} messages`,
      nodeId,
      conversationId: data.conversationId,
      messageCount: (data.messages || []).length,
    });
  } catch (error) {
    logEvent("error", "conversation-load-error", { nodeId, message: error.message });
  }
}

async function loadConversationSession(nodeId, conversationId) {
  const serial = ++conversationLoadSerial;
  try {
    const data = await requestConversationSessionMessages(nodeId, conversationId);
    if (conversationNodeId !== nodeId || serial !== conversationLoadSerial) {
      logEvent("debug", "conversation-session-load-skipped", {
        message: `session load skipped: stale view for ${nodeId}`,
        nodeId,
        conversationId,
        currentNodeId: conversationNodeId,
      });
      return;
    }
    const previousConversationId = normalizeConversationId(conversationViewingSessionId);
    conversationViewingSessionId = normalizeConversationId(data.conversationId);
    conversationViewingAllSessions = false;
    if (data.conversation?.active) {
      conversationActiveSessionId = conversationViewingSessionId;
    }
    const sameConversation = previousConversationId === normalizeConversationId(data.conversationId);
    const scrollSnapshot = sameConversation
      ? captureConversationScrollSnapshot()
      : { atBottom: true, scrollTop: 0, latestMessageId: null, newMessagesBelow: false };
    conversationLog.replaceChildren();
    resetConversationMessageIds();
    appendConversationOlderButton(data);
    for (const message of data.messages || []) {
      appendConversationMessage(message.role, message.text || "", {
        messageId: message.id,
        preserveScroll: true,
        notifyNew: false,
      });
    }
    if (data.activeRun) {
      rememberRunningPowanRun(data.activeRun);
    }
    restoreConversationTransientStatus(activeConversationTabId, nodeId, data.activeRun);
    restoreConversationAfterRender(scrollSnapshot, { detectNewMessages: sameConversation });
    if (conversationSessionSelect) {
      conversationSessionSelect.value = String(data.conversationId);
    }
    refreshConversationSessions(nodeId, data.conversationId);
    renderConversationTabs();
    updateConversationSessionMode();
    logEvent("debug", "conversation-session-load-complete", {
      message: `session loaded: ${nodeId}/${data.conversationId}, ${(data.messages || []).length} messages`,
      nodeId,
      conversationId: data.conversationId,
      active: Boolean(data.conversation?.active),
      messageCount: (data.messages || []).length,
    });
  } catch (error) {
    appendConversationMessage("system", `会話履歴を開けなかった: ${error.message}`, { forceFollow: true });
    logEvent("error", "conversation-session-load-error", { nodeId, conversationId, message: error.message });
  }
}

function appendConversationOlderButton(data) {
  if (!conversationLog || !data?.hasOlderMessages || !data.oldestMessageId) {
    return;
  }
  const button = document.createElement("button");
  button.type = "button";
  button.className = "conversation-load-older";
  button.textContent = `前の会話を読む (${data.messageCount || "?"}件中)`;
  button.dataset.beforeMessageId = String(data.oldestMessageId);
  button.addEventListener("click", () => loadOlderConversationMessages(button));
  conversationLog.appendChild(button);
}

async function loadOlderConversationMessages(button) {
  const tab = activeConversationTab();
  const nodeId = conversationNodeId;
  const beforeMessageId = Number(button?.dataset.beforeMessageId || 0);
  if (!button || !nodeId || !beforeMessageId || button.disabled) {
    return;
  }
  button.disabled = true;
  button.textContent = "読み込み中...";
  const scrollSnapshot = captureConversationScrollSnapshot();
  try {
    const data = conversationViewingAllSessions
      ? null
      : conversationViewingSessionId
        ? await requestConversationSessionMessages(nodeId, conversationViewingSessionId, CONVERSATION_OLDER_MESSAGE_LIMIT, beforeMessageId)
        : await requestConversationMessages(nodeId, CONVERSATION_OLDER_MESSAGE_LIMIT, beforeMessageId);
    if (!data || conversationNodeId !== nodeId || activeConversationTabId !== tab?.id) {
      return;
    }
    const fragment = document.createDocumentFragment();
    const nextButton = document.createElement("div");
    nextButton.className = "conversation-older-anchor";
    fragment.appendChild(nextButton);
    for (const message of data.messages || []) {
      const element = buildConversationMessageElement(message.role, message.text || "", { messageId: message.id });
      fragment.appendChild(element);
    }
    if (data.hasOlderMessages && data.oldestMessageId) {
      button.disabled = false;
      button.textContent = `前の会話を読む (${data.messageCount || "?"}件中)`;
      button.dataset.beforeMessageId = String(data.oldestMessageId);
      fragment.insertBefore(button, fragment.firstChild);
    } else {
      button.remove();
    }
    const firstCurrent = conversationLog.firstChild;
    conversationLog.insertBefore(fragment, firstCurrent);
    nextButton.remove();
    restoreConversationAfterRender(scrollSnapshot);
  } catch (error) {
    button.disabled = false;
    button.textContent = "前の会話を読めなかった";
    logEvent("error", "conversation-load-older-error", { nodeId, beforeMessageId, message: error.message });
  }
}

async function loadAllConversationSessions(nodeId) {
  const serial = ++conversationLoadSerial;
  try {
    const data = await requestConversationSessions(nodeId);
    if (conversationNodeId !== nodeId || serial !== conversationLoadSerial) {
      logEvent("debug", "conversation-all-sessions-load-skipped", {
        message: `all sessions load skipped: stale view for ${nodeId}`,
        nodeId,
        currentNodeId: conversationNodeId,
      });
      return;
    }
    conversationSessionList = data.sessions || [];
    conversationActiveSessionId = normalizeConversationId(data.activeConversationId);
    conversationViewingSessionId = null;
    conversationViewingAllSessions = true;
    renderConversationSessions(conversationSessionList, CONVERSATION_ALL_SESSIONS_VALUE);
    renderConversationTabs();
    conversationLog.replaceChildren();
    resetConversationMessageIds();
    conversationAutoFollow = false;
    const orderedSessions = [...conversationSessionList].sort((left, right) => normalizeConversationId(left.id) - normalizeConversationId(right.id));
    for (const session of orderedSessions) {
      if (conversationNodeId !== nodeId || serial !== conversationLoadSerial) {
        logEvent("debug", "conversation-all-sessions-load-skipped", {
          message: `all sessions load stopped: node changed while rendering ${nodeId}`,
          nodeId,
          currentNodeId: conversationNodeId,
        });
        return;
      }
      appendConversationMessage("system", conversationSessionLabel(session), { preserveScroll: true, notifyNew: false });
      const payload = await requestConversationSessionMessages(nodeId, session.id);
      if (conversationNodeId !== nodeId || serial !== conversationLoadSerial) {
        logEvent("debug", "conversation-all-sessions-load-skipped", {
          message: `all sessions load stopped: node changed after session ${session.id}`,
          nodeId,
          currentNodeId: conversationNodeId,
        });
        return;
      }
      for (const message of payload.messages || []) {
        appendConversationMessage(message.role, message.text || "", {
          messageId: message.id,
          preserveScroll: true,
          notifyNew: false,
        });
      }
    }
    updateConversationSessionMode();
    conversationLog.scrollTop = 0;
    conversationAutoFollow = false;
    setConversationNewMessageIndicator(false);
    logEvent("debug", "conversation-all-sessions-load-complete", {
      message: `all sessions loaded: ${nodeId}, ${orderedSessions.length} sessions`,
      nodeId,
      activeConversationId: conversationActiveSessionId,
      count: orderedSessions.length,
    });
  } catch (error) {
    appendConversationMessage("system", `全会話を開けなかった: ${error.message}`, { forceFollow: true });
    logEvent("error", "conversation-all-sessions-load-error", { nodeId, message: error.message });
  }
}

async function requestPowanCodexReply(
  nodeId,
  text,
  { signal = null, includeMeaningTree = false, includeDirectChildCode = false, attachments = [], conversationId = null } = {},
) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}/codex?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text, includeMeaningTree, includeDirectChildCode, attachments, conversationId }),
      signal,
    },
  );
  if (!response.ok) {
    let detail = `codex failed: ${response.status}`;
    const contentType = response.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      const body = await response.json();
      detail = body.detail || detail;
    } else {
      const body = await response.text();
      detail = body ? `${detail}: ${body.slice(0, 500)}` : detail;
    }
    throw new Error(detail);
  }
  const data = await response.json();
  logEvent("debug", "conversation-codex-reply-received", {
    message: `reply received: ${nodeId}/${data.conversationId}, ${(data.assistantMessage?.text || "").length} chars`,
    nodeId,
    conversationId: data.conversationId,
    length: (data.assistantMessage?.text || "").length,
  });
  return data;
}

async function requestActiveConversationPayload(nodeId) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
  );
  if (!response.ok) {
    throw new Error(`conversation prepare failed: ${response.status}`);
  }
  return response.json();
}

async function ensureConversationIdForSend(nodeId, tabId, preferredConversationId = null) {
  const preferredId = normalizeConversationId(preferredConversationId);
  if (preferredId !== null) {
    return preferredId;
  }
  const data = await requestActiveConversationPayload(nodeId);
  const conversationId = normalizeConversationId(data.conversationId);
  if (conversationId === null) {
    throw new Error("conversation prepare failed: missing conversationId");
  }
  const state = conversationTabState(tabId);
  state.activeSessionId = conversationId;
  state.viewingSessionId = conversationId;
  state.viewingAllSessions = false;
  if (activeConversationTabId === tabId && conversationNodeId === nodeId) {
    conversationActiveSessionId = conversationId;
    conversationViewingSessionId = conversationId;
    conversationViewingAllSessions = false;
    if (conversationSessionSelect) {
      conversationSessionSelect.value = String(conversationId);
    }
    rememberConversationTabState(tabId);
    renderConversationTabs();
    refreshConversationSessions(nodeId, conversationId);
  }
  logEvent("debug", "conversation-send-session-ready", {
    nodeId,
    conversationId,
    tabId,
  });
  return conversationId;
}

async function requestCancelPowanCodex(nodeId) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}/codex/cancel?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
    { method: "POST" },
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `cancel failed: ${response.status}` }));
    throw new Error(body.detail || `cancel failed: ${response.status}`);
  }
  return response.json();
}

async function requestCancelPowanTarget(cancelTarget, nodeId, reason) {
  if (!cancelTarget) {
    return requestCancelPowanCodex(nodeId);
  }
  const targetKind = String(cancelTarget.targetKind || "");
  const targetId = cancelTarget.targetId;
  if (!["run", "task"].includes(targetKind) || !targetId) {
    throw new Error("キャンセル対象の識別情報が不正です");
  }
  const conversationId = normalizeConversationId(cancelTarget.conversationId);
  const logDetails = {
    targetKind,
    targetId,
    project: projectName,
    nodeId,
    conversationId,
    reason,
  };
  logEvent("info", "conversation-cancel-target-selected", { ...logDetails, result: "selected" });
  const endpoint = targetKind === "run"
    ? `/api/management/v1/runs/${encodeURIComponent(targetId)}/cancel`
    : `/api/management/v1/tasks/${encodeURIComponent(targetId)}/cancel`;
  const body = targetKind === "run"
    ? { project: projectName, file: documentName, reason }
    : { reason };
  const response = await fetch(endpoint, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `cancel failed: ${response.status}` }));
    logEvent("warn", "conversation-cancel-target-result", {
      ...logDetails,
      result: "request-failed",
      statusCode: response.status,
    });
    throw new Error(body.detail || `cancel failed: ${response.status}`);
  }
  const result = await response.json();
  logEvent("info", "conversation-cancel-target-result", {
    ...logDetails,
    result: result?.cancelled ? "cancelled" : String(result?.status || "not-confirmed"),
  });
  return result;
}

async function persistConversationCancellation(nodeId, text) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}/messages?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ role: "system", text }),
    },
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `cancel message save failed: ${response.status}` }));
    throw new Error(body.detail || `cancel message save failed: ${response.status}`);
  }
  return response.json();
}

async function requestNewConversationSession(nodeId) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}/sessions?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
    { method: "POST" },
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `new session failed: ${response.status}` }));
    throw new Error(body.detail || `new session failed: ${response.status}`);
  }
  return response.json();
}

async function requestConversationSessions(nodeId) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}/sessions?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `sessions failed: ${response.status}` }));
    throw new Error(body.detail || `sessions failed: ${response.status}`);
  }
  return response.json();
}

function conversationMessageQuery(limit = CONVERSATION_INITIAL_MESSAGE_LIMIT, beforeMessageId = null) {
  const params = new URLSearchParams({
    project: projectName,
    file: documentName,
  });
  if (limit) {
    params.set("limit", String(limit));
  }
  if (beforeMessageId !== null && beforeMessageId !== undefined) {
    params.set("before", String(beforeMessageId));
  }
  return params.toString();
}

async function requestConversationMessages(nodeId, limit = CONVERSATION_INITIAL_MESSAGE_LIMIT, beforeMessageId = null) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}?${conversationMessageQuery(limit, beforeMessageId)}`,
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `conversation load failed: ${response.status}` }));
    throw new Error(body.detail || `conversation load failed: ${response.status}`);
  }
  return response.json();
}

async function requestConversationSessionMessages(
  nodeId,
  conversationId,
  limit = CONVERSATION_INITIAL_MESSAGE_LIMIT,
  beforeMessageId = null,
) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}/sessions/${encodeURIComponent(conversationId)}?${conversationMessageQuery(limit, beforeMessageId)}`,
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `session load failed: ${response.status}` }));
    throw new Error(body.detail || `session load failed: ${response.status}`);
  }
  return response.json();
}

async function requestConversationSummary(nodeId) {
  const response = await fetch(
    `/api/conversations/${encodeURIComponent(nodeId)}/summarize?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}`,
    { method: "POST" },
  );
  if (!response.ok) {
    const body = await response.json().catch(() => ({ detail: `summary failed: ${response.status}` }));
    throw new Error(body.detail || `summary failed: ${response.status}`);
  }
  return response.json();
}

var eventSkinCatalog = [];
var eventSkinLastFocusedElement = null;

function eventSkinModalIsOpen() {
  return Boolean(eventSkinModal && !eventSkinModal.hidden);
}

function setEventSkinStatus(message, kind = "") {
  if (!eventSkinStatus) {
    return;
  }
  eventSkinStatus.hidden = !message;
  eventSkinStatus.textContent = message || "";
  eventSkinStatus.classList.toggle("is-error", kind === "error");
  eventSkinStatus.classList.toggle("is-empty", kind === "empty");
}

function clearEventSkinPreview() {
  if (eventSkinPreview) {
    eventSkinPreview.hidden = true;
  }
  if (eventSkinPreviewImage) {
    eventSkinPreviewImage.removeAttribute("src");
    eventSkinPreviewImage.hidden = true;
  }
  if (eventSkinPreviewTitle) {
    eventSkinPreviewTitle.textContent = "";
  }
  if (eventSkinPreviewDescription) {
    eventSkinPreviewDescription.textContent = "";
  }
}

function showEventSkinPreview(skin) {
  if (!eventSkinPreview || !skin) {
    clearEventSkinPreview();
    return;
  }
  eventSkinPreview.hidden = false;
  if (eventSkinPreviewTitle) {
    eventSkinPreviewTitle.textContent = skin.label || skin.name || skin.value || "skin";
  }
  if (eventSkinPreviewDescription) {
    eventSkinPreviewDescription.textContent = skin.description || skin.value || "";
  }
  if (eventSkinPreviewImage) {
    const previewUrl = String(skin.previewUrl || "").trim();
    eventSkinPreviewImage.hidden = !previewUrl;
    if (previewUrl) {
      eventSkinPreviewImage.src = previewUrl;
      eventSkinPreviewImage.alt = skin.label || skin.name || "skin preview";
    } else {
      eventSkinPreviewImage.removeAttribute("src");
      eventSkinPreviewImage.alt = "";
    }
  }
}

function eventSkinCard(skin) {
  const card = document.createElement("div");
  card.className = "event-skin-card";
  card.classList.toggle("is-selected", Boolean(skin.value && skin.value === appSettings.eventSkin));

  const thumb = document.createElement("div");
  thumb.className = "event-skin-thumb";
  if (skin.previewUrl) {
    const image = document.createElement("img");
    image.alt = skin.label || skin.name || "skin preview";
    image.src = skin.previewUrl;
    thumb.appendChild(image);
  } else {
    const placeholder = document.createElement("div");
    placeholder.className = "event-skin-thumb-placeholder";
    placeholder.textContent = "preview";
    thumb.appendChild(placeholder);
  }

  const title = document.createElement("div");
  title.className = "event-skin-card-title";
  title.textContent = skin.label || skin.name || skin.value || "skin";
  title.title = title.textContent;

  const description = document.createElement("div");
  description.className = "event-skin-card-description";
  description.textContent = skin.description || skin.value || "";

  const actions = document.createElement("div");
  actions.className = "event-skin-card-actions";
  const selectButton = document.createElement("button");
  selectButton.type = "button";
  selectButton.textContent = skin.value === appSettings.eventSkin ? "選択中" : "選択";
  selectButton.disabled = skin.value === appSettings.eventSkin;
  selectButton.addEventListener("click", (event) => {
    event.stopPropagation();
    setEventSkinSelection(skin, "event-skin-selected");
    renderEventSkinList(eventSkinCatalog);
    closeEventSkinModal();
    if (saveState) {
      saveState.textContent = "skin selected";
    }
  });
  actions.appendChild(selectButton);

  card.addEventListener("click", () => showEventSkinPreview(skin));
  card.append(thumb, title, description, actions);
  return card;
}

function renderEventSkinList(skins) {
  if (!eventSkinList) {
    return;
  }
  eventSkinList.innerHTML = "";
  for (const skin of skins || []) {
    eventSkinList.appendChild(eventSkinCard(skin));
  }
}

async function requestEventSkins() {
  const response = await fetch("/api/settings/event-skins");
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: `skin load failed: ${response.status}` }));
    throw new Error(error.detail || `skin load failed: ${response.status}`);
  }
  return response.json();
}

async function loadEventSkinsForModal() {
  setEventSkinStatus("読み込み中...");
  clearEventSkinPreview();
  renderEventSkinList([]);
  try {
    const payload = await requestEventSkins();
    eventSkinCatalog = Array.isArray(payload.skins) ? payload.skins : [];
    if (payload.ok === false) {
      setEventSkinStatus(payload.message || "スキン一覧を取得できませんでした。", "error");
      return;
    }
    if (eventSkinCatalog.length === 0) {
      setEventSkinStatus(payload.message || "表示できるスキンがありません。", "empty");
      return;
    }
    const sourceLabel = payload.source === "local-fallback"
      ? "manifest URL未設定のためローカルfallbackを表示しています。"
      : "";
    setEventSkinStatus(sourceLabel);
    renderEventSkinList(eventSkinCatalog);
    const selected = eventSkinCatalog.find((skin) => skin.value === appSettings.eventSkin) || eventSkinCatalog[0];
    showEventSkinPreview(selected);
  } catch (error) {
    eventSkinCatalog = [];
    setEventSkinStatus(error.message || "スキン一覧を取得できませんでした。", "error");
    logEvent("error", "event-skin-load-error", { message: error.message });
  }
}

function openEventSkinModal() {
  if (!eventSkinModal) {
    return;
  }
  eventSkinLastFocusedElement = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  eventSkinModal.hidden = false;
  loadEventSkinsForModal();
  if (eventSkinCloseButton) {
    eventSkinCloseButton.focus();
  }
  logEvent("info", "event-skin-modal-open");
}

function closeEventSkinModal() {
  if (!eventSkinModal || eventSkinModal.hidden) {
    return;
  }
  eventSkinModal.hidden = true;
  clearEventSkinPreview();
  if (eventSkinLastFocusedElement && document.contains(eventSkinLastFocusedElement)) {
    eventSkinLastFocusedElement.focus();
  }
  eventSkinLastFocusedElement = null;
  logEvent("info", "event-skin-modal-close");
}

async function saveConversationAutoSummarySetting() {
  const enabled = conversationAutoSummaryInput ? conversationAutoSummaryInput.checked : appSettings.autoSummaryEnabled;
  const turns = conversationAutoSummaryTurnsInput ? conversationAutoSummaryTurnsInput.value : appSettings.autoSummaryTurns;
  setConversationAutoSummary(enabled, turns, "set-conversation-auto-summary-local");
  const response = await fetch("/api/settings/conversation-auto-summary", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      enabled: appSettings.autoSummaryEnabled,
      turns: appSettings.autoSummaryTurns,
    }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "auto summary save failed" }));
    throw new Error(error.detail || "auto summary save failed");
  }
  const data = await response.json();
  appSettings.autoSummaryEnabled = data.autoSummaryEnabled !== false;
  appSettings.autoSummaryTurns = normalizeConversationAutoSummaryTurns(data.autoSummaryTurns);
  applyTitleStyleSettings(data);
  applyArrangeSettings(data);
  syncSettingsInputs();
  saveStoredSettings();
  logEvent("info", "set-conversation-auto-summary-saved", {
    enabled: appSettings.autoSummaryEnabled,
    turns: appSettings.autoSummaryTurns,
  });
}

async function refreshConversationSounds() {
  if (!conversationSoundSelect && !inputSoundSelect) {
    return;
  }
  try {
    const response = await fetch("/api/settings");
    if (!response.ok) {
      throw new Error(`settings load failed: ${response.status}`);
    }
    const data = await response.json();
    availableConversationSounds = data.sounds || [];
    appSettings.conversationSound = data.conversationSound || "";
    appSettings.conversationSoundVolume = normalizeConversationSoundVolume(data.conversationSoundVolume);
    appSettings.inputSound = data.inputSound || "";
    appSettings.inputSoundVolume = normalizeConversationSoundVolume(data.inputSoundVolume);
    appSettings.restartVisibleConsole = Boolean(data.restartVisibleConsole);
    appSettings.darkMode = Boolean(data.darkMode);
    applyDarkMode(appSettings.darkMode);
    appSettings.autoSummaryEnabled = data.autoSummaryEnabled !== false;
    appSettings.autoSummaryTurns = normalizeConversationAutoSummaryTurns(data.autoSummaryTurns);
    applyTitleStyleSettings(data);
    applyArrangeSettings(data);
    stopConversationChunkSound("conversation-settings-refreshed");
    stopInputWaitingSound("input-settings-refreshed");
    conversationChunkAudio = null;
    inputWaitingAudio = null;
    fillSoundSelect(conversationSoundSelect, availableConversationSounds);
    fillSoundSelect(inputSoundSelect, availableConversationSounds);
    syncSettingsInputs();
    saveStoredSettings();
    logEvent("debug", "conversation-settings-loaded", {
      count: availableConversationSounds.length,
      sound: appSettings.conversationSound,
      volume: appSettings.conversationSoundVolume,
      inputSound: appSettings.inputSound,
      inputVolume: appSettings.inputSoundVolume,
      restartVisibleConsole: appSettings.restartVisibleConsole,
      darkMode: appSettings.darkMode,
      autoSummaryEnabled: appSettings.autoSummaryEnabled,
      autoSummaryTurns: appSettings.autoSummaryTurns,
      soundRoot: data.soundRoot,
    });
  } catch (error) {
    logEvent("warn", "conversation-sounds-load-error", { message: error.message });
  }
}

function fillSoundSelect(select, sounds) {
  if (!select) {
    return;
  }
  select.innerHTML = "";
  const none = document.createElement("option");
  none.value = "";
  none.textContent = "なし";
  select.appendChild(none);
  for (const sound of sounds || []) {
    const option = document.createElement("option");
    option.value = sound.name;
    option.textContent = sound.name;
    select.appendChild(option);
  }
}

function conversationSoundUrl() {
  const sound = availableConversationSounds.find((item) => item.name === appSettings.conversationSound);
  return sound?.url || "";
}

function inputSoundUrl() {
  const sound = availableConversationSounds.find((item) => item.name === appSettings.inputSound);
  return sound?.url || "";
}

function setConversationAudioState(kind, state, sound = "") {
  const root = document.documentElement;
  const prefix = kind === "input" ? "inputSound" : "conversationSound";
  root.dataset[`${prefix}State`] = state;
  root.dataset[`${prefix}Name`] = sound || "";
  root.classList.toggle(`${kind}-sound-playing`, state === "playing");
}

function ensureConversationChunkAudio(url) {
  if (!conversationChunkAudio || conversationChunkAudio.dataset?.url !== url) {
    stopConversationChunkSound("conversation-sound-source-changed");
    conversationChunkAudio = new Audio(url);
    conversationChunkAudio.dataset.url = url;
    conversationChunkAudio.preload = "auto";
    conversationChunkAudio.loop = true;
  }
  conversationChunkAudio.volume = appSettings.conversationSoundVolume;
  return conversationChunkAudio;
}

function ensureInputWaitingAudio(url) {
  if (!inputWaitingAudio || inputWaitingAudio.dataset?.url !== url) {
    stopInputWaitingSound("input-sound-source-changed");
    inputWaitingAudio = new Audio(url);
    inputWaitingAudio.dataset.url = url;
    inputWaitingAudio.preload = "auto";
    inputWaitingAudio.loop = true;
  }
  inputWaitingAudio.volume = appSettings.inputSoundVolume;
  return inputWaitingAudio;
}

function startConversationChunkSound() {
  const url = conversationSoundUrl();
  if (!url || appSettings.conversationSoundVolume <= 0) {
    setConversationAudioState("conversation", "disabled", appSettings.conversationSound);
    return;
  }
  const audio = ensureConversationChunkAudio(url);
  if (conversationSoundIsPlaying && !audio.paused) {
    setConversationAudioState("conversation", "playing", appSettings.conversationSound);
    return;
  }
  conversationSoundIsPlaying = true;
  setConversationAudioState("conversation", "starting", appSettings.conversationSound);
  if (!audio.paused || audio.ended) {
    audio.currentTime = 0;
  }
  audio.play().then(() => {
    setConversationAudioState("conversation", "playing", appSettings.conversationSound);
  }).catch((error) => {
    conversationSoundIsPlaying = false;
    setConversationAudioState("conversation", "blocked", appSettings.conversationSound);
    logEvent("warn", "conversation-sound-play-error", { message: error.message, sound: appSettings.conversationSound });
  });
}

function startInputWaitingSound(owner = "") {
  const url = inputSoundUrl();
  if (!url || appSettings.inputSoundVolume <= 0) {
    setConversationAudioState("input", "disabled", appSettings.inputSound);
    return;
  }
  const audio = ensureInputWaitingAudio(url);
  inputWaitingSoundOwner = owner || inputWaitingSoundOwner || "conversation";
  if (inputSoundIsPlaying && !audio.paused) {
    setConversationAudioState("input", "playing", appSettings.inputSound);
    return;
  }
  inputSoundIsPlaying = true;
  setConversationAudioState("input", "starting", appSettings.inputSound);
  if (!audio.paused || audio.ended) {
    audio.currentTime = 0;
  }
  audio.play().then(() => {
    setConversationAudioState("input", "playing", appSettings.inputSound);
  }).catch((error) => {
    inputSoundIsPlaying = false;
    inputWaitingSoundOwner = "";
    setConversationAudioState("input", "blocked", appSettings.inputSound);
    logEvent("warn", "input-sound-play-error", { message: error.message, sound: appSettings.inputSound });
  });
}

function resumeActiveConversationAudio(reason = "conversation-audio-resume") {
  if ((visibleConversationRequest() || managementConversationWaitingKeys.size > 0) && inputSoundIsPlaying && inputWaitingAudio?.paused) {
    inputWaitingAudio.play().catch((error) => {
      inputSoundIsPlaying = false;
      logEvent("warn", "input-sound-resume-error", { message: error.message, reason, sound: appSettings.inputSound });
    });
  }
  if (conversationTypingNodeId && conversationSoundIsPlaying && conversationChunkAudio?.paused) {
    conversationChunkAudio.play().catch((error) => {
      conversationSoundIsPlaying = false;
      logEvent("warn", "conversation-sound-resume-error", { message: error.message, reason, sound: appSettings.conversationSound });
    });
  }
}

function stopConversationChunkSound(reason = "conversation-sound-stop") {
  if (!conversationChunkAudio && !conversationSoundIsPlaying) {
    setConversationAudioState("conversation", "stopped", appSettings.conversationSound);
    return;
  }
  const audio = conversationChunkAudio;
  conversationSoundIsPlaying = false;
  setConversationAudioState("conversation", "stopped", appSettings.conversationSound);
  if (!audio) {
    return;
  }
  audio.pause();
  try {
    audio.currentTime = 0;
  } catch (error) {
    logEvent("warn", "conversation-sound-reset-error", { message: error.message, reason });
  }
}

function stopInputWaitingSound(reason = "input-sound-stop", owner = "") {
  if (!inputWaitingAudio && !inputSoundIsPlaying) {
    setConversationAudioState("input", "stopped", appSettings.inputSound);
    return;
  }
  if (owner && inputWaitingSoundOwner && inputWaitingSoundOwner !== owner) {
    logEvent("debug", "input-sound-stop-ignored-owner-mismatch", {
      reason,
      owner,
      currentOwner: inputWaitingSoundOwner,
    });
    return;
  }
  const audio = inputWaitingAudio;
  inputSoundIsPlaying = false;
  inputWaitingSoundOwner = "";
  setConversationAudioState("input", "stopped", appSettings.inputSound);
  if (!audio) {
    return;
  }
  audio.pause();
  try {
    audio.currentTime = 0;
  } catch (error) {
    logEvent("warn", "input-sound-reset-error", { message: error.message, reason });
  }
}

async function saveConversationSoundSetting(name) {
  setConversationSound(name, "set-conversation-sound-local");
  const response = await fetch("/api/settings/conversation-sound", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ conversationSound: name || "" }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "sound save failed" }));
    throw new Error(error.detail || "sound save failed");
  }
  const data = await response.json();
  availableConversationSounds = data.sounds || [];
  appSettings.conversationSound = data.conversationSound || "";
  appSettings.conversationSoundVolume = normalizeConversationSoundVolume(data.conversationSoundVolume);
  appSettings.inputSound = data.inputSound || "";
  appSettings.inputSoundVolume = normalizeConversationSoundVolume(data.inputSoundVolume);
  appSettings.autoSummaryEnabled = data.autoSummaryEnabled !== false;
  appSettings.autoSummaryTurns = normalizeConversationAutoSummaryTurns(data.autoSummaryTurns);
  applyTitleStyleSettings(data);
  applyArrangeSettings(data);
  stopConversationChunkSound("conversation-sound-saved");
  conversationChunkAudio = null;
  syncSettingsInputs();
  saveStoredSettings();
  logEvent("info", "set-conversation-sound-saved", { sound: appSettings.conversationSound });
}

async function saveConversationSoundVolumeSetting(value) {
  setConversationSoundVolume(value, "set-conversation-volume-local");
  const response = await fetch("/api/settings/conversation-sound-volume", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ conversationSoundVolume: appSettings.conversationSoundVolume }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "volume save failed" }));
    throw new Error(error.detail || "volume save failed");
  }
  const data = await response.json();
  appSettings.conversationSoundVolume = normalizeConversationSoundVolume(data.conversationSoundVolume);
  applyTitleStyleSettings(data);
  syncSettingsInputs();
  saveStoredSettings();
  logEvent("info", "set-conversation-volume-saved", { volume: appSettings.conversationSoundVolume });
}

async function saveInputSoundSetting(name) {
  setInputSound(name, "set-input-sound-local");
  const response = await fetch("/api/settings/input-sound", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ inputSound: name || "" }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "input sound save failed" }));
    throw new Error(error.detail || "input sound save failed");
  }
  const data = await response.json();
  availableConversationSounds = data.sounds || [];
  appSettings.conversationSound = data.conversationSound || "";
  appSettings.conversationSoundVolume = normalizeConversationSoundVolume(data.conversationSoundVolume);
  appSettings.inputSound = data.inputSound || "";
  appSettings.inputSoundVolume = normalizeConversationSoundVolume(data.inputSoundVolume);
  appSettings.autoSummaryEnabled = data.autoSummaryEnabled !== false;
  appSettings.autoSummaryTurns = normalizeConversationAutoSummaryTurns(data.autoSummaryTurns);
  applyTitleStyleSettings(data);
  applyArrangeSettings(data);
  stopInputWaitingSound("input-sound-saved");
  inputWaitingAudio = null;
  syncSettingsInputs();
  saveStoredSettings();
  logEvent("info", "set-input-sound-saved", { sound: appSettings.inputSound });
}

async function saveInputSoundVolumeSetting(value) {
  setInputSoundVolume(value, "set-input-volume-local");
  const response = await fetch("/api/settings/input-sound-volume", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ inputSoundVolume: appSettings.inputSoundVolume }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "input volume save failed" }));
    throw new Error(error.detail || "input volume save failed");
  }
  const data = await response.json();
  appSettings.inputSoundVolume = normalizeConversationSoundVolume(data.inputSoundVolume);
  applyTitleStyleSettings(data);
  syncSettingsInputs();
  saveStoredSettings();
  logEvent("info", "set-input-volume-saved", { volume: appSettings.inputSoundVolume });
}

async function saveDarkModeSetting(enabled) {
  setDarkMode(enabled, "set-dark-mode-local");
  const response = await fetch("/api/settings/dark-mode", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ darkMode: Boolean(enabled) }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "dark mode save failed" }));
    throw new Error(error.detail || "dark mode save failed");
  }
  const data = await response.json();
  setDarkMode(Boolean(data.darkMode), "set-dark-mode-saved");
}

var titleStyleSaveTimer = null;

async function saveTitleStyleSettings(reason = "title-style-settings") {
  const response = await fetch("/api/settings/title-style", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(titleStylePayload()),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "title style save failed" }));
    throw new Error(error.detail || "title style save failed");
  }
  const data = await response.json();
  applyTitleStyleSettings(data);
  syncSettingsInputs();
  saveStoredSettings();
  logEvent("info", "title-style-settings-saved", {
    message: "title style settings saved",
    reason,
    ...titleStylePayload(),
  });
}

function updateTitleStyleSettings(reason = "title-style-settings-change", options = {}) {
  setTitleStyleFromInputs(reason);
  if (titleStyleSaveTimer) {
    window.clearTimeout(titleStyleSaveTimer);
    titleStyleSaveTimer = null;
  }
  const delay = Number.isFinite(Number(options.delayMs)) ? Number(options.delayMs) : 220;
  titleStyleSaveTimer = window.setTimeout(() => {
    titleStyleSaveTimer = null;
    saveTitleStyleSettings(reason).catch((error) => {
      logEvent("error", "title-style-settings-save-error", { message: error.message, reason });
      console.error(error);
      refreshConversationSounds();
    });
  }, delay);
}

function arrangeSettingsPayload() {
  return {
    arrangeSpacing: appSettings.arrangeChildSpacing,
    arrangeSize: appSettings.arrangeChildSize,
    arrangeResizeParents: appSettings.arrangeResizeParents,
    arrangeRecursive: appSettings.arrangeRecursive,
    arrangeChildSpacing: appSettings.arrangeChildSpacing,
    arrangeChildSize: appSettings.arrangeChildSize,
    arrangeNestedChildSize: appSettings.arrangeNestedChildSize,
    nestedLayerScale: appSettings.nestedLayerScale,
    arrangeWorldParentSpacing: appSettings.arrangeWorldParentSpacing,
    arrangeWorldParentSize: appSettings.arrangeWorldParentSize,
  };
}

async function savePanelArrangeSettings(reason = "panel-arrange-settings") {
  const response = await fetch("/api/settings/arrange", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(arrangeSettingsPayload()),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "arrange save failed" }));
    throw new Error(error.detail || "arrange save failed");
  }
  const data = await response.json();
  applyTitleStyleSettings(data);
  applyArrangeSettings(data);
  syncSettingsInputs();
  saveStoredSettings();
  logEvent("info", "panel-arrange-settings-saved", {
    message: "panel arrange settings saved",
    reason,
  });
}

function updatePanelArrangeSettings(reason = "panel-arrange-settings-change") {
  appSettings.arrangeResizeParents = panelArrangeResizeParentsInput ? panelArrangeResizeParentsInput.checked : appSettings.arrangeResizeParents;
  appSettings.arrangeRecursive = panelArrangeRecursiveInput ? panelArrangeRecursiveInput.checked : appSettings.arrangeRecursive;
  appSettings.arrangeWorldParentSpacing = normalizeArrangeSpacing(panelArrangeChildSpacingInput?.value);
  appSettings.arrangeWorldParentSize = normalizeArrangeSize(panelArrangeChildSizeInput?.value);
  appSettings.arrangeNestedChildSize = normalizeArrangeSize(panelArrangeNestedChildSizeInput?.value);
  appSettings.nestedLayerScale = normalizeNestedLayerScale(panelNestedLayerScaleInput?.value);
  if (panelArrangeWorldParentSpacingInput) {
    appSettings.arrangeChildSpacing = normalizeArrangeSpacing(panelArrangeWorldParentSpacingInput.value);
  }
  if (panelArrangeWorldParentSizeInput) {
    appSettings.arrangeChildSize = normalizeArrangeSize(panelArrangeWorldParentSizeInput.value);
  }
  document.documentElement.style.setProperty("--nested-layer-scale", appSettings.nestedLayerScale.toFixed(2));
  appSettings.arrangeSpacing = appSettings.arrangeChildSpacing;
  appSettings.arrangeSize = appSettings.arrangeChildSize;
  syncArrangePanelInputs();
  saveStoredSettings();
  savePanelArrangeSettings(reason).catch((error) => {
    logEvent("error", "panel-arrange-settings-save-error", { message: error.message, reason });
    console.error(error);
  });
}

function setConversationSending(enabled) {
  const visibleRequest = syncVisibleConversationRequestState();
  const hasNode = Boolean(conversationNodeId);
  const hasBulkTab = isBulkCommandTab(activeConversationTab());
  const canEdit = conversationCanEditSession();
  const viewBusy = Boolean(visibleRequest) || (hasBulkTab && bulkCommandSending) || (Boolean(enabled) && conversationActiveRequests.size === 0);
  conversationSending = viewBusy;
  sendConversationButton.disabled = (!hasNode && !hasBulkTab) || !canEdit;
  if (sendCodeConversationButton) {
    sendCodeConversationButton.disabled = !hasNode || Boolean(visibleRequest) || !canEdit;
  }
  conversationInput.disabled = (!hasNode && !hasBulkTab) || !canEdit;
  if (newConversationButton) {
    newConversationButton.disabled = !hasNode || Boolean(visibleRequest) || hasBulkTab;
  }
  if (summarizeConversationButton) {
    summarizeConversationButton.disabled = !hasNode || Boolean(visibleRequest) || conversationAutoSummaryInFlight || !canEdit || hasBulkTab;
  }
  if (conversationSessionSelect) {
    conversationSessionSelect.disabled = !hasNode || Boolean(visibleRequest) || Boolean(conversationTypingNodeId) || hasBulkTab;
  }
  const modelSelect = document.getElementById("conversationModelSelect");
  if (modelSelect) modelSelect.disabled = !modelSelect.value;
  const effortSelect = document.getElementById("conversationReasoningSelect");
  if (effortSelect) effortSelect.disabled = !effortSelect.value;
  if (saveButton) {
    saveButton.disabled = false;
  }
  if (saveAsButton) {
    saveAsButton.disabled = false;
  }
  updateConversationCancelButton();
}

function conversationCanCancel() {
  const request = visibleConversationRequest();
  const requestMatchesVisibleConversation = Boolean(
    request?.controller,
  );
  const typingMatchesVisibleConversation = Boolean(
    conversationTypingNodeId
      && conversationTypingTabId
      && activeConversationTabId === conversationTypingTabId
      && conversationNodeId === conversationTypingNodeId,
  );
  return Boolean(
    conversationCancelInFlight
      || requestMatchesVisibleConversation
      || typingMatchesVisibleConversation
      || visibleConversationCancelTarget(),
  );
}

function visibleConversationCancelTarget() {
  if (!conversationNodeId || !conversationCanEditSession()) {
    return null;
  }
  const visibleConversationId = normalizeConversationId(
    conversationViewingSessionId || conversationActiveSessionId,
  );
  const candidates = [...cancellablePowanTargets.values()].filter((target) => {
    if (target?.powanId !== conversationNodeId) {
      return false;
    }
    const targetConversationId = normalizeConversationId(target.conversationId);
    return visibleConversationId === null
      || visibleConversationId === targetConversationId;
  });
  const runTarget = candidates.find((target) => target.targetKind === "run");
  if (runTarget) {
    return runTarget;
  }
  return candidates.find((target) => target.targetKind === "task") || null;
}

function updateConversationCancelButton() {
  if (!cancelConversationButton) {
    return;
  }
  const canCancel = conversationCanCancel();
  cancelConversationButton.hidden = !canCancel;
  cancelConversationButton.disabled = !canCancel || conversationCancelInFlight;
  cancelConversationButton.textContent = conversationCancelInFlight ? "キャンセル中…" : "キャンセル";
  const request = visibleConversationRequest();
  const cancelTarget = visibleConversationCancelTarget();
  const targetNodeId = request?.nodeId || cancelTarget?.powanId || conversationNodeId;
  if (canCancel && targetNodeId) {
    const target = nodeById(targetNodeId);
    cancelConversationButton.title = `${target ? meaningName(target) : "このポワン"}の返事をキャンセル`;
  } else {
    cancelConversationButton.title = "";
  }
  if (conversationSessionSelect) {
    conversationSessionSelect.disabled = !conversationNodeId || Boolean(visibleConversationRequest()) || Boolean(conversationTypingNodeId) || isBulkCommandTab(activeConversationTab());
  }
}

function conversationIsAtBottom() {
  return abcConversationScroll.isAtBottom(conversationLog);
}

function activeConversationScrollState() {
  return activeConversationTabId ? conversationTabState(activeConversationTabId) : null;
}

function setConversationNewMessageIndicator(visible) {
  const state = activeConversationScrollState();
  if (state) {
    state.newMessagesBelow = Boolean(visible);
  }
  if (conversationNewMessageButton) {
    conversationNewMessageButton.hidden = !visible;
  }
}

function syncConversationNewMessageIndicator(state = activeConversationScrollState()) {
  if (conversationNewMessageButton) {
    conversationNewMessageButton.hidden = !Boolean(state?.newMessagesBelow);
  }
}

function captureConversationScrollSnapshot() {
  const snapshot = abcConversationScroll.capture(conversationLog);
  snapshot.newMessagesBelow = Boolean(activeConversationScrollState()?.newMessagesBelow);
  return snapshot;
}

function restoreConversationAfterRender(snapshot, { detectNewMessages = false } = {}) {
  if (!conversationLog || !snapshot) {
    return;
  }
  abcConversationScroll.restore(conversationLog, snapshot);
  conversationAutoFollow = Boolean(snapshot.atBottom);
  const hasNewMessages = !snapshot.atBottom
    && (Boolean(snapshot.newMessagesBelow) || (detectNewMessages && abcConversationScroll.containsNewerMessage(conversationLog, snapshot)));
  setConversationNewMessageIndicator(hasNewMessages);
}

function restoreStoredConversationScrollState(state) {
  if (!conversationLog) {
    return;
  }
  if (state?.scrollSnapshot) {
    restoreConversationAfterRender({
      ...state.scrollSnapshot,
      newMessagesBelow: Boolean(state.newMessagesBelow),
    });
    return;
  }
  if (Number.isFinite(Number(state?.scrollTop))) {
    conversationLog.scrollTop = Number(state.scrollTop);
    conversationAutoFollow = Boolean(state.autoFollow);
    syncConversationNewMessageIndicator(state);
    return;
  }
  followConversationBottom();
}

function followConversationBottom() {
  if (!conversationLog) {
    return;
  }
  conversationAutoFollow = true;
  conversationLog.scrollTop = conversationLog.scrollHeight;
  setConversationNewMessageIndicator(false);
}

function maybeFollowConversationBottom() {
  if (conversationAutoFollow || conversationIsAtBottom()) {
    followConversationBottom();
  }
}

function conversationUserTurnCount() {
  return conversationLog.querySelectorAll(".conversation-message.user").length;
}

function setConversationMessageText(message, role, text = "") {
  const body = message.querySelector(".conversation-message-body");
  const displayText = formatConversationText(role, text);
  const isLong = displayText.length > CONVERSATION_LONG_MESSAGE_LIMIT;
  const visibleText = isLong
    ? `${displayText.slice(0, CONVERSATION_LONG_MESSAGE_LIMIT)}\n\n... 長文を折りたたみ中 (${displayText.length.toLocaleString()}文字)`
    : displayText;
  if (body) {
    renderConversationMessageText(body, visibleText);
  } else {
    message.textContent = visibleText;
  }
  message.dataset.copyText = displayText;
  message.dataset.fullText = displayText;
  message.classList.toggle("collapsed-long", isLong);
  const oldToggle = message.querySelector(".conversation-expand-button");
  if (oldToggle) {
    oldToggle.remove();
  }
  if (isLong) {
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "conversation-expand-button";
    toggle.textContent = "全文を表示";
    toggle.addEventListener("click", () => {
      const expanded = message.classList.toggle("expanded-long");
      renderConversationMessageText(body, expanded ? displayText : visibleText);
      toggle.textContent = expanded ? "折りたたむ" : "全文を表示";
      maybeFollowConversationBottom();
    });
    const copyButton = message.querySelector(".conversation-copy-button");
    if (copyButton) {
      message.insertBefore(toggle, copyButton);
    } else {
      message.appendChild(toggle);
    }
  }
}

function setInputWaitingMessageAnimation(message, text = "入力中...") {
  const body = message.querySelector(".conversation-message-body");
  if (!body) {
    return;
  }
  const displayText = formatConversationText("system", text);
  body.textContent = "";
  [...displayText].forEach((char, index) => {
    const letter = document.createElement("span");
    letter.className = "input-waiting-letter";
    letter.textContent = char;
    letter.style.setProperty("--input-waiting-index", index);
    body.appendChild(letter);
  });
  message.classList.add("typing-indicator");
  message.dataset.copyText = displayText;
}

function shortConversationTargetName(node) {
  const name = meaningName(node);
  return [...name].slice(0, 12).join("");
}

function shortWorkText(value, limit = 24) {
  return [...String(value || "").replace(/\s+/g, " ").trim()].slice(0, limit).join("");
}

function conversationWaitingText(
  node,
  { includeMeaningTree = false, includeDirectChildCode = false, attachmentCount = 0, status = "送信中", workText = "" } = {},
) {
  const parts = [`${shortConversationTargetName(node)}へ${status}`];
  if (workText) {
    parts.push(shortWorkText(workText));
  }
  if (includeMeaningTree) {
    parts.push("全体");
  }
  if (includeDirectChildCode) {
    parts.push("直下コード");
  }
  if (attachmentCount > 0) {
    parts.push(`添付${attachmentCount}`);
  }
  return parts.join(" / ");
}

function powanWorkStatusLabel(status) {
  return {
    received: "受信",
    working: "作業中",
    completed: "完了",
    failed: "失敗",
    cancelled: "キャンセル",
  }[status] || status || "処理中";
}

function powanWorkShortTask(event) {
  return event?.instructionPreview || event?.textPreview || event?.message || "";
}

function powanWorkEventText(event) {
  const base = String(event?.displayMessage || event?.message || "").trim();
  const task = shortWorkText(powanWorkShortTask(event));
  if (base) {
    return task && !base.includes(task) ? `${base} / ${task}` : base;
  }
  const from = event?.from?.meaning || "ユーザー";
  const to = event?.to?.meaning || "ポワン";
  const status = powanWorkStatusLabel(event?.status);
  const head = `${shortWorkText(from, 10)} -> ${shortWorkText(to, 10)} / ${status}`;
  return task ? `${head} / ${task}` : head;
}

function updateConversationPendingWorkText(text) {
  const request = visibleConversationRequest();
  rememberConversationRequestWaitingText(text || "処理中", request);
  if (!request?.pendingMessage || !request.pendingMessage.isConnected) {
    return;
  }
  setInputWaitingMessageAnimation(request.pendingMessage, text || "処理中");
  syncVisibleConversationRequestState();
}

function stopConversationWorkPolling() {
  if (conversationWorkPollTimer) {
    window.clearInterval(conversationWorkPollTimer);
    conversationWorkPollTimer = null;
  }
  conversationWorkPollingActive = false;
}

async function pollConversationWorkEvents() {
  const request = visibleConversationRequest();
  if (!request?.pendingMessage || !request.pendingMessage.isConnected || !conversationWorkPollingActive) {
    stopConversationWorkPolling();
    return;
  }
  const url = `/api/powan-work-events?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}&after=${conversationWorkEventSequence}`;
  const response = await fetch(url);
  if (!response.ok) {
    return;
  }
  const data = await response.json();
  conversationWorkEventSequence = Math.max(conversationWorkEventSequence, Number(data.latestSequence || 0));
  const events = data.events || [];
  if (!events.length) {
    return;
  }
  const matchingEvents = events.filter((event) => event?.to?.id === request.nodeId);
  if (!matchingEvents.length) {
    return;
  }
  const latest = matchingEvents[matchingEvents.length - 1];
  updateConversationPendingWorkText(powanWorkEventText(latest));
}

async function currentPowanWorkEventSequence() {
  const url = `/api/powan-work-events?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}&after=0`;
  const response = await fetch(url);
  if (!response.ok) {
    return conversationWorkEventSequence;
  }
  const data = await response.json();
  return Number(data.latestSequence || 0);
}

function startConversationWorkPolling(afterSequence = conversationWorkEventSequence) {
  stopConversationWorkPolling();
  conversationWorkPollingActive = true;
  conversationWorkEventSequence = Number(afterSequence || 0);
  pollConversationWorkEvents().catch((error) => logEvent("debug", "conversation-work-events-poll-error", { message: error.message }));
  conversationWorkPollTimer = window.setInterval(() => {
    pollConversationWorkEvents().catch((error) => logEvent("debug", "conversation-work-events-poll-error", { message: error.message }));
  }, 500);
}

function liveConversationTargetIsVisible(payload) {
  const nodeId = String(payload?.nodeId || "");
  const conversationId = normalizeConversationId(payload?.conversationId);
  if (!nodeId || conversationNodeId !== nodeId || isBulkCommandTab(activeConversationTab())) {
    return false;
  }
  if (conversationViewingAllSessions) {
    return true;
  }
  const visibleConversationId = normalizeConversationId(conversationViewingSessionId || conversationActiveSessionId);
  return visibleConversationId !== null && conversationId === visibleConversationId;
}

function absorbLiveConversationMessage(messagePayload) {
  if (!messagePayload || typeof messagePayload !== "object") {
    return false;
  }
  const messageId = normalizeConversationMessageId(messagePayload.id);
  if (messageId !== null && conversationHasMessageId(messageId)) {
    return false;
  }
  const role = String(messagePayload.role || "system");
  const text = String(messagePayload.text || "");
  const optimistic = findOptimisticConversationMessage(role, text);
  if (optimistic && messageId !== null) {
    optimistic.dataset.messageId = String(messageId);
    rememberConversationMessageId(messageId);
    return true;
  }
  appendConversationMessage(role, text, { messageId });
  return true;
}

function managementConversationWaitingKey(payload) {
  if (String(payload?.source || "") !== "management-api") {
    return "";
  }
  const nodeId = String(payload?.nodeId || "");
  const conversationId = normalizeConversationId(payload?.conversationId);
  return nodeId && conversationId ? `${nodeId}:${conversationId}` : "";
}

function startManagementConversationWaiting(payload) {
  const key = managementConversationWaitingKey(payload);
  if (!key || managementConversationWaitingKeys.has(key)) {
    return;
  }
  managementConversationWaitingKeys.add(key);
  document.documentElement.dataset.managementConversationWaitingCount = String(managementConversationWaitingKeys.size);
  startInputWaitingSound("management-api");
  logEvent("info", "management-api-thinking-sound-start", {
    nodeId: String(payload?.nodeId || ""),
    conversationId: normalizeConversationId(payload?.conversationId),
    waitingCount: managementConversationWaitingKeys.size,
  });
}

function finishManagementConversationWaiting(payload, reason = "management-api-thinking-sound-stop") {
  const key = managementConversationWaitingKey(payload);
  if (!key) {
    return;
  }
  managementConversationWaitingKeys.delete(key);
  document.documentElement.dataset.managementConversationWaitingCount = String(managementConversationWaitingKeys.size);
  if (managementConversationWaitingKeys.size > 0) {
    return;
  }
  const manualRequest = conversationActiveRequests.values().next().value || null;
  if (manualRequest?.soundOwner) {
    startInputWaitingSound(manualRequest.soundOwner);
  } else {
    stopInputWaitingSound(reason);
  }
  logEvent("info", reason, {
    nodeId: String(payload?.nodeId || ""),
    conversationId: normalizeConversationId(payload?.conversationId),
  });
}

function finishManagementConversationRunVisuals(payload) {
  const nodeId = String(payload?.nodeId || "");
  const terminalRunId = Number(payload?.runId || payload?.message?.runId || 0);
  const currentRun = runningPowanRuns.get(nodeId);
  const currentRunId = Number(currentRun?.id || 0);
  if (terminalRunId > 0 && currentRunId > 0 && terminalRunId !== currentRunId) {
    logEvent("debug", "stale-run-terminal-visual-ignored", {
      nodeId,
      terminalRunId,
      currentRunId,
    });
    return;
  }
  const tab = conversationTabForNode(nodeId);
  runningPowanRuns.delete(nodeId);
  schedulePowanFaceRefresh([nodeId], "management-api-conversation-finished-face");
  if (tab) {
    clearConversationTabRunningStatus(tab.id, nodeId);
  }
  if (
    activeConversationTabId === tab?.id
    && conversationNodeId === nodeId
    && conversationPendingMessage?.isConnected
    && String(conversationPendingMessage.dataset.pendingKey || "").startsWith("run:")
  ) {
    conversationPendingMessage.remove();
    conversationPendingMessage = null;
  }
  finishManagementConversationWaiting(payload);
}

function markInactiveConversationMessage(payload) {
  const nodeId = String(payload?.nodeId || "");
  const conversationId = normalizeConversationId(payload?.conversationId);
  const tab = conversationTabForNode(nodeId);
  if (!tab || tab.id === activeConversationTabId) {
    return;
  }
  const state = conversationTabState(tab.id);
  state.nodeId = nodeId;
  state.activeSessionId = conversationId;
  state.viewingSessionId = conversationId;
  state.viewingAllSessions = false;
  const failed = conversationEventIsFailure(payload);
  markConversationTabAttention(
    tab.id,
    nodeId,
    failed ? "error" : "reply",
    failed ? "処理が失敗して停止しました" : "新しい会話が届きました",
    conversationId,
  );
}

function handleConversationEventMessage(payload) {
  if (payload?.uiAction === "open-conversation") {
    const nodeId = String(payload?.nodeId || "");
    const opened = openConversationTabForNode(nodeId, { reason: "management-api-conversation-open" });
    if (opened) {
      powanExplorer.setSelected(nodeId, "management-api-conversation-select");
      expandConversationPanel("management-api-conversation-expand");
      logEvent("info", "management-api-conversation-visible", {
        nodeId,
        conversationId: normalizeConversationId(payload?.conversationId),
      });
    }
    return;
  }
  const message = payload?.message;
  if (!message || typeof message !== "object") {
    return;
  }
  const role = String(message.role || "system");
  const managementEvent = String(payload?.source || "") === "management-api";
  const committedTerminalEvent = String(payload?.kind || message.kind || "") === "run_terminal_committed";
  if (managementEvent && role === "user") {
    startManagementConversationWaiting(payload);
  }
  if (committedTerminalEvent || (managementEvent && (role === "assistant" || conversationEventIsFailure(payload)))) {
    finishManagementConversationRunVisuals(payload);
  }
  if (liveConversationTargetIsVisible(payload)) {
    if (managementEvent && role === "assistant") {
      const messageId = normalizeConversationMessageId(message.id);
      if (!conversationHasMessageId(messageId)) {
        typeConversationReply(
          String(payload?.nodeId || ""),
          String(message.text || ""),
          () => maybeAutoSummarizeConversation(String(payload?.nodeId || "")),
          { messageId },
        );
      }
      refreshConversationSessions(String(payload?.nodeId || ""), payload?.conversationId);
      return;
    }
    const added = absorbLiveConversationMessage(message);
    if (conversationEventIsFailure(payload)) {
      const tab = activeConversationTab();
      if (tab?.nodeId === String(payload?.nodeId || "")) {
        markConversationTabAttention(tab.id, tab.nodeId, "error", "処理が失敗して停止しました", normalizeConversationId(payload?.conversationId));
      }
    }
    if (added && String(message.role || "") === "assistant") {
      stopInputWaitingSound("conversation-live-assistant", visibleConversationRequest()?.soundOwner || "");
    }
    return;
  }
  if (managementEvent && role === "assistant") {
    typeConversationReplyMouthOnly(String(payload?.nodeId || ""), String(message.text || ""));
  }
  markInactiveConversationMessage(payload);
}

function stopConversationEventStream(reason = "conversation-event-stream-stop") {
  if (conversationEventWorkerPort) {
    try {
      conversationEventWorkerPort.postMessage({ type: "disconnect" });
      conversationEventWorkerPort.close();
    } catch (_error) {
      // The shared worker may already be gone during a page reload.
    }
    conversationEventWorkerPort = null;
    conversationEventWorker = null;
  }
  if (conversationEventSource) {
    conversationEventSource.close();
    conversationEventSource = null;
  }
  conversationEventSourceKey = "";
  logEvent("debug", reason, {});
}

function receiveConversationEventPayload(payload) {
  if (!payload || payload.project !== projectName || payload.file !== documentName) {
    return;
  }
  const targetNodeId = String(payload.nodeId || "");
  if (targetNodeId && !nodeById(targetNodeId) && nodeByIdIncludingArchived(targetNodeId)?.archived) {
    return;
  }
  handleConversationEventMessage(payload);
}

function startConversationEventStream(reason = "conversation-event-stream-start") {
  if (!window.EventSource || !projectName || !documentName) {
    return;
  }
  const key = `${projectName}\n${documentName}`;
  if (
    (conversationEventSource || conversationEventWorkerPort)
    && conversationEventSourceKey === key
    && (!conversationEventSource || conversationEventSource.readyState !== EventSource.CLOSED)
  ) {
    return;
  }
  stopConversationEventStream("conversation-event-stream-restart");
  if (typeof SharedWorker === "function") {
    const worker = new SharedWorker(
      "/static/js/conversation_event_worker.js?v=canvas-event-mux-1",
      { name: "abc-canvas-conversation-events" },
    );
    conversationEventWorker = worker;
    conversationEventWorkerPort = worker.port;
    worker.port.onmessage = (event) => {
      const data = event.data || {};
      if (data.type === "conversation-message") {
        receiveConversationEventPayload(data.payload || {});
      } else if (data.type === "stream-error") {
        logEvent("debug", "conversation-event-worker-error", {});
      }
    };
    worker.port.start();
    conversationEventSourceKey = key;
    if (!conversationEventPagehideBound) {
      conversationEventPagehideBound = true;
      window.addEventListener("pagehide", () => stopConversationEventStream("conversation-pagehide"), { once: true });
    }
    logEvent("debug", reason, { key, transport: "shared-worker" });
    return;
  }
  const url = "/api/conversation-events/all";
  const source = new EventSource(url);
  conversationEventSource = source;
  conversationEventSourceKey = key;
  source.addEventListener("conversation-message", (event) => {
    try {
      receiveConversationEventPayload(JSON.parse(event.data || "{}"));
    } catch (error) {
      logEvent("warn", "conversation-event-message-parse-error", { message: error.message });
    }
  });
  source.onerror = () => {
    logEvent("debug", "conversation-event-stream-error", { key });
  };
  logEvent("debug", reason, { key, transport: "direct" });
}

async function writeTextToClipboard(text) {
  if (navigator.clipboard?.writeText) {
    await navigator.clipboard.writeText(text);
    return;
  }
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.left = "-9999px";
  textarea.style.top = "0";
  document.body.appendChild(textarea);
  textarea.select();
  const copied = document.execCommand("copy");
  textarea.remove();
  if (!copied) {
    throw new Error("copy failed");
  }
}

function copyConversationMessage(message, button) {
  const text = message.dataset.copyText || message.querySelector(".conversation-message-body")?.textContent || "";
  if (!text) {
    return;
  }
  writeTextToClipboard(text).then(() => {
    const previous = button.textContent;
    button.textContent = "Copied";
    window.setTimeout(() => {
      button.textContent = previous;
    }, 900);
    logEvent("debug", "conversation-copy-reply", { nodeId: conversationNodeId, length: text.length });
  }).catch((error) => {
    logEvent("error", "conversation-copy-error", { nodeId: conversationNodeId, message: error.message });
  });
}

function conversationAllCopyText() {
  if (!conversationLog) {
    return "";
  }
  return [...conversationLog.querySelectorAll(".conversation-message")]
    .map((message) => {
      const text = message.dataset.copyText || message.querySelector(".conversation-message-body")?.textContent || "";
      if (!text.trim()) {
        return "";
      }
      return `${conversationRoleLabel(message.dataset.role)}:\n${text}`;
    })
    .filter(Boolean)
    .join("\n\n");
}

function copyAllConversationMessages(button) {
  const text = conversationAllCopyText();
  if (!text) {
    saveState.textContent = "copy empty";
    logEvent("debug", "conversation-copy-all-empty", { nodeId: conversationNodeId });
    return;
  }
  writeTextToClipboard(text).then(() => {
    const previous = button.textContent;
    button.textContent = "Copied";
    window.setTimeout(() => {
      button.textContent = previous;
    }, 900);
    logEvent("debug", "conversation-copy-all", {
      nodeId: conversationNodeId,
      length: text.length,
      count: conversationLog.querySelectorAll(".conversation-message").length,
    });
  }).catch((error) => {
    saveState.textContent = "copy error";
    logEvent("error", "conversation-copy-all-error", { nodeId: conversationNodeId, message: error.message });
  });
}

function setConversationPanelCollapsed(collapsed, reason = "conversation-panel-collapse") {
  if (!conversationPanel) {
    return;
  }
  conversationPanelCollapsed = Boolean(collapsed);
  conversationPanel.classList.toggle("collapsed", conversationPanelCollapsed);
  conversationPanel.hidden = false;
  conversationPanel.title = conversationPanelCollapsed ? "クリックで会話を開く" : "";
  logEvent("debug", reason, { nodeId: conversationNodeId, collapsed: conversationPanelCollapsed });
}

function expandConversationPanel(reason = "conversation-expand") {
  if (!conversationPanel || (!conversationNodeId && !activeConversationTabId)) {
    return;
  }
  setConversationPanelCollapsed(false, reason);
  focusConversationInputIfOpen();
}

function focusConversationInputIfOpen() {
  if (!conversationPanelCollapsed && !conversationInput.disabled) {
    conversationInput.focus();
  }
}

function openConversationPanel(nodeId, options = {}) {
  refreshConversationModelPicker(nodeId);
  const { tabMode = "current", tabId = null, reason = "conversation-open" } = options;
  const node = nodeById(nodeId);
  if (!node) {
    return;
  }
  if (activeConversationTabId) {
    rememberConversationTabState(activeConversationTabId);
  }
  let tab = null;
  if (tabMode === "activate" && tabId) {
    tab = conversationTabs.find((item) => item.id === tabId) || null;
  } else if (tabMode === "new") {
    tab = createConversationTab(node.id, "conversation-tab-new-powan");
  } else {
    tab = activeConversationTab() || createConversationTab(node.id, "conversation-tab-current-powan");
    if (tab.nodeId !== node.id) {
      tab.nodeId = node.id;
      conversationTabStates.set(tab.id, {});
    }
  }
  if (!tab) {
    tab = createConversationTab(node.id, "conversation-tab-fallback-powan");
  }
  activeConversationTabId = tab.id;
  tab.nodeId = node.id;
  conversationNodeId = node.id;
  conversationActiveSessionId = null;
  conversationViewingSessionId = null;
  conversationViewingAllSessions = false;
  conversationSessionList = [];
  conversationNodeName.textContent = meaningName(node);
  conversationPanel.hidden = false;
  startConversationEventStream("conversation-open-event-stream");
  setConversationPanelCollapsed(false, "conversation-open-expand");
  conversationAutoFollow = true;
  conversationLog.innerHTML = "";
  const state = restoreConversationDraftState(tab.id);
  syncConversationNewMessageIndicator(state);
  renderConversationTabs();
  updateConversationSessionMode();
  focusConversationInputIfOpen();
  logEvent("debug", reason, { nodeId: node.id, tabId: tab.id, tabMode });
  let loader;
  if (tabMode === "activate" && state.viewingAllSessions) {
    loader = loadAllConversationSessions(node.id);
  } else if (tabMode === "activate" && state.viewingSessionId) {
    loader = loadConversationSession(node.id, state.viewingSessionId);
  } else {
    loader = loadConversationMessages(node.id);
  }
  loader.then(() => restoreConversationScroll(tab.id, node.id, state));
}

function closeConversationPanel(reason = "conversation-close") {
  if (!conversationNodeId) {
    conversationPanel.hidden = true;
    logEvent("debug", reason, { nodeId: null, collapsed: false });
    return;
  }
  rememberConversationTabState(activeConversationTabId);
  setConversationPanelCollapsed(true, reason);
}

function appendConversationMessage(role, text = "", options = {}) {
  const shouldFollow = !options.preserveScroll
    && (Boolean(options.forceFollow) || conversationAutoFollow || conversationIsAtBottom());
  const message = buildConversationMessageElement(role, text, options);
  conversationLog.appendChild(message);
  if (shouldFollow) {
    followConversationBottom();
  } else if (!options.preserveScroll && options.notifyNew !== false) {
    setConversationNewMessageIndicator(true);
  }
  return message;
}

function buildConversationMessageElement(role, text = "", options = {}) {
  const attachments = Array.isArray(options.attachments) ? options.attachments : [];
  const messageId = rememberConversationMessageId(options.messageId);
  const message = document.createElement("div");
  const roleClass = conversationRoleClass(role);
  message.className = `conversation-message ${roleClass}`;
  message.dataset.role = role;
  if (messageId !== null) {
    message.dataset.messageId = String(messageId);
  }
  const body = document.createElement("div");
  body.className = "conversation-message-body";
  message.appendChild(body);
  setConversationMessageText(message, role, text);
  appendConversationAttachmentViews(message, attachments);
  const copyButton = document.createElement("button");
  copyButton.type = "button";
  copyButton.className = "conversation-copy-button";
  copyButton.textContent = "Copy";
  copyButton.title = "この発言をコピー";
  copyButton.addEventListener("click", () => copyConversationMessage(message, copyButton));
  message.appendChild(copyButton);
  return message;
}

function stopConversationTyping() {
  if (conversationTypingTimer) {
    window.clearTimeout(conversationTypingTimer);
    conversationTypingTimer = null;
  }
  stopConversationChunkSound("conversation-typing-stop");
  conversationTypingMouthOpen = false;
  if (conversationTypingNodeId) {
    setPowanSpeaking(conversationTypingNodeId, false);
    conversationTypingNodeId = null;
  } else if (conversationNodeId) {
    setPowanSpeaking(conversationNodeId, false);
  }
  conversationTypingTabId = null;
  updateConversationCancelButton();
}

function powanSpeakingElements(nodeId) {
  const elements = [];
  const direct = nodeElementById(nodeId);
  if (direct) {
    elements.push(direct);
  }
  const selector = `.nested-meaning[data-id="${CSS.escape(nodeId)}"], .nested-preview-meaning[data-id="${CSS.escape(nodeId)}"]`;
  getWorldLayer().querySelectorAll(selector).forEach((element) => {
    if (!elements.includes(element)) {
      elements.push(element);
    }
  });
  return elements;
}

function setPowanSpeaking(nodeId, enabled) {
  if (enabled) {
    conversationTypingMouthOpen = true;
  } else if (conversationTypingNodeId === nodeId || !conversationTypingNodeId) {
    conversationTypingMouthOpen = false;
  }
  for (const element of powanSpeakingElements(nodeId)) {
    element.classList.toggle("speaking", enabled);
    if (!enabled) {
      element.classList.remove("mouth-open", "mouth-closed");
    } else {
      element.classList.toggle("mouth-open", Boolean(conversationTypingMouthOpen));
      element.classList.toggle("mouth-closed", !conversationTypingMouthOpen);
    }
    updatePowanFaceButton(element);
  }
}

function setPowanMouthFrame(nodeId, open) {
  conversationTypingMouthOpen = Boolean(open);
  for (const element of powanSpeakingElements(nodeId)) {
    element.classList.toggle("mouth-open", open);
    element.classList.toggle("mouth-closed", !open);
    updatePowanFaceButton(element);
  }
}

function clearBackgroundSpeaking(nodeId) {
  const timer = conversationBackgroundSpeakingTimers.get(nodeId);
  if (timer) {
    window.clearTimeout(timer);
  }
  conversationBackgroundSpeakingTimers.delete(nodeId);
  conversationBackgroundSpeakingMouthOpenByNode.delete(nodeId);
  for (const element of powanSpeakingElements(nodeId)) {
    element.classList.remove("speaking", "mouth-open", "mouth-closed");
    updatePowanFaceButton(element);
  }
}

function setBackgroundSpeakingFrame(nodeId, open) {
  conversationBackgroundSpeakingMouthOpenByNode.set(nodeId, Boolean(open));
  for (const element of powanSpeakingElements(nodeId)) {
    element.classList.add("speaking");
    element.classList.toggle("mouth-open", Boolean(open));
    element.classList.toggle("mouth-closed", !open);
    updatePowanFaceButton(element);
  }
}

function typeConversationReplyMouthOnly(nodeId, text, onComplete = null) {
  clearBackgroundSpeaking(nodeId);
  const visibleText = formatConversationText("assistant", text || "");
  if (!visibleText.length) {
    if (onComplete) {
      onComplete();
    }
    return;
  }
  let index = 0;
  setBackgroundSpeakingFrame(nodeId, true);
  function tick() {
    const char = visibleText[index];
    const pauseMs = conversationTypingPauseMs(char);
    if (pauseMs > 0) {
      setBackgroundSpeakingFrame(nodeId, false);
      stopConversationChunkSound(char === "\n" ? "conversation-background-line-break-pause" : "conversation-background-punctuation-pause");
    } else {
      setBackgroundSpeakingFrame(nodeId, index % 2 === 0);
      startConversationChunkSound();
    }
    index += 1;
    if (index >= visibleText.length) {
      clearBackgroundSpeaking(nodeId);
      stopConversationChunkSound("conversation-background-mouth-complete");
      logEvent("debug", "conversation-background-mouth-complete", {
        message: `background mouth complete: ${nodeId}, ${visibleText.length} chars`,
        nodeId,
        length: visibleText.length,
      });
      if (onComplete) {
        onComplete();
      }
      return;
    }
    const timer = window.setTimeout(tick, pauseMs || 32);
    conversationBackgroundSpeakingTimers.set(nodeId, timer);
  }
  tick();
}

function conversationTypingPauseMs(char) {
  if (char === "\n") {
    return 0;
  }
  if (char === "、") {
    return 100;
  }
  if (char === "。") {
    return 300;
  }
  return 0;
}

function typeConversationReply(nodeId, text, onComplete = null, options = {}) {
  stopConversationTyping();
  clearBackgroundSpeaking(nodeId);
  const typingTabId = activeConversationTabId;
  const message = options.messageElement || appendConversationMessage("assistant", "", { messageId: options.messageId });
  setConversationMessageText(message, "assistant", "");
  const visibleText = formatConversationText("assistant", text);
  let index = 0;
  conversationTypingNodeId = nodeId;
  conversationTypingTabId = typingTabId;
  conversationTypingMouthOpen = true;
  updateConversationCancelButton();
  setPowanSpeaking(nodeId, true);
  if (!visibleText.length) {
    setConversationMessageText(message, "assistant", "");
    setPowanSpeaking(nodeId, false);
    conversationTypingNodeId = null;
    conversationTypingTabId = null;
    conversationTypingMouthOpen = false;
    updateConversationCancelButton();
    logEvent("debug", "conversation-reply-display-complete", {
      message: `reply display complete: ${nodeId}, 0 chars`,
      nodeId,
      length: 0,
    });
    if (onComplete) {
      onComplete();
    }
    return;
  }
  function tick() {
    if (activeConversationTabId !== typingTabId || conversationNodeId !== nodeId) {
      logEvent("warn", "conversation-reply-display-aborted-node-changed", {
        message: `reply display skipped: target changed ${typingTabId}/${nodeId} -> ${activeConversationTabId || "none"}/${conversationNodeId || "none"}`,
        tabId: typingTabId,
        nodeId,
        currentTabId: activeConversationTabId,
        currentNodeId: conversationNodeId,
        typedLength: index,
        length: visibleText.length,
      });
      setPowanSpeaking(nodeId, false);
      stopConversationChunkSound("conversation-node-changed");
      conversationTypingNodeId = null;
      conversationTypingTabId = null;
      conversationTypingMouthOpen = false;
      updateConversationCancelButton();
      return;
    }
    const char = visibleText[index];
    setConversationMessageText(message, "assistant", visibleText.slice(0, index + 1));
    maybeFollowConversationBottom();
    const pauseMs = conversationTypingPauseMs(char);
    if (pauseMs > 0) {
      setPowanMouthFrame(nodeId, false);
      stopConversationChunkSound(char === "\n" ? "conversation-line-break-pause" : "conversation-punctuation-pause");
    } else {
      setPowanMouthFrame(nodeId, index % 2 === 0);
      startConversationChunkSound();
    }
    index += 1;
    if (index >= visibleText.length) {
      conversationTypingTimer = null;
      stopConversationChunkSound("conversation-typing-complete");
      setPowanSpeaking(nodeId, false);
      conversationTypingNodeId = null;
      conversationTypingTabId = null;
      conversationTypingMouthOpen = false;
      updateConversationCancelButton();
      logEvent("debug", "conversation-reply-display-complete", {
        message: `reply display complete: ${nodeId}, ${visibleText.length} chars`,
        nodeId,
        length: visibleText.length,
      });
      if (onComplete) {
        onComplete();
      }
      return;
    }
    conversationTypingTimer = window.setTimeout(tick, pauseMs || 32);
  }
  tick();
}

function rememberInactiveConversationReply(tabId, nodeId, conversationId) {
  const tab = conversationTabs.find((item) => item.id === tabId);
  if (!tab || tab.nodeId !== nodeId) {
    return;
  }
  const state = conversationTabState(tab.id);
  state.nodeId = nodeId;
  state.activeSessionId = normalizeConversationId(conversationId);
  state.viewingSessionId = normalizeConversationId(conversationId);
  state.viewingAllSessions = false;
  state.autoFollow = true;
  markConversationTabAttention(tab.id, nodeId, "reply", "返事が届きました", conversationId);
  logEvent("debug", "conversation-inactive-tab-reply-remembered", {
    tabId: tab.id,
    nodeId,
    conversationId: normalizeConversationId(conversationId),
  });
}

async function startNewConversationSession(nodeId, reason = "conversation-new-session") {
  const node = nodeById(nodeId);
  if (!node) {
    return;
  }
  setConversationSending(true);
  try {
    const data = await requestNewConversationSession(node.id);
    if (conversationNodeId !== node.id) {
      logEvent("debug", "conversation-new-session-skipped", {
        message: `new session skipped: node changed ${node.id} -> ${conversationNodeId || "none"}`,
        nodeId: node.id,
        currentNodeId: conversationNodeId,
      });
      return;
    }
    conversationActiveSessionId = normalizeConversationId(data.conversationId);
    conversationViewingSessionId = normalizeConversationId(data.conversationId);
    conversationViewingAllSessions = false;
    conversationLog.innerHTML = "";
    resetConversationMessageIds();
    conversationAutoFollow = true;
    for (const message of data.messages || []) {
      appendConversationMessage(message.role, message.text || "", { messageId: message.id });
    }
    appendConversationMessage("system", "新規セッションを開始しました", { forceFollow: true });
    rememberConversationTabState(activeConversationTabId);
    renderConversationTabs();
    refreshConversationSessions(node.id, data.conversationId);
    logEvent("info", reason, {
      message: `new session ready: ${node.id}/${data.conversationId}`,
      nodeId: node.id,
      conversationId: data.conversationId,
    });
  } catch (error) {
    appendConversationMessage("system", `新規セッションを開始できなかった: ${error.message}`, { forceFollow: true });
    logEvent("error", "conversation-new-session-error", { nodeId: node.id, message: error.message });
  } finally {
    setConversationSending(false);
    if (conversationNodeId === node.id) {
      focusConversationInputIfOpen();
    }
  }
}

async function summarizeConversationIntoNewSession(nodeId, reason = "conversation-summarize") {
  const node = nodeById(nodeId);
  if (!node || conversationAutoSummaryInFlight) {
    return;
  }
  conversationAutoSummaryInFlight = true;
  setConversationSending(true);
  const pending = appendConversationMessage("system", "要約中...", { forceFollow: true });
  pending.classList.add("pending");
  try {
    const data = await requestConversationSummary(node.id);
    if (conversationNodeId !== node.id) {
      logEvent("debug", "conversation-summary-skipped", {
        message: `summary skipped: node changed ${node.id} -> ${conversationNodeId || "none"}`,
        nodeId: node.id,
        currentNodeId: conversationNodeId,
      });
      return;
    }
    conversationActiveSessionId = normalizeConversationId(data.conversationId);
    conversationViewingSessionId = normalizeConversationId(data.conversationId);
    conversationViewingAllSessions = false;
    conversationLog.innerHTML = "";
    resetConversationMessageIds();
    conversationAutoFollow = true;
    for (const message of data.messages || []) {
      appendConversationMessage(message.role, message.text || "", { messageId: message.id });
    }
    if (!(data.messages || []).length) {
      appendConversationMessage("system", "要約できる会話がまだありません", { forceFollow: true });
    }
    rememberConversationTabState(activeConversationTabId);
    renderConversationTabs();
    refreshConversationSessions(node.id, data.conversationId);
    logEvent("info", reason, {
      message: `summary session ready: ${node.id}/${data.conversationId}, ${(data.summary || "").length} chars`,
      nodeId: node.id,
      conversationId: data.conversationId,
      summaryLength: (data.summary || "").length,
    });
  } catch (error) {
    pending.remove();
    appendConversationMessage("system", `会話を要約できなかった: ${error.message}`, { forceFollow: true });
    logEvent("error", "conversation-summary-error", { nodeId: node.id, message: error.message });
  } finally {
    conversationAutoSummaryInFlight = false;
    setConversationSending(false);
    if (conversationNodeId === node.id) {
      focusConversationInputIfOpen();
    }
  }
}

function maybeAutoSummarizeConversation(nodeId) {
  if (
    !appSettings.autoSummaryEnabled
    || !conversationCanEditSession()
    || conversationAutoSummaryInFlight
    || conversationUserTurnCount() < appSettings.autoSummaryTurns
  ) {
    return;
  }
  summarizeConversationIntoNewSession(nodeId, "conversation-auto-summarize");
}

function markConversationPendingCancelled(text) {
  const request = visibleConversationRequest();
  const pendingMessage = request?.pendingMessage || conversationPendingMessage;
  if (!pendingMessage || !pendingMessage.isConnected) {
    return false;
  }
  setConversationMessageText(pendingMessage, "system", text);
  pendingMessage.classList.remove("pending");
  return true;
}

function cancelQueuedConversationSends(nodeId, tabId, conversationId) {
  const targetConversationId = normalizeConversationId(conversationId);
  const remaining = [];
  let cancelled = 0;
  for (const send of conversationQueuedSends) {
    const sendConversationId = normalizeConversationId(send?.conversationId);
    const sameConversation = targetConversationId !== null && sendConversationId !== null
      ? targetConversationId === sendConversationId
      : send?.tabId === tabId;
    if (send?.nodeId !== nodeId || !sameConversation) {
      remaining.push(send);
      continue;
    }
    cancelled += 1;
    if (send.statusMessage?.isConnected) {
      setConversationMessageText(send.statusMessage, "system", "送信待ちの追加指示をキャンセルしました");
      send.statusMessage.classList.remove("pending", "typing-indicator");
    }
  }
  conversationQueuedSends = remaining;
  return cancelled;
}

async function cancelConversationReply(reason = "conversation-cancel") {
  if (conversationCancelInFlight) {
    return;
  }
  const request = visibleConversationRequest();
  const cancelTarget = visibleConversationCancelTarget();
  const requestNodeId = request?.nodeId || null;
  const requestTabId = request?.tabId || null;
  const typingNodeId = conversationTypingNodeId;
  const typingTabId = conversationTypingTabId;
  const requestMatchesVisibleConversation = Boolean(
    request?.controller,
  );
  const typingMatchesVisibleConversation = Boolean(
    typingNodeId
      && typingTabId
      && activeConversationTabId === typingTabId
      && conversationNodeId === typingNodeId,
  );
  const targetMatchesVisibleConversation = Boolean(cancelTarget);
  const targetNodeId = requestNodeId || cancelTarget?.powanId || (typingMatchesVisibleConversation ? typingNodeId : null);
  const targetTabId = requestTabId || activeConversationTabId;
  const targetConversationId = normalizeConversationId(
    request?.conversationId || cancelTarget?.conversationId || conversationViewingSessionId || conversationActiveSessionId,
  );
  if (!targetNodeId || (!requestMatchesVisibleConversation && !typingMatchesVisibleConversation && !targetMatchesVisibleConversation)) {
    logEvent("warn", "conversation-cancel-ignored-target-mismatch", {
      reason,
      activeTabId: activeConversationTabId,
      activeNodeId: conversationNodeId,
      requestTabId,
      requestNodeId,
      typingTabId,
      typingNodeId,
    });
    updateConversationCancelButton();
    return;
  }
  conversationCancelInFlight = true;
  updateConversationCancelButton();
  stopInputWaitingSound(reason, request?.soundOwner || "");
  markConversationPendingCancelled("キャンセル中…");
  const queuedCancelled = cancelQueuedConversationSends(targetNodeId, targetTabId, targetConversationId);
  try {
    let cancellation = { cancelled: false, status: "typing" };
    if (requestMatchesVisibleConversation || targetMatchesVisibleConversation) {
      cancellation = await requestCancelPowanTarget(cancelTarget, targetNodeId, reason);
      const cancelled = Boolean(cancellation?.cancelled) || String(cancellation?.status || "") === "cancelled";
      if (!cancelled) {
        const status = String(cancellation?.status || "");
        if (["completed", "failed", "cancelled"].includes(status) || cancellation?.running === false) {
          throw new Error("対象の実行はすでに終了しています");
        }
        throw new Error("サーバーが実行停止を確認できませんでした");
      }
      if (requestMatchesVisibleConversation) {
        request.cancelRequested = true;
        syncVisibleConversationRequestState();
        request.controller.abort();
      }
    }
    if (typingMatchesVisibleConversation) {
      stopConversationTyping();
    }
    const cancelledAt = new Date().toLocaleTimeString("ja-JP", { hour12: false });
    const notice = `実行をキャンセルしました（${cancelledAt}）${queuedCancelled ? ` / 送信待ち ${queuedCancelled}件も取消` : ""}`;
    try {
      await persistConversationCancellation(targetNodeId, notice);
      if (activeConversationTabId === targetTabId && conversationNodeId === targetNodeId) {
        await loadConversationMessages(targetNodeId);
      }
    } catch (messageError) {
      if (!markConversationPendingCancelled(notice)) {
        appendConversationMessage("system", notice, { forceFollow: true });
      }
      logEvent("warn", "conversation-cancel-message-save-error", {
        nodeId: targetNodeId,
        message: messageError.message,
      });
    }
    await refreshRunningAgentRuns("conversation-cancel-completed");
    logEvent("info", "conversation-cancel-completed", {
      reason,
      tabId: targetTabId,
      nodeId: targetNodeId,
      conversationId: targetConversationId,
      targetKind: cancelTarget?.targetKind || null,
      targetId: cancelTarget?.targetId || null,
      queuedCancelled,
    });
  } catch (error) {
    const failureText = `キャンセルできませんでした: ${error.message}`;
    if (!markConversationPendingCancelled(failureText)) {
      appendConversationMessage("system", failureText, { forceFollow: true });
    }
    logEvent("warn", "conversation-cancel-error", {
      nodeId: targetNodeId,
      targetKind: cancelTarget?.targetKind || null,
      targetId: cancelTarget?.targetId || null,
      message: error.message,
    });
  } finally {
    conversationCancelInFlight = false;
    setConversationSending(false);
    updateConversationCancelButton();
  }
}

titleInput.addEventListener("input", () => {
  if (!selectedId) {
    return;
  }
  powanExplorer.updateMeaning(selectedId, { title: titleInput.value }, {
    renderAfter: true,
    reason: "panel-title-input",
  });
});
bodyInput.addEventListener("input", () => {
  if (!selectedId) {
    return;
  }
  powanExplorer.updateMeaning(selectedId, { body: bodyInput.value }, {
    renderAfter: true,
    reason: "panel-body-input",
  });
});
powanKindInput.addEventListener("change", () => {
  if (!selectedId) {
    return;
  }
  powanExplorer.updateMeaning(selectedId, { powanKind: powanKindInput.value }, {
    renderAfter: false,
    reason: "panel-kind-input",
  });
});
if (panelWorldTab) {
  panelWorldTab.addEventListener("click", () => setPanelTab("world", { reason: "panel-world-tab-click" }));
}
if (panelSettingsTab) {
  panelSettingsTab.addEventListener("click", () => setPanelTab("settings", { reason: "panel-settings-tab-click" }));
}
if (panelHistoryTab) {
  panelHistoryTab.addEventListener("click", () => setPanelTab("history", { reason: "panel-history-tab-click" }));
}
if (panelGitHistoryTab) {
  panelGitHistoryTab.addEventListener("click", () => setPanelTab("git-history", { reason: "panel-git-history-tab-click" }));
}
if (conversationHistorySortSelect) {
  conversationHistorySortSelect.addEventListener("change", () => {
    conversationHistorySort = conversationHistorySortSelect.value || "newest";
    mergeConversationHistoryItems();
    logEvent("debug", "conversation-history-sort-change", { sort: conversationHistorySort });
  });
}
if (conversationHistoryRefreshButton) {
  conversationHistoryRefreshButton.addEventListener("click", () => {
    refreshConversationHistory({ reason: "conversation-history-refresh-button" });
  });
}
if (gitHistoryRefreshButton) {
  gitHistoryRefreshButton.addEventListener("click", () => {
    refreshPowanGitHistory({ reason: "git-history-refresh-button" });
  });
}
if (conversationPanel) {
  conversationPanel.addEventListener("click", (event) => {
    if (!conversationPanelCollapsed) {
      return;
    }
    event.preventDefault();
    expandConversationPanel("conversation-bar-click-expand");
  });
}
closeConversationButton.addEventListener("click", (event) => {
  event.stopPropagation();
  powanExplorer.closeConversation();
});
if (newConversationButton) {
  newConversationButton.addEventListener("click", () => {
    if (conversationNodeId) {
      startNewConversationSession(conversationNodeId);
    }
  });
}
if (summarizeConversationButton) {
  summarizeConversationButton.addEventListener("click", () => {
    if (conversationNodeId) {
      summarizeConversationIntoNewSession(conversationNodeId);
    }
  });
}
if (copyAllConversationButton) {
  copyAllConversationButton.addEventListener("click", () => copyAllConversationMessages(copyAllConversationButton));
}
if (conversationSessionSelect) {
  conversationSessionSelect.addEventListener("change", () => {
    if (!conversationNodeId || !conversationSessionSelect.value) {
      return;
    }
    if (conversationSessionSelect.value === CONVERSATION_ALL_SESSIONS_VALUE) {
      loadAllConversationSessions(conversationNodeId);
    } else {
      loadConversationSession(conversationNodeId, conversationSessionSelect.value);
    }
  });
}
if (conversationAutoSummaryInput) {
  conversationAutoSummaryInput.addEventListener("change", () => {
    saveConversationAutoSummarySetting().catch((error) => {
      logEvent("error", "set-conversation-auto-summary-error", { message: error.message });
      refreshConversationSounds();
    });
  });
}
if (conversationAutoSummaryTurnsInput) {
  conversationAutoSummaryTurnsInput.addEventListener("change", () => {
    saveConversationAutoSummarySetting().catch((error) => {
      logEvent("error", "set-conversation-auto-summary-turns-error", { message: error.message });
      refreshConversationSounds();
    });
  });
}
if (conversationLog) {
  conversationLog.addEventListener("scroll", () => {
    conversationAutoFollow = conversationIsAtBottom();
    const state = activeConversationScrollState();
    if (state) {
      state.autoFollow = conversationAutoFollow;
      state.scrollTop = conversationLog.scrollTop;
    }
    if (conversationAutoFollow) {
      setConversationNewMessageIndicator(false);
    }
  });
  conversationLog.addEventListener(
    "wheel",
    (event) => {
      if (event.deltaY < 0) {
        conversationAutoFollow = false;
      }
    },
    { passive: true },
  );
}
if (conversationNewMessageButton) {
  conversationNewMessageButton.addEventListener("click", () => {
    followConversationBottom();
    conversationLog?.focus?.({ preventScroll: true });
  });
}
if (conversationInput) {
  conversationInput.addEventListener("input", () => {
    rememberConversationDraft(activeConversationTabId);
  });
  conversationInput.addEventListener("focus", () => {
    resumeActiveConversationAudio("conversation-input-focus");
  });
  conversationInput.addEventListener("keydown", (event) => {
    if (event.key !== "Enter" || event.shiftKey) {
      return;
    }
    event.preventDefault();
    conversationForm.requestSubmit();
  });
  conversationInput.addEventListener("paste", (event) => {
    addConversationAttachmentsFromPaste(event);
  });
}
if (cancelConversationButton) {
  cancelConversationButton.addEventListener("click", () => {
    cancelConversationReply("conversation-cancel-button");
  });
}
editMeaningMenuButton.addEventListener("click", () => {
  const nodeId = nodeContextMenuNodeId;
  powanExplorer.closeNodeMenu("edit-meaning-menu-close");
  if (!nodeId) {
    return;
  }
  openMeaningEditor(nodeId);
});
talkToPowanButton.addEventListener("click", () => {
  const nodeId = nodeContextMenuNodeId;
  powanExplorer.closeNodeMenu("talk-menu-close");
  if (!nodeId) {
    return;
  }
  powanExplorer.talkToPowan(nodeId);
});
if (bulkCommandMenuButton) {
  bulkCommandMenuButton.addEventListener("click", () => {
    powanExplorer.closeNodeMenu("bulk-command-menu-close");
    openBulkCommandDialog();
  });
}
arrangePowanMenuButton.addEventListener("click", () => {
  const nodeId = nodeContextMenuNodeId;
  powanExplorer.closeNodeMenu("arrange-subtree-menu-close");
  if (!nodeId) {
    return;
  }
  powanExplorer.arrangeNodeChildren(nodeId, "arrange-node-children").catch((error) => {
    saveState.textContent = "arrange error";
    logEvent("error", "arrange-node-children-error", { nodeId, message: error.message, console: true });
  });
});
if (selectChildPowansMenuButton) {
  selectChildPowansMenuButton.addEventListener("click", () => {
    const nodeId = nodeContextMenuNodeId;
    const parent = nodeById(nodeId);
    const childIds = parent ? powanExplorer.childrenOf(parent).map((child) => child.id) : [];
    powanExplorer.closeNodeMenu("select-child-powans-menu-close");
    if (!childIds.length) {
      logEvent("debug", "child-select-all-empty", { parentId: nodeId || null });
      return;
    }
    const selected = applySelection(childIds, {
      primaryId: childIds[0],
      anchorId: childIds[0],
      reason: "child-menu-select-all",
    });
    logEvent("info", "child-select-all-complete", {
      parentId: nodeId,
      count: selected.length,
    });
  });
}
if (arrangeWorldMenuButton) {
  arrangeWorldMenuButton.addEventListener("click", () => {
    powanExplorer.closeWorldMenu("arrange-current-world-menu-close");
    powanExplorer.arrangeCurrentWorld().catch((error) => {
      saveState.textContent = "arrange error";
      logEvent("error", "arrange-current-world-error", { message: error.message, console: true });
    });
  });
}
if (selectWorldParentsMenuButton) {
  selectWorldParentsMenuButton.addEventListener("click", () => {
    powanExplorer.closeWorldMenu("select-world-parents-menu-close");
    selectAllCanvasNodes("world-menu-select-all-parents");
  });
}
if (pasteWorldMenuButton) {
  pasteWorldMenuButton.addEventListener("click", () => {
    const dropCenter = worldContextMenuDropCenter ? { ...worldContextMenuDropCenter } : visibleWorldCenter();
    const parentId = openParentId || null;
    powanExplorer.closeWorldMenu("paste-world-menu-close");
    powanExplorer.pastePowansFromClipboard({
      parentId,
      dropCenter,
      reason: "world-menu-paste-clipboard",
    }).catch((error) => {
      saveState.textContent = "paste error";
      logEvent("error", "world-menu-paste-clipboard-error", { message: error.message });
      console.error(error);
    });
  });
}
if (panelArrangeWorldButton) {
  panelArrangeWorldButton.addEventListener("click", () => {
    powanExplorer.arrangeCurrentWorld("panel-arrange-current-world").catch((error) => {
      saveState.textContent = "arrange error";
      logEvent("error", "panel-arrange-current-world-error", { message: error.message, console: true });
    });
  });
}
for (const input of [
  panelArrangeResizeParentsInput,
  panelArrangeRecursiveInput,
  panelArrangeChildSpacingInput,
  panelArrangeChildSizeInput,
  panelArrangeNestedChildSizeInput,
  panelNestedLayerScaleInput,
  panelArrangeWorldParentSpacingInput,
  panelArrangeWorldParentSizeInput,
]) {
  if (!input) {
    continue;
  }
  const eventName = input.type === "checkbox" ? "change" : "input";
  input.addEventListener(eventName, () => updatePanelArrangeSettings(`panel-${input.id}`));
}
exportPowanMenuButton.addEventListener("click", () => {
  const nodeId = nodeContextMenuNodeId;
  powanExplorer.closeNodeMenu("export-powan-menu-close");
  if (!nodeId) {
    return;
  }
  powanExplorer.exportPowanSubtree(nodeId);
});
importPowanMenuButton.addEventListener("click", () => {
  const nodeId = nodeContextMenuNodeId;
  powanExplorer.closeNodeMenu("import-powan-menu-close");
  if (!nodeId) {
    return;
  }
  powanExplorer.choosePowanImportTarget(nodeId);
});
if (copyTitleMenuButton) {
  copyTitleMenuButton.addEventListener("click", () => {
    const nodeId = nodeContextMenuNodeId;
    const node = nodeById(nodeId);
    powanExplorer.closeNodeMenu("copy-title-menu-close");
    if (!node) {
      saveState.textContent = "copy title missing";
      logEvent("warn", "copy-title-missing-node", { nodeId });
      return;
    }
    const title = meaningName(node);
    copyTextToClipboard(title).then((copied) => {
      if (!copied) {
        throw new Error("copy failed");
      }
      saveState.textContent = "title copied";
      logEvent("info", "copy-title-complete", { nodeId: node.id, title });
    }).catch((error) => {
      saveState.textContent = "copy title error";
      logEvent("error", "copy-title-error", { nodeId: node.id, message: error.message });
      console.error(error);
    });
  });
}
if (copyPathMenuButton) {
  copyPathMenuButton.addEventListener("click", () => {
    const nodeId = nodeContextMenuNodeId;
    const path = nodeCopyPath(nodeId);
    powanExplorer.closeNodeMenu("copy-path-menu-close");
    if (!path) {
      saveState.textContent = "copy path missing";
      logEvent("warn", "copy-path-missing-node", { nodeId });
      return;
    }
    copyTextToClipboard(path).then((copied) => {
      if (!copied) {
        throw new Error("copy failed");
      }
      saveState.textContent = "path copied";
      logEvent("info", "copy-path-complete", { nodeId, path });
    }).catch((error) => {
      saveState.textContent = "copy path error";
      logEvent("error", "copy-path-error", { nodeId, message: error.message });
      console.error(error);
    });
  });
}
if (copySelectionMenuButton) {
  copySelectionMenuButton.addEventListener("click", () => {
    powanExplorer.closeNodeMenu("copy-selection-menu-close");
    powanExplorer.copySelectedPowans().catch((error) => {
      saveState.textContent = "copy error";
      logEvent("error", "copy-selection-menu-error", { message: error.message });
      console.error(error);
    });
  });
}
if (deleteSelectionMenuButton) {
  deleteSelectionMenuButton.addEventListener("click", () => {
    powanExplorer.closeNodeMenu("delete-selection-menu-close");
    powanExplorer.deleteSelected();
  });
}
if (conversationPanel) {
  conversationPanel.addEventListener("dragenter", (event) => {
    if (!dataTransferHasAttachmentDrop(event)) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = "copy";
    conversationPanel.classList.add("drag-over");
  });
  conversationPanel.addEventListener("dragover", (event) => {
    if (!dataTransferHasAttachmentDrop(event)) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    event.dataTransfer.dropEffect = "copy";
    conversationPanel.classList.add("drag-over");
  });
  conversationPanel.addEventListener("dragleave", (event) => {
    if (!dataTransferHasAttachmentDrop(event) || conversationPanel.contains(event.relatedTarget)) {
      return;
    }
    conversationPanel.classList.remove("drag-over");
  });
  conversationPanel.addEventListener("drop", (event) => {
    if (!dataTransferHasAttachmentDrop(event)) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    conversationPanel.classList.remove("drag-over");
    addConversationAttachmentsFromDrop(event);
  });
}
async function sendConversation({ forceDirectChildCode = false, queuedSend = null } = {}) {
  const isQueuedSend = Boolean(queuedSend);
  if (!isQueuedSend && isBulkCommandTab(activeConversationTab())) {
    await sendBulkCommandToSelected();
    return;
  }
  const node = nodeById(isQueuedSend ? queuedSend.nodeId : conversationNodeId);
  const requestTabId = isQueuedSend ? queuedSend.tabId : activeConversationTabId;
  const text = isQueuedSend ? String(queuedSend.text || "").trim() : conversationInput.value.trim();
  const includeMeaningTree = isQueuedSend ? Boolean(queuedSend.includeMeaningTree) : Boolean(conversationTreeContextInput?.checked);
  const includeDirectChildCode = isQueuedSend
    ? Boolean(queuedSend.includeDirectChildCode)
    : forceDirectChildCode || Boolean(conversationDirectChildCodeInput?.checked);
  const effectiveText = text || (!isQueuedSend && forceDirectChildCode ? "自分のコードを書いて" : "");
  const displayAttachments = isQueuedSend
    ? cloneConversationAttachments(queuedSend.attachments || [])
    : [...conversationPendingAttachments];
  const attachmentPayloads = displayAttachments.map(conversationPayloadAttachment);
  const canEdit = isQueuedSend || conversationCanEditSession();
  if (!node || (!effectiveText && !attachmentPayloads.length) || !canEdit) {
    return;
  }
  if (conversationRequestForNode(node.id)) {
    if (!isQueuedSend) {
      queueConversationSend({
        tabId: requestTabId,
        nodeId: node.id,
        text: effectiveText,
        attachments: displayAttachments,
        includeMeaningTree,
        includeDirectChildCode,
        conversationId: normalizeConversationId(conversationViewingSessionId || conversationActiveSessionId),
      });
    } else {
      conversationQueuedSends.unshift(queuedSend);
    }
    return;
  }
  const requestViewIsActiveAtSend = activeConversationTabId === requestTabId && conversationNodeId === node.id;
  let requestConversationId = isQueuedSend
    ? normalizeConversationId(queuedSend.conversationId)
    : normalizeConversationId(conversationViewingSessionId || conversationActiveSessionId);
  try {
    requestConversationId = await ensureConversationIdForSend(node.id, requestTabId, requestConversationId);
  } catch (error) {
    if (requestViewIsActiveAtSend) {
      appendConversationMessage("system", `会話IDを準備できなかった: ${error.message}`, { forceFollow: true });
    }
    logEvent("error", "conversation-send-session-prepare-error", { nodeId: node.id, message: error.message });
    return;
  }
  if (isQueuedSend && queuedSend.statusMessage?.isConnected) {
    queuedSend.statusMessage.remove();
  }
  if (requestViewIsActiveAtSend) {
    appendConversationMessage("user", effectiveText || "添付を渡す", { forceFollow: true, attachments: displayAttachments });
    if (!isQueuedSend) {
      conversationInput.value = "";
      conversationPendingAttachments = [];
      renderConversationAttachmentTray();
      rememberConversationTabState(activeConversationTabId);
    }
  }
  logEvent("debug", "conversation-send", {
    nodeId: node.id,
    length: effectiveText.length,
    includeMeaningTree,
    includeDirectChildCode,
    attachmentCount: attachmentPayloads.length,
    attachmentPathCount: attachmentPayloads.filter((attachment) => attachment.pathAvailable).length,
  });
  const controller = new AbortController();
  const request = {
    id: ++conversationRequestSerial,
    controller,
    tabId: requestTabId,
    nodeId: node.id,
    conversationId: requestConversationId,
    waitingText: "",
    pendingMessage: null,
    cancelRequested: false,
    soundOwner: `conversation-request-${conversationRequestSerial}`,
  };
  conversationActiveRequests.set(conversationRequestKey(node.id), request);
  runningPowanRuns.set(node.id, {
    id: null,
    conversationId: requestConversationId,
    powanId: node.id,
    status: "running",
    userText: effectiveText,
    source: "conversation",
  });
  schedulePowanFaceRefresh([node.id], "conversation-send-running-face");
  setConversationSending(true);
  const waitingText = conversationWaitingText(node, {
    includeMeaningTree,
    includeDirectChildCode,
    attachmentCount: attachmentPayloads.length,
    status: "送信中",
    workText: effectiveText || (attachmentPayloads.length ? "添付を渡す" : ""),
  });
  rememberConversationRequestWaitingText(waitingText, request);
  const pendingMessage = requestViewIsActiveAtSend
    ? appendConversationMessage("system", waitingText, { forceFollow: true })
    : document.createElement("div");
  if (requestViewIsActiveAtSend) {
    request.pendingMessage = pendingMessage;
    syncVisibleConversationRequestState();
    pendingMessage.classList.add("pending");
    setInputWaitingMessageAnimation(pendingMessage, waitingText);
    startInputWaitingSound(request.soundOwner);
  }
  try {
    if (documentDirty) {
      await saveDocument({ reason: "conversation-preflight-save", auto: true });
    }
    await conversationPreferenceSave;
    let workEventStartSequence = conversationWorkEventSequence;
    try {
      workEventStartSequence = await currentPowanWorkEventSequence();
    } catch (error) {
      logEvent("debug", "conversation-work-events-start-error", { message: error.message });
    }
    if (requestViewIsActiveAtSend) {
      startConversationWorkPolling(workEventStartSequence);
    }
    const data = await requestPowanCodexReply(node.id, effectiveText, {
      signal: controller.signal,
      includeMeaningTree,
      includeDirectChildCode,
      attachments: attachmentPayloads,
      conversationId: requestConversationId,
    });
    showConversationUsedModel(data.usedModel || data.agentRun?.codexModel || "", data.usedReasoningEffort || "", "completed");
    const replyConversationId = normalizeConversationId(data.conversationId);
    const requestViewIsActive = activeConversationTabId === requestTabId && conversationNodeId === node.id;
    stopInputWaitingSound("conversation-reply-received", request.soundOwner);
    if (requestViewIsActive) {
      conversationActiveSessionId = replyConversationId;
      conversationViewingSessionId = replyConversationId;
      conversationViewingAllSessions = false;
      rememberConversationTabState(activeConversationTabId);
    } else {
      rememberInactiveConversationReply(requestTabId, node.id, replyConversationId);
    }
    renderConversationTabs();
    if (requestViewIsActive) {
      refreshConversationSessions(node.id, data.conversationId);
    }
    await reloadCurrentDocument({
      force: true,
      reason: "conversation-agent-sync",
      restoreViewport: false,
      preserveLocalLayouts: true,
    });
    if (data.cancelled) {
      if (requestViewIsActive) {
        markConversationPendingCancelled("キャンセルしました");
      }
      logEvent("info", "conversation-codex-cancelled", {
        message: `reply cancelled: ${node.id}/${data.conversationId}`,
        nodeId: node.id,
        conversationId: data.conversationId,
      });
      return;
    }
    if (conversationRequestForNode(node.id) === request) {
      conversationActiveRequests.delete(conversationRequestKey(node.id));
    }
    runningPowanRuns.delete(node.id);
    schedulePowanFaceRefresh([node.id], "conversation-send-finished-face");
    clearConversationTabRunningStatus(requestTabId, node.id);
    if (requestViewIsActive && pendingMessage.isConnected) {
      pendingMessage.remove();
    }
    const reply = data.assistantMessage?.text || "";
    const replyMessageId = normalizeConversationMessageId(data.assistantMessage?.id);
    if (requestViewIsActive) {
      const existingReplyMessage = conversationMessageElementById(replyMessageId);
      if (existingReplyMessage) {
        typeConversationReply(node.id, reply, () => maybeAutoSummarizeConversation(node.id), {
          messageId: replyMessageId,
          messageElement: existingReplyMessage,
        });
      } else {
        typeConversationReply(node.id, reply, () => maybeAutoSummarizeConversation(node.id), { messageId: replyMessageId });
      }
    } else {
      typeConversationReplyMouthOnly(node.id, reply);
    }
  } catch (error) {
    const requestViewIsActive = activeConversationTabId === requestTabId && conversationNodeId === node.id;
    stopInputWaitingSound("conversation-codex-error", request.soundOwner);
    if (error.name === "AbortError" || request.cancelRequested) {
      if (requestViewIsActive) {
        markConversationPendingCancelled("キャンセルしました");
      }
      logEvent("info", "conversation-fetch-cancelled", {
        message: `reply fetch cancelled: ${node.id}`,
        nodeId: node.id,
      });
    } else {
      if (requestViewIsActive && pendingMessage.isConnected) {
        pendingMessage.remove();
      }
      if (requestViewIsActive) {
        appendConversationMessage("system", `Codex execで返事できなかった: ${error.message}`, { forceFollow: true });
      }
      logEvent("error", "conversation-codex-error", {
        message: `reply failed: ${node.id}: ${error.message}`,
        nodeId: node.id,
      });
    }
  } finally {
    const requestViewIsActive = activeConversationTabId === requestTabId && conversationNodeId === node.id;
    stopInputWaitingSound("conversation-send-finally", request.soundOwner);
    if (requestViewIsActive) {
      stopConversationWorkPolling();
    }
    if (conversationRequestForNode(node.id) === request) {
      conversationActiveRequests.delete(conversationRequestKey(node.id));
    }
    await refreshRunningAgentRuns("conversation-send-finally-running-runs");
    clearConversationTabRunningStatus(requestTabId, node.id);
    if (request.pendingMessage === pendingMessage) {
      request.pendingMessage = null;
    }
    setConversationSending(false);
    updateConversationCancelButton();
    if (requestViewIsActive) {
      focusConversationInputIfOpen();
    }
    syncVisibleConversationRequestState();
    sendNextQueuedConversation("conversation-send-finally", node.id);
  }
}

conversationForm.addEventListener("submit", (event) => {
  event.preventDefault();
  if (!AGENT_FEATURES_ENABLED) {
    appendConversationMessage("system", "エージェント実行は今オフです。会話ウインドウだけ残しています。", { forceFollow: true });
    logEvent("debug", "conversation-send-disabled-agent-free", { nodeId: conversationNodeId });
    return;
  }
  sendConversation();
});
if (canCreateAgentsInput) {
  canCreateAgentsInput.addEventListener("change", () => {
    const node = nodeById(selectedId);
    if (!node || !doc) {
      syncAgentPermissionControls(node);
      return;
    }
    powanExplorer.updateAgentPermissions(
      node.id,
      { canCreateAgents: canCreateAgentsInput.checked },
      "panel-can-create-agents-input",
    );
  });
}
if (sendCodeConversationButton) {
  sendCodeConversationButton.addEventListener("click", () => {
    if (!AGENT_FEATURES_ENABLED) {
      appendConversationMessage("system", "エージェント実行は今オフです。コード作成送信は使いません。", { forceFollow: true });
      logEvent("debug", "conversation-code-send-disabled-agent-free", { nodeId: conversationNodeId });
      return;
    }
    sendConversation({ forceDirectChildCode: true });
  });
}
titleInput.addEventListener("blur", () => powanExplorer.endHistoryGroup());
bodyInput.addEventListener("blur", () => powanExplorer.endHistoryGroup());
powanKindInput.addEventListener("blur", () => powanExplorer.endHistoryGroup());
shapeInput.addEventListener("change", () => updateSelected((node) => (node.style.shape = shapeInput.value)));
colorInput.addEventListener("input", () => updateSelected((node) => (node.style.color = colorInput.value)));
accentInput.addEventListener("input", () => updateSelected((node) => (node.style.accent = accentInput.value)));
glowInput.addEventListener("change", () => updateSelected((node) => (node.style.glow = glowInput.checked)));
blurInput.addEventListener("change", () => updateSelected((node) => (node.style.blur = blurInput.checked)));
motionInput.addEventListener("change", () => updateSelected((node) => (node.style.motion = motionInput.checked ? "soft" : "none")));
shapeInput.addEventListener("blur", () => powanExplorer.endHistoryGroup());
colorInput.addEventListener("change", () => powanExplorer.endHistoryGroup());
accentInput.addEventListener("change", () => powanExplorer.endHistoryGroup());
glowInput.addEventListener("change", () => powanExplorer.endHistoryGroup());
blurInput.addEventListener("change", () => powanExplorer.endHistoryGroup());
motionInput.addEventListener("change", () => powanExplorer.endHistoryGroup());
if (randomColorInput) {
  randomColorInput.addEventListener("change", () => powanExplorer.setRandomPowanColor(randomColorInput.checked));
}
if (darkModeInput) {
  darkModeInput.addEventListener("change", () => {
    saveDarkModeSetting(darkModeInput.checked).catch((error) => {
      logEvent("error", "set-dark-mode-error", { message: error.message });
      refreshConversationSounds();
    });
  });
}
if (eventSkinChooseButton) {
  eventSkinChooseButton.addEventListener("click", () => openEventSkinModal());
}
if (eventSkinCloseButton) {
  eventSkinCloseButton.addEventListener("click", () => closeEventSkinModal());
}
if (eventSkinModal) {
  eventSkinModal.addEventListener("click", (event) => {
    if (event.target === eventSkinModal) {
      closeEventSkinModal();
    }
  });
}
if (titleFontFamilySelect) {
  titleFontFamilySelect.addEventListener("change", () => updateTitleStyleSettings("title-font-family-change", { delayMs: 0 }));
}
if (titleFontScaleInput) {
  titleFontScaleInput.addEventListener("input", () => updateTitleStyleSettings("title-font-scale-input"));
  titleFontScaleInput.addEventListener("change", () => updateTitleStyleSettings("title-font-scale-change", { delayMs: 0 }));
}
if (titleOutlineInput) {
  titleOutlineInput.addEventListener("change", () => updateTitleStyleSettings("title-outline-toggle", { delayMs: 0 }));
}
if (titleOutlineColorInput) {
  titleOutlineColorInput.addEventListener("input", () => updateTitleStyleSettings("title-outline-color-input"));
  titleOutlineColorInput.addEventListener("change", () => updateTitleStyleSettings("title-outline-color-change", { delayMs: 0 }));
}
if (titleOutlineWidthInput) {
  titleOutlineWidthInput.addEventListener("input", () => updateTitleStyleSettings("title-outline-width-input"));
  titleOutlineWidthInput.addEventListener("change", () => updateTitleStyleSettings("title-outline-width-change", { delayMs: 0 }));
}
if (titleShadowInput) {
  titleShadowInput.addEventListener("change", () => updateTitleStyleSettings("title-shadow-toggle", { delayMs: 0 }));
}
if (titleShadowColorInput) {
  titleShadowColorInput.addEventListener("input", () => updateTitleStyleSettings("title-shadow-color-input"));
  titleShadowColorInput.addEventListener("change", () => updateTitleStyleSettings("title-shadow-color-change", { delayMs: 0 }));
}
if (titleShadowBlurInput) {
  titleShadowBlurInput.addEventListener("input", () => updateTitleStyleSettings("title-shadow-blur-input"));
  titleShadowBlurInput.addEventListener("change", () => updateTitleStyleSettings("title-shadow-blur-change", { delayMs: 0 }));
}
if (titleShadowXInput) {
  titleShadowXInput.addEventListener("input", () => updateTitleStyleSettings("title-shadow-x-input"));
  titleShadowXInput.addEventListener("change", () => updateTitleStyleSettings("title-shadow-x-change", { delayMs: 0 }));
}
if (titleShadowYInput) {
  titleShadowYInput.addEventListener("input", () => updateTitleStyleSettings("title-shadow-y-input"));
  titleShadowYInput.addEventListener("change", () => updateTitleStyleSettings("title-shadow-y-change", { delayMs: 0 }));
}
if (conversationSoundSelect) {
  conversationSoundSelect.addEventListener("change", () => {
    saveConversationSoundSetting(conversationSoundSelect.value).catch((error) => {
      logEvent("error", "set-conversation-sound-error", { message: error.message });
      refreshConversationSounds();
    });
  });
}
if (conversationVolumeInput) {
  conversationVolumeInput.addEventListener("input", () => {
    setConversationSoundVolume(conversationVolumeInput.value, "set-conversation-volume-preview");
  });
  conversationVolumeInput.addEventListener("change", () => {
    saveConversationSoundVolumeSetting(conversationVolumeInput.value).catch((error) => {
      logEvent("error", "set-conversation-volume-error", { message: error.message });
      refreshConversationSounds();
    });
  });
}
if (inputSoundSelect) {
  inputSoundSelect.addEventListener("change", () => {
    saveInputSoundSetting(inputSoundSelect.value).catch((error) => {
      logEvent("error", "set-input-sound-error", { message: error.message });
      refreshConversationSounds();
    });
  });
}
if (inputVolumeInput) {
  inputVolumeInput.addEventListener("input", () => {
    setInputSoundVolume(inputVolumeInput.value, "set-input-volume-preview");
  });
  inputVolumeInput.addEventListener("change", () => {
    saveInputSoundVolumeSetting(inputVolumeInput.value).catch((error) => {
      logEvent("error", "set-input-volume-error", { message: error.message });
      refreshConversationSounds();
    });
  });
}
if (settingsButton) {
  settingsButton.addEventListener("click", () => {
    openSettingsPage();
  });
}
if (agentsMdLockButton) {
  agentsMdLockButton.addEventListener("click", () => {
    toggleAgentsMdLockFromCanvas().catch((error) => {
      agentsMdLockLoading = false;
      renderAgentsMdLockButton();
      if (saveState) {
        saveState.textContent = "AGENTS lock failed";
      }
      logEvent("error", "agents-md-lock-toggle-error", { message: error.message });
    });
  });
}

function openSettingsPage() {
  const params = new URLSearchParams();
  if (projectName) {
    params.set("project", projectName);
  }
  if (documentName) {
    params.set("file", documentName);
  }
  window.location.href = `/settings?${params.toString()}`;
}

function renderAgentsMdLockButton() {
  if (!agentsMdLockButton) {
    return;
  }
  const hasProject = Boolean(projectName);
  agentsMdLockButton.hidden = !hasProject;
  agentsMdLockButton.disabled = !hasProject || agentsMdLockLoading;
  agentsMdLockButton.classList.toggle("locked", agentsMdLocked);
  agentsMdLockButton.textContent = agentsMdLockLoading
    ? "AGENTS..."
    : agentsMdLocked
      ? "Unlock AGENTS"
      : "Lock AGENTS";
  agentsMdLockButton.title = agentsMdLocked ? "Unlock AGENTS.md" : "Lock AGENTS.md";
  agentsMdLockButton.setAttribute("aria-pressed", agentsMdLocked ? "true" : "false");
}

async function refreshAgentsMdLockState() {
  if (!projectName || !agentsMdLockButton) {
    renderAgentsMdLockButton();
    return;
  }
  agentsMdLockLoading = true;
  renderAgentsMdLockButton();
  try {
    const response = await fetch(`/api/projects/agents-md-lock?project=${encodeURIComponent(projectName)}`);
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: "AGENTS lock status failed" }));
      throw new Error(error.detail || "AGENTS lock status failed");
    }
    const result = await response.json();
    agentsMdLocked = Boolean(result.locked);
  } finally {
    agentsMdLockLoading = false;
    renderAgentsMdLockButton();
  }
}

async function toggleAgentsMdLockFromCanvas() {
  if (!projectName || agentsMdLockLoading) {
    return;
  }
  const nextLocked = !agentsMdLocked;
  agentsMdLockLoading = true;
  renderAgentsMdLockButton();
  try {
    const response = await fetch("/api/projects/agents-md-lock", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        project: projectName,
        locked: nextLocked,
        reason: "canvas-topbar",
      }),
    });
    if (!response.ok) {
      const error = await response.json().catch(() => ({ detail: "AGENTS lock failed" }));
      throw new Error(error.detail || "AGENTS lock failed");
    }
    const result = await response.json();
    agentsMdLocked = Boolean(result.locked);
    if (saveState) {
      saveState.textContent = agentsMdLocked ? "AGENTS locked" : "AGENTS unlocked";
    }
    logEvent("info", "agents-md-lock-updated", { projectName, locked: agentsMdLocked });
  } finally {
    agentsMdLockLoading = false;
    renderAgentsMdLockButton();
  }
}

function createChildMeaning() {
  powanExplorer.createChild();
}

function createRootMeaning() {
  powanExplorer.createRoot();
}

function deleteSelectedMeaning() {
  powanExplorer.deleteSelected();
}

function restoreFocusedNodeBodyPlaceholder(event) {
  const active = document.activeElement;
  if (!active?.classList?.contains("node-body")) {
    return;
  }
  if (event.target?.closest?.(".node-body")) {
    return;
  }
  if (!active.value) {
    active.placeholder = EMPTY_MEANING_PLACEHOLDER;
  }
  active.blur();
  logEvent("trace", "node-body-placeholder-restored-outside", {
    nodeId: active.closest(".node")?.dataset?.id || null,
    targetClass: String(event.target?.className || ""),
  });
}

function isUndoRedoTextTarget(target) {
  if (!target) {
    return false;
  }
  if (target.isContentEditable) {
    return true;
  }
  const tag = String(target.tagName || "").toLowerCase();
  return tag === "input" || tag === "textarea" || tag === "select" || Boolean(target.closest?.(".cm-editor"));
}

function eventTargetElement(target) {
  if (!target) {
    return null;
  }
  return target.nodeType === 1 ? target : target.parentElement || null;
}

function selectedTextTouchesConversationPanel() {
  if (!conversationPanel || conversationPanel.hidden || !window.getSelection) {
    return false;
  }
  const selection = window.getSelection();
  if (!selection || selection.isCollapsed) {
    return false;
  }
  for (let index = 0; index < selection.rangeCount; index += 1) {
    const range = selection.getRangeAt(index);
    const element = eventTargetElement(range.commonAncestorContainer);
    if (element && conversationPanel.contains(element)) {
      return true;
    }
  }
  return false;
}

function conversationOwnsKeyboardEvent(event) {
  if (!conversationPanel || conversationPanel.hidden) {
    return false;
  }
  const target = eventTargetElement(event.target);
  const active = eventTargetElement(document.activeElement);
  return Boolean(
    (target && conversationPanel.contains(target))
    || (active && conversationPanel.contains(active))
    || selectedTextTouchesConversationPanel()
  );
}

addNodeButton.addEventListener("click", () => powanExplorer.createChild());
if (forkAddNodeButton) {
  forkAddNodeButton.addEventListener("click", () => {
    powanExplorer.forkChild().catch((error) => {
      saveState.textContent = "fork error";
      logEvent("error", "fork-child-agent-unhandled-error", { message: error.message });
      console.error(error);
    });
  });
}
addRootButton.addEventListener("click", () => powanExplorer.createRoot());
deleteButton.addEventListener("click", () => powanExplorer.deleteSelected());
if (treeCopyButton) {
  treeCopyButton.addEventListener("click", () => {
    powanExplorer.copySelectedPowans().catch((error) => {
      saveState.textContent = "copy error";
      logEvent("error", "tree-copy-selection-error", { message: error.message });
      console.error(error);
    });
  });
}
if (treeDeleteButton) {
  treeDeleteButton.addEventListener("click", () => powanExplorer.deleteSelected());
}
undoButton.addEventListener("click", () => powanExplorer.undo());
redoButton.addEventListener("click", () => powanExplorer.redo());

saveButton.addEventListener("click", () => powanExplorer.save());
saveAsButton.addEventListener("click", () => powanExplorer.saveAs());
newFileButton.addEventListener("click", () => powanExplorer.newDocument());
loadButton.addEventListener("click", () => reloadCurrentDocument({ force: true, reason: "manual-reload", restoreViewport: true }));
fileInput.addEventListener("change", () => powanExplorer.loadFile());
if (subtreeImportInput) {
  subtreeImportInput.addEventListener("change", async () => {
    const file = subtreeImportInput.files?.[0];
    const targetId = subtreeImportTargetNodeId;
    subtreeImportTargetNodeId = null;
    if (!file || !targetId) {
      subtreeImportInput.value = "";
      return;
    }
    try {
      await powanExplorer.importPowanSubtreeFile(file, {
        parentId: targetId,
        reason: "menu-import-powan-file",
      });
    } catch (error) {
      saveState.textContent = "import error";
      logEvent("error", "menu-import-powan-file-error", { nodeId: targetId, message: error.message });
      console.error(error);
    } finally {
      subtreeImportInput.value = "";
    }
  });
}
fileSelect.addEventListener("change", () => powanExplorer.loadDocument(fileSelect.value));
backButton.addEventListener("click", () => powanExplorer.leaveWorldOneStep());
rootWorldButton.addEventListener("click", () => powanExplorer.leaveWorldRoot());
treeList.addEventListener("dragover", (event) => {
  if (dataTransferHasAttachmentDrop(event)) {
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    return;
  }
  if (!event.dataTransfer.types.includes("text/plain")) {
    return;
  }
  event.preventDefault();
});
treeList.addEventListener("pointerdown", (event) => {
  if (event.button !== 0 || !event.shiftKey || event.target.closest(".tree-toggle, .tree-label, .tree-name-input")) {
    return;
  }
  beginMarqueeSelection(event, "tree");
});
treeList.addEventListener("drop", (event) => {
  if (event.target.closest(".tree-item")) {
    return;
  }
  const file = firstPowanFile(event);
  if (file) {
    event.preventDefault();
    treeDragSourceId = null;
    clearTreeDropTargets();
    powanExplorer.importPowanSubtreeFile(file, {
      parentId: null,
      dropCenter: visibleWorldCenter(),
      reason: "tree-root-import-powan-file",
    }).catch((error) => {
      saveState.textContent = "import error";
      logEvent("error", "tree-root-import-powan-file-error", { message: error.message });
      console.error(error);
    });
    return;
  }
  if (dataTransferHasAttachmentDrop(event)) {
    event.preventDefault();
    treeDragSourceId = null;
    clearTreeDropTargets();
    importAttachmentsFromDrop(event, {
      parentId: null,
      dropCenter: visibleWorldCenter(),
      reason: "tree-root-import-attachment",
    });
    return;
  }
  event.preventDefault();
  const sourceId = treeDragSourceId || event.dataTransfer.getData("text/plain");
  treeDragSourceId = null;
  clearTreeDropTargets();
  moveTreeNodeToRoot(sourceId);
});
if (treePanelToggleButton) {
  treePanelToggleButton.addEventListener("click", () => {
    setTreePanelCollapsed(!treePanelCollapsed, "toggle-tree-panel-collapsed");
  });
}
if (panelToggleButton) {
  panelToggleButton.addEventListener("click", () => {
    setPanelCollapsed(!panelCollapsed, "toggle-panel-collapsed");
  });
}
if (conversationFontDecreaseButton) {
  conversationFontDecreaseButton.addEventListener("click", () => {
    setConversationFontSize(conversationFontSize - 1, "conversation-font-decrease");
  });
}
if (conversationFontIncreaseButton) {
  conversationFontIncreaseButton.addEventListener("click", () => {
    setConversationFontSize(conversationFontSize + 1, "conversation-font-increase");
  });
}

treeResizeHandle.addEventListener("pointerdown", (event) => {
  event.preventDefault();
  const width = Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--tree-panel-width")) || 260;
  treeResize = {
    startX: event.clientX,
    startWidth: width,
  };
  document.body.classList.add("resizing-tree");
  treeResizeHandle.setPointerCapture(event.pointerId);
});
panelResizeHandle.addEventListener("pointerdown", (event) => {
  event.preventDefault();
  const width = Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--panel-width")) || 300;
  panelResize = {
    startX: event.clientX,
    startWidth: width,
  };
  document.body.classList.add("resizing-panel");
  panelResizeHandle.setPointerCapture(event.pointerId);
});
if (conversationResizeHandle) {
  conversationResizeHandle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    event.stopPropagation();
    const height = currentConversationPanelHeight();
    conversationResize = {
      startY: event.clientY,
      startHeight: height,
    };
    document.body.classList.add("resizing-conversation");
    conversationResizeHandle.setPointerCapture(event.pointerId);
  });
}
if (conversationInputResizeHandle) {
  conversationInputResizeHandle.addEventListener("pointerdown", (event) => {
    event.preventDefault();
    const height = currentConversationInputHeight();
    conversationInputResize = {
      startY: event.clientY,
      startHeight: height,
    };
    document.body.classList.add("resizing-conversation-input");
    conversationInputResizeHandle.setPointerCapture(event.pointerId);
  });
}
canvas.addEventListener("dragenter", (event) => {
  if (!dataTransferHasAttachmentDrop(event)) {
    return;
  }
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
});
canvas.addEventListener("dragover", (event) => {
  if (!dataTransferHasAttachmentDrop(event)) {
    return;
  }
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
  clearDropTargets();
  const target = findDropTarget(null, event.clientX, event.clientY);
  if (target) {
    target.classList.add("drop-target");
  }
});
canvas.addEventListener("dragleave", (event) => {
  if (!dataTransferHasAttachmentDrop(event) || canvas.contains(event.relatedTarget)) {
    return;
  }
  clearDropTargets();
});
canvas.addEventListener("drop", (event) => {
  const file = firstPowanFile(event);
  const hasAttachmentDrop = dataTransferHasAttachmentDrop(event);
  if (!file && !hasAttachmentDrop) {
    return;
  }
  event.preventDefault();
  clearDropTargets();
  const target = findDropTarget(null, event.clientX, event.clientY);
  const targetId = target?.dataset?.id || null;
  if (!file) {
    const parentId = targetId || openParentId || null;
    const reason = targetId ? "canvas-import-attachment-into-node" : "canvas-import-attachment-at-space";
    importAttachmentsFromDrop(event, {
      parentId,
      dropCenter: targetId ? null : powanFileDropPoint(event),
      reason,
    });
    return;
  }
  const reason = targetId ? "canvas-import-powan-file-into-node" : "canvas-import-powan-file-at-space";
  powanExplorer.importPowanSubtreeFile(file, {
    parentId: targetId || openParentId || null,
    dropCenter: targetId ? null : powanFileDropPoint(event),
    reason,
  }).catch((error) => {
    saveState.textContent = "import error";
    logEvent("error", `${reason}-error`, { targetId, message: error.message });
    console.error(error);
  });
});
canvas.addEventListener("contextmenu", (event) => {
  if (!isCanvasSpace(event.target)) {
    return;
  }
  event.preventDefault();
  event.stopPropagation();
  powanExplorer.openWorldMenu(event.clientX, event.clientY);
});
canvas.addEventListener("pointerdown", (event) => {
  if (!nodeContextMenu.hidden) {
    powanExplorer.closeNodeMenu("canvas-pointer-close-menu");
  }
  if (worldContextMenu && !worldContextMenu.hidden) {
    powanExplorer.closeWorldMenu("canvas-pointer-close-world-menu");
  }
  if (event.button === 0 && isCanvasSpace(event.target)) {
    if (event.shiftKey) {
      beginMarqueeSelection(event, "canvas");
      return;
    }
    beginPan(event);
  }
});
window.addEventListener("pointerdown", (event) => {
  restoreFocusedNodeBodyPlaceholder(event);
  if (!nodeContextMenu.hidden && !event.target.closest("#nodeContextMenu")) {
    powanExplorer.closeNodeMenu("window-pointer-close-menu");
  }
  if (worldContextMenu && !worldContextMenu.hidden && !event.target.closest("#worldContextMenu")) {
    powanExplorer.closeWorldMenu("window-pointer-close-world-menu");
  }
});
window.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && eventSkinModalIsOpen()) {
    event.preventDefault();
    closeEventSkinModal();
    return;
  }
  if (conversationOwnsKeyboardEvent(event)) {
    return;
  }
  if ((event.ctrlKey || event.metaKey) && !isUndoRedoTextTarget(event.target)) {
    const key = event.key.toLowerCase();
    if (key === "z") {
      event.preventDefault();
      if (event.shiftKey) {
        powanExplorer.redo();
      } else {
        powanExplorer.undo();
      }
      return;
    }
    if (key === "y") {
      event.preventDefault();
      powanExplorer.redo();
      return;
    }
    if (key === "a") {
      event.preventDefault();
      selectSelectedNodeChildrenOrCanvas("keyboard-canvas-select-all");
      return;
    }
    if (key === "c") {
      event.preventDefault();
      powanExplorer.copySelectedPowans().catch((error) => {
        saveState.textContent = "copy error";
        logEvent("error", "keyboard-copy-selection-error", { message: error.message });
        console.error(error);
      });
      return;
    }
  }
  if ((event.key === "Delete" || event.key === "Backspace") && !isUndoRedoTextTarget(event.target) && selectionCount() > 0) {
    event.preventDefault();
    powanExplorer.deleteSelected();
    return;
  }
  if (event.key === "Escape" && !nodeContextMenu.hidden) {
    powanExplorer.closeNodeMenu("escape-close-menu");
  }
  if (event.key === "Escape" && worldContextMenu && !worldContextMenu.hidden) {
    powanExplorer.closeWorldMenu("escape-close-world-menu");
  }
});
canvas.addEventListener(
  "wheel",
  (event) => {
    event.preventDefault();
    const factor = Math.exp(-event.deltaY * ZOOM_STEP);
    if (event.ctrlKey) {
      const resizeFactor = event.deltaY < 0 ? 1.08 : 0.92;
      powanExplorer.resizeSelectedByWheel(resizeFactor);
      return;
    }
    if (event.shiftKey) {
      const spreadFactor = powanWheelGesture.spreadFactor(event, ZOOM_STEP);
      powanExplorer.spreadSelectedNestedPowansFromParentCenter(spreadFactor);
      return;
    }
    zoomAt(event.clientX, event.clientY, viewport.scale * factor);
  },
  { passive: false },
);

async function refreshFiles() {
  const response = await fetch(`/api/files?project=${encodeURIComponent(projectName)}`);
  const data = await response.json();
  fileSelect.innerHTML = "";
  for (const file of data.files) {
    const option = document.createElement("option");
    option.value = file;
    option.textContent = file;
    fileSelect.appendChild(option);
  }
  fileSelect.value = documentName;
}

async function loadDocument(name = "project.powan") {
  const nextDoc = await fetchDocument(name);
  documentSnapshot = await documentSignature(nextDoc);
  powanExplorer.setDocument(nextDoc, { name, status: "loaded", reason: "load-document-state" });
  await refreshFiles();
  render();
  startConversationEventStream("load-document-conversation-event-stream");
  startRunningAgentRunRefresh();
  if (activePanelTab === "history") {
    refreshConversationHistory({ reason: "load-document-refresh-history" });
  } else if (activePanelTab === "git-history") {
    refreshPowanGitHistory({ reason: "load-document-refresh-git-history" });
  } else if (activePanelTab === "design") {
    syncDesignPanel();
  }
  startAutoReload();
  logEvent("debug", "load-document-complete", {
    message: `document loaded: ${name}, ${doc.nodes.length} nodes`,
    name,
    nodeCount: doc.nodes.length,
  });
}

async function loadDocumentFromFile() {
  const file = fileInput.files?.[0];
  if (!file) {
    return;
  }
  try {
    const imported = JSON.parse(await file.text());
    if (!Array.isArray(imported.nodes)) {
      throw new Error("ABC document must contain nodes");
    }
    const importedName = file.name.endsWith(".powan") ? file.name : `${file.name}.powan`;
    powanExplorer.setDocument(imported, { name: importedName, status: "loaded file", reason: "load-file-state" });
    documentSnapshot = await documentSignature(imported);
    await refreshFiles();
    render();
    startConversationEventStream("load-file-conversation-event-stream");
    logEvent("debug", "load-file-complete", {
      message: `file loaded: ${documentName}, ${doc.nodes.length} nodes`,
      name: documentName,
      nodeCount: doc.nodes.length,
    });
  } catch (error) {
    saveState.textContent = "load error";
    logEvent("error", "load-file-error", { message: `file load failed: ${error.message}` });
    console.error(error);
  } finally {
    fileInput.value = "";
  }
}

function scheduleDocumentAutoSave(reason = "dirty") {
  documentAutoSavePendingReason = reason;
  if (documentAutoSaveTimer) {
    window.clearTimeout(documentAutoSaveTimer);
  }
  documentAutoSaveTimer = window.setTimeout(() => {
    documentAutoSaveTimer = null;
    runDocumentAutoSave(documentAutoSavePendingReason);
  }, 450);
}

async function runDocumentAutoSave(reason = "auto-save") {
  if (!documentDirty || documentAutoSaveInFlight || !doc || !projectName || !documentName) {
    return;
  }
  documentAutoSaveInFlight = true;
  try {
    await saveDocument({ reason: `auto-save:${reason}`, auto: true });
  } finally {
    documentAutoSaveInFlight = false;
    if (documentDirty && documentAutoSavePendingReason !== reason) {
      scheduleDocumentAutoSave(documentAutoSavePendingReason || "auto-save-pending");
    }
  }
}

async function saveDocument({ reason = "manual-save", auto = false } = {}) {
  if (auto && !documentDirty) {
    return;
  }
  saveState.textContent = auto ? "auto saving" : "saving";
  const savedViewport = saveViewportToDocument();
  const savedDirtyRevision = documentDirtyRevision;
  const savePayload = JSON.stringify(doc);
  const saveUrl = `/api/doc/${encodeURIComponent(documentName)}?project=${encodeURIComponent(projectName)}`;
  const saveHeaders = {
    "Content-Type": "application/json",
  };
  if (documentSnapshot) {
    saveHeaders["X-ABC-Document-Snapshot"] = encodeURIComponent(documentSnapshot);
  }
  try {
    let response = await fetch(saveUrl, {
      method: "POST",
      headers: saveHeaders,
      body: savePayload,
    });
    if (response.status === 409 || response.status === 428) {
      saveState.textContent = "resaving";
      logEvent("warn", "save-document-stale-rejected", {
        message: `save rejected once, retrying visible document: ${documentName}, status ${response.status}`,
        name: documentName,
        status: response.status,
        reason,
        auto,
        console: true,
      });
      const latestDocument = await fetchDocument(documentName);
      saveHeaders["X-ABC-Document-Snapshot"] = encodeURIComponent(await documentSignature(latestDocument));
      response = await fetch(saveUrl, {
        method: "POST",
        headers: saveHeaders,
        body: savePayload,
      });
    }
    if (!response.ok) {
      const responseText = await response.text();
      logEvent("error", "save-document-failed-response", {
        message: `save failed: ${documentName}, status ${response.status}`,
        name: documentName,
        status: response.status,
        responseText: responseText.slice(0, 160),
        console: true,
      });
      throw new Error(`save failed: ${response.status}`);
    }
    const data = await response.json();
    const savedCurrentRevision = savedDirtyRevision === documentDirtyRevision;
    if (savedCurrentRevision) {
      documentDirty = false;
    } else {
      scheduleDocumentAutoSave("save-dirtied-during-save");
    }
    saveState.textContent = savedCurrentRevision ? "saved" : "edited";
    documentSnapshot = data.snapshot || await documentSignature(doc);
    await refreshFiles();
    if (activePanelTab === "git-history") {
      refreshPowanGitHistory({ reason: "save-document-refresh-git-history" });
    }
    logEvent("info", "save-document-complete", {
      message: `document saved: ${documentName}, ${doc.nodes.length} nodes`,
      name: documentName,
      nodeCount: doc.nodes.length,
      reason,
      auto,
      console: true,
    });
    return true;
  } catch (error) {
    saveState.textContent = "save error";
    logEvent("error", "save-document-error", {
      message: `save error: ${documentName}: ${error?.message || String(error)}`,
      name: documentName,
      nodeCount: doc?.nodes?.length || 0,
      console: true,
    });
    await flushLogQueue();
    return false;
  }
}

async function saveDocumentAs() {
  const value = window.prompt("保存するPowanファイル名", documentName);
  if (!value) {
    return;
  }
  const trimmed = value.trim();
  if (!trimmed) {
    return;
  }
  powanExplorer.setDocumentName(trimmed.endsWith(".powan") ? trimmed : `${trimmed}.powan`, "save-document-as-name");
  await saveDocument();
  startConversationEventStream("save-document-as-conversation-event-stream");
}

async function createDocument() {
  const response = await fetch(
    `/api/doc?project=${encodeURIComponent(projectName)}&random_color=${appSettings.randomPowanColor ? "true" : "false"}`,
    { method: "POST" },
  );
  const data = await response.json();
  await powanExplorer.loadDocument(data.file);
  logEvent("debug", "create-document-complete", {
    message: `document created: ${data.file}`,
    name: data.file,
  });
}

function bootstrapAbcCanvas() {
  const params = new URLSearchParams(window.location.search);
  const project = params.get("project")?.trim();
  if (!project) {
    window.location.href = "/";
    return;
  }
  const file = params.get("file")?.trim();
  const targetNodeId = params.get("node")?.trim() || "";
  const targetConversationId = normalizeConversationId(params.get("conversationId"));
  powanExplorer.setProjectName(project, "bootstrap-project");
  renderAgentsMdLockButton();
  refreshAgentsMdLockState().catch((error) => {
    logEvent("error", "agents-md-lock-status-error", { message: error.message });
  });
  if (file) {
    powanExplorer.setDocumentName(file.endsWith(".powan") ? file : `${file}.powan`, "bootstrap-file");
  }
  if (typeof startCanvasBrowserTabRegistry === "function") {
    startCanvasBrowserTabRegistry();
  }
  loadStoredLayout();
  loadStoredSettings();
  refreshConversationSounds();
  startPowanFaceClock();
  startConversationEventStream("canvas-bootstrap-event-stream");
  powanExplorer.loadDocument(documentName)
    .then(() => {
      if (targetNodeId && !nodeById(targetNodeId) && nodeByIdIncludingArchived(targetNodeId)?.archived) {
        if (typeof showDirectArchivedTarget === "function") {
          showDirectArchivedTarget(targetNodeId);
        }
        return;
      }
      if (!targetNodeId || !nodeById(targetNodeId)) {
        return;
      }
      applySelection([targetNodeId], { primaryId: targetNodeId, reason: "bootstrap-target-node" });
      if (targetConversationId !== null) {
        openPowanConversationHistoryItem({ nodeId: targetNodeId, conversationId: targetConversationId });
      } else {
        openConversationPanel(targetNodeId, { reason: "bootstrap-target-conversation" });
      }
      powanExplorer.focusViewportOnNode(targetNodeId, "bootstrap-target-node-focus");
    })
    .catch((error) => {
      saveState.textContent = "error";
      logEvent("error", "load-document-error", {
        message: `document load failed: ${documentName}: ${error.message}`,
        name: documentName,
      });
      console.error(error);
    });
}
