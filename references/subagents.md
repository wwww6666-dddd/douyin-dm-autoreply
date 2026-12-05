# 子智能体编排（最终方案）

## 为什么必须用子智能体

主对话是“一轮对话”模型。用户一发消息，当前轮次的工具调用会被抢占，常驻 `dm_wait` 必然断；把回复循环放进主对话，就会出现“回一句停半天”。

子智能体有独立执行循环，不占主对话轮次。最终方案是：**只有一个值守子智能体负责写回复，监测交给纯进程 `dm_guard.py`，发送交给 `dm_bridge.py`。**

## 角色

| 角色 | 类型 | 职责 | 禁止 |
| --- | --- | --- | --- |
| 值守 | OrganizerAgent（只 1 个） | 读 `pending`/`outbox`、按 `persona.json` 写回复、处理对象主动任务、落盘、等发送结果、继续等 | 不要重启桥接、不要做监测、不要开第二个写回复者 |
| 保活 | 纯进程 `dm_guard.py` | 心跳/进程/补扫/登录失效/定期清理/每日梗库/主动任务调度 | **绝对不要写回复、不要调用 dm_reply** |
| 发送 | 纯进程 `dm_bridge.py` | 串行消费 `replies`、发送文字/表情/表情包、核对 | 不生成回复 |

## 创建指令

```text
create_agent(agent_type="OrganizerAgent", title="抖音值守回复",
  hint="先完整读 <安装目录>/tools/VM_TASK.md 和 DM_BRIDGE.md；每轮先 dm_admin.py waiting，再 dm_pending.py 看积压，dm_wait.py→按 persona.json 写→dm_reply_many.py/dm_reply.py→dm_wait_result.py 常驻循环；持续值守不要停。")
```

`<安装目录>` 安装后由 `dm_setup.py` 打印；不要写死某台机器的路径。

## 创建后立刻钉分工

用 `send_message` 给值守：

```text
只保留你一个“写回复”的执行者，不要并行开多个子 agent 都去写回复；发送由 dm_bridge.py 串行消费 replies，监测由 dm_guard.py 负责。每轮先 dm_pending.py 看积压，再逐条写、批量落盘。每轮先读 persona.json，短、口语、有人味，不套模板。
```

## 主 agent 的边界

- 创建后**停止自己的 `dm_wait` 循环**，不要再抢 pending。
- 不要替值守写回复，除非值守明确停摆且用户要求接管。
- 用户插话时正常回答；回答完不要重启自己的循环，值守还在跑。
- 需要了解状态时用 `peek_task_progress(organizer_ids=[...])`，不要去抢队列。

## 值守子 agent 的循环

1. `dm_persona.py render` 读当前人设。
2. `dm_admin.py waiting` 看有没有等管理员答复的请示；有管理员新消息先 `dm_admin.py answer`。
3. `dm_pending.py` 看有没有值得回的积压 + 对象主动任务 + 当天 8 条热身梗（`memes.total=6792`，全库不是 8 条；默认只显示 reply/review/spark/proactive/needs_human；skip 用 `dm_skip.py` 归档）。
4. `dm_wait.py --timeout 240` 等新事件；它会自动跳过明显的“谢谢/好的/收到”，并把 `reply` 排在 `review` 前面。
5. 读 `event.context` 和 `triage`，先判断会话是否已经结束；纯表情要接、有火花计数（亮/灰）或 `persona.known` 才按熟人，完全没有火花计数、只有聊天记录的先问管理员；对象收尾不自动 skip。`triage.auto_reply_allowed=false`（无火花计数/无聊天记录）不要自动写，先人工判断；`is_owner=true` 优先听。
6. 拿不准（review 判断不了、涉及钱/约见/身份/争议）→ `dm_admin.py ask`（设了管理员）或 `dm_needs_human.py`（没设）。
7. 对象回复先 `dm_memory.py context`；她说过“我喜欢/我不喜欢/我怕/我最近…”要 `remember`。对方话里有不懂的梗，先看 `triage.meme_hits`（全库 + 聊天学到的梗），不够再 `dm_memes.py brief`，本地没有就 `dm_web_search.py "<原话> 是什么梗"`，查明白 `--learn` 写库并标褒/中/贬，别硬猜；8 条热身不是全部。
8. `dm_reply.py --event <path> --reply "<文本1>" --reply "<文本2>" --emoji "续火花"`，或 `--message '{"type":"sticker","index":8}'`；多条用 `dm_reply_many.py`。自动回复对对象、有火花计数（亮/灰）的熟人、`persona.known` 手动熟人和管理员放行；无火花计数、无手动熟人标记的需管理员点头后 `--admin-ok`；旧陌生人需确认后 `--force`。
9. `dm_wait_result.py --event <id> --timeout 90` 确认。
10. 回到第 2 步，不要停。

主动任务：

- `triage.action=spark`：通常是 `dm_proactive.py` 已自动写好的“续火花”表情，核对即可，不用重写。
- `triage.action=proactive`（`kind=partner_chat`）：看 `dm_memory.context` 和 `task.suggested_angles`，写 1-3 条短消息，用 outbox 路径作为 `event`。
- 她刚说完就走正常 pending，不要同时再开主动任务；安静时段/日限额由 `dm_proactive.py` 管。

## 监测（纯进程）

`dm_guard.py` 每 30 秒：

1. 读 `bridge-status.json`、`guard-status.json`。
2. 心跳 >120 秒 / 进程死 / `replies` 卡 >120 秒 → 重启桥接。
3. 每 30 分钟写 `sweep.flag` 补扫。
4. 每 6 小时跑 `dm_cleanup.py` 清理媒体/临时文件/截图/归档队列。
5. `chat_not_ready` → 写 `login_required.flag`，停止反复重启，等人工重新登录。
6. 每天 8 点后检查 `memes-daily.json` 日期，过期就 `dm_memes.py refresh` + `dm_memes.py daily --force`；这只刷新词库和 8 条热身，全库检索仍走 `brief/lookup/search`。
7. 每 90 秒跑 `dm_proactive.py tick`：火花剩 <=60 分钟自动写“续火花”；对象太久没聊写 outbox 任务。

## 故障恢复

- 值守完成/进入 idle：先 `send_message` 唤醒同一个 agent 继续；它的上下文还在。
- 值守彻底不可用：新建一个值守 agent，但先确认旧的不再运行，避免两个写回复者。
- 发现重复发送：立即停掉多余的值守 agent，只保留一个；桥接不用动。
- 监测/保活不要新建 Agent，交给 `dm_guard.py`。

## 判断是否正常

`guard-status.json`：

- `actions` 为空
- `heartbeat_age < 120`
- `pending = 0`
- `replies_waiting = 0`

满足以上说明基础设施健康，问题在回复侧（值守 agent 不在或轮次被占），不在监测。
