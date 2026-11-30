from __future__ import annotations

import argparse
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable


REFERENCE_RE = re.compile(r"(?:参照先|参照)\s*:\s*(.+)")
MARKDOWN_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)]+\.md)\)")


def _stable_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _hash_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _path_key(path: Path) -> str:
    try:
        return str(path.resolve(strict=False)).replace("\\", "/").casefold()
    except OSError:
        return str(path).replace("\\", "/").casefold()


def _display_path(path: Path) -> str:
    return str(path.resolve(strict=False))


def _is_under(path: Path, parent: Path) -> bool:
    try:
        path.resolve(strict=False).relative_to(parent.resolve(strict=False))
        return True
    except ValueError:
        return False


@dataclass
class RuleResolver:
    root: Path = field(default_factory=lambda: Path(__file__).resolve().parent)
    mandatory_files: list[Path] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.root = Path(self.root)
        if not self.mandatory_files:
            self.mandatory_files = [self.root / "AGENTS.md"]

    @property
    def agent_rules_root(self) -> Path:
        return self.root / "_agent_rules"

    @property
    def gui_rules_root(self) -> Path:
        return self.agent_rules_root / "06_gui"

    @property
    def toolbox_gui_root(self) -> Path:
        return self.root / "utility" / "toolbox_gui"

    @property
    def tools_scripts_root(self) -> Path:
        return self.root / "tools" / "scripts"

    @property
    def code_parts_root(self) -> Path:
        return self.root / "tools" / "api-scripts" / "repo" / "code_parts" / "python"

    def resolve(
        self,
        target_paths: Iterable[str | Path],
        *,
        work_type: str = "",
        change_type: str = "",
    ) -> dict[str, Any]:
        targets = [Path(path) for path in target_paths if str(path or "").strip()]
        if not targets:
            targets = [Path.cwd()]

        normalized_targets = [_display_path(path) for path in sorted(targets, key=_path_key)]
        queue: list[tuple[Path, str, str]] = []
        files: dict[str, dict[str, Any]] = {}
        missing: list[dict[str, str]] = []
        seen_missing: set[str] = set()

        def add_missing(path: Path, reason: str, source: str) -> None:
            key = _path_key(path)
            if key in seen_missing:
                return
            seen_missing.add(key)
            missing.append({"path": _display_path(path), "reason": reason, "source": source})

        def enqueue(path: Path, reason: str, source: str) -> None:
            for candidate in self._expand_path(path):
                if candidate.exists() and candidate.is_file():
                    key = _path_key(candidate)
                    if key not in files:
                        queue.append((candidate, reason, source))
                else:
                    add_missing(candidate, reason, source)

        for file_path in self.mandatory_files:
            enqueue(file_path, "workspace root rule entry", "mandatory")

        for target in targets:
            for agent_file in self._ancestor_agent_files(target):
                enqueue(agent_file, f"ancestor AGENTS.md for {target}", "ancestor")

        include_gui = self._requires_gui_rules(targets, work_type=work_type, change_type=change_type)
        if include_gui:
            enqueue(self.gui_rules_root, "GUI work type rule pack", "manifest")

        for target in targets:
            if _is_under(target, self.tools_scripts_root):
                enqueue(self.tools_scripts_root / "AGENTS.md", "tools script rule", "target")
            if _is_under(target, self.toolbox_gui_root) or _is_under(target, self.tools_scripts_root):
                enqueue(self.toolbox_gui_root / "AGENTS.md", "toolbox GUI rule", "target")
                enqueue(self.toolbox_gui_root / "docs", "toolbox GUI design documents", "target")
                for component in (
                    "qt_dropdown",
                    "qt_table_columns",
                    "qt_scroll_guard",
                    "qt_anchor_splitter",
                    "qt_drag_click_guard",
                ):
                    enqueue(self.code_parts_root / component / "README.md", f"{component} common component contract", "target")
                    enqueue(self.code_parts_root / component / f"{component}.py", f"{component} implementation contract", "target")
                enqueue(self.code_parts_root / "qt_table_columns" / "tests", "table state preservation tests", "target")

        while queue:
            path, reason, source = queue.pop(0)
            key = _path_key(path)
            if key in files:
                continue
            try:
                data = path.read_bytes()
            except OSError:
                add_missing(path, reason, source)
                continue
            text = data.decode("utf-8-sig", errors="replace")
            files[key] = {
                "path": _display_path(path),
                "sha256": _hash_bytes(data),
                "bytes": len(data),
                "reason": reason,
                "source": source,
                "classification": self._classify(path),
            }
            for ref in self._references_from_text(text, base_dir=path.parent):
                enqueue(ref, f"referenced from {path.name}", _display_path(path))

        ordered_files = [files[key] for key in sorted(files)]
        checks = self._required_checks(targets, work_type=work_type, change_type=change_type)
        stable_payload = {
            "targetPaths": normalized_targets,
            "workType": str(work_type or ""),
            "changeType": str(change_type or ""),
            "ruleFiles": [
                {
                    "path": item["path"],
                    "sha256": item["sha256"],
                    "reason": item["reason"],
                    "source": item["source"],
                    "classification": item["classification"],
                }
                for item in ordered_files
            ],
            "missingReferences": sorted(missing, key=lambda item: item["path"].casefold()),
            "requiredChecks": checks,
        }
        ruleset_hash = _hash_bytes(_stable_json(stable_payload).encode("utf-8"))
        return {
            "schema": "abc_canvas_rule_resolver.v1",
            "mode": "shadow",
            "rulesetHash": ruleset_hash,
            **stable_payload,
            "summary": {
                "fileCount": len(ordered_files),
                "missingReferenceCount": len(missing),
                "requiredCheckCount": len(checks),
            },
            "humanSummary": self.human_summary(stable_payload, ruleset_hash),
        }

    def _expand_path(self, path: Path) -> list[Path]:
        path = Path(path)
        if path.exists() and path.is_dir():
            ignored_dirs = {".pytest_cache", "__pycache__", ".git", ".mypy_cache", ".ruff_cache"}
            return sorted(
                (
                    p
                    for p in path.rglob("*.md")
                    if p.is_file() and not any(part in ignored_dirs for part in p.parts)
                ),
                key=_path_key,
            )
        return [path]

    def _ancestor_agent_files(self, target: Path) -> list[Path]:
        target = Path(target)
        start = target if target.is_dir() else target.parent
        candidates = [start / "AGENTS.md"]
        candidates.extend(parent / "AGENTS.md" for parent in start.parents)
        return [path for path in candidates if path.exists()]

    def _references_from_text(self, text: str, *, base_dir: Path) -> list[Path]:
        refs: list[Path] = []
        for line in text.splitlines():
            match = REFERENCE_RE.search(line)
            if not match:
                continue
            raw = match.group(1).strip().strip("`").strip()
            refs.append(self._resolve_reference(raw, base_dir))
        for raw in MARKDOWN_LINK_RE.findall(text):
            refs.append(self._resolve_reference(raw.strip(), base_dir))
        return refs

    def _resolve_reference(self, raw: str, base_dir: Path) -> Path:
        if not raw or re.match(r"^[a-z]+://", raw, re.IGNORECASE):
            return base_dir / raw
        normalized = raw.replace("\\", "/")
        if re.match(r"^[A-Za-z]:/", normalized):
            return Path(normalized)
        return base_dir / normalized

    def _requires_gui_rules(self, targets: list[Path], *, work_type: str, change_type: str) -> bool:
        marker = f"{work_type} {change_type}".casefold()
        if any(token in marker for token in ("gui", "ui", "pyqt", "qt", "画面", "道具箱")):
            return True
        return any(_is_under(target, self.toolbox_gui_root) for target in targets)

    def _classify(self, path: Path) -> str:
        if _is_under(path, self.gui_rules_root):
            return "明文化済み:GUI正本"
        if _is_under(path, self.agent_rules_root):
            return "明文化済み:共通ルール"
        if _is_under(path, self.toolbox_gui_root / "docs"):
            return "明文化済み:道具箱GUI設計契約"
        if _is_under(path, self.code_parts_root):
            return "実装から読み取れる既存契約:基本パーツ"
        if path.name == "AGENTS.md":
            return "明文化済み:AGENTS"
        return "実装または参考資料"

    def _required_checks(self, targets: list[Path], *, work_type: str, change_type: str) -> list[dict[str, Any]]:
        checks: list[dict[str, Any]] = [
            {"id": "ruleset_manifest", "label": "適用ルール一覧とhashを残す", "requiredIn": "shadow"},
        ]
        if self._requires_gui_rules(targets, work_type=work_type, change_type=change_type):
            checks.extend(
                [
                    {"id": "gui_human_usable", "label": "人間が操作しやすい画面になっている", "requiredIn": "required"},
                    {"id": "gui_api_parity", "label": "GUI主要操作をAPIまたはCLIから実行できる", "requiredIn": "required"},
                    {"id": "gui_persistent_state", "label": "必要な画面状態を保存・復元する", "requiredIn": "required"},
                    {"id": "gui_shared_components", "label": "既存基本パーツを使う", "requiredIn": "required"},
                    {"id": "gui_runtime_separated", "label": "重い処理をGUIスレッドから分離する", "requiredIn": "required"},
                    {"id": "gui_real_screen", "label": "実画面で起動・操作・復元を確認する", "requiredIn": "required"},
                ]
            )
        if any(_is_under(target, self.toolbox_gui_root) or _is_under(target, self.tools_scripts_root) for target in targets):
            checks.append(
                {"id": "toolbox_classic_modern", "label": "道具箱classicとmodernの両方で確認する", "requiredIn": "required"}
            )
        return checks

    @staticmethod
    def human_summary(payload: dict[str, Any], ruleset_hash: str) -> str:
        files = payload.get("ruleFiles") or []
        checks = payload.get("requiredChecks") or []
        missing = payload.get("missingReferences") or []
        return (
            f"ruleset {ruleset_hash[:12]}: {len(files)} files, "
            f"{len(checks)} checks, {len(missing)} missing references"
        )


def resolve_rules(
    target_paths: Iterable[str | Path],
    *,
    work_type: str = "",
    change_type: str = "",
    root: str | Path | None = None,
) -> dict[str, Any]:
    return RuleResolver(root=Path(root) if root else Path(__file__).resolve().parent).resolve(target_paths, work_type=work_type, change_type=change_type)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Resolve applicable ABC Canvas rule files.")
    parser.add_argument("--target-path", action="append", default=[])
    parser.add_argument("--work-type", default="")
    parser.add_argument("--change-type", default="")
    parser.add_argument("--root", default=str(Path(__file__).resolve().parent))
    parser.add_argument("--human", action="store_true")
    args = parser.parse_args(argv)
    result = resolve_rules(
        args.target_path,
        work_type=args.work_type,
        change_type=args.change_type,
        root=args.root,
    )
    if args.human:
        print(result["humanSummary"])
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
