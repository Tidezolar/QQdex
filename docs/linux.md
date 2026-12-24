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

## 排版：QQ 原生 Markdown 图文混排

主路径不把 Markdown 转成纯文本；所有完成通知、交互状态与历史消息都走 QQ 原生 Markdown（`msg_type=2`）。仅当直连 QQ 发送失败时，才用 `qq_format.to_qq()` 作为兜底，把 Markdown 整理成 QQ 纯文本：

- 标题 `#` → `【】` / `▍` / `▎` / `▸` 层级；`**` `*` `~~` `__` `_` 去掉强调标记；行内代码去反引号
- 表格 → `▸ 字段：值 ｜ 值` 行；列表 → `• `（任务列表 `☐`/`☑`）；引用 → `│ `；分割线 → `————————————`
- 链接 → `文字 (url)`；图片 → `[图片：alt]`；HTML 去标签、`<br>` 转换行；代码块去围栏保留原文
- 合并多余空行；转义字符先保护再还原
- `clip(text, limit)` 按行/句边界截断，`duration_text(ms)` 输出中文时长

**完成通知（QQ 原生 Markdown 单气泡图文混排，v0.9.0 起全格式原生）**：官方文档确认单聊/群聊自定义 Markdown（`msg_type=2`）已对所有机器人开放且支持标题、加粗/斜体/删除线、链接、图片、列表、引用和水平分割线；实测 QQ 也原生渲染 GFM 表格。monitor 对每条完成通知都调用 `qq_media.build_markdown_notices()` 组装，再用 `qq_direct.QQDirectSender.send_markdown()` 发送，文字、原生表格、代码和多张图片共处同一个 QQ 气泡且保持原文顺序：

- 正文先经 `qq_format.to_qq_markdown()` 处理：保留标题、加粗/斜体/删除线、链接、有序/无序/任务列表、引用、分割线和代码围栏，去掉内联 HTML；`{{QQIMG:i}}` 占位符对应内嵌图片。
- 正文中的 GFM 表格**不再转成图片**，直接保留原生 Markdown 表格语法交给 QQ 渲染（`_answer_elements(..., render_tables=False)`）；旧版 v0.6 兼容路径的 Pillow + 文泉驿 PNG 卡片渲染仍保留但主路径不使用。
- 回复里的 Markdown 图片 `![alt](...)`（本地路径限用户 home 内、http/https、`data:` URI）与模型生成的图片（turn item `imageGeneration.savedPath`）先按原位解析、去重，再通过 QQ 素材管理接口（`/v2/media-images/prepare` → 预签名 `PUT` → `/v2/media-images/complete`）上传得到 `qqbot-media://image/v1/<token>`，最终渲染为 `![alt #宽px #高px](qqbot-media://...)` 内嵌到文字对应位置；图片高度上限 2000px、宽度上限 720px。
- 素材缓存写在状态目录 `media/qq-materials.json`（键为图片 SHA-256，约 80 天内重复图片直接复用；单机器人上限 100 张，缓存接近上限或接口返回 `40035007` 时自动清理最旧的素材再重试）。
- 一条回复通常就是一条 Markdown 气泡；超长时按自然边界分页，每页按 1900 字符预算打包（为底部提示预留 140 字符、每张图片按 190 字符估算），确保不超过 QQ 单条 2000 字符上限。
- 通知头使用 Markdown 标题面包屑（`notice_head`）：正常为 `### 📌 项目 › 标题`，失败/中断为 `### ⚠️ 项目 › 标题` / `### ⏸️ 项目 › 标题`（无项目/标题时回退为 `Codex`），永远是第一页第一行；不再显示“任务完成”字样与耗时秒数。标题与正文之间插入 `---` 渲染为灰色分割线。底部提示改为引用块：`---` 后接 ``> **💬 引用本条**：直接回复 = 发给该对话 · 回 `6` 查看历史记录 · 发「菜单」切换对话``；**不再显示** `> 引用标识：<token>`（v0.9.3 起），底部灰线自 v0.7.0 多图同气泡版本起由 `attach_markdown_reference()` 在 `FOOTER_NOTICE` 前加 `---` 产生。底部提示只追加在最后一页。每条发出气泡的 QQ 消息 ID 都记入 journal（`kind=message`），因此引用任意一条气泡时 `linux_bridge.quoted_card()` 都能按 `quoted_message_id` 找回对应对话；旧的带 `引用标识` 文本消息仍兼容解析。
- 纯文字通知（无表格/图片）现在也走 `build_markdown_notices()` → `send_markdown()` 的原生 Markdown 路径，不再经网关纯文本发送；若素材上传或 Markdown 发送失败且一条都未发出时，自动回退为网关纯文本通知（`compose_notice`）；发送到一半失败时补一条提示气泡。
- 早期 v0.6.x 的 `build_notice_parts()` / `deliver_rich_parts()`（`msg_type=7` 单图气泡）代码仍保留用于兼容和对照测试，但 monitor 主路径已切换到 Markdown 内嵌方案。
- 只有压缩/截断时才出现 `…（已截断，共 N 字，回 6 查看历史记录）`；不再硬编码项目名或固定尾部截断。

