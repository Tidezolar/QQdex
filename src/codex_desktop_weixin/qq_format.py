"""Markdown → QQ 纯文本排版（无第三方依赖）。

QQ 机器人文本消息不渲染 Markdown（markdown_support=false），Codex 的
Markdown 答复直接发过去会出现满屏 ``**``、``#``、反引号和 ``|表格|``。
这里把常见 Markdown 语法转成在 QQ 里干净好读的纯文本，不改变正文语义。
"""

from __future__ import annotations

import json
import re

QQ_MESSAGE_LIMIT = 2000   # 配套网关按 rune 数拆分单条 QQ 消息的上限
NOTICE_BUDGET = 1950      # 通知正文上限（追加底部提示后仍 < 2000）

_FENCE_OPEN = re.compile(r'^[ \t]{0,3}(`{3,}|~{3,})[ \t]*([^\n`]*?)[ \t]*$')
_HEADING = re.compile(r'^[ \t]{0,3}(#{1,6})[ \t]+(.*?)[ \t]*#*[ \t]*$')
_HR = re.compile(r'^[ \t]{0,3}(?:(?:\*[ \t]*){3,}|(?:-[ \t]*){3,}|(?:_[ \t]*){3,})$')
_TASK = re.compile(r'^([ \t]*)[-*+][ \t]+\[([ xX])\][ \t]+(.*)$')
_BULLET = re.compile(r'^([ \t]*)[-*+][ \t]+(.*)$')
_ORDERED = re.compile(r'^([ \t]*)(\d+)[.)][ \t]+(.*)$')
_QUOTE = re.compile(r'^[ \t]{0,3}>[ \t]?(.*)$')
_TABLE_SEP = re.compile(r'^[ \t]*\|?[ \t]*:?-{2,}:?[ \t]*(?:\|[ \t]*:?-{2,}:?[ \t]*)+\|?[ \t]*$')
_INLINE_CODE = re.compile(r'(`+)([^`]+?)\1')
_IMAGE = re.compile(r'!\[([^\]]*)\]\(([^()\s]+)(?:\s+"[^"]*")?\)')
_LINK = re.compile(r'\[([^\]]*)\]\(([^()\s]+)(?:\s+"[^"]*")?\)')

HEADING_PREFIX = {1: ('【', '】'), 2: ('▍', ''), 3: ('▎', ''), 4: ('▸ ', ''), 5: ('· ', ''), 6: ('· ', '')}
HR_TEXT = '————————————'
QUOTE_PREFIX = '│ '
FOOTER_NOTICE = '—— 引用本条：直接回复=发给该对话 · 回 6 查看历史记录 · 发“菜单”切换对话'
STATUS_PREFIXES = {'failed': '⚠️ ', 'interrupted': '⏸️ '}


class CardReply(str):
    """A reply string that carries its journal card token without showing it."""

    def __new__(cls, text, token=None):
        instance = super().__new__(cls, text)
        instance.token = token
        return instance


def _indent(space: str) -> str:
    return space.replace('\t', '    ')


