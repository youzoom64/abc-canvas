from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_bridge import CodexPowanBridge, CodexRunResult, CodexThreadForkResult


OBSERVED_2314_STDOUT = (
    Path(__file__).parent / "fixtures" / "codex_resume_failure_sanitized.jsonl"
)


class CodexResumeRecoveryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.logs: list[tuple[str, str, dict]] = []
        self.runtime_updates: list[dict] = []
        self.events: list[dict] = []
        self.persisted: list[tuple[str, str]] = []
        self.bridge = CodexPowanBridge(
            lambda level, event, fields: self.logs.append((level, event, fields))
        )
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)

    @staticmethod
    def invalid_resume_result(thread_id: str = "thread-old") -> CodexRunResult:
        return CodexRunResult(
            text="",
            thread_id=thread_id,
            returncode=1,
            stdout=OBSERVED_2314_STDOUT.read_text(encoding="utf-8"),
            stderr=(
                "2026-07-13T14:14:18.245065Z WARN codex_core::responses_retry: "
                "stream disconnected - retrying sampling request (5/5 in 3.169s)...\n"
                "2026-07-13T14:14:22.459611Z WARN codex_core::client: falling back to HTTP\n"
            ),
            duration_ms=10,
            resumed=True,
            command=["codex", "exec", "resume"],
            terminal_event="turn.failed",
        )

    @staticmethod
    def success_result(thread_id: str = "thread-forked") -> CodexRunResult:
        return CodexRunResult(
            text="recovered reply",
            thread_id=thread_id,
            returncode=0,
            stdout='{"type":"turn.completed"}\n',
            stderr="",
            duration_ms=12,
            resumed=True,
            command=["codex", "exec", "resume"],
            terminal_event="turn.completed",
            logical_completed=True,
        )

    @staticmethod
    def fork_result() -> CodexThreadForkResult:
        return CodexThreadForkResult(
            thread_id="thread-forked",
            source_thread_id="thread-old",
            returncode=0,
            stdout="",
            stderr="",
            duration_ms=5,
            command=["codex", "app-server", "--stdio"],
        )

    @staticmethod
    def terminal_candidate(attempt_no: int, event: str) -> dict:
        return {
            "stateEvent": "attempt.terminal",
            "attemptNo": int(attempt_no),
            "runtimeState": "finalizing",
            "terminalCandidate": event,
            "terminalEvent": "",
        }

    def terminal_state_updates(self) -> list[dict]:
        return [
            values
            for values in self.runtime_updates
            if values.get("stateEvent")
            in {"attempt.terminal", "attempt.superseded", "run.terminal"}
        ]

    def logged_state_events(self) -> set[tuple[str, int]]:
        return {
            (str(fields.get("stateEvent") or ""), int(fields.get("attemptNo") or 0))
            for _level, _event, fields in self.logs
            if fields.get("stateEvent")
        }

    def assert_terminal_observation_contract(self, updates: list[dict]) -> None:
        required = {"stateEvent", "attemptNo", "runtimeState", "terminalCandidate", "terminalEvent"}
        for update in updates:
            self.assertTrue(required.issubset(update), f"incomplete terminal observation: {update}")

    def run_bridge(self, run_side_effect, *, fork_side_effect=None) -> CodexRunResult:
        with (
            patch.object(self.bridge, "prompt_payload", return_value={"actions": {}}),
            patch.object(self.bridge, "render_prompt", return_value="prompt"),
            patch.object(self.bridge, "run_codex", side_effect=run_side_effect) as run_mock,
            patch.object(
                self.bridge,
                "fork_thread",
                return_value=self.fork_result() if fork_side_effect is None else None,
                side_effect=fork_side_effect,
            ) as fork_mock,
        ):
            result = self.bridge.run(
                project_root=self.root,
                project="project",
                document_name="project.powan",
                document={"nodes": []},
                node_id="node-1",
                user_text="reply",
                conversation={"id": 7, "codexThreadId": "thread-old"},
                messages=[],
                incoming_message={"taskId": "task-1"},
                agent_run_id=11,
                on_event=self.events.append,
                on_runtime_update=self.runtime_updates.append,
                on_thread_recovered=lambda old, new: self.persisted.append((old, new)),
            )
        self.run_mock = run_mock
        self.fork_mock = fork_mock
        return result

    def test_invalid_resume_forks_persists_and_retries_once(self) -> None:
        calls = 0

        def fake_run(*_args, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                kwargs["on_runtime_update"](self.terminal_candidate(1, "turn.failed"))
                kwargs["on_event"]({"type": "turn.failed"})
                return self.invalid_resume_result()
            kwargs["on_runtime_update"](self.terminal_candidate(2, "turn.completed"))
            kwargs["on_event"]({"type": "turn.completed"})
            return self.success_result()

        def observed_fork(**_kwargs):
            first = self.terminal_state_updates()
            self.assertEqual(
                [(update["stateEvent"], update["attemptNo"]) for update in first],
                [("attempt.terminal", 1)],
            )
            self.assertFalse(any(update.get("terminalEvent") for update in first))
            return self.fork_result()

        result = self.run_bridge(fake_run, fork_side_effect=observed_fork)

        self.assertEqual(calls, 2)
        self.fork_mock.assert_called_once()
        self.assertEqual(self.persisted, [("thread-old", "thread-forked")])
        self.assertEqual(result.text, "recovered reply")
        self.assertTrue(result.resume_recovery_attempted)
        self.assertEqual(result.resume_recovery_source_thread_id, "thread-old")
        self.assertEqual(result.resume_recovery_thread_id, "thread-forked")
        updates = self.terminal_state_updates()
        self.assert_terminal_observation_contract(updates)
        self.assertEqual(
            [
                (
                    update["stateEvent"],
                    update["attemptNo"],
                    update.get("terminalCandidate") or "",
                    update.get("terminalEvent") or "",
                )
                for update in updates
            ],
            [
                ("attempt.terminal", 1, "turn.failed", ""),
                ("attempt.superseded", 1, "turn.failed", ""),
                ("attempt.terminal", 2, "turn.completed", ""),
                ("run.terminal", 2, "turn.completed", "turn.completed"),
            ],
        )
        self.assertEqual(updates[0]["runtimeState"], "finalizing")
        self.assertIn("runtimeState", updates[1])
        self.assertEqual(updates[2]["runtimeState"], "finalizing")
        self.assertEqual(updates[3]["runtimeState"], "completed")
        self.assertEqual([event["type"] for event in self.events], ["turn.completed"])
        self.assertTrue(
            {
                ("attempt.superseded", 1),
                ("run.terminal", 2),
            }.issubset(self.logged_state_events())
        )
        log_names = [event for _level, event, _fields in self.logs]
        self.assertEqual(
            [name for name in log_names if name.startswith("codex-resume-recovery-")],
            [
                "codex-resume-recovery-detected",
                "codex-resume-recovery-fork-started",
                "codex-resume-recovery-fork-succeeded",
                "codex-resume-recovery-retry-started",
                "codex-resume-recovery-retry-completed",
            ],
        )
        succeeded = next(fields for _level, name, fields in self.logs if name.endswith("fork-succeeded"))
        self.assertEqual(succeeded["sourceThreadId"], "thread-old")
        self.assertEqual(succeeded["threadId"], "thread-forked")
        self.assertEqual(succeeded["taskId"], "task-1")
        detected = next(fields for _level, name, fields in self.logs if name.endswith("recovery-detected"))
        self.assertEqual(detected["fingerprint"]["transportErrorItemCount"], 1)

    def test_observed_2314_fixture_preserves_real_stdout_order(self) -> None:
        events = [json.loads(line) for line in OBSERVED_2314_STDOUT.read_text(encoding="utf-8").splitlines()]
        self.assertEqual(
            [event["type"] for event in events],
            [
                "thread.started",
                "turn.started",
                "error",
                "error",
                "error",
                "error",
                "item.completed",
                "error",
                "turn.failed",
            ],
        )
        self.assertEqual(events[6]["item"]["type"], "error")
        self.assertIn("HTTPS transport", events[6]["item"]["message"])
        self.assertEqual(events[7]["message"], '{"detail":"Bad Request"}')

    def test_fork_failure_keeps_original_terminal_and_does_not_blank_fallback(self) -> None:
        def fake_run(*_args, **kwargs):
            kwargs["on_runtime_update"](self.terminal_candidate(1, "turn.failed"))
            kwargs["on_event"]({"type": "turn.failed"})
            return self.invalid_resume_result()

        def failing_fork(**_kwargs):
            first = self.terminal_state_updates()
            self.assertEqual(
                [(update["stateEvent"], update["attemptNo"]) for update in first],
                [("attempt.terminal", 1)],
            )
            self.assertFalse(any(update.get("terminalEvent") for update in first))
            raise RuntimeError("fork unavailable")

        result = self.run_bridge(fake_run, fork_side_effect=failing_fork)

        self.assertEqual(self.run_mock.call_count, 1)
        self.fork_mock.assert_called_once()
        self.assertEqual(result.thread_id, "thread-old")
        self.assertEqual(self.persisted, [])
        updates = self.terminal_state_updates()
        self.assert_terminal_observation_contract(updates)
        self.assertEqual(
            [
                (
                    update["stateEvent"],
                    update["attemptNo"],
                    update.get("terminalCandidate") or "",
                    update.get("terminalEvent") or "",
                )
                for update in updates
            ],
            [
                ("attempt.terminal", 1, "turn.failed", ""),
                ("run.terminal", 1, "turn.failed", "turn.failed"),
            ],
        )
        self.assertEqual(updates[0]["runtimeState"], "finalizing")
        self.assertEqual(updates[1]["runtimeState"], "failed")
        self.assertEqual([event["type"] for event in self.events], ["turn.failed"])
        self.assertIn(("run.terminal", 1), self.logged_state_events())
        self.assertTrue(any(name == "codex-resume-recovery-fork-failed" for _level, name, _fields in self.logs))

    def test_generic_bad_request_does_not_fork(self) -> None:
        generic = self.invalid_resume_result()
        generic.stdout = (
            '{"type":"error","message":"{\\"detail\\":\\"Bad Request\\"}"}\n'
            '{"type":"turn.failed","error":{"message":"{\\"detail\\":\\"Bad Request\\"}"}}\n'
        )
        generic.stderr = '{"detail":"Bad Request"}'

        def fake_run(*_args, **kwargs):
            kwargs["on_runtime_update"](self.terminal_candidate(1, "turn.failed"))
            kwargs["on_event"]({"type": "turn.failed"})
            return generic

        result = self.run_bridge(fake_run)

        self.assertIs(result, generic)
        self.fork_mock.assert_not_called()
        self.assertEqual(self.run_mock.call_count, 1)
        updates = self.terminal_state_updates()
        self.assert_terminal_observation_contract(updates)
        self.assertEqual(
            [(update["stateEvent"], update["attemptNo"]) for update in updates],
            [("attempt.terminal", 1), ("run.terminal", 1)],
        )
        self.assertEqual(updates[-1]["runtimeState"], "failed")
        self.assertEqual(updates[-1]["terminalEvent"], "turn.failed")

    def test_retry_failure_never_forks_twice(self) -> None:
        calls = 0

        def fake_run(*_args, **kwargs):
            nonlocal calls
            calls += 1
            kwargs["on_runtime_update"](self.terminal_candidate(calls, "turn.failed"))
            kwargs["on_event"]({"type": "turn.failed"})
            return self.invalid_resume_result("thread-old" if calls == 1 else "thread-forked")

        result = self.run_bridge(fake_run)

        self.assertEqual(calls, 2)
        self.fork_mock.assert_called_once()
        self.assertEqual(result.thread_id, "thread-forked")
        self.assertTrue(result.resume_recovery_attempted)
        updates = self.terminal_state_updates()
        self.assert_terminal_observation_contract(updates)
        self.assertEqual(
            [
                (
                    update["stateEvent"],
                    update["attemptNo"],
                    update.get("terminalCandidate") or "",
                    update.get("terminalEvent") or "",
                )
                for update in updates
            ],
            [
                ("attempt.terminal", 1, "turn.failed", ""),
                ("attempt.superseded", 1, "turn.failed", ""),
                ("attempt.terminal", 2, "turn.failed", ""),
                ("run.terminal", 2, "turn.failed", "turn.failed"),
            ],
        )
        self.assertEqual(updates[-1]["runtimeState"], "failed")
        self.assertTrue(any(name == "codex-resume-recovery-retry-failed" for _level, name, _fields in self.logs))

    def test_response_or_side_effect_items_prevent_automatic_replay(self) -> None:
        for item_type in ("agent_message", "command_execution", "file_change", "mcp_tool_call"):
            with self.subTest(item_type=item_type):
                side_effecting = self.invalid_resume_result()
                side_effecting.stdout = (
                    json.dumps(
                        {
                            "type": "item.completed",
                            "item": {"type": item_type, "text": "work already started"},
                        }
                    )
                    + "\n"
                    + side_effecting.stdout
                )

                result = self.run_bridge(lambda *_args, **_kwargs: side_effecting)

                self.assertIs(result, side_effecting)
                self.fork_mock.assert_not_called()


if __name__ == "__main__":
    unittest.main()
