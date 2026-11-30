from __future__ import annotations

import json
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Iterator

from fastapi import HTTPException

from document_mode import AGENT_MODE, normalize_document_mode, normalize_document_payload
from powan_git import PowanGitHistory
from project_scaffold import ensure_project_scaffold


BlankDocumentFn = Callable[[], dict[str, Any]]
LogFn = Callable[[str, str, dict[str, Any] | None], None]
ConversationMessageFn = Callable[[dict[str, Any]], None]
WORKSPACE_SIZE = 10000
WORKSPACE_ORIGIN_X = 5000
WORKSPACE_ORIGIN_Y = 5000
DEFAULT_NODE_WIDTH = 280
DEFAULT_NODE_HEIGHT = 160
_CODEX_FIELD_UNSET = object()
_CODEX_RUN_STATES = {
    "starting",
    "running",
    "retrying",
    "recovery",
    "finalizing",
    "stalled",
    "completed",
    "failed",
    "cancelled",
}
_CODEX_TERMINAL_STATES = {"completed", "failed", "cancelled"}
_CODEX_TERMINAL_EVENTS = {
    "turn.completed": "completed",
    "turn.failed": "failed",
    "turn.cancelled": "cancelled",
    "turn.timeout": "failed",
}
_CODEX_TERMINAL_DISPLAY_CONTRACT = {
    "turn.completed": ("assistant", "assistant_reply"),
    "turn.failed": ("system", "codex_failed"),
    "turn.cancelled": ("system", "codex_cancelled"),
    "turn.timeout": ("system", "codex_timeout"),
}
_CODEX_DISPLAY_POLICIES = {"publish", "suppress"}
_CODEX_TERMINAL_DISPLAY_KINDS = {
    "assistant_reply",
    "codex_failed",
    "codex_cancelled",
    "codex_timeout",
    "run_terminal_final",
}
_CODEX_LEGACY_TERMINAL_DISPLAY_KIND = "run_terminal_committed"
_CODEX_STATE_TRANSITIONS = {
    "starting": _CODEX_RUN_STATES,
    "running": _CODEX_RUN_STATES - {"starting"},
    "retrying": _CODEX_RUN_STATES - {"starting"},
    "recovery": _CODEX_RUN_STATES - {"starting"},
    # A terminal candidate is provisional until run.terminal commits it.  An
    # invalid resume may supersede that candidate and move into recovery.
    "finalizing": {"finalizing", "recovery", "retrying", "completed", "failed", "cancelled"},
    "completed": {"completed"},
    "failed": {"failed"},
    "cancelled": {"cancelled"},
    # Compatibility while old rows and callers still use the pre-coordinator state.
    "stalled": _CODEX_RUN_STATES - {"starting"},
}


