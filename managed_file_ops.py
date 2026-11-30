from __future__ import annotations

import argparse
import filecmp
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


APP_ROOT = Path(__file__).resolve().parent
DEFAULT_LOG_PATH = APP_ROOT / "logs" / "managed_file_ops.jsonl"
DEFAULT_ALLOWED_ROOTS = (
    APP_ROOT / "powan_work",
    APP_ROOT / ".codex_powan_workspaces",
    APP_ROOT / ".agent_codex_workspaces",
)


class ManagedFileOpsError(RuntimeError):
    pass


class ManagedFileOps:
    def __init__(
        self,
        *,
        allowed_roots: Iterable[Path | str] | None = None,
        log_path: Path | str = DEFAULT_LOG_PATH,
        dry_run: bool = False,
    ) -> None:
        self.allowed_roots = tuple(self._resolve_path(root) for root in (allowed_roots or DEFAULT_ALLOWED_ROOTS))
        self.log_path = self._resolve_path(log_path)
        self.dry_run = bool(dry_run)

    def ensure_dir(self, path: Path | str) -> list[Path]:
        target = self._assert_allowed(path)
        changed = not target.exists()
        if changed and not self.dry_run:
            target.mkdir(parents=True, exist_ok=True)
        self._log("ensure_dir", target=target, changed=changed)
        return [target] if changed else []

    def write_text_if_changed(self, path: Path | str, text: str, *, encoding: str = "utf-8") -> list[Path]:
        target = self._assert_allowed(path)
        current = None
        if target.exists():
            current = target.read_text(encoding=encoding)
        changed = current != text
        if changed and not self.dry_run:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(text, encoding=encoding)
        self._log("write_text_if_changed", target=target, changed=changed, bytes=len(text.encode(encoding)))
        return [target] if changed else []

    def copy_file_if_changed(self, source: Path | str, target: Path | str, *, encoding: str = "utf-8") -> list[Path]:
        source_path = self._resolve_path(source)
        target_path = self._assert_allowed(target)
        if not source_path.is_file():
            raise ManagedFileOpsError(f"source file not found: {source_path}")
        text = source_path.read_text(encoding=encoding)
        current = target_path.read_text(encoding=encoding) if target_path.exists() else None
        changed = current != text
        if changed and not self.dry_run:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            target_path.write_text(text, encoding=encoding)
        self._log("copy_file_if_changed", source=source_path, target=target_path, changed=changed)
        return [target_path] if changed else []

    def copytree(self, source: Path | str, target: Path | str, *, dirs_exist_ok: bool = True) -> list[Path]:
        source_path = self._assert_allowed(source)
        target_path = self._assert_allowed(target)
        if not source_path.is_dir():
            self._log("copytree", source=source_path, target=target_path, changed=False, skipped="source_missing")
            return []
        changed = self._tree_differs(source_path, target_path)
        if changed and not self.dry_run:
            shutil.copytree(source_path, target_path, dirs_exist_ok=dirs_exist_ok)
        self._log("copytree", source=source_path, target=target_path, changed=changed)
        return [target_path] if changed else []

    def remove_path(self, path: Path | str) -> list[Path]:
        target = self._assert_allowed(path)
        if target in self.allowed_roots:
            raise ManagedFileOpsError(f"refusing to remove managed root: {target}")
        changed = target.exists()
        if changed and not self.dry_run:
            if target.is_dir():
                shutil.rmtree(target)
            else:
                target.unlink()
        self._log("remove_path", target=target, changed=changed)
        return [target] if changed else []

    def _tree_differs(self, source: Path, target: Path) -> bool:
        if not target.exists():
            return True
        if not target.is_dir():
            return True
        comparison = filecmp.dircmp(source, target)
        if comparison.left_only or comparison.right_only or comparison.diff_files or comparison.funny_files:
            return True
        return any(self._tree_differs(Path(comparison.left) / name, Path(comparison.right) / name) for name in comparison.common_dirs)

    def _assert_allowed(self, path: Path | str) -> Path:
        target = self._resolve_path(path)
        if any(target == root or root in target.parents for root in self.allowed_roots):
            return target
        allowed = ", ".join(str(root) for root in self.allowed_roots)
        raise ManagedFileOpsError(f"path is outside managed roots: {target}; allowed: {allowed}")

    def _resolve_path(self, path: Path | str) -> Path:
        return Path(path).resolve(strict=False)

    def _log(self, operation: str, **payload: Any) -> None:
        record = {
            "time": datetime.now().isoformat(timespec="milliseconds"),
            "operation": operation,
            "dryRun": self.dry_run,
        }
        for key, value in payload.items():
            record[key] = str(value) if isinstance(value, Path) else value
        if self.dry_run:
            return
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="ABC Canvas managed file operation guard")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--allowed-root", action="append", default=[])
    subparsers = parser.add_subparsers(dest="command", required=True)

    subparsers.add_parser("check")

    mkdir_parser = subparsers.add_parser("mkdir")
    mkdir_parser.add_argument("path")

    remove_parser = subparsers.add_parser("remove")
    remove_parser.add_argument("path")

    copy_parser = subparsers.add_parser("copy-file")
    copy_parser.add_argument("source")
    copy_parser.add_argument("target")

    copytree_parser = subparsers.add_parser("copytree")
    copytree_parser.add_argument("source")
    copytree_parser.add_argument("target")

    args = parser.parse_args()
    allowed_roots = [Path(root) for root in args.allowed_root] or None
    ops = ManagedFileOps(allowed_roots=allowed_roots, dry_run=args.dry_run)
    if args.command == "check":
        print("managed_file_ops: ok")
        for root in ops.allowed_roots:
            print(f"allowed: {root}")
        return 0
    if args.command == "mkdir":
        changed = ops.ensure_dir(args.path)
    elif args.command == "remove":
        changed = ops.remove_path(args.path)
    elif args.command == "copy-file":
        changed = ops.copy_file_if_changed(args.source, args.target)
    elif args.command == "copytree":
        changed = ops.copytree(args.source, args.target)
    else:
        raise ManagedFileOpsError(f"unknown command: {args.command}")
    print(json.dumps({"changed": [str(path) for path in changed]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
