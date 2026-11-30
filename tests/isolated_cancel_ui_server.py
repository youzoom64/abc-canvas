from __future__ import annotations

import argparse
import atexit
import json
import subprocess
import sys
from pathlib import Path

import uvicorn

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import app as abc_app
import powan_store as powan_store_module
import project_scaffold
from canvas_tabs import CanvasTabRegistry
from managed_file_ops import ManagedFileOps
from powan_store import PowanStore
from task_ledger import TaskLedger


PROJECT = "cancel-ui-test"
DOCUMENT = "project.powan"


def configure_runtime(root: Path) -> PowanStore:
    root = root.resolve()
    file_ops = ManagedFileOps(allowed_roots=[root], log_path=root / "managed_file_ops.jsonl")
    store = PowanStore(root / "powan_work", abc_app.DEFAULT_FILE, abc_app.blank_document, lambda *_args, **_kwargs: None)

    def isolated_scaffold(path: Path, mode: str) -> list[Path]:
        return project_scaffold.ensure_project_scaffold(path, mode, file_ops)

    store.on_conversation_message = abc_app.publish_conversation_message
    abc_app.STORE = store
    abc_app.FILE_OPS = file_ops
    abc_app.TASK_LEDGER = TaskLedger(root / "data" / "task_ledger.db")
    abc_app.CANVAS_TABS = CanvasTabRegistry()
    abc_app.POWAN_WORK_ROOT = root / "powan_work"
    abc_app.CODEX_WORKSPACE_ROOT = root / "powan_workspaces"
    abc_app.AGENT_CODEX_WORKSPACE_ROOT = root / "agent_workspaces"
    abc_app.SETTING_ROOT = root / "setting"
    abc_app.SETTINGS_PATH = root / "setting" / "settings.json"
    abc_app.DEFAULT_SOUND_ROOT = root / "setting" / "sound"
    abc_app.ensure_project_scaffold = lambda path, mode, *_args, **_kwargs: isolated_scaffold(path, mode)
    powan_store_module.ensure_project_scaffold = isolated_scaffold
    return store


def seed_running_fixture(root: Path, store: PowanStore) -> dict[str, object]:
    document = abc_app.blank_document()
    node = document["nodes"][0]
    node["title"] = "キャンセル実機試験担当"
    node_id = str(node["id"])
    store.save_document(PROJECT, DOCUMENT, document, write_export=False)
    conversation = store.active_conversation(PROJECT, DOCUMENT, node_id)
    creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        cwd=str(root),
        creationflags=creation_flags,
    )
    run = store.start_agent_run(
        PROJECT,
        int(conversation["id"]),
        node_id,
        {
            "project": PROJECT,
            "file": DOCUMENT,
            "nodeId": node_id,
            "conversationId": int(conversation["id"]),
            "source": "isolated-cancel-ui-test",
            "userText": "安全な隔離プロセスを実行中",
        },
    )
    store.set_agent_run_pid(PROJECT, int(run["id"]), process.pid)
    snapshot = abc_app.CODEX_BRIDGE.process_snapshot(process.pid)
    marker = str(snapshot.get("creationMarker") or "")
    store.update_agent_run_runtime(PROJECT, int(run["id"]), {"processCreationMarker": marker})
    fixture = {
        "project": PROJECT,
        "file": DOCUMENT,
        "nodeId": node_id,
        "conversationId": int(conversation["id"]),
        "runId": int(run["id"]),
        "pid": process.pid,
        "processCreationMarker": marker,
    }
    (root / "fixture.json").write_text(json.dumps(fixture, ensure_ascii=False, indent=2), encoding="utf-8")

    def cleanup() -> None:
        if process.poll() is None:
            abc_app.CODEX_BRIDGE.terminate_process_tree(process)

    atexit.register(cleanup)
    return fixture


