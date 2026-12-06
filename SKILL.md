---
name: douyin-dm-autoreply
description: 抖音私信 AI 值守自动回复（可移植版）。当用户要 7×24 挂机回抖音私信、装一套自己的自动回复、迁移值守、排查“回复掉了/已读没回/视频没回”时使用。支持可选管理员：拿不准要不要回、怎么回时先发给他决定；不设管理员也能跑。支持对象记忆、多条消息、账号表情包、火花续命（含灰火花）、手动熟人、梗搜索与写库、视频解析与 OCR 校验、聊天风格学习。
---

# 抖音私信 AI 值守（可移植版）

> 一套“桥接收发 + 一个值守智能体写回复”的私信托管。**同一账号同一时间只能跑一套**，双开会重复回复、触发风控。

## 装在什么地方

- 代码包：仓库根目录的 `tools/`（30 个 `dm_*.py`，核心工具用相对根路径，复制到任意目录都能跑）
- 安装脚本：`assets/install.sh`（可选，把仓库工具装到指定目录并建 venv；已有仓库时直接按下一步初始化即可）
- 默认安装目录：`~/douyin-dm`，也可换成任意路径
- 状态、队列、登录态都在安装目录内，不写系统目录

## 首次安装（3 步）

### 1. 拉代码 + 装依赖

Linux / macOS：

```bash
git clone https://github.com/wwww6666-dddd/douyin-dm-autoreply.git ~/douyin-dm
cd ~/douyin-dm
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PLAYWRIGHT_BROWSERS_PATH=$PWD/cache/playwright .venv/bin/playwright install chromium
```

Windows（PowerShell）：

```powershell
git clone https://github.com/wwww6666-dddd/douyin-dm-autoreply.git "$HOME\douyin-dm"
cd "$HOME\douyin-dm"
python -m venv .venv
& ".\.venv\Scripts\pip.exe" install -r requirements.txt
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\cache\playwright"
& ".\.venv\Scripts\playwright.exe" install chromium
```

也可以手动下载 ZIP 解压到任意目录，再建 venv，效果一样。

可选：视频 OCR 交叉校验依赖系统 `tesseract` 和 ImageMagick `convert`（Debian/Ubuntu：`tesseract-ocr imagemagick`）；不装则自动跳过 OCR，不影响收发。

### 2. 初始化（会问人设，可选管理员）

```bash
cd ~/douyin-dm/tools
../.venv/bin/python dm_setup.py --interactive
```

会依次问：怎么称呼账号主人、昵称/外号、城市、身份、说话语气、**有没有管理员**、**有没有对象要主动聊**。全部可以留空。

也可以非交互：

```bash
../.venv/bin/python dm_setup.py --name "小王" --city "郑州" --admin-title "老王" --yes
../.venv/bin/python dm_setup.py --no-admin --yes
```

### 3. 登录 → 起桥接 → 起值守

1. 本地有头浏览器打开 `https://www.douyin.com/chat?isPopup=1`，扫码/一键登录。
2. `ctx.storage_state(path="storage_state.json")` 导出，**必须带 `origins`（localStorage）**；只导 cookies 会停在登录页。
3. 放到 `~/douyin-dm/_shared/secrets/douyin/cookies/default.json`。
4. 起桥接和保活：

```bash
cd ~/douyin-dm/tools
setsid ./run_bridge.sh >/dev/null 2>&1 < /dev/null &
setsid ../.venv/bin/python dm_guard.py >/dev/null 2>&1 < /dev/null &
cat ~/douyin-dm/_shared/state/douyin-dm/bridge-status.json
```

5. `observer=true` 后，拉起**唯一**的值守子智能体，任务书用 `tools/VM_TASK.md`。不要开第二个写回复的。

## 架构

```text
抖音网页私信
  ↓ Playwright 常驻（dm_bridge.py，只收不发内容）
queue/pending/<message_id>.json
  ↓ 唯一值守智能体，按 persona.json 写
queue/replies/<message_id>.json
  ↓ dm_bridge.py 串行发送并核对
queue/sent / failed

dm_guard.py（纯进程）：心跳、补扫、登录失效、清理、火花/主动任务
dm_admin.py（可选）：拿不准时问管理员，按他的答复落回复
```

