# 架构与组件（可移植版）

## 目录

```text
<安装目录>/
├── tools/                     # 所有 dm_*.py
├── .venv/
├── cache/playwright/          # Chromium
├── state/                     # 进程日志 bridge.out.log / guard.out
├── _shared/
│   ├── state/douyin-dm/       # 队列、人设、日志、记忆
│   ├── secrets/douyin/cookies/default.json
│   └── data/dsh-memewiki/     # 梗库（可选）
└── _cache/douyin-dm-profile/  # Playwright persistent profile
```

代码不写死根路径：每个工具用 `Path(__file__).resolve().parents[1]`，整个目录可以搬。

## 组件

| 文件 | 作用 |
| --- | --- |
| `dm_bridge.py` | 常驻 Playwright：扫会话、补扫、入队、消费 replies、串行发送并核对；不生成回复 |
| `dm_autoreply.py` | 页面操作库：会话列表、打开会话、收消息、发送、校验 |
| `dm_guard.py` | 纯进程保活：30 秒巡检、心跳 >120 秒重启、补扫、登录失效、清理、火花/主动任务 |
| `dm_setup.py` | 一键初始化：建目录、写通用人设、可选管理员/对象 |
| `dm_admin.py` | 可选管理员：`ask` 发请示、`waiting` 看等待、`answer` 按答复落回复/归档 |
| `dm_triage.py` | 判断值不值得回；关系、亲密度、`is_owner`、`auto_reply_allowed`、`meme_hits` |
| `dm_pending.py` | 列出 reply/review/needs_human 积压 + 主动任务 + 当天 8 条梗 |
| `dm_wait.py` | 等一条值得回的新事件，自动归档明显 skip |
| `dm_reply.py` / `dm_reply_many.py` | 写单条/批量；校验 triage、陌生人、机器话 |
| `dm_wait_result.py` | 等本轮发送终态 |
| `dm_skip.py` / `dm_needs_human.py` | 归档不回 / 挂起等人工 |
| `dm_persona.py` | 人设读写与 render |
| `dm_persona_learn.py` | 只读采样：风格统计 + 梗候选 |
| `dm_learn_meme.py` | 把聊天学到的梗写入本地词库 |
| `dm_web_search.py` | 网页查梗/黑话；`--learn` 写库并标褒/中/贬 |
| `dm_known.py` | 手动熟人名单：list/add/remove |
| `dm_memes.py` | dsh-memewiki 全库 + 本地学到的梗检索 |
| `dm_memory.py` | 对象记忆：context/remember |
| `dm_stickers.py` | 账号快捷表情/表情包编号 |
| `dm_proactive.py` | 火花续命 + 对象主动任务（guard 调用） |
| `dm_media.py` | 图片/表情包/视频下载（旧路径） |
| `dm_video.py` / `dm_video_brief.py` | 视频走「AI抖音」面板；brief 产出给回复侧 |
| `dm_cleanup.py` | 定期清理媒体/临时/归档 |
| `dm_style.py` | 机器话硬校验（robot_talk） |

## 消息检测

1. 读会话列表 `title/preview/time/unread/streak`。
2. 与 `conversation-state.json` 的 `preview+time` 对比；变了或 `unread>0` 就打开。
3. 管理员/本人会话每 5 分钟强制开一次，不依赖红点，防漏。
4. 取最后一条：对方发的、id 不在 `bridge-seen.json`、不在 `pending` 才入队。
5. 入队前跑 `dm_triage`；明显 skip 只记 `ignored_skip`，不写 pending。
6. 首次运行只建基线；历史未回交给 `sweep`。
7. `guard` 每 30 分钟写 `sweep.flag` 兜底。

## 队列

```text
pending/<id>.json → replies/<id>.json → sent/<id>.json
                         ↓ 失败
                      failed/<id>.json
                         ↓ 对方又发新消息
                      stale/<id>.json（新消息重新入队）

outbox/<task>.json（主动任务）→ replies/<task>.json（proactive=true）
video/<event>.json → video-done/<event>.json（视频简报）
admin_ask/<event>.json（等管理员）
```

