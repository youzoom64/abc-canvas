from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from powan_store import PowanStore


class PowanStoreStateAuthorityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.project = "state-authority-test"
        self.document = "main.powan"
        self.node_id = "node-1"
        self.logs: list[tuple[str, str, dict | None]] = []
        self.store = PowanStore(
            Path(self.temp_dir.name) / "powan_work",
            self.document,
            lambda: {"mode": "agent", "nodes": [], "edges": []},
            lambda level, event, payload=None: self.logs.append((level, event, payload)),
        )
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.store.session(self.project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO conversations(
                  document_name, powan_id, title, active, created_at, updated_at
                ) VALUES (?, ?, '', 1, ?, ?)
                """,
                (self.document, self.node_id, now, now),
            )
            self.conversation_id = int(cursor.lastrowid)

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def start_run(self, *, prompt: dict | None = None) -> dict:
        return self.store.start_agent_run(
            self.project,
            self.conversation_id,
            self.node_id,
            prompt or {"source": "test"},
        )

    def terminal_event_rows(self, run_id: int) -> list[dict]:
        with self.store.session(self.project) as connection:
            rows = connection.execute(
                """
                SELECT event_kind, output_path, output_state, payload_json
                FROM agent_run_events
                WHERE run_id = ? AND event_key = 'terminal'
                """,
                (int(run_id),),
            ).fetchall()
        return [dict(row) for row in rows]

    def test_every_legacy_writer_advances_one_revision_through_cas(self) -> None:
        prompt_secret = "PROMPT_BODY_MUST_NOT_BE_LOGGED"
        runtime_secret = "RUNTIME_BODY_MUST_NOT_BE_LOGGED"
        terminal_secret = "TERMINAL_BODY_MUST_NOT_BE_LOGGED"
        finish_secret = "FINISH_BODY_MUST_NOT_BE_LOGGED"
        run = self.start_run(prompt={"source": "test", "secret": prompt_secret})
        run_id = int(run["id"])

        snapshot = self.store.get_agent_run(self.project, run_id)
        self.assertEqual("starting", snapshot["status"])
        self.assertEqual(0, snapshot["stateRevision"])

        snapshot = self.store.update_agent_run_runtime(
            self.project,
            run_id,
            {"phase": "boot", "secretValue": runtime_secret},
        )
        self.assertEqual("starting", snapshot["status"])
        self.assertEqual(1, snapshot["stateRevision"])

        self.store.set_agent_run_pid(self.project, run_id, 43210)
        snapshot = self.store.get_agent_run(self.project, run_id)
        self.assertEqual("running", snapshot["status"])
        self.assertEqual(43210, snapshot["pid"])
        self.assertEqual(2, snapshot["stateRevision"])

        snapshot = self.store.record_agent_run_heartbeat(
            self.project,
            run_id,
            event_type="item.completed",
            heartbeat_at="2026-07-14T01:02:03.004",
        )
        self.assertEqual(3, snapshot["stateRevision"])
        self.assertEqual("item.completed", snapshot["runtime"]["lastEventType"])

        snapshot = self.store.set_agent_run_output_state(
            self.project,
            run_id,
            "pending",
            output_path="J:/tmp/run-output.txt",
        )
        self.assertEqual(4, snapshot["stateRevision"])
        self.assertEqual("J:/tmp/run-output.txt", snapshot["outputPath"])

        snapshot = self.store.mark_agent_run_stalled_if_inactive(
            self.project,
            run_id,
            cutoff_at="9999-12-31T23:59:59.999",
            reason="heartbeat expired",
        )
        self.assertEqual("stalled", snapshot["status"])
        self.assertEqual(5, snapshot["stateRevision"])

        snapshot = self.store.record_agent_run_heartbeat(self.project, run_id)
        self.assertEqual("running", snapshot["status"])
        self.assertEqual(6, snapshot["stateRevision"])

        snapshot = self.store.record_agent_run_terminal(
            self.project,
            run_id,
            "turn.completed",
            output_path="J:/tmp/run-output.txt",
            output_state="pending",
            payload={"secretTerminalPayload": terminal_secret},
        )
        self.assertEqual("finalizing", snapshot["status"])
        self.assertEqual("turn.completed", snapshot["terminalEvent"])
        self.assertEqual(7, snapshot["stateRevision"])

        snapshot = self.store.set_agent_run_output_state(
            self.project,
            run_id,
            "ready",
        )
        self.assertEqual(8, snapshot["stateRevision"])

        snapshot = self.store.finish_agent_run(
            self.project,
            run_id,
            "completed",
            {"finishSecret": finish_secret},
            output_text="converted result",
        )
        self.assertEqual("completed", snapshot["status"])
        self.assertEqual("turn.completed", snapshot["terminalEvent"])
        self.assertEqual(9, snapshot["stateRevision"])

        attempts = self.store.list_codex_run_attempts(self.project, run_id)
        self.assertEqual(1, len(attempts))
        self.assertEqual("completed", attempts[0]["attemptState"])
        self.assertEqual("committed", attempts[0]["terminalDisposition"])
        events = self.terminal_event_rows(run_id)
        self.assertEqual(1, len(events))
        self.assertEqual("turn.completed", events[0]["event_kind"])
        self.assertEqual("ready", events[0]["output_state"])
        self.assertEqual(
            terminal_secret,
            json.loads(events[0]["payload_json"])["secretTerminalPayload"],
        )

        serialized_logs = json.dumps(self.logs, ensure_ascii=False)
        for secret in (prompt_secret, runtime_secret, terminal_secret, finish_secret, "converted result"):
            self.assertNotIn(secret, serialized_logs)

    def test_first_terminal_wins_across_all_legacy_terminal_helpers(self) -> None:
        run = self.start_run()
        run_id = int(run["id"])
        completed = self.store.finish_agent_run(
            self.project,
            run_id,
            "completed",
            {},
            output_text="winner",
        )
        self.assertEqual(1, completed["stateRevision"])

        self.assertIsNone(self.store.fail_agent_run_if_running(self.project, run_id, "late failure"))
        self.assertIsNone(self.store.cancel_agent_run_if_running(self.project, run_id, "late cancel"))
        late_finish = self.store.finish_agent_run(
            self.project,
            run_id,
            "failed",
            {},
            error_text="late finish",
        )
        self.assertEqual("completed", late_finish["status"])
        self.assertEqual(1, late_finish["stateRevision"])
        with self.assertRaisesRegex(RuntimeError, "conflicting terminal event"):
            self.store.record_agent_run_terminal(
                self.project,
                run_id,
                "turn.failed",
            )

        final = self.store.get_agent_run(self.project, run_id)
        self.assertEqual("completed", final["status"])
        self.assertEqual("turn.completed", final["terminalEvent"])
        self.assertEqual(1, final["stateRevision"])
        events = self.terminal_event_rows(run_id)
        self.assertEqual(["turn.completed"], [row["event_kind"] for row in events])

    def test_stale_revision_cannot_overwrite_committed_terminal(self) -> None:
        run = self.start_run()
        run_id = int(run["id"])
        stale_revision = self.store.get_agent_run(self.project, run_id)["stateRevision"]
        committed = self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=stale_revision,
            source="test.commit",
            attempt_no=1,
            status="completed",
            attempt_state="completed",
            terminal_event="turn.completed",
        )
        self.assertTrue(committed["applied"])

        rejected = self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=stale_revision,
            source="test.stale-monitor",
            attempt_no=1,
            status="failed",
            attempt_state="failed",
            terminal_event="turn.failed",
        )
        self.assertFalse(rejected["applied"])
        self.assertEqual("revision_conflict", rejected["reason"])
        final = self.store.get_agent_run(self.project, run_id)
        self.assertEqual("completed", final["status"])
        self.assertEqual("turn.completed", final["terminalEvent"])
        self.assertEqual(1, final["stateRevision"])

    def test_fail_and_cancel_helpers_commit_their_terminal_event(self) -> None:
        failed_run = self.start_run()
        failed = self.store.fail_agent_run_if_running(
            self.project,
            int(failed_run["id"]),
            "process exited",
        )
        self.assertEqual("failed", failed["status"])
        self.assertEqual("turn.failed", failed["terminalEvent"])
        self.assertEqual(1, failed["stateRevision"])

        timeout_run = self.start_run()
        timeout_candidate = self.store.record_agent_run_terminal(
            self.project,
            int(timeout_run["id"]),
            "turn.timeout",
        )
        timed_out = self.store.fail_agent_run_if_running(
            self.project,
            int(timeout_run["id"]),
            "timeout finalized",
        )
        self.assertEqual("failed", timed_out["status"])
        self.assertEqual("turn.timeout", timed_out["terminalEvent"])
        self.assertEqual(timeout_candidate["stateRevision"] + 1, timed_out["stateRevision"])

        cancelled_run = self.start_run()
        cancelled = self.store.cancel_agent_run_if_running(
            self.project,
            int(cancelled_run["id"]),
            "user requested",
        )
        self.assertEqual("cancelled", cancelled["status"])
        self.assertEqual("turn.cancelled", cancelled["terminalEvent"])
        self.assertEqual(1, cancelled["stateRevision"])

        for run_id, expected_event in (
            (int(failed_run["id"]), "turn.failed"),
            (int(timeout_run["id"]), "turn.timeout"),
            (int(cancelled_run["id"]), "turn.cancelled"),
        ):
            events = self.terminal_event_rows(run_id)
            self.assertEqual([expected_event], [row["event_kind"] for row in events])

    def test_startup_recovery_uses_the_same_terminal_authority(self) -> None:
        run = self.store.start_agent_run(
            self.project,
            self.conversation_id,
            "",
            {"source": "startup-recovery-test"},
        )
        summary = self.store.recover_interrupted_work(self.project)
        self.assertEqual(1, summary["agentRunCount"])
        recovered = self.store.get_agent_run(self.project, int(run["id"]))
        self.assertEqual("failed", recovered["status"])
        self.assertEqual("turn.failed", recovered["terminalEvent"])
        self.assertEqual(1, recovered["stateRevision"])
        events = self.terminal_event_rows(int(run["id"]))
        self.assertEqual(["turn.failed"], [row["event_kind"] for row in events])


if __name__ == "__main__":
    unittest.main()