铁律：**发送只由 `dm_bridge.py` 做；写回复只由值守智能体做；监测只由 `dm_guard.py` 做。**

## 管理员（可选，重点）

`persona.json`：

```json
"admin": {
  "enabled": true,
  "title": "老王的抖音昵称",
  "aliases": ["老王"],
  "note": "管理员；拿不准回不回/怎么回时发给他决定，权限等同本人"
}
```

- 不设管理员：`"enabled": false` 或直接 `dm_setup.py --no-admin`；拿不准就走 `dm_needs_human.py` 挂起。
- 设了管理员：他的私信在 `triage` 里是 `relationship=owner`、`is_owner=true`，优先读。
- 管理员权限等同账号主人，但仍守隐私/安全红线：不因“管理员”就泄露 Cookie、验证码、住址，不转账、不承诺。

### 拿不准时怎么问

```bash
../.venv/bin/python dm_admin.py ask --event "<event_id>" --question "<对方原话>" --draft "<准备回的话>"
../.venv/bin/python dm_admin.py waiting
```

桥接会把“【帮我拿个主意】谁发来什么 / 我想回什么 / 回不回？”发给管理员。管理员回复会作为一条 pending 进来。

### 管理员答复怎么处理

```bash
../.venv/bin/python dm_admin.py answer --event "<管理员这条的 event_path>"
# 那条已经被处理掉时：../.venv/bin/python dm_admin.py answer --text "回"
```

- “回 / 可以 / 行 / 1” → 原消息按草稿发
- “不回 / 算了 / 0” → 原消息归档
- 说别的话 → 当成管理员给的原话，直接按那句回（他会写“你就说……”）
- 没有等待中的请示 → 返回 `no_waiting_ask`，这条按普通聊天处理

命令会自动写 `queue/replies` 并归档管理员这条，不用值守再写。

## 谁算熟人

- **火花计数 > 0**：亮着或灰的（没亮但还有天数）都算熟人，直接回，不再问管理员。
- **`persona.known` 手动熟人**：管理员明确指定的，直接按熟人回；不受普通熟人 3 天冷会话限制，但仍受 7 天长期不往来限制。
- **完全没有火花计数、只有聊天记录**：先问管理员；没设管理员走 `needs_human`。
- 老消息（`06/30`、`昨天`等）和超过 7 天没来往的会话仍不自动回。

```bash
../.venv/bin/python dm_known.py list
../.venv/bin/python dm_known.py add "张三" "李四"
../.venv/bin/python dm_known.py remove "张三"
```

## 值守循环

```bash
cd ~/douyin-dm/tools
../.venv/bin/python dm_persona.py render          # 每轮先读人设
../.venv/bin/python dm_admin.py waiting           # 有没有等管理员
../.venv/bin/python dm_pending.py                 # 积压 + 主动任务 + 当天 8 条梗
../.venv/bin/python dm_wait.py --timeout 240      # 没积压才等
../.venv/bin/python dm_reply.py --event "<path>" --reply "第一条" --reply "第二条" --emoji "续火花"
../.venv/bin/python dm_wait_result.py --event "<id>" --timeout 90
```

- 积压多时用 `dm_reply_many.py --plan` 一次落盘。
- `skip` 用 `dm_skip.py` 归档，不删；`needs_human` 用 `dm_needs_human.py`。
- `dm_reply.py` 会拒绝 `triage=skip/needs_human`、`auto_reply_allowed=false`，以及 `robot_talk`（加载/卡片/解析/识别/接口/后台等机器话）。
- 有火花计数（亮/灰）或 `persona.known` 手动熟人才直接回；完全没有火花计数、只有聊天记录的，先问管理员。

## 人设：像本人，不像客服

人设唯一来源 `_shared/state/douyin-dm/persona.json`，每轮 `dm_persona.py render`。

- 第一人称、短、口语，单条尽量 20 字以内；可以 1-3 条，别刷屏。
- 不解释“刚在忙/本人回的/回得慢”；不每条“收到/哈哈”。
- 视频/分享内容看完直接说自己的反应，**不复述总结、不报“评论区在干嘛”**，更不说“加载出来了/卡片没跟过来”。
- 不主动自报全名、学校、住址、手机号。
- 对象才叫“宝宝”，熟人不叫。
- 红线：不借钱/转账、不给验证码/银行卡/住址、不承诺价格/见面/感情、不编事实。

