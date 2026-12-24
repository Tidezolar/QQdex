"""QQ navigation and persistent conversation selection, independent of transport.

Only authenticated quoted numeric choices navigate. Normal text never dispatches while a menu is
open. All durable state uses the adapter's existing append-only journal.
"""
from __future__ import annotations

import copy
import datetime
import os
from pathlib import Path
import re
import secrets
import time

from qq_format import to_qq

IDLE_SECONDS = 2 * 60 * 60
HISTORY_PAGE_SIZE = 20
COMMAND = re.compile(r'~[0-9]+')


def session_state(journal, scope):
    for row in reversed(journal.rows):
        if row.get('kind') == 'ui-state' and row.get('scope') == scope:
            return copy.deepcopy(row['state'])
    return {'view': 'main', 'project': None, 'thread': None}


def save_state(journal, scope, state):
    journal.append({'kind': 'ui-state', 'scope': scope, 'state': copy.deepcopy(state)})


def safe_directory(value, home=None):
    home = Path(home or Path.home()).resolve()
    path = Path(value).resolve(strict=True)
    if not path.is_relative_to(home) or not path.is_dir():
        raise PermissionError('directory outside user home')
    if hasattr(os, 'getuid') and path.stat().st_uid != os.getuid():
        raise PermissionError('directory owner mismatch')
    return path


def footer(state):
    view = state.get('view', 'main')
    has_chat = bool(state.get('thread') or state.get('draft'))
    chat_path = state.get('chat_project') or state.get('project')
    project = Path(chat_path).name if chat_path else '未选项目'
    title = state.get('title') or '未选对话'
    context = f'当前对话：{project} › {title}' if has_chat else '当前未选对话'
    if view == 'threads' and state.get('project'):
        context = f'项目：{Path(state["project"]).name}（选择对话）'
    elif view == 'projects':
        context = '项目列表（选择后进入对话列表）'
    options = []
    if view in ('chat', 'main'):
        options = ['1 项目', '2 对话', '3 新建']
        if state.get('thread'):
            options += ['4 状态', '5 暂停', '6 历史']
    elif view == 'new':
        options = ['1 新建对话', '2 添加项目']
    elif view == 'add':
        options = ['1 新建文件夹', '2 选择已有目录']
    elif view == 'confirm':
        options = ['1 进入并发送', '2 仅进入，不发送'] if state.get('pending') else ['1 确认进入']
    elif view in ('projects', 'threads'):
        count = len(state.get('items', []))
        page = state.get('page', 0)
        if view == 'threads':
            options.append('10 在当前项目新建对话')
        if page > 0:
            options.append('7 上一页')
        if (page + 1) * 6 < count:
            options.append('8 下一页')
    elif view == 'browse':
        options = ['6 添加当前目录', '7 上级目录']
        if len(state.get('directories', [])) > 5:
            options.append('8 切换页')
    elif view == 'history':
        page = state.get('history_page', 0)
        if page + 1 < state.get('history_pages', 1):
            options.append('7 更早内容')
        if page > 0:
            options.append('8 较新内容')
    if view != 'main':
        options.append('0 主菜单')
    if has_chat and view not in ('chat', 'confirm'):
        options.append('9 返回聊天')
    hints = ['引用本消息，回复数字操作；发“菜单”打开主菜单。']
    if view == 'chat':
        hints.append('不引用直接聊天（含数字）；运行中发送即补充要求。')
    elif view == 'name':
        hints.append('直接输入项目名；不会发送给 Codex。')
    elif view not in ('confirm', 'main'):
        hints.append('此页普通文字不会发送给 Codex。')
    return '\n\n📍 ' + context + '\n' + ' · '.join(options) + '\n' + '\n'.join(hints)


