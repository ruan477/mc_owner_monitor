"""Offline direct delivery regressions: no sockets, adapters or live messages."""
import asyncio
import json
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from test_mvp import Main, Alerts, Events

NOW = datetime(2026, 12, 1, 22, 30, 37)
TARGETS = ['qq:dm:1000000000', 'qq:gm:1129686497', 'webchat:dm:admin']


def tick(ms=11912, seconds=0):
    at = NOW + timedelta(seconds=seconds)
    return Events.Event(1 if ms >= 3000 else 2, 'tick_lag', 'server',
        f"Can't keep up! Is the server overloaded? Running {ms}ms or {ms // 50} ticks behind",
        at, at.strftime('%H:%M:%S'), 'WARN', ms, ms // 50)


class DirectPushTests(unittest.IsolatedAsyncioTestCase):
    def make(self, **cfg):
        ctx = types.SimpleNamespace(send_message_chain=AsyncMock())
        plugin = Main.MinecraftOwnerMonitor(ctx, {'alert_sessions': TARGETS, **cfg})
        plugin._rcon_command = AsyncMock(return_value='There are 8 of a max of 20 players online: player1, player2')
        plugin._wake_alert = AsyncMock(return_value=True)
        plugin.permissions.audit = Mock()
        manager = Alerts.AlertManager(AsyncMock(), [], cooldown=300,
            dispatch=plugin._dispatch_alert, tick_threshold=plugin.config['tick_threshold_ms'])
        return plugin, manager

    async def finish_wakes(self, plugin):
        if plugin._wake_tasks:
            await asyncio.gather(*list(plugin._wake_tasks))

    async def test_high_reports_time_ms_ticks_players_and_sid_strings(self):
        p, a = self.make()
        self.assertTrue(await a.consider(tick(), 0))
        self.assertEqual(p.ctx.send_message_chain.await_count, 3)
        for call in p.ctx.send_message_chain.await_args_list:
            self.assertIn(call.args[0], TARGETS)
            text = ''.join(call.args[1])
            for value in ('2026-12-01 22:30:37', '11912ms', '238 ticks', '在线 8/20：player1、player2', 'P1', '≥3000ms', '高延迟持续'):
                self.assertIn(value, text)
        p._rcon_command.assert_awaited_once_with('list')
        self.assertEqual(p.permissions.audit.call_count, 3)
        self.assertTrue(all(c.args[2:] == ('direct_push', True) for c in p.permissions.audit.call_args_list))

    async def test_ai_exception_after_delivery_does_not_undo_or_repeat_push(self):
        p, a = self.make(act_whitelist=['mc:gm:server'])
        async def broken(event):
            self.assertEqual(p.ctx.send_message_chain.await_count, 3)
            raise RuntimeError('offline model failure')
        p._wake_alert.side_effect = broken
        self.assertTrue(await a.consider(tick(), 0))
        await self.finish_wakes(p)
        p._wake_alert.assert_awaited_once()
        self.assertFalse(await a.consider(tick(), 400))
        self.assertEqual(p.ctx.send_message_chain.await_count, 3)

    async def test_type_cooldown_and_same_wave_dedup(self):
        p, a = self.make()
        self.assertTrue(await a.consider(tick(), 0))
        self.assertFalse(await a.consider(tick(seconds=10), 10))
        self.assertFalse(await a.consider(tick(seconds=61), 61))
        self.assertFalse(await a.consider(tick(), 301))
        self.assertTrue(await a.consider(tick(seconds=301), 301))
        self.assertEqual(p.ctx.send_message_chain.await_count, 6)

    async def test_low_silent_and_does_not_consume_cooldown(self):
        p, a = self.make()
        for seconds in (0, 60, 300, 600):
            self.assertFalse(await a.consider(tick(2043, seconds), seconds))
        p.ctx.send_message_chain.assert_not_awaited()
        self.assertEqual(a.cooldowns, {})
        self.assertTrue(await a.consider(tick(seconds=601), 601))

    async def test_direct_push_false_still_allows_ai(self):
        p, a = self.make(direct_push=False, act_whitelist=['mc:gm:server'])
        self.assertTrue(await a.consider(tick(), 0))
        await self.finish_wakes(p)
        p.ctx.send_message_chain.assert_not_awaited()
        p._rcon_command.assert_not_awaited()
        p._wake_alert.assert_awaited_once()

    async def test_one_destination_failure_does_not_affect_others(self):
        p, a = self.make()
        delivered = []
        async def send(sid, chain):
            if sid == TARGETS[1]:
                raise OSError('offline destination failure')
            delivered.append(sid)
        p.ctx.send_message_chain.side_effect = send
        self.assertTrue(await a.consider(tick(), 0))
        self.assertEqual(delivered, [TARGETS[0], TARGETS[2]])
        self.assertEqual(p.ctx.send_message_chain.await_count, 3)
        self.assertEqual(sorted(c.args[3] for c in p.permissions.audit.call_args_list), [False, True, True])

    async def test_slow_rcon_and_target_total_under_one_second(self):
        p, a = self.make()
        async def slow(*args):
            await asyncio.sleep(10)
        p._rcon_command.side_effect = slow
        async def send(sid, chain):
            if sid == TARGETS[0]:
                await asyncio.sleep(10)
        p.ctx.send_message_chain.side_effect = send
        start = asyncio.get_running_loop().time()
        self.assertTrue(await a.consider(tick(), 0))
        self.assertLess(asyncio.get_running_loop().time() - start, 1.05)
        self.assertEqual(p.ctx.send_message_chain.await_count, 3)
        self.assertIn('在线 未知', ''.join(p.ctx.send_message_chain.await_args_list[1].args[1]))

    async def test_override_targets_empty_targets_disabled_and_config_threshold(self):
        p, a = self.make(direct_push_sessions=['webchat:dm:admin', 'webchat:dm:admin'], tick_threshold_ms=5000)
        self.assertFalse(await a.consider(tick(4000), 0))
        self.assertTrue(await a.consider(tick(5000, 1), 1))
        p.ctx.send_message_chain.assert_awaited_once()
        self.assertEqual(p.ctx.send_message_chain.await_args.args[0], 'webchat:dm:admin')
        for cfg in ({'alert_sessions': []}, {'enabled': False}):
            p, a = self.make(**cfg)
            await a.consider(tick(), 0)
            p.ctx.send_message_chain.assert_not_awaited()
            p._rcon_command.assert_not_awaited()

    async def test_crash_error_and_continued_high_reports(self):
        p, a = self.make()
        for kind, priority in [('crash', 0), ('error', 1)]:
            e = Events.Event(priority, kind, 'server', 'Encountered an unexpected exception', NOW, '22:30:37', 'ERROR')
            self.assertTrue(await a.consider(e, 0))
            self.assertIn(f'等级 P{priority}', ''.join(p.ctx.send_message_chain.await_args.args[1]))
            self.assertFalse(await a.consider(e, 1))
        for seconds in range(0, 301, 30):
            await a.consider(tick(seconds=seconds), seconds)
        self.assertIn('已持续约 300 秒', ''.join(p.ctx.send_message_chain.await_args.args[1]))

    async def test_persisted_tick_dedup_and_concurrent_consider(self):
        p, a = self.make()
        with tempfile.TemporaryDirectory() as tmp:
            a.state_path = Path(tmp) / 'ticks.json'
            results = await asyncio.gather(*(a.consider(tick(), 0) for _ in range(10)))
            self.assertEqual(sum(results), 1)
            restored = Alerts.AlertManager(AsyncMock(), [], dispatch=p._dispatch_alert, state_path=a.state_path)
            self.assertFalse(await restored.consider(tick(), 500))
            self.assertEqual(p.ctx.send_message_chain.await_count, 3)

    def test_config_normalization_and_schema_defaults(self):
        cfg = Main.normalize_config({'direct_push': 'false', 'direct_push_sessions': ['bad', TARGETS[0], TARGETS[0]]})
        self.assertIs(cfg['direct_push'], True)
        self.assertEqual(cfg['direct_push_sessions'], [TARGETS[0]])
        schema = json.loads((Path(Main.__file__).parent / 'schema.json').read_text(encoding='utf-8'))
        for key in ('direct_push', 'direct_push_sessions'):
            self.assertEqual(schema[key]['default'], Main.DEFAULTS[key])
        web = (Path(Main.__file__).parent / 'web/settings.js').read_text(encoding='utf-8')
        self.assertIn("'direct_push','direct_push_sessions'", web)
