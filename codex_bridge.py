from __future__ import annotations

import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
import time
import ctypes
import ctypes.wintypes
import hashlib
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4

from powan_context import build_powan_context, child_agent_creation_decision


def log_content_metadata(value: Any, prefix: str, *, exception_type: str = "") -> dict[str, Any]:
    if isinstance(value, bytes):
        value_type = "bytes"
        encoded = value
        length = len(value)
    else:
        value_type = type(value).__name__
        text = str(value or "")
        encoded = text.encode("utf-8", errors="replace")
        length = len(text)
    metadata: dict[str, Any] = {
        f"{prefix}Type": value_type,
        f"{prefix}Length": length,
        f"{prefix}Sha256": hashlib.sha256(encoded).hexdigest(),
    }
    if exception_type:
        metadata["exceptionType"] = str(exception_type)
    return metadata


def log_exception_metadata(exc: BaseException, prefix: str = "error") -> dict[str, Any]:
    return log_content_metadata(exc, prefix, exception_type=type(exc).__name__)


@dataclass
class CodexRunResult:
    text: str
    thread_id: str | None
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    resumed: bool
    command: list[str]
    input_chars: int = 0
    retry_count: int = 0
    trimmed_chars: int = 0
    turn_count: int = 0
    cancelled: bool = False
    early_completed: bool = False
    early_complete_reason: str = ""
    terminal_event: str = ""
    logical_completed: bool = False
    terminal_cleanup_forced: bool = False
    resume_recovery_attempted: bool = False
    resume_recovery_source_thread_id: str = ""
    resume_recovery_thread_id: str = ""
    output_path: str = ""


@dataclass
class CodexThreadForkResult:
    thread_id: str
    source_thread_id: str
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int
    command: list[str]


