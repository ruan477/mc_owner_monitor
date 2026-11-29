"""Speaker tag is configurable and rendered as <name> text, never [name]."""
import importlib
import json
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "mc_owner_monitor_prefix_offline"
if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT)]
    sys.modules[PACKAGE] = package
B = importlib.import_module(PACKAGE + ".chat_bridge")


def payload(command):
    _verb, target, json_text = command.split(" ", 2)
    return target, json.loads(json_text)["text"]


class SpeakerTagTests(unittest.TestCase):
    def test_default_tellraw_uses_angle_brackets(self):
        target, text = payload(B.tellraw("在呢", "@a", "纺希"))
        self.assertEqual(target, "@a")
        self.assertEqual(text, "<纺希> 在呢")

    def test_configured_name(self):
        self.assertEqual(B.speaker_name({"reply_prefix": "Neko"}), "Neko")
        target, text = payload(B.tellraw("hi", "Steve", B.speaker_name({"reply_prefix": "Neko"})))
        self.assertEqual(target, "Steve")
        self.assertEqual(text, "<Neko> hi")

    def test_blank_or_bracketed_name_falls_back(self):
        self.assertEqual(B.speaker_name({}), "纺希")
        self.assertEqual(B.speaker_name({"reply_prefix": "   "}), "纺希")
        self.assertEqual(B.speaker_name({"reply_prefix": "<坏>"}), "坏")

    def test_remember_covers_new_tag_only(self):
        bridge = B.ChatBridge({"reply_prefix": "Neko"}, None, None, None, None)
        bridge.remember("在呢")
        self.assertIn(bridge.digest("在呢"), bridge.sent)
        self.assertIn(bridge.digest("<Neko> 在呢"), bridge.sent)
        self.assertNotIn(bridge.digest("[Kira] 在呢"), bridge.sent)


if __name__ == "__main__":
    unittest.main(verbosity=2)
