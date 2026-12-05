# Minecraft Owner Monitor

只读日志观测、受权限约束的告警与游戏内回话。纯标准库 RCON，不依赖第三方 RCON 包。

## 部署与启用

复制本目录中的 main.py、permissions.py、settings.py、rcon_client.py、chat_bridge.py、schema.json、README.md、web/、tests/ 至插件目录；同时更新 alerts.py；保留原有 events.py、tailer.py、manifest.json。不要复制 .bak、__pycache__ 或工作区外辅助脚本。

在 Kira 插件管理中重载本插件一次，使新增页面/API/工具注册生效，不必重启 KiraAI 或 Minecraft。打开侧栏「Minecraft 设置」（/page/plugin/mc_owner_monitor/settings/）。所有字段都在页面中可编辑；通用插件表单也使用真实框架 schema 类型。

1. 设置日志路径。默认 logs/latest.log 相对 Kira 工作目录，请按部署环境修改。
2. 选择告警目标 alert_sessions；direct_push 默认 true，direct_push_sessions 默认空并沿用 alert_sessions。直接推送目标不依赖 AI 的 act_whitelist。AI 发言及游戏回话仍配置 act_whitelist 和 reply_sessions。支持 QQ/WebChat 私聊和群聊。
3. 默认 owner_mode=framework；需要 framework 当前会话与可信发送者个人 SID 同时拥有文件或命令权限。群 SID 获权不授予任何群成员个人权限。custom 模式填写 owner_ids（可信平台发送者 ID），仍要求当前 SID 在 act_whitelist。
4. 填写 RCON 主机、端口、密码及超时，启用 rcon_enabled，保存，然后点击「测试已保存的 RCON 连接」。只执行 list。修改未保存的字段不影响测试。
5. owner_names 只填写服主本人的游戏名（身份识别大小写不敏感），并在 player_identities 显式映射到你在 owner_ids 中填写的 QQ 号；不影响其他玩家聊天。wake_keywords 每行一项；proactive_rate 默认 0，无唤醒词时不回话。

自定义页面保存通过框架 update_plugin_config 持久化并自动重载本插件。通用表单保存也由框架重载。无需重启服务器。密码页面不回显，留空保留，勾选专用复选框才清除。插件自己的 GET /config 不返回密码；框架通用配置接口/磁盘配置仍由框架管理，密码在 JSON 中明文存储，需保护文件。

## 默认配置

| 字段 | 默认值 |
|---|---|
| enabled | true |
| log_path | logs/latest.log |
| inject_scope | all |
| inject_whitelist | [] |
| alert_sessions | [] |
| direct_push | true（插件立即直发） |
| direct_push_sessions | []（沿用 alert_sessions） |
| reply_sessions | [] |
| tick_threshold_ms | 3000 |
| snapshot_count | 12 |
| snapshot_chars | 2000 |
| alert_cooldown_minutes | 5 |
| act_scope | whitelist（仅支持白名单；旧 all 自动收紧） |
| act_whitelist | [] |
| owner_mode | framework |
| owner_ids | [] （留空即不授权任何人，必须自行填写服主 QQ 号） |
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

Permissions.is_owner(user_id,event=None) 必须收到可信事件并匹配消息发送者；没有事件、发送者不符或混合用户批次均保守拒绝。framework 模式优先封装 agent 内部 _is_file_session_allowed / _is_exec_session_allowed；若内部调用报错则拒绝，不能用磁盘覆盖拒绝结果。接口不可用时读取 get_config_path()/plugins/agent.json 的 file_access/exec_access.permission_mode 和 session_list。文件缺失/损坏拒绝。磁盘回退无法还原 WebChat adapter 特殊开关，因此 WebChat 回退拒绝；活实例可正常判定。custom 使用 owner_ids；游戏名和群管理员身份永远不单独授予操作权限。MC 操作须每条消息均带 mc_player 来源、属于 owner_names 且经 player_identities 显式映射到 owner_ids 中的真实发送者，并通过 owner_ids 和 act_whitelist 校验；默认身份、星号兜底、混合玩家批次均不能借用服主权限。MC 文件和 shell 工具仍禁止，包括服主，保留既有安全策略。跨适配器部署应避免不同平台用户 ID 碰撞，可用 framework 模式区分个人 SID。

读=inject_scope；AI发言=act_whitelist；配置的直接推送目标独立授权告警发送；操作=is_owner + can_act。所有操作守卫记录 audit.jsonl（仅时间、用户、SID、动作标签、结果，不记录命令或凭据）。

