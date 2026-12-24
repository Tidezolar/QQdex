# Linux server adapter

The Linux entry point is `src/codex_desktop_weixin/linux_bridge.py`.
It connects to the current user's **existing** Codex app-server Unix WebSocket.
It never starts a replacement app-server or CLI agent. Desktop's Windows local
chats are not exposed on the server.

Supported: private QQ identity allowlist, project/directory navigation, thread
selection, continuous chat, blank conversation drafts, automatic first-prompt
titles, interrupt, automatic steering while busy, status and final-turn notices,
QQ-friendly text formatting, cross-project recent conversations and paged history.
Windows visible queues, settings, forks, groups and interactive approvals are
not implemented. Requests requiring unsupported client callbacks fail closed.

## QQ interaction

发“菜单”打开主菜单。菜单与列表**直接回复纯数字**即可选择，无需引用；引用带菜单的消息回复数字同样有效（用于翻回旧页面）。聊天页里的纯数字按普通聊天文字发给模型；新建对话输入名称时的数字是名称。符号前缀（如 `~0`）只是普通文字，不再作为命令。

- **快捷命令**（无需引用，`/` 开头）：`/菜单` `/状态` `/暂停` `/历史` `/新建` `/最近` `/帮助`。
  支持英文别名 `menu` `status`/`s` `pause`/`p` `history`/`hist`/`h` `new`/`n` `recent`/`r` `help`/`?`。
  未识别的 `/` 开头文字（例如 `/home/...` 路径）按普通消息发送，不会被拦截。
- **聊天回复上的编号**：`1` 项目、`2` 对话、`3` 新建、`4` 状态、`5` 暂停、`6` 历史、`9` 返回当前对话。列表页按该消息编号选择，`7` 上一页、`8` 下一页；目录浏览 `6` 选当前目录、`7` 上一级、`8` 翻页。
- **最近对话**：`/最近`（或主菜单的“最近对话”）跨项目列出最近活跃的对话（按最近活动倒序，最多 60 条，6 条/页），回复编号直接进入，用来不用逐层翻项目。
- **对话列表**按最近活动排序，条目显示 `序号 [项目] 标题 · MM-DD HH:MM（当前）`。
- **状态** 用中文展示：`🟢 运行中｜已运行 N 分钟`、`⚪ 空闲｜上一轮：已完成/失败/已中断（用时 …）` 或 `⚪ 空闲｜还没有任务`；若线程处于 active 但暂查不到具体轮次，会明确提示。
- **确认页**（闲置超过 2 小时或网关重启后，在聊天页发普通文字时）：显示目标对话与待发送原文，直接回复 `1` = 进入并发送，`2` = 仅进入不发送，`0` = 取消并回主菜单，`6` = 看该对话历史。确认只保护「发送」动作：菜单浏览、查看历史、`9` 返回聊天、引用回复都不会触发确认；在列表/历史等页面发普通文字不会再弹出确认。确认 10 分钟未处理会自动过期并丢弃原内容（不会发送）；旧版本遗留的确认状态会在下次交互时自动清除，不会反复弹出。
- **引用回复 6**：引用任意对话的通知/历史卡片回复 `6`，都查看该对话的历史（同一个对话或另一个对话都一样）；引用任意卡片回复非纯数字文字仍只发一次给该对话，不改变当前选择。
- **旧菜单失效**（被刷新或已被替代的卡片）会被拒绝并刷新，不执行旧编号。引用后纯数字专用于菜单，若需向该会话回答数字，请写“选1”等文字。
- **底部提示**随页面变化：聊天页写明「引用本消息回数字操作；不引用直接聊天（含数字）；发“菜单”打开免引用数字菜单」——聊天页直接发的数字是模型输入，不会被当作菜单；其他页面则直接回复数字即可。

Select a project, then a conversation. The conversation list also offers
`10 New conversation in this project`, including when the list is empty.
Send plain text directly afterwards; no quotation is necessary. While a turn is
running, plain text uses `turn/steer` with the observed active turn ID. There is
no hidden follow-up queue and no fallback to a new turn after a failed steer.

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
connection. Its initial title is derived from the first prompt (28 characters,
no extra model request), using `thread/name/set`; title failure never resends work.

Selection is scoped to the authenticated QQ user and stored in the append-only
journal. After more than two hours without inbound activity, or a gateway service
restart (`INVOCATION_ID` changes), plain input in the chat view opens a confirmation
showing both the previous conversation and original pending text. `1` enters and
sends; `2` enters without sending; `0` cancels back to the main menu; `6` shows the
thread history. Confirmation only guards sending: menu navigation, history and `9`
return never trigger it, and a confirmation left unanswered for 10 minutes expires
and discards the pending text (never sent). Legacy confirmation state from older
versions is cleared automatically on the next interaction. Pending input is consumed
durably before dispatch. An explicit fresh conversation selection also discards old
pending input.

Requires Python 3.11+, Linux x64, the existing user's running Codex app-server,
and an ACP/QQ gateway built from the fixed upstream revision and all five
patches documented in `vendor/cc-connect/v1.5.0-desktop-control/README.md`.
The gateway build is a native Linux executable, regardless of the build tool's
historical `.staged.exe` candidate suffix. It must not be the Windows release.

