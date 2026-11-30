from __future__ import annotations

import argparse
import json
from pathlib import Path

from project_scaffold import (
    ABC_AGENT_SKILL_MD,
    AGENTS_MD_LOCK_RELATIVE,
    MODE_EXCLUSIVE_SKILL_DIRS,
    STALE_SCAFFOLD_FILES,
    agents_md_for_mode,
    agents_md_locked,
    ensure_project_scaffold,
    set_agents_md_lock,
)


ROOT = Path(__file__).resolve().parent
POWAN_WORK = ROOT / "powan_work"
ABC_POWAN_TOOL = ROOT / "abc_powan_tool.py"
ABC_AGENT_TOOL = ROOT / "abc_agent_tool.py"
SKILL_TOOL_RELATIVE = Path(".agents") / "skills" / "abc-powan" / "scripts" / "abc_powan_tool.py"
AGENT_SKILL_RELATIVE = Path(".agents") / "skills" / "abc-agent" / "SKILL.md"
AGENT_TOOL_RELATIVE = Path(".agents") / "skills" / "abc-agent" / "scripts" / "abc_agent_tool.py"


def iter_projects(powan_work: Path, only: str | None) -> list[Path]:
    if not powan_work.exists():
        raise SystemExit(f"powan_work not found: {powan_work}")
    projects = [path for path in powan_work.iterdir() if path.is_dir()]
    if only:
        projects = [path for path in projects if path.name == only]
        if not projects:
            raise SystemExit(f"project not found: {only}")
    return sorted(projects, key=lambda path: path.name.lower())


def project_mode(project_root: Path) -> str:
    path = project_root / "project.powan"
    if not path.exists():
        return "powan"
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return "powan"
    return "agent" if str(document.get("mode") or "").strip().lower() == "agent" else "powan"


def pending_changes(project_root: Path, mode: str, *, agents_locked: bool | None = None) -> list[str]:
    changes: list[str] = []
    lock_active = agents_md_locked(project_root) if agents_locked is None else bool(agents_locked)
    if lock_active:
        changes.append("SKIP    AGENTS.md (locked)")
    else:
        agents_md = project_root / "AGENTS.md"
        clean_text = agents_md_for_mode(mode).rstrip() + "\n"
        if not agents_md.exists():
            changes.append("CREATE  AGENTS.md")
        elif agents_md.read_text(encoding="utf-8") != clean_text:
            changes.append("UPDATE  AGENTS.md")
    if mode == "agent":
        agent_skill_target = project_root / AGENT_SKILL_RELATIVE
        agent_skill_text = ABC_AGENT_SKILL_MD.rstrip() + "\n"
        if not agent_skill_target.exists():
            changes.append(f"CREATE  {AGENT_SKILL_RELATIVE}")
        elif agent_skill_target.read_text(encoding="utf-8") != agent_skill_text:
            changes.append(f"UPDATE  {AGENT_SKILL_RELATIVE}")
        agent_tool_target = project_root / AGENT_TOOL_RELATIVE
        agent_tool_text = ABC_AGENT_TOOL.read_text(encoding="utf-8")
        if not agent_tool_target.exists():
            changes.append(f"CREATE  {AGENT_TOOL_RELATIVE}")
        elif agent_tool_target.read_text(encoding="utf-8") != agent_tool_text:
            changes.append(f"UPDATE  {AGENT_TOOL_RELATIVE}")
    else:
        tool_target = project_root / SKILL_TOOL_RELATIVE
        tool_text = ABC_POWAN_TOOL.read_text(encoding="utf-8")
        if not tool_target.exists():
            changes.append(f"CREATE  {SKILL_TOOL_RELATIVE}")
        elif tool_target.read_text(encoding="utf-8") != tool_text:
            changes.append(f"UPDATE  {SKILL_TOOL_RELATIVE}")
    for relative in MODE_EXCLUSIVE_SKILL_DIRS[mode]:
        if (project_root / relative).exists():
            changes.append(f"DELETE  {relative}")
    for relative in STALE_SCAFFOLD_FILES:
        if (project_root / relative).exists():
            changes.append(f"DELETE  {relative}")
    return changes


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Sync ABC Canvas managed powan scaffold files into every powan_work project.",
    )
    parser.add_argument("--dry-run", action="store_true", help="show changes without writing files")
    parser.add_argument("--project", help="sync only one project directory name")
    lock_group = parser.add_mutually_exclusive_group()
    lock_group.add_argument("--lock-agents-md", action="store_true", help="lock AGENTS.md for the selected project")
    lock_group.add_argument("--unlock-agents-md", action="store_true", help="unlock AGENTS.md for the selected project")
    parser.add_argument("--lock-reason", default="", help="reason saved in the AGENTS.md lock file")
    args = parser.parse_args()

    if (args.lock_agents_md or args.unlock_agents_md) and not args.project:
        raise SystemExit("--project is required when locking or unlocking AGENTS.md")

    projects = iter_projects(POWAN_WORK, args.project)
    total_changed = 0

    print(f"powan_work: {POWAN_WORK}")
    print(f"mode: {'dry-run' if args.dry_run else 'write'}")

    for project_root in projects:
        mode = project_mode(project_root)
        print(f"\n[{project_root.name}] mode={mode}")
        currently_locked = agents_md_locked(project_root)
        effective_locked = True if args.lock_agents_md else False if args.unlock_agents_md else currently_locked
        changes: list[str] = []
        if args.lock_agents_md and not currently_locked:
            changes.append(f"CREATE  {AGENTS_MD_LOCK_RELATIVE}")
            if not args.dry_run:
                set_agents_md_lock(project_root, True, args.lock_reason)
        elif args.unlock_agents_md and currently_locked:
            changes.append(f"DELETE  {AGENTS_MD_LOCK_RELATIVE}")
            if not args.dry_run:
                set_agents_md_lock(project_root, False)
        changes.extend(pending_changes(project_root, mode, agents_locked=effective_locked))
        if not changes:
            print("  OK      (in sync)")
            continue
        for change in changes:
            print(f"  {change}")
        total_changed += sum(1 for change in changes if not change.startswith("SKIP"))
        if not args.dry_run:
            ensure_project_scaffold(project_root, mode)

    print("\nsummary:")
    print(f"  projects: {len(projects)}")
    print(f"  changes:  {total_changed}")
    if args.dry_run:
        print("  result:   no files were written")
    else:
        print("  result:   managed scaffold files are in sync")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