def seed_parent_child_fixture(root: Path, store: PowanStore) -> dict[str, object]:
    document = abc_app.blank_document()
    document["mode"] = "agent"
    parent = document["nodes"][0]
    parent["title"] = "スキン、音声、基本リストのチェックボックスを作る"
    parent_id = str(parent["id"])
    child = json.loads(json.dumps(parent, ensure_ascii=False))
    child_id = "node-isolated-child"
    child["id"] = child_id
    child["title"] = "10枠演出プリセット担当"
    child["body"] = "10枠演出プリセット担当"
    child["parent"] = parent_id
    child["children"] = []
    child["x"] = float(parent.get("x") or 0) + 340
    child["y"] = float(parent.get("y") or 0) + 80
    parent["children"] = [child_id]
    document["nodes"].append(child)
    store.save_document(PROJECT, DOCUMENT, document, write_export=False)

    parent_conversation = store.active_conversation(PROJECT, DOCUMENT, parent_id)
    parent_task = abc_app.TASK_LEDGER.create_task(
        project=PROJECT,
        document_name=DOCUMENT,
        agent_id=parent_id,
        agent_name=parent["title"],
        instruction=parent["title"],
        conversation_id=int(parent_conversation["id"]),
    )
    parent_run = store.start_agent_run(
        PROJECT,
        int(parent_conversation["id"]),
        parent_id,
        {
            "project": PROJECT,
            "file": DOCUMENT,
            "source": "isolated-parent-child-test",
            "delegatedTaskId": parent_task["taskId"],
        },
    )
    abc_app.TASK_LEDGER.mark_running(
        parent_task["taskId"],
        conversation_id=int(parent_conversation["id"]),
        agent_run_id=int(parent_run["id"]),
    )
    parent_run = store.finish_agent_run(
        PROJECT,
        int(parent_run["id"]),
        "completed",
        {
            "project": PROJECT,
            "file": DOCUMENT,
            "source": "isolated-parent-child-test",
            "delegatedTaskId": parent_task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        },
        output_text="child accepted",
    )
    abc_app.TASK_LEDGER.update_from_run(PROJECT, store.get_agent_run(PROJECT, int(parent_run["id"])))

    child_conversation = store.active_conversation(PROJECT, DOCUMENT, child_id)
    creation_flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0)
    process = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(600)"],
        cwd=str(root),
        creationflags=creation_flags,
    )
    child_run = store.start_agent_run(
        PROJECT,
        int(child_conversation["id"]),
        child_id,
        {
            "project": PROJECT,
            "file": DOCUMENT,
            "source": "isolated-parent-child-test",
            "delegatedTaskId": "",
            "userText": "子だけがactual runで作業中",
        },
    )
    store.set_agent_run_pid(PROJECT, int(child_run["id"]), process.pid)
    marker = str(abc_app.CODEX_BRIDGE.process_snapshot(process.pid).get("creationMarker") or "")
    store.update_agent_run_runtime(PROJECT, int(child_run["id"]), {"processCreationMarker": marker})
    fixture = {
        "project": PROJECT,
        "file": DOCUMENT,
        "parentNodeId": parent_id,
        "parentConversationId": int(parent_conversation["id"]),
        "parentRunId": int(parent_run["id"]),
        "parentTaskId": parent_task["taskId"],
        "childNodeId": child_id,
        "childConversationId": int(child_conversation["id"]),
        "childRunId": int(child_run["id"]),
        "childPid": process.pid,
        "processCreationMarker": marker,
    }
    (root / "fixture.json").write_text(json.dumps(fixture, ensure_ascii=False, indent=2), encoding="utf-8")

    def cleanup() -> None:
        if process.poll() is None:
            abc_app.CODEX_BRIDGE.terminate_process_tree(process)

    atexit.register(cleanup)
    return fixture


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=17993)
    parser.add_argument("--scenario", choices=("direct", "parent-child"), default="direct")
    args = parser.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    store = configure_runtime(args.root)
    fixture = (
        seed_parent_child_fixture(args.root, store)
        if args.scenario == "parent-child"
        else seed_running_fixture(args.root, store)
    )
    print(json.dumps(fixture, ensure_ascii=False), flush=True)
    uvicorn.run(abc_app.app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
