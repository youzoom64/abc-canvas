from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

import abc_agent_tool


class OpenCanvasToolTest(unittest.TestCase):
    @patch("abc_agent_tool.launcher_log")
    @patch("abc_agent_tool.save_last_canvas_target")
    @patch("abc_agent_tool.canvas_document_ready", return_value=True)
    @patch("abc_agent_tool.request_canvas_tab_activation", return_value={"reused": False})
    @patch("abc_agent_tool.webbrowser.open", return_value=True)
    @patch("abc_agent_tool.canvas_server_ready", return_value=True)
    def test_opens_browser_without_restarting_ready_server(
        self,
        ready: Mock,
        browser_open: Mock,
        tab_activation: Mock,
        document_ready: Mock,
        save_target: Mock,
        log: Mock,
    ) -> None:
        result = abc_agent_tool.open_canvas(
            "http://127.0.0.1:7891",
            project="test project",
            file="project.powan",
            wait_seconds=5,
            open_browser=True,
        )

        self.assertEqual(result["status"], "ready")
        self.assertFalse(result["serverStarted"])
        self.assertTrue(result["browserOpened"])
        self.assertFalse(result["tabReused"])
        browser_open.assert_called_once_with(
            "http://127.0.0.1:7891/canvas?project=test+project&file=project.powan",
            new=2,
        )
        ready.assert_called_once_with("http://127.0.0.1:7891")
        tab_activation.assert_called_once()
        document_ready.assert_called_once_with("http://127.0.0.1:7891", "test project", "project.powan")
        save_target.assert_called_once_with("test project", "project.powan")

    @patch("abc_agent_tool.time.sleep")
    @patch("abc_agent_tool.launcher_log")
    @patch("abc_agent_tool.save_last_canvas_target")
    @patch("abc_agent_tool.canvas_document_ready", return_value=True)
    @patch("abc_agent_tool.request_canvas_tab_activation", return_value={"reused": False})
    @patch("abc_agent_tool.webbrowser.open", return_value=True)
    @patch("abc_agent_tool.subprocess.Popen")
    @patch("abc_agent_tool.canvas_server_ready", side_effect=[False, False, True])
    def test_starts_waits_and_opens_when_server_is_stopped(
        self,
        ready: Mock,
        popen: Mock,
        browser_open: Mock,
        tab_activation: Mock,
        document_ready: Mock,
        save_target: Mock,
        log: Mock,
        sleep: Mock,
    ) -> None:
        popen.return_value.pid = 4321

        result = abc_agent_tool.open_canvas(
            "http://127.0.0.1:7891",
            project="test project",
            file="project.powan",
            wait_seconds=5,
            open_browser=True,
        )

        self.assertTrue(result["serverStarted"])
        self.assertEqual(result["launcherPid"], 4321)
        self.assertTrue(result["browserOpened"])
        self.assertFalse(result["tabReused"])
        self.assertEqual(ready.call_count, 3)
        popen.assert_called_once()
        browser_open.assert_called_once_with(
            "http://127.0.0.1:7891/canvas?project=test+project&file=project.powan",
            new=2,
        )

    @patch("abc_agent_tool.launcher_log")
    @patch("abc_agent_tool.save_last_canvas_target")
    @patch("abc_agent_tool.canvas_document_ready", return_value=True)
    @patch(
        "abc_agent_tool.request_canvas_tab_activation",
        return_value={"reused": True, "targetTabId": "tab-existing", "duplicateTabIds": []},
    )
    @patch("abc_agent_tool.webbrowser.open", return_value=True)
    @patch("abc_agent_tool.canvas_server_ready", return_value=True)
    def test_reuses_existing_same_project_tab_without_opening_another(
        self,
        ready: Mock,
        browser_open: Mock,
        tab_activation: Mock,
        document_ready: Mock,
        save_target: Mock,
        log: Mock,
    ) -> None:
        result = abc_agent_tool.open_canvas(
            "http://127.0.0.1:7891",
            project="test project",
            file="other.powan",
            wait_seconds=5,
            open_browser=True,
        )

        self.assertTrue(result["tabReused"])
        self.assertFalse(result["browserOpened"])
        self.assertEqual(result["targetTabId"], "tab-existing")
        browser_open.assert_not_called()
        tab_activation.assert_called_once_with(
            "http://127.0.0.1:7891",
            project="test project",
            file="other.powan",
            node_id="",
            conversation_id=None,
        )


if __name__ == "__main__":
    unittest.main()
