"""Regression cases using the exact two observed production log lines."""
import asyncio
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch
from test_mvp import Main, Events, Tailer, Alerts

LOW = "[22:25:27] [Server thread/WARN]: Can't keep up! Is the server overloaded? Running 2043ms or 40 ticks behind"
HIGH = "[22:30:37] [Server thread/WARN]: Can't keep up! Is the server overloaded? Running 11912ms or 238 ticks behind"
NOW = datetime(2026, 11, 30, 23, 0)

class TickPersistenceTests(unittest.IsolatedAsyncioTestCase):
    async def test_low_does_not_consume_cooldown_and_restart_dedups(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp) / 'ticks.json'
            wake = AsyncMock(return_value=True)
            def manager():
                return Alerts.AlertManager(AsyncMock(), ['mc:gm:server'], wake=wake,
                                           can_act=lambda s: True, state_path=state)
            first = manager()
            self.assertFalse(await first.consider(Events.parse_line(LOW, NOW), 0))
            self.assertEqual(first.cooldowns, {})
            self.assertTrue(await first.consider(Events.parse_line(HIGH, NOW), 1))
            self.assertFalse(await manager().consider(Events.parse_line(HIGH, NOW), 1000))
            wake.assert_awaited_once()

    async def test_rejected_wake_does_not_acknowledge_event(self):
        wake = AsyncMock(side_effect=[False, True])
        manager = Alerts.AlertManager(AsyncMock(), ['mc:gm:server'], wake=wake, can_act=lambda s: True)
        event = Events.parse_line(HIGH, NOW)
        self.assertFalse(await manager.consider(event))
        self.assertTrue(await manager.consider(event))
        self.assertEqual(wake.await_count, 2)

    async def test_concurrent_duplicate_has_one_wake(self):
        wake = AsyncMock(return_value=True)
        manager = Alerts.AlertManager(AsyncMock(), ['mc:gm:server'], wake=wake, can_act=lambda s: True)
        result = await asyncio.gather(*(manager.consider(Events.parse_line(HIGH, NOW)) for _ in range(10)))
        self.assertEqual(sum(result), 1)
        wake.assert_awaited_once()

    async def test_scan_loop_real_format_only_enqueues_without_network(self):
        with tempfile.TemporaryDirectory() as temp:
            log = Path(temp) / 'latest.log'
            log.write_text('old history\n', encoding='utf-8')
            plugin = Main.MinecraftOwnerMonitor(types.SimpleNamespace(), {'act_whitelist':['mc:gm:server']})
            plugin.tailer = Tailer.LogTailer(log, Path(temp) / 'cursor.json')
            plugin.tailer.start_at_end()
            wake = AsyncMock(return_value=True)
            plugin.alerts = Alerts.AlertManager(AsyncMock(), ['mc:gm:server'], wake=wake, can_act=lambda s: True)
            with log.open('a', encoding='utf-8') as f:
                f.write(HIGH + '\n[22:00:00] [Server thread/INFO]: Done (1.0s)! For help, type help\n' + LOW + '\n' + HIGH + '\n' + HIGH + '\n')
            with patch.object(Main.asyncio, 'sleep', AsyncMock(side_effect=asyncio.CancelledError)):
                with self.assertRaises(asyncio.CancelledError):
                    await plugin._scan_loop()
            wake.assert_not_awaited()
            self.assertEqual(plugin.store.counts["tick_lag"], 3)
            self.assertEqual(plugin._alert_queue.qsize(), 2)
            queued = [plugin._alert_queue.get_nowait() for _ in range(2)]
            self.assertEqual([e.lag_ms for e in queued], [11912, 11912])

    def test_runtime_cold_start_skips_offline_lines(self):
        with tempfile.TemporaryDirectory() as temp:
            log, cursor = Path(temp)/'latest.log', Path(temp)/'cursor.json'
            log.write_text('old\n',encoding='utf-8')
            tail = Tailer.LogTailer(log, cursor)
            tail.poll()
            with log.open('a',encoding='utf-8') as f: f.write(HIGH+'\n')
            restarted = Tailer.LogTailer(log,cursor)
            restarted.start_at_end()
            self.assertEqual(restarted.poll(), [])
            with log.open('a',encoding='utf-8') as f: f.write(LOW+'\n')
            self.assertEqual(restarted.poll(), [LOW])
