"""QQ navigation and persistent conversation selection, independent of transport.

菜单视图下直接回复数字即可选择（引用数字同样可用，并带旧卡片失效保护）。
清单一律不发送文字给模型。All durable state uses the adapter's existing append-only journal.
"""
from __future__ import annotations

import copy
import datetime
import os
from pathlib import Path
import re
import secrets
import time

from qq_format import CardReply, duration_text, to_qq_markdown

IDLE_SECONDS = 2 * 60 * 60
HISTORY_PAGE_SIZE = 20
CONFIRM_TTL = 10 * 60
COMMAND = re.compile(r'~[0-9]+')
COMMAND_ALIASES = {
    'menu': 'menu', 'm': 'menu', '菜单': 'menu',
    'status': 'status', 's': 'status', '状态': 'status',
    'pause': 'pause', 'p': 'pause', '暂停': 'pause',
    'history': 'history', 'hist': 'history', 'h': 'history', '历史': 'history',
    'new': 'new', 'n': 'new', '新建': 'new',
    'recent': 'recent', 'r': 'recent', '最近': 'recent', '最近对话': 'recent',
    'help': 'help', '?': 'help', '帮助': 'help',
}
HELP_TEXT = (
    '### ❓ Codex QQ 控制帮助\n\n'
    '- **聊天**：选好对话后直接发文字 = 发给 Codex（运行中发送 = 补充要求）；数字也会当文字发送。\n'
    '- **主菜单**：发「菜单」后直接回复数字：1 项目 · 2 对话 · 3 新建 · 4 状态 · 5 暂停 · 6 历史。\n'
    '- **快捷命令**：`/状态` `/暂停` `/历史` `/新建` `/最近` `/菜单` `/帮助`。\n'
    '- **引用消息**：回复文字 = 只发一次给该对话；回 `6` = 查看该对话历史。\n'
    '- **发送确认**：闲置超 2 小时或网关重启后发文字会先确认：`1` 发送 · `2` 仅进入 · `0` 回主菜单 · `6` 看历史。'
)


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


def with_prefix(prefix, reply):
    """Prepend a note while keeping the hidden card token for quote routing."""
    token = getattr(reply, 'token', None)
    text = prefix + str(reply)
    return CardReply(text, token) if token is not None else text


