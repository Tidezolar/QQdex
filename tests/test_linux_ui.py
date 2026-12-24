"""Navigation contract tests: no filesystem cleanup, QQ or model calls."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'src/codex_desktop_weixin'))
from linux_ui import ConversationUI, save_state, session_state, footer, safe_directory

A, B = 'a'*32, 'b'*32
HOME = str(Path.home())


class Journal:
    def __init__(self):
        self.rows = []
    def append(self, row):
        self.rows.append(copy.deepcopy(row))
    def card(self, scope, data, body):
        self.append({'kind': 'test-card', 'scope': scope, 'data': data})
        return body


class API:
    def __init__(self):
        self.calls = []
        self.active = False
        self.failure = None
        self.catalog = [{'id': A, 'cwd': HOME, 'name': '对话 A'}, {'id': B, 'cwd': HOME, 'name': '对话 B'}]
    def call(self, method, params):
        self.calls.append((method, copy.deepcopy(params)))
        if method == self.failure:
            raise TimeoutError('unknown result')
        if method == 'thread/list':
            return {'data': self.catalog}
        if method == 'thread/turns/list':
            return {'data': [{'id': 'active-turn', 'status': 'inProgress'}] if self.active else []}
        if method == 'thread/start':
            return {'thread': {'id': 'c'*32, 'cwd': params['cwd']}}
        return {}


class UITests(unittest.TestCase):
    def setUp(self):
        self.j, self.api = Journal(), API()
        self.scope = 'owner'
        self.now = 100000
    def send(self, text, quote=None, epoch='boot1'):
        ui = ConversationUI(self.api, self.j, self.scope, epoch=epoch, now=self.now)
        if text.startswith('~'):
            return ui.handle(text[1:], quoted_menu=self.state().get('menu_id', ''))
        return ui.handle(text, quote)
    def state(self):
        return session_state(self.j, self.scope)
    def select(self):
        self.send('~0'); self.send('~1'); self.send('~1'); self.send('~1')
        self.assertEqual(self.state()['thread'], A)
        self.api.calls.clear()

    def test_quoted_number_never_sends_to_other_thread(self):
        self.select()
        menu = self.state()['menu_id']
        ConversationUI(self.api,self.j,self.scope,epoch='boot1',now=self.now).handle('1', B, menu)
        self.assertEqual(self.state()['view'], 'projects')
        self.assertFalse(any(m.startswith('turn/') for m,p in self.api.calls))

    def test_old_menu_is_rejected_and_refreshed(self):
        self.send('~0'); self.send('~1')
        old = self.state()['menu_id']
        self.send('~0'); self.send('~1')
        result = ConversationUI(self.api,self.j,self.scope,epoch='boot1',now=self.now).handle('1', quoted_menu=old)
        self.assertIn('已失效', result)
        self.assertEqual(self.state()['view'], 'projects')

    def test_idle_and_restart_menu_precedes_confirmation(self):
        self.select(); self.now += 7201
        self.send('~1', epoch='boot2')
        self.assertEqual(self.state()['view'], 'projects')
        self.assertEqual(self.state().get('pending', ''), '')
        self.assertFalse(any(m.startswith('turn/') for m,p in self.api.calls))

    def test_symbols_are_literal_and_menu_word_is_global(self):
        self.select()
        for text in ('～0', '~0'):
            ConversationUI(self.api,self.j,self.scope,epoch='boot1',now=self.now).handle(text)
            self.assertEqual(self.api.calls[-1][1]['input'][0]['text'], text)
        self.send('菜单')
        self.assertEqual(self.state()['view'], 'main')

    def test_thread_list_can_create_in_current_project(self):
        self.send('菜单'); self.send('~1')
        result = self.send('~1')
        self.assertIn('10 在当前项目新建对话', result)
        self.api.calls.clear()
        self.send('~10')
        self.assertTrue(self.state()['draft'])
        self.assertEqual(self.state()['project'], HOME)
        self.assertEqual(self.api.calls, [])
        self.send('首个任务')
        self.assertEqual(self.api.calls[0], ('thread/start', {'cwd': HOME}))

    def test_empty_thread_list_also_offers_new_conversation(self):
        self.select(); self.api.catalog = []
        self.send('菜单')
        result = self.send('~2')
        self.assertIn('10 在当前项目新建对话', result)
        self.send('~10')
        self.assertTrue(self.state()['draft'])

    def test_history_pages_text_without_tools_or_mutations(self):
        self.select()
        original = self.api.call
        def call(method, params):
            result = original(method, params)
            if method == 'thread/turns/list':
                result['data'] = [{'id':'t1','status':'completed','items': [
                    {'type':'userMessage','content':[{'type':'text','text':'之前的问题'}]},
                    {'type':'reasoning','text':'不显示推理'},
                    {'type':'commandExecution','output':'不显示工具'},
                    {'type':'agentMessage','text':'之前的答复 ~ 保留'}]}]
            return result
        self.api.call = call
        result = self.send('~6')
        self.assertIn('之前的答复 ~ 保留', result)
        self.assertIn('之前的问题', result)
        self.assertIn('已到最早内容', result)
        self.assertNotIn('不显示', result)
        self.assertIn('已到最早内容', self.send('~7'))
        self.assertIn('已是最新内容', self.send('~8'))
        self.send('~9')
        self.assertEqual(self.state()['view'], 'chat')
        self.assertEqual(self.state()['thread'], A)
        self.assertTrue(all(m == 'thread/turns/list' for m,p in self.api.calls))

    def test_history_twenty_records_per_page_with_full_long_messages(self):
        self.select()
        original = self.api.call
        def call(method, params):
            result = original(method, params)
            if method == 'thread/turns/list':
                result['data'] = [{'id':'t1','status':'completed','items': [
                    {'type':'agentMessage','text':f'记录{i:02d}正文' + ('长' * 1800 if i == 24 else '')}
                    for i in range(25)]}]
            return result
        self.api.call = call
        recent = self.send('~6')
        self.assertIn('本页 20 条', recent)
        self.assertNotIn('记录04正文', recent)
        self.assertLess(recent.index('记录05正文'), recent.index('记录24正文'))
        self.assertIn('长' * 1800, recent)
        earlier = self.send('~7')
        self.assertIn('本页 5 条', earlier)
        self.assertIn('记录00正文', earlier)
        self.assertIn('记录04正文', earlier)
        self.assertNotIn('记录05正文', earlier)
        self.assertIn('已到最早内容', self.send('~7'))
        self.assertIn('记录24正文', self.send('~8'))
        self.assertTrue(all(m == 'thread/turns/list' for m,p in self.api.calls))

    def test_blank_draft_history_does_not_create_thread(self):
        self.select(); self.send('~0'); self.send('~3'); self.send('~1')
        self.api.calls.clear()
        self.assertIn('暂无历史', self.send('~6'))
        self.assertEqual(self.api.calls, [])

    def test_footer_context_and_options_match_each_screen(self):
        base = {'thread': A, 'title':'对话 A', 'project':str(Path.home()/'B'), 'chat_project':str(Path.home()/'A')}
        chat = footer({**base,'view':'chat'})
        self.assertEqual(chat.count('0 主菜单'), 1)
        self.assertNotIn('9 返回', chat)
        self.assertIn('不引用直接聊天', chat)
        main = footer({**base,'view':'main'})
        self.assertNotIn('0 主菜单', main)
        self.assertIn('9 返回聊天', main)
        projects = footer({**base,'view':'projects','items':[], 'page':0})
        self.assertNotIn('7 上一页', projects)
        self.assertNotIn('8 下一页', projects)
        self.assertNotIn('不引用直接聊天', projects)
        threads = footer({**base,'view':'threads','items':[{}]*8,'page':0})
        self.assertIn('项目：B', threads)
        self.assertNotIn('对话 A', threads)
        self.assertEqual(threads.count('10 在当前项目新建对话'), 1)
        self.assertIn('8 下一页', threads)
        self.assertNotIn('7 上一页', threads)
        history = footer({**base,'view':'history','history_page':0,'history_has_more':False})
        self.assertNotIn('7 更早', history)
        self.assertNotIn('8 较新', history)
        confirm = footer({**base,'view':'confirm','pending':''})
        self.assertIn('1 确认进入', confirm)
        self.assertNotIn('进入并发送', confirm)
        self.assertNotIn('9 返回', confirm)
        draft = footer({'view':'chat','draft':True,'title':'新对话','project':HOME})
        self.assertNotIn('4 状态', draft)
        self.assertNotIn('5 暂停', draft)
        self.assertNotIn('6 历史', draft)
        for view in ('chat','main','projects','threads','new','add','name','browse','confirm','history'):
            text = footer({**base,'view':view})
            self.assertNotIn('~', text)
            self.assertNotIn('#', text)
            self.assertEqual(text.count('引用本消息'), 1)

    def test_body_and_footer_do_not_duplicate_menu_actions_or_change_text(self):
        self.select()
        main = self.send('菜单')
        self.assertEqual(main.count('1 项目'), 1)
        threads = self.send('~2')
        self.assertEqual(threads.count('10 在当前项目新建对话'), 1)
        self.assertNotIn('~', threads)
        ui = ConversationUI(self.api,self.j,self.scope,epoch='boot1',now=self.now)
        self.assertIn('原文 ~0 和 ~/项目', ui.reply('原文 ~0 和 ~/项目'))

    def test_project_then_thread_then_direct_chat(self):
        self.select()
        result = self.send('检查代码')
        self.assertIn('已发送', result)
        self.assertEqual(self.api.calls[-1], ('turn/start', {'threadId': A, 'input': [{'type':'text','text':'检查代码'}]}))

    def test_plain_number_is_model_input(self):
        self.select(); self.send('1')
        self.assertEqual(self.api.calls[-1][1]['input'][0]['text'], '1')

    def test_markdown_heading_is_model_input(self):
        self.select(); self.send('# 检查这份说明')
        self.assertEqual(self.api.calls[-1][1]['input'][0]['text'], '# 检查这份说明')

    def test_running_message_steers_exact_turn(self):
        self.select(); self.api.active = True
        self.send('顺便检查手机端')
        self.assertEqual(self.api.calls[-1][0], 'turn/steer')
        self.assertEqual(self.api.calls[-1][1]['expectedTurnId'], 'active-turn')

    def test_quote_is_one_off_and_preserves_selection(self):
        self.select(); self.send('再检查一下', B)
        self.assertEqual(self.api.calls[-1][1]['threadId'], B)
        self.assertEqual(self.state()['thread'], A)
        self.send('继续 A')
        self.assertEqual(self.api.calls[-1][1]['threadId'], A)

    def test_unknown_command_never_reaches_model(self):
        self.select(); self.send('~123')
        self.assertEqual(self.api.calls, [])

    def test_menu_text_is_never_dispatched(self):
        self.select(); self.send('~0'); self.api.calls.clear()
        result = self.send('先检查代码')
        self.assertIn('文字未发送', result)
        self.assertEqual(self.api.calls, [])

    def test_list_text_is_never_dispatched(self):
        self.select(); self.send('~0'); self.send('~1'); self.api.calls.clear()
        self.send('先检查代码')
        self.assertEqual(self.api.calls, [])

    def test_return_to_chat_does_not_send_task(self):
        self.select(); self.send('~0'); self.send('~9')
        self.assertEqual(self.state()['view'], 'chat')
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_idle_confirmation_shows_original_then_sends_once(self):
        self.select(); self.now += 7201
        result = self.send('继续昨天的任务')
        self.assertIn('继续昨天的任务', result)
        self.assertEqual(self.api.calls, [])
        self.send('~1')
        self.assertEqual(self.api.calls[-1][1]['input'][0]['text'], '继续昨天的任务')
        self.assertEqual(self.state()['pending'], '')

    def test_gateway_restart_requires_confirmation(self):
        self.select()
        result = self.send('继续', epoch='boot2')
        self.assertIn('请确认', result)
        self.assertEqual(self.api.calls, [])

    def test_restart_confirmation_guards_sending_not_navigation(self):
        self.select(); self.send('~0', epoch='boot2')
        result = self.send('~9', epoch='boot2')
        self.assertEqual(self.state()['view'], 'chat')
        self.assertNotIn('请确认', result)
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_enter_only_discards_pending_without_sending(self):
        self.select(); self.now += 7201
        self.send('pending'); self.send('~2')
        self.assertEqual(self.state()['view'], 'chat')
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_confirmation_consumed_before_uncertain_send(self):
        self.select(); self.now += 7201
        self.send('pending'); self.api.failure = 'turn/start'
        with self.assertRaises(TimeoutError):
            self.send('~1')
        self.assertEqual(self.state()['pending'], '')
        self.api.failure = None; self.api.calls.clear(); self.send('~1')
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_new_dialogue_starts_blank_then_auto_title(self):
        self.select(); self.send('~0'); self.send('~3'); self.send('~1')
        self.assertTrue(self.state()['draft'])
        self.assertIsNone(self.state()['thread'])
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))
        self.send('检查登录页面')
        self.assertIn(('thread/name/set', {'threadId': 'c'*32, 'name':'检查登录页面'}), self.api.calls)

    def test_title_failure_does_not_repeat_task(self):
        self.select(); self.send('~0'); self.send('~3'); self.send('~1')
        self.api.failure = 'thread/name/set'
        result = self.send('检查登录页面')
        self.assertIn('标题设置未确认', result)
        self.assertEqual(sum(m=='turn/start' for m,p in self.api.calls),1)

    def test_first_draft_submission_uses_one_connection_without_read_or_resume(self):
        self.select(); self.send('~0'); self.send('~3'); self.send('~1')
        self.api.calls.clear()
        self.send('第一条任务')
        self.assertEqual([m for m,p in self.api.calls], ['thread/start','turn/start','thread/name/set'])

    def test_draft_survives_restart_without_creating_thread(self):
        self.select(); self.send('~0'); self.send('~3'); self.send('~1')
        self.api.calls.clear()
        self.assertIn('请确认', self.send('第一条任务', epoch='boot2'))
        self.assertEqual(self.api.calls, [])
        self.send('~1',epoch='boot2')
        self.assertEqual(self.api.calls[0][0], 'thread/start')

    def test_browser_text_does_not_dispatch(self):
        self.select(); self.send('~0'); self.send('~3'); self.send('~2'); self.send('~2')
        self.api.calls.clear()
        self.assertIn('文字未发送', self.send('检查代码'))
        self.assertEqual(self.api.calls, [])

    def test_browser_can_confirm_current_directory(self):
        self.select(); self.send('~0'); self.send('~3'); self.send('~2'); self.send('~2')
        self.send('~6')
        self.assertTrue(any(x.get('kind')=='project' and x['path']==HOME for x in self.j.rows))
        self.assertEqual(self.state()['view'], 'threads')

    def test_explicit_reselection_after_restart_does_not_replay_old_pending(self):
        self.select(); self.send('old pending',epoch='boot2')
        self.send('~0',epoch='boot2');self.send('~2',epoch='boot2');self.send('~2',epoch='boot2')
        self.assertEqual(self.state()['thread'],B)
        self.assertEqual(self.state()['pending'],'')
        self.assertFalse(any(m=='turn/start' for m,p in self.api.calls))

    def test_scope_state_is_isolated(self):
        self.select()
        self.assertIsNone(session_state(self.j, 'other')['thread'])

    def test_menu_and_reply_have_current_context(self):
        self.select()
        result = self.send('~0')
        self.assertIn('对话 A', result)
        self.assertNotIn('0 主菜单', result)
        self.assertIn('1 项目', result)

    def test_new_project_name_rejects_escape_and_existing_path(self):
        ui = ConversationUI(self.api,self.j,self.scope,epoch='boot1')
        for name in ('../outside','a/b','a\\b','.hidden','..','bad\nname'):
            self.assertIn('请输入单个', ui.create_project(name))
        with patch.object(Path, 'exists', return_value=True):
            self.assertIn('目录已存在', ui.create_project('existing'))

    def test_new_directory_is_under_home(self):
        ui = ConversationUI(self.api,self.j,self.scope,epoch='boot1')
        with patch.object(Path, 'exists', return_value=False), patch.object(Path, 'is_symlink', return_value=False), patch.object(Path, 'mkdir') as mkdir, patch.object(ui, 'register', return_value='registered') as register:
            self.assertEqual(ui.create_project('项目测试'), 'registered')
            register.assert_called_once_with(Path.home()/'项目测试')
            mkdir.assert_called_once_with(mode=0o700)

    def test_outside_directory_rejected(self):
        outside = Path.home().anchor
        with self.assertRaises(PermissionError):
            safe_directory(outside)

    def test_list_pagination_does_not_lose_threads(self):
        self.api.catalog = [{'id':f'{i:032d}','cwd':HOME,'name':str(i)} for i in range(14)]
        self.send('~0'); self.send('~1'); self.send('~1'); self.send('~8'); self.send('~1')
        self.assertEqual(self.state()['thread'], f'{6:032d}')

    def test_unknown_active_turn_never_falls_back_to_start(self):
        self.select()
        for row in self.api.catalog:
            row['status'] = {'type': 'active'}
        self.api.calls.clear()
        result = self.send('补充')
        self.assertIn('未发送', result)
        self.assertEqual([m for m,p in self.api.calls], ['thread/list', 'thread/turns/list'])
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_quoted_six_views_history_of_quoted_thread(self):
        self.select()
        result = ConversationUI(self.api, self.j, self.scope, epoch='boot1', now=self.now).handle('6', B, self.state().get('menu_id', ''))
        self.assertIn('当前对话历史', result)
        self.assertEqual(self.state()['thread'], B)
        self.assertEqual(self.state()['view'], 'history')
        self.assertIn('thread/turns/list', [m for m,p in self.api.calls])
        self.assertFalse(any(m.startswith('turn/') for m,p in self.api.calls))

    def test_quoted_six_from_notification_card_without_current_menu(self):
        self.select()
        result = ConversationUI(self.api, self.j, self.scope, epoch='boot1', now=self.now).handle('6', B, '')
        self.assertIn('当前对话历史', result)
        self.assertEqual(self.state()['thread'], B)
        self.assertEqual(self.state()['view'], 'history')

    def test_history_formats_markdown_for_qq(self):
        self.select()
        original = self.api.call
        def call(method, params):
            result = original(method, params)
            if method == 'thread/turns/list':
                result['data'] = [{'id':'t1','status':'completed','items': [
                    {'type':'agentMessage','text':'## 结果\n\n**重点** 内容\n\n- 一项\n'}]}]
            return result
        self.api.call = call
        text = self.send('~6')
        self.assertIn('### 🕘 当前对话历史', text)
        self.assertIn('## 结果', text)
        self.assertIn('**重点** 内容', text)
        self.assertIn('- 一项', text)
        self.assertNotIn('▍结果', text)

    def test_bare_numbers_navigate_menus_without_quote(self):
        self.send('菜单')
        self.assertEqual(self.state()['view'], 'main')
        self.send('1'); self.assertEqual(self.state()['view'], 'projects')
        self.send('1'); self.assertEqual(self.state()['view'], 'threads')
        self.send('1'); self.assertEqual(self.state()['view'], 'chat')
        self.assertEqual(self.state()['thread'], A)
        self.assertFalse(any(m.startswith('turn/') for m,p in self.api.calls))

    def test_bare_one_confirms_pending_task_in_confirm_view(self):
        self.select(); self.now += 7201
        self.send('继续昨天的任务')
        self.assertEqual(self.state()['view'], 'confirm')
        self.send('1')
        self.assertEqual(self.api.calls[-1][1]['input'][0]['text'], '继续昨天的任务')
        self.assertEqual(self.state()['view'], 'chat')

    def test_slash_commands_and_plain_slash_text(self):
        self.select()
        self.assertIn('Codex QQ 控制帮助', self.send('/help'))
        self.assertIn('空闲', self.send('/状态'))
        self.send('/菜单'); self.assertEqual(self.state()['view'], 'main')
        self.assertIn('最近对话', self.send('/最近'))
        self.assertEqual(self.state()['view'], 'recent')
        self.send('1'); self.assertEqual(self.state()['view'], 'chat')
        self.select()
        self.send('/home/example/x 看一下')
        self.assertEqual(self.api.calls[-1][1]['input'][0]['text'], '/home/example/x 看一下')

    def test_status_reports_running_turn(self):
        self.select(); self.api.active = True
        self.assertIn('运行中', self.send('/状态'))

    def test_recent_lists_all_projects_newest_first(self):
        from unittest.mock import patch
        self.api.catalog = [
            {'id': A, 'cwd': '/proj/old', 'name': '老对话', 'updatedAt': 100, 'recencyAt': 100},
            {'id': B, 'cwd': '/proj/new', 'name': '新对话', 'updatedAt': 500, 'recencyAt': 500},
            {'id': A, 'cwd': '/proj/old', 'name': '老对话', 'updatedAt': 50, 'recencyAt': 50},
        ]
        with patch('linux_ui.safe_directory', side_effect=lambda value, home=None: Path(value)):
            text = self.send('/最近')
        self.assertIn('最近对话（跨项目）', text)
        self.assertIn('1. [new] 新对话', text)
        self.assertLess(text.index('新对话'), text.index('老对话'))

    def test_legacy_confirm_state_is_cleared_and_bare_six_shows_history(self):
        self.select()
        save_state(self.j, self.scope, {'view': 'confirm', 'pending': '全仓回归是什么', 'needs_confirm': True,
                                        'thread': A, 'project': HOME, 'chat_project': HOME, 'title': '对话 A',
                                        'epoch': 'boot1', 'last_seen': self.now, 'menu_id': 'old-menu'})
        self.api.calls.clear()
        result = self.send('6')
        self.assertIn('当前对话历史', result)
        self.assertNotIn('请确认', result)
        self.assertEqual(self.state()['view'], 'history')
        self.assertEqual(self.state()['pending'], '')
        self.assertNotIn('needs_confirm', self.state())
        self.assertFalse(any(m.startswith('turn/') for m,p in self.api.calls))

    def test_confirm_view_cancel_and_history_choices(self):
        self.select(); self.now += 7201
        self.assertIn('请确认', self.send('待发送内容'))
        self.send('0')
        self.assertEqual(self.state()['view'], 'main')
        self.assertEqual(self.state()['pending'], '')
        self.assertIsNone(self.state().get('confirm_at'))
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))
        # A fresh confirmation can jump straight to the thread history with 6.
        self.send('~9')
        self.assertEqual(self.state()['view'], 'chat')
        self.now += 7201
        self.send('再试一次')
        self.assertEqual(self.state()['view'], 'confirm')
        result = self.send('6')
        self.assertIn('当前对话历史', result)
        self.assertEqual(self.state()['view'], 'history')
        self.assertEqual(self.state()['pending'], '')
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_confirm_dialog_expires_instead_of_blocking_forever(self):
        self.select(); self.now += 7201
        self.send('待发送内容')
        self.assertEqual(self.state()['view'], 'confirm')
        self.now += 601  # past CONFIRM_TTL
        result = self.send('6')
        self.assertNotIn('请确认', result)
        self.assertIn('当前对话历史', result)
        self.assertEqual(self.state()['pending'], '')
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_non_chat_views_never_trigger_confirmation_on_text(self):
        self.select(); self.send('菜单'); self.now += 7201
        result = self.send('随便说点什么')
        self.assertEqual(self.state()['view'], 'main')
        self.assertNotIn('请确认', result)
        self.assertIn('文字未发送', result)
        self.assertEqual(self.api.calls, [])
        self.select(); self.send('~6'); self.now += 7201
        self.api.calls.clear()
        result = self.send('随便')
        self.assertIn('历史浏览中', result)
        self.assertEqual(self.state()['view'], 'history')
        self.assertEqual(self.api.calls, [])

    def test_quoted_six_on_same_thread_views_history_not_stale_menu(self):
        self.select()
        result = ConversationUI(self.api, self.j, self.scope, epoch='boot1', now=self.now).handle('6', A, 'outdated-menu')
        self.assertIn('当前对话历史', result)
        self.assertNotIn('失效', result)
        self.assertEqual(self.state()['view'], 'history')
        self.assertEqual(self.state()['thread'], A)
        self.assertFalse(any(m.startswith('turn/') for m,p in self.api.calls))

    def test_history_page_edges_and_plain_text_do_not_refetch(self):
        self.select(); self.send('~6')
        self.api.calls.clear()
        self.assertIn('已到最早内容', self.send('~7'))
        self.assertEqual(self.api.calls, [])
        self.assertIn('已是最新内容', self.send('~8'))
        self.assertEqual(self.api.calls, [])

    def test_footer_matches_working_choices(self):
        base = {'thread': A, 'title': '对话 A', 'pending': '原文', 'view': 'confirm'}
        text = footer(base)
        self.assertIn('1 进入并发送', text)
        self.assertIn('2 仅进入，不发送', text)
        self.assertIn('6 看历史', text)
        self.assertIn('0 主菜单', text)
        chat = footer({**base, 'view': 'chat', 'pending': ''})
        self.assertIn('引用本消息回数字', chat)
        self.assertNotIn('直接回复数字操作', chat)

    def test_loaded_idle_thread_skips_resume(self):
        self.select()
        for row in self.api.catalog:
            row['status'] = {'type': 'idle'}
        self.api.calls.clear()
        self.send('继续')
        self.assertEqual([m for m,p in self.api.calls], ['thread/list', 'thread/turns/list', 'turn/start'])

    def test_unloaded_thread_resumes_before_turn_start(self):
        self.select()
        for row in self.api.catalog:
            row['status'] = {'type': 'notLoaded'}
        self.api.calls.clear()
        self.send('继续')
        self.assertEqual([m for m,p in self.api.calls],
                         ['thread/list', 'thread/turns/list', 'thread/resume', 'turn/start'])

    def test_missing_thread_replies_friendly_instead_of_raising(self):
        self.select()
        self.api.catalog = []
        result = self.send('继续')
        self.assertIn('未找到该对话', result)
        self.assertFalse(any(m == 'turn/start' for m,p in self.api.calls))

    def test_missing_project_directory_returns_to_projects(self):
        self.select()
        self.state_update({'project': str(Path.home() / 'gone-project')})
        original = self.api.call
        def call(method, params):
            if method == 'thread/list' and params.get('cwd'):
                from linux_ui import safe_directory
                safe_directory(params['cwd'], Path.home())  # raises: directory gone
            return original(method, params)
        self.api.call = call
        result = self.send('~2')
        self.assertIn('项目列表', result)

    def state_update(self, patch):
        ui = ConversationUI(self.api, self.j, self.scope, epoch='boot1', now=self.now)
        ui.state.update(patch)
        ui.persist()


if __name__ == '__main__':
    unittest.main()
