const projectCreateForm = document.querySelector("#projectCreateForm");
const projectNameInput = document.querySelector("#projectNameInput");
const projectList = document.querySelector("#projectList");
const projectStatus = document.querySelector("#projectStatus");
const projectSettingsButton = document.querySelector("#projectSettingsButton");
const projectShutdownButton = document.querySelector("#projectShutdownButton");
const APP_SETTINGS_STORAGE_KEY = "abc-canvas-settings";

if (projectShutdownButton) {
  projectShutdownButton.disabled = false;
}

function applyProjectDarkMode(enabled) {
  document.documentElement.classList.toggle("theme-dark", Boolean(enabled));
  let stored = {};
  try {
    stored = JSON.parse(localStorage.getItem(APP_SETTINGS_STORAGE_KEY) || "{}");
  } catch {
    stored = {};
  }
  stored.darkMode = Boolean(enabled);
  localStorage.setItem(APP_SETTINGS_STORAGE_KEY, JSON.stringify(stored));
}

async function refreshProjectTheme() {
  try {
    const response = await fetch("/api/settings");
    if (!response.ok) {
      return;
    }
    const data = await response.json();
    applyProjectDarkMode(Boolean(data.darkMode));
  } catch (error) {
    console.warn(error);
  }
}

async function writeProjectInfoLog(action, details = {}) {
  await fetch("/api/logs/client", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      entries: [
        {
          level: "info",
          action,
          source: "project-page",
          clientTime: new Date().toISOString(),
          ...details,
        },
      ],
    }),
  });
}

async function revealProjectRoot(name) {
  const response = await fetch("/api/projects/open", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "open failed" }));
    throw new Error(error.detail || "open failed");
  }
  return response.json();
}

async function fetchProjectFiles(name) {
  const response = await fetch(`/api/files?project=${encodeURIComponent(name)}`);
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "files failed" }));
    throw new Error(error.detail || "files failed");
  }
  const data = await response.json();
  return Array.isArray(data.files) ? data.files : [];
}

async function deleteProjectFile(project, file) {
  const ok = window.confirm(`${project} / ${file} を削除します。\nDB上のこのpowanの会話や作業記録も一緒に消します。`);
  if (!ok) {
    return;
  }
  setProjectStatus("deleting");
  const response = await fetch(
    `/api/doc/${encodeURIComponent(file)}?project=${encodeURIComponent(project)}`,
    { method: "DELETE" },
  );
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "delete failed" }));
    throw new Error(error.detail || "delete failed");
  }
  await response.json();
  await refreshProjects();
  setProjectStatus("deleted");
}

async function toggleAgentsMdLock(project) {
  const nextLocked = !Boolean(project.agentsMdLocked);
  setProjectStatus(nextLocked ? "locking AGENTS.md" : "unlocking AGENTS.md");
  const response = await fetch("/api/projects/agents-md-lock", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      project: project.name,
      locked: nextLocked,
      reason: "project-page",
    }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({ detail: "lock failed" }));
    throw new Error(error.detail || "lock failed");
  }
  const result = await response.json();
  await refreshProjects();
  setProjectStatus(result.locked ? "AGENTS.md locked" : "AGENTS.md unlocked");
}

async function openProject(name, file = "project.powan", { reveal = true } = {}) {
  setProjectStatus("opening");
  if (reveal) {
    try {
      await revealProjectRoot(name);
    } catch (error) {
      setProjectStatus("explorer open failed");
      console.error(error);
    }
  }
  window.location.href = `/canvas?project=${encodeURIComponent(name)}&file=${encodeURIComponent(file)}`;
}

function setProjectStatus(text) {
  projectStatus.textContent = text;
}

async function shutdownProjectApplication() {
  projectShutdownButton.disabled = true;
  setProjectStatus("stopping");
  await writeProjectInfoLog("shutdown-button-click");
  const response = await fetch("/api/shutdown", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ reason: "project-button" }),
  });
  if (!response.ok) {
    projectShutdownButton.disabled = false;
    setProjectStatus("stop failed");
    await writeProjectInfoLog("shutdown-request-failed", { status: response.status });
    return;
  }
  await writeProjectInfoLog("shutdown-request-sent", await response.json());
  setProjectStatus("stopping");
}

