"""Offline public wake-up and strict MC operator identity regressions."""
import asyncio
import importlib
import types
import unittest
from unittest.mock import AsyncMock, Mock, patch
from test_mvp import Main, PACKAGE, line

C = importlib.import_module(PACKAGE + '.chat_bridge')
P = importlib.import_module(PACKAGE + '.permissions')
S = importlib.import_module(PACKAGE + '.mc_session')
OWNER = '1000000000'
NAME = 'XOyayaei335OX'


def config(**extra):
    return Main.normalize_config({'rcon_enabled': True, 'owner_ids': [OWNER], 'owner_names': [NAME],
        'player_identities': [NAME + '=' + OWNER], 'act_whitelist': [S.SID],
        'reply_sessions': [S.SID], 'proactive_rate': 0, **extra})


def message(cfg, player):
    return types.SimpleNamespace(sender=types.SimpleNamespace(user_id=S.identity_for(cfg, player)),
        extra={'mc': True, 'mc_player': player}, message_str='纺希，服务器执行命令 list')


def event(cfg, *players):
    return types.SimpleNamespace(sid=S.SID, messages=[message(cfg, p) for p in players])


class PublicChatTests(unittest.IsolatedAsyncioTestCase):
    def bridge(self, **extra):
        cfg = config(**extra)
        b = C.ChatBridge(cfg, P.Permissions(cfg), types.SimpleNamespace(), AsyncMock(), AsyncMock())
        b.injector = AsyncMock(return_value=True)
        b.observe = AsyncMock(return_value=True)
        return b

    async def test_owner_and_non_owner_wake_and_inject(self):
        b = self.bridge()
        for player in ('Honghe', NAME):
            self.assertTrue(b.ingest(line('<' + player + '> 纺希你在吗')))
            name, text, trigger = b.queue.get_nowait()
            b.queue.task_done()
            self.assertTrue(trigger)
            self.assertTrue(await b.reply_one(name, text))
        self.assertEqual(b.injector.await_count, 2)

    async def test_ordinary_chat_observed_without_waking(self):
        b = self.bridge()
        for player in ('Honghe', NAME):
            self.assertTrue(b.ingest(line('<' + player + '> ordinary')))
            name, text, trigger = b.queue.get_nowait()
            b.queue.task_done()
            self.assertFalse(trigger)
            await b.observe_only(name, text)
        b.injector.assert_not_awaited()
        self.assertEqual(b.observe.await_count, 2)

    async def test_all_players_share_probability_and_global_queue_bound(self):
        b = self.bridge(proactive_rate=5)
        b.rng = Mock()
        b.rng.randrange.side_effect = [4, 5]
        for player, expected in [('Honghe', True), (NAME, False)]:
            b.ingest(line('<' + player + '> ordinary'))
            self.assertEqual(b.queue.get_nowait()[2], expected)
            b.queue.task_done()
        b.rng.randrange.assert_called_with(100)
        for i in range(100):
            b.ingest(line('<Player' + str(i) + '> bot'))
        self.assertEqual(b.queue.qsize(), 64)
        self.assertEqual(b.rng.randrange.call_count, 2)

    async def test_shared_serial_spacing_in_both_delivery_modes(self):
        for injected, delay in [(True, 0.2), (False, 2)]:
            b = self.bridge()
            if not injected:
                b.injector = None
            b.reply_one = AsyncMock(return_value=True)
            for player in ('Honghe', NAME):
                b.ingest(line('<' + player + '> bot'))
            sleeps = []
            async def step(seconds):
                sleeps.append(seconds)
                self.assertEqual(b.reply_one.await_count, len(sleeps))
                if len(sleeps) == 2:
                    raise asyncio.CancelledError()
            with patch.object(C.asyncio, 'sleep', side_effect=step):
                with self.assertRaises(asyncio.CancelledError):
                    await b.run()
            self.assertEqual(sleeps, [delay, delay])
            self.assertEqual([c.args[0] for c in b.reply_one.await_args_list], ['Honghe', NAME])
            self.assertEqual(b.queue.qsize(), 0)

    async def test_runtime_recheck_and_echo_protection_apply_to_everyone(self):
        b = self.bridge()
        b.remember('bot echo')
        self.assertFalse(b.ingest(line('<Honghe> bot echo')))
        b.config['rcon_enabled'] = False
        self.assertFalse(await b.reply_one('Honghe', 'bot'))
        b.injector.assert_not_awaited()

    async def test_legacy_config_needs_no_new_fields(self):
        b = self.bridge(owner_names=[])
        self.assertTrue(b.allowed_player('Honghe'))
        self.assertTrue(b.ingest(line('<Honghe> BOT hi')))
        self.assertTrue(b.queue.get_nowait()[2])


