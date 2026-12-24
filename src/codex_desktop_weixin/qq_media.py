"""Rich QQ output: Markdown tables as PNG cards and inline model images.

The gateway's ACP reply is plain text only.  The official QQ bot API renders
``msg_type=7`` rich media as **image first, text below** (the ``content``
field appears under the picture inside the same bubble).  To preserve the
original reading order the splitter therefore:

* sends text *before* an image as its own text bubble (so the status header
  is always the very first thing in the reply);
* keeps everything else in exact Markdown reading order: every table /
  image is sent as its own standalone picture bubble at the position where
  it appears, with text before and after it in separate text bubbles (QQ
  allows only one media item per message, so two images can never share a
  bubble; each one gets its own bubble when its turn comes).

``build_notice_parts`` returns that sequence (or ``None`` when the answer has
no renderable rich content, in which case the caller keeps the plain-text
``compose_notice`` single message path unchanged).
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path

from qq_format import (
    _FENCE_OPEN,
    _IMAGE,
    _TABLE_SEP,
    _close_fence,
    _inline,
    _split_table_row,
    FOOTER_NOTICE,
    NOTICE_BUDGET,
    clip,
    notice_head,
    to_qq,
    to_qq_markdown,
)

MAX_IMAGE_BYTES = 10 * 1024 * 1024
MAX_REMOTE_BYTES = 8 * 1024 * 1024
REMOTE_TIMEOUT = 8
MAX_PARTS = 8                       # 单条通知最多拆成几条 QQ 消息（含图片）
MAX_TABLE_ROWS_PER_IMAGE = 60       # 超长表格拆成多张图片，表头重复
MEDIA_MAX_AGE = 7 * 24 * 3600       # 媒体缓存保留 7 天
MARKDOWN_BUDGET = 1900              # QQ Markdown 消息内容长度预算（单条）
MARKDOWN_FOOTER_RESERVE = 140       # 给底部提示预留的字符数
MARKDOWN_FOOTER_NOTICE = ('> **💬 引用本条**：直接回复 = 发给该对话 · '
                          '回 `6` 查看历史记录 · 发「菜单」切换对话')
MARKDOWN_IMAGE_ESTIMATE = 190       # 每张内嵌图片 Markdown 语法预留字符数
MARKDOWN_MAX_WIDTH = 720            # 内嵌图片最大显示宽度（px）
MARKDOWN_MAX_HEIGHT = 2000          # 内嵌图片最大显示高度（px）

_FONT_CANDIDATES = (
    os.environ.get('CODEX_QQ_FONT', ''),
    '/usr/share/fonts/truetype/wqy/wqy-zenhei.ttc',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf',
)

# Symbols the CJK font lacks get a readable text stand-in instead of tofu.
_EMOJI_MAP = {
    '✅': '√', '✔': '√', '☑': '√', '✓': '√',
    '❌': '×', '✗': '×', '✘': '×', '✖': '×',
    '⚠': '▲', '🟢': '●', '🟡': '●', '🔴': '●', '🟠': '●', '🔵': '●', '🟣': '●',
    '⚪': '○', '⚫': '●', '▸': '▶', '▹': '▶', '•': '·', '‧': '·',
    '➡': '→', '⬅': '←', '⬆': '↑', '⬇': '↓',
    '⭐': '★', '🌟': '★', '❓': '?', '❔': '?', '❗': '!', '❕': '!',
}

_MIME_BY_FORMAT = {
    'PNG': ('image/png', '.png'),
    'JPEG': ('image/jpeg', '.jpg'),
    'GIF': ('image/gif', '.gif'),
    'WEBP': ('image/webp', '.webp'),
    'BMP': ('image/bmp', '.bmp'),
}

_FONT_PATH = 'unset'
_CMAP_CACHE: dict = {}


# ---------------------------------------------------------------------------
# Fonts / glyph helpers
# ---------------------------------------------------------------------------

def primary_font_path() -> str:
    """Best installed CJK-capable font file (cached)."""
    global _FONT_PATH
    if _FONT_PATH == 'unset':
        _FONT_PATH = ''
        for candidate in _FONT_CANDIDATES:
            if candidate and Path(candidate).is_file():
                _FONT_PATH = candidate
                break
    return _FONT_PATH


def _load_cmap(font_path: str):
    """Set of supported code points, or None when fontTools is unavailable."""
    if font_path in _CMAP_CACHE:
        return _CMAP_CACHE[font_path]
    cmap = None
    try:
        from fontTools.ttLib import TTFont

        font = TTFont(font_path, fontNumber=0, lazy=True)
        cmap = frozenset(font.getBestCmap() or ())
        font.close()
    except Exception:
        cmap = None
    _CMAP_CACHE[font_path] = cmap
    return cmap


def _clean_cell(text, cmap) -> str:
    text = str(text if text is not None else '').replace('\t', ' ').replace('\r', '')
    out = []
    for ch in text:
        code = ord(ch)
        if code in (0xFE0E, 0xFE0F, 0x200B, 0x200C, 0x200D):
            continue
        if ch == '\n':
            out.append(ch)
            continue
        mapped = _EMOJI_MAP.get(ch)
        if mapped is not None:
            out.append(mapped)
            continue
        if cmap is None or code in cmap or ch.isspace():
            out.append(ch)
        # unsupported emoji / rare glyph: drop rather than render tofu
    return ''.join(out).strip()


# ---------------------------------------------------------------------------
# Markdown table rendering
# ---------------------------------------------------------------------------

def _wrap_cell(text: str, font, max_width: float) -> list:
    """Wrap one table cell into lines no wider than ``max_width`` pixels."""
    lines = []
    line_height_tokens = re.compile(r'[A-Za-z0-9_@#%+=.,:;/\\\'"(){}\[\]<>-]+|\s+|.', re.S)
    for raw in str(text).split('\n'):
        raw = raw.rstrip()
        if not raw:
            lines.append('')
            continue
        current = ''
        for token in line_height_tokens.findall(raw):
            if token.isspace():
                if current and font.getlength(current + ' ') <= max_width:
                    current += ' '
                continue
            trial = current + token
            if font.getlength(trial) <= max_width:
                current = trial
                continue
            if current:
                lines.append(current.rstrip())
                current = ''
            if font.getlength(token) <= max_width:
                current = token
                continue
            for ch in token:
                if current and font.getlength(current + ch) > max_width:
                    lines.append(current)
                    current = ch
                else:
                    current += ch
        lines.append(current.rstrip())
    while len(lines) > 1 and not lines[-1]:
        lines.pop()
    return lines or ['']


def _fit_row(row, ncols):
    row = list(row)[:ncols]
    return row + [''] * (ncols - len(row))


def _render_table_png(table: dict, path) -> None:
    """Render a parsed Markdown table to a rounded-card PNG at ``path``."""
    from PIL import Image, ImageDraw, ImageFont

    font_path = primary_font_path()
    if not font_path:
        raise RuntimeError('no CJK font available')
    cmap = _load_cmap(font_path)

    header = [_clean_cell(cell, cmap) for cell in table.get('header', [])]
    raw_rows = [[_clean_cell(cell, cmap) for cell in row] for row in table.get('rows', [])]
    ncols = max([len(header)] + [len(row) for row in raw_rows] + [1])
    header = _fit_row(header, ncols)
    rows = [_fit_row(row, ncols) for row in raw_rows]
    aligns = list(table.get('aligns') or [])[:ncols]
    aligns += ['left'] * (ncols - len(aligns))

    body_size, head_size = 30, 31
    body_font = ImageFont.truetype(font_path, body_size)
    head_font = ImageFont.truetype(font_path, head_size)
    pad_x, pad_y = 20, 16
    line_h_body = int(body_size * 1.5)
    line_h_head = int(head_size * 1.5)
    margin = 30
    max_table_w = 1260
    max_col = 560

    natural = []
    for col in range(ncols):
        widths = [head_font.getlength(header[col])]
        widths += [body_font.getlength(part) for row in rows for part in row[col].split('\n')]
        natural.append(int(max(widths)) + 2 * pad_x)
    min_col = max(72, min(120, max_table_w // max(1, ncols)))
    widths = [max(min_col, min(max_col, w)) for w in natural]
    excess = sum(widths) - max_table_w
    while excess > 0:
        idx = max(range(ncols), key=lambda i: widths[i])
        if widths[idx] <= min_col:
            break
        step = max(1, min(excess, max(1, (widths[idx] - min_col) // 6)))
        widths[idx] -= step
        excess -= step

    header_lines = [_wrap_cell(header[c], head_font, max(20, widths[c] - 2 * pad_x)) for c in range(ncols)]
    row_lines = [[_wrap_cell(row[c], body_font, max(20, widths[c] - 2 * pad_x)) for c in range(ncols)] for row in rows]
    head_h = max(len(lines) for lines in header_lines) * line_h_head + 2 * pad_y
    row_heights = [max(len(lines) for lines in row) * line_h_body + 2 * pad_y for row in row_lines]

    table_w = sum(widths)
    total_w = table_w + 2 * margin
    total_h = 2 * margin + head_h + sum(row_heights)

    background = '#EEF2F7'
    header_bg = '#1E3A8A'
    zebra = '#F6F9FC'
    separator = '#E3EBF4'
    body_text = '#1F2937'
    border = '#D3DDE9'
    radius = 22

    canvas = Image.new('RGB', (total_w, total_h), background)
    layer = Image.new('RGB', (total_w, total_h), '#FFFFFF')
    paint = ImageDraw.Draw(layer)
    x0, y0, x1, y1 = margin, margin, total_w - margin, total_h - margin

    # header band + zebra rows (clipped by the rounded card mask below)
    paint.rectangle((x0, y0, x1, y0 + head_h), fill=header_bg)
    y = y0 + head_h
    for index, row_h in enumerate(row_heights):
        if index % 2 == 1:
            paint.rectangle((x0, y, x1, y + row_h), fill=zebra)
        y += row_h
        if index < len(row_heights) - 1:
            paint.rectangle((x0, y - 1, x1, y + 1), fill=separator)
    # light column separators in the body area
    y_body_end = y0 + head_h + sum(row_heights)
    x = x0
    for col in range(ncols - 1):
        x += widths[col]
        paint.rectangle((x - 1, y0 + head_h, x + 1, y_body_end), fill=separator)

    mask = Image.new('L', (total_w, total_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((x0, y0, x1, y1), radius=radius, fill=255)
    canvas.paste(layer, (0, 0), mask)
    draw = ImageDraw.Draw(canvas)

    def draw_cell(text_lines, col_x, col_w, top, line_h, font, fill, align, bold=False):
        cell_h = len(text_lines) * line_h
        center_y = top + cell_h / 2
        text_w = max(1, col_w - 2 * pad_x)
        for index, line in enumerate(text_lines):
            line_center = top + index * line_h + line_h / 2
            if align == 'center':
                ax = col_x + col_w / 2
                anchor = 'mm'
            elif align == 'right':
                ax = col_x + col_w - pad_x
                anchor = 'rm'
            else:
                ax = col_x + pad_x
                anchor = 'lm'
            kwargs = {'font': font, 'fill': fill, 'anchor': anchor}
            if bold:
                kwargs['stroke_width'] = 1
                kwargs['stroke_fill'] = fill
            draw.text((ax, line_center), line, **kwargs)

    col_x = x0
    header_top = y0 + pad_y
    for col in range(ncols):
        draw_cell(header_lines[col], col_x, widths[col], header_top, line_h_head, head_font,
                  '#FFFFFF', aligns[col], bold=True)
        col_x += widths[col]
    y = y0 + head_h
    for row, row_h in zip(row_lines, row_heights):
        col_x = x0
        for col in range(ncols):
            draw_cell(row[col], col_x, widths[col], y + pad_y, line_h_body, body_font,
                      body_text, aligns[col])
            col_x += widths[col]
        y += row_h

    draw.rounded_rectangle((x0, y0, x1, y1), radius=radius, outline=border, width=2)

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(path.name + '.tmp')
    canvas.save(temp, format='PNG', optimize=True)
    os.replace(temp, path)


# ---------------------------------------------------------------------------
# Media cache / image resolution
# ---------------------------------------------------------------------------

def ensure_media_dir(media_dir) -> Path:
    media = Path(media_dir)
    media.mkdir(parents=True, exist_ok=True, mode=0o700)
    cutoff = time.time() - MEDIA_MAX_AGE
    try:
        for entry in media.iterdir():
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                try:
                    entry.unlink()
                except OSError:
                    pass
    except OSError:
        pass
    return media


def _image_info_from_bytes(data: bytes, *, key: str, media_dir, source_path=None):
    """Validate image bytes and return an image element dict (or None)."""
    if not data or len(data) > MAX_IMAGE_BYTES:
        return None
    try:
        from PIL import Image
    except Exception:  # pragma: no cover - Pillow is installed on the server
        Image = None
    fmt = None
    if Image is not None:
        try:
            with Image.open(io.BytesIO(data)) as probe:
                fmt = (probe.format or '').upper()
                width, height = probe.size
                if width * height > 40_000_000:
                    return None
                probe.verify()
        except Exception:
            return None
    else:
        if data[:8] == b'\x89PNG\r\n\x1a\n':
            fmt = 'PNG'
        elif data[:2] == b'\xff\xd8':
            fmt = 'JPEG'
        elif data[:6] in (b'GIF87a', b'GIF89a'):
            fmt = 'GIF'
        else:
            return None

    if source_path is not None and fmt in _MIME_BY_FORMAT:
        mime, _ = _MIME_BY_FORMAT[fmt]
        return {'kind': 'image', 'path': str(source_path), 'mime': mime, 'name': Path(source_path).name}
    if media_dir is None:
        return None
    if Image is None:
        return None

    mime, ext, payload = None, None, None
    if fmt in _MIME_BY_FORMAT and len(data) <= 6 * 1024 * 1024:
        mime, ext = _MIME_BY_FORMAT[fmt]
        payload = data
    else:
        try:
            with Image.open(io.BytesIO(data)) as image:
                if getattr(image, 'is_animated', False):
                    image.seek(0)
                converted = image.convert('RGBA') if image.mode in ('RGBA', 'LA', 'P') else image.convert('RGB')
                buffer = io.BytesIO()
                converted.save(buffer, format='PNG', optimize=True)
                payload = buffer.getvalue()
                mime, ext = 'image/png', '.png'
        except Exception:
            return None
    if not payload or len(payload) > MAX_IMAGE_BYTES:
        return None
    media = ensure_media_dir(media_dir)
    digest = hashlib.sha1(key.encode('utf-8')).hexdigest()[:20]
    path = media / f'img-{digest}{ext}'
    if not path.exists():
        temp = path.with_name(path.name + '.tmp')
        temp.write_bytes(payload)
        os.replace(temp, path)
    return {'kind': 'image', 'path': str(path), 'mime': mime, 'name': path.name}


def _image_from_local(target: str, cwd, home, media_dir):
    if not target or target.startswith(('http://', 'https://', 'data:')):
        return None
    if target.startswith('file://'):
        parsed = urllib.parse.urlparse(target)
        path = Path(urllib.request.url2pathname(parsed.path))
    else:
        path = Path(target).expanduser()
        if not path.is_absolute():
            if not cwd:
                return None
            path = Path(cwd) / path
    try:
        resolved = path.resolve(strict=True)
        home_root = Path(home).resolve()
        if not resolved.is_relative_to(home_root) or not resolved.is_file():
            return None
        if resolved.stat().st_size > MAX_IMAGE_BYTES:
            return None
        data = resolved.read_bytes()
    except (OSError, PermissionError, ValueError):
        return None
    return _image_info_from_bytes(data, key='local:' + str(resolved), media_dir=media_dir, source_path=resolved)


def _image_from_url(url: str, media_dir):
    if not re.match(r'^https?://', url, re.I):
        return None
    media = ensure_media_dir(media_dir)
    key = 'url:' + url
    digest = hashlib.sha1(key.encode('utf-8')).hexdigest()[:20]
    for cached in media.glob(f'img-{digest}.*'):
        suffix = cached.suffix.lower()
        mime = {'.png': 'image/png', '.jpg': 'image/jpeg', '.gif': 'image/gif',
                '.webp': 'image/webp', '.bmp': 'image/bmp'}.get(suffix, 'image/png')
        try:
            data = cached.read_bytes()
            info = _image_info_from_bytes(data, key=key, media_dir=media_dir)
            if info is not None and Path(info['path']).name == cached.name:
                return info
        except OSError:
            pass
    request = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (compatible; CodexQQ/0.6)'})
    try:
        with urllib.request.urlopen(request, timeout=REMOTE_TIMEOUT) as response:
            content_type = (response.headers.get('Content-Type') or '').split(';')[0].strip().lower()
            if content_type and not content_type.startswith('image/'):
                return None
            data = response.read(MAX_REMOTE_BYTES + 1)
    except Exception:
        return None
    if len(data) > MAX_REMOTE_BYTES:
        return None
    return _image_info_from_bytes(data, key=key, media_dir=media_dir)


def _image_from_data_uri(target: str, media_dir):
    match = re.match(r'^data:(image/[A-Za-z0-9.+-]+);base64,(.+)$', target, re.S)
    if not match:
        return None
    raw = re.sub(r'\s+', '', match.group(2))
    if len(raw) > MAX_IMAGE_BYTES * 2:
        return None
    try:
        data = base64.b64decode(raw, validate=True)
    except Exception:
        return None
    return _image_info_from_bytes(data, key='data:' + hashlib.sha1(data).hexdigest(), media_dir=media_dir)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------

def _build_table(header_line: str, sep_line: str, raw_rows: list) -> dict:
    header = [_inline(cell) for cell in _split_table_row(header_line)]
    sep_cells = _split_table_row(sep_line)
    aligns = []
    for index in range(len(header)):
        token = (sep_cells[index] if index < len(sep_cells) else '---').strip()
        if token.startswith(':') and token.endswith(':'):
            aligns.append('center')
        elif token.endswith(':'):
            aligns.append('right')
        else:
            aligns.append('left')
    rows = [[_inline(cell) for cell in _split_table_row(raw)] for raw in raw_rows]
    return {'header': header, 'aligns': aligns, 'rows': rows}


def _table_chunks(table: dict) -> list:
    rows = table.get('rows') or []
    if not rows or len(rows) <= MAX_TABLE_ROWS_PER_IMAGE:
        return [table]
    return [
        {'header': table['header'], 'aligns': table['aligns'],
         'rows': rows[index:index + MAX_TABLE_ROWS_PER_IMAGE]}
        for index in range(0, len(rows), MAX_TABLE_ROWS_PER_IMAGE)
    ]


def _table_markdown(table: dict) -> str:
    columns = max([len(table.get('header') or [])] + [len(r) for r in table.get('rows') or []] + [1])

    def row_line(cells):
        cells = _fit_row(cells, columns)
        return '| ' + ' | '.join(str(cell).replace('|', '\\|') for cell in cells) + ' |'

    lines = [row_line(table.get('header') or []), '|' + '|'.join(['---'] * columns) + '|']
    lines += [row_line(row) for row in table.get('rows') or []]
    return '\n'.join(lines)


def _table_image(table: dict, media_dir):
    if media_dir is None:
        return None
    try:
        media = ensure_media_dir(media_dir)
        payload = json.dumps([table['header'], table['aligns'], table['rows']],
                             ensure_ascii=False, sort_keys=True)
        digest = hashlib.sha1(payload.encode('utf-8')).hexdigest()[:20]
        path = media / f'table-{digest}.png'
        if not path.exists():
            _render_table_png(table, path)
        return {'kind': 'image', 'path': str(path), 'mime': 'image/png', 'name': 'table.png'}
    except Exception as error:
        print('table-render-fallback', type(error).__name__, flush=True)
        return None


def _answer_elements(answer: str, *, cwd=None, media_dir=None, extra_images=(), home=None,
                     text_formatter=None, render_tables=True) -> list:
    """Split a Markdown answer into ordered text / image elements."""
    home_root = Path(home or Path.home()).resolve()
    media = Path(media_dir) if media_dir is not None else None
    formatter = text_formatter or to_qq
    elements: list = []
    seen: set = set()
    text_buf: list = []

    def flush_text():
        if not text_buf:
            return
        raw = '\n'.join(text_buf)
        text_buf.clear()
        formatted = formatter(raw).strip('\n')
        if formatted.strip():
            elements.append({'kind': 'text', 'text': formatted})

    def add_image(info, alt: str = '图片') -> bool:
        if not info or info['path'] in seen:
            return False
        seen.add(info['path'])
        info = dict(info)
        info['alt'] = (alt or '图片').strip() or '图片'
        elements.append(info)
        return True

    def resolve(target: str):
        try:
            if target.startswith('data:'):
                return _image_from_data_uri(target, media)
            if re.match(r'^https?://', target, re.I):
                return _image_from_url(target, media)
            return _image_from_local(target, cwd, home_root, media)
        except Exception:
            return None

    lines = (answer or '').replace('\r\n', '\n').replace('\r', '\n').split('\n')
    total = len(lines)
    index = 0
    fence = None
    while index < total:
        line = lines[index]
        if fence:
            text_buf.append(line)
            if _close_fence(line, fence):
                fence = None
            index += 1
            continue
        opening = _FENCE_OPEN.match(line)
        if opening:
            fence = opening.group(1)
            text_buf.append(line)
            index += 1
            continue
        if index + 1 < total and '|' in line and _TABLE_SEP.match(lines[index + 1]):
            if not render_tables:
                text_buf.append(line)
                index += 1
                continue
            flush_text()
            header_line, sep_line = line, lines[index + 1]
            cursor = index + 2
            raw_rows = []
            while (cursor < total and lines[cursor].strip() and '|' in lines[cursor]
                   and not _FENCE_OPEN.match(lines[cursor])):
                raw_rows.append(lines[cursor])
                cursor += 1
            table = _build_table(header_line, sep_line, raw_rows)
            for chunk in _table_chunks(table):
                info = _table_image(chunk, media)
                if info is not None:
                    add_image(info, alt='表格')
                else:
                    fallback = to_qq(_table_markdown(chunk)).strip('\n')
                    if fallback.strip():
                        elements.append({'kind': 'text', 'text': fallback})
            index = cursor
            continue
        matches = list(_IMAGE.finditer(line))
        if matches:
            position = 0
            for match in matches:
                before = line[position:match.start()]
                if before.strip('\n'):
                    text_buf.append(before)
                info = resolve(match.group(2))
                if info is not None:
                    flush_text()
                    add_image(info, alt=match.group(1).strip() or '图片')
                else:
                    text_buf.append(match.group(0))
                position = match.end()
            tail = line[position:]
            if tail:
                text_buf.append(tail)
            index += 1
            continue
        text_buf.append(line)
        index += 1
    flush_text()

    for target in extra_images or ():
        try:
            info = _image_from_local(target, cwd, home_root, media)
        except Exception:
            info = None
        if info is not None:
            add_image(info, alt='生成图片')
    return elements


def _chunk_text(text: str, limit: int) -> list:
    """Split formatted plain text into messages of at most ``limit`` characters."""
    text = (text or '').strip('\n')
    if not text.strip():
        return []
    chunks = []
    rest = text
    while len(rest) > limit:
        window = rest[:limit]
        cut = window.rfind('\n\n')
        if cut < limit // 2:
            cut = window.rfind('\n')
        if cut < limit // 2:
            cut = limit - 1
        piece = rest[:cut].rstrip('\n')
        if piece.strip():
            chunks.append(piece)
        rest = rest[cut:].lstrip('\n')
    if rest.strip():
        chunks.append(rest.rstrip('\n'))
    return chunks




def attach_reference(parts: list, token: str) -> list:
    """Append the journal reference line (``引用标识：<token>``) to the last bubble's text."""
    line = '引用标识：' + str(token)
    if not parts:
        parts.append({'kind': 'text', 'text': line})
        return parts
    last = parts[-1]
    if last.get('kind') == 'text':
        last['text'] = last.get('text', '').rstrip('\n') + '\n' + line
    else:
        caption = (last.get('caption') or '').rstrip('\n')
        last['caption'] = (caption + '\n' if caption else '') + line
    return parts


