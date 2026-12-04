"""Offline RCON authorization regression: no network or real commands."""
import importlib
import json
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from test_mvp import Main, PACKAGE

P = importlib.import_module(PACKAGE + '.permissions')
S = importlib.import_module(PACKAGE + '.mc_session')
OWNER = '1000000000'
BASE = {'mc_status', 'mc_recent_events', 'session_send'}


def event(uid=OWNER, sid=S.SID, batch=None):
    sender = types.SimpleNamespace(user_id=uid, role='owner', nickname=OWNER)
    return types.SimpleNamespace(sid=sid, sender=sender, messages=[
        types.SimpleNamespace(sender=types.SimpleNamespace(user_id=u), message_str='服务器执行命令 list',
                              extra={'mc_player': 'Steve' if u == OWNER else 'Other'})
        for u in (batch if batch is not None else [uid])])


class PermissionTests(unittest.TestCase):
    def make(self, **cfg):
        return P.Permissions({'act_whitelist': [S.SID], 'owner_ids': [OWNER], 'owner_names': ['Steve'], 'player_identities': ['Steve=' + OWNER], **cfg})

    def test_owner_uses_real_mapped_sender_in_both_modes(self):
        uid = S.identity_for({'player_identities': ['Steve=' + OWNER]}, 'Steve')
        for mode in ('framework', 'custom'):
            p = self.make(owner_mode=mode)
            self.assertTrue(p.can_operate(uid, S.SID, event(uid)))
            self.assertEqual(p.mc_allowed_tools(event(uid)), BASE | {'mc_rcon_exec'})
            nested = types.SimpleNamespace(session=types.SimpleNamespace(sid=S.SID),
                                           message=types.SimpleNamespace(sender=types.SimpleNamespace(user_id=uid), extra={'mc_player': 'Steve'}))
            self.assertTrue(p.can_operate(uid, S.SID, nested))

    def test_unmapped_players_names_roles_monitor_and_other_members_denied(self):
        p = self.make(owner_names=['Steve', OWNER])
        for uid in (S.identity_for({}, 'Steve'), 'Steve', '10001', 'mc:log-monitor', ''):
            self.assertFalse(p.can_operate(uid, S.SID, event(uid)))
            self.assertEqual(p.mc_allowed_tools(event(uid)), BASE)
        # Even misconfigured owner IDs cannot authorize an unmapped MC identity.
        p.config['owner_ids'] = ['mc:Steve']
        self.assertFalse(p.is_owner('mc:Steve', event('mc:Steve')))

    def test_whitelist_empty_owner_ids_cross_session_and_spoof_denied(self):
        self.assertFalse(self.make(act_whitelist=[]).can_operate(OWNER, S.SID, event()))
        self.assertFalse(self.make(owner_ids=[]).can_operate(OWNER, S.SID, event()))
        p = self.make(act_whitelist=[S.SID, 'mc:gm:other', 'qq:gm:group'])
        self.assertFalse(p.can_operate(OWNER, 'mc:gm:other', event(sid='mc:gm:other')))
        self.assertFalse(p.can_operate(OWNER, S.SID, event(sid='qq:gm:group')))
        self.assertFalse(p.can_operate(OWNER, S.SID, event('10001')))
        self.assertFalse(p.is_owner(OWNER))

    def test_mixed_batches_denied_even_with_direct_owner_sender(self):
        p = self.make()
        e = event(batch=[OWNER, '10001'])
        self.assertFalse(p.is_owner(OWNER, e))
        self.assertEqual(p.mc_allowed_tools(e), BASE)
        e = event(batch=[OWNER, 'mc:log-monitor'])
        self.assertEqual(p.mc_allowed_tools(e), BASE)
        del e.sender
        self.assertEqual(p.mc_allowed_tools(e), BASE)

    def test_qq_framework_and_custom_authorization_unchanged(self):
        sid = 'qq:gm:group'
        allowed = {sid}
        agent = types.SimpleNamespace(_is_file_session_allowed=lambda s: False,
                                      _is_exec_session_allowed=lambda s: s in allowed)
        p = self.make(act_whitelist=[sid], ctx_unused=True)
        p.ctx = types.SimpleNamespace(get_plugin_inst=lambda name: agent)
        e = event(sid=sid)
        self.assertFalse(p.can_operate(OWNER, sid, e))
        allowed.add('qq:dm:' + OWNER)
        self.assertTrue(p.can_operate(OWNER, sid, e))
        self.assertEqual(p.mc_allowed_tools(e), BASE)
        self.assertFalse(p.can_operate('10001', sid, event('10001', sid)))
        p.config['owner_mode'] = 'custom'
        self.assertTrue(p.can_operate(OWNER, sid, e))
        p.config['owner_ids'] = []
        self.assertFalse(p.can_operate(OWNER, sid, e))

    def test_schema_and_runtime_defaults_agree(self):
        schema = json.loads((Path(Main.__file__).parent / 'schema.json').read_text(encoding='utf-8'))
        self.assertEqual(schema['owner_ids']['default'], [])
        self.assertEqual(Main.DEFAULTS['owner_ids'], [])
        self.assertEqual(Main.normalize_config({})['owner_ids'], [])
        self.assertEqual(Main.normalize_config({'owner_ids': []})['owner_ids'], [])


