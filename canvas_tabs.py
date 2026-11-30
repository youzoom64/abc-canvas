from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4


class CanvasTabRegistry:
    """In-memory registry used to reuse one live browser tab per project."""

    def __init__(
        self,
        *,
        # Chrome may throttle background-tab timers to roughly one wake-up per
        # minute. Keep the registry alive long enough for a Canvas tab that is
        # behind ChatGPT to resume polling instead of opening a duplicate tab.
        stale_after_seconds: float = 180.0,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.stale_after_seconds = max(2.0, float(stale_after_seconds))
        self._time_fn = time_fn
        self._lock = threading.RLock()
        self._tabs: dict[str, dict[str, Any]] = {}
        self._commands: dict[str, list[dict[str, Any]]] = {}
        self._sequence = 0

    @staticmethod
    def _text(value: Any) -> str:
        return str(value or "").strip()

    def _prune_locked(self, now: float) -> list[str]:
        stale = [
            tab_id
            for tab_id, tab in self._tabs.items()
            if now - float(tab.get("lastSeen") or 0.0) > self.stale_after_seconds
        ]
        for tab_id in stale:
            self._tabs.pop(tab_id, None)
            self._commands.pop(tab_id, None)
        return stale

    def register(self, *, tab_id: str, project: str, file: str) -> dict[str, Any]:
        clean_tab_id = self._text(tab_id)
        clean_project = self._text(project)
        clean_file = self._text(file) or "project.powan"
        if not clean_tab_id:
            raise ValueError("tab_id is required")
        if not clean_project:
            raise ValueError("project is required")
        now = self._time_fn()
        with self._lock:
            self._prune_locked(now)
            previous = self._tabs.get(clean_tab_id)
            registered_at = float(previous.get("registeredAt") or now) if previous else now
            self._tabs[clean_tab_id] = {
                "tabId": clean_tab_id,
                "project": clean_project,
                "file": clean_file,
                "registeredAt": registered_at,
                "lastSeen": now,
            }
            self._commands.setdefault(clean_tab_id, [])
            duplicates = sorted(
                other_id
                for other_id, tab in self._tabs.items()
                if other_id != clean_tab_id and tab.get("project") == clean_project
            )
        return {
            "status": "registered",
            "tabId": clean_tab_id,
            "project": clean_project,
            "file": clean_file,
            "duplicateTabIds": duplicates,
        }

    def heartbeat(self, *, tab_id: str, project: str = "", file: str = "") -> dict[str, Any]:
        clean_tab_id = self._text(tab_id)
        now = self._time_fn()
        with self._lock:
            self._prune_locked(now)
            tab = self._tabs.get(clean_tab_id)
            if tab is None:
                if not self._text(project):
                    return {"status": "missing", "tabId": clean_tab_id}
                return self.register(tab_id=clean_tab_id, project=project, file=file)
            if self._text(project):
                tab["project"] = self._text(project)
            if self._text(file):
                tab["file"] = self._text(file)
            tab["lastSeen"] = now
            return {
                "status": "alive",
                "tabId": clean_tab_id,
                "project": tab["project"],
                "file": tab["file"],
            }

    def unregister(self, tab_id: str) -> bool:
        clean_tab_id = self._text(tab_id)
        with self._lock:
            existed = clean_tab_id in self._tabs
            self._tabs.pop(clean_tab_id, None)
            self._commands.pop(clean_tab_id, None)
            return existed

    @staticmethod
    def canvas_url(
        *,
        project: str,
        file: str,
        node_id: str = "",
        conversation_id: int | None = None,
    ) -> str:
        params: dict[str, Any] = {"project": project, "file": file}
        if node_id:
            params["node"] = node_id
        if conversation_id is not None:
            params["conversationId"] = int(conversation_id)
        return "/canvas?" + urlencode(params)

    def request_open(
        self,
        *,
        project: str,
        file: str,
        node_id: str = "",
        conversation_id: int | None = None,
    ) -> dict[str, Any]:
        clean_project = self._text(project)
        clean_file = self._text(file) or "project.powan"
        if not clean_project:
            raise ValueError("project is required")
        now = self._time_fn()
        with self._lock:
            stale = self._prune_locked(now)
            candidates = [tab for tab in self._tabs.values() if tab.get("project") == clean_project]
            if not candidates:
                return {
                    "status": "new-tab-required",
                    "reused": False,
                    "project": clean_project,
                    "file": clean_file,
                    "url": self.canvas_url(
                        project=clean_project,
                        file=clean_file,
                        node_id=self._text(node_id),
                        conversation_id=conversation_id,
                    ),
                    "staleTabIds": stale,
                    "duplicateTabIds": [],
                }
            target = max(candidates, key=lambda tab: (float(tab.get("lastSeen") or 0.0), str(tab.get("tabId") or "")))
            target_id = str(target["tabId"])
            duplicate_ids = sorted(str(tab["tabId"]) for tab in candidates if str(tab["tabId"]) != target_id)
            self._sequence += 1
            command = {
                "sequence": self._sequence,
                "commandId": f"canvas-open-{uuid4().hex}",
                "type": "navigate",
                "project": clean_project,
                "file": clean_file,
                "nodeId": self._text(node_id),
                "conversationId": conversation_id,
                "url": self.canvas_url(
                    project=clean_project,
                    file=clean_file,
                    node_id=self._text(node_id),
                    conversation_id=conversation_id,
                ),
            }
            queue = self._commands.setdefault(target_id, [])
            queue.append(command)
            if len(queue) > 64:
                del queue[:-64]
        return {
            "status": "reused",
            "reused": True,
            "project": clean_project,
            "file": clean_file,
            "targetTabId": target_id,
            "duplicateTabIds": duplicate_ids,
            "staleTabIds": stale,
            "command": command,
            "url": command["url"],
        }

    def poll(
        self,
        *,
        tab_id: str,
        after_sequence: int = 0,
        project: str = "",
        file: str = "",
    ) -> dict[str, Any]:
        heartbeat = self.heartbeat(tab_id=tab_id, project=project, file=file)
        clean_tab_id = self._text(tab_id)
        with self._lock:
            commands = [
                dict(command)
                for command in self._commands.get(clean_tab_id, [])
                if int(command.get("sequence") or 0) > int(after_sequence or 0)
            ]
        return {
            "status": heartbeat.get("status", "missing"),
            "tabId": clean_tab_id,
            "commands": commands,
            "latestSequence": max(
                [int(after_sequence or 0), *[int(command.get("sequence") or 0) for command in commands]]
            ),
        }

    def snapshot(self) -> list[dict[str, Any]]:
        now = self._time_fn()
        with self._lock:
            self._prune_locked(now)
            return [dict(tab) for tab in self._tabs.values()]
