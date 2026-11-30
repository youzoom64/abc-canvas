from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from powan_store import PowanStore


class PowanStoreLegacyCodexStateTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.project = "legacy-codex-state-test"
        self.document_name = "main.powan"
        self.node_id = "node-1"
        self.logs: list[tuple[str, str, dict | None]] = []
        self.scaffold_patcher = patch("powan_store.ensure_project_scaffold", return_value=[])
        self.scaffold_patcher.start()
        self.store = PowanStore(
            Path(self.temp_dir.name) / "powan_work",
            self.document_name,
            self.blank_document,
            lambda level, event, payload=None: self.logs.append((level, event, payload)),
        )
        self.store.save_document(
            self.project,
            self.document_name,
            self.blank_document(),
            write_export=True,
        )
        now = datetime.now().isoformat(timespec="milliseconds")
        with self.store.session(self.project) as connection:
            cursor = connection.execute(
                """
                INSERT INTO conversations(
                  document_name, powan_id, title, active, created_at, updated_at
                ) VALUES (?, ?, '', 1, ?, ?)
                """,
                (self.document_name, self.node_id, now, now),
            )
            self.conversation_id = int(cursor.lastrowid)

    def tearDown(self) -> None:
        self.scaffold_patcher.stop()
        self.temp_dir.cleanup()

    def blank_document(self) -> dict:
        return {
            "version": 1,
            "mode": "agent",
            "canvas": {},
            "nodes": [
                {
                    "id": self.node_id,
                    "title": "root",
                    "body": "",
                    "code": "",
                    "codeLanguage": "python",
                    "parent": None,
                }
            ],
            "edges": [],
        }

    def inject_legacy_marker(self) -> tuple[str, str]:
        marker = {
            "disconnected": True,
            "disconnectedReason": "legacy-only",
            "disconnectedMessage": "obsolete marker body",
        }
        with self.store.session(self.project) as connection:
            document_row = connection.execute(
                "SELECT document_json FROM documents WHERE name = ?",
                (self.document_name,),
            ).fetchone()
            document = json.loads(str(document_row["document_json"]))
            document["nodes"][0]["codexState"] = marker
            document_json = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
            connection.execute(
                "UPDATE documents SET document_json = ? WHERE name = ?",
                (document_json, self.document_name),
            )

            powan_row = connection.execute(
                "SELECT raw_json FROM powans WHERE document_name = ? AND id = ?",
                (self.document_name, self.node_id),
            ).fetchone()
            raw_node = json.loads(str(powan_row["raw_json"]))
            raw_node["codexState"] = marker
            raw_json = json.dumps(raw_node, ensure_ascii=False, separators=(",", ":"))
            connection.execute(
                "UPDATE powans SET raw_json = ? WHERE document_name = ? AND id = ?",
                (raw_json, self.document_name, self.node_id),
            )
        return document_json, raw_json

    def stored_payloads(self) -> tuple[str, str]:
        with self.store.session(self.project) as connection:
            document_json = str(
                connection.execute(
                    "SELECT document_json FROM documents WHERE name = ?",
                    (self.document_name,),
                ).fetchone()["document_json"]
            )
            raw_json = str(
                connection.execute(
                    "SELECT raw_json FROM powans WHERE document_name = ? AND id = ?",
                    (self.document_name, self.node_id),
                ).fetchone()["raw_json"]
            )
        return document_json, raw_json

    def message_count(self) -> int:
        with self.store.session(self.project) as connection:
            return int(
                connection.execute(
                    "SELECT COUNT(*) FROM conversation_messages WHERE conversation_id = ?",
                    (self.conversation_id,),
                ).fetchone()[0]
            )

    def test_load_ignores_existing_marker_without_rewriting_database(self) -> None:
        expected_document_json, expected_raw_json = self.inject_legacy_marker()

        loaded = self.store.load_document(self.project, self.document_name)

        self.assertNotIn("codexState", loaded["nodes"][0])
        self.assertEqual((expected_document_json, expected_raw_json), self.stored_payloads())
        ignored_logs = [
            payload
            for _level, event, payload in self.logs
            if event == "powan-db-legacy-node-codex-state-ignored"
        ]
        self.assertEqual("load", ignored_logs[-1]["source"])
        self.assertEqual(1, ignored_logs[-1]["nodeCount"])
        self.assertNotIn("obsolete marker body", json.dumps(self.logs, ensure_ascii=False))

    def test_schema_migration_removes_existing_markers_once(self) -> None:
        self.inject_legacy_marker()
        with self.store.session(self.project) as connection:
            connection.execute(
                "DELETE FROM schema_meta WHERE key = 'legacy_node_codex_state_removed_v1'"
            )

        document_json, raw_json = self.stored_payloads()

        self.assertNotIn("codexState", document_json)
        self.assertNotIn("codexState", raw_json)
        migration_logs = [
            payload
            for _level, event, payload in self.logs
            if event == "powan-db-legacy-node-codex-state-migrated" and payload["nodeCount"]
        ]
        self.assertEqual(1, migration_logs[-1]["documentCount"])
        self.assertEqual(1, migration_logs[-1]["powanCount"])
        self.assertEqual(1, migration_logs[-1]["nodeCount"])

    def test_save_discards_incoming_marker_from_all_document_surfaces(self) -> None:
        document = self.blank_document()
        document["nodes"][0]["codexState"] = {"disconnected": True}

        self.store.save_document(self.project, self.document_name, document, write_export=True)

        self.assertNotIn("codexState", document["nodes"][0])
        document_json, raw_json = self.stored_payloads()
        self.assertNotIn("codexState", document_json)
        self.assertNotIn("codexState", raw_json)
        self.assertNotIn(
            "codexState",
            self.store.powan_path(self.project, self.document_name).read_text(encoding="utf-8"),
        )

    def test_compatibility_methods_and_startup_recovery_never_touch_node_marker(self) -> None:
        expected_payloads = self.inject_legacy_marker()
        before_messages = self.message_count()

        marked = self.store.mark_powan_codex_disconnected(
            self.project,
            self.document_name,
            self.node_id,
            conversation_id=self.conversation_id,
            reason="compatibility-call",
            message="must not be persisted",
        )
        self.assertTrue(marked["ignored"])
        self.assertIsNone(marked["messageId"])
        self.assertFalse(
            self.store.clear_powan_codex_disconnected(
                self.project,
                self.document_name,
                self.node_id,
            )
        )

        run = self.store.start_agent_run(
            self.project,
            self.conversation_id,
            self.node_id,
            {"source": "startup-recovery-test"},
        )
        summary = self.store.recover_interrupted_work(self.project)

        self.assertEqual(1, summary["agentRunCount"])
        self.assertEqual("failed", self.store.get_agent_run(self.project, int(run["id"]))["status"])
        self.assertEqual(expected_payloads, self.stored_payloads())
        self.assertEqual(before_messages, self.message_count())
        compatibility_logs = [
            payload
            for _level, event, payload in self.logs
            if event == "powan-db-legacy-node-codex-state-write-ignored"
        ]
        self.assertEqual(
            ["mark-disconnected", "clear-disconnected"],
            [payload["operation"] for payload in compatibility_logs],
        )
        self.assertNotIn("must not be persisted", json.dumps(self.logs, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()
