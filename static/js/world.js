function panelTabEntries() {
  return [
    { id: "world", button: panelWorldTab, pane: panelWorldPane },
    { id: "settings", button: panelSettingsTab, pane: panelSettingsPane },
    { id: "history", button: panelHistoryTab, pane: panelHistoryPane },
    { id: "git-history", button: panelGitHistoryTab, pane: panelGitHistoryPane },
  ];
}

function normalizePanelTab(tab) {
  return ["world", "settings", "history", "git-history"].includes(tab) ? tab : "world";
}

function syncPanelTabs({ focus = false } = {}) {
  activePanelTab = normalizePanelTab(activePanelTab);
  if (panel) {
    panel.classList.remove("code-mode");
  }
  if (normalPanel) {
    normalPanel.hidden = false;
  }
  for (const entry of panelTabEntries()) {
    const active = entry.id === activePanelTab;
    if (entry.button) {
      entry.button.classList.toggle("active", active);
      entry.button.setAttribute("aria-selected", active ? "true" : "false");
      entry.button.tabIndex = active ? 0 : -1;
      if (active && focus) {
        entry.button.focus();
      }
    }
    if (entry.pane) {
      entry.pane.hidden = !active;
    }
  }
}

function setPanelTab(tab, { focus = false, reason = "set-panel-tab" } = {}) {
  activePanelTab = normalizePanelTab(tab);
  if (activePanelTab === "code" && nodeById(selectedId) && codePanelNodeId !== selectedId) {
    powanExplorer.setCodeNode(selectedId, `${reason}-code-node`);
  } else if (activePanelTab === "design" && nodeById(selectedId) && designPanelNodeId !== selectedId) {
    setDesignNode(selectedId, `${reason}-design-node`);
  }
  syncPanelTabs({ focus });
  if (activePanelTab === "code") {
    syncCodePanel();
  } else if (activePanelTab === "design") {
    syncDesignPanel();
  } else if (activePanelTab === "git-history" && typeof refreshPowanGitHistory === "function") {
    refreshPowanGitHistory({ reason });
  } else if (activePanelTab === "history" && typeof refreshConversationHistory === "function") {
    refreshConversationHistory({ reason });
  }
  logEvent("debug", reason, { tab: activePanelTab });
}

function setDesignNode(nodeId, reason = "set-design-node") {
  designPanelNodeId = nodeById(nodeId) ? nodeId : null;
  logEvent("debug", reason, { nodeId: designPanelNodeId });
  syncDesignPanel();
}

function openDesignViewer(nodeId) {
  const node = nodeById(nodeId);
  if (!node) {
    logEvent("warn", "open-design-missing-node", { nodeId });
    return;
  }
  powanExplorer.touchPowan(node.id, "open-design-touch");
  powanExplorer.setSelected(node.id, "open-design-select");
  selectNode(node.id);
  setDesignNode(node.id, "open-design-set-node");
  setPanelTab("design", { reason: "open-design-tab" });
}

function syncDesignPanel() {
  if (activePanelTab === "design" && !nodeById(designPanelNodeId) && nodeById(selectedId)) {
    designPanelNodeId = selectedId;
  }
  const node = nodeById(designPanelNodeId);
  if (!designPanelNodeName || !designMarkdownView) {
    return;
  }
  if (!node) {
    designPanelNodeName.textContent = "ポワン未選択";
    designMarkdownView.classList.add("is-empty");
    designMarkdownView.textContent = "設計Markdownはまだありません。";
    if (copyDesignButton) {
      copyDesignButton.disabled = true;
    }
    return;
  }
  const design = String(node.designMarkdown || "");
  designPanelNodeName.textContent = meaningName(node);
  if (design.trim()) {
    designMarkdownView.classList.remove("is-empty");
    designMarkdownView.innerHTML = renderDesignMarkdown(design);
  } else {
    designMarkdownView.classList.add("is-empty");
    designMarkdownView.textContent = "設計Markdownはまだありません。";
  }
  if (copyDesignButton) {
    copyDesignButton.disabled = !design.trim();
  }
}

function renderDesignMarkdown(markdown) {
  const lines = String(markdown || "").replace(/\r\n/g, "\n").replace(/\r/g, "\n").split("\n");
  const html = [];
  for (let index = 0; index < lines.length;) {
    const rawLine = lines[index] || "";
    const trimmed = rawLine.trim();
    if (!trimmed) {
      index += 1;
      continue;
    }
    const fenceMatch = trimmed.match(/^```([A-Za-z0-9_+.-]*)\s*$/);
    if (fenceMatch) {
      const codeLines = [];
      index += 1;
      while (index < lines.length && !String(lines[index] || "").trim().startsWith("```")) {
        codeLines.push(lines[index] || "");
        index += 1;
      }
      if (index < lines.length) {
        index += 1;
      }
      const language = fenceMatch[1] ? ` data-language="${escapeHtml(fenceMatch[1])}"` : "";
      html.push(`<pre class="design-code-block"${language}><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
      continue;
    }
    const headingMatch = trimmed.match(/^(#{1,6})\s+(.+)$/);
    if (headingMatch) {
      const level = Math.min(headingMatch[1].length, 6);
      html.push(`<h${level}>${renderMarkdownInline(headingMatch[2])}</h${level}>`);
      index += 1;
      continue;
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
      html.push("<hr>");
      index += 1;
      continue;
    }
    if (isMarkdownTableStart(lines, index)) {
      const headers = splitMarkdownTableRow(lines[index]);
      index += 2;
      const rows = [];
      while (index < lines.length && splitMarkdownTableRow(lines[index]).length > 1 && lines[index].trim()) {
        rows.push(splitMarkdownTableRow(lines[index]));
        index += 1;
      }
      html.push(renderMarkdownTable(headers, rows));
      continue;
    }
    if (/^\s*>/.test(rawLine)) {
      const quoteLines = [];
      while (index < lines.length && /^\s*>/.test(lines[index] || "")) {
        quoteLines.push(String(lines[index] || "").replace(/^\s*>\s?/, ""));
        index += 1;
      }
      html.push(`<blockquote>${renderDesignMarkdown(quoteLines.join("\n"))}</blockquote>`);
      continue;
    }
    const ordered = /^\s*\d+[.)]\s+/.test(rawLine);
    const unordered = /^\s*[-*+]\s+/.test(rawLine);
    if (ordered || unordered) {
      const items = [];
      const markerPattern = ordered ? /^\s*\d+[.)]\s+/ : /^\s*[-*+]\s+/;
      while (index < lines.length && markerPattern.test(lines[index] || "")) {
        items.push(String(lines[index] || "").replace(markerPattern, ""));
        index += 1;
      }
      const tag = ordered ? "ol" : "ul";
      html.push(`<${tag}>${items.map((item) => `<li>${renderMarkdownInline(item)}</li>`).join("")}</${tag}>`);
      continue;
    }
    const paragraphLines = [trimmed];
    index += 1;
    while (index < lines.length && lines[index].trim() && !isMarkdownBlockStart(lines, index)) {
      paragraphLines.push(lines[index].trim());
      index += 1;
    }
    html.push(`<p>${renderMarkdownInline(paragraphLines.join(" "))}</p>`);
  }
  return html.join("");
}

function isMarkdownBlockStart(lines, index) {
  const line = String(lines[index] || "");
  const trimmed = line.trim();
  return (
    /^```/.test(trimmed)
    || /^(#{1,6})\s+/.test(trimmed)
    || /^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)
    || /^\s*>/.test(line)
    || /^\s*\d+[.)]\s+/.test(line)
    || /^\s*[-*+]\s+/.test(line)
    || isMarkdownTableStart(lines, index)
  );
}