class ToolTests(unittest.IsolatedAsyncioTestCase):
    def make(self, **cfg):
        p = Main.MinecraftOwnerMonitor(None, {'act_whitelist': [S.SID], 'owner_ids': [OWNER], 'rcon_enabled': True,
                                             'rcon_password': 'offline-fixture', 'owner_names': ['Steve'],
                                             'player_identities': ['Steve=' + OWNER], **cfg})
        p._rcon_command = AsyncMock(return_value='fixture output')
        return p

    async def test_exec_returns_output_and_audits_only_labels(self):
        with tempfile.TemporaryDirectory() as directory:
            p = self.make()
            path = Path(directory) / 'audit.jsonl'
            p.permissions.audit_path = path
            self.assertEqual(await p.mc_rcon_exec(event(), 'list'), 'fixture output')
            p._rcon_command.assert_awaited_once_with('list')
            self.assertIn('仅限', await p.mc_rcon_exec(event('mc:Steve'), 'list'))
            rows = [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()]
            self.assertEqual([r['allowed'] for r in rows], [True, False])
            self.assertEqual({r['action'] for r in rows}, {'rcon_exec'})
            self.assertEqual(set(rows[0]), {'time', 'user_id', 'sid', 'action', 'allowed'})
            self.assertNotIn('offline-fixture', path.read_text(encoding='utf-8'))

    async def test_every_attempt_audited_and_invalid_config_never_connects(self):
        for cfg, expected in [({'rcon_enabled': False}, '未启用'), ({'enabled': False}, '未启用'),
                              ({'rcon_password': ''}, '密码为空'), ({'act_whitelist': []}, '仅限')]:
            p = self.make(**cfg)
            p.permissions.audit = Mock()
            self.assertIn(expected, await p.mc_rcon_exec(event(), 'list'))
            p._rcon_command.assert_not_awaited()
            p.permissions.audit.assert_called_once()

    async def test_bad_commands_never_connect(self):
        for command in ('', ' ', 'list\nstop', 'list\rstop', 'list\x00stop', 'x' * 4087, None):
            p = self.make()
            self.assertIn('错误', await p.mc_rcon_exec(event(), command))
            p._rcon_command.assert_not_awaited()

    async def test_output_bound_and_redacted_errors(self):
        p = self.make()
        p._rcon_command.return_value = '中' * 2500
        output = await p.mc_rcon_exec(event(), 'list')
        self.assertLessEqual(len(output), 2000)
        self.assertIn('截断', output)
        p._rcon_command.side_effect = RuntimeError('offline-fixture secret diagnostic')
        output = await p.mc_rcon_exec(event(), 'list')
        self.assertIn('RuntimeError', output)
        self.assertNotIn('secret', output)
        self.assertNotIn('offline-fixture', output)
        self.assertEqual(p._rcon_command.await_count, 2)

    async def test_filter_and_interceptor_share_policy(self):
        names = list(BASE) + ['mc_rcon_exec', 'exec', 'read_file', 'session_delegate', 'mc_rcon_test']
        for e in (event(), event('mc:Steve'), event('10001'), event(batch=[OWNER, '10001']),
                  event('mc:log-monitor')):
            p = self.make()
            expected = p.permissions.mc_allowed_tools(e)
            req = types.SimpleNamespace(system_prompt=[], tool_set=types.SimpleNamespace(
                tools=[types.SimpleNamespace(name=n) for n in names]))
            await p.on_llm_request(e, req)
            self.assertEqual({t.name for t in req.tool_set.tools}, expected)
            for name in names:
                call = types.SimpleNamespace(event=e, tool=types.SimpleNamespace(name=name),
                    arguments={'target': 'qq:dm:' + OWNER}, set_result=Mock())
                await p.on_mc_tool(call)
                self.assertEqual(call.set_result.called, name not in expected, (e, name))

    async def test_qq_hooks_leave_tools_unchanged(self):
        p = self.make()
        e = event(sid='qq:gm:group')
        tools = [types.SimpleNamespace(name=n) for n in ('exec', 'mc_rcon_exec', 'read_file')]
        req = types.SimpleNamespace(system_prompt=[], tool_set=types.SimpleNamespace(tools=tools[:]))
        await p.on_llm_request(e, req)
        self.assertEqual(req.tool_set.tools, tools)
        call = types.SimpleNamespace(event=e, tool=tools[0], set_result=Mock())
        await p.on_mc_tool(call)
        call.set_result.assert_not_called()
        # Tool itself retains the existing framework guard on QQ.
        self.assertIn('仅限', await p.mc_rcon_exec(e, 'list'))
        p._rcon_command.assert_not_awaited()