def _inline(text: str) -> str:
    """Convert inline Markdown on a single line to plain text."""
    if not text:
        return text
    stash: list[str] = []

    def keep_code(match: re.Match) -> str:
        code = match.group(2)
        if len(code) > 2 and code.startswith(' ') and code.endswith(' '):
            code = code[1:-1]
        stash.append(code)
        return f'\x00{len(stash) - 1}\x00'

    text = _INLINE_CODE.sub(keep_code, text)

    def keep_escape(match: re.Match) -> str:
        stash.append(match.group(1))
        return f'\x00{len(stash) - 1}\x00'

    text = re.sub(r'\\([\\`*_{}\[\]()#+\-.!~>|])', keep_escape, text)
    text = _IMAGE.sub(lambda m: f'[图片：{m.group(1).strip()}]' if m.group(1).strip() else '[图片]', text)

    def link(match: re.Match) -> str:
        label, url = match.group(1).strip(), match.group(2).strip()
        if not label or label == url:
            return url
        return f'{label} ({url})'

    text = _LINK.sub(link, text)
    text = re.sub(r'<((?:https?|mailto):[^<>\s]+)>', r'\1', text)
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?>', '', text)
    text = (text.replace('&nbsp;', ' ').replace('&lt;', '<').replace('&gt;', '>')
            .replace('&quot;', '"').replace('&#39;', "'").replace('&amp;', '&'))
    text = re.sub(r'\*\*\*([^*]+)\*\*\*', r'\1', text)
    text = re.sub(r'\*\*([^*]+)\*\*', r'\1', text)
    text = re.sub(r'(?<![A-Za-z0-9_])__([^_]+)__(?![A-Za-z0-9_])', r'\1', text)
    text = re.sub(r'(?<!\*)\*([^*\n]+)\*(?!\*)', r'\1', text)
    text = re.sub(r'(?<![A-Za-z0-9_])_([^_\n]+)_(?![A-Za-z0-9_])', r'\1', text)
    text = re.sub(r'~~([^~]+)~~', r'\1', text)
    for index, value in enumerate(stash):
        text = text.replace(f'\x00{index}\x00', value)
    return text


def _split_table_row(line: str) -> list[str]:
    row = line.strip()
    if row.startswith('|'):
        row = row[1:]
    if row.endswith('|'):
        row = row[:-1]
    return [cell.replace('\\|', '|').strip() for cell in re.split(r'(?<!\\)\|', row)]


def _close_fence(line: str, marker: str) -> bool:
    match = re.match(r'^[ \t]{0,3}(' + re.escape(marker[0]) + r'{3,})[ \t]*$', line)
    return bool(match) and len(match.group(1)) >= len(marker)


def to_qq(text: str) -> str:
    """Convert a Markdown message into compact QQ-friendly plain text."""
    if not isinstance(text, str):
        return '' if text is None else str(text)
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = text.split('\n')
    out: list[str] = []
    i, total = 0, len(lines)
    while i < total:
        line = lines[i]
        fence = _FENCE_OPEN.match(line)
        if fence:
            marker = fence.group(1)
            code: list[str] = []
            j = i + 1
            while j < total and not _close_fence(lines[j], marker):
                code.append(lines[j].replace('\t', '    '))
                j += 1
            while code and not code[-1].strip():
                code.pop()
            if out and out[-1].strip():
                out.append('')
            out.extend(code)
            out.append('')
            i = j + 1
            continue
        if not line.strip():
            out.append('')
            i += 1
            continue
        if i + 1 < total and '|' in line and _TABLE_SEP.match(lines[i + 1]):
            header = [_inline(cell) for cell in _split_table_row(line)]
            j = i + 2
            while j < total and lines[j].strip() and '|' in lines[j] and not _FENCE_OPEN.match(lines[j]):
                cells = _split_table_row(lines[j])
                pairs: list[str] = []
                for k, cell in enumerate(cells):
                    value = _inline(cell.strip())
                    if not value:
                        continue
                    key = header[k].strip() if k < len(header) else ''
                    pairs.append(f'{key}：{value}' if key else value)
                if pairs:
                    out.append('▸ ' + ' ｜ '.join(pairs))
                j += 1
            out.append('')
            i = j
            continue
        heading = _HEADING.match(line)
        if heading:
            left, right = HEADING_PREFIX[len(heading.group(1))]
            out.append(left + _inline(heading.group(2).strip()) + right)
            i += 1
            continue
        if _HR.match(line):
            out.append(HR_TEXT)
            i += 1
            continue
        quote = _QUOTE.match(line)
        if quote:
            inner = quote.group(1)
            while inner.startswith('>'):
                inner = inner[1:].lstrip(' ')
            out.append(QUOTE_PREFIX + _inline(inner.strip()))
            i += 1
            continue
        task = _TASK.match(line)
        if task:
            mark = '☑' if task.group(2).strip() else '☐'
            out.append(f'{_indent(task.group(1))}{mark} {_inline(task.group(3).strip())}')
            i += 1
            continue
        bullet = _BULLET.match(line)
        if bullet:
            out.append(f'{_indent(bullet.group(1))}• {_inline(bullet.group(2).strip())}')
            i += 1
            continue
        ordered = _ORDERED.match(line)
        if ordered:
            out.append(f'{_indent(ordered.group(1))}{ordered.group(2)}. {_inline(ordered.group(3).strip())}')
            i += 1
            continue
        out.append(_inline(line.rstrip()))
        i += 1
    result = '\n'.join(out)
    result = re.sub(r'\n{3,}', '\n\n', result)
    return result.strip('\n')