def _display_dimensions(path):
    """Return (width, height) scaled for inline Markdown display, or (None, None)."""
    try:
        from PIL import Image
        with Image.open(path) as image:
            width, height = image.size
    except Exception:
        return None, None
    if width <= 0 or height <= 0:
        return None, None
    scale = min(1.0, MARKDOWN_MAX_WIDTH / width, MARKDOWN_MAX_HEIGHT / height)
    return max(1, int(round(width * scale))), max(1, int(round(height * scale)))


def _safe_alt(text) -> str:
    value = re.sub(r'[\[\]\r\n#]', ' ', str(text or '')).strip()
    value = re.sub(r'\s+', ' ', value)
    if len(value) > 30:
        value = value[:30].rstrip()
    return value or '图片'


def _split_fenced_block(block: str, limit: int) -> list:
    """Split an oversized fenced code block into self-contained fenced chunks."""
    lines = block.split('\n')
    opening = _FENCE_OPEN.match(lines[0])
    marker = opening.group(1) if opening else '```'
    has_close = len(lines) > 1 and _close_fence(lines[-1], marker)
    body = lines[1:-1] if has_close else lines[1:]
    prefix = lines[0] + '\n'
    suffix = '\n' + marker
    available = limit - len(prefix) - len(suffix)
    if available < 20:
        # Pathological opening line/marker: fall back to plain prose splitting.
        return [block[i:i + limit] for i in range(0, len(block), limit)]
    pieces, current, current_len = [], [], 0

    def flush():
        nonlocal current, current_len
        if current:
            pieces.append(prefix + '\n'.join(current) + suffix)
            current = []
            current_len = 0

    for line in body:
        if len(line) > available:
            flush()
            for start in range(0, len(line), available):
                pieces.append(prefix + line[start:start + available] + suffix)
            continue
        extra = len(line) + (1 if current else 0)
        if current and current_len + extra > available:
            flush()
            extra = len(line)
        current.append(line)
        current_len += extra
    flush()
    return pieces or ([prefix.rstrip('\n') + suffix] if len(prefix) + len(suffix) <= limit else [block[:limit]])


