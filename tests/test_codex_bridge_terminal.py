from __future__ import annotations

import json
import os
import sys
import tempfile
import textwrap
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_bridge import CodexPowanBridge


@unittest.skipUnless(os.name == "nt", "Windows process-tree behavior")
class CodexTerminalCompletionTest(unittest.TestCase):
    def make_fake_codex(self, root: Path, mode: str) -> Path:
        script = root / f"fake_codex_{mode}.py"
        script.write_text(
            textwrap.dedent(
                f"""
                import json, subprocess, sys, time
                args = sys.argv[1:]
                output_path = args[args.index('-o') + 1]
                sys.stdin.read()
                mode = {mode!r}
                print(json.dumps({{'type': 'thread.started', 'thread_id': 'fake-thread'}}), flush=True)
                if mode == 'completed_child':
                    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
                    text = f'FAKE_COMPLETE child={{child.pid}}'
                    open(output_path, 'w', encoding='utf-8').write(text)
                    print(json.dumps({{'type': 'item.completed', 'item': {{'type': 'agent_message', 'text': text}}}}), flush=True)
                    print(json.dumps({{'type': 'turn.completed'}}), flush=True)
                    time.sleep(60)
                elif mode == 'failed':
                    print(json.dumps({{'type': 'turn.failed', 'error': {{'message': 'fake failure'}}}}), flush=True)
                    time.sleep(60)
                elif mode == 'no_terminal':
                    sys.exit(7)
                elif mode == 'timeout':
                    time.sleep(60)
                """
            ),
            encoding="utf-8",
        )
        wrapper = root / f"fake_codex_{mode}.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return wrapper

    def run_fake(self, mode: str, *, timeout: float = 5.0):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        command = self.make_fake_codex(root, mode)
        events: list[dict] = []
        runtime: list[dict] = []
        logs: list[tuple[str, str, dict]] = []
        cleanup_runtime: list[list[dict]] = []
        bridge = CodexPowanBridge(
            lambda level, event, fields: logs.append((level, event, fields)),
            timeout_seconds=timeout,
            terminal_grace_seconds=0.15,
        )
        terminate_process_tree = bridge.terminate_process_tree

        def observe_cleanup(process):
            cleanup_runtime.append([dict(values) for values in runtime])
            return terminate_process_tree(process)

        with (
            patch.object(bridge, "resolve_codex_command", return_value=str(command)),
            patch.object(bridge, "terminate_process_tree", side_effect=observe_cleanup),
        ):
            result = bridge.run_codex(
                root,
                "test",
                thread_id=None,
                tool_env={},
                on_event=events.append,
                on_runtime_update=runtime.append,
            )
        self.addCleanup(lambda: Path(result.output_path).unlink(missing_ok=True))
        self.last_bridge_logs = logs
        self.last_cleanup_runtime = cleanup_runtime
        return bridge, result, events, runtime

    def test_completed_turn_with_long_lived_child_is_logically_completed_and_tree_is_stopped(self) -> None:
        bridge, result, events, runtime = self.run_fake("completed_child")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.terminal_event, "turn.completed")
        self.assertTrue(result.logical_completed)
        self.assertTrue(result.terminal_cleanup_forced)
        self.assertEqual(result.text.split()[0], "FAKE_COMPLETE")
        child_pid = int(result.text.split("child=", 1)[1])
        for _ in range(30):
            if not bridge.is_pid_running(child_pid):
                break
            time.sleep(0.05)
        self.assertFalse(bridge.is_pid_running(child_pid))
        self.assertTrue(any(event.get("type") == "turn.completed" for event in events))
        candidate = next(update for update in runtime if update.get("stateEvent") == "attempt.terminal")
        self.assertTrue(
            {"stateEvent", "attemptNo", "runtimeState", "terminalCandidate", "terminalEvent"}.issubset(candidate)
        )
        self.assertEqual(candidate["attemptNo"], 1)
        self.assertEqual(candidate["runtimeState"], "finalizing")
        self.assertEqual(candidate["terminalCandidate"], "turn.completed")
        self.assertEqual(candidate.get("terminalEvent") or "", "")
        self.assertTrue(self.last_cleanup_runtime)
        self.assertTrue(
            any(
                update.get("stateEvent") == "attempt.terminal"
                and update.get("attemptNo") == 1
                and update.get("terminalCandidate") == "turn.completed"
                for update in self.last_cleanup_runtime[0]
            ),
            "attempt terminal candidate must be observed before process cleanup",
        )
        state_logs = [
            fields
            for _level, _event, fields in self.last_bridge_logs
            if fields.get("stateEvent") == "attempt.terminal"
        ]
        self.assertTrue(state_logs)
        self.assertTrue(all(fields.get("attemptNo") == 1 for fields in state_logs))

    def test_turn_failed_is_not_reported_as_success(self) -> None:
        _bridge, result, _events, _runtime = self.run_fake("failed")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.terminal_event, "turn.failed")
        self.assertFalse(result.logical_completed)

    def test_terminal_persistence_failure_does_not_publish_completion(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            command = self.make_fake_codex(root, "completed_child")
            events: list[dict] = []
            runtime: list[dict] = []

            def persist(values: dict) -> None:
                runtime.append(values)
                if values.get("stateEvent") == "attempt.terminal":
                    raise RuntimeError("terminal DB commit failed")

            bridge = CodexPowanBridge(
                lambda *_args, **_kwargs: None,
                timeout_seconds=5,
                terminal_grace_seconds=0.15,
            )
            with patch.object(bridge, "resolve_codex_command", return_value=str(command)):
                result = bridge.run_codex(
                    root,
                    "test",
                    thread_id=None,
                    tool_env={},
                    on_event=events.append,
                    on_runtime_update=persist,
                )
            self.addCleanup(lambda: Path(result.output_path).unlink(missing_ok=True))
        self.assertEqual(result.returncode, 75)
        self.assertTrue(Path(result.output_path).exists())
        self.assertFalse(result.logical_completed)
        self.assertFalse(any(event.get("type") == "turn.completed" for event in events))
        candidate = next(update for update in runtime if update.get("stateEvent") == "attempt.terminal")
        self.assertTrue(
            {"stateEvent", "attemptNo", "runtimeState", "terminalCandidate", "terminalEvent"}.issubset(candidate)
        )
        self.assertEqual(candidate["attemptNo"], 1)
        self.assertEqual(candidate["runtimeState"], "finalizing")
        self.assertEqual(candidate["terminalCandidate"], "turn.completed")
        self.assertEqual(candidate.get("terminalEvent") or "", "")

    def test_process_exit_without_terminal_or_output_is_failure(self) -> None:
        _bridge, result, _events, _runtime = self.run_fake("no_terminal")
        self.assertEqual(result.returncode, 7)
        self.assertEqual(result.text, "")
        self.assertEqual(result.terminal_event, "")

    def test_timeout_remains_distinct(self) -> None:
        _bridge, result, _events, runtime = self.run_fake("timeout", timeout=0.25)
        self.assertEqual(result.returncode, 124)
        self.assertIn("timed out", result.stderr)
        self.assertEqual(result.terminal_event, "turn.timeout")
        candidate = next(update for update in runtime if update.get("stateEvent") == "attempt.terminal")
        self.assertTrue(
            {"stateEvent", "attemptNo", "runtimeState", "terminalCandidate", "terminalEvent"}.issubset(candidate)
        )
        self.assertEqual(candidate["attemptNo"], 1)
        self.assertEqual(candidate["runtimeState"], "finalizing")
        self.assertEqual(candidate["terminalCandidate"], "turn.timeout")
        self.assertEqual(candidate.get("terminalEvent") or "", "")

    def test_explicit_cancel_remains_cancelled(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            command = self.make_fake_codex(root, "timeout")
            bridge = CodexPowanBridge(lambda *_args, **_kwargs: None, timeout_seconds=10)
            holder: list = []
            cancel_key = bridge.cancel_key("project", "project.powan", "node")

            def execute() -> None:
                with patch.object(bridge, "resolve_codex_command", return_value=str(command)):
                    holder.append(
                        bridge.run_codex(
                            root,
                            "test",
                            thread_id=None,
                            tool_env={},
                            cancel_key=cancel_key,
                        )
                    )

            thread = threading.Thread(target=execute)
            thread.start()
            for _ in range(100):
                with bridge.process_lock:
                    if cancel_key in bridge.active_processes:
                        break
                time.sleep(0.02)
            self.assertTrue(bridge.cancel(project="project", document_name="project.powan", node_id="node"))
            thread.join(timeout=10)
            self.assertFalse(thread.is_alive())
            self.assertTrue(holder[0].cancelled)
            self.addCleanup(lambda: Path(holder[0].output_path).unlink(missing_ok=True))

    def test_exact_run_cancel_never_kills_a_newer_run_for_the_same_node(self) -> None:
        bridge = CodexPowanBridge(lambda *_args, **_kwargs: None)
        project = "project"
        document = "project.powan"
        node_id = "node"
        active_run_id = 82
        requested_run_id = 81
        key = bridge.cancel_key(project, document, node_id)

        class RunningProcess:
            pid = 45678

            @staticmethod
            def poll() -> None:
                return None

        self.assertTrue(
            bridge.begin_active_run(
                project=project,
                document_name=document,
                node_id=node_id,
                run_id=active_run_id,
            )
        )
        bridge.mark_active_run_process(
            project=project,
            document_name=document,
            node_id=node_id,
            run_id=active_run_id,
            pid=RunningProcess.pid,
        )
        with bridge.process_lock:
            bridge.active_processes[key] = RunningProcess()

        with patch.object(bridge, "terminate_process_tree") as terminate:
            result = bridge.cancel(
                project=project,
                document_name=document,
                node_id=node_id,
                run_id=requested_run_id,
            )

        self.assertFalse(result["cancelled"])
        self.assertFalse(result["ownershipVerified"])
        self.assertEqual(result["reason"], "run-mismatch")
        self.assertEqual(result["runId"], requested_run_id)
        self.assertEqual(result["activeRunId"], active_run_id)
        terminate.assert_not_called()
        with bridge.process_lock:
            self.assertIsInstance(bridge.active_processes.get(key), RunningProcess)

    def test_pid_creation_marker_prevents_reused_pid_kill(self) -> None:
        bridge = CodexPowanBridge(lambda *_args, **_kwargs: None)
        with patch.object(bridge, "process_creation_marker", return_value="actual"):
            with patch.object(bridge, "terminate_pid_tree") as terminate:
                result = bridge.terminate_owned_pid(os.getpid(), "different")
        self.assertFalse(result["ownershipVerified"])
        terminate.assert_not_called()

    def test_ended_popen_is_removed_from_exact_active_run_registry(self) -> None:
        bridge = CodexPowanBridge(lambda *_args, **_kwargs: None)
        project = "ended-process-test"
        document = "project.powan"
        node_id = "node-ended"
        run_id = 59
        key = bridge.cancel_key(project, document, node_id)

        class EndedProcess:
            pid = 45678

            @staticmethod
            def poll() -> int:
                return 0

        self.assertTrue(bridge.begin_active_run(
            project=project,
            document_name=document,
            node_id=node_id,
            run_id=run_id,
        ))
        bridge.mark_active_run_process(
            project=project,
            document_name=document,
            node_id=node_id,
            run_id=run_id,
            pid=EndedProcess.pid,
        )
        with bridge.process_lock:
            bridge.active_processes[key] = EndedProcess()

        self.assertFalse(bridge.is_agent_run_active(
            project=project,
            document_name=document,
            node_id=node_id,
            run_id=run_id,
        ))
        self.assertIsNone(bridge.active_run_info(
            project=project,
            document_name=document,
            node_id=node_id,
            run_id=run_id,
        ))
        with bridge.process_lock:
            self.assertNotIn(key, bridge.active_processes)
            self.assertNotIn(key, bridge.active_runs)


if __name__ == "__main__":
    unittest.main()