def _inline_markdown(text: str) -> str:
    """Clean inline Markdown for QQ's native Markdown message renderer.

    QQ Markdown supports headings, emphasis, strikethrough, links, lists,
    quotes and rules; HTML tags and unsupported local image syntax are
    normalized while inline code and emphasis markers are preserved.
    """
    if not text:
        return text
    stash: list[str] = []

    def keep(match: re.Match) -> str:
        stash.append(match.group(0))
        return f'\x00{len(stash) - 1}\x00'

    text = _INLINE_CODE.sub(keep, text)

    def image(match: re.Match) -> str:
        alt = match.group(1).strip()
        url = match.group(2).strip()
        if re.match(r'^https?://', url, re.I):
            return match.group(0)
        return f'[图片：{alt}]' if alt else '[图片]'

    text = _IMAGE.sub(image, text)

    def link(match: re.Match) -> str:
        label, url = match.group(1).strip(), match.group(2).strip()
        if not label or label == url:
            return url
        return f'[{label}]({url})'

    text = _LINK.sub(link, text)
    text = re.sub(r'<br\s*/?>', '\n', text, flags=re.IGNORECASE)
    text = re.sub(r'</?[A-Za-z][A-Za-z0-9-]*(?:\s[^<>]*)?>', '', text)
    text = (text.replace('&nbsp;', ' ').replace('&lt;', '<').replace('&gt;', '>')
            .replace('&quot;', '"').replace('&#39;', "'").replace('&amp;', '&'))
    # Normalize emphasis markers to forms QQ renders consistently.
    text = re.sub(r'(?<![A-Za-z0-9_])__([^_\n]+)__(?![A-Za-z0-9_])', r'**\1**', text)
    for index, value in enumerate(stash):
        text = text.replace(f'\x00{index}\x00', value)
    return text


def to_qq_markdown(text: str) -> str:
    """Convert a Markdown answer into QQ native Markdown (msg_type=2 subset).

    Preserves headings, emphasis, links, lists, quotes, code, GFM tables and
    horizontal rules for QQ's Markdown renderer.  Embeddable images are
    extracted before this runs by ``qq_media``; any leftover unsupported
    image syntax is downgraded to ``[图片：alt]`` text.
    """
    if not isinstance(text, str):
        return '' if text is None else str(text)
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    lines = text.split('\n')
    out: list[str] = []
    i, total = 0, len(lines)
    while i < total:
        line = lines[i]
        fence = _FENCE_OPEN.match(line)
        if fence:
            marker = fence.group(1)
            out.append(line)
            j = i + 1
            while j < total:
                out.append(lines[j].replace('\t', '    '))
                if _close_fence(lines[j], marker):
                    j += 1
                    break
                j += 1
            i = j
            continue
        if not line.strip():
            out.append('')
            i += 1
            continue
        heading = _HEADING.match(line)
        if heading:
            level = min(3, len(heading.group(1)))
            out.append('#' * level + ' ' + _inline_markdown(heading.group(2).strip()))
            i += 1
            continue
        if _HR.match(line):
            out.append('***')
            i += 1
            continue
        task = _TASK.match(line)
        if task:
            mark = '☑' if task.group(2).strip() else '☐'
            out.append(f'{_indent(task.group(1))}- {mark} {_inline_markdown(task.group(3).strip())}')
            i += 1
            continue
        bullet = _BULLET.match(line)
        if bullet:
            out.append(f'{_indent(bullet.group(1))}- {_inline_markdown(bullet.group(2).strip())}')
            i += 1
            continue
        ordered = _ORDERED.match(line)
        if ordered:
            out.append(f'{_indent(ordered.group(1))}{ordered.group(2)}. {_inline_markdown(ordered.group(3).strip())}')
            i += 1
            continue
        quote = _QUOTE.match(line)
        if quote:
            out.append('> ' + _inline_markdown(quote.group(1).strip()))
            i += 1
            continue
        out.append(_inline_markdown(line.rstrip()))
        i += 1
    result = '\n'.join(out)
    result = re.sub(r'\n{3,}', '\n\n', result)
    return result.strip('\n')