class PowanStore:
    def __init__(
        self,
        work_root: Path,
        default_file: str,
        blank_document: BlankDocumentFn,
        log_event: LogFn,
    ) -> None:
        self.work_root = work_root
        self.default_file = default_file
        self.blank_document = blank_document
        self.log_event = log_event
        self.on_conversation_message: ConversationMessageFn | None = None

    def _notify_conversation_message(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        message: dict[str, Any],
    ) -> None:
        if self.on_conversation_message is None:
            return
        try:
            self.on_conversation_message(
                {
                    "project": self.safe_project_name(project),
                    "file": self.safe_powan_name(document_name),
                    "nodeId": powan_id,
                    "conversationId": int(message["conversationId"]),
                    "source": str(message.get("source") or ""),
                    "kind": str(message.get("kind") or ""),
                    "runId": message.get("runId"),
                    "message": message,
                }
            )
        except Exception as exc:
            self.log_event(
                "warn",
                "powan-db-conversation-message-notify-failed",
                {
                    "project": self.safe_project_name(project),
                    "file": self.safe_powan_name(document_name),
                    "nodeId": powan_id,
                    "messageId": message.get("id"),
                    "error": repr(exc),
                },
            )

    def safe_project_name(self, name: str) -> str:
        candidate = name.strip()
        if not candidate:
            raise HTTPException(status_code=400, detail="Project name is required")
        if Path(candidate).name != candidate or any(part in candidate for part in ("/", "\\")):
            raise HTTPException(status_code=400, detail="Invalid project name")
        if candidate in {".", ".."} or any(char in '<>:"|?*' or ord(char) < 32 for char in candidate):
            raise HTTPException(status_code=400, detail="Invalid project name")
        return candidate

    def safe_powan_name(self, name: str | None = None) -> str:
        safe_name = Path(name or self.default_file).name
        if not safe_name.endswith(".powan"):
            safe_name += ".powan"
        if safe_name in {".powan", "..powan"}:
            raise HTTPException(status_code=400, detail="Invalid powan file name")
        return safe_name

    def project_root(self, project: str) -> Path:
        root = (self.work_root / self.safe_project_name(project)).resolve()
        work_root = self.work_root.resolve()
        if work_root not in root.parents and root != work_root:
            raise HTTPException(status_code=400, detail="Invalid project path")
        return root

    def powan_path(self, project: str, name: str | None = None) -> Path:
        root = self.project_root(project)
        path = (root / self.safe_powan_name(name)).resolve()
        if root not in path.parents and path != root:
            raise HTTPException(status_code=400, detail="Invalid file path")
        return path

    def db_path(self, project: str) -> Path:
        return self.project_root(project) / "powan.db"

    def connect(self, project: str) -> sqlite3.Connection:
        root = self.project_root(project)
        root.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(root / "powan.db", timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        self.ensure_schema(connection, project=project)
        return connection

    @contextmanager
    def session(self, project: str) -> Iterator[sqlite3.Connection]:
        connection = self.connect(project)
        try:
            yield connection
        except Exception:
            connection.rollback()
            raise
        else:
            connection.commit()
        finally:
            connection.close()

    def _write_document_export(self, project: str, document_name: str, document: dict[str, Any]) -> None:
        self.powan_path(project, document_name).write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _materialized_nodes_root_under(self, root: Path, document_name: str) -> Path:
        root = root / "nodes"
        if self.safe_powan_name(document_name) != self.safe_powan_name(self.default_file):
            root = root / self._package_name(Path(document_name).stem)
        return root

    def _materialized_nodes_root(self, project: str, document_name: str) -> Path:
        return self._materialized_nodes_root_under(self.project_root(project), document_name)

    def _package_name(self, value: str) -> str:
        chars = [
            char.lower()
            if ("a" <= char.lower() <= "z" or char.isdigit())
            else "_"
            for char in str(value or "")
        ]
        package = "".join(chars).strip("_")
        while "__" in package:
            package = package.replace("__", "_")
        if not package or package[0].isdigit():
            package = f"powan_{package or 'node'}"
        return package

    def _node_package_name(self, node_id: str) -> str:
        normalized_id = str(node_id or "")
        if normalized_id.startswith("node-"):
            normalized_id = normalized_id[len("node-"):]
        return self._package_name(f"node_{normalized_id}")

    def _materialized_nodes(self, document: dict[str, Any]) -> list[dict[str, Any]]:
        return [
            node
            for node in (document.get("nodes") or [])
            if (
                isinstance(node, dict)
                and str(node.get("id") or "").strip()
                and not bool(node.get("archived"))
            )
        ]

    def _safe_readable_dir_name(self, value: str, *, fallback: str = "powan") -> str:
        invalid = set('<>:"/\\|?*')
        chars: list[str] = []
        for char in str(value or ""):
            if ord(char) < 32 or char in invalid:
                chars.append("_")
            elif char.isspace():
                chars.append("_")
            else:
                chars.append(char)
        name = "".join(chars).strip("._ ")
        while "__" in name:
            name = name.replace("__", "_")
        if not name:
            name = fallback
        return name[:80].rstrip("._ ") or fallback

    def _node_dir_name(self, node: dict[str, Any], sibling_index: int) -> str:
        label = self._safe_readable_dir_name(self._node_label(node), fallback="名前のないポワン")
        label = label[:16].rstrip("._ ") or "名前のないポワン"
        return f"p{sibling_index:02d}_{label}"

    def _node_dir_names_by_id(self, raw_nodes: list[dict[str, Any]]) -> dict[str, str]:
        node_by_id = {str(node.get("id") or ""): node for node in raw_nodes}
        sibling_ids: dict[str, list[str]] = {}
        for node in raw_nodes:
            node_id = str(node.get("id") or "")
            parent_id = str(node.get("parent") or "").strip()
            parent_key = parent_id if parent_id in node_by_id and parent_id != node_id else ""
            sibling_ids.setdefault(parent_key, []).append(node_id)
        names: dict[str, str] = {}
        for ids in sibling_ids.values():
            for index, node_id in enumerate(ids, start=1):
                names[node_id] = self._node_dir_name(node_by_id[node_id], index)
        return names

    def _node_relative_path(
        self,
        node_id: str,
        node_by_id: dict[str, dict[str, Any]],
        dir_names_by_id: dict[str, str],
    ) -> Path:
        chain: list[str] = []
        seen: set[str] = set()
        current_id = str(node_id or "")
        while current_id and current_id not in seen:
            node = node_by_id.get(current_id)
            if not node:
                break
            seen.add(current_id)
            chain.append(dir_names_by_id.get(current_id) or self._node_package_name(current_id))
            parent_id = str(node.get("parent") or "").strip()
            if parent_id not in node_by_id or parent_id == current_id:
                break
            current_id = parent_id
        if not chain:
            return Path(dir_names_by_id.get(str(node_id or "")) or self._node_package_name(node_id))
        path = Path(chain[-1])
        for package in reversed(chain[:-1]):
            path = path / package
        return path

    def _node_label(self, node: dict[str, Any]) -> str:
        title = str(node.get("title") or "").strip()
        if title:
            return title
        body = str(node.get("body") or "").strip()
        if body:
            return body.splitlines()[0][:80]
        return str(node.get("id") or "名前のないポワン")

    def _source_file_for_language(self, language: str) -> str:
        normalized = str(language or "").strip().lower()
        if normalized in {"javascript", "js", "typescript", "ts"}:
            return "code.js"
        return "code.py"

    def _python_code_stub(self, node: dict[str, Any], source_file: str | None = None) -> str:
        label = json.dumps(self._node_label(node), ensure_ascii=False)
        node_id = json.dumps(str(node.get("id") or ""), ensure_ascii=False)
        if source_file and source_file != "code.py":
            source_file_literal = json.dumps(source_file, ensure_ascii=False)
            return (
                '"""ABC Canvasで実体化されたポワンです。\n\n'
                f'このポワンのコード本体は {source_file} に保存されています。\n'
                '"""\n\n\n'
                "def run(payload=None, context=None):\n"
                "    return {\n"
                '        "status": "external_source",\n'
                f'        "nodeId": {node_id},\n'
                f'        "meaning": {label},\n'
                f'        "sourceFile": {source_file_literal},\n'
                "    }\n"
            )
        return (
            '"""ABC Canvasで実体化されたポワンです。\n\n'
            "このポワンにはまだコードが保存されていません。\n"
            '"""\n\n\n'
            "def run(payload=None, context=None):\n"
            "    return {\n"
            '        "status": "empty",\n'
            f'        "nodeId": {node_id},\n'
            f'        "meaning": {label},\n'
            '        "message": "このポワンにはまだコードがありません。",\n'
            "    }\n"
        )

    def _node_init_text(self, node: dict[str, Any]) -> str:
        label = self._node_label(node).replace("\r", " ").replace("\n", " ").replace('"""', '\\"\\"\\"')
        return (
            f'"""ABC Canvas materialized powan: {label}."""\n\n'
            "__all__ = [\"run\"]\n\n\n"
            "def run(payload=None, context=None):\n"
            "    from .code import run as _run\n\n"
            "    return _run(payload=payload, context=context)\n"
        )

    def _node_design_text(self, node: dict[str, Any]) -> str:
        design = str(node.get("designMarkdown") or "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if design:
            return design.rstrip() + "\n"
        return f"# {self._node_label(node)}\n\n設計Markdownはまだありません。\n"

    def _write_text_if_changed(self, path: Path, text: str) -> None:
        if not text.endswith("\n"):
            text += "\n"
        try:
            if path.exists() and path.read_text(encoding="utf-8") == text:
                return
        except OSError:
            pass
        path.write_text(text, encoding="utf-8")

    def _write_json_if_changed(self, path: Path, value: dict[str, Any] | list[Any]) -> None:
        text = json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        self._write_text_if_changed(path, text)

    def _previous_materialized_node_paths(self, nodes_root: Path) -> set[str]:
        manifest_path = nodes_root / "manifest.json"
        if not manifest_path.exists():
            return set()
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return set()
        if not isinstance(manifest, dict) or manifest.get("schema") != "abc_canvas_materialized_nodes/v1":
            return set()
        paths: set[str] = set()
        for item in manifest.get("nodes") or []:
            if isinstance(item, dict):
                relative_path = str(item.get("relativePath") or item.get("package") or "").strip().replace("\\", "/")
                if relative_path:
                    paths.add(relative_path)
        return paths

    def _scanned_materialized_node_paths(self, nodes_root: Path) -> set[str]:
        if not nodes_root.exists():
            return set()
        paths: set[str] = set()
        for manifest_path in nodes_root.rglob("manifest.json"):
            if manifest_path.parent == nodes_root:
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(manifest, dict) or manifest.get("schema") != "abc_canvas_powan_node/v1":
                continue
            try:
                relative_path = manifest_path.parent.relative_to(nodes_root).as_posix()
            except ValueError:
                continue
            if relative_path:
                paths.add(relative_path)
        return paths

    def _remove_materialized_node_dir(self, nodes_root: Path, relative_path: str) -> None:
        clean_path = Path(str(relative_path or "").replace("\\", "/"))
        if clean_path.is_absolute() or any(part in {"", ".", ".."} for part in clean_path.parts):
            return
        target = (nodes_root / clean_path).resolve()
        root = nodes_root.resolve()
        if root not in target.parents or target == root or not target.exists():
            return
        manifest_path = target / "manifest.json"
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return
        if not isinstance(manifest, dict) or manifest.get("schema") != "abc_canvas_powan_node/v1":
            return
        shutil.rmtree(target)
        cleanup = target.parent
        while root in cleanup.parents and cleanup.name == "children":
            try:
                cleanup.rmdir()
            except OSError:
                break
            cleanup = cleanup.parent

    def materialized_file_map(
        self,
        project: str,
        document_name: str,
        document: dict[str, Any],
        *,
        workspace_root: Path | None = None,
    ) -> dict[str, dict[str, Any]]:
        document_name = self.safe_powan_name(document_name)
        raw_nodes = self._materialized_nodes(document)
        node_by_id = {str(node.get("id") or ""): node for node in raw_nodes}
        dir_names_by_id = self._node_dir_names_by_id(raw_nodes)
        real_nodes_root = self._materialized_nodes_root(project, document_name)
        workspace_nodes_root = (
            self._materialized_nodes_root_under(workspace_root, document_name)
            if workspace_root is not None
            else None
        )
        result: dict[str, dict[str, Any]] = {}
        for node in raw_nodes:
            node_id = str(node.get("id") or "")
            relative_dir = self._node_relative_path(node_id, node_by_id, dir_names_by_id).as_posix()
            source_file = self._source_file_for_language(str(node.get("codeLanguage") or ""))

            def path_set(root: Path) -> dict[str, str]:
                node_dir = root / Path(relative_dir)
                return {
                    "nodeDir": str(node_dir),
                    "init": str(node_dir / "__init__.py"),
                    "code": str(node_dir / "code.py"),
                    "source": str(node_dir / source_file),
                    "design": str(node_dir / "design.md"),
                    "manifest": str(node_dir / "manifest.json"),
                    "tests": str(node_dir / "tests"),
                    "artifacts": str(node_dir / "artifacts"),
                }

            item: dict[str, Any] = {
                "relativeDir": relative_dir,
                "sourceFile": source_file,
                "real": path_set(real_nodes_root),
            }
            if workspace_nodes_root is not None:
                item["workspace"] = path_set(workspace_nodes_root)
            result[node_id] = item
        return result

    def _materialize_node_code(self, node_dir: Path, node: dict[str, Any]) -> str:
        code = str(node.get("code") or "").replace("\r\n", "\n").replace("\r", "\n")
        source_file = self._source_file_for_language(str(node.get("codeLanguage") or ""))
        for stale_name in {"code.py", "code.js"} - {source_file}:
            stale_path = node_dir / stale_name
            if stale_path.exists():
                stale_path.unlink()
        if source_file == "code.py":
            self._write_text_if_changed(node_dir / "code.py", code if code.strip() else self._python_code_stub(node))
        else:
            self._write_text_if_changed(node_dir / source_file, code if code.strip() else "")
            self._write_text_if_changed(node_dir / "code.py", self._python_code_stub(node, source_file))
        return source_file

    def _materialize_document_nodes(self, project: str, document_name: str, document: dict[str, Any]) -> None:
        nodes_root = self._materialized_nodes_root(project, document_name)
        nodes_root.mkdir(parents=True, exist_ok=True)
        previous_paths = self._previous_materialized_node_paths(nodes_root) | self._scanned_materialized_node_paths(nodes_root)
        current_paths: set[str] = set()
        self._write_text_if_changed(
            nodes_root / "__init__.py",
            '"""ABC Canvas materialized powan nodes."""\n',
        )
        raw_nodes = self._materialized_nodes(document)
        node_by_id = {str(node.get("id") or ""): node for node in raw_nodes}
        dir_names_by_id = self._node_dir_names_by_id(raw_nodes)
        node_ids = {str(node.get("id") or "") for node in raw_nodes}
        children_by_parent: dict[str, list[str]] = {node_id: [] for node_id in node_ids}
        for node in raw_nodes:
            node_id = str(node.get("id") or "")
            parent_id = str(node.get("parent") or "").strip()
            if parent_id in node_ids and parent_id != node_id:
                children_by_parent.setdefault(parent_id, []).append(node_id)

        root_manifest_nodes: list[dict[str, Any]] = []
        for node in raw_nodes:
            node_id = str(node.get("id") or "")
            package = dir_names_by_id.get(node_id) or self._node_package_name(node_id)
            relative_path = self._node_relative_path(node_id, node_by_id, dir_names_by_id)
            relative_path_text = relative_path.as_posix()
            current_paths.add(relative_path_text)
            node_dir = nodes_root / relative_path
            node_dir.mkdir(parents=True, exist_ok=True)
            (node_dir / "artifacts").mkdir(exist_ok=True)
            tests_dir = node_dir / "tests"
            tests_dir.mkdir(exist_ok=True)
            self._write_text_if_changed(tests_dir / "__init__.py", '"""Tests for this materialized powan."""\n')

            source_file = self._materialize_node_code(node_dir, node)
            self._write_text_if_changed(node_dir / "__init__.py", self._node_init_text(node))
            self._write_text_if_changed(node_dir / "design.md", self._node_design_text(node))
            parent_id = str(node.get("parent") or "").strip()
            if parent_id not in node_ids or parent_id == node_id:
                parent_id = ""
            manifest = {
                "schema": "abc_canvas_powan_node/v1",
                "document": document_name,
                "id": node_id,
                "package": package,
                "relativePath": relative_path_text,
                "title": str(node.get("title") or ""),
                "body": str(node.get("body") or ""),
                "meaning": self._node_label(node),
                "powanKind": str(node.get("powanKind") or ""),
                "parentId": parent_id or None,
                "childIds": children_by_parent.get(node_id, []),
                "codeLanguage": str(node.get("codeLanguage") or ""),
                "sourceFile": source_file,
                "hasCode": bool(str(node.get("code") or "").strip()),
                "hasDesign": bool(str(node.get("designMarkdown") or "").strip()),
                "files": {
                    "init": "__init__.py",
                    "code": "code.py",
                    "source": source_file,
                    "design": "design.md",
                    "manifest": "manifest.json",
                    "tests": "tests/",
                    "artifacts": "artifacts/",
                },
            }
            self._write_json_if_changed(node_dir / "manifest.json", manifest)
            root_manifest_nodes.append(
                {
                    "id": node_id,
                    "package": package,
                    "relativePath": relative_path_text,
                    "meaning": manifest["meaning"],
                    "parentId": manifest["parentId"],
                    "childIds": manifest["childIds"],
                    "sourceFile": source_file,
                }
            )

        for relative_path in sorted(previous_paths - current_paths, key=lambda value: value.count("/"), reverse=True):
            self._remove_materialized_node_dir(nodes_root, relative_path)

        self._write_json_if_changed(
            nodes_root / "manifest.json",
            {
                "schema": "abc_canvas_materialized_nodes/v1",
                "document": document_name,
                "nodeCount": len(root_manifest_nodes),
                "nodes": root_manifest_nodes,
            },
        )

    def materialize_document_nodes(self, project: str, document_name: str, document: dict[str, Any]) -> None:
        return

    def _commit_semantic_history(self, project: str, document_name: str, document: dict[str, Any]) -> None:
        try:
            result = PowanGitHistory(self.project_root(project), self.log_event).commit_document(document_name, document)
        except Exception as exc:
            self.log_event(
                "warn",
                "powan-git-history-failed",
                {
                    "project": self.safe_project_name(project),
                    "file": document_name,
                    "error": repr(exc),
                    "console": True,
                },
            )
            return
        if result.get("changed"):
            self.log_event(
                "info",
                "powan-git-history-committed",
                {
                    "project": self.safe_project_name(project),
                    "file": document_name,
                    "message": str(result.get("subject") or ""),
                    "snapshot": str(result.get("snapshot") or ""),
                    "console": True,
                },
            )

    @staticmethod
    def _discard_legacy_node_codex_state(document: dict[str, Any]) -> list[str]:
        """Remove obsolete canvas-local Codex markers without inspecting their value."""
        discarded_node_ids: list[str] = []
        nodes = document.get("nodes")
        if not isinstance(nodes, list):
            return discarded_node_ids
        for node in nodes:
            if not isinstance(node, dict) or "codexState" not in node:
                continue
            discarded_node_ids.append(str(node.get("id") or ""))
            node.pop("codexState", None)
        return discarded_node_ids

    def _log_discarded_legacy_node_codex_state(
        self,
        project: str,
        document_name: str,
        discarded_node_ids: list[str],
        *,
        source: str,
    ) -> None:
        if not discarded_node_ids:
            return
        self.log_event(
            "warn",
            "powan-db-legacy-node-codex-state-ignored",
            {
                "project": self.safe_project_name(project),
                "file": self.safe_powan_name(document_name),
                "source": source,
                "nodeCount": len(discarded_node_ids),
                "nodeIds": discarded_node_ids[:20],
                "stateAuthority": "task-ledger-projection",
            },
        )

    def mark_powan_codex_disconnected(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        *,
        conversation_id: int | None = None,
        reason: str = "codex-disconnected",
        message: str = "",
    ) -> dict[str, Any]:
        """Compatibility no-op; execution state belongs to the DB run/task projection."""
        document_name = self.safe_powan_name(document_name)
        self.log_event(
            "warn",
            "powan-db-legacy-node-codex-state-write-ignored",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "nodeId": powan_id,
                "conversationId": conversation_id,
                "operation": "mark-disconnected",
                "reason": reason,
                "messageLength": len(str(message or "")),
                "stateAuthority": "task-ledger-projection",
            },
        )
        return {
            "powanId": powan_id,
            "conversationId": conversation_id,
            "messageId": None,
            "reason": reason,
            "ignored": True,
            "stateAuthority": "task-ledger-projection",
        }

    def clear_powan_codex_disconnected(self, project: str, document_name: str, powan_id: str) -> bool:
        """Compatibility no-op; no canvas-local Codex state is authoritative."""
        document_name = self.safe_powan_name(document_name)
        self.log_event(
            "warn",
            "powan-db-legacy-node-codex-state-write-ignored",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "nodeId": powan_id,
                "operation": "clear-disconnected",
                "stateAuthority": "task-ledger-projection",
            },
        )
        return False

    def recover_interrupted_work(self, project: str | None = None, reason: str = "startup-recovery") -> dict[str, Any]:
        projects = [self.safe_project_name(project)] if project else [
            path.name
            for path in self.work_root.iterdir()
            if path.is_dir() and (path / "powan.db").is_file()
        ]
        now = datetime.now().isoformat(timespec="milliseconds")
        error_text = (
            "前回のサーバープロセス終了または再起動で、この作業を受け取る実行プロセスが消えました。"
            "DB上の作業中状態だけが残っていたため失敗扱いに回収しました。"
        )
        summary: dict[str, Any] = {
            "projectCount": 0,
            "agentRunCount": 0,
            "dispatchCount": 0,
            "sessionCount": 0,
            "projects": [],
        }

        for project_name in projects:
            try:
                with self.session(project_name) as connection:
                    running_runs = connection.execute(
                        """
                        SELECT ar.id
                        FROM agent_runs ar
                        WHERE ar.status IN ('starting', 'running', 'retrying', 'recovery', 'finalizing', 'stalled')
                        """
                    ).fetchall()

                    active_dispatches = connection.execute(
                        """
                        SELECT id, session_id, document_name, parent_id, child_id, conversation_id, error_text
                        FROM child_command_dispatches
                        WHERE status NOT IN ('completed', 'delegated', 'failed', 'cancelled', 'skipped')
                        """
                    ).fetchall()
                    for row in active_dispatches:
                        existing_error = str(row["error_text"] or "").strip()
                        next_error = error_text if not existing_error else f"{existing_error}\n{error_text}"
                        dispatch_id = int(row["id"])
                        connection.execute(
                            """
                            UPDATE child_command_dispatches
                            SET status = 'failed',
                                error_text = ?,
                                replied_at = COALESCE(replied_at, ?),
                                updated_at = ?
                            WHERE id = ?
                            """,
                            (next_error, now, now, dispatch_id),
                        )
                        connection.execute(
                            """
                            INSERT INTO child_command_events(
                              session_id, dispatch_id, document_name, parent_id, child_id,
                              event_type, payload_json, created_at
                            )
                            VALUES (?, ?, ?, ?, ?, 'recovered-failed', ?, ?)
                            """,
                            (
                                row["session_id"],
                                dispatch_id,
                                row["document_name"],
                                row["parent_id"],
                                row["child_id"],
                                json.dumps(
                                    {
                                        "status": "failed",
                                        "reason": reason,
                                        "error": error_text,
                                    },
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                                now,
                            ),
                        )

                    active_sessions = connection.execute(
                        """
                        SELECT id, document_name, parent_id
                        FROM child_command_sessions
                        WHERE status NOT IN ('completed', 'delegated', 'failed', 'cancelled')
                        """
                    ).fetchall()
                    for row in active_sessions:
                        connection.execute(
                            """
                            UPDATE child_command_sessions
                            SET status = 'failed',
                                updated_at = ?,
                                completed_at = COALESCE(completed_at, ?)
                            WHERE document_name = ? AND id = ?
                            """,
                            (now, now, row["document_name"], row["id"]),
                        )
                        connection.execute(
                            """
                            INSERT INTO child_command_events(
                              session_id, dispatch_id, document_name, parent_id, child_id,
                              event_type, payload_json, created_at
                            )
                            VALUES (?, NULL, ?, ?, NULL, 'session-recovered-failed', ?, ?)
                            """,
                            (
                                row["id"],
                                row["document_name"],
                                row["parent_id"],
                                json.dumps(
                                    {
                                        "status": "failed",
                                        "reason": reason,
                                        "error": error_text,
                                    },
                                    ensure_ascii=False,
                                    separators=(",", ":"),
                                ),
                                now,
                            ),
                        )

                recovered_runs: list[sqlite3.Row] = []
                for row in running_runs:
                    failed_run = self.fail_agent_run_if_running(project_name, int(row["id"]), error_text)
                    if failed_run is None:
                        continue
                    recovered_runs.append(row)

                project_summary = {
                    "project": project_name,
                    "agentRunCount": len(recovered_runs),
                    "dispatchCount": len(active_dispatches),
                    "sessionCount": len(active_sessions),
                }
                if any(project_summary[key] for key in ("agentRunCount", "dispatchCount", "sessionCount")):
                    summary["projects"].append(project_summary)
                    summary["projectCount"] += 1
                    summary["agentRunCount"] += len(recovered_runs)
                    summary["dispatchCount"] += len(active_dispatches)
                    summary["sessionCount"] += len(active_sessions)
            except Exception as exc:
                self.log_event(
                    "error",
                    "powan-db-recover-interrupted-work-project-failed",
                    {
                        "project": project_name,
                        "reason": reason,
                        "error": repr(exc),
                    },
                )

        if summary["agentRunCount"] or summary["dispatchCount"] or summary["sessionCount"]:
            self.log_event("warn", "powan-db-recover-interrupted-work", {**summary, "reason": reason})
        return summary

    def ensure_schema(self, connection: sqlite3.Connection, *, project: str = "") -> None:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS schema_meta (
              key TEXT PRIMARY KEY,
              value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS documents (
              name TEXT PRIMARY KEY,
              document_json TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS powans (
              document_name TEXT NOT NULL,
              id TEXT NOT NULL,
              title TEXT NOT NULL DEFAULT '',
              body TEXT NOT NULL DEFAULT '',
              code TEXT NOT NULL DEFAULT '',
              code_language TEXT,
              parent_id TEXT,
              style_json TEXT NOT NULL DEFAULT '{}',
              layout_json TEXT NOT NULL DEFAULT '{}',
              nested_layout_json TEXT NOT NULL DEFAULT '{}',
              raw_json TEXT NOT NULL DEFAULT '{}',
              updated_at TEXT NOT NULL,
              PRIMARY KEY (document_name, id)
            );

            CREATE TABLE IF NOT EXISTS powan_edges (
              document_name TEXT NOT NULL,
              parent_id TEXT NOT NULL,
              child_id TEXT NOT NULL,
              sort_order INTEGER NOT NULL DEFAULT 0,
              PRIMARY KEY (document_name, parent_id, child_id)
            );

            CREATE TABLE IF NOT EXISTS project_settings (
              key TEXT PRIMARY KEY,
              value_json TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS conversations (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              document_name TEXT NOT NULL,
              powan_id TEXT NOT NULL,
              title TEXT NOT NULL DEFAULT '',
              codex_thread_id TEXT,
              active INTEGER NOT NULL DEFAULT 1,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS conversation_messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              conversation_id INTEGER NOT NULL,
              role TEXT NOT NULL,
              text TEXT NOT NULL,
              source TEXT NOT NULL DEFAULT '',
              kind TEXT NOT NULL DEFAULT '',
              run_id INTEGER,
              metadata_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL,
              FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS pending_codex_messages (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              document_name TEXT NOT NULL,
              powan_id TEXT NOT NULL,
              conversation_id INTEGER NOT NULL,
              message_id INTEGER NOT NULL,
              source TEXT NOT NULL DEFAULT '',
              sender_id TEXT,
              sender_label TEXT NOT NULL DEFAULT '',
              payload_json TEXT NOT NULL DEFAULT '{}',
              status TEXT NOT NULL DEFAULT 'pending',
              error_text TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              claimed_at TEXT,
              processed_at TEXT,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE,
              FOREIGN KEY (message_id) REFERENCES conversation_messages(id) ON DELETE CASCADE
            );

            CREATE UNIQUE INDEX IF NOT EXISTS idx_pending_codex_messages_message
            ON pending_codex_messages(document_name, message_id);

            CREATE INDEX IF NOT EXISTS idx_pending_codex_messages_target
            ON pending_codex_messages(document_name, powan_id, status, id);

            CREATE TABLE IF NOT EXISTS agent_runs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              conversation_id INTEGER,
              powan_id TEXT,
              status TEXT NOT NULL,
              prompt_json TEXT,
              output_text TEXT,
              error_text TEXT,
              terminal_event TEXT NOT NULL DEFAULT '',
              terminal_at TEXT,
              output_path TEXT NOT NULL DEFAULT '',
              output_state TEXT NOT NULL DEFAULT '',
              process_creation_marker TEXT NOT NULL DEFAULT '',
              heartbeat_at TEXT,
              stalled_at TEXT,
              status_reason TEXT NOT NULL DEFAULT '',
              display_policy TEXT NOT NULL DEFAULT 'publish',
              state_revision INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS codex_run_attempts (
              run_id INTEGER NOT NULL,
              attempt_no INTEGER NOT NULL,
              attempt_state TEXT NOT NULL DEFAULT 'starting',
              thread_id TEXT NOT NULL DEFAULT '',
              resumed INTEGER NOT NULL DEFAULT 0,
              pid INTEGER,
              process_creation_marker TEXT NOT NULL DEFAULT '',
              process_running INTEGER,
              terminal_candidate_event TEXT NOT NULL DEFAULT '',
              terminal_candidate_at TEXT,
              terminal_disposition TEXT NOT NULL DEFAULT '',
              recovery_fingerprint_json TEXT NOT NULL DEFAULT '{}',
              last_source TEXT NOT NULL DEFAULT '',
              started_at TEXT NOT NULL,
              finished_at TEXT,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (run_id, attempt_no),
              FOREIGN KEY (run_id) REFERENCES agent_runs(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_codex_run_attempts_run
            ON codex_run_attempts(run_id, attempt_no);

            CREATE INDEX IF NOT EXISTS idx_codex_run_attempts_terminal
            ON codex_run_attempts(terminal_candidate_event, terminal_disposition);

            CREATE TABLE IF NOT EXISTS agent_run_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              run_id INTEGER NOT NULL,
              event_key TEXT NOT NULL,
              event_kind TEXT NOT NULL,
              event_at TEXT NOT NULL,
              output_path TEXT NOT NULL DEFAULT '',
              output_state TEXT NOT NULL DEFAULT '',
              payload_json TEXT NOT NULL DEFAULT '{}',
              projection_revision INTEGER NOT NULL DEFAULT 0,
              report_revision INTEGER NOT NULL DEFAULT 0,
              display_policy TEXT NOT NULL DEFAULT 'publish',
              display_state TEXT NOT NULL DEFAULT '',
              display_message_id INTEGER,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              UNIQUE(run_id, event_key),
              FOREIGN KEY (run_id) REFERENCES agent_runs(id) ON DELETE CASCADE,
              FOREIGN KEY (display_message_id) REFERENCES conversation_messages(id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_agent_run_events_run
            ON agent_run_events(run_id, id);

            CREATE TABLE IF NOT EXISTS api_action_logs (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              document_name TEXT NOT NULL,
              powan_id TEXT,
              action TEXT NOT NULL,
              status TEXT NOT NULL,
              request_json TEXT NOT NULL DEFAULT '{}',
              response_json TEXT NOT NULL DEFAULT '{}',
              error_text TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS bulk_command_sessions (
              id TEXT NOT NULL,
              document_name TEXT NOT NULL,
              target_json TEXT NOT NULL DEFAULT '[]',
              message_json TEXT NOT NULL DEFAULT '[]',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              PRIMARY KEY (document_name, id)
            );

            CREATE TABLE IF NOT EXISTS child_command_sessions (
              id TEXT NOT NULL,
              document_name TEXT NOT NULL,
              parent_id TEXT NOT NULL,
              status TEXT NOT NULL,
              instruction TEXT NOT NULL DEFAULT '',
              request_json TEXT NOT NULL DEFAULT '{}',
              child_count INTEGER NOT NULL DEFAULT 0,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              completed_at TEXT,
              PRIMARY KEY (document_name, id)
            );

            CREATE TABLE IF NOT EXISTS child_command_dispatches (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              session_id TEXT NOT NULL,
              document_name TEXT NOT NULL,
              parent_id TEXT NOT NULL,
              child_id TEXT NOT NULL,
              child_title TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL,
              instruction TEXT NOT NULL DEFAULT '',
              rendered_text TEXT NOT NULL DEFAULT '',
              conversation_id INTEGER,
              user_message_id INTEGER,
              assistant_message_id INTEGER,
              agent_run_id INTEGER,
              workflow_validation_json TEXT NOT NULL DEFAULT '',
              error_text TEXT NOT NULL DEFAULT '',
              created_at TEXT NOT NULL,
              sent_at TEXT,
              started_at TEXT,
              replied_at TEXT,
              updated_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_child_command_dispatches_session
            ON child_command_dispatches(document_name, session_id);

            CREATE INDEX IF NOT EXISTS idx_child_command_dispatches_child
            ON child_command_dispatches(document_name, child_id, id);

            CREATE TABLE IF NOT EXISTS child_command_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              session_id TEXT NOT NULL,
              dispatch_id INTEGER,
              document_name TEXT NOT NULL,
              parent_id TEXT,
              child_id TEXT,
              event_type TEXT NOT NULL,
              payload_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS workflow_sessions (
              id TEXT NOT NULL,
              document_name TEXT NOT NULL,
              owner_id TEXT NOT NULL,
              stage TEXT NOT NULL DEFAULT '',
              status TEXT NOT NULL DEFAULT '',
              objective TEXT NOT NULL DEFAULT '',
              request_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              completed_at TEXT,
              PRIMARY KEY (document_name, id)
            );

            CREATE TABLE IF NOT EXISTS workflow_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              workflow_id TEXT NOT NULL,
              document_name TEXT NOT NULL,
              node_id TEXT,
              stage TEXT NOT NULL DEFAULT '',
              event_type TEXT NOT NULL,
              status TEXT NOT NULL DEFAULT '',
              payload_json TEXT NOT NULL DEFAULT '{}',
              created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_workflow_events_session
            ON workflow_events(document_name, workflow_id, id);

            CREATE INDEX IF NOT EXISTS idx_child_command_events_session
            ON child_command_events(document_name, session_id, id);

            CREATE INDEX IF NOT EXISTS idx_child_command_events_dispatch
            ON child_command_events(dispatch_id, id);
            """
        )
        schema_row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = 'schema_version'"
        ).fetchone()
        try:
            previous_schema_version = int(schema_row["value"]) if schema_row is not None else 0
        except (TypeError, ValueError):
            previous_schema_version = 0
        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, ?)",
            ("schema_version", "4"),
        )
        if previous_schema_version < 2:
            self.ensure_column(connection, "conversations", "codex_thread_id", "TEXT")
            self.ensure_column(connection, "agent_runs", "pid", "INTEGER")
            self.ensure_column(connection, "conversation_messages", "source", "TEXT NOT NULL DEFAULT ''")
            self.ensure_column(connection, "conversation_messages", "kind", "TEXT NOT NULL DEFAULT ''")
            self.ensure_column(connection, "conversation_messages", "run_id", "INTEGER")
            self.ensure_column(connection, "conversation_messages", "metadata_json", "TEXT NOT NULL DEFAULT '{}'")
            self.ensure_column(connection, "agent_runs", "terminal_event", "TEXT NOT NULL DEFAULT ''")
            self.ensure_column(connection, "agent_runs", "terminal_at", "TEXT")
            self.ensure_column(connection, "agent_runs", "output_path", "TEXT NOT NULL DEFAULT ''")
            self.ensure_column(connection, "agent_runs", "output_state", "TEXT NOT NULL DEFAULT ''")
            self.ensure_column(connection, "agent_runs", "process_creation_marker", "TEXT NOT NULL DEFAULT ''")
            self.ensure_column(connection, "agent_runs", "heartbeat_at", "TEXT")
            self.ensure_column(connection, "agent_runs", "stalled_at", "TEXT")
            self.ensure_column(connection, "agent_runs", "status_reason", "TEXT NOT NULL DEFAULT ''")
            self.ensure_column(connection, "child_command_dispatches", "workflow_validation_json", "TEXT NOT NULL DEFAULT ''")
        self.ensure_column(connection, "agent_runs", "state_revision", "INTEGER NOT NULL DEFAULT 0")
        self.ensure_column(connection, "agent_runs", "display_policy", "TEXT NOT NULL DEFAULT 'publish'")
        self.ensure_column(connection, "agent_run_events", "projection_revision", "INTEGER NOT NULL DEFAULT 0")
        self.ensure_column(connection, "agent_run_events", "report_revision", "INTEGER NOT NULL DEFAULT 0")
        self.ensure_column(connection, "agent_run_events", "display_policy", "TEXT NOT NULL DEFAULT 'publish'")
        self.ensure_column(connection, "agent_run_events", "display_state", "TEXT NOT NULL DEFAULT ''")
        connection.execute(
            "CREATE INDEX IF NOT EXISTS idx_agent_runs_active_heartbeat "
            "ON agent_runs(status, heartbeat_at, updated_at)"
        )
        legacy_state_migration = self._migrate_legacy_node_codex_state(connection)
        terminal_outbox_migration = self._migrate_terminal_consumer_outbox(connection)
        legacy_revision_zero_outbox_migration = (
            self._migrate_legacy_revision_zero_terminal_outbox(connection)
        )
        connection.commit()
        if legacy_state_migration["applied"]:
            self.log_event(
                "warn" if legacy_state_migration["nodeCount"] else "info",
                "powan-db-legacy-node-codex-state-migrated",
                {
                    "project": self.safe_project_name(project) if project else "",
                    **legacy_state_migration,
                    "stateAuthority": "task-ledger-projection",
                },
            )
        if terminal_outbox_migration["applied"]:
            self.log_event(
                "info",
                "powan-db-terminal-consumer-outbox-migrated",
                {
                    "project": self.safe_project_name(project) if project else "",
                    **terminal_outbox_migration,
                },
            )
        if legacy_revision_zero_outbox_migration["applied"]:
            self.log_event(
                "info",
                "powan-db-terminal-consumer-outbox-v2-migrated",
                {
                    "project": self.safe_project_name(project) if project else "",
                    **legacy_revision_zero_outbox_migration,
                },
            )

    def ensure_column(self, connection: sqlite3.Connection, table: str, column: str, definition: str) -> None:
        columns = {
            str(row["name"])
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in columns:
            connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")

    def _migrate_legacy_node_codex_state(self, connection: sqlite3.Connection) -> dict[str, Any]:
        migration_key = "legacy_node_codex_state_removed_v1"
        migration_row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = ?",
            (migration_key,),
        ).fetchone()
        if migration_row is not None and str(migration_row["value"] or "") == "1":
            return {
                "applied": False,
                "documentCount": 0,
                "powanCount": 0,
                "nodeCount": 0,
                "invalidJsonCount": 0,
            }

        document_count = 0
        powan_count = 0
        node_count = 0
        invalid_json_count = 0
        for row in connection.execute("SELECT name, document_json FROM documents").fetchall():
            try:
                document = json.loads(str(row["document_json"]))
            except (TypeError, json.JSONDecodeError):
                invalid_json_count += 1
                continue
            if not isinstance(document, dict):
                invalid_json_count += 1
                continue
            discarded_node_ids = self._discard_legacy_node_codex_state(document)
            if not discarded_node_ids:
                continue
            connection.execute(
                "UPDATE documents SET document_json = ? WHERE name = ?",
                (
                    json.dumps(document, ensure_ascii=False, separators=(",", ":")),
                    str(row["name"]),
                ),
            )
            document_count += 1
            node_count += len(discarded_node_ids)

        for row in connection.execute(
            "SELECT document_name, id, raw_json FROM powans"
        ).fetchall():
            try:
                raw_node = json.loads(str(row["raw_json"]))
            except (TypeError, json.JSONDecodeError):
                invalid_json_count += 1
                continue
            if not isinstance(raw_node, dict) or "codexState" not in raw_node:
                continue
            raw_node.pop("codexState", None)
            connection.execute(
                "UPDATE powans SET raw_json = ? WHERE document_name = ? AND id = ?",
                (
                    json.dumps(raw_node, ensure_ascii=False, separators=(",", ":")),
                    str(row["document_name"]),
                    str(row["id"]),
                ),
            )
            powan_count += 1

        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, '1')",
            (migration_key,),
        )
        return {
            "applied": True,
            "documentCount": document_count,
            "powanCount": powan_count,
            "nodeCount": node_count,
            "invalidJsonCount": invalid_json_count,
        }

    def _migrate_terminal_consumer_outbox(self, connection: sqlite3.Connection) -> dict[str, Any]:
        """Convert terminal event rows into durable, retryable consumer debt.

        The old implementation used ``display_message_id`` as acknowledgement
        for a generic system marker.  That marker is only a placeholder: an
        existing real terminal message is adopted, otherwise the row becomes
        pending so recovery can publish the actual result exactly once.
        """

        migration_key = "terminal_consumer_outbox_v1"
        migration_row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = ?",
            (migration_key,),
        ).fetchone()
        if migration_row is not None and str(migration_row["value"] or "") == "1":
            return {
                "applied": False,
                "eventCount": 0,
                "readyCount": 0,
                "pendingCount": 0,
                "suppressedCount": 0,
            }

        rows = connection.execute(
            """
            SELECT e.id, e.run_id, e.event_kind, e.display_message_id,
                   ar.display_policy AS run_display_policy, ar.prompt_json
            FROM agent_run_events e
            JOIN agent_runs ar ON ar.id = e.run_id
            WHERE e.event_key = 'terminal'
            ORDER BY e.id
            """
        ).fetchall()
        ready_count = 0
        pending_count = 0
        suppressed_count = 0
        for row in rows:
            run_id = int(row["run_id"])
            prompt_payload = self.parse_json_object(str(row["prompt_json"] or "{}"))
            runtime_payload = (
                prompt_payload.get("runtime")
                if isinstance(prompt_payload.get("runtime"), dict)
                else {}
            )
            display_policy = str(
                prompt_payload.get("displayPolicy")
                or runtime_payload.get("displayPolicy")
                or row["run_display_policy"]
                or "publish"
            ).strip().lower()
            if display_policy not in _CODEX_DISPLAY_POLICIES:
                display_policy = "publish"
            connection.execute(
                "UPDATE agent_runs SET display_policy = ? WHERE id = ?",
                (display_policy, run_id),
            )

            expected_display = _CODEX_TERMINAL_DISPLAY_CONTRACT.get(
                str(row["event_kind"] or "")
            )
            final_message = None
            if expected_display is not None:
                final_message = connection.execute(
                    """
                    SELECT id
                    FROM conversation_messages
                    WHERE run_id = ? AND role = ? AND kind = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (run_id, expected_display[0], expected_display[1]),
                ).fetchone()
            current_message = None
            if row["display_message_id"] is not None:
                current_message = connection.execute(
                    "SELECT id, kind FROM conversation_messages WHERE id = ?",
                    (int(row["display_message_id"]),),
                ).fetchone()

            if display_policy == "suppress":
                if (
                    current_message is not None
                    and str(current_message["kind"] or "") == _CODEX_LEGACY_TERMINAL_DISPLAY_KIND
                ):
                    connection.execute(
                        "DELETE FROM conversation_messages WHERE id = ?",
                        (int(current_message["id"]),),
                    )
                display_state = "suppressed"
                display_message_id = None
                suppressed_count += 1
            elif final_message is not None:
                display_state = "ready"
                display_message_id = int(final_message["id"])
                ready_count += 1
            else:
                # Keep the legacy generic row as an in-place placeholder.  The
                # commit-once path replaces it instead of adding a duplicate.
                display_state = "pending"
                display_message_id = (
                    int(current_message["id"])
                    if current_message is not None
                    and str(current_message["kind"] or "") == _CODEX_LEGACY_TERMINAL_DISPLAY_KIND
                    else None
                )
                pending_count += 1

            connection.execute(
                """
                UPDATE agent_run_events
                SET projection_revision = 0,
                    report_revision = 0,
                    display_policy = ?,
                    display_state = ?,
                    display_message_id = ?
                WHERE id = ?
                """,
                (display_policy, display_state, display_message_id, int(row["id"])),
            )

        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, '1')",
            (migration_key,),
        )
        return {
            "applied": True,
            "eventCount": len(rows),
            "readyCount": ready_count,
            "pendingCount": pending_count,
            "suppressedCount": suppressed_count,
        }

    def _migrate_legacy_revision_zero_terminal_outbox(
        self,
        connection: sqlite3.Connection,
    ) -> dict[str, Any]:
        """Close display debt for terminal rows created before state revisions.

        Revision-zero terminals are historical.  An exact canonical terminal
        message may be adopted, but migration must never publish their stored
        output now.  Rows without that message are durably suppressed.
        """

        migration_key = "terminal_consumer_outbox_v2_legacy_revision_zero"
        migration_row = connection.execute(
            "SELECT value FROM schema_meta WHERE key = ?",
            (migration_key,),
        ).fetchone()
        if migration_row is not None and str(migration_row["value"] or "") == "1":
            return {
                "applied": False,
                "eventCount": 0,
                "readyCount": 0,
                "suppressedCount": 0,
                "deletedPlaceholderCount": 0,
            }

        rows = connection.execute(
            """
            SELECT e.id, e.run_id, e.event_kind, e.display_message_id
            FROM agent_run_events e
            JOIN agent_runs ar ON ar.id = e.run_id
            WHERE e.event_key = 'terminal'
              AND ar.state_revision = 0
            ORDER BY e.id
            """
        ).fetchall()
        now = datetime.now().isoformat(timespec="milliseconds")
        ready_count = 0
        suppressed_count = 0
        deleted_placeholder_count = 0
        for row in rows:
            event_id = int(row["id"])
            run_id = int(row["run_id"])
            expected_display = _CODEX_TERMINAL_DISPLAY_CONTRACT.get(
                str(row["event_kind"] or "")
            )
            canonical_message = None
            if expected_display is not None:
                canonical_message = connection.execute(
                    """
                    SELECT id
                    FROM conversation_messages
                    WHERE run_id = ? AND role = ? AND kind = ?
                    ORDER BY id DESC
                    LIMIT 1
                    """,
                    (run_id, expected_display[0], expected_display[1]),
                ).fetchone()

            current_message = None
            if row["display_message_id"] is not None:
                current_message = connection.execute(
                    "SELECT id, kind FROM conversation_messages WHERE id = ?",
                    (int(row["display_message_id"]),),
                ).fetchone()
            if (
                current_message is not None
                and str(current_message["kind"] or "")
                == _CODEX_LEGACY_TERMINAL_DISPLAY_KIND
            ):
                cursor = connection.execute(
                    "DELETE FROM conversation_messages WHERE id = ? AND kind = ?",
                    (int(current_message["id"]), _CODEX_LEGACY_TERMINAL_DISPLAY_KIND),
                )
                deleted_placeholder_count += max(0, int(cursor.rowcount or 0))

            if canonical_message is not None:
                display_policy = "publish"
                display_state = "ready"
                display_message_id = int(canonical_message["id"])
                ready_count += 1
            else:
                display_policy = "suppress"
                display_state = "suppressed"
                display_message_id = None
                suppressed_count += 1

            connection.execute(
                """
                UPDATE agent_runs
                SET display_policy = ?
                WHERE id = ? AND state_revision = 0
                """,
                (display_policy, run_id),
            )
            connection.execute(
                """
                UPDATE agent_run_events
                SET display_policy = ?, display_state = ?,
                    display_message_id = ?, updated_at = ?
                WHERE id = ?
                  AND EXISTS (
                    SELECT 1 FROM agent_runs ar
                    WHERE ar.id = agent_run_events.run_id
                      AND ar.state_revision = 0
                  )
                """,
                (display_policy, display_state, display_message_id, now, event_id),
            )

        connection.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, '1')",
            (migration_key,),
        )
        return {
            "applied": True,
            "eventCount": len(rows),
            "readyCount": ready_count,
            "suppressedCount": suppressed_count,
            "deletedPlaceholderCount": deleted_placeholder_count,
        }

    def parse_json_object(self, value: str) -> dict[str, Any]:
        try:
            payload = json.loads(str(value or "{}"))
        except json.JSONDecodeError:
            return {}
        return payload if isinstance(payload, dict) else {}

    def ensure_project(self, project: str) -> Path:
        root = self.project_root(project)
        root.mkdir(parents=True, exist_ok=True)
        with self.session(project):
            pass
        default_path = self.powan_path(project, self.default_file)
        if default_path.exists():
            self.import_powan_if_needed(project, self.default_file)
        elif not self.document_exists(project, self.default_file):
            self.save_document(project, self.default_file, self.blank_document(), write_export=True)
        created_scaffold = ensure_project_scaffold(root, self.document_mode(project, self.default_file))
        if created_scaffold:
            self.log_event(
                "info",
                "powan-project-scaffold-created",
                {
                    "project": self.safe_project_name(project),
                    "files": [str(path.relative_to(root)) for path in created_scaffold],
                },
            )
        return root

    def document_mode(self, project: str, name: str | None = None) -> str:
        return normalize_document_mode()

    def document_exists(self, project: str, name: str | None = None) -> bool:
        document_name = self.safe_powan_name(name)
        with self.session(project) as connection:
            row = connection.execute(
                "SELECT 1 FROM documents WHERE name = ?",
                (document_name,),
            ).fetchone()
            return row is not None

    def import_powan_if_needed(self, project: str, name: str | None = None) -> None:
        document_name = self.safe_powan_name(name)
        if self.document_exists(project, document_name):
            return
        path = self.powan_path(project, document_name)
        if not path.exists():
            return
        try:
            document = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid powan JSON: {exc}") from exc
        self.save_document(project, document_name, document, write_export=False)
        self.log_event("info", "powan-db-import-document", {"project": self.safe_project_name(project), "file": document_name})

    def list_documents(self, project: str) -> list[str]:
        root = self.project_root(project)
        if not root.exists():
            return []
        file_names = sorted(path.name for path in root.glob("*.powan"))
        db_files: list[str] = []
        if self.db_path(project).exists():
            with self.session(project) as connection:
                db_files = [
                    str(row["name"])
                    for row in connection.execute("SELECT name FROM documents ORDER BY name").fetchall()
                ]
        return sorted(set(db_files + file_names))

    def delete_document(self, project: str, name: str | None = None) -> dict[str, Any]:
        document_name = self.safe_powan_name(name)
        root = self.project_root(project)
        if not root.exists():
            raise HTTPException(status_code=404, detail="Project not found")
        path = self.powan_path(project, document_name)
        counts: dict[str, int] = {}
        with self.session(project) as connection:
            def delete_count(table: str, sql: str, parameters: tuple[Any, ...] | list[Any]) -> None:
                cursor = connection.execute(sql, parameters)
                counts[table] = max(0, int(cursor.rowcount if cursor.rowcount is not None else 0))

            conversation_ids = [
                int(row["id"])
                for row in connection.execute(
                    "SELECT id FROM conversations WHERE document_name = ?",
                    (document_name,),
                ).fetchall()
            ]
            delete_count(
                "pending_codex_messages",
                "DELETE FROM pending_codex_messages WHERE document_name = ?",
                (document_name,),
            )
            delete_count("child_command_events", "DELETE FROM child_command_events WHERE document_name = ?", (document_name,))
            delete_count("child_command_dispatches", "DELETE FROM child_command_dispatches WHERE document_name = ?", (document_name,))
            delete_count("child_command_sessions", "DELETE FROM child_command_sessions WHERE document_name = ?", (document_name,))
            delete_count("bulk_command_sessions", "DELETE FROM bulk_command_sessions WHERE document_name = ?", (document_name,))
            delete_count("workflow_events", "DELETE FROM workflow_events WHERE document_name = ?", (document_name,))
            delete_count("workflow_sessions", "DELETE FROM workflow_sessions WHERE document_name = ?", (document_name,))
            delete_count("api_action_logs", "DELETE FROM api_action_logs WHERE document_name = ?", (document_name,))
            if conversation_ids:
                placeholders = ",".join("?" for _ in conversation_ids)
                delete_count(
                    "conversation_messages",
                    f"DELETE FROM conversation_messages WHERE conversation_id IN ({placeholders})",
                    conversation_ids,
                )
                delete_count(
                    "agent_runs",
                    f"DELETE FROM agent_runs WHERE conversation_id IN ({placeholders})",
                    conversation_ids,
                )
            counts.setdefault("conversation_messages", 0)
            counts.setdefault("agent_runs", 0)
            delete_count("conversations", "DELETE FROM conversations WHERE document_name = ?", (document_name,))
            delete_count("powan_edges", "DELETE FROM powan_edges WHERE document_name = ?", (document_name,))
            delete_count("powans", "DELETE FROM powans WHERE document_name = ?", (document_name,))
            delete_count("documents", "DELETE FROM documents WHERE name = ?", (document_name,))
            delete_count(
                "project_settings",
                "DELETE FROM project_settings WHERE key LIKE ?",
                (f"{document_name}:canvas:%",),
            )
        existed_on_disk = path.exists()
        if existed_on_disk:
            try:
                path.unlink()
            except OSError as exc:
                raise HTTPException(status_code=500, detail=f"Powan file delete failed: {exc}") from exc
        deleted = existed_on_disk or counts.get("documents", 0) > 0
        if not deleted:
            raise HTTPException(status_code=404, detail="Powan file not found")
        self.log_event(
            "info",
            "powan-db-delete-document",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "deletedFile": existed_on_disk,
                "counts": counts,
                "console": True,
            },
        )
        return {
            "project": self.safe_project_name(project),
            "file": document_name,
            "deleted": True,
            "deletedFile": existed_on_disk,
            "counts": counts,
        }

    def load_document(self, project: str, name: str | None = None) -> dict[str, Any]:
        document_name = self.safe_powan_name(name)
        self.ensure_project(project)
        self.import_powan_if_needed(project, document_name)
        with self.session(project) as connection:
            row = connection.execute(
                "SELECT document_json FROM documents WHERE name = ?",
                (document_name,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Powan file not found")
        try:
            document = json.loads(str(row["document_json"]))
        except json.JSONDecodeError as exc:
            raise HTTPException(status_code=400, detail=f"Invalid ABC JSON in DB: {exc}") from exc
        document.setdefault("version", 1)
        document.setdefault("canvas", {})
        document.setdefault("nodes", [])
        discarded_node_ids = self._discard_legacy_node_codex_state(document)
        self._log_discarded_legacy_node_codex_state(
            project,
            document_name,
            discarded_node_ids,
            source="load",
        )
        mode_changed = normalize_document_payload(document)
        if mode_changed:
            now = datetime.now().isoformat(timespec="milliseconds")
            with self.session(project) as connection:
                connection.execute(
                    "UPDATE documents SET document_json = ?, updated_at = ? WHERE name = ?",
                    (json.dumps(document, ensure_ascii=False, separators=(",", ":")), now, document_name),
                )
            self._write_document_export(project, document_name, document)
            self.log_event(
                "info",
                "document-mode-normalized",
                {"project": self.safe_project_name(project), "file": document_name, "mode": AGENT_MODE},
            )
        return document

    def save_document(self, project: str, name: str | None, document: dict[str, Any], *, write_export: bool = True) -> None:
        document_name = self.safe_powan_name(name)
        document.setdefault("version", 1)
        document.setdefault("canvas", {})
        document.setdefault("nodes", [])
        normalize_document_payload(document)
        discarded_node_ids = self._discard_legacy_node_codex_state(document)
        self._log_discarded_legacy_node_codex_state(
            project,
            document_name,
            discarded_node_ids,
            source="save",
        )
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            document_json = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
            connection.execute(
                """
                INSERT INTO documents(name, document_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET
                  document_json = excluded.document_json,
                  updated_at = excluded.updated_at
                """,
                (document_name, document_json, now),
            )
            connection.execute("DELETE FROM powans WHERE document_name = ?", (document_name,))
            connection.execute("DELETE FROM powan_edges WHERE document_name = ?", (document_name,))
            for index, node in enumerate(document.get("nodes") or []):
                self.write_powan_row(connection, document_name, node, now)
                parent_id = node.get("parent")
                if parent_id:
                    connection.execute(
                        """
                        INSERT OR REPLACE INTO powan_edges(document_name, parent_id, child_id, sort_order)
                        VALUES (?, ?, ?, ?)
                        """,
                        (document_name, str(parent_id), str(node.get("id")), index),
                    )
            for key, value in (document.get("canvas") or {}).items():
                connection.execute(
                    """
                    INSERT INTO project_settings(key, value_json, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                      value_json = excluded.value_json,
                      updated_at = excluded.updated_at
                    """,
                    (f"{document_name}:canvas:{key}", json.dumps(value, ensure_ascii=False, separators=(",", ":")), now),
                )
        if write_export:
            self._write_document_export(project, document_name, document)
            self._commit_semantic_history(project, document_name, document)
        self.log_event(
            "info",
            "powan-db-save-document",
            {
                "message": f"document saved to DB: {document_name}, {len(document.get('nodes') or [])} nodes",
                "project": self.safe_project_name(project),
                "file": document_name,
                "nodeCount": len(document.get("nodes") or []),
                "console": True,
            },
        )

    def write_powan_row(self, connection: sqlite3.Connection, document_name: str, node: dict[str, Any], now: str) -> None:
        node_id = str(node.get("id") or "")
        if not node_id:
            return
        connection.execute(
            """
            INSERT INTO powans(
              document_name, id, title, body, code, code_language, parent_id,
              style_json, layout_json, nested_layout_json, raw_json, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                document_name,
                node_id,
                str(node.get("title") or ""),
                str(node.get("body") or ""),
                str(node.get("code") or ""),
                node.get("codeLanguage"),
                node.get("parent"),
                json.dumps(node.get("style") or {}, ensure_ascii=False, separators=(",", ":")),
                json.dumps(node.get("layout") or {}, ensure_ascii=False, separators=(",", ":")),
                json.dumps(node.get("nestedLayoutByParent") or {}, ensure_ascii=False, separators=(",", ":")),
                json.dumps(node, ensure_ascii=False, separators=(",", ":")),
                now,
            ),
        )

    def active_conversation_id(self, project: str, document_name: str, powan_id: str) -> int:
        self.ensure_project(project)
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT id FROM conversations
                WHERE document_name = ? AND powan_id = ? AND active = 1
                ORDER BY id DESC LIMIT 1
                """,
                (document_name, powan_id),
            ).fetchone()
            if row:
                return int(row["id"])
            cursor = connection.execute(
                """
                INSERT INTO conversations(document_name, powan_id, title, active, created_at, updated_at)
                VALUES (?, ?, '', 1, ?, ?)
                """,
                (document_name, powan_id, now, now),
            )
            conversation_id = int(cursor.lastrowid)
        self.log_event("info", "powan-db-create-conversation", {"project": self.safe_project_name(project), "file": document_name, "nodeId": powan_id, "conversationId": conversation_id})
        return conversation_id

    def active_conversation(self, project: str, document_name: str, powan_id: str) -> dict[str, Any]:
        conversation_id = self.active_conversation_id(project, document_name, powan_id)
        document_name = self.safe_powan_name(document_name)
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT id, document_name, powan_id, title, codex_thread_id, active, created_at, updated_at
                FROM conversations
                WHERE id = ?
                """,
                (conversation_id,),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        return {
            "id": int(row["id"]),
            "documentName": row["document_name"],
            "powanId": row["powan_id"],
            "title": row["title"],
            "codexThreadId": row["codex_thread_id"],
            "active": int(row["active"]),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def list_conversation_sessions(self, project: str, document_name: str, powan_id: str) -> dict[str, Any]:
        self.active_conversation_id(project, document_name, powan_id)
        document_name = self.safe_powan_name(document_name)
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT
                  c.id,
                  c.document_name,
                  c.powan_id,
                  c.title,
                  c.codex_thread_id,
                  c.active,
                  c.created_at,
                  c.updated_at,
                  COUNT(m.id) AS message_count
                FROM conversations c
                LEFT JOIN conversation_messages m ON m.conversation_id = c.id
                WHERE c.document_name = ? AND c.powan_id = ?
                GROUP BY c.id
                ORDER BY c.active DESC, c.updated_at DESC, c.id DESC
                """,
                (document_name, powan_id),
            ).fetchall()
        sessions = [
            {
                "id": int(row["id"]),
                "documentName": row["document_name"],
                "powanId": row["powan_id"],
                "title": row["title"],
                "codexThreadId": row["codex_thread_id"],
                "active": int(row["active"]),
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "messageCount": int(row["message_count"]),
            }
            for row in rows
        ]
        active = next((session for session in sessions if session["active"]), None)
        return {
            "activeConversationId": active["id"] if active else None,
            "sessions": sessions,
        }

    def list_document_conversation_sessions(self, project: str, document_name: str) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        self.ensure_project(project)
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT
                  c.id,
                  c.document_name,
                  c.powan_id,
                  c.title,
                  c.codex_thread_id,
                  c.active,
                  c.created_at,
                  c.updated_at,
                  p.title AS powan_title,
                  p.body AS powan_body,
                  p.raw_json AS powan_raw_json,
                  COUNT(m.id) AS message_count,
                  (
                    SELECT text FROM conversation_messages first_user
                    WHERE first_user.conversation_id = c.id AND first_user.role = 'user'
                    ORDER BY first_user.id ASC
                    LIMIT 1
                  ) AS first_user_text,
                  (
                    SELECT text FROM conversation_messages last_message
                    WHERE last_message.conversation_id = c.id
                    ORDER BY last_message.id DESC
                    LIMIT 1
                  ) AS last_message_text
                FROM conversations c
                LEFT JOIN conversation_messages m ON m.conversation_id = c.id
                LEFT JOIN powans p ON p.document_name = c.document_name AND p.id = c.powan_id
                WHERE c.document_name = ?
                GROUP BY c.id
                HAVING message_count > 0
                ORDER BY c.updated_at DESC, c.id DESC
                """,
                (document_name,),
            ).fetchall()
        sessions = []
        for row in rows:
            raw_node = self.parse_json_object(str(row["powan_raw_json"] or "{}"))
            sessions.append(
                {
                    "id": int(row["id"]),
                    "documentName": row["document_name"],
                    "powanId": row["powan_id"],
                    "title": row["title"],
                    "codexThreadId": row["codex_thread_id"],
                    "active": int(row["active"]),
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                    "messageCount": int(row["message_count"]),
                    "firstUserText": row["first_user_text"] or "",
                    "lastMessageText": row["last_message_text"] or "",
                    "powanTitle": row["powan_title"] or "",
                    "powanBody": row["powan_body"] or "",
                    "powanArchived": bool(raw_node.get("archived")),
                    "powanRowExists": bool(row["powan_raw_json"]),
                }
            )
        return {
            "sessions": sessions,
        }

    def conversation_restore_source(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        self.ensure_project(project)
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT
                  c.id,
                  c.document_name,
                  c.powan_id,
                  c.title,
                  c.codex_thread_id,
                  c.active,
                  c.created_at,
                  c.updated_at,
                  p.title AS powan_title,
                  p.body AS powan_body,
                  p.raw_json AS powan_raw_json,
                  COUNT(m.id) AS message_count,
                  (
                    SELECT text FROM conversation_messages first_user
                    WHERE first_user.conversation_id = c.id AND first_user.role = 'user'
                    ORDER BY first_user.id ASC
                    LIMIT 1
                  ) AS first_user_text,
                  (
                    SELECT text FROM conversation_messages last_message
                    WHERE last_message.conversation_id = c.id
                    ORDER BY last_message.id DESC
                    LIMIT 1
                  ) AS last_message_text
                FROM conversations c
                LEFT JOIN conversation_messages m ON m.conversation_id = c.id
                LEFT JOIN powans p ON p.document_name = c.document_name AND p.id = c.powan_id
                WHERE c.id = ? AND c.document_name = ? AND c.powan_id = ?
                GROUP BY c.id
                """,
                (int(conversation_id), document_name, str(powan_id)),
            ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Conversation not found")
        raw_node = self.parse_json_object(str(row["powan_raw_json"] or "{}"))
        return {
            "conversation": {
                "id": int(row["id"]),
                "documentName": row["document_name"],
                "powanId": row["powan_id"],
                "title": row["title"],
                "codexThreadId": row["codex_thread_id"],
                "active": int(row["active"]),
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
                "messageCount": int(row["message_count"]),
                "firstUserText": row["first_user_text"] or "",
                "lastMessageText": row["last_message_text"] or "",
            },
            "node": raw_node,
            "powanTitle": row["powan_title"] or "",
            "powanBody": row["powan_body"] or "",
            "powanRowExists": bool(row["powan_raw_json"]),
        }

    def upsert_bulk_command_session(
        self,
        project: str,
        document_name: str,
        session_id: str,
        target_ids: list[Any],
        target_names: list[Any],
        messages: list[Any],
        created_at: str = "",
        updated_at: str = "",
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        clean_id = session_id.strip()
        if not clean_id:
            raise HTTPException(status_code=400, detail="Bulk session id is required")
        now = datetime.now().isoformat(timespec="milliseconds")
        clean_targets = {
            "targetIds": [str(value) for value in target_ids[:200]],
            "targetNames": [str(value) for value in target_names[:200]],
        }
        clean_messages = []
        for message in messages[:400]:
            if not isinstance(message, dict):
                continue
            role = str(message.get("role") or "system")
            text = str(message.get("text") or "")
            if role not in {"user", "assistant", "system", "ai"}:
                role = "system"
            clean_messages.append(
                {
                    "role": "assistant" if role == "ai" else role,
                    "text": text,
                    "createdAt": str(message.get("createdAt") or updated_at or created_at or now),
                }
            )
        with self.session(project) as connection:
            existing = connection.execute(
                """
                SELECT created_at FROM bulk_command_sessions
                WHERE document_name = ? AND id = ?
                """,
                (document_name, clean_id),
            ).fetchone()
            final_created_at = str(existing["created_at"]) if existing else (created_at or now)
            final_updated_at = updated_at or now
            connection.execute(
                """
                INSERT INTO bulk_command_sessions(
                  id, document_name, target_json, message_json, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_name, id) DO UPDATE SET
                  target_json = excluded.target_json,
                  message_json = excluded.message_json,
                  updated_at = excluded.updated_at
                """,
                (
                    clean_id,
                    document_name,
                    json.dumps(clean_targets, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(clean_messages, ensure_ascii=False, separators=(",", ":")),
                    final_created_at,
                    final_updated_at,
                ),
            )
        return {
            "id": clean_id,
            "documentName": document_name,
            "targetIds": clean_targets["targetIds"],
            "targetNames": clean_targets["targetNames"],
            "messages": clean_messages,
            "createdAt": final_created_at,
            "updatedAt": final_updated_at,
        }

    def list_bulk_command_sessions(self, project: str, document_name: str) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        self.ensure_project(project)
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT id, document_name, target_json, message_json, created_at, updated_at
                FROM bulk_command_sessions
                WHERE document_name = ?
                ORDER BY updated_at DESC, created_at DESC
                """,
                (document_name,),
            ).fetchall()
            action_rows = connection.execute(
                """
                SELECT id, document_name, powan_id, status, request_json, response_json, error_text, created_at
                FROM api_action_logs
                WHERE document_name = ? AND action = 'command-children'
                ORDER BY id DESC
                LIMIT 300
                """,
                (document_name,),
            ).fetchall()
        sessions = []
        session_ids: set[str] = set()
        for row in rows:
            try:
                targets = json.loads(str(row["target_json"] or "{}"))
            except json.JSONDecodeError:
                targets = {}
            try:
                messages = json.loads(str(row["message_json"] or "[]"))
            except json.JSONDecodeError:
                messages = []
            sessions.append(
                {
                    "id": row["id"],
                    "documentName": row["document_name"],
                    "targetIds": targets.get("targetIds") if isinstance(targets, dict) else [],
                    "targetNames": targets.get("targetNames") if isinstance(targets, dict) else [],
                    "messages": messages if isinstance(messages, list) else [],
                    "createdAt": row["created_at"],
                    "updatedAt": row["updated_at"],
                }
            )
            session_ids.add(str(row["id"]))
        for row in action_rows:
            legacy_id = f"legacy-action-{int(row['id'])}"
            if legacy_id in session_ids:
                continue
            try:
                request_payload = json.loads(str(row["request_json"] or "{}"))
            except json.JSONDecodeError:
                request_payload = {}
            try:
                response_payload = json.loads(str(row["response_json"] or "{}"))
            except json.JSONDecodeError:
                response_payload = {}
            linked_session_id = str(request_payload.get("bulkHistoryId") or "") if isinstance(request_payload, dict) else ""
            if linked_session_id and linked_session_id in session_ids:
                continue
            instructions = request_payload.get("instructions") if isinstance(request_payload, dict) else []
            results = response_payload.get("results") if isinstance(response_payload, dict) else []
            target_ids: list[str] = []
            target_names: list[str] = []
            if isinstance(results, list) and results:
                for result in results[:200]:
                    if not isinstance(result, dict):
                        continue
                    node_id = str(result.get("nodeId") or "")
                    if node_id:
                        target_ids.append(node_id)
                    target_names.append(str(result.get("meaning") or node_id or "名前のないポワン"))
            elif isinstance(instructions, list):
                for item in instructions[:200]:
                    if not isinstance(item, dict):
                        continue
                    node_id = str(item.get("childId") or "")
                    if node_id:
                        target_ids.append(node_id)
                    target_names.append(str(item.get("title") or item.get("body") or node_id or "名前のないポワン"))
            common_instruction = str(request_payload.get("instruction") or "") if isinstance(request_payload, dict) else ""
            first_instruction = ""
            if isinstance(instructions, list):
                first_instruction = next(
                    (
                        str(item.get("instruction") or "")
                        for item in instructions
                        if isinstance(item, dict) and str(item.get("instruction") or "").strip()
                    ),
                    "",
                )
            sent_text = common_instruction.strip() or first_instruction.strip() or "一括送信"
            result_lines: list[str] = []
            if isinstance(results, list):
                for result in results[:80]:
                    if not isinstance(result, dict):
                        continue
                    name = str(result.get("meaning") or result.get("nodeId") or "名前のないポワン")
                    status = str(result.get("status") or row["status"] or "")
                    assistant = result.get("assistantMessage") if isinstance(result.get("assistantMessage"), dict) else {}
                    reply = " ".join(str(assistant.get("text") or result.get("error") or "").split())
                    preview = reply[:80]
                    result_lines.append(f"{name}: {status}" + (f" / {preview}" if preview else ""))
            messages = [
                {"role": "user", "text": sent_text, "createdAt": row["created_at"]},
            ]
            result_text = "\n".join(result_lines).strip()
            if result_text:
                messages.append(
                    {
                        "role": "system",
                        "text": f"送信完了: {len(result_lines)}件\n{result_text}",
                        "createdAt": row["created_at"],
                    }
                )
            elif row["error_text"]:
                messages.append(
                    {
                        "role": "system",
                        "text": f"一括送信エラー: {row['error_text']}",
                        "createdAt": row["created_at"],
                    }
                )
            sessions.append(
                {
                    "id": legacy_id,
                    "documentName": row["document_name"],
                    "targetIds": target_ids,
                    "targetNames": target_names,
                    "messages": messages,
                    "createdAt": row["created_at"],
                    "updatedAt": row["created_at"],
                }
            )
        sessions.sort(key=lambda item: str(item.get("updatedAt") or item.get("createdAt") or ""), reverse=True)
        return {"sessions": sessions}

    def start_new_conversation(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        title: str = "",
        summary_text: str = "",
    ) -> dict[str, Any]:
        self.ensure_project(project)
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        clean_title = title.strip()
        clean_summary = summary_text.strip()
        summary_message_id: int | None = None
        summary_message_text = f"これまでの会話の要約:\n{clean_summary}" if clean_summary else ""
        with self.session(project) as connection:
            connection.execute(
                """
                UPDATE conversations
                SET active = 0, updated_at = ?
                WHERE document_name = ? AND powan_id = ? AND active = 1
                """,
                (now, document_name, powan_id),
            )
            cursor = connection.execute(
                """
                INSERT INTO conversations(document_name, powan_id, title, active, created_at, updated_at)
                VALUES (?, ?, ?, 1, ?, ?)
                """,
                (document_name, powan_id, clean_title, now, now),
            )
            conversation_id = int(cursor.lastrowid)
            if clean_summary:
                cursor = connection.execute(
                    """
                    INSERT INTO conversation_messages(conversation_id, role, text, created_at)
                    VALUES (?, 'system', ?, ?)
                    """,
                    (conversation_id, summary_message_text, now),
                )
                summary_message_id = int(cursor.lastrowid)
        if summary_message_id is not None:
            self._notify_conversation_message(
                project,
                document_name,
                powan_id,
                {
                    "id": summary_message_id,
                    "conversationId": int(conversation_id),
                    "role": "system",
                    "text": summary_message_text,
                    "createdAt": now,
                },
            )
        self.log_event(
            "info",
            "powan-db-start-new-conversation",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "nodeId": powan_id,
                "conversationId": conversation_id,
                "hasSummary": bool(clean_summary),
            },
        )
        return self.active_conversation(project, document_name, powan_id)

    def activate_conversation(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int,
    ) -> dict[str, Any]:
        self.ensure_project(project)
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            target = connection.execute(
                """
                SELECT id FROM conversations
                WHERE id = ? AND document_name = ? AND powan_id = ?
                """,
                (int(conversation_id), document_name, powan_id),
            ).fetchone()
            if target is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            connection.execute(
                """
                UPDATE conversations
                SET active = 0, updated_at = ?
                WHERE document_name = ? AND powan_id = ? AND active = 1
                """,
                (now, document_name, powan_id),
            )
            connection.execute(
                """
                UPDATE conversations
                SET active = 1, updated_at = ?
                WHERE id = ?
                """,
                (now, int(conversation_id)),
            )
        self.log_event(
            "info",
            "powan-db-activate-conversation",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "nodeId": powan_id,
                "conversationId": int(conversation_id),
            },
        )
        return self.active_conversation(project, document_name, powan_id)

    def set_conversation_codex_thread_id(self, project: str, conversation_id: int, thread_id: str) -> None:
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            connection.execute(
                "UPDATE conversations SET codex_thread_id = ?, updated_at = ? WHERE id = ?",
                (thread_id, now, conversation_id),
            )
        self.log_event(
            "info",
            "powan-db-set-codex-thread",
            {"project": self.safe_project_name(project), "conversationId": conversation_id, "threadId": thread_id},
        )

    def replace_conversation_codex_thread_id(
        self,
        project: str,
        conversation_id: int,
        source_thread_id: str,
        replacement_thread_id: str,
    ) -> bool:
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            cursor = connection.execute(
                """
                UPDATE conversations
                SET codex_thread_id = ?, updated_at = ?
                WHERE id = ? AND COALESCE(codex_thread_id, '') = ?
                """,
                (replacement_thread_id, now, int(conversation_id), source_thread_id),
            )
            replaced = int(cursor.rowcount or 0) == 1
        self.log_event(
            "info" if replaced else "warn",
            "powan-db-replace-codex-thread" if replaced else "powan-db-replace-codex-thread-conflict",
            {
                "project": self.safe_project_name(project),
                "conversationId": int(conversation_id),
                "sourceThreadId": source_thread_id,
                "threadId": replacement_thread_id,
                "replaced": replaced,
            },
        )
        return replaced

    def list_conversation_messages(self, project: str, document_name: str, powan_id: str) -> dict[str, Any]:
        conversation_id = self.active_conversation_id(project, document_name, powan_id)
        return self.conversation_messages_by_id(project, document_name, powan_id, conversation_id)

    def _conversation_message_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        metadata: dict[str, Any] = {}
        if "metadata_json" in row.keys():
            metadata = self.parse_json_object(str(row["metadata_json"] or "{}"))
        return {
            "id": int(row["id"]),
            "role": row["role"],
            "text": row["text"],
            "source": str(row["source"] or "") if "source" in row.keys() else "",
            "kind": str(row["kind"] or "") if "kind" in row.keys() else "",
            "runId": int(row["run_id"]) if "run_id" in row.keys() and row["run_id"] is not None else None,
            "metadata": metadata,
            "createdAt": row["created_at"],
        }

    def conversation_message_for_run_kind(
        self,
        project: str,
        run_id: int,
        kind: str,
    ) -> dict[str, Any] | None:
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT id, role, text, source, kind, run_id, metadata_json, created_at
                FROM conversation_messages
                WHERE run_id = ? AND kind = ?
                ORDER BY id DESC LIMIT 1
                """,
                (int(run_id), str(kind or "").strip()),
            ).fetchone()
        return self._conversation_message_payload(row) if row is not None else None

    def powan_conversation_snapshot(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        *,
        message_limit: int = 5,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        limit = max(0, min(int(message_limit), 50))
        with self.session(project) as connection:
            conversation = connection.execute(
                """
                SELECT id, document_name, powan_id, title, codex_thread_id, active, created_at, updated_at
                FROM conversations
                WHERE document_name = ? AND powan_id = ?
                ORDER BY active DESC, updated_at DESC, id DESC
                LIMIT 1
                """,
                (document_name, powan_id),
            ).fetchone()
            messages: list[sqlite3.Row] = []
            if conversation is not None and limit:
                messages = connection.execute(
                    """
                    SELECT id, role, text, source, kind, run_id, metadata_json, created_at
                    FROM conversation_messages
                    WHERE conversation_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (int(conversation["id"]), limit),
                ).fetchall()
        conversation_id = int(conversation["id"]) if conversation is not None else None
        return {
            "conversation": (
                {
                    "id": conversation_id,
                    "documentName": conversation["document_name"],
                    "powanId": conversation["powan_id"],
                    "title": conversation["title"],
                    "codexThreadId": conversation["codex_thread_id"],
                    "active": int(conversation["active"]),
                    "createdAt": conversation["created_at"],
                    "updatedAt": conversation["updated_at"],
                }
                if conversation is not None
                else None
            ),
            "messages": [self._conversation_message_payload(row) for row in reversed(messages)],
            "activeRun": self.active_agent_run(project, document_name, powan_id, conversation_id),
        }

    def conversation_messages_by_id(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int,
        *,
        limit: int | None = None,
        before_message_id: int | None = None,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        with self.session(project) as connection:
            conversation = connection.execute(
                """
                SELECT id, document_name, powan_id, title, codex_thread_id, active, created_at, updated_at
                FROM conversations
                WHERE id = ? AND document_name = ? AND powan_id = ?
                """,
                (conversation_id, document_name, powan_id),
            ).fetchone()
            if conversation is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            total_message_count = int(
                connection.execute(
                    "SELECT COUNT(*) FROM conversation_messages WHERE conversation_id = ?",
                    (conversation_id,),
                ).fetchone()[0]
            )
            clean_limit = None if limit is None else max(1, min(int(limit), 500))
            clean_before = int(before_message_id) if before_message_id is not None else None
            if clean_limit is None:
                rows = connection.execute(
                    """
                    SELECT id, role, text, source, kind, run_id, metadata_json, created_at
                    FROM conversation_messages
                    WHERE conversation_id = ?
                    ORDER BY id
                    """,
                    (conversation_id,),
                ).fetchall()
            else:
                before_filter = ""
                parameters: list[Any] = [conversation_id]
                if clean_before is not None:
                    before_filter = "AND id < ?"
                    parameters.append(clean_before)
                parameters.append(clean_limit)
                rows = connection.execute(
                    f"""
                    SELECT id, role, text, source, kind, run_id, metadata_json, created_at
                    FROM conversation_messages
                    WHERE conversation_id = ?
                    {before_filter}
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    parameters,
                ).fetchall()
                rows = list(reversed(rows))
            oldest_message_id = int(rows[0]["id"]) if rows else None
            if clean_limit is None:
                has_older_messages = False
            elif oldest_message_id is None:
                has_older_messages = False
            else:
                has_older_messages = bool(
                    connection.execute(
                        "SELECT 1 FROM conversation_messages WHERE conversation_id = ? AND id < ? LIMIT 1",
                        (conversation_id, oldest_message_id),
                    ).fetchone()
                )
        return {
            "conversationId": conversation_id,
            "conversation": {
                "id": int(conversation["id"]),
                "documentName": conversation["document_name"],
                "powanId": conversation["powan_id"],
                "title": conversation["title"],
                "codexThreadId": conversation["codex_thread_id"],
                "active": int(conversation["active"]),
                "createdAt": conversation["created_at"],
                "updatedAt": conversation["updated_at"],
            },
            "messages": [self._conversation_message_payload(row) for row in rows],
            "messageCount": total_message_count,
            "oldestMessageId": oldest_message_id,
            "hasOlderMessages": has_older_messages,
            "activeRun": self.active_agent_run(project, document_name, powan_id, conversation_id),
        }

    def _agent_run_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        prompt_payload: dict[str, Any] = {}
        try:
            prompt_payload = json.loads(row["prompt_json"] or "{}")
        except (TypeError, json.JSONDecodeError):
            prompt_payload = {}
        runtime_payload = (
            prompt_payload.get("runtime")
            if isinstance(prompt_payload.get("runtime"), dict)
            else {}
        )
        payload = {
            "id": int(row["id"]),
            "conversationId": int(row["conversation_id"]) if row["conversation_id"] is not None else None,
            "powanId": row["powan_id"],
            "status": row["status"],
            "pid": int(row["pid"]) if "pid" in row.keys() and row["pid"] is not None else None,
            "threadId": prompt_payload.get("threadId") or runtime_payload.get("threadId") or "",
            "source": prompt_payload.get("source") or "",
            "codexModel": prompt_payload.get("codexModel") or "",
            "codexReasoningEffort": prompt_payload.get("codexReasoningEffort") or "",
            "userText": prompt_payload.get("userText") or "",
            "delegatedTaskId": prompt_payload.get("delegatedTaskId") or "",
            "commandChildren": (
                prompt_payload.get("commandChildren")
                if isinstance(prompt_payload.get("commandChildren"), dict)
                else None
            ),
            "earlyCompleted": bool(prompt_payload.get("earlyCompleted") or runtime_payload.get("earlyCompleted")),
            "earlyCompleteReason": prompt_payload.get("earlyCompleteReason") or runtime_payload.get("earlyCompleteReason") or "",
            "runtime": runtime_payload,
            "terminalEvent": (
                str(row["terminal_event"] or "")
                if "terminal_event" in row.keys()
                else str((prompt_payload.get("runtime") or {}).get("terminalEvent") or "")
            ),
            "terminalAt": row["terminal_at"] if "terminal_at" in row.keys() else None,
            "outputPath": str(row["output_path"] or "") if "output_path" in row.keys() else "",
            "outputState": str(row["output_state"] or "") if "output_state" in row.keys() else "",
            "processCreationMarker": (
                str(row["process_creation_marker"] or "") if "process_creation_marker" in row.keys() else ""
            ),
            "heartbeatAt": row["heartbeat_at"] if "heartbeat_at" in row.keys() else None,
            "stalledAt": row["stalled_at"] if "stalled_at" in row.keys() else None,
            "statusReason": str(row["status_reason"] or "") if "status_reason" in row.keys() else "",
            "displayPolicy": (
                str(row["display_policy"] or "publish")
                if "display_policy" in row.keys()
                else str(prompt_payload.get("displayPolicy") or runtime_payload.get("displayPolicy") or "publish")
            ),
            "stateRevision": (
                int(row["state_revision"] or 0) if "state_revision" in row.keys() else 0
            ),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }
        if "document_name" in row.keys():
            payload["documentName"] = row["document_name"] or self.default_file
        if "output_text" in row.keys():
            payload["outputText"] = row["output_text"] or ""
        if "error_text" in row.keys():
            payload["errorText"] = row["error_text"] or ""
        return payload

    def _codex_run_attempt_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        recovery_fingerprint = self.parse_json_object(
            str(row["recovery_fingerprint_json"] or "{}")
        )
        process_running = row["process_running"]
        return {
            "runId": int(row["run_id"]),
            "attemptNo": int(row["attempt_no"]),
            "attemptState": str(row["attempt_state"] or ""),
            "threadId": str(row["thread_id"] or ""),
            "resumed": bool(row["resumed"]),
            "pid": int(row["pid"]) if row["pid"] is not None else None,
            "processCreationMarker": str(row["process_creation_marker"] or ""),
            "processRunning": bool(process_running) if process_running is not None else None,
            "terminalCandidateEvent": str(row["terminal_candidate_event"] or ""),
            "terminalCandidateAt": row["terminal_candidate_at"],
            "terminalDisposition": str(row["terminal_disposition"] or ""),
            "recoveryFingerprint": recovery_fingerprint,
            "lastSource": str(row["last_source"] or ""),
            "startedAt": row["started_at"],
            "finishedAt": row["finished_at"],
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def get_codex_run_attempt(
        self,
        project: str,
        run_id: int,
        attempt_no: int,
    ) -> dict[str, Any] | None:
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT run_id, attempt_no, attempt_state, thread_id, resumed, pid,
                       process_creation_marker, process_running,
                       terminal_candidate_event, terminal_candidate_at,
                       terminal_disposition, recovery_fingerprint_json, last_source,
                       started_at, finished_at, created_at, updated_at
                FROM codex_run_attempts
                WHERE run_id = ? AND attempt_no = ?
                """,
                (int(run_id), int(attempt_no)),
            ).fetchone()
        return self._codex_run_attempt_payload(row) if row is not None else None

    def list_codex_run_attempts(self, project: str, run_id: int) -> list[dict[str, Any]]:
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT run_id, attempt_no, attempt_state, thread_id, resumed, pid,
                       process_creation_marker, process_running,
                       terminal_candidate_event, terminal_candidate_at,
                       terminal_disposition, recovery_fingerprint_json, last_source,
                       started_at, finished_at, created_at, updated_at
                FROM codex_run_attempts
                WHERE run_id = ?
                ORDER BY attempt_no
                """,
                (int(run_id),),
            ).fetchall()
        return [self._codex_run_attempt_payload(row) for row in rows]

    def _codex_transition_summary(
        self,
        run_row: sqlite3.Row,
        attempt_row: sqlite3.Row | None,
        attempt_no: int,
    ) -> dict[str, Any]:
        attempt_pid = attempt_row["pid"] if attempt_row is not None else None
        run_pid = run_row["pid"] if "pid" in run_row.keys() else None
        process_running = attempt_row["process_running"] if attempt_row is not None else None
        return {
            "status": str(run_row["status"] or ""),
            "revision": int(run_row["state_revision"] or 0),
            "attempt": int(attempt_no),
            "pid": int(attempt_pid if attempt_pid is not None else run_pid)
            if attempt_pid is not None or run_pid is not None
            else None,
            "processRunning": bool(process_running) if process_running is not None else None,
            "terminal": str(run_row["terminal_event"] or ""),
            "attemptTerminal": (
                str(attempt_row["terminal_candidate_event"] or "")
                if attempt_row is not None
                else ""
            ),
        }

    def _codex_transition_result(
        self,
        *,
        applied: bool,
        reason: str,
        run_row: sqlite3.Row,
        attempt_row: sqlite3.Row | None,
        attempt_no: int,
        before: dict[str, Any],
    ) -> dict[str, Any]:
        after = self._codex_transition_summary(run_row, attempt_row, attempt_no)
        return {
            "applied": bool(applied),
            "reason": str(reason or ""),
            "runId": int(run_row["id"]),
            "attemptNo": int(attempt_no),
            "revision": int(run_row["state_revision"] or 0),
            "before": before,
            "after": after,
            "run": self._agent_run_payload(run_row),
            "attempt": (
                self._codex_run_attempt_payload(attempt_row)
                if attempt_row is not None
                else None
            ),
        }

    def apply_codex_state_transition(
        self,
        project: str,
        run_id: int,
        *,
        expected_revision: int,
        source: str,
        attempt_no: int,
        status: str | None = None,
        attempt_state: str | None = None,
        thread_id: Any = _CODEX_FIELD_UNSET,
        resumed: Any = _CODEX_FIELD_UNSET,
        pid: Any = _CODEX_FIELD_UNSET,
        process_creation_marker: Any = _CODEX_FIELD_UNSET,
        process_running: Any = _CODEX_FIELD_UNSET,
        heartbeat_at: Any = _CODEX_FIELD_UNSET,
        stalled_at: Any = _CODEX_FIELD_UNSET,
        status_reason: Any = _CODEX_FIELD_UNSET,
        output_path: Any = _CODEX_FIELD_UNSET,
        output_state: Any = _CODEX_FIELD_UNSET,
        output_text: Any = _CODEX_FIELD_UNSET,
        error_text: Any = _CODEX_FIELD_UNSET,
        display_policy: Any = _CODEX_FIELD_UNSET,
        prompt_updates: dict[str, Any] | None = None,
        runtime_updates: dict[str, Any] | None = None,
        terminal_event: str | None = None,
        terminal_at: str | None = None,
        terminal_payload: Any = _CODEX_FIELD_UNSET,
        terminal_candidate_event: str | None = None,
        terminal_candidate_at: str | None = None,
        terminal_disposition: str | None = None,
        recovery_fingerprint: Any = _CODEX_FIELD_UNSET,
        attempt_started_at: str | None = None,
        attempt_finished_at: Any = _CODEX_FIELD_UNSET,
    ) -> dict[str, Any]:
        """Atomically record one lifecycle transition and its attempt evidence.

        This is the single CAS boundary for the run coordinator.  The legacy
        public lifecycle helpers below remain API-compatible, but delegate all
        agent_runs state mutations to this method.
        """
        safe_project = self.safe_project_name(project)
        clean_source = str(source or "").strip()
        if not clean_source:
            raise ValueError("Codex state transition source is required")
        clean_attempt_no = int(attempt_no)
        if clean_attempt_no < 1:
            raise ValueError("Codex run attempt number must be positive")
        clean_expected_revision = int(expected_revision)
        if clean_expected_revision < 0:
            raise ValueError("Codex state revision must not be negative")
        clean_status = str(status or "").strip().lower() or None
        clean_attempt_state = str(attempt_state or "").strip().lower() or None
        clean_terminal_event = str(terminal_event or "").strip() or None
        clean_candidate_event = str(terminal_candidate_event or "").strip() or None
        if clean_terminal_event is not None and clean_terminal_event not in _CODEX_TERMINAL_EVENTS:
            raise ValueError(f"invalid terminal event: {clean_terminal_event}")
        if clean_candidate_event is not None and clean_candidate_event not in _CODEX_TERMINAL_EVENTS:
            raise ValueError(f"invalid terminal candidate event: {clean_candidate_event}")
        clean_display_policy = display_policy
        if display_policy is not _CODEX_FIELD_UNSET:
            clean_display_policy = str(display_policy or "publish").strip().lower()
            if clean_display_policy not in _CODEX_DISPLAY_POLICIES:
                raise ValueError(f"invalid Codex display policy: {clean_display_policy}")
        if runtime_updates is not None and not isinstance(runtime_updates, dict):
            raise ValueError("runtime_updates must be an object")
        if prompt_updates is not None and not isinstance(prompt_updates, dict):
            raise ValueError("prompt_updates must be an object")
        if terminal_payload is not _CODEX_FIELD_UNSET and not isinstance(terminal_payload, dict):
            raise ValueError("terminal_payload must be an object")
        if recovery_fingerprint is not _CODEX_FIELD_UNSET and not isinstance(recovery_fingerprint, dict):
            raise ValueError("recovery_fingerprint must be an object")

        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(safe_project) as connection:
            connection.execute("BEGIN IMMEDIATE")
            result = self._apply_codex_state_transition_in_connection(
                connection,
                run_id=int(run_id),
                expected_revision=clean_expected_revision,
                source=clean_source,
                attempt_no=clean_attempt_no,
                status=clean_status,
                attempt_state=clean_attempt_state,
                thread_id=thread_id,
                resumed=resumed,
                pid=pid,
                process_creation_marker=process_creation_marker,
                process_running=process_running,
                heartbeat_at=heartbeat_at,
                stalled_at=stalled_at,
                status_reason=status_reason,
                output_path=output_path,
                output_state=output_state,
                output_text=output_text,
                error_text=error_text,
                display_policy=clean_display_policy,
                prompt_updates=prompt_updates,
                runtime_updates=runtime_updates,
                terminal_event=clean_terminal_event,
                terminal_at=terminal_at,
                terminal_payload=terminal_payload,
                terminal_candidate_event=clean_candidate_event,
                terminal_candidate_at=terminal_candidate_at,
                terminal_disposition=terminal_disposition,
                recovery_fingerprint=recovery_fingerprint,
                attempt_started_at=attempt_started_at,
                attempt_finished_at=attempt_finished_at,
                now=now,
            )

        after = result["after"]
        idempotent_replay = str(result.get("reason") or "") == "idempotent_terminal_replay"
        self.log_event(
            "info" if result["applied"] or idempotent_replay else "warn",
            "powan-db-codex-state-transition",
            {
                "project": safe_project,
                "runId": int(run_id),
                "attempt": clean_attempt_no,
                "source": clean_source,
                "applied": bool(result["applied"]),
                "idempotent": idempotent_replay,
                "reason": str(result["reason"] or ""),
                "revision": int(result["revision"]),
                "before": result["before"],
                "after": after,
                "processPid": after["pid"],
                "processRunning": after["processRunning"],
                "terminal": after["terminal"],
            },
        )
        return result

    def _apply_codex_state_transition_in_connection(
        self,
        connection: sqlite3.Connection,
        *,
        run_id: int,
        expected_revision: int,
        source: str,
        attempt_no: int,
        status: str | None,
        attempt_state: str | None,
        thread_id: Any,
        resumed: Any,
        pid: Any,
        process_creation_marker: Any,
        process_running: Any,
        heartbeat_at: Any,
        stalled_at: Any,
        status_reason: Any,
        output_path: Any,
        output_state: Any,
        output_text: Any,
        error_text: Any,
        display_policy: Any,
        prompt_updates: dict[str, Any] | None,
        runtime_updates: dict[str, Any] | None,
        terminal_event: str | None,
        terminal_at: str | None,
        terminal_payload: Any,
        terminal_candidate_event: str | None,
        terminal_candidate_at: str | None,
        terminal_disposition: str | None,
        recovery_fingerprint: Any,
        attempt_started_at: str | None,
        attempt_finished_at: Any,
        now: str,
    ) -> dict[str, Any]:
        run_row = connection.execute(
            """
            SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                   ar.prompt_json, ar.output_text, ar.error_text,
                   ar.terminal_event, ar.terminal_at, ar.output_path,
                   ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                   ar.stalled_at, ar.status_reason, ar.display_policy, ar.state_revision,
                   ar.created_at, ar.updated_at, c.document_name
            FROM agent_runs ar
            LEFT JOIN conversations c ON c.id = ar.conversation_id
            WHERE ar.id = ?
            """,
            (run_id,),
        ).fetchone()
        if run_row is None:
            raise HTTPException(status_code=404, detail="Agent run not found")
        attempt_row = connection.execute(
            """
            SELECT run_id, attempt_no, attempt_state, thread_id, resumed, pid,
                   process_creation_marker, process_running,
                   terminal_candidate_event, terminal_candidate_at,
                   terminal_disposition, recovery_fingerprint_json, last_source,
                   started_at, finished_at, created_at, updated_at
            FROM codex_run_attempts
            WHERE run_id = ? AND attempt_no = ?
            """,
            (run_id, attempt_no),
        ).fetchone()
        terminal_event_row = connection.execute(
            """
            SELECT event_kind, event_at, output_path, output_state, payload_json,
                   projection_revision, report_revision, display_policy,
                   display_state, display_message_id
            FROM agent_run_events
            WHERE run_id = ? AND event_key = 'terminal'
            """,
            (run_id,),
        ).fetchone()
        before = self._codex_transition_summary(run_row, attempt_row, attempt_no)

        def rejected(reason: str) -> dict[str, Any]:
            return self._codex_transition_result(
                applied=False,
                reason=reason,
                run_row=run_row,
                attempt_row=attempt_row,
                attempt_no=attempt_no,
                before=before,
            )

        current_revision = int(run_row["state_revision"] or 0)
        if current_revision != expected_revision:
            return rejected("revision_conflict")

        stored_display_policy = str(run_row["display_policy"] or "publish").strip().lower()
        if stored_display_policy not in _CODEX_DISPLAY_POLICIES:
            stored_display_policy = "publish"
        effective_display_policy = (
            str(display_policy or "publish").strip().lower()
            if display_policy is not _CODEX_FIELD_UNSET
            else stored_display_policy
        )

        current_status = str(run_row["status"] or "").strip().lower()
        target_status = status or current_status
        if target_status not in _CODEX_RUN_STATES:
            return rejected("invalid_target_state")
        allowed_transitions = _CODEX_STATE_TRANSITIONS.get(current_status)
        if allowed_transitions is None or target_status not in allowed_transitions:
            return rejected("invalid_state_transition")

        run_terminal = str(run_row["terminal_event"] or "").strip()
        event_terminal = (
            str(terminal_event_row["event_kind"] or "").strip()
            if terminal_event_row is not None
            else ""
        )
        if run_terminal and event_terminal and run_terminal != event_terminal:
            return rejected("stored_terminal_conflict")
        existing_terminal = run_terminal or event_terminal
        if terminal_event is not None and existing_terminal and terminal_event != existing_terminal:
            return rejected("terminal_conflict")
        effective_terminal = existing_terminal or str(terminal_event or "")
        if effective_terminal:
            terminal_status = _CODEX_TERMINAL_EVENTS.get(effective_terminal)
            if terminal_status is None:
                return rejected("invalid_existing_terminal")
            if target_status not in {"finalizing", terminal_status}:
                return rejected("terminal_state_conflict")

        effective_candidate = terminal_candidate_event or terminal_event
        existing_candidate = (
            str(attempt_row["terminal_candidate_event"] or "").strip()
            if attempt_row is not None
            else ""
        )
        if effective_candidate and existing_candidate and effective_candidate != existing_candidate:
            return rejected("attempt_terminal_conflict")
        clean_disposition = str(terminal_disposition or "").strip()
        if not clean_disposition and terminal_event is not None:
            clean_disposition = "committed"
        if not clean_disposition and attempt_row is not None:
            clean_disposition = str(attempt_row["terminal_disposition"] or "")

        if attempt_row is not None:
            identity_locked = bool(
                str(attempt_row["thread_id"] or "").strip()
                or attempt_row["pid"] is not None
                or str(attempt_row["terminal_candidate_event"] or "").strip()
            )
            if (
                thread_id is not _CODEX_FIELD_UNSET
                and str(attempt_row["thread_id"] or "").strip()
                and str(thread_id or "").strip() != str(attempt_row["thread_id"] or "").strip()
            ):
                return rejected("attempt_thread_conflict")
            if resumed is not _CODEX_FIELD_UNSET and identity_locked:
                if bool(resumed) != bool(attempt_row["resumed"]):
                    return rejected("attempt_resume_conflict")
            if pid is not _CODEX_FIELD_UNSET and pid is not None and attempt_row["pid"] is not None:
                if int(pid) != int(attempt_row["pid"]):
                    return rejected("attempt_pid_conflict")
            if (
                process_creation_marker is not _CODEX_FIELD_UNSET
                and str(attempt_row["process_creation_marker"] or "").strip()
                and str(process_creation_marker or "").strip()
                != str(attempt_row["process_creation_marker"] or "").strip()
            ):
                return rejected("attempt_process_marker_conflict")
            if attempt_finished_at is not _CODEX_FIELD_UNSET and attempt_row["finished_at"]:
                if str(attempt_finished_at or "") != str(attempt_row["finished_at"] or ""):
                    return rejected("attempt_finished_at_conflict")

        current_attempt_state = (
            str(attempt_row["attempt_state"] or "starting").strip().lower()
            if attempt_row is not None
            else "starting"
        )
        target_attempt_state = attempt_state or target_status
        if target_attempt_state not in _CODEX_RUN_STATES:
            return rejected("invalid_attempt_state")
        allowed_attempt_transitions = _CODEX_STATE_TRANSITIONS.get(current_attempt_state)
        if allowed_attempt_transitions is None or target_attempt_state not in allowed_attempt_transitions:
            return rejected("invalid_attempt_state_transition")

        stored_prompt_payload = self.parse_json_object(str(run_row["prompt_json"] or "{}"))
        prompt_payload = {**stored_prompt_payload, **(prompt_updates or {})}
        if display_policy is not _CODEX_FIELD_UNSET:
            prompt_payload["displayPolicy"] = effective_display_policy
        runtime = prompt_payload.get("runtime") if isinstance(prompt_payload.get("runtime"), dict) else {}
        next_runtime = {**runtime, **(runtime_updates or {})}
        committed_terminal_at = str(
            run_row["terminal_at"]
            or (terminal_event_row["event_at"] if terminal_event_row is not None else "")
            or terminal_at
            or now
        )
        if effective_terminal and not run_terminal:
            next_runtime["terminalEvent"] = effective_terminal
            next_runtime["terminalEventAt"] = committed_terminal_at
        if output_path is not _CODEX_FIELD_UNSET:
            next_runtime["outputPath"] = str(output_path or "")
        if process_creation_marker is not _CODEX_FIELD_UNSET:
            next_runtime["processCreationMarker"] = str(process_creation_marker or "")
        if heartbeat_at is not _CODEX_FIELD_UNSET:
            next_runtime["heartbeatAt"] = heartbeat_at
        if next_runtime != runtime:
            prompt_payload["runtime"] = next_runtime
        prompt_changed = prompt_payload != stored_prompt_payload

        run_updates: dict[str, Any] = {"status": target_status}
        optional_run_fields = {
            "pid": pid,
            "process_creation_marker": process_creation_marker,
            "heartbeat_at": heartbeat_at,
            "stalled_at": stalled_at,
            "status_reason": status_reason,
            "output_path": output_path,
            "output_state": output_state,
            "output_text": output_text,
            "error_text": error_text,
            "display_policy": display_policy,
        }
        for column, value in optional_run_fields.items():
            if value is not _CODEX_FIELD_UNSET:
                run_updates[column] = value
        if prompt_changed:
            run_updates["prompt_json"] = json.dumps(
                prompt_payload,
                ensure_ascii=False,
                separators=(",", ":"),
            )
        if effective_terminal and not run_terminal:
            run_updates["terminal_event"] = effective_terminal
            run_updates["terminal_at"] = committed_terminal_at
        if target_status in _CODEX_TERMINAL_STATES:
            run_updates["stalled_at"] = None

        candidate_event = existing_candidate or str(effective_candidate or "")
        candidate_at = (
            attempt_row["terminal_candidate_at"]
            if attempt_row is not None and attempt_row["terminal_candidate_at"]
            else (str(terminal_candidate_at or terminal_at or now) if candidate_event else None)
        )
        finished_value = attempt_finished_at
        if finished_value is _CODEX_FIELD_UNSET and candidate_event:
            finished_value = candidate_at

        def same_text(left: Any, right: Any) -> bool:
            return str(left or "") == str(right or "")

        def same_int(left: Any, right: Any) -> bool:
            if left is None or right is None:
                return left is None and right is None
            try:
                return int(left) == int(right)
            except (TypeError, ValueError):
                return left == right

        run_semantic_changed = False
        for column, value in run_updates.items():
            if column == "prompt_json":
                # This column is added only when the parsed prompt/runtime
                # object changed, so textual JSON formatting is irrelevant.
                run_semantic_changed = True
                break
            if column == "pid":
                matches = same_int(run_row[column], value)
            else:
                matches = same_text(run_row[column], value)
            if not matches:
                run_semantic_changed = True
                break

        attempt_semantic_changed = attempt_row is None
        if attempt_row is not None:
            if not same_text(attempt_row["attempt_state"], target_attempt_state):
                attempt_semantic_changed = True
            optional_attempt_values = {
                "thread_id": thread_id,
                "resumed": (
                    int(bool(resumed))
                    if resumed is not _CODEX_FIELD_UNSET
                    else _CODEX_FIELD_UNSET
                ),
                "pid": pid,
                "process_creation_marker": process_creation_marker,
                "process_running": (
                    int(bool(process_running))
                    if process_running is not _CODEX_FIELD_UNSET
                    else _CODEX_FIELD_UNSET
                ),
                "finished_at": finished_value,
            }
            for column, value in optional_attempt_values.items():
                if value is _CODEX_FIELD_UNSET:
                    continue
                if column in {"pid", "resumed"}:
                    matches = same_int(attempt_row[column], value)
                elif column == "process_running":
                    matches = (
                        attempt_row[column] is None and value is None
                    ) or (
                        attempt_row[column] is not None
                        and value is not None
                        and bool(attempt_row[column]) == bool(value)
                    )
                else:
                    matches = same_text(attempt_row[column], value)
                if not matches:
                    attempt_semantic_changed = True
                    break
            if recovery_fingerprint is not _CODEX_FIELD_UNSET:
                stored_fingerprint = self.parse_json_object(
                    str(attempt_row["recovery_fingerprint_json"] or "{}")
                )
                if stored_fingerprint != recovery_fingerprint:
                    attempt_semantic_changed = True
            if candidate_event and not existing_candidate:
                attempt_semantic_changed = True
            if clean_disposition and not same_text(
                attempt_row["terminal_disposition"], clean_disposition
            ):
                attempt_semantic_changed = True

        event_semantic_changed = bool(effective_terminal and terminal_event_row is None)
        if effective_terminal and terminal_event_row is not None:
            effective_output_path = (
                str(output_path or "")
                if output_path is not _CODEX_FIELD_UNSET
                else str(run_row["output_path"] or "")
            )
            effective_output_state = (
                str(output_state or "")
                if output_state is not _CODEX_FIELD_UNSET
                else str(run_row["output_state"] or "")
            )
            if output_path is not _CODEX_FIELD_UNSET and not same_text(
                terminal_event_row["output_path"], effective_output_path
            ):
                event_semantic_changed = True
            if output_state is not _CODEX_FIELD_UNSET and not same_text(
                terminal_event_row["output_state"], effective_output_state
            ):
                event_semantic_changed = True
            if terminal_payload is not _CODEX_FIELD_UNSET:
                stored_event_payload = self.parse_json_object(
                    str(terminal_event_row["payload_json"] or "{}")
                )
                metadata_keys = {
                    "source",
                    "attemptNo",
                    "stateRevision",
                    "terminalDisposition",
                }
                if any(
                    key not in metadata_keys and stored_event_payload.get(key) != value
                    for key, value in terminal_payload.items()
                ):
                    event_semantic_changed = True
            display_state = str(terminal_event_row["display_state"] or "")
            if display_state != "ready":
                if not same_text(
                    terminal_event_row["display_policy"], effective_display_policy
                ):
                    event_semantic_changed = True
                if effective_display_policy == "suppress":
                    if display_state != "suppressed" or terminal_event_row["display_message_id"] is not None:
                        event_semantic_changed = True
                elif display_state in {"", "suppressed"}:
                    event_semantic_changed = True

        same_terminal_replay = bool(
            terminal_event is not None
            and attempt_row is not None
            and run_terminal == terminal_event
            and event_terminal == terminal_event
        )
        if (
            same_terminal_replay
            and not run_semantic_changed
            and not attempt_semantic_changed
            and not event_semantic_changed
        ):
            # The exact committed terminal observation has already crossed
            # the first-terminal boundary.  Source/updated_at and generated
            # event metadata are deliberately not rewritten: a retry must not
            # advance the revision or recreate projection/report/display debt.
            return rejected("idempotent_terminal_replay")

        run_updates["updated_at"] = now

        assignments = [f"{column} = ?" for column in run_updates]
        values = list(run_updates.values())
        cursor = connection.execute(
            f"""
            UPDATE agent_runs
            SET {', '.join(assignments)}, state_revision = state_revision + 1
            WHERE id = ? AND state_revision = ?
            """,
            (*values, run_id, expected_revision),
        )
        if int(cursor.rowcount or 0) != 1:
            refreshed = connection.execute(
                """
                SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                       ar.prompt_json, ar.output_text, ar.error_text,
                       ar.terminal_event, ar.terminal_at, ar.output_path,
                       ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                       ar.stalled_at, ar.status_reason, ar.display_policy, ar.state_revision,
                       ar.created_at, ar.updated_at, c.document_name
                FROM agent_runs ar
                LEFT JOIN conversations c ON c.id = ar.conversation_id
                WHERE ar.id = ?
                """,
                (run_id,),
            ).fetchone()
            if refreshed is None:
                raise HTTPException(status_code=404, detail="Agent run not found")
            return self._codex_transition_result(
                applied=False,
                reason="revision_conflict",
                run_row=refreshed,
                attempt_row=attempt_row,
                attempt_no=attempt_no,
                before=before,
            )

        if effective_terminal:
            effective_output_path = (
                str(output_path or "")
                if output_path is not _CODEX_FIELD_UNSET
                else str(run_row["output_path"] or "")
            )
            effective_output_state = (
                str(output_state or "")
                if output_state is not _CODEX_FIELD_UNSET
                else str(run_row["output_state"] or "")
            )
            if terminal_event_row is None:
                connection.execute(
                    """
                    INSERT INTO agent_run_events(
                      run_id, event_key, event_kind, event_at, output_path,
                      output_state, payload_json, projection_revision,
                      report_revision, display_policy, display_state,
                      created_at, updated_at
                    ) VALUES (?, 'terminal', ?, ?, ?, ?, ?, 0, 0, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        effective_terminal,
                        committed_terminal_at,
                        effective_output_path,
                        effective_output_state,
                        json.dumps(
                            {
                                **(
                                    terminal_payload
                                    if terminal_payload is not _CODEX_FIELD_UNSET
                                    else {}
                                ),
                                "source": source,
                                "attemptNo": attempt_no,
                                "stateRevision": expected_revision + 1,
                                "terminalDisposition": clean_disposition,
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        effective_display_policy,
                        "suppressed" if effective_display_policy == "suppress" else "pending",
                        now,
                        now,
                    ),
                )
            else:
                event_updates: dict[str, Any] = {"updated_at": now}
                if output_path is not _CODEX_FIELD_UNSET:
                    event_updates["output_path"] = effective_output_path
                if output_state is not _CODEX_FIELD_UNSET:
                    event_updates["output_state"] = effective_output_state
                stored_event_payload = self.parse_json_object(
                    str(terminal_event_row["payload_json"] or "{}")
                )
                event_updates["payload_json"] = json.dumps(
                    {
                        **stored_event_payload,
                        **(
                            terminal_payload
                            if terminal_payload is not _CODEX_FIELD_UNSET
                            else {}
                        ),
                        "source": source,
                        "attemptNo": attempt_no,
                        "stateRevision": expected_revision + 1,
                        "terminalDisposition": clean_disposition,
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                if str(terminal_event_row["display_state"] or "") != "ready":
                    event_updates["display_policy"] = effective_display_policy
                    if effective_display_policy == "suppress":
                        event_updates["display_state"] = "suppressed"
                        event_updates["display_message_id"] = None
                    elif str(terminal_event_row["display_state"] or "") in {"", "suppressed"}:
                        event_updates["display_state"] = "pending"
                event_assignments = [f"{column} = ?" for column in event_updates]
                connection.execute(
                    f"""
                    UPDATE agent_run_events
                    SET {', '.join(event_assignments)}
                    WHERE run_id = ? AND event_key = 'terminal'
                    """,
                    (*event_updates.values(), run_id),
                )

        if attempt_row is None:
            attempt_pid = (
                int(pid)
                if pid is not _CODEX_FIELD_UNSET and pid is not None
                else (int(run_row["pid"]) if run_row["pid"] is not None else None)
            )
            attempt_marker = (
                str(process_creation_marker or "")
                if process_creation_marker is not _CODEX_FIELD_UNSET
                else str(run_row["process_creation_marker"] or "")
            )
            connection.execute(
                """
                INSERT INTO codex_run_attempts(
                  run_id, attempt_no, attempt_state, thread_id, resumed, pid,
                  process_creation_marker, process_running,
                  terminal_candidate_event, terminal_candidate_at,
                  terminal_disposition, recovery_fingerprint_json, last_source,
                  started_at, finished_at, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    attempt_no,
                    target_attempt_state,
                    str(thread_id or "") if thread_id is not _CODEX_FIELD_UNSET else "",
                    int(bool(resumed)) if resumed is not _CODEX_FIELD_UNSET else 0,
                    attempt_pid,
                    attempt_marker,
                    int(bool(process_running)) if process_running is not _CODEX_FIELD_UNSET else None,
                    candidate_event,
                    candidate_at,
                    clean_disposition,
                    json.dumps(
                        recovery_fingerprint if recovery_fingerprint is not _CODEX_FIELD_UNSET else {},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    source,
                    str(attempt_started_at or now),
                    None if finished_value is _CODEX_FIELD_UNSET else finished_value,
                    now,
                    now,
                ),
            )
        else:
            attempt_updates: dict[str, Any] = {
                "attempt_state": target_attempt_state,
                "last_source": source,
                "updated_at": now,
            }
            optional_attempt_fields = {
                "thread_id": thread_id,
                "resumed": int(bool(resumed)) if resumed is not _CODEX_FIELD_UNSET else _CODEX_FIELD_UNSET,
                "pid": pid,
                "process_creation_marker": process_creation_marker,
                "process_running": (
                    int(bool(process_running))
                    if process_running is not _CODEX_FIELD_UNSET
                    else _CODEX_FIELD_UNSET
                ),
                "recovery_fingerprint_json": (
                    json.dumps(recovery_fingerprint, ensure_ascii=False, separators=(",", ":"))
                    if recovery_fingerprint is not _CODEX_FIELD_UNSET
                    else _CODEX_FIELD_UNSET
                ),
                "finished_at": finished_value,
            }
            for column, value in optional_attempt_fields.items():
                if value is not _CODEX_FIELD_UNSET:
                    attempt_updates[column] = value
            if candidate_event and not existing_candidate:
                attempt_updates["terminal_candidate_event"] = candidate_event
                attempt_updates["terminal_candidate_at"] = candidate_at
            if clean_disposition:
                attempt_updates["terminal_disposition"] = clean_disposition
            attempt_assignments = [f"{column} = ?" for column in attempt_updates]
            connection.execute(
                f"""
                UPDATE codex_run_attempts
                SET {', '.join(attempt_assignments)}
                WHERE run_id = ? AND attempt_no = ?
                """,
                (*attempt_updates.values(), run_id, attempt_no),
            )

        updated_run = connection.execute(
            """
            SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                   ar.prompt_json, ar.output_text, ar.error_text,
                   ar.terminal_event, ar.terminal_at, ar.output_path,
                   ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                   ar.stalled_at, ar.status_reason, ar.display_policy, ar.state_revision,
                   ar.created_at, ar.updated_at, c.document_name
            FROM agent_runs ar
            LEFT JOIN conversations c ON c.id = ar.conversation_id
            WHERE ar.id = ?
            """,
            (run_id,),
        ).fetchone()
        updated_attempt = connection.execute(
            """
            SELECT run_id, attempt_no, attempt_state, thread_id, resumed, pid,
                   process_creation_marker, process_running,
                   terminal_candidate_event, terminal_candidate_at,
                   terminal_disposition, recovery_fingerprint_json, last_source,
                   started_at, finished_at, created_at, updated_at
            FROM codex_run_attempts
            WHERE run_id = ? AND attempt_no = ?
            """,
            (run_id, attempt_no),
        ).fetchone()
        if updated_run is None or updated_attempt is None:
            raise RuntimeError("Codex state transition committed without a readable snapshot")
        return self._codex_transition_result(
            applied=True,
            reason="applied",
            run_row=updated_run,
            attempt_row=updated_attempt,
            attempt_no=attempt_no,
            before=before,
        )

    def list_active_conversations(self, project: str, document_name: str) -> dict[str, dict[str, Any]]:
        document_name = self.safe_powan_name(document_name)
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT id, document_name, powan_id, title, codex_thread_id, active, created_at, updated_at
                FROM conversations
                WHERE document_name = ? AND active = 1
                ORDER BY updated_at DESC, id DESC
                """,
                (document_name,),
            ).fetchall()
        return {
            str(row["powan_id"]): {
                "id": int(row["id"]),
                "documentName": row["document_name"],
                "powanId": row["powan_id"],
                "title": row["title"],
                "codexThreadId": row["codex_thread_id"],
                "active": int(row["active"]),
                "createdAt": row["created_at"],
                "updatedAt": row["updated_at"],
            }
            for row in rows
        }

    def active_agent_run(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int | None = None,
    ) -> dict[str, Any] | None:
        document_name = self.safe_powan_name(document_name)
        parameters: list[Any] = [document_name, powan_id]
        conversation_filter = ""
        if conversation_id is not None:
            conversation_filter = "AND ar.conversation_id = ?"
            parameters.append(int(conversation_id))
        with self.session(project) as connection:
            row = connection.execute(
                f"""
                SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                       ar.prompt_json, ar.terminal_event, ar.terminal_at, ar.output_path,
                       ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                       ar.stalled_at, ar.status_reason, ar.state_revision,
                       ar.created_at, ar.updated_at
                FROM agent_runs ar
                JOIN conversations c ON c.id = ar.conversation_id
                WHERE c.document_name = ?
                  AND ar.powan_id = ?
                  AND ar.status IN ('starting', 'running', 'retrying', 'recovery', 'finalizing', 'stalled')
                  {conversation_filter}
                ORDER BY ar.updated_at DESC, ar.id DESC
                LIMIT 1
                """,
                parameters,
            ).fetchone()
        return self._agent_run_payload(row) if row else None

    def list_running_agent_runs(self, project: str, document_name: str) -> list[dict[str, Any]]:
        document_name = self.safe_powan_name(document_name)
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                       ar.prompt_json, ar.terminal_event, ar.terminal_at, ar.output_path,
                       ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                       ar.stalled_at, ar.status_reason, ar.state_revision,
                       ar.created_at, ar.updated_at
                FROM agent_runs ar
                JOIN conversations c ON c.id = ar.conversation_id
                WHERE c.document_name = ?
                  AND ar.status IN ('starting', 'running', 'retrying', 'recovery', 'finalizing', 'stalled')
                ORDER BY ar.updated_at DESC, ar.id DESC
                """,
                (document_name,),
            ).fetchall()
        return [self._agent_run_payload(row) for row in rows]

    def get_agent_run(self, project: str, run_id: int) -> dict[str, Any] | None:
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                       ar.prompt_json, ar.output_text, ar.error_text,
                       ar.terminal_event, ar.terminal_at, ar.output_path,
                       ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                       ar.stalled_at, ar.status_reason, ar.state_revision,
                       ar.created_at, ar.updated_at, c.document_name
                FROM agent_runs ar
                LEFT JOIN conversations c ON c.id = ar.conversation_id
                WHERE ar.id = ?
                """,
                (int(run_id),),
            ).fetchone()
        return self._agent_run_payload(row) if row else None

    def list_agent_runs(
        self,
        project: str,
        document_name: str,
        *,
        status: str = "",
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        document_name = self.safe_powan_name(document_name)
        clean_status = str(status or "").strip().lower()
        allowed_statuses = set(_CODEX_RUN_STATES)
        if clean_status and clean_status not in allowed_statuses:
            raise HTTPException(status_code=400, detail="Invalid run status")
        safe_limit = max(1, min(int(limit or 100), 500))
        status_filter = "AND ar.status = ?" if clean_status else ""
        parameters: list[Any] = [document_name]
        if clean_status:
            parameters.append(clean_status)
        parameters.append(safe_limit)
        with self.session(project) as connection:
            rows = connection.execute(
                f"""
                SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                       ar.prompt_json, ar.output_text, ar.error_text,
                       ar.terminal_event, ar.terminal_at, ar.output_path,
                       ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                       ar.stalled_at, ar.status_reason, ar.state_revision,
                       ar.created_at, ar.updated_at, c.document_name
                FROM agent_runs ar
                JOIN conversations c ON c.id = ar.conversation_id
                WHERE c.document_name = ?
                  {status_filter}
                ORDER BY ar.updated_at DESC, ar.id DESC
                LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._agent_run_payload(row) for row in rows]

    def list_project_agent_runs(self, project: str, *, limit: int = 5000) -> list[dict[str, Any]]:
        """Return runs from every document in a project for global management views."""
        safe_limit = max(1, min(int(limit or 5000), 20000))
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                       ar.prompt_json, ar.output_text, ar.error_text,
                       ar.terminal_event, ar.terminal_at, ar.output_path,
                       ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                       ar.stalled_at, ar.status_reason, ar.state_revision,
                       ar.created_at, ar.updated_at, c.document_name
                FROM agent_runs ar
                LEFT JOIN conversations c ON c.id = ar.conversation_id
                ORDER BY ar.updated_at DESC, ar.id DESC
                LIMIT ?
                """,
                (safe_limit,),
            ).fetchall()
        return [self._agent_run_payload(row) for row in rows]

    def child_return_run_for_dispatch(
        self,
        project: str,
        document_name: str,
        *,
        parent_id: str,
        conversation_id: int,
        dispatch_session_id: str,
    ) -> dict[str, Any] | None:
        """Resolve the parent continuation run through its durable pending message."""
        document_name = self.safe_powan_name(document_name)
        pending_message_ids: set[int] = set()
        with self.session(project) as connection:
            pending_rows = connection.execute(
                """
                SELECT message_id, payload_json
                FROM pending_codex_messages
                WHERE document_name = ? AND powan_id = ? AND conversation_id = ?
                  AND source IN ('command-child-return', 'agent-command-child-return')
                """,
                (document_name, parent_id, int(conversation_id)),
            ).fetchall()
            for pending_row in pending_rows:
                try:
                    payload = json.loads(str(pending_row["payload_json"] or "{}"))
                except (TypeError, json.JSONDecodeError):
                    continue
                command_children = payload.get("commandChildren") if isinstance(payload.get("commandChildren"), dict) else {}
                if str(command_children.get("dispatchSessionId") or "") != dispatch_session_id:
                    continue
                if pending_row["message_id"] is not None:
                    pending_message_ids.add(int(pending_row["message_id"]))
            if not pending_message_ids:
                return None
            run_rows = connection.execute(
                """
                SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                       ar.prompt_json, ar.output_text, ar.error_text,
                       ar.terminal_event, ar.terminal_at, ar.output_path,
                       ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                       ar.stalled_at, ar.status_reason, ar.state_revision,
                       ar.created_at, ar.updated_at, c.document_name
                FROM agent_runs ar
                JOIN conversations c ON c.id = ar.conversation_id
                WHERE c.document_name = ? AND ar.powan_id = ? AND ar.conversation_id = ?
                ORDER BY ar.id DESC
                """,
                (document_name, parent_id, int(conversation_id)),
            ).fetchall()
        for run_row in run_rows:
            try:
                prompt = json.loads(str(run_row["prompt_json"] or "{}"))
            except (TypeError, json.JSONDecodeError):
                continue
            command_children = prompt.get("commandChildren") if isinstance(prompt.get("commandChildren"), dict) else {}
            prompt_message_ids = {
                int(message_id)
                for message_id in command_children.get("pendingMessageIds") or []
                if message_id is not None
            }
            if pending_message_ids.intersection(prompt_message_ids):
                return self._agent_run_payload(run_row)
        return None

    def append_conversation_message(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        role: str,
        text: str,
        *,
        source: str = "",
        kind: str = "",
        run_id: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        conversation_id = self.active_conversation_id(project, document_name, powan_id)
        return self.append_conversation_message_to_conversation(
            project,
            document_name,
            powan_id,
            conversation_id,
            role,
            text,
            source=source,
            kind=kind,
            run_id=run_id,
            metadata=metadata,
        )

    def append_conversation_message_to_conversation(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int,
        role: str,
        text: str,
        *,
        notify: bool = True,
        source: str = "",
        kind: str = "",
        run_id: int | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        clean_role = role.strip().lower()
        if clean_role not in {"user", "assistant", "system"}:
            raise HTTPException(status_code=400, detail="Invalid message role")
        clean_text = text.strip()
        if not clean_text:
            raise HTTPException(status_code=400, detail="Message text is required")
        now = datetime.now().isoformat(timespec="milliseconds")
        clean_source = str(source or "").strip()
        clean_kind = str(kind or "").strip()
        clean_metadata = metadata if isinstance(metadata, dict) else {}
        metadata_json = json.dumps(clean_metadata, ensure_ascii=False, separators=(",", ":"))
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT id FROM conversations
                WHERE id = ? AND document_name = ? AND powan_id = ?
                """,
                (int(conversation_id), document_name, powan_id),
            ).fetchone()
            if row is None:
                raise HTTPException(status_code=404, detail="Conversation not found")
            cursor = connection.execute(
                """
                INSERT INTO conversation_messages(
                  conversation_id, role, text, source, kind, run_id, metadata_json, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(conversation_id),
                    clean_role,
                    clean_text,
                    clean_source,
                    clean_kind,
                    int(run_id) if run_id is not None else None,
                    metadata_json,
                    now,
                ),
            )
            connection.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?",
                (now, int(conversation_id)),
            )
            message_id = int(cursor.lastrowid)
        message = {
            "id": message_id,
            "conversationId": int(conversation_id),
            "role": clean_role,
            "text": clean_text,
            "source": clean_source,
            "kind": clean_kind,
            "runId": int(run_id) if run_id is not None else None,
            "metadata": clean_metadata,
            "createdAt": now,
        }
        if notify:
            self._notify_conversation_message(project, document_name, powan_id, message)
        self.log_event(
            "info",
            "powan-db-append-conversation-message",
            {
                "project": self.safe_project_name(project),
                "file": self.safe_powan_name(document_name),
                "nodeId": powan_id,
                "conversationId": int(conversation_id),
                "messageId": message_id,
                "role": clean_role,
                "source": clean_source,
                "kind": clean_kind,
                "runId": int(run_id) if run_id is not None else None,
                "length": len(clean_text),
            },
        )
        return message

    def queue_pending_codex_message(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int,
        message_id: int,
        *,
        source: str = "",
        sender_id: str | None = None,
        sender_label: str = "",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        payload_json = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":"))
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT id FROM pending_codex_messages
                WHERE document_name = ? AND message_id = ?
                """,
                (document_name, int(message_id)),
            ).fetchone()
            if row is not None:
                pending_id = int(row["id"])
            else:
                cursor = connection.execute(
                    """
                    INSERT INTO pending_codex_messages(
                      document_name, powan_id, conversation_id, message_id,
                      source, sender_id, sender_label, payload_json,
                      status, created_at, updated_at
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)
                    """,
                    (
                        document_name,
                        powan_id,
                        int(conversation_id),
                        int(message_id),
                        source,
                        sender_id,
                        sender_label,
                        payload_json,
                        now,
                        now,
                    ),
                )
                pending_id = int(cursor.lastrowid)
        self.log_event(
            "info",
            "powan-db-pending-codex-message-queued",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "nodeId": powan_id,
                "conversationId": int(conversation_id),
                "messageId": int(message_id),
                "pendingId": pending_id,
                "source": source,
            },
        )
        return {
            "id": pending_id,
            "documentName": document_name,
            "powanId": powan_id,
            "conversationId": int(conversation_id),
            "messageId": int(message_id),
            "source": source,
            "status": "pending",
            "createdAt": now,
        }

    def claim_pending_codex_messages(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT
                  p.id, p.document_name, p.powan_id, p.conversation_id,
                  p.message_id, p.source, p.sender_id, p.sender_label,
                  p.payload_json, p.created_at,
                  m.role, m.text, m.created_at AS message_created_at
                FROM pending_codex_messages p
                JOIN conversation_messages m ON m.id = p.message_id
                WHERE p.document_name = ?
                  AND p.powan_id = ?
                  AND p.status IN ('pending', 'claimed')
                ORDER BY p.id
                LIMIT ?
                """,
                (document_name, powan_id, int(limit)),
            ).fetchall()
            ids = [int(row["id"]) for row in rows]
            if ids:
                placeholders = ",".join("?" for _ in ids)
                connection.execute(
                    f"""
                    UPDATE pending_codex_messages
                    SET status = 'claimed',
                        claimed_at = COALESCE(claimed_at, ?),
                        updated_at = ?
                    WHERE id IN ({placeholders})
                    """,
                    (now, now, *ids),
                )
        claimed: list[dict[str, Any]] = []
        for row in rows:
            payload: dict[str, Any] = {}
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                payload = {}
            claimed.append(
                {
                    "id": int(row["id"]),
                    "documentName": row["document_name"],
                    "powanId": row["powan_id"],
                    "conversationId": int(row["conversation_id"]),
                    "messageId": int(row["message_id"]),
                    "source": row["source"],
                    "senderId": row["sender_id"],
                    "senderLabel": row["sender_label"],
                    "payload": payload,
                    "role": row["role"],
                    "text": row["text"],
                    "createdAt": row["created_at"],
                    "messageCreatedAt": row["message_created_at"],
                }
            )
        if claimed:
            self.log_event(
                "info",
                "powan-db-pending-codex-messages-claimed",
                {
                    "project": self.safe_project_name(project),
                    "file": document_name,
                    "nodeId": powan_id,
                    "count": len(claimed),
                    "ids": [item["id"] for item in claimed],
                },
            )
        return claimed

    def list_pending_codex_message_targets(
        self,
        project: str | None = None,
        document_name: str | None = None,
    ) -> list[dict[str, Any]]:
        projects = [self.safe_project_name(project)] if project else [
            path.name
            for path in self.work_root.iterdir()
            if path.is_dir() and (path / "powan.db").is_file()
        ]
        targets: list[dict[str, Any]] = []
        document_filter = ""
        parameters: list[Any] = []
        if document_name is not None:
            document_filter = "AND document_name = ?"
            parameters.append(self.safe_powan_name(document_name))
        for project_name in projects:
            try:
                with self.session(project_name) as connection:
                    rows = connection.execute(
                        f"""
                        SELECT document_name, powan_id, COUNT(*) AS count
                        FROM pending_codex_messages
                        WHERE status IN ('pending', 'claimed')
                          {document_filter}
                        GROUP BY document_name, powan_id
                        ORDER BY document_name, powan_id
                        """,
                        parameters,
                    ).fetchall()
            except sqlite3.DatabaseError as exc:
                self.log_event(
                    "error",
                    "powan-db-list-pending-codex-targets-project-failed",
                    {
                        "project": project_name,
                        "error": repr(exc),
                    },
                )
                continue
            for row in rows:
                targets.append(
                    {
                        "project": project_name,
                        "documentName": row["document_name"],
                        "powanId": row["powan_id"],
                        "count": int(row["count"]),
                    }
                )
        return targets

    def finish_pending_codex_messages(
        self,
        project: str,
        pending_ids: list[int],
        status: str,
        *,
        error_text: str = "",
    ) -> int:
        ids = list(dict.fromkeys(int(item) for item in pending_ids if item is not None))
        if not ids:
            return 0
        clean_status = status if status in {"processed", "pending", "failed"} else "processed"
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            placeholders = ",".join("?" for _ in ids)
            if clean_status == "pending":
                cursor = connection.execute(
                    f"""
                    UPDATE pending_codex_messages
                    SET status = 'pending',
                        error_text = ?,
                        claimed_at = NULL,
                        updated_at = ?
                    WHERE id IN ({placeholders})
                      AND status = 'claimed'
                    """,
                    (error_text, now, *ids),
                )
            else:
                cursor = connection.execute(
                    f"""
                    UPDATE pending_codex_messages
                    SET status = ?,
                        error_text = ?,
                        processed_at = ?,
                        updated_at = ?
                    WHERE id IN ({placeholders})
                      AND status = 'claimed'
                    """,
                    (clean_status, error_text, now, now, *ids),
                )
            updated_count = max(0, int(cursor.rowcount or 0))
        skipped_count = max(0, len(ids) - updated_count)
        self.log_event(
            "warn" if skipped_count else ("info" if clean_status != "failed" else "error"),
            "powan-db-pending-codex-messages-finished",
            {
                "project": self.safe_project_name(project),
                "ids": ids,
                "status": clean_status,
                "expectedStatus": "claimed",
                "requestedCount": len(ids),
                "updatedCount": updated_count,
                "skippedCount": skipped_count,
                "error": error_text[:240] if error_text else "",
            },
        )
        return updated_count

    def cancel_pending_codex_messages(self, project: str, document_name: str, reason: str) -> int:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            cursor = connection.execute(
                """
                UPDATE pending_codex_messages
                SET status = 'cancelled',
                    error_text = ?,
                    processed_at = COALESCE(processed_at, ?),
                    updated_at = ?
                WHERE document_name = ?
                  AND status IN ('pending', 'claimed')
                """,
                (reason, now, now, document_name),
            )
            count = int(cursor.rowcount or 0)
        if count:
            self.log_event(
                "info",
                "powan-db-pending-codex-messages-cancelled",
                {
                    "project": self.safe_project_name(project),
                    "file": document_name,
                    "count": count,
                    "reason": reason,
                },
            )
        return count

    def record_agent_run(
        self,
        project: str,
        conversation_id: int,
        powan_id: str,
        status: str,
        prompt_payload: dict[str, Any],
        output_text: str = "",
        error_text: str = "",
    ) -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="milliseconds")
        display_policy = str(prompt_payload.get("displayPolicy") or "publish").strip().lower()
        if display_policy not in _CODEX_DISPLAY_POLICIES:
            raise ValueError(f"invalid Codex display policy: {display_policy}")
        with self.session(project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO agent_runs(
                  conversation_id, powan_id, status, prompt_json, output_text,
                  error_text, display_policy, created_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    powan_id,
                    status,
                    json.dumps(prompt_payload, ensure_ascii=False, separators=(",", ":")),
                    output_text,
                    error_text,
                    display_policy,
                    now,
                    now,
                ),
            )
            run_id = int(cursor.lastrowid)
        self.log_event(
            "info" if status == "completed" else "error",
            "powan-db-record-agent-run",
            {
                "project": self.safe_project_name(project),
                "conversationId": conversation_id,
                "runId": run_id,
                "nodeId": powan_id,
                "status": status,
                "outputLength": len(output_text),
                "errorLength": len(error_text),
            },
        )
        return {
            "id": run_id,
            "conversationId": conversation_id,
            "powanId": powan_id,
            "status": status,
            "createdAt": now,
        }

    def start_agent_run(
        self,
        project: str,
        conversation_id: int,
        powan_id: str,
        prompt_payload: dict[str, Any],
    ) -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="milliseconds")
        display_policy = str(prompt_payload.get("displayPolicy") or "publish").strip().lower()
        if display_policy not in _CODEX_DISPLAY_POLICIES:
            raise ValueError(f"invalid Codex display policy: {display_policy}")
        with self.session(project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO agent_runs(
                  conversation_id, powan_id, status, prompt_json, output_text,
                  error_text, display_policy, created_at, updated_at
                )
                VALUES (?, ?, 'starting', ?, '', '', ?, ?, ?)
                """,
                (
                    conversation_id,
                    powan_id,
                    json.dumps(prompt_payload, ensure_ascii=False, separators=(",", ":")),
                    display_policy,
                    now,
                    now,
                ),
            )
            run_id = int(cursor.lastrowid)
        self.log_event(
            "info",
            "powan-db-start-agent-run",
            {
                "project": self.safe_project_name(project),
                "conversationId": conversation_id,
                "runId": run_id,
                "nodeId": powan_id,
                "status": "starting",
            },
        )
        return {
            "id": run_id,
            "conversationId": conversation_id,
            "powanId": powan_id,
            "status": "starting",
            "displayPolicy": display_policy,
            "createdAt": now,
        }

    def _apply_legacy_codex_state_transition(
        self,
        project: str,
        run_id: int,
        *,
        source: str,
        transition_factory: Callable[[dict[str, Any], int], dict[str, Any]],
        eligible_statuses: set[str] | None = None,
        raise_if_missing: bool = False,
    ) -> dict[str, Any] | None:
        """Route a compatibility writer through the revisioned state authority.

        Legacy methods do not accept an expected revision or attempt number.  A
        bounded reread loop supplies both and retries only a genuine CAS race.
        Semantic rejections (including a conflicting terminal) are returned to
        the caller and never overwritten.
        """
        safe_project = self.safe_project_name(project)
        clean_run_id = int(run_id)
        for _retry in range(12):
            run = self.get_agent_run(safe_project, clean_run_id)
            if run is None:
                if raise_if_missing:
                    raise HTTPException(status_code=404, detail="Agent run not found")
                return None
            current_status = str(run.get("status") or "").strip().lower()
            if eligible_statuses is not None and current_status not in eligible_statuses:
                return None
            attempts = self.list_codex_run_attempts(safe_project, clean_run_id)
            runtime = run.get("runtime") if isinstance(run.get("runtime"), dict) else {}
            try:
                runtime_attempt_no = int(runtime.get("attemptNo") or 0)
            except (TypeError, ValueError):
                runtime_attempt_no = 0
            attempt_no = max(
                [
                    1,
                    runtime_attempt_no,
                    *(int(item.get("attemptNo") or 0) for item in attempts),
                ]
            )
            transition = dict(transition_factory(run, attempt_no))
            result = self.apply_codex_state_transition(
                safe_project,
                clean_run_id,
                expected_revision=int(run.get("stateRevision") or 0),
                source=str(source or "legacy-writer"),
                attempt_no=attempt_no,
                **transition,
            )
            if result["applied"] or result["reason"] != "revision_conflict":
                return result
        self.log_event(
            "error",
            "powan-db-codex-state-transition-contention",
            {
                "project": safe_project,
                "runId": clean_run_id,
                "source": str(source or "legacy-writer"),
                "retryCount": 12,
            },
        )
        raise RuntimeError(f"Codex state transition contention for run {clean_run_id}")

    def set_agent_run_pid(self, project: str, run_id: int, pid: int) -> None:
        clean_pid = int(pid)
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.set-agent-run-pid",
            eligible_statuses={"starting", "running", "retrying", "recovery", "stalled"},
            transition_factory=lambda run, _attempt_no: {
                "status": "running",
                "attempt_state": "running",
                "pid": clean_pid,
                "process_running": True,
            },
        )
        if result is not None and result["applied"]:
            self.log_event(
                "info",
                "powan-db-set-agent-run-pid",
                {
                    "project": self.safe_project_name(project),
                    "runId": int(run_id),
                    "processPid": clean_pid,
                    "revision": int(result["revision"]),
                },
            )

    def update_agent_run_runtime(self, project: str, run_id: int, values: dict[str, Any]) -> dict[str, Any] | None:
        clean_values = {str(key): value for key, value in values.items() if str(key).strip()}
        if not clean_values:
            return self.get_agent_run(project, run_id)
        clean_output_path = str(clean_values.get("outputPath") or "").strip()
        clean_marker = str(clean_values.get("processCreationMarker") or "").strip()
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.update-agent-run-runtime",
            eligible_statuses={"starting", "running", "retrying", "recovery", "finalizing", "stalled"},
            transition_factory=lambda run, _attempt_no: {
                "status": str(run.get("status") or "starting"),
                "attempt_state": str(run.get("status") or "starting"),
                "runtime_updates": clean_values,
                "output_path": clean_output_path if clean_output_path else _CODEX_FIELD_UNSET,
                "process_creation_marker": clean_marker if clean_marker else _CODEX_FIELD_UNSET,
            },
        )
        return result["run"] if result is not None and result["applied"] else None

    def record_agent_run_heartbeat(
        self,
        project: str,
        run_id: int,
        *,
        event_type: str = "heartbeat",
        heartbeat_at: str | None = None,
    ) -> dict[str, Any] | None:
        heartbeat_value = str(heartbeat_at or datetime.now().isoformat(timespec="milliseconds"))
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.record-agent-run-heartbeat",
            eligible_statuses={"starting", "running", "retrying", "recovery", "stalled"},
            transition_factory=lambda run, _attempt_no: {
                "status": "running",
                "attempt_state": "running",
                "heartbeat_at": heartbeat_value,
                "stalled_at": None,
                "status_reason": "",
                "runtime_updates": {
                    "heartbeatAt": heartbeat_value,
                    "lastEventType": str(event_type or "heartbeat"),
                },
            },
        )
        return result["run"] if result is not None and result["applied"] else None

    def record_agent_run_terminal(
        self,
        project: str,
        run_id: int,
        event_kind: str,
        *,
        event_at: str | None = None,
        output_path: str = "",
        output_state: str = "pending",
        process_creation_marker: str = "",
        payload: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        clean_kind = str(event_kind or "").strip()
        if clean_kind not in {"turn.completed", "turn.failed", "turn.cancelled", "turn.timeout"}:
            raise ValueError(f"invalid terminal event: {clean_kind}")
        now = str(event_at or datetime.now().isoformat(timespec="milliseconds"))
        clean_output_path = str(output_path or "").strip()
        clean_output_state = str(output_state or "pending").strip() or "pending"
        clean_marker = str(process_creation_marker or "").strip()
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.record-agent-run-terminal",
            raise_if_missing=True,
            transition_factory=lambda run, _attempt_no: {
                "status": (
                    str(run.get("status") or "")
                    if str(run.get("status") or "") in _CODEX_TERMINAL_STATES
                    else "finalizing"
                ),
                "attempt_state": (
                    str(run.get("status") or "")
                    if str(run.get("status") or "") in _CODEX_TERMINAL_STATES
                    else "finalizing"
                ),
                "heartbeat_at": now,
                "output_path": clean_output_path if clean_output_path else _CODEX_FIELD_UNSET,
                "output_state": clean_output_state,
                "process_creation_marker": clean_marker if clean_marker else _CODEX_FIELD_UNSET,
                "terminal_event": clean_kind,
                "terminal_at": now,
                "terminal_payload": dict(payload or {}),
            },
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Agent run not found")
        if not result["applied"]:
            existing_terminal = str(result["run"].get("terminalEvent") or "")
            if result["reason"] in {"terminal_conflict", "terminal_state_conflict", "stored_terminal_conflict"}:
                raise RuntimeError(
                    f"conflicting terminal event for run {int(run_id)}: "
                    f"{existing_terminal or 'unknown'} != {clean_kind}"
                )
            return result["run"]
        return result["run"]

    def set_agent_run_output_state(
        self,
        project: str,
        run_id: int,
        output_state: str,
        *,
        output_path: str = "",
    ) -> dict[str, Any] | None:
        clean_state = str(output_state or "").strip()
        clean_path = str(output_path or "").strip()
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.set-agent-run-output-state",
            transition_factory=lambda run, _attempt_no: {
                "status": str(run.get("status") or "starting"),
                "attempt_state": str(run.get("status") or "starting"),
                "output_state": clean_state,
                "output_path": clean_path if clean_path else _CODEX_FIELD_UNSET,
            },
        )
        return result["run"] if result is not None and result["applied"] else None

    def _terminal_consumer_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        run = self._agent_run_payload(row)
        target_revision = int(row["state_revision"] or 0)
        projection_revision = int(row["consumer_projection_revision"] or 0)
        report_revision = int(row["consumer_report_revision"] or 0)
        display_policy = str(row["consumer_display_policy"] or run.get("displayPolicy") or "publish")
        display_state = str(row["consumer_display_state"] or "")
        if not display_state:
            display_state = "suppressed" if display_policy == "suppress" else "pending"
        display_message_id = (
            int(row["consumer_display_message_id"])
            if row["consumer_display_message_id"] is not None
            else None
        )
        if display_state == "ready" and display_message_id is None:
            display_state = "pending"
        pending_consumers: list[str] = []
        if projection_revision < target_revision:
            pending_consumers.append("projection")
        if report_revision < target_revision:
            pending_consumers.append("report")
        if display_state == "pending":
            pending_consumers.append("display")
        return {
            "run": run,
            "runId": int(row["id"]),
            "documentName": str(row["document_name"] or self.default_file),
            "powanId": str(row["powan_id"] or ""),
            "conversationId": (
                int(row["conversation_id"])
                if row["conversation_id"] is not None
                else None
            ),
            "terminalEvent": str(row["consumer_event_kind"] or ""),
            "terminalAt": str(row["consumer_event_at"] or ""),
            "terminalPayload": self.parse_json_object(str(row["consumer_payload_json"] or "{}")),
            "targetRevision": target_revision,
            "projectionRevision": projection_revision,
            "reportRevision": report_revision,
            "displayPolicy": display_policy,
            "displayState": display_state,
            "displayMessageId": display_message_id,
            "projectionPending": projection_revision < target_revision,
            "reportPending": report_revision < target_revision,
            "displayPending": display_state == "pending",
            "pendingConsumers": pending_consumers,
        }

    def _terminal_consumer_select_sql(self) -> str:
        return """
            SELECT ar.id, ar.conversation_id, ar.powan_id, ar.status, ar.pid,
                   ar.prompt_json, ar.output_text, ar.error_text,
                   ar.terminal_event, ar.terminal_at, ar.output_path,
                   ar.output_state, ar.process_creation_marker, ar.heartbeat_at,
                   ar.stalled_at, ar.status_reason, ar.display_policy,
                   ar.state_revision, ar.created_at, ar.updated_at,
                   c.document_name,
                   e.event_kind AS consumer_event_kind,
                   e.event_at AS consumer_event_at,
                   e.payload_json AS consumer_payload_json,
                   e.projection_revision AS consumer_projection_revision,
                   e.report_revision AS consumer_report_revision,
                   e.display_policy AS consumer_display_policy,
                   e.display_state AS consumer_display_state,
                   e.display_message_id AS consumer_display_message_id
            FROM agent_run_events e
            JOIN agent_runs ar ON ar.id = e.run_id
            LEFT JOIN conversations c ON c.id = ar.conversation_id
        """

    def get_terminal_consumer(self, project: str, run_id: int) -> dict[str, Any] | None:
        with self.session(project) as connection:
            row = connection.execute(
                self._terminal_consumer_select_sql()
                + " WHERE e.run_id = ? AND e.event_key = 'terminal'",
                (int(run_id),),
            ).fetchone()
        return self._terminal_consumer_payload(row) if row is not None else None

    def list_pending_terminal_consumers(
        self,
        project: str,
        document_name: str = "",
        *,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        clean_document_name = (
            self.safe_powan_name(document_name) if str(document_name or "").strip() else ""
        )
        safe_limit = max(1, min(int(limit or 200), 2000))
        document_filter = " AND c.document_name = ?" if clean_document_name else ""
        parameters: list[Any] = []
        if clean_document_name:
            parameters.append(clean_document_name)
        parameters.append(safe_limit)
        with self.session(project) as connection:
            rows = connection.execute(
                self._terminal_consumer_select_sql()
                + f"""
                  WHERE e.event_key = 'terminal'
                    AND (
                      e.projection_revision < ar.state_revision
                      OR e.report_revision < ar.state_revision
                      OR e.display_state IN ('', 'pending')
                      OR (e.display_state = 'ready' AND e.display_message_id IS NULL)
                    )
                    {document_filter}
                  ORDER BY e.id
                  LIMIT ?
                """,
                parameters,
            ).fetchall()
        return [self._terminal_consumer_payload(row) for row in rows]

    def acknowledge_terminal_consumer(
        self,
        project: str,
        run_id: int,
        consumer: str,
        *,
        expected_revision: int,
    ) -> dict[str, Any]:
        clean_consumer = str(consumer or "").strip().lower()
        column = {
            "projection": "projection_revision",
            "report": "report_revision",
        }.get(clean_consumer)
        if column is None:
            raise ValueError(f"invalid terminal consumer: {clean_consumer}")
        clean_revision = int(expected_revision)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                f"""
                SELECT ar.state_revision, e.{column} AS acknowledged_revision
                FROM agent_run_events e
                JOIN agent_runs ar ON ar.id = e.run_id
                WHERE e.run_id = ? AND e.event_key = 'terminal'
                """,
                (int(run_id),),
            ).fetchone()
            if row is None:
                return {
                    "applied": False,
                    "reason": "terminal_event_missing",
                    "runId": int(run_id),
                    "consumer": clean_consumer,
                    "revision": None,
                }
            current_revision = int(row["state_revision"] or 0)
            acknowledged_revision = int(row["acknowledged_revision"] or 0)
            if current_revision != clean_revision:
                return {
                    "applied": False,
                    "reason": "revision_conflict",
                    "runId": int(run_id),
                    "consumer": clean_consumer,
                    "revision": current_revision,
                    "acknowledgedRevision": acknowledged_revision,
                }
            if acknowledged_revision >= clean_revision:
                return {
                    "applied": False,
                    "reason": "already_acknowledged",
                    "runId": int(run_id),
                    "consumer": clean_consumer,
                    "revision": current_revision,
                    "acknowledgedRevision": acknowledged_revision,
                }
            cursor = connection.execute(
                f"""
                UPDATE agent_run_events
                SET {column} = ?, updated_at = ?
                WHERE run_id = ? AND event_key = 'terminal' AND {column} < ?
                """,
                (clean_revision, now, int(run_id), clean_revision),
            )
            return {
                "applied": int(cursor.rowcount or 0) == 1,
                "reason": "acknowledged" if int(cursor.rowcount or 0) == 1 else "ack_race",
                "runId": int(run_id),
                "consumer": clean_consumer,
                "revision": current_revision,
                "acknowledgedRevision": clean_revision,
            }

    def commit_terminal_display_once(
        self,
        project: str,
        document_name: str,
        run_id: int,
        *,
        expected_revision: int,
        role: str,
        text: str,
        source: str,
        kind: str,
        task_id: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        clean_revision = int(expected_revision)
        clean_role = str(role or "").strip().lower()
        if clean_role not in {"assistant", "system"}:
            raise ValueError("terminal display role must be assistant or system")
        clean_text = str(text or "").strip()
        if not clean_text:
            raise ValueError("terminal display text is required")
        clean_source = str(source or "terminal-reconcile").strip()
        clean_kind = str(kind or "run_terminal_final").strip()
        now = datetime.now().isoformat(timespec="milliseconds")
        notification: tuple[str, dict[str, Any]] | None = None
        with self.session(project) as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                """
                SELECT e.event_kind, e.display_policy, e.display_state,
                       e.display_message_id, ar.state_revision,
                       ar.conversation_id, ar.powan_id
                FROM agent_run_events e
                JOIN agent_runs ar ON ar.id = e.run_id
                LEFT JOIN conversations c ON c.id = ar.conversation_id
                WHERE e.run_id = ? AND e.event_key = 'terminal'
                  AND c.document_name = ?
                """,
                (int(run_id), document_name),
            ).fetchone()
            if row is None:
                return {
                    "applied": False,
                    "reason": "terminal_event_missing",
                    "runId": int(run_id),
                    "message": None,
                }
            current_revision = int(row["state_revision"] or 0)
            if current_revision != clean_revision:
                return {
                    "applied": False,
                    "reason": "revision_conflict",
                    "runId": int(run_id),
                    "revision": current_revision,
                    "message": None,
                }
            display_policy = str(row["display_policy"] or "publish").strip().lower()
            display_state = str(row["display_state"] or "")
            if display_policy == "suppress" or display_state == "suppressed":
                placeholder_id = row["display_message_id"]
                if placeholder_id is not None:
                    placeholder = connection.execute(
                        "SELECT kind FROM conversation_messages WHERE id = ?",
                        (int(placeholder_id),),
                    ).fetchone()
                    if (
                        placeholder is not None
                        and str(placeholder["kind"] or "") == _CODEX_LEGACY_TERMINAL_DISPLAY_KIND
                    ):
                        connection.execute(
                            "DELETE FROM conversation_messages WHERE id = ?",
                            (int(placeholder_id),),
                        )
                connection.execute(
                    """
                    UPDATE agent_run_events
                    SET display_policy = 'suppress', display_state = 'suppressed',
                        display_message_id = NULL, updated_at = ?
                    WHERE run_id = ? AND event_key = 'terminal'
                    """,
                    (now, int(run_id)),
                )
                return {
                    "applied": display_state != "suppressed",
                    "reason": "suppressed",
                    "runId": int(run_id),
                    "revision": current_revision,
                    "displayState": "suppressed",
                    "message": None,
                }

            terminal_event = str(row["event_kind"] or "").strip()
            expected_display = _CODEX_TERMINAL_DISPLAY_CONTRACT.get(terminal_event)
            if expected_display is None or (clean_role, clean_kind) != expected_display:
                if display_state != "ready":
                    connection.execute(
                        """
                        UPDATE agent_run_events
                        SET display_state = 'pending', updated_at = ?
                        WHERE run_id = ? AND event_key = 'terminal'
                        """,
                        (now, int(run_id)),
                    )
                return {
                    "applied": False,
                    "reason": "terminal_display_mismatch",
                    "runId": int(run_id),
                    "revision": current_revision,
                    "terminalEvent": terminal_event,
                    "expectedRole": expected_display[0] if expected_display is not None else None,
                    "expectedKind": expected_display[1] if expected_display is not None else None,
                    "displayState": "ready" if display_state == "ready" else "pending",
                    "message": None,
                }

            existing = None
            if row["display_message_id"] is not None and display_state == "ready":
                existing = connection.execute(
                    """
                    SELECT id, conversation_id, role, text, source, kind,
                           run_id, metadata_json, created_at
                    FROM conversation_messages WHERE id = ?
                    """,
                    (int(row["display_message_id"]),),
                ).fetchone()
            if existing is not None:
                existing_matches_contract = (
                    str(existing["role"] or "").strip().lower() == expected_display[0]
                    and str(existing["kind"] or "").strip() == expected_display[1]
                    and existing["run_id"] is not None
                    and int(existing["run_id"]) == int(run_id)
                )
                if not existing_matches_contract:
                    keep_placeholder = (
                        str(existing["kind"] or "") == _CODEX_LEGACY_TERMINAL_DISPLAY_KIND
                    )
                    connection.execute(
                        """
                        UPDATE agent_run_events
                        SET display_state = 'pending', display_message_id = ?, updated_at = ?
                        WHERE run_id = ? AND event_key = 'terminal'
                        """,
                        (
                            int(existing["id"]) if keep_placeholder else None,
                            now,
                            int(run_id),
                        ),
                    )
                    return {
                        "applied": False,
                        "reason": "terminal_display_mismatch",
                        "runId": int(run_id),
                        "revision": current_revision,
                        "terminalEvent": terminal_event,
                        "expectedRole": expected_display[0],
                        "expectedKind": expected_display[1],
                        "displayState": "pending",
                        "message": None,
                    }
                message = self._conversation_message_payload(existing)
                message["conversationId"] = int(existing["conversation_id"])
                return {
                    "applied": False,
                    "reason": "already_displayed",
                    "runId": int(run_id),
                    "revision": current_revision,
                    "displayState": "ready",
                    "message": message,
                }

            existing = connection.execute(
                """
                SELECT id, conversation_id, role, text, source, kind,
                       run_id, metadata_json, created_at
                FROM conversation_messages
                WHERE run_id = ? AND role = ? AND kind = ?
                ORDER BY id DESC
                LIMIT 1
                """,
                (int(run_id), expected_display[0], expected_display[1]),
            ).fetchone()
            created = False
            if existing is None:
                placeholder = None
                if row["display_message_id"] is not None:
                    placeholder = connection.execute(
                        """
                        SELECT id, conversation_id, role, text, source, kind,
                               run_id, metadata_json, created_at
                        FROM conversation_messages WHERE id = ?
                        """,
                        (int(row["display_message_id"]),),
                    ).fetchone()
                message_metadata = {
                    **(metadata if isinstance(metadata, dict) else {}),
                    "terminalEvent": terminal_event,
                    "runId": int(run_id),
                    **({"taskId": str(task_id).strip()} if str(task_id).strip() else {}),
                }
                metadata_json = json.dumps(
                    message_metadata,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                if (
                    placeholder is not None
                    and str(placeholder["kind"] or "") == _CODEX_LEGACY_TERMINAL_DISPLAY_KIND
                ):
                    connection.execute(
                        """
                        UPDATE conversation_messages
                        SET role = ?, text = ?, source = ?, kind = ?,
                            run_id = ?, metadata_json = ?, created_at = ?
                        WHERE id = ?
                        """,
                        (
                            clean_role,
                            clean_text,
                            clean_source,
                            clean_kind,
                            int(run_id),
                            metadata_json,
                            now,
                            int(placeholder["id"]),
                        ),
                    )
                    message_id = int(placeholder["id"])
                else:
                    cursor = connection.execute(
                        """
                        INSERT INTO conversation_messages(
                          conversation_id, role, text, source, kind,
                          run_id, metadata_json, created_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            int(row["conversation_id"]),
                            clean_role,
                            clean_text,
                            clean_source,
                            clean_kind,
                            int(run_id),
                            metadata_json,
                            now,
                        ),
                    )
                    message_id = int(cursor.lastrowid)
                connection.execute(
                    "UPDATE conversations SET updated_at = ? WHERE id = ?",
                    (now, int(row["conversation_id"])),
                )
                existing = connection.execute(
                    """
                    SELECT id, conversation_id, role, text, source, kind,
                           run_id, metadata_json, created_at
                    FROM conversation_messages WHERE id = ?
                    """,
                    (message_id,),
                ).fetchone()
                created = True

            message_id = int(existing["id"])
            connection.execute(
                """
                UPDATE agent_run_events
                SET display_policy = 'publish', display_state = 'ready',
                    display_message_id = ?, updated_at = ?
                WHERE run_id = ? AND event_key = 'terminal'
                """,
                (message_id, now, int(run_id)),
            )
            message = self._conversation_message_payload(existing)
            message["conversationId"] = int(existing["conversation_id"])
            if created:
                notification = (str(row["powan_id"] or ""), message)

        if notification is not None:
            self._notify_conversation_message(
                project,
                document_name,
                notification[0],
                notification[1],
            )
        return {
            "applied": True,
            "reason": "displayed" if created else "adopted_existing",
            "runId": int(run_id),
            "revision": clean_revision,
            "displayState": "ready",
            "created": created,
            "message": message,
        }

    def append_agent_run_terminal_message_once(
        self,
        project: str,
        document_name: str,
        run_id: int,
        *,
        text: str,
        source: str = "run-terminal",
        kind: str = "run_terminal_committed",
        task_id: str = "",
    ) -> tuple[dict[str, Any], bool]:
        consumer = self.get_terminal_consumer(project, int(run_id))
        if consumer is None:
            raise RuntimeError(f"terminal event is not committed for run {int(run_id)}")
        clean_kind = str(kind or _CODEX_LEGACY_TERMINAL_DISPLAY_KIND).strip()
        if clean_kind == _CODEX_LEGACY_TERMINAL_DISPLAY_KIND:
            # Compatibility callers used this method for a generic completion
            # marker.  The durable outbox intentionally leaves that display
            # pending until the actual assistant/error result is available.
            return {
                "id": None,
                "conversationId": consumer.get("conversationId"),
                "role": "system",
                "text": str(text or "").strip(),
                "source": str(source or "run-terminal"),
                "kind": clean_kind,
                "runId": int(run_id),
                "metadata": {
                    "terminalEvent": consumer.get("terminalEvent"),
                    "runId": int(run_id),
                    **({"taskId": str(task_id).strip()} if str(task_id).strip() else {}),
                },
                "createdAt": None,
            }, False
        result = self.commit_terminal_display_once(
            project,
            document_name,
            int(run_id),
            expected_revision=int(consumer["targetRevision"]),
            role="system",
            text=text,
            source=source,
            kind=clean_kind,
            task_id=task_id,
        )
        message = result.get("message")
        if not isinstance(message, dict):
            raise RuntimeError(f"terminal display was not published: {result.get('reason')}")
        return message, bool(result.get("created"))

    def mark_agent_run_stalled_if_inactive(
        self,
        project: str,
        run_id: int,
        *,
        cutoff_at: str,
        reason: str,
    ) -> dict[str, Any] | None:
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT ar.id, ar.status, ar.conversation_id, ar.created_at, ar.updated_at,
                       ar.heartbeat_at, ar.terminal_event,
                       MAX(CASE
                             WHEN m.run_id = ar.id OR (m.run_id IS NULL AND m.role = 'system')
                             THEN m.created_at ELSE NULL END) AS message_activity_at
                FROM agent_runs ar
                LEFT JOIN conversation_messages m ON m.conversation_id = ar.conversation_id
                WHERE ar.id = ?
                GROUP BY ar.id
                """,
                (int(run_id),),
            ).fetchone()
            if (
                row is None
                or str(row["status"] or "") not in {"starting", "running", "retrying", "recovery"}
                or str(row["terminal_event"] or "")
            ):
                return None
            activity_candidates = [
                str(value)
                for value in (row["heartbeat_at"], row["message_activity_at"], row["updated_at"], row["created_at"])
                if value
            ]
            last_activity = max(activity_candidates) if activity_candidates else ""
            if last_activity and last_activity >= str(cutoff_at):
                return None
        clean_reason = str(reason or "no heartbeat")
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.mark-agent-run-stalled",
            eligible_statuses={"starting", "running", "retrying", "recovery"},
            transition_factory=lambda _run, _attempt_no: {
                "status": "stalled",
                "attempt_state": "stalled",
                "stalled_at": now,
                "status_reason": clean_reason,
                "process_running": False,
                "runtime_updates": {
                    "lastEventType": "run.stalled",
                    "lastActivityAt": last_activity,
                },
            },
        )
        if result is None or not result["applied"]:
            return None
        with self.session(project) as connection:
            connection.execute(
                """
                INSERT INTO agent_run_events(
                  run_id, event_key, event_kind, event_at, output_state,
                  payload_json, created_at, updated_at
                ) VALUES (?, 'stalled', 'run.stalled', ?, '', ?, ?, ?)
                ON CONFLICT(run_id, event_key) DO UPDATE SET
                  event_at = excluded.event_at,
                  payload_json = excluded.payload_json,
                  updated_at = excluded.updated_at
                """,
                (
                    int(run_id),
                    now,
                    json.dumps(
                        {"reason": clean_reason, "lastActivityAt": last_activity},
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    now,
                    now,
                ),
            )
        return result["run"]

    def fail_agent_run_if_running(self, project: str, run_id: int, error_text: str) -> dict[str, Any] | None:
        now = datetime.now().isoformat(timespec="milliseconds")
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.fail-agent-run",
            eligible_statuses={"starting", "running", "retrying", "recovery", "finalizing", "stalled"},
            transition_factory=lambda run, _attempt_no: {
                "status": "failed",
                "attempt_state": "failed",
                "prompt_updates": {"reconciledDead": True},
                "error_text": str(error_text or ""),
                "status_reason": str(error_text or ""),
                "process_running": False,
                "terminal_event": (
                    str(run.get("terminalEvent") or "")
                    if _CODEX_TERMINAL_EVENTS.get(str(run.get("terminalEvent") or "")) == "failed"
                    else "turn.failed"
                ),
                "terminal_at": now,
            },
        )
        if result is None or not result["applied"]:
            return None
        payload = result["run"]
        self.log_event(
            "warn",
            "powan-db-reconcile-dead-agent-run",
            {
                "project": self.safe_project_name(project),
                "runId": payload["id"],
                "nodeId": payload["powanId"],
                "conversationId": payload["conversationId"],
                "revision": int(payload.get("stateRevision") or 0),
                "errorLength": len(str(error_text or "")),
            },
        )
        return payload

    def cancel_agent_run_if_running(self, project: str, run_id: int, reason: str) -> dict[str, Any] | None:
        now = datetime.now().isoformat(timespec="milliseconds")
        clean_reason = str(reason or "")
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.cancel-agent-run",
            eligible_statuses={"starting", "running", "retrying", "recovery", "finalizing", "stalled"},
            transition_factory=lambda run, _attempt_no: {
                "status": "cancelled",
                "attempt_state": "cancelled",
                "prompt_updates": {
                    "cancelledByUser": True,
                    "cancelReason": clean_reason,
                },
                "error_text": clean_reason,
                "status_reason": clean_reason,
                "process_running": False,
                "terminal_event": (
                    str(run.get("terminalEvent") or "")
                    if _CODEX_TERMINAL_EVENTS.get(str(run.get("terminalEvent") or "")) == "cancelled"
                    else "turn.cancelled"
                ),
                "terminal_at": now,
            },
        )
        if result is None or not result["applied"]:
            return None
        payload = result["run"]
        self.log_event(
            "info",
            "powan-db-cancel-agent-run",
            {
                "project": self.safe_project_name(project),
                "runId": payload["id"],
                "nodeId": payload["powanId"],
                "conversationId": payload["conversationId"],
                "revision": int(payload.get("stateRevision") or 0),
                "reasonLength": len(clean_reason),
            },
        )
        return payload

    def finish_agent_run(
        self,
        project: str,
        run_id: int,
        status: str,
        prompt_payload: dict[str, Any],
        output_text: str = "",
        error_text: str = "",
    ) -> dict[str, Any]:
        now = datetime.now().isoformat(timespec="milliseconds")
        clean_status = str(status or "").strip().lower()
        terminal_by_status = {
            "completed": "turn.completed",
            "failed": "turn.failed",
            "cancelled": "turn.cancelled",
        }
        if clean_status not in terminal_by_status:
            raise ValueError(f"invalid terminal run status: {clean_status}")
        result = self._apply_legacy_codex_state_transition(
            project,
            run_id,
            source="legacy.finish-agent-run",
            eligible_statuses={"starting", "running", "retrying", "recovery", "finalizing", "stalled"},
            raise_if_missing=True,
            transition_factory=lambda run, _attempt_no: {
                "status": clean_status,
                "attempt_state": clean_status,
                "prompt_updates": dict(prompt_payload or {}),
                "output_text": str(output_text or ""),
                "error_text": str(error_text or ""),
                "output_state": "ready" if output_text else "empty",
                "stalled_at": None,
                "status_reason": str(error_text or "") if clean_status in {"failed", "cancelled"} else "",
                "process_running": False,
                "terminal_event": str(run.get("terminalEvent") or terminal_by_status[clean_status]),
                "terminal_at": now,
            },
        )
        if result is None:
            current = self.get_agent_run(project, int(run_id))
            if current is None:
                raise HTTPException(status_code=404, detail="Agent run not found")
            return current
        if not result["applied"]:
            return result["run"]
        completed = result["run"]
        self.log_event(
            "info" if clean_status == "completed" else "error" if clean_status == "failed" else "info",
            "powan-db-finish-agent-run",
            {
                "project": self.safe_project_name(project),
                "conversationId": completed.get("conversationId"),
                "runId": int(run_id),
                "nodeId": completed.get("powanId"),
                "status": clean_status,
                "revision": int(completed.get("stateRevision") or 0),
                "outputLength": len(output_text),
                "errorLength": len(error_text),
            },
        )
        return completed

    def create_child_command_session(
        self,
        project: str,
        document_name: str,
        session_id: str,
        parent_id: str,
        instruction: str,
        request_payload: dict[str, Any] | list[Any] | None,
        child_count: int,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        request_json = json.dumps(request_payload or {}, ensure_ascii=False, separators=(",", ":"))
        with self.session(project) as connection:
            connection.execute(
                """
                INSERT INTO child_command_sessions(
                  id, document_name, parent_id, status, instruction,
                  request_json, child_count, created_at, updated_at
                )
                VALUES (?, ?, ?, 'received', ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    document_name,
                    parent_id,
                    instruction,
                    request_json,
                    int(child_count),
                    now,
                    now,
                ),
            )
            connection.execute(
                """
                INSERT INTO child_command_events(
                  session_id, dispatch_id, document_name, parent_id, child_id,
                  event_type, payload_json, created_at
                )
                VALUES (?, NULL, ?, ?, NULL, 'received', ?, ?)
                """,
                (
                    session_id,
                    document_name,
                    parent_id,
                    json.dumps({"childCount": int(child_count)}, ensure_ascii=False, separators=(",", ":")),
                    now,
                ),
            )
        self.log_event(
            "info",
            "powan-db-child-command-session-received",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "sessionId": session_id,
                "parentId": parent_id,
                "childCount": int(child_count),
            },
        )
        return {
            "id": session_id,
            "documentName": document_name,
            "parentId": parent_id,
            "status": "received",
            "childCount": int(child_count),
            "createdAt": now,
        }

    def update_child_command_session_status(
        self,
        project: str,
        document_name: str,
        session_id: str,
        status: str,
    ) -> None:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        completed_at = now if status in {"completed", "delegated", "failed", "cancelled"} else None
        with self.session(project) as connection:
            row = connection.execute(
                """
                SELECT parent_id FROM child_command_sessions
                WHERE document_name = ? AND id = ?
                """,
                (document_name, session_id),
            ).fetchone()
            parent_id = str(row["parent_id"]) if row is not None else ""
            if completed_at:
                connection.execute(
                    """
                    UPDATE child_command_sessions
                    SET status = ?, updated_at = ?, completed_at = ?
                    WHERE document_name = ? AND id = ?
                    """,
                    (status, now, completed_at, document_name, session_id),
                )
            else:
                connection.execute(
                    """
                    UPDATE child_command_sessions
                    SET status = ?, updated_at = ?
                    WHERE document_name = ? AND id = ?
                    """,
                    (status, now, document_name, session_id),
                )
            connection.execute(
                """
                INSERT INTO child_command_events(
                  session_id, dispatch_id, document_name, parent_id, child_id,
                  event_type, payload_json, created_at
                )
                VALUES (?, NULL, ?, ?, NULL, ?, ?, ?)
                """,
                (
                    session_id,
                    document_name,
                    parent_id,
                    f"session-{status}",
                    json.dumps({"status": status}, ensure_ascii=False, separators=(",", ":")),
                    now,
                ),
            )
        self.log_event(
            "error" if status == "failed" else "info",
            "powan-db-child-command-session-status",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "sessionId": session_id,
                "status": status,
            },
        )

    def upsert_workflow_session(
        self,
        project: str,
        document_name: str,
        workflow_id: str,
        owner_id: str,
        stage: str,
        status: str,
        objective: str,
        request_payload: dict[str, Any] | list[Any] | None = None,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        request_json = json.dumps(request_payload or {}, ensure_ascii=False, separators=(",", ":"))
        clean_status = str(status or "").strip()
        completed_at = now if clean_status in {"completed", "failed", "cancelled"} else None
        with self.session(project) as connection:
            connection.execute(
                """
                INSERT INTO workflow_sessions(
                  id, document_name, owner_id, stage, status, objective,
                  request_json, created_at, updated_at, completed_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(document_name, id) DO UPDATE SET
                  owner_id = excluded.owner_id,
                  stage = excluded.stage,
                  status = excluded.status,
                  objective = excluded.objective,
                  request_json = excluded.request_json,
                  updated_at = excluded.updated_at,
                  completed_at = COALESCE(excluded.completed_at, workflow_sessions.completed_at)
                """,
                (
                    workflow_id,
                    document_name,
                    owner_id,
                    stage,
                    clean_status,
                    objective,
                    request_json,
                    now,
                    now,
                    completed_at,
                ),
            )
        self.log_event(
            "info" if clean_status not in {"failed", "cancelled"} else "error",
            "powan-db-workflow-session",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "workflowId": workflow_id,
                "ownerId": owner_id,
                "stage": stage,
                "status": clean_status,
            },
        )
        return {
            "id": workflow_id,
            "documentName": document_name,
            "ownerId": owner_id,
            "stage": stage,
            "status": clean_status,
            "updatedAt": now,
        }

    def record_workflow_event(
        self,
        project: str,
        document_name: str,
        workflow_id: str,
        node_id: str | None,
        stage: str,
        event_type: str,
        status: str = "",
        payload: dict[str, Any] | list[Any] | None = None,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        payload_json = json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":"))
        with self.session(project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO workflow_events(
                  workflow_id, document_name, node_id, stage, event_type,
                  status, payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    workflow_id,
                    document_name,
                    node_id,
                    stage,
                    event_type,
                    status,
                    payload_json,
                    now,
                ),
            )
            event_id = int(cursor.lastrowid)
        self.log_event(
            "info" if status not in {"failed", "invalid", "cancelled"} else "warn",
            "powan-db-workflow-event",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "workflowId": workflow_id,
                "nodeId": node_id,
                "stage": stage,
                "eventType": event_type,
                "status": status,
                "eventId": event_id,
            },
        )
        return {
            "id": event_id,
            "workflowId": workflow_id,
            "documentName": document_name,
            "nodeId": node_id,
            "stage": stage,
            "eventType": event_type,
            "status": status,
            "createdAt": now,
        }

    def count_workflow_step_events(
        self,
        project: str,
        document_name: str,
        workflow_id: str,
        stage: str,
        event_type: str,
        worker_id: str,
        phase_index: int,
    ) -> int:
        """同じワークフロー段階・PHASE・担当者への自動配布イベント数。重複配布ループの検出に使う。"""
        document_name = self.safe_powan_name(document_name)
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT payload_json FROM workflow_events
                WHERE document_name = ? AND workflow_id = ? AND stage = ? AND event_type = ?
                """,
                (document_name, workflow_id, stage, event_type),
            ).fetchall()
        count = 0
        for row in rows:
            payload = self.parse_json_object(str(row["payload_json"] or ""))
            if str(payload.get("workerId") or "") != str(worker_id):
                continue
            try:
                event_phase_index = int(payload.get("phaseIndex") or 0)
            except (TypeError, ValueError):
                event_phase_index = 0
            if event_phase_index == int(phase_index):
                count += 1
        return count

    def record_child_command_dispatch(
        self,
        project: str,
        document_name: str,
        session_id: str,
        parent_id: str,
        child_id: str,
        child_title: str,
        instruction: str,
        rendered_text: str,
        conversation_id: int,
        user_message_id: int,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO child_command_dispatches(
                  session_id, document_name, parent_id, child_id, child_title,
                  status, instruction, rendered_text, conversation_id,
                  user_message_id, created_at, sent_at, updated_at
                )
                VALUES (?, ?, ?, ?, ?, 'sent', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    document_name,
                    parent_id,
                    child_id,
                    child_title,
                    instruction,
                    rendered_text,
                    int(conversation_id),
                    int(user_message_id),
                    now,
                    now,
                    now,
                ),
            )
            dispatch_id = int(cursor.lastrowid)
            connection.execute(
                """
                INSERT INTO child_command_events(
                  session_id, dispatch_id, document_name, parent_id, child_id,
                  event_type, payload_json, created_at
                )
                VALUES (?, ?, ?, ?, ?, 'sent', ?, ?)
                """,
                (
                    session_id,
                    dispatch_id,
                    document_name,
                    parent_id,
                    child_id,
                    json.dumps(
                        {
                            "conversationId": int(conversation_id),
                            "userMessageId": int(user_message_id),
                        },
                        ensure_ascii=False,
                        separators=(",", ":"),
                    ),
                    now,
                ),
            )
        self.log_event(
            "info",
            "powan-db-child-command-dispatch-sent",
            {
                "project": self.safe_project_name(project),
                "file": document_name,
                "sessionId": session_id,
                "dispatchId": dispatch_id,
                "parentId": parent_id,
                "childId": child_id,
                "conversationId": int(conversation_id),
                "messageId": int(user_message_id),
            },
        )
        return {
            "id": dispatch_id,
            "sessionId": session_id,
            "documentName": document_name,
            "parentId": parent_id,
            "childId": child_id,
            "status": "sent",
            "conversationId": int(conversation_id),
            "userMessageId": int(user_message_id),
            "createdAt": now,
            "sentAt": now,
        }

    def mark_child_command_dispatch_started(self, project: str, dispatch_id: int) -> None:
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.session(project) as connection:
            connection.execute(
                """
                UPDATE child_command_dispatches
                SET status = 'started', started_at = COALESCE(started_at, ?), updated_at = ?
                WHERE id = ?
                """,
                (now, now, int(dispatch_id)),
            )
            row = connection.execute(
                """
                SELECT session_id, document_name, parent_id, child_id
                FROM child_command_dispatches
                WHERE id = ?
                """,
                (int(dispatch_id),),
            ).fetchone()
            if row is not None:
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'started', '{}', ?)
                    """,
                    (
                        row["session_id"],
                        int(dispatch_id),
                        row["document_name"],
                        row["parent_id"],
                        row["child_id"],
                        now,
                    ),
                )
        self.log_event(
            "info",
            "powan-db-child-command-dispatch-started",
            {"project": self.safe_project_name(project), "dispatchId": int(dispatch_id)},
        )

    def mark_child_command_dispatch_replied(
        self,
        project: str,
        dispatch_id: int,
        status: str,
        assistant_message_id: int | None = None,
        agent_run_id: int | None = None,
        error_text: str = "",
        workflow_validation: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now().isoformat(timespec="milliseconds")
        clean_status = status if status in {"completed", "delegated", "failed", "cancelled"} else "completed"
        workflow_validation_json = json.dumps(
            workflow_validation if isinstance(workflow_validation, dict) else {},
            ensure_ascii=False,
            separators=(",", ":"),
        )
        with self.session(project) as connection:
            connection.execute(
                """
                UPDATE child_command_dispatches
                SET status = ?,
                    assistant_message_id = ?,
                    agent_run_id = ?,
                    workflow_validation_json = ?,
                    error_text = ?,
                    replied_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (
                    clean_status,
                    assistant_message_id,
                    agent_run_id,
                    workflow_validation_json,
                    error_text,
                    now,
                    now,
                    int(dispatch_id),
                ),
            )
            row = connection.execute(
                """
                SELECT session_id, document_name, parent_id, child_id
                FROM child_command_dispatches
                WHERE id = ?
                """,
                (int(dispatch_id),),
            ).fetchone()
            if row is not None:
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'replied', ?, ?)
                    """,
                    (
                        row["session_id"],
                        int(dispatch_id),
                        row["document_name"],
                        row["parent_id"],
                        row["child_id"],
                        json.dumps(
                            {
                                "status": clean_status,
                                "assistantMessageId": assistant_message_id,
                                "agentRunId": agent_run_id,
                                "workflowValidation": workflow_validation if isinstance(workflow_validation, dict) else {},
                                "error": error_text,
                            },
                            ensure_ascii=False,
                            separators=(",", ":"),
                        ),
                        now,
                    ),
                )
        self.log_event(
            "error" if clean_status == "failed" else "info",
            "powan-db-child-command-dispatch-replied",
            {
                "project": self.safe_project_name(project),
                "dispatchId": int(dispatch_id),
                "status": clean_status,
                "assistantMessageId": assistant_message_id,
                "agentRunId": agent_run_id,
                "hasWorkflowValidation": bool(workflow_validation),
                "error": error_text[:240] if error_text else "",
            },
        )

    def child_command_gate_status(
        self,
        project: str,
        document_name: str,
        session_id: str,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        clean_session_id = str(session_id or "").strip()
        if not clean_session_id:
            return {"sessionId": "", "complete": False, "expected": 0, "arrived": 0, "reports": []}
        terminal_statuses = {"completed", "delegated", "failed", "cancelled"}
        with self.session(project) as connection:
            session = connection.execute(
                """
                SELECT id, parent_id, child_count, status
                FROM child_command_sessions
                WHERE document_name = ? AND id = ?
                """,
                (document_name, clean_session_id),
            ).fetchone()
            rows = connection.execute(
                """
                SELECT d.id, d.session_id, d.parent_id, d.child_id, d.child_title,
                       d.status, d.instruction, d.conversation_id, d.user_message_id,
                       d.assistant_message_id, d.agent_run_id, d.error_text,
                       d.workflow_validation_json,
                       m.text AS assistant_text
                FROM child_command_dispatches d
                LEFT JOIN conversation_messages m ON m.id = d.assistant_message_id
                WHERE d.document_name = ? AND d.session_id = ?
                ORDER BY d.id
                """,
                (document_name, clean_session_id),
            ).fetchall()
        expected = int(session["child_count"]) if session is not None else len(rows)
        reports: list[dict[str, Any]] = []
        arrived = 0
        for row in rows:
            status = str(row["status"] or "")
            is_terminal = status in terminal_statuses
            if is_terminal:
                arrived += 1
            reports.append(
                {
                    "dispatchId": int(row["id"]),
                    "dispatchSessionId": clean_session_id,
                    "parentId": str(row["parent_id"] or ""),
                    "childId": str(row["child_id"] or ""),
                    "childName": str(row["child_title"] or row["child_id"] or ""),
                    "status": status,
                    "instruction": row["instruction"] or "",
                    "conversationId": int(row["conversation_id"]) if row["conversation_id"] is not None else None,
                    "userMessageId": int(row["user_message_id"]) if row["user_message_id"] is not None else None,
                    "assistantMessageId": int(row["assistant_message_id"]) if row["assistant_message_id"] is not None else None,
                    "agentRunId": int(row["agent_run_id"]) if row["agent_run_id"] is not None else None,
                    "reportText": row["assistant_text"] or row["error_text"] or "",
                    "errorText": row["error_text"] or "",
                    "workflowValidation": self.parse_json_object(row["workflow_validation_json"] or ""),
                    "arrived": is_terminal,
                }
            )
        return {
            "sessionId": clean_session_id,
            "documentName": document_name,
            "parentId": str(session["parent_id"] or "") if session is not None else "",
            "sessionStatus": str(session["status"] or "") if session is not None else "",
            "expected": expected,
            "arrived": arrived,
            "complete": expected > 0 and arrived >= expected and len(rows) >= expected,
            "reports": reports,
        }

    def fail_child_command_dispatches_for_run(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int | None,
        error_text: str,
    ) -> list[dict[str, Any]]:
        if conversation_id is None:
            return []
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        failed: list[dict[str, Any]] = []
        touched_sessions: set[str] = set()
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT id, session_id, document_name, parent_id, child_id
                FROM child_command_dispatches
                WHERE document_name = ?
                  AND child_id = ?
                  AND conversation_id = ?
                  AND status NOT IN ('completed', 'delegated', 'failed', 'cancelled', 'skipped')
                """,
                (document_name, powan_id, int(conversation_id)),
            ).fetchall()
            for row in rows:
                dispatch_id = int(row["id"])
                session_id = str(row["session_id"])
                touched_sessions.add(session_id)
                connection.execute(
                    """
                    UPDATE child_command_dispatches
                    SET status = 'failed',
                        error_text = ?,
                        replied_at = COALESCE(replied_at, ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (error_text, now, now, dispatch_id),
                )
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'reconciled-failed', ?, ?)
                    """,
                    (
                        session_id,
                        dispatch_id,
                        row["document_name"],
                        row["parent_id"],
                        row["child_id"],
                        json.dumps({"error": error_text}, ensure_ascii=False, separators=(",", ":")),
                        now,
                    ),
                )
                failed.append(
                    {
                        "id": dispatch_id,
                        "sessionId": session_id,
                        "childId": row["child_id"],
                        "conversationId": int(conversation_id),
                    }
                )
            for session_id in touched_sessions:
                remaining = connection.execute(
                    """
                    SELECT COUNT(*) AS count
                    FROM child_command_dispatches
                    WHERE document_name = ?
                      AND session_id = ?
                      AND status NOT IN ('completed', 'delegated', 'failed', 'cancelled', 'skipped')
                    """,
                    (document_name, session_id),
                ).fetchone()
                if int(remaining["count"] if remaining is not None else 0) > 0:
                    continue
                session = connection.execute(
                    """
                    SELECT parent_id, status
                    FROM child_command_sessions
                    WHERE document_name = ? AND id = ?
                    """,
                    (document_name, session_id),
                ).fetchone()
                if session is None or session["status"] in {"completed", "failed", "cancelled"}:
                    continue
                connection.execute(
                    """
                    UPDATE child_command_sessions
                    SET status = 'failed',
                        updated_at = ?,
                        completed_at = COALESCE(completed_at, ?)
                    WHERE document_name = ? AND id = ?
                    """,
                    (now, now, document_name, session_id),
                )
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, NULL, ?, ?, NULL, 'session-reconciled-failed', ?, ?)
                    """,
                    (
                        session_id,
                        document_name,
                        session["parent_id"],
                        json.dumps({"error": error_text}, ensure_ascii=False, separators=(",", ":")),
                        now,
                    ),
                )
        if failed:
            self.log_event(
                "warn",
                "powan-db-reconcile-child-dispatches",
                {
                    "project": self.safe_project_name(project),
                    "file": document_name,
                    "nodeId": powan_id,
                    "conversationId": int(conversation_id),
                    "count": len(failed),
                },
                )
        return failed

    def cancel_child_command_dispatches_for_run(
        self,
        project: str,
        document_name: str,
        powan_id: str,
        conversation_id: int | None,
        reason: str,
    ) -> list[dict[str, Any]]:
        if conversation_id is None:
            return []
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        cancelled: list[dict[str, Any]] = []
        touched_sessions: set[str] = set()
        with self.session(project) as connection:
            rows = connection.execute(
                """
                SELECT id, session_id, document_name, parent_id, child_id
                FROM child_command_dispatches
                WHERE document_name = ?
                  AND child_id = ?
                  AND conversation_id = ?
                  AND status NOT IN ('completed', 'delegated', 'failed', 'cancelled', 'skipped')
                """,
                (document_name, powan_id, int(conversation_id)),
            ).fetchall()
            for row in rows:
                dispatch_id = int(row["id"])
                session_id = str(row["session_id"])
                touched_sessions.add(session_id)
                connection.execute(
                    """
                    UPDATE child_command_dispatches
                    SET status = 'cancelled',
                        error_text = ?,
                        replied_at = COALESCE(replied_at, ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (reason, now, now, dispatch_id),
                )
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'cancelled', ?, ?)
                    """,
                    (
                        session_id,
                        dispatch_id,
                        row["document_name"],
                        row["parent_id"],
                        row["child_id"],
                        json.dumps({"reason": reason}, ensure_ascii=False, separators=(",", ":")),
                        now,
                    ),
                )
                cancelled.append(
                    {
                        "id": dispatch_id,
                        "sessionId": session_id,
                        "childId": row["child_id"],
                        "conversationId": int(conversation_id),
                    }
                )
            for session_id in touched_sessions:
                remaining = connection.execute(
                    """
                    SELECT COUNT(*) AS count
                    FROM child_command_dispatches
                    WHERE document_name = ?
                      AND session_id = ?
                      AND status NOT IN ('completed', 'delegated', 'failed', 'cancelled', 'skipped')
                    """,
                    (document_name, session_id),
                ).fetchone()
                if int(remaining["count"] if remaining is not None else 0) > 0:
                    continue
                session = connection.execute(
                    """
                    SELECT parent_id, status
                    FROM child_command_sessions
                    WHERE document_name = ? AND id = ?
                    """,
                    (document_name, session_id),
                ).fetchone()
                if session is None or session["status"] in {"completed", "failed", "cancelled"}:
                    continue
                connection.execute(
                    """
                    UPDATE child_command_sessions
                    SET status = 'cancelled',
                        updated_at = ?,
                        completed_at = COALESCE(completed_at, ?)
                    WHERE document_name = ? AND id = ?
                    """,
                    (now, now, document_name, session_id),
                )
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, NULL, ?, ?, NULL, 'session-cancelled', ?, ?)
                    """,
                    (
                        session_id,
                        document_name,
                        session["parent_id"],
                        json.dumps({"reason": reason}, ensure_ascii=False, separators=(",", ":")),
                        now,
                    ),
                )
        if cancelled:
            self.log_event(
                "info",
                "powan-db-cancel-child-dispatches",
                {
                    "project": self.safe_project_name(project),
                    "file": document_name,
                    "nodeId": powan_id,
                    "conversationId": int(conversation_id),
                    "count": len(cancelled),
                },
            )
        return cancelled

    def cancel_child_command_dispatches_for_children(
        self,
        project: str,
        document_name: str,
        child_ids: set[str],
        reason: str,
    ) -> list[dict[str, Any]]:
        clean_child_ids = sorted({str(child_id).strip() for child_id in child_ids if str(child_id).strip()})
        if not clean_child_ids:
            return []
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        placeholders = ",".join("?" for _ in clean_child_ids)
        cancelled: list[dict[str, Any]] = []
        touched_sessions: set[str] = set()
        with self.session(project) as connection:
            rows = connection.execute(
                f"""
                SELECT id, session_id, document_name, parent_id, child_id, conversation_id
                FROM child_command_dispatches
                WHERE document_name = ?
                  AND child_id IN ({placeholders})
                  AND status NOT IN ('completed', 'delegated', 'failed', 'cancelled', 'skipped')
                """,
                (document_name, *clean_child_ids),
            ).fetchall()
            for row in rows:
                dispatch_id = int(row["id"])
                session_id = str(row["session_id"])
                touched_sessions.add(session_id)
                connection.execute(
                    """
                    UPDATE child_command_dispatches
                    SET status = 'cancelled',
                        error_text = ?,
                        replied_at = COALESCE(replied_at, ?),
                        updated_at = ?
                    WHERE id = ?
                    """,
                    (reason, now, now, dispatch_id),
                )
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, ?, ?, ?, ?, 'cancelled', ?, ?)
                    """,
                    (
                        session_id,
                        dispatch_id,
                        row["document_name"],
                        row["parent_id"],
                        row["child_id"],
                        json.dumps({"reason": reason}, ensure_ascii=False, separators=(",", ":")),
                        now,
                    ),
                )
                cancelled.append(
                    {
                        "id": dispatch_id,
                        "sessionId": session_id,
                        "childId": row["child_id"],
                        "conversationId": int(row["conversation_id"]) if row["conversation_id"] is not None else None,
                    }
                )
            for session_id in touched_sessions:
                remaining = connection.execute(
                    """
                    SELECT COUNT(*) AS count
                    FROM child_command_dispatches
                    WHERE document_name = ?
                      AND session_id = ?
                      AND status NOT IN ('completed', 'delegated', 'failed', 'cancelled', 'skipped')
                    """,
                    (document_name, session_id),
                ).fetchone()
                if int(remaining["count"] if remaining is not None else 0) > 0:
                    continue
                session = connection.execute(
                    """
                    SELECT parent_id, status
                    FROM child_command_sessions
                    WHERE document_name = ? AND id = ?
                    """,
                    (document_name, session_id),
                ).fetchone()
                if session is None or session["status"] in {"completed", "failed", "cancelled"}:
                    continue
                connection.execute(
                    """
                    UPDATE child_command_sessions
                    SET status = 'cancelled',
                        updated_at = ?,
                        completed_at = COALESCE(completed_at, ?)
                    WHERE document_name = ? AND id = ?
                    """,
                    (now, now, document_name, session_id),
                )
                connection.execute(
                    """
                    INSERT INTO child_command_events(
                      session_id, dispatch_id, document_name, parent_id, child_id,
                      event_type, payload_json, created_at
                    )
                    VALUES (?, NULL, ?, ?, NULL, 'session-cancelled', ?, ?)
                    """,
                    (
                        session_id,
                        document_name,
                        session["parent_id"],
                        json.dumps({"reason": reason}, ensure_ascii=False, separators=(",", ":")),
                        now,
                    ),
                )
        if cancelled:
            self.log_event(
                "info",
                "powan-db-cancel-child-dispatches-for-children",
                {
                    "project": self.safe_project_name(project),
                    "file": document_name,
                    "nodeIds": clean_child_ids,
                    "count": len(cancelled),
                },
            )
        return cancelled

    def record_api_action(
        self,
        project: str,
        document_name: str,
        powan_id: str | None,
        action: str,
        status: str,
        request_payload: dict[str, Any] | list[Any] | None = None,
        response_payload: dict[str, Any] | list[Any] | None = None,
        error_text: str = "",
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name)
        now = datetime.now().isoformat(timespec="milliseconds")
        request_json = json.dumps(request_payload or {}, ensure_ascii=False, separators=(",", ":"))
        response_json = json.dumps(response_payload or {}, ensure_ascii=False, separators=(",", ":"))
        with self.session(project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO api_action_logs(
                  document_name, powan_id, action, status, request_json,
                  response_json, error_text, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document_name,
                    powan_id,
                    action,
                    status,
                    request_json,
                    response_json,
                    error_text,
                    now,
                ),
            )
            log_id = int(cursor.lastrowid)
        self.log_event(
            "info" if status == "completed" else "error",
            "powan-db-record-api-action",
            {
                "message": f"api action recorded: {action}/{status} #{log_id}",
                "project": self.safe_project_name(project),
                "file": document_name,
                "nodeId": powan_id,
                "action": action,
                "status": status,
                "logId": log_id,
                "error": error_text[:240] if error_text else "",
            },
        )
        return {
            "id": log_id,
            "documentName": document_name,
            "powanId": powan_id,
            "action": action,
            "status": status,
            "createdAt": now,
        }

    def list_api_action_logs(
        self,
        project: str,
        document_name: str | None = None,
        powan_id: str | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        document_name = self.safe_powan_name(document_name or self.default_file)
        clean_limit = min(1000, max(1, int(limit)))
        params: list[Any] = [document_name]
        where = ["document_name = ?"]
        if powan_id:
            where.append("powan_id = ?")
            params.append(powan_id)
        params.append(clean_limit)
        with self.session(project) as connection:
            rows = connection.execute(
                f"""
                SELECT id, document_name, powan_id, action, status,
                       request_json, response_json, error_text, created_at
                FROM api_action_logs
                WHERE {" AND ".join(where)}
                ORDER BY id DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        logs: list[dict[str, Any]] = []
        for row in rows:
            try:
                request_payload = json.loads(row["request_json"])
            except json.JSONDecodeError:
                request_payload = {}
            try:
                response_payload = json.loads(row["response_json"])
            except json.JSONDecodeError:
                response_payload = {}
            logs.append(
                {
                    "id": int(row["id"]),
                    "documentName": row["document_name"],
                    "powanId": row["powan_id"],
                    "action": row["action"],
                    "status": row["status"],
                    "request": request_payload,
                    "response": response_payload,
                    "error": row["error_text"],
                    "createdAt": row["created_at"],
                }
            )
        return {
            "project": self.safe_project_name(project),
            "file": document_name,
            "logs": logs,
        }
