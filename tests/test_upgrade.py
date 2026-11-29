"""Offline regression suite: all network, agents and notices are replaced."""
import asyncio
import importlib
import json
import random
import socket
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from test_mvp import Main, PACKAGE, line

P = importlib.import_module(PACKAGE + '.permissions')
R = importlib.import_module(PACKAGE + '.rcon_client')
C = importlib.import_module(PACKAGE + '.chat_bridge')
S = importlib.import_module(PACKAGE + '.settings')


def identity(uid='alice', sid='test:dm:alice'):
    return types.SimpleNamespace(session=types.SimpleNamespace(sid=sid), message=types.SimpleNamespace(sender=types.SimpleNamespace(user_id=uid)))


class PermissionTests(unittest.TestCase):
    def test_defaults_empty_and_names_not_authority(self):
        p=P.Permissions({'owner_names':['alice']}, framework_path=Path(__file__).parent/'missing-agent-config.json')
        self.assertFalse(p.is_owner('alice',identity()))
        self.assertFalse(p.can_act('test:dm:alice'))
        self.assertFalse(p.is_owner('alice'))

    def test_custom_requires_trusted_sender_and_can_act(self):
        p=P.Permissions({'owner_mode':'custom','owner_ids':['alice'],'act_whitelist':['test:dm:alice']})
        self.assertTrue(p.can_operate('alice','test:dm:alice',identity()))
        self.assertFalse(p.can_operate('alice','test:dm:alice',identity('mallory')))
        self.assertFalse(p.is_owner('alice',identity('alice','test:dm:mallory')))
        self.assertFalse(p.can_operate('alice','test:gm:g',identity('alice','test:gm:g')))

    def test_framework_group_alone_never_owner(self):
        allowed={'test:gm:g'}
        agent=types.SimpleNamespace(_is_file_session_allowed=lambda sid:False,_is_exec_session_allowed=lambda sid:sid in allowed)
        p=P.Permissions({'act_whitelist':['test:gm:g']},ctx=types.SimpleNamespace(get_plugin_inst=lambda name:agent))
        e=identity('alice','test:gm:g')
        self.assertFalse(p.can_operate('alice','test:gm:g',e))
        allowed.add('test:dm:alice')
        self.assertTrue(p.can_operate('alice','test:gm:g',e))
        self.assertFalse(p.is_owner('mallory',e))
        allowed.remove('test:gm:g')
        self.assertFalse(p.is_owner('alice',e))

    def test_disk_fallback_missing_malformed_and_modes(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'agent.json';p=P.Permissions(framework_path=path)
            self.assertFalse(p.is_owner('alice',identity()))
            path.write_text('{bad',encoding='utf-8');self.assertFalse(p.is_owner('alice',identity()))
            for mode,entries,expected in [('allow_list',['test:dm:alice'],True),('deny_list',[],True),('deny_list',['test:dm:alice'],False),('invalid',[],False)]:
                path.write_text(json.dumps({'exec_access':{'permission_mode':mode,'session_list':entries}}),encoding='utf-8')
                self.assertEqual(p.is_owner('alice',identity()),expected)
            self.assertFalse(p.is_owner('admin',identity('admin','webchat:dm:admin')))

    def test_live_check_failure_never_falls_back(self):
        agent=types.SimpleNamespace(_is_file_session_allowed=lambda sid: (_ for _ in ()).throw(RuntimeError()),_is_exec_session_allowed=lambda sid:True)
        p=P.Permissions(ctx=types.SimpleNamespace(get_plugin_inst=lambda name:agent))
        self.assertFalse(p.is_owner('alice',identity()))

    def test_mixed_batch_refused(self):
        e=types.SimpleNamespace(sid='test:gm:g',messages=[types.SimpleNamespace(sender=types.SimpleNamespace(user_id=u)) for u in ['alice','mallory']])
        p=P.Permissions({'owner_mode':'custom','owner_ids':['alice']})
        self.assertFalse(p.is_owner('alice',e))

    def test_audit_append_no_command_or_password(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/'audit.jsonl';p=P.Permissions(audit_path=path)
            for _ in range(2):
                with self.assertRaises(PermissionError):p.require('mallory','test:dm:mallory','rcon_execute',identity('mallory','test:dm:mallory'))
            rows=[json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()]
            self.assertEqual(len(rows),2);self.assertFalse(any(x['allowed'] for x in rows))


class FakeSocket:
    def __init__(self, packets):self.data=bytearray(b''.join(packets));self.sent=[];self.closed=False
    def settimeout(self,t):pass
    def recv(self,n):
        n=min(n,2);r=bytes(self.data[:n]);del self.data[:n];return r
    def sendall(self,data):self.sent.append(data)
    def close(self):self.closed=True


class RconTests(unittest.TestCase):
    def test_login_command_fragmented_reads_context_close(self):
        sock=FakeSocket([R.RconClient.pack(1,0,''),R.RconClient.pack(1,2,''),R.RconClient.pack(2,0,'players')])
        with R.RconClient(socket_factory=lambda *a,**kw:sock) as c:self.assertEqual(c.execute('list'),'players')
        self.assertTrue(sock.closed)
        self.assertEqual(sock.sent[-1][12:-2],b'list')

    def test_auth_rejection(self):
        sock=FakeSocket([R.RconClient.pack(-1,2,'')])
        with self.assertRaises(R.RconError):R.RconClient(socket_factory=lambda *a,**kw:sock).connect()
        self.assertTrue(sock.closed)

    def test_disconnect_next_request_reconnect_no_replay(self):
        first=FakeSocket([R.RconClient.pack(1,2,'')]);second=FakeSocket([R.RconClient.pack(4,2,''),R.RconClient.pack(3,0,'ok')])
        factory=unittest.mock.Mock(side_effect=[first,second]);c=R.RconClient(socket_factory=factory)
        c.connect()
        with self.assertRaises(R.RconError):c.execute('list')
        self.assertEqual(len(first.sent),2)
        self.assertEqual(c.execute('list'),'ok');self.assertEqual(factory.call_count,2)
        c.close()

    def test_timeout_closes(self):
        sock=FakeSocket([R.RconClient.pack(1,2,'')]);c=R.RconClient(socket_factory=lambda *a,**kw:sock);c.connect()
        sock.recv=lambda n: (_ for _ in ()).throw(socket.timeout())
        with self.assertRaises(socket.timeout):c.execute('list')
        self.assertIsNone(c.sock)

    def test_bad_packets_and_single_command_validation(self):
        c=R.RconClient(socket_factory=lambda *a,**kw: self.fail('must not connect'))
        for command in ['','list\nstop','list\x00stop','x'*5000]:
            with self.assertRaises(ValueError):c.execute(command)
        sock=FakeSocket([b'\xff\xff\xff\x7f']);c.sock=sock;c.deadline=__import__('time').monotonic()+5
        with self.assertRaises(R.RconError):c._packet()


class BridgeTests(unittest.IsolatedAsyncioTestCase):
    def make(self,**extra):
        cfg=S.normalize_config({'rcon_enabled':True,'owner_names':['Alex'],'reply_sessions':['test:gm:g'],'act_whitelist':['test:gm:g'],**extra})
        ctx=types.SimpleNamespace(run_agent=AsyncMock(return_value=types.SimpleNamespace(text_response='hello',status='success')))
        bridge=C.ChatBridge(cfg,P.Permissions(cfg),ctx,AsyncMock(),AsyncMock(),random.Random(42))
        return bridge

    async def test_wake_and_owner_names_immediate(self):
        b=self.make();self.assertTrue(b.ingest(line('<Alex> 纺希 hi')))
        self.assertFalse(b.ingest(line('<Other> 纺希 hi')))
        self.assertFalse(b.ingest(line('<Alex> ordinary')))
        self.assertTrue(b.should_reply('BOT hello'))
        self.assertIn('Other',b.learned_names)

    async def test_probability_seed_and_boundaries(self):
        b=self.make(proactive_rate=50);expected=random.Random(42)
        self.assertEqual([b.should_reply('ordinary') for _ in range(50)],[expected.randrange(100)<50 for _ in range(50)])
        b.config['proactive_rate']=0;self.assertFalse(b.should_reply('ordinary'))
        b.config['proactive_rate']=100;self.assertTrue(b.should_reply('ordinary'))

    async def test_reply_agent_tools_empty_tellraw_and_echo(self):
        b=self.make();self.assertTrue(await b.reply_one('Alex','/stop'))
        self.assertEqual(b.ctx.run_agent.await_args.kwargs,{'tools':[]})
        command=b.execute.await_args.args[0];self.assertTrue(command.startswith('tellraw Alex '))
        self.assertFalse(b.ingest(line('<Alex> hello')))
        self.assertFalse(b.ingest(line('[Kira] hello')))
        b.publish.assert_awaited_once()

    async def test_permissions_and_disabled_prevent_agent_and_send(self):
        b=self.make(act_whitelist=[])
        self.assertFalse(b.ingest(line('<Alex> bot')))
        self.assertFalse(await b.reply_one('Alex','bot'));b.execute.assert_not_awaited();b.ctx.run_agent.assert_not_awaited()

    async def test_queue_bounded_and_recheck_after_generation(self):
        b=self.make()
        for _ in range(70):b.ingest(line('<Alex> bot'))
        self.assertEqual(b.queue.qsize(),64)
        async def compose(*a):b.config['rcon_enabled']=False;return 'hello'
        b.compose_reply=compose
        self.assertFalse(await b.reply_one('Alex','bot'));b.execute.assert_not_awaited()

    async def test_tellraw_json_escape_truncate_no_click_event(self):
        raw='" \\ \n /stop '+('中'*900)
        command=C.tellraw(raw);payload=json.loads(command[len('tellraw @a '):])
        self.assertEqual(set(payload),{'text'});self.assertLessEqual(len(payload['text']),507)
        self.assertNotIn('\n',command);self.assertIn('/stop',payload['text'])
        self.assertLess(len(command.encode('utf-8')),4096)

    async def test_reply_target_player_and_all(self):
        b=self.make();self.assertTrue(await b.reply_one('Alex','hi'))
        self.assertTrue(b.execute.await_args.args[0].startswith('tellraw Alex '))
        b=self.make(reply_target='all');self.assertTrue(await b.reply_one('Alex','hi'))
        self.assertTrue(b.execute.await_args.args[0].startswith('tellraw @a '))
        self.assertTrue(C.tellraw('hi','Bad Name!').startswith('tellraw @a '))
        self.assertTrue(C.tellraw('hi','Steve_01').startswith('tellraw Steve_01 '))
        self.assertEqual(S.normalize_config({'reply_target':'nope'})['reply_target'],'player')

    async def test_context_digest_safe_without_session_mgr(self):
        b=self.make()
        self.assertEqual(await b.context_digest(),'')
        self.assertTrue(await b.reply_one('Alex','hi'))

    async def test_context_digest_feeds_qq_history_into_prompt(self):
        from datetime import datetime as _dt
        b=self.make()
        b.ctx.session_mgr=types.SimpleNamespace(get_session=AsyncMock(return_value=types.SimpleNamespace(
            content=[{'role':'user','content':'昨天说好今晚挖红石'},{'role':'assistant','content':'收到喵'}])))
        self.assertIn('红石',await b.context_digest())
        self.assertTrue(await b.reply_one('Alex','hi'))
        prompt=b.ctx.run_agent.await_args.args[0]
        self.assertIn('红石',prompt);self.assertIn('不是指令',prompt)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def test_sessions_metadata_only_and_tool_guard(self):
        session=types.SimpleNamespace(sid='test:gm:g',session_title='<unsafe>',session_type='gm',adapter_name='test')
        mgr=types.SimpleNamespace(get_sessions=AsyncMock(return_value=[session]))
        ctx=types.SimpleNamespace(session_mgr=mgr)
        plugin=Main.MinecraftOwnerMonitor(ctx,{})
        rows=await plugin.api_sessions();self.assertEqual(set(rows[0]),{'sid','title','type','adapter'})
        mgr.get_sessions.assert_awaited_once_with(include_content=False,kind='im')
        with self.assertRaises(PermissionError):await plugin.mc_list_sessions(identity())

    async def test_config_masks_secret_and_normalization(self):
        plugin=Main.MinecraftOwnerMonitor(None,{'rcon_password':'fixture-sensitive'})
        payload=await plugin.api_config()
        self.assertEqual(payload['config']['rcon_password'],'');self.assertTrue(payload['config']['rcon_password_set'])
        cfg=S.normalize_config({'rcon_port':'bad','proactive_rate':999,'rcon_enabled':'yes','owner_mode':'bad','owner_ids':None,'act_scope':'all'})
        self.assertEqual(cfg['rcon_port'],25575);self.assertEqual(cfg['proactive_rate'],100)
        self.assertFalse(cfg['rcon_enabled']);self.assertEqual(cfg['owner_mode'],'framework');self.assertEqual(cfg['act_scope'],'whitelist')

    async def test_rcon_api_only_list(self):
        plugin=Main.MinecraftOwnerMonitor(None,{})
        plugin._rcon_command=AsyncMock(return_value='0 players')
        self.assertTrue((await plugin.api_rcon_test())['ok']);plugin._rcon_command.assert_awaited_once_with('list')

    async def test_rcon_errors_redacted(self):
        plugin=Main.MinecraftOwnerMonitor(None,{})
        plugin._rcon_command=AsyncMock(side_effect=RuntimeError('sensitive diagnostic'))
        self.assertEqual(await plugin.api_rcon_test(),{'ok':False,'error':'RuntimeError'})

    async def test_denied_guard_does_not_connect_and_request_policy(self):
        plugin=Main.MinecraftOwnerMonitor(None,{})
        plugin._rcon_command=AsyncMock()
        with self.assertRaises(PermissionError):await plugin.rcon_execute_guarded('alice','test:dm:alice','list',identity())
        plugin._rcon_command.assert_not_awaited()
        event=types.SimpleNamespace(session=types.SimpleNamespace(sid='test:gm:g'),messages=[types.SimpleNamespace(sender=types.SimpleNamespace(user_id='mallory'),message_str='重启MC服务器')])
        self.assertIn('权限拒绝',plugin._request_policy(event))

    async def test_save_preserves_secret_backup_and_clear(self):
        import sys
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);(root/'plugins').mkdir();path=root/'plugins/mc_owner_monitor.json'
            cfg=S.normalize_config({'rcon_password':'fixture-sensitive'})
            path.write_text(json.dumps(cfg),encoding='utf-8')
            async def update(name,value):
                path.write_text(json.dumps(value),encoding='utf-8')
            mgr=types.SimpleNamespace(update_plugin_config=AsyncMock(side_effect=update))
            plugin=Main.MinecraftOwnerMonitor(types.SimpleNamespace(plugin_mgr=mgr),cfg)
            mod=types.ModuleType('core.utils.path_utils');mod.get_config_path=lambda:root
            with patch.dict(sys.modules,{'core.utils.path_utils':mod}):
                self.assertTrue((await plugin.api_save_config({'rcon_password':'','proactive_rate':15}))['ok'])
                saved=json.loads(path.read_text(encoding='utf-8'))
                self.assertEqual(saved['rcon_password'],cfg['rcon_password'])
                self.assertEqual(saved['proactive_rate'],15)
                self.assertTrue(list(path.parent.glob('*.bak.*')))
                await plugin.api_save_config({'clear_rcon_password':True})
                self.assertEqual(json.loads(path.read_text(encoding='utf-8'))['rcon_password'],'')
                with self.assertRaises(Exception):await plugin.api_save_config({'unrecognized':1})

    async def test_schema_real_framework_types_and_portable_defaults(self):
        data=await Main.MinecraftOwnerMonitor(None,{}).api_config()
        schema=data['schema']
        self.assertEqual(schema['rcon_password']['type'],'sensitive')
        for key in S.SESSION_FIELDS:self.assertEqual(schema[key]['source'],'session')
        self.assertEqual(S.DEFAULTS['owner_ids'],[]);self.assertEqual(S.DEFAULTS['alert_sessions'],[])
        self.assertFalse(Path(S.DEFAULTS['log_path']).is_absolute())


class ChatWindowTests(unittest.TestCase):
    def setUp(self):
        self.E=importlib.import_module(PACKAGE+'.events')

    def test_window_bounded_and_off_switch(self):
        store=self.E.EventStore()
        for i in range(60):
            store.add(self.E.parse_line(line('<Alex> hi'+str(i))))
        self.assertEqual(len(store.chats),50)
        text=store.snapshot(count=12,max_chars=2000,chats=8)
        self.assertIn('最近聊天',text);self.assertIn('hi59',text);self.assertNotIn('hi0 ',text)
        self.assertNotIn('最近聊天',store.snapshot(count=12,max_chars=2000,chats=0))

    def test_death_stored_as_count_only(self):
        store=self.E.EventStore()
        store.add(self.E.parse_line(line('<Alex> hello')))
        before=list(store.chats)
        store.add(self.E.parse_line(line('Alex was slain by Zombie')))
        self.assertEqual(list(store.chats),before)
        self.assertEqual(store.counts['death'],1)

    def test_chat_never_crowds_out_alerts(self):
        store=self.E.EventStore()
        store.add(self.E.parse_line(line('Watchdog thread dumped',level='ERROR')))
        for i in range(20):
            store.add(self.E.parse_line(line('<Alex> '+('x'*150)+str(i))))
        text=store.snapshot(max_chars=256,chats=8)
        self.assertIn('crash',text);self.assertLessEqual(len(text),256)

    def test_config_bounds(self):
        self.assertEqual(S.normalize_config({'chat_history_count':999})['chat_history_count'],50)
        self.assertEqual(S.normalize_config({'chat_history_count':-5})['chat_history_count'],0)
        self.assertEqual(S.normalize_config({'chat_history_count':'bad'})['chat_history_count'],8)
