from __future__ import annotations

import argparse
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import abc_agent_tool
import app
import project_scaffold
from canvas_tabs import CanvasTabRegistry
from codex_bridge import CodexThreadForkResult
from fastapi import HTTPException
from managed_file_ops import ManagedFileOps
from powan_store import PowanStore
from task_ledger import TaskLedger


class ForkBatchApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.project = "fork-batch-test"
        self.file = app.DEFAULT_FILE
        self.store = PowanStore(
            self.root / "powan_work",
            app.DEFAULT_FILE,
            app.blank_document,
            lambda *_args, **_kwargs: None,
        )
        self.store.on_conversation_message = app.publish_conversation_message
        self.file_ops = ManagedFileOps(
            allowed_roots=[self.root],
            log_path=self.root / "managed_file_ops.jsonl",
        )
        self.task_ledger_path = self.root / "data" / "task_ledger.db"
        self.task_ledger = TaskLedger(self.task_ledger_path)

        def isolated_scaffold(root: Path, mode: str) -> list[Path]:
            return project_scaffold.ensure_project_scaffold(root, mode, self.file_ops)

        def fake_sync(project: str) -> Path:
            workspace = self.root / "agent_workspaces" / project
            workspace.mkdir(parents=True, exist_ok=True)
            return workspace

        self.patchers = [
            patch.object(app, "STORE", self.store),
            patch.object(app, "TASK_LEDGER", self.task_ledger),
            patch.object(app, "CANVAS_TABS", CanvasTabRegistry()),
            patch.object(app, "TASK_LEDGER_LAST_BACKFILL", 0.0),
            patch.object(app, "SETTING_ROOT", self.root / "setting"),
            patch.object(app, "SETTINGS_PATH", self.root / "setting" / "settings.json"),
            patch.object(app, "DEFAULT_SOUND_ROOT", self.root / "setting" / "sound"),
            patch.object(app, "CODEX_WORKSPACE_ROOT", self.root / "powan_workspaces"),
            patch.object(app, "AGENT_CODEX_WORKSPACE_ROOT", self.root / "agent_workspaces"),
            patch.object(app, "FILE_OPS", self.file_ops),
            patch.object(app, "sync_codex_workspace", fake_sync),
            patch("powan_store.ensure_project_scaffold", isolated_scaffold),
            patch.object(app, "schedule_pending_codex_drain", lambda *_args, **_kwargs: None),
            patch.object(app, "fanout_powan_conversation_text_to_discord", lambda **_kwargs: None),
        ]
        for patcher in self.patchers:
            patcher.start()

        document = app.blank_document()
        document["mode"] = "agent"
        document["nodes"][0]["title"] = "root agent"
        document["nodes"][0]["role"] = "root"
        self.root_id = str(document["nodes"][0]["id"])
        self.store.save_document(self.project, self.file, document, write_export=True)

    def tearDown(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp_dir.cleanup()

    @staticmethod
    def fork_result(source_thread_id: str, number: int, duration_ms: int = 150) -> CodexThreadForkResult:
        return CodexThreadForkResult(
            thread_id=f"forked-thread-{number}",
            source_thread_id=source_thread_id,
            returncode=0,
            stdout="",
            stderr="",
            duration_ms=duration_ms,
            command=["codex", "app-server"],
        )

    def test_three_children_fork_in_parallel_arrange_once_and_replay_idempotently(self) -> None:
        lock = threading.Lock()
        starts: list[float] = []
        counter = 0

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            nonlocal counter
            with lock:
                counter += 1
                number = counter
                starts.append(time.monotonic())
            time.sleep(0.15)
            return self.fork_result(str(kwargs["source_thread_id"]), number)

        request = app.ManagementForkBatchRequest(
            project=self.project,
            file=self.file,
            sourceThreadId="source-thread",
            idempotencyKey="parallel-three",
            maxConcurrency=3,
            agents=[
                app.ManagementForkBatchItem(title="child A"),
                app.ManagementForkBatchItem(title="child B"),
                app.ManagementForkBatchItem(title="child C"),
            ],
        )
        original_arrange = app.auto_arrange_agent_groups
        with (
            patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork) as fork_mock,
            patch.object(app, "auto_arrange_agent_groups", wraps=original_arrange) as arrange_mock,
        ):
            started = time.monotonic()
            response = app.management_fork_external_child_agents_batch(self.root_id, request)
            elapsed = time.monotonic() - started
            replayed = app.management_fork_external_child_agents_batch(self.root_id, request)

        self.assertEqual(response["status"], "completed")
        self.assertEqual(response["succeededCount"], 3)
        self.assertEqual(response["failedCount"], 0)
        self.assertEqual(response["forkedCount"], 3)
        self.assertLess(elapsed, 1.5)
        self.assertLess(max(starts) - min(starts), 0.10)
        self.assertEqual(len({item["threadId"] for item in response["results"]}), 3)
        self.assertEqual(len({item["nodeId"] for item in response["results"]}), 3)
        self.assertEqual(len({item["conversationId"] for item in response["results"]}), 3)
        self.assertEqual([item["index"] for item in response["results"]], [0, 1, 2])
        self.assertTrue(all(item["agent"]["parentId"] == self.root_id for item in response["results"]))
        self.assertTrue(all(not item["agent"]["permissions"]["canCreateAgents"] for item in response["results"]))
        self.assertEqual(response["autoArrange"]["sharedCore"], app.SHARED_ARRANGEMENT_CORE)
        self.assertEqual(response["autoArrange"]["worldParentIds"], [self.root_id])
        self.assertEqual(response["autoArrange"]["documentCount"], 1)
        arrange_mock.assert_called_once()
        self.assertTrue(replayed["replayed"])
        self.assertEqual(replayed["batchId"], response["batchId"])
        self.assertEqual(fork_mock.call_count, 3)
        persisted = TaskLedger(self.task_ledger_path).get_fork_batch(response["batchId"])
        self.assertEqual(persisted["response"]["succeededCount"], 3)

    def test_partial_failure_keeps_successful_agents_and_preserves_input_order(self) -> None:
        counter = 0
        lock = threading.Lock()

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            nonlocal counter
            source = str(kwargs["source_thread_id"])
            if source == "bad-source":
                raise RuntimeError("intentional fork failure")
            with lock:
                counter += 1
                number = counter
            return self.fork_result(source, number, duration_ms=1)

        request = app.ManagementForkBatchRequest(
            project=self.project,
            file=self.file,
            maxConcurrency=3,
            agents=[
                app.ManagementForkBatchItem(title="good A", sourceThreadId="source-a"),
                app.ManagementForkBatchItem(title="bad", sourceThreadId="bad-source"),
                app.ManagementForkBatchItem(title="good B", sourceThreadId="source-b"),
            ],
        )
        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            response = app.management_fork_external_child_agents_batch(self.root_id, request)

        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["succeededCount"], 2)
        self.assertEqual(response["failedCount"], 1)
        self.assertEqual(response["retryableIndices"], [1])
        self.assertEqual([item["status"] for item in response["results"]], ["forked", "fork_failed", "forked"])
        self.assertIn("intentional fork failure", response["results"][1]["error"])
        children = [
            node for node in self.store.load_document(self.project, self.file)["nodes"]
            if node.get("parent") == self.root_id
        ]
        self.assertEqual(len(children), 2)

    def test_max_concurrency_one_serializes_forks(self) -> None:
        lock = threading.Lock()
        active = 0
        peak_active = 0
        counter = 0

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            nonlocal active, peak_active, counter
            with lock:
                active += 1
                peak_active = max(peak_active, active)
                counter += 1
                number = counter
            time.sleep(0.04)
            with lock:
                active -= 1
            return self.fork_result(str(kwargs["source_thread_id"]), number, duration_ms=40)

        request = app.ManagementForkBatchRequest(
            project=self.project,
            sourceThreadId="source-thread",
            maxConcurrency=1,
            agents=[
                app.ManagementForkBatchItem(title="serial A"),
                app.ManagementForkBatchItem(title="serial B"),
                app.ManagementForkBatchItem(title="serial C"),
            ],
        )
        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            response = app.management_fork_external_child_agents_batch(self.root_id, request)

        self.assertEqual(response["succeededCount"], 3)
        self.assertEqual(response["maxConcurrency"], 1)
        self.assertEqual(peak_active, 1)

    def test_persisted_batch_is_available_after_ledger_reopen(self) -> None:
        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            return self.fork_result(str(kwargs["source_thread_id"]), 1, duration_ms=1)

        request = app.ManagementForkBatchRequest(
            project=self.project,
            sourceThreadId="source-thread",
            agents=[app.ManagementForkBatchItem(title="persisted")],
        )
        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            response = app.management_fork_external_child_agents_batch(self.root_id, request)

        reopened = TaskLedger(self.task_ledger_path)
        with patch.object(app, "TASK_LEDGER", reopened):
            fetched = app.management_get_fork_batch(response["batchId"])
        self.assertTrue(fetched["persisted"])
        self.assertEqual(fetched["batchId"], response["batchId"])
        self.assertEqual(fetched["results"][0]["nodeId"], response["results"][0]["nodeId"])

    def test_root_batch_can_cross_existing_projects_and_arranges_each_once(self) -> None:
        second_project = "fork-batch-second-project"
        second_document = app.blank_document()
        second_document["mode"] = "agent"
        second_document["nodes"] = []
        self.store.save_document(second_project, self.file, second_document, write_export=True)
        counter = 0
        lock = threading.Lock()

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            nonlocal counter
            with lock:
                counter += 1
                number = counter
            return self.fork_result(str(kwargs["source_thread_id"]), number, duration_ms=1)

        request = app.ManagementForkBatchRequest(
            sourceThreadId="source-thread",
            maxConcurrency=2,
            agents=[
                app.ManagementForkBatchItem(project=self.project, title="root in first"),
                app.ManagementForkBatchItem(project=second_project, title="root in second"),
            ],
        )
        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            response = app.management_fork_external_root_agents_batch(request)

        self.assertEqual(response["succeededCount"], 2)
        self.assertEqual(response["autoArrange"]["documentCount"], 2)
        self.assertEqual(response["autoArrange"]["worldParentIds"], [None])
        self.assertTrue(all(item["agent"]["parentId"] is None for item in response["results"]))
        roots_first = [node for node in self.store.load_document(self.project, self.file)["nodes"] if not node.get("parent")]
        roots_second = [node for node in self.store.load_document(second_project, self.file)["nodes"] if not node.get("parent")]
        self.assertEqual(len(roots_first), 2)
        self.assertEqual(len(roots_second), 1)

    def test_initial_messages_get_distinct_tasks_runs_pids_and_role_lock(self) -> None:
        fork_counter = 0
        task_counter = 0
        lock = threading.Lock()
        sent_texts: list[str] = []

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            nonlocal fork_counter
            with lock:
                fork_counter += 1
                number = fork_counter
            return self.fork_result(str(kwargs["source_thread_id"]), number, duration_ms=1)

        def fake_message(agent_id: str, request: app.ManagementAgentMessageRequest) -> dict[str, object]:
            nonlocal task_counter
            with lock:
                task_counter += 1
                number = task_counter
                sent_texts.append(request.text)
            task_id = f"task-batch-{number}"
            task = self.task_ledger.create_task(
                task_id=task_id,
                project=request.project,
                document_name=request.file,
                agent_id=agent_id,
                agent_name=f"agent-{number}",
                instruction=request.text,
                issuer_thread_id=request.issuerThreadId,
                status="running",
                agent_run_id=100 + number,
                pid=2000 + number,
            )
            return {"status": "accepted", "taskId": task_id, "requestId": task_id, "task": task}

        request = app.ManagementForkBatchRequest(
            project=self.project,
            file=self.file,
            sourceThreadId="source-thread",
            maxConcurrency=3,
            startWaitSeconds=0.2,
            agents=[
                app.ManagementForkBatchItem(title="worker A", message="do A"),
                app.ManagementForkBatchItem(title="worker B", message="do B"),
                app.ManagementForkBatchItem(title="worker C", message="do C", injectRoleLock=False),
            ],
        )
        with (
            patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork),
            patch.object(app, "management_message_agent", side_effect=fake_message),
        ):
            response = app.management_fork_external_child_agents_batch(self.root_id, request)

        self.assertEqual(response["succeededCount"], 3)
        self.assertEqual(len({item["taskId"] for item in response["results"]}), 3)
        self.assertEqual(len({item["runId"] for item in response["results"]}), 3)
        self.assertEqual(len({item["pid"] for item in response["results"]}), 3)
        self.assertTrue(any("作成された「worker A」本人です" in text and text.endswith("do A") for text in sent_texts))
        self.assertTrue(any(text == "do C" for text in sent_texts))

    def test_idempotency_key_rejects_different_request(self) -> None:
        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            return self.fork_result(str(kwargs["source_thread_id"]), 1, duration_ms=1)

        first = app.ManagementForkBatchRequest(
            project=self.project,
            sourceThreadId="source-thread",
            idempotencyKey="same-key",
            agents=[app.ManagementForkBatchItem(title="first")],
        )
        second = app.ManagementForkBatchRequest(
            project=self.project,
            sourceThreadId="source-thread",
            idempotencyKey="same-key",
            agents=[app.ManagementForkBatchItem(title="different")],
        )
        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            app.management_fork_external_child_agents_batch(self.root_id, first)
            with self.assertRaises(HTTPException) as raised:
                app.management_fork_external_child_agents_batch(self.root_id, second)
        self.assertEqual(raised.exception.status_code, 409)


