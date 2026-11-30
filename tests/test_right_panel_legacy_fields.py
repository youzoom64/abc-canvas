from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import app
import project_scaffold
from managed_file_ops import ManagedFileOps
from powan_store import PowanStore


class RightPanelLegacyFieldCompatibilityTest(unittest.TestCase):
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

    def test_legacy_file_and_later_ui_save_preserve_code_and_design(self) -> None:
        project = "legacy-code-design"
        document = app.blank_document()
        node = document["nodes"][0]
        node["code"] = "print('legacy')"
        node["codeLanguage"] = "python"
        node["designMarkdown"] = "# Legacy design\nkeep this"

        project_root = self.store.project_root(project)
        project_root.mkdir(parents=True, exist_ok=True)
        self.store.powan_path(project, app.DEFAULT_FILE).write_text(
            json.dumps(document, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

        loaded = self.store.load_document(project, app.DEFAULT_FILE)
        loaded["nodes"][0]["title"] = "edited from remaining panel"
        self.store.save_document(project, app.DEFAULT_FILE, loaded, write_export=True)
        reopened = self.store.load_document(project, app.DEFAULT_FILE)
        reopened_node = reopened["nodes"][0]

        self.assertEqual(reopened_node["code"], "print('legacy')")
        self.assertEqual(reopened_node["codeLanguage"], "python")
        self.assertEqual(reopened_node["designMarkdown"], "# Legacy design\nkeep this")
        self.assertEqual(reopened_node["title"], "edited from remaining panel")

    def test_new_document_without_design_remains_valid(self) -> None:
        project = "new-without-design"
        self.store.save_document(project, app.DEFAULT_FILE, app.blank_document(), write_export=True)
        loaded = self.store.load_document(project, app.DEFAULT_FILE)
        self.assertEqual(loaded["nodes"][0].get("code", ""), "")
        self.assertEqual(loaded["nodes"][0].get("designMarkdown", ""), "")


if __name__ == "__main__":
    unittest.main()
