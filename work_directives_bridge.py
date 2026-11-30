from __future__ import annotations

import importlib
import os
import sys
from pathlib import Path
from typing import Any


DEFAULT_TOOL_ROOT = Path(os.environ.get("ABC_WORK_DIRECTIVES_TOOL_ROOT") or (Path(__file__).resolve().parent / "integrations" / "research_directives"))
DEFAULT_DB_PATH = Path(os.environ.get("ABC_WORK_DIRECTIVES_DB") or (Path(__file__).resolve().parent / "data" / "work_directives.sqlite3"))


def short_text(value: Any, limit: int = 240) -> str:
    return " ".join(str(value or "").split())[:limit]


class WorkDirectiveBridge:
    """Bridge ABC Canvas task creation to the work-directives registry.

    The work-directives database is the source of truth for intent, purpose,
    completion condition, and next action.  ABC task_ledger.db remains the
    source of truth for execution status, PID, and reports.
    """

    def __init__(self, db_path: Path | str = DEFAULT_DB_PATH, tool_root: Path | str = DEFAULT_TOOL_ROOT) -> None:
        self.db_path = Path(db_path)
        self.tool_root = Path(tool_root)

    def _service(self):
        if str(self.tool_root) not in sys.path:
            sys.path.insert(0, str(self.tool_root))
        module = importlib.import_module("research_directives.service")
        return module.DirectiveService(self.db_path)

    def register_task(
        self,
        task: dict[str, Any],
        *,
        instruction: str,
        agent_id: str,
        agent_name: str,
        issuer_label: str,
        issuer_thread_id: str,
        parent_task_id: str = "",
        work_type: str = "",
        completion_condition: str = "",
        target_paths: list[str] | None = None,
        mode: str = "shadow",
    ) -> dict[str, Any]:
        clean_mode = str(mode or "shadow").strip().lower() or "shadow"
        payload = {
            "taskId": task.get("taskId") or task.get("task_id"),
            "parentTaskId": parent_task_id or task.get("parentTaskId") or task.get("parent_task_id") or "",
            "project": task.get("project") or "",
            "agent_id": agent_id,
            "agent_name": agent_name,
            "instruction": instruction,
            "work_type": work_type or "other",
            "completion_condition": completion_condition,
            "target_summary": ", ".join(target_paths or [])[:1600],
            "origin_kind": "codex_thread" if issuer_thread_id else "abc_task",
            "origin_ref": issuer_thread_id or str(task.get("taskId") or ""),
            "origin_label": issuer_label,
            "issuer_label": issuer_label,
            "category": "ABC Canvas",
        }
        try:
            result = self._service().register_task(payload, actor="abc-canvas")
            directive = result.get("directive") if isinstance(result, dict) else {}
            return {
                "ok": True,
                "mode": clean_mode,
                "created": bool(result.get("created")) if isinstance(result, dict) else False,
                "followup": bool(result.get("followup")) if isinstance(result, dict) else False,
                "directiveId": str((directive or {}).get("directive_id") or ""),
                "abcTaskId": str(task.get("taskId") or ""),
                "database": str(self.db_path),
            }
        except Exception as exc:
            return {
                "ok": False,
                "mode": clean_mode,
                "error": f"{type(exc).__name__}: {exc}",
                "abcTaskId": str(task.get("taskId") or ""),
                "database": str(self.db_path),
            }
