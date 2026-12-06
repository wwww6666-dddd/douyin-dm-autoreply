# 开发文档

## 目标

把抖音网页版私信包装成一套可移植的托管服务：浏览器侧只负责收信/发信，智能体侧只负责理解与写回复，两边通过文件队列解耦。

## 组件

| 组件 | 文件 | 职责 |
| --- | --- | --- |
| 桥接 | `tools/dm_bridge.py` | Playwright 常驻；扫未读、解析会话、串行发送、双校验、写状态 |
| 保活 | `tools/dm_guard.py` | 30 秒巡检，心跳 >120 秒重启桥接；触发清理/火花/主动任务 |
| 初始化 | `tools/dm_setup.py` | 建目录、写默认人设、可选管理员/对象 |
| 登录恢复 | `tools/dm_login.py` | 打开聊天页出二维码，会话列表出现后导出 `storage_state` |
| 值守入口 | `tools/VM_TASK.md` | 值守智能体的循环与纪律 |
| 回复 | `dm_reply.py` / `dm_reply_many.py` | 单条/批量落 `queue/replies`，带风格校验 |
| 分诊 | `dm_triage.py` | 判断 `reply/review/skip/needs_human`；火花计数/手动熟人/冷会话 |
| 熟人 | `dm_known.py` | 管理 `persona.known` 手动熟人名单 |
| 人设 | `dm_persona.py` | 读写 `persona.json`、渲染提示词 |
| 学习 | `dm_persona_learn.py` / `dm_learn_meme.py` | 风格画像、候选梗、梗入库 |
| 搜索 | `dm_web_search.py` | Bing 查梗/黑话；`--learn` 把结果写回梗库 |
| 管理员 | `dm_admin.py` | 请示、等待、解析答复并落回复 |
| 视频 | `dm_video.py` / `dm_video_brief.py` | 走「AI抖音」面板取总结/评论，OCR/截图交叉校验，输出简报 |

## 数据流

```text
抖音网页
  │ 未读/预览变化
  ▼
dm_bridge.scan() ──► queue/pending/<message_id>.json
                         │
                         ▼
                  值守智能体（dm_triage → dm_reply*）
                         │
                         ▼
                  queue/replies/<event_id>.json
                         │
                         ▼
dm_bridge.send() ──► 抖音网页 ──► queue/sent 或 failed
```

拿不准时旁路到 `admin_ask/`，管理员答复再回到 `replies/` 或 `skipped/`。

## 关键设计

1. **根目录相对定位**：所有工具用 `Path(__file__).resolve().parents[1]`，不写死安装路径。
2. **单写者**：同一账号只允许一个桥接、一个 guard、一个值守智能体；双写会重复回复。
3. **事件 ID 即文件名**：`queue/replies/<event_id>.json` 必须对应 `pending/<event_id>.json`，避免会话内多消息错位。
4. **发送串行 + 双校验**：一条 reply 的多段文本/表情按序发送，任一段失败即停；发送后核对会话预览。
5. **登录态最小化**：只读 `storage_state`，必须含 `origins`；登录失效落 `login_required.flag`，不无限重试。
6. **风格硬拦**：`dm_style.py` 拦截“加载/卡片/解析/接口/后台”等机器人话，禁止用 `--force` 绕过。
7. **视频不编造**：评论区拿不到时 `comment_ok=false`，只聊画面；AI 面板可能认错主体，`ocr`/`screenshot`/`page_comments` 优先。
8. **熟人按火花计数**：`streak.count > 0`（亮/灰）或 `persona.known` 手动熟人才直接回；完全没有火花计数才问管理员。
9. **不设回复数量上限**：`MAX_PER_HOUR`/`MAX_PER_DAY`/`rate_ok` 已删除，桥接只做串行发送与结果校验。
10. **梗库闭环**：本地库 → 网页搜索 → `--learn` 写回；条目带 `polarity`（褒义/中性/贬义），回复时按语气处理。
11. **证书容错**：Playwright 启动加 `--ignore-certificate-errors`，否则聊天页/AI 面板会卡骨架屏。

## 扩展点

- 新回复类型：在 `dm_reply.py` 的 `messages` 里加 `type`，同步桥接发送分支。
- 新分诊规则：改 `dm_triage.py` 的规则表，保持 `action` 四态不变。
- 新管理员通道：实现 `ask/answer` 两个动作即可，队列格式见 `references/admin.md`。
- 新平台：桥接层抽象成 `scan/send` 两个接口，其余队列与智能体逻辑可复用。

## 测试

```bash
python -m compileall -q tools
python tools/dm_setup.py --no-admin --yes   # 在临时目录跑
```

端到端验证：临时目录 → `dm_admin.py ask` → 模拟管理员回“回” → 检查 `replies/` 与 `admin_ask/` 归档。

## 发布检查

- `git grep` 扫描内部会话 ID、个人姓名、绝对路径、token。
- 确认 `_shared/`、`_cache/`、`storage_state.json` 未入库。
- `run_bridge.sh`、`install.sh` 保持 LF 与可执行位。
- 更新 `docs/PROGRESS.md`。
