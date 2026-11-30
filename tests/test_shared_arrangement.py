from __future__ import annotations

import argparse
import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import abc_agent_tool
import app
import project_scaffold
from managed_file_ops import ManagedFileOps
from powan_arrangement import SHARED_ARRANGEMENT_CORE, arrange_worlds
from powan_store import PowanStore


def fixture_node(
    node_id: str,
    parent_id: str | None,
    *,
    width: int,
    height: int,
    children: list[str] | None = None,
    user_sized: bool = False,
) -> dict:
    return {
        "id": node_id,
        "title": node_id,
        "body": "",
        "powanKind": "nerve",
        "parent": parent_id,
        "children": list(children or []),
        "layout": {"x": 100, "y": 200, "width": width, "height": height},
        "nestedLayoutByParent": {},
        "userSized": user_sized,
    }


def recursive_fixture() -> dict:
    return {
        "version": 1,
        "mode": "agent",
        "canvas": {},
        "nodes": [
            fixture_node("root-a", None, width=410, height=250, children=["a1", "a2"]),
            fixture_node("root-b", None, width=300, height=190, user_sized=True),
            fixture_node("a1", "root-a", width=360, height=220, children=["a11"]),
            fixture_node("a2", "root-a", width=280, height=160),
            fixture_node("a11", "a1", width=320, height=200, children=["a111"]),
            fixture_node("a111", "a11", width=260, height=150),
        ],
    }


def layout_state(document: dict) -> dict[str, dict]:
    return {
        str(node["id"]): {
            "layout": copy.deepcopy(node.get("layout") or {}),
            "nestedLayoutByParent": copy.deepcopy(node.get("nestedLayoutByParent") or {}),
            "userSized": bool(node.get("userSized")),
        }
        for node in document.get("nodes") or []
    }


