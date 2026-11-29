# Minecraft Owner Monitor

只读日志观测、受权限约束的告警与游戏内回话。纯标准库 RCON，不依赖第三方 RCON 包。

## 部署与启用

将本压缩包完整解压到 data/plugins/mc_owner_monitor（manifest.json 应直接位于该目录）。保留 adapter/、web/ 及全部 Python 文件。不要复制备份、缓存或本地配置。

在 Kira 插件管理中重载本插件一次，使新增页面/API/工具注册生效，不必重启 KiraAI 或 Minecraft。打开侧栏「Minecraft 设置」（/page/plugin/mc_owner_monitor/settings/）。所有字段都在页面中可编辑；通用插件表单也使用真实框架 schema 类型。

1. 设置日志路径。默认 logs/latest.log 相对 Kira 工作目录，请按部署环境修改。
2. 选择 act_whitelist，再选择告警目标 alert_sessions 和游戏回话目标 reply_sessions。支持私聊和群聊，显示 SID、标题、类型和适配器。空列表不发送。
3. 默认 owner_mode=framework；需要 framework 当前会话与可信发送者个人 SID 同时拥有文件或命令权限。群 SID 获权不授予任何群成员个人权限。custom 模式填写 owner_ids（可信平台发送者 ID），仍要求当前 SID 在 act_whitelist。
4. 填写 RCON 主机、端口、密码及超时，启用 rcon_enabled，保存，然后点击「测试已保存的 RCON 连接」。只执行 list。修改未保存的字段不影响测试。
5. owner_names 填写服主游戏名（区分大小写），wake_keywords 每行一项；proactive_rate 默认 0，无唤醒词时不回话。配置游戏名立即生效，无需等玩家进服。

自定义页面保存通过框架 update_plugin_config 持久化并自动重载本插件。通用表单保存也由框架重载。无需重启服务器。密码页面不回显，留空保留，勾选专用复选框才清除。插件自己的 GET /config 不返回密码；框架通用配置接口/磁盘配置仍由框架管理，密码在 JSON 中明文存储，需保护文件。

## 默认配置（完整字段以 schema.json 为准）

| 字段 | 默认值 |
|---|---|
| enabled | true |
| log_path | logs/latest.log |
| inject_scope | all |
| inject_whitelist | [] |
| alert_sessions | [] |
| reply_sessions | [] |
| tick_threshold_ms | 3000 |
| snapshot_count | 12 |
| snapshot_chars | 2000 |
| alert_cooldown_minutes | 5 |
| act_scope | whitelist（仅支持白名单；旧 all 自动收紧） |
| act_whitelist | [] |
| owner_mode | framework |
| owner_ids | [] |
| owner_names | [] |
| rcon_enabled | false |
| rcon_host | 127.0.0.1 |
| rcon_port | 25575 |
| rcon_password | 空 |
| rcon_timeout | 5秒（1–30） |
| reply_target | player（player=只回说话的人 / all=全服广播） |
| chat_history_count | 8（0–50，0=关闭） |
| player_identities | []（每行 `游戏名=QQ号`，`*=QQ号` 兜底） |
| default_identity | 空（未映射玩家的默认身份，优先于 `*=`） |
| mirror_to_game | true（AI 回复是否 tellraw 进游戏） |
| wake_keywords | ["@纺希", "纺希", "bot"] |
| proactive_rate | 0（0–100整数百分比） |

沿用 MVP 观测行为：inject_scope=whitelist 且 inject_whitelist 为空时仍向全部会话注入。读权限和发言权限相互独立。日志学习的玩家名仅保存在有界观察集合中，不授予权限。

## 权限与接口

Permissions.is_owner(user_id,event=None) 必须收到可信事件并匹配消息发送者；没有事件、发送者不符或混合用户批次均保守拒绝。framework 模式优先封装 agent 内部 _is_file_session_allowed / _is_exec_session_allowed；若内部调用报错则拒绝，不能用磁盘覆盖拒绝结果。接口不可用时读取 get_config_path()/plugins/agent.json 的 file_access/exec_access.permission_mode 和 session_list。文件缺失/损坏拒绝。磁盘回退无法还原 WebChat adapter 特殊开关，因此 WebChat 回退拒绝；活实例可正常判定。custom 使用 owner_ids；游戏名和群管理员身份永远不授予操作权限。跨适配器部署应避免不同平台用户 ID 碰撞，可用 framework 模式区分个人 SID。

