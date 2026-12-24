"""Linux adapter tests without live QQ, model calls or filesystem cleanup."""
import json
import os
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'src/codex_desktop_weixin'))
if sys.platform=='linux':
    import linux_bridge as bridge
    import linux_transport as transport


class MemoryJournal:
    def __init__(self):
        self.rows=[]
    def __enter__(self):
        return self
    def __exit__(self,*args):
        pass
    def append(self,row):
        self.rows.append(row)
    def card(self,scope,data,body):
        token=f'{len(self.rows):032x}'
        self.append({'kind':'card','scope':scope,'token':token,'data':data})
        from qq_format import CardReply
        return CardReply(body, token)


@unittest.skipUnless(sys.platform=='linux','Linux only')
class LinuxBridgeTests(unittest.TestCase):
    def test_untrusted_or_stale_events_cannot_open_state_or_api(self):
        now=time.time()*1000
        valid={'version':1,'platform':'qqbot','session_key':'qqbot:owner','user_id':'owner','sent_at_ms':now,'connection_ready_at_ms':now-1,'message_id':'m1','text':'~0'}
        for changes in ({'user_id':'other'},{'session_key':'qqbot:other'}, {'sent_at_ms':now-400000}, {'sent_at_ms':float('nan')}):
            with self.subTest(changes=changes), patch.dict(os.environ,{'CC_SESSION_KEY':'qqbot:owner'}), patch.object(bridge,'binding',return_value=({}, {'owner'})), patch.object(bridge,'Journal') as journal, patch.object(bridge,'AppServer') as api:
                bridge.Controller().handle({'_meta':{'cc_connect':{**valid,**changes}}})
                journal.assert_not_called()
                api.assert_not_called()

    def test_cross_user_quote_is_rejected_before_api(self):
        journal=MemoryJournal()
        token='a'*32
        journal.rows.append({'kind':'card','scope':'qqbot:other|other','token':token,'data':{'thread':'b'*32}})
        now=time.time()*1000
        meta={'version':1,'platform':'qqbot','session_key':'qqbot:owner','user_id':'owner','sent_at_ms':now,'connection_ready_at_ms':now-1,'message_id':'m1','text':'hello','quoted_text':'引用标识：'+token}
        with patch.dict(os.environ,{'CC_SESSION_KEY':'qqbot:owner'}), patch.object(bridge,'binding',return_value=({}, {'owner'})), patch.object(bridge,'Journal',return_value=journal), patch.object(bridge,'AppServer') as api:
            self.assertIn('引用卡片无法确认',bridge.Controller().handle({'_meta':{'cc_connect':meta}}))
            api.assert_not_called()

    def test_uncertain_dispatch_is_not_replayed(self):
        journal=MemoryJournal()
        now=time.time()*1000
        params={'_meta':{'cc_connect':{'version':1,'platform':'qqbot','session_key':'qqbot:owner','user_id':'owner','sent_at_ms':now,'connection_ready_at_ms':now-1,'message_id':'m1','text':'hello'}}}
        with patch.dict(os.environ,{'CC_SESSION_KEY':'qqbot:owner'}), patch.object(bridge,'binding',return_value=({}, {'owner'})), patch.object(bridge,'Journal',return_value=journal), patch.object(bridge,'AppServer',side_effect=TimeoutError):
            controller=bridge.Controller()
            controller.handle(params)
            self.assertIn('不会重复执行',controller.handle(params))

    def test_menu_only_quote_routes_without_thread_and_stale_rejected(self):
        from test_linux_ui import API
        api, journal, sender = API(), MemoryJournal(), FakeStatusSender()
        now=time.time()*1000
        base={'version':1,'platform':'qqbot','session_key':'qqbot:owner','user_id':'owner','sent_at_ms':now,'connection_ready_at_ms':now-1}
        with patch.dict(os.environ,{'CC_SESSION_KEY':'qqbot:owner'}), \
             patch.object(bridge,'binding',return_value=({}, {'owner'})), \
             patch.object(bridge,'Journal',return_value=journal), \
             patch.object(bridge.QQDirectSender,'from_config',return_value=sender), \
             patch.object(bridge,'AppServer') as server:
            server.return_value.__enter__.return_value=api
            controller=bridge.Controller()
            menu=controller.handle({'_meta':{'cc_connect':{**base,'message_id':'1','text':'菜单'}}})
            self.assertEqual(menu, bridge.NO_REPLY)
            self.assertNotIn('引用标识', sender.sent[0])
            quote={'quoted_text': sender.sent[0], 'quoted_message_id': 'msg-1'}
            projects=controller.handle({'_meta':{'cc_connect':{**base,'message_id':'2','text':'1', **quote}}})
            self.assertEqual(projects, bridge.NO_REPLY)
            self.assertIn('选择项目', sender.sent[-1])
            stale=controller.handle({'_meta':{'cc_connect':{**base,'message_id':'3','text':'1', **quote}}})
            self.assertEqual(stale, bridge.NO_REPLY)
            self.assertIn('已失效', sender.sent[-1])
            self.assertFalse(any(m.startswith('turn/') for m,p in api.calls))

    def test_outside_home_rejected(self):
        with self.assertRaises(PermissionError):
            bridge.private_thread({'cwd':'/etc'})


