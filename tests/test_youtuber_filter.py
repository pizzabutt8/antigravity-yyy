"""Tests for YouTuber-name blocking filter & dashboard Gemini API key override priority."""
from __future__ import annotations

import os
import unittest
from unittest.mock import patch

import backend.services.ai_gateway as gw
from backend.services.youtuber_filter import (
    contains_youtuber_name,
    filter_topics_no_youtubers,
    sanitize_reference_titles,
)


class YouTuberFilterTests(unittest.TestCase):
    def test_blocks_all_requested_and_common_youtubers(self) -> None:
        banned_samples = [
            "Anshu Bisht Ne Dhund Liya Void Ka Secret Portal! 💀",
            "Techno Gamerz ka secret castle",
            "technogamer ne banaya trap",
            "Mythpat ka crazy Minecraft glitch",
            "Mithpat aur GamerFleet SMP",
            "SmartyPie ne toda bedrock",
            "Dream vs Technoblade secret seed",
            "MrBeast 100 players challenge",
            "Total Gaming ne khela Minecraft",
            "Live Insaan aur Triggered Insaan",
            "AnshuBhist secret base",
        ]
        for s in banned_samples:
            self.assertIsNotNone(contains_youtuber_name(s), f"Failed to block: {s}")

    def test_allows_pure_minecraft_topics_and_lore_characters(self) -> None:
        safe_samples = [
            "Abandoned Mineshaft Ka Dark Secret! 💀",
            "Herobrine Ki Asli Kahani Jo 99% Log Nahi Jante",
            "Why Does the Ghast Always Cry in Minecraft?",
            "Warden Aur Ancient City Ka Raaz",
            "Steve Aur Alex Ka Hidden Portal",
            "Enderman Ko Pani Se Dar Kyu Lagta Hai?",
        ]
        for s in safe_samples:
            self.assertIsNone(contains_youtuber_name(s), f"False positive on: {s}")

    def test_filter_topics_and_reference_sanitization(self) -> None:
        topics = [
            {"title_hindi": "Anshu Bisht Ka Void Secret!", "topic_core": "creator discovers portal"},
            {"title_hindi": "Techno Gamerz New Base", "topic_core": "mansion tour"},
            {"title_hindi": "Ancient City Portal Ka Raaz! 😱", "topic_core": "hidden sculk mystery"},
        ]
        clean, rejected = filter_topics_no_youtubers(topics)
        self.assertEqual(len(clean), 1)
        self.assertEqual(len(rejected), 2)
        self.assertEqual(clean[0]["title_hindi"], "Ancient City Portal Ka Raaz! 😱")

        refs = sanitize_reference_titles(["Mythpat Funny Moment", "Why Ghasts Cry"])
        self.assertEqual(refs, ["Why Ghasts Cry"])

    def test_dashboard_gemini_key_takes_priority(self) -> None:
        gw.invalidate_provider_cache("gemini")
        with patch.dict(os.environ, {"GEMINI_API_KEY": "env_secret_key_1234567890"}, clear=False), \
             patch.object(gw, "get_dashboard_gemini_key", return_value="dash_override_key_9876543210"):
            cfg, key, src = gw._provider_config("gemini")
            self.assertEqual(key, "dash_override_key_9876543210")
            self.assertEqual(src, "dashboard_override")
            self.assertTrue(cfg["enabled"])
            self.assertEqual(cfg["priority"], 1)

        with patch.dict(os.environ, {"GEMINI_API_KEY": "env_secret_key_1234567890"}, clear=False), \
             patch.object(gw, "get_dashboard_gemini_key", return_value=""):
            _cfg, key2, src2 = gw._provider_config("gemini")
            self.assertEqual(key2, "env_secret_key_1234567890")
            self.assertEqual(src2, "environment")


if __name__ == "__main__":
    unittest.main()