function isMarkdownTableStart(lines, index) {
  const line = String(lines[index] || "");
  const next = String(lines[index + 1] || "");
  return (
    splitMarkdownTableRow(line).length > 1
    && /^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)+\|?\s*$/.test(next)
  );
}

function splitMarkdownTableRow(line) {
  const trimmed = String(line || "").trim();
  if (!trimmed.includes("|")) {
    return [];
  }
  const withoutEdges = trimmed.replace(/^\|/, "").replace(/\|$/, "");
  return withoutEdges.split("|").map((cell) => cell.trim());
}

function renderMarkdownTable(headers, rows) {
  const head = headers.map((cell) => `<th>${renderMarkdownInline(cell)}</th>`).join("");
  const body = rows
    .map((row) => `<tr>${headers.map((_, index) => `<td>${renderMarkdownInline(row[index] || "")}</td>`).join("")}</tr>`)
    .join("");
  return `<div class="design-table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
}

function renderMarkdownInline(value) {
  let text = escapeHtml(value);
  text = text.replace(/`([^`]+)`/g, "<code>$1</code>");
  text = text.replace(/\[([^\]]+)\]\(([^)\s]+)(?:\s+&quot;[^&]*&quot;)?\)/g, (_match, label, href) => {
    const safeHref = safeMarkdownHref(href);
    if (!safeHref) {
      return label;
    }
    return `<a href="${safeHref}" target="_blank" rel="noreferrer noopener">${label}</a>`;
  });
  text = text.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  text = text.replace(/__([^_]+)__/g, "<strong>$1</strong>");
  text = text.replace(/(^|[\s(])\*([^*\n]+)\*/g, "$1<em>$2</em>");
  text = text.replace(/(^|[\s(])_([^_\n]+)_/g, "$1<em>$2</em>");
  return text;
}

function escapeHtml(value) {
  return String(value || "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function safeMarkdownHref(value) {
  const href = String(value || "").trim();
  if (!href) {
    return "";
  }
  const lowered = href.toLowerCase();
  if (
    lowered.startsWith("http://")
    || lowered.startsWith("https://")
    || lowered.startsWith("mailto:")
    || lowered.startsWith("#")
    || lowered.startsWith("/")
    || lowered.startsWith("./")
    || lowered.startsWith("../")
  ) {
    return href;
  }
  return "";
}

async function refreshPowanGitHistory({ reason = "git-history-refresh" } = {}) {
  if (!gitHistoryList || !projectName || !documentName || gitHistoryLoading) {
    return;
  }
  gitHistoryLoading = true;
  gitHistoryList.innerHTML = "";
  const loading = document.createElement("div");
  loading.className = "conversation-history-loading";
  loading.textContent = "Git履歴を読んでいます...";
  gitHistoryList.append(loading);
  try {
    const response = await fetch(
      `/api/powan-git-history?project=${encodeURIComponent(projectName)}&file=${encodeURIComponent(documentName)}&limit=80`,
    );
    const body = await response.json().catch(() => ({ detail: `git history failed: ${response.status}` }));
    if (!response.ok) {
      throw new Error(body.detail || `git history failed: ${response.status}`);
    }
    renderPowanGitHistory(body);
    logEvent("debug", reason, {
      count: Array.isArray(body.commits) ? body.commits.length : 0,
      historyExists: Boolean(body.historyExists),
    });
  } catch (error) {
    gitHistoryList.innerHTML = "";
    const item = document.createElement("div");
    item.className = "conversation-history-empty";
    item.textContent = `Git履歴を読めませんでした: ${error.message}`;
    gitHistoryList.append(item);
    logEvent("error", "git-history-refresh-error", { message: error.message });
  } finally {
    gitHistoryLoading = false;
  }
}

function renderPowanGitHistory(data) {
  gitHistoryList.innerHTML = "";
  const commits = Array.isArray(data?.commits) ? data.commits : [];
  if (gitHistoryMeta) {
    gitHistoryMeta.textContent = data?.snapshot || "semantic history";
  }
  if (!data?.historyExists) {
    const empty = document.createElement("div");
    empty.className = "conversation-history-empty";
    empty.textContent = ".powan_history はまだありません。保存すると作られます。";
    gitHistoryList.append(empty);
    return;
  }
  if (!commits.length) {
    const empty = document.createElement("div");
    empty.className = "conversation-history-empty";
    empty.textContent = "このpowanファイルのGit履歴はまだありません。";
    gitHistoryList.append(empty);
    return;
  }
  for (const commit of commits) {
    const item = document.createElement("article");
    item.className = "git-history-item";
    item.tabIndex = 0;
    item.setAttribute("role", "button");
    item.setAttribute("aria-expanded", "false");
    const subject = document.createElement("div");
    subject.className = "git-history-subject";
    subject.textContent = formatPowanGitMessageLine(commit.subject || commit.shortSha || "commit");
    const meta = document.createElement("div");
    meta.className = "git-history-date";
    meta.textContent = formatHistoryTime(commit.date);
    const detail = document.createElement("pre");
    detail.className = "git-history-detail";
    detail.textContent = formatPowanGitMessage(commit.message || commit.subject || "");
    item.addEventListener("click", () => togglePowanGitHistoryItem(item));
    item.addEventListener("keydown", (event) => {
      if (event.key !== "Enter" && event.key !== " ") {
        return;
      }
      event.preventDefault();
      togglePowanGitHistoryItem(item);
    });
    item.append(subject, meta, detail);
    gitHistoryList.append(item);
  }
}

function togglePowanGitHistoryItem(item) {
  const nextOpen = !item.classList.contains("is-open");
  item.classList.toggle("is-open", nextOpen);
  item.setAttribute("aria-expanded", nextOpen ? "true" : "false");
}

function formatPowanGitMessage(value) {
  return String(value || "")
    .split(/\r?\n/)
    .map((line) => formatPowanGitMessageLine(line))
    .join("\n");
}

function formatPowanGitMessageLine(value) {
  const line = String(value || "");
  const subjectMatch = line.match(
    /^powan:\s+add\s+(\d+)\s+delete\s+(\d+)\s+move\s+(\d+)\s+code\s+(\d+)\s+design\s+(\d+)\s+edit\s+(\d+)$/,
  );
  if (subjectMatch) {
    return `ポワン変更: 追加 ${subjectMatch[1]} 削除 ${subjectMatch[2]} 移動 ${subjectMatch[3]} コード ${subjectMatch[4]} 設計 ${subjectMatch[5]} 編集 ${subjectMatch[6]}`;
  }
  const prefixMap = [
    [/^document:/, "ファイル:"],
    [/^added:/, "追加:"],
    [/^deleted:/, "削除:"],
    [/^moved:/, "移動:"],
    [/^code_changed:/, "コード変更:"],
    [/^design_changed:/, "設計変更:"],
    [/^edited:/, "本文変更:"],
  ];
  let formatted = line;
  for (const [pattern, replacement] of prefixMap) {
    if (pattern.test(formatted)) {
      formatted = formatted.replace(pattern, replacement);
      break;
    }
  }
  formatted = formatted.replace(/: none$/, ": なし");
  formatted = formatted.replace(/: title\b/g, ": 名前");
  formatted = formatted.replace(/,\s*title\b/g, ", 名前");
  formatted = formatted.replace(/: body\b/g, ": 意味");
  formatted = formatted.replace(/,\s*body\b/g, ", 意味");
  formatted = formatted.replace(/: powanKind\b/g, ": 種類");
  formatted = formatted.replace(/,\s*powanKind\b/g, ", 種類");
  return formatted;
}

function formatHistoryTime(value) {
  if (!value) {
    return "";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return String(value);
  }
  return date.toLocaleString("ja-JP", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

function openCodeEditor(nodeId) {
  const node = nodeById(nodeId);
  if (!node) {
    logEvent("warn", "open-code-missing-node", { nodeId });
    return;
  }
  powanExplorer.touchPowan(node.id, "open-code-touch");
  powanExplorer.setCodeNode(node.id, "open-code-set-node");
  powanExplorer.setSelected(node.id, "open-code-select");
  selectNode(node.id);
  setPanelTab("world", { reason: "open-code-ui-retired" });
  logEvent("debug", "open-code-ui-retired", { nodeId });
}

function closeCodeEditor() {
  powanExplorer.closeCode("close-code-editor");
}

function syncCodePanel() {
  if (activePanelTab === "code" && !nodeById(codePanelNodeId) && nodeById(selectedId)) {
    codePanelNodeId = selectedId;
  }
  const codeNode = nodeById(codePanelNodeId);
  syncPanelTabs();
  if (!codeEditorNodeName || !codeLanguageSelect || !codeInput) {
    return;
  }
  if (!codeNode) {
    codeEditorNodeName.textContent = "ポワン未選択";
    codeLanguageSelect.disabled = true;
    codeInput.disabled = true;
    if (codeInput.value !== "") {
      codeInput.value = "";
    }
    if (codeEditor) {
      setCodeEditorValue(codeEditor, "");
    }
    updateCodeLineNumbers();
    return;
  }
  codeLanguageSelect.disabled = false;
  codeInput.disabled = false;
  const editor = activePanelTab === "code" ? ensureCodeEditor() : codeEditor;
  codeEditorNodeName.textContent = meaningName(codeNode);
  codeLanguageSelect.value = codeNode.codeLanguage || "auto";
  const code = codeNode.code || "";
  if (editor) {
    Promise.resolve(editor).then((readyEditor) => {
      if (!readyEditor) {
        if (codeInput.value !== code) {
          codeInput.value = code;
        }
        return;
      }
      if (codePanelNodeId !== codeNode.id) {
        return;
      }
      setCodeEditorValue(readyEditor, code);
      setCodeEditorLanguage(readyEditor, codeNode.codeLanguage || "auto", code);
    });
  } else if (codeInput.value !== code) {
    codeInput.value = code;
  }
  updateCodeLineNumbers();
}

function ensureCodeEditor() {
  if (codeEditor) {
    return codeEditor;
  }
  if (!codeEditorHost) {
    return null;
  }
  if (codeEditorReady) {
    return codeEditorReady;
  }
  codeEditorReady = loadCodeMirror6().then((modules) => {
    codeEditorModules = modules;
    const codeNode = nodeById(codePanelNodeId);
    const initialLanguage = codeNode?.codeLanguage || "auto";
    currentCodeEditorLanguage = resolvedCodeLanguage(initialLanguage, codeInput.value || "");
    codeEditor = new modules.EditorView({
      doc: codeInput.value || "",
      parent: codeEditorHost,
      extensions: [
        modules.basicSetup,
        modules.oneDark,
        modules.EditorView.lineWrapping,
        languageExtensionForCode(initialLanguage, codeInput.value || ""),
        modules.EditorView.updateListener.of((update) => {
          if (!update.docChanged || syncingCodeEditor) {
            return;
          }
          const node = nodeById(codePanelNodeId);
          if (!node) {
            return;
          }
          powanExplorer.updateCode(node.id, update.state.doc.toString(), {
            renderAfter: true,
            reason: "codemirror6-code-change",
          });
        }),
      ],
    });
    codeInput.classList.add("code-input-hidden");
    logEvent("debug", "codemirror6-ready");
    return codeEditor;
  }).catch((error) => {
    logEvent("error", "codemirror6-load-error", { message: error.message });
    codeEditorReady = null;
    return null;
  });
  return codeEditorReady;
}

async function loadCodeMirror6() {
  const [
    codemirror,
    oneDark,
    javascript,
    python,
    html,
    css,
    json,
  ] = await Promise.all([
    import("https://esm.sh/codemirror@6.0.2"),
    import("https://esm.sh/@codemirror/theme-one-dark@6.1.3"),
    import("https://esm.sh/@codemirror/lang-javascript@6.2.4"),
    import("https://esm.sh/@codemirror/lang-python@6.2.1"),
    import("https://esm.sh/@codemirror/lang-html@6.4.9"),
    import("https://esm.sh/@codemirror/lang-css@6.3.1"),
    import("https://esm.sh/@codemirror/lang-json@6.0.2"),
  ]);
  return {
    EditorView: codemirror.EditorView,
    basicSetup: codemirror.basicSetup,
    oneDark: oneDark.oneDark,
    javascript: javascript.javascript,
    python: python.python,
    html: html.html,
    css: css.css,
    json: json.json,
  };
}

function codeEditorValue(editor) {
  return editor.state.doc.toString();
}

function setCodeEditorValue(editor, code) {
  if (codeEditorValue(editor) === code) {
    return;
  }
  syncingCodeEditor = true;
  editor.dispatch({
    changes: {
      from: 0,
      to: editor.state.doc.length,
      insert: code,
    },
  });
  syncingCodeEditor = false;
}

function inferCodeLanguage(code) {
  const trimmed = (code || "").trimStart();
  if (/^<(!doctype|html|[a-z][\w:-]*[\s>])/i.test(trimmed)) {
    return "html";
  }
  if (/^\s*[{[]/.test(trimmed)) {
    return "json";
  }
  if (/\b(from\s+\S+\s+import|def\s+\w+\(|import\s+\w+|if\s+__name__\s*==)/.test(code)) {
    return "python";
  }
  if (/\b(function|const|let|var|=>|import\s+.*from|export\s+)/.test(code)) {
    return "javascript";
  }
  if (/[.#][\w-]+\s*\{|\b[a-z-]+\s*:\s*[^;]+;/.test(code)) {
    return "css";
  }
  return "python";
}

function languageExtensionForCode(language, code) {
  if (!codeEditorModules) {
    return [];
  }
  const resolvedLanguage = resolvedCodeLanguage(language, code);
  if (resolvedLanguage === "javascript") {
    return codeEditorModules.javascript({ jsx: true, typescript: true });
  }
  if (resolvedLanguage === "html") {
    return codeEditorModules.html();
  }
  if (resolvedLanguage === "css") {
    return codeEditorModules.css();
  }
  if (resolvedLanguage === "json") {
    return codeEditorModules.json();
  }
  return codeEditorModules.python();
}

function resolvedCodeLanguage(language, code) {
  return language === "auto" ? inferCodeLanguage(code) : language;
}

function setCodeEditorLanguage(editor, language, code) {
  const nextLanguage = resolvedCodeLanguage(language, code);
  if (currentCodeEditorLanguage === nextLanguage) {
    return;
  }
  currentCodeEditorLanguage = nextLanguage;
  rebuildCodeEditor(editor, code);
}

function rebuildCodeEditor(editor, code) {
  const shouldFocus = document.activeElement && editor.dom.contains(document.activeElement);
  editor.destroy();
  codeEditor = null;
  codeEditorReady = null;
  codeEditorHost.innerHTML = "";
  codeInput.value = code;
  codeInput.classList.remove("code-input-hidden");
  const nextEditor = ensureCodeEditor();
  Promise.resolve(nextEditor).then((readyEditor) => {
    if (shouldFocus && readyEditor) {
      readyEditor.focus();
    }
  });
}

function updateCodeLineNumbers() {
  if (codeEditor) {
    return;
  }
  const lineCount = Math.max(1, codeInput.value.split("\n").length);
  codeLineNumbers.textContent = Array.from({ length: lineCount }, (_, index) => String(index + 1)).join("\n");
}

function textStats(text) {
  const value = text || "";
  const lines = value.split("\n");
  return {
    chars: value.length,
    lineBreaks: Math.max(0, lines.length - 1),
    lines,
    longestLine: lines.reduce((longest, line) => Math.max(longest, line.length), 0),
  };
}

function observeCharacterCount(node) {
  return textStats(meaningSurfaceText(node));
}

function observeLineBreaks(node) {
  return textStats(meaningSurfaceText(node)).lineBreaks;
}

function ensureMeasureBox() {
  if (measureBox) {
    return measureBox;
  }
  measureBox = document.createElement("div");
  measureBox.className = "text-measure";
  measureBox.setAttribute("aria-hidden", "true");
  document.body.appendChild(measureBox);
  return measureBox;
}

function measureTextBlock(text, className) {
  const box = ensureMeasureBox();
  box.className = `text-measure ${className}`;
  box.textContent = text || " ";
  return {
    width: Math.ceil(box.scrollWidth),
    height: Math.ceil(box.scrollHeight),
  };
}

function measureTextAndLineNeeds(node) {
  const stats = observeCharacterCount(node);
  const bodySize = measureTextBlock(meaningSurfaceText(node) || " ", "measure-body");
  return {
    stats,
    lineBreaks: observeLineBreaks(node),
    bodySize,
  };
}

function frameIsNearText(element, contentWidth, contentHeight) {
  const innerWidth = element.clientWidth - NODE_LIMITS.paddingX;
  const innerHeight = element.clientHeight - NODE_LIMITS.paddingY;
  return (
    innerWidth - contentWidth < NODE_LIMITS.edgeGuard ||
    innerHeight - contentHeight < NODE_LIMITS.edgeGuard
  );
}

function calculateFrameSize(node, element) {
  const needs = measureTextAndLineNeeds(node);
  const contentWidth = needs.bodySize.width;
  const contentHeight = needs.bodySize.height;
  const nearEdge = frameIsNearText(element, contentWidth, contentHeight);
  const pressure = nearEdge ? NODE_LIMITS.edgeGuard : Math.max(16, NODE_LIMITS.edgeGuard - needs.stats.chars * 0.02);
  const heldMinimum = minimumFrameSizeForHeldMeanings(node);
  return {
    width: Math.min(
      NODE_LIMITS.maxWidth,
      Math.max(NODE_LIMITS.minWidth, heldMinimum.width, contentWidth + NODE_LIMITS.paddingX + pressure),
    ),
    height: Math.min(
      NODE_LIMITS.maxHeight,
      Math.max(NODE_LIMITS.minHeight, heldMinimum.height, contentHeight + NODE_LIMITS.paddingY + pressure),
    ),
    needs,
  };
}

function minimumFrameSizeForHeldMeanings(node) {
  if (typeof powanExplorer === "undefined" || typeof powanPlacement === "undefined") {
    return { width: 0, height: 0 };
  }
  const childCount = powanExplorer.childrenOf(node).length;
  if (!childCount) {
    return { width: 0, height: 0 };
  }
  const columns = Math.ceil(Math.sqrt(childCount));
  const rows = Math.ceil(childCount / columns);
  const size = powanPlacement.nestedChildSize(childCount);
  const inset = powanPlacement.nestedDisplayInset || 28;
  return {
    width: inset * 2 + columns * size.width + Math.max(0, columns - 1) * 10,
    height: inset * 2 + rows * size.height + Math.max(0, rows - 1) * 8,
  };
}

function growFrame(element, width, height, { instant = false } = {}) {
  element.classList.toggle("instant-resize", instant);
  element.style.width = `${width}px`;
  element.style.height = `${height}px`;
  if (typeof powanSoftBodyView !== "undefined") {
    powanSoftBodyView.resizeElement(element, { width, height });
  }
  if (instant) {
    requestAnimationFrame(() => element.classList.remove("instant-resize"));
  }
}

function preventTextOvertake(node, element, size) {
  const body = element.querySelector(".node-body");
  if (!body) {
    return;
  }
  const availableHeight = Math.max(28, size.height - NODE_LIMITS.paddingY);
  body.style.height = "auto";
  const bodyHeight = Math.max(28, Math.min(availableHeight, body.scrollHeight || 28));
  body.style.height = `${bodyHeight}px`;
}

function fitFrameToText(node, element, { persist = true, instant = false } = {}) {
  if (node.userSized) {
    const layout = displayLayoutForNode(node);
    growFrame(element, layout.width, layout.height, { instant });
    preventTextOvertake(node, element, layout);
    return;
  }
  const size = calculateFrameSize(node, element);
  const previous = displayLayoutForNode(node);
  const width = Math.round(size.width);
  const height = Math.round(size.height);
  const centerPatch = !node.parent ? {
    x: Number(node.layout.x) + (Number(node.layout.width) - width) / 2,
    y: Number(node.layout.y) + (Number(node.layout.height) - height) / 2,
  } : {};
  if (!node.parent) {
    element.style.left = `${previous.x + (previous.width - width) / 2}px`;
    element.style.top = `${previous.y + (previous.height - height) / 2}px`;
  }
  growFrame(element, size.width, size.height, { instant });
  preventTextOvertake(node, element, size);
  if (persist) {
    powanExplorer.syncChildCoordinatesFromWorld(
      node.id,
      node.parent || null,
      {
        ...centerPatch,
        width,
        height,
      },
      "fit-frame-layout",
    );
  }
}

function classifyPointerIntent(intent, event) {
  const dx = event.clientX - intent.startX;
  const dy = event.clientY - intent.startY;
  const distance = Math.hypot(dx, dy);
  return distance >= DRAG_THRESHOLD_PX ? "drag" : "click";
}

var multiDrag = null;

function shouldPreserveMultiSelectionForDrag(nodeId, event) {
  return Boolean(
    nodeId &&
    isNodeSelected(nodeId) &&
    selectionCount() > 1 &&
    !event?.ctrlKey &&
    !event?.metaKey &&
    !event?.shiftKey
  );
}

function applySelectionForPointerDrag(nodeId, event) {
  if (shouldPreserveMultiSelectionForDrag(nodeId, event)) {
    refreshSelectionVisuals();
    return selectedNodeIds();
  }
  return applySelectionFromEvent(nodeId, event, { scope: "canvas" });
}

function multiDragEntry(nodeId) {
  const node = nodeById(nodeId);
  const element = visualElementById(nodeId);
  if (!node || !element) {
    return null;
  }
  const startNodeLayout = { ...(node.layout || {}) };
  const startNestedLayoutByParent = JSON.parse(JSON.stringify(node.nestedLayoutByParent || {}));
  const startStyle = {
    left: element.style.left,
    top: element.style.top,
  };
  const isNested = element.classList.contains("nested-meaning") || element.classList.contains("nested-preview-meaning");
  if (!isNested) {
    const layout = displayLayoutForNode(node);
    const renderedX = Number.parseFloat(element.style.left);
    const renderedY = Number.parseFloat(element.style.top);
    const startX = Number.isFinite(renderedX) ? renderedX : layout.x;
    const startY = Number.isFinite(renderedY) ? renderedY : layout.y;
    const scale = Math.max(0.0001, Number(viewport.scale || 1));
    return {
      id: node.id,
      kind: "world",
      node,
      element,
      parentId: node.parent || null,
      startNodeLayout,
      startNestedLayoutByParent,
      startStyle,
      startX,
      startY,
      screenScale: scale,
      screenBounds: {
        minX: -startX * scale,
        maxX: (powanWorkspace.size - layout.width - startX) * scale,
        minY: -startY * scale,
        maxY: (powanWorkspace.size - layout.height - startY) * scale,
      },
    };
  }
  const layer = element.closest(".nested-preview-layer") || element.closest(".nested-layer");
  const parent = nodeById(node.parent);
  const elementRect = element.getBoundingClientRect();
  const layerRect = layer?.getBoundingClientRect?.();
  if (!layer || !parent || !layerRect) {
    return null;
  }
  const screenScale = Math.max(0.0001, layerRect.width / Math.max(1, layer.offsetWidth));
  const frame = powanPlacement.dragFrameForNestedLayer(layer, element);
  const localRect = powanNestedDrag.localRectFromScreenRect({ layer, element, frame }, elementRect);
  if (!localRect) {
    return null;
  }
  return {
    id: node.id,
    kind: "nested",
    node,
    element,
    parent,
    parentId: parent.id,
    layer,
    frame,
    startNodeLayout,
    startNestedLayoutByParent,
    startStyle,
    startRect: localRect,
    startX: localRect.x,
    startY: localRect.y,
    screenScale,
    screenBounds: {
      minX: layerRect.left - elementRect.left,
      maxX: layerRect.right - elementRect.right,
      minY: layerRect.top - elementRect.top,
      maxY: layerRect.bottom - elementRect.bottom,
    },
  };
}

function beginMultiDrag({ nodeId, element, pointerId, startX, startY }) {
  if (!shouldPreserveMultiSelectionForDrag(nodeId, {})) {
    return false;
  }
  const selectionIds = selectedNodeIds();
  const rootIds = powanMultiDragGeometry.normalizeRootIds(
    selectionIds,
    (id) => nodeById(id)?.parent || null,
  );
  const entries = rootIds.map(multiDragEntry).filter(Boolean);
  if (!entries.length) {
    return false;
  }
  const groupKey = `multi-drag:${rootIds.slice().sort().join(",")}`;
  powanExplorer.recordHistory("multi-drag-start", { groupKey });
  powanExplorer.touchPowans(rootIds, "multi-drag-start-touch");
  for (const entry of entries) {
    entry.element.classList.add("dragging", "multi-dragging");
  }
  multiDrag = {
    id: nodeId,
    element,
    pointerId,
    startX,
    startY,
    entries,
    rootIds,
    selectionIds,
    groupKey,
    moved: false,
    lastDelta: { x: 0, y: 0 },
  };
  document.body.classList.add("multi-drag-active");
  logEvent("debug", "multi-drag-start", {
    nodeId,
    selectionIds,
    rootIds,
    entryKinds: entries.map((entry) => ({ id: entry.id, kind: entry.kind, parentId: entry.parentId })),
  });
  return true;
}

function moveMultiDrag(event) {
  if (!multiDrag || event.pointerId !== multiDrag.pointerId) {
    return false;
  }
  const requested = {
    x: event.clientX - multiDrag.startX,
    y: event.clientY - multiDrag.startY,
  };
  const delta = powanMultiDragGeometry.clampScreenDelta(multiDrag.entries, requested);
  for (const entry of multiDrag.entries) {
    const position = powanMultiDragGeometry.positionForEntry(entry, delta);
    entry.element.style.left = `${position.x}px`;
    entry.element.style.top = `${position.y}px`;
    if (entry.kind === "nested") {
      const localRect = {
        ...entry.startRect,
        x: position.x,
        y: position.y,
      };
      powanExplorer.syncChildCoordinatesFromNested(
        entry.id,
        entry.parentId,
        localRect,
        "multi-drag-nested-layout",
        entry.frame,
      );
    } else {
      powanExplorer.syncChildCoordinatesFromWorld(
        entry.id,
        entry.parentId,
        { x: Math.round(position.x), y: Math.round(position.y) },
        "multi-drag-world-layout",
      );
    }
  }
  multiDrag.moved = multiDrag.moved || Math.abs(delta.x) > 0.01 || Math.abs(delta.y) > 0.01;
  multiDrag.lastDelta = { x: delta.x, y: delta.y };
  updateCoordinateBadge(nodeById(selectedId));
  setDirty("multi-drag-layout");
  return true;
}

function finishMultiDrag({ cancel = false, reason = "multi-drag-end" } = {}) {
  if (!multiDrag) {
    return null;
  }
  const finished = multiDrag;
  multiDrag = null;
  if (cancel && finished.moved) {
    for (const entry of finished.entries) {
      powanExplorer.setNodeLayout(entry.id, entry.startNodeLayout, "multi-drag-cancel-restore");
      entry.node.nestedLayoutByParent = entry.startNestedLayoutByParent;
      entry.element.style.left = entry.startStyle.left;
      entry.element.style.top = entry.startStyle.top;
    }
    setDirty("multi-drag-cancel-restore");
  }
  for (const entry of finished.entries) {
    entry.element.classList.remove("dragging", "multi-dragging");
  }
  if (finished.element?.hasPointerCapture?.(finished.pointerId)) {
    finished.element.releasePointerCapture(finished.pointerId);
  }
  document.body.classList.remove("multi-drag-active");
  powanExplorer.endHistoryGroup(finished.groupKey);
  refreshSelectionVisuals();
  clearDropTargets();
  logEvent("debug", reason, {
    nodeId: finished.id,
    rootIds: finished.rootIds,
    selectionIds: finished.selectionIds,
    moved: finished.moved,
    cancelled: cancel,
    delta: finished.lastDelta,
    reparented: false,
  });
  return finished;
}

function beginPointerIntent(event, node, element) {
  if (event.button === 1) {
    event.preventDefault();
    applySelectionFromEvent(node.id, event, { scope: "canvas" });
    powanExplorer.enterWorld(node.id, element);
    return;
  }
  if (event.button !== 0) {
    return;
  }
  if (openParentId === node.id) {
    event.preventDefault();
    applySelectionFromEvent(node.id, event, { scope: "canvas" });
    logEvent("trace", "drag-intent-blocked-open-parent", {
      nodeId: node.id,
      pointerId: event.pointerId,
      clientX: Math.round(event.clientX),
      clientY: Math.round(event.clientY),
    });
    return;
  }
  event.preventDefault();
  applySelectionForPointerDrag(node.id, event);
  pointerIntent = {
    id: node.id,
    element,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
    selectionApplied: true,
  };
  element.setPointerCapture(event.pointerId);
  logEvent("trace", "drag-intent-start", {
    nodeId: node.id,
    pointerId: event.pointerId,
    startX: Math.round(event.clientX),
    startY: Math.round(event.clientY),
    displayLayout: displayLayoutForNode(node),
  });
}

function leaveChildEditMode() {
  if (!childEditParentId) {
    return;
  }
  powanExplorer.setChildEditParent(null, "leave-child-edit-mode");
  render();
}

function focusNodeBody(element) {
  const body = element.querySelector(":scope > .node-body") || element.querySelector(".node-body");
  if (!body) {
    return false;
  }
  element.classList.add("meaning-editing");
  body.focus();
  const end = body.value.length;
  body.setSelectionRange(end, end);
  return true;
}

function focusPanelMeaningInput(node) {
  powanExplorer.select(node.id);
  selectNode(node.id);
  titleInput.focus();
  titleInput.select();
  logEvent("debug", "meaning-editor-open-panel", { nodeId: node.id });
}

function openMeaningEditor(nodeId) {
  const node = nodeById(nodeId);
  if (!node) {
    logEvent("warn", "meaning-editor-missing-node", { nodeId });
    return;
  }
  powanExplorer.touchPowan(node.id, "meaning-editor-touch");
  powanExplorer.select(node.id);
  selectNode(node.id);
  const element = visualElementById(node.id);
  if (!element) {
    focusPanelMeaningInput(node);
    return;
  }
  if (element.classList.contains("nested-meaning")) {
    focusPanelMeaningInput(node);
    logEvent("debug", "meaning-editor-open-nested-panel", { nodeId: node.id });
    return;
  }
  if (element.classList.contains("nested-preview-meaning")) {
    focusPanelMeaningInput(node);
    return;
  }
  if (focusNodeBody(element)) {
    logEvent("debug", "meaning-editor-open-node", { nodeId: node.id });
    return;
  }
  focusPanelMeaningInput(node);
}

function beginNestedPointer(event, node, element) {
  logNestedPointerDebug("nested-pointer-received", event, node, element);
  if (event.button !== 0) {
    logNestedPointerDebug("nested-pointer-rejected-button", event, node, element, { button: event.button });
    return;
  }
  const decision = powanHitTest.dragCueDecision(event, element);
  logNestedPointerDebug("nested-pointer-hit-test", event, node, element, decision);
  if (!decision.canDrag) {
    if (decision.insideEllipse && !decision.textTarget && !decision.nestedTarget) {
      beginPanIntent(event, {
        nodeId: node.parent || node.id,
        nestedNodeId: node.id,
        reason: decision.reason,
        distance: decision.distance,
      });
      logNestedPointerDebug("nested-pointer-pan-intent", event, node, element, decision);
      return;
    }
    applySelectionFromEvent(node.id, event, { scope: "canvas" });
    logNestedPointerDebug("nested-pointer-rejected-edge", event, node, element, decision);
    return;
  }
  event.preventDefault();
  event.stopPropagation();
  applySelectionForPointerDrag(node.id, event);
  const parentElement = element.closest(".node, .nested-meaning, .nested-preview-meaning");
  const layer = element.closest(".nested-preview-layer") || element.closest(".nested-layer");
  const parentNode = nodeById(node.parent);
  logNestedPointerDebug("nested-pointer-context", event, node, element, {
    hasParentElement: Boolean(parentElement),
    hasLayer: Boolean(layer),
    hasParentNode: Boolean(parentNode),
    parentElement: pointerDebugElement(parentElement),
    layer: pointerDebugElement(layer),
  });
  if (!parentElement || !layer || !parentNode) {
    logEvent("trace", "nested-pointer-missing-context", {
      nodeId: node.id,
      parentId: node.parent || null,
      hasParentElement: Boolean(parentElement),
      hasLayer: Boolean(layer),
      hasParentNode: Boolean(parentNode),
    });
    return;
  }
  const elementRect = element.getBoundingClientRect();
  const layerRect = layer.getBoundingClientRect();
  const layerScale = layerRect.width / Math.max(1, layer.offsetWidth);
  logEvent("trace", "nested-pointer-start", {
    nodeId: node.id,
    parentId: parentNode.id,
    pointerId: event.pointerId,
    clientX: Math.round(event.clientX),
    clientY: Math.round(event.clientY),
    layerScale: Number(layerScale.toFixed(3)),
    elementRect: {
      left: Math.round(elementRect.left),
      top: Math.round(elementRect.top),
      width: Math.round(elementRect.width),
      height: Math.round(elementRect.height),
    },
    layerRect: {
      left: Math.round(layerRect.left),
      top: Math.round(layerRect.top),
      width: Math.round(layerRect.width),
      height: Math.round(layerRect.height),
    },
  });
  if (beginMultiDrag({
    nodeId: node.id,
    element,
    pointerId: event.pointerId,
    startX: event.clientX,
    startY: event.clientY,
  })) {
    element.setPointerCapture(event.pointerId);
    return;
  }
  powanExplorer.beginNestedDrag({
    nodeId: node.id,
    parentId: parentNode.id,
    element,
    layer,
    frame: powanPlacement.dragFrameForNestedLayer(layer, element),
    pointerId: event.pointerId,
    offsetX: (event.clientX - elementRect.left) / layerScale,
    offsetY: (event.clientY - elementRect.top) / layerScale,
    startX: event.clientX,
    startY: event.clientY,
  });
  logNestedPointerDebug("nested-pointer-begin-drag-called", event, node, element, {
    layerScale: Number(layerScale.toFixed(3)),
    offsetX: Number(((event.clientX - elementRect.left) / layerScale).toFixed(2)),
    offsetY: Number(((event.clientY - elementRect.top) / layerScale).toFixed(2)),
  });
  element.setPointerCapture(event.pointerId);
}

function startDrag(intent, event) {
  const node = nodeById(intent.id);
  const element = intent.element;
  if (!node || !element) {
    return;
  }
  if (beginMultiDrag({
    nodeId: node.id,
    element,
    pointerId: intent.pointerId,
    startX: intent.startX,
    startY: intent.startY,
  })) {
    return;
  }
  powanExplorer.touchPowan(node.id, "drag-start-touch");
  const layout = displayLayoutForNode(node);
  const start = screenToWorld(intent.startX, intent.startY);
  drag = {
    id: node.id,
    offsetX: start.x - layout.x,
    offsetY: start.y - layout.y,
    element,
    lastX: event.clientX,
    lastY: event.clientY,
  };
  powanExplorer.recordHistory("drag-node-start", { groupKey: `drag:${node.id}` });
  powanExplorer.beginPowanDragMotion(element, drag.offsetX, drag.offsetY);
  logEvent("trace", "drag-node-start-trace", {
    nodeId: node.id,
    pointerId: intent.pointerId,
    start: {
      x: Math.round(start.x),
      y: Math.round(start.y),
    },
    layout,
    offsetX: Math.round(drag.offsetX),
    offsetY: Math.round(drag.offsetY),
    clientX: Math.round(event.clientX),
    clientY: Math.round(event.clientY),
  });
}

window.addEventListener("pointermove", (event) => {
  if (treeResize) {
    const nextWidth = setLayoutWidth("--tree-panel-width", treeResize.startWidth + event.clientX - treeResize.startX, 160, 520);
    saveStoredLayoutValue("treePanelWidth", nextWidth);
    return;
  }
  if (panelResize) {
    const nextWidth = setLayoutWidth("--panel-width", panelResize.startWidth + panelResize.startX - event.clientX, 260, 760);
    saveStoredLayoutValue("panelWidth", nextWidth);
    return;
  }
  if (conversationResize) {
    event.preventDefault();
    setConversationPanelHeight(
      conversationResize.startHeight + conversationResize.startY - event.clientY,
      "resize-conversation-panel",
    );
    return;
  }
  if (conversationInputResize) {
    setConversationInputHeight(
      conversationInputResize.startHeight + conversationInputResize.startY - event.clientY,
      "resize-conversation-input",
    );
    return;
  }
  if (pan) {
    event.preventDefault();
    const dx = event.clientX - pan.startX;
    const dy = event.clientY - pan.startY;
    pan.moved = pan.moved || Math.hypot(dx, dy) >= DRAG_THRESHOLD_PX;
    viewport.x = pan.viewX + dx;
    viewport.y = pan.viewY + dy;
    applyViewportTransform();
    return;
  }
  if (panIntent && Math.hypot(event.clientX - panIntent.startX, event.clientY - panIntent.startY) >= DRAG_THRESHOLD_PX) {
    startPanFromIntent(panIntent, event);
    return;
  }
  if (nestedDrag) {
    const moved = powanExplorer.moveNestedDrag(event.clientX, event.clientY);
    if (moved) {
      markDropTarget(moved.id, event.clientX, event.clientY);
    }
    return;
  }
  if (pointerIntent && classifyPointerIntent(pointerIntent, event) === "drag") {
    logEvent("trace", "drag-intent-threshold", {
      nodeId: pointerIntent.id,
      pointerId: pointerIntent.pointerId,
      dx: Math.round(event.clientX - pointerIntent.startX),
      dy: Math.round(event.clientY - pointerIntent.startY),
      distance: Number(Math.hypot(event.clientX - pointerIntent.startX, event.clientY - pointerIntent.startY).toFixed(2)),
      clientX: Math.round(event.clientX),
      clientY: Math.round(event.clientY),
    });
    startDrag(pointerIntent, event);
    pointerIntent = null;
  }
  if (multiDrag) {
    moveMultiDrag(event);
    return;
  }
  if (!drag) {
    return;
  }
  const node = nodeById(drag.id);
  if (!node) {
    return;
  }
  const point = screenToWorld(event.clientX, event.clientY);
  const origin = currentWorldOrigin();
  const movedRect = powanExplorer.movePowanDragMotion(point.x, point.y);
  const displayX = Math.max(0, movedRect?.x ?? point.x - drag.offsetX);
  const displayY = Math.max(0, movedRect?.y ?? point.y - drag.offsetY);
  logEvent("trace", "drag-node-move", {
    nodeId: drag.id,
    clientX: Math.round(event.clientX),
    clientY: Math.round(event.clientY),
    worldPoint: {
      x: Math.round(point.x),
      y: Math.round(point.y),
    },
    origin: {
      x: Math.round(origin.x),
      y: Math.round(origin.y),
    },
    offsetX: Math.round(drag.offsetX),
    offsetY: Math.round(drag.offsetY),
    movedRect: movedRect && {
      x: Math.round(movedRect.x),
      y: Math.round(movedRect.y),
      width: Math.round(movedRect.width),
      height: Math.round(movedRect.height),
    },
    displayX: Math.round(displayX),
    displayY: Math.round(displayY),
  });
  powanExplorer.syncChildCoordinatesFromWorld(
    node.id,
    node.parent || null,
    {
      x: Math.round(origin.x + displayX),
      y: Math.round(origin.y + displayY),
    },
    "drag-node-layout",
  );
  updateCoordinateBadge(node);
  markDropTarget(drag.id, event.clientX, event.clientY);
  setDirty();
});

window.addEventListener("pointerup", (event) => {
  if (treeResize) {
    treeResize = null;
    document.body.classList.remove("resizing-tree");
    logEvent("debug", "resize-tree-panel-complete", {
      width: Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--tree-panel-width")),
    });
    return;
  }
  if (panelResize) {
    panelResize = null;
    document.body.classList.remove("resizing-panel");
    logEvent("debug", "resize-panel-complete", {
      width: Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--panel-width")),
    });
    return;
  }
  if (conversationResize) {
    conversationResize = null;
    document.body.classList.remove("resizing-conversation");
    logEvent("debug", "resize-conversation-panel-complete", {
      height: Number.parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--conversation-panel-height")),
    });
    return;
  }
  if (conversationInputResize) {
    conversationInputResize = null;
    document.body.classList.remove("resizing-conversation-input");
    logEvent("debug", "resize-conversation-input-complete", {
      height: currentConversationInputHeight(),
    });
    return;
  }
  if (pan) {
    const finishedPan = finishPan();
    if (!finishedPan?.moved && isCanvasSpace(event.target)) {
      clearSelection("canvas-space-click-clear-selection");
    }
    return;
  }
  if (panIntent) {
    clearPanIntent();
  }
  if (multiDrag) {
    finishMultiDrag({ reason: "multi-drag-pointerup" });
    return;
  }
  if (nestedDrag) {
    powanExplorer.endNestedDrag();
    clearDropTargets();
    return;
  }
  if (pointerIntent) {
    const intent = pointerIntent;
    pointerIntent = null;
    if (classifyPointerIntent(intent, event) === "click") {
      if (!intent.selectionApplied) {
        applySelectionFromEvent(intent.id, event, { scope: "canvas" });
      }
      logEvent("trace", "drag-intent-click", {
        nodeId: intent.id,
        pointerId: intent.pointerId,
        clientX: Math.round(event.clientX),
        clientY: Math.round(event.clientY),
      });
    }
    clearDropTargets();
    return;
  }
  if (!drag) {
    return;
  }
  const finalRect = powanExplorer.currentPowanDragMotionRect();
  if (finalRect) {
    const node = nodeById(drag.id);
    const origin = currentWorldOrigin();
    if (node) {
      powanExplorer.syncChildCoordinatesFromWorld(
        node.id,
        node.parent || null,
        {
          x: Math.round(origin.x + Math.max(0, finalRect.x)),
          y: Math.round(origin.y + Math.max(0, finalRect.y)),
        },
        "drag-node-final-layout",
      );
      updateCoordinateBadge(node);
    }
  }
  const target = findDropTarget(drag.id, event.clientX, event.clientY);
    if (target) {
      powanExplorer.attach(drag.id, target.dataset.id, {
        placement: "screen",
        fromRect: rectSnapshot(visualElementById(drag.id)?.getBoundingClientRect()),
        recordHistory: false,
      });
    } else if (!openParentId) {
      const draggedNode = nodeById(drag.id);
      if (draggedNode && isMeaningOutsideParent(draggedNode)) {
        powanExplorer.detach(draggedNode.id, { recordHistory: false });
      }
    }
  clearDropTargets();
  logEvent("debug", "drag-node-end", { nodeId: drag.id, droppedOnId: target?.dataset.id || null });
  logEvent("trace", "drag-node-end-trace", {
    nodeId: drag.id,
    droppedOnId: target?.dataset.id || null,
    finalRect,
    clientX: Math.round(event.clientX),
    clientY: Math.round(event.clientY),
  });
  powanExplorer.releasePowanDragMotion();
  powanExplorer.endHistoryGroup(`drag:${drag.id}`);
  drag = null;
});

window.addEventListener("pointercancel", () => {
  if (conversationInputResize) {
    conversationInputResize = null;
    document.body.classList.remove("resizing-conversation-input");
  }
  if (multiDrag) {
    finishMultiDrag({ cancel: true, reason: "multi-drag-pointercancel" });
  }
  clearDropTargets();
  clearPanIntent();
  finishPan();
});

window.addEventListener("keydown", (event) => {
  if (event.key !== "Escape" || !multiDrag) {
    return;
  }
  event.preventDefault();
  finishMultiDrag({ cancel: true, reason: "multi-drag-escape" });
});

function dropDecisionAtPoint(sourceId, x, y) {
  const elements = document.elementsFromPoint(x, y);
  if (globalThis.powanDropFeedback?.decide) {
    return globalThis.powanDropFeedback.decide(elements, sourceId, isDropCandidate, nodeById(sourceId)?.parent || null);
  }
  for (const element of elements) {
    const target = element.closest(".nested-preview-meaning, .nested-meaning, .node");
    if (target && isDropCandidate(target, sourceId)) {
      return { status: "accepted", target, label: "ここに入れる" };
    }
  }
  return { status: "none", target: null, label: "" };
}

function findDropTarget(sourceId, x, y) {
  const decision = dropDecisionAtPoint(sourceId, x, y);
  return decision.status === "accepted" ? decision.target : null;
}

function isDropCandidate(element, sourceId) {
  if (element.dataset.id === sourceId || element.classList.contains("hidden-meaning")) {
    return false;
  }
  const node = nodeById(element.dataset.id);
  if (!node) {
    return false;
  }
  const source = nodeById(sourceId);
  if (source?.parent && node.id === source.parent) {
    return false;
  }
  if (isDescendant(sourceId, node.id)) {
    return false;
  }
  if (isDescendant(node.id, sourceId)) {
    return false;
  }
  if (element.classList.contains("nested-preview-meaning") || element.classList.contains("nested-meaning")) {
    return true;
  }
  if (openParentId) {
    return node.parent === openParentId;
  }
  return !node.parent || node.parent === childEditParentId;
}

function markDropTarget(sourceId, x, y) {
  clearDropTargets();
  if (multiDrag || globalThis.powanDropFeedback?.multiDragActive?.(drag, document)) {
    return;
  }
  const decision = dropDecisionAtPoint(sourceId, x, y);
  if (globalThis.powanDropFeedback?.show) {
    globalThis.powanDropFeedback.show(document, decision);
    return;
  }
  if (decision.status === "accepted" && decision.target) {
    decision.target.classList.add("drop-target");
  }
}

function clearDropTargets() {
  globalThis.powanDropFeedback?.clear?.(document);
  document.querySelectorAll(".drop-target, .drop-target-accept, .drop-target-reject")
    .forEach((element) => element.classList.remove("drop-target", "drop-target-accept", "drop-target-reject"));
}

function setParent(childId, parentId) {
  powanExplorer.attach(childId, parentId);
}

function isDescendant(nodeId, possibleParentId) {
  let current = nodeById(nodeId);
  while (current?.parent) {
    if (current.parent === possibleParentId) {
      return true;
    }
    current = nodeById(current.parent);
  }
  return false;
}

function updateSelected(mutator) {
  const node = nodeById(selectedId);
  if (!node) {
    return;
  }
  powanExplorer.touchPowan(node.id, "panel-update-touch");
  powanExplorer.recordHistory("panel-update", { groupKey: `panel-update:${node.id}` });
  mutator(node);
  setDirty();
  render();
}
