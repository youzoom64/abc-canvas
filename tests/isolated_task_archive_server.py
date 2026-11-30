from __future__ import annotations

import argparse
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


PROJECT = "task-archive-ui-test"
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
    abc_app.AGENT_FEATURES_ENABLED = False
    abc_app.register_agent_process_watch = lambda: None
    abc_app.ensure_project_scaffold = lambda path, mode, *_args, **_kwargs: isolated_scaffold(path, mode)
    powan_store_module.ensure_project_scaffold = isolated_scaffold
    return store


def seed(store: PowanStore) -> None:
    document = abc_app.blank_document()
    node = document["nodes"][0]
    node["title"] = "台帳アーカイブ実画面検証"
    node_id = str(node["id"])
    store.save_document(PROJECT, DOCUMENT, document, write_export=False)
    ledger = abc_app.TASK_LEDGER

    complete = ledger.create_task(
        project=PROJECT,
        document_name=DOCUMENT,
        agent_id=node_id,
        agent_name="完了報告担当",
        instruction="行内チェックボックスを確認する",
        status="completed_unreviewed",
    )
    ledger.sync_report(
        complete["taskId"],
        report_text="実装と検証が完了しました。",
        error_text="",
        report_status="completed_unreviewed",
        completed_at=complete["updatedAt"],
    )
    pending = ledger.create_task(
        project=PROJECT,
        document_name=DOCUMENT,
        agent_id=node_id,
        agent_name="24時間待ち担当",
        instruction="達成後も通常一覧へ薄く残す",
        status="accepted",
    )
    ledger.sync_report(
        pending["taskId"],
        report_text="達成済みです。",
        error_text="",
        report_status="accepted",
        completed_at=pending["updatedAt"],
    )
    ledger.set_user_achievement(pending["taskId"], achieved=True, actor_label="Canvasユーザー")
    ledger.create_task(
        project=PROJECT,
        document_name=DOCUMENT,
        agent_id=node_id,
        agent_name="作業中担当",
        instruction="作業中は達成チェックを無効にする",
        status="running",
    )

    connection = ledger.connect()
    try:
        now = ledger.now()
        connection.executemany(
            """
            INSERT INTO delegated_tasks(
              task_id, project, document_name, agent_id, agent_name,
              instruction_text, status, user_achieved, user_achieved_at,
              archive_due_at, archived_at, archived_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'accepted', 1, ?, ?, ?, '自動アーカイブ', ?, ?)
            """,
            [
                (
                    f"task-ui-archive-{index:03d}",
                    PROJECT if index % 3 else "別プロジェクト",
                    DOCUMENT,
                    node_id,
                    f"履歴担当{index % 5}",
                    f"アーカイブ済み作業 {index:03d}",
                    now,
                    now,
                    f"2026-07-{13 - (index % 10):02d}T{index % 24:02d}:00:00.000+09:00",
                    now,
                    now,
                )
                for index in range(205)
            ],
        )
        connection.commit()
    finally:
        connection.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=17994)
    args = parser.parse_args()
    args.root.mkdir(parents=True, exist_ok=True)
    store = configure_runtime(args.root)
    seed(store)
    print(f"http://127.0.0.1:{args.port}/canvas?project={PROJECT}&file={DOCUMENT}", flush=True)
    uvicorn.run(abc_app.app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