读=inject_scope；说=act_whitelist；操作=is_owner + can_act。所有操作守卫记录 audit.jsonl（仅时间、用户、SID、动作标签、结果，不记录命令或凭据）。

所有页面/API 均 auth=True，使用框架 WebUI JWT 登录态（同源 kira_token cookie）。未登录的拒绝由框架处理；部署时不要关闭 WebUI 鉴权。

- GET /api/plugin/mc_owner_monitor/config：脱敏配置与 schema。
- POST /api/plugin/mc_owner_monitor/config：更新配置并自动重载；覆盖配置前 .bak 备份。
- GET /api/plugin/mc_owner_monitor/sessions：仅 sid/title/type/adapter，include_content=False, kind=im。
- POST /api/plugin/mc_owner_monitor/rcon/test：测试已保存配置，只执行 list。
- 工具 mc_list_sessions、mc_rcon_test：要求可信服主身份和 can_act；不把会话列表注入上下文。
- 原有 mc_status、mc_recent_events 继续可读。

rcon_execute_guarded 是 Python 内部扩展入口，不向模型暴露任意命令工具；必须传可信事件。chat_bridge 的专用出口只构造 tellraw @a 的纯 text JSON，不拼接玩家文本为命令，不含 clickEvent。生成调用 ctx.run_agent(prompt,tools=[])，仅使用 text_response。

## 游戏内独立会话（mc:gm:server）

插件自带一个内部适配器 `mc`（`adapter/` 目录，`adapter.py` + `manifest.json`），并创建会话 `mc:gm:server`。它不是聊天平台，而是让游戏内对话成为一个**普通 KiraAI 会话**：

- 入站：日志里 `<玩家> 正文` → 构造 `KiraMessageEvent`（sender=身份映射后的 user_id，group=server/生电服）→ 写入会话缓冲 → `flush_session_messages("mc:gm:server")`。因此记忆注入、会话合并、工具调用全部照常，和 QQ 私聊没有区别。
- 出站：AI 在该会话的回复 → adapter 的 `send_group_message` → 插件 `channel.emit_outbound` → RCON `tellraw`（按 `reply_target` 决定 @a 或单发 `last_player`）。`mirror_to_game=false` 时只留痕不进游戏。
- 身份映射：`player_identities` 每行 `游戏名=QQ号`（`*=QQ号` 作兜底，`default_identity` 优先于它）。映射后游戏内说话就记在先生这个 QQ 号身上，与 QQ 记忆完全互通；未映射的玩家记为 `mc:游戏名`。
- 上下文互通：交给会话合并插件 `kira_session_merger`，本插件不改它的代码。需要在合并插件设置里：`allowed_adapters` 含 `mc`，并开启 `merge_across_adapters`（跨适配器合并）。请按部署环境自行配置后重载合并插件。
- 触发条件沿用 `owner_names` + `wake_keywords` + `proactive_rate` + at least one `reply_sessions` 可发言；不会每个玩家每句话都叫醒 AI。
- 降级：adapter 注册失败或注入异常时回落到原 `ctx.run_agent` + `context_digest` 路径，并写 audit 标签 `mc_inject_failed` / `game_reply_failed`。
- 部署后需要：重载 `mc_owner_monitor`（注册 mc 适配器、建会话）、重载 `kira_session_merger`（应用合并范围），并在插件配置里填 `player_identities`。

## 回话与限制

只有 owner_names 内玩家的聊天可触发唤醒/概率回话，同时至少一个 reply_sessions 通过 can_act，且总开关和 RCON 已启用。游戏名仅允许对话，不允许服务器写操作。关键词大小写不敏感、子串匹配；概率使用 0–99 随机整数。队列64项，单条串行处理后间隔2秒；LLM最长60秒。回复截断为500字符，去除换行/NUL并使用 JSON 转义。reply_target 为 player（默认）时用 tellraw <玩家名> 只回说话的人，为 all 时用 tellraw @a 全服广播；玩家名不合法（非字母数字下划线或超过16位）时自动退回全服。chat_history_count 控制注入上下文的最近聊天原文条数：聊天行排在告警之后，只使用剩余字符空间，不会挤掉P0/P1告警；死亡仍只计数。成功后同步回话内容至所选的允许发言会话。不要选择不应接收游戏聊天的目标。

