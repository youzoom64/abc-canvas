from __future__ import annotations

import threading
from datetime import datetime
from typing import Any


BLOCKING_TASK_STATUSES = {"queued", "running", "stalled"}
ARCHIVE_SCHEMA = "abc_canvas_world_archive/v1"
_ARCHIVE_LOCK = threading.RLock()


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def _nodes(document: dict[str, Any]) -> list[dict[str, Any]]:
    return [node for node in document.get("nodes") or [] if isinstance(node, dict)]


def _by_id(document: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        str(node.get("id") or ""): node
        for node in _nodes(document)
        if str(node.get("id") or "")
    }


def world_root_id(document: dict[str, Any], node_id: str) -> str:
    by_id = _by_id(document)
    current = by_id.get(str(node_id or "").strip())
    if current is None:
        raise KeyError(f"Powan not found: {node_id}")
    visited: set[str] = set()
    while True:
        current_id = str(current.get("id") or "")
        if not current_id or current_id in visited:
            raise ValueError("Invalid cyclic powan ancestry")
        visited.add(current_id)
        parent_id = str(current.get("parent") or "").strip()
        parent = by_id.get(parent_id)
        if not parent_id or parent is None:
            return current_id
        current = parent


def world_node_ids(document: dict[str, Any], root_id: str) -> list[str]:
    by_id = _by_id(document)
    clean_root_id = str(root_id or "").strip()
    if clean_root_id not in by_id:
        raise KeyError(f"Powan not found: {root_id}")
    children_by_parent: dict[str, list[str]] = {}
    for node in by_id.values():
        parent_id = str(node.get("parent") or "").strip()
        node_id = str(node.get("id") or "")
        if parent_id and node_id:
            children_by_parent.setdefault(parent_id, []).append(node_id)
    ordered: list[str] = []
    stack = [clean_root_id]
    seen: set[str] = set()
    while stack:
        node_id = stack.pop()
        if node_id in seen:
            continue
        seen.add(node_id)
        ordered.append(node_id)
        stack.extend(reversed(children_by_parent.get(node_id, [])))
    return ordered


def _tasks_for_world(task_ledger: Any, project: str, file: str, node_ids: set[str]) -> list[dict[str, Any]]:
    return [
        task
        for task in task_ledger.list_tasks(project=project, limit=2000)
        if str(task.get("file") or "") == str(file)
        and str(task.get("agentId") or "") in node_ids
    ]


def _blocking_state(
    store: Any,
    task_ledger: Any,
    project: str,
    file: str,
    node_ids: set[str],
) -> dict[str, Any]:
    tasks = _tasks_for_world(task_ledger, project, file, node_ids)
    blocking_tasks = [
        task
        for task in tasks
        if str(task.get("status") or "") in BLOCKING_TASK_STATUSES
        or not bool(task.get("userAchieved"))
    ]
    runs = [
        run
        for run in store.list_running_agent_runs(project, file)
        if str(run.get("powanId") or "") in node_ids
        and str(run.get("status") or "") in {"queued", "running", "stalled"}
    ]
    return {
        "tasks": tasks,
        "blockingTasks": blocking_tasks,
        "blockingRuns": runs,
        "blocked": bool(blocking_tasks or runs),
    }


def _report_summary(task_ledger: Any, task_id: str, limit: int = 320) -> str:
    report = task_ledger.get_report(task_id) if task_id else None
    text = str((report or {}).get("reportText") or (report or {}).get("errorText") or "").strip()
    if not text:
        return ""
    compact = " ".join(text.split())
    return compact if len(compact) <= limit else f"{compact[: limit - 1]}…"


def _archive_info(
    *,
    task_ledger: Any,
    root: dict[str, Any],
    actor_label: str,
    reason: str,
    trigger_task: dict[str, Any] | None,
    automatic: bool,
) -> dict[str, Any]:
    task_id = str((trigger_task or {}).get("taskId") or "")
    return {
        "schema": ARCHIVE_SCHEMA,
        "state": "archived",
        "worldId": str(root.get("id") or ""),
        "archivedAt": _now(),
        "archivedBy": str(actor_label or "Canvasユーザー").strip() or "Canvasユーザー",
        "reason": str(reason or "").strip(),
        "automatic": bool(automatic),
        "triggerTaskId": task_id,
        "achievedAt": str((trigger_task or {}).get("userAchievedAt") or ""),
        "agentName": str((trigger_task or {}).get("agentName") or root.get("title") or ""),
        "reportSummary": _report_summary(task_ledger, task_id),
    }


def _pending_info(
    *,
    root_id: str,
    actor_label: str,
    reason: str,
    trigger_task: dict[str, Any],
    blocking: dict[str, Any],
) -> dict[str, Any]:
    return {
        "schema": ARCHIVE_SCHEMA,
        "state": "pending",
        "worldId": root_id,
        "requestedAt": _now(),
        "requestedBy": str(actor_label or "Canvasユーザー").strip() or "Canvasユーザー",
        "reason": str(reason or "").strip(),
        "triggerTaskId": str(trigger_task.get("taskId") or ""),
        "achievedAt": str(trigger_task.get("userAchievedAt") or ""),
        "statusText": "タスクはアーカイブ済み・同じ世界に未達作業あり",
        "blockingTaskIds": [str(task.get("taskId") or "") for task in blocking["blockingTasks"]],
        "blockingRunIds": [int(run.get("id") or 0) for run in blocking["blockingRuns"]],
    }


