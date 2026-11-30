from __future__ import annotations

import json
import tempfile
import sqlite3
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import app
import powan_context
import project_scaffold
from canvas_tabs import CanvasTabRegistry
from fastapi import HTTPException
from fastapi.testclient import TestClient
from codex_bridge import CodexRunResult, CodexThreadForkResult
from managed_file_ops import ManagedFileOps
from powan_store import PowanStore
from task_ledger import TaskLedger
from work_directives_bridge import WorkDirectiveBridge


class ManagementApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.project = "management-api-test"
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
        self.task_ledger = TaskLedger(self.root / "data" / "task_ledger.db")
        self.work_directives = WorkDirectiveBridge(self.root / "data" / "work_directives.sqlite3")

        def isolated_scaffold(root: Path, mode: str) -> list[Path]:
            return project_scaffold.ensure_project_scaffold(root, mode, self.file_ops)

        self.patchers = [
            patch.object(app, "STORE", self.store),
            patch.object(app, "TASK_LEDGER", self.task_ledger),
            patch.object(app, "WORK_DIRECTIVES", self.work_directives),
            patch.object(app, "CANVAS_TABS", CanvasTabRegistry()),
            patch.object(app, "TASK_LEDGER_LAST_BACKFILL", 0.0),
            patch.object(app, "SETTING_ROOT", self.root / "setting"),
            patch.object(app, "SETTINGS_PATH", self.root / "setting" / "settings.json"),
            patch.object(app, "DEFAULT_SOUND_ROOT", self.root / "setting" / "sound"),
            patch.object(app, "CODEX_WORKSPACE_ROOT", self.root / "powan_workspaces"),
            patch.object(app, "AGENT_CODEX_WORKSPACE_ROOT", self.root / "agent_workspaces"),
            patch.object(app, "FILE_OPS", self.file_ops),
            patch("powan_store.ensure_project_scaffold", isolated_scaffold),
            patch.object(app, "schedule_pending_codex_drain", lambda *_args, **_kwargs: None),
            patch.object(app, "fanout_powan_conversation_text_to_discord", lambda **_kwargs: None),
        ]
        for patcher in self.patchers:
            patcher.start()

        def fake_sync(_project: str) -> Path:
            workspace = self.root / "agent_workspaces" / "management-api-test"
            workspace.mkdir(parents=True, exist_ok=True)
            return workspace

        self.sync_patcher = patch.object(app, "sync_codex_workspace", fake_sync)
        self.sync_patcher.start()

        document = app.blank_document()
        document["mode"] = "agent"
        document["nodes"][0]["title"] = "root agent"
        document["nodes"][0]["role"] = "root"
        self.root_id = str(document["nodes"][0]["id"])
        self.store.save_document(self.project, self.file, document, write_export=True)

    def tearDown(self) -> None:
        self.sync_patcher.stop()
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp_dir.cleanup()

    def test_legacy_node_disconnect_methods_are_compatibility_noops(self) -> None:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        before_messages = self.store.conversation_messages_by_id(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
        )["messageCount"]
        result = self.store.mark_powan_codex_disconnected(
            self.project,
            self.file,
            self.root_id,
            conversation_id=conversation_id,
            reason="test-disconnect",
        )
        self.assertTrue(result["ignored"])
        self.assertIsNone(result["messageId"])
        self.assertFalse(self.store.clear_powan_codex_disconnected(self.project, self.file, self.root_id))
        self.assertNotIn("codexState", self.store.load_document(self.project, self.file)["nodes"][0])
        after_messages = self.store.conversation_messages_by_id(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
        )["messageCount"]
        self.assertEqual(before_messages, after_messages)

    def test_task_ledger_schema_migrates_user_achievement_columns(self) -> None:
        legacy_path = self.root / "data" / "legacy_task_ledger.db"
        legacy_path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(legacy_path) as connection:
            connection.execute(
                """
                CREATE TABLE delegated_tasks (
                  task_id TEXT PRIMARY KEY, project TEXT NOT NULL,
                  document_name TEXT NOT NULL, agent_id TEXT NOT NULL,
                  agent_name TEXT NOT NULL DEFAULT '', issuer_thread_id TEXT NOT NULL DEFAULT '',
                  issuer_kind TEXT NOT NULL DEFAULT '', issuer_label TEXT NOT NULL DEFAULT '',
                  instruction_text TEXT NOT NULL, status TEXT NOT NULL,
                  parent_task_id TEXT, conversation_id INTEGER, user_message_id INTEGER,
                  agent_run_id INTEGER, pid INTEGER, decision TEXT NOT NULL DEFAULT '',
                  decision_by TEXT NOT NULL DEFAULT '', decision_thread_id TEXT NOT NULL DEFAULT '',
                  decision_reason TEXT NOT NULL DEFAULT '', decided_at TEXT,
                  error_text TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
                  started_at TEXT, completed_at TEXT, updated_at TEXT NOT NULL
                )
                """
            )
        migrated = TaskLedger(legacy_path)
        with migrated.connect() as connection:
            columns = {str(row["name"]) for row in connection.execute("PRAGMA table_info(delegated_tasks)")}
            version = connection.execute(
                "SELECT value FROM task_ledger_meta WHERE key = 'schema_version'"
            ).fetchone()["value"]
        self.assertTrue(
            {
                "user_achieved",
                "user_achieved_at",
                "user_achieved_by",
                "user_achieved_thread_id",
                "user_achieved_report_revision",
                "archive_due_at",
                "archived_at",
                "archived_by",
                "restored_at",
            }.issubset(columns)
        )
        self.assertEqual(version, "7")

    def test_agent_api_accepts_and_normalizes_legacy_document_without_mode(self) -> None:
        legacy_document = self.store.load_document(self.project, self.file)
        legacy_document.pop("mode", None)
        with self.store.session(self.project) as connection:
            connection.execute(
                "UPDATE documents SET document_json = ? WHERE name = ?",
                (json.dumps(legacy_document, ensure_ascii=False), self.file),
            )
        self.store.powan_path(self.project, self.file).write_text(
            json.dumps(legacy_document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        created = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[app.ManagementAgentSpec(title="legacy compatible child", role="dev")],
            )
        )

        self.assertEqual(created["createdCount"], 1)
        self.assertEqual(self.store.load_document(self.project, self.file)["mode"], "agent")

    def test_agent_crud_sessions_runs_and_discord_binding(self) -> None:
        created = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[
                    app.ManagementAgentSpec(title="planner", role="planner"),
                    app.ManagementAgentSpec(
                        title="developer",
                        role="dev",
                        model="gpt-test-model",
                        reasoningEffort="high",
                        permissions={"sandbox": "read-only", "canCreateAgents": False},
                    ),
                    app.ManagementAgentSpec(
                        title="delegator",
                        permissions={"canCreateAgents": True},
                    ),
                ],
            )
        )
        self.assertEqual(created["createdCount"], 3)
        self.assertEqual(created["autoArrange"]["status"], "arranged")
        self.assertEqual(created["arrangedCount"], 3)
        planner = next(agent for agent in created["created"] if agent["title"] == "planner")
        developer = next(agent for agent in created["created"] if agent["title"] == "developer")
        delegator = next(agent for agent in created["created"] if agent["title"] == "delegator")
        self.assertEqual(developer["effectiveModel"], "gpt-test-model")
        self.assertEqual(developer["effectiveSandbox"], "read-only")
        self.assertFalse(developer["permissions"]["canCreateAgents"])
        self.assertFalse(planner["permissions"]["canCreateAgents"])
        self.assertTrue(delegator["permissions"]["canCreateAgents"])
        stored_after_create = self.store.load_document(self.project, self.file)
        stored_by_id = {str(node["id"]): node for node in stored_after_create["nodes"]}
        self.assertNotEqual(stored_by_id[planner["id"]]["layout"], stored_by_id[developer["id"]]["layout"])

        patched = app.management_patch_agent(
            developer["id"],
            app.ManagementAgentPatch(
                project=self.project,
                file=self.file,
                title="developer root",
                parentId=None,
            ),
        )
        self.assertEqual(patched["agent"]["title"], "developer root")
        self.assertIsNone(patched["agent"]["parentId"])

        first_session = app.management_agent_session(
            planner["id"],
            app.ManagementSessionRequest(project=self.project, file=self.file, action="new", title="first"),
        )
        second_session = app.management_agent_session(
            planner["id"],
            app.ManagementSessionRequest(project=self.project, file=self.file, action="new", title="second"),
        )
        resumed = app.management_agent_session(
            planner["id"],
            app.ManagementSessionRequest(
                project=self.project,
                file=self.file,
                action="resume",
                conversationId=first_session["conversationId"],
            ),
        )
        self.assertNotEqual(first_session["conversationId"], second_session["conversationId"])
        self.assertEqual(resumed["conversationId"], first_session["conversationId"])

        runs = app.management_list_runs(self.project, self.file, status="running", limit=10)
        self.assertEqual(runs["count"], 0)

        binding = app.management_upsert_discord_binding(
            app.DiscordBindingRequest(
                channelId="123456789012345678",
                threadId="223456789012345678",
                userId="323456789012345678",
                project=self.project,
                file=self.file,
                agentId=planner["id"],
            )
        )["binding"]
        resolved = app.resolve_discord_binding(
            {
                "channelId": binding["channelId"],
                "threadId": binding["threadId"],
                "authorId": binding["userId"],
            }
        )
        self.assertIsNotNone(resolved)
        self.assertEqual(resolved["agentId"], planner["id"])
        self.assertEqual(app.management_list_discord_bindings()["count"], 1)
        app.management_delete_discord_binding(binding["id"])
        self.assertEqual(app.management_list_discord_bindings()["count"], 0)

    def test_child_creation_permission_blocks_agent_and_defaults_children_off(self) -> None:
        with self.assertRaises(HTTPException) as denied:
            app.create_child_agent_response(
                self.root_id,
                app.CreateChildAgentRequest(project=self.project, file=self.file, title="blocked child"),
            )
        self.assertEqual(denied.exception.status_code, 403)
        self.assertIn("子ポワンを作成する権限", str(denied.exception.detail))

        app.management_patch_agent(
            self.root_id,
            app.ManagementAgentPatch(
                project=self.project,
                file=self.file,
                permissions={"canCreateAgents": True},
            ),
        )
        created = app.create_child_agent_response(
            self.root_id,
            app.CreateChildAgentRequest(
                project=self.project,
                file=self.file,
                children=[
                    app.ChildAgentSpec(title="default child"),
                    app.ChildAgentSpec(title="delegating child", permissions={"canCreateAgents": True}),
                ],
            ),
        )
        by_title = {child["title"]: child for child in created["children"]}
        self.assertFalse(by_title["default child"]["permissions"]["canCreateAgents"])
        self.assertTrue(by_title["delegating child"]["permissions"]["canCreateAgents"])
        stored = self.store.load_document(self.project, self.file)
        stored_by_title = {str(node.get("title") or ""): node for node in stored["nodes"]}
        self.assertFalse(stored_by_title["default child"]["permissions"]["canCreateAgents"])
        self.assertTrue(stored_by_title["delegating child"]["permissions"]["canCreateAgents"])

        incoming = {
            "kind": "operator_message",
            "source": "user",
            "allowedAction": "may_command_children",
            "body": "子ポワンを作れ",
        }
        blocked_actions = powan_context.build_action_context(
            node={"id": "blocked", "permissions": {"canCreateAgents": False}},
            children=[],
            origin_chain=[],
            incoming_message=incoming,
            code_write_mode=False,
            agent_mode=True,
        )
        self.assertTrue(blocked_actions["agentToolsEmpty"])
        self.assertNotIn("createChildAgent", blocked_actions["templates"])
        self.assertIn("権限がありません", blocked_actions["guide"])

        allowed_actions = powan_context.build_action_context(
            node={"id": "allowed", "permissions": {"canCreateAgents": True}},
            children=[],
            origin_chain=[],
            incoming_message=incoming,
            code_write_mode=False,
            agent_mode=True,
        )
        self.assertFalse(allowed_actions["agentToolsEmpty"])
        self.assertIn("createChildAgent", allowed_actions["templates"])

    def test_agent_message_uses_agent_model_and_permissions(self) -> None:
        created = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                agents=[
                    app.ManagementAgentSpec(
                        title="configured agent",
                        role="dev",
                        model="gpt-configured",
                        reasoningEffort="xhigh",
                        permissions={"sandbox": "workspace-write"},
                    )
                ],
            )
        )
        agent_id = created["created"][0]["id"]
        app.register_canvas_tab(
            app.CanvasTabRegisterRequest(tabId="tab-management", project=self.project, file=self.file)
        )
        captured: dict[str, object] = {}

        def fake_run(**kwargs: object) -> CodexRunResult:
            captured.update(kwargs)
            return CodexRunResult(
                text="management reply",
                thread_id="thread-test",
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=1,
                resumed=False,
                command=["codex"],
            )

        with (
            patch.object(app.CODEX_BRIDGE, "run", side_effect=fake_run),
            patch.object(app, "publish_conversation_message") as publish_ui,
        ):
            # The durable terminal outbox emits the assistant reply through
            # PowanStore only after the DB transaction commits.
            self.store.on_conversation_message = publish_ui
            result = app.management_message_agent(
                agent_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="hello",
                    waitForReply=True,
                ),
            )
        self.assertEqual(result["status"], "completed")
        self.assertTrue(result["displayInCanvas"])
        ui_payloads = [call.args[0] for call in publish_ui.call_args_list]
        open_payload = next(payload for payload in ui_payloads if payload.get("uiAction") == "open-conversation")
        user_payload = next(payload for payload in ui_payloads if payload.get("kind") == "user_message")
        assistant_payload = next(payload for payload in ui_payloads if payload.get("kind") == "assistant_reply")
        self.assertEqual(open_payload["nodeId"], agent_id)
        self.assertEqual(user_payload["source"], "management-api")
        self.assertEqual(user_payload["message"]["text"], "hello")
        self.assertEqual(assistant_payload["source"], "management-api")
        self.assertEqual(assistant_payload["message"]["text"], "management reply")
        self.assertEqual(captured["codex_model"], "gpt-configured")
        self.assertEqual(captured["codex_reasoning_effort"], "xhigh")
        self.assertEqual(captured["codex_sandbox"], "workspace-write")
        self.assertEqual(result["assistantMessage"]["text"], "management reply")
        self.assertTrue(result["canvasTab"]["reused"])
        tab_commands = app.poll_canvas_tab_commands(
            "tab-management",
            after=0,
            project=self.project,
            file=self.file,
        )["commands"]
        self.assertEqual(tab_commands[-1]["nodeId"], agent_id)
        self.assertEqual(tab_commands[-1]["conversationId"], result["displayedConversationId"])

    def test_resume_recovery_replaces_thread_in_same_conversation(self) -> None:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        self.store.set_conversation_codex_thread_id(self.project, conversation_id, "thread-old")
        observed_stdout = (
            Path(__file__).parent / "fixtures" / "codex_resume_failure_sanitized.jsonl"
        ).read_text(encoding="utf-8")
        run_calls = 0
        recovery_logs: list[tuple[str, str, dict]] = []

        def fake_run_codex(*_args: object, **kwargs: object) -> CodexRunResult:
            nonlocal run_calls
            run_calls += 1
            on_runtime_update = kwargs["on_runtime_update"]
            on_event = kwargs["on_event"]
            if run_calls == 1:
                for line in observed_stdout.splitlines():
                    event = json.loads(line)
                    if event["type"] == "turn.failed":
                        on_runtime_update(
                            {
                                "stateEvent": "attempt.terminal",
                                "runtimeState": "finalizing",
                                "attemptNo": 1,
                                "terminalCandidate": "turn.failed",
                                "terminalEvent": "",
                            }
                        )
                    on_event(event)
                return CodexRunResult(
                    text="",
                    thread_id="thread-old",
                    returncode=1,
                    stdout=observed_stdout,
                    stderr="2026-07-13T14:14:22.459611Z WARN codex_core::client: falling back to HTTP",
                    duration_ms=27_703,
                    resumed=True,
                    command=["codex", "exec", "resume"],
                    terminal_event="turn.failed",
                )
            on_runtime_update(
                {
                    "stateEvent": "attempt.terminal",
                    "runtimeState": "finalizing",
                    "attemptNo": 2,
                    "terminalCandidate": "turn.completed",
                    "terminalEvent": "",
                }
            )
            on_event({"type": "item.completed", "item": {"type": "agent_message", "text": "recovered reply"}})
            on_event({"type": "turn.completed"})
            return CodexRunResult(
                text="recovered reply",
                thread_id="thread-forked",
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=1,
                resumed=True,
                command=["codex"],
                terminal_event="turn.completed",
                logical_completed=True,
                resume_recovery_attempted=True,
                resume_recovery_source_thread_id="thread-old",
                resume_recovery_thread_id="thread-forked",
            )

        fork_result = CodexThreadForkResult(
            thread_id="thread-forked",
            source_thread_id="thread-old",
            returncode=0,
            stdout="",
            stderr="",
            duration_ms=5,
            command=["codex", "app-server", "--stdio"],
        )
        with (
            patch.object(app.CODEX_BRIDGE, "run_codex", side_effect=fake_run_codex),
            patch.object(app.CODEX_BRIDGE, "fork_thread", return_value=fork_result) as fork_thread,
            patch.object(
                app.CODEX_BRIDGE,
                "log_event",
                side_effect=lambda level, event, fields: recovery_logs.append((level, event, fields)),
            ),
        ):
            result = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="recover this conversation",
                    waitForReply=True,
                ),
            )

        self.assertEqual(run_calls, 2)
        fork_thread.assert_called_once()
        self.assertEqual(result["conversationId"], conversation_id)
        conversation = self.store.conversation_messages_by_id(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
        )["conversation"]
        self.assertEqual(conversation["codexThreadId"], "thread-forked")
        messages = self.store.conversation_messages_by_id(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
        )["messages"]
        self.assertEqual(
            [message["text"] for message in messages if message.get("kind") == "assistant_reply"],
            ["recovered reply"],
        )
        self.assertFalse(
            any(message.get("kind") == "run_terminal_committed" for message in messages)
        )
        task = self.task_ledger.find_by_run(self.project, int(result["agentRun"]["id"]))
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "completed_unreviewed")
        self.assertEqual(
            [event for _level, event, _fields in recovery_logs if event.startswith("codex-resume-recovery-")],
            [
                "codex-resume-recovery-detected",
                "codex-resume-recovery-fork-started",
                "codex-resume-recovery-fork-succeeded",
                "codex-resume-recovery-retry-started",
                "codex-resume-recovery-retry-completed",
            ],
        )

    def test_direct_conversation_run_creates_task_and_keeps_final_reply_out_of_progress(self) -> None:
        def fake_run(**kwargs: object) -> CodexRunResult:
            on_process_started = kwargs["on_process_started"]
            on_event = kwargs["on_event"]
            on_process_started(43210)
            on_event({"type": "item.completed", "item": {"type": "agent_message", "text": "途中説明"}})
            on_event(
                {
                    "type": "item.started",
                    "item": {"type": "command_execution", "command": "pytest"},
                }
            )
            on_event({"type": "item.completed", "item": {"type": "agent_message", "text": "正式な完了返答"}})
            on_event({"type": "item.updated", "item": {"type": "todo_list"}})
            on_event({"type": "turn.completed"})
            return CodexRunResult(
                text="正式な完了返答",
                thread_id="thread-direct",
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=1,
                resumed=False,
                command=["codex"],
                terminal_event="turn.completed",
                logical_completed=True,
            )

        with patch.object(app.CODEX_BRIDGE, "run", side_effect=fake_run):
            result = app.talk_to_powan_with_codex(
                self.root_id,
                app.PowanCodexRequest(text="直接会話から修正する"),
                project=self.project,
                file=self.file,
            )

        run_id = int(result["agentRun"]["id"])
        task = self.task_ledger.find_by_run(self.project, run_id)
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "completed_unreviewed")
        self.assertEqual(task["issuerKind"], "canvas-user")
        self.assertEqual(task["instruction"], "直接会話から修正する")
        report = self.task_ledger.get_report(task["taskId"])
        self.assertEqual(report["reportText"], "正式な完了返答")

        messages = self.store.list_conversation_messages(self.project, self.file, self.root_id)["messages"]
        progress = [message for message in messages if message.get("kind") == "codex_progress"]
        self.assertEqual([message["text"] for message in progress], ["途中説明", "コマンド開始: `pytest`"])
        self.assertTrue(all(message["runId"] == run_id for message in progress))
        self.assertTrue(all(message["metadata"]["taskId"] == task["taskId"] for message in progress))
        self.assertFalse(any(message["text"] == "正式な完了返答" for message in progress))
        assistant = next(message for message in messages if message.get("kind") == "assistant_reply")
        self.assertEqual(assistant["metadata"]["taskId"], task["taskId"])
        self.assertFalse(
            any(message.get("kind") == "run_terminal_committed" for message in messages)
        )

    def test_backfill_links_only_latest_untracked_direct_conversation_run(self) -> None:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        old_run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {"source": "conversation", "userText": "古い直接会話"},
        )
        self.store.finish_agent_run(
            self.project,
            old_run["id"],
            "completed",
            {"source": "conversation", "userText": "古い直接会話"},
            output_text="古い返答",
        )
        latest_run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {"source": "conversation", "userText": "現在の直接会話"},
        )
        self.store.set_agent_run_pid(self.project, latest_run["id"], 54321)

        imported = app.backfill_management_tasks(force=True)

        self.assertEqual(imported, 1)
        self.assertIsNone(self.task_ledger.find_by_run(self.project, old_run["id"]))
        task = self.task_ledger.find_by_run(self.project, latest_run["id"])
        self.assertIsNotNone(task)
        self.assertEqual(task["status"], "queued")
        self.assertEqual(task["instruction"], "現在の直接会話")
        self.assertIsNone(task["pid"])
        self.assertEqual(task["runtimeSourceRevision"], 0)

    def test_backfill_terminal_run_projects_task_and_leaves_outbox_debt(self) -> None:
        conversation_id = self.store.active_conversation_id(
            self.project, self.file, self.root_id
        )
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {"source": "conversation", "userText": "legacy terminal"},
        )
        self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            {"source": "conversation", "userText": "legacy terminal"},
            output_text="legacy durable output",
        )
        before = self.store.get_terminal_consumer(self.project, run["id"])
        self.assertEqual(
            set(before["pendingConsumers"]),
            {"projection", "report", "display"},
        )

        with (
            patch.object(self.task_ledger, "update_from_run") as update_from_run,
            patch.object(self.task_ledger, "sync_report") as sync_report,
        ):
            imported = app.backfill_management_tasks(force=True)

        self.assertEqual(imported, 1)
        update_from_run.assert_not_called()
        sync_report.assert_not_called()
        task = self.task_ledger.find_by_run(self.project, run["id"])
        self.assertIsNotNone(task)
        committed_run = self.store.get_agent_run(self.project, run["id"])
        self.assertEqual(task["status"], "completed_unreviewed")
        self.assertEqual(task["runtimeState"], "completed")
        self.assertEqual(task["connectionState"], "stopped")
        self.assertFalse(task["processRunning"])
        self.assertEqual(
            task["runtimeSourceRevision"],
            committed_run["stateRevision"],
        )
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        after_backfill = self.store.get_terminal_consumer(self.project, run["id"])
        self.assertEqual(after_backfill["pendingConsumers"], before["pendingConsumers"])

        with patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None):
            app.reconcile_running_agent_runs(self.project, self.file)

        repaired = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired["status"], "completed_unreviewed")
        self.assertEqual(
            self.task_ledger.get_report(task["taskId"])["reportText"],
            "legacy durable output",
        )
        self.assertEqual(
            self.store.get_terminal_consumer(self.project, run["id"])["pendingConsumers"],
            [],
        )

    def test_legacy_completed_backfill_and_monitor_are_idempotent(self) -> None:
        conversation_id = self.store.active_conversation_id(
            self.project, self.file, self.root_id
        )
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {
                "source": "conversation",
                "userText": "pre-contract completed run",
                "delegatedTaskId": "task-stale-owner-does-not-exist",
                "earlyCompleted": True,
                "earlyCompleteReason": "command_children_accepted",
            },
        )
        with self.store.session(self.project) as connection:
            connection.execute(
                """
                UPDATE agent_runs
                SET status = 'completed', terminal_event = '', terminal_at = NULL,
                    state_revision = 0
                WHERE id = ?
                """,
                (run["id"],),
            )
            connection.execute(
                "DELETE FROM agent_run_events WHERE run_id = ?",
                (run["id"],),
            )

        with (
            patch.object(app, "log_server_event") as log_event,
            patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None),
        ):
            self.assertEqual(app.backfill_management_tasks(force=True), 1)
            self.assertEqual(app.backfill_management_tasks(force=True), 0)
            for _ in range(3):
                app.reconcile_running_agent_runs(self.project, self.file)

        committed = self.store.get_agent_run(self.project, run["id"])
        self.assertEqual(committed["status"], "completed")
        self.assertEqual(committed["stateRevision"], 0)
        self.assertEqual(committed["terminalEvent"], "")
        task = self.task_ledger.find_by_run(self.project, run["id"])
        self.assertIsNotNone(task)
        self.assertNotEqual(
            task["taskId"],
            "task-stale-owner-does-not-exist",
        )
        self.assertEqual(task["status"], "completed_unreviewed")
        self.assertEqual(task["runtimeState"], "completed")
        self.assertEqual(task["runtimeSourceRevision"], 0)
        self.assertEqual(
            len(self.task_ledger.list_tasks(project=self.project, limit=100)),
            1,
        )
        self.assertEqual(
            app.workflow_acceptance_task(self.project, self.file, committed),
            (None, False),
        )
        self.assertNotIn(
            "codex-state-transition-rejected",
            [
                call.args[1]
                for call in log_event.call_args_list
                if len(call.args) >= 2
            ],
        )

    def test_monitor_projects_raw_terminal_status_without_reterminalizing(self) -> None:
        conversation_id = self.store.active_conversation_id(
            self.project, self.file, self.root_id
        )
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {"source": "conversation", "userText": "legacy raw terminal"},
        )
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="legacy raw terminal",
            issuer_kind="canvas-user",
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        with self.store.session(self.project) as connection:
            connection.execute(
                """
                UPDATE agent_runs
                SET status = 'completed', terminal_event = '', terminal_at = NULL,
                    state_revision = 0
                WHERE id = ?
                """,
                (run["id"],),
            )

        with (
            patch.object(app, "log_server_event") as log_event,
            patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None),
        ):
            for _ in range(3):
                app.reconcile_running_agent_runs(self.project, self.file)

        committed = self.store.get_agent_run(self.project, run["id"])
        projected = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(committed["stateRevision"], 0)
        self.assertEqual(committed["terminalEvent"], "")
        self.assertEqual(projected["status"], "completed_unreviewed")
        self.assertEqual(projected["runtimeState"], "completed")
        self.assertNotIn(
            "codex-state-transition-rejected",
            [
                call.args[1]
                for call in log_event.call_args_list
                if len(call.args) >= 2
            ],
        )

    def test_monitor_keeps_typed_workflow_acceptance_task_active(self) -> None:
        conversation_id = self.store.active_conversation_id(
            self.project, self.file, self.root_id
        )
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="typed workflow acceptance",
            conversation_id=conversation_id,
        )
        prompt = {
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        run = self.store.start_agent_run(
            self.project, conversation_id, self.root_id, prompt
        )
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        with self.store.session(self.project) as connection:
            connection.execute(
                """
                UPDATE agent_runs
                SET status = 'completed', terminal_event = '', terminal_at = NULL,
                    state_revision = 0
                WHERE id = ?
                """,
                (run["id"],),
            )

        with (
            patch.object(app, "log_server_event") as log_event,
            patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None),
        ):
            for _ in range(3):
                app.reconcile_running_agent_runs(self.project, self.file)

        committed = self.store.get_agent_run(self.project, run["id"])
        projected = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(committed["stateRevision"], 0)
        self.assertEqual(committed["terminalEvent"], "")
        self.assertEqual(projected["status"], "running")
        self.assertEqual(projected["runtimeState"], "completed")
        self.assertEqual(projected["connectionState"], "stopped")
        self.assertFalse(projected["processRunning"])
        self.assertEqual(projected["runtimeSourceRevision"], 0)
        self.assertNotIn(
            "codex-state-transition-rejected",
            [
                call.args[1]
                for call in log_event.call_args_list
                if len(call.args) >= 2
            ],
        )

    def test_agent_message_failure_is_visible_in_conversation(self) -> None:
        failed_result = CodexRunResult(
            text="",
            thread_id="thread-test",
            returncode=1,
            stdout=(
                '{"type":"item.completed","item":{"type":"error",'
                '"message":"The gpt-5.6-sol model requires a newer version of Codex."}}\n'
            ),
            stderr="unrelated warning",
            duration_ms=1,
            resumed=True,
            command=["codex"],
        )

        with patch.object(app.CODEX_BRIDGE, "run", return_value=failed_result):
            with self.assertRaises(HTTPException) as raised:
                app.management_message_agent(
                    self.root_id,
                    app.ManagementAgentMessageRequest(
                        project=self.project,
                        file=self.file,
                        text="hello",
                        waitForReply=True,
                    ),
                )

        self.assertEqual(raised.exception.status_code, 502)
        messages = self.store.list_conversation_messages(self.project, self.file, self.root_id)["messages"]
        self.assertEqual(messages[-1]["role"], "system")
        self.assertIn("requires a newer version of Codex", messages[-1]["text"])
        self.assertIn("exit=1", messages[-1]["text"])

    def test_no_wait_message_returns_durable_task_before_thread_starts(self) -> None:
        with patch.object(app.threading.Thread, "start") as start_thread:
            result = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="detached work",
                    waitForReply=False,
                    issuerThreadId="issuer-thread",
                ),
            )
        self.assertTrue(result["taskId"].startswith("task-"))
        self.assertEqual(result["requestId"], result["taskId"])
        self.assertEqual(result["task"]["status"], "queued")
        self.assertEqual(self.task_ledger.get_task(result["taskId"])["instruction"], "detached work")
        self.assertIsNone(result["workDirective"])
        start_thread.assert_called_once()

    @unittest.skipUnless((app.WORK_DIRECTIVES.tool_root / "research_directives").is_dir(), "Optional work-directives service is not bundled")
    def test_management_message_registers_work_directive_and_followup_links_same_item(self) -> None:
        with patch.object(app.threading.Thread, "start"):
            sent = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="作業指示一覧のABC連携を実装する",
                    waitForReply=False,
                    issuerThreadId="issuer-work-directive",
                    issuerLabel="Parent Codex",
                    workType="implementation",
                    completionCondition="自動登録とfollowupがテストで通る",
                    targetPaths=[str(self.root / "app.py")],
                    registerWorkDirective=True,
                ),
            )
            followup = app.management_followup_task(
                sent["taskId"],
                app.ManagementTaskFollowupRequest(
                    text="追加指示を同じ作業へ結ぶ",
                    reviewerLabel="Parent Codex",
                    reviewerThreadId="issuer-work-directive",
                    waitForReply=False,
                ),
            )

        self.assertTrue(sent["workDirective"]["ok"])
        self.assertTrue(sent["workDirective"]["created"])
        self.assertTrue(followup["followup"]["workDirective"]["ok"])
        self.assertTrue(followup["followup"]["workDirective"]["followup"])
        self.assertEqual(
            sent["workDirective"]["directiveId"],
            followup["followup"]["workDirective"]["directiveId"],
        )

    def test_required_work_directive_registration_failure_blocks_dispatch(self) -> None:
        with patch.object(
            app.WORK_DIRECTIVES,
            "register_task",
            return_value={"ok": False, "mode": "required", "error": "registry unavailable"},
        ), patch.object(app.threading.Thread, "start") as start_thread:
            with self.assertRaises(HTTPException) as raised:
                app.management_message_agent(
                    self.root_id,
                    app.ManagementAgentMessageRequest(
                        project=self.project,
                        file=self.file,
                        text="登録失敗時は実行しない",
                        waitForReply=False,
                        workDirectiveMode="required",
                        registerWorkDirective=True,
                    ),
                )
        self.assertEqual(raised.exception.status_code, 409)
        start_thread.assert_not_called()

    def test_external_codex_thread_fork_creates_canvas_child(self) -> None:
        captured: dict[str, object] = {}

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            captured.update(kwargs)
            return CodexThreadForkResult(
                thread_id="forked-thread-id",
                source_thread_id=str(kwargs["source_thread_id"]),
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=12,
                command=["codex", "app-server"],
            )

        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            response = app.management_fork_external_agent(
                self.root_id,
                app.ManagementForkAgentRequest(
                    project=self.project,
                    file=self.file,
                    sourceThreadId="source-thread-id",
                    sourceLabel="Codex 5.6 Sol",
                    title="forked codex child",
                    role="dev",
                    model="gpt-5.6-sol",
                    reasoningEffort="xhigh",
                    permissions={"sandbox": "workspace-write"},
                ),
            )
        child = response["child"]
        self.assertEqual(response["status"], "forked")
        self.assertEqual(response["autoArrange"]["status"], "arranged")
        self.assertGreaterEqual(response["arrangedCount"], 1)
        self.assertEqual(child["parentId"], self.root_id)
        self.assertEqual(child["effectiveModel"], "gpt-5.6-sol")
        self.assertEqual(child["effectiveSandbox"], "workspace-write")
        self.assertFalse(child["permissions"]["canCreateAgents"])
        self.assertEqual(child["forkSource"]["sourceThreadId"], "source-thread-id")
        self.assertEqual(response["fork"]["threadId"], "forked-thread-id")
        self.assertEqual(captured["model"], "gpt-5.6-sol")
        conversation = self.store.active_conversation(self.project, self.file, child["id"])
        self.assertEqual(conversation["codexThreadId"], "forked-thread-id")

    def test_external_codex_thread_fork_creates_root_agent(self) -> None:
        empty_document = self.store.load_document(self.project, self.file)
        empty_document["nodes"] = []
        self.store.save_document(self.project, self.file, empty_document, write_export=True)

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            return CodexThreadForkResult(
                thread_id="forked-root-thread-id",
                source_thread_id=str(kwargs["source_thread_id"]),
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=8,
                command=["codex", "app-server"],
            )

        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            response = app.management_fork_external_root_agent(
                app.ManagementForkAgentRequest(
                    project=self.project,
                    file=self.file,
                    sourceThreadId="source-thread-id",
                    sourceLabel="Codex 5.6 Sol",
                    title="forked root",
                    model="gpt-5.6-sol",
                    reasoningEffort="xhigh",
                    permissions={"sandbox": "danger-full-access"},
                )
            )

        root = response["root"]
        self.assertEqual(response["autoArrange"]["status"], "arranged")
        self.assertEqual(response["arrangedCount"], 1)
        self.assertIsNone(root["parentId"])
        self.assertFalse(root["permissions"]["canCreateAgents"])
        stored_root = next(node for node in self.store.load_document(self.project, self.file)["nodes"] if node["id"] == root["id"])
        self.assertEqual(stored_root["layout"]["x"] + stored_root["layout"]["width"] / 2, app.WORKSPACE_ORIGIN_X)
        self.assertEqual(stored_root["layout"]["y"] + stored_root["layout"]["height"] / 2, app.WORKSPACE_ORIGIN_Y)
        self.assertEqual(root["forkSource"]["sourceThreadId"], "source-thread-id")
        self.assertEqual(root["currentConversation"]["codexThreadId"], "forked-root-thread-id")
        agents = app.management_list_agents(self.project, self.file)
        self.assertIn(root["id"], agents["rootIds"])

    def test_delete_last_root_agent_and_descendants_leaves_empty_canvas(self) -> None:
        created = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[app.ManagementAgentSpec(title="child")],
            )
        )
        child_id = created["created"][0]["id"]

        with self.assertRaises(app.HTTPException) as context:
            app.management_delete_agent(
                self.root_id,
                app.ManagementDeleteAgentRequest(
                    project=self.project,
                    file=self.file,
                    deleteDescendants=False,
                ),
            )
        self.assertEqual(context.exception.status_code, 409)

        deleted = app.management_delete_agent(
            self.root_id,
            app.ManagementDeleteAgentRequest(
                project=self.project,
                file=self.file,
                deleteDescendants=True,
                reason="root replacement",
            ),
        )
        self.assertEqual(deleted["remainingCount"], 0)
        self.assertEqual(deleted["rootIds"], [])
        self.assertEqual(set(deleted["archivedIds"]), {self.root_id, child_id})
        self.assertEqual(app.management_list_agents(self.project, self.file)["count"], 0)

    def test_create_project_with_forked_root_has_no_placeholder_root(self) -> None:
        new_project = "forked-project-test"

        def fake_fork(**kwargs: object) -> CodexThreadForkResult:
            return CodexThreadForkResult(
                thread_id="new-project-root-thread-id",
                source_thread_id=str(kwargs["source_thread_id"]),
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=9,
                command=["codex", "app-server"],
            )

        with patch.object(app.CODEX_BRIDGE, "fork_thread", side_effect=fake_fork):
            response = app.management_create_forked_project(
                app.ManagementForkAgentRequest(
                    project=new_project,
                    file=self.file,
                    sourceThreadId="source-thread-id",
                    sourceLabel="Codex 5.6 Sol",
                    title="Codex 5.6 Sol",
                    model="gpt-5.6-sol",
                    reasoningEffort="xhigh",
                    permissions={"sandbox": "danger-full-access"},
                )
            )

        root = response["root"]
        agents = app.management_list_agents(new_project, self.file)
        self.assertTrue(response["projectCreated"])
        self.assertEqual(agents["count"], 1)
        self.assertEqual(agents["rootIds"], [root["id"]])
        self.assertIsNone(root["parentId"])
        stored_root = next(node for node in self.store.load_document(new_project, self.file)["nodes"] if node["id"] == root["id"])
        self.assertEqual(stored_root["layout"]["x"] + stored_root["layout"]["width"] / 2, app.WORKSPACE_ORIGIN_X)
        self.assertEqual(stored_root["layout"]["y"] + stored_root["layout"]["height"] / 2, app.WORKSPACE_ORIGIN_Y)
        self.assertEqual(root["currentConversation"]["codexThreadId"], "new-project-root-thread-id")

    def test_bulk_root_creation_arranges_root_world_once_after_all_nodes_exist(self) -> None:
        response = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                agents=[
                    app.ManagementAgentSpec(title="root two"),
                    app.ManagementAgentSpec(title="root three"),
                ],
            )
        )

        self.assertEqual(response["createdCount"], 2)
        self.assertEqual(response["autoArrange"]["status"], "arranged")
        self.assertEqual(len(response["autoArrange"]["groups"]), 1)
        self.assertIsNone(response["autoArrange"]["groups"][0]["parentId"])
        self.assertEqual(response["arrangedCount"], 3)
        stored = self.store.load_document(self.project, self.file)
        root_layouts = [tuple(node["layout"].values()) for node in stored["nodes"] if node.get("parent") is None]
        self.assertEqual(len(root_layouts), len(set(root_layouts)))

    def test_canvas_ui_allows_deleting_every_active_node(self) -> None:
        explorer_source = (Path(app.__file__).resolve().parent / "static" / "js" / "explorer.js").read_text(encoding="utf-8")
        self.assertNotIn("would-delete-all-active-nodes", explorer_source)

    def test_canvas_ui_wires_can_create_agents_checkbox(self) -> None:
        root = Path(app.__file__).resolve().parent
        index_source = (root / "static" / "index.html").read_text(encoding="utf-8")
        state_source = (root / "static" / "js" / "state.js").read_text(encoding="utf-8")
        render_source = (root / "static" / "js" / "render.js").read_text(encoding="utf-8")
        explorer_source = (root / "static" / "js" / "explorer.js").read_text(encoding="utf-8")
        interactions_source = (root / "static" / "js" / "interactions.js").read_text(encoding="utf-8")
        self.assertIn('id="agentPermissionsSection"', index_source)
        self.assertIn('id="canCreateAgentsInput"', index_source)
        self.assertIn("子ポワンを作成できる", index_source)
        self.assertIn("permissions: { canCreateAgents: false }", state_source)
        self.assertIn("canCreateAgentsInput.checked = Boolean(node?.permissions?.canCreateAgents)", render_source)
        self.assertIn("updateAgentPermissions", explorer_source)
        self.assertIn("/api/ui/agents/", explorer_source)
        self.assertIn('canCreateAgentsInput.addEventListener("change"', interactions_source)

    def test_arrange_world_api_centers_roots_and_returns_layouts(self) -> None:
        document = self.store.load_document(self.project, self.file)
        document["nodes"][0]["layout"] = {"x": 100, "y": 100, "width": 50, "height": 40}
        self.store.save_document(self.project, self.file, document, write_export=True)
        created = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[app.ManagementAgentSpec(title="child")],
            )
        )
        child_id = created["created"][0]["id"]

        response = app.management_arrange_world(
            app.ManagementArrangeWorldRequest(
                project=self.project,
                file=self.file,
                parentId=None,
                recursive=True,
                spacing=1.0,
                worldSizeScale=1.0,
                nestedSizeScale=1.0,
            )
        )

        arranged_by_id = {item["id"]: item for item in response["arranged"]}
        self.assertEqual(response["arrangedCount"], 2)
        self.assertEqual(set(arranged_by_id), {self.root_id, child_id})
        self.assertEqual(arranged_by_id[self.root_id]["layout"], {
            "x": app.WORKSPACE_ORIGIN_X - 150,
            "y": app.WORKSPACE_ORIGIN_Y - 90,
            "width": 300,
            "height": 180,
        })

    def test_management_chat_visibility_is_wired_in_canvas(self) -> None:
        interactions_source = (Path(app.__file__).resolve().parent / "static" / "js" / "interactions.js").read_text(encoding="utf-8")
        self.assertIn('payload?.uiAction === "open-conversation"', interactions_source)
        self.assertIn('startConversationEventStream("canvas-bootstrap-event-stream")', interactions_source)
        self.assertIn('startConversationEventStream("load-document-conversation-event-stream")', interactions_source)
        self.assertIn('startManagementConversationWaiting(payload)', interactions_source)
        self.assertIn('finishManagementConversationRunVisuals(payload)', interactions_source)
        self.assertIn('typeConversationReply(', interactions_source)
        self.assertIn('setConversationAudioState("input", "playing"', interactions_source)
        self.assertIn('managementConversationWaitingCount', interactions_source)

    def test_canvas_ui_wires_auto_arrange_and_tab_registration(self) -> None:
        static_root = Path(app.__file__).resolve().parent / "static"
        explorer_source = (static_root / "js" / "explorer.js").read_text(encoding="utf-8")
        interactions_source = (static_root / "js" / "interactions.js").read_text(encoding="utf-8")
        app_source = (static_root / "app.js").read_text(encoding="utf-8")
        tab_source = (static_root / "js" / "canvas_tab_registry.js").read_text(encoding="utf-8")
        self.assertIn('autoArrangeCreatedWorld(parent?.id || null, "create-child-node-auto-arrange")', explorer_source)
        self.assertIn('autoArrangeCreatedWorld(null, "create-root-node-auto-arrange")', explorer_source)
        self.assertIn('startCanvasBrowserTabRegistry()', interactions_source)
        self.assertIn('/static/js/canvas_tab_registry.js', app_source)
        self.assertIn('window.location.replace(targetUrl)', tab_source)

    def test_task_ledger_tracks_review_and_linked_followup(self) -> None:
        replies = iter(["first result", "follow-up result"])

        def fake_run(**_kwargs: object) -> CodexRunResult:
            return CodexRunResult(
                text=next(replies),
                thread_id="thread-task-ledger",
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=1,
                resumed=False,
                command=["codex"],
            )

        with patch.object(app.CODEX_BRIDGE, "run", side_effect=fake_run):
            sent = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="build the ledger",
                    waitForReply=True,
                    issuerThreadId="issuer-thread",
                    issuerLabel="Codex 5.6 Sol",
                ),
            )
            task_id = sent["taskId"]
            self.assertEqual(sent["task"]["status"], "completed_unreviewed")

            detail = app.management_get_task(task_id)["task"]
            self.assertEqual(detail["issuerThreadId"], "issuer-thread")
            self.assertEqual(detail["agentRun"]["outputText"], "first result")
            self.assertIsNone(detail["conversation"])
            messages = self.store.conversation_messages_by_id(
                self.project,
                self.file,
                self.root_id,
                detail["conversationId"],
            )["messages"]
            self.assertTrue(any(message.get("text") == "first result" for message in messages))

            accepted = app.management_accept_task(
                task_id,
                app.ManagementTaskDecisionRequest(
                    reviewerLabel="manager",
                    reviewerThreadId="manager-thread",
                    reason="verified",
                ),
            )
            self.assertEqual(accepted["task"]["status"], "accepted")

            followup = app.management_followup_task(
                task_id,
                app.ManagementTaskFollowupRequest(
                    text="add tests",
                    reviewerLabel="manager",
                    reviewerThreadId="manager-thread",
                    waitForReply=True,
                ),
            )["followup"]
            followup_task_id = followup["taskId"]
            self.assertNotEqual(followup_task_id, task_id)
            self.assertEqual(followup["task"]["parentTaskId"], task_id)
            self.assertEqual(followup["task"]["status"], "completed_unreviewed")

            returned = app.management_return_task(
                followup_task_id,
                app.ManagementTaskReturnRequest(
                    reviewerLabel="manager",
                    reviewerThreadId="manager-thread",
                    reason="tests are incomplete",
                ),
            )
            self.assertEqual(returned["task"]["status"], "returned")
            self.assertEqual(returned["task"]["decision"], "unmet")

        listed = app.management_list_tasks(status="all", response="follow-up", include_legacy=False)
        self.assertEqual([task["taskId"] for task in listed["tasks"]], [followup_task_id])

    def test_report_inbox_keeps_read_state_separate_from_task_decision(self) -> None:
        def fake_run(**_kwargs: object) -> CodexRunResult:
            return CodexRunResult(
                text="durable report body",
                thread_id="thread-report-inbox",
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=1,
                resumed=False,
                command=["codex"],
            )

        with patch.object(app.CODEX_BRIDGE, "run", side_effect=fake_run):
            sent = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="produce a report",
                    waitForReply=True,
                    issuerThreadId="issuer-report-thread",
                    issuerLabel="Parent Codex",
                ),
            )
        task_id = sent["taskId"]

        unread = app.management_list_reports(
            read="unread",
            issuer_thread_id="issuer-report-thread",
            project="",
            status="all",
            query="",
            limit=100,
        )
        self.assertEqual(unread["counts"]["unread"], 1)
        self.assertEqual(unread["reports"][0]["taskId"], task_id)
        self.assertEqual(unread["reports"][0]["reportText"], "durable report body")

        marked = app.management_mark_report_user_read(
            task_id,
            app.ManagementReportUserReadRequest(readerLabel="Canvas user"),
        )
        self.assertTrue(marked["changed"])
        self.assertTrue(marked["report"]["userReportRead"])
        self.assertFalse(marked["report"]["codexReportRead"])
        self.assertEqual(self.task_ledger.get_task(task_id)["status"], "completed_unreviewed")

        read = app.management_list_reports(
            read="read",
            issuer_thread_id="issuer-report-thread",
            project="",
            status="all",
            query="",
            limit=100,
        )
        self.assertEqual(read["reports"][0]["taskId"], task_id)

        updated = self.task_ledger.sync_report(
            task_id,
            report_text="updated report body",
            error_text="",
            report_status="completed_unreviewed",
            completed_at=self.task_ledger.get_task(task_id)["completedAt"],
        )
        self.assertFalse(updated["userReportRead"])
        self.assertFalse(updated["codexReportRead"])
        self.assertEqual(updated["userReportReadBy"], "")

    def test_failed_report_is_auto_read_but_remains_visible_as_failed(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="failed worker",
            instruction="fail safely",
            issuer_thread_id="issuer-failed",
            status="failed",
            error_text="expected failure",
        )
        report = self.task_ledger.sync_report(
            task["taskId"],
            report_text="",
            error_text="expected failure",
            report_status="failed",
            completed_at=task["completedAt"],
        )

        self.assertFalse(report["userReportRead"])
        self.assertFalse(report["codexReportRead"])
        self.assertFalse(report["reportUnreadEligible"])
        self.assertIn(
            "failed_report_auto_read",
            [event["eventType"] for event in self.task_ledger.events(task["taskId"])],
        )

        unread = app.management_list_reports(
            read="unread",
            issuer_thread_id="issuer-failed",
            project="",
            status="all",
            query="",
            limit=100,
        )
        self.assertEqual(unread["counts"]["unread"], 0)
        self.assertEqual(unread["reports"], [])

        failed = app.management_list_reports(
            read="all",
            issuer_thread_id="issuer-failed",
            project="",
            status="failed",
            query="",
            limit=100,
        )
        self.assertEqual(failed["reports"][0]["taskId"], task["taskId"])
        self.assertEqual(failed["reports"][0]["reportError"], "expected failure")

    def test_existing_failed_unread_report_is_repaired_on_schema_check(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="legacy failed worker",
            instruction="legacy failure",
            issuer_thread_id="legacy-failed",
            status="failed",
            error_text="legacy error",
        )
        self.task_ledger.sync_report(
            task["taskId"],
            report_text="",
            error_text="legacy error",
            report_status="failed",
            completed_at=task["completedAt"],
        )
        with self.task_ledger.connect() as connection:
            connection.execute(
                """
                UPDATE delegated_task_reports
                SET read_revision = '', read_at = NULL, read_by = '', read_thread_id = ''
                WHERE task_id = ?
                """,
                (task["taskId"],),
            )

        reopened = TaskLedger(self.task_ledger.path)
        report = reopened.get_report(task["taskId"])
        self.assertFalse(report["userReportRead"])
        self.assertFalse(report["codexReportRead"])
        self.assertEqual(
            [item["taskId"] for item in reopened.list_reports(read_state="unread")],
            [],
        )

    def test_non_failed_final_reports_keep_existing_unread_rules(self) -> None:
        task_ids = []
        for index, status in enumerate(("completed_unreviewed", "returned")):
            task = self.task_ledger.create_task(
                project=self.project,
                document_name=self.file,
                agent_id=self.root_id,
                agent_name=f"worker-{index}",
                instruction=f"{status} task",
                issuer_thread_id="issuer-normal",
                status=status,
            )
            task_ids.append(task["taskId"])
            report = self.task_ledger.sync_report(
                task["taskId"],
                report_text=f"{status} report",
                error_text="",
                report_status=status,
                completed_at=task["completedAt"],
            )
            self.assertFalse(report["reportRead"])
            self.assertTrue(report["reportUnreadEligible"])

        unread = self.task_ledger.list_reports(
            read_state="unread",
            issuer_thread_id="issuer-normal",
        )
        self.assertEqual({report["taskId"] for report in unread}, set(task_ids))

    def test_returned_failed_task_becomes_unread_as_a_reviewable_report(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="failed worker",
            instruction="return this failure",
            issuer_thread_id="issuer-returned",
            status="failed",
            error_text="failed safely",
        )
        self.task_ledger.sync_report(
            task["taskId"],
            report_text="",
            error_text="failed safely",
            report_status="failed",
            completed_at=task["completedAt"],
        )
        self.assertFalse(self.task_ledger.get_report(task["taskId"])["reportRead"])

        self.task_ledger.record_decision(
            task["taskId"],
            accepted=False,
            decision_by="reviewer",
            decision_thread_id="reviewer-thread",
            reason="retry required",
        )
        returned = self.task_ledger.get_report(task["taskId"])
        self.assertEqual(returned["status"], "returned")
        self.assertEqual(returned["reportStatus"], "returned")
        self.assertFalse(returned["reportRead"])
        self.assertTrue(returned["reportUnreadEligible"])

    def test_user_achievement_is_independent_and_resets_for_new_report_or_return(self) -> None:
        def fake_run(**_kwargs: object) -> CodexRunResult:
            return CodexRunResult(
                text="final report v1",
                thread_id="thread-user-achievement",
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=1,
                resumed=False,
                command=["codex"],
            )

        with patch.object(app.CODEX_BRIDGE, "run", side_effect=fake_run):
            sent = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="finish the task",
                    waitForReply=True,
                    issuerThreadId="issuer-user-achievement",
                ),
            )
        task_id = sent["taskId"]

        first = app.management_set_task_user_achievement(
            task_id,
            app.ManagementTaskUserAchievementRequest(
                achieved=True,
                actorLabel="Owner",
                actorThreadId="owner-thread",
            ),
        )
        self.assertTrue(first["changed"])
        self.assertTrue(first["task"]["userAchieved"])
        self.assertEqual(first["task"]["userAchievedBy"], "Owner")
        self.assertTrue(first["task"]["userAchievedAt"])
        self.assertEqual(first["task"]["status"], "completed_unreviewed")
        self.assertFalse(first["task"]["reportRead"])

        unchanged = app.management_set_task_user_achievement(
            task_id,
            app.ManagementTaskUserAchievementRequest(achieved=True, actorLabel="Owner"),
        )
        self.assertFalse(unchanged["changed"])
        self.assertEqual(unchanged["task"]["userAchievedAt"], first["task"]["userAchievedAt"])

        achieved_list = app.management_list_tasks(
            status="all",
            user_achievement="achieved",
            include_legacy=False,
        )
        self.assertEqual([task["taskId"] for task in achieved_list["tasks"]], [task_id])

        current = self.task_ledger.get_task(task_id)
        updated_report = self.task_ledger.sync_report(
            task_id,
            report_text="final report v2",
            error_text="",
            report_status="completed_unreviewed",
            completed_at=current["completedAt"],
        )
        self.assertFalse(updated_report["userAchieved"])
        self.assertEqual(updated_report["userAchievedBy"], "")
        self.assertIn(
            "user_achievement_cleared",
            [event["eventType"] for event in self.task_ledger.events(task_id)],
        )

        accepted = app.management_accept_task(
            task_id,
            app.ManagementTaskDecisionRequest(reason="Codex review passed"),
        )
        self.assertEqual(accepted["task"]["status"], "accepted")
        self.assertFalse(accepted["task"]["userAchieved"])

        app.management_set_task_user_achievement(
            task_id,
            app.ManagementTaskUserAchievementRequest(achieved=True, actorLabel="Owner"),
        )
        returned = app.management_return_task(
            task_id,
            app.ManagementTaskReturnRequest(reason="still incomplete", reviewerLabel="Reviewer"),
        )
        self.assertEqual(returned["task"]["status"], "returned")
        self.assertFalse(returned["task"]["userAchieved"])

    def test_user_achievement_requires_a_final_report(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="still running",
        )
        with self.assertRaises(HTTPException) as denied:
            app.management_set_task_user_achievement(
                task["taskId"],
                app.ManagementTaskUserAchievementRequest(achieved=True),
            )
        self.assertEqual(denied.exception.status_code, 409)

    def test_child_command_acceptance_keeps_parent_task_running_and_carries_task_id(self) -> None:
        child = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[app.ManagementAgentSpec(title="child worker", role="worker")],
            )
        )["created"][0]
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="delegate and aggregate",
            conversation_id=conversation_id,
        )
        prompt = {
            "project": self.project,
            "file": self.file,
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
        }
        run = self.store.start_agent_run(self.project, conversation_id, self.root_id, prompt)
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )

        try:
            with patch.object(app.threading.Thread, "start", return_value=None):
                accepted = app.command_child_powans_impl(
                    self.root_id,
                    app.CommandChildrenRequest(
                        project=self.project,
                        file=self.file,
                        instructions=[app.ChildCommandRequest(childId=child["id"], instruction="return child result")],
                    ),
                    agent_mode=True,
                )
        finally:
            with app.COMMAND_CHILDREN_ACTIVE_LOCK:
                app.COMMAND_CHILDREN_ACTIVE_KEYS.clear()
        self.assertEqual(accepted["delegatedTaskId"], task["taskId"])

        early_prompt = {
            **prompt,
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        early_run = self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            early_prompt,
            output_text=f"children accepted\n{accepted['dispatchSessionId']}",
        )
        early_run = self.store.get_agent_run(self.project, early_run["id"])
        reconciled = self.task_ledger.update_from_run(self.project, early_run)
        self.assertEqual(reconciled["status"], "running")
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))

    def test_child_continuation_relinks_final_report_and_makes_revision_unread(self) -> None:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="legacy delegated task",
            issuer_thread_id="issuer-child-continuation",
            conversation_id=conversation_id,
        )
        dispatch_session_id = "childcmd-0123456789abcdef0123456789abcdef"
        initial_prompt = {
            "project": self.project,
            "file": self.file,
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        initial_run = self.store.start_agent_run(self.project, conversation_id, self.root_id, initial_prompt)
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=initial_run["id"],
        )
        initial_run = self.store.finish_agent_run(
            self.project,
            initial_run["id"],
            "completed",
            initial_prompt,
            output_text=f"子エージェントへの指示を受け付けました。\n{dispatch_session_id}",
        )
        initial_run = self.store.get_agent_run(self.project, initial_run["id"])
        # Reproduce the old bug: the acceptance text was finalized and read.
        self.task_ledger.update_status(task["taskId"], "completed_unreviewed")
        interim_report = self.task_ledger.sync_report(
            task["taskId"],
            report_text=initial_run["outputText"],
            error_text="",
            report_status="completed_unreviewed",
            completed_at=self.task_ledger.get_task(task["taskId"])["completedAt"],
        )
        self.task_ledger.mark_reports_read([task["taskId"]], read_by="reviewer", read_thread_id="issuer")
        self.assertTrue(
            self.task_ledger.get_report(task["taskId"], codex_reader_thread_id="issuer")["reportRead"]
        )

        self.store.create_child_command_session(
            self.project,
            self.file,
            dispatch_session_id,
            self.root_id,
            "",
            {"delegatedTaskId": task["taskId"]},
            1,
        )
        child_return_message = self.store.append_conversation_message_to_conversation(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
            "user",
            "child result",
        )
        self.store.queue_pending_codex_message(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
            child_return_message["id"],
            source="agent-command-child-return",
            payload={
                "taskId": task["taskId"],
                "commandChildren": {"dispatchSessionId": dispatch_session_id},
            },
        )
        final_prompt = {
            "project": self.project,
            "file": self.file,
            "source": "agent-command-child-return",
            "delegatedTaskId": "",  # Legacy data did not carry the task id.
            "commandChildren": {"pendingMessageIds": [child_return_message["id"]]},
        }
        final_run = self.store.start_agent_run(self.project, conversation_id, self.root_id, final_prompt)
        final_run = self.store.finish_agent_run(
            self.project,
            final_run["id"],
            "completed",
            final_prompt,
            output_text="complete aggregated report",
        )

        app.reconcile_task_ledger()
        app.reconcile_running_agent_runs(self.project, self.file)
        repaired = app.management_task_payload(self.task_ledger.get_task(task["taskId"]), detail=True)
        self.assertEqual(repaired["agentRunId"], final_run["id"])
        self.assertEqual(repaired["agentRun"]["outputText"], "complete aggregated report")
        report = self.task_ledger.get_report(task["taskId"])
        self.assertEqual(report["reportText"], "complete aggregated report")
        self.assertFalse(report["reportRead"])
        self.assertNotEqual(report["reportRevision"], interim_report["reportRevision"])
        self.assertEqual(repaired["status"], "completed_unreviewed")

    def test_collect_reports_only_marks_matching_issuer_reports_read(self) -> None:
        task_a = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="issuer A task",
            issuer_thread_id="issuer-a",
            status="completed_unreviewed",
        )
        task_b = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="issuer B task",
            issuer_thread_id="issuer-b",
            status="failed",
            error_text="failed safely",
        )
        self.task_ledger.sync_report(
            task_a["taskId"],
            report_text="report A",
            error_text="",
            report_status=task_a["status"],
            completed_at=task_a["completedAt"],
        )
        self.task_ledger.sync_report(
            task_b["taskId"],
            report_text="",
            error_text="failed safely",
            report_status=task_b["status"],
            completed_at=task_b["completedAt"],
        )
        failed_report = self.task_ledger.get_report(task_b["taskId"])
        self.assertFalse(failed_report["userReportRead"])
        self.assertFalse(failed_report["codexReportRead"])

        collected = app.management_collect_reports(
            app.ManagementReportCollectRequest(
                issuerThreadId="issuer-a",
                readerLabel="Parent Codex",
                readerThreadId="issuer-a",
            )
        )
        self.assertEqual([report["taskId"] for report in collected["reports"]], [task_a["taskId"]])
        self.assertTrue(self.task_ledger.get_report(task_a["taskId"])["reportRead"])
        self.assertFalse(self.task_ledger.get_report(task_b["taskId"])["reportRead"])

    def test_existing_accepted_task_report_migrates_as_read(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="legacy accepted task",
            issuer_thread_id="legacy-issuer",
            status="accepted",
        )
        report = self.task_ledger.sync_report(
            task["taskId"],
            report_text="accepted legacy result",
            error_text="",
            report_status="accepted",
            completed_at=task["completedAt"],
        )
        self.assertFalse(report["userReportRead"])
        self.assertFalse(report["codexReportRead"])

    def test_report_inbox_http_endpoints_return_body_and_persist_read(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="HTTP report task",
            issuer_thread_id="http-issuer",
            issuer_label="HTTP issuer",
            status="completed_unreviewed",
        )
        self.task_ledger.sync_report(
            task["taskId"],
            report_text="HTTP report body",
            error_text="",
            report_status=task["status"],
            completed_at=task["completedAt"],
        )
        client = TestClient(app.app)

        listed = client.get(
            "/api/management/v1/reports",
            params={"read": "unread", "issuerThreadId": "http-issuer", "status": "all"},
        )
        self.assertEqual(listed.status_code, 200)
        self.assertEqual(listed.json()["reports"][0]["reportText"], "HTTP report body")

        marked = client.post(
            f"/api/management/v1/reports/{task['taskId']}/read",
            json={"readerLabel": "HTTP reader", "readerThreadId": "http-reader"},
        )
        self.assertEqual(marked.status_code, 200)
        self.assertTrue(marked.json()["report"]["reportRead"])
        self.assertEqual(self.task_ledger.get_task(task["taskId"])["status"], "completed_unreviewed")

        missing = client.post(
            "/api/management/v1/reports/task-missing/read",
            json={"readerLabel": "HTTP reader", "readerThreadId": "http-reader"},
        )
        self.assertEqual(missing.status_code, 404)
        self.assertEqual(missing.json()["detail"], "Report not found")

    def test_task_ruleset_shadow_api_records_manifest_and_evidence(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="rules worker",
            instruction="gui rules",
            issuer_thread_id="issuer-rules",
        )
        client = TestClient(app.app)
        resolved = client.post(
            "/api/management/v1/rules/resolve",
            json={
                "targetPaths": [r"J:\tools\scripts\research_directives"],
                "workType": "gui",
                "changeType": "implementation",
                "mode": "shadow",
            },
        )
        self.assertEqual(resolved.status_code, 200)
        self.assertTrue(resolved.json()["ruleset"]["rulesetHash"])

        attached = client.post(
            f"/api/management/v1/tasks/{task['taskId']}/ruleset",
            json={
                "targetPaths": [r"J:\tools\scripts\research_directives"],
                "workType": "gui",
                "changeType": "implementation",
                "mode": "shadow",
            },
        )
        self.assertEqual(attached.status_code, 200)
        ruleset = attached.json()["ruleset"]
        self.assertEqual(ruleset["mode"], "shadow")
        self.assertEqual(ruleset["gateStatus"], "warning")
        self.assertGreaterEqual(len(ruleset["checklist"]), 1)

        evidence = client.post(
            f"/api/management/v1/tasks/{task['taskId']}/ruleset/evidence",
            json={"checkId": "ruleset_manifest", "status": "passed", "note": "unit test"},
        )
        self.assertEqual(evidence.status_code, 200)
        self.assertIn("ruleset_manifest", evidence.json()["ruleset"]["evidence"])

    def test_management_reads_do_not_reconcile_or_touch_project_databases(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="read-only worker",
            instruction="read only ledger",
            issuer_thread_id="read-only-issuer",
            status="completed_unreviewed",
        )
        self.task_ledger.sync_report(
            task["taskId"],
            report_text="stable report",
            error_text="diagnostic before read",
            report_status="completed_unreviewed",
            completed_at=task["completedAt"],
        )
        self.task_ledger.set_user_achievement(
            task["taskId"],
            achieved=True,
            actor_label="tester",
        )

        def snapshot() -> tuple:
            with self.task_ledger.connect() as connection:
                task_row = connection.execute(
                    """
                    SELECT status, user_achieved, user_achieved_report_revision,
                           error_text, updated_at
                    FROM delegated_tasks WHERE task_id = ?
                    """,
                    (task["taskId"],),
                ).fetchone()
                report_row = connection.execute(
                    """
                    SELECT report_text, error_text, report_revision, updated_at
                    FROM delegated_task_reports WHERE task_id = ?
                    """,
                    (task["taskId"],),
                ).fetchone()
                event_count = connection.execute(
                    "SELECT COUNT(*) FROM delegated_task_events WHERE task_id = ?",
                    (task["taskId"],),
                ).fetchone()[0]
            with self.store.session(self.project) as connection:
                message_count = connection.execute(
                    "SELECT COUNT(*) FROM conversation_messages"
                ).fetchone()[0]
            return tuple(task_row), tuple(report_row), int(event_count), int(message_count)

        before = snapshot()
        client = TestClient(app.app)
        with patch.object(app, "backfill_management_tasks", side_effect=AssertionError("backfill on read")), patch.object(
            app, "reconcile_task_ledger", side_effect=AssertionError("reconcile on read")
        ), patch.object(self.store, "get_agent_run", side_effect=AssertionError("project DB run read")), patch.object(
            self.store, "conversation_messages_by_id", side_effect=AssertionError("project DB conversation read")
        ):
            self.assertEqual(client.get("/api/management/v1/tasks", params={"status": "all"}).status_code, 200)
            self.assertEqual(client.get("/api/management/v1/reports", params={"status": "all"}).status_code, 200)
            self.assertEqual(client.get(f"/api/management/v1/tasks/{task['taskId']}").status_code, 200)
            collected = client.post(
                "/api/management/v1/reports/collect",
                json={
                    "issuerThreadId": "read-only-issuer",
                    "readerThreadId": "read-only-issuer",
                    "readerLabel": "reader",
                },
            )
            self.assertEqual(collected.status_code, 200)
        after = snapshot()
        self.assertEqual(before[0], after[0])
        self.assertEqual(before[1], after[1])
        self.assertEqual(before[3], after[3])
        self.assertGreaterEqual(after[2], before[2])  # collect may add only a receipt audit event.

    def test_report_revision_and_receipts_ignore_stderr_changes(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="stable report worker",
            instruction="return stable report",
            issuer_thread_id="stable-reader",
            status="completed_unreviewed",
        )
        first = self.task_ledger.sync_report(
            task["taskId"],
            report_text="same final result",
            error_text="stderr first",
            report_status="completed_unreviewed",
            completed_at=task["completedAt"],
        )
        self.task_ledger.mark_reports_read(
            [task["taskId"]],
            read_by="Codex",
            read_thread_id="stable-reader",
        )
        self.task_ledger.mark_reports_user_read([task["taskId"]], read_by="user")
        self.task_ledger.set_user_achievement(task["taskId"], achieved=True, actor_label="user")

        second = self.task_ledger.sync_report(
            task["taskId"],
            report_text="same final result",
            error_text="stderr second and longer",
            report_status="completed_unreviewed",
            completed_at=task["completedAt"],
        )
        current = self.task_ledger.get_report(
            task["taskId"], codex_reader_thread_id="stable-reader"
        )
        self.assertEqual(first["reportRevision"], second["reportRevision"])
        self.assertEqual(current["reportError"], "stderr second and longer")
        self.assertTrue(current["codexReportRead"])
        self.assertTrue(current["userReportRead"])
        self.assertTrue(self.task_ledger.get_task(task["taskId"])["userAchieved"])

    def test_canvas_agent_state_endpoint_reads_task_ledger_projection_only(self) -> None:
        task, run, _conversation_id = self._linked_running_run("projected canvas state")
        self.task_ledger.mark_pid(task["taskId"], 45678)
        self.task_ledger.update_runtime_projection(
            task["taskId"],
            runtime_state="running",
            connection_state="disconnected",
            process_running=True,
            heartbeat_at="2026-07-13T00:00:00.000",
            status_reason="bridge disconnected",
            pid=45678,
        )
        client = TestClient(app.app)
        with patch.object(self.store, "load_document", side_effect=AssertionError("document read")), patch.object(
            app, "reconcile_running_agent_runs", side_effect=AssertionError("runtime reconcile")
        ), patch.object(app.CODEX_BRIDGE, "is_pid_running", side_effect=AssertionError("PID check")):
            response = client.get(
                "/api/agent-runs/running",
                params={"project": self.project, "file": self.file},
            )
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        state = payload["workStates"][0]
        self.assertEqual(state["taskId"], task["taskId"])
        self.assertEqual(state["powanId"], self.root_id)
        self.assertEqual(state["status"], "disconnected")
        self.assertTrue(state["processRunning"])
        self.assertEqual(payload["activeRuns"], [state])
        self.assertEqual(payload["runs"], payload["activeRuns"])
        self.assertEqual(payload["cancelTargets"][0]["targetKind"], "run")
        self.assertEqual(payload["cancelTargets"][0]["targetId"], run["id"])

    def test_canvas_cancel_contract_exposes_task_target_for_early_completed_delegated_parent(self) -> None:
        task, run, conversation_id = self._linked_running_run("run 45 delegated parent shape")
        early_prompt = {
            "project": self.project,
            "file": self.file,
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            early_prompt,
            output_text="children accepted",
        )
        completed_run = self.store.get_agent_run(self.project, run["id"])
        projected_task = self.task_ledger.update_from_run(self.project, completed_run)
        self.assertEqual(projected_task["status"], "running")

        payload = TestClient(app.app).get(
            "/api/agent-runs/running",
            params={"project": self.project, "file": self.file},
        ).json()

        self.assertEqual(payload["workStates"][0]["status"], "completed")
        self.assertEqual(payload["workStates"][0]["taskStatus"], "running")
        self.assertEqual(payload["activeRuns"], [])
        self.assertEqual(len(payload["cancelTargets"]), 1)
        target = payload["cancelTargets"][0]
        self.assertEqual(target["targetKind"], "task")
        self.assertEqual(target["targetId"], task["taskId"])
        self.assertEqual(target["conversationId"], conversation_id)
        self.assertIsNone(target["activeRun"])
        self.assertNotEqual(target["targetId"], run["id"])

    def test_canvas_cancel_contract_exposes_exact_live_direct_run(self) -> None:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {"project": self.project, "file": self.file, "source": "canvas"},
        )
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="exact live direct run",
            conversation_id=conversation_id,
            agent_run_id=run["id"],
            status="running",
        )
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        self.assertTrue(app.CODEX_BRIDGE.begin_active_run(
            project=self.project,
            document_name=self.file,
            node_id=self.root_id,
            run_id=run["id"],
        ))
        try:
            app.apply_codex_state_observation(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                observation={
                    "stateEvent": "process.started",
                    "runtimeState": "running",
                    "attemptNo": 1,
                    "pid": 45679,
                    "processRunning": True,
                    "heartbeatAt": "2026-07-14T06:00:00.000+09:00",
                },
                source="test:live-direct-run",
            )
            client = TestClient(app.app)
            payload = client.get(
                "/api/agent-runs/running",
                params={"project": self.project, "file": self.file},
            ).json()
            self.assertEqual(payload["cancelTargets"][0]["targetKind"], "run")
            self.assertEqual(payload["cancelTargets"][0]["targetId"], run["id"])
            self.assertEqual(payload["cancelTargets"][0]["conversationId"], conversation_id)
            self.assertEqual(payload["activeRuns"][0]["id"], run["id"])
            with patch.object(app.CODEX_BRIDGE, "cancel", return_value={"cancelled": False, "running": False}):
                response = client.post(
                    f"/api/management/v1/runs/{run['id']}/cancel",
                    json={"project": self.project, "file": self.file, "reason": "conversation-cancel-button"},
                )
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json()["cancelled"])
            self.assertEqual(response.json()["targetKind"], "run")
            self.assertEqual(response.json()["targetId"], run["id"])
        finally:
            app.CODEX_BRIDGE.end_active_run(
                project=self.project,
                document_name=self.file,
                node_id=self.root_id,
                run_id=run["id"],
            )

    def test_canvas_cancel_contract_never_exposes_completed_run(self) -> None:
        task, run, _conversation_id = self._linked_running_run("ordinary completed run")
        self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            {
                "project": self.project,
                "file": self.file,
                "delegatedTaskId": task["taskId"],
            },
            output_text="done",
        )
        completed_run = self.store.get_agent_run(self.project, run["id"])
        self.task_ledger.update_from_run(self.project, completed_run)

        payload = TestClient(app.app).get(
            "/api/agent-runs/running",
            params={"project": self.project, "file": self.file},
        ).json()

        self.assertEqual(payload["workStates"][0]["status"], "completed")
        self.assertEqual(payload["workStates"][0]["taskStatus"], "completed_unreviewed")
        self.assertEqual(payload["activeRuns"], [])
        self.assertEqual(payload["cancelTargets"], [])

    def test_management_cancel_returns_completed_db_truth_when_bridge_kill_loses_terminal_race(self) -> None:
        task, run, _conversation_id = self._linked_running_run("completion wins cancel race")

        def complete_before_cancel_commit(**_kwargs) -> dict:
            app.finalize_agent_run_state(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                status="completed",
                terminal_event="turn.completed",
                prompt_payload={},
                output_text="completed before cancel commit",
            )
            return {
                "cancelled": True,
                "running": True,
                "pid": 12345,
                "treeKill": True,
                "runId": run["id"],
            }

        client = TestClient(app.app)
        with patch.object(app.CODEX_BRIDGE, "cancel", side_effect=complete_before_cancel_commit) as bridge_cancel, patch.object(
            self.store,
            "cancel_child_command_dispatches_for_run",
        ) as cancel_dispatches, patch.object(
            app,
            "cancel_pending_codex_messages_for_nodes",
        ) as cancel_pending:
            response = client.post(
                f"/api/management/v1/runs/{run['id']}/cancel",
                json={"project": self.project, "file": self.file, "reason": "race regression"},
            )

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertFalse(payload["cancelled"])
        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["terminalEvent"], "turn.completed")
        self.assertEqual(payload["run"]["status"], "completed")
        self.assertEqual(payload["run"]["terminalEvent"], "turn.completed")
        self.assertTrue(payload["bridge"]["cancelled"])
        bridge_cancel.assert_called_once_with(
            project=self.project,
            document_name=self.file,
            node_id=self.root_id,
            run_id=run["id"],
        )
        cancel_dispatches.assert_not_called()
        cancel_pending.assert_not_called()
        self.assertEqual(self.store.get_agent_run(self.project, run["id"])["status"], "completed")
        self.assertEqual(self.task_ledger.get_task(task["taskId"])["status"], "completed_unreviewed")

    def test_cancel_all_reports_each_run_from_db_when_completion_wins_cancel_race(self) -> None:
        _task, run, _conversation_id = self._linked_running_run("cancel-all completion race")

        def complete_before_cancel_commit(**_kwargs) -> dict:
            app.finalize_agent_run_state(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                status="completed",
                terminal_event="turn.completed",
                prompt_payload={},
                output_text="cancel-all completion won",
            )
            return {
                "cancelled": True,
                "running": True,
                "pid": 12345,
                "treeKill": True,
                "runId": run["id"],
            }

        with patch.object(app.CODEX_BRIDGE, "cancel", side_effect=complete_before_cancel_commit), patch.object(
            self.store,
            "cancel_child_command_dispatches_for_run",
        ) as cancel_dispatches:
            payload = app.cancel_all_agent_runs(self.project, self.file)

        self.assertEqual(payload["status"], "completed")
        self.assertEqual(payload["cancelledRuns"], 0)
        self.assertEqual(len(payload["results"]), 1)
        result = payload["results"][0]
        self.assertFalse(result["cancelledRun"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["terminalEvent"], "turn.completed")
        self.assertEqual(result["run"]["terminalEvent"], "turn.completed")
        cancel_dispatches.assert_not_called()

    def test_stop_child_agents_does_not_count_bridge_kill_after_db_completed(self) -> None:
        child = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[app.ManagementAgentSpec(title="race child", role="worker")],
            )
        )["created"][0]
        conversation_id = self.store.active_conversation_id(self.project, self.file, child["id"])
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            child["id"],
            {"project": self.project, "file": self.file, "source": "command-child"},
        )
        app.apply_codex_state_observation(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            observation={
                "stateEvent": "run.registered",
                "runtimeState": "starting",
                "attemptNo": 1,
                "processRunning": False,
                "connectionState": "starting",
            },
            source="test:child-run-registered",
        )
        started = app.apply_codex_state_observation(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            observation={
                "stateEvent": "process.started",
                "runtimeState": "running",
                "attemptNo": 1,
                "pid": 12345,
                "processCreationMarker": "test-process-marker",
                "processRunning": True,
                "connectionState": "connected",
            },
            source="test:child-process-started",
        )
        run = started["run"]

        def complete_before_cancel_commit(**_kwargs) -> dict:
            app.finalize_agent_run_state(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                status="completed",
                terminal_event="turn.completed",
                prompt_payload={},
                output_text="child completed before cancellation commit",
            )
            return {
                "cancelled": True,
                "running": True,
                "pid": 12345,
                "treeKill": True,
                "runId": run["id"],
            }

        with patch.object(app.CODEX_BRIDGE, "cancel", side_effect=complete_before_cancel_commit), patch.object(
            self.store,
            "cancel_child_command_dispatches_for_run",
        ) as cancel_run_dispatches:
            payload = app.stop_child_agents_response(
                self.root_id,
                app.StopChildAgentsRequest(
                    project=self.project,
                    file=self.file,
                    children=[app.ChildAgentTargetSpec(childId=child["id"])],
                    reason="race regression",
                ),
            )

        self.assertEqual(payload["cancelledRuns"], 0)
        self.assertEqual(len(payload["results"]), 1)
        result = payload["results"][0]
        self.assertFalse(result["cancelledRun"])
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["terminalEvent"], "turn.completed")
        cancel_run_dispatches.assert_not_called()

    def test_actual_active_runs_drive_parent_child_execution_display_without_child_task(self) -> None:
        child = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[app.ManagementAgentSpec(title="10枠演出プリセット担当", role="developer")],
            )
        )["created"][0]
        parent_task, parent_run, parent_conversation_id = self._linked_running_run(
            "スキン、音声、基本リストのチェックボックスを作る"
        )
        parent_prompt = {
            "project": self.project,
            "file": self.file,
            "source": "management-api",
            "delegatedTaskId": parent_task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        self.store.finish_agent_run(
            self.project,
            parent_run["id"],
            "completed",
            parent_prompt,
            output_text="child accepted",
        )
        completed_parent = self.store.get_agent_run(self.project, parent_run["id"])
        self.task_ledger.update_from_run(self.project, completed_parent)

        child_conversation_id = self.store.active_conversation_id(self.project, self.file, child["id"])
        child_run = self.store.start_agent_run(
            self.project,
            child_conversation_id,
            child["id"],
            {
                "project": self.project,
                "file": self.file,
                "source": "command-child",
                "delegatedTaskId": "",
            },
        )
        child_task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=child["id"],
            agent_name=child["title"],
            instruction="child execution",
            issuer_kind="agent",
            issuer_label="root agent",
            conversation_id=child_conversation_id,
            agent_run_id=child_run["id"],
            status="running",
        )
        self.task_ledger.mark_running(
            child_task["taskId"],
            conversation_id=child_conversation_id,
            agent_run_id=child_run["id"],
        )
        self.assertTrue(app.CODEX_BRIDGE.begin_active_run(
            project=self.project,
            document_name=self.file,
            node_id=child["id"],
            run_id=child_run["id"],
        ))
        try:
            app.apply_codex_state_observation(
                project=self.project,
                file=self.file,
                run_id=child_run["id"],
                observation={
                    "stateEvent": "process.started",
                    "runtimeState": "running",
                    "attemptNo": 1,
                    "pid": 45680,
                    "processRunning": True,
                    "heartbeatAt": "2026-07-14T06:00:00.000+09:00",
                },
                source="test:child-run-projection",
            )
            payload = TestClient(app.app).get(
                "/api/agent-runs/running",
                params={"project": self.project, "file": self.file},
            ).json()
            self.assertEqual([run["powanId"] for run in payload["activeRuns"]], [child["id"]])
            states_by_agent = {state["powanId"]: state for state in payload["workStates"]}
            self.assertEqual(set(states_by_agent), {self.root_id, child["id"]})
            self.assertEqual(states_by_agent[self.root_id]["status"], "completed")
            self.assertEqual(states_by_agent[self.root_id]["taskStatus"], "running")
            targets = {(target["targetKind"], target["targetId"]) for target in payload["cancelTargets"]}
            self.assertIn(("run", child_run["id"]), targets)
            self.assertIn(("task", parent_task["taskId"]), targets)

            parent_chat = app.live_conversation_payload(
                self.project,
                self.file,
                self.root_id,
                parent_conversation_id,
            )
            child_chat = app.live_conversation_payload(
                self.project,
                self.file,
                child["id"],
                child_conversation_id,
            )
            self.assertIsNone(parent_chat["activeRun"])
            self.assertEqual(child_chat["activeRun"]["id"], child_run["id"])

            agents = app.management_agents_response(self.project, self.file)["agents"]
            agents_by_id = {agent["id"]: agent for agent in agents}
            self.assertEqual(agents_by_id[self.root_id]["status"], "idle")
            self.assertIsNone(agents_by_id[self.root_id]["activeRun"])
            self.assertEqual(agents_by_id[self.root_id]["workflowState"]["status"], "completed")
            self.assertEqual(agents_by_id[self.root_id]["workflowState"]["taskStatus"], "running")
            self.assertEqual(agents_by_id[child["id"]]["status"], "running")
            self.assertEqual(agents_by_id[child["id"]]["activeRun"]["id"], child_run["id"])
            self.assertEqual(agents_by_id[child["id"]]["workflowState"]["status"], "running")
        finally:
            app.CODEX_BRIDGE.end_active_run(
                project=self.project,
                document_name=self.file,
                node_id=child["id"],
                run_id=child_run["id"],
            )

    def test_task_cancel_keeps_task_running_when_run_cancel_is_not_confirmed(self) -> None:
        task, run, _conversation_id = self._linked_running_run("unconfirmed cancellation")
        client = TestClient(app.app)
        with patch.object(
            app,
            "management_cancel_run",
            return_value={"status": "running", "cancelled": False, "targetKind": "run", "targetId": run["id"]},
        ):
            response = client.post(
                f"/api/management/v1/tasks/{task['taskId']}/cancel",
                json={"reason": "conversation-cancel-button"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()["cancelled"])
        self.assertEqual(response.json()["status"], "running")
        self.assertEqual(self.task_ledger.get_task(task["taskId"])["status"], "running")

    def test_task_only_cancel_does_not_request_completed_run_or_cascade_to_child(self) -> None:
        child = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId=self.root_id,
                agents=[app.ManagementAgentSpec(title="continuing child", role="developer")],
            )
        )["created"][0]
        parent_task, parent_run, _conversation_id = self._linked_running_run("delegated parent")
        parent_prompt = {
            "project": self.project,
            "file": self.file,
            "source": "management-api",
            "delegatedTaskId": parent_task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        self.store.finish_agent_run(
            self.project,
            parent_run["id"],
            "completed",
            parent_prompt,
            output_text="child accepted",
        )
        completed_parent_run = self.store.get_agent_run(self.project, parent_run["id"])
        self.task_ledger.update_from_run(self.project, completed_parent_run)

        child_conversation_id = self.store.active_conversation_id(self.project, self.file, child["id"])
        child_task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=child["id"],
            agent_name="continuing child",
            instruction="continue independently",
            parent_task_id=parent_task["taskId"],
            conversation_id=child_conversation_id,
        )
        child_run = self.store.start_agent_run(
            self.project,
            child_conversation_id,
            child["id"],
            {
                "project": self.project,
                "file": self.file,
                "source": "management-api",
                "delegatedTaskId": child_task["taskId"],
            },
        )
        self.task_ledger.mark_running(
            child_task["taskId"],
            conversation_id=child_conversation_id,
            agent_run_id=child_run["id"],
        )

        client = TestClient(app.app)
        with patch.object(app, "management_cancel_run", side_effect=AssertionError("completed run request")), patch.object(
            self.store,
            "cancel_child_command_dispatches_for_run",
            side_effect=AssertionError("child cascade"),
        ), patch.object(
            app,
            "cancel_pending_codex_messages_for_nodes",
            side_effect=AssertionError("pending cascade"),
        ), patch.object(
            app,
            "log_server_event",
        ) as log_event:
            response = client.post(
                f"/api/management/v1/tasks/{parent_task['taskId']}/cancel",
                json={"reason": "conversation-cancel-button"},
            )

        self.assertEqual(response.status_code, 200)
        result = response.json()
        self.assertTrue(result["cancelled"])
        self.assertTrue(result["taskOnly"])
        self.assertEqual(result["targetKind"], "task")
        self.assertEqual(self.task_ledger.get_task(parent_task["taskId"])["status"], "cancelled")
        self.assertEqual(self.task_ledger.get_task(child_task["taskId"])["status"], "running")
        self.assertEqual(self.store.get_agent_run(self.project, child_run["id"])["status"], "starting")
        cancel_log = next(
            call.args[2]
            for call in log_event.call_args_list
            if len(call.args) >= 3 and call.args[1] == "conversation-cancel-target-result"
        )
        self.assertEqual(cancel_log["targetKind"], "task")
        self.assertEqual(cancel_log["targetId"], parent_task["taskId"])
        self.assertEqual(cancel_log["project"], self.project)
        self.assertEqual(cancel_log["nodeId"], self.root_id)
        self.assertEqual(cancel_log["result"], "task-only-cancelled")
        self.assertEqual(cancel_log["reason"], "conversation-cancel-button")

        refreshed = client.get(
            "/api/agent-runs/running",
            params={"project": self.project, "file": self.file},
        ).json()
        parent_targets = [target for target in refreshed["cancelTargets"] if target["powanId"] == self.root_id]
        self.assertEqual(parent_targets, [])

    def test_canvas_agent_state_prefers_new_unlinked_task_over_old_run(self) -> None:
        old_task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="same agent",
            instruction="old completed run",
        )
        self.task_ledger.mark_running(old_task["taskId"], conversation_id=1, agent_run_id=999)
        self.task_ledger.update_status(old_task["taskId"], "completed_unreviewed")
        new_task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="same agent",
            instruction="new task before run link",
        )
        with self.task_ledger.connect() as connection:
            connection.execute(
                "UPDATE delegated_tasks SET created_at = ? WHERE task_id = ?",
                ("2026-01-01T00:00:00.000", old_task["taskId"]),
            )
            connection.execute(
                "UPDATE delegated_tasks SET created_at = ? WHERE task_id = ?",
                ("2026-01-01T00:00:01.000", new_task["taskId"]),
            )

        states = self.task_ledger.list_agent_states(self.project, self.file)

        self.assertEqual(len(states), 1)
        self.assertEqual(states[0]["taskId"], new_task["taskId"])
        self.assertEqual(states[0]["status"], "queued")
        self.assertIsNone(states[0]["id"])

    def test_user_and_codex_report_receipts_are_independent_per_revision_and_thread(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="receipt worker",
            instruction="return a versioned report",
            issuer_thread_id="codex-a",
            status="completed_unreviewed",
        )
        first = self.task_ledger.sync_report(
            task["taskId"],
            report_text="revision one",
            error_text="",
            report_status="completed_unreviewed",
            completed_at=task["completedAt"],
        )
        self.assertFalse(first["userReportRead"])
        self.assertFalse(first["codexReportRead"])

        user_reports, user_changed = self.task_ledger.mark_reports_user_read(
            [task["taskId"]],
            read_by="Canvasユーザー",
        )
        self.assertEqual(user_changed, [task["taskId"]])
        self.assertTrue(user_reports[0]["userReportRead"])
        self.assertFalse(user_reports[0]["codexReportRead"])

        # 通常の取得と一覧はreceiptを変更しない。
        self.task_ledger.get_report(task["taskId"], codex_reader_thread_id="codex-a")
        self.task_ledger.list_reports(
            read_state="unread",
            read_scope="codex",
            codex_reader_thread_id="codex-a",
        )
        before_codex = self.task_ledger.get_report(
            task["taskId"], codex_reader_thread_id="codex-a"
        )
        self.assertTrue(before_codex["userReportRead"])
        self.assertFalse(before_codex["codexReportRead"])

        codex_reports, codex_changed = self.task_ledger.mark_reports_read(
            [task["taskId"]],
            read_by="Management Codex A",
            read_thread_id="codex-a",
        )
        self.assertEqual(codex_changed, [task["taskId"]])
        self.assertTrue(codex_reports[0]["userReportRead"])
        self.assertTrue(codex_reports[0]["codexReportRead"])
        self.assertTrue(codex_reports[0]["reportRead"])
        self.assertEqual(codex_reports[0]["reportReadScope"], "codex")

        other_codex = self.task_ledger.get_report(
            task["taskId"], codex_reader_thread_id="codex-b"
        )
        self.assertTrue(other_codex["userReportRead"])
        self.assertFalse(other_codex["codexReportRead"])
        self.assertTrue(other_codex["codexReportReadAny"])

        revised = self.task_ledger.sync_report(
            task["taskId"],
            report_text="revision two",
            error_text="",
            report_status="completed_unreviewed",
            completed_at=task["completedAt"],
        )
        self.assertNotEqual(revised["reportRevision"], first["reportRevision"])
        self.assertFalse(revised["userReportRead"])
        self.assertFalse(
            self.task_ledger.get_report(
                task["taskId"], codex_reader_thread_id="codex-a"
            )["codexReportRead"]
        )

    def test_receipt_migration_distinguishes_legacy_canvas_and_codex_reads(self) -> None:
        ui_task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="legacy ui worker",
            instruction="legacy ui read",
            issuer_thread_id="legacy-ui-issuer",
            status="completed_unreviewed",
        )
        api_task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="legacy api worker",
            instruction="legacy api read",
            issuer_thread_id="legacy-api-reader",
            status="completed_unreviewed",
        )
        for task, body in ((ui_task, "ui report"), (api_task, "api report")):
            self.task_ledger.sync_report(
                task["taskId"],
                report_text=body,
                error_text="",
                report_status="completed_unreviewed",
                completed_at=task["completedAt"],
            )
        self.task_ledger.mark_reports_read(
            [api_task["taskId"]],
            read_by="Legacy Codex",
            read_thread_id="legacy-api-reader",
        )
        with self.task_ledger.connect() as connection:
            ui_report = connection.execute(
                "SELECT report_revision, updated_at FROM delegated_task_reports WHERE task_id = ?",
                (ui_task["taskId"],),
            ).fetchone()
            connection.execute(
                """
                UPDATE delegated_task_reports
                SET read_revision = report_revision, read_at = ?, read_by = 'Canvasユーザー', read_thread_id = ''
                WHERE task_id = ?
                """,
                (ui_report["updated_at"], ui_task["taskId"]),
            )
            self.task_ledger._event(
                connection,
                ui_task["taskId"],
                "report_read",
                actor_kind="user",
                actor_label="Canvasユーザー",
                created_at=str(ui_report["updated_at"]),
                payload={"reportRevision": str(ui_report["report_revision"])},
            )
            connection.execute("DELETE FROM delegated_task_report_receipts")

        migrated = TaskLedger(self.task_ledger.path)
        ui_report = migrated.get_report(
            ui_task["taskId"], codex_reader_thread_id="legacy-ui-issuer"
        )
        api_report = migrated.get_report(
            api_task["taskId"], codex_reader_thread_id="legacy-api-reader"
        )
        self.assertTrue(ui_report["userReportRead"])
        self.assertFalse(ui_report["codexReportRead"])
        self.assertFalse(api_report["userReportRead"])
        self.assertTrue(api_report["codexReportRead"])

    def test_task_ledger_startup_reconciles_orphaned_queue(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="queued before restart",
        )
        summary = app.codex_state_monitor_pass(startup=True)
        self.assertEqual(summary["repaired"], 1)
        repaired = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired["status"], "failed")
        self.assertIn("restarted", repaired["errorText"])

    def test_startup_fails_unlinked_task_without_trusting_pid_only(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="process survived restart",
        )
        self.task_ledger.mark_pid(task["taskId"], 43210)

        with patch.object(app.CODEX_BRIDGE, "is_pid_running", return_value=True):
            first = app.codex_state_monitor_pass(startup=True)
            second = app.codex_state_monitor_pass(startup=True)

        projected = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(first["repaired"], 1)
        self.assertEqual(second["repaired"], 0)
        self.assertEqual(projected["status"], "failed")
        self.assertEqual(projected["connectionState"], "stopped")
        self.assertFalse(projected["processRunning"])
        self.assertIn("linked", projected["statusReason"])

    def test_startup_fails_missing_run_without_trusting_pid_only(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="run row disappeared",
        )
        self.task_ledger.mark_running(task["taskId"], conversation_id=1, agent_run_id=99999)
        self.task_ledger.mark_pid(task["taskId"], 43211)

        with patch.object(app.CODEX_BRIDGE, "is_pid_running", return_value=True):
            summary = app.codex_state_monitor_pass(startup=True)

        projected = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(summary["repaired"], 1)
        self.assertEqual(projected["status"], "failed")
        self.assertEqual(projected["connectionState"], "stopped")
        self.assertFalse(projected["processRunning"])
        self.assertIn("agent run", projected["statusReason"])

    def test_task_detail_limits_audit_events_without_changing_total(self) -> None:
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="event-heavy worker",
            instruction="return bounded detail",
        )
        for index in range(250):
            self.task_ledger.update_status(
                task["taskId"],
                "running",
                event_type=f"test_event_{index}",
            )

        before_count = self.task_ledger.event_count(task["taskId"])
        response = TestClient(app.app).get(f"/api/management/v1/tasks/{task['taskId']}")
        after_count = self.task_ledger.event_count(task["taskId"])

        self.assertEqual(response.status_code, 200)
        payload = response.json()["task"]
        self.assertEqual(before_count, after_count)
        self.assertEqual(payload["eventCount"], before_count)
        self.assertTrue(payload["eventsTruncated"])
        self.assertEqual(len(payload["events"]), 200)
        self.assertEqual(payload["events"][-1]["eventType"], "test_event_249")

    def test_startup_reconciles_terminal_completed_run_with_saved_output(self) -> None:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="recover terminal run",
            conversation_id=conversation_id,
        )
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {
                "project": self.project,
                "file": self.file,
                "source": "management-api",
                "delegatedTaskId": task["taskId"],
            },
        )
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        output_path = self.root / "completed-output.txt"
        output_path.write_text("正式な回収報告", encoding="utf-8")
        self.store.update_agent_run_runtime(
            self.project,
            run["id"],
            {
                "pid": 12345,
                "processCreationMarker": "win-filetime:1",
                "outputPath": str(output_path),
                "terminalEvent": "turn.completed",
            },
        )
        self.store.set_agent_run_pid(self.project, run["id"], 12345)

        with patch.object(app.CODEX_BRIDGE, "is_pid_running", return_value=False):
            live = app.reconcile_running_agent_runs(self.project, self.file)

        self.assertEqual(live, [])
        recovered = self.store.get_agent_run(self.project, run["id"])
        self.assertEqual(recovered["status"], "completed")
        self.assertEqual(recovered["outputText"], "正式な回収報告")
        repaired_task = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired_task["status"], "completed_unreviewed")
        payload = app.management_task_payload(repaired_task, detail=True)
        self.assertTrue(payload["reportAvailable"])
        messages = self.store.conversation_messages_by_id(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
        )["messages"]
        self.assertEqual(messages[-1]["role"], "assistant")
        self.assertEqual(messages[-1]["text"], "正式な回収報告")

    def _linked_running_run(self, instruction: str = "state machine test") -> tuple[dict, dict, int]:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction=instruction,
            conversation_id=conversation_id,
        )
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            {
                "project": self.project,
                "file": self.file,
                "source": "management-api",
                "delegatedTaskId": task["taskId"],
            },
        )
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        app.apply_codex_state_observation(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            task_id=task["taskId"],
            observation={
                "stateEvent": "run.registered",
                "runtimeState": "starting",
                "attemptNo": 1,
                "processRunning": False,
                "connectionState": "starting",
            },
            source="test:run-registered",
        )
        transition = app.apply_codex_state_observation(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            task_id=task["taskId"],
            observation={
                "stateEvent": "process.started",
                "runtimeState": "running",
                "attemptNo": 1,
                "pid": 12345,
                "processCreationMarker": "test-process-marker",
                "processRunning": True,
                "connectionState": "connected",
                "heartbeatAt": datetime.now().astimezone().isoformat(timespec="milliseconds"),
            },
            source="test:process-started",
        )
        run = transition.get("run") or self.store.get_agent_run(self.project, run["id"])
        return task, run, conversation_id

    def test_terminal_commit_failure_does_not_emit_completion_message(self) -> None:
        task, run, conversation_id = self._linked_running_run("terminal commit must win")
        with patch.object(self.store, "apply_codex_state_transition", side_effect=sqlite3.OperationalError("locked")):
            with self.assertRaises(sqlite3.OperationalError):
                app.finalize_agent_run_state(
                    project=self.project,
                    file=self.file,
                    run_id=run["id"],
                    status="completed",
                    terminal_event="turn.completed",
                    prompt_payload={},
                    output_text="must not display",
                )
        self.assertEqual(self.store.get_agent_run(self.project, run["id"])["status"], "running")
        self.assertEqual(self.task_ledger.get_task(task["taskId"])["status"], "running")
        messages = self.store.conversation_messages_by_id(
            self.project, self.file, self.root_id, conversation_id
        )["messages"]
        self.assertFalse(any(message.get("kind") == "run_terminal_committed" for message in messages))

    def test_completion_display_failure_does_not_roll_back_run_task_or_report(self) -> None:
        task, run, _conversation_id = self._linked_running_run("display failure after commit")
        with patch.object(
            self.store,
            "append_agent_run_terminal_message_once",
            side_effect=sqlite3.OperationalError("display write failed"),
        ):
            finished = app.finalize_agent_run_state(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                status="completed",
                terminal_event="turn.completed",
                prompt_payload={},
                output_text="durable result",
            )
        self.assertEqual(finished["status"], "completed")
        self.assertEqual(self.task_ledger.get_task(task["taskId"])["status"], "completed_unreviewed")
        report = self.task_ledger.get_report(task["taskId"])
        self.assertIsNotNone(report)
        self.assertEqual(report["reportText"], "durable result")

    def test_duplicate_terminal_event_and_finalize_commit_one_exact_assistant_message(self) -> None:
        _task, run, conversation_id = self._linked_running_run("duplicate terminal")
        for _ in range(2):
            self.store.record_agent_run_terminal(
                self.project,
                run["id"],
                "turn.completed",
                output_state="ready",
                payload={"duplicate": True},
            )
            app.finalize_agent_run_state(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                status="completed",
                terminal_event="turn.completed",
                prompt_payload={},
                output_text="only once",
            )
            app.reconcile_terminal_consumers(
                self.project,
                self.file,
                run_id=run["id"],
                source="test:exact-display",
                display={
                    "role": "assistant",
                    "text": "converted only once",
                    "source": "test",
                    "kind": "assistant_reply",
                },
            )
        messages = self.store.conversation_messages_by_id(
            self.project, self.file, self.root_id, conversation_id
        )["messages"]
        terminal_messages = [message for message in messages if message.get("kind") == "assistant_reply"]
        self.assertEqual(len(terminal_messages), 1)
        self.assertEqual(terminal_messages[0]["runId"], run["id"])
        self.assertEqual(terminal_messages[0]["text"], "converted only once")
        self.assertFalse(any(message.get("kind") == "run_terminal_committed" for message in messages))
        with self.store.session(self.project) as connection:
            event_count = connection.execute(
                "SELECT COUNT(*) FROM agent_run_events WHERE run_id = ? AND event_key = 'terminal'",
                (run["id"],),
            ).fetchone()[0]
        self.assertEqual(event_count, 1)

    def test_first_cancelled_terminal_wins_over_late_completed_result_and_display(self) -> None:
        def fake_run(**kwargs: object) -> CodexRunResult:
            callback = kwargs["on_runtime_update"]
            callback(
                {
                    "stateEvent": "run.terminal",
                    "runtimeState": "cancelled",
                    "attemptNo": 1,
                    "terminalCandidate": "turn.cancelled",
                    "terminalEvent": "turn.cancelled",
                    "processRunning": False,
                    "errorText": "cancelled first",
                }
            )
            return CodexRunResult(
                text="late completed text",
                thread_id="thread-late-completed",
                returncode=0,
                stdout="",
                stderr="",
                duration_ms=1,
                resumed=False,
                command=["codex"],
                terminal_event="turn.completed",
            )

        with patch.object(app.CODEX_BRIDGE, "run", side_effect=fake_run):
            result = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="cancel wins",
                    waitForReply=True,
                ),
            )

        self.assertTrue(result["cancelled"])
        self.assertEqual(result["task"]["status"], "cancelled")
        messages = self.store.list_conversation_messages(
            self.project, self.file, self.root_id
        )["messages"]
        terminal_messages = [message for message in messages if message.get("runId")]
        self.assertEqual([message["kind"] for message in terminal_messages], ["codex_cancelled"])
        run = self.store.get_agent_run(self.project, int(result["agentRun"]["id"]))
        self.assertEqual(run["terminalEvent"], "turn.cancelled")

    def test_first_completed_terminal_wins_over_late_failed_result_and_display(self) -> None:
        def fake_run(**kwargs: object) -> CodexRunResult:
            callback = kwargs["on_runtime_update"]
            callback(
                {
                    "stateEvent": "run.terminal",
                    "runtimeState": "completed",
                    "attemptNo": 1,
                    "terminalCandidate": "turn.completed",
                    "terminalEvent": "turn.completed",
                    "processRunning": False,
                    "outputState": "ready",
                    "outputText": "durable completed text",
                }
            )
            return CodexRunResult(
                text="",
                thread_id="thread-late-failed",
                returncode=1,
                stdout="",
                stderr="late failure",
                duration_ms=1,
                resumed=False,
                command=["codex"],
                terminal_event="turn.failed",
            )

        with patch.object(app.CODEX_BRIDGE, "run", side_effect=fake_run):
            result = app.management_message_agent(
                self.root_id,
                app.ManagementAgentMessageRequest(
                    project=self.project,
                    file=self.file,
                    text="completed wins",
                    waitForReply=True,
                ),
            )

        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["assistantMessage"]["text"], "durable completed text")
        messages = self.store.list_conversation_messages(
            self.project, self.file, self.root_id
        )["messages"]
        terminal_messages = [message for message in messages if message.get("runId")]
        self.assertEqual([message["kind"] for message in terminal_messages], ["assistant_reply"])

    def test_terminal_display_contract_mismatch_remains_pending(self) -> None:
        _task, run, _conversation_id = self._linked_running_run("display contract")
        app.finalize_agent_run_state(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            status="cancelled",
            terminal_event="turn.cancelled",
            prompt_payload={},
            error_text="cancelled",
        )
        result = app.reconcile_terminal_consumers(
            self.project,
            self.file,
            run_id=run["id"],
            display={
                "role": "assistant",
                "text": "wrong completed display",
                "source": "test",
                "kind": "assistant_reply",
            },
        )
        self.assertEqual(result["results"][0]["display"], "pending")
        consumer = self.store.get_terminal_consumer(self.project, run["id"])
        self.assertTrue(consumer["displayPending"])

    def test_late_different_terminal_is_acknowledged_as_superseded(self) -> None:
        _task, run, _conversation_id = self._linked_running_run("late terminal ack")
        app.apply_codex_state_observation(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            observation={
                "stateEvent": "run.terminal",
                "runtimeState": "cancelled",
                "attemptNo": 1,
                "terminalCandidate": "turn.cancelled",
                "terminalEvent": "turn.cancelled",
                "processRunning": False,
            },
            source="test:first-terminal",
        )
        late_observation = {
            "stateEvent": "run.terminal",
            "runtimeState": "completed",
            "attemptNo": 1,
            "terminalCandidate": "turn.completed",
            "terminalEvent": "turn.completed",
            "processRunning": False,
        }
        transition = app.apply_codex_state_observation(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            observation=late_observation,
            source="test:late-terminal",
        )
        acknowledgement = app.require_codex_bridge_observation_ack(
            late_observation,
            transition,
        )
        self.assertTrue(acknowledgement["accepted"])
        self.assertTrue(acknowledgement["observationSuperseded"])
        self.assertEqual(acknowledgement["run"]["terminalEvent"], "turn.cancelled")

    def test_task_ledger_reconcile_does_not_bypass_terminal_outbox_consumers(self) -> None:
        _task, run, _conversation_id = self._linked_running_run("ledger no bypass")
        app.finalize_agent_run_state(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            status="completed",
            terminal_event="turn.completed",
            prompt_payload={},
            output_text="durable terminal output",
        )
        with (
            patch.object(self.task_ledger, "sync_report") as sync_report,
            patch.object(
                self.store,
                "append_conversation_message_to_conversation",
            ) as append_message,
        ):
            app.reconcile_task_ledger()
        sync_report.assert_not_called()
        append_message.assert_not_called()

    def test_projection_failure_keeps_report_and_display_debt_until_monitor_retry(self) -> None:
        task, run, conversation_id = self._linked_running_run("projection retry")
        self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            {"source": "conversation", "userText": "projection retry"},
            output_text="retry recovered output",
        )

        with (
            patch.object(
                self.task_ledger,
                "apply_run_projection",
                side_effect=RuntimeError("projection unavailable"),
            ),
            patch.object(self.task_ledger, "sync_report") as sync_report,
        ):
            first = app.reconcile_terminal_consumers(
                self.project,
                self.file,
                run_id=run["id"],
                source="test:projection-failure",
                display={
                    "role": "assistant",
                    "text": "converted retry output",
                    "source": "test",
                    "kind": "assistant_reply",
                },
            )

        self.assertEqual(first["results"][0]["projection"], "pending")
        self.assertEqual(first["results"][0]["report"], "pending")
        self.assertEqual(first["results"][0]["display"], "pending")
        sync_report.assert_not_called()
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        self.assertEqual(
            self.store.conversation_messages_by_id(
                self.project,
                self.file,
                self.root_id,
                conversation_id,
            )["messages"],
            [],
        )
        self.assertEqual(
            set(self.store.get_terminal_consumer(self.project, run["id"])["pendingConsumers"]),
            {"projection", "report", "display"},
        )

        with patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None):
            app.reconcile_running_agent_runs(self.project, self.file)

        repaired_task = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired_task["status"], "completed_unreviewed")
        self.assertEqual(
            self.task_ledger.get_report(task["taskId"])["reportText"],
            "retry recovered output",
        )
        messages = self.store.conversation_messages_by_id(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
        )["messages"]
        self.assertEqual([message["kind"] for message in messages], ["assistant_reply"])
        self.assertEqual(
            self.store.get_terminal_consumer(self.project, run["id"])["pendingConsumers"],
            [],
        )

    def test_legacy_finish_projection_forces_terminal_runtime_fields(self) -> None:
        task, run, _conversation_id = self._linked_running_run("legacy terminal projection")
        finished = self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            {"source": "conversation"},
            output_text="legacy projection output",
        )
        projection = app.codex_run_projection_payload(finished)
        self.assertEqual(projection["runtimeState"], "completed")
        self.assertEqual(projection["connectionState"], "stopped")
        self.assertFalse(projection["processRunning"])

        app.reconcile_terminal_consumers(
            self.project,
            self.file,
            run_id=run["id"],
            source="test:legacy-terminal-projection",
        )
        repaired = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired["status"], "completed_unreviewed")
        self.assertEqual(repaired["runtimeState"], "completed")
        self.assertEqual(repaired["connectionState"], "stopped")
        self.assertFalse(repaired["processRunning"])

    def test_workflow_acceptance_publish_projects_running_without_final_report(self) -> None:
        task, run, conversation_id = self._linked_running_run("workflow acceptance publish")
        early_prompt = {
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        finished = self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            early_prompt,
            output_text="child commands accepted",
        )
        result = app.reconcile_terminal_consumers(
            self.project,
            self.file,
            run_id=run["id"],
            source="test:workflow-acceptance-publish",
            display={
                "role": "assistant",
                "text": "child commands accepted",
                "source": "test",
                "kind": "assistant_reply",
            },
        )

        repaired = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired["status"], "running")
        self.assertEqual(repaired["runtimeState"], "completed")
        self.assertEqual(repaired["connectionState"], "stopped")
        self.assertFalse(repaired["processRunning"])
        self.assertEqual(repaired["runtimeSourceRevision"], finished["stateRevision"])
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        self.assertEqual(result["errorCount"], 0)
        self.assertEqual(
            self.store.get_terminal_consumer(self.project, run["id"])["pendingConsumers"],
            [],
        )
        messages = self.store.conversation_messages_by_id(
            self.project, self.file, self.root_id, conversation_id
        )["messages"]
        self.assertEqual([message["kind"] for message in messages], ["assistant_reply"])

    def test_workflow_acceptance_suppress_acks_without_content_or_report(self) -> None:
        conversation_id = self.store.active_conversation_id(self.project, self.file, self.root_id)
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="workflow acceptance suppress",
            conversation_id=conversation_id,
        )
        prompt = {
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "displayPolicy": "suppress",
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        run = self.store.start_agent_run(
            self.project, conversation_id, self.root_id, prompt
        )
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            prompt,
            output_text="",
        )

        result = app.reconcile_terminal_consumers(
            self.project,
            self.file,
            run_id=run["id"],
            source="test:workflow-acceptance-suppress",
        )

        self.assertEqual(result["errorCount"], 0)
        repaired = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired["status"], "running")
        self.assertEqual(repaired["runtimeState"], "completed")
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        consumer = self.store.get_terminal_consumer(self.project, run["id"])
        self.assertEqual(consumer["displayState"], "suppressed")
        self.assertEqual(consumer["pendingConsumers"], [])
        self.assertEqual(
            self.store.conversation_messages_by_id(
                self.project, self.file, self.root_id, conversation_id
            )["messages"],
            [],
        )

    def test_workflow_acceptance_monitor_is_idempotent_after_terminal_commit(self) -> None:
        conversation_id = self.store.active_conversation_id(
            self.project, self.file, self.root_id
        )
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="workflow acceptance monitor idempotence",
            conversation_id=conversation_id,
        )
        early_prompt = {
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "displayPolicy": "suppress",
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            early_prompt,
        )
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        finished = self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            early_prompt,
            output_text="",
        )

        with patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None):
            app.reconcile_running_agent_runs(self.project, self.file)

        first_run = self.store.get_agent_run(self.project, run["id"])
        first_consumer = self.store.get_terminal_consumer(self.project, run["id"])
        first_task = self.task_ledger.get_task(task["taskId"])
        first_messages = self.store.conversation_messages_by_id(
            self.project, self.file, self.root_id, conversation_id
        )["messages"]
        self.assertEqual(first_run["stateRevision"], finished["stateRevision"])
        self.assertEqual(first_consumer["pendingConsumers"], [])
        self.assertEqual(first_consumer["displayState"], "suppressed")
        self.assertEqual(first_task["status"], "running")
        self.assertEqual(first_task["runtimeState"], "completed")
        self.assertEqual(
            first_task["runtimeSourceRevision"],
            finished["stateRevision"],
        )
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        self.assertEqual(first_messages, [])

        for _ in range(3):
            with patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None):
                app.reconcile_running_agent_runs(self.project, self.file)

        unchanged_run = self.store.get_agent_run(self.project, run["id"])
        unchanged_consumer = self.store.get_terminal_consumer(self.project, run["id"])
        unchanged_task = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(unchanged_run["stateRevision"], first_run["stateRevision"])
        self.assertEqual(unchanged_consumer, first_consumer)
        self.assertEqual(
            unchanged_task["runtimeSourceRevision"],
            first_task["runtimeSourceRevision"],
        )
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        self.assertEqual(
            self.store.conversation_messages_by_id(
                self.project, self.file, self.root_id, conversation_id
            )["messages"],
            first_messages,
        )

    def test_task_only_cancel_after_workflow_acceptance_drains_old_terminal_debt(self) -> None:
        conversation_id = self.store.active_conversation_id(
            self.project, self.file, self.root_id
        )
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="workflow acceptance then task-only cancel",
            conversation_id=conversation_id,
        )
        prompt = {
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "displayPolicy": "suppress",
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        run = self.store.start_agent_run(
            self.project, conversation_id, self.root_id, prompt
        )
        self.task_ledger.mark_running(
            task["taskId"],
            conversation_id=conversation_id,
            agent_run_id=run["id"],
        )
        finished = self.store.finish_agent_run(
            self.project,
            run["id"],
            "completed",
            prompt,
            output_text="",
        )
        self.task_ledger.update_status(
            task["taskId"],
            "cancelled",
            reason="task-only cancellation after child acceptance",
        )

        drained = app.reconcile_terminal_consumers(
            self.project,
            self.file,
            run_id=run["id"],
            source="test:workflow-acceptance-task-only-cancel",
        )

        self.assertEqual(drained["errorCount"], 0)
        repaired = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(repaired["status"], "cancelled")
        self.assertEqual(repaired["runtimeState"], "completed")
        self.assertEqual(repaired["runtimeSourceRevision"], finished["stateRevision"])
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        consumer = self.store.get_terminal_consumer(self.project, run["id"])
        self.assertEqual(consumer["pendingConsumers"], [])
        self.assertEqual(consumer["displayState"], "suppressed")
        self.assertEqual(
            self.store.conversation_messages_by_id(
                self.project, self.file, self.root_id, conversation_id
            )["messages"],
            [],
        )

    def test_backfill_links_non_target_source_by_delegated_task_id_before_filtering(self) -> None:
        conversation_id = self.store.active_conversation_id(
            self.project, self.file, self.root_id
        )
        task = self.task_ledger.create_task(
            project=self.project,
            document_name=self.file,
            agent_id=self.root_id,
            agent_name="root agent",
            instruction="crash-gap continuation link",
            conversation_id=conversation_id,
        )
        prompt = {
            "source": "agent-command-child-return",
            "delegatedTaskId": task["taskId"],
        }
        run = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            prompt,
        )

        imported = app.backfill_management_tasks(force=True)

        self.assertEqual(imported, 1)
        linked = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(linked["agentRunId"], run["id"])
        self.assertEqual(linked["status"], "queued")
        self.assertEqual(linked["runtimeSourceRevision"], 0)
        tasks = self.task_ledger.list_tasks(project=self.project, limit=100)
        self.assertEqual([item["taskId"] for item in tasks], [task["taskId"]])

    def test_relinked_workflow_acceptance_drains_old_outbox_without_duplicate_backfill_task(self) -> None:
        task, initial_run, conversation_id = self._linked_running_run(
            "workflow acceptance relink"
        )
        dispatch_session_id = "childcmd-abcdef0123456789abcdef0123456789"
        early_prompt = {
            "source": "management-api",
            "delegatedTaskId": task["taskId"],
            "earlyCompleted": True,
            "earlyCompleteReason": "command_children_accepted",
        }
        early_run = self.store.finish_agent_run(
            self.project,
            initial_run["id"],
            "completed",
            early_prompt,
            output_text=f"child commands accepted\n{dispatch_session_id}",
        )
        self.store.create_child_command_session(
            self.project,
            self.file,
            dispatch_session_id,
            self.root_id,
            "",
            {"delegatedTaskId": task["taskId"]},
            1,
        )
        child_return = self.store.append_conversation_message_to_conversation(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
            "user",
            "child returned",
        )
        self.store.queue_pending_codex_message(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
            child_return["id"],
            source="agent-command-child-return",
            payload={
                "taskId": task["taskId"],
                "commandChildren": {"dispatchSessionId": dispatch_session_id},
            },
        )
        continuation_prompt = {
            "source": "agent-command-child-return",
            "delegatedTaskId": task["taskId"],
            "commandChildren": {"pendingMessageIds": [child_return["id"]]},
        }
        continuation = self.store.start_agent_run(
            self.project,
            conversation_id,
            self.root_id,
            continuation_prompt,
        )
        continuation = self.store.finish_agent_run(
            self.project,
            continuation["id"],
            "completed",
            continuation_prompt,
            output_text="final child aggregation",
        )
        relinked_task, _ = app.relink_task_to_child_continuation(task, early_run)
        self.assertEqual(relinked_task["agentRunId"], continuation["id"])

        imported = app.backfill_management_tasks(force=True)
        self.assertEqual(imported, 0)
        self.assertEqual(
            len(self.task_ledger.list_tasks(project=self.project, limit=100)),
            1,
        )
        self.assertEqual(
            self.task_ledger.get_task(task["taskId"])["agentRunId"],
            continuation["id"],
        )

        drained = app.reconcile_terminal_consumers(
            self.project,
            self.file,
            run_id=initial_run["id"],
            source="test:workflow-acceptance-relinked",
            display={
                "role": "assistant",
                "text": "child commands accepted",
                "source": "test",
                "kind": "assistant_reply",
            },
        )
        self.assertEqual(drained["errorCount"], 0)
        self.assertEqual(
            self.store.get_terminal_consumer(
                self.project, initial_run["id"]
            )["pendingConsumers"],
            [],
        )
        self.assertIsNone(self.task_ledger.get_report(task["taskId"]))
        self.assertEqual(
            self.task_ledger.get_task(task["taskId"])["agentRunId"],
            continuation["id"],
        )

    def test_state_coordinator_first_terminal_wins_and_logs_without_body(self) -> None:
        task, run, _conversation_id = self._linked_running_run("revisioned terminal race")
        captured_logs: list[tuple[str, str, dict]] = []
        with patch.object(
            app,
            "log_server_event",
            side_effect=lambda level, action, fields=None: captured_logs.append(
                (level, action, dict(fields or {}))
            ),
        ):
            app.apply_codex_state_observation(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                observation={
                    "stateEvent": "process.started",
                    "runtimeState": "running",
                    "attemptNo": 1,
                    "pid": 43210,
                    "processRunning": True,
                    "heartbeatAt": "2026-07-14T06:00:00.000+09:00",
                },
                source="test:process-started",
            )
            stale_revision = self.store.get_agent_run(self.project, run["id"])["stateRevision"]
            app.apply_codex_state_observation(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                observation={
                    "stateEvent": "attempt.terminal",
                    "runtimeState": "finalizing",
                    "attemptNo": 1,
                    "terminalCandidate": "turn.completed",
                    "terminalEvent": "",
                    "terminalEventAt": "2026-07-14T06:00:01.000+09:00",
                },
                source="test:terminal-candidate",
            )
            app.apply_codex_state_observation(
                project=self.project,
                file=self.file,
                run_id=run["id"],
                observation={
                    "stateEvent": "run.terminal",
                    "runtimeState": "completed",
                    "attemptNo": 1,
                    "terminalCandidate": "turn.completed",
                    "terminalEvent": "turn.completed",
                    "terminalEventAt": "2026-07-14T06:00:02.000+09:00",
                    "outputText": "SECRET_RESPONSE_BODY",
                    "errorText": "",
                    "processRunning": False,
                },
                source="test:run-terminal",
            )
            rejected = self.store.apply_codex_state_transition(
                self.project,
                run["id"],
                expected_revision=stale_revision,
                source="test:stale-monitor",
                attempt_no=1,
                status="failed",
                attempt_state="failed",
                process_running=False,
                terminal_event="turn.failed",
                terminal_candidate_event="turn.failed",
                error_text="stale missing-process decision",
            )

        self.assertFalse(rejected["applied"])
        self.assertEqual(rejected["reason"], "revision_conflict")
        committed = self.store.get_agent_run(self.project, run["id"])
        self.assertEqual(committed["status"], "completed")
        self.assertEqual(committed["terminalEvent"], "turn.completed")
        self.assertEqual(committed["outputText"], "SECRET_RESPONSE_BODY")
        projected = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(projected["status"], "completed_unreviewed")
        self.assertGreater(projected["runtimeSourceRevision"], stale_revision)
        attempts = self.store.list_codex_run_attempts(self.project, run["id"])
        self.assertEqual(attempts[0]["terminalCandidateEvent"], "turn.completed")
        self.assertEqual(attempts[0]["terminalDisposition"], "committed")
        transition_logs = [
            fields
            for _level, action, fields in captured_logs
            if action == "codex-state-transition-applied"
        ]
        self.assertTrue(transition_logs)
        final_log = transition_logs[-1]
        for key in (
            "runId",
            "taskId",
            "attemptNo",
            "source",
            "stateEvent",
            "revision",
            "before",
            "after",
            "processPid",
            "outputLength",
            "errorLength",
        ):
            self.assertIn(key, final_log)
        self.assertNotIn("SECRET_RESPONSE_BODY", json.dumps(captured_logs, ensure_ascii=False))

    def test_orphan_pid_without_terminal_becomes_stalled_and_heartbeat_recovers(self) -> None:
        task, run, _conversation_id = self._linked_running_run("stalled run")
        with self.store.session(self.project) as connection:
            connection.execute(
                "UPDATE agent_runs SET created_at = ?, updated_at = ?, heartbeat_at = NULL WHERE id = ?",
                ("2000-01-01T00:00:00.000", "2000-01-01T00:00:00.000", run["id"]),
            )
        with patch.object(app.CODEX_BRIDGE, "active_run_info", return_value=None), patch.object(
            app.CODEX_BRIDGE, "is_pid_running", return_value=True
        ), patch.object(
            app.CODEX_BRIDGE,
            "process_snapshot",
            return_value={"pid": 12345, "running": True, "creationMarker": "test-process-marker"},
        ):
            active = app.reconcile_running_agent_runs(self.project, self.file)
        self.assertEqual(active[0]["status"], "stalled")
        stalled_task = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(stalled_task["status"], "stalled")
        self.assertEqual(stalled_task["connectionState"], "disconnected")
        self.assertTrue(stalled_task["processRunning"])
        heartbeat = app.apply_codex_state_observation(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            observation={
                "stateEvent": "process.heartbeat",
                "runtimeState": "running",
                "attemptNo": 1,
                "heartbeatAt": "2026-07-14T06:01:00.000+09:00",
                "processRunning": True,
            },
            source="test:heartbeat-recovery",
        )
        resumed = heartbeat["run"]
        self.assertEqual(resumed["status"], "running")
        self.assertEqual(self.task_ledger.get_task(task["taskId"])["status"], "running")

    def test_legacy_output_path_requires_explicit_terminal_observation(self) -> None:
        task, run, conversation_id = self._linked_running_run("legacy output recovery")
        self.store.set_conversation_codex_thread_id(self.project, conversation_id, "thread-legacy")
        output_path = self.root / "legacy-output.txt"
        output_path.write_text("legacy completed output", encoding="utf-8")
        with patch.object(app.CODEX_BRIDGE, "is_pid_running", return_value=True), patch.object(
            app.CODEX_BRIDGE,
            "process_snapshot",
            return_value={"pid": 12345, "running": True, "creationMarker": "test-process-marker"},
        ), patch.object(
            app.CODEX_BRIDGE,
            "terminate_owned_pid",
            side_effect=AssertionError("monitor must not kill a live legacy process"),
        ):
            active = app.reconcile_running_agent_runs(self.project, self.file)
        self.assertEqual(active[0]["status"], "disconnected")
        recovered = self.store.get_agent_run(self.project, run["id"])
        self.assertEqual(recovered["status"], "running")
        self.assertEqual(recovered["outputText"], "")
        self.assertEqual(recovered["terminalEvent"], "")
        projected = self.task_ledger.get_task(task["taskId"])
        self.assertEqual(projected["status"], "running")
        self.assertEqual(projected["connectionState"], "disconnected")

    def test_external_message_after_terminal_does_not_reopen_run(self) -> None:
        _task, run, conversation_id = self._linked_running_run("external append")
        app.finalize_agent_run_state(
            project=self.project,
            file=self.file,
            run_id=run["id"],
            status="completed",
            terminal_event="turn.completed",
            prompt_payload={},
            output_text="finished",
        )
        message = self.store.append_conversation_message_to_conversation(
            self.project,
            self.file,
            self.root_id,
            conversation_id,
            "assistant",
            "discord mirror after completion",
            source="external-api",
            kind="external_message",
        )
        self.assertEqual(message["source"], "external-api")
        self.assertEqual(self.store.get_agent_run(self.project, run["id"])["status"], "completed")

    def test_recorded_pid_without_recorded_marker_is_never_terminated(self) -> None:
        _task, run, _conversation_id = self._linked_running_run("pid reuse guard")
        unmarked_run = {
            **run,
            "processCreationMarker": "",
            "runtime": {**(run.get("runtime") or {}), "processCreationMarker": ""},
        }
        with patch.object(
            app.CODEX_BRIDGE,
            "terminate_owned_pid",
        ) as terminate:
            result = app.terminate_owned_agent_run_process(unmarked_run, 12345)
        terminate.assert_not_called()
        self.assertFalse(result["ownershipVerified"])
        self.assertEqual(result["reason"], "missing-recorded-pid-marker")

    def test_recorded_marker_mismatch_is_delegated_to_strict_bridge_guard(self) -> None:
        _task, run, _conversation_id = self._linked_running_run("marker mismatch guard")
        with patch.object(app.CODEX_BRIDGE, "is_pid_running", return_value=True), patch.object(
            app.CODEX_BRIDGE,
            "terminate_owned_pid",
            return_value={"pid": 12345, "ownershipVerified": False, "ownershipMismatch": True},
        ) as terminate:
            result = app.terminate_owned_agent_run_process(run, 12345)
        terminate.assert_called_once_with(12345, "test-process-marker")
        self.assertFalse(result["ownershipVerified"])
        self.assertTrue(result["ownershipMismatch"])

    def test_cancel_code_contains_no_thread_based_pid_discovery(self) -> None:
        source = Path(app.__file__).read_text(encoding="utf-8")
        self.assertNotIn("find_codex_pid_for_thread", source)

    def test_task_ledger_ui_is_wired_to_canvas(self) -> None:
        root = Path(app.__file__).resolve().parent
        javascript_response = TestClient(app.app).get("/static/app.js")
        self.assertEqual(javascript_response.status_code, 200)
        self.assertTrue(
            javascript_response.headers["content-type"].startswith("application/javascript")
        )
        index_source = (root / "static" / "index.html").read_text(encoding="utf-8")
        app_source = (root / "static" / "app.js").read_text(encoding="utf-8")
        ledger_source = (root / "static" / "js" / "task_ledger.js").read_text(encoding="utf-8")
        interactions_source = (root / "static" / "js" / "interactions.js").read_text(encoding="utf-8")
        self.assertIn('id="taskLedgerButton"', index_source)
        self.assertIn('id="taskLedgerModal"', index_source)
        self.assertIn('"/static/js/task_ledger.js"', app_source)
        self.assertIn('/api/management/v1/tasks?', ledger_source)
        self.assertIn('/api/management/v1/reports?', ledger_source)
        self.assertIn('id="taskLedgerReportsTab"', index_source)
        self.assertIn('id="taskLedgerUnreadBadge"', index_source)
        self.assertIn('markTaskReportsRead', ledger_source)
        self.assertIn('openTaskLedgerConversation', ledger_source)
        self.assertIn('params.get("node")', interactions_source)

    def test_openapi_contains_management_contract(self) -> None:
        paths = app.app.openapi()["paths"]
        expected = {
            "/api/management/v1/agents",
            "/api/management/v1/agents/{agent_id}",
            "/api/management/v1/agents/{agent_id}/messages",
            "/api/management/v1/agents/{parent_id}/fork",
            "/api/management/v1/agents/fork-root",
            "/api/management/v1/projects/fork-root",
            "/api/management/v1/worlds/arrange",
            "/api/management/v1/agents/{agent_id}/sessions",
            "/api/management/v1/runs",
            "/api/management/v1/runs/{run_id}/cancel",
            "/api/management/v1/tasks",
            "/api/management/v1/tasks/{task_id}",
            "/api/management/v1/tasks/{task_id}/accept",
            "/api/management/v1/tasks/{task_id}/return",
            "/api/management/v1/tasks/{task_id}/followups",
            "/api/management/v1/tasks/{task_id}/cancel",
            "/api/management/v1/tasks/{task_id}/ruleset",
            "/api/management/v1/tasks/{task_id}/ruleset/evidence",
            "/api/management/v1/rules/resolve",
            "/api/management/v1/reports",
            "/api/management/v1/reports/read",
            "/api/management/v1/reports/user-read",
            "/api/management/v1/reports/collect",
            "/api/management/v1/reports/{task_id}/read",
            "/api/management/v1/reports/{task_id}/user-read",
            "/api/management/v1/events",
            "/api/management/v1/discord/bindings",
        }
        self.assertTrue(expected.issubset(paths))


if __name__ == "__main__":
    unittest.main()