function renderProjectList(projects) {
  projectList.innerHTML = "";
  if (!projects.length) {
    const empty = document.createElement("div");
    empty.className = "project-empty";
    empty.textContent = "プロジェクトはまだありません";
    projectList.appendChild(empty);
    return;
  }
  for (const project of projects) {
    const item = document.createElement("article");
    item.className = "project-item";
    item.classList.toggle("agents-locked", Boolean(project.agentsMdLocked));
    item.innerHTML = `
      <div class="project-item-head">
        <button class="project-item-main" type="button">
          <span class="project-item-name"></span>
          <span class="project-item-path"></span>
        </button>
        <button class="project-agents-lock" type="button"></button>
      </div>
      <div class="project-file-list"></div>
    `;
    item.querySelector(".project-item-name").textContent = project.name;
    item.querySelector(".project-item-path").textContent = project.path;
    item.querySelector(".project-item-main").addEventListener("click", () => {
      openProject(project.name).catch((error) => {
        setProjectStatus("open failed");
        console.error(error);
      });
    });
    const lockButton = item.querySelector(".project-agents-lock");
    lockButton.textContent = project.agentsMdLocked ? "Unlock" : "Lock";
    lockButton.title = project.agentsMdLocked ? "Unlock AGENTS.md" : "Lock AGENTS.md";
    lockButton.setAttribute("aria-pressed", project.agentsMdLocked ? "true" : "false");
    lockButton.addEventListener("click", () => {
      toggleAgentsMdLock(project).catch((error) => {
        setProjectStatus("lock failed");
        console.error(error);
      });
    });
    const fileList = item.querySelector(".project-file-list");
    const files = Array.isArray(project.files) ? project.files : [];
    if (!files.length) {
      const empty = document.createElement("div");
      empty.className = "project-file-empty";
      empty.textContent = ".powanファイルなし";
      fileList.appendChild(empty);
    }
    for (const file of files) {
      const row = document.createElement("div");
      row.className = "project-file-row";
      const openButton = document.createElement("button");
      openButton.type = "button";
      openButton.className = "project-file-open";
      openButton.textContent = file;
      openButton.addEventListener("click", () => {
        openProject(project.name, file, { reveal: false }).catch((error) => {
          setProjectStatus("open failed");
          console.error(error);
        });
      });
      const deleteButton = document.createElement("button");
      deleteButton.type = "button";
      deleteButton.className = "project-file-delete";
      deleteButton.textContent = "削除";
      deleteButton.addEventListener("click", () => {
        deleteProjectFile(project.name, file).catch((error) => {
          setProjectStatus("delete failed");
          console.error(error);
        });
      });
      row.append(openButton, deleteButton);
      fileList.appendChild(row);
    }
    projectList.appendChild(item);
  }
}

async function refreshProjects() {
  setProjectStatus("loading");
  const response = await fetch("/api/projects");
  const data = await response.json();
  const projects = await Promise.all((data.projects || []).map(async (project) => {
    try {
      return { ...project, files: await fetchProjectFiles(project.name) };
    } catch (error) {
      console.error(error);
      return { ...project, files: [] };
    }
  }));
  renderProjectList(projects);
  setProjectStatus("ready");
}

async function createProject(name) {
  setProjectStatus("creating");
  const response = await fetch("/api/projects", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  if (!response.ok) {
    const error = await response.json().catch(() => ({}));
    const detail = typeof error.detail === "string" ? error.detail : JSON.stringify(error.detail || "");
    setProjectStatus(`作成できませんでした（HTTP ${response.status}）${detail ? `: ${detail}` : "。起動コンソールのエラーを確認してください。"}`);
    return;
  }
  const project = await response.json();
  await openProject(project.name);
}

projectCreateForm.addEventListener("submit", (event) => {
  event.preventDefault();
  const name = projectNameInput.value.trim();
  if (!name) {
    setProjectStatus("name required");
    projectNameInput.focus();
    return;
  }
  createProject(name).catch((error) => {
    setProjectStatus("サーバーに接続できません。start.batの起動ウィンドウを確認し、起動後にこの画面を再読み込みしてください。");
    console.error(error);
  });
});

if (projectShutdownButton) {
  projectShutdownButton.addEventListener("click", () => shutdownProjectApplication().catch((error) => {
    projectShutdownButton.disabled = false;
    setProjectStatus("stop failed");
    console.error(error);
  }));
}

if (projectSettingsButton) {
  projectSettingsButton.addEventListener("click", () => {
    window.location.href = "/settings";
  });
}

refreshProjectTheme();

refreshProjects().catch((error) => {
  setProjectStatus("load failed");
  console.error(error);
});
