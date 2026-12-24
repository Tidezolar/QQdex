<div align="center">

# Codex-QQ Linux

**English** | [简体中文](README.zh-CN.md)

### Codex runs on the server. QQ is your remote control.

A Linux adapter that connects your existing **Codex app-server** to a private QQ bot —
with built-in **native QQ Markdown rendering** and **inline image cards**, so tables, multiple pictures and code stay readable in one QQ bubble.

[![Linux](https://img.shields.io/badge/Linux-x64-333333?logo=linux&logoColor=white)](docs/linux.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](docs/linux.md)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Signature feature](#-signature-feature-native-qq-markdown-with-inline-images) · [More features](#more-features) · [Quick start](#quick-start-in-qq) · [How it works](#how-it-works) · [Versioning & rollback](#versioning--rollback) · [Linux docs](docs/linux.md)

</div>

---

## ✨ Signature feature: native QQ Markdown with inline images

**The core idea of this project:** Codex replies are Markdown, but QQ plain-text messages do not render Markdown (`markdown_support = false`), so `#`, `**`, backticks and `| tables |` turn into an unreadable mess. This adapter converts every message before it leaves the server:

- **Every completion notice** is sent as **native QQ Markdown (`msg_type=2`)** — not only ones with tables/images. Headings, bold/italic, lists, quotes, links, code and **GFM tables** are rendered by QQ itself; images are uploaded as QQ material images, then **embedded inline** with `![alt #Wpx #Hpx](qqbot-media://...)`. Multiple images and text share **one single QQ bubble in exact Markdown reading order** — text → table → text → image A → text → image B → text.
- **Every interactive status reply is native QQ Markdown (`msg_type=2`) too**: menus, project/thread/recent lists, history, confirmations, status, help, send receipts and error hints are sent directly to QQ and keep Markdown formatting. History preserves the original headings, emphasis, lists, quotes, code and tables instead of flattening them to plain text.
- Plain-text `qq_format.to_qq()` is only a fallback when the direct QQ API fails (meaning kept, syntax noise stripped); the normal path never emits plain-text status replies.
- Pure Python standard library for formatting; Pillow is only kept for the legacy v0.6 bubble renderer and is not used on the native Markdown path.

| Markdown input | What QQ actually shows |
| --- | --- |
| `# Heading` … `######` | rendered heading in native Markdown notices/history (`【Heading】`, `▍`, … in plain fallback) |
| `**bold**` `*italic*` `_x_` `~~strike~~` | rendered emphasis in native Markdown notices/history |
| `` `inline code` `` | rendered code span / `inline code` in fallback (backticks removed, content protected) |
| fenced code block | rendered fenced block in native Markdown; long blocks are closed/reopened per bubble; fences removed in plain fallback |
| `- item` / `1. item` | native list rendering / `• item` / `1. item` in fallback |
| `- [x] task` / `- [ ] task` | `☑ task` / `☐ task` |
| GFM table | **kept as native Markdown and rendered as a table by QQ at its exact position** (fallback: `▸ field：value ｜ value`) |
| `> quote` | native block quote / `│ quote` in fallback |
| `---` | native divider / `————————————` in fallback |
| `[text](url)` | rendered link / `text (url)` in fallback |
| `![alt](url)` | **uploaded as a QQ material image and embedded inline in the same bubble**; unsupported images fall back to `[图片：alt]` |
| inline HTML | tags stripped, `<br>` becomes a line break |

**Text + multiple images in ONE QQ bubble (v0.7.0)**

QQ allows a single bubble to mix rich Markdown text and several images, as long as they are Markdown image references pointing at QQ material images (`qqbot-media://image/v1/<token>`). The monitor builds one native Markdown message per reply:

- The quiet breadcrumb header (`### 📌 project › title`) is always the first line — no "task completed" label and no elapsed seconds; failures/interruptions are distinguished only by a `⚠️` / `⏸️` prefix. A thin gray divider (`---`) separates the header from the answer.
- The footer hint is a Markdown blockquote (``> **💬 引用本条**：直接回复 = 发给该对话 · 回 `6` 查看历史记录 · 发「菜单」切换对话``) under a matching gray divider. The visible `引用标识：<token>` line is gone; quote routing works through journal `kind=message` message-id links and a hidden `CardReply.token` carried by the reply object.
- GFM tables stay in the Markdown source and render natively in place; every reply image (`![alt](path-or-url)`, `data:` URIs, model-generated `imageGeneration.savedPath`) is uploaded once and deduplicated — all inserted at their exact original positions as inline images.
- Images are uploaded through QQ's material-management API (`prepare` → presigned `PUT` → `complete`), cached under `~/.local/state/codex-qq-linux/media/qq-materials.json` and reused for ~80 days; old materials are pruned automatically to stay under QQ's 100-image quota.
- A long reply is split at natural boundaries into several Markdown bubbles, each budgeted to ~1900 characters so it stays under QQ's 2000-character limit. The footer hint goes on the last bubble only.
- Each sent bubble's QQ message id is recorded in the journal and mapped to the reply's card token, so quoting **any** bubble still routes your message / `6` to the right conversation — without showing any token in the message.
- Every completion notice — text-only or with tables/images — uses native Markdown now; if material upload or Markdown delivery fails, it automatically falls back to a plain-text notice so nothing is lost.

**Built to fit QQ messages**

- Every completion notice opens with a Markdown heading breadcrumb (`### 📌 project › title`; failed/interrupted use `### ⚠️` / `### ⏸️`) instead of a loud status sentence + timer, and closes with a blockquote hint footer (`> **💬 引用本条**` with inline-code `6`).
- Markdown notices pack text and inline images into pages budgeted to **1900 characters** (140 reserved for the footer, ~190 estimated per image), keeping every bubble under QQ's **2000-rune** per-message limit; the plain-text fallback is budgeted to **1950 characters**.
- Answers that are too long are cut at a line or sentence boundary and end with `…（已截断，共 N 字，回 6 查看历史记录）` instead of a raw hard truncation — the full text is always one reply (`6`) away.
- **History** keeps the original Markdown natively: headings, emphasis, lists, quotes, code and tables render as Markdown, plus `MM-DD HH:MM` timestamps and a `### 🕘 当前对话历史` heading with quoted page metadata. Long history splits into several native Markdown bubbles under ~1900 characters with code fences closed/reopened safely; every bubble's message id is recorded for quote routing.
- **All interactive statuses** (main menu, project/thread/recent lists, directory browser, confirmations, status, help, send receipts, errors) are native Markdown: the adapter sends `msg_type=2` directly and returns `NO_REPLY` so the gateway suppresses its plain-text copy. Direct API failure falls back to the gateway plain-text path; long statuses split under 1900 characters while keeping quote routing.

**Before / after**

```text
## 检查结果                      ▍检查结果
**登录问题已修复**              登录问题已修复
| 项目 | 结果 |                 rendered natively as a table by QQ
| 登录 | 正常 |                 same QQ Markdown bubble as surrounding text;
| 测试 | 12 项通过 |           later images stay inline in original order
- 已提交 commit `abc123`
```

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
                                         ├─ qq_format.py   Markdown → QQ plain text & native QQ Markdown
                                         ├─ qq_media.py    inline Markdown notices, images via QQ materials
                                         ├─ qq_direct.py   direct QQ Bot API, material image upload, msg_type=2
                                         └─ monitor loop   thread/turns/list → build_markdown_notices / compose_notice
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
| `v0.9.4-docs-resource-usage` | **Document resource usage**: record measured memory and CPU usage of both services, with measurement conditions, in both READMEs and `docs/linux.md` |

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

## Credits & License

This repository is a personal Linux fork of [Codex-QQ](https://github.com/IIMovoMII/Codex-QQ) by IIMovoMII. It reuses the upstream CC Connect gateway and its patches (`vendor/cc-connect`); this fork adds the Linux server adapter, the QQ text formatting layer, the interaction improvements and the performance work.

Code is [MIT licensed](LICENSE); dependency and patch notices are in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).