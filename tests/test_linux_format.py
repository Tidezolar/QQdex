"""QQ 纯文本排版（qq_format）的单元测试：不访问网络、QQ 或模型。"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src/codex_desktop_weixin'))
import qq_format
from qq_format import clip, compose_notice, to_qq


class ToQQTests(unittest.TestCase):
    def test_headings_and_inline_markup(self):
        text = ('# 总标题\n\n## 一、背景\n\n### 1. 细节\n\n'
                '这是 **重点** 和 *斜体* 以及 ~~删除~~ 和 `code_x` 与 __加粗__。\n')
        out = to_qq(text)
        self.assertIn('【总标题】', out)
        self.assertIn('▍一、背景', out)
        self.assertIn('▎1. 细节', out)
        self.assertIn('这是 重点 和 斜体 以及 删除 和 code_x 与 加粗。', out)
        for marker in ('**', '##', '~~', '`', '__'):
            self.assertNotIn(marker, out)

    def test_code_block_is_preserved_without_fences(self):
        text = '说明\n\n```python\nx = {"a": 1}\n# keep_me 和 **不处理**\nprint(f"{x}")\n```\n\n结束'
        out = to_qq(text)
        self.assertIn('x = {"a": 1}', out)
        self.assertIn('# keep_me 和 **不处理**', out)
        self.assertNotIn('```', out)
        self.assertTrue(out.endswith('结束'))

    def test_unclosed_fence_still_strips_marker(self):
        out = to_qq('看代码：\n```bash\nls -la\n')
        self.assertNotIn('```', out)
        self.assertIn('ls -la', out)

    def test_inline_code_wins_over_emphasis(self):
        out = to_qq('请执行 `git show **x**` 查看')
        self.assertIn('git show **x**', out)

    def test_links_and_images(self):
        out = to_qq('见 [说明](https://example.com/doc) 和 ![示意](a.png) 以及 <https://a.b/c>')
        self.assertIn('说明 (https://example.com/doc)', out)
        self.assertIn('[图片：示意]', out)
        self.assertIn('https://a.b/c', out)
        self.assertNotIn('](', out)
        self.assertEqual(to_qq('[https://x.y](https://x.y)'), 'https://x.y')

    def test_table_becomes_label_rows(self):
        text = ('| 方案 | 耗时 | 说明 |\n| --- | :---: | ---: |\n'
                '| A | 1s | 好用 |\n| B | 2s | 较慢 |\n')
        out = to_qq(text)
        self.assertIn('▸ 方案：A ｜ 耗时：1s ｜ 说明：好用', out)
        self.assertIn('▸ 方案：B ｜ 耗时：2s ｜ 说明：较慢', out)
        self.assertNotIn('|', out)
        self.assertNotIn('---', out)

    def test_lists_quotes_and_rules(self):
        text = ('- 第一项\n  - 子项\n* 第二项\n1. 步骤一\n2) 步骤二\n'
                '- [ ] 待办\n- [x] 完成\n\n> 引用 **重点**\n\n---\n')
        out = to_qq(text)
        self.assertIn('• 第一项', out)
        self.assertIn('  • 子项', out)
        self.assertIn('1. 步骤一', out)
        self.assertIn('2. 步骤二', out)
        self.assertIn('☐ 待办', out)
        self.assertIn('☑ 完成', out)
        self.assertIn('│ 引用 重点', out)
        self.assertIn(qq_format.HR_TEXT, out)

    def test_html_and_escapes(self):
        out = to_qq('第一行<br>第二行 <b>粗</b> 与 \\*星号\\*')
        self.assertIn('第一行\n第二行 粗 与 *星号*', out)

    def test_snake_case_underscores_survive(self):
        out = to_qq('调用 fetch_data_rows 然后 _斜体_ 结束')
        self.assertIn('fetch_data_rows', out)
        self.assertIn('斜体', out)
        self.assertNotIn('_斜体_', out)

    def test_blank_lines_collapsed(self):
        out = to_qq('a\n\n\n\n\nb')
        self.assertEqual(out, 'a\n\nb')

    def test_non_string_input(self):
        self.assertEqual(to_qq(None), '')
        self.assertEqual(to_qq(''), '')


class ClipTests(unittest.TestCase):
    def test_short_text_unchanged(self):
        self.assertEqual(clip('短文本', 100), '短文本')

    def test_prefers_line_boundary(self):
        text = '第一行内容\n第二行内容\n第三行非常长的内容' * 3
        out = clip(text, 30)
        self.assertLessEqual(len(out), 30)
        self.assertFalse(out.endswith('非常长'))
        self.assertIn('\n', out)

    def test_sentence_boundary(self):
        text = '这是一个句子。这里还有第二句。第三句比较长一些。最后一句'
        out = clip(text, 20)
        self.assertLessEqual(len(out), 20)
        self.assertTrue(out.endswith('。'))

    def test_hard_cut_has_ellipsis(self):
        out = clip('abcdefghij', 5)
        self.assertEqual(out, 'abcde…')


class ComposeNoticeTests(unittest.TestCase):
    def test_basic_layout(self):
        text = compose_notice(status='completed', project='proj', title='修复登录', answer='## 结果\n\n**已修复**，测试通过。', duration_ms=65000)
        self.assertTrue(text.startswith('▍proj › 修复登录'))
        self.assertNotIn('任务完成', text)
        self.assertNotIn('1 分 05 秒', text)
        self.assertIn('▍结果', text)
        self.assertIn('已修复，测试通过。', text)
        self.assertNotIn('**', text)
        self.assertTrue(text.endswith(qq_format.FOOTER_NOTICE))

    def test_status_tags(self):
        failed = compose_notice(status='failed', project='proj', title='构建', answer='x')
        interrupted = compose_notice(status='interrupted', project='proj', title='构建', answer='x')
        self.assertTrue(failed.startswith('⚠️ proj › 构建'))
        self.assertTrue(interrupted.startswith('⏸️ proj › 构建'))
        self.assertNotIn('任务失败', failed)
        self.assertNotIn('任务已中断', interrupted)
        self.assertEqual(qq_format.notice_head(status='completed', project='p', title='t', duration_ms=9000), 'p › t')
        self.assertEqual(qq_format.notice_head(status='completed'), 'Codex')
        self.assertEqual(qq_format.notice_head(status='failed'), '⚠️ Codex')
        self.assertEqual(qq_format.notice_head(status='interrupted'), '⏸️ Codex')

    def test_empty_answer_and_error(self):
        out = compose_notice(status='completed', answer='')
        self.assertIn('没有文字回复', out)
        out = compose_notice(status='failed', answer='', error={'message': 'boom'})
        self.assertIn('错误信息：', out)
        self.assertIn('boom', out)

    def test_long_answer_fits_single_qq_message(self):
        answer = '## 标题\n\n' + ('这是一段很长的回答内容，' * 400)
        body = compose_notice(status='completed', project='p', title='t', answer=answer, duration_ms=1000)
        self.assertLessEqual(len(body) + len('\n引用标识：') + 32, qq_format.QQ_MESSAGE_LIMIT)
        self.assertIn('已截断，共', body)
        self.assertIn('回 6 查看历史记录', body)
        self.assertIn(qq_format.FOOTER_NOTICE, body)

    def test_short_answer_never_truncated(self):
        body = compose_notice(status='completed', answer='短回答')
        self.assertNotIn('已截断', body)


if __name__ == '__main__':
    unittest.main()