def split_markdown_text(text: str, limit: int = MARKDOWN_BUDGET) -> list:
    """Split interactive native Markdown into QQ-sized messages.

    Paragraph and line boundaries are preferred; fenced code blocks larger
    than ``limit`` are closed and reopened so every bubble renders on its own.
    """
    text = (text or '').strip('\n')
    if not text.strip():
        return []
    limit = max(120, int(limit))
    if len(text) <= limit:
        return [text]

    # Top-level blocks: blank-line-separated paragraphs and complete code fences.
    raw_blocks, buf, fence = [], [], None

    def flush_buffer():
        nonlocal buf
        if buf:
            raw_blocks.append('\n'.join(buf))
            buf = []

    for line in text.split('\n'):
        if fence is not None:
            buf.append(line)
            if _close_fence(line, fence):
                fence = None
                flush_buffer()
            continue
        if not line.strip():
            flush_buffer()
            continue
        opening = _FENCE_OPEN.match(line)
        if opening:
            flush_buffer()
            buf = [line]
            fence = opening.group(1)
            continue
        buf.append(line)
    flush_buffer()

    units = []
    for block in raw_blocks:
        is_fence = bool(_FENCE_OPEN.match(block.split('\n', 1)[0]))
        if len(block) <= limit:
            units.append(block)
        elif is_fence:
            units.extend(_split_fenced_block(block, limit))
        else:
            line_buf, line_len = [], 0
            for line in block.split('\n'):
                if len(line) > limit:
                    if line_buf:
                        units.append('\n'.join(line_buf))
                        line_buf, line_len = [], 0
                    units.extend(line[i:i + limit] for i in range(0, len(line), limit))
                    continue
                extra = len(line) + (1 if line_buf else 0)
                if line_buf and line_len + extra > limit:
                    units.append('\n'.join(line_buf))
                    line_buf, line_len = [], 0
                    extra = len(line)
                line_buf.append(line)
                line_len += extra
            if line_buf:
                units.append('\n'.join(line_buf))

    chunks, current, current_len = [], [], 0
    for unit in units:
        if not unit.strip():
            continue
        extra = len(unit) + (2 if current else 0)
        if current and current_len + extra > limit:
            chunks.append('\n\n'.join(current))
            current, current_len = [], 0
            extra = len(unit)
        current.append(unit)
        current_len += extra
    if current:
        chunks.append('\n\n'.join(current))
    return chunks or [text[:limit]]


