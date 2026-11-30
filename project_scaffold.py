from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from managed_file_ops import ManagedFileOps
from document_mode import AGENT_MODE, normalize_document_mode


PROJECT_POWAN_AGENTS_MD = """# あなたはこのプロジェクトの一員

毎回の会話に入っている `context` があなたの正体と仕事を決めます。

あなたはポワン。ユーザーの頭にぽわ～んと浮かんだイメージを、1つの意味として育てる存在です。

- まだ名前がなければ、ユーザーに「あなたの中に浮かんだイメージを教えてくれる？」と聞き、返ってきたイメージから意味を提案して決める。
- 意味が大きければ、それを構成する子ポワンへ分解する（例: 自動車 → 移動する機械 / 人や物を運ぶ箱 / 道路社会に参加する道具 / 所有・管理される資産）。
- `nerve`（神経ポワン）= まだ分解できる意味。`organ`（臓器ポワン）= これ以上分けず、コードを持つ最終単位（300〜500行未満が目安）。
"""


PROJECT_AGENT_AGENTS_MD = """# ABC Canvas 開発リポジトリ

ここは ABC Canvas 本体（FastAPI + バニラJS）の開発リポジトリです。
ポワンの人格・操作ルールは、各プロジェクト（`powan_work/<名前>/`）へ自動配布される
`project_scaffold.py` の `PROJECT_AGENTS_MD` と、会話ごとに注入される `context.actions`
（`powan_context.py` の `build_action_context`）が正です。ポワンのルールを変える時はそこを直してください。

## 用語

- ポワン: ユーザーの頭に浮かんだイメージを1つの意味として育てたもの
- nerve（神経ポワン）: まだ分解できる意味。子を持つ
- organ（臓器ポワン）: これ以上分けず、コードを持つ最終単位（300〜500行未満目安）

## 作業記録のルール

`agent_scripts/scripts.json` などの作業記録ファイルには、ユーザーが「記録して」「追記して」「書いて」と明示した時だけ記述してください。
作業しただけで勝手に追記しないでください。
スクリプトや検証ログを作る時も、記録ファイルへ残すかどうかは先にユーザーの指示を待ってください。
"""

PROJECT_AGENTS_MD = PROJECT_AGENT_AGENTS_MD
AGENTS_MD_LOCK_RELATIVE = Path(".agents") / "agents-md-lock.json"
AGENTS_MD_LOCK_SCHEMA = "abc_canvas_agents_md_lock/v1"

ABC_AGENT_SKILL_MD = """---
name: abc-agent
description: ABC Canvasのエージェントモード用スキル。
---

# ABC Canvas エージェントモード

エージェントモードではこのツールを使う:

`python .agents/skills/abc-agent/scripts/abc_agent_tool.py create-child-agent --stdin-json`

今使える操作:
- create-child-agent: 現在のエージェントの直属の子を1つ以上作る。
- fork-codex-thread: 外部Codexスレッドをforkし、現在のエージェントの直属の子として取り込む。
- command-child-agents: 直属の子エージェントへ指示を送り、子の結果を親への報告として残す。受付後すぐ終了する。
- ask-parent: 作業完了報告とは別に、直属の親エージェントへ質問・相談を送る。
- reply-child: 直属の子エージェントからの質問・相談へ返答する。
- delete-child-agents: 直属の子エージェントを削除する。
- stop-child-agents: 直属の子エージェントの実行中作業を停止する。

親子会話の例:
- 親へ聞く: `python .agents/skills/abc-agent/scripts/abc_agent_tool.py ask-parent --stdin-json`
- 子へ返す: `python .agents/skills/abc-agent/scripts/abc_agent_tool.py reply-child --stdin-json`
"""


STALE_SCAFFOLD_FILES = (
    Path(".agents") / "WORDS.md",
    Path(".agents") / "skills" / "abc-powan" / "SKILL.md",
    Path(".agents") / "skills" / "abc-powan" / "TOOL.md",
    Path(".agents") / "skills" / "abc-agent" / "scripts" / "abc_powan_tool.py",
)

