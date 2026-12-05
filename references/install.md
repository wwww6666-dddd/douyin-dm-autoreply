# 安装与首次运行

## 前置

- Python 3.10+
- 能装 Playwright + Chromium
- 一个抖音账号；网页私信能正常打开
- 一台能长期在线的机器（云主机/常开电脑）。同一账号只能跑一套。

## Linux / macOS

```bash
git clone https://github.com/wwww6666-dddd/douyin-dm-autoreply.git ~/douyin-dm
cd ~/douyin-dm
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
PLAYWRIGHT_BROWSERS_PATH=$PWD/cache/playwright .venv/bin/playwright install chromium
cd tools
../.venv/bin/python dm_setup.py --interactive
```

也可以先 `git clone` 到任意目录，再 `bash assets/install.sh <目标目录>` 复制一套到别处。

## Windows

```powershell
$dest = "$HOME\douyin-dm"
git clone https://github.com/wwww6666-dddd/douyin-dm-autoreply.git $dest
cd $dest
python -m venv .venv
& ".\.venv\Scripts\pip.exe" install -r requirements.txt
$env:PLAYWRIGHT_BROWSERS_PATH = "$PWD\cache\playwright"
& ".\.venv\Scripts\playwright.exe" install chromium
cd tools
& "..\.venv\Scripts\python.exe" dm_setup.py --interactive
```

Windows 下 `run_bridge.sh` 不能直接用，等价命令：

```powershell
cd "$dest\tools"
$env:PLAYWRIGHT_BROWSERS_PATH = "$dest\cache\playwright"
Start-Process -FilePath "$dest\.venv\Scripts\python.exe" -ArgumentList "dm_bridge.py","run" -WindowStyle Hidden
Start-Process -FilePath "$dest\.venv\Scripts\python.exe" -ArgumentList "dm_guard.py" -WindowStyle Hidden
```

建议再用任务计划程序做开机自启；不要同时启两套。

## 登录

1. 本地有头浏览器打开 `https://www.douyin.com/chat?isPopup=1`。
2. 扫码或“一键登录”，直到左侧会话列表出现。
3. 导出：

```python
await context.storage_state(path="storage_state.json")
```

4. 文件放到 `<安装目录>/_shared/secrets/douyin/cookies/default.json`。
5. **必须带 `origins`（localStorage）**；只有 cookies 会仍停在登录页。

云主机数据中心 IP 可能弹滑块：在本地登录后导出，再把文件传上去。

## 首次启动

```bash
cd ~/douyin-dm/tools
setsid ./run_bridge.sh >/dev/null 2>&1 < /dev/null &
setsid ../.venv/bin/python dm_guard.py >/dev/null 2>&1 < /dev/null &
```

检查：

```bash
cat ~/douyin-dm/_shared/state/douyin-dm/bridge-status.json
cat ~/douyin-dm/_shared/state/douyin-dm/guard-status.json
```

- `running=true`、`observer=true`、`last_heartbeat` 在 2 分钟内 → 正常
- `login_required=true` → 重新登录，删 `state/login_required.flag`，清空 `_cache/douyin-dm-profile`，再启动

最后拉起**唯一**值守子智能体，任务书 `tools/VM_TASK.md`。

## 换目录 / 迁移

整套目录可以打包搬走：

- 保留 `_shared/state`、`_shared/secrets`、`_shared/data`
- 删掉 `_cache/douyin-dm-profile`、`cache/playwright`（到新机重装浏览器）
- 新机路径变了不用改代码：所有工具用 `Path(__file__).parents[1]` 定位根目录
- 迁移后重新导出一次 `storage_state`，确认 `observer=true`

## 常见安装问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `playwright: command not found` | 没装依赖/没激活 venv | 用 `.venv/bin/python -m playwright install chromium` |
| 打开是登录页 | 只导了 cookies | 重导 `storage_state`，带 `origins` |
| `chat_not_ready` 反复重启 | profile 残留/登录失效 | 停桥接，删 `_cache/douyin-dm-profile` 和 `login_required.flag`，重登 |
| 两个进程重复回复 | 开了两套 | `pkill -f dm_bridge.py`、`pkill -f dm_guard.py`，只留一套 |
| 采样把未读吃了 | 桥接还在跑 | 先停桥接和 guard 再采样 |
