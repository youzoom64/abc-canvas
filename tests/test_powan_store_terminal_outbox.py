from __future__ import annotations

import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

from powan_store import PowanStore


class PowanStoreTerminalOutboxTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.project = "terminal-outbox-test"
        self.document = "main.powan"
        self.node_id = "node-1"
        self.store = PowanStore(
            Path(self.temp_dir.name) / "powan_work",
            self.document,
            lambda: {"mode": "agent", "nodes": [], "edges": []},
            lambda *_args, **_kwargs: None,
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

    def start_run(self, *, display_policy: str = "publish") -> dict:
        return self.store.start_agent_run(
            self.project,
            self.conversation_id,
            self.node_id,
            {"source": "test", "displayPolicy": display_policy},
        )

    def commit_completed(self, run_id: int, *, output: str = "final answer") -> dict:
        return self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=0,
            source="test.terminal",
            attempt_no=1,
            status="completed",
            attempt_state="completed",
            terminal_event="turn.completed",
            terminal_candidate_event="turn.completed",
            terminal_disposition="committed",
            output_text=output,
            process_running=False,
        )

    def commit_terminal(self, run_id: int, event: str, *, output: str = "result") -> dict:
        status = {
            "turn.completed": "completed",
            "turn.failed": "failed",
            "turn.cancelled": "cancelled",
            "turn.timeout": "failed",
        }[event]
        return self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=0,
            source="test.terminal-contract",
            attempt_no=1,
            status=status,
            attempt_state=status,
            terminal_event=event,
            terminal_candidate_event=event,
            terminal_disposition="committed",
            output_text=output,
            process_running=False,
        )

    def count_run_messages(self, run_id: int) -> int:
        with self.store.session(self.project) as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) FROM conversation_messages WHERE run_id = ?",
                    (run_id,),
                ).fetchone()[0]
            )

    def terminal_db_snapshot(self, run_id: int) -> dict:
        with self.store.session(self.project) as connection:
            run = connection.execute(
                """
                SELECT status, state_revision, output_text, error_text,
                       terminal_event, terminal_at, updated_at
                FROM agent_runs WHERE id = ?
                """,
                (run_id,),
            ).fetchone()
            attempt = connection.execute(
                """
                SELECT attempt_state, process_running, terminal_candidate_event,
                       terminal_candidate_at, terminal_disposition, last_source,
                       finished_at, updated_at
                FROM codex_run_attempts
                WHERE run_id = ? AND attempt_no = 1
                """,
                (run_id,),
            ).fetchone()
            event = connection.execute(
                """
                SELECT event_kind, event_at, output_path, output_state,
                       payload_json, projection_revision, report_revision,
                       display_policy, display_state, display_message_id,
                       updated_at
                FROM agent_run_events
                WHERE run_id = ? AND event_key = 'terminal'
                """,
                (run_id,),
            ).fetchone()
        return {
            "run": dict(run),
            "attempt": dict(attempt),
            "event": dict(event),
            "consumer": self.store.get_terminal_consumer(self.project, run_id),
            "messageCount": self.count_run_messages(run_id),
        }

    def test_terminal_cas_creates_and_consumes_three_durable_debts(self) -> None:
        run_id = int(self.start_run()["id"])
        transition = self.commit_completed(run_id)
        self.assertTrue(transition["applied"])
        self.assertEqual(1, transition["revision"])

        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual(["projection", "report", "display"], consumer["pendingConsumers"])
        self.assertEqual(1, consumer["targetRevision"])
        self.assertEqual("pending", consumer["displayState"])
        self.assertEqual(1, len(self.store.list_pending_terminal_consumers(self.project, self.document)))

        projection_ack = self.store.acknowledge_terminal_consumer(
            self.project, run_id, "projection", expected_revision=1
        )
        report_ack = self.store.acknowledge_terminal_consumer(
            self.project, run_id, "report", expected_revision=1
        )
        self.assertTrue(projection_ack["applied"])
        self.assertTrue(report_ack["applied"])

        displayed = self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="final answer",
            source="test.reconcile",
            kind="assistant_reply",
        )
        self.assertTrue(displayed["applied"])
        self.assertTrue(displayed["created"])
        self.assertEqual("assistant", displayed["message"]["role"])
        self.assertEqual([], self.store.list_pending_terminal_consumers(self.project, self.document))

        duplicate = self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="must not replace final answer",
            source="test.duplicate",
            kind="assistant_reply",
        )
        self.assertFalse(duplicate["applied"])
        self.assertEqual("already_displayed", duplicate["reason"])
        self.assertEqual("final answer", duplicate["message"]["text"])
        self.assertEqual(1, self.count_run_messages(run_id))

    def test_exact_terminal_replay_is_noop_and_nonterminal_change_still_advances(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id)
        self.store.acknowledge_terminal_consumer(
            self.project, run_id, "projection", expected_revision=1
        )
        self.store.acknowledge_terminal_consumer(
            self.project, run_id, "report", expected_revision=1
        )
        self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="final answer",
            source="test.reconcile",
            kind="assistant_reply",
        )
        before = self.terminal_db_snapshot(run_id)
        self.assertEqual([], before["consumer"]["pendingConsumers"])

        replay = self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=1,
            source="test.terminal-replay",
            attempt_no=1,
            status="completed",
            attempt_state="completed",
            terminal_event="turn.completed",
            terminal_candidate_event="turn.completed",
            terminal_disposition="committed",
            output_text="final answer",
            process_running=False,
        )

        self.assertFalse(replay["applied"])
        self.assertEqual("idempotent_terminal_replay", replay["reason"])
        self.assertEqual(1, replay["revision"])
        self.assertEqual(before, self.terminal_db_snapshot(run_id))
        self.assertEqual(
            [],
            self.store.list_pending_terminal_consumers(self.project, self.document),
        )

        conflict = self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=1,
            source="test.different-terminal",
            attempt_no=1,
            status="completed",
            attempt_state="completed",
            terminal_event="turn.failed",
        )
        self.assertFalse(conflict["applied"])
        self.assertEqual("terminal_conflict", conflict["reason"])
        self.assertEqual(before, self.terminal_db_snapshot(run_id))

        corrected = self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=1,
            source="test.corrected-output",
            attempt_no=1,
            status="completed",
            attempt_state="completed",
            terminal_event="turn.completed",
            terminal_candidate_event="turn.completed",
            terminal_disposition="committed",
            output_text="corrected final answer",
            process_running=False,
        )
        self.assertTrue(corrected["applied"])
        self.assertEqual(2, corrected["revision"])
        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual(["projection", "report"], consumer["pendingConsumers"])
        self.assertEqual("ready", consumer["displayState"])

    def test_revision_advance_reopens_projection_and_report_but_not_display(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id, output="candidate")
        self.store.acknowledge_terminal_consumer(
            self.project, run_id, "projection", expected_revision=1
        )
        self.store.acknowledge_terminal_consumer(
            self.project, run_id, "report", expected_revision=1
        )
        self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="candidate",
            source="test.normal",
            kind="assistant_reply",
        )

        advanced = self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=1,
            source="test.finalize",
            attempt_no=1,
            status="completed",
            attempt_state="completed",
            terminal_event="turn.completed",
            output_text="final persisted output",
            process_running=False,
        )
        self.assertTrue(advanced["applied"])
        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual(2, consumer["targetRevision"])
        self.assertEqual(["projection", "report"], consumer["pendingConsumers"])
        self.assertEqual("ready", consumer["displayState"])

        stale = self.store.acknowledge_terminal_consumer(
            self.project, run_id, "projection", expected_revision=1
        )
        self.assertFalse(stale["applied"])
        self.assertEqual("revision_conflict", stale["reason"])

    def test_concurrent_display_commit_inserts_exactly_one_message(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id)

        def publish(index: int) -> dict:
            return self.store.commit_terminal_display_once(
                self.project,
                self.document,
                run_id,
                expected_revision=1,
                role="assistant",
                text=f"answer-{index}",
                source=f"test.concurrent-{index}",
                kind="assistant_reply",
            )

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(publish, (1, 2)))
        self.assertEqual(1, sum(bool(result.get("created")) for result in results))
        self.assertEqual(1, self.count_run_messages(run_id))
        self.assertEqual({result["message"]["id"] for result in results}, {
            self.store.get_terminal_consumer(self.project, run_id)["displayMessageId"]
        })

    def test_terminal_event_enforces_exact_role_and_kind_contract(self) -> None:
        contracts = {
            "turn.completed": ("assistant", "assistant_reply"),
            "turn.failed": ("system", "codex_failed"),
            "turn.cancelled": ("system", "codex_cancelled"),
            "turn.timeout": ("system", "codex_timeout"),
        }
        for event, (role, kind) in contracts.items():
            with self.subTest(event=event):
                run_id = int(self.start_run()["id"])
                self.commit_terminal(run_id, event)
                result = self.store.commit_terminal_display_once(
                    self.project,
                    self.document,
                    run_id,
                    expected_revision=1,
                    role=role,
                    text=f"display for {event}",
                    source="test.contract",
                    kind=kind,
                )
                self.assertTrue(result["applied"])
                self.assertEqual(role, result["message"]["role"])
                self.assertEqual(kind, result["message"]["kind"])

    def test_terminal_display_mismatch_stays_pending_and_inserts_nothing(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id)
        mismatch = self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="system",
            text="wrong display",
            source="test.mismatch",
            kind="codex_failed",
        )
        self.assertFalse(mismatch["applied"])
        self.assertEqual("terminal_display_mismatch", mismatch["reason"])
        self.assertEqual("pending", mismatch["displayState"])
        self.assertEqual(0, self.count_run_messages(run_id))
        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual("pending", consumer["displayState"])
        self.assertIn("display", consumer["pendingConsumers"])

    def test_incompatible_ready_message_is_not_adopted(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.store.session(self.project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO conversation_messages(
                  conversation_id, role, text, source, kind,
                  run_id, metadata_json, created_at
                ) VALUES (?, 'system', 'wrong failure', 'corrupt',
                          'codex_failed', ?, '{}', ?)
                """,
                (self.conversation_id, run_id, now),
            )
            wrong_message_id = int(cursor.lastrowid)
            connection.execute(
                """
                UPDATE agent_run_events
                SET display_state = 'ready', display_message_id = ?
                WHERE run_id = ? AND event_key = 'terminal'
                """,
                (wrong_message_id, run_id),
            )

        rejected = self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="correct answer",
            source="test.repair",
            kind="assistant_reply",
        )
        self.assertFalse(rejected["applied"])
        self.assertEqual("terminal_display_mismatch", rejected["reason"])
        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual("pending", consumer["displayState"])
        self.assertIsNone(consumer["displayMessageId"])

        repaired = self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="correct answer",
            source="test.repair",
            kind="assistant_reply",
        )
        self.assertTrue(repaired["applied"])
        self.assertNotEqual(wrong_message_id, repaired["message"]["id"])
        self.assertEqual("assistant_reply", repaired["message"]["kind"])

    def test_suppress_policy_is_terminal_and_never_inserts_a_message(self) -> None:
        run_id = int(self.start_run(display_policy="suppress")["id"])
        self.commit_completed(run_id, output="must remain hidden")
        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual("suppress", consumer["displayPolicy"])
        self.assertEqual("suppressed", consumer["displayState"])
        self.assertNotIn("display", consumer["pendingConsumers"])

        result = self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="must remain hidden",
            source="test.reconcile",
            kind="assistant_reply",
        )
        self.assertEqual("suppressed", result["reason"])
        self.assertEqual(0, self.count_run_messages(run_id))

    def test_conflicting_terminal_does_not_create_new_debt_or_display(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id)
        conflict = self.store.apply_codex_state_transition(
            self.project,
            run_id,
            expected_revision=1,
            source="test.conflict",
            attempt_no=1,
            status="failed",
            attempt_state="failed",
            terminal_event="turn.failed",
            process_running=False,
        )
        self.assertFalse(conflict["applied"])
        self.assertIn(conflict["reason"], {"terminal_conflict", "invalid_state_transition"})
        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual("turn.completed", consumer["terminalEvent"])
        self.assertEqual(1, consumer["targetRevision"])
        self.assertEqual(0, self.count_run_messages(run_id))

    def test_migration_reuses_legacy_generic_message_as_final_display(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id)
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.store.session(self.project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO conversation_messages(
                  conversation_id, role, text, source, kind,
                  run_id, metadata_json, created_at
                ) VALUES (?, 'system', 'Codex turn complete', 'legacy',
                          'run_terminal_committed', ?, '{}', ?)
                """,
                (self.conversation_id, run_id, now),
            )
            placeholder_id = int(cursor.lastrowid)
            connection.execute(
                """
                UPDATE agent_run_events
                SET display_message_id = ?, display_state = 'ready'
                WHERE run_id = ? AND event_key = 'terminal'
                """,
                (placeholder_id, run_id),
            )
            connection.execute(
                "DELETE FROM schema_meta WHERE key = 'terminal_consumer_outbox_v1'"
            )

        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual("pending", consumer["displayState"])
        self.assertEqual(placeholder_id, consumer["displayMessageId"])
        result = self.store.commit_terminal_display_once(
            self.project,
            self.document,
            run_id,
            expected_revision=1,
            role="assistant",
            text="actual final answer",
            source="migration.reconcile",
            kind="assistant_reply",
            metadata={"recovered": True},
        )
        self.assertTrue(result["created"])
        self.assertEqual(placeholder_id, result["message"]["id"])
        self.assertEqual("assistant_reply", result["message"]["kind"])
        self.assertEqual("actual final answer", result["message"]["text"])
        self.assertEqual(1, self.count_run_messages(run_id))

    def test_v2_revision_zero_without_exact_canonical_is_suppressed_without_publish(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id, output="historical output must not publish")
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.store.session(self.project) as connection:
            wrong_cursor = connection.execute(
                """
                INSERT INTO conversation_messages(
                  conversation_id, role, text, source, kind,
                  run_id, metadata_json, created_at
                ) VALUES (?, 'system', 'wrong-kind historical message', 'legacy',
                          'codex_failed', ?, '{}', ?)
                """,
                (self.conversation_id, run_id, now),
            )
            wrong_message_id = int(wrong_cursor.lastrowid)
            placeholder_cursor = connection.execute(
                """
                INSERT INTO conversation_messages(
                  conversation_id, role, text, source, kind,
                  run_id, metadata_json, created_at
                ) VALUES (?, 'system', 'legacy terminal marker', 'run-terminal',
                          'run_terminal_committed', ?, '{}', ?)
                """,
                (self.conversation_id, run_id, now),
            )
            placeholder_id = int(placeholder_cursor.lastrowid)
            connection.execute(
                "UPDATE agent_runs SET state_revision = 0, display_policy = 'publish' WHERE id = ?",
                (run_id,),
            )
            connection.execute(
                """
                UPDATE agent_run_events
                SET projection_revision = 0, report_revision = 0,
                    display_policy = 'publish', display_state = 'pending',
                    display_message_id = ?
                WHERE run_id = ? AND event_key = 'terminal'
                """,
                (placeholder_id, run_id),
            )
            connection.execute(
                "DELETE FROM schema_meta WHERE key = 'terminal_consumer_outbox_v2_legacy_revision_zero'"
            )

        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual(0, consumer["targetRevision"])
        self.assertEqual(0, consumer["projectionRevision"])
        self.assertEqual(0, consumer["reportRevision"])
        self.assertEqual("suppress", consumer["displayPolicy"])
        self.assertEqual("suppressed", consumer["displayState"])
        self.assertIsNone(consumer["displayMessageId"])
        self.assertEqual([], consumer["pendingConsumers"])
        with self.store.session(self.project) as connection:
            run_policy = connection.execute(
                "SELECT display_policy FROM agent_runs WHERE id = ?", (run_id,)
            ).fetchone()[0]
            remaining_ids = {
                int(row[0])
                for row in connection.execute(
                    "SELECT id FROM conversation_messages WHERE run_id = ?", (run_id,)
                ).fetchall()
            }
            marker = connection.execute(
                "SELECT value FROM schema_meta WHERE key = 'terminal_consumer_outbox_v2_legacy_revision_zero'"
            ).fetchone()[0]
            repeated = self.store._migrate_legacy_revision_zero_terminal_outbox(connection)
        self.assertEqual("suppress", run_policy)
        self.assertEqual({wrong_message_id}, remaining_ids)
        self.assertNotIn(placeholder_id, remaining_ids)
        self.assertEqual("1", marker)
        self.assertFalse(repeated["applied"])
        self.assertEqual(0, repeated["eventCount"])

    def test_v2_revision_zero_adopts_exact_canonical_contracts_and_deletes_placeholders(self) -> None:
        contracts = {
            "turn.completed": ("assistant", "assistant_reply"),
            "turn.failed": ("system", "codex_failed"),
            "turn.cancelled": ("system", "codex_cancelled"),
            "turn.timeout": ("system", "codex_timeout"),
        }
        fixtures: list[tuple[int, int, int]] = []
        now = datetime.now().isoformat(timespec="milliseconds")
        for event, (role, kind) in contracts.items():
            run = self.store.start_agent_run(
                self.project,
                self.conversation_id,
                self.node_id,
                {"source": "test-v2-contract", "displayPolicy": "publish"},
            )
            run_id = int(run["id"])
            self.commit_terminal(run_id, event)
            with self.store.session(self.project) as connection:
                canonical_cursor = connection.execute(
                    """
                    INSERT INTO conversation_messages(
                      conversation_id, role, text, source, kind,
                      run_id, metadata_json, created_at
                    ) VALUES (?, ?, ?, 'already-published', ?, ?, '{}', ?)
                    """,
                    (self.conversation_id, role, f"canonical {event}", kind, run_id, now),
                )
                canonical_id = int(canonical_cursor.lastrowid)
                placeholder_cursor = connection.execute(
                    """
                    INSERT INTO conversation_messages(
                      conversation_id, role, text, source, kind,
                      run_id, metadata_json, created_at
                    ) VALUES (?, 'system', 'legacy terminal marker', 'run-terminal',
                              'run_terminal_committed', ?, '{}', ?)
                    """,
                    (self.conversation_id, run_id, now),
                )
                placeholder_id = int(placeholder_cursor.lastrowid)
                connection.execute(
                    "UPDATE agent_runs SET state_revision = 0, display_policy = 'publish' WHERE id = ?",
                    (run_id,),
                )
                connection.execute(
                    """
                    UPDATE agent_run_events
                    SET projection_revision = 0, report_revision = 0,
                        display_policy = 'publish', display_state = 'pending',
                        display_message_id = ?
                    WHERE run_id = ? AND event_key = 'terminal'
                    """,
                    (placeholder_id, run_id),
                )
                fixtures.append((run_id, canonical_id, placeholder_id))
        with self.store.session(self.project) as connection:
            connection.execute(
                "DELETE FROM schema_meta WHERE key = 'terminal_consumer_outbox_v2_legacy_revision_zero'"
            )

        # Opening any project session runs the versioned migration for all rows.
        self.store.get_terminal_consumer(self.project, fixtures[0][0])
        for run_id, canonical_id, placeholder_id in fixtures:
            with self.subTest(run_id=run_id):
                consumer = self.store.get_terminal_consumer(self.project, run_id)
                self.assertEqual(0, consumer["targetRevision"])
                self.assertEqual("publish", consumer["displayPolicy"])
                self.assertEqual("ready", consumer["displayState"])
                self.assertEqual(canonical_id, consumer["displayMessageId"])
                self.assertEqual([], consumer["pendingConsumers"])
                with self.store.session(self.project) as connection:
                    messages = connection.execute(
                        "SELECT id FROM conversation_messages WHERE run_id = ? ORDER BY id",
                        (run_id,),
                    ).fetchall()
                    run_policy = connection.execute(
                        "SELECT display_policy FROM agent_runs WHERE id = ?", (run_id,)
                    ).fetchone()[0]
                self.assertEqual([canonical_id], [int(row[0]) for row in messages])
                self.assertNotEqual(canonical_id, placeholder_id)
                self.assertEqual("publish", run_policy)

    def test_v2_migration_never_changes_revision_one_pending_display_debt(self) -> None:
        run_id = int(self.start_run()["id"])
        self.commit_completed(run_id, output="current revision output")
        with self.store.session(self.project) as connection:
            connection.execute(
                "DELETE FROM schema_meta WHERE key = 'terminal_consumer_outbox_v2_legacy_revision_zero'"
            )

        consumer = self.store.get_terminal_consumer(self.project, run_id)
        self.assertEqual(1, consumer["targetRevision"])
        self.assertEqual("publish", consumer["displayPolicy"])
        self.assertEqual("pending", consumer["displayState"])
        self.assertIsNone(consumer["displayMessageId"])
        self.assertEqual(["projection", "report", "display"], consumer["pendingConsumers"])
        self.assertEqual(0, self.count_run_messages(run_id))


if __name__ == "__main__":
    unittest.main()
