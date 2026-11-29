"""Player chat must match with and without the [Not Secure] prefix (1.19+)."""
import importlib
import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "mc_owner_monitor_chat_offline"
if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT)]
    sys.modules[PACKAGE] = package
E = importlib.import_module(PACKAGE + ".events")


class ChatRegexTests(unittest.TestCase):
    def test_plain_chat(self):
        self.assertEqual(E.CHAT.fullmatch("<Steve> hi there").groups(), ("Steve", "hi there"))

    def test_not_secure_prefix(self):
        self.assertEqual(E.CHAT.fullmatch("[Not Secure] <Steve> 纺希在吗").groups(), ("Steve", "纺希在吗"))

    def test_secure_prefix_is_not_chat(self):
        self.assertIsNone(E.CHAT.fullmatch("[Secure] <Steve> signed"))

    def test_header_then_chat(self):
        line = "[10:35:42] [Server thread/INFO]: [Not Secure] <XOyayaei335OX> 纺希在吗"
        header = E.HEADER.match(line)
        self.assertIsNotNone(header)
        body = header.group(4)
        self.assertEqual(E.CHAT.fullmatch(body).groups(), ("XOyayaei335OX", "纺希在吗"))

    def test_system_line_is_not_chat(self):
        line = "[10:35:14] [Server thread/INFO]: XOyayaei335OX joined the game"
        self.assertIsNone(E.CHAT.fullmatch(E.HEADER.match(line).group(4)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
