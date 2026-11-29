"""End to end: a single 12s tick stall in the log must page immediately."""
import importlib
import io
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = "mc_owner_monitor_ticklag_offline"
if PACKAGE not in sys.modules:
    package = types.ModuleType(PACKAGE)
    package.__path__ = [str(ROOT)]
    sys.modules[PACKAGE] = package
E = importlib.import_module(PACKAGE + ".events")
A = importlib.import_module(PACKAGE + ".alerts")
T = importlib.import_module(PACKAGE + ".tailer")

STALL = ("[11:14:01] [Server thread/WARN]: Can't keep up! Is the server overloaded? "
         "Running 12504ms or 250 ticks behind")


class TickLagAlertTests(unittest.IsolatedAsyncioTestCase):
    def test_single_stall_parses_as_p1(self):
        event = E.parse_line(STALL, tick_threshold=3000)
        self.assertIsNotNone(event)
        self.assertEqual(event.priority, 1)
        self.assertEqual(event.kind, "tick_lag")

    async def test_single_stall_pages_once(self):
        # the real pipeline: log line -> tailer -> event -> one notification
        lines = []
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "latest.log")
            # a fresh tailer starts at EOF by design, so prime it, then append
            with io_open(path) as f:
                f.write("[11:00:00] [Server thread/INFO]: placeholder\n")
            tailer = T.LogTailer(path, os.path.join(d, "cursor.json"))
            tailer.poll()
            with io.open(path, "a", encoding="utf-8", newline="\n") as f:
                f.write(STALL + "\n")
            for _ in range(4):
                lines.extend(tailer.poll() or [])
                if lines:
                    break
        self.assertTrue(lines, "tailer returned no lines")

        event = E.parse_line(lines[0], tick_threshold=3000)
        sent = []

        async def publish(sid, text):
            sent.append((sid, text))

        manager = A.AlertManager(publish, ["webchat:dm:admin"], cooldown=300,
                                 can_act=lambda sid: True)
        self.assertTrue(await manager.consider(event, 0))
        self.assertEqual(len(sent), 1)
        self.assertIn("12504", sent[0][1])
        self.assertIn("tick_lag", sent[0][1])
        # cooldown still keeps the next identical stall quiet
        self.assertFalse(await manager.consider(event, 30))


    async def test_repeated_2s_stall_pages_after_full_window(self):
        # Below-threshold ticks remain observations even after repeated hits.
        line = ("[10:58:52] [Server thread/WARN]: Can't keep up! Is the server overloaded? "
                "Running 2003ms or 40 ticks behind")
        event = E.parse_line(line, tick_threshold=3000)
        self.assertEqual(event.priority, 2)
        sent = []

        async def publish(sid, text):
            sent.append((sid, text))

        manager = A.AlertManager(publish, ["webchat:dm:admin"], cooldown=300,
                                 can_act=lambda sid: True)
        self.assertFalse(await manager.consider(event, 0))
        for now in (20, 40, 59):
            self.assertFalse(await manager.consider(event, now))
        self.assertTrue(await manager.consider(event, 60))
        self.assertFalse(await manager.consider(event, 61))
        self.assertEqual(len(sent), 1)

    async def test_plain_p2_warning_still_silent(self):
        sent = []

        async def publish(sid, text):
            sent.append((sid, text))

        manager = A.AlertManager(publish, ["webchat:dm:admin"], cooldown=300,
                                 can_act=lambda sid: True)
        warn = E.parse_line("[11:00:00] [Server thread/WARN]: something odd happened",
                            tick_threshold=3000)
        self.assertEqual(warn.priority, 2)
        for tick in (0, 10, 20):
            self.assertFalse(await manager.consider(warn, tick))
        self.assertEqual(sent, [])


def io_open(path):
    import io
    return io.open(path, "w", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