回环防护保存最近256个正文hash（含[Kira]前缀变体），进程内生效。首次启动不重放历史日志；重载沿用 cursor。队列和hash不持久化，插件重载会丢弃待回复内容。日志可能由 mod 生成伪造聊天，因此 owner_names 不是安全身份认证机制。

RCON精确处理分片TCP读取、包长度/终止符/响应ID、认证拒绝和超时。断线后下次显式请求重连，不自动重放结果不明的命令。当前命令输出仅读取一个RCON响应包；list/tellraw适用，超长多包命令输出不完整。本插件每次出口使用独立连接，避免并发串包。线程中的一次RCON在插件取消后最多继续到超时，无法撤回已经发出的命令。

## 离线验证

在 Kira 工作目录执行：

```text
venv\Scripts\python.exe -m unittest discover -s data/plugins/mc_owner_monitor/tests -v
```

测试使用假socket、假session manager、假agent和假notice，不连接服务器、不发送真实消息、不启动框架。原MVP解析/游标/聚合/限长测试保留；原硬编码身份测试替换为可移植权限回归。py_compile 覆盖所有插件与测试 Python 文件。


## Server event AI turns

Server alerts now wake the registered `mc:gm:server` IM session through the existing session buffer and `flush_session_messages` API. This session must be explicitly present in `act_whitelist`; `alert_sessions` is retained for compatibility but is no longer used for server alert fan-out. Monitor messages use `mc:log-monitor` / 服务器日志监控 and never inherit player identity mappings.

The default event types are `tick_lag`, `crash`, and `error`. Configure `alert_event_types` to select other supported event types or use an empty list to disable wakes. `tick_threshold_ms` defaults to 3000: P1 stalls wake on the first event; lower-priority stalls require `alert_repeat_hits` (default 2) within `alert_repeat_window_seconds` (default 60). Each event type has an independent cooldown using `alert_cooldown_minutes` (default 5). Log scanning runs every second and queues events immediately, independently of AI turn completion.

An optional, bounded RCON `list` supplies current players. Failure leaves players unknown and still permits the turn. `alert_turn_timeout_seconds` (default 120) logs missing completion; it does not cancel an already published framework turn. Normal completion can include deliberate silence. Failed attempts retain their cooldown to avoid retry storms.

MC replies reuse `tellraw` with the configured `<纺希>` speaker format. Failed game sends are logged and the framework retains the outgoing chain and turn memory in the MC session. This fallback depends on framework history/memory persistence being available. The MC session is restricted to `mc_status`, `mc_recent_events`, and text replies: tool execution and delegation are blocked, and executable XML tags are removed before tag parsing. Perform owner operations through an independently authenticated owner session.

Reload this plugin after a source update; neither the KiraAI process nor Minecraft needs restarting. Settings saves use the existing framework plugin reload mechanism. Offline regression command: `venv\Scripts\python.exe -m unittest discover -s data/plugins/mc_owner_monitor/tests -p "test_*.py" -v`. Tests replace models, adapters and RCON and perform no live RCON writes.


## 发布包配置与英文界面

WebUI 右上方 Language / 语言 可切换中文与英文，也支持 ?lang=en。所有 schema 字段均有 zh/en 文案。

owner_report_session 默认空，关闭定向服主报告；如需启用，填写服主个人 SID，并同时加入 reply_sessions 和 act_whitelist。告警仍由 mc:gm:server 会话处理。请按自己的身份与环境设置告警提示、玩家映射及 RCON 密码。包内不含本机配置。

安装需要 KiraAI >=3.4.0；仅满足文件格式并不代表兼容旧版本核心。未填写 repo/license：未提供仓库地址与授权协议，不代作者决定。
