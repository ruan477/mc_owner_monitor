"""Offline tests for log decoding across JVM code pages (UTF-8 / GBK / Shift_JIS)."""
import importlib
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "mc_owner_monitor_encoding_offline"
if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT)]
    sys.modules[PACKAGE] = package
T = importlib.import_module(PACKAGE + ".tailer")


class DecodeLineTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.tailer = T.LogTailer(Path(self.dir.name) / "latest.log", Path(self.dir.name) / "cursor.json")

    def tearDown(self):
        self.dir.cleanup()

    def test_utf8_chinese_and_japanese(self):
        line = "[12:00:00] [Server thread/INFO]: <Steve> 你好，初音ミク".encode("utf-8") + b"\r"
        self.assertEqual(self.tailer.decode_line(line),
                         "[12:00:00] [Server thread/INFO]: <Steve> 你好，初音ミク")

    def test_gbk_chinese_java17(self):
        line = "[12:00:00] [Server thread/INFO]: <Steve> 等我点个外媒".encode("gbk")
        self.assertEqual(self.tailer.decode_line(line),
                         "[12:00:00] [Server thread/INFO]: <Steve> 等我点个外媒")

    def test_shift_jis_line_needs_manual_encoding(self):
        # Shift_JIS bytes are also "valid" GBK, so auto-detect cannot tell them
        # apart; a Japanese host must pin log_encoding=cp932.
        line = "[12:00:00] [Server thread/INFO]: こんにちは".encode("shift_jis")
        fixed = T.LogTailer(Path(self.dir.name) / "latest.log", Path(self.dir.name) / "cursor.json",
                            encoding="cp932")
        self.assertEqual(fixed.decode_line(line),
                         "[12:00:00] [Server thread/INFO]: こんにちは")

    def test_forced_encoding_wins(self):
        fixed = T.LogTailer(Path(self.dir.name) / "latest.log", Path(self.dir.name) / "cursor.json",
                            encoding="cp936")
        line = "中文".encode("gbk")
        self.assertEqual(fixed.decode_line(line), "中文")
        self.assertEqual(fixed.encoding, "cp936")

    def test_alias_and_invalid_encoding_fall_back(self):
        self.assertEqual(T.LogTailer(Path(self.dir.name) / "a", Path(self.dir.name) / "b", encoding="GBK").encoding, "cp936")
        self.assertEqual(T.LogTailer(Path(self.dir.name) / "a", Path(self.dir.name) / "b", encoding="auto").encoding, "")
        broken = T.LogTailer(Path(self.dir.name) / "a", Path(self.dir.name) / "b", encoding="nonsense")
        self.assertEqual(broken.decode_line("中文".encode("gbk")), "中文")

    def test_never_raises(self):
        odd = T.LogTailer(Path(self.dir.name) / "a", Path(self.dir.name) / "b")
        value = odd.decode_line(b"\x81\x40\xff\xfe garbage")
        self.assertIsInstance(value, str)

    def test_poll_decodes_mixed_file(self):
        log = Path(self.dir.name) / "latest.log"
        log.write_bytes(b"")  # an empty file anchors the cursor at offset 0
        fresh = T.LogTailer(log, Path(self.dir.name) / "cursor.json")
        fresh.poll()
        with log.open("ab") as handle:
            handle.write(b"[12:00:00] [Server thread/INFO]: <Steve> \xd6\xd0\xce\xc4\r\n")
            handle.write("[12:00:01] [Server thread/INFO]: 日本語\r\n".encode("utf-8"))
        lines = fresh.poll()
        joined = "".join(lines)
        self.assertIn("中文", joined)
        self.assertIn("日本語", joined)


if __name__ == "__main__":
    unittest.main(verbosity=2)
