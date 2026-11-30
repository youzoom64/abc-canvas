from __future__ import annotations

from pathlib import Path

from rule_resolver import RuleResolver


def test_rule_resolver_walks_agents_references_and_gui_manifest(tmp_path: Path) -> None:
    root = tmp_path / "J"
    (root / "_agent_rules" / "01_basic_principles").mkdir(parents=True)
    (root / "_agent_rules" / "06_gui").mkdir(parents=True)
    (root / "tools" / "scripts" / "research_directives").mkdir(parents=True)
    (root / "utility" / "toolbox_gui" / "docs").mkdir(parents=True)

    (root / "AGENTS.md").write_text(
        f"第一章\n参照先: {root / '_agent_rules' / '01_basic_principles'}\n第六章\n参照先: {root / '_agent_rules' / '06_gui'}\n",
        encoding="utf-8",
    )
    (root / "_agent_rules" / "01_basic_principles" / "core_work_rules.md").write_text("# basic\n", encoding="utf-8")
    (root / "_agent_rules" / "06_gui" / "gui_design.md").write_text("# gui design\n", encoding="utf-8")
    (root / "_agent_rules" / "06_gui" / "gui_verification.md").write_text("# gui verification\n", encoding="utf-8")
    (root / "tools" / "scripts" / "AGENTS.md").write_text("# tools\n", encoding="utf-8")
    (root / "utility" / "toolbox_gui" / "AGENTS.md").write_text("# toolbox\n", encoding="utf-8")
    (root / "utility" / "toolbox_gui" / "docs" / "INTEGRATION_CONTRACT.md").write_text(
        "# integration\n",
        encoding="utf-8",
    )

    code_parts_root = root / "tools" / "api-scripts" / "repo" / "code_parts" / "python"
    for component in (
        "qt_dropdown",
        "qt_table_columns",
        "qt_scroll_guard",
        "qt_anchor_splitter",
        "qt_drag_click_guard",
    ):
        component_dir = code_parts_root / component
        component_dir.mkdir(parents=True)
        (component_dir / "README.md").write_text(f"# {component}\n", encoding="utf-8")
        (component_dir / f"{component}.py").write_text("# component\n", encoding="utf-8")
    (code_parts_root / "qt_table_columns" / "tests").mkdir()
    (code_parts_root / "qt_table_columns" / "tests" / "README.md").write_text("# tests\n", encoding="utf-8")

    target = root / "tools" / "scripts" / "research_directives"
    resolver = RuleResolver(root=root)
    first = resolver.resolve([target], work_type="gui", change_type="implementation")
    second = resolver.resolve([target], work_type="gui", change_type="implementation")

    assert first["rulesetHash"] == second["rulesetHash"]
    paths = {Path(item["path"]).name for item in first["ruleFiles"]}
    assert {"AGENTS.md", "core_work_rules.md", "gui_design.md", "gui_verification.md"}.issubset(paths)
    assert any(check["id"] == "gui_persistent_state" for check in first["requiredChecks"])
    assert first["missingReferences"] == []