class ForkBatchCliTest(unittest.TestCase):
    @staticmethod
    def args(*, node_id: str = "") -> argparse.Namespace:
        return argparse.Namespace(
            api_base="http://127.0.0.1:7891",
            project="batch-project",
            file="project.powan",
            node_id=node_id,
            source_thread_id="source-thread",
            source_label="Codex",
        )

    @patch("abc_agent_tool.request_json")
    def test_cli_uses_child_batch_endpoint_and_keeps_batch_result(self, request_json) -> None:
        request_json.return_value = {
            "status": "completed",
            "batchId": "forkbatch-1",
            "maxConcurrency": 3,
            "requestedCount": 3,
            "succeededCount": 3,
            "failedCount": 0,
            "forkedCount": 3,
            "durationMs": 100,
            "results": [{"index": index, "nodeId": f"node-{index}"} for index in range(3)],
            "autoArrange": {"sharedCore": "powan_arrangement.arrange_worlds", "arrangedCount": 3},
        }
        result = abc_agent_tool.dispatch(
            self.args(node_id="node-parent"),
            "fork-codex-threads-batch",
            {"agents": [{"title": "A"}, {"title": "B"}, {"title": "C"}], "maxConcurrency": 3},
        )
        self.assertEqual(result["batchId"], "forkbatch-1")
        self.assertEqual(result["succeededCount"], 3)
        self.assertEqual(
            request_json.call_args.args[2],
            "/api/management/v1/agents/node-parent/fork-batch",
        )
        self.assertEqual(request_json.call_args.args[3]["sourceThreadId"], "source-thread")


if __name__ == "__main__":
    unittest.main()