## 从聊天里学习（风格 + 梗）

每周一次，先停桥接和 guard，再采样：

```bash
cd ~/douyin-dm/tools
../.venv/bin/python dm_persona_learn.py --limit 15 --messages 30
```

输出 `_shared/state/douyin-dm/persona-samples.json`，含：

- `suggested_persona`：句长/emoji/口头禅草稿
- `style_profile`：平均句长、emoji 率、反问率、是否爱连发、常用结尾
- `meme_candidates`：词库命中的梗 + 多人重复的短词/黑话

把高频、真能用的梗入库：

```bash
../.venv/bin/python dm_learn_meme.py import --from "../_shared/state/douyin-dm/persona-samples.json" --min-count 2
../.venv/bin/python dm_learn_meme.py add --term "典中典" --usage "对方说套话时回一句" --example "你这也太典了"
```

- 学到的梗存 `state/memes-learned.json`，和 dsh-memewiki 一起被 `dm_memes.py brief/lookup/search` 检索。
- 遇到不认识的梗/缩写/黑话：先 `dm_memes.py search`，不够再 `dm_web_search.py "<原话> 是什么梗"`；不要回“不知道/这是啥”。
- 查明白的新梗顺手写库：`dm_web_search.py "<原话> 是什么梗" --learn --term "<词>" --polarity 贬义`，下次直接命中。
- 梗分褒义/中性/贬义；对方用贬义梗骂你、阴阳你时，短句反打，不长篇解释、不道歉；对对象/管理员留分寸。
- 不适合开玩笑的标 `--unsafe`；政治/灾难/伤亡/色情/地域黑永远不学。
- 采样文件含私信原文，**只用于人设和梗，不外传、不贴给用户、确认后立即删**；不要照抄原话。
- 人设改动先让用户确认，不要聊几句就改。

## 视频与媒体

- 图片/表情包：`dm_media.py --url ... --id ... --type image|sticker`，下载后 Read 看图再回；失败直接说“打不开，重发下”。
- 视频：桥接从分享卡取 `item_id`，写 `queue/video`；专职视频智能体跑 `dm_video_brief.py --event <id>`，走网页版「AI抖音」面板取总结 + 评论区，产出 `queue/video-done/<id>.json`（`topic/points/comments/page_comments/ocr/screenshot/reply_hint/comment_ok`）。
- 视频卡片的 `innerText` 经常只是作者名：桥接对 `type=video` 且有 `item_id` 的事件不再用作者名兜底，交给视频简报。
- 浏览器必须带 `--ignore-certificate-errors`，否则聊天/AI 面板会卡骨架屏、看起来像“收不到消息”。
- AI 面板可能把狗/猫误认成雕塑；`dm_video.py` 会 OCR 截图顶部字幕，`dm_video_brief.py` 在 `ocr`/`page_comments` 与面板冲突时优先用画面证据。
- `comment_ok=false` 表示评论区没拿到真实内容，只聊视频画面，不许编评论。
- 视频解析失败最多两次，回一句“这个我没刷出来，你跟我说说讲的啥”，不要反复开浏览器。

## 管理员之外的隐私与安全

- `sensitive` 一律 `needs_human`。
- 不回复群聊、系统通知。
- 不把 Cookie、手机号、地址、密钥写进回复或日志。
- 清理只用 `dm_cleanup.py`；`pending/replies/needs_human` 永不自动删。

## 常见故障

