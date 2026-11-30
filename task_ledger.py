from __future__ import annotations

import json
import hashlib
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from uuid import uuid4


LogFn = Callable[[str, str, dict[str, Any] | None], None]
TASK_STATUSES = {
    "queued",
    "running",
    "stalled",
    "completed_unreviewed",
    "failed",
    "cancelled",
    "accepted",
    "returned",
}
# 「open」は通常一覧（DB上で未アーカイブ）を意味する。達成後の猶予中や
# Codex収受済みも24時間は残すため、statusだけでは除外しない。
OPEN_TASK_STATUSES = set(TASK_STATUSES)
FAILED_REPORT_READ_BY = "失敗自動処理"
LOCAL_USER_RECEIPT_ID = "local-user"
DEFAULT_ARCHIVE_DELAY_SECONDS = 24 * 60 * 60
ARCHIVE_DELAY_OPTIONS = {-1, 60 * 60, 6 * 60 * 60, 24 * 60 * 60, 3 * 24 * 60 * 60}
USER_ACHIEVEMENT_ELIGIBLE_STATUSES = {"completed_unreviewed", "accepted"}


class TaskLedger:
    """Cross-project instruction ledger.

    Project-local databases remain the source of truth for document layout and
    conversation bodies.  Runtime state shown by management and Canvas views is
    projected here by the background monitor so read APIs never have to traverse
    every project database or inspect operating-system processes.
    """

    def __init__(
        self,
        path: Path,
        log_event: LogFn | None = None,
        *,
        now_provider: Callable[[], datetime] | None = None,
    ) -> None:
        self.path = Path(path)
        self.log_event = log_event
        self._now_provider = now_provider or (lambda: datetime.now().astimezone())
        self.ensure_schema()

    def now_datetime(self) -> datetime:
        value = self._now_provider()
        if value.tzinfo is None:
            value = value.astimezone()
        return value

    def now(self) -> str:
        return self.now_datetime().isoformat(timespec="milliseconds")

    @staticmethod
    def new_task_id() -> str:
        return f"task-{uuid4().hex}"

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA busy_timeout = 30000")
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute("PRAGMA foreign_keys = ON")
        return connection

    def ensure_schema(self) -> None:
        with self.connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS delegated_tasks (
                  task_id TEXT PRIMARY KEY,
                  project TEXT NOT NULL,
                  document_name TEXT NOT NULL,
                  agent_id TEXT NOT NULL,
                  agent_name TEXT NOT NULL DEFAULT '',
                  issuer_thread_id TEXT NOT NULL DEFAULT '',
                  issuer_kind TEXT NOT NULL DEFAULT '',
                  issuer_label TEXT NOT NULL DEFAULT '',
                  instruction_text TEXT NOT NULL,
                  status TEXT NOT NULL,
                  parent_task_id TEXT,
                  conversation_id INTEGER,
                  user_message_id INTEGER,
                  agent_run_id INTEGER,
                  pid INTEGER,
                  decision TEXT NOT NULL DEFAULT '',
                  decision_by TEXT NOT NULL DEFAULT '',
                  decision_thread_id TEXT NOT NULL DEFAULT '',
                  decision_reason TEXT NOT NULL DEFAULT '',
                  decided_at TEXT,
                  user_achieved INTEGER NOT NULL DEFAULT 0,
                  user_acknowledged INTEGER NOT NULL DEFAULT 0,
                  user_acknowledged_at TEXT,
                  user_achieved_at TEXT,
                  user_achieved_by TEXT NOT NULL DEFAULT '',
                  user_achieved_thread_id TEXT NOT NULL DEFAULT '',
                  user_achieved_report_revision TEXT NOT NULL DEFAULT '',
                  archive_due_at TEXT,
                  archived_at TEXT,
                  archived_by TEXT NOT NULL DEFAULT '',
                  restored_at TEXT,
                  error_text TEXT NOT NULL DEFAULT '',
                  runtime_state TEXT NOT NULL DEFAULT '',
                  connection_state TEXT NOT NULL DEFAULT '',
                  process_running INTEGER NOT NULL DEFAULT 0,
                  heartbeat_at TEXT,
                  stalled_at TEXT,
                  status_reason TEXT NOT NULL DEFAULT '',
                  runtime_source_revision INTEGER NOT NULL DEFAULT 0,
                  runtime_updated_at TEXT,
                  created_at TEXT NOT NULL,
                  started_at TEXT,
                  completed_at TEXT,
                  updated_at TEXT NOT NULL,
                  FOREIGN KEY (parent_task_id) REFERENCES delegated_tasks(task_id) ON DELETE SET NULL
                );

                CREATE UNIQUE INDEX IF NOT EXISTS idx_delegated_tasks_run
                ON delegated_tasks(project, agent_run_id)
                WHERE agent_run_id IS NOT NULL;

                CREATE INDEX IF NOT EXISTS idx_delegated_tasks_status
                ON delegated_tasks(status, updated_at DESC);

                CREATE INDEX IF NOT EXISTS idx_delegated_tasks_agent
                ON delegated_tasks(project, document_name, agent_id, updated_at DESC);

                CREATE INDEX IF NOT EXISTS idx_delegated_tasks_parent
                ON delegated_tasks(parent_task_id, created_at);

                CREATE TABLE IF NOT EXISTS delegated_task_events (
                  id INTEGER PRIMARY KEY AUTOINCREMENT,
                  task_id TEXT NOT NULL,
                  event_type TEXT NOT NULL,
                  status TEXT NOT NULL DEFAULT '',
                  actor_kind TEXT NOT NULL DEFAULT '',
                  actor_label TEXT NOT NULL DEFAULT '',
                  actor_thread_id TEXT NOT NULL DEFAULT '',
                  reason TEXT NOT NULL DEFAULT '',
                  payload_json TEXT NOT NULL DEFAULT '{}',
                  created_at TEXT NOT NULL,
                  FOREIGN KEY (task_id) REFERENCES delegated_tasks(task_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_delegated_task_events_task
                ON delegated_task_events(task_id, id);

                CREATE TABLE IF NOT EXISTS task_ledger_meta (
                  key TEXT PRIMARY KEY,
                  value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS delegated_task_reports (
                  task_id TEXT PRIMARY KEY,
                  report_text TEXT NOT NULL DEFAULT '',
                  error_text TEXT NOT NULL DEFAULT '',
                  report_status TEXT NOT NULL DEFAULT '',
                  report_revision TEXT NOT NULL,
                  available_at TEXT NOT NULL,
                  completed_at TEXT,
                  updated_at TEXT NOT NULL,
                  read_revision TEXT NOT NULL DEFAULT '',
                  read_at TEXT,
                  read_by TEXT NOT NULL DEFAULT '',
                  read_thread_id TEXT NOT NULL DEFAULT '',
                  FOREIGN KEY (task_id) REFERENCES delegated_tasks(task_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_delegated_task_reports_updated
                ON delegated_task_reports(updated_at DESC);

                CREATE TABLE IF NOT EXISTS delegated_task_report_receipts (
                  task_id TEXT NOT NULL,
                  report_revision TEXT NOT NULL,
                  reader_kind TEXT NOT NULL,
                  reader_id TEXT NOT NULL,
                  reader_label TEXT NOT NULL DEFAULT '',
                  read_at TEXT NOT NULL,
                  source TEXT NOT NULL DEFAULT '',
                  PRIMARY KEY (task_id, report_revision, reader_kind, reader_id),
                  FOREIGN KEY (task_id) REFERENCES delegated_tasks(task_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_delegated_task_report_receipts_reader
                ON delegated_task_report_receipts(reader_kind, reader_id, read_at DESC);

                CREATE TABLE IF NOT EXISTS delegated_task_rulesets (
                  task_id TEXT PRIMARY KEY,
                  ruleset_hash TEXT NOT NULL,
                  mode TEXT NOT NULL DEFAULT 'shadow',
                  target_paths_json TEXT NOT NULL DEFAULT '[]',
                  work_type TEXT NOT NULL DEFAULT '',
                  change_type TEXT NOT NULL DEFAULT '',
                  manifest_json TEXT NOT NULL DEFAULT '{}',
                  checklist_json TEXT NOT NULL DEFAULT '[]',
                  evidence_json TEXT NOT NULL DEFAULT '{}',
                  gate_status TEXT NOT NULL DEFAULT 'warning',
                  created_at TEXT NOT NULL,
                  updated_at TEXT NOT NULL,
                  FOREIGN KEY (task_id) REFERENCES delegated_tasks(task_id) ON DELETE CASCADE
                );
                """
            )
            task_columns = {
                str(row["name"])
                for row in connection.execute("PRAGMA table_info(delegated_tasks)").fetchall()
            }
            missing_task_columns = {
                "user_achieved": "INTEGER NOT NULL DEFAULT 0",
                "user_acknowledged": "INTEGER NOT NULL DEFAULT 0",
                "user_acknowledged_at": "TEXT",
                "user_achieved_at": "TEXT",
                "user_achieved_by": "TEXT NOT NULL DEFAULT ''",
                "user_achieved_thread_id": "TEXT NOT NULL DEFAULT ''",
                "user_achieved_report_revision": "TEXT NOT NULL DEFAULT ''",
                "archive_due_at": "TEXT",
                "archived_at": "TEXT",
                "archived_by": "TEXT NOT NULL DEFAULT ''",
                "restored_at": "TEXT",
                "runtime_state": "TEXT NOT NULL DEFAULT ''",
                "connection_state": "TEXT NOT NULL DEFAULT ''",
                "process_running": "INTEGER NOT NULL DEFAULT 0",
                "heartbeat_at": "TEXT",
                "stalled_at": "TEXT",
                "status_reason": "TEXT NOT NULL DEFAULT ''",
                "runtime_source_revision": "INTEGER NOT NULL DEFAULT 0",
                "runtime_updated_at": "TEXT",
            }
            for column_name, declaration in missing_task_columns.items():
                if column_name not in task_columns:
                    connection.execute(
                        f"ALTER TABLE delegated_tasks ADD COLUMN {column_name} {declaration}"
                    )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_delegated_tasks_archive "
                "ON delegated_tasks(archived_at, archive_due_at, updated_at DESC)"
            )
            version_row = connection.execute(
                "SELECT value FROM task_ledger_meta WHERE key = 'schema_version'"
            ).fetchone()
            previous_version = int(version_row["value"]) if version_row and str(version_row["value"]).isdigit() else 0
            if previous_version < 5:
                self._migrate_report_revisions_to_result_only(connection)
            failed_unread_rows = connection.execute(
                """
                SELECT r.task_id
                FROM delegated_task_reports r
                JOIN delegated_tasks t ON t.task_id = r.task_id
                WHERE (t.status = 'failed' OR r.report_status = 'failed')
                  AND (r.read_revision = '' OR r.read_revision <> r.report_revision)
                """
            ).fetchall()
            if failed_unread_rows:
                now = self.now()
                for failed_row in failed_unread_rows:
                    failed_task_id = str(failed_row["task_id"])
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET read_revision = report_revision, read_at = ?, read_by = ?, read_thread_id = ''
                        WHERE task_id = ?
                        """,
                        (now, FAILED_REPORT_READ_BY, failed_task_id),
                    )
                    self._event(
                        connection,
                        failed_task_id,
                        "failed_report_auto_read",
                        status="failed",
                        actor_kind="system",
                        actor_label=FAILED_REPORT_READ_BY,
                        reason="failed_reports_are_not_unread",
                    )
            self._migrate_report_receipts(connection)
            for acknowledged in connection.execute(
                "SELECT t.task_id, t.user_acknowledged_at, t.archived_by "
                "FROM delegated_tasks t JOIN delegated_task_reports r ON r.task_id = t.task_id "
                "WHERE t.user_acknowledged = 1 AND t.status IN ('failed', 'cancelled') "
                "AND r.updated_at <= t.user_acknowledged_at"
            ).fetchall():
                self._acknowledge_report_receipt(connection, acknowledged["task_id"],
                                                 acknowledged["archived_by"] or "Canvasユーザー",
                                                 acknowledged["user_acknowledged_at"])
            connection.execute(
                "INSERT OR IGNORE INTO task_ledger_meta(key, value) VALUES (?, ?)",
                ("archive_delay_seconds", str(DEFAULT_ARCHIVE_DELAY_SECONDS)),
            )
            archive_delay_row = connection.execute(
                "SELECT value FROM task_ledger_meta WHERE key = 'archive_delay_seconds'"
            ).fetchone()
            try:
                migration_delay = int(archive_delay_row["value"]) if archive_delay_row else DEFAULT_ARCHIVE_DELAY_SECONDS
            except (TypeError, ValueError):
                migration_delay = DEFAULT_ARCHIVE_DELAY_SECONDS
            if migration_delay >= 0:
                achieved_without_due = connection.execute(
                    """
                    SELECT task_id, user_achieved_at
                    FROM delegated_tasks
                    WHERE user_achieved = 1 AND archived_at IS NULL
                      AND archive_due_at IS NULL AND user_achieved_at IS NOT NULL
                    """
                ).fetchall()
                for achieved_row in achieved_without_due:
                    connection.execute(
                        "UPDATE delegated_tasks SET archive_due_at = ? WHERE task_id = ?",
                        (
                            self._archive_due_at(str(achieved_row["user_achieved_at"]), migration_delay),
                            achieved_row["task_id"],
                        ),
                    )
            connection.execute(
                "INSERT OR REPLACE INTO task_ledger_meta(key, value) VALUES (?, ?)",
                ("schema_version", "7"),
            )

    def _migrate_report_revisions_to_result_only(self, connection: sqlite3.Connection) -> None:
        """Change revision identity without losing existing read/achievement state."""
        rows = connection.execute(
            """
            SELECT task_id, report_text, error_text, report_revision, read_revision
            FROM delegated_task_reports
            """
        ).fetchall()
        for row in rows:
            task_id = str(row["task_id"] or "")
            previous_revision = str(row["report_revision"] or "")
            next_revision = self._report_revision(
                str(row["report_text"] or ""),
                str(row["error_text"] or ""),
            )
            if not task_id or not previous_revision or previous_revision == next_revision:
                continue
            receipts = connection.execute(
                """
                SELECT reader_kind, reader_id, reader_label, read_at, source
                FROM delegated_task_report_receipts
                WHERE task_id = ? AND report_revision = ?
                """,
                (task_id, previous_revision),
            ).fetchall()
            for receipt in receipts:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO delegated_task_report_receipts(
                      task_id, report_revision, reader_kind, reader_id,
                      reader_label, read_at, source
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        next_revision,
                        receipt["reader_kind"],
                        receipt["reader_id"],
                        receipt["reader_label"],
                        receipt["read_at"],
                        receipt["source"],
                    ),
                )
            connection.execute(
                "DELETE FROM delegated_task_report_receipts WHERE task_id = ? AND report_revision = ?",
                (task_id, previous_revision),
            )
            connection.execute(
                """
                UPDATE delegated_task_reports
                SET report_revision = ?,
                    read_revision = CASE WHEN read_revision = ? THEN ? ELSE read_revision END
                WHERE task_id = ?
                """,
                (next_revision, previous_revision, next_revision, task_id),
            )
            connection.execute(
                """
                UPDATE delegated_tasks
                SET user_achieved_report_revision = ?
                WHERE task_id = ? AND user_achieved_report_revision = ?
                """,
                (next_revision, task_id, previous_revision),
            )

    def _log(self, level: str, event: str, payload: dict[str, Any]) -> None:
        if self.log_event is None:
            return
        try:
            self.log_event(level, event, payload)
        except Exception:
            pass

    def _event(
        self,
        connection: sqlite3.Connection,
        task_id: str,
        event_type: str,
        *,
        status: str = "",
        actor_kind: str = "",
        actor_label: str = "",
        actor_thread_id: str = "",
        reason: str = "",
        payload: dict[str, Any] | None = None,
        created_at: str | None = None,
    ) -> None:
        connection.execute(
            """
            INSERT INTO delegated_task_events(
              task_id, event_type, status, actor_kind, actor_label,
              actor_thread_id, reason, payload_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                event_type,
                status,
                actor_kind,
                actor_label,
                actor_thread_id,
                reason,
                json.dumps(payload or {}, ensure_ascii=False, separators=(",", ":")),
                created_at or self.now(),
            ),
        )

    @staticmethod
    def _insert_report_receipt(
        connection: sqlite3.Connection,
        *,
        task_id: str,
        report_revision: str,
        reader_kind: str,
        reader_id: str,
        reader_label: str,
        read_at: str,
        source: str,
    ) -> bool:
        cursor = connection.execute(
            """
            INSERT OR IGNORE INTO delegated_task_report_receipts(
              task_id, report_revision, reader_kind, reader_id,
              reader_label, read_at, source
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                task_id,
                report_revision,
                reader_kind,
                reader_id,
                reader_label,
                read_at,
                source,
            ),
        )
        return bool(cursor.rowcount)

    def _migrate_report_receipts(self, connection: sqlite3.Connection) -> None:
        # 旧7891プロセスが新コード反映前にもreport_readイベントを書き得るため、
        # one-shotにはしない。INSERT OR IGNOREで毎起動時に差分だけを復元する。
        reports = connection.execute(
            """
            SELECT
              t.task_id, t.status, r.report_status, r.report_revision,
              r.updated_at, r.read_revision, r.read_at, r.read_by, r.read_thread_id
            FROM delegated_task_reports r
            JOIN delegated_tasks t ON t.task_id = r.task_id
            """
        ).fetchall()
        for report in reports:
            task_id = str(report["task_id"] or "")
            revision = str(report["report_revision"] or "")
            if not task_id or not revision:
                continue
            if str(report["status"] or "") == "failed" or str(report["report_status"] or "") == "failed":
                continue
            updated_at = str(report["updated_at"] or "")
            events = connection.execute(
                """
                SELECT event_type, actor_label, actor_thread_id, created_at
                FROM delegated_task_events
                WHERE task_id = ? AND event_type IN ('report_collected', 'report_read')
                  AND created_at >= ?
                ORDER BY id
                """,
                (task_id, updated_at),
            ).fetchall()
            for event in events:
                event_type = str(event["event_type"] or "")
                label = str(event["actor_label"] or "")
                thread_id = str(event["actor_thread_id"] or "")
                read_at = str(event["created_at"] or updated_at or self.now())
                if event_type == "report_collected" and thread_id:
                    self._insert_report_receipt(
                        connection,
                        task_id=task_id,
                        report_revision=revision,
                        reader_kind="codex",
                        reader_id=thread_id,
                        reader_label=label or "Codex",
                        read_at=read_at,
                        source="migration:report_collected",
                    )
                elif event_type == "report_read" and label == "Canvasユーザー":
                    self._insert_report_receipt(
                        connection,
                        task_id=task_id,
                        report_revision=revision,
                        reader_kind="user",
                        reader_id=LOCAL_USER_RECEIPT_ID,
                        reader_label=label,
                        read_at=read_at,
                        source="migration:canvas_report_read",
                    )
                elif event_type == "report_read" and thread_id:
                    self._insert_report_receipt(
                        connection,
                        task_id=task_id,
                        report_revision=revision,
                        reader_kind="codex",
                        reader_id=thread_id,
                        reader_label=label or "Codex",
                        read_at=read_at,
                        source="migration:codex_report_read",
                    )
            if str(report["read_revision"] or "") != revision:
                continue
            legacy_label = str(report["read_by"] or "")
            legacy_at = str(report["read_at"] or updated_at or self.now())
            if legacy_label == "Canvasユーザー":
                self._insert_report_receipt(
                    connection,
                    task_id=task_id,
                    report_revision=revision,
                    reader_kind="user",
                    reader_id=LOCAL_USER_RECEIPT_ID,
                    reader_label=legacy_label,
                    read_at=legacy_at,
                    source="migration:legacy_canvas_read",
                )
            # Codex既読はreport_collected/report_readイベントを証拠に復元する。
            # 旧read_thread_idは「収受済み」にした判定者も入るため、単独では
            # 明示的な報告回収の証拠にならず、Codex receiptへ昇格させない。
        connection.execute(
            "INSERT OR REPLACE INTO task_ledger_meta(key, value) VALUES (?, ?)",
            ("report_receipts_v1", self.now()),
        )

    def _task_payload(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "taskId": row["task_id"],
            "project": row["project"],
            "file": row["document_name"],
            "agentId": row["agent_id"],
            "agentName": row["agent_name"],
            "issuerThreadId": row["issuer_thread_id"],
            "issuerKind": row["issuer_kind"],
            "issuerLabel": row["issuer_label"],
            "instruction": row["instruction_text"],
            "status": row["status"],
            "parentTaskId": row["parent_task_id"],
            "conversationId": int(row["conversation_id"]) if row["conversation_id"] is not None else None,
            "userMessageId": int(row["user_message_id"]) if row["user_message_id"] is not None else None,
            "agentRunId": int(row["agent_run_id"]) if row["agent_run_id"] is not None else None,
            "pid": int(row["pid"]) if row["pid"] is not None else None,
            "decision": row["decision"],
            "decisionBy": row["decision_by"],
            "decisionThreadId": row["decision_thread_id"],
            "decisionReason": row["decision_reason"],
            "decidedAt": row["decided_at"],
            "userAchieved": bool(row["user_achieved"]),
            "userAcknowledged": bool(row["user_acknowledged"]),
            "userAcknowledgedAt": row["user_acknowledged_at"],
            "userAchievedAt": row["user_achieved_at"],
            "userAchievedBy": str(row["user_achieved_by"] or ""),
            "userAchievedThreadId": str(row["user_achieved_thread_id"] or ""),
            "userAchievedReportRevision": str(row["user_achieved_report_revision"] or ""),
            "archiveDueAt": row["archive_due_at"],
            "archivedAt": row["archived_at"],
            "archivedBy": str(row["archived_by"] or ""),
            "restoredAt": row["restored_at"],
            "errorText": row["error_text"],
            "runtimeState": str(row["runtime_state"] or ""),
            "connectionState": str(row["connection_state"] or ""),
            "processRunning": bool(row["process_running"]),
            "heartbeatAt": row["heartbeat_at"],
            "stalledAt": row["stalled_at"],
            "statusReason": str(row["status_reason"] or ""),
            "runtimeSourceRevision": int(row["runtime_source_revision"] or 0),
            "runtimeUpdatedAt": row["runtime_updated_at"],
            "createdAt": row["created_at"],
            "startedAt": row["started_at"],
            "completedAt": row["completed_at"],
            "updatedAt": row["updated_at"],
        }

    def _report_payload(
        self,
        row: sqlite3.Row,
        receipts: list[sqlite3.Row] | None = None,
        *,
        codex_reader_thread_id: str = "",
    ) -> dict[str, Any]:
        task = self._task_payload(row)
        report_revision = str(row["report_revision"] or "")
        report_status = str(row["report_status"] or "")
        failed_report = task["status"] == "failed" or report_status == "failed"
        current_receipts = [
            receipt
            for receipt in (receipts or [])
            if str(receipt["report_revision"] or "") == report_revision
        ]
        user_receipt = next(
            (
                receipt
                for receipt in current_receipts
                if str(receipt["reader_kind"] or "") == "user"
                and str(receipt["reader_id"] or "") == LOCAL_USER_RECEIPT_ID
            ),
            None,
        )
        effective_codex_thread_id = str(codex_reader_thread_id or task.get("issuerThreadId") or "").strip()
        codex_receipts = [
            receipt
            for receipt in current_receipts
            if str(receipt["reader_kind"] or "") == "codex"
        ]
        codex_receipt = next(
            (
                receipt
                for receipt in codex_receipts
                if effective_codex_thread_id
                and str(receipt["reader_id"] or "") == effective_codex_thread_id
            ),
            None,
        )
        if codex_receipt is None and not effective_codex_thread_id and codex_receipts:
            codex_receipt = sorted(codex_receipts, key=lambda item: str(item["read_at"] or ""), reverse=True)[0]
            effective_codex_thread_id = str(codex_receipt["reader_id"] or "")
        user_read = bool(user_receipt) and not failed_report
        codex_read = bool(codex_receipt) and not failed_report
        return {
            **task,
            "reportText": str(row["report_text"] or ""),
            "reportError": str(row["report_error_text"] or ""),
            "reportStatus": report_status,
            "reportRevision": report_revision,
            "reportAvailableAt": row["report_available_at"],
            "reportCompletedAt": row["report_completed_at"],
            "reportUpdatedAt": row["report_updated_at"],
            "userReportRead": user_read,
            "userReportReadAt": user_receipt["read_at"] if user_receipt is not None else None,
            "userReportReadBy": str(user_receipt["reader_label"] or "") if user_receipt is not None else "",
            "codexReportRead": codex_read,
            "codexReportReadAt": codex_receipt["read_at"] if codex_receipt is not None else None,
            "codexReportReadBy": str(codex_receipt["reader_label"] or "") if codex_receipt is not None else "",
            "codexReportReadThreadId": effective_codex_thread_id,
            "codexReportReadAny": bool(codex_receipts) and not failed_report,
            "codexReportReaders": [
                {
                    "threadId": str(receipt["reader_id"] or ""),
                    "label": str(receipt["reader_label"] or ""),
                    "readAt": receipt["read_at"],
                }
                for receipt in sorted(codex_receipts, key=lambda item: str(item["read_at"] or ""))
            ],
            # 互換フィールド。今後はCodex既読の別名としてのみ扱う。
            "reportRead": codex_read,
            "reportReadScope": "codex",
            "reportUnreadEligible": not failed_report,
            "reportReadAt": codex_receipt["read_at"] if codex_receipt is not None else None,
            "reportReadBy": str(codex_receipt["reader_label"] or "") if codex_receipt is not None else "",
            "reportReadThreadId": effective_codex_thread_id,
        }

    @staticmethod
    def _receipt_rows_by_task(
        connection: sqlite3.Connection,
        task_ids: list[str],
    ) -> dict[str, list[sqlite3.Row]]:
        if not task_ids:
            return {}
        placeholders = ",".join("?" for _ in task_ids)
        rows = connection.execute(
            f"""
            SELECT task_id, report_revision, reader_kind, reader_id,
                   reader_label, read_at, source
            FROM delegated_task_report_receipts
            WHERE task_id IN ({placeholders})
            ORDER BY read_at, reader_kind, reader_id
            """,
            task_ids,
        ).fetchall()
        grouped: dict[str, list[sqlite3.Row]] = {}
        for receipt in rows:
            grouped.setdefault(str(receipt["task_id"]), []).append(receipt)
        return grouped

    @staticmethod
    def _report_revision(report_text: str, error_text: str) -> str:
        # A report revision is the user-visible result, not the ever-growing
        # stderr/diagnostic stream.  Failed tasks without a result body retain
        # the error as their only visible report content.
        visible_result = str(report_text or "")
        if not visible_result:
            visible_result = str(error_text or "")
        source = json.dumps(
            {"reportText": visible_result},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(source.encode("utf-8")).hexdigest()

    @staticmethod
    def _report_select_sql(where_sql: str = "") -> str:
        return f"""
            SELECT
              t.*,
              r.report_text AS report_text,
              r.error_text AS report_error_text,
              r.report_status AS report_status,
              r.report_revision AS report_revision,
              r.available_at AS report_available_at,
              r.completed_at AS report_completed_at,
              r.updated_at AS report_updated_at,
              r.read_revision AS read_revision,
              r.read_at AS report_read_at,
              r.read_by AS report_read_by,
              r.read_thread_id AS report_read_thread_id
            FROM delegated_task_reports r
            JOIN delegated_tasks t ON t.task_id = r.task_id
            {where_sql}
        """

    @staticmethod
    def _report_filters(
        *,
        read_state: str = "all",
        issuer_thread_id: str = "",
        project: str = "",
        statuses: list[str] | None = None,
        query: str = "",
    ) -> tuple[str, list[Any]]:
        where: list[str] = []
        parameters: list[Any] = []
        if read_state not in {"unread", "read", "all"}:
            raise ValueError(f"invalid report read state: {read_state}")
        if issuer_thread_id:
            where.append("t.issuer_thread_id = ?")
            parameters.append(issuer_thread_id)
        if project:
            where.append("t.project = ?")
            parameters.append(project)
        clean_statuses = [status for status in (statuses or []) if status in TASK_STATUSES]
        if clean_statuses:
            where.append(f"t.status IN ({','.join('?' for _ in clean_statuses)})")
            parameters.extend(clean_statuses)
        if query:
            where.append(
                "("
                "t.task_id LIKE ? OR t.project LIKE ? OR t.agent_name LIKE ? OR "
                "t.issuer_label LIKE ? OR t.instruction_text LIKE ? OR "
                "r.report_text LIKE ? OR r.error_text LIKE ?"
                ")"
            )
            like = f"%{query}%"
            parameters.extend([like] * 7)
        return (f"WHERE {' AND '.join(where)}" if where else ""), parameters

    def sync_report(
        self,
        task_id: str,
        *,
        report_text: str,
        error_text: str,
        report_status: str,
        completed_at: str | None,
    ) -> dict[str, Any] | None:
        clean_report = str(report_text or "")
        clean_error = str(error_text or "")
        if not clean_report and not clean_error:
            return None
        now = self.now()
        revision = self._report_revision(clean_report, clean_error)
        event_type = ""
        failed_report_auto_read = False
        with self.connect() as connection:
            task = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if task is None:
                return None
            auto_read_failed = str(task["status"] or "") == "failed" or report_status == "failed"
            existing = connection.execute(
                "SELECT * FROM delegated_task_reports WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if existing is None:
                automatic_read = str(task["status"] or "") == "accepted" or auto_read_failed
                read_at = task["decided_at"] or task["completed_at"] or now if automatic_read else None
                read_by = (
                    FAILED_REPORT_READ_BY
                    if auto_read_failed
                    else str(task["decision_by"] or "既存の収受済み")
                    if automatic_read
                    else ""
                )
                read_thread_id = (
                    "" if auto_read_failed else str(task["decision_thread_id"] or "") if automatic_read else ""
                )
                connection.execute(
                    """
                    INSERT INTO delegated_task_reports(
                      task_id, report_text, error_text, report_status, report_revision,
                      available_at, completed_at, updated_at, read_revision,
                      read_at, read_by, read_thread_id
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        task_id,
                        clean_report,
                        clean_error,
                        report_status,
                        revision,
                        completed_at or now,
                        completed_at,
                        now,
                        revision if automatic_read else "",
                        read_at,
                        read_by,
                        read_thread_id,
                    ),
                )
                event_type = "report_available"
                failed_report_auto_read = auto_read_failed
            elif str(existing["report_revision"] or "") != revision:
                if auto_read_failed:
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_text = ?, error_text = ?, report_status = ?,
                            report_revision = ?, completed_at = ?, updated_at = ?,
                            read_revision = ?, read_at = ?, read_by = ?, read_thread_id = ''
                        WHERE task_id = ?
                        """,
                        (
                            clean_report,
                            clean_error,
                            report_status,
                            revision,
                            completed_at,
                            now,
                            revision,
                            completed_at or now,
                            FAILED_REPORT_READ_BY,
                            task_id,
                        ),
                    )
                    failed_report_auto_read = True
                else:
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_text = ?, error_text = ?, report_status = ?,
                            report_revision = ?, completed_at = ?, updated_at = ?
                        WHERE task_id = ?
                        """,
                        (clean_report, clean_error, report_status, revision, completed_at, now, task_id),
                    )
                event_type = "report_updated"
            else:
                if auto_read_failed:
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_text = ?, error_text = ?, report_status = ?,
                            completed_at = COALESCE(?, completed_at),
                            read_revision = report_revision, read_at = ?, read_by = ?, read_thread_id = ''
                        WHERE task_id = ?
                        """,
                        (
                            clean_report,
                            clean_error,
                            report_status,
                            completed_at,
                            completed_at or now,
                            FAILED_REPORT_READ_BY,
                            task_id,
                        ),
                    )
                    failed_report_auto_read = (
                        str(existing["read_revision"] or "") != str(existing["report_revision"] or "")
                    )
                elif str(existing["report_status"] or "") == "failed":
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_text = ?, error_text = ?, report_status = ?,
                            completed_at = COALESCE(?, completed_at),
                            read_revision = '', read_at = NULL, read_by = '', read_thread_id = ''
                        WHERE task_id = ?
                        """,
                        (clean_report, clean_error, report_status, completed_at, task_id),
                    )
                else:
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_text = ?, error_text = ?, report_status = ?,
                            completed_at = COALESCE(?, completed_at)
                        WHERE task_id = ?
                        """,
                        (clean_report, clean_error, report_status, completed_at, task_id),
                    )
            if event_type == "report_updated" and bool(task["user_achieved"]):
                previous_revision = str(task["user_achieved_report_revision"] or "")
                connection.execute(
                    """
                    UPDATE delegated_tasks
                    SET user_achieved = 0, user_achieved_at = NULL,
                        user_achieved_by = '', user_achieved_thread_id = '',
                        user_achieved_report_revision = '', archive_due_at = NULL,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (now, task_id),
                )
                self._event(
                    connection,
                    task_id,
                    "user_achievement_cleared",
                    actor_kind="system",
                    reason="report_revision_changed",
                    payload={
                        "previousReportRevision": previous_revision,
                        "reportRevision": revision,
                    },
                )
            if event_type == "report_updated" and existing is not None:
                previous_revision = str(existing["report_revision"] or "")
                invalidated_count = int(
                    connection.execute(
                        """
                        SELECT COUNT(*) AS count
                        FROM delegated_task_report_receipts
                        WHERE task_id = ? AND report_revision = ?
                        """,
                        (task_id, previous_revision),
                    ).fetchone()["count"]
                )
                if invalidated_count:
                    self._event(
                        connection,
                        task_id,
                        "report_receipts_invalidated",
                        actor_kind="system",
                        reason="report_revision_changed",
                        payload={
                            "previousReportRevision": previous_revision,
                            "reportRevision": revision,
                            "receiptCount": invalidated_count,
                        },
                    )
            if event_type:
                self._event(
                    connection,
                    task_id,
                    event_type,
                    status=report_status,
                    payload={"reportRevision": revision},
                )
            if failed_report_auto_read:
                self._event(
                    connection,
                    task_id,
                    "failed_report_auto_read",
                    status="failed",
                    actor_kind="system",
                    actor_label=FAILED_REPORT_READ_BY,
                    reason="failed_reports_are_not_unread",
                    payload={"reportRevision": revision},
                )
            row = connection.execute(
                self._report_select_sql("WHERE t.task_id = ?"),
                (task_id,),
            ).fetchone()
            receipts = self._receipt_rows_by_task(connection, [task_id])
        return self._report_payload(row, receipts.get(task_id, [])) if row else None

    def get_report(self, task_id: str, *, codex_reader_thread_id: str = "") -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                self._report_select_sql("WHERE t.task_id = ?"),
                (task_id,),
            ).fetchone()
            receipts = self._receipt_rows_by_task(connection, [task_id])
        return (
            self._report_payload(
                row,
                receipts.get(task_id, []),
                codex_reader_thread_id=codex_reader_thread_id,
            )
            if row
            else None
        )

    def list_reports(
        self,
        *,
        read_state: str = "all",
        issuer_thread_id: str = "",
        project: str = "",
        statuses: list[str] | None = None,
        query: str = "",
        limit: int = 200,
        read_scope: str = "codex",
        codex_reader_thread_id: str = "",
    ) -> list[dict[str, Any]]:
        where_sql, parameters = self._report_filters(
            read_state=read_state,
            issuer_thread_id=issuer_thread_id,
            project=project,
            statuses=statuses,
            query=query,
        )
        safe_limit = max(1, min(int(limit or 200), 2000))
        fetch_limit = 5000 if read_state != "all" else safe_limit
        parameters.append(fetch_limit)
        with self.connect() as connection:
            rows = connection.execute(
                self._report_select_sql(where_sql)
                + " ORDER BY r.updated_at DESC, t.task_id LIMIT ?",
                parameters,
            ).fetchall()
            task_ids = [str(row["task_id"]) for row in rows]
            receipts = self._receipt_rows_by_task(connection, task_ids)
        payloads = [
            self._report_payload(
                row,
                receipts.get(str(row["task_id"]), []),
                codex_reader_thread_id=codex_reader_thread_id,
            )
            for row in rows
        ]
        if read_scope not in {"user", "codex"}:
            raise ValueError(f"invalid report read scope: {read_scope}")
        read_key = "userReportRead" if read_scope == "user" else "codexReportRead"
        if read_state == "unread":
            payloads = [
                report
                for report in payloads
                if report.get("reportUnreadEligible") and not report.get(read_key)
            ]
        elif read_state == "read":
            payloads = [report for report in payloads if report.get(read_key)]
        return payloads[:safe_limit]

    def mark_reports_read(
        self,
        task_ids: list[str],
        *,
        read_by: str,
        read_thread_id: str = "",
    ) -> tuple[list[dict[str, Any]], list[str]]:
        clean_thread_id = str(read_thread_id or "").strip()
        if not clean_thread_id:
            raise ValueError("Codex report read requires read_thread_id")
        return self._mark_report_receipts(
            task_ids,
            reader_kind="codex",
            reader_id=clean_thread_id,
            reader_label=read_by,
            event_type="report_read",
            source="codex_api",
            codex_reader_thread_id=clean_thread_id,
        )

    def mark_reports_user_read(
        self,
        task_ids: list[str],
        *,
        read_by: str = "Canvasユーザー",
        user_id: str = LOCAL_USER_RECEIPT_ID,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        return self._mark_report_receipts(
            task_ids,
            reader_kind="user",
            reader_id=str(user_id or LOCAL_USER_RECEIPT_ID).strip() or LOCAL_USER_RECEIPT_ID,
            reader_label=read_by,
            event_type="report_user_read",
            source="canvas_ui",
        )

    def _mark_report_receipts(
        self,
        task_ids: list[str],
        *,
        reader_kind: str,
        reader_id: str,
        reader_label: str,
        event_type: str,
        source: str,
        codex_reader_thread_id: str = "",
    ) -> tuple[list[dict[str, Any]], list[str]]:
        clean_ids = list(dict.fromkeys(str(task_id or "").strip() for task_id in task_ids if str(task_id or "").strip()))
        if not clean_ids:
            return [], []
        now = self.now()
        changed_ids: list[str] = []
        reports: list[dict[str, Any]] = []
        with self.connect() as connection:
            for task_id in clean_ids:
                before = connection.execute(
                    """
                    SELECT r.report_revision, r.report_status, t.status
                    FROM delegated_task_reports r
                    JOIN delegated_tasks t ON t.task_id = r.task_id
                    WHERE r.task_id = ?
                    """,
                    (task_id,),
                ).fetchone()
                if before is None:
                    continue
                failed_report = str(before["status"] or "") == "failed" or str(before["report_status"] or "") == "failed"
                changed = False
                if not failed_report:
                    changed = self._insert_report_receipt(
                        connection,
                        task_id=task_id,
                        report_revision=str(before["report_revision"] or ""),
                        reader_kind=reader_kind,
                        reader_id=reader_id,
                        reader_label=reader_label,
                        read_at=now,
                        source=source,
                    )
                if reader_kind == "codex" and not failed_report:
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET read_revision = report_revision, read_at = ?, read_by = ?, read_thread_id = ?
                        WHERE task_id = ?
                        """,
                        (now, reader_label, reader_id, task_id),
                    )
                elif reader_kind == "user" and not failed_report:
                    # 旧列はCodex既読の互換列なのでCanvas閲覧では変更しない。
                    pass
                if changed:
                    changed_ids.append(task_id)
                    self._event(
                        connection,
                        task_id,
                        event_type,
                        actor_kind=f"{reader_kind}_reader",
                        actor_label=reader_label,
                        actor_thread_id=reader_id if reader_kind == "codex" else "",
                        payload={"reportRevision": str(before["report_revision"] or ""), "readerId": reader_id},
                    )
                row = connection.execute(
                    self._report_select_sql("WHERE t.task_id = ?"),
                    (task_id,),
                ).fetchone()
                if row:
                    receipt_map = self._receipt_rows_by_task(connection, [task_id])
                    reports.append(
                        self._report_payload(
                            row,
                            receipt_map.get(task_id, []),
                            codex_reader_thread_id=codex_reader_thread_id,
                        )
                    )
        return reports, changed_ids

    def collect_unread_reports(
        self,
        *,
        issuer_thread_id: str,
        read_by: str,
        read_thread_id: str = "",
        project: str = "",
        statuses: list[str] | None = None,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        clean_reader_thread_id = str(read_thread_id or issuer_thread_id or "").strip()
        if not clean_reader_thread_id:
            raise ValueError("Codex report collection requires read_thread_id")
        unread = self.list_reports(
            read_state="unread",
            read_scope="codex",
            codex_reader_thread_id=clean_reader_thread_id,
            issuer_thread_id=issuer_thread_id,
            project=project,
            statuses=statuses,
            limit=limit,
        )
        task_ids = [str(report["taskId"]) for report in unread]
        if not task_ids:
            return []
        reports, _changed_ids = self._mark_report_receipts(
            task_ids,
            reader_kind="codex",
            reader_id=clean_reader_thread_id,
            reader_label=read_by,
            event_type="report_collected",
            source="codex_collect",
            codex_reader_thread_id=clean_reader_thread_id,
        )
        return reports

    def create_task(
        self,
        *,
        project: str,
        document_name: str,
        agent_id: str,
        agent_name: str,
        instruction: str,
        issuer_thread_id: str = "",
        issuer_kind: str = "codex",
        issuer_label: str = "Codex管理API",
        conversation_id: int | None = None,
        parent_task_id: str | None = None,
        task_id: str | None = None,
        status: str = "queued",
        agent_run_id: int | None = None,
        pid: int | None = None,
        created_at: str | None = None,
        updated_at: str | None = None,
        error_text: str = "",
        if_missing: bool = False,
    ) -> dict[str, Any]:
        if status not in TASK_STATUSES:
            raise ValueError(f"invalid task status: {status}")
        clean_task_id = str(task_id or self.new_task_id()).strip()
        now = created_at or self.now()
        updated = updated_at or now
        completed_at = updated if status in {"completed_unreviewed", "failed", "cancelled", "accepted", "returned"} else None
        statement = "INSERT OR IGNORE" if if_missing else "INSERT"
        with self.connect() as connection:
            connection.execute(
                f"""
                {statement} INTO delegated_tasks(
                  task_id, project, document_name, agent_id, agent_name,
                  issuer_thread_id, issuer_kind, issuer_label, instruction_text,
                  status, parent_task_id, conversation_id, agent_run_id, pid,
                  error_text, created_at, started_at, completed_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_task_id,
                    project,
                    document_name,
                    agent_id,
                    agent_name,
                    issuer_thread_id,
                    issuer_kind,
                    issuer_label,
                    instruction,
                    status,
                    parent_task_id,
                    conversation_id,
                    agent_run_id,
                    pid,
                    error_text,
                    now,
                    now if status == "running" else None,
                    completed_at,
                    updated,
                ),
            )
            row = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if row is None:
                raise RuntimeError("task ledger insert failed")
            event_exists = connection.execute(
                "SELECT 1 FROM delegated_task_events WHERE task_id = ? LIMIT 1",
                (clean_task_id,),
            ).fetchone()
            if event_exists is None:
                self._event(
                    connection,
                    clean_task_id,
                    "created" if not if_missing else "legacy_imported",
                    status=status,
                    actor_kind=issuer_kind,
                    actor_label=issuer_label,
                    actor_thread_id=issuer_thread_id,
                    created_at=now,
                )
        self._log("info", "task-ledger-created", {"taskId": clean_task_id, "project": project, "agentId": agent_id, "status": status})
        return self._task_payload(row)

    def get_task(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (str(task_id or "").strip(),),
            ).fetchone()
        return self._task_payload(row) if row else None

    @staticmethod
    def _parse_iso(value: str) -> datetime:
        parsed = datetime.fromisoformat(str(value or ""))
        return parsed if parsed.tzinfo is not None else parsed.astimezone()

    def archive_delay_seconds(self) -> int:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT value FROM task_ledger_meta WHERE key = 'archive_delay_seconds'"
            ).fetchone()
        try:
            value = int(row["value"]) if row else DEFAULT_ARCHIVE_DELAY_SECONDS
        except (TypeError, ValueError):
            value = DEFAULT_ARCHIVE_DELAY_SECONDS
        return value if value in ARCHIVE_DELAY_OPTIONS else DEFAULT_ARCHIVE_DELAY_SECONDS

    def archive_settings(self) -> dict[str, Any]:
        delay = self.archive_delay_seconds()
        return {
            "delaySeconds": delay,
            "enabled": delay >= 0,
            "defaultDelaySeconds": DEFAULT_ARCHIVE_DELAY_SECONDS,
            "options": sorted(ARCHIVE_DELAY_OPTIONS),
        }

    def _archive_due_at(self, achieved_at: str, delay_seconds: int | None = None) -> str | None:
        delay = self.archive_delay_seconds() if delay_seconds is None else int(delay_seconds)
        if delay < 0:
            return None
        try:
            base = self._parse_iso(achieved_at)
        except (TypeError, ValueError):
            base = self.now_datetime()
        return (base + timedelta(seconds=delay)).isoformat(timespec="milliseconds")

    def set_archive_delay(self, delay_seconds: int, *, actor_label: str) -> dict[str, Any]:
        delay = int(delay_seconds)
        if delay not in ARCHIVE_DELAY_OPTIONS:
            raise ValueError("Archive delay must be 3600, 21600, 86400, 259200, or -1")
        now = self.now()
        with self.connect() as connection:
            connection.execute(
                "INSERT OR REPLACE INTO task_ledger_meta(key, value) VALUES (?, ?)",
                ("archive_delay_seconds", str(delay)),
            )
            rows = connection.execute(
                """
                SELECT task_id, user_achieved_at
                FROM delegated_tasks
                WHERE user_achieved = 1 AND archived_at IS NULL
                """
            ).fetchall()
            for row in rows:
                due_at = self._archive_due_at(str(row["user_achieved_at"] or now), delay)
                connection.execute(
                    "UPDATE delegated_tasks SET archive_due_at = ?, updated_at = ? WHERE task_id = ?",
                    (due_at, now, row["task_id"]),
                )
                self._event(
                    connection,
                    str(row["task_id"]),
                    "archive_schedule_updated",
                    actor_kind="user",
                    actor_label=actor_label,
                    reason="delay_setting_changed",
                    payload={"delaySeconds": delay, "archiveDueAt": due_at},
                )
        return self.archive_settings()

    def achievement_eligibility(self, task: dict[str, Any], *, report_available: bool) -> tuple[bool, str]:
        if task.get("userAchieved"):
            return True, "達成を解除できます"
        status = str(task.get("status") or "")
        if not report_available:
            return False, "最終報告がないため達成にできません"
        if status not in USER_ACHIEVEMENT_ELIGIBLE_STATUSES:
            labels = {
                "queued": "待機中",
                "running": "作業中",
                "stalled": "停滞中",
                "returned": "差し戻し中",
                "failed": "失敗",
                "cancelled": "中止",
            }
            return False, f"{labels.get(status, status or '未確定')}のため達成にできません"
        return True, "ユーザーが最終達成を確定できます"

    def _acknowledge_report_receipt(self, connection: sqlite3.Connection, task_id: str, actor_label: str, now: str) -> None:
        report = connection.execute("SELECT report_revision FROM delegated_task_reports WHERE task_id = ?", (task_id,)).fetchone()
        if report:
            self._insert_report_receipt(connection, task_id=task_id, report_revision=report["report_revision"],
                                        reader_kind="user", reader_id=LOCAL_USER_RECEIPT_ID,
                                        reader_label=actor_label, read_at=now, source="terminal_task_acknowledged")

    def acknowledge_terminal_task(self, task_id: str, *, actor_label: str) -> tuple[dict[str, Any] | None, bool]:
        """Confirm a failed/cancelled item and move it out of the active list."""
        now = self.now()
        with self.connect() as connection:
            current = connection.execute("SELECT * FROM delegated_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if current is None:
                return None, False
            if str(current["status"]) not in {"failed", "cancelled"}:
                raise ValueError("確認済みにできるのは失敗・中止した項目だけです")
            self._acknowledge_report_receipt(connection, task_id, actor_label, now)
            if current["user_acknowledged"] and current["archived_at"]:
                return self._task_payload(current), False
            connection.execute(
                "UPDATE delegated_tasks SET user_acknowledged = 1, user_acknowledged_at = ?, archived_at = ?, archived_by = ?, archive_due_at = NULL, updated_at = ? WHERE task_id = ?",
                (now, now, actor_label, now, task_id),
            )
            self._event(connection, task_id, "terminal_task_acknowledged", actor_kind="user", actor_label=actor_label, reason="確認済みとしてアーカイブ")
            row = connection.execute("SELECT * FROM delegated_tasks WHERE task_id = ?", (task_id,)).fetchone()
            return self._task_payload(row), True

    def archive_task(
        self,
        task_id: str,
        *,
        actor_label: str,
        automatic: bool = False,
        now: str | None = None,
    ) -> tuple[dict[str, Any] | None, bool]:
        clean_task_id = str(task_id or "").strip()
        archived_at = str(now or self.now())
        with self.connect() as connection:
            current = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if current is None:
                return None, False
            if current["archived_at"]:
                return self._task_payload(current), False
            if not bool(current["user_achieved"]):
                raise ValueError("Only user-achieved tasks can be archived")
            connection.execute(
                """
                UPDATE delegated_tasks
                SET archived_at = ?, archived_by = ?, restored_at = NULL, updated_at = ?
                WHERE task_id = ? AND archived_at IS NULL
                """,
                (archived_at, actor_label, archived_at, clean_task_id),
            )
            self._event(
                connection,
                clean_task_id,
                "task_auto_archived" if automatic else "task_archived",
                actor_kind="system" if automatic else "user",
                actor_label=actor_label,
                reason="archive_due_elapsed" if automatic else "manual",
                payload={"archivedAt": archived_at},
            )
            row = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
        return (self._task_payload(row) if row else None), True

    def archive_due_tasks(self, *, now: str | None = None) -> list[dict[str, Any]]:
        current = str(now or self.now())
        archived: list[dict[str, Any]] = []
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT task_id
                FROM delegated_tasks
                WHERE user_achieved = 1
                  AND archived_at IS NULL
                  AND archive_due_at IS NOT NULL
                  AND archive_due_at <= ?
                ORDER BY archive_due_at, task_id
                """,
                (current,),
            ).fetchall()
        for row in rows:
            task, changed = self.archive_task(
                str(row["task_id"]),
                actor_label="自動アーカイブ",
                automatic=True,
                now=current,
            )
            if changed and task is not None:
                archived.append(task)
        return archived

    def restore_task(self, task_id: str, *, actor_label: str) -> tuple[dict[str, Any] | None, bool]:
        clean_task_id = str(task_id or "").strip()
        now = self.now()
        with self.connect() as connection:
            current = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if current is None:
                return None, False
            if not current["archived_at"]:
                return self._task_payload(current), False
            due_at = self._archive_due_at(now) if bool(current["user_achieved"]) else None
            connection.execute(
                """
                UPDATE delegated_tasks
                SET archived_at = NULL, archived_by = '', restored_at = ?,
                    archive_due_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (now, due_at, now, clean_task_id),
            )
            self._event(
                connection,
                clean_task_id,
                "task_restored",
                actor_kind="user",
                actor_label=actor_label,
                reason="manual",
                payload={"restoredAt": now, "archiveDueAt": due_at, "userAchievedKept": bool(current["user_achieved"])},
            )
            row = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
        return (self._task_payload(row) if row else None), True

    def record_ruleset(
        self,
        task_id: str,
        *,
        ruleset: dict[str, Any],
        mode: str = "shadow",
    ) -> dict[str, Any] | None:
        clean_task_id = str(task_id or "").strip()
        clean_mode = str(mode or "shadow").strip().lower() or "shadow"
        if clean_mode not in {"shadow", "required"}:
            raise ValueError(f"invalid ruleset mode: {clean_mode}")
        ruleset_hash = str(ruleset.get("rulesetHash") or "").strip()
        if not ruleset_hash:
            raise ValueError("rulesetHash is required")
        now = self.now()
        target_paths = ruleset.get("targetPaths") if isinstance(ruleset.get("targetPaths"), list) else []
        checklist = ruleset.get("requiredChecks") if isinstance(ruleset.get("requiredChecks"), list) else []
        with self.connect() as connection:
            task = connection.execute(
                "SELECT task_id FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if task is None:
                return None
            existing = connection.execute(
                "SELECT created_at, evidence_json FROM delegated_task_rulesets WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            evidence = self._decode_json_object(existing["evidence_json"]) if existing else {}
            gate_status = self._ruleset_gate_status(clean_mode, checklist, evidence)
            created_at = str(existing["created_at"] or now) if existing else now
            connection.execute(
                """
                INSERT OR REPLACE INTO delegated_task_rulesets(
                  task_id, ruleset_hash, mode, target_paths_json, work_type,
                  change_type, manifest_json, checklist_json, evidence_json,
                  gate_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean_task_id,
                    ruleset_hash,
                    clean_mode,
                    json.dumps(target_paths, ensure_ascii=False, separators=(",", ":")),
                    str(ruleset.get("workType") or ""),
                    str(ruleset.get("changeType") or ""),
                    json.dumps(ruleset, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(checklist, ensure_ascii=False, separators=(",", ":")),
                    json.dumps(evidence, ensure_ascii=False, separators=(",", ":")),
                    gate_status,
                    created_at,
                    now,
                ),
            )
            self._event(
                connection,
                clean_task_id,
                "ruleset_attached",
                actor_kind="system",
                reason=clean_mode,
                payload={"rulesetHash": ruleset_hash, "gateStatus": gate_status},
            )
        return self.get_ruleset(clean_task_id)

    def record_rule_evidence(
        self,
        task_id: str,
        *,
        check_id: str,
        status: str = "passed",
        note: str = "",
        artifacts: list[str] | None = None,
    ) -> dict[str, Any] | None:
        clean_task_id = str(task_id or "").strip()
        clean_check_id = str(check_id or "").strip()
        if not clean_check_id:
            raise ValueError("check_id is required")
        clean_status = str(status or "passed").strip().lower() or "passed"
        now = self.now()
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM delegated_task_rulesets WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if row is None:
                return None
            evidence = self._decode_json_object(row["evidence_json"])
            evidence[clean_check_id] = {
                "status": clean_status,
                "note": str(note or ""),
                "artifacts": [str(item) for item in (artifacts or [])],
                "updatedAt": now,
            }
            checklist = self._decode_json_list(row["checklist_json"])
            gate_status = self._ruleset_gate_status(str(row["mode"] or "shadow"), checklist, evidence)
            connection.execute(
                """
                UPDATE delegated_task_rulesets
                SET evidence_json = ?, gate_status = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    json.dumps(evidence, ensure_ascii=False, separators=(",", ":")),
                    gate_status,
                    now,
                    clean_task_id,
                ),
            )
            self._event(
                connection,
                clean_task_id,
                "ruleset_evidence_recorded",
                actor_kind="system",
                reason=clean_check_id,
                payload={"status": clean_status, "gateStatus": gate_status},
            )
        return self.get_ruleset(clean_task_id)

    def get_ruleset(self, task_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM delegated_task_rulesets WHERE task_id = ?",
                (str(task_id or "").strip(),),
            ).fetchone()
        if row is None:
            return None
        manifest = self._decode_json_object(row["manifest_json"])
        checklist = self._decode_json_list(row["checklist_json"])
        evidence = self._decode_json_object(row["evidence_json"])
        return {
            "taskId": row["task_id"],
            "rulesetHash": row["ruleset_hash"],
            "mode": row["mode"],
            "targetPaths": self._decode_json_list(row["target_paths_json"]),
            "workType": row["work_type"],
            "changeType": row["change_type"],
            "manifest": manifest,
            "checklist": checklist,
            "evidence": evidence,
            "gateStatus": row["gate_status"],
            "missingRequired": self._missing_required_checks(str(row["mode"] or "shadow"), checklist, evidence),
            "createdAt": row["created_at"],
            "updatedAt": row["updated_at"],
        }

    def ruleset_summary(self, task_id: str) -> dict[str, Any] | None:
        ruleset = self.get_ruleset(task_id)
        if ruleset is None:
            return None
        return {
            "rulesetHash": ruleset["rulesetHash"],
            "mode": ruleset["mode"],
            "gateStatus": ruleset["gateStatus"],
            "checkCount": len(ruleset["checklist"]),
            "evidenceCount": len(ruleset["evidence"]),
            "missingRequired": ruleset["missingRequired"],
        }

    @staticmethod
    def _decode_json_object(value: str) -> dict[str, Any]:
        try:
            decoded = json.loads(value or "{}")
        except (TypeError, json.JSONDecodeError):
            return {}
        return decoded if isinstance(decoded, dict) else {}

    @staticmethod
    def _decode_json_list(value: str) -> list[Any]:
        try:
            decoded = json.loads(value or "[]")
        except (TypeError, json.JSONDecodeError):
            return []
        return decoded if isinstance(decoded, list) else []

    @classmethod
    def _missing_required_checks(
        cls,
        mode: str,
        checklist: list[Any],
        evidence: dict[str, Any],
    ) -> list[str]:
        if str(mode or "shadow") != "required":
            return []
        missing: list[str] = []
        for item in checklist:
            if not isinstance(item, dict):
                continue
            check_id = str(item.get("id") or "").strip()
            if not check_id:
                continue
            if str(item.get("requiredIn") or "required") != "required":
                continue
            proof = evidence.get(check_id)
            if not isinstance(proof, dict) or str(proof.get("status") or "") not in {"passed", "ok"}:
                missing.append(check_id)
        return missing

    @classmethod
    def _ruleset_gate_status(
        cls,
        mode: str,
        checklist: list[Any],
        evidence: dict[str, Any],
    ) -> str:
        if str(mode or "shadow") == "shadow":
            return "warning"
        return "passed" if not cls._missing_required_checks(mode, checklist, evidence) else "blocked"

    def find_by_run(self, project: str, run_id: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM delegated_tasks WHERE project = ? AND agent_run_id = ?",
                (project, int(run_id)),
            ).fetchone()
        return self._task_payload(row) if row else None

    def list_tasks(
        self,
        *,
        statuses: list[str] | None = None,
        project: str = "",
        document_name: str = "",
        agent_id: str = "",
        instruction: str = "",
        response: str = "",
        error: str = "",
        updated_since: str = "",
        user_achievement: str = "all",
        archive_view: str = "all",
        query: str = "",
        date_from: str = "",
        date_to: str = "",
        offset: int = 0,
        limit: int = 200,
    ) -> list[dict[str, Any]]:
        result = self.task_page(
            statuses=statuses,
            project=project,
            document_name=document_name,
            agent_id=agent_id,
            instruction=instruction,
            response=response,
            error=error,
            updated_since=updated_since,
            user_achievement=user_achievement,
            archive_view=archive_view,
            query=query,
            date_from=date_from,
            date_to=date_to,
            offset=offset,
            limit=limit,
            max_limit=2000,
        )
        return result["tasks"]

    def task_page(
        self,
        *,
        statuses: list[str] | None = None,
        project: str = "",
        document_name: str = "",
        agent_id: str = "",
        instruction: str = "",
        response: str = "",
        error: str = "",
        updated_since: str = "",
        user_achievement: str = "all",
        archive_view: str = "active",
        query: str = "",
        date_from: str = "",
        date_to: str = "",
        offset: int = 0,
        limit: int = 100,
        max_limit: int = 100,
    ) -> dict[str, Any]:
        where: list[str] = []
        parameters: list[Any] = []
        clean_statuses = [status for status in (statuses or []) if status in TASK_STATUSES]
        if clean_statuses:
            where.append(f"t.status IN ({','.join('?' for _ in clean_statuses)})")
            parameters.extend(clean_statuses)
        if project:
            where.append("t.project = ?")
            parameters.append(project)
        if document_name:
            where.append("t.document_name = ?")
            parameters.append(document_name)
        if agent_id:
            where.append("t.agent_id = ?")
            parameters.append(agent_id)
        if instruction:
            where.append("t.instruction_text LIKE ?")
            parameters.append(f"%{instruction}%")
        if response:
            where.append("COALESCE(r.report_text, '') LIKE ?")
            parameters.append(f"%{response}%")
        if error:
            where.append("t.error_text LIKE ?")
            parameters.append(f"%{error}%")
        if updated_since:
            where.append("t.updated_at >= ?")
            parameters.append(updated_since)
        clean_archive_view = str(archive_view or "active").strip().lower()
        if clean_archive_view == "active":
            where.append("t.archived_at IS NULL")
        elif clean_archive_view == "archive":
            where.append("t.archived_at IS NOT NULL")
        elif clean_archive_view != "all":
            raise ValueError(f"invalid archive view: {clean_archive_view}")
        clean_user_achievement = str(user_achievement or "all").strip().lower()
        if clean_user_achievement == "achieved":
            where.append("t.user_achieved = 1")
        elif clean_user_achievement == "unconfirmed":
            where.append("t.user_achieved = 0")
        elif clean_user_achievement != "all":
            raise ValueError(f"invalid user achievement filter: {clean_user_achievement}")
        if query:
            where.append(
                "(t.task_id LIKE ? OR t.project LIKE ? OR t.document_name LIKE ? OR "
                "t.agent_id LIKE ? OR t.agent_name LIKE ? OR t.instruction_text LIKE ? OR "
                "t.error_text LIKE ? OR COALESCE(r.report_text, '') LIKE ? OR COALESCE(r.error_text, '') LIKE ?)"
            )
            like = f"%{query}%"
            parameters.extend([like] * 9)
        if date_from:
            where.append("COALESCE(t.archived_at, t.updated_at) >= ?")
            parameters.append(date_from)
        if date_to:
            where.append("COALESCE(t.archived_at, t.updated_at) <= ?")
            parameters.append(date_to)
        safe_limit = max(1, min(int(limit or 100), int(max_limit or 100)))
        safe_offset = max(0, int(offset or 0))
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        if clean_archive_view == "archive":
            order_sql = "t.archived_at DESC, t.task_id"
        else:
            order_sql = """
              CASE t.status
                WHEN 'running' THEN 0
                WHEN 'queued' THEN 1
                WHEN 'completed_unreviewed' THEN 2
                WHEN 'failed' THEN 3
                WHEN 'returned' THEN 4
                WHEN 'cancelled' THEN 5
                ELSE 6
              END,
              t.updated_at DESC,
              t.task_id
            """
        with self.connect() as connection:
            total = int(
                connection.execute(
                    f"""
                    SELECT COUNT(*) AS count
                    FROM delegated_tasks t
                    LEFT JOIN delegated_task_reports r ON r.task_id = t.task_id
                    {where_sql}
                    """,
                    parameters,
                ).fetchone()["count"]
            )
            rows = connection.execute(
                f"""
                SELECT t.* FROM delegated_tasks t
                LEFT JOIN delegated_task_reports r ON r.task_id = t.task_id
                {where_sql}
                ORDER BY {order_sql}
                LIMIT ? OFFSET ?
                """,
                [*parameters, safe_limit, safe_offset],
            ).fetchall()
        page = (safe_offset // safe_limit) + 1
        page_count = (total + safe_limit - 1) // safe_limit if total else 0
        return {
            "tasks": [self._task_payload(row) for row in rows],
            "total": total,
            "limit": safe_limit,
            "offset": safe_offset,
            "page": page,
            "pageCount": page_count,
            "archiveView": clean_archive_view,
        }

    def list_agent_states(self, project: str, document_name: str) -> list[dict[str, Any]]:
        """Return one durable Canvas state per agent without external reads."""
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM delegated_tasks
                WHERE project = ? AND document_name = ?
                ORDER BY agent_id,
                         CASE
                           WHEN runtime_state IN ('starting', 'running', 'retrying', 'recovery', 'finalizing', 'stalled')
                             OR status IN ('queued', 'running', 'stalled')
                           THEN 0 ELSE 1
                         END,
                         created_at DESC,
                         COALESCE(agent_run_id, -1) DESC,
                         updated_at DESC,
                         task_id DESC
                """,
                (str(project or "").strip(), str(document_name or "").strip()),
            ).fetchall()
        states: list[dict[str, Any]] = []
        seen: set[str] = set()
        for row in rows:
            task = self._task_payload(row)
            agent_id = str(task.get("agentId") or "")
            if not agent_id or agent_id in seen:
                continue
            seen.add(agent_id)
            task_status = str(task.get("status") or "")
            runtime_state = str(task.get("runtimeState") or "").strip()
            connection_state = str(task.get("connectionState") or "")
            if runtime_state in {"starting", "running", "retrying", "recovery", "finalizing"}:
                display_status = "running"
            elif runtime_state == "stalled":
                display_status = "stalled"
            elif runtime_state in {"completed", "failed", "cancelled"}:
                display_status = runtime_state
            else:
                display_status = task_status
            if connection_state == "disconnected" and runtime_state in {
                "starting",
                "running",
                "retrying",
                "recovery",
                "finalizing",
            }:
                display_status = "disconnected"
            states.append(
                {
                    "id": task.get("agentRunId"),
                    "taskId": task.get("taskId"),
                    "powanId": agent_id,
                    "conversationId": task.get("conversationId"),
                    "pid": task.get("pid"),
                    "status": display_status,
                    "taskStatus": task_status,
                    "runtimeState": runtime_state,
                    "connectionState": connection_state,
                    "processRunning": bool(task.get("processRunning")),
                    "heartbeatAt": task.get("heartbeatAt"),
                    "stalledAt": task.get("stalledAt"),
                    "statusReason": task.get("statusReason") or task.get("errorText") or "",
                    "stateRevision": task.get("runtimeSourceRevision") or 0,
                    "userText": task.get("instruction") or "",
                    "updatedAt": task.get("runtimeUpdatedAt") or task.get("updatedAt"),
                }
            )
        return states

    def link_conversation(
        self,
        task_id: str,
        *,
        conversation_id: int,
        user_message_id: int | None,
    ) -> dict[str, Any] | None:
        now = self.now()
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE delegated_tasks
                SET conversation_id = ?, user_message_id = COALESCE(?, user_message_id), updated_at = ?
                WHERE task_id = ?
                """,
                (int(conversation_id), int(user_message_id) if user_message_id is not None else None, now, task_id),
            )
            row = connection.execute("SELECT * FROM delegated_tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._task_payload(row) if row else None

    def relink_run(
        self,
        task_id: str,
        *,
        conversation_id: int,
        agent_run_id: int,
        pid: int | None = None,
        reason: str = "",
    ) -> dict[str, Any] | None:
        """Point a task at the continuation run that produced its final report."""
        now = self.now()
        with self.connect() as connection:
            before = connection.execute(
                "SELECT agent_run_id FROM delegated_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if before is None:
                return None
            previous_run_id = before["agent_run_id"]
            existing_owner = connection.execute(
                """
                SELECT task_id FROM delegated_tasks
                WHERE project = (SELECT project FROM delegated_tasks WHERE task_id = ?)
                  AND agent_run_id = ? AND task_id <> ?
                LIMIT 1
                """,
                (task_id, int(agent_run_id), task_id),
            ).fetchone()
            if existing_owner is not None:
                self._log(
                    "warning",
                    "task-ledger-continuation-link-conflict",
                    {
                        "taskId": task_id,
                        "agentRunId": int(agent_run_id),
                        "ownerTaskId": str(existing_owner["task_id"] or ""),
                    },
                )
                return None
            connection.execute(
                """
                UPDATE delegated_tasks
                SET conversation_id = ?, agent_run_id = ?, pid = COALESCE(?, pid),
                    runtime_source_revision = 0, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    int(conversation_id),
                    int(agent_run_id),
                    int(pid) if pid is not None else None,
                    now,
                    task_id,
                ),
            )
            row = connection.execute("SELECT * FROM delegated_tasks WHERE task_id = ?", (task_id,)).fetchone()
            self._event(
                connection,
                task_id,
                "continuation_run_linked",
                status=str(row["status"] or "") if row else "",
                reason=reason,
                payload={"previousAgentRunId": previous_run_id, "agentRunId": int(agent_run_id)},
            )
        return self._task_payload(row) if row else None

    def mark_running(
        self,
        task_id: str,
        *,
        conversation_id: int,
        agent_run_id: int,
        user_message_id: int | None = None,
    ) -> dict[str, Any] | None:
        now = self.now()
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE delegated_tasks
                SET status = 'running', conversation_id = ?, agent_run_id = ?,
                    user_message_id = COALESCE(?, user_message_id),
                    started_at = COALESCE(started_at, ?), completed_at = NULL,
                    error_text = '', runtime_state = 'running',
                    connection_state = 'connected', status_reason = '',
                    stalled_at = NULL, runtime_source_revision = 0,
                    runtime_updated_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    int(conversation_id),
                    int(agent_run_id),
                    int(user_message_id) if user_message_id is not None else None,
                    now,
                    now,
                    now,
                    task_id,
                ),
            )
            row = connection.execute("SELECT * FROM delegated_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if row:
                self._event(connection, task_id, "run_started", status="running", payload={"agentRunId": int(agent_run_id)})
        return self._task_payload(row) if row else None

    def mark_pid(self, task_id: str, pid: int) -> None:
        now = self.now()
        with self.connect() as connection:
            connection.execute(
                """
                UPDATE delegated_tasks
                SET pid = ?, process_running = 1, runtime_updated_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (int(pid), now, now, task_id),
            )
            self._event(connection, task_id, "process_started", status="running", payload={"pid": int(pid)})

    def update_status(
        self,
        task_id: str,
        status: str,
        *,
        error_text: str = "",
        pid: int | None = None,
        reason: str = "",
        event_type: str = "status_changed",
    ) -> dict[str, Any] | None:
        if status not in TASK_STATUSES:
            raise ValueError(f"invalid task status: {status}")
        now = self.now()
        completed_at = now if status in {"completed_unreviewed", "failed", "cancelled", "accepted", "returned"} else None
        with self.connect() as connection:
            previous = connection.execute(
                "SELECT status FROM delegated_tasks WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            connection.execute(
                """
                UPDATE delegated_tasks
                SET status = ?, error_text = ?, pid = COALESCE(?, pid),
                    runtime_state = ?,
                    connection_state = CASE
                      WHEN ? IN ('completed_unreviewed', 'failed', 'cancelled', 'accepted', 'returned')
                        THEN 'stopped'
                      ELSE connection_state
                    END,
                    process_running = CASE
                      WHEN ? IN ('completed_unreviewed', 'failed', 'cancelled', 'accepted', 'returned')
                        THEN 0
                      ELSE process_running
                    END,
                    completed_at = ?, runtime_updated_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (
                    status,
                    error_text,
                    int(pid) if pid is not None else None,
                    status,
                    status,
                    status,
                    completed_at,
                    now,
                    now,
                    task_id,
                ),
            )
            row = connection.execute("SELECT * FROM delegated_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if row:
                self._event(connection, task_id, event_type, status=status, reason=reason, payload={"errorText": error_text})
                report = connection.execute(
                    """
                    SELECT report_revision, read_revision, read_by
                    FROM delegated_task_reports
                    WHERE task_id = ?
                    """,
                    (task_id,),
                ).fetchone()
                if status == "failed" and report is not None:
                    changed = str(report["read_revision"] or "") != str(report["report_revision"] or "")
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_status = 'failed', read_revision = report_revision,
                            read_at = ?, read_by = ?, read_thread_id = ''
                        WHERE task_id = ?
                        """,
                        (now, FAILED_REPORT_READ_BY, task_id),
                    )
                    if changed:
                        self._event(
                            connection,
                            task_id,
                            "failed_report_auto_read",
                            status="failed",
                            actor_kind="system",
                            actor_label=FAILED_REPORT_READ_BY,
                            reason="failed_reports_are_not_unread",
                        )
                elif (
                    previous is not None
                    and str(previous["status"] or "") == "failed"
                    and status != "failed"
                    and report is not None
                    and str(report["read_by"] or "") == FAILED_REPORT_READ_BY
                ):
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_status = ?, read_revision = '', read_at = NULL,
                            read_by = '', read_thread_id = ''
                        WHERE task_id = ?
                        """,
                        (status, task_id),
                    )
                    self._event(
                        connection,
                        task_id,
                        "failed_report_auto_read_cleared",
                        status=status,
                        actor_kind="system",
                        reason="task_left_failed_status",
                    )
        self._log("info" if status not in {"failed"} else "error", "task-ledger-status", {"taskId": task_id, "status": status})
        return self._task_payload(row) if row else None

    def update_runtime_projection(
        self,
        task_id: str,
        *,
        runtime_state: str,
        connection_state: str,
        process_running: bool,
        heartbeat_at: str | None = None,
        stalled_at: str | None = None,
        status_reason: str = "",
        pid: int | None = None,
        source: str = "codex-state-monitor",
        source_revision: int | None = None,
    ) -> dict[str, Any] | None:
        """Persist the monitor's idempotent runtime projection.

        This method is intentionally separate from every read API.  Repeating
        the same projection performs no write and creates no audit event.
        """
        clean_task_id = str(task_id or "").strip()
        now = self.now()
        with self.connect() as connection:
            current = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if current is None:
                return None
            current_revision = int(current["runtime_source_revision"] or 0)
            incoming_revision = int(source_revision) if source_revision is not None else current_revision
            if source_revision is not None and incoming_revision < current_revision:
                payload = self._task_payload(current)
                self._log(
                    "warning",
                    "task-runtime-state-transition-rejected",
                    {
                        "taskId": clean_task_id,
                        "source": str(source or "codex-state-monitor"),
                        "reason": "stale-source-revision",
                        "currentRevision": current_revision,
                        "incomingRevision": incoming_revision,
                    },
                )
                return payload
            next_pid = int(pid) if pid is not None else current["pid"]
            values = (
                str(runtime_state or ""),
                str(connection_state or ""),
                1 if process_running else 0,
                heartbeat_at,
                stalled_at,
                str(status_reason or ""),
                next_pid,
                incoming_revision,
            )
            previous = (
                str(current["runtime_state"] or ""),
                str(current["connection_state"] or ""),
                int(current["process_running"] or 0),
                current["heartbeat_at"],
                current["stalled_at"],
                str(current["status_reason"] or ""),
                current["pid"],
                current_revision,
            )
            if previous == values:
                return self._task_payload(current)
            connection.execute(
                """
                UPDATE delegated_tasks
                SET runtime_state = ?, connection_state = ?, process_running = ?,
                    heartbeat_at = ?, stalled_at = ?, status_reason = ?, pid = ?,
                    runtime_source_revision = ?,
                    runtime_updated_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (*values, now, now, clean_task_id),
            )
            row = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
        payload = self._task_payload(row) if row else None
        self._log(
            "info",
            "task-runtime-state-transition",
            {
                "taskId": clean_task_id,
                "source": str(source or "codex-state-monitor"),
                "before": {
                    "runtimeState": previous[0],
                    "connectionState": previous[1],
                    "processRunning": bool(previous[2]),
                    "heartbeatAt": previous[3],
                    "stalledAt": previous[4],
                    "statusReason": previous[5],
                    "pid": previous[6],
                    "sourceRevision": previous[7],
                },
                "after": {
                    "runtimeState": values[0],
                    "connectionState": values[1],
                    "processRunning": bool(values[2]),
                    "heartbeatAt": values[3],
                    "stalledAt": values[4],
                    "statusReason": values[5],
                    "pid": values[6],
                    "sourceRevision": values[7],
                },
            },
        )
        return payload

    def apply_run_projection(
        self,
        project: str,
        run: dict[str, Any],
        *,
        source: str = "codex-state-monitor",
    ) -> dict[str, Any] | None:
        """Atomically project one revisioned agent run into Canvas state.

        The project ``powan.db`` keeps execution observations.  This single
        transaction is the only bridge from that raw state into the Canvas
        canonical projection in ``task_ledger.db``.  A stale monitor snapshot
        therefore cannot put a completed task back into a running state.
        """
        run_id = run.get("id")
        if run_id is None:
            return None
        clean_project = str(project or "").strip()
        clean_source = str(source or "codex-state-monitor")
        run_status = str(run.get("status") or "").strip()
        mapped_status = {
            "starting": "running",
            "running": "running",
            "retrying": "running",
            "recovery": "running",
            "finalizing": "running",
            "stalled": "stalled",
            "completed": "completed_unreviewed",
            "failed": "failed",
            "cancelled": "cancelled",
        }.get(run_status)
        if not mapped_status:
            return self.find_by_run(clean_project, int(run_id))
        runtime = run.get("runtime") if isinstance(run.get("runtime"), dict) else {}
        incoming_revision = int(run.get("stateRevision") or run.get("revision") or 0)
        now = self.now()
        rejected_reason = ""
        before_payload: dict[str, Any] | None = None
        after_payload: dict[str, Any] | None = None
        status_changed = False
        semantic_changed = False
        with self.connect() as connection:
            current = connection.execute(
                "SELECT * FROM delegated_tasks WHERE project = ? AND agent_run_id = ?",
                (clean_project, int(run_id)),
            ).fetchone()
            if current is None:
                return None
            before_payload = self._task_payload(current)
            current_revision = int(current["runtime_source_revision"] or 0)
            if incoming_revision < current_revision or (incoming_revision == 0 and current_revision > 0):
                rejected_reason = "stale-source-revision"
            elif (
                str(current["status"] or "") in {"completed_unreviewed", "failed", "cancelled", "accepted", "returned"}
                and mapped_status in {"running", "stalled"}
            ):
                rejected_reason = "terminal-task-cannot-return-to-active"
            if rejected_reason:
                after_payload = before_payload
            else:
                if (
                    run_status == "completed"
                    and bool(run.get("earlyCompleted"))
                    and str(run.get("earlyCompleteReason") or "") == "command_children_accepted"
                ):
                    # The parent only acknowledged delegation.  Its linked task
                    # stays active while the child-return continuation runs.
                    mapped_status = str(current["status"] or "running")
                elif str(current["status"] or "") in {"accepted", "returned"} and mapped_status == "completed_unreviewed":
                    mapped_status = str(current["status"] or mapped_status)
                terminal_run = run_status in {"completed", "failed", "cancelled"}
                connection_state = (
                    "stopped"
                    if terminal_run
                    else str(run.get("connectionState") or "").strip()
                )
                process_running = (
                    bool(run.get("processRunning"))
                    if "processRunning" in run
                    else bool(current["process_running"] or (run_status in {"running", "stalled"} and run.get("pid")))
                )
                if run_status in {"completed", "failed", "cancelled"}:
                    process_running = False
                if not connection_state:
                    if run_status in {"running", "stalled"}:
                        if "live" in run:
                            connection_state = "connected" if bool(run.get("live")) else "disconnected"
                        else:
                            connection_state = str(current["connection_state"] or "connected")
                    else:
                        connection_state = "stopped"
                # Raw terminal status is authoritative.  A stale nested
                # runtime payload from the last heartbeat must never make a
                # completed run appear active on Canvas.
                runtime_state = (
                    run_status
                    if terminal_run
                    else str(run.get("runtimeState") or runtime.get("runtimeState") or run_status or mapped_status)
                )
                next_error = str(run.get("errorText") or "") if mapped_status in {"failed", "cancelled"} else ""
                next_reason = str(run.get("statusReason") or next_error or "")
                next_pid = int(run["pid"]) if run.get("pid") is not None else current["pid"]
                next_heartbeat = str(run.get("heartbeatAt") or runtime.get("heartbeatAt") or "") or None
                next_stalled = str(run.get("stalledAt") or "") or None
                next_completed = (
                    current["completed_at"] or now
                    if mapped_status in {"completed_unreviewed", "failed", "cancelled", "accepted", "returned"}
                    else None
                )
                previous_values = (
                    str(current["status"] or ""),
                    str(current["error_text"] or ""),
                    current["pid"],
                    str(current["runtime_state"] or ""),
                    str(current["connection_state"] or ""),
                    int(current["process_running"] or 0),
                    current["heartbeat_at"],
                    current["stalled_at"],
                    str(current["status_reason"] or ""),
                    current_revision,
                )
                next_values = (
                    mapped_status,
                    next_error,
                    next_pid,
                    runtime_state,
                    connection_state,
                    1 if process_running else 0,
                    next_heartbeat,
                    next_stalled,
                    next_reason,
                    incoming_revision,
                )
                if incoming_revision == current_revision and incoming_revision > 0 and previous_values != next_values:
                    rejected_reason = "same-revision-conflict"
                    after_payload = before_payload
                elif previous_values == next_values:
                    after_payload = before_payload
                else:
                    status_changed = previous_values[0] != mapped_status
                    semantic_changed = previous_values[:6] != next_values[:6] or previous_values[7:] != next_values[7:]
                    cursor = connection.execute(
                        """
                        UPDATE delegated_tasks
                        SET status = ?, error_text = ?, pid = ?, runtime_state = ?,
                            connection_state = ?, process_running = ?, heartbeat_at = ?,
                            stalled_at = ?, status_reason = ?, runtime_source_revision = ?,
                            completed_at = ?, runtime_updated_at = ?, updated_at = ?
                        WHERE task_id = ? AND runtime_source_revision = ?
                        """,
                        (
                            *next_values,
                            next_completed,
                            now,
                            now,
                            str(current["task_id"]),
                            current_revision,
                        ),
                    )
                    refreshed = connection.execute(
                        "SELECT * FROM delegated_tasks WHERE task_id = ?",
                        (str(current["task_id"]),),
                    ).fetchone()
                    if int(cursor.rowcount or 0) != 1:
                        rejected_reason = "task-ledger-cas-conflict"
                        after_payload = self._task_payload(refreshed) if refreshed else before_payload
                    elif refreshed is None or int(refreshed["runtime_source_revision"] or 0) != incoming_revision:
                        rejected_reason = "task-ledger-cas-conflict"
                        after_payload = self._task_payload(refreshed) if refreshed else before_payload
                    else:
                        after_payload = self._task_payload(refreshed)
                        if status_changed:
                            self._event(
                                connection,
                                str(current["task_id"]),
                                "run_state_projected",
                                status=mapped_status,
                                reason=clean_source,
                                payload={
                                    "agentRunId": int(run_id),
                                    "sourceRevision": incoming_revision,
                                    "previousStatus": previous_values[0],
                                },
                            )
                        report = connection.execute(
                            """
                            SELECT report_revision, read_revision, read_by
                            FROM delegated_task_reports WHERE task_id = ?
                            """,
                            (str(current["task_id"]),),
                        ).fetchone()
                        if status_changed and mapped_status == "failed" and report is not None:
                            changed = str(report["read_revision"] or "") != str(report["report_revision"] or "")
                            connection.execute(
                                """
                                UPDATE delegated_task_reports
                                SET report_status = 'failed', read_revision = report_revision,
                                    read_at = ?, read_by = ?, read_thread_id = ''
                                WHERE task_id = ?
                                """,
                                (now, FAILED_REPORT_READ_BY, str(current["task_id"])),
                            )
                            if changed:
                                self._event(
                                    connection,
                                    str(current["task_id"]),
                                    "failed_report_auto_read",
                                    status="failed",
                                    actor_kind="system",
                                    actor_label=FAILED_REPORT_READ_BY,
                                    reason="failed_reports_are_not_unread",
                                )
                        elif (
                            status_changed
                            and previous_values[0] == "failed"
                            and mapped_status != "failed"
                            and report is not None
                            and str(report["read_by"] or "") == FAILED_REPORT_READ_BY
                        ):
                            connection.execute(
                                """
                                UPDATE delegated_task_reports
                                SET report_status = ?, read_revision = '', read_at = NULL,
                                    read_by = '', read_thread_id = ''
                                WHERE task_id = ?
                                """,
                                (mapped_status, str(current["task_id"])),
                            )
        log_payload = {
            "taskId": str((before_payload or {}).get("taskId") or ""),
            "runId": int(run_id),
            "source": clean_source,
            "sourceRevision": incoming_revision,
            "before": {
                "status": (before_payload or {}).get("status"),
                "runtimeState": (before_payload or {}).get("runtimeState"),
                "connectionState": (before_payload or {}).get("connectionState"),
                "processRunning": (before_payload or {}).get("processRunning"),
                "pid": (before_payload or {}).get("pid"),
                "sourceRevision": (before_payload or {}).get("runtimeSourceRevision"),
            },
            "after": {
                "status": (after_payload or {}).get("status"),
                "runtimeState": (after_payload or {}).get("runtimeState"),
                "connectionState": (after_payload or {}).get("connectionState"),
                "processRunning": (after_payload or {}).get("processRunning"),
                "pid": (after_payload or {}).get("pid"),
                "sourceRevision": (after_payload or {}).get("runtimeSourceRevision"),
            },
        }
        if rejected_reason:
            self._log("warning", "task-run-projection-rejected", {**log_payload, "reason": rejected_reason})
        elif semantic_changed or status_changed:
            self._log("info", "task-run-projection-applied", log_payload)
        else:
            self._log("debug", "task-run-projection-idempotent", log_payload)
        return after_payload

    def apply_task_state_observation(
        self,
        task_id: str,
        *,
        source: str,
        expected_revision: int | None,
        task_status: str,
        runtime_state: str,
        connection_state: str,
        process_running: bool,
        pid: int | None = None,
        heartbeat_at: str | None = None,
        stalled_at: str | None = None,
        status_reason: str = "",
        error_text: str = "",
    ) -> dict[str, Any]:
        """Commit a task-only Codex observation through one revisioned CAS.

        This is reserved for pre-run/orphan states where no project agent_run
        row exists.  Runtime monitors call the application coordinator, which
        is the sole caller of this persistence boundary.
        """
        clean_task_id = str(task_id or "").strip()
        clean_source = str(source or "codex-state-coordinator").strip()
        clean_status = str(task_status or "").strip()
        if not clean_task_id:
            raise ValueError("task_id is required")
        if clean_status not in TASK_STATUSES:
            raise ValueError(f"invalid task status: {clean_status}")
        now = self.now()
        before_payload: dict[str, Any] | None = None
        after_payload: dict[str, Any] | None = None
        reason = "applied"
        applied = False
        with self.connect() as connection:
            current = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if current is None:
                return {
                    "applied": False,
                    "reason": "task-not-found",
                    "revision": None,
                    "before": None,
                    "after": None,
                    "task": None,
                }
            before_payload = self._task_payload(current)
            current_revision = int(current["runtime_source_revision"] or 0)
            if expected_revision is not None and int(expected_revision) != current_revision:
                reason = "revision-conflict"
                after_payload = before_payload
            elif (
                str(current["status"] or "") in {"completed_unreviewed", "failed", "cancelled", "accepted", "returned"}
                and clean_status in {"queued", "running", "stalled"}
            ):
                reason = "terminal-task-cannot-return-to-active"
                after_payload = before_payload
            else:
                next_revision = current_revision + 1
                next_pid = int(pid) if pid is not None else current["pid"]
                completed_at = (
                    current["completed_at"] or now
                    if clean_status in {"completed_unreviewed", "failed", "cancelled", "accepted", "returned"}
                    else None
                )
                cursor = connection.execute(
                    """
                    UPDATE delegated_tasks
                    SET status = ?, error_text = ?, pid = ?, runtime_state = ?,
                        connection_state = ?, process_running = ?, heartbeat_at = ?,
                        stalled_at = ?, status_reason = ?, runtime_source_revision = ?,
                        completed_at = ?, runtime_updated_at = ?, updated_at = ?
                    WHERE task_id = ? AND runtime_source_revision = ?
                    """,
                    (
                        clean_status,
                        str(error_text or "") if clean_status in {"failed", "cancelled"} else "",
                        next_pid,
                        str(runtime_state or clean_status),
                        str(connection_state or ""),
                        1 if process_running else 0,
                        heartbeat_at,
                        stalled_at,
                        str(status_reason or ""),
                        next_revision,
                        completed_at,
                        now,
                        now,
                        clean_task_id,
                        current_revision,
                    ),
                )
                refreshed = connection.execute(
                    "SELECT * FROM delegated_tasks WHERE task_id = ?",
                    (clean_task_id,),
                ).fetchone()
                if int(cursor.rowcount or 0) != 1:
                    reason = "task-ledger-cas-conflict"
                    after_payload = self._task_payload(refreshed) if refreshed else before_payload
                else:
                    applied = True
                    after_payload = self._task_payload(refreshed) if refreshed else before_payload
                    if str(current["status"] or "") != clean_status:
                        self._event(
                            connection,
                            clean_task_id,
                            "task_state_observed",
                            status=clean_status,
                            reason=clean_source,
                            payload={"sourceRevision": next_revision},
                        )
        result = {
            "applied": applied,
            "reason": reason,
            "revision": (after_payload or {}).get("runtimeSourceRevision"),
            "before": before_payload,
            "after": after_payload,
            "task": after_payload,
        }
        self._log(
            "info" if applied else "warning",
            "task-only-state-observation-applied" if applied else "task-only-state-observation-rejected",
            {
                "taskId": clean_task_id,
                "source": clean_source,
                "reason": reason,
                "revision": result["revision"],
                "before": {
                    "status": (before_payload or {}).get("status"),
                    "runtimeState": (before_payload or {}).get("runtimeState"),
                    "connectionState": (before_payload or {}).get("connectionState"),
                    "processRunning": (before_payload or {}).get("processRunning"),
                    "pid": (before_payload or {}).get("pid"),
                },
                "after": {
                    "status": (after_payload or {}).get("status"),
                    "runtimeState": (after_payload or {}).get("runtimeState"),
                    "connectionState": (after_payload or {}).get("connectionState"),
                    "processRunning": (after_payload or {}).get("processRunning"),
                    "pid": (after_payload or {}).get("pid"),
                },
            },
        )
        return result

    def update_from_run(
        self,
        project: str,
        run: dict[str, Any],
        *,
        source: str = "legacy-run-projection",
    ) -> dict[str, Any] | None:
        return self.apply_run_projection(project, run, source=source)

    def set_user_achievement(
        self,
        task_id: str,
        *,
        achieved: bool,
        actor_label: str,
        actor_thread_id: str = "",
    ) -> tuple[dict[str, Any] | None, bool]:
        clean_task_id = str(task_id or "").strip()
        now = self.now()
        with self.connect() as connection:
            task = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if task is None:
                return None, False
            report = connection.execute(
                "SELECT report_revision FROM delegated_task_reports WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
            if achieved and report is None:
                raise ValueError("A final report is required before user achievement can be checked")
            if achieved and str(task["status"] or "") not in USER_ACHIEVEMENT_ELIGIBLE_STATUSES:
                raise ValueError("Only completed or Codex-accepted tasks can be user-achieved")
            report_revision = str(report["report_revision"] or "") if report is not None else ""
            already_achieved = bool(task["user_achieved"])
            same_revision = str(task["user_achieved_report_revision"] or "") == report_revision
            if (achieved and already_achieved and same_revision) or (not achieved and not already_achieved):
                return self._task_payload(task), False
            if achieved:
                archive_due_at = self._archive_due_at(now)
                connection.execute(
                    """
                    UPDATE delegated_tasks
                    SET user_achieved = 1, user_achieved_at = ?, user_achieved_by = ?,
                        user_achieved_thread_id = ?, user_achieved_report_revision = ?,
                        archive_due_at = ?, restored_at = NULL, updated_at = ?
                    WHERE task_id = ?
                    """,
                    (now, actor_label, actor_thread_id, report_revision, archive_due_at, now, clean_task_id),
                )
            else:
                connection.execute(
                    """
                    UPDATE delegated_tasks
                    SET user_achieved = 0, user_achieved_at = NULL,
                        user_achieved_by = '', user_achieved_thread_id = '',
                        user_achieved_report_revision = '', archive_due_at = NULL,
                        updated_at = ?
                    WHERE task_id = ?
                    """,
                    (now, clean_task_id),
                )
            self._event(
                connection,
                clean_task_id,
                "user_achievement_set" if achieved else "user_achievement_cleared",
                actor_kind="user",
                actor_label=actor_label,
                actor_thread_id=actor_thread_id,
                reason="manual",
                payload={
                    "achieved": bool(achieved),
                    "reportRevision": report_revision,
                    "archiveDueAt": archive_due_at if achieved else None,
                },
            )
            row = connection.execute(
                "SELECT * FROM delegated_tasks WHERE task_id = ?",
                (clean_task_id,),
            ).fetchone()
        return (self._task_payload(row) if row else None), True

    def record_decision(
        self,
        task_id: str,
        *,
        accepted: bool,
        decision_by: str,
        decision_thread_id: str,
        reason: str,
    ) -> dict[str, Any] | None:
        now = self.now()
        status = "accepted" if accepted else "returned"
        decision = "achieved" if accepted else "unmet"
        with self.connect() as connection:
            before = connection.execute(
                """
                SELECT status, user_achieved, user_achieved_report_revision
                FROM delegated_tasks
                WHERE task_id = ?
                """,
                (task_id,),
            ).fetchone()
            connection.execute(
                """
                UPDATE delegated_tasks
                SET status = ?, decision = ?, decision_by = ?, decision_thread_id = ?,
                    decision_reason = ?, decided_at = ?, completed_at = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (status, decision, decision_by, decision_thread_id, reason, now, now, now, task_id),
            )
            if not accepted and before is not None and bool(before["user_achieved"]):
                connection.execute(
                    """
                    UPDATE delegated_tasks
                    SET user_achieved = 0, user_achieved_at = NULL,
                        user_achieved_by = '', user_achieved_thread_id = '',
                        user_achieved_report_revision = '', archive_due_at = NULL
                    WHERE task_id = ?
                    """,
                    (task_id,),
                )
                self._event(
                    connection,
                    task_id,
                    "user_achievement_cleared",
                    actor_kind="system",
                    reason="task_returned",
                    payload={
                        "previousReportRevision": str(before["user_achieved_report_revision"] or ""),
                    },
                )
            if not accepted and before is not None and str(before["status"] or "") == "failed":
                automatic_report = connection.execute(
                    """
                    SELECT read_by
                    FROM delegated_task_reports
                    WHERE task_id = ?
                    """,
                    (task_id,),
                ).fetchone()
                if automatic_report is not None and str(automatic_report["read_by"] or "") == FAILED_REPORT_READ_BY:
                    connection.execute(
                        """
                        UPDATE delegated_task_reports
                        SET report_status = 'returned', read_revision = '', read_at = NULL,
                            read_by = '', read_thread_id = ''
                        WHERE task_id = ?
                        """,
                        (task_id,),
                    )
                    self._event(
                        connection,
                        task_id,
                        "failed_report_auto_read_cleared",
                        status="returned",
                        actor_kind="system",
                        reason="task_returned",
                    )
            row = connection.execute("SELECT * FROM delegated_tasks WHERE task_id = ?", (task_id,)).fetchone()
            if row:
                self._event(
                    connection,
                    task_id,
                    "accepted" if accepted else "returned",
                    status=status,
                    actor_kind="reviewer",
                    actor_label=decision_by,
                    actor_thread_id=decision_thread_id,
                    reason=reason,
                )
        return self._task_payload(row) if row else None

    def event_count(self, task_id: str) -> int:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM delegated_task_events WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return int(row["count"] if row else 0)

    def events(self, task_id: str, *, limit: int = 200) -> list[dict[str, Any]]:
        safe_limit = max(1, min(int(limit or 200), 1000))
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT *
                FROM (
                  SELECT * FROM delegated_task_events
                  WHERE task_id = ?
                  ORDER BY id DESC
                  LIMIT ?
                )
                ORDER BY id
                """,
                (task_id, safe_limit),
            ).fetchall()
        events: list[dict[str, Any]] = []
        for row in rows:
            try:
                payload = json.loads(row["payload_json"] or "{}")
            except (TypeError, json.JSONDecodeError):
                payload = {}
            events.append(
                {
                    "id": int(row["id"]),
                    "taskId": row["task_id"],
                    "eventType": row["event_type"],
                    "status": row["status"],
                    "actorKind": row["actor_kind"],
                    "actorLabel": row["actor_label"],
                    "actorThreadId": row["actor_thread_id"],
                    "reason": row["reason"],
                    "payload": payload,
                    "createdAt": row["created_at"],
                }
            )
        return events

    def related_tasks(self, task_id: str) -> list[dict[str, Any]]:
        task = self.get_task(task_id)
        if task is None:
            return []
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM delegated_tasks
                WHERE task_id = ? OR parent_task_id = ? OR task_id = ?
                ORDER BY created_at, task_id
                """,
                (task.get("parentTaskId") or "", task_id, task_id),
            ).fetchall()
        unique: dict[str, dict[str, Any]] = {}
        for row in rows:
            payload = self._task_payload(row)
            unique[payload["taskId"]] = payload
        return list(unique.values())

    @staticmethod
    def _fork_batch_key(batch_id: str) -> str:
        return f"fork_batch:{str(batch_id or '').strip()}"

    @staticmethod
    def _fork_batch_idempotency_key(idempotency_key: str) -> str:
        digest = hashlib.sha256(str(idempotency_key or "").strip().encode("utf-8")).hexdigest()
        return f"fork_batch_idempotency:{digest}"

    @staticmethod
    def _decode_meta_record(value: str) -> dict[str, Any]:
        try:
            payload = json.loads(value or "{}")
        except (TypeError, json.JSONDecodeError):
            return {}
        return payload if isinstance(payload, dict) else {}

    def get_fork_batch(self, batch_id: str) -> dict[str, Any] | None:
        clean_batch_id = str(batch_id or "").strip()
        if not clean_batch_id:
            return None
        with self.connect() as connection:
            row = connection.execute(
                "SELECT value FROM task_ledger_meta WHERE key = ?",
                (self._fork_batch_key(clean_batch_id),),
            ).fetchone()
        if row is None:
            return None
        record = self._decode_meta_record(str(row["value"] or ""))
        return record or None

    def reserve_fork_batch(
        self,
        *,
        batch_id: str,
        idempotency_key: str,
        request_hash: str,
    ) -> dict[str, Any]:
        clean_batch_id = str(batch_id or "").strip()
        clean_idempotency_key = str(idempotency_key or "").strip()
        clean_request_hash = str(request_hash or "").strip()
        if not clean_batch_id or not clean_request_hash:
            raise ValueError("batch_id and request_hash are required")
        now = self.now()
        record = {
            "batchId": clean_batch_id,
            "status": "running",
            "requestHash": clean_request_hash,
            "idempotencyKeyHash": (
                hashlib.sha256(clean_idempotency_key.encode("utf-8")).hexdigest()
                if clean_idempotency_key
                else ""
            ),
            "createdAt": now,
            "updatedAt": now,
            "response": None,
        }
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            if clean_idempotency_key:
                idempotency_row = connection.execute(
                    "SELECT value FROM task_ledger_meta WHERE key = ?",
                    (self._fork_batch_idempotency_key(clean_idempotency_key),),
                ).fetchone()
                if idempotency_row is not None:
                    existing_batch_id = str(idempotency_row["value"] or "").strip()
                    existing_row = connection.execute(
                        "SELECT value FROM task_ledger_meta WHERE key = ?",
                        (self._fork_batch_key(existing_batch_id),),
                    ).fetchone()
                    existing = self._decode_meta_record(str(existing_row["value"] or "")) if existing_row else {}
                    return {
                        "created": False,
                        "requestMismatch": bool(existing and existing.get("requestHash") != clean_request_hash),
                        "record": existing,
                    }
            connection.execute(
                "INSERT INTO task_ledger_meta(key, value) VALUES (?, ?)",
                (
                    self._fork_batch_key(clean_batch_id),
                    json.dumps(record, ensure_ascii=False, separators=(",", ":")),
                ),
            )
            if clean_idempotency_key:
                connection.execute(
                    "INSERT INTO task_ledger_meta(key, value) VALUES (?, ?)",
                    (self._fork_batch_idempotency_key(clean_idempotency_key), clean_batch_id),
                )
        return {"created": True, "requestMismatch": False, "record": record}

    def complete_fork_batch(
        self,
        batch_id: str,
        *,
        status: str,
        response: dict[str, Any],
    ) -> dict[str, Any]:
        clean_batch_id = str(batch_id or "").strip()
        if not clean_batch_id:
            raise ValueError("batch_id is required")
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT value FROM task_ledger_meta WHERE key = ?",
                (self._fork_batch_key(clean_batch_id),),
            ).fetchone()
            if row is None:
                raise KeyError(clean_batch_id)
            record = self._decode_meta_record(str(row["value"] or ""))
            record["status"] = str(status or "completed")
            record["updatedAt"] = self.now()
            record["response"] = response
            connection.execute(
                "UPDATE task_ledger_meta SET value = ? WHERE key = ?",
                (
                    json.dumps(record, ensure_ascii=False, separators=(",", ":")),
                    self._fork_batch_key(clean_batch_id),
                ),
            )
        return record