def archive_world(
    store: Any,
    task_ledger: Any,
    project: str,
    file: str,
    node_id: str,
    *,
    actor_label: str,
    reason: str = "",
    trigger_task: dict[str, Any] | None = None,
    automatic: bool = False,
) -> dict[str, Any]:
    with _ARCHIVE_LOCK:
        document = store.load_document(project, file)
        root_id = world_root_id(document, node_id)
        by_id = _by_id(document)
        root = by_id[root_id]
        if bool(root.get("archived")) and isinstance(root.get("archiveInfo"), dict):
            return {"status": "archived", "changed": False, "worldId": root_id, "archive": dict(root["archiveInfo"])}
        node_ids = world_node_ids(document, root_id)
        blocking = _blocking_state(store, task_ledger, project, file, set(node_ids))
        if blocking["blocked"]:
            if automatic and trigger_task is not None:
                pending = _pending_info(
                    root_id=root_id,
                    actor_label=actor_label,
                    reason=reason,
                    trigger_task=trigger_task,
                    blocking=blocking,
                )
                root["archivePending"] = pending
                store.save_document(project, file, document, write_export=True)
                return {
                    "status": "pending",
                    "changed": True,
                    "worldId": root_id,
                    "pending": pending,
                    "blockingTaskIds": pending["blockingTaskIds"],
                    "blockingRunIds": pending["blockingRunIds"],
                }
            return {
                "status": "blocked",
                "changed": False,
                "worldId": root_id,
                "blockingTaskIds": [str(task.get("taskId") or "") for task in blocking["blockingTasks"]],
                "blockingRunIds": [int(run.get("id") or 0) for run in blocking["blockingRuns"]],
            }
        info = _archive_info(
            task_ledger=task_ledger,
            root=root,
            actor_label=actor_label,
            reason=reason,
            trigger_task=trigger_task,
            automatic=automatic,
        )
        for child_id in node_ids:
            node = by_id[child_id]
            node["archived"] = True
            node["archiveWorldId"] = root_id
        root["archiveInfo"] = info
        root.pop("archivePending", None)
        store.save_document(project, file, document, write_export=True)
        return {
            "status": "archived",
            "changed": True,
            "worldId": root_id,
            "nodeCount": len(node_ids),
            "archive": info,
        }


def restore_world(
    store: Any,
    project: str,
    file: str,
    node_id: str,
    *,
    actor_label: str,
) -> dict[str, Any]:
    del actor_label  # Reserved for future audit expansion; document history preserves the write.
    with _ARCHIVE_LOCK:
        document = store.load_document(project, file)
        root_id = world_root_id(document, node_id)
        by_id = _by_id(document)
        node_ids = [
            str(node.get("id") or "")
            for node in _nodes(document)
            if str(node.get("archiveWorldId") or "") == root_id
        ]
        if root_id not in node_ids:
            node_ids = world_node_ids(document, root_id)
        changed = False
        for child_id in node_ids:
            node = by_id.get(child_id)
            if node is None:
                continue
            changed = bool(node.pop("archived", None)) or changed
            node.pop("archiveWorldId", None)
        root = by_id[root_id]
        changed = bool(root.pop("archiveInfo", None)) or bool(root.pop("archivePending", None)) or changed
        if changed:
            store.save_document(project, file, document, write_export=True)
        return {"status": "restored", "changed": changed, "worldId": root_id, "nodeCount": len(node_ids)}


def cancel_pending_for_task(store: Any, task_ledger: Any, task: dict[str, Any]) -> dict[str, Any] | None:
    project = str(task.get("project") or "")
    file = str(task.get("file") or "")
    if not project or not file:
        return None
    with _ARCHIVE_LOCK:
        document = store.load_document(project, file)
        try:
            root_id = world_root_id(document, str(task.get("agentId") or ""))
        except KeyError:
            return None
        node_ids = set(world_node_ids(document, root_id))
        achieved = [
            item
            for item in _tasks_for_world(task_ledger, project, file, node_ids)
            if item.get("userAchieved") and item.get("archivedAt")
        ]
        root = _by_id(document)[root_id]
        if achieved or not root.get("archivePending"):
            return None
        root.pop("archivePending", None)
        store.save_document(project, file, document, write_export=True)
        return {"status": "pending_cancelled", "changed": True, "worldId": root_id}


def auto_archive_for_achievement(store: Any, task_ledger: Any, task: dict[str, Any]) -> dict[str, Any] | None:
    if not task.get("userAchieved"):
        return cancel_pending_for_task(store, task_ledger, task)
    if not task.get("archivedAt"):
        return {
            "status": "scheduled" if task.get("archiveDueAt") else "disabled",
            "changed": False,
            "taskId": str(task.get("taskId") or ""),
            "archiveDueAt": task.get("archiveDueAt"),
        }
    return archive_world(
        store,
        task_ledger,
        str(task.get("project") or ""),
        str(task.get("file") or ""),
        str(task.get("agentId") or ""),
        actor_label=str(task.get("userAchievedBy") or "Canvasユーザー"),
        reason="ユーザー達成チェック",
        trigger_task=task,
        automatic=True,
    )


