"""Portable Windows launcher. Uses only the Python standard library."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import venv
import webbrowser

ROOT = Path(__file__).resolve().parent
VENV = ROOT / '.venv'
PYTHON = VENV / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
STAMP = VENV / '.abc-requirements.sha256'


def run(command: list[str], **kwargs) -> None:
    result = subprocess.run(command, cwd=ROOT, **kwargs)
    if result.returncode:
        raise RuntimeError(f'Command failed (exit {result.returncode}): {command[0]}')


def prepare_environment() -> Path:
    if sys.version_info < (3, 10):
        raise RuntimeError('Python 3.10 or newer is required: https://www.python.org/downloads/windows/')
    if not PYTHON.is_file():
        print('Creating .venv in the application folder...', flush=True)
        venv.EnvBuilder(with_pip=True).create(VENV)
    requirement_file = ROOT / 'requirements.txt'
    digest = hashlib.sha256(requirement_file.read_bytes()).hexdigest()
    installed = STAMP.read_text().strip() if STAMP.is_file() else ''
    check = subprocess.run([str(PYTHON), '-c', 'import fastapi, uvicorn, pydantic, discord'], cwd=ROOT)
    if installed != digest or check.returncode:
        print('Installing application packages (internet connection required)...', flush=True)
        run([str(PYTHON), '-m', 'pip', 'install', '-r', str(requirement_file)])
        run([str(PYTHON), '-c', 'import fastapi, uvicorn, pydantic, discord'])
        STAMP.write_text(digest + '\n', encoding='ascii')
    return PYTHON


def find_codex() -> str:
    override = os.environ.get('ABC_CANVAS_CODEX_COMMAND', '').strip().strip('"')
    if override:
        return override
    native = list((ROOT / '.tools' / 'node_modules' / '@openai').glob('codex-win32-*/vendor/*/bin/codex.exe'))
    if native:
        return str(native[0])
    local = ROOT / '.tools' / 'node_modules' / '.bin' / ('codex.cmd' if os.name == 'nt' else 'codex')
    if local.is_file():
        return str(local)
    for name in ('codex.exe', 'codex.cmd', 'codex'):
        found = shutil.which(name)
        if found:
            return found
    home = Path.home()
    appdata = Path(os.environ.get('LOCALAPPDATA', home / 'AppData' / 'Local'))
    candidates = list((appdata / 'OpenAI' / 'Codex' / 'bin').glob('*/codex.exe'))
    candidates += list((home / '.vscode' / 'extensions').glob('openai.chatgpt-*/bin/windows-x86_64/codex.exe'))
    return str(max(candidates, key=lambda p: p.stat().st_mtime)) if candidates else ''


def server_identity(port: int) -> str:
    """Distinguish this copy from another ABC server and unrelated port users."""
    try:
        # Never send a loopback request through a configured corporate proxy.
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(f'http://127.0.0.1:{port}/api/launcher/status', timeout=2) as response:
            value = json.load(response)
        if value.get('application') == 'ABC Canvas':
            return 'same' if Path(value.get('root', '')).resolve() == ROOT else 'other'
    except (OSError, ValueError):
        pass
    with socket.socket() as sock:
        sock.settimeout(0.3)
        return 'busy' if sock.connect_ex(('127.0.0.1', port)) == 0 else 'free'


def open_when_ready(port: int, stopped: threading.Event) -> None:
    deadline = time.monotonic() + 60
    while not stopped.is_set() and time.monotonic() < deadline:
        if server_identity(port) == 'same':
            webbrowser.open(f'http://127.0.0.1:{port}/')
            return
        stopped.wait(0.3)
    if not stopped.is_set():
        print(f'Browser was not opened. Check the server output, then open http://127.0.0.1:{port}/', flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='ABC Canvas setup and launch')
    parser.add_argument('mode', choices=['start', 'setup', 'codex-setup', 'login', 'doctor', 'serve'])
    parser.add_argument('--no-browser', action='store_true')
    parser.add_argument('--port', type=int, default=7891)
    args = parser.parse_args(argv)
    os.chdir(ROOT)
    print(f'ABC Canvas | {args.mode} | {ROOT}', flush=True)
    if args.mode == 'serve':
        import uvicorn
        import app as canvas
        server = uvicorn.Server(uvicorn.Config(canvas.app, host='127.0.0.1', port=args.port, access_log=False, timeout_graceful_shutdown=3))
        canvas.app.state.launcher_server = server
        server.run()
        if not server.started:
            raise RuntimeError('The server did not start. Check the console output.')
        return 0
    if args.mode == 'codex-setup':
        npm = shutil.which('npm.cmd' if os.name == 'nt' else 'npm')
        if not npm:
            raise RuntimeError('Install Node.js LTS from https://nodejs.org/ then run setup_codex.bat again.')
        run([npm, 'install', '--prefix', str(ROOT / '.tools'), '@openai/codex'])
        print('Codex installed in .tools. Next: double-click login_codex.bat.', flush=True)
        return 0
    codex = find_codex()
    if args.mode == 'login':
        if not codex:
            raise RuntimeError('Codex was not found. Run setup_codex.bat first.')
        run([codex, 'login'])
        return 0
    if args.mode == 'doctor':
        print(f'Python: {sys.executable}\nApplication environment: {PYTHON}\nCodex: {codex or "not found (run setup_codex.bat)"}\nPort: {server_identity(args.port)}', flush=True)
        if codex:
            run([codex, '--version'])
            run([codex, 'login', 'status'])
        return 0
    if args.mode == 'start':
        state = server_identity(args.port)
        if state == 'same':
            print('This copy of ABC Canvas is already running.', flush=True)
            if not args.no_browser:
                webbrowser.open(f'http://127.0.0.1:{args.port}/')
            return 0
        if state != 'free':
            raise RuntimeError(f'Port {args.port} is in use by another application or another ABC copy. Close that copy or choose --port NUMBER. No process was stopped.')
    python = prepare_environment()
    if args.mode == 'setup':
        print('Setup complete. Double-click start.bat to open ABC Canvas.', flush=True)
        return 0
    env = os.environ.copy()
    temp_root = ROOT / '.cache' / 'tmp'
    temp_root.mkdir(parents=True, exist_ok=True)
    env.update(TEMP=str(temp_root), TMP=str(temp_root))
    env.update(PYTHONUTF8='1', PYTHONIOENCODING='utf-8', ABC_CANVAS_API_BASE=f'http://127.0.0.1:{args.port}')
    if codex:
        env['ABC_CANVAS_CODEX_COMMAND'] = codex
    else:
        print('Codex is not installed yet. The Canvas will open; run setup_codex.bat and login_codex.bat before sending agent instructions.', flush=True)
    stopped = threading.Event()
    if not args.no_browser:
        threading.Thread(target=open_when_ready, args=(args.port, stopped), daemon=True).start()
    print(f'Opening http://127.0.0.1:{args.port}/ | Keep this window open. Press Ctrl+C to stop.', flush=True)
    try:
        run([str(python), str(ROOT / 'launcher.py'), 'serve', '--port', str(args.port)], env=env)
    finally:
        stopped.set()
    return 0


if __name__ == '__main__':
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print('\nABC Canvas stopped.', flush=True)
        raise SystemExit(0)
    except Exception as exc:
        print(f'\nERROR: {exc}', file=sys.stderr, flush=True)
        raise SystemExit(1)