## 排版：Markdown → QQ 纯文本与图文气泡

QQ 机器人配置为 `markdown_support=false`，纯文本输出在发送前经 `qq_format.to_qq()` 转换（`linux_ui.history` 的历史消息、无图片时的纯文本通知）：

- 标题 `#` → `【】` / `▍` / `▎` / `▸` 层级；`**` `*` `~~` `__` `_` 去掉强调标记；行内代码去反引号
- 表格 → `▸ 字段：值 ｜ 值` 行；列表 → `• `（任务列表 `☐`/`☑`）；引用 → `│ `；分割线 → `————————————`
- 链接 → `文字 (url)`；图片 → `[图片：alt]`；HTML 去标签、`<br>` 转换行；代码块去围栏保留原文
- 合并多余空行；转义字符先保护再还原
- `clip(text, limit)` 按行/句边界截断，`duration_text(ms)` 输出中文时长

**完成通知（图文混排，v0.6.2）**：monitor 先调用 `qq_media.build_notice_parts()` 把正文拆成有序气泡。QQ 的富媒体气泡（官方 `msg_type=7`，`content` + `media.file_info`）固定渲染为**图片在上、文字在下**，且一条消息只能带一张图，所以布局围绕这个规则设计，保证一条回复的所有图片都在同一个气泡里：

- 正文中的 GFM 表格用 Pillow + 文泉驿字体渲染成圆角 PNG 卡片（`qq_media._render_table_png`，超过 30 行自动拆多张并重复表头）；报错/无字体时回退到纯文本 `▸` 行。
- `qq_media._merge_images_into_card` 把整条回复从第一张图到最后一张图之间的全部内容（含夹在中间的文字）交给 `_compose_rich_card` 合并渲染为**一张长卡片图**：宽 1080px、正文 30px 文泉驿字体、图片等比缩放居中（单图高 ≤ 2600px）、块间距 28px；卡片高度上限 12000px、像素上限 3600 万，优先保存 PNG，超过 10MB 时依次降质保存 JPEG，仍超限/图片超过 16 张/无字体时回退旧的多气泡拆分（相邻图片仍用 `_stack_image_files` 纵向拼接，间隔 18px、最多 8 张、高 ≤ 10000px、像素 ≤ 3000 万）。
- 第一张图**前面**的文字放在上方独立文字气泡（`✅ 任务完成` 状态头永远位于整条回复最前）；最后一张图**后面**的文字作为卡片气泡的 caption 显示在图片下方；文字过长时按 1950 字符预算分块，首块作 caption、其余块进入后续文字气泡。
- 回复里的 Markdown 图片 `![alt](...)`（本地路径限用户 home 内、http/https、`data:` URI）以及模型生成的图片（turn item `imageGeneration.savedPath`）按原阅读顺序进入卡片，重复图片去重；单个通知最多 8 条气泡，超出时截断并提示回 6 看完整历史。
- 每个文字气泡/图片说明预算 1950 字符；末尾内容带 `—— 引用本条：直接回复=发给该对话 · 回 6=看完整历史 · 发“菜单”切换对话` 与 journal `引用标识`（最后一个气泡是图片时写入其 caption，不额外新增文字气泡）。monitor 通过 `qq_direct.QQDirectSender` 直连官方 API 发送这些气泡（使用配置里的 `app_id`/`app_secret`，支持 token 缓存与过期重试），每条气泡返回的消息 ID 记入 journal（`kind=message`），因此**引用任意一条气泡**（文字或图片）时 `linux_bridge.quoted_card()` 都能按 `quoted_message_id` 找回对应对话；旧版引用标识文本仍兼容。
- 无表格/图片的普通通知仍走网关纯文本单条消息（`GatewaySender` 直连网关 `/send`）；富媒体第一条就发送失败时自动回退为纯文本通知，发送到一半失败时补一条提示气泡（均带引用标识）。
- 只有压缩/截断时才出现 `…（已截断，共 N 字，回 6 看完整历史）`；不再硬编码项目名或固定尾部截断。

**历史消息**：每条用户/助手消息应用 `to_qq`，标签后附 `MM-DD HH:MM` 时间戳。

## 查看历史

在聊天回复或主菜单上回复 `6`（或 `/历史`）查看当前对话历史；引用任意对话的通知/历史卡片回复 `6` 则查看**那个对话**的历史并切换选定。从最近消息开始，每页 20 条（用户消息和助手消息各算一条），页内按时间正序；直接回复 `7` 更早、`8` 较新、`9` 返回聊天（也可引用带操作提示的末条消息翻页）。到最早内容时提示“已到最早内容”并隐藏更早：此时回复 `7` 直接提示“已到最早内容”，不再重新拉取；已是第 1 页时回复 `8` 直接提示“已是最新内容”。保留完整文字，超过 QQ 单条长度时由网关拆成多条发送；只展示用户和助手文字，不展示推理或工具输出；查看历史不提交模型任务，不改变当前对话（引用其他对话时切换选定除外）。空白对话不创建服务端任务。历史浏览期间普通文字不会发送、也不会重新拉取历史，只会提示可用编号（7/8/9 或“菜单”）。读取失败（对话已不存在等）会给出中文提示而不是通用错误。

