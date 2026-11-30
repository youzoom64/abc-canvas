from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from powan_store import PowanStore


class PendingCodexStateAuthorityTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.project = "pending-state-authority"
        self.document = "project.powan"
        self.node_id = "node-pending"
        self.logs: list[tuple[str, str, dict]] = []
        self.store = PowanStore(
            self.root / "powan_work",
            self.document,
            lambda: {"version": 1, "mode": "agent", "canvas": {}, "nodes": []},
            lambda level, event, fields: self.logs.append((level, event, fields)),
        )
        self.scaffold_patcher = patch("powan_store.ensure_project_scaffold", return_value=[])
        self.scaffold_patcher.start()
        self.conversation_id = self.store.active_conversation_id(
            self.project,
            self.document,
            self.node_id,
        )
        self.message_index = 0

    def tearDown(self) -> None:
        self.scaffold_patcher.stop()
        self.temp_dir.cleanup()

    def queue_pending(self) -> int:
        self.message_index += 1
        message = self.store.append_conversation_message_to_conversation(
            self.project,
            self.document,
            self.node_id,
            self.conversation_id,
            "user",
            f"pending message {self.message_index}",
            notify=False,
        )
        pending = self.store.queue_pending_codex_message(
            self.project,
            self.document,
            self.node_id,
            self.conversation_id,
            int(message["id"]),
            source="test",
        )
        return int(pending["id"])

    def pending_row(self, pending_id: int) -> dict:
        with self.store.session(self.project) as connection:
            row = connection.execute(
                "SELECT status, error_text, claimed_at, processed_at FROM pending_codex_messages WHERE id = ?",
                (int(pending_id),),
            ).fetchone()
        self.assertIsNotNone(row)
        return dict(row)

    def test_cancelled_claim_rejects_every_late_finish_state(self) -> None:
        pending_id = self.queue_pending()
        claimed = self.store.claim_pending_codex_messages(
            self.project,
            self.document,
            self.node_id,
        )
        self.assertEqual([item["id"] for item in claimed], [pending_id])
        self.assertEqual(
            self.store.cancel_pending_codex_messages(self.project, self.document, "user cancelled"),
            1,
        )

        for late_status in ("processed", "pending", "failed"):
            updated = self.store.finish_pending_codex_messages(
                self.project,
                [pending_id],
                late_status,
                error_text=f"late {late_status}",
            )
            self.assertEqual(updated, 0)
            row = self.pending_row(pending_id)
            self.assertEqual(row["status"], "cancelled")
            self.assertEqual(row["error_text"], "user cancelled")

        finish_logs = [
            fields
            for _level, event, fields in self.logs
            if event == "powan-db-pending-codex-messages-finished"
        ]
        self.assertEqual(len(finish_logs), 3)
        self.assertTrue(
            all(
                fields["expectedStatus"] == "claimed"
                and fields["updatedCount"] == 0
                and fields["skippedCount"] == 1
                for fields in finish_logs
            )
        )

    def test_cancel_before_claim_is_not_reopened_by_claim_or_finish(self) -> None:
        pending_id = self.queue_pending()
        self.assertEqual(
            self.store.cancel_pending_codex_messages(self.project, self.document, "cancel before claim"),
            1,
        )
        self.assertEqual(
            self.store.claim_pending_codex_messages(self.project, self.document, self.node_id),
            [],
        )
        self.assertEqual(
            self.store.finish_pending_codex_messages(self.project, [pending_id], "processed"),
            0,
        )
        self.assertEqual(self.pending_row(pending_id)["status"], "cancelled")

    def test_finish_requires_claim_and_first_terminal_wins_both_orders(self) -> None:
        unclaimed_id = self.queue_pending()
        self.assertEqual(
            self.store.finish_pending_codex_messages(self.project, [unclaimed_id], "processed"),
            0,
        )
        self.assertEqual(self.pending_row(unclaimed_id)["status"], "pending")

        claimed = self.store.claim_pending_codex_messages(
            self.project,
            self.document,
            self.node_id,
        )
        self.assertEqual([item["id"] for item in claimed], [unclaimed_id])
        self.assertEqual(
            self.store.finish_pending_codex_messages(self.project, [unclaimed_id], "processed"),
            1,
        )
        self.assertEqual(self.pending_row(unclaimed_id)["status"], "processed")
        self.assertEqual(
            self.store.cancel_pending_codex_messages(self.project, self.document, "late cancel"),
            0,
        )
        self.assertEqual(self.pending_row(unclaimed_id)["status"], "processed")


if __name__ == "__main__":
    unittest.main()
