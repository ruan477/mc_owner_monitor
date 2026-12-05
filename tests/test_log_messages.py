"""Offline raw-log injection regressions; no live Kira or Minecraft process."""
import asyncio
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch
from test_mvp import Main, Events, line

S = Main.mc_session


class LogMessageTests(unittest.IsolatedAsyncioTestCase):
    def plugin(self, **config):
        p = Main.MinecraftOwnerMonitor(types.SimpleNamespace(), config)
        p._mc_adapter_ready = True
        return p

    async def test_500_info_warn_lines_are_bounded_messages_without_alerts(self):
        p = self.plugin(alert_event_types=['tick_lag', 'error', 'crash', 'warning'])
        lines = [line(f'ordinary {i}', 'WARN' if i % 2 else 'INFO') for i in range(500)]
        with patch.object(S, 'inject', AsyncMock(return_value=True)) as inject, patch.object(Main.logger, 'warning') as warning:
            await p._on_log_batch(lines)
            self.assertEqual(inject.await_count, 8)
            texts = [c.args[3] for c in inject.await_args_list]
            for call, text in zip(inject.await_args_list, texts):
                self.assertEqual(call.args[2], '服务器日志监控')
                self.assertEqual(call.kwargs, {'flush': False, 'monitor_id': 'log'})
                self.assertLessEqual(len(text), 1200)
                self.assertLessEqual(len(text.splitlines()) - int('本批省略' in text), 30)
            emitted = sum(len(t.splitlines()) - int('本批省略' in t) for t in texts)
            self.assertIn(f'（本批省略 {500 - emitted} 行）', texts[-1])
            warning.assert_not_called()
        self.assertTrue(p._alert_queue.empty())
        self.assertFalse(p.store.faults)
        self.assertEqual(p.store.counts['warning'], 250)
        self.assertIn('服务器当前状态：运行中', p._snapshot())

    def test_empty_long_and_line_count_boundaries(self):
        self.assertEqual(Main.MinecraftOwnerMonitor._log_messages([]), [])
        self.assertEqual(Main.MinecraftOwnerMonitor._log_messages(['a'] * 31), ['\n'.join(['a'] * 30), 'a'])
        texts = Main.MinecraftOwnerMonitor._log_messages(['中' * 5000] * 500)
        self.assertEqual(len(texts), 8)
        self.assertTrue(all(len(t) <= 1200 for t in texts))
        self.assertIn('（本批省略 492 行）', texts[-1])

    async def test_player_bridge_and_real_alerts_still_work(self):
        p = self.plugin(rcon_enabled=True)
        p.bridge.ingest = Mock(wraps=p.bridge.ingest)
        lines = [line('<Alex> hello'), line("Can't keep up! Running 3000ms or 60 ticks behind", 'WARN'), line('IO failed', 'ERROR')]
        with patch.object(S, 'inject', AsyncMock(return_value=True)):
            await p._on_log_batch(lines)
        self.assertEqual(p.bridge.ingest.call_count, 3)
        self.assertEqual(p.bridge.queue.get_nowait(), ('Alex', 'hello', False))
        self.assertEqual([p._alert_queue.get_nowait().kind for _ in range(2)], ['tick_lag', 'error'])
        self.assertEqual(p.store.counts['chat'], 1)

    async def test_alert_worker_ignores_warning_even_if_queued(self):
        p = self.plugin()
        p.alerts = types.SimpleNamespace(consider=AsyncMock())
        worker = asyncio.create_task(p._alert_loop())
        try:
            with patch.object(Main.logger, 'warning') as warning:
                p._alert_queue.put_nowait(Events.parse_line(line('ordinary', 'WARN')))
                await asyncio.wait_for(p._alert_queue.join(), 1)
                warning.assert_not_called()
                p.alerts.consider.assert_not_awaited()
                p._alert_queue.put_nowait(Events.parse_line(line('IO failed', 'ERROR')))
                await asyncio.wait_for(p._alert_queue.join(), 1)
                warning.assert_called_once()
                p.alerts.consider.assert_awaited_once()
        finally:
            worker.cancel()
            await asyncio.gather(worker, return_exceptions=True)

    async def test_repeated_batches_reserve_player_buffer_and_never_flush(self):
        class Buffer:
            def __init__(self):
                self.lock = asyncio.Lock()
                self.buffer = []
            def add(self, item):
                self.buffer.append(item)
            def get_length(self):
                return len(self.buffer)
            def pop(self, count):
                del self.buffer[:count]
        def message(token=None):
            return types.SimpleNamespace(message=types.SimpleNamespace(extra={'mc_monitor_id': token}))
        buffer = Buffer()
        players = [message() for _ in range(42)]
        buffer.buffer[:] = players
        ctx = types.SimpleNamespace(session_mgr=types.SimpleNamespace(resolve_session=AsyncMock(return_value='session')),
                                    get_buffer=lambda sid: buffer, flush_session_messages=AsyncMock())
        def build(*args, **kw):
            return message(kw.get('monitor_id'))
        with patch.object(S, 'build_event', side_effect=build):
            for _ in range(80):
                self.assertTrue(await S.inject(ctx, {}, '服务器日志监控', 'log', flush=False, monitor_id='log'))
            self.assertEqual(len(buffer.buffer), 50)
            self.assertEqual(buffer.buffer[:42], players)
            self.assertEqual(sum(m.message.extra['mc_monitor_id'] == 'log' for m in buffer.buffer), 8)
            for _ in range(8):
                await S.inject(ctx, {}, 'Alex', 'hello', flush=False)
            self.assertTrue(all(m.message.extra['mc_monitor_id'] != 'log' for m in buffer.buffer))
            full = list(buffer.buffer)
            self.assertFalse(await S.inject(ctx, {}, '服务器日志监控', 'log', flush=False, monitor_id='log'))
            self.assertEqual(buffer.buffer, full)
        ctx.flush_session_messages.assert_not_awaited()

    def test_context_log_marker_is_not_an_alert_token(self):
        event = types.SimpleNamespace(messages=[types.SimpleNamespace(extra={'mc_monitor_id': token}) for token in ('log', 'real-wake')])
        self.assertEqual(Main.MinecraftOwnerMonitor._monitor_ids(event), ['real-wake'])

    async def test_http_caps_input_to_500(self):
        from importlib import import_module
        from test_mvp import PACKAGE
        Pusher = import_module(PACKAGE + '.pusher_server').PusherServer
        handler = AsyncMock()
        server = Pusher(AsyncMock(), handler)
        response = await server._handle_log(types.SimpleNamespace(json=AsyncMock(return_value={'lines': ['x'] * 700})))
        self.assertEqual(response.status, 200)
        self.assertEqual(len(handler.await_args.args[0]), 500)
