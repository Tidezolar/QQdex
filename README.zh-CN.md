<div align="center">

# Codex-QQ Linux

[English](README.md) | **简体中文**

### 电脑负责跑任务，QQ 负责接消息、下指令。

把服务器上已有的 **Codex app-server** 接到私人 QQ 机器人——
内置 **Markdown → QQ 友好文本** 排版与**内嵌图片卡片**，让答复、表格、图片和代码在手机上也能干净好读。

[![Linux](https://img.shields.io/badge/Linux-x64-333333?logo=linux&logoColor=white)](docs/linux.md)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](docs/linux.md)
[![MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

[核心特色](#-核心特色markdown--qq-友好纯文本) · [更多功能](#更多功能) · [QQ 速查](#qq-速查) · [工作原理](#工作原理) · [版本与回滚](#版本与回滚) · [Linux 说明](docs/linux.md)

</div>

---

## ✨ 核心特色：Markdown → QQ 友好纯文本

QQ 官方机器人的文本消息**不渲染 Markdown**（`markdown_support = false`）。Codex 的答复里满是 `#`、`**`、反引号和 `|表格|`，直接发到 QQ 就是满屏原始语法，非常混乱。本适配器在消息离开服务器前，把**完成通知**和**聊天历史**统一交给 `qq_format.to_qq()` 转换：保留语义，去掉语法噪音。纯 Python 标准库实现，无第三方依赖。

| Markdown 原文 | QQ 里实际显示 |
| --- | --- |
| `# 标题` … `######` | `【标题】`、`▍`、`▎`、`▸`、`·`（按层级） |
| `**加粗**` `*斜体*` `_x_` `~~删除线~~` | 纯文本，去掉强调标记 |
| `` `行内代码` `` | `行内代码`（去反引号并保护内容） |
| 围栏代码块 | 去掉围栏，代码原文保留 |
| `- 项` / `1. 项` | `• 项` / `1. 项` |
| `- [x] 任务` / `- [ ] 任务` | `☑ 任务` / `☐ 任务` |
| GFM 表格 | **渲染成 PNG 卡片气泡：前面的说明留在上一条文字气泡，后面的文字显示在图片下方**（纯文本回退：`▸ 字段：值 ｜ 值`） |
| `> 引用` | `│ 引用` |
| `---` | `————————————` |
| `[文字](url)` | `文字 (url)` |
| `![alt](url)` | `[图片：alt]` |
| 行内 HTML | 去标签，`<br>` 转换行 |

**表格和图片变成内嵌 QQ 气泡（v0.6.1）**

QQ 的 `msg_type=7` 富媒体气泡固定是**图片在上、文字在下**（且一条消息只能带一张图）。本工具围绕这个真实渲染规则来拆分气泡：

- 表格/图片**前面**的文字放进上一条独立文字气泡——`✅ 任务完成` 状态头永远是整条回复的第一行，不会再被图片挤到下面。
- 表格/图片**后面**的文字放进该图片气泡的 caption，紧贴在图片下方；从上往下读与原文 Markdown 顺序完全一致，两张图之间的文字正好位于下一张图上方。
- 完成通知里的 GFM 表格渲染成圆角 PNG 卡片（每张最多 30 行并重复表头）；**相邻且中间没有文字的图片（例如长表格拆出的多张卡片）会纵向拼接成一张 PNG**，一条回复不会碎裂成多个图片气泡。
- 回复里的图片（`![alt](本地路径或URL)`、`data:` URI）以及模型生成的图片（`imageGeneration.savedPath`）同样按原位、去重后插入。
- 每条发出的气泡都会把 QQ 消息 ID 记入 journal，引用**任意一条**气泡（文字或图片）回复 / 回 `6` 都能正确路由到对应对话。
- 富媒体接口拒收图片时自动回退为纯文本通知，不会丢消息。

**为 QQ 消息长度设计**

- 完成通知统一格式：`✅ 任务完成｜项目 › 标题 · 1 分 02 秒` + 转换后的正文，末尾带一行底部提示（`—— 引用本条：直接回复=发给该对话 · 回 6=看完整历史 · 发“菜单”切换对话`）。
- 纯文本通知保持**单条消息**、预算 **1950 字符**；富文本通知拆成多个气泡、每个气泡不超过 **1950 字符**，即使追加引用标识后仍低于 QQ 单条 **2000 rune** 上限。
- 正文超长时按行 / 句边界截断，并追加 `…（已截断，共 N 字，回 6 看完整历史）`，不做生硬硬截断——完整内容回一个 `6` 就能看。
- 历史消息走同一套转换，并附带 `MM-DD HH:MM` 时间戳。

**转换前后对比**

```text
## 检查结果                      ▍检查结果
**登录问题已修复**              登录问题已修复
| 项目 | 结果 |                 [📊 表格 PNG 卡片]
| 登录 | 正常 |                 表格前的文字留在上一气泡；表格后的文字显示在图片下方
| 测试 | 12 项通过 |
- 已提交 commit `abc123`       • 已提交 commit abc123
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
                                      ├─ qq_format.py   Markdown → QQ 纯文本、通知拼装
                                      ├─ qq_media.py    表格 → PNG 卡片、文字+图片气泡拆分
                                      ├─ qq_direct.py   直连 QQ 官方 API 发送图文同条气泡
                                      └─ monitor 循环   thread/turns/list → build_notice_parts / compose_notice
```

完整行为说明、安全边界和配置方式见 [docs/linux.md](docs/linux.md)。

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