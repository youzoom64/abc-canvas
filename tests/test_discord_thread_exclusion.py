from __future__ import annotations

import unittest

from abc_discord_bridge import discord_thread_is_ignored
from app import normalize_discord_settings


class DiscordThreadExclusionTests(unittest.TestCase):
    def test_normalization_deduplicates_thread_ids(self) -> None:
        settings = normalize_discord_settings({"ignoredThreadIds": ["123", "123", "", 456]})
        self.assertEqual(["123", "456"], settings["ignoredThreadIds"])

    def test_only_configured_thread_is_ignored(self) -> None:
        config = {"ignoredThreadIds": ["thread-direct"]}
        self.assertTrue(discord_thread_is_ignored(config, "thread-direct"))
        self.assertFalse(discord_thread_is_ignored(config, "thread-other"))
        self.assertFalse(discord_thread_is_ignored(config, ""))


if __name__ == "__main__":
    unittest.main()
