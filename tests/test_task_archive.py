from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

import app as abc_app
from task_ledger import TaskLedger
from world_archive import archive_world, reevaluate_pending_archives


JST = timezone(timedelta(hours=9))


class Clock:
    def __init__(self, value: datetime) -> None:
        self.value = value

    def __call__(self) -> datetime:
        return self.value


def completed_task(ledger: TaskLedger, task_id: str = "") -> dict:
    task = ledger.create_task(
        task_id=task_id or None,
        project="archive-test",
        document_name="project.powan",
        agent_id="node-root",
        agent_name="担当",
        instruction="検証する",
        status="completed_unreviewed",
    )
    ledger.sync_report(
        task["taskId"],
        report_text="完了報告",
        error_text="",
        report_status="completed_unreviewed",
        completed_at=task["updatedAt"],
    )
    return ledger.get_task(task["taskId"])


def test_achievement_waits_24_hours_and_archives_at_boundary(tmp_path: Path) -> None:
    clock = Clock(datetime(2026, 7, 13, 9, 0, tzinfo=JST))
    ledger = TaskLedger(tmp_path / "ledger.db", now_provider=clock)
    task = completed_task(ledger)

    achieved, changed = ledger.set_user_achievement(
        task["taskId"], achieved=True, actor_label="ユーザー"
    )
    assert changed is True
    assert achieved["archivedAt"] is None
    assert achieved["archiveDueAt"] == "2026-07-14T09:00:00.000+09:00"

    assert ledger.archive_due_tasks(now="2026-07-14T08:59:00.000+09:00") == []
    assert ledger.get_task(task["taskId"])["archivedAt"] is None

    archived = ledger.archive_due_tasks(now="2026-07-14T09:00:00.000+09:00")
    assert [item["taskId"] for item in archived] == [task["taskId"]]
    assert ledger.archive_due_tasks(now="2026-07-14T09:00:00.000+09:00") == []
    assert "task_auto_archived" in [event["eventType"] for event in ledger.events(task["taskId"])]


def test_clear_cancels_schedule_and_off_disables_automation(tmp_path: Path) -> None:
    clock = Clock(datetime(2026, 7, 13, 9, 0, tzinfo=JST))
    ledger = TaskLedger(tmp_path / "ledger.db", now_provider=clock)
    task = completed_task(ledger)
    ledger.set_user_achievement(task["taskId"], achieved=True, actor_label="ユーザー")
    cleared, changed = ledger.set_user_achievement(
        task["taskId"], achieved=False, actor_label="ユーザー"
    )
    assert changed is True
    assert cleared["archiveDueAt"] is None
    assert ledger.archive_due_tasks(now="2026-08-01T00:00:00.000+09:00") == []

    ledger.set_archive_delay(-1, actor_label="ユーザー")
    ledger.set_user_achievement(task["taskId"], achieved=True, actor_label="ユーザー")
    assert ledger.get_task(task["taskId"])["archiveDueAt"] is None
    assert ledger.archive_due_tasks(now="2027-01-01T00:00:00.000+09:00") == []


def test_restart_catch_up_restore_and_rearchive(tmp_path: Path) -> None:
    clock = Clock(datetime(2026, 7, 13, 9, 0, tzinfo=JST))
    path = tmp_path / "ledger.db"
    ledger = TaskLedger(path, now_provider=clock)
    task = completed_task(ledger)
    ledger.set_user_achievement(task["taskId"], achieved=True, actor_label="ユーザー")

    restarted_clock = Clock(datetime(2026, 7, 15, 9, 0, tzinfo=JST))
    restarted = TaskLedger(path, now_provider=restarted_clock)
    assert [item["taskId"] for item in restarted.archive_due_tasks()] == [task["taskId"]]

    restored, changed = restarted.restore_task(task["taskId"], actor_label="ユーザー")
    assert changed is True
    assert restored["userAchieved"] is True
    assert restored["archivedAt"] is None
    assert restored["archiveDueAt"] == "2026-07-16T09:00:00.000+09:00"
    assert restarted.archive_due_tasks(now="2026-07-16T08:59:59.999+09:00") == []
    assert [item["taskId"] for item in restarted.archive_due_tasks(
        now="2026-07-16T09:00:00.000+09:00"
    )] == [task["taskId"]]