def clip(text: str, limit: int) -> str:
    """Shorten plain text to at most ``limit`` characters, preferring natural boundaries."""
    if limit <= 0:
        return ''
    if len(text) <= limit:
        return text
    window = text[:limit]
    for separator in ('\n\n', '\n'):
        index = window.rfind(separator)
        if index >= limit // 2:
            return window[:index].rstrip()
    ends = list(re.finditer(r'[。！？!?；;]', window))
    if ends and ends[-1].end() >= limit // 2:
        return window[:ends[-1].end()].rstrip()
    return window.rstrip() + '…'


def duration_text(ms) -> str:
    try:
        seconds = max(0, int(float(ms) / 1000))
    except (TypeError, ValueError):
        return ''
    if seconds < 60:
        return f'{seconds} 秒'
    minutes, seconds = divmod(seconds, 60)
    if minutes < 60:
        return f'{minutes} 分 {seconds:02d} 秒' if seconds else f'{minutes} 分钟'
    hours, minutes = divmod(minutes, 60)
    return f'{hours} 小时 {minutes} 分'


def notice_head(*, status: str, project: str = '', title: str = '', duration_ms=None) -> str:
    """Build a quiet breadcrumb header for notices.

    Successful notices show only ``project › title`` — no "任务完成" label and
    no duration.  Failure / interruption stay distinguishable with a symbol.
    ``duration_ms`` is accepted for backwards compatibility and ignored.
    """
    del duration_ms
    project = clip((project or '').strip(), 30)
    title = clip((title or '').strip(), 40)
    who = ' › '.join(part for part in (project, title) if part)
    prefix = STATUS_PREFIXES.get(status, '')
    if prefix:
        return prefix + (who or 'Codex')
    return who or 'Codex'


def compose_notice(*, status: str, project: str = '', title: str = '', answer: str = '',
                   duration_ms=None, error=None, budget: int = NOTICE_BUDGET) -> str:
    """Build a single-message QQ notice for a finished turn (excluding the trailing token line)."""
    head = notice_head(status=status, project=project, title=title, duration_ms=duration_ms)
    if status not in STATUS_PREFIXES:
        head = '▍' + head
    body = to_qq(answer or '').strip()
    if error:
        if isinstance(error, (dict, list)):
            error = json.dumps(error, ensure_ascii=False)
        detail = to_qq(str(error)).strip()
        if len(detail) > 300:
            detail = clip(detail, 300)
        body = f'错误信息：{detail}\n\n{body}' if body else f'错误信息：{detail}'
    if not body:
        body = '（没有文字回复，详细结果请到 Codex 查看）'
    full = f'{head}\n\n{body}\n\n{FOOTER_NOTICE}'
    if len(full) > budget:
        note = f'\n…（已截断，共 {len(body)} 字，回 6 查看历史记录）'
        overhead = len(head) + len(FOOTER_NOTICE) + len(note) + 6
        available = max(60, budget - overhead)
        body = clip(body, available) + note
        full = f'{head}\n\n{body}\n\n{FOOTER_NOTICE}'
    if len(full) > budget:
        full = clip(full, budget)
    return full