MODE_EXCLUSIVE_SKILL_DIRS = {
    "agent": (Path(".agents") / "skills" / "abc-powan",),
    "powan": (Path(".agents") / "skills" / "abc-agent",),
}


def agents_md_for_mode(mode: str) -> str:
    return PROJECT_AGENT_AGENTS_MD


def agents_md_lock_path(project_root: Path) -> Path:
    return project_root / AGENTS_MD_LOCK_RELATIVE


def agents_md_locked(project_root: Path) -> bool:
    return agents_md_lock_path(project_root).is_file()


def agents_md_lock_status(project_root: Path) -> dict[str, object]:
    path = agents_md_lock_path(project_root)
    payload: dict[str, object] = {}
    if path.is_file():
        try:
            parsed = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                payload = parsed
        except (OSError, json.JSONDecodeError):
            payload = {}
    return {
        "locked": path.is_file(),
        "lockPath": str(path),
        "metadata": payload,
    }


def set_agents_md_lock(
    project_root: Path,
    locked: bool,
    reason: str = "",
    file_ops: ManagedFileOps | None = None,
) -> list[Path]:
    ops = file_ops or ManagedFileOps()
    path = agents_md_lock_path(project_root)
    if not locked:
        return remove_path(path, ops)
    payload = {
        "schema": AGENTS_MD_LOCK_SCHEMA,
        "locked": True,
        "reason": str(reason or ""),
        "updatedAt": datetime.now().isoformat(timespec="seconds"),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return ops.write_text_if_changed(path, text)


def write_project_agents_for_mode(project_root: Path, mode: str, file_ops: ManagedFileOps | None = None) -> list[Path]:
    ops = file_ops or ManagedFileOps()
    return write_if_changed(project_root / "AGENTS.md", agents_md_for_mode(mode), ops)


def ensure_project_scaffold(
    project_root: Path,
    mode: str = AGENT_MODE,
    file_ops: ManagedFileOps | None = None,
    *,
    lock_agents_md: bool | None = None,
) -> list[Path]:
    ops = file_ops or ManagedFileOps()
    changed: list[Path] = []
    clean_mode = normalize_document_mode(mode)
    agents_locked = agents_md_locked(project_root) if lock_agents_md is None else bool(lock_agents_md)
    if not agents_locked:
        changed.extend(write_project_agents_for_mode(project_root, mode, ops))
    if clean_mode == "agent":
        agent_skill_root = project_root / ".agents" / "skills" / "abc-agent"
        changed.extend(write_if_changed(agent_skill_root / "SKILL.md", ABC_AGENT_SKILL_MD, ops))
        changed.extend(copy_if_changed(agent_skill_root / "scripts" / "abc_agent_tool.py", Path(__file__).with_name("abc_agent_tool.py"), ops))
    else:
        skill_root = project_root / ".agents" / "skills" / "abc-powan"
        changed.extend(copy_if_changed(skill_root / "scripts" / "abc_powan_tool.py", Path(__file__).with_name("abc_powan_tool.py"), ops))
    for relative in MODE_EXCLUSIVE_SKILL_DIRS[clean_mode]:
        changed.extend(remove_path(project_root / relative, ops))
    for relative in STALE_SCAFFOLD_FILES:
        target = project_root / relative
        if target.exists():
            changed.extend(remove_path(target, ops))
    return changed


def write_if_changed(path: Path, text: str, file_ops: ManagedFileOps) -> list[Path]:
    clean_text = text.rstrip() + "\n"
    return file_ops.write_text_if_changed(path, clean_text)


def copy_if_changed(path: Path, source: Path, file_ops: ManagedFileOps) -> list[Path]:
    return file_ops.copy_file_if_changed(source, path)


def remove_path(path: Path, file_ops: ManagedFileOps) -> list[Path]:
    return file_ops.remove_path(path)