@pytest.mark.parametrize(
    ("count", "expected_pages"),
    [(100, 1), (101, 2), (200, 2), (201, 3)],
)
def test_archive_pagination_has_no_duplicates_or_gaps(
    tmp_path: Path, count: int, expected_pages: int
) -> None:
    ledger = TaskLedger(tmp_path / f"ledger-{count}.db")
    now = ledger.now()
    connection = ledger.connect()
    try:
        connection.executemany(
            """
            INSERT INTO delegated_tasks(
              task_id, project, document_name, agent_id, agent_name,
              instruction_text, status, user_achieved, user_achieved_at,
              archived_at, archived_by, created_at, updated_at
            ) VALUES (?, ?, 'project.powan', ?, ?, ?, 'accepted', 1, ?, ?, '自動アーカイブ', ?, ?)
            """,
            [
                (
                    f"task-{index:04d}",
                    "archive-test" if index % 2 == 0 else "other-project",
                    f"node-{index % 3}",
                    f"担当{index % 3}",
                    f"指示 {index}",
                    now,
                    f"2026-07-13T{index // 60:02d}:{index % 60:02d}:00.000+09:00",
                    now,
                    now,
                )
                for index in range(count)
            ],
        )
        connection.commit()
    finally:
        connection.close()

    seen: list[str] = []
    for page_number in range(1, expected_pages + 1):
        result = ledger.task_page(
            archive_view="archive",
            limit=100,
            offset=(page_number - 1) * 100,
        )
        assert result["total"] == count
        assert result["pageCount"] == expected_pages
        seen.extend(task["taskId"] for task in result["tasks"])
    assert len(seen) == count
    assert len(set(seen)) == count

    filtered = ledger.task_page(
        archive_view="archive",
        project="archive-test",
        agent_id="node-0",
        query="指示",
        limit=100,
    )
    assert all(task["project"] == "archive-test" for task in filtered["tasks"])
    assert all(task["agentId"] == "node-0" for task in filtered["tasks"])


class FakeStore:
    def __init__(self) -> None:
        self.document = {
            "nodes": [
                {"id": "node-root", "title": "root", "parent": None, "children": []},
            ]
        }

    def load_document(self, _project: str, _file: str) -> dict:
        return self.document

    def save_document(self, _project: str, _file: str, document: dict, **_kwargs) -> None:
        self.document = document

    def list_running_agent_runs(self, _project: str, _file: str) -> list[dict]:
        return []


def test_world_stays_visible_while_same_powan_has_unachieved_task(tmp_path: Path) -> None:
    ledger = TaskLedger(tmp_path / "ledger.db")
    first = completed_task(ledger, "task-first")
    second = completed_task(ledger, "task-second")
    ledger.set_user_achievement(first["taskId"], achieved=True, actor_label="ユーザー")
    first, _ = ledger.archive_task(first["taskId"], actor_label="自動", automatic=True)
    store = FakeStore()

    pending = archive_world(
        store,
        ledger,
        "archive-test",
        "project.powan",
        "node-root",
        actor_label="自動",
        trigger_task=first,
        automatic=True,
    )
    assert pending["status"] == "pending"
    assert store.document["nodes"][0].get("archived") is not True
    assert second["taskId"] in pending["blockingTaskIds"]

    ledger.set_user_achievement(second["taskId"], achieved=True, actor_label="ユーザー")
    ledger.archive_task(second["taskId"], actor_label="自動", automatic=True)
    result = reevaluate_pending_archives(store, ledger, "archive-test", "project.powan")
    assert result[-1]["status"] == "archived"
    assert store.document["nodes"][0]["archived"] is True


def test_management_api_uses_same_core_and_pages_archives(tmp_path: Path) -> None:
    clock = Clock(datetime(2026, 7, 13, 9, 0, tzinfo=JST))
    ledger = TaskLedger(tmp_path / "ledger.db", now_provider=clock)
    task = completed_task(ledger)
    client = TestClient(abc_app.app)
    with patch.object(abc_app, "TASK_LEDGER", ledger):
        achieved = client.post(
            f"/api/management/v1/tasks/{task['taskId']}/user-achievement",
            json={"achieved": True, "actorLabel": "Canvasユーザー"},
        )
        assert achieved.status_code == 200
        assert achieved.json()["task"]["archiveDueAt"] == "2026-07-14T09:00:00.000+09:00"
        assert achieved.json()["archive"]["status"] == "scheduled"

        settings = client.post(
            "/api/management/v1/task-archive-settings",
            json={"delaySeconds": 21600, "actorLabel": "Canvasユーザー"},
        )
        assert settings.status_code == 200
        assert settings.json()["settings"]["delaySeconds"] == 21600

        clock.value = datetime(2026, 7, 13, 15, 0, tzinfo=JST)
        # Due work is performed by startup/watchdog maintenance, not by the
        # GET endpoint.  Reads must stay side-effect free.
        catch_up = abc_app.process_due_task_archives(source="test")
        assert catch_up["taskIds"] == [task["taskId"]]
        archived = client.get(
            "/api/management/v1/tasks",
            params={"status": "all", "view": "archive", "limit": 100, "page": 1},
        )
        assert archived.status_code == 200
        payload = archived.json()
        assert payload["archiveView"] == "archive"
        assert payload["total"] == 1
        assert payload["page"] == 1
        assert payload["pageCount"] == 1

        restored = client.post(
            f"/api/management/v1/tasks/{task['taskId']}/restore",
            json={"actorLabel": "Canvasユーザー"},
        )
        assert restored.status_code == 200
        assert restored.json()["task"]["userAchieved"] is True
        assert restored.json()["task"]["archivedAt"] is None