- 回复文件 `event_id` 用 pending 文件名，不是事件里的 id。
- 同一会话只保留最新 pending，旧的移 stale。
- 一条 reply 可带多条 `text/emoji/sticker`，桥接逐条发，任一条失败即停。

## 管理员（可选）

- 配置 `persona.admin`；没有就 `enabled=false`。
- 拿不准：`dm_admin.py ask` 写 `admin_ask` + 给管理员发一条 proactive 私信。
- 管理员回复作为 pending 进来；`dm_admin.py answer` 解析“回/不回/自定义”，写原消息 replies 或归档。
- 管理员消息 `triage.is_owner=true`，不按陌生人 skip；但仍受安全红线约束。

## 视频

- 桥接从分享卡 fiber 取 `item_id`，事件带 `needs_video=true`，同时写 `queue/video/<event>.json`。
- 值守不自己开浏览器：派专职视频智能体按 `VIDEO_AGENT.md` 跑 `dm_video_brief.py --event`。
- 脚本打开 `https://www.douyin.com/video/<id>` 沉浸页 → 关引导层 → DOM click `.ai-douyin-entry` → 读 `.douyin-chat-editor` 上方 7 层父节点 innerText → 再问“评论区在说什么”和“画面里实际拍了什么”。
- 脚本会截图并 OCR 顶部字幕；`page_comments`/`ocr`/`screenshot` 与 AI 面板冲突时，以画面证据为准。
- 输出 `topic/points/comments/page_comments/ocr/screenshot/reply_hint/comment_ok/source`；`comment_ok=false` 时不许聊评论区。
- 失败最多两次，回“这个我没刷出来，你跟我说说讲的啥”。

## 学习

- `dm_persona_learn.py` 停桥接后只读采样，输出 `style_profile` 和 `meme_candidates`。
- `dm_learn_meme.py import/add` 写 `state/memes-learned.json`。
- `dm_memes.load_all()` 把学到的梗并入检索缓存；`brief/lookup/search` 都能命中。
- 隐私：样本含原文，确认后删；只存脱敏的词/用法/例子。

## 状态与诊断

`_shared/state/douyin-dm/`：

- `bridge-status.json`：running、observer、last_heartbeat、pending、error
- `guard-status.json`：进程、心跳年龄、actions、login_required
- `conversation-state.json`：每个会话上次 preview/time/last_id/streak
- `spark-state.json`、`memory/`、`memes-daily.json`、`memes-learned.json`
- `log.jsonl`：queued/sent/send_failed/stale/sweep/guard_action…
- `responder.log`：谁、说了什么、回了什么、结果

排查顺序：

1. `guard-status` 心跳 <120、pending=0、replies_waiting=0 → 基础设施正常。
2. `log.jsonl` 有没有新 `queued`。
3. 有 queued 没 sent → 值守没写/没落盘。
4. 有 replies 没 sent → 发送卡住，重启桥接。

## 历史踩坑

1. 未读红点不可靠 → 预览+时间，另有补扫。
2. 虚拟列表滚动 → 先回顶部再逐屏找。
3. 重复桥接/僵尸 → 按命令行整棵树匹配，`killpg` 清 Chrome。
4. 只导 cookies 不够 → `storage_state` 必须带 `origins`。
5. `verify_failed` 误报 → 预览 + 输入框清空双校验。
6. 登录失效 → `login_required.flag`，停止反复重启。
7. `chat_not_ready` 反复 → 清 `_cache/douyin-dm-profile` 再启动。
8. 采样吃未读 → 先停桥接和 guard。
9. 火花按 24h 估算，剩 60 分钟自动续；对象主动有间隔/日限额/安静时段。
10. 机器人话硬拦：`dm_style.ROBOT_TERMS`，`dm_reply` 报 `robot_talk`。
