<div align="center">

# Codex-QQ Linux

[English](README.md) | **简体中文**

### 电脑负责跑任务，QQ 负责接消息、下指令。

把服务器上已有的 **Codex app-server** 接到私人 QQ 机器人——
内置 **QQ 原生 Markdown 渲染** 与**内嵌图片卡片**，让答复、表格、多张图片和代码在同一个 QQ 气泡里干净好读。

[![Linux](https://img.shields.io/badge/Linux-x64-333333?logo=linux&logoColor=white)](docs/linux.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](docs/linux.md)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[核心特色](#-核心特色qq-原生-markdown-单气泡图文混排) · [更多功能](#更多功能) · [QQ 速查](#qq-速查) · [工作原理](#工作原理) · [版本与回滚](#版本与回滚) · [Linux 说明](docs/linux.md)

</div>

---

## ✨ 核心特色：QQ 原生 Markdown 单气泡图文混排

**本项目最核心的特色：** Codex 的答复是 Markdown，但 QQ 普通文本消息**不渲染 Markdown**（`markdown_support = false`），直接发到 QQ 就是满屏 `#`、`**`、反引号和 `|表格|`，非常混乱。本适配器在消息离开服务器前做两件事：

- **所有完成通知**（不只是带表格或图片的）都使用 **QQ 原生 Markdown（`msg_type=2`）** 发送：标题、加粗/斜体、列表、引用、链接、代码和 **GFM 表格**全部由 QQ 原生渲染；图片先上传为 QQ 素材图片，再用 `![说明 #宽px #高px](qqbot-media://...)` **内嵌到正文中**。文字和多张图片**按原文顺序共处同一个 QQ 气泡**：开头文字 → 表格 → 过渡文字 → 图片 A → 中间文字 → 图片 B → 结尾文字。
- **全部交互状态回复也使用 QQ 原生 Markdown（`msg_type=2`）**：菜单、项目/对话/最近列表、历史消息、确认页、状态、帮助、发送回执和错误提示统一由适配器直连 QQ 发送并保留 Markdown 排版；历史消息直接保留原回复的标题、强调、列表、引用、代码和表格语法，不再转成纯文本。
- 纯文本 `qq_format.to_qq()` 仅作为直连 API 失败时的兜底回退（保留语义、去掉语法噪音），正常路径不会再发出纯文本状态消息。
- 排版只依赖 Python 标准库；Pillow 仅保留给旧版 v0.6 兼容路径，原生 Markdown 主路径不再使用。

| Markdown 原文 | QQ 里实际显示 |
| --- | --- |
| `# 标题` … `######` | 原生 Markdown 通知/历史中按标题渲染（纯文本回退为 `【标题】`、`▍`…） |
| `**加粗**` `*斜体*` `_x_` `~~删除线~~` | 原生 Markdown 通知/历史中按样式渲染 |
| `` `行内代码` `` | 原生代码样式 / 回退时 `行内代码`（去反引号并保护内容） |
| 围栏代码块 | 原生 Markdown 代码块；长代码块按气泡闭合/重开围栏；回退时去围栏保留代码 |
| `- 项` / `1. 项` | 原生列表 / 回退时 `• 项` / `1. 项` |
| `- [x] 任务` / `- [ ] 任务` | `☑ 任务` / `☐ 任务` |
| GFM 表格 | **保留为原生 Markdown 并由 QQ 直接渲染为表格，位置不变**（回退：`▸ 字段：值 ｜ 值`） |
| `> 引用` | 原生引用块 / 回退时 `│ 引用` |
| `---` | 原生分割线 / 回退时 `————————————` |
| `[文字](url)` | 原生链接 / 回退时 `文字 (url)` |
| `![alt](url)` | **上传为 QQ 素材图片并内嵌在同一条气泡的原位**；不支持的图片降级为 `[图片：alt]` |
| 行内 HTML | 去标签，`<br>` 转换行 |

**文字 + 多张图片共处一个 QQ 气泡（v0.7.0）**

QQ 支持在一条 Markdown 消息里同时放文字和多张图片，只要图片是引用 QQ 素材图片（`qqbot-media://image/v1/<token>`）的 Markdown 图片语法。monitor 会把每条回复组织成原生 Markdown 消息：

- `### 📌 项目 › 标题` 轻量面包屑标题永远是第一行——不显示“任务完成”字样、也不显示秒数；失败/中断仅分别用 `⚠️` / `⏸️` 前缀区分。标题与正文之间用一条灰色分割线（`---`）隔开。
- 底部提示改为 Markdown 引用块（``> **💬 引用本条**：直接回复 = 发给该对话 · 回 `6` 查看历史记录 · 发「菜单」切换对话``），上方同样有灰色分割线；不再显示 `引用标识：<token>` 这类丑陋的可见标记，引用路由改由 journal 的 `kind=message` 消息 ID 映射和回复对象携带的隐藏 token 完成。
- 正文里的 GFM 表格保留原生 Markdown 表格语法，由 QQ 直接渲染；回复中的图片（`![alt](本地路径或URL)`、`data:` URI、模型生成的 `imageGeneration.savedPath`）上传后按原位内嵌并自动去重。
- 图片通过 QQ 素材管理接口上传（`prepare` → 预签名 `PUT` → `complete`），缓存写在 `~/.local/state/codex-qq-linux/media/qq-materials.json`，约 80 天内重复图片直接复用；接近配额时自动清理最旧的素材，保持低于 QQ 的 100 张上限。
- 超长回复在自然边界拆成多条 Markdown 气泡，每页按 ~1900 字符预算打包，确保不超过 QQ 单条 2000 字符限制；底部提示只追加在最后一页。
- 每条发出的气泡都会把 QQ 消息 ID 记入 journal（映射到该回复的卡片 token），引用**任意一条**气泡回复 / 回 `6` 仍能正确路由到对应对话；消息本身不显示任何 token 标记。
- 现在所有完成通知（纯文字或带表格/图片）都走原生 Markdown；素材上传或 Markdown 发送失败时自动回退为纯文本通知，不丢消息。

**为 QQ 消息长度设计**

- 完成通知不再显示“任务完成”状态语和计时，统一以 Markdown 标题面包屑 `### 📌 项目 › 标题` 开头（失败/中断为 `### ⚠️` / `### ⏸️`；纯文本回退仍为 `▍项目 › 标题`），并以引用块提示结尾（`> **💬 引用本条**`，其中 `6` 用行内代码样式）。
- Markdown 通知按 **1900 字符**预算分页（为底部预留 140 字符、每张图按 ~190 字符估算），始终低于 QQ 单条 **2000 字符**上限；纯文本回退保持**单条消息**、预算 **1950 字符**。
- 正文超长时按行 / 句边界截断，并追加 `…（已截断，共 N 字，回 6 查看历史记录）`，不做生硬硬截断——完整内容回一个 `6` 就能看。
- **历史消息**：直接保留原始 Markdown，标题、强调、列表、引用、代码和表格都按原生 Markdown 渲染，并附带 `MM-DD HH:MM` 时间戳；页面本身就是 `### 🕘 当前对话历史` 标题加引用块元信息。超长历史按 ~1900 字符拆成多条原生 Markdown 气泡，代码围栏自动闭合/重开；每条气泡的消息 ID 都记入 journal，引用任意一条都能回到对应对话。
- **全部状态交互**（主菜单、项目/对话/最近列表、目录浏览、确认页、状态、帮助、发送回执、错误提示）都走原生 Markdown；适配器直连 QQ 发送 `msg_type=2` 并向网关返回 `NO_REPLY` 抑制重复纯文本。直连失败时自动回退到网关纯文本；长状态回复按 1900 字符拆条并保持引用映射。

**转换前后对比**

```text
## 检查结果                      QQ 原生 Markdown 标题
**登录问题已修复**              原生加粗
| 项目 | 结果 |                 QQ 原生渲染为表格
| 登录 | 正常 |                 与前后文字共处同一气泡
| 测试 | 12 项通过 |
- 已提交 commit `abc123`       原生列表与行内代码
```

## 更多功能

- **免引用数字菜单** —— 菜单和列表直接回复纯数字即可选择（引用数字仍可操作旧页面）；聊天里的纯数字照常作为文字发给模型。
- **快捷命令** —— `/菜单` `/状态` `/暂停` `/历史` `/新建` `/最近` `/帮助`（英文别名：`menu` `status`/`s` `pause`/`p` `history`/`h` `new`/`n` `recent`/`r` `help`/`?`）。以 `/` 开头但不是命令的文字（例如 `/home/...` 路径）按普通消息发送，不会误拦截。
- **最近对话（跨项目）** —— `/最近` 按最近活跃倒序列出所有项目的对话（最多 60 条，6 条/页），不用逐层翻项目树。
- **按需分页历史** —— 每页 20 条消息，通过 `thread/turns/list`（`sortDirection=desc`，每批 8 个 turn）读取，弃用已 deprecated 且长对话会超时的 `thread/read includeTurns`；`7` 更早、`8` 较新、`9` 返回，到最早时明确提示“已到最早内容”。
- **一眼看懂的状态** —— 中文状态行：`🟢 运行中｜已运行 N 分钟` 或 `⚪ 空闲｜上一轮：已完成（用时 …）`；失败、中断以及 active 但暂无法确认轮次的情况都会明确说明。
- **简化的恢复确认** —— 闲置超过 2 小时或网关重启后：回复 `1` 进入并发送，`2` 仅进入不发送。
- **更轻的 monitor** —— 只检查 `updatedAt` 有变化的线程，只取最新 1 个 turn（`thread/turns/list` `limit=1`），已完成的线程缓存后每 8 秒跳过，不再空转全量读取。
- **真 app-server，不另起 Agent** —— 连接用户已有的 Codex app-server Unix WebSocket，不改动 Desktop 的历史。
- **默认私密** —— QQ 单用户白名单，配置与运行状态均在仓库之外，回执采用 append-only journal。

## QQ 速查

```text
菜单            打开主菜单（直接回复数字选择）
/最近           跨项目跳到最近活跃的对话
/状态 /暂停     查看状态 / 中断当前任务
/历史           查看历史（7 更早 · 8 较新 · 9 返回聊天）
/新建           新建对话 / 添加项目
/帮助           命令速查
```

聊天回复上的编号：`1` 项目 · `2` 对话 · `3` 新建 · `4` 状态 · `5` 暂停 · `6` 历史 · `9` 返回。列表：`7` 上一页、`8` 下一页。引用其他对话的通知回复 `6`，可以查看并切换到那个对话的历史。

## 工作原理

```text
QQ  ⇄  cc-connect-linux 网关  ⇄  linux_bridge.py  ⇄  Codex app-server
                                      │             （已有 Unix WebSocket）
                                      ├─ linux_ui.py    菜单、命令、历史、发送/引导
                                      ├─ qq_format.py   Markdown → QQ 纯文本 & QQ 原生 Markdown
                                      ├─ qq_media.py    内嵌图片 Markdown 通知、QQ 素材图片管理
                                      ├─ qq_direct.py   直连 QQ 官方 API、素材图片上传、msg_type=2
                                      └─ monitor 循环   thread/turns/list → build_markdown_notices / compose_notice
```

完整行为说明、安全边界和配置方式见 [docs/linux.md](docs/linux.md)。

## 资源占用

实测环境：Linux x86_64 多用户服务器，两个 systemd 用户服务。下表为服务重启后约 2 分钟采样（`systemctl --user show` + `ps`）：

| 服务 | 常驻内存（RSS） | systemd 统计内存 | CPU 累计（约 1 分 41 秒） | 说明 |
| --- | --- | --- | --- | --- |
| `codex-qq-linux.service` | 约 20 MB | 约 13 MB | 约 0.15 秒 | 维持 QQ 长连接与网关 |
| `codex-qq-linux-monitor.service` | 约 28 MB | 约 18 MB | 约 0.25 秒 | 每 8 秒轻量轮询，事件触发时才发通知 |
| **合计** | **< 50 MB** | **约 31 MB** | **< 0.5 秒** | 不加载模型、不使用 GPU |

常驻内存会随 Python 运行时和已加载模块略有波动，通常合计在 50 MB 以内；CPU 长期平均不到单核 1%。

## 版本与回滚

每次迭代都提交、打 tag 并推送，任意版本可恢复：

| tag | 内容 |
| --- | --- |
| `v0.1.0-baseline` | Linux 适配基线（排版与交互改造之前） |
| `v0.2.0-qq-format` | Markdown → QQ 纯文本：`qq_format.py`、通知与历史格式化、单条消息预算截断 |
| `v0.3.0-qq-ux-perf` | 免引用数字菜单、快捷命令、最近对话、中文状态、确认简化；`thread/turns/list` 分页与 monitor 去重缓存 |
| `v0.4.0-confirm-cleanup` | 旧版确认状态自动清理与 10 分钟过期、确认页支持 0/6/9、确认只在聊天页保护发送、引用回复 6 统一看历史、底部提示与实际行为一致、历史翻页边界不再重拉 |
| `v0.5.0-polish` | 已加载空闲线程直接发送不再重复 `thread/resume`、重复线程行取最新、对话/项目不可用时中文提示、清理未用常量 |
| `v0.6.0-rich-media` | Markdown 表格渲染成 PNG 卡片并与上下文文字同气泡发送、回复内嵌 Markdown/模型生成图片、按气泡消息 ID 支持任意引用路由、富媒体失败回退纯文本 |
| `v0.6.1-bubble-order` | 修复气泡顺序：适配 QQ「图片在上、文字在下」渲染规则，表格/图片前的文字留在上一文字气泡（`✅ 任务完成` 永远最前）、图片后的文字作为该气泡 caption 显示在图片下方、相邻无文字图片（如长表格拆卡）纵向拼成一张 PNG |
| `v0.6.2-single-card` | **单条回复所有图片合并到同一个气泡**：第一张到最后一张图之间（含中间文字/表格）合并渲染为一张长卡片图，前文留在上方文字气泡、后文作为卡片 caption，超出高度/大小上限时自动回退多气泡布局 |
| `v0.6.3-image-bubbles` | **按阅读顺序逐张独立图片气泡**：轮到表格/图片时就单独发一条图片气泡，前后文字各自在独立文字气泡，不再合并长卡片/拼图；表格卡片上限提升到 60 行 |
| `v0.7.0-markdown-inline` | **QQ 原生 Markdown 单气泡图文混排**：带表格/图片的完成通知改用 `msg_type=2` Markdown；表格渲染为 PNG 卡片、所有图片上传为 QQ 素材（`qqbot-media://`）后以 `![alt #宽px #高px](...)` 内嵌，文字与多张图片按原文顺序共处同一气泡；素材缓存 + 自动清理保持低于 100 张配额；超长回复按 ~1900 字符分页；上传/发送失败自动回退纯文本 |
| `v0.7.1-quiet-header` | **轻量通知头**：去掉完成通知里的“任务完成”状态语和秒数计时，仅以 `项目 › 标题` 面包屑开头（纯文本 `▍项目 › 标题`、Markdown **项目 › 标题**）；失败/中断仅保留 `⚠️` / `⏸️` 前缀 |
| `v0.7.2-header-divider` | **头部灰线**：Markdown 通知在面包屑与正文之间加入 `---` 灰色分割线，与底部提示上方的分割线风格统一 |
| `v0.8.0-native-md-all` | **所有完成通知统一走原生 Markdown**：纯文字回复也改用 `msg_type=2` Markdown（标题、强调、列表、引用、链接、代码原生渲染），不再走纯文本网关路径；仅失败回退与历史保持纯文本 |
| `v0.8.1-raw-table-test` | 实验：新增 `render_tables` 开关并临时把 GFM 表格以原始 Markdown（`msg_type=2`）发送，验证 QQ 原生表格渲染 |
| `v0.9.0-native-md-tables` | **原生 GFM 表格**：确认 QQ 原生支持 Markdown 表格后，主路径移除表格转 PNG 逻辑；标题、强调、列表、引用、链接、代码、表格、图片全部保留原生 Markdown 并在同一气泡展示。PNG 表格渲染仅保留在旧版 v0.6 兼容路径 |
| `v0.9.1-md-header-footer` | **头尾提示 Markdown 化**：头部改为 `### 📌 项目 › 标题` 标题（失败/中断为 `### ⚠️` / `### ⏸️`）；底部改为引用块 ``> **💬 引用本条**：直接回复 = 发给该对话 · 回 `6` 查看历史记录 · 发「菜单」切换对话``，引用标识放在引用块第二行 |
| `v0.9.2-native-md-status` | **全部状态回复与历史消息原生 Markdown**：交互控制器直连 QQ 发送 `msg_type=2` 并返回 `NO_REPLY` 抑制网关纯文本；历史保留原始 Markdown、页面使用标题/引用块排版；菜单、列表、确认页、状态、帮助、回执和错误统一原生 Markdown；超长状态按 1900 字符安全拆条（代码围栏自动闭合/重开），失败回退网关纯文本；底部提示改为“回 `6` 查看历史记录” |
| `v0.9.3-hidden-quote-token` | **移除可见的 `引用标识` token**：通知和交互状态不再显示 token 行；`CardReply` 在保持普通字符串行为的同时携带隐藏 token，发送后把每条气泡的 QQ 消息 ID 映射到 journal 卡片；引用路由继续通过 `quoted_message_id` 生效，旧消息中的 token 文本仍兼容解析 |
| `v0.9.4-docs-resource-usage` | **文档补充资源占用**：在 README 中英文版和 `docs/linux.md` 记录两个服务的实测内存、CPU 占用与测量条件 |

```bash
cd ~/workspace/Codex-QQ-linux
git checkout <tag>
systemctl --user restart codex-qq-linux.service codex-qq-linux-monitor.service
```

回滚只需切代码并重启两个用户服务；状态目录为 append-only，旧版本仍可读取。

## 测试

```bash
PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s tests -p "test_linux_*.py" -v
```

测试使用 mock 与内存数据，不连接 QQ，也不调用模型。

## 致谢与许可

本仓库是 [Codex-QQ](https://github.com/IIMovoMII/Codex-QQ) 的个人 Linux 分支，复用上游的 CC Connect 网关及其补丁（`vendor/cc-connect`）；本分支新增了 Linux 服务器适配器、QQ 文本排版层、交互改进与性能优化。

代码采用 [MIT License](LICENSE)；依赖及补丁来源见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。