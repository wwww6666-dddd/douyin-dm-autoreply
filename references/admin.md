# 管理员协议（可选）

## 定位

管理员是账号主人信任的一个私信联系人，权限等同本人：他可以决定“这条回不回”“这么回行不行”，也可以直接给一句原话让账号发出去。

- 不是每个用户都需要管理员；不设也能正常自动回复，拿不准时走 `needs_human` 挂起。
- 管理员不是“客服上级”，不参与日常每条消息；只在值守拿不准时出现。
- 管理员仍不能越过隐私/安全红线（Cookie、验证码、住址、转账、承诺）。

## 配置

`_shared/state/douyin-dm/persona.json`：

```json
"admin": {
  "enabled": true,
  "title": "管理员的抖音昵称",
  "aliases": ["别名1"],
  "note": "管理员；拿不准回不回/怎么回时发给他决定，权限等同本人"
}
```

兼容旧字段 `owner`（`title`/`aliases`），建议新装只用 `admin`。

初始化：

```bash
dm_setup.py --admin-title "管理员昵称" --yes
dm_setup.py --no-admin --yes
```

## 数据流

```text
值守拿不准
  ↓ dm_admin.py ask
queue/admin_ask/<event_id>.json（status=waiting）
  ↓ 直接写 queue/replies/adminask-<event_id>.json（proactive=true, title=管理员）
桥接发给管理员
  ↓ 管理员回“回/不回/你就说……”
桥接把这条排成 pending
  ↓ dm_admin.py answer --event <管理员事件>
  ├─ 回：把原草稿写进原消息的 replies
  ├─ 不回：原消息移 skipped
  └─ 自定义：按管理员原话写 replies
```

## 命令

```bash
dm_admin.py status
dm_admin.py ask --event "<event_id|path>" --question "对方原话" --draft "准备回的话"
dm_admin.py waiting
dm_admin.py answer --event "<管理员事件 path|id>"
dm_admin.py answer --text "回"          # 管理员那条已经被处理掉时，直接给答复
dm_admin.py cancel --ask "<event_id>"
```

`ask --dry-run` 只打印要发的话，不落盘、不发送，用于测试。

## 判断规则

管理员回复文本按顺序解析：

1. 命中 `不回/别回/不用回/算了/先不回/0/不行/别发/不用` → **rejected**。
2. 命中 `回/可以/行/好/嗯/发/回吧/同意/1/对/就这么回/OK`，或以“回/可以/行”开头 → **approved**（用草稿）。
3. 以“你就说/你就回/改成/回：”开头 → **custom**，取后半句。
4. 其他文本 → **custom**，整句当回复。

## 边界

- 一次只处理最早的一条 waiting（FIFO）；`waiting` 里能看到全部。
- 原消息在管理员回复前已经 stale/被新消息取代：标 `expired`，不发送。
- 管理员同意但草稿为空：标 `needs_text`，让管理员补一句具体说法。
- 管理员这条本身不回复、不进入普通聊天；`answer` 会把它移到 `queue/skipped`。
- 管理员说“不回”后，原消息归档，不要事后又自动回。
- 没有管理员：`ask` 返回 `no_admin`，改用 `dm_needs_human.py`。
- 管理员昵称不能和要回的对方相同（避免自问自答）。

## 安全

- 管理员原始文本可能含隐私/敏感内容，落盘在 `queue/admin_ask`，不写日志正文。
- 不把 Cookie、验证码、住址、银行卡发给他，也不因他要求就发。
- 管理员要求“转钱/发验证码/发地址”一律拒绝并按 `sensitive` 转人工。