def footer(state):
    view = state.get('view', 'main')
    has_chat = bool(state.get('thread') or state.get('draft'))
    chat_path = state.get('chat_project') or state.get('project')
    project = Path(chat_path).name if chat_path else '未选项目'
    title = state.get('title') or '未选对话'
    context = f'当前对话：{project} › {title}' if has_chat else '当前未选对话'
    if view == 'threads' and state.get('project'):
        context = f'项目：{Path(state["project"]).name}（选择对话）'
    elif view == 'recent':
        context = '最近对话（跨项目，选后直接进入）'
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
        if state.get('thread'):
            options.append('6 看历史')
    elif view in ('projects', 'threads', 'recent'):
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
        if state.get('history_has_more'):
            options.append('7 更早内容')
        if state.get('history_page', 0) > 0:
            options.append('8 较新内容')
    if view != 'main':
        options.append('0 主菜单')
    if has_chat and view not in ('chat', 'confirm'):
        options.append('9 返回聊天')
    if view == 'chat':
        hints = ['引用本消息回数字操作；不引用直接聊天（含数字）；发“菜单”打开免引用数字菜单。']
    else:
        hints = ['直接回复数字操作（无需引用，引用本消息也可）；发“菜单”打开主菜单。']
    if view == 'name':
        hints.append('直接输入项目名；不会发送给 Codex。')
    elif view not in ('chat', 'main'):
        hints.append('此页普通文字不会发送给 Codex。')
    quoted = [f'> **📍 {context}**']
    if options:
        quoted.append('> **操作**：' + ' · '.join(options))
    quoted.extend('> ' + hint for hint in hints)
    return '\n\n---\n' + '\n'.join(quoted) + '\n'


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

    def _expired(self):
        return (self.state.get('epoch') != self.epoch or
                self.now - self.state.get('last_seen', 0) > IDLE_SECONDS)

    def _clear_pending(self):
        self.state['pending'] = ''
        self.state['confirm_at'] = None
        self.state.pop('needs_confirm', None)

    def _drop_stale_confirm(self):
        """Old-version or timed-out confirmations must never trap the user."""
        if self.state.get('view') == 'confirm':
            started = self.state.get('confirm_at')
            if not isinstance(started, (int, float)) or self.now - started > CONFIRM_TTL:
                self.state['view'] = 'main'
                self._clear_pending()
        elif self.state.get('pending') or self.state.get('needs_confirm'):
            self._clear_pending()

    def reply(self, body, thread=None):
        self.state['menu_id'] = secrets.token_hex(16)
        body += footer(self.state)
        target = thread or (self.state.get('thread') if self.state.get('view') == 'chat' else None)
        return self.journal.card(self.scope, {'thread': target, 'menu_id': self.state['menu_id']}, body)

    def handle(self, text, quoted_thread=None, quoted_menu=None):
        text = text.strip()
        self._drop_stale_confirm()
        if text == '菜单':
            return self._handle('~0')
        if quoted_menu is None and text.startswith('/'):
            result = self.command(text)
            if result is not None:
                return result
        if quoted_menu is not None and re.fullmatch(r'[0-9]+', text):
            if text == '6' and quoted_thread:
                # 引用任意对话的卡片（完成通知、历史等）回复 6：查看该对话历史。
                try:
                    return self.open_history(quoted_thread)
                finally:
                    self.persist()
            if not quoted_menu or quoted_menu != self.state.get('menu_id'):
                try:
                    view = self.state.get('view')
                    if view == 'projects':
                        return with_prefix('旧列表已失效，未执行。\n', self.projects())
                    if view == 'threads':
                        return with_prefix('旧列表已失效，未执行。\n', self.threads())
                    if view == 'recent':
                        return with_prefix('旧列表已失效，未执行。\n', self.recent())
                    if view == 'history':
                        return with_prefix('旧菜单已失效，未执行。\n', self.history())
                    if view == 'browse':
                        return with_prefix('旧列表已失效，未执行。\n', self.browser(self.state['directory']))
                    return self.reply('旧菜单已失效，未执行。请引用本消息重新选择。')
                finally:
                    self.persist()
            if self.state.get('view') == 'chat' and text not in ('0', '9'):
                self.state['view'] = 'main'
            return self._handle('~' + text)
        if (quoted_menu is None and re.fullmatch(r'[0-9]+', text)
                and self.state.get('view', 'main') not in ('chat', 'name')):
            # 菜单/列表/确认页直接回复数字即可（无需引用）；聊天页的数字仍是模型输入。
            try:
                return self._handle('~' + text)
            finally:
                self.persist()
        # Symbols no longer act as commands; plain numbers remain model input.
        return self._handle(text, quoted_thread, literal=True)

    def command(self, text):
        """Handle a /command in any view; returns None when the slash text is not a command."""
        head = text[1:].split(maxsplit=1)[0].lower() if len(text) > 1 else ''
        name = COMMAND_ALIASES.get(head)
        if not name:
            return None
        try:
            if name == 'menu':
                return self._handle('~0')
            if name == 'help':
                return self.reply(HELP_TEXT)
            if name in ('status', 'pause'):
                if not self.state.get('thread'):
                    return self.reply('尚未选定对话，无法执行。请先发“菜单”选择对话。')
                return self.send(self.state['thread'], '', action=name)
            if name == 'history':
                return self.history()
            if name == 'new':
                return self.create_thread()
            if name == 'recent':
                return self.recent()
        finally:
            self.persist()
        return None

    def _handle(self, text, quoted_thread=None, literal=False):
        text = text.strip()
        if literal and COMMAND.fullmatch(text):
            try:
                if quoted_thread:
                    return self.send(quoted_thread, text, temporary=True)
                if self.state.get('view') == 'chat':
                    return self.send(self.state.get('thread'), text)
                return self.reply('文字未发送，请回复下方数字，或发“菜单”。')
            finally:
                self.persist()
        expired = self._expired()
        try:
            # A scoped explicit quote is a one-message target, never a selection.
            if quoted_thread and not COMMAND.fullmatch(text):
                return self.send(quoted_thread, text, temporary=True)
            if not literal and text == '~0':
                self.state['view'] = 'main'
                self._clear_pending()
                return self.reply('### 🏠 主菜单\n\n直接回复下方数字选择（无需引用）；发 `/最近` 可跨项目跳到最近对话。')
            view = self.state.get('view', 'main')
            if text == '~9':
                if view == 'confirm':
                    self.state['view'] = 'chat'
                    self._clear_pending()
                    return self.reply('已取消本次发送，回到当前对话。直接发送消息即可。')
                if self.state.get('thread') or self.state.get('draft'):
                    path = self.state.get('chat_project') or self.state.get('project')
                    if path:
                        try:
                            self.state['project'] = str(safe_directory(path, self.home))
                        except (OSError, PermissionError):
                            pass
                    self.state['view'] = 'chat'
                    self._clear_pending()
                    return self.reply('已返回当前对话。')
                return self.reply('尚未选定对话，请先发“菜单”选择项目。')
            if view == 'confirm':
                return self.confirm(text)
            if view == 'chat':
                if COMMAND.fullmatch(text):
                    return self.reply('请按下方提示选择操作。')
                if literal and expired and (self.state.get('thread') or self.state.get('draft')):
                    self.state.update(view='confirm', pending=text, confirm_at=self.now)
                    return self.confirm('')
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
                    if not self.state.get('history_has_more'):
                        return self.reply('已到最早内容。')
                    page += 1
                elif text == '~8':
                    if page <= 0:
                        return self.reply('已是最新内容。')
                    page -= 1
                else:
                    return self.reply('历史浏览中，文字未发送。回 7 更早 / 8 较新 / 9 返回聊天，或发“菜单”。')
                return self.history(page)
            elif view == 'browse':
                return self.choose_directory(text)
            elif view in ('projects', 'threads', 'recent'):
                return self.choose(text)
            return self.reply('当前仍在菜单选择中，文字未发送。请按下方提示操作。')
        finally:
            self.persist()

    def confirm(self, text):
        """Confirm sending pending text to the previously selected conversation."""
        pending = self.state.get('pending', '')
        draft = not self.state.get('thread')
        title = self.state.get('title') or self.state.get('thread') or '新对话'
        if text == '~1':
            self.state['view'] = 'chat'
            self._clear_pending()
            # Persist consumed confirmation before a possibly ambiguous mutation.
            self.persist()
            if pending:
                return self.send(self.state.get('thread'), pending)
            return self.reply('已进入上次对话。请直接发送任务。')
        if text == '~2':
            self.state['view'] = 'chat'
            self._clear_pending()
            return self.reply('已进入上次对话，原内容未发送。请直接发送任务。')
        if text == '~0':
            self.state['view'] = 'main'
            self._clear_pending()
            return self.reply('已取消本次发送，原内容未发送。\n主菜单：直接回复下方数字选择；/最近 可跨项目跳到最近对话。')
        if text == '~6':
            if draft:
                self.state['view'] = 'chat'
                self._clear_pending()
                return self.reply('新对话还没有历史，原内容未发送。请直接发送第一条任务。')
            self._clear_pending()
            return self.history(0)
        if text and not COMMAND.fullmatch(text):
            self.state['pending'] = text
            pending = text
        self.state['view'] = 'confirm'
        if not isinstance(self.state.get('confirm_at'), (int, float)):
            self.state['confirm_at'] = self.now
        if pending:
            if draft:
                project = Path(self.state.get('project') or '').name or '当前项目'
                return self.reply(
                    f'### ⚠️ 请确认发送\n\n'
                    f'**目标**：新对话（{project}）\n\n'
                    f'**待发送原文**：\n\n{pending}\n\n'
                    f'回复 `1` = 发送；`2` = 取消返回（不发送）；`0` = 回主菜单（不发送）。')
            return self.reply(
                f'### ⚠️ 请确认发送\n\n'
                f'**目标对话**：{title}\n\n'
                f'**待发送原文**：\n\n{pending}\n\n'
                f'回复 `1` = 进入并发送；`2` = 仅进入不发送；`0` = 取消回主菜单；`6` = 查看该对话历史（直接回数字即可）。')
        return self.reply(
            f'### ⚠️ 请确认进入\n\n'
            f'请确认进入上次对话「{title}」。\n\n'
            f'回复 `1` = 进入；`0` = 回主菜单。')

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
        row = self.thread_row(tid)
        if not row:
            return self.reply('未找到该对话，未查看历史。')
        try:
            cwd = str(safe_directory(row.get('cwd') or '', self.home))
        except (OSError, PermissionError):
            return self.reply('该对话的工作目录不可用，未查看历史。')
        self._clear_pending()
        self.state.update(thread=tid, project=cwd, chat_project=cwd,
                          title=row.get('name') or self.state.get('title') or '未命名对话',
                          draft=False)
        return self.history(0)

    def messages_from_turns(self, turns):
        """Flatten text-bearing items into native Markdown history entries."""
        messages = []
        for turn in turns:
            for item in turn.get('items', []):
                kind = item.get('type')
                if kind == 'userMessage':
                    text = '\n'.join(x.get('text', '') for x in item.get('content', []) if x.get('type') == 'text')
                    role = '👤 你'
                elif kind == 'agentMessage':
                    text = item.get('text', '')
                    role = '🤖 Codex'
                else:
                    continue
                formatted = to_qq_markdown(text).strip()
                if not formatted:
                    continue
                label = role
                stamp = item.get('startedAtMs')
                if isinstance(stamp, (int, float)):
                    label += ' · ' + datetime.datetime.fromtimestamp(stamp / 1000).strftime('%m-%d %H:%M')
                messages.append((label, formatted))
        return messages

    def history(self, page=0):
        self._clear_pending()
        tid = self.state.get('thread')
        if not tid:
            return self.reply('该对话暂无历史记录。请先选择对话，或给空白对话发送第一条任务。')
        page = max(0, int(page))
        needed = (page + 1) * HISTORY_PAGE_SIZE
        turns_newest_first, cursor, messages = [], None, []
        try:
            for _ in range(30):
                request = {'threadId': tid, 'limit': 8, 'sortDirection': 'desc', 'itemsView': 'full'}
                if cursor:
                    request['cursor'] = cursor
                data = self.api.call('thread/turns/list', request)
                batch = data.get('data') or []
                if batch:
                    turns_newest_first.extend(batch)
                    messages = self.messages_from_turns(list(reversed(turns_newest_first)))
                cursor = data.get('nextCursor')
                if len(messages) >= needed or not cursor or not batch:
                    break
        except (OSError, RuntimeError, TimeoutError, ValueError):
            return self.reply('读取历史失败：该对话可能已不存在或暂时无法访问。发「菜单」重新选择对话。')
        has_more = len(messages) > needed or bool(cursor)
        total = len(messages)
        if page > 0 and total <= page * HISTORY_PAGE_SIZE:
            page = max(0, (total - 1) // HISTORY_PAGE_SIZE) if total else 0
        self.state.pop('history_pages', None)
        self.state.pop('history_turns', None)
        self.state.update(view='history', history_page=page, history_has_more=has_more)
        end = max(0, total - page * HISTORY_PAGE_SIZE)
        start = max(0, end - HISTORY_PAGE_SIZE)
        body = (f'### 🕘 当前对话历史（第 {page+1} 页）\n\n'
                f'> 每页 {HISTORY_PAGE_SIZE} 条 · 本页 {end-start} 条\n\n')
        if messages and end > start:
            entries = []
            for i in range(start, end):
                label, text = messages[i]
                entries.append(f'**[{i+1}] {label}**\n\n{text}')
            body += '\n\n'.join(entries)
        else:
            body += '暂无可显示的文字消息。'
        if not has_more:
            body += '\n\n**已到最早内容。**'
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

    def thread_row(self, tid):
        """Find one thread's newest catalog row (cheap, no rollout hydration)."""
        best = None
        for row in self.rows():
            if row.get('id') != tid:
                continue
            if best is None or (row.get('updatedAt') or 0) > (best.get('updatedAt') or 0):
                best = row
        return best

    def latest_turns(self, tid, limit=3):
        """Fetch only the newest turns instead of hydrating the whole thread."""
        result = self.api.call('thread/turns/list', {'threadId': tid, 'limit': limit,
                                                     'sortDirection': 'desc', 'itemsView': 'full'})
        turns = result.get('data') or []
        return sorted(turns, key=lambda item: item.get('startedAt') or 0)

    def projects(self):
        self._clear_pending()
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

    @staticmethod
    def _stamp(value):
        if not isinstance(value, (int, float)) or value <= 0:
            return ''
        return datetime.datetime.fromtimestamp(value).strftime('%m-%d %H:%M')

    def _summarize_threads(self, rows, project=None):
        """Deduplicate thread/list rows and order conversations by latest activity."""
        best = {}
        for row in rows:
            tid = row.get('id')
            if not tid:
                continue
            cwd = row.get('cwd') or ''
            if project is not None:
                if Path(cwd or '/').resolve() != project:
                    continue
            else:
                try:
                    safe_directory(cwd, self.home)
                except (OSError, PermissionError):
                    continue
            recency = row.get('recencyAt') or row.get('updatedAt') or 0
            if tid not in best or recency > best[tid][0]:
                best[tid] = (recency, {'id': tid,
                                       'title': (row.get('name') or row.get('preview') or '新对话')[:80],
                                       'project': Path(cwd).name if cwd else '',
                                       'cwd': cwd,
                                       'stamp': self._stamp(recency)})
        return [item for _, item in sorted(best.values(), key=lambda pair: pair[0], reverse=True)]

    def threads(self):
        self._clear_pending()
        if not self.state.get('project'):
            return self.projects()
        try:
            project = safe_directory(self.state['project'], self.home)
        except (OSError, PermissionError):
            return with_prefix('当前项目目录不存在，已返回项目列表。\n', self.projects())
        items = self._summarize_threads(self.rows(cwd=str(project)), project)
        self.state.update(view='threads', items=items, page=0)
        return self.listing('选择对话')

    def recent(self):
        self._clear_pending()
        items = self._summarize_threads(self.rows())[:60]
        self.state.update(view='recent', items=items, page=0)
        return self.listing('最近对话（跨项目）')

    def listing(self, heading):
        page = self.state.get('page', 0)
        items = self.state.get('items', [])
        selected = items[page*6:page*6+6]
        body = f'### {heading}（第 {page+1} 页）\n\n'
        lines = []
        for i, x in enumerate(selected):
            if x.get('project'):
                line = f'{i+1}. [{x["project"]}] {x["title"]}'
            else:
                line = f'{i+1}. {x["title"]}'
            if x.get('stamp'):
                line += f' · {x["stamp"]}'
            if x.get('id') and x.get('id') == self.state.get('thread'):
                line += '（当前）'
            lines.append(line)
        body += '\n'.join(lines) or ('暂无项目。' if self.state.get('view') == 'projects' else '暂无对话。')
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
                cwd = item.get('cwd') or (self.thread_row(item['id']) or {}).get('cwd')
                if not cwd:
                    return self.reply('该对话的工作目录不可用，未进入。')
                try:
                    cwd = str(safe_directory(cwd, self.home))
                except (OSError, PermissionError):
                    return self.reply('该对话的工作目录不可用，未进入。')
                self._clear_pending()
                self.state.update(view='chat', thread=item['id'], project=cwd, chat_project=cwd, title=item['title'], draft=False)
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
        body = f'### 📂 当前目录\n\n`{path}`\n\n'
        body += '\n'.join(f'{i+1}. {Path(x).name}' for i, x in enumerate(children[page*5:page*5+5])) or '没有可进入的子目录。'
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
        self._clear_pending()
        self.state.update(view='chat', thread=None, draft=True, chat_project=str(path), title='新对话')
        return self.reply('已进入空白对话。直接发送第一条任务，标题将自动生成。')

    def describe_status(self, turns, status_kind=''):
        active = next((x for x in reversed(turns) if x.get('status') == 'inProgress'), None)
        if active:
            line = '**🟢 运行中**'
            started = active.get('startedAt')
            if isinstance(started, (int, float)) and started > 0:
                minutes = max(0, int((self.now - started) / 60))
                line += ' · 已运行 ' + (f'{minutes} 分钟' if minutes >= 1 else '不到 1 分钟')
            return line
        if status_kind == 'active':
            return '**🟢 运行中** · 暂未确认具体轮次'
        if turns:
            last = turns[-1]
            names = {'completed': '已完成', 'failed': '失败', 'interrupted': '已中断'}
            line = f'**⚪ 空闲** · 上一轮：{names.get(last.get("status"), last.get("status") or "未知")}'
            duration = duration_text(last.get('durationMs'))
            if duration:
                line += f'（用时 {duration}）'
            return line
        return '**⚪ 空闲** · 还没有任务'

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
            row = {'id': tid, 'cwd': str(path), 'name': '', 'status': {'type': 'idle'}}
            turns = []
        else:
            if not re.fullmatch(r'[a-zA-Z0-9_-]{20,100}', tid or ''):
                raise ValueError('invalid thread id')
            row = self.thread_row(tid)
            if not row:
                return self.reply('未找到该对话（可能已归档或被移除），未操作。发“菜单”重新选择对话。')
            try:
                safe_directory(row.get('cwd') or '', self.home)
            except (OSError, PermissionError):
                return self.reply('该对话的工作目录不可用，未操作。发“菜单”重新选择对话。')
            turns = self.latest_turns(tid)
        status = row.get('status') or {}
        status_kind = status.get('type') if isinstance(status, dict) else ''
        active = next((x for x in reversed(turns) if x.get('status') == 'inProgress'), None)
        if action == 'status':
            return self.reply(self.describe_status(turns, status_kind), thread=tid)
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
            if status_kind == 'active' and not fresh:
                return self.reply('任务运行中但暂时无法确认轮次，未发送；请稍后重试。')
            if not fresh and status_kind != 'idle':
                # 已加载的空闲线程可直接 turn/start；只有未加载的线程才需要先 resume。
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
            body = '本条回复至「'+(row.get('name') or tid[-8:])+'」；当前对话保持不变。\n'+body
        return self.reply(body, thread=tid)