class FakeStatusSender:
    def __init__(self):
        self.sent = []
    def send_markdown(self, content):
        self.sent.append(content)
        return f'msg-{len(self.sent)}'


@unittest.skipUnless(sys.platform=='linux','Linux only')
class NativeStatusTests(unittest.TestCase):
    def params(self, text='菜单', mid='m1'):
        now=time.time()*1000
        return {'_meta':{'cc_connect':{'version':1,'platform':'qqbot','session_key':'qqbot:owner',
                                       'user_id':'owner','sent_at_ms':now,
                                       'connection_ready_at_ms':now-1,'message_id':mid,'text':text}}}

    def test_all_interactive_status_replies_are_sent_as_native_markdown(self):
        journal, sender = MemoryJournal(), FakeStatusSender()
        with patch.dict(os.environ,{'CC_SESSION_KEY':'qqbot:owner'}), \
             patch.object(bridge,'binding',return_value=({}, {'owner'})), \
             patch.object(bridge,'Journal',return_value=journal), \
             patch.object(bridge.QQDirectSender,'from_config',return_value=sender), \
             patch.object(bridge,'AppServer'):
            result = bridge.Controller().handle(self.params('菜单', 'm1'))
        self.assertEqual(result, bridge.NO_REPLY)
        self.assertEqual(len(sender.sent), 1)
        menu = sender.sent[0]
        self.assertIn('### 🏠 主菜单', menu)
        self.assertIn('\n---\n', menu)
        self.assertNotIn('引用标识', menu)
        token = journal.rows[-1]['token']
        self.assertEqual(journal.rows[-1]['kind'], 'message')
        self.assertEqual(journal.rows[-1]['scope'], 'qqbot:owner|owner')
        card = bridge.quoted_card(journal.rows, 'qqbot:owner|owner', '', 'msg-1')
        self.assertIsNotNone(card)
        self.assertEqual(card['token'], token)

    def test_native_markdown_failure_falls_back_to_gateway_text(self):
        journal = MemoryJournal()
        with patch.dict(os.environ,{'CC_SESSION_KEY':'qqbot:owner'}), \
             patch.object(bridge,'binding',return_value=({}, {'owner'})), \
             patch.object(bridge,'Journal',return_value=journal), \
             patch.object(bridge.QQDirectSender,'from_config',side_effect=OSError('offline')), \
             patch.object(bridge,'AppServer'):
            result = bridge.Controller().handle(self.params('菜单', 'm2'))
        self.assertNotEqual(result, bridge.NO_REPLY)
        self.assertIn('主菜单', result)

    def test_long_status_is_split_across_native_markdown_bubbles(self):
        journal, sender = MemoryJournal(), FakeStatusSender()
        with patch.dict(os.environ,{'CC_SESSION_KEY':'qqbot:owner'}), \
             patch.object(bridge,'binding',return_value=({}, {'owner'})), \
             patch.object(bridge,'Journal',return_value=journal), \
             patch.object(bridge.QQDirectSender,'from_config',return_value=sender), \
             patch.object(bridge,'AppServer'):
            long_reply = '### 历史\n\n' + '\n\n'.join('内容' * 400 for _ in range(3))
            self.assertEqual(bridge.Controller().deliver_status('owner', long_reply), bridge.NO_REPLY)
        self.assertGreater(len(sender.sent), 1)
        for part in sender.sent:
            self.assertLessEqual(len(part), 1900)


@unittest.skipUnless(sys.platform=='linux','Linux only')
class TransportTests(unittest.TestCase):
    def test_masked_client_frames_and_fragmented_server_message(self):
        class Sock:
            def __init__(self):
                payload=json.dumps({'result':{}}).encode()
                half=len(payload)//2
                self.data=bytearray(bytes([1,half])+payload[:half]+bytes([0x80,len(payload)-half])+payload[half:])
                self.sent=b''
            def recv(self,n):
                chunk=bytes(self.data[:min(2,n)])
                self.data=self.data[len(chunk):]
                return chunk
            def sendall(self,data):
                self.sent+=data
        ws=transport.UnixWebSocket.__new__(transport.UnixWebSocket)
        ws.sock=Sock()
        self.assertEqual(ws.read(),{'result':{}})
        ws.write({'id':1})
        self.assertTrue(ws.sock.sent[1]&0x80)

    def test_oversized_frame_rejected(self):
        ws=transport.UnixWebSocket.__new__(transport.UnixWebSocket)
        with self.assertRaises(ValueError):
            ws.frame(b'x'*(transport.MAX_FRAME+1))


if __name__=='__main__':
    unittest.main()
