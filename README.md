# 抖音私信 AI 值守

一套可移植的抖音私信托管工具：常驻浏览器桥接负责收信/发信，一个值守智能体按你的人设写回复。支持可选管理员、聊天学习、对象记忆、视频解析、账号表情包与火花续命。

> 同一抖音账号同一时间只能跑一套。双开会重复回复并触发风控。

## 特性

- **真浏览器，不是协议逆向**：Playwright 常驻抖音网页版私信，复用登录态（`storage_state`，含 localStorage）。
- **值守与收发分离**：`dm_bridge.py` 只收发，值守智能体只写 `queue/replies`，串行发送、双校验、失败留痕。
- **可选管理员**：拿不准要不要回、怎么回，先私信问管理员；他回“回 / 不回 / 你就说……”就自动落回复。不设管理员也能跑，走 `needs_human`。
- **熟人规则**：有火花计数（亮着或灰的）或 `persona.known` 手动熟人都直接回；完全没有火花计数、只有聊天记录的才问管理员。
- **聊天学习**：从历史私信提取句长、emoji、反问、连发比例，以及候选梗；确认后并入梗库，回复时能搜到。
- **梗搜索与写库**：不认识的梗先查本地库，再走 `dm_web_search.py` 搜网页；查明白用 `--learn` 写回梗库，并标褒义/中性/贬义。
- **对象记忆与主动聊天**：记住对象提过的事，按火花状态决定要不要主动开话题。
- **视频解析**：分享卡带 `item_id` 时，专职视频智能体走网页版「AI抖音」面板拿视频总结和评论区解读；同时 OCR 截图/页面评论交叉校验，避免把作者名或“雕塑”当视频内容；拿不到评论就不编。
- **去机器味**：`dm_style.py` 硬拦“加载/卡片/解析/接口/后台”等机器人话。
- **可移植**：代码用 `Path(__file__).parents[1]` 定位根目录，复制到任意目录都能跑；状态、队列、登录态全在安装目录内。

## 安装

要求 Python 3.10+、能装 Playwright + Chromium、一个网页私信正常的抖音账号、一台能长期在线的机器。

```bash
git clone https://github.com/wwww6666-dddd/douyin-dm-autoreply.git ~/douyin-dm
cd ~/douyin-dm
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PLAYWRIGHT_BROWSERS_PATH=$PWD/cache/playwright .venv/bin/playwright install chromium
```

Windows PowerShell：

```powershell
$dest = "$HOME\douyin-dm"
git clone https://github.com/wwww6666-dddd/douyin-dm-autoreply.git $dest
cd $dest
python -m venv .venv
& ".\.venv\Scripts\pip.exe" install -r requirements.txt
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\cache\playwright"
& ".\.venv\Scripts\playwright.exe" install chromium
```

初始化（会问称呼、城市、语气、可选管理员/对象，全部可留空）：

```bash
cd ~/douyin-dm/tools
../.venv/bin/python dm_setup.py --interactive
```

非交互示例：

```bash
../.venv/bin/python dm_setup.py --name "小王" --city "郑州" --admin-title "老王" --yes
../.venv/bin/python dm_setup.py --no-admin --yes
```

## 登录

1. 本地有头浏览器打开 `https://www.douyin.com/chat?isPopup=1`，扫码/一键登录，直到会话列表出现。
2. 导出 `storage_state` 到 `_shared/secrets/douyin/cookies/default.json`。
3. **必须带 `origins`（localStorage）**；只导 cookies 会停在登录页。
4. 云主机数据中心 IP 可能弹滑块，优先在本地登录后把文件传上去。

导出示例（在你自己控制的 Playwright 脚本里）：

```python
await context.storage_state(path="storage_state.json")
```

## 启动

Linux / macOS：

```bash
cd ~/douyin-dm/tools
setsid ./run_bridge.sh >/dev/null 2>&1 < /dev/null &
setsid ../.venv/bin/python dm_guard.py >/dev/null 2>&1 < /dev/null &
```

Windows：

```powershell
cd "$dest\tools"
$env:PLAYWRIGHT_BROWSERS_PATH = "$dest\cache\playwright"
Start-Process -FilePath "$dest\.venv\Scripts\python.exe" -ArgumentList "dm_bridge.py","run" -WindowStyle Hidden
Start-Process -FilePath "$dest\.venv\Scripts\python.exe" -ArgumentList "dm_guard.py" -WindowStyle Hidden
```

检查：

```bash
cat ~/douyin-dm/_shared/state/douyin-dm/bridge-status.json
cat ~/douyin-dm/_shared/state/douyin-dm/guard-status.json
```

`running=true`、`observer=true`、`last_heartbeat` 在 2 分钟内即为正常。最后只拉起**一个**值守智能体，任务书是 `tools/VM_TASK.md`。

## 日常使用

- 待回复在 `_shared/state/douyin-dm/queue/pending/`，回复写 `queue/replies/`。
- 人设 `persona.json`，每轮 `dm_persona.py render` 重新渲染。
- 管理员：`dm_admin.py ask/waiting/answer`；协议见 `references/admin.md`。
- 聊天学习：`dm_persona_learn.py` 出画像与候选梗，`dm_learn_meme.py add/import/list` 入库；见 `references/learning.md`。
- 视频：`dm_video_brief.py --event <id>`，专职智能体说明见 `tools/VIDEO_AGENT.md`。

## 目录

```text
SKILL.md                  Skill 主文档（安装、值守循环、故障表）
references/               架构、人设、管理员、学习、子智能体、安装排错
tools/                    30 个 dm_*.py + run_bridge.sh + 三份运维/任务文档
assets/install.sh         可选：把仓库工具复制到指定目录并建 venv
requirements.txt          playwright
```

运行后会在安装目录生成 `_shared/state`、`_shared/secrets`、`_cache`、`cache/playwright`，均已被 `.gitignore` 排除。

## 安全

- 不要提交 `_shared/secrets/`、`_shared/state/`、`_cache/`、`storage_state.json`。
- 不把 Cookie、验证码、手机号、住址、银行卡写进回复或日志。
- 管理员权限等同账号主人，但仍守隐私红线：不因“管理员”就泄露凭证，不转账、不承诺。
- 公开部署前先确认当地法律、平台规则与账号风险；自动化操作可能触发平台风控。

## 文档

- [SKILL.md](SKILL.md)
- [references/install.md](references/install.md)
- [references/architecture.md](references/architecture.md)
- [references/persona.md](references/persona.md)
- [references/admin.md](references/admin.md)
- [references/learning.md](references/learning.md)
- [references/subagents.md](references/subagents.md)
- [tools/DM_BRIDGE.md](tools/DM_BRIDGE.md)
- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md)
- [docs/PROGRESS.md](docs/PROGRESS.md)

## 许可

未附带开源许可证。如需复用、分发或商用，请先联系仓库作者。