**交互状态与历史消息（v0.9.2 起全部原生 Markdown）**：`linux_bridge.Controller.deliver_status()` 在通过身份与时间校验后，把菜单、项目/对话/最近列表、目录浏览、历史、确认页、状态、帮助、发送回执和错误提示统一用 `QQDirectSender.send_markdown()`（`msg_type=2`）直连发送，并向 ACP 网关返回 `NO_REPLY`（网关官方静默标记）以抑制重复的纯文本回复。若直连发送失败且尚未发出任何一条，则把原文返回网关走纯文本回退；若已发出部分气泡则返回简短失败提示，绝不重发已发内容。每条气泡的 QQ 消息 ID 都追加 `kind=message` 到 journal，引用任意一条都能路由到对应卡片。

- 页面排版：主菜单/列表/目录/确认页/历史使用 `###` 标题、有序列表、加粗标签和引用块元信息；底部统一为 `---` 灰线加引用块提示（`> **📍 当前对话**`、`> **操作**`、提示语），`linux_ui.footer()` 负责生成。
- 历史消息 `messages_from_turns()` 不再调用 `to_qq()`，而是逐条用 `to_qq_markdown()` 保留原始标题、强调、列表、引用、代码和 GFM 表格；每页最多 20 条，页面标题 `### 🕘 当前对话历史（第 N 页）`，引用块显示每页条数与本页条数，条目以 `**[序号] 👤 你/🤖 Codex · MM-DD HH:MM**` 开头。
- 长状态/历史回复通过 `qq_media.split_markdown_text()` 按 1900 字符预算拆成多条原生 Markdown 气泡（保留段落边界，超大代码块自动闭合并重开围栏），保证不超过 QQ 单条 2000 字符限制；底部提示保留在最后一条。引用回复对象可携带隐藏的 `CardReply.token`（不出现在文本中），发送后把每条 QQ 消息 ID 与 token 写入 journal。
- 纯文本 `to_qq()` 仅在直连发送失败的回退路径使用，正常交互不再产生纯文本状态消息。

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

## 资源占用

两个 systemd 用户服务实测：`codex-qq-linux.service` RSS 约 20 MB（systemd 统计约 13 MB），`codex-qq-linux-monitor.service` RSS 约 28 MB（systemd 统计约 18 MB），合计 **< 50 MB**；重启后约 1 分 41 秒内 CPU 累计合计 **< 0.5 秒**，长期平均不到单核 1%。monitor 每 8 秒轮询一次，仅在有任务完成或交互状态时调用 QQ API；不加载模型、不使用 GPU。完整采样表格见 README。

## 版本存档与回滚

