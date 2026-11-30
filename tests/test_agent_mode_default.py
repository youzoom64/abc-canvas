from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

import app
import project_scaffold
from managed_file_ops import ManagedFileOps
from powan_store import PowanStore


class AgentModeDefaultTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.root = Path(self.temp_dir.name)
        self.file_ops = ManagedFileOps(
            allowed_roots=[self.root],
            log_path=self.root / "managed_file_ops.jsonl",
        )
        self.store = PowanStore(
            self.root / "powan_work",
            app.DEFAULT_FILE,
            app.blank_document,
            lambda *_args, **_kwargs: None,
        )
        self.scaffold_patcher = patch(
            "powan_store.ensure_project_scaffold",
            lambda root, mode: project_scaffold.ensure_project_scaffold(root, mode, self.file_ops),
        )
        self.scaffold_patcher.start()

    def tearDown(self) -> None:
        self.scaffold_patcher.stop()
        self.temp_dir.cleanup()

    def write_legacy_document(self, project: str, mode: str | None) -> dict:
        document = app.blank_document()
        if mode is None:
            document.pop("mode", None)
        else:
            document["mode"] = mode
        self.store.ensure_project(project)
        text = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
        with self.store.session(project) as connection:
            connection.execute(
                "UPDATE documents SET document_json = ? WHERE name = ?",
                (text, app.DEFAULT_FILE),
            )
        self.store.powan_path(project, app.DEFAULT_FILE).write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return document

    def test_blank_and_model_defaults_are_agent(self) -> None:
        blank = app.blank_document()
        self.assertEqual(blank["mode"], "agent")
        self.assertEqual(blank["nodes"][0]["title"], "rootエージェント")
        self.assertEqual(blank["nodes"][0]["role"], "root")
        self.assertEqual(app.AbcDocument().mode, "agent")
        self.assertTrue(app.document_is_agent_mode({}))
        self.assertTrue(app.document_is_agent_mode({"mode": "powan"}))

    def test_missing_and_legacy_modes_are_migrated_in_db_and_export(self) -> None:
        for index, legacy_mode in enumerate((None, "powan", "unknown")):
            project = f"legacy-{index}"
            self.write_legacy_document(project, legacy_mode)
            loaded = self.store.load_document(project, app.DEFAULT_FILE)
            self.assertEqual(loaded["mode"], "agent")
            with self.store.session(project) as connection:
                stored = json.loads(
                    connection.execute(
                        "SELECT document_json FROM documents WHERE name = ?",
                        (app.DEFAULT_FILE,),
                    ).fetchone()["document_json"]
                )
            exported = json.loads(self.store.powan_path(project, app.DEFAULT_FILE).read_text(encoding="utf-8"))
            self.assertEqual(stored["mode"], "agent")
            self.assertEqual(exported["mode"], "agent")
            self.assertEqual(self.store.document_mode(project, app.DEFAULT_FILE), "agent")

    def test_scaffold_uses_agent_skill_even_for_legacy_request_and_respects_lock(self) -> None:
        project_root = self.root / "scaffold"
        legacy_skill = project_root / ".agents" / "skills" / "abc-powan"
        legacy_skill.mkdir(parents=True)
        (legacy_skill / "old.txt").write_text("legacy", encoding="utf-8")

        project_scaffold.ensure_project_scaffold(project_root, "powan", self.file_ops)

        self.assertTrue((project_root / ".agents" / "skills" / "abc-agent" / "SKILL.md").is_file())
        self.assertFalse(legacy_skill.exists())
        self.assertEqual(
            (project_root / "AGENTS.md").read_text(encoding="utf-8").strip(),
            project_scaffold.PROJECT_AGENT_AGENTS_MD.strip(),
        )

        locked_text = "# user locked\n"
        (project_root / "AGENTS.md").write_text(locked_text, encoding="utf-8")
        project_scaffold.set_agents_md_lock(project_root, True, "test", self.file_ops)
        project_scaffold.ensure_project_scaffold(project_root, "powan", self.file_ops)
        self.assertEqual((project_root / "AGENTS.md").read_text(encoding="utf-8"), locked_text)

    def test_mode_api_normalizes_legacy_requests_and_never_uses_old_workspace(self) -> None:
        project = "mode-api"
        self.write_legacy_document(project, "powan")
        agent_workspaces = self.root / "agent_workspaces"
        old_workspaces = self.root / "powan_workspaces"
        with (
            patch.object(app, "STORE", self.store),
            patch.object(app, "FILE_OPS", self.file_ops),
            patch.object(app, "AGENT_CODEX_WORKSPACE_ROOT", agent_workspaces),
            patch.object(app, "CODEX_WORKSPACE_ROOT", old_workspaces),
        ):
            result = app.set_document_mode(
                app.DEFAULT_FILE,
                app.DocumentModeRequest(project=project, mode="powan"),
            )
            self.assertEqual(result["mode"], "agent")
            self.assertTrue(result["legacyRequestNormalized"])
            self.assertEqual(app.codex_workspace_base("powan"), agent_workspaces)
            self.assertFalse(old_workspaces.exists())
            with self.assertRaises(HTTPException):
                app.set_document_mode(
                    app.DEFAULT_FILE,
                    app.DocumentModeRequest(project=project, mode="other"),
                )

    def test_ui_has_no_mode_toggle_or_legacy_mode_writer(self) -> None:
        repo = Path(app.__file__).resolve().parent
        html = (repo / "static" / "index.html").read_text(encoding="utf-8")
        state_js = (repo / "static" / "js" / "state.js").read_text(encoding="utf-8")
        interactions_js = (repo / "static" / "js" / "interactions.js").read_text(encoding="utf-8")
        self.assertNotIn("agentModeInput", html)
        self.assertNotIn("agentModeInput", state_js)
        self.assertNotIn("saveDocumentModeSetting", interactions_js)
        self.assertNotIn('doc.mode !== "agent"', interactions_js)


if __name__ == "__main__":
    unittest.main()