所有页面/API 均 auth=True，使用框架 WebUI JWT 登录态（同源 kira_token cookie）。未登录的拒绝由框架处理；部署时不要关闭 WebUI 鉴权。

- GET /api/plugin/mc_owner_monitor/config：脱敏配置与 schema。
- POST /api/plugin/mc_owner_monitor/config：更新配置并自动重载；覆盖配置前 .bak 备份。
- GET /api/plugin/mc_owner_monitor/sessions：仅 sid/title/type/adapter，include_content=False, kind=im。
- POST /api/plugin/mc_owner_monitor/rcon/test：测试已保存配置，只执行 list。
- 工具 mc_list_sessions、mc_rcon_test：要求可信服主身份和 can_act；不把会话列表注入上下文。
- 原有 mc_status、mc_recent_events 继续可读。

rcon_execute_guarded 保留为 Python 内部扩展入口，必须传可信事件。新增模型工具 mc_rcon_exec（输入 command 字符串）执行单条指令，输出最多2000字符；调用按 rcon_exec 标签审计，不记录指令或凭据。RCON关闭、密码为空、执行异常均返回明确错误文本。chat_bridge 的专用出口只构造 tellraw @a 的纯 text JSON，不拼接玩家文本为命令，不含 clickEvent。生成调用 ctx.run_agent(prompt,tools=[])，仅使用 text_response。

## 游戏内独立会话（mc:gm:server）

插件自带一个内部适配器 `mc`（`adapter/` 目录，`adapter.py` + `manifest.json`），并创建会话 `mc:gm:server`。它不是聊天平台，而是让游戏内对话成为一个**普通 KiraAI 会话**：

- 入站：日志里 `<玩家> 正文` → 构造 `KiraMessageEvent`（sender=身份映射后的 user_id，group=server/生电服）→ 写入会话缓冲 → `flush_session_messages("mc:gm:server")`。因此记忆注入、会话合并、工具调用全部照常，和 QQ 私聊没有区别。
- 出站：AI 在该会话的回复 → adapter 的 `send_group_message` → 插件 `channel.emit_outbound` → RCON `tellraw`（按 `reply_target` 决定 @a 或单发 `last_player`）。`mirror_to_game=false` 时只留痕不进游戏。
- 身份映射：`player_identities` 每行 `游戏名=QQ号`（`*=QQ号` 作兜底，`default_identity` 优先于它）。映射后游戏内说话就记在先生这个 QQ 号身上，与 QQ 记忆完全互通；未映射的玩家记为 `mc:游戏名`。
- 上下文互通：交给会话合并插件 `kira_session_merger`，本插件不改它的代码。需要在合并插件设置里：`allowed_adapters` 含 `mc`，并开启 `merge_across_adapters`（跨适配器合并）。本机配置已按此写好，重载合并插件后生效。
- 所有玩家均可通过 `wake_keywords` 唤醒；未命中时按 `proactive_rate` 随机回话，仍须至少一个 `reply_sessions` 可发言。`owner_names` 仅参与服主操作身份识别。
- 降级：adapter 注册失败或注入异常时回落到原 `ctx.run_agent` + `context_digest` 路径，并写 audit 标签 `mc_inject_failed` / `game_reply_failed`。
- 部署后需要：重载 `mc_owner_monitor`（注册 mc 适配器、建会话）、重载 `kira_session_merger`（应用合并范围），并在插件配置里填 `player_identities`。

## 回话与限制

所有玩家的聊天均可触发唤醒/概率回话，同时至少一个 reply_sessions 通过 can_act，且总开关和 RCON 已启用。游戏名仅允许对话；服务器指令必须另行通过真实sender.user_id的服主权限守卫。关键词大小写不敏感、子串匹配；概率使用 0–99 随机整数。所有玩家共用队列64项，单条串行处理后间隔0.2秒（正常注入路径）或2秒（降级路径）；LLM最长60秒。回复截断为500字符，去除换行/NUL并使用 JSON 转义。reply_target 为 player（默认）时用 tellraw <玩家名> 只回说话的人，为 all 时用 tellraw @a 全服广播；玩家名不合法（非字母数字下划线或超过16位）时自动退回全服。chat_history_count 控制注入上下文的最近聊天原文条数：聊天行排在告警之后，只使用剩余字符空间，不会挤掉P0/P1告警；死亡仍只计数。成功后同步回话内容至所选的允许发言会话。不要选择不应接收游戏聊天的目标。

回环防护保存最近256个正文hash（含[Kira]前缀变体），进程内生效。首次启动不重放历史日志；重载沿用 cursor。队列和hash不持久化，插件重载会丢弃待回复内容。日志可能由 mod 生成伪造聊天，因此 owner_names 不是安全身份认证机制。

