"""图文混排（qq_media / qq_direct / QQ 气泡引用）单元测试：不访问真实 QQ。"""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/codex_desktop_weixin'))
import qq_direct
import qq_format
import qq_media


def _png(path, size=(96, 72), color=(230, 238, 247)):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new('RGB', size, color).save(path, format='PNG')
    return path


class BuildNoticePartsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.media = self.root / 'media'

    def tearDown(self):
        self.temp.cleanup()

    def build(self, answer, **kwargs):
        kwargs.setdefault('status', 'completed')
        kwargs.setdefault('project', 'proj')
        kwargs.setdefault('title', '排版测试')
        kwargs.setdefault('duration_ms', 3000)
        kwargs.setdefault('home', self.root)
        kwargs.setdefault('cwd', self.root)
        kwargs.setdefault('media_dir', self.media)
        return qq_media.build_notice_parts(answer=answer, **kwargs)

    def test_table_and_surrounding_text_share_one_bubble(self):
        answer = ('下面是方案对比：\n\n| 方案 | 耗时 |\n| --- | --- |\n| A | 1s |\n| B | 2s |\n\n'
                  '结论：选 A。')
        parts = self.build(answer)
        self.assertIsNotNone(parts)
        self.assertEqual([part['kind'] for part in parts], ['image', 'text'])
        image_part, tail_part = parts
        self.assertTrue(Path(image_part['path']).is_file())
        self.assertEqual(Path(image_part['path']).parent, self.media)
        self.assertTrue(image_part['caption'].startswith('✅ 任务完成｜proj › 排版测试 · 3 秒'))
        self.assertIn('下面是方案对比：', image_part['caption'])
        self.assertNotIn('|', image_part['caption'])
        self.assertNotIn('结论：选 A。', image_part['caption'])
        self.assertIn('结论：选 A。', tail_part['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, tail_part['text'])
        self.assertNotIn('引用标识：', tail_part['text'])

    def test_markdown_image_caption_and_reference_go_to_last_text(self):
        _png(self.root / 'pic.png')
        answer = '上句说明\n![示意](pic.png)\n下句结论'
        parts = self.build(answer)
        self.assertEqual([part['kind'] for part in parts], ['image', 'text'])
        self.assertIn('上句说明', parts[0]['caption'])
        self.assertEqual(parts[0]['mime'], 'image/png')
        self.assertIn('下句结论', parts[1]['text'])
        qq_media.attach_reference(parts, 'a' * 32)
        self.assertTrue(parts[1]['text'].endswith('引用标识：' + 'a' * 32))
        self.assertNotIn('引用标识：', parts[0]['caption'])

    def test_generated_image_is_combined_with_text(self):
        generated = _png(self.root / 'out' / 'gen.png')
        parts = self.build('已经生成图片：', extra_images=[str(generated)])
        self.assertEqual([part['kind'] for part in parts], ['image', 'text'])
        self.assertIn('已经生成图片：', parts[0]['caption'])
        self.assertEqual(Path(parts[0]['path']).resolve(), generated.resolve())
        self.assertIn(qq_format.FOOTER_NOTICE, parts[1]['text'])

    def test_consecutive_images_second_bubble_has_no_fake_caption(self):
        _png(self.root / 'a.png')
        _png(self.root / 'b.png')
        parts = self.build('![a](a.png)\n![b](b.png)')
        self.assertEqual([part['kind'] for part in parts], ['image', 'image', 'text'])
        self.assertIn('✅ 任务完成', parts[0]['caption'])
        self.assertEqual(parts[1]['caption'], '')
        self.assertIn(qq_format.FOOTER_NOTICE, parts[2]['text'])

    def test_long_text_chunks_with_last_chunk_as_caption(self):
        _png(self.root / 'table.png')
        paragraph = '第一段内容。' * 60
        parts = self.build(paragraph + '\n\n![t](table.png)', budget=200)
        self.assertGreater(len(parts), 2)
        self.assertEqual(parts[-1]['kind'], 'text')
        self.assertEqual(parts[-2]['kind'], 'image')
        for part in parts[:-2]:
            self.assertEqual(part['kind'], 'text')
            self.assertLessEqual(len(part['text']), 200)
        self.assertLessEqual(len(parts[-2]['caption']), 200)
        joined = ''.join(part.get('text', '') or part.get('caption', '') for part in parts)
        self.assertEqual(joined.count('第一段内容。'), 60)

    def test_image_only_answer_still_gets_footer_bubble(self):
        _png(self.root / 'only.png')
        parts = self.build('![only](only.png)')
        self.assertEqual([part['kind'] for part in parts], ['image', 'text'])
        self.assertIn('✅ 任务完成', parts[0]['caption'])
        self.assertIn(qq_format.FOOTER_NOTICE, parts[1]['text'])

    def test_truncation_respects_max_parts(self):
        for name in ('a.png', 'b.png', 'c.png'):
            _png(self.root / name)
        parts = self.build('![a](a.png)\n![b](b.png)\n![c](c.png)', max_parts=2)
        self.assertEqual(parts[0]['kind'], 'image')
        self.assertEqual(parts[-1]['kind'], 'text')
        self.assertIn('已截断', parts[-1]['text'])
        self.assertIn('回 6 看完整历史', parts[-1]['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, parts[-1]['text'])

    def test_plain_answer_returns_none(self):
        self.assertIsNone(self.build('只有文字 **加粗** 没有表格和图片'))

    def test_table_render_failure_falls_back_to_plain_notice(self):
        with patch.object(qq_media, '_render_table_png', side_effect=RuntimeError('no font')):
            parts = self.build('| a | b |\n| --- | --- |\n| 1 | 2 |')
        self.assertIsNone(parts)

    def test_attach_reference_when_no_text_part_exists(self):
        parts = [{'kind': 'image', 'path': 'x.png', 'mime': 'image/png', 'name': 'x.png', 'caption': ''}]
        qq_media.attach_reference(parts, 'b' * 32)
        self.assertEqual(parts[-1], {'kind': 'text', 'text': '引用标识：' + 'b' * 32})


class FakeDirectSender(qq_direct.QQDirectSender):
    def __init__(self, *, sandbox=False):
        super().__init__(app_id='app', app_secret='secret', openid='user-openid', sandbox=sandbox)
        self.calls = []
        self.token_fetches = 0

    def _request_json(self, method, url, payload, *, token=None, timeout=None):
        self.calls.append((method, url, payload, token))
        if url == self.TOKEN_URL:
            self.token_fetches += 1
            return {'access_token': f'TOK{self.token_fetches}', 'expires_in': '7200'}
        if url.endswith('/files'):
            return {'file_info': 'FILE-INFO'}
        return {'id': 'MSG-ID'}


class QQDirectSenderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)

    def tearDown(self):
        self.temp.cleanup()

    def test_send_image_file_sends_caption_and_media_in_one_message(self):
        image = _png(self.root / 'x.png')
        sender = FakeDirectSender()
        message_id = sender.send_image_file(image, caption='文字和图片在同一个气泡')
        self.assertEqual(message_id, 'MSG-ID')
        urls = [call[1] for call in sender.calls]
        self.assertEqual(urls[0], sender.TOKEN_URL)
        self.assertEqual(urls[1], 'https://api.sgroup.qq.com/v2/users/user-openid/files')
        self.assertEqual(urls[2], 'https://api.sgroup.qq.com/v2/users/user-openid/messages')
        upload_payload = sender.calls[1][2]
        self.assertEqual(upload_payload['file_type'], 1)
        self.assertFalse(upload_payload['srv_send_msg'])
        self.assertEqual(upload_payload['file_data'], __import__('base64').b64encode(image.read_bytes()).decode())
        message_payload = sender.calls[2][2]
        self.assertEqual(message_payload['msg_type'], 7)
        self.assertEqual(message_payload['content'], '文字和图片在同一个气泡')
        self.assertEqual(message_payload['media'], {'file_info': 'FILE-INFO'})
        self.assertEqual(sender.calls[2][3], 'TOK1')

    def test_send_plain_image_omits_content(self):
        image = _png(self.root / 'y.png')
        sender = FakeDirectSender()
        sender.send_image_file(image)
        self.assertNotIn('content', sender.calls[2][2])

    def test_send_text_uses_msg_type_zero_and_reuses_token(self):
        sender = FakeDirectSender()
        self.assertEqual(sender.send_text('你好'), 'MSG-ID')
        self.assertEqual(sender.send_text('再来一条'), 'MSG-ID')
        self.assertEqual(sender.token_fetches, 1)
        self.assertEqual(sender.calls[1][2], {'msg_type': 0, 'content': '你好'})

    def test_expired_token_refreshes_once(self):
        image = _png(self.root / 'z.png')

        class RetrySender(FakeDirectSender):
            def _request_json(self, method, url, payload, *, token=None, timeout=None):
                self.calls.append((method, url, payload, token))
                if url == self.TOKEN_URL:
                    self.token_fetches += 1
                    return {'access_token': f'TOK{self.token_fetches}', 'expires_in': '7200'}
                if url.endswith('/files'):
                    return {'file_info': 'FILE-INFO'}
                if token != 'TOK2':
                    raise qq_direct.QQApiError('token expired', status=401)
                return {'id': 'MSG-ID'}

        sender = RetrySender()
        self.assertEqual(sender.send_image_file(image, caption='重试'), 'MSG-ID')
        self.assertEqual(sender.token_fetches, 2)

    def test_sandbox_uses_sandbox_base(self):
        sender = FakeDirectSender(sandbox=True)
        image = _png(self.root / 's.png')
        sender.send_image_file(image)
        self.assertTrue(sender.calls[1][1].startswith('https://sandbox.api.sgroup.qq.com/'))

    def test_empty_or_oversized_image_rejected(self):
        sender = FakeDirectSender()
        with self.assertRaises(qq_direct.QQApiError):
            sender.upload_image(b'')
        with self.assertRaises(qq_direct.QQApiError):
            sender.upload_image(b'x' * (qq_direct.MAX_IMAGE_BYTES + 1))


@unittest.skipUnless(sys.platform == 'linux', 'Linux only')
class LinuxQuotedBubbleTests(unittest.TestCase):
    def setUp(self):
        import linux_bridge as bridge
        self.bridge = bridge

    def test_quoted_card_resolves_by_bubble_message_id(self):
        rows = [
            {'kind': 'card', 'scope': 'qqbot:u|u', 'token': 'c' * 32,
             'data': {'thread': 'thread-1', 'menu_id': 'm1'}},
            {'kind': 'message', 'scope': 'qqbot:u|u', 'message_id': 'bubble-2', 'token': 'c' * 32},
        ]
        card = self.bridge.quoted_card(rows, 'qqbot:u|u', '[图片]', 'bubble-2')
        self.assertIsNotNone(card)
        self.assertEqual(card['data']['thread'], 'thread-1')
        self.assertIsNone(self.bridge.quoted_card(rows, 'qqbot:other|other', '[图片]', 'bubble-2'))

    def test_quoted_card_prefers_token_footer(self):
        rows = [
            {'kind': 'card', 'scope': 's', 'token': 'a' * 32, 'data': {'thread': 'ta'}},
            {'kind': 'card', 'scope': 's', 'token': 'b' * 32, 'data': {'thread': 'tb'}},
            {'kind': 'message', 'scope': 's', 'message_id': 'm', 'token': 'b' * 32},
        ]
        card = self.bridge.quoted_card(rows, 's', '旧消息\n引用标识：' + 'a' * 32, 'm')
        self.assertEqual(card['data']['thread'], 'ta')
        self.assertIsNone(self.bridge.quoted_card(rows, 's', '没有标识', 'unknown'))

    def test_turn_images_collects_only_generated_images(self):
        turn = {'items': [
            {'type': 'imageGeneration', 'savedPath': '/home/u/a.png'},
            {'type': 'imageGeneration', 'savedPath': '/home/u/a.png'},
            {'type': 'imageGeneration', 'status': 'failed'},
            {'type': 'imageView', 'path': '/home/u/view.png'},
            {'type': 'agentMessage', 'text': 'hi'},
            'junk',
        ]}
        self.assertEqual(self.bridge.turn_images(turn), ['/home/u/a.png'])
        self.assertEqual(self.bridge.turn_images({}), [])

    def test_deliver_rich_parts_orders_bubbles_and_records_ids(self):
        calls = []

        class Sender:
            def send_text(self, text):
                calls.append(('text', text))
                return 'id-text'

            def send_image_file(self, path, caption=''):
                calls.append(('image', path, caption))
                return 'id-image'

        parts = [
            {'kind': 'image', 'path': 'x.png', 'caption': '说明'},
            {'kind': 'text', 'text': '结论'},
        ]
        seen = []
        ids = self.bridge.deliver_rich_parts(Sender(), parts, lambda p, mid: seen.append((p['kind'], mid)))
        self.assertEqual(calls, [('image', 'x.png', '说明'), ('text', '结论')])
        self.assertEqual(ids, ['id-image', 'id-text'])
        self.assertEqual(seen, [('image', 'id-image'), ('text', 'id-text')])

    def test_journal_new_card_and_message_link(self):
        with tempfile.TemporaryDirectory() as td:
            with self.bridge.Journal(root=Path(td)) as journal:
                token = journal.new_card('s', {'thread': 't1'})
                journal.append({'kind': 'message', 'scope': 's', 'message_id': 'mid1', 'token': token})
            with self.bridge.Journal(root=Path(td)) as journal:
                card = self.bridge.quoted_card(journal.rows, 's', '[图片]', 'mid1')
                self.assertIsNotNone(card)
                self.assertEqual(card['data']['thread'], 't1')


if __name__ == '__main__':
    unittest.main()