**性能**：历史与状态读取使用 `thread/turns/list`（`sortDirection=desc`，每批 8 个 turn，`itemsView=full`），按需翻页读取，不再调用 `thread/read includeTurns`（已被官方标注 deprecated 且对长对话可能超时）。发送消息时：已加载的空闲线程直接 `turn/start`，不再重复 `thread/resume`；只有未加载（`notLoaded`）的线程才先 resume。`thread/list` 中同一对话的多行重复记录取 `updatedAt` 最新的一行；对话已归档/移除或工作目录不可用时给出中文提示而不再抛通用错误；项目目录不存在时自动回到项目列表。

## 页面提示

操作统一放在消息底部，编号只对所引用的页面生效。底部按页面显示可用操作：项目/对话/最近列表仅显示存在的翻页方向，历史页仅显示存在的更早/较新方向，空白对话不显示状态/暂停/历史，确认页无待发任务时显示“确认进入”。聊天页提示可直接发送文字和数字，选择页明确文字不会发送。对话列表标明正在浏览的项目；聊天及主菜单标明当前选定对话。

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

Monitor 只对 `updatedAt` 变化的线程调用一次 `thread/turns/list`（`limit=1` 取最新 turn）：
终态或空线程缓存 `updatedAt` 跳过重复查询，非终态每 8 秒复查以便发现完成；不再对
每个线程整份读取 `thread/read includeTurns`。

The service follows the user's systemd lifetime. No system-level linger or
firewall settings are changed. After a reboot, Codex and the user's service
manager must be running before control works.

## 版本存档与回滚

仓库：`https://github.com/Tidezolar/codex-qq-linux`（公开，`origin`）。
若服务器 git 全局配置了 `insteadof` 镜像改写或代理环境不通，直接 `git push` 可能失败；
可用本机辅助脚本 `~/.local/bin/codexqq-gitpush`（绕过全局配置并走本地代理，推送 main 与 tags）。

版本标签（每个版本都可独立检出）：

| tag | 内容 |
| --- | --- |
| `v0.1.0-baseline` | 上游基线（仅 Linux 适配，未改行为） |
| `v0.2.0-qq-format` | QQ 排版格式化：`qq_format.py`、完成通知/历史转纯文本、单条预算截断 |
| `v0.3.0-qq-ux-perf` | 交互便捷化（免引用数字、快捷命令、最近对话、中文状态、确认简化）+ 性能（`thread/turns/list` 替代 `thread/read`，monitor 去重缓存） |
| `v0.4.0-confirm-cleanup` | 清理旧版遗留 confirm/needs_confirm 状态（自动迁移+10 分钟过期）、确认页支持 0/6/9、确认只在聊天页触发、引用回复 6 统一看历史、footer 文案与行为一致、历史页边界不再重拉、错误提示中文化 |
| `v0.5.0-polish` | 已加载线程发送跳过冗余 `thread/resume`、重复线程行取最新、对话/项目不可用时中文提示、移除未用常量 |
| `v0.6.0-rich-media` | 表格 → PNG 卡片、文字+图片同条 QQ 气泡（直连官方 API）、Markdown/模型生成图片内嵌、按气泡消息 ID 引用路由、失败回退纯文本 |
| `v0.6.1-bubble-order` | 修复气泡顺序：前文独立文字气泡（状态头永远最前）、后文作图片 caption 显示在图片下方、相邻无文字图片（长表格拆卡等）纵向拼接为单张 PNG |
| `v0.6.2-single-card` | 单条回复所有图片合并为一个气泡：首图到尾图之间（含中间文字/表格）合并渲染为单张长卡片图，前文在上方文字气泡、后文作卡片 caption，超限自动回退多气泡布局 |

回滚到任意版本：

```
cd ~/workspace/Codex-QQ-linux
git checkout <tag>          # 或 git reset --hard <tag> 再...（会丢弃未提交改动）
systemctl --user restart codex-qq-linux.service codex-qq-linux-monitor.service
```

回滚只需切代码并重启两个用户服务；状态目录 `~/.local/state/codex-qq-linux/` 为 append-only，新版本只新增字段，不删除旧字段，旧版本可继续读取。

## Verification

```
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p "test_linux_*.py" -v
```

These tests use mocks and in-memory fixtures; they never contact QQ or models.
`--doctor` only reads thread metadata. In QQ, send `菜单`, reply bare `1` to pick
the project, bare `1` to pick a conversation, then send a harmless task without
quoting. Also check `/帮助`, `/状态`, `/最近`, `/历史` (bare `7`/`8`/`9` paging),
ordinary numeric input in chat, quoted one-off replies, menu blocking, and the
idle/restart confirmation. Confirm the same Desktop thread and QQ's final
message body. Gateway READY and unit tests are not phone receipt.