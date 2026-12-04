"""Push-only regressions; no live adapters, MC processes or messages."""
import asyncio
import importlib
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch
from test_mvp import Main, Events, PACKAGE, line

Pusher = importlib.import_module(PACKAGE + '.pusher_server').PusherServer

class PushTests(unittest.IsolatedAsyncioTestCase):
    def make(self, **cfg):
        return Main.MinecraftOwnerMonitor(types.SimpleNamespace(), cfg)

    async def test_low_sensor_has_context_without_fault_or_alert(self):
        p = self.make()
        await p._on_pusher_event(dict(type='tick_lag', avg_ms=35.5, max_ms=200.6))
        self.assertEqual(p.store.counts['tick_lag'], 1)
        self.assertFalse(p.store.faults)
        self.assertTrue(p._alert_queue.empty())
        self.assertIn('P2', p._snapshot())
        self.assertIn('日志由服务端 mod 外放', p._snapshot())
        self.assertNotIn('服务器当前状态：告警中', p._snapshot())

    async def test_threshold_recovery_and_low_sample_do_not_refresh_fault(self):
        p = self.make(tick_threshold_ms=5000)
        await p._on_pusher_event(dict(type='tick_lag', avg_ms=30, max_ms=5000))
        fault = p.store.faults[('tick_lag', 'server')]
        self.assertEqual(p._alert_queue.get_nowait().priority, 1)
        await p._on_pusher_event(dict(type='tick_lag', avg_ms=35, max_ms=200))
        self.assertEqual(fault.count, 1)
        self.assertEqual(fault.priority, 1)
        await p._on_pusher_event(dict(type='tick_recovered', avg_ms=30, max_ms=40))
        self.assertFalse(p.store.faults)
        self.assertTrue(p._alert_queue.empty())

    async def test_log_threshold_and_crash_evidence_only(self):
        p = self.make()
        await p._on_log_batch([line("Can't keep up! Running 200ms or 4 ticks behind", 'WARN')])
        self.assertFalse(p.store.faults)
        self.assertTrue(p._alert_queue.empty())
        await p._on_log_batch([line("Can't keep up! Running 3000ms or 60 ticks behind", 'WARN')])
        self.assertEqual(p._alert_queue.get_nowait().priority, 1)
        p.store.faults.clear()
        await p._on_log_batch([line('Encountered an unexpected exception', 'ERROR')])
        self.assertTrue(p._alert_queue.empty())
        self.assertFalse(p.store.faults)

    async def heartbeat_steps(self, p, steps=2):
        calls = 0
        async def step(_):
            nonlocal calls
            calls += 1
            if calls > steps:
                raise asyncio.CancelledError()
        with patch.object(Main.asyncio, 'sleep', side_effect=step), patch('time.monotonic', return_value=100):
            with self.assertRaises(asyncio.CancelledError):
                await p._heartbeat_loop()

    async def test_abnormal_stop_only_once_with_last_players(self):
        p = self.make()
        p._last_beat = 1
        p._last_players = '2：Alex、Steve'
        await self.heartbeat_steps(p)
        self.assertEqual(p._alert_queue.qsize(), 1)
        e = p._alert_queue.get_nowait()
        self.assertEqual(e.kind, 'crash')
        self.assertIn('Alex', e.summary)
        self.assertTrue(p._offline_reported)

    async def test_graceful_stop_clears_faults_and_never_reports(self):
        for kind in ('server_stopping', 'server_stopped'):
            p = self.make()
            await p._on_pusher_event(dict(type='tick_lag', max_ms=4000))
            p._alert_queue.get_nowait()
            await p._on_pusher_event(dict(type=kind))
            p._last_beat = 1
            await self.heartbeat_steps(p)
            await p._on_log_batch([line('IO failed', 'ERROR')])
            self.assertFalse(p.store.faults)
            self.assertTrue(p._alert_queue.empty())
            await p._on_pusher_event(dict(type='server_started'))
            self.assertFalse(p._graceful_stop)

    async def test_initialize_one_listener_no_file_source_and_terminate_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self.make(log_tail_enabled=True)
            p.ctx.get_plugin_data_dir = lambda: tmp
            p._provision_mc_session = AsyncMock()
            p._teardown_mc_session = AsyncMock()
            listener = types.SimpleNamespace(start=AsyncMock(), stop=AsyncMock())
            with patch.object(Main, 'PusherServer', return_value=listener) as server, patch.object(Main, 'LogTailer') as tail:
                await p.initialize()
                server.assert_called_once()
                tail.assert_not_called()
                self.assertIsNone(p._task)
                self.assertIsNone(p.watcher)
                await p.terminate()
                listener.stop.assert_awaited_once()

    async def test_bind_failure_cleanup_and_repeated_stop(self):
        first = Pusher(AsyncMock(), host='127.0.0.1', port=0)
        await first.start()
        port = first._runner.addresses[0][1]
        second = Pusher(AsyncMock(), host='127.0.0.1', port=port)
        try:
            with self.assertRaises(OSError):
                await second.start()
            self.assertIsNone(second._runner)
        finally:
            await first.stop()
        await first.stop()
        second.port = port
        await second.start()
        await second.stop()

    async def test_http_log_event_health_routes(self):
        from aiohttp import ClientSession
        event, logs = AsyncMock(), AsyncMock()
        server = Pusher(event, logs, port=0)
        await server.start()
        port = server._runner.addresses[0][1]
        try:
            async with ClientSession() as client:
                for path, payload in (('/event', {'type':'heartbeat'}), ('/log', {'lines':['hello']})):
                    async with client.post(f'http://127.0.0.1:{port}'+path, json=payload) as response:
                        self.assertEqual(response.status, 200)
                async with client.get(f'http://127.0.0.1:{port}/health') as response:
                    self.assertEqual(response.status, 200)
            event.assert_awaited_once_with({'type':'heartbeat'})
            logs.assert_awaited_once_with(['hello'])
        finally:
            await server.stop()

    def test_config_schema_web_and_no_duplicate_keys(self):
        import ast, json
        settings = importlib.import_module(PACKAGE+'.settings')
        root = Path(Main.__file__).parent
        for node in ast.walk(ast.parse((root/'settings.py').read_text(encoding='utf-8'))):
            if isinstance(node, ast.Dict):
                keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
                self.assertEqual(len(keys), len(set(keys)))
        cfg = settings.normalize_config({'log_tail_enabled':'false', 'pusher_enabled':'false'})
        self.assertFalse(cfg['log_tail_enabled'])
        self.assertTrue(cfg['pusher_enabled'])
        schema = json.loads((root/'schema.json').read_text(encoding='utf-8'))
        web = (root/'web/settings.js').read_text(encoding='utf-8')
        for key in ('log_tail_enabled','pusher_enabled','pusher_host','pusher_port','heartbeat_timeout_seconds'):
            self.assertEqual(schema[key]['default'], settings.DEFAULTS[key])
            self.assertIn("'"+key+"'", web)
