from __future__ import annotations

import json
import os
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_bridge import CodexPowanBridge, CodexRunResult, CodexThreadForkResult


class CodexOutputLifecycleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.logs: list[tuple[str, str, dict]] = []
        self.bridge = CodexPowanBridge(
            lambda level, event, fields: self.logs.append((level, event, fields)),
            terminal_grace_seconds=0.05,
        )

    def make_long_running_fake_codex(self) -> Path:
        script = self.root / "fake_codex_long_running.py"
        script.write_text(
            textwrap.dedent(
                """
                import json, subprocess, sys, time
                args = sys.argv[1:]
                output_path = args[args.index('-o') + 1]
                child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
                open(output_path, 'w', encoding='utf-8').write(f'started child={child.pid}')
                print(json.dumps({'type': 'thread.started', 'thread_id': 'thread-orphan-test'}), flush=True)
                sys.stdin.read()
                time.sleep(60)
                """
            ),
            encoding="utf-8",
        )
        wrapper = self.root / "fake_codex_long_running.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        return wrapper

    def result(
        self,
        name: str,
        *,
        text: str = "completed output",
        returncode: int = 0,
        terminal_event: str = "turn.completed",
        resumed: bool = False,
        thread_id: str | None = "thread-new",
    ) -> CodexRunResult:
        output_path = self.root / name
        output_path.write_text(text, encoding="utf-8")
        return CodexRunResult(
            text=text,
            thread_id=thread_id,
            returncode=returncode,
            stdout="",
            stderr="",
            duration_ms=1,
            resumed=resumed,
            command=["codex", "exec"],
            terminal_event=terminal_event,
            logical_completed=terminal_event == "turn.completed" and returncode == 0,
            output_path=str(output_path),
        )

    def run_bridge(
        self,
        run_side_effect,
        *,
        conversation: dict | None = None,
        on_runtime_update=None,
        on_thread_recovered=None,
        fork_result: CodexThreadForkResult | None = None,
    ) -> CodexRunResult:
        with (
            patch.object(self.bridge, "prompt_payload", return_value={"actions": {}}),
            patch.object(self.bridge, "render_prompt", return_value="prompt"),
            patch.object(self.bridge, "run_codex", side_effect=run_side_effect),
            patch.object(
                self.bridge,
                "fork_thread",
                return_value=fork_result
                or CodexThreadForkResult(
                    thread_id="thread-forked",
                    source_thread_id="thread-old",
                    returncode=0,
                    stdout="",
                    stderr="",
                    duration_ms=1,
                    command=["codex", "app-server"],
                ),
            ),
        ):
            return self.bridge.run(
                project_root=self.root,
                project="project",
                document_name="project.powan",
                document={"nodes": []},
                node_id="node-1",
                user_text="reply",
                conversation=conversation or {"id": 1},
                messages=[],
                agent_run_id=41,
                on_runtime_update=on_runtime_update,
                on_thread_recovered=on_thread_recovered,
            )

    def test_run_terminal_callback_sees_file_before_successful_cleanup(self) -> None:
        result = self.result("success.txt")
        callback_events: list[str] = []

        def persist(observation: dict) -> bool:
            callback_events.append(str(observation.get("stateEvent") or ""))
            if observation.get("stateEvent") == "run.terminal":
                self.assertTrue(Path(result.output_path).exists())
                self.assertEqual(observation.get("outputPath"), result.output_path)
            return True

        returned = self.run_bridge(lambda *_args, **_kwargs: result, on_runtime_update=persist)

        self.assertIs(returned, result)
        self.assertEqual(callback_events, ["run.terminal"])
        self.assertFalse(Path(result.output_path).exists())
        self.assertTrue(any(event == "codex-output-file-cleaned" for _level, event, _fields in self.logs))

    def test_missing_terminal_callback_keeps_file(self) -> None:
        result = self.result("no-callback.txt")

        returned = self.run_bridge(lambda *_args, **_kwargs: result)

        self.assertIs(returned, result)
        self.assertTrue(Path(result.output_path).exists())
        retained = [fields for _level, event, fields in self.logs if event == "codex-output-file-retained"]
        self.assertEqual(retained[-1]["reason"], "run-terminal-callback-unavailable")

    def test_rejected_run_terminal_ack_keeps_file(self) -> None:
        result = self.result("rejected-terminal.txt")

        returned = self.run_bridge(
            lambda *_args, **_kwargs: result,
            on_runtime_update=lambda _values: {"applied": False, "reason": "revision_conflict"},
        )

        self.assertIs(returned, result)
        self.assertTrue(Path(result.output_path).exists())
        retained = [fields for _level, event, fields in self.logs if event == "codex-output-file-retained"]
        self.assertEqual(retained[-1]["reason"], "run-terminal-callback-rejected")

    def test_equivalent_terminal_ack_can_authorize_cleanup(self) -> None:
        result = self.result("equivalent-terminal.txt")

        returned = self.run_bridge(
            lambda *_args, **_kwargs: result,
            on_runtime_update=lambda _values: {"applied": False, "accepted": True},
        )

        self.assertIs(returned, result)
        self.assertFalse(Path(result.output_path).exists())

    def test_run_terminal_callback_error_keeps_file_for_monitor(self) -> None:
        result = self.result("callback-error.txt")

        def fail_terminal(observation: dict) -> None:
            if observation.get("stateEvent") == "run.terminal":
                self.assertTrue(Path(result.output_path).exists())
                raise RuntimeError("DB unavailable")

        with self.assertRaisesRegex(RuntimeError, "DB unavailable"):
            self.run_bridge(lambda *_args, **_kwargs: result, on_runtime_update=fail_terminal)

        self.assertTrue(Path(result.output_path).exists())
        retained = [fields for _level, event, fields in self.logs if event == "codex-output-file-retained"]
        self.assertEqual(retained[-1]["reason"], "run-terminal-callback-failed")

    def test_process_exit_without_terminal_keeps_file_after_db_ack(self) -> None:
        result = self.result(
            "abnormal-process.txt",
            text="partial recoverable output",
            returncode=7,
            terminal_event="",
        )

        self.run_bridge(lambda *_args, **_kwargs: result, on_runtime_update=lambda _values: True)

        self.assertTrue(Path(result.output_path).exists())
        retained = [fields for _level, event, fields in self.logs if event == "codex-output-file-retained"]
        self.assertEqual(retained[-1]["reason"], "process-exited-without-terminal")

    def test_invalid_resume_attempt_is_cleaned_only_after_retry_state_ack(self) -> None:
        first = self.result(
            "resume-attempt-1.txt",
            text="failed transport output",
            returncode=1,
            terminal_event="turn.failed",
            resumed=True,
            thread_id="thread-old",
        )
        second = self.result(
            "resume-attempt-2.txt",
            resumed=True,
            thread_id="thread-forked",
        )
        calls = 0
        observed: list[str] = []

        def fake_run(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return first
            self.assertFalse(Path(first.output_path).exists())
            return second

        def persist(observation: dict) -> bool:
            event = str(observation.get("stateEvent") or "")
            observed.append(event)
            if event in {"attempt.superseded", "run.retrying"}:
                self.assertTrue(Path(first.output_path).exists())
            if event == "run.terminal":
                self.assertTrue(Path(second.output_path).exists())
            return True

        with patch.object(self.bridge, "invalid_resume_recovery_fingerprint", return_value={"kind": "test"}):
            returned = self.run_bridge(
                fake_run,
                conversation={"id": 1, "codexThreadId": "thread-old"},
                on_runtime_update=persist,
                on_thread_recovered=lambda _old, _new: None,
            )

        self.assertIs(returned, second)
        self.assertEqual(calls, 2)
        self.assertEqual(observed, ["attempt.superseded", "run.retrying", "run.terminal"])
        self.assertFalse(Path(first.output_path).exists())
        self.assertFalse(Path(second.output_path).exists())

    def test_retry_state_callback_error_keeps_superseded_attempt_output(self) -> None:
        first = self.result(
            "resume-retry-callback-error.txt",
            text="failed transport output",
            returncode=1,
            terminal_event="turn.failed",
            resumed=True,
            thread_id="thread-old",
        )
        calls = 0

        def fake_run(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            return first

        def persist(observation: dict) -> None:
            if observation.get("stateEvent") == "run.retrying":
                self.assertTrue(Path(first.output_path).exists())
                raise RuntimeError("retry state DB unavailable")

        with (
            patch.object(self.bridge, "invalid_resume_recovery_fingerprint", return_value={"kind": "test"}),
            self.assertRaisesRegex(RuntimeError, "retry state DB unavailable"),
        ):
            self.run_bridge(
                fake_run,
                conversation={"id": 1, "codexThreadId": "thread-old"},
                on_runtime_update=persist,
                on_thread_recovered=lambda _old, _new: None,
            )

        self.assertEqual(calls, 1)
        self.assertTrue(Path(first.output_path).exists())
        retained = [fields for _level, event, fields in self.logs if event == "codex-output-file-retained"]
        self.assertEqual(retained[-1]["reason"], "retry-state-callback-failed")

    def test_rejected_retry_state_ack_keeps_superseded_attempt_output(self) -> None:
        first = self.result(
            "resume-retry-callback-rejected.txt",
            text="failed transport output",
            returncode=1,
            terminal_event="turn.failed",
            resumed=True,
            thread_id="thread-old",
        )

        def persist(observation: dict):
            if observation.get("stateEvent") == "run.retrying":
                return {"applied": False, "reason": "revision_conflict"}
            return {"applied": True}

        with (
            patch.object(self.bridge, "invalid_resume_recovery_fingerprint", return_value={"kind": "test"}),
            self.assertRaisesRegex(RuntimeError, "retry state observation was rejected"),
        ):
            self.run_bridge(
                lambda *_args, **_kwargs: first,
                conversation={"id": 1, "codexThreadId": "thread-old"},
                on_runtime_update=persist,
                on_thread_recovered=lambda _old, _new: None,
            )

        self.assertTrue(Path(first.output_path).exists())
        retained = [fields for _level, event, fields in self.logs if event == "codex-output-file-retained"]
        self.assertEqual(retained[-1]["reason"], "retry-state-callback-rejected")

    def test_summary_retry_cleans_first_attempt_after_retry_state_ack(self) -> None:
        first = self.result("summary-attempt-1.txt", text="x" * 3001)
        second = self.result("summary-attempt-2.txt", text="short summary")
        calls = 0
        observed: list[str] = []

        def fake_run(*_args, **_kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return first
            self.assertFalse(Path(first.output_path).exists())
            return second

        def persist(observation: dict) -> bool:
            event = str(observation.get("stateEvent") or "")
            observed.append(event)
            if event in {"attempt.terminal", "attempt.superseded", "run.retrying"}:
                self.assertTrue(Path(first.output_path).exists())
            if event == "run.terminal":
                self.assertTrue(Path(second.output_path).exists())
            return True

        with (
            patch.object(
                self.bridge,
                "build_summary_source",
                return_value={"text": "source", "input_chars": 6, "turn_count": 1},
            ),
            patch.object(self.bridge, "render_summary_prompt", return_value="summary prompt"),
            patch.object(self.bridge, "render_summary_retry_prompt", return_value="retry prompt"),
            patch.object(self.bridge, "run_codex", side_effect=fake_run),
        ):
            returned = self.bridge.summarize_conversation(
                project_root=self.root,
                project="project",
                document_name="project.powan",
                node_id="node-1",
                messages=[],
                agent_run_id=42,
                on_runtime_update=persist,
            )

        self.assertIs(returned, second)
        self.assertEqual(calls, 2)
        self.assertEqual(
            observed,
            ["attempt.terminal", "attempt.superseded", "run.retrying", "run.terminal"],
        )
        self.assertFalse(Path(first.output_path).exists())
        self.assertFalse(Path(second.output_path).exists())

    @unittest.skipUnless(os.name == "nt", "fake Codex command wrapper is Windows-specific")
    def test_post_start_callback_errors_kill_owned_process_tree_and_retain_output(self) -> None:
        command = self.make_long_running_fake_codex()

        for failure_site in (
            "on_process_started",
            "on_process_started_oserror",
            "process.started",
            "process.started_rejected",
        ):
            with self.subTest(failure_site=failure_site):
                logs: list[tuple[str, str, dict]] = []
                bridge = CodexPowanBridge(
                    lambda level, event, fields: logs.append((level, event, fields)),
                    terminal_grace_seconds=0.05,
                )
                parent_pid = 0

                def process_started(pid: int) -> None:
                    nonlocal parent_pid
                    parent_pid = pid
                    if failure_site == "on_process_started":
                        time.sleep(0.4)
                        raise RuntimeError("pid callback failed")
                    if failure_site == "on_process_started_oserror":
                        time.sleep(0.4)
                        raise OSError("pid callback IO failed")

                def runtime_update(observation: dict):
                    if failure_site == "process.started" and observation.get("stateEvent") == "process.started":
                        time.sleep(0.4)
                        raise RuntimeError("state callback failed")
                    if failure_site == "process.started_rejected" and observation.get("stateEvent") == "process.started":
                        time.sleep(0.4)
                        return {"applied": False, "reason": "revision_conflict"}
                    return None

                with patch.object(bridge, "resolve_codex_command", return_value=str(command)):
                    result = bridge.run_codex(
                        self.root,
                        "prompt",
                        thread_id=None,
                        tool_env={},
                        cancel_key=bridge.cancel_key("project", "project.powan", failure_site),
                        on_process_started=process_started,
                        on_runtime_update=runtime_update,
                    )

                self.addCleanup(lambda path=result.output_path: Path(path).unlink(missing_ok=True))
                self.assertEqual(result.returncode, 75)
                self.assertTrue(result.output_path)
                self.assertTrue(Path(result.output_path).exists())
                self.assertFalse(bridge.is_pid_running(parent_pid))
                child_pid = int(result.text.split("child=", 1)[1])
                for _ in range(20):
                    if not bridge.is_pid_running(child_pid):
                        break
                    time.sleep(0.05)
                self.assertFalse(bridge.is_pid_running(child_pid))
                self.assertEqual(bridge.active_processes, {})
                aborted = [fields for _level, event, fields in logs if event == "codex-exec-post-start-aborted"]
                self.assertTrue(aborted)
                self.assertFalse(aborted[-1]["processStillRunning"])

    @unittest.skipUnless(os.name == "nt", "fake Codex command wrapper is Windows-specific")
    def test_run_codex_returns_recoverable_output_path_without_deleting_it(self) -> None:
        script = self.root / "fake_codex.py"
        script.write_text(
            textwrap.dedent(
                """
                import json, sys
                args = sys.argv[1:]
                output_path = args[args.index('-o') + 1]
                sys.stdin.read()
                open(output_path, 'w', encoding='utf-8').write('durable output')
                print(json.dumps({'type': 'thread.started', 'thread_id': 'thread-low-level'}), flush=True)
                print(json.dumps({'type': 'turn.completed'}), flush=True)
                """
            ),
            encoding="utf-8",
        )
        wrapper = self.root / "fake_codex.cmd"
        wrapper.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
        runtime: list[dict] = []

        with patch.object(self.bridge, "resolve_codex_command", return_value=str(wrapper)):
            result = self.bridge.run_codex(
                self.root,
                "prompt",
                thread_id=None,
                tool_env={},
                on_runtime_update=runtime.append,
            )

        self.addCleanup(lambda: Path(result.output_path).unlink(missing_ok=True))
        self.assertEqual(result.text, "durable output")
        self.assertEqual(result.terminal_event, "turn.completed")
        self.assertTrue(result.output_path)
        self.assertTrue(Path(result.output_path).exists())
        self.assertTrue(any(values.get("stateEvent") == "attempt.terminal" for values in runtime))


if __name__ == "__main__":
    unittest.main()
