from __future__ import annotations

import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import launcher


class PortableLauncherTests(unittest.TestCase):
    def test_port_used_by_another_copy_is_not_reused(self):
        class Response:
            def __enter__(self):
                return self
            def __exit__(self, *_):
                pass
            def read(self, *_):
                return json.dumps({'application': 'ABC Canvas', 'root': str(launcher.ROOT / 'different-copy')}).encode()
        with patch('launcher.urllib.request.build_opener') as build:
            build.return_value.open.return_value = Response()
            self.assertEqual('other', launcher.server_identity(7891))

    def test_failed_install_does_not_leave_success_stamp(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'requirements.txt').write_text('fastapi\n')
            python = root / 'python.exe'
            python.touch()
            stamp = root / 'stamp'
            with patch.multiple(launcher, ROOT=root, PYTHON=python, STAMP=stamp), patch('launcher.subprocess.run') as run, patch('launcher.run', side_effect=RuntimeError('network unavailable')):
                run.return_value.returncode = 1
                with self.assertRaisesRegex(RuntimeError, 'network unavailable'):
                    launcher.prepare_environment()
            self.assertFalse(stamp.exists())

    def test_busy_port_does_not_install_or_stop_any_process(self):
        with patch('launcher.server_identity', return_value='busy'), patch('launcher.prepare_environment') as prepare:
            with self.assertRaisesRegex(RuntimeError, 'in use'):
                launcher.main(['start', '--no-browser'])
            prepare.assert_not_called()

    def test_explicit_codex_override_is_respected(self):
        with patch.dict('os.environ', {'ABC_CANVAS_CODEX_COMMAND': 'custom-codex'}):
            self.assertEqual('custom-codex', launcher.find_codex())

    def test_exit_requests_graceful_server_shutdown(self):
        import app as canvas
        from types import SimpleNamespace
        server = SimpleNamespace(should_exit=False)
        with patch.object(canvas.app.state, 'launcher_server', server, create=True), patch('app.time.sleep'), patch('app.subprocess.Popen') as popen:
            canvas.shutdown_later([123])
        self.assertTrue(server.should_exit)
        popen.assert_not_called()
