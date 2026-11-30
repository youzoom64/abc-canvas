from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from codex_bridge import CodexPowanBridge


class CodexCommandResolutionTest(unittest.TestCase):
    def test_highest_installed_codex_version_is_selected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            home = root / "home"
            local_app_data = root / "local"
            desktop = local_app_data / "OpenAI" / "Codex" / "bin" / "desktop" / "codex.exe"
            vscode = home / ".vscode" / "extensions" / "openai.chatgpt-test" / "bin" / "windows-x86_64" / "codex.exe"
            desktop.parent.mkdir(parents=True)
            vscode.parent.mkdir(parents=True)
            desktop.touch()
            vscode.touch()
            bridge = CodexPowanBridge(lambda *_args, **_kwargs: None)

            def fake_version(command: str) -> tuple[str, tuple[int, int, int, int, int]]:
                if Path(command) == vscode:
                    return "codex-cli 0.144.0-alpha.4", (0, 144, 0, 0, 4)
                return "codex-cli 0.142.4", (0, 142, 4, 1, 0)

            environment = dict(os.environ)
            environment.pop("ABC_CANVAS_CODEX_COMMAND", None)
            environment["LOCALAPPDATA"] = str(local_app_data)
            with (
                patch.dict(os.environ, environment, clear=True),
                patch("codex_bridge.Path.home", return_value=home),
                patch("codex_bridge.shutil.which", return_value=None),
                patch.object(bridge, "codex_command_version", side_effect=fake_version),
            ):
                selected = bridge.resolve_codex_command()

            self.assertEqual(Path(selected), vscode)


if __name__ == "__main__":
    unittest.main()
