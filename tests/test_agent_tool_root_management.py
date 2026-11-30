from __future__ import annotations

import argparse
import unittest
from unittest.mock import patch

import abc_agent_tool


class RootManagementToolTest(unittest.TestCase):
    def args(self, *, project: str = "test-project", node_id: str = "") -> argparse.Namespace:
        return argparse.Namespace(
            api_base="http://127.0.0.1:7891",
            project=project,
            file="project.powan",
            node_id=node_id,
            task_id="",
            task_project="",
            status="open",
            limit=200,
            source_thread_id="",
            source_label="",
            message="",
            reason="",
        )

    @patch("abc_agent_tool.request_json")
    def test_fork_root_does_not_require_parent_node_id(self, request_json) -> None:
        request_json.return_value = {
            "status": "forked",
            "project": "test-project",
            "file": "project.powan",
            "parentId": None,
            "agent": {"id": "node-root", "title": "Codex 5.6 Sol"},
            "fork": {"sourceThreadId": "source-thread", "threadId": "forked-thread"},
        }

        result = abc_agent_tool.dispatch(
            self.args(),
            "fork-codex-thread-root",
            {"sourceThreadId": "source-thread", "title": "Codex 5.6 Sol"},
        )

        self.assertEqual(result["childId"], "node-root")
        request_json.assert_called_once()
        self.assertEqual(request_json.call_args.args[2], "/api/management/v1/agents/fork-root")

    @patch("abc_agent_tool.request_json")
    def test_create_forked_project_uses_project_endpoint(self, request_json) -> None:
        request_json.return_value = {
            "status": "forked",
            "project": "new-project",
            "file": "project.powan",
            "projectCreated": True,
            "parentId": None,
            "agent": {"id": "node-root", "title": "Codex 5.6 Sol"},
            "fork": {"sourceThreadId": "source-thread", "threadId": "forked-thread"},
        }

        result = abc_agent_tool.dispatch(
            self.args(project="new-project"),
            "create-forked-project",
            {"sourceThreadId": "source-thread", "title": "Codex 5.6 Sol"},
        )

        self.assertTrue(result["projectCreated"])
        self.assertEqual(request_json.call_args.args[2], "/api/management/v1/projects/fork-root")

    @patch("abc_agent_tool.request_json")
    def test_delete_root_uses_management_delete_endpoint(self, request_json) -> None:
        request_json.return_value = {
            "status": "deleted",
            "project": "test-project",
            "file": "project.powan",
            "agentId": "node-root",
            "archivedIds": ["node-root", "node-child"],
            "deletedDescendantCount": 1,
            "remainingCount": 0,
            "rootIds": [],
        }

        result = abc_agent_tool.dispatch(
            self.args(node_id="node-root"),
            "delete-agent",
            {"deleteDescendants": True, "reason": "replace root"},
        )

        self.assertEqual(result["remainingCount"], 0)
        self.assertEqual(request_json.call_args.args[:3], (
            "http://127.0.0.1:7891",
            "DELETE",
            "/api/management/v1/agents/node-root",
        ))
        self.assertTrue(request_json.call_args.args[3]["deleteDescendants"])

    @patch("abc_agent_tool.request_json")
    def test_arrange_world_uses_management_api_without_node_id(self, request_json) -> None:
        request_json.return_value = {
            "status": "arranged",
            "project": "test-project",
            "file": "project.powan",
            "worldParentId": None,
            "recursive": True,
            "arrangedCount": 1,
            "arranged": [{"id": "node-root", "layout": {"x": 4850, "y": 4910}}],
        }

        result = abc_agent_tool.dispatch(self.args(), "arrange-world", {})

        self.assertEqual(result["arrangedCount"], 1)
        self.assertEqual(request_json.call_args.args[2], "/api/management/v1/worlds/arrange")
        self.assertIsNone(request_json.call_args.args[3]["parentId"])

    @patch(
        "abc_agent_tool.activate_or_open_canvas_tab",
        return_value={
            "url": "http://127.0.0.1:7891/canvas?project=test-project&file=project.powan&node=node-root",
            "browserOpened": False,
            "tabReused": True,
            "targetTabId": "tab-existing",
        },
    )
    @patch("abc_agent_tool.request_json")
    def test_message_agent_is_visible_in_canvas(self, request_json, activate_tab) -> None:
        request_json.return_value = {
            "status": "accepted",
            "agentId": "node-root",
            "requestId": "request-1",
            "displayInCanvas": True,
            "displayedConversationId": 7,
        }

        result = abc_agent_tool.dispatch(
            self.args(node_id="node-root"),
            "message-agent",
            {"text": "hello", "waitForReply": False},
        )

        self.assertTrue(result["displayInCanvas"])
        self.assertEqual(result["conversationId"], 7)
        self.assertTrue(result["tabReused"])
        self.assertEqual(request_json.call_args.args[2], "/api/management/v1/agents/node-root/messages")
        self.assertEqual(request_json.call_args.args[3]["text"], "hello")
        activate_tab.assert_called_once()

    @patch("abc_agent_tool.request_json")
    def test_task_ledger_cli_lists_and_accepts(self, request_json) -> None:
        request_json.side_effect = [
            {"apiVersion": "management.v1", "count": 1, "tasks": [{"taskId": "task-1"}]},
            {"apiVersion": "management.v1", "status": "accepted", "task": {"taskId": "task-1", "status": "accepted"}},
        ]
        listed = abc_agent_tool.dispatch(self.args(project=""), "list-tasks", {})
        self.assertEqual(listed["tasks"][0]["taskId"], "task-1")
        self.assertIn("/api/management/v1/tasks?", request_json.call_args_list[0].args[2])

        args = self.args(project="")
        args.task_id = "task-1"
        args.reason = "verified"
        accepted = abc_agent_tool.dispatch(args, "accept-task", {})
        self.assertEqual(accepted["task"]["status"], "accepted")
        self.assertEqual(request_json.call_args_list[1].args[2], "/api/management/v1/tasks/task-1/accept")

    @patch("abc_agent_tool.request_json")
    def test_task_ledger_cli_sends_linked_followup(self, request_json) -> None:
        request_json.return_value = {
            "apiVersion": "management.v1",
            "status": "accepted",
            "parentTaskId": "task-1",
            "followup": {"taskId": "task-2"},
        }
        args = self.args(project="")
        args.task_id = "task-1"
        args.message = "fix the remaining issue"
        response = abc_agent_tool.dispatch(args, "followup-task", {})
        self.assertEqual(response["followup"]["taskId"], "task-2")
        self.assertEqual(request_json.call_args.args[3]["text"], "fix the remaining issue")

    @patch("abc_agent_tool.request_json")
    def test_task_ledger_cli_sets_and_clears_user_achievement(self, request_json) -> None:
        request_json.side_effect = [
            {"apiVersion": "management.v1", "changed": True, "task": {"taskId": "task-1", "userAchieved": True}},
            {"apiVersion": "management.v1", "changed": True, "task": {"taskId": "task-1", "userAchieved": False}},
        ]
        args = self.args(project="")
        args.task_id = "task-1"
        args.source_label = "Owner"
        args.source_thread_id = "owner-thread"

        set_result = abc_agent_tool.dispatch(args, "set-user-achievement", {})
        clear_result = abc_agent_tool.dispatch(args, "clear-user-achievement", {})

        self.assertTrue(set_result["task"]["userAchieved"])
        self.assertFalse(clear_result["task"]["userAchieved"])
        self.assertEqual(
            request_json.call_args_list[0].args[2],
            "/api/management/v1/tasks/task-1/user-achievement",
        )
        self.assertEqual(
            request_json.call_args_list[0].args[3],
            {"achieved": True, "actorLabel": "Owner", "actorThreadId": "owner-thread"},
        )
        self.assertFalse(request_json.call_args_list[1].args[3]["achieved"])

    @patch("abc_agent_tool.request_json")
    def test_report_inbox_cli_lists_current_issuer_without_marking_read(self, request_json) -> None:
        request_json.return_value = {
            "apiVersion": "management.v1",
            "count": 1,
            "reports": [{"taskId": "task-report-1", "reportRead": False}],
        }
        args = self.args(project="")
        args.source_thread_id = "issuer-current"

        response = abc_agent_tool.dispatch(args, "list-reports", {})

        self.assertEqual(response["reports"][0]["taskId"], "task-report-1")
        path = request_json.call_args.args[2]
        self.assertIn("/api/management/v1/reports?", path)
        self.assertIn("issuerThreadId=issuer-current", path)
        self.assertIn("readerThreadId=issuer-current", path)
        self.assertIn("readScope=codex", path)
        self.assertIn("read=unread", path)

    @patch("abc_agent_tool.request_json")
    def test_task_queries_include_current_codex_reader_thread_without_marking_read(self, request_json) -> None:
        request_json.side_effect = [
            {"apiVersion": "management.v1", "tasks": []},
            {"apiVersion": "management.v1", "task": {"taskId": "task-1", "codexReportRead": False}},
        ]
        args = self.args(project="")
        args.source_thread_id = "management-codex-thread"
        abc_agent_tool.dispatch(args, "list-tasks", {})
        self.assertIn("readerThreadId=management-codex-thread", request_json.call_args_list[0].args[2])

        args.task_id = "task-1"
        abc_agent_tool.dispatch(args, "get-task", {})
        self.assertIn("readerThreadId=management-codex-thread", request_json.call_args_list[1].args[2])

    @patch("abc_agent_tool.request_json")
    def test_report_inbox_cli_collects_and_marks_only_current_issuer(self, request_json) -> None:
        request_json.return_value = {
            "apiVersion": "management.v1",
            "status": "collected",
            "count": 1,
            "reports": [{"taskId": "task-report-1", "reportRead": True}],
        }
        args = self.args(project="")
        args.source_thread_id = "issuer-current"
        args.source_label = "Parent Codex"

        response = abc_agent_tool.dispatch(args, "collect-reports", {})

        self.assertEqual(response["count"], 1)
        self.assertEqual(request_json.call_args.args[2], "/api/management/v1/reports/collect")
        body = request_json.call_args.args[3]
        self.assertEqual(body["issuerThreadId"], "issuer-current")
        self.assertEqual(body["readerThreadId"], "issuer-current")
        self.assertEqual(body["readerLabel"], "Parent Codex")

    @patch("abc_agent_tool.request_json")
    def test_report_inbox_cli_reads_single_report_and_keeps_task_decision_separate(self, request_json) -> None:
        request_json.return_value = {
            "apiVersion": "management.v1",
            "status": "read",
            "changed": True,
            "report": {
                "taskId": "task-report-1",
                "reportText": "completed result",
                "reportRead": True,
                "status": "completed_unreviewed",
            },
        }
        args = self.args(project="")
        args.task_id = "task-report-1"
        args.source_thread_id = "reader-thread"
        args.source_label = "Parent Codex"

        response = abc_agent_tool.dispatch(args, "read-report", {})

        self.assertTrue(response["report"]["reportRead"])
        self.assertEqual(response["report"]["status"], "completed_unreviewed")
        self.assertEqual(
            request_json.call_args.args[2],
            "/api/management/v1/reports/task-report-1/read",
        )
        self.assertEqual(
            request_json.call_args.args[3],
            {"readerLabel": "Parent Codex", "readerThreadId": "reader-thread"},
        )


if __name__ == "__main__":
    unittest.main()
