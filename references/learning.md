# 从聊天里学习（风格与梗）

目标：让回复越来越像账号主人本人，并且把私信里真实出现的梗沉淀下来，而不是只靠一个通用词库。

## 什么时候做

- 首次装好、人设还没写时：采样后起草人设。
- 之后每周一次，或用户说“学学我平时怎么聊”时。
- 不要频繁做：采样要点开会话、把未读标已读。

## 采样（只读，不发送）

先停桥接和 guard，避免抢页面、吃未读：

```bash
pkill -f 'dm_bridge.py run'
pkill -f 'dm_guard.py'
cd ~/douyin-dm/tools
../.venv/bin/python dm_persona_learn.py --limit 15 --messages 30
```

输出 `_shared/state/douyin-dm/persona-samples.json`：

- `conversations`：最近 N 个单聊的最近 M 条（含原文，敏感）
- `stats`：句长、emoji 率、反问率、常用结尾/短语
- `style_profile`：更可读的总结（偏短句/中等/偏长、是否爱连发、emoji 习惯）
- `meme_candidates.meme_hits`：dsh-memewiki 命中的梗 + 出现次数 + 例子
- `meme_candidates.repeated_phrases`：多人重复的 2-6 字短词/口头禅
- `suggested_persona`：人设草稿（年龄/身份/关系分寸仍需问用户）

## 人设怎么用这些数据

- 只把 `style_profile` 当参考：句长、emoji、反问、连发习惯可以直接落到 `tone`/`style_notes`。
- `suggested_persona.catchphrases` 要人工筛：去掉“哈哈/好家伙/收到”这类通用词，保留真正有辨识度的。
- `examples` 不要照抄原话，改写成不暴露隐私的示例。
- 年龄、性别、城市、身份、关系分寸、幽默感、禁忌，聊天记录推不出来，必须问用户。
- 改完 `persona.json` 用 `dm_persona.py render` 给用户确认。

## 梗怎么入库

```bash
../.venv/bin/python dm_learn_meme.py import \
  --from "../_shared/state/douyin-dm/persona-samples.json" --min-count 2

../.venv/bin/python dm_learn_meme.py add \
  --term "典中典" --usage "对方说套话时回一句，表示太典型了" \
  --example "你这也太典了" --tags "嘲讽"
```

- 入库位置：`_shared/state/douyin-dm/memes-learned.json`。
- `dm_memes.py` 的 `brief/lookup/search` 会把它和 dsh-memewiki 全库一起检索；`dm_triage` 的 `meme_hits` 也会带上。
- 本地库查不到时先搜网页，查明白再写库：

```bash
../.venv/bin/python dm_web_search.py "yyds 是什么梗"
../.venv/bin/python dm_web_search.py "yyds 是什么梗" --learn --term "yyds" \
  --usage "夸人/夸表现时用" --polarity 褒义
```

- `--polarity` 分 `褒义` / `中性` / `贬义`；贬义梗被用来骂人时可以短句反打，不长篇解释。
- 只收高频、真的会在聊天里用的；低频、一次性、带隐私的不收。
- 不适合开玩笑的标 `--unsafe`；政治/灾难/伤亡/色情/成人/地域黑/性别对立永远不收。
- 手动 `list` / `remove --term` 可以维护。

## 隐私

- `persona-samples.json` 含私信原文，只用于人设和梗，不外传、不贴给用户、不写进回复或日志。
- 确认人设后立即删除；`dm_cleanup.py` 最多保留 1 天。
- 入库的梗只存词、用法、脱敏例子，不存完整对话。
