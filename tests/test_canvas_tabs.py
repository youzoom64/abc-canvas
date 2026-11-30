from __future__ import annotations

import unittest

from canvas_tabs import CanvasTabRegistry


class FakeClock:
    def __init__(self) -> None:
        self.value = 100.0

    def __call__(self) -> float:
        return self.value

    def advance(self, seconds: float) -> None:
        self.value += seconds


class CanvasTabRegistryTest(unittest.TestCase):
    def setUp(self) -> None:
        self.clock = FakeClock()
        self.registry = CanvasTabRegistry(stale_after_seconds=10.0, time_fn=self.clock)

    def test_same_project_reuses_existing_tab_and_changes_file(self) -> None:
        self.registry.register(tab_id="tab-a", project="Project A", file="one.powan")

        result = self.registry.request_open(project="Project A", file="two.powan", node_id="node-1", conversation_id=7)

        self.assertTrue(result["reused"])
        self.assertEqual(result["targetTabId"], "tab-a")
        self.assertIn("file=two.powan", result["url"])
        self.assertIn("node=node-1", result["url"])
        commands = self.registry.poll(tab_id="tab-a", after_sequence=0)["commands"]
        self.assertEqual(len(commands), 1)
        self.assertEqual(commands[0]["conversationId"], 7)

    def test_different_project_requires_a_new_tab(self) -> None:
        self.registry.register(tab_id="tab-a", project="Project A", file="project.powan")

        result = self.registry.request_open(project="Project B", file="project.powan")

        self.assertFalse(result["reused"])
        self.assertEqual(result["status"], "new-tab-required")

    def test_default_timeout_tolerates_background_tab_throttling(self) -> None:
        registry = CanvasTabRegistry(time_fn=self.clock)
        registry.register(tab_id="tab-a", project="Project A", file="project.powan")

        self.clock.advance(120.0)
        self.assertTrue(registry.request_open(project="Project A", file="project.powan")["reused"])

        self.clock.advance(61.0)
        stale = registry.request_open(project="Project A", file="project.powan")
        self.assertFalse(stale["reused"])
        self.assertEqual(stale["staleTabIds"], ["tab-a"])

    def test_closed_or_stale_tab_requires_a_new_tab(self) -> None:
        self.registry.register(tab_id="tab-a", project="Project A", file="project.powan")
        self.assertTrue(self.registry.unregister("tab-a"))
        self.assertFalse(self.registry.request_open(project="Project A", file="project.powan")["reused"])

        self.registry.register(tab_id="tab-b", project="Project A", file="project.powan")
        self.clock.advance(11.0)
        stale = self.registry.request_open(project="Project A", file="project.powan")
        self.assertFalse(stale["reused"])
        self.assertEqual(stale["staleTabIds"], ["tab-b"])

    def test_existing_duplicates_choose_freshest_without_closing_others(self) -> None:
        self.registry.register(tab_id="tab-old", project="Project A", file="project.powan")
        self.clock.advance(1.0)
        self.registry.register(tab_id="tab-new", project="Project A", file="project.powan")

        result = self.registry.request_open(project="Project A", file="project.powan")

        self.assertEqual(result["targetTabId"], "tab-new")
        self.assertEqual(result["duplicateTabIds"], ["tab-old"])
        self.assertEqual({tab["tabId"] for tab in self.registry.snapshot()}, {"tab-old", "tab-new"})

    def test_poll_re_registers_tab_after_server_registry_is_lost(self) -> None:
        replacement_registry = CanvasTabRegistry(stale_after_seconds=10.0, time_fn=self.clock)

        poll = replacement_registry.poll(
            tab_id="tab-a",
            after_sequence=0,
            project="Project A",
            file="project.powan",
        )

        self.assertEqual(poll["status"], "registered")
        reopened = replacement_registry.request_open(project="Project A", file="project.powan")
        self.assertTrue(reopened["reused"])
        self.assertEqual(reopened["targetTabId"], "tab-a")

    def test_poll_re_registers_tab_after_it_was_pruned_as_stale(self) -> None:
        self.registry.register(tab_id="tab-a", project="Project A", file="project.powan")
        self.clock.advance(11.0)

        poll = self.registry.poll(
            tab_id="tab-a",
            after_sequence=0,
            project="Project A",
            file="project.powan",
        )

        self.assertEqual(poll["status"], "registered")
        self.assertTrue(self.registry.request_open(project="Project A", file="project.powan")["reused"])


if __name__ == "__main__":
    unittest.main()