RCON精确处理分片TCP读取、包长度/终止符/响应ID、认证拒绝和超时。断线后下次显式请求重连，不自动重放结果不明的命令。当前命令输出仅读取一个RCON响应包；list/tellraw适用，超长多包命令输出不完整。本插件每次出口使用独立连接，避免并发串包。线程中的一次RCON在插件取消后最多继续到超时，无法撤回已经发出的命令。

## 离线验证

在 Kira 工作目录执行：

```text
venv\Scripts\python.exe -m pytest data/plugins/mc_owner_monitor/tests -q
```

测试使用假socket、假session manager、假agent和假notice，不连接服务器、不发送真实消息、不启动框架。原MVP解析/游标/聚合/限长测试保留；原硬编码身份测试替换为可移植权限回归。py_compile 覆盖所有插件与测试 Python 文件。


## Server event AI turns

服务器日志通过 alerts.consider 判定后，插件先用 ctx.send_message_chain(SID, MessageChain([Text(...) ])) 直接发送人话报告，再独立调度 mc:gm:server 的 AI 唤醒。direct_push 默认 true；direct_push_sessions 默认 []，为空沿用 alert_sessions。设置页支持编辑这两个字段。关闭 direct_push 仅关闭直发，AI 唤醒仍按自身白名单工作；所有目标都为空时不发送。配置目标即授权该出口，无需把目标或 mc:gm:server 加入 AI 发言白名单才能直发。

扫描每秒一次，只入队，不等待网络或模型。每条事件 RCON list 最多等待 0.20 秒；各目标并发、分别最多等待 0.65 秒，总预算约 0.85 秒（不含本地调度/磁盘开销）。单个目标失败只记日志，继续其他目标及 AI 流程，不自动重试。在线读取失败显示“未知”；报告含发生时间、P等级、日志级别、ms/ticks、在线名单、高延迟持续状态。审计使用 Permissions.audit，动作 direct_push，仅记录 SID、时间和结果等元数据，不记录凭据。

同一日志证据去重沿用 tick_alerts.json；同类型沿用 alert_cooldown_minutes 冷却，直发不依赖 AI 成功。tick_threshold_ms 默认 3000，达到阈值立即上报，低于阈值始终静默。持续高延迟（相邻间隔不超过60秒）保留持续状态，持续报告同样受冷却约束。默认事件类型 tick_lag/crash/error；alert_event_types 可选择其他类型或以空列表关闭。AI 完成由 alert_turn_timeout_seconds 观察，不影响已完成的插件直发。

Direct delivery defaults to enabled (`direct_push=true`). `direct_push_sessions=[]` inherits `alert_sessions`; explicitly configured destinations authorize the output independently of the AI whitelist. Accepted alerts are sent as plain text by the plugin before a separate AI wake task is scheduled. Neither AI completion nor a reminder is required. A bounded read-only RCON `list` supplies online players; failures show unknown. Scanning only queues events. Concurrent destination sends have individual timeouts and failure isolation (approximately 0.85 seconds per event in normal scheduling). Tick evidence deduplication and per-type cooldown apply even when the AI fails; below-threshold stalls remain silent. Each send is audited with action `direct_push`.

MC replies reuse `tellraw` with the configured `<纺希>` speaker format. Failed game sends are logged and the framework retains the outgoing chain and turn memory in the MC session. This fallback depends on framework history/memory persistence being available. The MC session allows `mc_status`, `mc_recent_events`, `session_send` (only to a private DM whose user id is listed in `owner_ids`), and text replies. Only the owner in the current `mc:gm:server` session additionally receives `mc_rcon_exec`: the session must be in `act_whitelist` and the real mapped `sender.user_id` must be in `owner_ids` (default empty — nobody is authorized until you configure it), regardless of `owner_mode`. Unmapped `mc:<player>` identities, game names, group roles, monitor events, mixed-sender batches and other MC sessions cannot grant access. Other adapters retain the existing `is_owner` / `can_operate` rules. Shell, file, delegation tools and executable XML actions remain blocked for everyone in MC. Example tool arguments: `{"command":"list"}`. Configure explicit trusted player mappings; a wildcard or default identity pointing at an owner treats every matching player as that owner and must not be used for untrusted players.

Reload this plugin after a source update; neither the KiraAI process nor Minecraft needs restarting. Settings saves use the existing framework plugin reload mechanism. Offline regression command: `venv\Scripts\python.exe -m unittest discover -s data/plugins/mc_owner_monitor/tests -p "test_*.py" -v`. Tests replace models, adapters and RCON and perform no live RCON writes.
