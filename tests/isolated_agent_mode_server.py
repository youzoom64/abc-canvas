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


def configure_isolated_runtime(root: Path) -> None:
    root = root.resolve()
    file_ops = ManagedFileOps(
        allowed_roots=[root],
        log_path=root / "managed_file_ops.jsonl",
    )
    store = PowanStore(
        root / "powan_work",
        abc_app.DEFAULT_FILE,
        abc_app.blank_document,
        lambda *_args, **_kwargs: None,
    )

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
    # Isolated verification must never replace the live 7891 APW registration.
    abc_app.register_agent_process_watch = lambda: None
    abc_app.ensure_project_scaffold = lambda path, mode, *_args, **_kwargs: isolated_scaffold(path, mode)
    powan_store_module.ensure_project_scaffold = isolated_scaffold


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--port", type=int, default=17992)
    args = parser.parse_args()
    configure_isolated_runtime(args.root)
    uvicorn.run(abc_app.app, host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    main()