class ConversationUI:
    def __init__(self, api, journal, scope, *, epoch, now=None, home=None):
        self.api, self.journal, self.scope = api, journal, scope
        self.epoch = str(epoch)
        self.now = time.time() if now is None else now
        self.home = Path(home or Path.home()).resolve()
        self.state = session_state(journal, scope)

    def persist(self):
        self.state['last_seen'] = self.now
        self.state['epoch'] = self.epoch
        save_state(self.journal, self.scope, self.state)

    def reply(self, body, thread=None):
        self.state['menu_id'] = secrets.token_hex(16)
        body += footer(self.state)
        target = thread or (self.state.get('thread') if self.state.get('view') == 'chat' else None)
        return self.journal.card(self.scope, {'thread': target, 'menu_id': self.state['menu_id']}, body)

    def handle(self, text, quoted_thread=None, quoted_menu=None):
        text = text.strip()
        if text == '菜单':
            return self._handle('~0')
        if quoted_menu is not None and re.fullmatch(r'[0-9]+', text):
            if text == '6' and quoted_thread and quoted_thread != self.state.get('thread'):
                # 引用任意对话的卡片（如完成通知）回复 6：查看那个对话的历史。
                try:
                    return self.open_history(quoted_thread)
                finally:
                    self.persist()
            if not quoted_menu or quoted_menu != self.state.get('menu_id'):
                try:
                    view = self.state.get('view')
                    if view == 'projects':
                        return '旧列表已失效，未执行。\n' + self.projects()
                    if view == 'threads':
                        return '旧列表已失效，未执行。\n' + self.threads()
                    if view == 'history':
                        return '旧菜单已失效，未执行。\n' + self.history()
                    if view == 'browse':
                        return '旧列表已失效，未执行。\n' + self.browser(self.state['directory'])
                    return self.reply('旧菜单已失效，未执行。请引用本消息重新选择。')
                finally:
                    self.persist()
            if self.state.get('view') == 'chat' and text not in ('0', '9'):
                self.state['view'] = 'main'
            return self._handle('~' + text)
        # Symbols no longer act as commands; plain numbers remain model input.
        return self._handle(text, quoted_thread, literal=True)

    def _handle(self, text, quoted_thread=None, literal=False):
        text = text.strip()
        if literal and COMMAND.fullmatch(text):
            try:
                if quoted_thread:
                    return self.send(quoted_thread, text, temporary=True)
                expired = (self.state.get('epoch') != self.epoch or
                           self.now - self.state.get('last_seen', 0) > IDLE_SECONDS)
                if (expired or self.state.get('needs_confirm')) and (self.state.get('thread') or self.state.get('draft')):
                    self.state['pending'] = text
                    return self.confirm('')
                if self.state.get('view') == 'chat':
                    return self.send(self.state.get('thread'), text)
                return self.reply('文字未发送，请引用提示回复数字，或发“菜单”。')
            finally:
                self.persist()
        expired = (self.state.get('epoch') != self.epoch or
                   self.now - self.state.get('last_seen', 0) > IDLE_SECONDS)
        if expired and (self.state.get('thread') or self.state.get('draft')):
            self.state['needs_confirm'] = True
        try:
            # A scoped explicit quote is a one-message target, never a selection.
            if quoted_thread and not COMMAND.fullmatch(text):
                return self.send(quoted_thread, text, temporary=True)
            if not literal and text == '~0':
                self.state['view'] = 'main'
                self.state['pending'] = ''
                return self.reply('主菜单')
            if text == '~9':
                if self.state.get('thread') or self.state.get('draft'):
                    if expired or self.state.get('needs_confirm'):
                        return self.confirm('')
                    if self.state.get('thread'):
                        thread = self.read_thread(self.state['thread'])
                        self.state['project'] = thread['cwd']
                    elif self.state.get('chat_project'):
                        self.state['project'] = str(safe_directory(self.state['chat_project'], self.home))
                    self.state['view'] = 'chat'
                    self.state['pending'] = ''
                    return self.reply('已返回当前对话。')
                return self.reply('尚未选定对话，请先发“菜单”选择项目。')
            if expired and (self.state.get('thread') or self.state.get('draft')):
                self.state['needs_confirm'] = True
            if (expired or self.state.get('needs_confirm')) and literal and not quoted_thread:
                return self.confirm(text)
            if self.state.get('view') == 'confirm':
                return self.confirm(text)
            view = self.state.get('view', 'main')
            if view == 'chat':
                if COMMAND.fullmatch(text):
                    return self.reply('请按下方提示选择操作。')
                return self.send(self.state.get('thread'), text)
            if view == 'main':
                return self.main_menu(text)
            if view == 'new':
                if text == '~1':
                    return self.create_thread()
                if text == '~2':
                    self.state['view'] = 'add'
                    return self.reply('添加项目')
            elif view == 'add':
                if text == '~1':
                    self.state['view'] = 'name'
                    return self.reply(f'请输入项目名，文件夹将创建在 {self.home}/ 下。')
                if text == '~2':
                    return self.browser(self.home)
            elif view == 'name':
                if not COMMAND.fullmatch(text):
                    return self.create_project(text)
            elif view == 'history':
                page = self.state.get('history_page', 0)
                if text == '~7':
                    page += 1
                elif text == '~8':
                    page = max(0, page - 1)
                return self.history(page)
            elif view == 'browse':
                return self.choose_directory(text)
            elif view in ('projects', 'threads'):
                return self.choose(text)
            return self.reply('当前仍在菜单选择中，文字未发送。请按下方提示操作。')
        finally:
            self.persist()

    def confirm(self, text):
        self.state['view'] = 'confirm'
        self.state['needs_confirm'] = True
        if text in ('~1', '~2'):
            pending = self.state.get('pending', '')
            self.state.update(view='chat', needs_confirm=False, pending='')
            # Persist consumed confirmation before a possibly ambiguous mutation.
            self.persist()
            if text == '~1' and pending:
                return self.send(self.state.get('thread'), pending)
            return self.reply('已进入上次对话。请直接发送任务。')
        if text and not COMMAND.fullmatch(text):
            self.state['pending'] = text
        pending = self.state.get('pending', '')
        original = '\n待发送原文：\n' + pending if pending else '\n暂无待发送任务。'
        return self.reply('请确认进入上次对话：\n'+(self.state.get('title') or self.state.get('thread') or '空白对话')+original)

    def main_menu(self, text):
        if text == '~6':
            return self.history()
        if text in ('~1', '项目'):
            return self.projects()
        if text in ('~2', '对话'):
            return self.threads()
        if text == '~3':
            self.state['view'] = 'new'
            return self.reply('新建')
        if text in ('~4', '~5'):
            if not self.state.get('thread'):
                return self.reply('请先选择项目和对话。')
            return self.send(self.state['thread'], '', action='pause' if text == '~5' else 'status')
        return self.reply('文字未发送。请先选择项目和对话。')

    def open_history(self, tid):
        """View another conversation's history without sending anything to it."""
        if not re.fullmatch(r'[a-zA-Z0-9_-]{20,100}', tid or ''):
            return self.reply('对话编号格式不正确，未查看历史。')
        thread = self.read_thread(tid)
        cwd = thread.get('cwd') or ''
        self.state.update(thread=tid, project=cwd, chat_project=cwd,
                          title=thread.get('name') or self.state.get('title') or '未命名对话',
                          draft=False, needs_confirm=False, pending='')
        return self.history(0, thread)

    def history(self, page=0, thread=None):
        tid = self.state.get('thread')
        if not tid:
            return self.reply('当前对话暂无历史。请先选择对话，或给空白对话发送第一条任务。')
        if thread is None:
            thread = self.read_thread(tid)
        turns = thread.get('turns', [])
        if self.state.get('view') != 'history':
            self.state['history_turns'] = len(turns)
        # Freeze the turn boundary for paging; do not copy transcript into state.
        messages = []
        for turn in turns[:self.state.get('history_turns', len(turns))]:
            for item in turn.get('items', []):
                kind = item.get('type')
                if kind == 'userMessage':
                    text = '\n'.join(x.get('text', '') for x in item.get('content', []) if x.get('type') == 'text')
                    role = '你'
                elif kind == 'agentMessage':
                    text = item.get('text', '')
                    role = 'Codex'
                else:
                    continue
                if text.strip():
                    label = role
                    stamp = item.get('startedAtMs')
                    if isinstance(stamp, (int, float)):
                        label += ' ' + datetime.datetime.fromtimestamp(stamp / 1000).strftime('%m-%d %H:%M')
                    messages.append(label + '：\n' + to_qq(text).strip())
        pages = max(1, (len(messages) + HISTORY_PAGE_SIZE - 1) // HISTORY_PAGE_SIZE)
        page = min(max(0, page), pages - 1)
        self.state.update(view='history', history_page=page, history_pages=pages)
        end = max(0, len(messages) - page * HISTORY_PAGE_SIZE)
        start = max(0, end - HISTORY_PAGE_SIZE)
        body = f'当前对话历史（第 {page+1}/{pages} 页，每页 20 条，本页 {end-start} 条）\n'
        body += '\n\n'.join(f'[{i+1}] {messages[i]}' for i in range(start, end)) if messages else '暂无可显示的文字消息。'
        if page == pages - 1:
            body += '\n已到最早内容。'
        return self.reply(body)

    def rows(self, **params):
        result, cursor, seen_cursors = [], None, set()
        for _ in range(20):
            request = {'limit': 100, 'sourceKinds': [], **params}
            if cursor:
                request['cursor'] = cursor
            page = self.api.call('thread/list', request)
            result.extend(page['data'])
            cursor = page.get('nextCursor')
            if not cursor or cursor in seen_cursors:
                return result
            seen_cursors.add(cursor)
        raise RuntimeError('thread catalog exceeds navigation bound')

    def projects(self):
        paths = {x['path'] for x in self.journal.rows if x.get('kind') == 'project'}
        paths.update(x.get('cwd') for x in self.rows() if x.get('cwd'))
        items = []
        for value in sorted(paths):
            try:
                path = safe_directory(value, self.home)
            except (OSError, PermissionError):
                continue
            if str(path) not in {x['path'] for x in items}:
                items.append({'path': str(path), 'title': path.name})
        self.state.update(view='projects', items=items, page=0)
        return self.listing('选择项目')

    def threads(self):
        if not self.state.get('project'):
            return self.projects()
        project = safe_directory(self.state['project'], self.home)
        items, seen = [], set()
        for row in self.rows(cwd=str(project)):
            if row['id'] in seen or Path(row.get('cwd') or '/').resolve() != project:
                continue
            seen.add(row['id'])
            items.append({'id': row['id'], 'title': (row.get('name') or row.get('preview') or '新对话')[:80]})
        self.state.update(view='threads', items=items, page=0)
        return self.listing('选择对话')

    def listing(self, heading):
        page = self.state.get('page', 0)
        items = self.state.get('items', [])
        selected = items[page*6:page*6+6]
        body = heading+f'（第 {page+1} 页）\n'
        body += '\n'.join(f'{i+1} {x["title"]}' for i, x in enumerate(selected)) or ('暂无项目。' if self.state.get('view') == 'projects' else '暂无对话。')
        return self.reply(body)

    def choose(self, text):
        if self.state.get('view') == 'threads' and text == '~10':
            return self.create_thread()
        items, page = self.state['items'], self.state.get('page', 0)
        if text == '~7' and page > 0:
            self.state['page'] -= 1
        elif text == '~8' and (page+1)*6 < len(items):
            self.state['page'] += 1
        elif re.fullmatch(r'~[1-6]', text):
            index = page*6+int(text[1:])-1
            if index < len(items):
                item = items[index]
                if self.state['view'] == 'projects':
                    self.state['project'] = str(safe_directory(item['path'], self.home))
                    # Keep old chat for ~9, but don't route into it from a list.
                    return self.threads()
                thread = self.read_thread(item['id'])
                self.state.update(view='chat', thread=item['id'], project=thread['cwd'], chat_project=thread['cwd'], title=item['title'], draft=False, needs_confirm=False, pending='')
                return self.reply('已进入对话，直接发送消息即可。')
        return self.listing('请按编号选择；普通文字不会发送任务')

    def browser(self, value, page=0):
        path = safe_directory(value, self.home)
        children = []
        for child in sorted(path.iterdir(), key=lambda x: x.name.casefold()):
            if child.name.startswith('.'):
                continue
            try:
                safe_directory(child, self.home)
            except (OSError, PermissionError):
                continue
            children.append(str(child))
        self.state.update(view='browse', directory=str(path), directories=children, page=page)
        body = f'当前目录：{path}\n'
        body += '\n'.join(f'{i+1} {Path(x).name}' for i, x in enumerate(children[page*5:page*5+5])) or '没有可进入的子目录。'
        return self.reply(body)

    def choose_directory(self, text):
        path = safe_directory(self.state['directory'], self.home)
        page = self.state.get('page', 0)
        if text == '~6':
            return self.register(path)
        if text == '~7':
            return self.browser(path.parent if path != self.home else self.home)
        if text == '~8':
            count = len(self.state['directories'])
            return self.browser(path, page+1 if (page+1)*5<count else 0)
        if re.fullmatch(r'~[1-5]', text):
            index = page*5+int(text[1:])-1
            if index < len(self.state['directories']):
                return self.browser(self.state['directories'][index])
        return self.reply('仍在目录选择中，文字未发送。请按下方提示操作。')

    def register(self, path):
        path = safe_directory(path, self.home)
        self.journal.append({'kind': 'project', 'path': str(path), 'at': self.now})
        self.state['project'] = str(path)
        return self.threads()

    def create_project(self, name):
        if (name in ('.', '..') or len(name) > 80 or not name or
                name.startswith('.') or any(x in name for x in ('/', '\\')) or
                any(ord(x) < 32 for x in name)):
            return self.reply('请输入单个文件夹名称，不含路径、控制字符或开头的点。')
        target = self.home / name
        if target.exists() or target.is_symlink():
            return self.reply('目录已存在，未覆盖。请换个名字，或从“已有目录”添加。')
        target.mkdir(mode=0o700)
        return self.register(target)

    def create_thread(self):
        if not self.state.get('project'):
            return self.reply('请先发“菜单”，选择项目后再新建对话。')
        path = safe_directory(self.state['project'], self.home)
        # An empty app-server thread is not persistently readable yet. Keep a
        # draft locally and create + submit on the same connection at first input.
        self.state.update(view='chat', thread=None, draft=True, chat_project=str(path), title='新对话', needs_confirm=False, pending='')
        return self.reply('已进入空白对话。直接发送第一条任务，标题将自动生成。')

    def read_thread(self, tid):
        if not re.fullmatch(r'[a-zA-Z0-9_-]{20,100}', tid):
            raise ValueError('invalid thread id')
        thread = self.api.call('thread/read', {'threadId': tid, 'includeTurns': True})['thread']
        safe_directory(thread['cwd'], self.home)
        return thread

    def send(self, tid, text, *, temporary=False, action=None):
        fresh = not tid and self.state.get('draft') and not temporary
        if fresh:
            path = safe_directory(self.state['project'], self.home)
            result = self.api.call('thread/start', {'cwd': str(path)})
            tid = result['thread']['id']
            if not re.fullmatch(r'[a-zA-Z0-9_-]{20,100}', tid):
                raise ValueError('invalid new thread')
            self.state.update(thread=tid, draft=False, untitled=tid)
            self.persist()
            thread = {'id': tid, 'cwd': str(path), 'turns': [], 'status': {'type':'idle'}}
        else:
            thread = self.read_thread(tid)
        active = next((x for x in reversed(thread.get('turns', [])) if x.get('status') == 'inProgress'), None)
        if action == 'status':
            return self.reply('目标对话状态：'+str(thread.get('status')), thread=tid)
        if action == 'pause':
            if active:
                self.api.call('turn/interrupt', {'threadId': tid, 'turnId': active['id']})
            return self.reply('已请求暂停。' if active else '当前没有运行中的任务。', thread=tid)
        if not text:
            return self.reply('请输入任务内容。')
        if active:
            self.api.call('turn/steer', {'threadId': tid, 'expectedTurnId': active['id'], 'input': [{'type': 'text', 'text': text}]})
            body = '已补充到正在运行的任务。'
        else:
            if thread.get('status', {}).get('type') == 'active':
                return self.reply('任务运行中但暂时无法确认轮次，未发送；请稍后重试。')
            if not fresh:
                self.api.call('thread/resume', {'threadId': tid})
            self.api.call('turn/start', {'threadId': tid, 'input': [{'type': 'text', 'text': text}]})
            body = '已发送，任务开始执行。'
        self.journal.append({'kind': 'watch', 'thread': tid, 'scope': self.scope, 'at': self.now})
        if self.state.get('untitled') == tid:
            title = ' '.join(text.split())[:28]
            self.state['untitled'] = None
            self.state['title'] = title
            self.persist()
            try:
                self.api.call('thread/name/set', {'threadId': tid, 'name': title})
            except (OSError, ValueError, RuntimeError, TimeoutError):
                body += ' 标题设置未确认，任务不会重发。'
        if temporary:
            body = '本条回复至「'+(thread.get('name') or tid[-8:])+'」；当前对话保持不变。\n'+body
        return self.reply(body, thread=tid)
