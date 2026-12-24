# Linux server adapter

The Linux entry point is `src/codex_desktop_weixin/linux_bridge.py`.
It connects to the current user's **existing** Codex app-server Unix WebSocket.
It never starts a replacement app-server or CLI agent. Desktop's Windows local
chats are not exposed on the server.

Supported: private QQ identity allowlist, project/directory navigation, thread
selection, continuous chat, blank conversation drafts, automatic first-prompt
titles, interrupt, automatic steering while busy, status and final-turn notices.
Windows visible queues, settings, forks, groups and interactive approvals are
not implemented. Requests requiring unsupported client callbacks fail closed.

## QQ interaction

Send `菜单` for the main menu. Quote a bot reply and send a pure number to
operate its displayed menu: `0 Main menu`, `1 Projects`, `2 Conversations`,
`3 New`, `4 Status`, `5 Pause`, `9 Return` on chat replies. Lists use contextual
numbers. Unquoted numbers are normal chat input. Prefix symbols are no longer
commands. Old menu cards are rejected and refreshed without executing a choice.

Select a project, then a conversation. The conversation list also offers
`10 New conversation in this project`, including when the list is empty.
Quote that list and reply `10` to enter a blank draft. Send plain text directly afterwards;
no quotation is necessary. While a turn is running, plain text uses `turn/steer`
with the observed active turn ID. There is no hidden follow-up queue and no
fallback to a new turn after a failed steer. Quoting another conversation's
notification sends nonnumeric text only to its target; selection is unchanged.
Quoted pure numbers always operate the menu, so use text such as 选1 to answer
a number in another conversation.
All replies and final notifications include the current navigation hints.

Inside a menu, ordinary text is never submitted as a task (except the explicit
new-project-name entry). Use `9` to return. Lists show six entries per page,
with `7` previous and `8` next. The directory browser shows five entries:
`6` adds the current directory, `7` goes up, `8` cycles pages. It starts at
`Path.home()`, hides dot directories, rejects outside-home symlinks and directories
owned by a different user. New project names create a new directory immediately
under the user's home, never overwrite an existing path and never delete files.

`3 New` offers `1 New conversation` and `2 Add project`. Adding a project
supports creating a directory or browsing an existing directory. QQ's project
registry combines explicitly added directories with existing conversation working
directories. It does **not** register a project in Desktop's sidebar: the installed
app-server exposes no public project-registration method. Created conversations
are real app-server threads with the chosen directory as their working directory.

A new conversation initially exists as a durable blank draft in the bridge.
On its first task, the adapter calls `thread/start` and `turn/start` on the same
connection. This avoids trying to resume an empty server thread that has not
materialized yet. Its initial title is derived from the first prompt (28 characters,
no extra model request), using `thread/name/set`; title failure never resends work.

Selection is scoped to the authenticated QQ user and stored in the append-only
journal. After more than two hours without inbound activity, or a gateway service
restart (`INVOCATION_ID` changes), plain input opens a confirmation showing both
the previous conversation and original pending text. `1` enters and sends;
`2` enters without sending. Pending input is consumed durably before dispatch.
An explicit fresh conversation selection also discards old pending input.

Requires Python 3.11+, Linux x64, the existing user's running Codex app-server,
and an ACP/QQ gateway built from the fixed upstream revision and all five
patches documented in `vendor/cc-connect/v1.5.0-desktop-control/README.md`.
The gateway build is a native Linux executable, regardless of the build tool's
historical `.staged.exe` candidate suffix. It must not be the Windows release.

## User-scoped layout

- Source and executable: `~/workspace/Codex-QQ-linux/`
- Config: `~/.config/codex-qq-linux/cc-connect.toml` (0600 in a 0700 directory).
- Runtime and append-only receipts: `~/.local/state/codex-qq-linux/`.
- Units: `~/.config/systemd/user/codex-qq-linux{,-monitor}.service`.

The ACP command must be `/usr/bin/python3 -X utf8` followed by the absolute
`linux_bridge.py` path. Set `CODEX_QQ_LINUX_CONFIG` and
`CODEX_QQ_LINUX_STATE` in the user units. Use an explicit QQ `allow_from`, keep
groups disabled, and disable the gateway's built-in administrative commands
as in the Windows configuration. Preserve the original configuration privately;
never print or commit its contents. Do not run the same bot on both machines.

```
python3 src/codex_desktop_weixin/linux_bridge.py --doctor
systemctl --user start codex-qq-linux.service codex-qq-linux-monitor.service
systemctl --user status codex-qq-linux.service codex-qq-linux-monitor.service
systemctl --user stop codex-qq-linux.service codex-qq-linux-monitor.service
```

No root, global installation, Codex config modification, socket replacement or
cleanup command is required. A peer socket outside the home directory is accepted
only through the existing user's owned socket link; `SO_PEERCRED` must match the
current UID. Target thread working directories must resolve under the user's home.
This check is a bridge routing boundary, not an OS sandbox for Codex tools.

The adapter uses an append-only fsynced journal and does not prune or delete files.
Archive growth must be managed manually if desired. Notification attempts are
recorded before sending; ambiguous delivery is not retried automatically. The
monitor checks at eight-second intervals and considers the most recent final
turn of the 50 most recent thread records changed since initial startup. It is
not a guarantee of every intermediate turn or every platform push notification.

The service follows the user's systemd lifetime. No system-level linger or
firewall settings are changed. After a reboot, Codex and the user's service
manager must be running before control works.

## Verification

```
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p "test_linux_*.py" -v
```

These tests use mocks and in-memory fixtures; they never contact QQ or models.
`--doctor` only reads thread metadata. In QQ, send `~0`, choose `~1` Projects,
select a project and conversation, then send a harmless task without quoting.
Also check New conversation, ordinary numeric input, quoted one-off replies,
menu blocking, and the idle/restart confirmation. Confirm the same Desktop thread
and QQ's final message body. Gateway READY and unit tests are not phone receipt.


### 引用数字操作

发“菜单”打开主菜单。每条正常回复与完成通知附操作提示：引用该消息回复纯数字执行对应操作，不引用的数字仍为聊天。聊天回复的 1–5 分别为项目、对话、新建、状态、暂停；列表按该消息的编号选择，0 主菜单、9 返回当前对话。

引用其他对话回复非纯数字仍只发送到该对话一次，不改变当前选择；引用后纯数字专用于菜单，若需向该对话回答数字，请写“选1”等文字。旧菜单失效会提示并刷新，不能执行旧编号。闲置或重启先处理菜单操作，仅发送任务前确认目标。符号前缀不再作为操作入口。


### 查看历史

在聊天回复或主菜单上引用回复 `6` 查看当前选定对话的历史文字；从最近消息开始，`7` 更早、`8` 较新、`9` 返回聊天。每页 20 条消息（用户消息和助手消息各算一条），先显示最近一页，页内按时间正序。保留完整文字，超过 QQ 单条长度时由网关拆成多条发送；引用带操作提示的末条消息翻页。只展示用户和助手文字，不展示推理或工具输出；查看历史不提交模型任务，不改变当前对话。空白对话不创建服务端任务。历史浏览期间普通文字不会发送，可先返回聊天。


### 页面提示

操作统一放在消息底部，编号只对所引用的页面生效。底部按页面显示可用操作：项目/对话列表仅显示存在的翻页方向，历史页仅显示存在的更早/较新方向，空白对话不显示状态/暂停/历史，确认页无待发任务时显示“确认进入”。聊天页提示可直接发送文字和数字，选择页明确文字不会发送。对话列表标明正在浏览的项目；聊天及主菜单标明当前选定对话。