def reevaluate_pending_archives(store: Any, task_ledger: Any, project: str, file: str) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    with _ARCHIVE_LOCK:
        document = store.load_document(project, file)
        pending_roots = [
            str(node.get("id") or "")
            for node in _nodes(document)
            if not node.get("archived") and isinstance(node.get("archivePending"), dict)
        ]
    for root_id in pending_roots:
        document = store.load_document(project, file)
        node_ids = set(world_node_ids(document, root_id))
        achieved_tasks = [
            task
            for task in _tasks_for_world(task_ledger, project, file, node_ids)
            if task.get("userAchieved") and task.get("archivedAt")
        ]
        if not achieved_tasks:
            root = _by_id(document).get(root_id)
            if root and root.pop("archivePending", None):
                store.save_document(project, file, document, write_export=True)
                results.append({"status": "pending_cancelled", "worldId": root_id})
            continue
        trigger = max(achieved_tasks, key=lambda item: str(item.get("userAchievedAt") or ""))
        result = archive_world(
            store,
            task_ledger,
            project,
            file,
            root_id,
            actor_label=str(trigger.get("userAchievedBy") or "Canvasユーザー"),
            reason="実行終了後の自動アーカイブ",
            trigger_task=trigger,
            automatic=True,
        )
        results.append(result)
    return results


def _archive_item(store: Any, task_ledger: Any, project: str, file: str, document: dict[str, Any], root: dict[str, Any]) -> dict[str, Any]:
    root_id = str(root.get("id") or "")
    node_ids = world_node_ids(document, root_id)
    info = dict(root.get("archiveInfo") or root.get("archivePending") or {})
    trigger_task_id = str(info.get("triggerTaskId") or "")
    if trigger_task_id and not info.get("reportSummary"):
        info["reportSummary"] = _report_summary(task_ledger, trigger_task_id)
    return {
        "worldId": root_id,
        "title": str(root.get("title") or root.get("body") or "名前のないポワン").splitlines()[0][:120],
        "role": str(root.get("role") or ""),
        "state": "archived" if root.get("archived") else "pending",
        "nodeCount": len(node_ids),
        "childCount": max(0, len(node_ids) - 1),
        "archivedAt": str(info.get("archivedAt") or ""),
        "achievedAt": str(info.get("achievedAt") or ""),
        "archivedBy": str(info.get("archivedBy") or info.get("requestedBy") or ""),
        "agentName": str(info.get("agentName") or root.get("title") or ""),
        "reportSummary": str(info.get("reportSummary") or ""),
        "triggerTaskId": trigger_task_id,
        "statusText": str(info.get("statusText") or ("アーカイブ済み" if root.get("archived") else "達成済み・実行中あり")),
        "canvasUrl": f"/canvas?project={project}&file={file}&node={root_id}",
    }


def list_archives(store: Any, task_ledger: Any, project: str, file: str) -> dict[str, Any]:
    reevaluate_pending_archives(store, task_ledger, project, file)
    document = store.load_document(project, file)
    archived: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for node in _nodes(document):
        if str(node.get("parent") or ""):
            continue
        if isinstance(node.get("archiveInfo"), dict) and node.get("archived"):
            archived.append(_archive_item(store, task_ledger, project, file, document, node))
        elif isinstance(node.get("archivePending"), dict):
            pending.append(_archive_item(store, task_ledger, project, file, document, node))
    archived.sort(key=lambda item: (item.get("archivedAt") or "", item.get("title") or ""), reverse=True)
    pending.sort(key=lambda item: (item.get("achievedAt") or "", item.get("title") or ""), reverse=True)
    return {
        "project": project,
        "file": file,
        "count": len(archived),
        "pendingCount": len(pending),
        "archives": archived,
        "pending": pending,
    }


def show_archived(store: Any, task_ledger: Any, project: str, file: str, node_id: str) -> dict[str, Any]:
    document = store.load_document(project, file)
    root_id = world_root_id(document, node_id)
    root = _by_id(document)[root_id]
    if not root.get("archived") and not root.get("archivePending"):
        raise ValueError("World is not archived")
    return {
        "project": project,
        "file": file,
        "archive": _archive_item(store, task_ledger, project, file, document, root),
        "nodeIds": world_node_ids(document, root_id),
    }


def performance_snapshot(document: dict[str, Any]) -> dict[str, int]:
    all_nodes = _nodes(document)
    active_nodes = [node for node in all_nodes if not node.get("archived")]
    archived_nodes = [node for node in all_nodes if node.get("archived")]
    return {
        "totalNodes": len(all_nodes),
        "activeNodes": len(active_nodes),
        "archivedNodes": len(archived_nodes),
        "domNodeTargets": len(active_nodes),
        "faceClockTargets": len(active_nodes),
        "arrangementTargets": len(active_nodes),
    }