class SharedArrangementCoreTest(unittest.TestCase):
    settings = {
        "arrangeWorldParentSpacing": 1.0,
        "arrangeWorldParentSize": 1.0,
        "arrangeNestedChildSize": 1.0,
    }

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.project = "shared-arrangement-test"
        self.file = app.DEFAULT_FILE
        self.store = PowanStore(
            self.root / "powan_work",
            self.file,
            app.blank_document,
            lambda *_args, **_kwargs: None,
        )
        self.file_ops = ManagedFileOps(
            allowed_roots=[self.root],
            log_path=self.root / "managed_file_ops.jsonl",
        )

        def isolated_scaffold(root: Path, mode: str) -> list[Path]:
            return project_scaffold.ensure_project_scaffold(root, mode, self.file_ops)

        self.store.save_document(self.project, self.file, recursive_fixture(), write_export=True)
        self.patchers = [
            patch.object(app, "STORE", self.store),
            patch.object(app, "FILE_OPS", self.file_ops),
            patch.object(app, "load_app_settings", lambda: dict(self.settings)),
            patch.object(app, "sync_codex_workspace", self.fake_sync_workspace),
            patch("powan_store.ensure_project_scaffold", isolated_scaffold),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.temp_dir.cleanup()

    def fake_sync_workspace(self, _project: str) -> Path:
        workspace = self.root / "agent_workspaces" / self.project
        workspace.mkdir(parents=True, exist_ok=True)
        return workspace

    def arrange_request(self, parent_id: str | None = None) -> app.ManagementArrangeWorldRequest:
        return app.ManagementArrangeWorldRequest(
            project=self.project,
            file=self.file,
            parentId=parent_id,
            recursive=True,
            spacing=1.0,
            worldSizeScale=1.0,
            nestedSizeScale=1.0,
        )

    def assert_manual_arrange_is_noop(self, parent_id: str | None = None) -> None:
        before = layout_state(self.store.load_document(self.project, self.file))
        result = app.management_arrange_world(self.arrange_request(parent_id))
        after = layout_state(self.store.load_document(self.project, self.file))
        self.assertEqual(after, before)
        self.assertEqual(result["sharedCore"], SHARED_ARRANGEMENT_CORE)
        self.assertTrue(result["recursive"])

    def test_recursive_core_has_frozen_layout_and_is_idempotent(self) -> None:
        document = recursive_fixture()
        result = arrange_worlds(document, [None], recursive=True, **{
            "spacing": 1.0,
            "world_size_scale": 1.0,
            "nested_size_scale": 1.0,
        })
        self.assertEqual(result["sharedCore"], SHARED_ARRANGEMENT_CORE)
        self.assertEqual(result["arrangedIds"], ["root-a", "root-b", "a1", "a2", "a11", "a111"])
        self.assertEqual(
            layout_state(document),
            {
                "root-a": {"layout": {"x": 4700, "y": 4934, "width": 220, "height": 132}, "nestedLayoutByParent": {}, "userSized": True},
                "root-b": {"layout": {"x": 5080, "y": 4934, "width": 220, "height": 132}, "nestedLayoutByParent": {}, "userSized": True},
                "a1": {"layout": {"x": 4700, "y": 4934, "width": 220, "height": 132}, "nestedLayoutByParent": {"root-a": {"x": -17, "y": 33, "width": 96, "height": 38}}, "userSized": True},
                "a2": {"layout": {"x": 5080, "y": 4934, "width": 220, "height": 132}, "nestedLayoutByParent": {"root-a": {"x": 113, "y": 33, "width": 96, "height": 38}}, "userSized": True},
                "a11": {"layout": {"x": 4850, "y": 4910, "width": 300, "height": 180}, "nestedLayoutByParent": {"a1": {"x": 21, "y": 23, "width": 150, "height": 58}}, "userSized": True},
                "a111": {"layout": {"x": 4850, "y": 4910, "width": 300, "height": 180}, "nestedLayoutByParent": {"a11": {"x": 61, "y": 47, "width": 150, "height": 58}}, "userSized": True},
            },
        )
        first = layout_state(document)
        arrange_worlds(document, [None], recursive=True)
        self.assertEqual(layout_state(document), first)

    def test_empty_world_uses_same_core(self) -> None:
        document = {"version": 1, "mode": "agent", "canvas": {}, "nodes": []}
        result = arrange_worlds(document, [None], recursive=True)
        self.assertEqual(result["arrangedCount"], 0)
        self.assertEqual(result["groups"], [{"worldParentId": None, "parentId": None, "arrangedCount": 0, "arrangedIds": []}])

    def test_management_api_and_cli_produce_identical_coordinates(self) -> None:
        expected = recursive_fixture()
        arrange_worlds(expected, [None], recursive=True)
        api_result = app.management_arrange_world(self.arrange_request())
        self.assertEqual(layout_state(self.store.load_document(self.project, self.file)), layout_state(expected))
        self.assertEqual(api_result["sharedCore"], SHARED_ARRANGEMENT_CORE)

        scrambled = recursive_fixture()
        self.store.save_document(self.project, self.file, scrambled, write_export=True)

        def request_json(_base: str, _method: str, path: str, payload: dict) -> dict:
            self.assertEqual(path, "/api/management/v1/worlds/arrange")
            return app.management_arrange_world(app.ManagementArrangeWorldRequest(**payload))

        args = argparse.Namespace(
            api_base="http://127.0.0.1:7892",
            project=self.project,
            file=self.file,
            node_id="",
            task_id="",
            task_project="",
            status="open",
            limit=200,
            source_thread_id="",
            source_label="",
            message="",
            reason="",
        )
        with patch.object(abc_agent_tool, "request_json", side_effect=request_json):
            cli_result = abc_agent_tool.dispatch(args, "arrange-world", {})
        self.assertEqual(layout_state(self.store.load_document(self.project, self.file)), layout_state(expected))
        self.assertEqual(cli_result["sharedCore"], SHARED_ARRANGEMENT_CORE)

    def test_root_child_and_bulk_creation_auto_arrange_are_manual_noops(self) -> None:
        root_created = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                agents=[app.ManagementAgentSpec(title="new root")],
            )
        )
        self.assertEqual(root_created["autoArrange"]["worldParentIds"], [None])
        self.assert_manual_arrange_is_noop(None)

        child_created = app.management_create_agents(
            app.ManagementCreateAgentsRequest(
                project=self.project,
                file=self.file,
                parentId="root-a",
                agents=[app.ManagementAgentSpec(title="new child")],
            )
        )
        self.assertEqual(child_created["autoArrange"]["worldParentIds"], ["root-a"])
        self.assert_manual_arrange_is_noop("root-a")

        with patch.object(app, "arrange_worlds", wraps=arrange_worlds) as shared_core:
            bulk_created = app.management_create_agents(
                app.ManagementCreateAgentsRequest(
                    project=self.project,
                    file=self.file,
                    parentId="root-b",
                    agents=[
                        app.ManagementAgentSpec(title="bulk 1"),
                        app.ManagementAgentSpec(title="bulk 2"),
                        app.ManagementAgentSpec(title="bulk 3"),
                    ],
                )
            )
        self.assertEqual(shared_core.call_count, 1)
        self.assertEqual(bulk_created["autoArrange"]["worldParentIds"], ["root-b"])
        self.assert_manual_arrange_is_noop("root-b")

    def test_canvas_button_is_a_thin_management_api_client(self) -> None:
        explorer_source = (Path(app.__file__).parent / "static" / "js" / "explorer.js").read_text(encoding="utf-8")
        placement_source = (Path(app.__file__).parent / "static" / "js" / "placement.js").read_text(encoding="utf-8")
        self.assertIn('fetch("/api/management/v1/worlds/arrange"', explorer_source)
        self.assertIn("return this.requestServerArrangeWorld(currentWorldParent()?.id || null", explorer_source)
        self.assertNotIn("powanPlacement.arrangeRadially", explorer_source)
        self.assertNotIn("arrangeRadially(area, items", placement_source)


if __name__ == "__main__":
    unittest.main()
