<div align="center">

# Codex-QQ Linux

**English** | [简体中文](README.zh-CN.md)

### Codex runs on the server. QQ is your remote control.

A Linux adapter that connects your existing **Codex app-server** to a private QQ bot —
with built-in **Markdown → QQ-friendly plain text** formatting so answers, tables and code stay readable on a phone.

[![Linux](https://img.shields.io/badge/Linux-x64-333333?logo=linux&logoColor=white)](docs/linux.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](docs/linux.md)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[Signature feature](#-signature-feature-markdown--qq-friendly-plain-text) · [More features](#more-features) · [Quick start](#quick-start-in-qq) · [How it works](#how-it-works) · [Versioning & rollback](#versioning--rollback) · [Linux docs](docs/linux.md)

</div>

---

## ✨ Signature feature: Markdown → QQ-friendly plain text

QQ official bots do **not** render Markdown (`markdown_support = false`). Codex replies arrive full of `#`, `**`, backticks and `| tables |` — which turns into a mess of raw syntax in QQ. This adapter funnels every outgoing message (completion notices **and** chat history) through `qq_format.to_qq()` before it leaves the server, keeping the meaning and stripping the syntax noise. Pure Python standard library, no third-party dependencies.

| Markdown input | What QQ actually shows |
| --- | --- |
| `# Heading` … `######` | `【Heading】`, `▍`, `▎`, `▸`, `·` (by level) |
| `**bold**` `*italic*` `_x_` `~~strike~~` | plain text, emphasis markers removed |
| `` `inline code` `` | `inline code` (backticks removed, content protected) |
| fenced code block | fences removed, code kept verbatim |
| `- item` / `1. item` | `• item` / `1. item` |
| `- [x] task` / `- [ ] task` | `☑ task` / `☐ task` |
| GFM table | `▸ field：value ｜ value` — one line per row |
| `> quote` | `│ quote` |
| `---` | `————————————` |
| `[text](url)` | `text (url)` |
| `![alt](url)` | `[图片：alt]` |
| inline HTML | tags stripped, `<br>` becomes a line break |

**Built to fit one QQ message**

- Every completion notice is composed as `✅ 任务完成｜project › title · 1 分 02 秒` + the formatted answer + one hint footer (`—— 引用本条：直接回复=发给该对话 · 回 6=看完整历史 · 发“菜单”切换对话`).
- The whole notice is budgeted to **1950 characters**, so even after the gateway appends its quote token the message stays under QQ's **2000-rune** per-message limit.
- Answers that are too long are cut at a line or sentence boundary and end with `…（已截断，共 N 字，回 6 看完整历史）` instead of a raw hard truncation — the full text is always one reply (`6`) away.
- History entries pass through the same converter and get `MM-DD HH:MM` timestamps.

**Before / after**

```text
## 检查结果                      ▍检查结果
**登录问题已修复**              登录问题已修复
| 项目 | 结果 |                 ▸ 项目：登录 ｜ 结果：正常
| 登录 | 正常 |                 ▸ 项目：测试 ｜ 结果：12 项通过
| 测试 | 12 项通过 |           • 已提交 commit abc123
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
                                         ├─ qq_format.py   Markdown → QQ plain text, notice composer
                                         └─ monitor loop   thread/turns/list → compose_notice → gateway send
```

Full behaviour notes, safety boundaries and configuration are in [docs/linux.md](docs/linux.md).

## Versioning & rollback

Every iteration is committed, tagged and pushed so any version can be restored:

| tag | content |
| --- | --- |
| `v0.1.0-baseline` | snapshot of the Linux adapter before UX / formatting work |
| `v0.2.0-qq-format` | Markdown → QQ plain text: `qq_format.py`, notice & history formatting, single-message budget |
| `v0.3.0-qq-ux-perf` | bare-number navigation, slash commands, recent conversations, Chinese status, simplified confirm; `thread/turns/list` paging and monitor dedup cache |
| `v0.4.0-confirm-cleanup` | legacy confirm state auto-migration & 10-minute expiry, confirm choices `0`/`6`/`9`, confirmation only guards sending in chat, quoted `6` always opens history, footer hints match behavior, cheaper history paging edges |
| `v0.5.0-polish` | loaded idle threads send `turn/start` directly without redundant `thread/resume`, newest duplicate catalog row wins, friendly Chinese errors for removed threads/projects, dead code removed |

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