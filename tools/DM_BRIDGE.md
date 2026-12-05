# 抖音私信桥接运维手册

> 适用于 `douyin-dm-autoreply`。默认安装目录 `~/douyin-dm`，下文用它举例；装在别处就换成实际路径。

## 进程

- `dm_bridge.py run`：常驻 Playwright，只收信/发信，不生成回复。
- `dm_guard.py`：纯进程保活，30 秒巡检，心跳 >120 秒重启，写 `sweep.flag`，跑清理/火花/对象主动任务。
- 值守智能体：唯一一个，按 `VM_TASK.md` 循环写回复。不要开第二个。

## 启停

```bash
cd ~/douyin-dm/tools

# 启动桥接
setsid ./run_bridge.sh >/dev/null 2>&1 < /dev/null &

# 启动保活
setsid ../.venv/bin/python dm_guard.py >/dev/null 2>&1 < /dev/null &

# 停止
pkill -f 'dm_bridge.py run'
pkill -f 'dm_guard.py'
```

停止后确认没有残留 Chrome 占用 `_cache/douyin-dm-profile`，否则下次可能 `chat_not_ready`。

## 状态

```bash
cat ~/douyin-dm/_shared/state/douyin-dm/bridge-status.json
cat ~/douyin-dm/_shared/state/douyin-dm/guard-status.json
tail -n 50 ~/douyin-dm/_shared/state/douyin-dm/log.jsonl
```

- `running=true`、`observer=true`、`last_heartbeat` 在 2 分钟内 → 正常。
- `pending` 是待回复数；`error` 非空看 `log.jsonl`。
- `login_required=true` → 重新登录，删 `state/login_required.flag`，清空 `_cache/douyin-dm-profile`，再启动。

## 队列

```text
_shared/state/douyin-dm/queue/
├── pending/       待回复事件（<message_id>.json）
├── replies/       值守写好的回复，桥接串行发送
├── sent/          已发送
├── failed/        发送失败
├── stale/         对方又发新消息，旧的被取代
├── skipped/       triage 判为不用回
├── needs_human/   敏感/拿不准，等人工
├── outbox/        主动任务（对象聊天）
├── video/         带 item_id 的视频待解析
├── video-done/    视频简报
└── admin_ask/     等管理员答复的请示
```

- 回复文件 `event_id` 必须用 pending 文件名，不是事件里的 id。
- 同一会话只保留最新 pending，旧的移 `stale`。
- 一条 reply 可带多条 `text/emoji/sticker`，桥接逐条发，任一条失败即停。

## 登录态

- 文件：`_shared/secrets/douyin/cookies/default.json`（Playwright `storage_state`）。
- **必须带 `origins`（localStorage）**；只导 cookies 会停在登录页。
- 本地有头浏览器登录后导出，再传到运行机器；不要提交到 Git。
- 云主机数据中心 IP 可能弹滑块，优先在本地登录后导出。

## 回复与管理员

- 值守只写 `queue/replies`，不直接调发送。
- 拿不准：`dm_admin.py ask --event <id> --question "..." --draft "..."`。
- 管理员回复作为 pending 进来：`dm_admin.py answer --event <path>`，按“回/不回/自定义”落回复或归档。
- 没设管理员：`dm_needs_human.py` 挂起。

## 视频

- 分享卡带 `item_id` → `queue/video/<event>.json`，事件 `needs_video=true`；视频卡片的作者名不是正文。
- 视频智能体跑 `dm_video_brief.py --event <id>`，走网页版「AI抖音」面板，输出 `queue/video-done/<id>.json`；附带 OCR/截图交叉校验。
- `comment_ok=false` 时只聊画面，不编评论区；AI 面板认错主体时以 `ocr`/`page_comments` 为准。

## 常见故障

| 现象 | 先看 | 处理 |
| --- | --- | --- |
| 回复掉了 | `bridge-status.last_heartbeat` | 心跳停/进程没 → guard 会拉起；`login_required` 重新登录 |
| 已读没回 | `log.jsonl` 有没有 `queued` | 有 queued 没 sent → 值守没写；没 queued → 补扫/登录 |
| 重复发送 | `ps` 里几套桥接/值守 | 只留一套，先停多余值守再留一个桥接 |
| `chat_not_ready` 循环 | `login_required.flag` | 停桥接，删 profile 和 flag，重登再启 |
| 页面一直骨架屏/聊天不加载 | 桥接启动参数 | 确认带 `--ignore-certificate-errors`；补上后重启 |
| `verify_failed` | 会话预览 | 可能已发出；不要手动重发，桥接有双校验 |
| 视频没回 | `queue/video*` | 有 item_id 跑 brief；没有就回“你跟我说说讲的啥” |

## 安全

- `_shared/secrets`、`_shared/state`、`_cache` 永远不进 Git。
- `pending/replies/needs_human` 不自动删；清理只用 `dm_cleanup.py`。
- 不把 Cookie、验证码、住址、银行卡写进回复或日志。