class CodexPowanBridge:
    def __init__(
        self,
        log_event,
        timeout_seconds: int | None = None,
        terminal_grace_seconds: float = 2.0,
        heartbeat_interval_seconds: float = 10.0,
    ) -> None:
        self.log_event = log_event
        self.timeout_seconds = timeout_seconds
        self.terminal_grace_seconds = max(0.0, float(terminal_grace_seconds))
        self.heartbeat_interval_seconds = max(1.0, float(heartbeat_interval_seconds))
        self.active_processes: dict[str, subprocess.Popen[str]] = {}
        self.active_runs: dict[str, dict[str, Any]] = {}
        self.cancelled_keys: set[str] = set()
        self.process_lock = threading.RLock()
        self._codex_command_cache = ""
        self._codex_command_cache_override = ""

    def codex_command_version(self, command: str) -> tuple[str, tuple[int, int, int, int, int]]:
        try:
            result = subprocess.run(
                [command, "--version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return "", (-1, -1, -1, -1, -1)
        version_text = str(result.stdout or result.stderr or "").strip().splitlines()
        clean_version = version_text[0].strip() if version_text else ""
        match = re.search(r"(\d+)\.(\d+)\.(\d+)(?:-([A-Za-z]+)\.(\d+))?", clean_version)
        if not match:
            return clean_version, (-1, -1, -1, -1, -1)
        prerelease = str(match.group(4) or "")
        prerelease_number = int(match.group(5) or 0)
        return clean_version, (
            int(match.group(1)),
            int(match.group(2)),
            int(match.group(3)),
            1 if not prerelease else 0,
            prerelease_number,
        )

    def resolve_codex_command(self) -> str:
        override = str(os.environ.get("ABC_CANVAS_CODEX_COMMAND") or "").strip().strip('"')
        if self._codex_command_cache and self._codex_command_cache_override == override:
            return self._codex_command_cache

        if override:
            override_path = Path(override).expanduser()
            resolved_override = str(override_path) if override_path.is_file() else str(shutil.which(override) or "")
            if resolved_override:
                version, _version_key = self.codex_command_version(resolved_override)
                self._codex_command_cache = resolved_override
                self._codex_command_cache_override = override
                self.log_event(
                    "info",
                    "codex-command-selected",
                    {"path": resolved_override, "version": version, "source": "environment-override"},
                )
                return resolved_override
            self.log_event(
                "warn",
                "codex-command-override-not-found",
                {"path": override},
            )

        candidates: list[str] = []
        home = Path.home()
        local_app_data = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        known_searches = [
            (local_app_data / "OpenAI" / "Codex" / "bin", "*/codex.exe"),
            (home / ".vscode" / "extensions", "openai.chatgpt-*/bin/windows-x86_64/codex.exe"),
        ]
        for root, pattern in known_searches:
            if root.is_dir():
                candidates.extend(str(path) for path in root.glob(pattern))
        for command_name in ("codex.exe", "codex.cmd", "codex"):
            resolved = shutil.which(command_name)
            if resolved:
                candidates.append(str(resolved))

        unique_candidates: list[str] = []
        seen: set[str] = set()
        for candidate in candidates:
            key = os.path.normcase(os.path.abspath(candidate))
            if key in seen:
                continue
            seen.add(key)
            unique_candidates.append(candidate)

        inspected: list[tuple[tuple[int, int, int, int, int], float, str, str]] = []
        for candidate in unique_candidates:
            version, version_key = self.codex_command_version(candidate)
            try:
                modified_at = Path(candidate).stat().st_mtime
            except OSError:
                modified_at = 0.0
            inspected.append((version_key, modified_at, candidate, version))
        if inspected:
            _version_key, _modified_at, selected, selected_version = max(inspected, key=lambda item: (item[0], item[1]))
        else:
            selected = "codex"
            selected_version = ""
        self._codex_command_cache = selected
        self._codex_command_cache_override = override
        self.log_event(
            "info",
            "codex-command-selected",
            {
                "path": selected,
                "version": selected_version,
                "source": "highest-installed-version" if inspected else "path-fallback",
                "candidateCount": len(inspected),
            },
        )
        return selected

    def cancel_key(self, project: str, document_name: str, node_id: str) -> str:
        return f"{project}\n{document_name}\n{node_id}"

    def codex_event_context(self, tool_env: dict[str, str] | None) -> dict[str, str]:
        if not tool_env:
            return {}
        return {
            "project": tool_env.get("ABC_POWAN_PROJECT", ""),
            "file": tool_env.get("ABC_POWAN_FILE", ""),
            "nodeId": tool_env.get("ABC_POWAN_NODE_ID", ""),
            "source": tool_env.get("ABC_POWAN_SOURCE", ""),
            "originWorkflowStage": tool_env.get("ABC_POWAN_ORIGIN_WORKFLOW_STAGE", ""),
        }

    def process_tree_identity(self, root_pid: int) -> dict[int, str]:
        """Snapshot a Windows process tree as PID -> creation marker.

        Cancellation waits on these exact identities after ``taskkill /T``.
        A PID reused after the snapshot is therefore never mistaken for the
        Codex child that belonged to this run.
        """
        clean_root = int(root_pid)
        if clean_root <= 0:
            return {}
        if os.name != "nt":
            marker = self.process_creation_marker(clean_root)
            return {clean_root: marker} if marker else {}
        command = (
            "$rows = @(Get-CimInstance Win32_Process | "
            "Select-Object ProcessId,ParentProcessId); "
            "$rows | ConvertTo-Json -Compress"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            payload = json.loads(str(result.stdout or "[]").strip() or "[]") if result.returncode == 0 else []
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            payload = []
        if isinstance(payload, dict):
            payload = [payload]
        children_by_parent: dict[int, list[int]] = {}
        for item in payload if isinstance(payload, list) else []:
            if not isinstance(item, dict):
                continue
            try:
                child_pid = int(item.get("ProcessId") or 0)
                parent_pid = int(item.get("ParentProcessId") or 0)
            except (TypeError, ValueError):
                continue
            if child_pid > 0:
                children_by_parent.setdefault(parent_pid, []).append(child_pid)
        identities: dict[int, str] = {}
        frontier = [clean_root]
        seen: set[int] = set()
        while frontier:
            current = frontier.pop()
            if current in seen:
                continue
            seen.add(current)
            marker = self.process_creation_marker(current)
            if marker:
                identities[current] = marker
            frontier.extend(children_by_parent.get(current, []))
        return identities

    def terminate_pid_tree(self, pid: int) -> dict[str, Any]:
        clean_pid = int(pid)
        if clean_pid <= 0:
            return {"pid": clean_pid, "alreadyExited": True, "treeKill": False}
        if not self.is_pid_running(clean_pid):
            return {"pid": clean_pid, "alreadyExited": True, "treeKill": False}
        if os.name == "nt":
            tree_identity = self.process_tree_identity(clean_pid)
            command = ["taskkill", "/PID", str(clean_pid), "/T", "/F"]
            try:
                result = subprocess.run(
                    command,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                deadline = time.monotonic() + 3.0
                remaining: list[int] = []
                while True:
                    remaining = [
                        tree_pid
                        for tree_pid, marker in tree_identity.items()
                        if self.is_pid_running(tree_pid)
                        and self.process_creation_marker(tree_pid) == marker
                    ]
                    if not remaining or time.monotonic() >= deadline:
                        break
                    time.sleep(0.05)
                fallback_kill = False
                fallback_error = ""
                return {
                    "pid": clean_pid,
                    "treeKill": True,
                    "taskkillReturncode": result.returncode,
                    **log_content_metadata(result.stdout or "", "taskkillStdout"),
                    **log_content_metadata(result.stderr or "", "taskkillStderr"),
                    "fallbackKill": fallback_kill,
                    "fallbackError": fallback_error,
                    "treeProcessCount": len(tree_identity),
                    "treeExitObserved": not remaining,
                    "remainingTreePids": remaining,
                }
            except (OSError, subprocess.TimeoutExpired) as exc:
                return {
                    "pid": clean_pid,
                    "treeKill": False,
                    "fallbackKill": False,
                    **log_exception_metadata(exc),
                    "fallbackError": "",
                }
        try:
            os.kill(clean_pid, 15)
        except OSError as exc:
            return {"pid": clean_pid, "treeKill": False, "terminated": False, **log_exception_metadata(exc)}
        return {"pid": clean_pid, "treeKill": False, "terminated": True}

    def terminate_process_tree(self, process: subprocess.Popen[str]) -> dict[str, Any]:
        pid = process.pid
        if process.poll() is not None:
            return {"pid": pid, "alreadyExited": True, "treeKill": False}
        kill_info = self.terminate_pid_tree(pid)
        if os.name == "nt" and not bool(kill_info.get("alreadyExited")) and int(kill_info.get("taskkillReturncode") or 0) != 0:
            fallback_error_metadata: dict[str, Any] = {}
            fallback_kill = False
            time.sleep(0.2)
            if process.poll() is None:
                try:
                    process.kill()
                    fallback_kill = True
                except OSError as exc:
                    fallback_error_metadata = log_exception_metadata(exc, "fallbackError")
            kill_info = {**kill_info, "fallbackKill": fallback_kill, **fallback_error_metadata}
        return kill_info

    def process_creation_marker(self, pid: int) -> str:
        clean_pid = int(pid)
        if clean_pid <= 0:
            return ""
        if os.name == "nt":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            process_query_limited_information = 0x1000
            kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
            kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
            kernel32.GetProcessTimes.argtypes = [
                ctypes.wintypes.HANDLE,
                ctypes.POINTER(ctypes.wintypes.FILETIME),
                ctypes.POINTER(ctypes.wintypes.FILETIME),
                ctypes.POINTER(ctypes.wintypes.FILETIME),
                ctypes.POINTER(ctypes.wintypes.FILETIME),
            ]
            kernel32.GetProcessTimes.restype = ctypes.wintypes.BOOL
            kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
            kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
            handle = kernel32.OpenProcess(process_query_limited_information, False, clean_pid)
            if not handle:
                return ""
            try:
                created = ctypes.wintypes.FILETIME()
                exited = ctypes.wintypes.FILETIME()
                kernel = ctypes.wintypes.FILETIME()
                user = ctypes.wintypes.FILETIME()
                if not kernel32.GetProcessTimes(
                    handle,
                    ctypes.byref(created),
                    ctypes.byref(exited),
                    ctypes.byref(kernel),
                    ctypes.byref(user),
                ):
                    return ""
                value = (int(created.dwHighDateTime) << 32) | int(created.dwLowDateTime)
                return f"win-filetime:{value}"
            finally:
                kernel32.CloseHandle(handle)
        try:
            fields = (Path("/proc") / str(clean_pid) / "stat").read_text(encoding="utf-8").split()
        except OSError:
            return ""
        return f"proc-start:{fields[21]}" if len(fields) > 21 else ""

    def process_snapshot(self, pid: int) -> dict[str, Any]:
        clean_pid = int(pid)
        if clean_pid <= 0 or not self.is_pid_running(clean_pid):
            return {"pid": clean_pid, "running": False}
        marker = self.process_creation_marker(clean_pid)
        if os.name != "nt":
            command_path = Path("/proc") / str(clean_pid) / "cmdline"
            try:
                command_line = command_path.read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace").strip()
            except OSError:
                command_line = ""
            return {
                "pid": clean_pid,
                "running": True,
                "commandLine": command_line,
                "creationMarker": marker,
                "createdAt": "",
            }
        command = (
            f"$p = Get-CimInstance Win32_Process -Filter 'ProcessId={clean_pid}'; "
            "if ($p) { $p | Select-Object ProcessId,CreationDate,CommandLine | ConvertTo-Json -Compress }"
        )
        try:
            result = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            payload = json.loads(str(result.stdout or "{}").strip() or "{}") if result.returncode == 0 else {}
        except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
            payload = {}
        return {
            "pid": clean_pid,
            "running": True,
            "commandLine": str(payload.get("CommandLine") or ""),
            "creationMarker": marker,
            "createdAt": str(payload.get("CreationDate") or ""),
        }

    def output_path_from_command_line(self, command_line: str) -> str:
        match = re.search(r'(?:^|\s)-o\s+(?:"([^"]+)"|(\S+))', str(command_line or ""), flags=re.IGNORECASE)
        return str((match.group(1) or match.group(2)) if match else "").strip()

    def terminate_owned_pid(self, pid: int, expected_creation_marker: str) -> dict[str, Any]:
        clean_pid = int(pid)
        expected = str(expected_creation_marker or "").strip()
        actual = self.process_creation_marker(clean_pid)
        if not expected or not actual or actual != expected:
            return {
                "pid": clean_pid,
                "treeKill": False,
                "ownershipVerified": False,
                "expectedCreationMarker": expected,
                "actualCreationMarker": actual,
            }
        return {
            **self.terminate_pid_tree(clean_pid),
            "ownershipVerified": True,
            "expectedCreationMarker": expected,
            "actualCreationMarker": actual,
        }

    def cancel(
        self,
        *,
        project: str,
        document_name: str,
        node_id: str,
        run_id: int | None = None,
    ) -> dict[str, Any]:
        key = self.cancel_key(project, document_name, node_id)
        with self.process_lock:
            process = self.active_processes.get(key)
            active_run = self.active_runs.get(key)
            if run_id is not None:
                active_run_id = int(active_run.get("runId") or 0) if active_run else None
                if active_run_id != int(run_id):
                    return {
                        "cancelled": False,
                        "running": False,
                        "runId": int(run_id),
                        "activeRunId": active_run_id,
                        "ownershipVerified": False,
                        "reason": "run-mismatch",
                    }
            if not process or process.poll() is not None:
                return {
                    "cancelled": False,
                    "running": False,
                    **({"runId": int(run_id)} if run_id is not None else {}),
                }
            self.cancelled_keys.add(key)
            pid = process.pid
        try:
            kill_info = self.terminate_process_tree(process)
        except OSError as exc:
            error_metadata = log_exception_metadata(exc)
            self.log_event(
                "warn",
                "codex-exec-cancel-failed",
                {"project": project, "file": document_name, "nodeId": node_id, "pid": pid, **error_metadata},
            )
            return {
                "cancelled": False,
                "running": True,
                "pid": pid,
                **({"runId": int(run_id)} if run_id is not None else {}),
                **error_metadata,
            }
        self.log_event(
            "info",
            "codex-exec-cancel-requested",
            {"project": project, "file": document_name, "nodeId": node_id, **kill_info},
        )
        return {
            "cancelled": True,
            "running": True,
            **({"runId": int(run_id)} if run_id is not None else {}),
            **kill_info,
        }

    def begin_active_run(
        self,
        *,
        project: str,
        document_name: str,
        node_id: str,
        run_id: int | None,
    ) -> bool:
        if run_id is None:
            return True
        key = self.cancel_key(project, document_name, node_id)
        with self.process_lock:
            existing = self.active_runs.get(key)
            if (
                existing
                and existing.get("runId") != int(run_id)
            ):
                return False
            self.active_runs[key] = {
                "runId": int(run_id),
                "project": project,
                "documentName": document_name,
                "nodeId": node_id,
                "pid": None,
                "startedAt": time.monotonic(),
            }
        return True

    def active_run_conflicts(
        self,
        *,
        project: str,
        document_name: str,
        node_id: str,
        run_id: int | None,
    ) -> bool:
        if run_id is None:
            return False
        key = self.cancel_key(project, document_name, node_id)
        with self.process_lock:
            active = self.active_runs.get(key)
            return bool(active and active.get("runId") != int(run_id))

    def end_active_run(
        self,
        *,
        project: str,
        document_name: str,
        node_id: str,
        run_id: int | None,
    ) -> None:
        if run_id is None:
            return
        key = self.cancel_key(project, document_name, node_id)
        with self.process_lock:
            active = self.active_runs.get(key)
            if active and active.get("runId") == int(run_id):
                self.active_runs.pop(key, None)

    def mark_active_run_process(
        self,
        *,
        project: str,
        document_name: str,
        node_id: str,
        run_id: int | None,
        pid: int,
    ) -> None:
        if run_id is None:
            return
        key = self.cancel_key(project, document_name, node_id)
        with self.process_lock:
            active = self.active_runs.get(key)
            if active and active.get("runId") == int(run_id):
                active["pid"] = int(pid)

    def is_agent_run_active(
        self,
        *,
        project: str,
        document_name: str,
        node_id: str,
        run_id: int | None,
    ) -> bool:
        if run_id is None:
            return False
        info = self.active_run_info(
            project=project,
            document_name=document_name,
            node_id=node_id,
            run_id=run_id,
        )
        if info is None:
            return False
        if info.get("processRunning"):
            return True
        pid = int(info.get("pid") or 0)
        # A run is registered immediately before Popen.  Once a PID has been
        # attached, however, a dead process must never remain active merely
        # because the outer run wrapper has not reached its finally block yet.
        return pid <= 0 or self.is_pid_running(pid)

    def active_run_info(
        self,
        *,
        project: str,
        document_name: str,
        node_id: str,
        run_id: int | None,
    ) -> dict[str, Any] | None:
        if run_id is None:
            return None
        key = self.cancel_key(project, document_name, node_id)
        with self.process_lock:
            active = self.active_runs.get(key)
            if not active or active.get("runId") != int(run_id):
                return None
            process = self.active_processes.get(key)
            process_running = False
            pid = active.get("pid")
            if process is not None:
                process_running = process.poll() is None
                pid = process.pid
                if not process_running:
                    self.active_processes.pop(key, None)
                    self.active_runs.pop(key, None)
                    return None
            return {
                "runId": int(run_id),
                "pid": pid,
                "processRunning": process_running,
            }

    def is_pid_running(self, pid: int | None) -> bool:
        if not pid or int(pid) <= 0:
            return False
        clean_pid = int(pid)
        if os.name == "nt":
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            process_query_limited_information = 0x1000
            still_active = 259
            kernel32.OpenProcess.argtypes = [ctypes.wintypes.DWORD, ctypes.wintypes.BOOL, ctypes.wintypes.DWORD]
            kernel32.OpenProcess.restype = ctypes.wintypes.HANDLE
            kernel32.GetExitCodeProcess.argtypes = [ctypes.wintypes.HANDLE, ctypes.POINTER(ctypes.wintypes.DWORD)]
            kernel32.GetExitCodeProcess.restype = ctypes.wintypes.BOOL
            kernel32.CloseHandle.argtypes = [ctypes.wintypes.HANDLE]
            kernel32.CloseHandle.restype = ctypes.wintypes.BOOL
            handle = kernel32.OpenProcess(process_query_limited_information, False, clean_pid)
            if not handle:
                return False
            try:
                exit_code = ctypes.wintypes.DWORD()
                if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                    return False
                return int(exit_code.value) == still_active
            finally:
                kernel32.CloseHandle(handle)
        try:
            os.kill(clean_pid, 0)
        except OSError:
            return False
        return True

    @staticmethod
    def runtime_callback_ack(callback_result: Any) -> bool | None:
        if isinstance(callback_result, bool):
            return callback_result
        if isinstance(callback_result, dict) and "accepted" in callback_result:
            return bool(callback_result.get("accepted"))
        if isinstance(callback_result, dict) and "applied" in callback_result:
            return bool(callback_result.get("applied"))
        # ``None`` and untyped payloads are legacy notifications, not durable
        # acknowledgements.  They may drive process control but never permit
        # deletion of the recovery artifact.
        return None

    def emit_runtime_observation(
        self,
        on_runtime_update: Callable[[dict[str, Any]], Any] | None,
        values: dict[str, Any],
        *,
        tool_env: dict[str, str] | None,
        agent_run_id: int | None,
        level: str = "debug",
    ) -> bool | None:
        """Emit one observation only after its synchronous consumer accepts it.

        Runtime persistence belongs to the callback owner, never this bridge.
        Keeping the callback synchronous is intentional: terminal cleanup must
        not overtake acknowledgement of an ``attempt.terminal`` observation.
        """
        observation = dict(values)
        observation.setdefault("observationId", uuid4().hex)
        accepted: bool | None = None
        if on_runtime_update is not None:
            callback_result = on_runtime_update(observation)
            accepted = self.runtime_callback_ack(callback_result)
        self.log_event(
            level,
            "codex-runtime-observation-emitted",
            {
                **self.codex_event_context(tool_env),
                "runId": agent_run_id,
                "attemptNo": observation.get("attemptNo"),
                "stateEvent": observation.get("stateEvent"),
                "runtimeState": observation.get("runtimeState"),
                "terminalCandidate": observation.get("terminalCandidate"),
                "terminalEvent": observation.get("terminalEvent"),
                "threadId": observation.get("threadId"),
                "accepted": accepted,
            },
        )
        return accepted

    @staticmethod
    def result_output_file(result: CodexRunResult) -> Path | None:
        clean_path = str(result.output_path or "").strip()
        return Path(clean_path) if clean_path else None

    @staticmethod
    def abnormal_output_retention_reason(result: CodexRunResult) -> str:
        """Return why a final attempt output must remain monitor-recoverable."""
        returncode = int(result.returncode or 0)
        terminal_event = str(result.terminal_event or "").strip()
        if returncode == 75:
            return "terminal-observation-failed"
        if returncode == 127:
            return "process-start-failed"
        if not terminal_event and not result.cancelled and not result.early_completed:
            return "process-exited-without-terminal"
        return ""

    def retain_result_output(
        self,
        result: CodexRunResult,
        *,
        attempt_no: int,
        reason: str,
        tool_env: dict[str, str] | None,
        agent_run_id: int | None,
        level: str = "warn",
    ) -> None:
        output_file = self.result_output_file(result)
        if output_file is None or not output_file.exists():
            return
        self.log_event(
            level,
            "codex-output-file-retained",
            {
                **self.codex_event_context(tool_env),
                "runId": agent_run_id,
                "attemptNo": max(1, int(attempt_no)),
                "outputPath": str(output_file),
                "reason": str(reason or "recovery-required"),
                "returncode": int(result.returncode or 0),
                "terminalEvent": str(result.terminal_event or ""),
            },
        )

    def cleanup_result_output(
        self,
        result: CodexRunResult,
        *,
        attempt_no: int,
        reason: str,
        tool_env: dict[str, str] | None,
        agent_run_id: int | None,
        allow_abnormal: bool = False,
    ) -> bool:
        """Delete an output only after its durable replacement was accepted."""
        output_file = self.result_output_file(result)
        if output_file is None or not output_file.exists():
            return True
        retention_reason = self.abnormal_output_retention_reason(result)
        if retention_reason and not allow_abnormal:
            self.retain_result_output(
                result,
                attempt_no=attempt_no,
                reason=retention_reason,
                tool_env=tool_env,
                agent_run_id=agent_run_id,
            )
            return False
        try:
            output_file.unlink()
        except OSError as exc:
            self.log_event(
                "warn",
                "codex-output-file-cleanup-failed",
                {
                    **self.codex_event_context(tool_env),
                    "runId": agent_run_id,
                    "attemptNo": max(1, int(attempt_no)),
                    "outputPath": str(output_file),
                    "reason": str(reason or "terminal-accepted"),
                    **log_exception_metadata(exc),
                },
            )
            return False
        self.log_event(
            "info",
            "codex-output-file-cleaned",
            {
                **self.codex_event_context(tool_env),
                "runId": agent_run_id,
                "attemptNo": max(1, int(attempt_no)),
                "outputPath": str(output_file),
                "reason": str(reason or "terminal-accepted"),
            },
        )
        return True

    @staticmethod
    def committed_terminal_event(result: CodexRunResult) -> str:
        terminal_event = str(result.terminal_event or "").strip()
        if terminal_event in {"turn.completed", "turn.failed", "turn.cancelled", "turn.timeout"}:
            return terminal_event
        if result.cancelled:
            return "turn.cancelled"
        if int(result.returncode or 0) == 124:
            return "turn.timeout"
        if int(result.returncode or 0) == 0 and bool(result.text.strip()):
            return "turn.completed"
        return "turn.failed"

    @staticmethod
    def runtime_state_for_terminal(terminal_event: str) -> str:
        return {
            "turn.completed": "completed",
            "turn.cancelled": "cancelled",
            "turn.timeout": "failed",
            "turn.failed": "failed",
        }.get(str(terminal_event or ""), "failed")

    def emit_run_terminal_observation(
        self,
        result: CodexRunResult,
        *,
        attempt_no: int,
        on_runtime_update: Callable[[dict[str, Any]], Any] | None,
        tool_env: dict[str, str] | None,
        agent_run_id: int | None,
        extra: dict[str, Any] | None = None,
    ) -> bool | None:
        terminal_event = self.committed_terminal_event(result)
        runtime_state = self.runtime_state_for_terminal(terminal_event)
        return self.emit_runtime_observation(
            on_runtime_update,
            {
                "stateEvent": "run.terminal",
                "runtimeState": runtime_state,
                "attemptNo": max(1, int(attempt_no)),
                "terminalCandidate": terminal_event,
                "terminalEvent": terminal_event,
                "terminalEventAt": time.time(),
                "outputState": (
                    "ready"
                    if bool(result.text.strip())
                    else "timeout"
                    if terminal_event == "turn.timeout"
                    else "empty"
                ),
                "threadId": str(result.thread_id or ""),
                "resumed": bool(result.resumed),
                "returncode": int(result.returncode or 0),
                "cancelled": bool(result.cancelled),
                "logicalCompleted": bool(result.logical_completed),
                "earlyCompleted": bool(result.early_completed),
                "earlyCompleteReason": str(result.early_complete_reason or ""),
                "retryCount": int(result.retry_count or 0),
                "outputPath": str(result.output_path or ""),
                # The coordinator persists these fields but its structured
                # logger deliberately records lengths/state only.  Including
                # them here lets the final DB commit happen before run() gives
                # control back to application code.
                "outputText": result.text,
                "errorText": result.stderr[-4000:],
                **dict(extra or {}),
            },
            tool_env=tool_env,
            agent_run_id=agent_run_id,
            level="info" if runtime_state in {"completed", "cancelled"} else "warn",
        )

    def run(
        self,
        *,
        project_root: Path,
        project: str,
        document_name: str,
        document: dict[str, Any],
        node_id: str,
        user_text: str,
        conversation: dict[str, Any],
        messages: list[dict[str, Any]],
        materialized_files: dict[str, dict[str, Any]] | None = None,
        incoming_message: dict[str, Any] | None = None,
        include_meaning_tree: bool = False,
        include_direct_child_code: bool = False,
        attachments: list[dict[str, Any]] | None = None,
        codex_sandbox: str = "danger-full-access",
        codex_model: str = "",
        codex_reasoning_effort: str = "",
        agent_run_id: int | None = None,
        on_process_started: Callable[[int], None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_runtime_update: Callable[[dict[str, Any]], Any] | None = None,
        on_thread_recovered: Callable[[str, str], None] | None = None,
    ) -> CodexRunResult:
        prompt_incoming_message = self.prompt_visible_incoming_message(incoming_message)
        prompt_payload = self.prompt_payload(
            project=project,
            document_name=document_name,
            document=document,
            node_id=node_id,
            user_text=user_text,
            conversation=conversation,
            messages=messages,
            materialized_files=materialized_files,
            incoming_message=prompt_incoming_message,
            include_meaning_tree=include_meaning_tree,
            include_direct_child_code=include_direct_child_code,
            attachments=attachments,
        )
        prompt = self.render_prompt(prompt_payload)
        prompt_actions = prompt_payload.get("actions") if isinstance(prompt_payload.get("actions"), dict) else {}
        prompt_incoming = (
            prompt_payload.get("incomingMessage")
            if isinstance(prompt_payload.get("incomingMessage"), dict)
            else {}
        )
        incoming_body = prompt_incoming.get("body") if prompt_incoming else None
        templates = prompt_actions.get("templates") if isinstance(prompt_actions.get("templates"), dict) else {}
        child_creation_decision = child_agent_creation_decision(prompt_incoming)
        child_creation_decision.pop("textPreview", None)
        child_creation_decision["textMetadata"] = log_content_metadata(incoming_body, "text")
        self.log_event(
            "info",
            "codex-context-actions-built",
            {
                "project": project,
                "file": document_name,
                "nodeId": node_id,
                "agentMode": isinstance(prompt_payload.get("agent"), dict),
                **log_content_metadata(incoming_body, "incomingBody"),
                "allowedAction": str(prompt_incoming.get("allowedAction") or "") if prompt_incoming else "",
                "templates": sorted(str(key) for key in templates.keys()),
                "hasCreateChildAgent": "createChildAgent" in templates,
                "agentToolsEmpty": bool(prompt_actions.get("agentToolsEmpty")),
                "commandChainDisabled": bool(prompt_actions.get("commandChainDisabled")),
                "childAgentCreationDecision": child_creation_decision,
                "promptKind": "agent" if isinstance(prompt_payload.get("agent"), dict) else "powan",
                "promptChars": len(prompt),
                "promptHasAbsoluteRules": "絶対ルール" in prompt,
                "promptHasPowanContextLabel": "現在のポワン文脈" in prompt,
            },
        )
        current_files = (materialized_files or {}).get(str(node_id)) or {}
        runnable_files = current_files.get("workspace") if isinstance(current_files.get("workspace"), dict) else {}
        if not runnable_files and isinstance(current_files.get("real"), dict):
            runnable_files = current_files["real"]
        tool_env = {
            "ABC_CANVAS_API_BASE": os.environ.get("ABC_CANVAS_API_BASE", "http://127.0.0.1:7891"),
            "ABC_POWAN_PROJECT": project,
            "ABC_POWAN_FILE": document_name,
            "ABC_POWAN_NODE_ID": node_id,
        }
        if isinstance(incoming_message, dict):
            source = str(incoming_message.get("source") or "").strip()
            workflow = incoming_message.get("originWorkflow") if isinstance(incoming_message.get("originWorkflow"), dict) else {}
            if source:
                tool_env["ABC_POWAN_SOURCE"] = source
            if workflow:
                tool_env["ABC_POWAN_ORIGIN_WORKFLOW_STAGE"] = str(workflow.get("stage") or "").strip()
                tool_env["ABC_POWAN_ORIGIN_WORKFLOW_ID"] = str(workflow.get("workflowId") or "").strip()
        if runnable_files:
            tool_env.update(
                {
                    "ABC_POWAN_NODE_DIR": str(runnable_files.get("nodeDir") or ""),
                    "ABC_POWAN_CODE_PATH": str(runnable_files.get("code") or ""),
                    "ABC_POWAN_SOURCE_PATH": str(runnable_files.get("source") or ""),
                    "ABC_POWAN_DESIGN_PATH": str(runnable_files.get("design") or ""),
                    "ABC_POWAN_MANIFEST_PATH": str(runnable_files.get("manifest") or ""),
                }
            )
        thread_id = conversation.get("codexThreadId")
        cancel_key = self.cancel_key(project, document_name, node_id)
        if self.active_run_conflicts(
            project=project,
            document_name=document_name,
            node_id=node_id,
            run_id=agent_run_id,
        ):
            return CodexRunResult(
                text="",
                thread_id=str(thread_id) if thread_id else None,
                returncode=409,
                stdout="",
                stderr="Codex exec already running for this powan",
                duration_ms=0,
                resumed=bool(thread_id),
                command=[],
            )
        if not self.begin_active_run(project=project, document_name=document_name, node_id=node_id, run_id=agent_run_id):
            return CodexRunResult(
                text="",
                thread_id=str(thread_id) if thread_id else None,
                returncode=409,
                stdout="",
                stderr="Codex exec already running for this powan",
                duration_ms=0,
                resumed=bool(thread_id),
                command=[],
            )
        run_terminal_emitted = False
        superseded_results: list[tuple[CodexRunResult, int]] = []

        def finish_result(
            result: CodexRunResult,
            *,
            attempt_no: int,
            extra: dict[str, Any] | None = None,
        ) -> CodexRunResult:
            nonlocal run_terminal_emitted
            if run_terminal_emitted:
                raise RuntimeError("run.terminal observation already emitted")
            try:
                terminal_accepted = self.emit_run_terminal_observation(
                    result,
                    attempt_no=attempt_no,
                    on_runtime_update=on_runtime_update,
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                    extra=extra,
                )
            except Exception:
                self.retain_result_output(
                    result,
                    attempt_no=attempt_no,
                    reason="run-terminal-callback-failed",
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                )
                raise
            if terminal_accepted:
                for superseded_result, superseded_attempt_no in superseded_results:
                    self.cleanup_result_output(
                        superseded_result,
                        attempt_no=superseded_attempt_no,
                        reason="run-terminal-accepted-after-supersede",
                        tool_env=tool_env,
                        agent_run_id=agent_run_id,
                        allow_abnormal=True,
                    )
                self.cleanup_result_output(
                    result,
                    attempt_no=attempt_no,
                    reason="run-terminal-accepted",
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                )
            else:
                self.retain_result_output(
                    result,
                    attempt_no=attempt_no,
                    reason=(
                        "run-terminal-callback-rejected"
                        if terminal_accepted is False
                        else "run-terminal-callback-unavailable"
                    ),
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                    level="warn" if terminal_accepted is False else "info",
                )
            run_terminal_emitted = True
            return result

        def forward_runtime_observation(values: dict[str, Any]) -> Any:
            observation = dict(values)
            callback_result: Any = None
            if on_runtime_update is not None:
                callback_result = on_runtime_update(observation)
            # Native run_codex observations carry an observationId and are
            # logged after this callback acknowledges them.  Adapter/test
            # implementations may emit the contract directly, so keep those
            # observations visible without causing duplicate native logs.
            if not str(observation.get("observationId") or "").strip():
                self.log_event(
                    "debug",
                    "codex-runtime-observation-emitted",
                    {
                        **self.codex_event_context(tool_env),
                        "runId": agent_run_id,
                        "attemptNo": observation.get("attemptNo"),
                        "stateEvent": observation.get("stateEvent"),
                        "runtimeState": observation.get("runtimeState"),
                        "terminalCandidate": observation.get("terminalCandidate"),
                        "terminalEvent": observation.get("terminalEvent"),
                        "threadId": observation.get("threadId"),
                        "adapterObservation": True,
                    },
                )
            return callback_result

        try:
            if thread_id:
                provisional_events: list[dict[str, Any]] = []

                def provisional_event(event: dict[str, Any]) -> None:
                    if str(event.get("type") or "").strip() in {
                        "turn.completed",
                        "turn.failed",
                        "turn.cancelled",
                        "turn.timeout",
                    }:
                        provisional_events.append(dict(event))
                        return
                    if on_event is not None:
                        on_event(event)

                def publish_provisional_terminal() -> None:
                    if on_event is not None:
                        for event in provisional_events:
                            on_event(event)

                result = self.run_codex(
                    project_root,
                    prompt,
                    thread_id=str(thread_id),
                    tool_env=tool_env,
                    cancel_key=cancel_key,
                    sandbox=codex_sandbox,
                    model=codex_model,
                    reasoning_effort=codex_reasoning_effort,
                    agent_run_id=agent_run_id,
                    attempt_no=1,
                    on_process_started=on_process_started,
                    on_event=provisional_event,
                    on_runtime_update=forward_runtime_observation,
                )
                recovery_fingerprint = self.invalid_resume_recovery_fingerprint(result)
                if recovery_fingerprint:
                    task_id = str((incoming_message or {}).get("taskId") or "").strip()
                    recovery_context = {
                        "project": project,
                        "file": document_name,
                        "nodeId": node_id,
                        "conversationId": conversation.get("id"),
                        "runId": agent_run_id,
                        "taskId": task_id,
                        "sourceThreadId": str(thread_id),
                    }
                    self.log_event(
                        "warn",
                        "codex-resume-recovery-detected",
                        {
                            **recovery_context,
                            "returncode": result.returncode,
                            "terminalEvent": result.terminal_event,
                            "fingerprint": recovery_fingerprint,
                        },
                    )
                    if on_thread_recovered is None:
                        self.log_event(
                            "error",
                            "codex-resume-recovery-fork-failed",
                            {
                                **recovery_context,
                                "stage": "persistence-precondition",
                                **log_content_metadata(
                                    "thread persistence callback is unavailable",
                                    "error",
                                    exception_type="RuntimeError",
                                ),
                            },
                        )
                        publish_provisional_terminal()
                        return finish_result(
                            result,
                            attempt_no=1,
                            extra={
                                "resumeRecoveryAttempted": True,
                                "resumeRecoveryStatus": "persistence-precondition-failed",
                            },
                        )
                    self.log_event("info", "codex-resume-recovery-fork-started", recovery_context)
                    try:
                        fork_result = self.fork_thread(
                            source_thread_id=str(thread_id),
                            project_root=project_root,
                            sandbox=codex_sandbox,
                            model=codex_model,
                        )
                        on_thread_recovered(str(thread_id), fork_result.thread_id)
                    except Exception as exc:
                        self.log_event(
                            "error",
                            "codex-resume-recovery-fork-failed",
                            {
                                **recovery_context,
                                "stage": "fork-or-persist",
                                **log_exception_metadata(exc),
                            },
                        )
                        publish_provisional_terminal()
                        return finish_result(
                            result,
                            attempt_no=1,
                            extra={
                                "resumeRecoveryAttempted": True,
                                "resumeRecoveryStatus": "fork-or-persist-failed",
                            },
                        )
                    recovered_context = {
                        **recovery_context,
                        "threadId": fork_result.thread_id,
                        "forkDurationMs": fork_result.duration_ms,
                    }
                    self.log_event("info", "codex-resume-recovery-fork-succeeded", recovered_context)
                    self.log_event("info", "codex-resume-recovery-retry-started", recovered_context)
                    superseded_results.append((result, 1))
                    try:
                        superseded_accepted = self.emit_runtime_observation(
                            on_runtime_update,
                            {
                                "stateEvent": "attempt.superseded",
                                "runtimeState": "recovery",
                                "attemptNo": 1,
                                "terminalCandidate": self.committed_terminal_event(result),
                                "terminalEvent": "",
                                "terminalDisposition": "superseded",
                                "supersededAt": time.time(),
                                "outputPath": str(result.output_path or ""),
                                "sourceThreadId": str(thread_id),
                                "threadId": fork_result.thread_id,
                                "recoveryFingerprint": recovery_fingerprint,
                            },
                            tool_env=tool_env,
                            agent_run_id=agent_run_id,
                            level="warn",
                        )
                        retrying_accepted = self.emit_runtime_observation(
                            on_runtime_update,
                            {
                                "stateEvent": "run.retrying",
                                "runtimeState": "retrying",
                                "attemptNo": 2,
                                "previousAttemptNo": 1,
                                "sourceThreadId": str(thread_id),
                                "threadId": fork_result.thread_id,
                                "resumed": True,
                                "retryStartedAt": time.time(),
                            },
                            tool_env=tool_env,
                            agent_run_id=agent_run_id,
                            level="info",
                        )
                    except Exception:
                        self.retain_result_output(
                            result,
                            attempt_no=1,
                            reason="retry-state-callback-failed",
                            tool_env=tool_env,
                            agent_run_id=agent_run_id,
                        )
                        raise
                    if superseded_accepted is False or retrying_accepted is False:
                        self.retain_result_output(
                            result,
                            attempt_no=1,
                            reason="retry-state-callback-rejected",
                            tool_env=tool_env,
                            agent_run_id=agent_run_id,
                        )
                        raise RuntimeError("Codex retry state observation was rejected")
                    if superseded_accepted is True and retrying_accepted is True:
                        self.cleanup_result_output(
                            result,
                            attempt_no=1,
                            reason="attempt-superseded-and-retry-accepted",
                            tool_env=tool_env,
                            agent_run_id=agent_run_id,
                            allow_abnormal=True,
                        )
                    retry_result = self.run_codex(
                        project_root,
                        prompt,
                        thread_id=fork_result.thread_id,
                        tool_env=tool_env,
                        cancel_key=cancel_key,
                        sandbox=codex_sandbox,
                        model=codex_model,
                        reasoning_effort=codex_reasoning_effort,
                        agent_run_id=agent_run_id,
                        attempt_no=2,
                        on_process_started=on_process_started,
                        on_event=on_event,
                        on_runtime_update=forward_runtime_observation,
                    )
                    retry_result.retry_count = max(1, int(retry_result.retry_count or 0))
                    retry_result.resume_recovery_attempted = True
                    retry_result.resume_recovery_source_thread_id = str(thread_id)
                    retry_result.resume_recovery_thread_id = fork_result.thread_id
                    retry_succeeded = (
                        retry_result.returncode == 0
                        and bool(retry_result.text.strip())
                        and not retry_result.cancelled
                    )
                    self.log_event(
                        "info" if retry_succeeded else "error",
                        (
                            "codex-resume-recovery-retry-completed"
                            if retry_succeeded
                            else "codex-resume-recovery-retry-failed"
                        ),
                        {
                            **recovered_context,
                            "returncode": retry_result.returncode,
                            "terminalEvent": retry_result.terminal_event,
                            "outputLength": len(retry_result.text),
                        },
                    )
                    return finish_result(
                        retry_result,
                        attempt_no=2,
                        extra={
                            "resumeRecoveryAttempted": True,
                            "resumeRecoveryStatus": "retry-completed" if retry_succeeded else "retry-failed",
                            "sourceThreadId": str(thread_id),
                            "replacementThreadId": fork_result.thread_id,
                        },
                    )

                publish_provisional_terminal()
                if result.returncode == 0 or result.cancelled or result.terminal_event:
                    return finish_result(result, attempt_no=1)
                self.log_event(
                    "warn",
                    "codex-exec-resume-failed",
                    {
                        "project": project,
                        "file": document_name,
                        "nodeId": node_id,
                        "conversationId": conversation.get("id"),
                        "threadId": thread_id,
                        "returncode": result.returncode,
                        **log_content_metadata(result.stderr, "stderr"),
                    },
                )
                return finish_result(result, attempt_no=1)
            result = self.run_codex(
                project_root,
                prompt,
                thread_id=None,
                tool_env=tool_env,
                cancel_key=cancel_key,
                sandbox=codex_sandbox,
                model=codex_model,
                reasoning_effort=codex_reasoning_effort,
                agent_run_id=agent_run_id,
                attempt_no=1,
                on_process_started=on_process_started,
                on_event=on_event,
                on_runtime_update=forward_runtime_observation,
            )
            return finish_result(result, attempt_no=1)
        finally:
            self.end_active_run(project=project, document_name=document_name, node_id=node_id, run_id=agent_run_id)

    @staticmethod
    def invalid_resume_recovery_fingerprint(result: CodexRunResult) -> dict[str, Any]:
        if (
            not result.resumed
            or result.cancelled
            or result.terminal_event != "turn.failed"
            or bool(result.text.strip())
            or result.returncode == 0
        ):
            return {}
        transport_error_items = 0
        replay_blocking_item_types: list[str] = []
        terminal_error_texts: list[str] = []
        for raw_line in str(result.stdout or "").splitlines():
            try:
                event = json.loads(raw_line)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            event_type = str(event.get("type") or "").strip()
            if event_type.startswith("item."):
                item = event.get("item") if isinstance(event.get("item"), dict) else {}
                item_type = str(item.get("type") or "").strip()
                if item_type == "error":
                    transport_error_items += 1
                else:
                    replay_blocking_item_types.append(item_type or "unknown")
            if event_type == "turn.failed":
                error = event.get("error")
                if isinstance(error, dict):
                    terminal_error_texts.append(str(error.get("message") or error))
                elif error is not None:
                    terminal_error_texts.append(str(error))
        if replay_blocking_item_types:
            return {}
        combined = "\n".join([str(result.stdout or ""), str(result.stderr or ""), *terminal_error_texts])
        lowered = combined.lower()
        compact = re.sub(r"\s+", "", lowered)
        exact_bad_request = (
            '"detail":"badrequest"' in compact
            or '\\"detail\\":\\"badrequest\\"' in compact
        )
        reconnect_exhausted = "reconnecting...5/5" in compact
        https_fallback = "fallingbackfromwebsocketstohttpstransport" in compact
        disconnected_before_completion = "streamdisconnectedbeforecompletion" in compact
        response_not_completed = "response.completed" in lowered
        if not all(
            (
                exact_bad_request,
                reconnect_exhausted,
                https_fallback,
                disconnected_before_completion,
                response_not_completed,
            )
        ):
            return {}
        return {
            "kind": "resume-websocket-fallback-bad-request",
            "reconnectExhausted": True,
            "httpsFallback": True,
            "badRequestDetail": True,
            "transportErrorItemCount": transport_error_items,
            "replayBlockingItemTypes": [],
        }

    def summarize_conversation(
        self,
        *,
        project_root: Path,
        project: str,
        document_name: str,
        node_id: str,
        messages: list[dict[str, Any]],
        codex_model: str = "",
        codex_reasoning_effort: str = "",
        agent_run_id: int | None = None,
        on_process_started: Callable[[int], None] | None = None,
        on_runtime_update: Callable[[dict[str, Any]], Any] | None = None,
    ) -> CodexRunResult:
        cancel_key = self.cancel_key(project, document_name, node_id)
        tool_env = {
            "ABC_CANVAS_API_BASE": os.environ.get("ABC_CANVAS_API_BASE", "http://127.0.0.1:7891"),
            "ABC_POWAN_PROJECT": project,
            "ABC_POWAN_FILE": document_name,
            "ABC_POWAN_NODE_ID": node_id,
        }
        run_terminal_emitted = False
        attempt_terminals: dict[int, str] = {}
        superseded_results: list[tuple[CodexRunResult, int]] = []

        def forward_runtime_observation(values: dict[str, Any]) -> Any:
            observation = dict(values)
            attempt_no = max(1, int(observation.get("attemptNo") or 1))
            callback_result: Any = None
            if on_runtime_update is not None:
                callback_result = on_runtime_update(observation)
            if (
                str(observation.get("stateEvent") or "").strip() == "attempt.terminal"
                and self.runtime_callback_ack(callback_result) is not False
            ):
                attempt_terminals[attempt_no] = str(observation.get("terminalCandidate") or "").strip()
            # Native run_codex observations already have an observation id and
            # log themselves after the synchronous persistence callback.  A
            # test/adapter may emit the same contract without that marker.
            if not str(observation.get("observationId") or "").strip():
                self.log_event(
                    "debug",
                    "codex-runtime-observation-emitted",
                    {
                        **self.codex_event_context(tool_env),
                        "runId": agent_run_id,
                        "attemptNo": attempt_no,
                        "stateEvent": observation.get("stateEvent"),
                        "runtimeState": observation.get("runtimeState"),
                        "terminalCandidate": observation.get("terminalCandidate"),
                        "terminalEvent": observation.get("terminalEvent"),
                        "threadId": observation.get("threadId"),
                        "adapterObservation": True,
                    },
                )
            return callback_result

        def ensure_attempt_terminal(result: CodexRunResult, *, attempt_no: int) -> str:
            clean_attempt_no = max(1, int(attempt_no))
            terminal_candidate = self.committed_terminal_event(result)
            if clean_attempt_no in attempt_terminals:
                return attempt_terminals[clean_attempt_no]
            terminal_accepted = self.emit_runtime_observation(
                forward_runtime_observation,
                {
                    "stateEvent": "attempt.terminal",
                    "runtimeState": "finalizing",
                    "attemptNo": clean_attempt_no,
                    "terminalCandidate": terminal_candidate,
                    "terminalEvent": "",
                    "terminalEventAt": time.time(),
                    "outputState": (
                        "ready"
                        if bool(result.text.strip())
                        else "timeout"
                        if terminal_candidate == "turn.timeout"
                        else "empty"
                    ),
                    "outputPath": str(result.output_path or ""),
                    "threadId": str(result.thread_id or ""),
                    "resumed": bool(result.resumed),
                },
                tool_env=tool_env,
                agent_run_id=agent_run_id,
                level="warn" if terminal_candidate != "turn.completed" else "info",
            )
            if terminal_accepted is False:
                self.retain_result_output(
                    result,
                    attempt_no=clean_attempt_no,
                    reason="attempt-terminal-callback-rejected",
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                )
                raise RuntimeError("Codex attempt terminal observation was rejected")
            return terminal_candidate

        def finish_result(result: CodexRunResult, *, attempt_no: int) -> CodexRunResult:
            nonlocal run_terminal_emitted
            if run_terminal_emitted:
                raise RuntimeError("run.terminal observation already emitted")
            try:
                terminal_accepted = self.emit_run_terminal_observation(
                    result,
                    attempt_no=attempt_no,
                    on_runtime_update=on_runtime_update,
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                    extra={
                        "summaryInputChars": int(result.input_chars or 0),
                        "summaryTurnCount": int(result.turn_count or 0),
                        "summaryTrimmedChars": int(result.trimmed_chars or 0),
                    },
                )
            except Exception:
                self.retain_result_output(
                    result,
                    attempt_no=attempt_no,
                    reason="run-terminal-callback-failed",
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                )
                raise
            if terminal_accepted:
                for superseded_result, superseded_attempt_no in superseded_results:
                    self.cleanup_result_output(
                        superseded_result,
                        attempt_no=superseded_attempt_no,
                        reason="run-terminal-accepted-after-supersede",
                        tool_env=tool_env,
                        agent_run_id=agent_run_id,
                        allow_abnormal=True,
                    )
                self.cleanup_result_output(
                    result,
                    attempt_no=attempt_no,
                    reason="run-terminal-accepted",
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                )
            else:
                self.retain_result_output(
                    result,
                    attempt_no=attempt_no,
                    reason=(
                        "run-terminal-callback-rejected"
                        if terminal_accepted is False
                        else "run-terminal-callback-unavailable"
                    ),
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                    level="warn" if terminal_accepted is False else "info",
                )
            run_terminal_emitted = True
            return result

        if self.active_run_conflicts(
            project=project,
            document_name=document_name,
            node_id=node_id,
            run_id=agent_run_id,
        ):
            return finish_result(CodexRunResult(
                text="",
                thread_id=None,
                returncode=409,
                stdout="",
                stderr="Codex exec already running for this powan",
                duration_ms=0,
                resumed=False,
                command=[],
            ), attempt_no=1)
        if not self.begin_active_run(project=project, document_name=document_name, node_id=node_id, run_id=agent_run_id):
            return finish_result(CodexRunResult(
                text="",
                thread_id=None,
                returncode=409,
                stdout="",
                stderr="Codex exec already running for this powan",
                duration_ms=0,
                resumed=False,
                command=[],
            ), attempt_no=1)
        source = self.build_summary_source(messages)
        try:
            max_chars = 3000
            prompt = self.render_summary_prompt(source["text"], max_chars=max_chars)
            result = self.run_codex(
                project_root,
                prompt,
                thread_id=None,
                tool_env=tool_env,
                ignore_rules=True,
                model=codex_model,
                reasoning_effort=codex_reasoning_effort,
                cancel_key=cancel_key,
                agent_run_id=agent_run_id,
                attempt_no=1,
                on_process_started=on_process_started,
                on_runtime_update=forward_runtime_observation,
            )
            if result.returncode != 0 or not result.text:
                result.input_chars = source["input_chars"]
                result.turn_count = source["turn_count"]
                return finish_result(result, attempt_no=1)
            retry_count = 0
            trimmed_chars = 0
            if len(result.text) > max_chars:
                retry_count = 1
                terminal_candidate = ensure_attempt_terminal(result, attempt_no=1)
                superseded_results.append((result, 1))
                try:
                    superseded_accepted = self.emit_runtime_observation(
                        on_runtime_update,
                        {
                            "stateEvent": "attempt.superseded",
                            "runtimeState": "recovery",
                            "attemptNo": 1,
                            "terminalCandidate": terminal_candidate,
                            "terminalEvent": "",
                            "terminalDisposition": "superseded",
                            "supersededAt": time.time(),
                            "outputPath": str(result.output_path or ""),
                            "threadId": str(result.thread_id or ""),
                            "retryReason": "summary-output-too-long",
                        },
                        tool_env=tool_env,
                        agent_run_id=agent_run_id,
                        level="warn",
                    )
                    retrying_accepted = self.emit_runtime_observation(
                        on_runtime_update,
                        {
                            "stateEvent": "run.retrying",
                            "runtimeState": "retrying",
                            "attemptNo": 2,
                            "previousAttemptNo": 1,
                            "retryStartedAt": time.time(),
                            "retryReason": "summary-output-too-long",
                        },
                        tool_env=tool_env,
                        agent_run_id=agent_run_id,
                        level="info",
                    )
                except Exception:
                    self.retain_result_output(
                        result,
                        attempt_no=1,
                        reason="retry-state-callback-failed",
                        tool_env=tool_env,
                        agent_run_id=agent_run_id,
                    )
                    raise
                if superseded_accepted is False or retrying_accepted is False:
                    self.retain_result_output(
                        result,
                        attempt_no=1,
                        reason="retry-state-callback-rejected",
                        tool_env=tool_env,
                        agent_run_id=agent_run_id,
                    )
                    raise RuntimeError("Codex summary retry state observation was rejected")
                if superseded_accepted is True and retrying_accepted is True:
                    self.cleanup_result_output(
                        result,
                        attempt_no=1,
                        reason="summary-attempt-superseded-and-retry-accepted",
                        tool_env=tool_env,
                        agent_run_id=agent_run_id,
                        allow_abnormal=True,
                    )
                self.log_event(
                    "info",
                    "codex-summary-retry-started",
                    {
                        **self.codex_event_context(tool_env),
                        "runId": agent_run_id,
                        "attemptNo": 2,
                        "previousAttemptNo": 1,
                        "reason": "summary-output-too-long",
                        "outputLength": len(result.text),
                        "maxChars": max_chars,
                    },
                )
                retry_prompt = self.render_summary_retry_prompt(result.text, max_chars=max_chars)
                retry_result = self.run_codex(
                    project_root,
                    retry_prompt,
                    thread_id=None,
                    tool_env=tool_env,
                    ignore_rules=True,
                    model=codex_model,
                    reasoning_effort=codex_reasoning_effort,
                    cancel_key=cancel_key,
                    agent_run_id=agent_run_id,
                    attempt_no=2,
                    on_process_started=on_process_started,
                    on_runtime_update=forward_runtime_observation,
                )
                retry_succeeded = retry_result.returncode == 0 and bool(retry_result.text)
                retry_result.stdout = f"{result.stdout}\n{retry_result.stdout}".strip()
                retry_result.stderr = f"{result.stderr}\n{retry_result.stderr}".strip()
                retry_result.duration_ms += result.duration_ms
                result = retry_result
                self.log_event(
                    "info" if retry_succeeded else "error",
                    "codex-summary-retry-completed" if retry_succeeded else "codex-summary-retry-failed",
                    {
                        **self.codex_event_context(tool_env),
                        "runId": agent_run_id,
                        "attemptNo": 2,
                        "returncode": result.returncode,
                        "terminalEvent": result.terminal_event,
                        "outputLength": len(result.text),
                    },
                )
            if len(result.text) > max_chars:
                trimmed_chars = len(result.text) - max_chars
                result.text = result.text[-max_chars:].lstrip()
            result.input_chars = source["input_chars"]
            result.turn_count = source["turn_count"]
            result.retry_count = retry_count
            result.trimmed_chars = trimmed_chars
            return finish_result(result, attempt_no=2 if retry_count else 1)
        finally:
            self.end_active_run(project=project, document_name=document_name, node_id=node_id, run_id=agent_run_id)

    def run_codex(
        self,
        project_root: Path,
        prompt: str,
        thread_id: str | None,
        tool_env: dict[str, str] | None = None,
        ignore_rules: bool = False,
        cancel_key: str | None = None,
        sandbox: str = "danger-full-access",
        model: str = "",
        reasoning_effort: str = "",
        agent_run_id: int | None = None,
        attempt_no: int = 1,
        on_process_started: Callable[[int], None] | None = None,
        on_event: Callable[[dict[str, Any]], None] | None = None,
        on_runtime_update: Callable[[dict[str, Any]], Any] | None = None,
    ) -> CodexRunResult:
        clean_attempt_no = max(1, int(attempt_no))
        codex_command = self.resolve_codex_command()
        output_path = Path(tempfile.gettempdir()) / f"abc_canvas_codex_{uuid4().hex}.txt"
        option_args = self.codex_option_args(model=model, reasoning_effort=reasoning_effort)
        project_root_uri = project_root.resolve().as_uri()
        if thread_id:
            command = [
                codex_command,
                "exec",
                "resume",
                "--json",
                *option_args,
                "-c",
                f'sandboxCwd="{project_root_uri}"',
                "--skip-git-repo-check",
                "-o",
                str(output_path),
                thread_id,
                "-",
            ]
            if sandbox == "danger-full-access":
                command.insert(3, "--dangerously-bypass-approvals-and-sandbox")
        else:
            command = [
                codex_command,
                "exec",
                "--json",
                *option_args,
                "-C",
                str(project_root),
                "--skip-git-repo-check",
                "--sandbox",
                sandbox,
                "-o",
                str(output_path),
                "-",
            ]
            if ignore_rules:
                command.insert(-3, "--ignore-rules")
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        if tool_env:
            env.update(tool_env)
        start = time.monotonic()
        stdout = ""
        stderr = ""
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        output_lock = threading.RLock()
        returncode = 127
        cancelled = False
        early_complete: dict[str, str] = {"text": "", "reason": ""}
        terminal: dict[str, Any] = {"type": "", "seenAt": 0.0}
        terminal_signal = threading.Event()
        terminal_persistence_failed_signal = threading.Event()
        logical_completed = False
        terminal_cleanup_forced = False
        terminal_cancelled = False
        process: subprocess.Popen[str] | None = None
        stdout_thread: threading.Thread | None = None
        stderr_thread: threading.Thread | None = None

        def stop_started_process(reason: str, error: BaseException) -> None:
            nonlocal stdout, stderr, terminal_cleanup_forced
            if process is None:
                return
            kill_info: dict[str, Any]
            try:
                kill_info = self.terminate_process_tree(process)
            except Exception as kill_exc:
                kill_info = {"pid": process.pid, "treeKill": False, **log_exception_metadata(kill_exc)}
                if process.poll() is None:
                    try:
                        process.kill()
                        kill_info["fallbackKill"] = True
                    except OSError as fallback_exc:
                        kill_info.update(log_exception_metadata(fallback_exc, "fallbackError"))
            terminal_cleanup_forced = terminal_cleanup_forced or not bool(kill_info.get("alreadyExited"))
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                if process.poll() is None:
                    try:
                        process.kill()
                    except OSError:
                        pass
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        pass
            for reader in (stdout_thread, stderr_thread):
                if reader is not None:
                    reader.join(timeout=2)
            for stream in (process.stdin, process.stdout, process.stderr):
                if stream is not None:
                    try:
                        stream.close()
                    except OSError:
                        pass
            with output_lock:
                stdout = "".join(stdout_lines)
                stderr = f"{stderr}\n{''.join(stderr_lines)}".strip()
            self.log_event(
                "error",
                "codex-exec-post-start-aborted",
                {
                    **self.codex_event_context(tool_env),
                    **kill_info,
                    "runId": agent_run_id,
                    "attemptNo": clean_attempt_no,
                    "reason": reason,
                    **log_exception_metadata(error),
                    "processStillRunning": process.poll() is None,
                    "outputPath": str(output_path),
                },
            )

        if cancel_key:
            with self.process_lock:
                active_process = self.active_processes.get(cancel_key)
                if active_process and active_process.poll() is None:
                    stderr = "Codex exec already running for this powan"
                    return CodexRunResult(
                        text="",
                        thread_id=thread_id,
                        returncode=409,
                        stdout="",
                        stderr=stderr,
                        duration_ms=0,
                        resumed=bool(thread_id),
                        command=command,
                        output_path=str(output_path),
                    )
                if active_process and active_process.poll() is not None:
                    self.active_processes.pop(cancel_key, None)
        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(project_root),
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            self.log_event(
                "info",
                "codex-exec-process-started",
                {
                    **self.codex_event_context(tool_env),
                    "pid": process.pid,
                    "attemptNo": clean_attempt_no,
                    "cwd": str(project_root),
                    "resumed": bool(thread_id),
                    "sandbox": sandbox,
                    "model": model,
                    "reasoningEffort": reasoning_effort,
                },
            )
            if cancel_key:
                with self.process_lock:
                    self.active_processes[cancel_key] = process
            context = self.codex_event_context(tool_env)
            self.mark_active_run_process(
                project=context.get("project", ""),
                document_name=context.get("file", ""),
                node_id=context.get("nodeId", ""),
                run_id=agent_run_id,
                pid=process.pid,
            )
            if on_process_started is not None:
                on_process_started(process.pid)
            process_creation_marker = self.process_creation_marker(process.pid)
            process_started_accepted = self.emit_runtime_observation(
                on_runtime_update,
                {
                    "stateEvent": "process.started",
                    "runtimeState": "running",
                    "attemptNo": clean_attempt_no,
                    "pid": process.pid,
                    "processCreationMarker": process_creation_marker,
                    "outputPath": str(output_path),
                    "heartbeatAt": time.time(),
                    "lastEventType": "process.started",
                    "threadId": str(thread_id or ""),
                    "resumed": bool(thread_id),
                },
                tool_env=tool_env,
                agent_run_id=agent_run_id,
                level="info",
            )
            if process_started_accepted is False:
                raise RuntimeError("Codex process.started observation was rejected")
            timeout = self.timeout_seconds if self.timeout_seconds and self.timeout_seconds > 0 else None
            if process.stdin is not None:
                process.stdin.write(prompt)
                process.stdin.close()

            def read_stdout() -> None:
                if process is None or process.stdout is None:
                    return
                for line in process.stdout:
                    with output_lock:
                        stdout_lines.append(line)
                    event = self.handle_codex_stdout_line(line, tool_env=tool_env, on_event=None)
                    event_type = str((event or {}).get("type") or "")
                    terminal_persisted = True
                    if event_type in {"turn.completed", "turn.failed", "turn.cancelled"}:
                        should_publish = False
                        with output_lock:
                            if not terminal["type"]:
                                terminal["type"] = event_type
                                terminal["seenAt"] = time.monotonic()
                                should_publish = True
                        if should_publish:
                            try:
                                terminal_ack = self.emit_runtime_observation(
                                    on_runtime_update,
                                    {
                                        "stateEvent": "attempt.terminal",
                                        "runtimeState": "finalizing",
                                        "attemptNo": clean_attempt_no,
                                        "terminalCandidate": event_type,
                                        "terminalEvent": "",
                                        "terminalEventAt": time.time(),
                                        "outputPath": str(output_path),
                                        "outputState": "pending",
                                        "processCreationMarker": process_creation_marker,
                                        "threadId": str(thread_id or ""),
                                        "resumed": bool(thread_id),
                                    },
                                    tool_env=tool_env,
                                    agent_run_id=agent_run_id,
                                    level="warn" if event_type != "turn.completed" else "info",
                                )
                                terminal_persisted = terminal_ack is not False
                            except Exception as exc:
                                terminal_persisted = False
                                with output_lock:
                                    terminal["type"] = ""
                                    terminal["persistenceError"] = repr(exc)
                                    terminal["seenAt"] = time.monotonic()
                                terminal_persistence_failed_signal.set()
                                self.log_event(
                                    "error",
                                    "codex-terminal-observation-failed",
                                    {
                                        **self.codex_event_context(tool_env),
                                        "runId": agent_run_id,
                                        "attemptNo": clean_attempt_no,
                                        "terminalCandidate": event_type,
                                        **log_exception_metadata(exc),
                                    },
                                )
                            if terminal_persisted:
                                terminal_signal.set()
                    elif event_type and on_runtime_update is not None:
                        try:
                            self.emit_runtime_observation(
                                on_runtime_update,
                                {
                                    "stateEvent": "process.heartbeat",
                                    "runtimeState": "running",
                                    "attemptNo": clean_attempt_no,
                                    "heartbeatAt": time.time(),
                                    "lastEventType": event_type,
                                    "threadId": str(thread_id or ""),
                                },
                                tool_env=tool_env,
                                agent_run_id=agent_run_id,
                            )
                        except Exception as exc:
                            self.log_event(
                                "warn",
                                "codex-heartbeat-persistence-failed",
                                {
                                    **self.codex_event_context(tool_env),
                                    "runId": agent_run_id,
                                    "eventType": event_type,
                                    **log_exception_metadata(exc),
                                },
                            )
                    if event is not None and (not event_type.startswith("turn.") or terminal_persisted):
                        self.publish_codex_event(event, tool_env=tool_env, on_event=on_event)
                    stop_signal = self.powan_tool_stop_signal_from_stdout_line(line, tool_env=tool_env)
                    if stop_signal.get("text"):
                        should_stop = False
                        with output_lock:
                            if not early_complete["text"]:
                                early_complete["text"] = str(stop_signal["text"])
                                early_complete["reason"] = str(stop_signal.get("reason") or "powan_tool_completed")
                                should_stop = True
                        if should_stop and process is not None and process.poll() is None:
                            kill_info = self.terminate_process_tree(process)
                            self.log_event(
                                "info",
                                "codex-exec-early-complete-after-powan-tool",
                                {
                                    **self.codex_event_context(tool_env),
                                    **kill_info,
                                    "reason": early_complete["reason"],
                                },
                            )

            def read_stderr() -> None:
                if process is None or process.stderr is None:
                    return
                for line in process.stderr:
                    with output_lock:
                        stderr_lines.append(line)

            stdout_thread = threading.Thread(target=read_stdout, name="abc-codex-stdout", daemon=True)
            stderr_thread = threading.Thread(target=read_stderr, name="abc-codex-stderr", daemon=True)
            stdout_thread.start()
            stderr_thread.start()
            timeout_deadline = time.monotonic() + timeout if timeout is not None else None
            terminal_ready_at: float | None = None
            next_heartbeat_at = time.monotonic() + self.heartbeat_interval_seconds
            while process.poll() is None:
                now = time.monotonic()
                if on_runtime_update is not None and now >= next_heartbeat_at:
                    next_heartbeat_at = now + self.heartbeat_interval_seconds
                    try:
                        self.emit_runtime_observation(
                            on_runtime_update,
                            {
                                "stateEvent": "process.heartbeat",
                                "runtimeState": "running",
                                "attemptNo": clean_attempt_no,
                                "heartbeatAt": time.time(),
                                "lastEventType": "process.heartbeat",
                                "threadId": str(thread_id or ""),
                            },
                            tool_env=tool_env,
                            agent_run_id=agent_run_id,
                        )
                    except Exception as exc:
                        self.log_event(
                            "warn",
                            "codex-heartbeat-persistence-failed",
                            {
                                **self.codex_event_context(tool_env),
                                "runId": agent_run_id,
                                "eventType": "process.heartbeat",
                                **log_exception_metadata(exc),
                            },
                        )
                if timeout_deadline is not None and now >= timeout_deadline:
                    raise subprocess.TimeoutExpired(command, timeout)
                if terminal_persistence_failed_signal.is_set():
                    with output_lock:
                        persistence_seen_at = float(terminal.get("seenAt") or now)
                        persistence_error = str(terminal.get("persistenceError") or "terminal persistence failed")
                    if now - persistence_seen_at >= self.terminal_grace_seconds:
                        kill_info = self.terminate_process_tree(process)
                        terminal_cleanup_forced = not bool(kill_info.get("alreadyExited"))
                        stderr = f"{stderr}\n{persistence_error}".strip()
                        returncode = 75
                        break
                if terminal_signal.is_set():
                    with output_lock:
                        terminal_type = str(terminal["type"] or "")
                        buffered_stdout = "".join(stdout_lines)
                    final_output = self.read_last_message(output_path) or self.last_agent_message(buffered_stdout)
                    terminal_ready = terminal_type in {"turn.failed", "turn.cancelled"} or bool(final_output.strip())
                    if terminal_ready and terminal_ready_at is None:
                        terminal_ready_at = now
                    if terminal_ready_at is not None and now - terminal_ready_at >= self.terminal_grace_seconds:
                        kill_info = self.terminate_process_tree(process)
                        terminal_cleanup_forced = not bool(kill_info.get("alreadyExited"))
                        self.log_event(
                            "info",
                            "codex-exec-terminal-cleanup",
                            {
                                **self.codex_event_context(tool_env),
                                **kill_info,
                                "attemptNo": clean_attempt_no,
                                "terminalCandidate": terminal_type,
                                "outputLength": len(final_output),
                                "graceSeconds": self.terminal_grace_seconds,
                            },
                        )
                        logical_completed = terminal_type == "turn.completed" and bool(final_output.strip())
                        terminal_cancelled = terminal_type == "turn.cancelled"
                        break
                time.sleep(0.05)
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
            stdout_thread.join(timeout=2)
            stderr_thread.join(timeout=2)
            if process.stdout is not None:
                process.stdout.close()
            if process.stderr is not None:
                process.stderr.close()
            with output_lock:
                stdout = "".join(stdout_lines)
                stderr = "".join(stderr_lines)
            if terminal_persistence_failed_signal.is_set():
                returncode = 75
            else:
                returncode = process.returncode if process.returncode is not None else 1
        except OSError as exc:
            if process is None:
                stderr = f"Failed to start codex exec: {exc}"
                returncode = 127
            else:
                stderr = f"{stderr}\nCodex exec post-start OS error: {exc}".strip()
                returncode = 75
            stop_started_process("os-error-after-process-start", exc)
        except subprocess.TimeoutExpired as exc:
            with output_lock:
                stdout = "".join(stdout_lines)
                stderr = "".join(stderr_lines)
            stderr = f"{stderr}\nCodex exec timed out after {self.timeout_seconds}s".strip()
            returncode = 124
            timeout_event_at = time.time()
            timeout_persisted = True
            try:
                timeout_ack = self.emit_runtime_observation(
                    on_runtime_update,
                    {
                        "stateEvent": "attempt.terminal",
                        "runtimeState": "finalizing",
                        "attemptNo": clean_attempt_no,
                        "terminalCandidate": "turn.timeout",
                        "terminalEvent": "",
                        "terminalEventAt": timeout_event_at,
                        "outputPath": str(output_path),
                        "outputState": "timeout",
                        "processCreationMarker": process_creation_marker,
                        "threadId": str(thread_id or ""),
                        "resumed": bool(thread_id),
                    },
                    tool_env=tool_env,
                    agent_run_id=agent_run_id,
                    level="warn",
                )
                timeout_persisted = timeout_ack is not False
            except Exception as persist_exc:
                timeout_persisted = False
                self.log_event(
                    "error",
                    "codex-terminal-observation-failed",
                    {
                        **self.codex_event_context(tool_env),
                        "runId": agent_run_id,
                        "attemptNo": clean_attempt_no,
                        "terminalCandidate": "turn.timeout",
                        **log_exception_metadata(persist_exc),
                    },
                )
            if timeout_persisted:
                with output_lock:
                    terminal["type"] = "turn.timeout"
            if process:
                kill_info = self.terminate_process_tree(process)
                self.log_event(
                    "warn",
                    "codex-exec-timeout-kill",
                    {
                        **self.codex_event_context(tool_env),
                        **kill_info,
                        "timeoutSeconds": self.timeout_seconds,
                    },
                )
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                stdout_thread.join(timeout=2)
                stderr_thread.join(timeout=2)
                if process.stdout is not None:
                    process.stdout.close()
                if process.stderr is not None:
                    process.stderr.close()
                with output_lock:
                    stdout = "".join(stdout_lines)
                    stderr = f"{stderr}\n{''.join(stderr_lines)}".strip()
        except Exception as exc:
            stderr = f"{stderr}\nCodex exec post-start callback failed: {exc}".strip()
            returncode = 75
            stop_started_process("callback-or-post-start-error", exc)
        finally:
            if cancel_key:
                with self.process_lock:
                    if process is not None and self.active_processes.get(cancel_key) is process:
                        self.active_processes.pop(cancel_key, None)
                    cancelled = cancel_key in self.cancelled_keys or terminal_cancelled
                    self.cancelled_keys.discard(cancel_key)
        if cancelled:
            stderr = f"{stderr}\nCodex exec cancelled".strip()
        with output_lock:
            early_complete_text = early_complete["text"]
            early_complete_reason = early_complete["reason"]
        if early_complete_text:
            returncode = 0
        with output_lock:
            terminal_event_type = str(terminal["type"] or "")
        if logical_completed:
            returncode = 0
        elif terminal_event_type == "turn.failed":
            returncode = returncode if returncode not in {0, None} else 1
        elif terminal_cancelled:
            returncode = returncode if returncode not in {0, None} else 130
        duration_ms = round((time.monotonic() - start) * 1000)
        text = early_complete_text or self.read_last_message(output_path) or self.last_agent_message(stdout)
        detected_thread_id = self.thread_id_from_stdout(stdout) or thread_id
        return CodexRunResult(
            text=text.strip(),
            thread_id=detected_thread_id,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            duration_ms=duration_ms,
            resumed=bool(thread_id),
            command=command,
            cancelled=cancelled,
            early_completed=bool(early_complete_text),
            early_complete_reason=early_complete_reason,
            terminal_event=terminal_event_type,
            logical_completed=logical_completed,
            terminal_cleanup_forced=terminal_cleanup_forced,
            output_path=str(output_path),
        )

    def list_models(
        self,
        *,
        project_root: Path,
        include_hidden: bool = False,
        limit: int = 100,
        timeout_seconds: int = 20,
    ) -> dict[str, Any]:
        codex_command = self.resolve_codex_command()
        command = [codex_command, "app-server", "--stdio"]
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        messages = [
            {
                "method": "initialize",
                "id": 0,
                "params": {
                    "clientInfo": {
                        "name": "abc_canvas",
                        "title": "ABC Canvas",
                        "version": "0.1.0",
                    },
                    "capabilities": {
                        "experimentalApi": True,
                    },
                },
            },
            {"method": "initialized", "params": {}},
            {
                "method": "model/list",
                "id": 1,
                "params": {
                    "limit": max(1, min(1000, int(limit))),
                    "includeHidden": bool(include_hidden),
                },
            },
        ]
        start = time.monotonic()
        process: subprocess.Popen[str] | None = None
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        stdout_queue: queue.Queue[str] = queue.Queue()
        response_received = False
        response_result: dict[str, Any] = {}
        response_error = ""

        def send_message(message: dict[str, Any]) -> None:
            if process is None or process.stdin is None:
                raise RuntimeError("Codex app-server stdin is unavailable")
            process.stdin.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
            process.stdin.flush()

        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(project_root),
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
            )

            def read_stdout() -> None:
                if process is None or process.stdout is None:
                    return
                for line in process.stdout:
                    stdout_lines.append(line)
                    stdout_queue.put(line)

            def read_stderr() -> None:
                if process is None or process.stderr is None:
                    return
                for line in process.stderr:
                    stderr_lines.append(line)

            stdout_thread = threading.Thread(target=read_stdout, name="abc-codex-model-list-stdout", daemon=True)
            stderr_thread = threading.Thread(target=read_stderr, name="abc-codex-model-list-stderr", daemon=True)
            stdout_thread.start()
            stderr_thread.start()
            for message in messages:
                send_message(message)
            deadline = time.monotonic() + max(1, int(timeout_seconds))
            while time.monotonic() < deadline:
                try:
                    raw_line = stdout_queue.get(timeout=0.1)
                except queue.Empty:
                    if process.poll() is not None:
                        break
                    continue
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("id") != 1:
                    continue
                response_received = True
                if isinstance(event.get("error"), dict):
                    error = event["error"]
                    response_error = str(error.get("message") or error)
                elif isinstance(event.get("result"), dict):
                    response_result = event["result"]
                break
            if process.stdin is not None:
                process.stdin.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.terminate_process_tree(process)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
            stdout_thread.join(timeout=2)
            stderr_thread.join(timeout=2)
        except OSError as exc:
            raise RuntimeError(f"Failed to start codex app-server: {exc}") from exc
        except Exception:
            if process is not None:
                try:
                    if process.stdin is not None and not process.stdin.closed:
                        process.stdin.close()
                except OSError:
                    pass
                if process.poll() is None:
                    self.terminate_process_tree(process)
            raise
        if response_error:
            raise RuntimeError(f"Codex model/list failed: {response_error}")
        if not response_received:
            detail = ("".join(stderr_lines) or "".join(stdout_lines) or "no response").strip()
            raise RuntimeError(f"Codex model/list did not return a response: {detail[:1000]}")
        models = response_result.get("data") if isinstance(response_result.get("data"), list) else []
        duration_ms = round((time.monotonic() - start) * 1000)
        self.log_event(
            "info",
            "codex-model-list-complete",
            {
                "count": len(models),
                "includeHidden": bool(include_hidden),
                "durationMs": duration_ms,
            },
        )
        return {
            "models": models,
            "nextCursor": response_result.get("nextCursor"),
            "durationMs": duration_ms,
        }

    def fork_thread(
        self,
        *,
        source_thread_id: str,
        project_root: Path,
        sandbox: str = "danger-full-access",
        model: str = "",
        approval_policy: str = "never",
        timeout_seconds: int = 45,
    ) -> CodexThreadForkResult:
        clean_thread_id = str(source_thread_id or "").strip()
        if not clean_thread_id:
            raise RuntimeError("source Codex thread id is required")
        codex_command = self.resolve_codex_command()
        command = [codex_command, "app-server", "--stdio"]
        env = os.environ.copy()
        env["PYTHONUTF8"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
        fork_params: dict[str, Any] = {
            "threadId": clean_thread_id,
            "cwd": str(project_root),
            "threadSource": "abc_canvas_fork_child_agent",
        }
        if sandbox:
            fork_params["sandbox"] = sandbox
        if approval_policy:
            fork_params["approvalPolicy"] = approval_policy
        if model:
            fork_params["model"] = model
        messages = [
            {
                "method": "initialize",
                "id": 0,
                "params": {
                    "clientInfo": {
                        "name": "abc_canvas",
                        "title": "ABC Canvas",
                        "version": "0.1.0",
                    },
                    "capabilities": {
                        "experimentalApi": True,
                    },
                },
            },
            {"method": "initialized", "params": {}},
            {"method": "thread/fork", "id": 1, "params": fork_params},
        ]
        start = time.monotonic()
        process: subprocess.Popen[str] | None = None
        stdout_lines: list[str] = []
        stderr_lines: list[str] = []
        stdout_queue: queue.Queue[str] = queue.Queue()
        returncode = 127
        fork_error = ""
        fork_thread_id = ""

        def send_message(message: dict[str, Any]) -> None:
            if process is None or process.stdin is None:
                raise RuntimeError("Codex app-server stdin is unavailable")
            process.stdin.write(json.dumps(message, ensure_ascii=False, separators=(",", ":")) + "\n")
            process.stdin.flush()

        try:
            process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                cwd=str(project_root),
                text=True,
                encoding="utf-8",
                errors="replace",
                env=env,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )

            def read_stdout() -> None:
                if process is None or process.stdout is None:
                    return
                for line in process.stdout:
                    stdout_lines.append(line)
                    stdout_queue.put(line)

            def read_stderr() -> None:
                if process is None or process.stderr is None:
                    return
                for line in process.stderr:
                    stderr_lines.append(line)

            stdout_thread = threading.Thread(target=read_stdout, name="abc-codex-app-server-stdout", daemon=True)
            stderr_thread = threading.Thread(target=read_stderr, name="abc-codex-app-server-stderr", daemon=True)
            stdout_thread.start()
            stderr_thread.start()
            for message in messages:
                send_message(message)
            deadline = time.monotonic() + max(1, int(timeout_seconds))
            while time.monotonic() < deadline:
                try:
                    raw_line = stdout_queue.get(timeout=0.1)
                except queue.Empty:
                    if process.poll() is not None:
                        break
                    continue
                line = raw_line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if event.get("id") != 1:
                    continue
                if isinstance(event.get("error"), dict):
                    error = event["error"]
                    fork_error = str(error.get("message") or error)
                    break
                result = event.get("result") if isinstance(event.get("result"), dict) else {}
                thread = result.get("thread") if isinstance(result.get("thread"), dict) else {}
                fork_thread_id = str(thread.get("id") or "").strip()
                break
            if process.stdin is not None:
                process.stdin.close()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.terminate_process_tree(process)
                try:
                    process.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
            stdout_thread.join(timeout=2)
            stderr_thread.join(timeout=2)
            returncode = int(process.returncode or 0)
        except OSError as exc:
            raise RuntimeError(f"Failed to start codex app-server: {exc}") from exc
        except Exception:
            if process is not None:
                try:
                    if process.stdin is not None and not process.stdin.closed:
                        process.stdin.close()
                except OSError:
                    pass
                if process.poll() is None:
                    self.terminate_process_tree(process)
            raise
        duration_ms = round((time.monotonic() - start) * 1000)
        stdout = "".join(stdout_lines)
        stderr = "".join(stderr_lines)
        if fork_error:
            raise RuntimeError(f"Codex thread/fork failed: {fork_error}")
        if not fork_thread_id:
            detail = (stderr or stdout or "no response").strip()
            if process is not None and process.poll() is None:
                kill_info = self.terminate_process_tree(process)
                self.log_event(
                    "warn",
                    "codex-app-server-fork-timeout-kill",
                    {
                        **kill_info,
                        "sourceThreadId": clean_thread_id,
                        "timeoutSeconds": timeout_seconds,
                    },
                )
            raise RuntimeError(f"Codex thread/fork did not return a thread id: {detail[:1000]}")
        self.log_event(
            "info",
            "codex-thread-fork-complete",
            {
                "sourceThreadId": clean_thread_id,
                "threadId": fork_thread_id,
                "durationMs": duration_ms,
                "returncode": returncode,
            },
        )
        return CodexThreadForkResult(
            thread_id=fork_thread_id,
            source_thread_id=clean_thread_id,
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
            duration_ms=duration_ms,
            command=command,
        )

    def command_children_stop_text_from_stdout_line(self, line: str) -> str:
        return str(self.powan_tool_stop_signal_from_stdout_line(line).get("text") or "")

    def powan_tool_stop_signal_from_stdout_line(self, line: str, tool_env: dict[str, str] | None = None) -> dict[str, str]:
        clean_line = str(line or "").rstrip("\r\n")
        if not clean_line:
            return {}
        try:
            event = json.loads(clean_line)
        except json.JSONDecodeError:
            return {}
        if not isinstance(event, dict):
            return {}
        if event.get("type") != "item.completed":
            return {}
        item = event.get("item")
        if not isinstance(item, dict) or item.get("type") != "command_execution":
            return {}
        output = str(item.get("aggregated_output") or "").strip()
        if not output.startswith("{"):
            return {}
        try:
            payload = json.loads(output)
        except json.JSONDecodeError:
            return {}
        result = payload.get("result") if isinstance(payload, dict) else None
        if not isinstance(result, dict):
            return {}
        operation = str(result.get("operation") or "").strip()
        source = str((tool_env or {}).get("ABC_POWAN_SOURCE") or "").strip()
        workflow_stage = str((tool_env or {}).get("ABC_POWAN_ORIGIN_WORKFLOW_STAGE") or "").strip()
        next_action = str(result.get("nextAction") or "").strip()
        status = str(result.get("status") or "").strip()
        if workflow_stage and next_action == "retry_origin_workflow_stage" and status == "invalid_execution":
            message = str(result.get("message") or "").strip()
            if not message:
                message = "由来つきPHASEワークフローの不正実行です。再実行します。"
            return {"text": message, "reason": "origin_workflow_invalid_execution"}
        if workflow_stage and source in {"origin-workflow-auto", "origin-workflow-retry", "origin-report-unmet", "command-children", "command-targets"}:
            if workflow_stage == "run-phase" and operation not in {"origin-workflow"}:
                return {}
            if workflow_stage != "run-phase" and operation not in {"command-children", "command-targets", "origin-workflow"}:
                return {}
        if next_action not in {"report_acceptance_and_stop", "report_result_and_stop", "stop_codex_success"}:
            return {}
        if status not in {"accepted", "completed"}:
            return {}
        message = str(result.get("message") or "").strip()
        if not message:
            message = self.fallback_powan_tool_message(result)
        if next_action == "report_acceptance_and_stop":
            reason = "command_children_accepted"
        else:
            reason = "powan_tool_completed"
        return {"text": message, "reason": reason}

    def fallback_powan_tool_message(self, result: dict[str, Any]) -> str:
        if "sent" in result or "dispatchSessionId" in result:
            return self.fallback_command_children_message(result)
        status = str(result.get("status") or "completed").strip()
        return f"ポワン操作ツールを実行しました。状態: {status}。Codexを正常終了します。"

    def fallback_command_children_message(self, result: dict[str, Any]) -> str:
        dispatch_session_id = str(result.get("dispatchSessionId") or "").strip()
        sent = result.get("sent")
        skipped = result.get("skipped")
        failed = result.get("failed")
        sent_children = result.get("sentChildren") if isinstance(result.get("sentChildren"), list) else []
        lines = [
            "子ポワンへの指示を受け付けました。",
            "",
            f"一括指示ID: {dispatch_session_id or '-'}",
        ]
        if sent is not None:
            lines.append(f"送信: {sent}件")
        if skipped is not None:
            lines.append(f"対象外: {skipped}件")
        if failed is not None:
            lines.append(f"失敗: {failed}件")
        if sent_children:
            lines.extend(["", "送信先:"])
            for child in sent_children:
                if isinstance(child, dict):
                    label = str(child.get("title") or child.get("childId") or "名前のないポワン").strip()
                    lines.append(f"- {label or '名前のないポワン'}")
        return "\n".join(lines).strip()

    def publish_codex_event(
        self,
        event: dict[str, Any],
        *,
        tool_env: dict[str, str] | None,
        on_event: Callable[[dict[str, Any]], None] | None,
    ) -> None:
        if on_event is None:
            return
        try:
            on_event(event)
        except Exception as exc:
            self.log_event(
                "warn",
                "codex-exec-event-callback-failed",
                {
                    **self.codex_event_context(tool_env),
                    "type": str(event.get("type") or ""),
                    **log_exception_metadata(exc),
                },
            )

    def handle_codex_stdout_line(
        self,
        line: str,
        *,
        tool_env: dict[str, str] | None,
        on_event: Callable[[dict[str, Any]], None] | None,
    ) -> dict[str, Any] | None:
        clean_line = str(line or "").rstrip("\r\n")
        if not clean_line:
            return None
        try:
            event = json.loads(clean_line)
        except json.JSONDecodeError:
            self.log_event(
                "debug",
                "codex-exec-non-json-stdout",
                {
                    **self.codex_event_context(tool_env),
                    **log_content_metadata(clean_line, "line"),
                },
            )
            return None
        if not isinstance(event, dict):
            return None
        self.log_event(
            "trace",
            "codex-exec-json-event",
            {
                **self.codex_event_context(tool_env),
                "type": str(event.get("type") or ""),
                "itemType": str((event.get("item") or {}).get("type") or "") if isinstance(event.get("item"), dict) else "",
            },
        )
        self.publish_codex_event(event, tool_env=tool_env, on_event=on_event)
        return event

    def codex_option_args(self, *, model: str = "", reasoning_effort: str = "") -> list[str]:
        args: list[str] = []
        clean_model = str(model or "").strip()
        if clean_model:
            args.extend(["-m", clean_model])
        clean_effort = str(reasoning_effort or "").strip().lower()
        if clean_effort:
            args.extend(["-c", f'model_reasoning_effort="{clean_effort}"'])
        return args

    def prompt_visible_incoming_message(self, incoming_message: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(incoming_message, dict):
            return incoming_message
        visible = dict(incoming_message)
        body = visible.get("body")
        if isinstance(body, dict) and body.get("task") == "origin-workflow":
            visible.pop("originWorkflow", None)
            visible.pop("originChain", None)
            visible.pop("originRoute", None)
        return visible

    def prompt_payload(
        self,
        *,
        project: str,
        document_name: str,
        document: dict[str, Any],
        node_id: str,
        user_text: str,
        conversation: dict[str, Any],
        messages: list[dict[str, Any]],
        materialized_files: dict[str, dict[str, Any]] | None = None,
        incoming_message: dict[str, Any] | None = None,
        include_meaning_tree: bool = False,
        include_direct_child_code: bool = False,
        attachments: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return build_powan_context(
            project=project,
            document_name=document_name,
            document=document,
            node_id=node_id,
            conversation=conversation,
            messages=messages,
            materialized_files=materialized_files,
            user_text=user_text,
            incoming_message=incoming_message,
            include_meaning_tree=include_meaning_tree,
            include_direct_child_code=include_direct_child_code,
            attachments=attachments,
        )

    def render_prompt(self, payload: dict[str, Any]) -> str:
        if isinstance(payload.get("agent"), dict):
            return self.render_agent_prompt(payload)
        context_json = json.dumps(payload, ensure_ascii=False, indent=2)
        code_instruction = ""
        if payload.get("codeWriteMode"):
            code_instruction = "今回は自分のコードを書くための送信です。directChildCode に入っている直下ポワンのコードを先に読んで、それを材料にしてください。\n"
        response_instruction = "" if payload.get("actions", {}).get("commandChainDisabled") else self.render_origin_workflow_response_instruction(payload)
        return f"""絶対ルール:
1. context.incomingMessage を今回の入力の正とする。
2. incomingMessage.allowedAction が read_only なら、確認と要約だけを行う。
3. 操作は context.actions.templates にあるものだけを使う。
4. 選択中の自分だけを対象に確認・保存・報告する。
5. nerve=まだ分解できる意味 / organ=コードを持つ最終単位（300〜500行目安）。
6. 添付や実体ファイルが必要な時だけ context.attachments / context.files の path を参照する。
{code_instruction}現在のポワン文脈:
```json
{context_json}
```
{response_instruction}
"""

    def render_agent_prompt(self, payload: dict[str, Any]) -> str:
        context_json = json.dumps(payload, ensure_ascii=False, indent=2)
        return f"""エージェント入力:
```json
{context_json}
```
"""

    def render_origin_workflow_response_instruction(self, payload: dict[str, Any]) -> str:
        incoming_message = payload.get("incomingMessage") if isinstance(payload.get("incomingMessage"), dict) else {}
        body = incoming_message.get("body") if isinstance(incoming_message.get("body"), dict) else {}
        if body.get("task") != "origin-workflow":
            return ""
        stage = str(body.get("stage") or "").strip()
        response_shape = self.origin_workflow_response_shape(stage)
        if not response_shape:
            return ""
        return (
            "\n次の形のJSONで本文を作ること。\n"
            "```json\n"
            f"{json.dumps(response_shape, ensure_ascii=False, indent=2)}\n"
            "```\n"
        )

    def origin_workflow_response_shape(self, stage: str) -> dict[str, Any]:
        if stage == "assess":
            return {
                "workflowStage": "assessment",
                "status": "possible",
                "reason": "達成可能/不可能の短い理由",
                "findings": ["自分と配下を見て分かったこと"],
                "problems": [],
                "proposal": "問題がある場合の方向性提案。問題なしなら次にプラン化する観点",
                "report": "人間が読むための状況把握報告",
            }
        if stage == "request-plan":
            return {
                "workflowStage": "plan",
                "status": "planned",
                "reason": "このプランで進められる理由",
                "phasesNote": "phases は1件～10件程度の配列。各PHASEに checks（サーバーが機械実行する検証）を1件以上入れる。",
                "phases": [
                    {
                        "id": "phase-1",
                        "title": "最初のPHASE名",
                        "goal": "このPHASEだけで達成すること",
                        "actions": ["実行する作業"],
                        "acceptance": "このPHASEの完了条件",
                        "checks": [
                            {"type": "command", "command": "終了コード0なら合格のコマンド"},
                            {"type": "file_exists", "path": "プロジェクト内の相対パス"},
                            {"type": "code_written", "title": "コードが保存されているべきポワン名"},
                        ],
                    },
                    {
                        "id": "phase-2",
                        "title": "次のPHASE名",
                        "goal": "このPHASEだけで達成すること",
                        "actions": ["実行する作業"],
                        "acceptance": "このPHASEの完了条件",
                        "checks": [
                            {"type": "command", "command": "終了コード0なら合格のコマンド"},
                        ],
                    }
                ],
                "report": "人間が読むためのプラン説明",
            }
        if stage == "run-phase":
            return {
                "workflowStage": "phase_result",
                "status": "achieved",
                "delegated": False,
                "downstreamPending": [],
                "completedOutputs": ["このPHASEで実際に完成した成果"],
                "verification": ["実際に確認したこと"],
                "reason": "指定PHASEが達成/未達の短い理由",
                "returnInstruction": "",
                "report": "人間が読むためのPHASE結果報告",
            }
        return {}

    def render_summary_prompt(self, source_text: str, max_chars: int) -> str:
        return f"""この会話を次のセッションへ渡すために要約する。
{int(max_chars)}文字以内に収める。
出力は要約本文だけにする。見出し、前置き、コードブロックを付けない。
古い完了済み詳細と重複を削り、未完了の依頼、決定、重要な制約、直近の状態を残す。

{source_text}
"""

    def render_summary_retry_prompt(self, source_text: str, max_chars: int) -> str:
        return f"""同じ内容を指定文字数以内の要約本文だけに短くする。見出しを付けない。
{int(max_chars)}文字以内に収める。
出力は要約本文だけにする。見出し、前置き、コードブロックを付けない。

{source_text}
"""

    def build_summary_source(self, messages: list[dict[str, Any]]) -> dict[str, Any]:
        parts: list[str] = []
        turn_count = 0
        for message in messages:
            role = str(message.get("role") or "").strip() or "unknown"
            text = self.clean_summary_block(str(message.get("text") or ""))
            if not text:
                continue
            if role == "system" and text.startswith("これまでの会話の要約:"):
                parts.append(self.clean_summary_block(text.replace("これまでの会話の要約:", "", 1)))
                continue
            parts.append(f"{role}:\n{text}")
            if role in {"user", "assistant"}:
                turn_count += 1
        source_text = "\n\n".join(part for part in parts if part).strip()
        return {
            "text": source_text,
            "input_chars": len(source_text),
            "turn_count": turn_count,
        }

    def clean_summary_block(self, text: str) -> str:
        lines = [line.rstrip() for line in text.strip().splitlines()]
        cleaned: list[str] = []
        previous_blank = False
        for line in lines:
            is_blank = not line.strip()
            if is_blank and previous_blank:
                continue
            cleaned.append(line)
            previous_blank = is_blank
        return "\n".join(cleaned).strip()

    def read_last_message(self, output_path: Path) -> str:
        if not output_path.exists():
            return ""
        try:
            return output_path.read_text(encoding="utf-8")
        except OSError:
            return ""

    def thread_id_from_stdout(self, stdout: str) -> str | None:
        for event in self.json_events(stdout):
            if event.get("type") == "thread.started" and event.get("thread_id"):
                return str(event["thread_id"])
        return None

    def last_agent_message(self, stdout: str) -> str:
        last = ""
        for event in self.json_events(stdout):
            item = event.get("item") if event.get("type") == "item.completed" else None
            if item and item.get("type") == "agent_message":
                last = str(item.get("text") or "")
        return last

    def json_events(self, stdout: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(event, dict):
                events.append(event)
        return events
