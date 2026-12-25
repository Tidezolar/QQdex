<div align="center">

<img src="assets/icon.png" width="132" alt="QQdex logo">

# QQdex

**English** | [简体中文](README.zh-CN.md)

### Run Codex on your Linux server. Follow up from QQ.

Connect your server's existing **Codex app-server** to a private QQ bot: get notified when tasks finish, read native Markdown replies with tables, code and inline images on your phone, and reply to any bubble to continue the same conversation.

[![Linux](https://img.shields.io/badge/Linux-x64-333333?logo=linux&logoColor=white)](docs/linux.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](docs/linux.md)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Signature feature](#-signature-feature-native-qq-markdown-with-inline-images) · [More features](#more-features) · [Quick start](#quick-start-in-qq) · [How it works](#how-it-works) · [Versioning & rollback](#versioning--rollback) · [Linux docs](docs/linux.md)

</div>

---

## ✨ Signature feature: native QQ Markdown with inline images

**The core idea of this project:** Codex replies are already Markdown. The adapter no longer flattens them to plain text or renders tables/replies as images — it sends them directly as **native QQ Markdown (`msg_type=2`)**: headings, bold/italic, strikethrough, inline code, code blocks, lists, quotes, links, dividers and **GFM tables** are all rendered natively by QQ.

<a href="assets/showcase.jpg"><img src="assets/showcase.jpg" width="360" alt="QQdex in QQ: one native Markdown bubble with headings, a GFM table, code and inline images"></a>

- **Every completion notice** (text-only or with tables/images) uses QQ native Markdown: tables stay in GFM syntax and render in place; images are uploaded as QQ material images and **embedded inline in original reading order** via `![alt #Wpx #Hpx](qqbot-media://...)`. Text, tables and multiple images share **one single QQ bubble** in exact order.
- **Every interactive status reply and history message** also uses QQ native Markdown: menus, project/thread/recent lists, directory browser, confirmations, status, help, send receipts, errors and conversation history are sent directly to QQ and keep their Markdown layout. History preserves the original headings, emphasis, lists, quotes, code and tables.

**Text + multiple images in ONE QQ bubble**

QQ allows a single Markdown message to mix rich text and several images, as long as the images are Markdown references to QQ material images (`qqbot-media://image/v1/<token>`). The monitor builds one native Markdown message per reply:

- The quiet breadcrumb header (`### 📌 project › title`) is always the first line — no "task completed" label and no elapsed seconds; failures/interruptions are distinguished only by a `⚠️` / `⏸️` prefix. A thin gray divider (`---`) separates the header from the answer.
- The footer hint is a Markdown blockquote (``> **💬 引用本条**：直接回复 = 发给该对话 · 回 `6` 查看历史记录 · 发「菜单」切换对话``) under a matching gray divider. No `引用标识` or token is shown; quote routing uses journal QQ message-id links and a hidden token carried by the reply object.
- GFM tables stay in the Markdown source and render natively in place; every reply image (`![alt](path-or-url)`, `data:` URIs, model-generated `imageGeneration.savedPath`) is uploaded once and deduplicated — all inserted at their exact original positions as inline images.
- Images are uploaded through QQ's material-management API (`prepare` → presigned `PUT` → `complete`), cached under `~/.local/state/codex-qq-linux/media/qq-materials.json` and reused for ~80 days; old materials are pruned automatically to stay under QQ's 100-image quota.
- A reply is usually one bubble; long replies split at natural boundaries into several native Markdown bubbles, each budgeted to ~1900 characters (140 reserved for the footer, ~190 estimated per image), keeping every bubble under QQ's 2000-rune limit. Code fences are closed and reopened safely, and the footer appears on the last bubble only.
- Each sent bubble's QQ message id is recorded in the journal, so quoting **any** bubble / replying `6` still routes to the right conversation.
- If material upload or Markdown delivery fails, the adapter falls back to a plain-text notice so nothing is lost; fallback text is truncated at line/sentence boundaries under 1950 characters with a hint to reply `6` for full history.

**Anatomy of a completion notice**

```text
### 📌 project › title
---
Body: native headings, lists, code blocks, GFM tables ...

![caption #640px #360px](qqbot-media://image/v1/...)
---
> **💬 引用本条**：直接回复 = 发给该对话 · 回 `6` 查看历史记录 · 发「菜单」切换对话
```

**History and interactive statuses**

- **History** preserves the original Markdown natively: headings, emphasis, lists, quotes, code and tables render as Markdown, plus `MM-DD HH:MM` timestamps and a `### 🕘 当前对话历史（第 N 页）` heading with quoted page metadata. Long history splits into native Markdown bubbles under ~1900 characters with code fences closed/reopened.
- **All interactive statuses** (main menu, project/thread/recent lists, directory browser, confirmations, status, help, send receipts, errors) are sent directly as `msg_type=2` and return `NO_REPLY` so the gateway suppresses duplicate plain text. Long statuses split safely under 1900 characters while keeping quote routing on every bubble.

## More features

- **Menu navigation without quoting numbers** — reply a bare number to select from any menu or list; quoted numbers still work for old pages. Typing a number in chat still goes to the model as plain text.
- **Slash commands** — `/菜单` `/状态` `/暂停` `/历史` `/新建` `/最近` `/帮助` (English aliases: `menu` `status`/`s` `pause`/`p` `history`/`h` `new`/`n` `recent`/`r` `help`/`?`). Anything that starts with `/` but isn't a known command (e.g. a `/home/...` path) is sent as a normal message.
- **Recent conversations across projects** — `/最近` lists the most recently active threads from every project (newest first, up to 60, 6 per page) so you can jump straight in without walking the project tree.
- **Paged history on demand** — 20 messages per page read via `thread/turns/list` (`sortDirection=desc`, 8 turns per request) instead of the deprecated full-thread `thread/read includeTurns`, which timed out on long conversations; `7` older, `8` newer, `9` back, and a clear “已到最早内容” when history ends.
- **Status at a glance** — Chinese status line: `🟢 运行中｜已运行 N 分钟` or `⚪ 空闲｜上一轮：已完成（用时 …）`; failed/interrupted turns and running-but-unidentified turns are reported explicitly.
- **Simplified resume confirmation** — after 2 hours idle or a gateway restart: reply `1` to enter and send, `2` to enter without sending.
- **Lightweight monitor** — only threads whose `updatedAt` changed are inspected; only the single latest turn is fetched (`thread/turns/list` with `limit=1`); finished threads are cached and skipped every 8-second cycle.
- **Real app-server, no extra agent** — connects to the user's existing Codex app-server Unix WebSocket; it never starts a replacement agent or touches your Desktop history.
- **Private by default** — single-user QQ allowlist, config and runtime state live outside the repository, append-only journal for receipts.

## Quick start in QQ

```text
菜单            打开主菜单（直接回复数字选择）
/最近           跨项目跳到最近活跃的对话
/状态 /暂停     查看状态 / 中断当前任务
/历史           查看历史（7 更早 · 8 较新 · 9 返回聊天）
/新建           新建对话 / 添加项目
/帮助           命令速查
```

Numbers on a chat reply: `1` projects · `2` conversations · `3` new · `4` status · `5` pause · `6` history · `9` back. Lists: `7` previous page, `8` next page. Reply `6` while quoting another conversation's notification to view (and switch to) that conversation's history.

## How it works

```text
QQ  ⇄  cc-connect-linux gateway  ⇄  linux_bridge.py  ⇄  Codex app-server
                                         │             (existing Unix WebSocket)
                                         ├─ linux_ui.py    menus, commands, history, send/steer
                                         ├─ qq_format.py   QQ native Markdown normalization & plain-text fallback
                                         ├─ qq_media.py    single-bubble Markdown notices, QQ material image management
                                         ├─ qq_direct.py   direct QQ Bot API, material image upload, msg_type=2
                                         └─ monitor loop   thread/turns/list → build_markdown_notices
```

Full behaviour notes, safety boundaries and configuration are in [docs/linux.md](docs/linux.md).

## Resource usage

Measured on a multi-user Linux x86_64 server with both systemd user services, about 2 minutes after a restart (`systemctl --user show` + `ps`):

| Service | Resident memory (RSS) | systemd accounting | CPU time (over ~1m41s) | Notes |
| --- | --- | --- | --- | --- |
| `codex-qq-linux.service` | ~20 MB | ~13 MB | ~0.15 s | Keeps the QQ long connection and runs the gateway |
| `codex-qq-linux-monitor.service` | ~28 MB | ~18 MB | ~0.25 s | Lightweight poll every 8 seconds; sends only on events |
| **Total** | **< 50 MB** | **~31 MB** | **< 0.5 s** | No model loading, no GPU |

Resident memory varies slightly with the Python runtime and loaded modules, but normally stays under 50 MB in total. Average CPU usage stays below 1% of a single core.

## Versioning & rollback

Every iteration is committed, tagged and pushed so any version can be restored:

| tag | content |
| --- | --- |
| `v0.1.0-baseline` | snapshot of the Linux adapter before UX / formatting work |
| `v0.2.0-qq-format` | Markdown → QQ plain text: `qq_format.py`, notice & history formatting, single-message budget |
| `v0.3.0-qq-ux-perf` | bare-number navigation, slash commands, recent conversations, Chinese status, simplified confirm; `thread/turns/list` paging and monitor dedup cache |
| `v0.4.0-confirm-cleanup` | legacy confirm state auto-migration & 10-minute expiry, confirm choices `0`/`6`/`9`, confirmation only guards sending in chat, quoted `6` always opens history, footer hints match behavior, cheaper history paging edges |
| `v0.5.0-polish` | loaded idle threads send `turn/start` directly without redundant `thread/resume`, newest duplicate catalog row wins, friendly Chinese errors for removed threads/projects, dead code removed |
| `v0.6.0-rich-media` | Markdown tables rendered as PNG cards in the same QQ bubble as their surrounding text, inline Markdown/model-generated images, per-bubble message-id quote routing, plain-notice fallback |
| `v0.6.1-bubble-order` | Bubble ordering fix for QQ's picture-then-text rendering: text before a table/image stays in the text bubble above (the `✅ 任务完成` header is always first), text after it becomes that picture bubble's caption, consecutive images without text between them (e.g. split long tables) are stitched into one PNG |
| `v0.6.2-single-card` | **All images of one reply share a single image bubble**: the span from first to last image (including interleaved text/tables) is composed into one tall card image; text before stays above, text after is the card's caption; falls back to multi-bubble layout when the card would be too tall/large |
| `v0.6.3-image-bubbles` | **Sequential standalone image bubbles**: every table/image is sent as its own picture bubble at its exact place in the reply, with surrounding text in separate text bubbles; no merged card and no forced stacking; table cards up to 60 rows |
| `v0.7.0-markdown-inline` | **Native QQ Markdown single-bubble layout**: completion notices with tables/images are sent as `msg_type=2` Markdown messages; tables rendered to PNG cards and all images uploaded as QQ material images (`qqbot-media://`) then embedded inline via `![alt #Wpx #Hpx](...)`, so text and multiple images interleave in exact reading order inside one bubble; material cache + auto-prune under the 100-image quota; long replies page at ~1900 chars; automatic plain-text fallback |
| `v0.7.1-quiet-header` | **Quiet notice header**: removed the "任务完成" status label and elapsed-seconds timer from completion notices; notices now open with just the `project › title` breadcrumb (plain `▍project › title`, Markdown **project › title**), while failed/interrupted notices keep only `⚠️` / `⏸️` prefixes |
| `v0.7.2-header-divider` | **Header divider**: Markdown notices now insert a gray `---` rule between the breadcrumb header and the answer body, matching the divider above the footer hint |
| `v0.8.0-native-md-all` | **All completion notices use native QQ Markdown**: text-only replies now also go through `msg_type=2` Markdown (headings, emphasis, lists, quotes, links, code) instead of the plain-text gateway path; only the failure fallback and history remain plain-text |
| `v0.8.1-raw-table-test` | Experiment: added a `render_tables` flag and temporarily sent GFM tables as raw Markdown (`msg_type=2`) to verify QQ's native table rendering |
| `v0.9.0-native-md-tables` | **Native GFM tables**: confirmed QQ renders Markdown tables natively, so table→PNG conversion is removed from the main path; every Markdown format (headings, emphasis, lists, quotes, links, code, tables, images) now stays native Markdown in one bubble. PNG table rendering remains only in the legacy v0.6 compatibility path |
| `v0.9.1-md-header-footer` | **Markdown-styled header & footer**: header becomes a `### 📌 project › title` heading (with `⚠️` / `⏸️` for failures/interruptions); footer becomes a blockquote ``> **💬 引用本条**：直接回复 = 发给该对话 · 回 `6` 查看历史记录 · 发「菜单」切换对话`` (the reference line was removed in v0.9.3) |
| `v0.9.2-native-md-status` | **All status replies and history use native Markdown**: the interactive controller sends `msg_type=2` directly to QQ and returns `NO_REPLY` so the gateway suppresses its plain-text copy; history preserves original Markdown with heading/blockquote layout; menus, lists, confirmations, status, help, receipts and errors are native Markdown; long statuses split safely under 1900 characters with code fences closed/reopened; direct API failure falls back to gateway plain text; footer wording changed to 「回 `6` 查看历史记录」 |
| `v0.9.3-hidden-quote-token` | **Remove the visible `引用标识` token**: notices and interactive replies no longer append any token line; `CardReply` carries the journal token invisibly while behaving as a plain string, and every sent bubble's QQ message id is mapped to that token in the journal. Quote routing keeps working through `quoted_message_id`; legacy messages still containing token text remain resolvable |

```bash
cd ~/workspace/Codex-QQ-linux
git checkout <tag>
systemctl --user restart codex-qq-linux.service codex-qq-linux-monitor.service
```

Rollback is just switching code and restarting the two user services; the state directory is append-only, so older versions can still read it.

## Tests

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p "test_linux_*.py" -v
```

Tests use mocks and in-memory fixtures; they never contact QQ or models.

## 🙏 References & acknowledgements

QQdex builds on the open-source work of these projects and runtimes; thanks to their authors and contributors:

- **[CC Connect](https://github.com/chenhg5/cc-connect)** by chenhg5 and contributors — the upstream gateway providing the QQ official bot channel, ACP and local delivery service. QQdex targets CC Connect `v1.5.0` (commit [`17c6106`](https://github.com/chenhg5/cc-connect/commit/17c61062c2f9ce9bcdd45a2082e491f9743a2770)), which is MIT-licensed per the [license statement in its README](https://github.com/chenhg5/cc-connect/blob/17c61062c2f9ce9bcdd45a2082e491f9743a2770/README.md#-license). Linux-specific adaptation patches live in [`vendor/cc-connect/v1.5.0-desktop-control/`](vendor/cc-connect/v1.5.0-desktop-control/). Thank you for open-sourcing the gateway and its delivery protocol.
- **[Python](https://www.python.org/)** 3.11+ — the adapter and monitor are written in Python using the standard library (`tomllib`, `asyncio`, `urllib`, and more).
- **[Pillow](https://python-pillow.org/)** — image format/dimension validation, inline image size probing, and the legacy v0.6 table-card PNG renderer.
- **[fontTools](https://fonttools.readthedocs.io/)** — optional font glyph-coverage checks used by the legacy table-card renderer.
- For CC Connect upstream redistribution notices and build details, see [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

QQdex is an independent community project, not affiliated with OpenAI or Tencent. OpenAI, Codex, Tencent, QQ, Python, Pillow, fontTools and CC Connect are names and works of their respective owners and remain under their own licenses; this repository's MIT license does not replace any third-party license or copyright notice.

## License

Code is [MIT licensed](LICENSE); dependency and patch notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).