def build_markdown_notices(*, status, project='', title='', answer='', duration_ms=None,
                           error=None, cwd=None, extra_images=(), media_dir=None, home=None,
                           budget: int = MARKDOWN_BUDGET):
    """Build one or more QQ native Markdown messages with optional inline image placeholders.

    Returns a list of notices (even for text-only replies, so headings, lists,
    emphasis, links, code and GFM tables render natively in QQ)::

        {'content': str, 'images': [{'placeholder': '{{QQIMG:0}}', 'path': ...,
         'mime': ..., 'name': ..., 'alt': ..., 'width': ..., 'height': ...}]}

    GFM tables are left in the Markdown untouched (QQ renders them natively).
    Local/model images are resolved by the existing parser and become inline
    ``![alt #Wpx #Hpx](qqbot-media://...)`` images inside the same Markdown
    message, preserving exact reading order and allowing multiple images in
    one bubble.
    """
    if media_dir is None:
        media_dir = Path(tempfile.gettempdir()) / 'codex-qq-media'
    elements = _answer_elements(answer, cwd=cwd, media_dir=media_dir,
                                extra_images=extra_images, home=home,
                                text_formatter=to_qq_markdown,
                                render_tables=False)
    head = notice_head(status=status, project=project, title=title, duration_ms=duration_ms)
    if status not in ('failed', 'interrupted'):
        head = '📌 ' + head
    blocks = [{'kind': 'text', 'text': f'### {head}\n\n---'}]
    if error:
        if isinstance(error, (dict, list)):
            error = json.dumps(error, ensure_ascii=False)
        detail = to_qq(str(error)).strip()
        if len(detail) > 300:
            detail = clip(detail, 300)
        blocks.append({'kind': 'text', 'text': f'错误信息：{detail}'})
    for element in elements:
        if element['kind'] == 'text':
            if element['text'].strip():
                blocks.append({'kind': 'text', 'text': element['text']})
        else:
            width, height = _display_dimensions(element['path'])
            blocks.append({'kind': 'image', 'element': element,
                           'width': width, 'height': height})
    if len(blocks) == 1:
        blocks.append({'kind': 'text', 'text': '（没有文字回复，详细结果请到 Codex 查看）'})

    pack_budget = max(240, budget - MARKDOWN_FOOTER_RESERVE)
    groups: list = []
    current: list = []
    current_len = 0

    def block_cost(block):
        return MARKDOWN_IMAGE_ESTIMATE if block['kind'] == 'image' else len(block['text'])

    for block in blocks:
        if block['kind'] == 'text':
            chunks = _chunk_text(block['text'], max(80, pack_budget - 2))
            if not chunks:
                continue
            items = [{'kind': 'text', 'text': chunk} for chunk in chunks]
        else:
            items = [block]
        for item in items:
            separator = 2 if current else 0
            cost = block_cost(item)
            if current and current_len + separator + cost > pack_budget:
                groups.append(current)
                current = []
                current_len = 0
                separator = 0
            current.append(item)
            current_len += separator + cost
    if current:
        groups.append(current)
    if not groups:
        return None

    notices = []
    image_index = 0
    for group in groups:
        content_parts = []
        images = []
        for block in group:
            if block['kind'] == 'text':
                content_parts.append(block['text'])
                continue
            placeholder = f'{{{{QQIMG:{image_index}}}}}'
            image_index += 1
            element = block['element']
            images.append({
                'placeholder': placeholder,
                'path': element['path'],
                'mime': element.get('mime', 'image/png'),
                'name': element.get('name') or Path(element['path']).name,
                'alt': _safe_alt(element.get('alt') or '图片'),
                'width': block.get('width'),
                'height': block.get('height'),
            })
            content_parts.append(placeholder)
        notices.append({'content': '\n\n'.join(content_parts), 'images': images})
    return notices