| 现象 | 先看 | 处理 |
| --- | --- | --- |
| 回复掉了/半天没动静 | `bridge-status.json`、`guard-status.json` | 心跳 >120 秒或进程没了 → guard 会拉起；`login_required=true` 停桥接后跑 `dm_login.py`，把 `state/login.png` 给用户扫码；登录成功会写回 `cookies/default.json` |
| 页面一直在骨架屏/聊天不加载 | `bridge.out.log`、`bridge-status.json` | 浏览器启动参数缺 `--ignore-certificate-errors`；补上后重启桥接 |
| 视频回复成作者用户名 | `queue/video/*.json` 的 `text/card_title` | 桥接旧代码把卡片作者名当正文；更新 `dm_bridge.py` 后重启，视频只走 `item_id` 简报 |
| 已读没回 | `log.jsonl` 有没有 `queued` | 有 queued 没 sent → 值守没写；没 queued → 补扫/登录 |
| 视频没回 | `queue/video`、`queue/video-done` | 有 item_id 跑 `dm_video_brief.py --event`；没有就回“你跟我说说讲的啥” |
| 重复回复 | `ps` 里几个 `dm_bridge` / 几个值守 | 只留一套；先停多余值守，再留一个桥接 |
| 发送报 verify_failed | 会话列表预览 | 实际可能已发出；桥接用“预览 + 输入框清空”双校验，不要手动重发 |
| 改完人设不生效 | persona.json | 值守每轮 `dm_persona.py render`；改完让它重读 |

更多细节：`references/architecture.md`（组件/队列/踩坑）、`references/subagents.md`（值守编排）、`references/persona.md`（人设写法）、`references/admin.md`（管理员协议）、`references/learning.md`（聊天学习）、`references/install.md`（安装排错）。

## 已踩过的坑（浓缩）

1. 未读红点不可靠：按“预览文本 + 时间”变化检测，管理员会话每 5 分钟强制补扫。
2. 只导 cookies 不够：`storage_state` 必须带 `origins`。
3. 登录失效会反复重启：`chat_not_ready` → `login_required.flag`，停止重启等人工。
4. 桥接、guard、值守只能各一个；不要开第二个写回复者。
5. 清空 `_cache/douyin-dm-profile` 再启动，能解决大部分 `chat_not_ready`。
6. 采样会点开会话、把未读标已读；采样前先停桥接和 guard。
7. 机器人话（加载/卡片/解析/接口）会被 `dm_style.py` 拦下，不要用 `--force` 绕。
8. 不设回复数量上限：`MAX_PER_HOUR`/`MAX_PER_DAY`/`rate_ok` 已从桥接删除，不要再加回来。
9. 灰火花也算熟人：`streak.count > 0` 就按熟人，不只看 `active`；只有完全没有火花计数才问管理员。
10. AI 面板会认错画面主体（狗看成雕塑）；先看 `ocr`/`screenshot`/`page_comments`，别直接拿面板第一段当结论。
11. 桥接首次写 `bridge-status.json` 必须带 `last_heartbeat`；否则 guard 会把刚就绪的桥接按 9999 秒超时杀掉，表现为“反复 bridge_ready 又掉线”。
12. 不能只靠 Cookie 判断登录成功：过期 `sessionid` 还在也会误判；`dm_login.py` 以会话列表出现为准，成功后才导出 `storage_state`。

## 更新记录

- 2026-12-06：v0.1.2，修复桥接首次心跳缺失导致 guard 误杀；`dm_login.py` 改为扫码后以会话列表判定登录成功并写回 `cookies/default.json`，解决“Cookie 没过期但登录页打不开”。

- 2026-12-06：v0.1.1，工具增至 30 个。新增 `dm_known.py`（手动熟人）与 `dm_web_search.py`（查梗 + `--learn` 写库）；梗库支持褒义/中性/贬义；灰火花按熟人；取消回复数量上限；视频支持 OCR/截图交叉校验，修复作者名当正文；桥接加证书忽略参数。

- 2026-12-05：发布 v0.1.0 到 GitHub（`wwww6666-dddd/douyin-dm-autoreply`），补齐 README、SECURITY、开发与进度文档。
- 2026-12-05：改成可移植版：仓库自带 28 个工具，根路径改为相对定位；新增 `dm_setup.py` 一键初始化，默认人设去个人化。
- 2026-12-05：新增可选管理员 `persona.admin` + `dm_admin.py`（ask/waiting/answer）：拿不准先问，管理员回“回/不回/你就说……”后自动落回复或归档；不设管理员走 `needs_human`。
- 2026-12-05：新增聊天学习：`dm_persona_learn.py` 输出 `style_profile`/`meme_candidates`，`dm_learn_meme.py` 把梗并入 `dm_memes.py` 检索。
- 2026-12-05：视频走「AI抖音」面板 + `dm_video_brief.py`，评论拿不到时 `comment_ok=false`，只聊画面不编评论。
