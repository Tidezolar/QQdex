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

    def test_status_header_stays_before_table_and_image_is_standalone(self):
        answer = ('下面是方案对比：\n\n| 方案 | 耗时 |\n| --- | --- |\n| A | 1s |\n| B | 2s |\n\n'
                  '结论：选 A。')
        parts = self.build(answer)
        self.assertIsNotNone(parts)
        self.assertEqual([part['kind'] for part in parts], ['text', 'image', 'text'])
        head_part, image_part, tail_part = parts
        self.assertTrue(head_part['text'].startswith('▍proj › 排版测试'))
        self.assertNotIn('任务完成', head_part['text'])
        self.assertNotIn('3 秒', head_part['text'])
        self.assertIn('下面是方案对比：', head_part['text'])
        self.assertNotIn('结论：选 A。', head_part['text'])
        self.assertTrue(Path(image_part['path']).is_file())
        self.assertEqual(Path(image_part['path']).parent, self.media)
        self.assertEqual(image_part['caption'], '')
        self.assertIn('结论：选 A。', tail_part['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, tail_part['text'])
        self.assertNotIn('引用标识：', tail_part['text'])

    def test_markdown_image_is_standalone_and_reference_goes_to_last_text(self):
        _png(self.root / 'pic.png')
        answer = '上句说明\n![示意](pic.png)\n下句结论'
        parts = self.build(answer)
        self.assertEqual([part['kind'] for part in parts], ['text', 'image', 'text'])
        self.assertIn('上句说明', parts[0]['text'])
        self.assertEqual(parts[1]['mime'], 'image/png')
        self.assertEqual(Path(parts[1]['path']).name, 'pic.png')
        self.assertEqual(parts[1]['caption'], '')
        self.assertIn('下句结论', parts[2]['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, parts[2]['text'])
        qq_media.attach_reference(parts, 'a' * 32)
        self.assertTrue(parts[2]['text'].endswith('引用标识：' + 'a' * 32))
        self.assertNotIn('引用标识：', parts[0]['text'])
        self.assertEqual(parts[1]['caption'], '')

    def test_generated_image_follows_text_bubble_with_footer_below(self):
        generated = _png(self.root / 'out' / 'gen.png')
        parts = self.build('已经生成图片：', extra_images=[str(generated)])
        self.assertEqual([part['kind'] for part in parts], ['text', 'image'])
        self.assertIn('已经生成图片：', parts[0]['text'])
        self.assertEqual(Path(parts[1]['path']).resolve(), generated.resolve())
        self.assertEqual(parts[1]['caption'], qq_format.FOOTER_NOTICE)

    def test_starting_with_image_still_puts_status_header_first(self):
        _png(self.root / 'only.png')
        parts = self.build('![only](only.png)')
        self.assertEqual([part['kind'] for part in parts], ['text', 'image'])
        self.assertIn('▍proj › 排版测试', parts[0]['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, parts[1]['caption'])

    def test_consecutive_images_each_get_their_own_bubble(self):
        _png(self.root / 'a.png', size=(200, 120))
        _png(self.root / 'b.png', size=(200, 80))
        parts = self.build('![a](a.png)\n![b](b.png)')
        self.assertEqual([part['kind'] for part in parts], ['text', 'image', 'image'])
        self.assertIn('▍proj › 排版测试', parts[0]['text'])
        self.assertEqual([part['name'] for part in parts[1:]], ['a.png', 'b.png'])
        self.assertEqual(parts[1]['caption'], '')
        self.assertEqual(parts[2]['caption'], qq_format.FOOTER_NOTICE)
        qq_media.attach_reference(parts, 'c' * 32)
        self.assertTrue(parts[2]['caption'].endswith('引用标识：' + 'c' * 32))
        self.assertNotIn('引用标识：', parts[1]['caption'])

    def test_35_row_table_renders_as_single_image_with_text_bubbles_around(self):
        rows = '\n'.join(f'| {i} | 项目 {i} | 通过 |' for i in range(1, 36))
        answer = ('下面是 35 行表格测试：\n\n| 序号 | 项目 | 结果 |\n| --- | --- | --- |\n'
                  + rows + '\n\n表格结束后的收尾文字。')
        parts = self.build(answer)
        self.assertEqual([part['kind'] for part in parts], ['text', 'image', 'text'])
        self.assertIn('35 行表格测试', parts[0]['text'])
        self.assertEqual(parts[1]['name'], 'table.png')
        self.assertEqual(parts[1]['caption'], '')
        self.assertIn('收尾文字', parts[2]['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, parts[2]['text'])

    def test_long_text_before_image_stays_in_text_bubbles(self):
        _png(self.root / 'table.png')
        paragraph = '第一段内容。' * 60
        parts = self.build(paragraph + '\n\n![t](table.png)', budget=200)
        self.assertGreaterEqual(len(parts), 2)
        self.assertEqual(parts[-1]['kind'], 'image')
        self.assertEqual(parts[-1]['caption'], qq_format.FOOTER_NOTICE)
        for part in parts[:-1]:
            self.assertEqual(part['kind'], 'text')
            self.assertLessEqual(len(part['text']), 200)
        joined = ''.join(part['text'] for part in parts[:-1])
        self.assertEqual(joined.count('第一段内容。'), 60)

    def test_each_image_is_a_standalone_bubble_in_reading_order(self):
        _png(self.root / 'a.png', size=(240, 120))
        _png(self.root / 'b.png', size=(240, 100))
        answer = ('开头说明文字。\n\n| 项目 | 结果 |\n| --- | --- |\n| 顺序 | 正确 |\n\n'
                  '表格和图片 A 之间的过渡文字。\n\n![A](a.png)\n\n'
                  '图片 A 和 B 之间的文字。\n\n![B](b.png)\n\n结尾收尾文字。')
        parts = self.build(answer)
        self.assertEqual([part['kind'] for part in parts],
                         ['text', 'image', 'text', 'image', 'text', 'image', 'text'])
        self.assertIn('开头说明文字。', parts[0]['text'])
        self.assertNotIn('过渡文字', parts[0]['text'])
        self.assertEqual(parts[1]['name'], 'table.png')
        self.assertEqual(parts[1]['caption'], '')
        self.assertIn('表格和图片 A 之间的过渡文字。', parts[2]['text'])
        self.assertEqual(parts[3]['name'], 'a.png')
        self.assertEqual(parts[3]['caption'], '')
        self.assertIn('图片 A 和 B 之间的文字。', parts[4]['text'])
        self.assertEqual(parts[5]['name'], 'b.png')
        self.assertEqual(parts[5]['caption'], '')
        self.assertIn('结尾收尾文字。', parts[6]['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, parts[6]['text'])
        # each bubble is either pure text or an unmodified standalone image
        with Image.open(parts[3]['path']) as image:
            self.assertEqual(image.size, (240, 120))
        with Image.open(parts[5]['path']) as image:
            self.assertEqual(image.size, (240, 100))

    def test_truncation_respects_max_parts(self):
        _png(self.root / 'a.png')
        long_text = '前文说明。' * 30
        parts = self.build(long_text + '\n\n![a](a.png)', budget=40, max_parts=2)
        self.assertEqual(len(parts), 2)
        self.assertIn('已截断', parts[-1]['text'])
        self.assertIn('回 6 查看历史记录', parts[-1]['text'])
        self.assertIn(qq_format.FOOTER_NOTICE, parts[-1]['text'])

    def test_plain_answer_returns_none(self):
        self.assertIsNone(self.build('只有文字 **加粗** 没有表格和图片'))

    def test_table_render_failure_falls_back_to_plain_notice(self):
        with patch.object(qq_media, '_render_table_png', side_effect=RuntimeError('no font')):
            parts = self.build('| a | b |\n| --- | --- |\n| 1 | 2 |')
        self.assertIsNone(parts)

    def test_attach_reference_when_only_image_part(self):
        parts = [{'kind': 'image', 'path': 'x.png', 'mime': 'image/png', 'name': 'x.png', 'caption': ''}]
        qq_media.attach_reference(parts, 'b' * 32)
        self.assertEqual(parts[0]['caption'], '引用标识：' + 'b' * 32)
        self.assertEqual(len(parts), 1)


class FakeDirectSender(qq_direct.QQDirectSender):
    def __init__(self, *, sandbox=False, media_cache_dir=None):
        super().__init__(app_id='app', app_secret='secret', openid='user-openid', sandbox=sandbox,
                         media_cache_dir=media_cache_dir)
        self.calls = []
        self.token_fetches = 0

    def _request_json(self, method, url, payload, *, token=None, timeout=None):
        self.calls.append((method, url, payload, token))
        if url == self.TOKEN_URL:
            self.token_fetches += 1
            return {'access_token': f'TOK{self.token_fetches}', 'expires_in': '7200'}
        if url.endswith('/files'):
            return {'file_info': 'FILE-INFO'}
        if url.endswith('/v2/media-images/prepare'):
            return {'upload_id': 'UPLOAD-1', 'presigned_url': 'https://upload.example/put', 'expires_in': 3600}
        if url.endswith('/v2/media-images/complete'):
            return {'image_id': 'IMAGE-1', 'url': 'qqbot-media://image/v1/TOKEN-1', 'ttl': 7776000}
        if url.rstrip('/').endswith('/v2/media-images'):
            return {'images': [], 'next_cursor': '', 'total': 0}
        if url.endswith('/delete'):
            return {}
        return {'id': 'MSG-ID'}


class FakeMaterialSender(FakeDirectSender):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.put_calls = []

    def _put_bytes(self, url, data, content_type):
        import hashlib
        self.put_calls.append((url, len(data), content_type))
        return hashlib.md5(data).hexdigest()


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

    def test_upload_markdown_image_caches_and_returns_material_url(self):
        image = _png(self.root / 'card.png', size=(120, 80))
        sender = FakeMaterialSender(media_cache_dir=self.root / 'media')
        url = sender.upload_markdown_image(image)
        self.assertEqual(url, 'qqbot-media://image/v1/TOKEN-1')
        self.assertEqual(len(sender.put_calls), 1)
        self.assertEqual(sender.put_calls[0][0], 'https://upload.example/put')
        self.assertEqual(sender.put_calls[0][2], 'image/png')
        prepares = [c for c in sender.calls if c[1].endswith('/v2/media-images/prepare')]
        self.assertEqual(len(prepares), 1)
        payload = prepares[0][2]
        self.assertEqual(payload['file_name'], 'img-' + __import__('hashlib').sha256(image.read_bytes()).hexdigest()[:12] + '.png')
        self.assertEqual(payload['content_type'], 'image/png')
        self.assertEqual(payload['file_size'], image.stat().st_size)
        self.assertEqual(len(payload['md5']), 32)
        self.assertEqual(len(payload['sha1']), 40)
        # Second call reuses the cached material reference without re-uploading.
        self.assertEqual(sender.upload_markdown_image(image), url)
        self.assertEqual(len(sender.put_calls), 1)
        prepares = [c for c in sender.calls if c[1].endswith('/v2/media-images/prepare')]
        self.assertEqual(len(prepares), 1)
        cache = __import__('json').loads((self.root / 'media' / 'qq-materials.json').read_text())
        self.assertEqual(len(cache), 1)

    def test_send_markdown_uses_msg_type_two_without_content_field(self):
        sender = FakeMaterialSender()
        message_id = sender.send_markdown('**标题**\n\n![图](qqbot-media://image/v1/TOKEN-1)')
        self.assertEqual(message_id, 'MSG-ID')
        payload = sender.calls[-1][2]
        self.assertEqual(payload['msg_type'], 2)
        self.assertNotIn('content', payload)
        self.assertEqual(payload['markdown'], {'content': '**标题**\n\n![图](qqbot-media://image/v1/TOKEN-1)'})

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


def test_deliver_markdown_notices_uploads_and_keeps_order(self):
        sent = []
        uploaded = []

        class Sender:
            def upload_markdown_image(self, path):
                uploaded.append(path)
                return f'qqbot-media://image/v1/{Path(path).stem}'

            def send_markdown(self, content):
                sent.append(content)
                return f'md-{len(sent)}'

        notices = [{
            'content': '开头\n\n{{QQIMG:0}}\n\n中间\n\n{{QQIMG:1}}\n\n结尾',
            'images': [
                {'placeholder': '{{QQIMG:0}}', 'path': '/tmp/table.png', 'alt': '表格',
                 'width': 720, 'height': 300},
                {'placeholder': '{{QQIMG:1}}', 'path': '/tmp/photo.png', 'alt': '插图',
                 'width': 600, 'height': 400},
            ],
        }]
        seen = []
        ids = self.bridge.deliver_markdown_notices(Sender(), notices, lambda n, mid: seen.append(mid))
        self.assertEqual(ids, ['md-1'])
        self.assertEqual(uploaded, ['/tmp/table.png', '/tmp/photo.png'])
        self.assertEqual(seen, ['md-1'])
        content = sent[0]
        self.assertNotIn('{{QQIMG:', content)
        self.assertIn('![表格 #720px #300px](qqbot-media://image/v1/table)', content)
        self.assertIn('![插图 #600px #400px](qqbot-media://image/v1/photo)', content)
        self.assertLess(content.index('开头'), content.index('!['))
        self.assertLess(content.index('image/v1/table'), content.index('中间'))
        self.assertLess(content.index('中间'), content.index('image/v1/photo'))
        self.assertLess(content.index('image/v1/photo'), content.index('结尾'))


class MarkdownNoticeTests(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.root = Path(self.td.name)

    def tearDown(self):
        self.td.cleanup()

    def _build(self, answer, **overrides):
        kwargs = dict(status='completed', project='proj', title='标题',
                      answer=answer, duration_ms=1500, error=None, cwd=str(self.root),
                      extra_images=None, media_dir=self.root / 'media', home=self.root)
        kwargs.update(overrides)
        return qq_media.build_markdown_notices(**kwargs)

    def test_mixed_text_table_and_images_stay_in_one_notice_in_order(self):
        _png(self.root / 'a.png', size=(140, 90))
        _png(self.root / 'b.png', size=(140, 90))
        answer = ('# 大标题\n\n开头 **加粗** 和 `code`\n\n'
                  '| 项目 | 数值 |\n| --- | --- |\n| Alpha | 1 |\n\n'
                  '表格后的说明\n\n![图A](a.png)\n\n中间文字\n\n'
                  '![图B](b.png)\n\n- 收尾一\n- 收尾二')
        notices = self._build(answer)
        self.assertIsNotNone(notices)
        self.assertEqual(len(notices), 1)
        notice = notices[0]
        content = notice['content']
        self.assertTrue(content.startswith('### 📌 proj › 标题\n\n---\n\n# 大标题'))
        self.assertEqual(content.count('\n---\n'), 1)
        self.assertNotIn('任务完成', content)
        self.assertNotIn('1 秒', content)
        self.assertIn('开头 **加粗** 和 `code`', content)
        self.assertIn('| 项目 | 数值 |\n| --- | --- |\n| Alpha | 1 |', content)
        self.assertIn('表格后的说明', content)
        self.assertIn('中间文字', content)
        self.assertIn('- 收尾一', content)
        self.assertEqual([img['alt'] for img in notice['images']], ['图A', '图B'])
        for image in notice['images']:
            self.assertTrue(Path(image['path']).is_file())
            self.assertLessEqual(image['width'], qq_media.MARKDOWN_MAX_WIDTH)
            self.assertLessEqual(image['height'], qq_media.MARKDOWN_MAX_HEIGHT)
            self.assertIn(image['placeholder'], content)
        positions = [content.index(f'{{{{QQIMG:{i}}}}}') for i in range(2)]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(content.index('开头 **加粗**'), content.index('| 项目 | 数值 |'))
        self.assertLess(content.index('| Alpha | 1 |'), content.index('表格后的说明'))
        self.assertLess(content.index('表格后的说明'), positions[0])
        self.assertLess(positions[0], content.index('中间文字'))
        self.assertLess(content.index('中间文字'), positions[1])
        self.assertLess(positions[1], content.index('- 收尾一'))

        qq_media.attach_markdown_reference(notices, 'f' * 32)
        self.assertEqual(notice['content'].count('\n---\n'), 2)
        self.assertIn(qq_media.MARKDOWN_FOOTER_NOTICE, notice['content'])
        self.assertIn('> **💬 引用本条**', notice['content'])
        self.assertIn('回 `6` 查看历史记录', notice['content'])
        self.assertNotIn('引用标识', notice['content'])
        self.assertTrue(notice['content'].endswith(qq_media.MARKDOWN_FOOTER_NOTICE))
        rendered = qq_media.render_markdown_notice(
            notice, lambda image: f'qqbot-media://image/v1/{Path(image["path"]).name}')
        self.assertNotIn('{{QQIMG:', rendered)
        self.assertNotIn('![表格', rendered)
        self.assertIn('| 项目 | 数值 |', rendered)
        self.assertIn('qqbot-media://image/v1/a.png', rendered)
        self.assertIn('qqbot-media://image/v1/b.png', rendered)
        self.assertNotIn('引用标识', rendered)
        self.assertLess(rendered.index('表格后的说明'), rendered.index('image/v1/a.png'))
        self.assertLess(rendered.index('image/v1/a.png'), rendered.index('中间文字'))
        self.assertLess(rendered.index('中间文字'), rendered.index('image/v1/b.png'))

    def test_raw_markdown_table_is_kept_without_image(self):
        answer = '开头\n\n| A | B |\n| --- | --- |\n| 1 | 2 |\n\n结尾'
        notices = self._build(answer)
        self.assertIsNotNone(notices)
        self.assertEqual(notices[0]['images'], [])
        content = notices[0]['content']
        self.assertIn('| A | B |', content)
        self.assertIn('| --- | --- |', content)
        self.assertIn('| 1 | 2 |', content)
        self.assertLess(content.index('开头'), content.index('| A | B |'))
        self.assertLess(content.index('| 1 | 2 |'), content.index('结尾'))

    def test_plain_answer_uses_native_markdown_too(self):
        notices = self._build('## 小标题\n\n普通文字里有 **加粗** 和 `code`。')
        self.assertIsNotNone(notices)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0]['images'], [])
        content = notices[0]['content']
        self.assertTrue(content.startswith('### 📌 proj › 标题\n\n---\n\n## 小标题'))
        self.assertIn('**加粗**', content)
        self.assertIn('`code`', content)
        qq_media.attach_markdown_reference(notices, 'a' * 32)
        self.assertEqual(notices[0]['content'].count('\n---\n'), 2)
        self.assertNotIn('引用标识', notices[0]['content'])
        self.assertTrue(notices[0]['content'].endswith(qq_media.MARKDOWN_FOOTER_NOTICE))

    def test_empty_answer_gets_placeholder(self):
        notices = self._build('')
        self.assertIsNotNone(notices)
        self.assertIn('没有文字回复', notices[0]['content'])

    def test_long_answer_splits_within_budget(self):
        _png(self.root / 'long.png', size=(120, 80))
        paragraphs = '\n\n'.join(f'第 {i} 段：' + ('内容' * 160) for i in range(9))
        notices = self._build(paragraphs + '\n\n![长图](long.png)\n\n最后一段')
        self.assertIsNotNone(notices)
        self.assertGreaterEqual(len(notices), 2)
        joined = ''.join(notice['content'] for notice in notices)
        self.assertIn('{{QQIMG:0}}', joined)
        for notice in notices:
            self.assertLessEqual(len(notice['content']), qq_media.MARKDOWN_BUDGET)
        image_notices = [n for n in notices if n['images']]
        self.assertEqual(len(image_notices), 1)
        self.assertEqual(len(image_notices[0]['images']), 1)

    def test_failed_markdown_notice_uses_warning_symbol_without_duration(self):
        _png(self.root / 'x.png', size=(120, 80))
        notices = self._build('![图](x.png)', status='failed', error='boom', duration_ms=42000)
        self.assertIsNotNone(notices)
        content = notices[0]['content']
        self.assertTrue(content.startswith('### ⚠️ proj › 标题\n\n---\n\n错误信息：boom'))
        self.assertIn('错误信息：boom', content)
        self.assertNotIn('任务失败', content)
        self.assertNotIn('42 秒', content)

    def test_to_qq_markdown_keeps_native_syntax(self):
        source = ('## 小节\n\n**粗体** 与 *斜体* 与 ~~删除~~ 与 [链接](https://example.com)\n\n'
                  '| 列一 | 列二 |\n| --- | --- |\n| 值一 | 值二 |\n\n'
                  '- 项目一\n- [x] 已完成\n\n> 引用\n\n```python\nprint("hi")\n```\n\n'
                  '<b>html</b>\n\n![远程](https://example.com/a.png)')
        out = qq_format.to_qq_markdown(source)
        self.assertIn('| 列一 | 列二 |\n| --- | --- |\n| 值一 | 值二 |', out)
        self.assertIn('## 小节', out)
        self.assertIn('**粗体**', out)
        self.assertIn('~~删除~~', out)
        self.assertIn('[链接](https://example.com)', out)
        self.assertIn('- 项目一', out)
        self.assertIn('- ☑ 已完成', out)
        self.assertIn('> 引用', out)
        self.assertIn('```python', out)
        self.assertNotIn('<b>', out)
        self.assertIn('![远程](https://example.com/a.png)', out)


def test_split_interactive_markdown_chunks_and_reopens_code_fence(self):
        content = '### 标题\n\n' + '\n\n'.join(f'第 {i} 段：' + ('内容' * 80) for i in range(6))
        chunks = qq_media.split_markdown_text(content, limit=400)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 400)
        self.assertIn('第 5 段', chunks[-1])
        code = '开头\n\n```python\n' + '\n'.join(f'print({i})' for i in range(80)) + '\n```\n\n结尾'
        chunks = qq_media.split_markdown_text(code, limit=300)
        self.assertGreater(len(chunks), 1)
        for chunk in chunks:
            self.assertLessEqual(len(chunk), 300)
        fenced = [c for c in chunks if 'print(' in c]
        self.assertGreater(len(fenced), 1)
        for chunk in fenced:
            self.assertIn('```python', chunk)
            self.assertEqual(chunk.count('```'), 2)
        self.assertTrue(any('print(79)' in c for c in fenced))


if __name__ == '__main__':
    unittest.main()