class OperatorSecurityTests(unittest.IsolatedAsyncioTestCase):
    async def test_non_owner_rcon_and_file_tools_are_blocked(self):
        cfg = config()
        p = Main.MinecraftOwnerMonitor(None, cfg)
        p._rcon_command = AsyncMock()
        e = event(cfg, 'Honghe')
        self.assertFalse(p.permissions.can_operate('mc:Honghe', S.SID, e))
        self.assertIn('仅限', await p.mc_rcon_exec(e, 'list'))
        p._rcon_command.assert_not_awaited()
        for name in ('exec', 'read_file', 'write_file', 'edit_file', 'mc_rcon_exec', 'session_delegate'):
            call = types.SimpleNamespace(event=e, tool=types.SimpleNamespace(name=name), set_result=Mock())
            await p.on_mc_tool(call)
            call.set_result.assert_called_once()
        self.assertIn('权限拒绝', p._request_policy(e))

    async def test_only_explicit_owner_mapping_grants_rcon(self):
        cfg = config()
        p = P.Permissions(cfg)
        e = event(cfg, NAME)
        self.assertTrue(p.can_operate(OWNER, S.SID, e))
        self.assertIn('mc_rcon_exec', p.mc_allowed_tools(e))
        self.assertIn('mc_rcon_exec', p.mc_allowed_tools(event(cfg, NAME.lower())))
        cfg['owner_names'] = []
        self.assertFalse(p.can_operate(OWNER, S.SID, e))

    async def test_owner_fallback_star_and_non_owner_explicit_mapping_never_grant(self):
        for extra in ({'default_identity': OWNER},
                      {'player_identities': [NAME + '=' + OWNER, '*=' + OWNER]},
                      {'player_identities': [NAME + '=' + OWNER, 'Honghe=' + OWNER]}):
            cfg = config(**extra)
            p = P.Permissions(cfg)
            e = event(cfg, 'Honghe')
            self.assertEqual(e.messages[0].sender.user_id, OWNER)
            self.assertFalse(p.can_operate(OWNER, S.SID, e))
            self.assertNotIn('mc_rcon_exec', p.mc_allowed_tools(e))
            self.assertFalse(p.can_operate(OWNER, S.SID, event(cfg, NAME, 'Honghe')))
        cfg = config(player_identities=['*=' + OWNER])
        self.assertFalse(P.Permissions(cfg).can_operate(OWNER, S.SID, event(cfg, NAME)))

    async def test_missing_source_monitor_and_wrong_mapping_fail_closed(self):
        cfg = config()
        for changes in ({}, {'mc_monitor_id': 'log', 'mc_player': NAME}, {'mc_player': 'Honghe'}):
            e = event(cfg, NAME)
            e.messages[0].extra = changes
            self.assertFalse(P.Permissions(cfg).can_operate(OWNER, S.SID, e))
        # Owner ids are configuration-driven: whoever is configured may operate,
        # and an empty list authorizes nobody.
        cfg = config(owner_ids=['10001'], player_identities=[NAME + '=10001'])
        self.assertTrue(P.Permissions(cfg).can_operate('10001', S.SID, event(cfg, NAME)))
        cfg = config(owner_ids=[], player_identities=[NAME + '=' + OWNER])
        self.assertFalse(P.Permissions(cfg).can_operate(OWNER, S.SID, event(cfg, NAME)))

    async def test_owner_request_policy_keeps_source(self):
        cfg = config()
        p = Main.MinecraftOwnerMonitor(None, cfg)
        self.assertEqual(p._request_policy(event(cfg, NAME)), '')
        self.assertIn('权限拒绝', p._request_policy(event(cfg, NAME, 'Honghe')))
