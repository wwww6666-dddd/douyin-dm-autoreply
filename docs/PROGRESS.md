# 进度文档

## 2026-12-06 · v0.1.2 登录恢复与心跳修复

已完成：

- 修复桥接启动后状态缺 `last_heartbeat`：`dm_bridge.start()` 首次写状态就带心跳，避免 guard 把刚就绪的桥接误判为“心跳 9999 秒”并反复杀掉。
- `dm_login.py` 改为真正的扫码恢复：打开聊天页→切扫码 tab→截图二维码；只有会话列表出现才判定登录成功，并把新的 `storage_state` 写回 `_shared/secrets/douyin/cookies/default.json`，不再只检查过期 Cookie。
- 本次云主机实际登录态过期，已重新扫码恢复；桥接、guard、值守循环重新跑通，pending 清零，回复已发出。

## 2026-12-06 · v0.1.1 运行治理版

已完成：

- 工具增至 30 个：新增 `dm_known.py`（手动熟人名单）和 `dm_web_search.py`（查梗 + `--learn` 写库）。
- 取消回复数量上限：删除 `dm_bridge.py` 的 `MAX_PER_HOUR`/`MAX_PER_DAY`/`rate_ok`，不再因“回得太密”拦消息。
- 熟人规则：`streak.count > 0`（亮火花或灰火花）都按熟人；只有完全没有火花计数、也不在 `persona.known` 的才问管理员；手动熟人不受 3 天冷会话限制。
- 梗库闭环：条目增加 `polarity`（褒义/中性/贬义）；不认识的梗先 `dm_memes.py search`，再 `dm_web_search.py` 查网页，查明白 `--learn` 写回，下次直接命中。
- 视频修复：桥接不再把视频卡片作者名当正文；`dm_video.py` 加证书忽略参数，修复 AI 面板打不开；新增 `ai_fact` + 截图 OCR，`dm_video_brief.py` 在 OCR/页面评论与 AI 面板冲突时优先用画面证据。
- 桥接稳定性：`--ignore-certificate-errors` 修复页面骨架屏/聊天不加载；空闲自动 refresh；旧会话过滤保留。
- 值守循环：管理员/无火花/冷会话/视频/梗搜索规则同步到 `VM_TASK.md`；视频简报字段新增 `page_comments/ocr/screenshot`。

## 2026-12-05 · v0.1.0 首个公开版本

已完成：

- 桥接/保活/值守三件套跑通，支持未读补扫、管理员会话 5 分钟强制扫描。
- 28 个 `dm_*.py` 工具全部改为相对根路径，可复制到任意目录。
- `dm_setup.py` 一键建 13 个队列目录、写通用人设，支持 `--interactive`、`--admin-title`、`--no-admin`。
- 可选管理员：`dm_admin.py ask/waiting/answer`，支持“回/不回/你就说……”与 `--text`；无管理员返回 `no_admin`。
- 聊天学习：`dm_persona_learn.py` 输出 `style_profile`/`meme_candidates`；`dm_learn_meme.py` 并入梗库。
- 去机器味：`dm_style.py` 硬拦机器人话，`dm_reply*.py` 报 `robot_talk`。
- 视频：`dm_video_brief.py` 走「AI抖音」面板，输出 `topic/points/comments/reply_hint/comment_ok`。
- 文档：SKILL.md、references 六篇、tools 三份运维/任务文档，全部去个人化、去绝对路径。
- 发布：GitHub 公开仓库 `wwww6666-dddd/douyin-dm-autoreply`，45 个文件，敏感扫描通过。

已知限制：

- 平台改版可能导致 DOM 选择器失效，需要更新桥接。
- 数据中心 IP 登录可能触发滑块，仍建议本地导出登录态。
- Windows 没有 `setsid`，需用 `Start-Process` 或任务计划程序。
- 未附带开源许可证。

下一步候选：

- 增加 Docker/系统服务示例，降低常驻部署成本。
- 把 DOM 选择器集中到配置，减少改版维护面。
- 增加离线回放测试，覆盖分诊/管理员/视频队列。
- 补一份英文 README。