def render_markdown_notice(notice: dict, resolve_url) -> str:
    """Expand a notice template replacing image placeholders with Markdown images."""
    content = notice.get('content') or ''
    for image in notice.get('images') or []:
        url = resolve_url(image)
        if not url:
            raise ValueError('markdown image upload returned no url')
        width, height = image.get('width'), image.get('height')
        dims = f' #{int(width)}px #{int(height)}px' if width and height else ''
        alt = _safe_alt(image.get('alt') or '图片')
        content = content.replace(image['placeholder'], f'![{alt}{dims}]({url})')
    return content


def attach_markdown_reference(notices: list, token: str = '') -> list:
    """Append the formatted Markdown footer hint to the last notice.

    Quote routing relies on journal ``kind=message`` links keyed by QQ
    message id, so no visible reference token is appended any more.  The
    ``token`` argument is accepted for backwards compatibility.
    """
    del token
    if not notices:
        notices.append({'content': MARKDOWN_FOOTER_NOTICE, 'images': []})
        return notices
    last = notices[-1]
    content = (last.get('content') or '').rstrip('\n')
    last['content'] = ((content + '\n\n---\n' if content else '')
                       + MARKDOWN_FOOTER_NOTICE)
    return notices


def build_notice_parts(*, status, project='', title='', answer='', duration_ms=None, error=None,
                       cwd=None, extra_images=(), media_dir=None, home=None,
                       budget: int = NOTICE_BUDGET, max_parts: int = MAX_PARTS):
    """Return ordered bubbles ``[{'kind': 'text'|'image', ...}]`` or ``None``.

    Each part is one QQ message/bubble:

    * ``{'kind': 'text', 'text': str}`` — plain text message.
    * ``{'kind': 'image', 'path': str, 'mime': str, 'name': str, 'caption': str}``
      — ``msg_type=7`` rich media message; QQ shows the picture first and
      ``caption`` underneath it inside the same bubble.

    Parts are emitted strictly in original Markdown reading order: text
    before an image becomes text bubble(s) (status header always at the very
    top), then each image is sent as its own standalone picture bubble when
    its turn comes, then following text continues in text bubbles.  When the
    reply ends with an image, the footer/reference line rides in that image
    bubble's caption.
    ``None`` means the answer has no tables/images that can be sent as media;
    the caller then keeps the original single-message plain-text notice.
    """
    if media_dir is None:
        media_dir = Path(tempfile.gettempdir()) / 'codex-qq-media'
    elements = _answer_elements(answer, cwd=cwd, media_dir=media_dir,
                                extra_images=extra_images, home=home)
    if not any(element['kind'] == 'image' for element in elements):
        return None
    head = notice_head(status=status, project=project, title=title, duration_ms=duration_ms)
    if status == 'completed':
        head = '▍' + head
    if error:
        if isinstance(error, (dict, list)):
            error = json.dumps(error, ensure_ascii=False)
        detail = to_qq(str(error)).strip()
        if len(detail) > 300:
            detail = clip(detail, 300)
        elements.insert(0, {'kind': 'text', 'text': f'错误信息：{detail}'})

    total_chars = sum(len(el['text']) for el in elements if el['kind'] == 'text')
    max_content = max(1, max_parts - 1)      # 留一条余量给收尾 footer / token
    parts: list = []
    pending: list = [head]
    truncated = False

    def flush_pending():
        nonlocal truncated
        raw = '\n\n'.join(item for item in pending if item and item.strip())
        pending.clear()
        if not raw.strip():
            return
        for chunk in _chunk_text(raw, budget):
            if len(parts) >= max_content:
                truncated = True
                return
            parts.append({'kind': 'text', 'text': chunk})

    for element in elements:
        if truncated:
            break
        if element['kind'] == 'text':
            if element['text'].strip():
                pending.append(element['text'])
            continue
        # Reached an image: flush the text accumulated before it as its own
        # bubble(s), then send this image standalone at its place in the order.
        flush_pending()
        if truncated:
            break
        if len(parts) >= max_content:
            truncated = True
            break
        parts.append({
            'kind': 'image',
            'path': element['path'],
            'mime': element.get('mime', 'image/png'),
            'name': element.get('name') or Path(element['path']).name,
            'caption': '',
        })
    if not truncated and pending:
        flush_pending()
    if not parts:
        return None

    if truncated:
        note = f'…（已截断，共 {total_chars} 字，回 6 查看历史记录）'
        parts.append({'kind': 'text', 'text': note + '\n\n' + FOOTER_NOTICE})
        return parts

    last = parts[-1]
    if last['kind'] == 'text':
        if len(last['text']) + 2 + len(FOOTER_NOTICE) <= budget:
            last['text'] = last['text'].rstrip('\n') + '\n\n' + FOOTER_NOTICE
        elif len(parts) < max_parts:
            parts.append({'kind': 'text', 'text': FOOTER_NOTICE})
        else:
            last['text'] = (clip(last['text'], max(40, budget - 2 - len(FOOTER_NOTICE)))
                            + '\n\n' + FOOTER_NOTICE)
    else:
        caption = last.get('caption') or ''
        if not caption:
            last['caption'] = FOOTER_NOTICE
        elif len(caption) + 2 + len(FOOTER_NOTICE) <= budget:
            last['caption'] = caption.rstrip('\n') + '\n\n' + FOOTER_NOTICE
        elif len(parts) < max_parts:
            parts.append({'kind': 'text', 'text': FOOTER_NOTICE})
        else:
            last['caption'] = (clip(caption, max(40, budget - 2 - len(FOOTER_NOTICE)))
                               + '\n\n' + FOOTER_NOTICE)
    return parts