仓库：`https://github.com/Tidezolar/pocket-codex`（公开，`origin`）。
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
| `v0.6.3-image-bubbles` | 按原文顺序逐张独立图片气泡：轮到表格/图片就单独发一条图片气泡，前后文字各自在独立文字气泡（不再合并长卡片/拼图），表格卡片上限 60 行 |
| `v0.7.0-markdown-inline` | QQ 原生 Markdown 单气泡图文混排：带表格/图片的通知改用 `msg_type=2` Markdown，表格 PNG 与所有图片经 QQ 素材管理上传（`qqbot-media://`）后内嵌在原文位置，文字与多图按序共处同一气泡；素材缓存与自动清理、~1900 字符分页、失败回退纯文本 |
| `v0.7.1-quiet-header` | 轻量通知头：去掉“任务完成”和秒数提示，完成通知只显示 `项目 › 标题` 面包屑；失败/中断用 `⚠️` / `⏸️` 前缀区分 |
| `v0.7.2-header-divider` | 头部灰线：Markdown 通知在面包屑和正文之间加入 `---` 分割线，与 v0.7.0 起底部提示上方的灰线样式统一 |
| `v0.8.0-native-md-all` | 所有完成通知统一走 QQ 原生 Markdown（`msg_type=2`）：纯文字回复也保留标题、强调、列表、引用、链接、代码的原生渲染，不再走纯文本网关路径；仅失败回退与历史保持纯文本 |
| `v0.8.1-raw-table-test` | 实验：新增 `render_tables` 开关，临时发送原始 Markdown 表格验证 QQ 原生表格渲染 |
| `v0.9.0-native-md-tables` | 主路径移除表格转 PNG：GFM 表格直接保留原生 Markdown 由 QQ 渲染；所有 Markdown 格式同气泡原生展示，PNG 表格渲染仅留在旧版 v0.6 兼容路径 |
| `v0.9.1-md-header-footer` | 头尾提示 Markdown 化：头部改为 `### 📌 项目 › 标题` 标题（失败/中断用 `### ⚠️` / `### ⏸️`）；底部改为引用块 `> **💬 引用本条**：...` 并在第二行放引用标识 |
| `v0.9.2-native-md-status` | 全部交互状态与历史消息原生 Markdown：`Controller.deliver_status()` 直连 `msg_type=2` 并返回 `NO_REPLY`；历史保留原始 Markdown 与标题/引用块排版；菜单、列表、确认页、状态、帮助、回执、错误统一原生 Markdown；超长状态 1900 字符安全拆条（代码围栏闭合/重开），失败回退网关纯文本；底部提示改为“回 `6` 查看历史记录” |
| `v0.9.3-hidden-quote-token` | 移除所有用户可见的 `引用标识：<token>`：通知与状态回复不再显示 token 行；`CardReply` 在保持字符串行为的同时携带隐藏 token，发送后仍将每条气泡 QQ 消息 ID 映射到 journal 卡片；引用路由继续通过 `quoted_message_id` 生效，旧消息中的 token 文本仍兼容解析 |
| `v0.9.4-docs-resource-usage` | 文档补充资源占用实测数据：两个服务合计 RSS < 50 MB、systemd 统计约 31 MB，重启后约 1 分 41 秒内 CPU 累计 < 0.5 秒，不加载模型、不使用 GPU |
| `v0.9.5-docs-native-md` | README 与 `docs/linux.md` 当前特性描述更新：统一介绍全量 QQ 原生 Markdown、原生 GFM 表格、单气泡图文混排和仅用于发送失败的纯文本回退，移除旧版转换/转图主路径描述 |
| `v0.9.6-docs-original-wording` | README 文案独立化：重写顶部标语与介绍为独立文案，清理旧仓库风格表述，仅保留 MIT 许可与第三方声明入口 |
| `v0.9.7-rename-pocketcodex` | 项目更名为 PocketCodex，GitHub 仓库重命名为 `pocket-codex` |
| `v0.9.8-docs-zh-slogan` | 中文 README 标语更新为“把服务器上的 Codex，装进你的 QQ。” |
| `v0.9.9-docs-trim-md-details` | 精简 README：移除特性区的纯文本回退条目和 Markdown 渲染效果对照表 |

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