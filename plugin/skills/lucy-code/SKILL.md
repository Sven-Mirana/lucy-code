---
name: lucy-code
description: 帮用户安装、启动、调参和排查 Lucy Code（用嘴跟 Claude Code 说话的本地语音前端，Apple Silicon Mac 和 Windows 10/11）。用户提到 Lucy Code、lucy-code、露西语音、“用语音跟 Claude Code 说话”、语音改代码、装语音前端、露西听不见/不说话/老打断自己时使用。
---

# Lucy Code 助手

Lucy Code 是一个独立的终端程序（不是在当前会话里运行的）：它开麦克风、在本机识别语音，再驱动一个 `claude -p` 会话，并用本地合成的“露西”声音念回答。你在这里的作用是帮用户把它装好、开起来、调顺。

## 安装

### Mac

1. 先确认环境：`uname -m` 是 `arm64`；`swiftc --version` 能运行（不能就请用户自己运行 `xcode-select --install`）；`claude --version` 能运行。
2. 如果还没有源码：请用户提供仓库地址，克隆到他指定的位置。
3. 在仓库目录运行 `./install.sh`（约 3 GB 下载，耗时较长，放后台跑并告诉用户进度）。安装目录默认 `~/.local/share/lucy-code`，命令在 `~/.local/bin/lucy-code`。
4. 装完提醒：`~/.local/bin` 要在 PATH 里；第一次运行会弹麦克风授权。

### Windows

1. 确认 64 位 Windows 10 1803+/11，`claude --version` 能运行。用 `nvidia-smi` 看有没有 NVIDIA 显卡和显存：6 GB 以上才装露西的声音，否则用 Windows 自带中文语音。
2. 在仓库目录的 PowerShell 里运行 `powershell -ExecutionPolicy Bypass -File .\install.ps1`（`-LucyVoice` 强制装露西的声音、`-NoLucyVoice` 不装、`-NoPath` 不改用户 PATH）。装露西的声音时下载约 7.5 GB，放后台跑。
3. 安装目录 `%LOCALAPPDATA%\lucy-code`，命令 `%USERPROFILE%\.local\bin\lucy-code.cmd`；装完要新开终端窗口。
4. 听不见：设置 → 隐私和安全性 → 麦克风 → 允许桌面应用访问麦克风。念中文不对：设置 → 时间和语言 → 语音 → 添加“中文(简体)”。

## 启动

`lucy-code` 要在用户自己的终端窗口里运行（它要读键盘、开麦克风），不能在当前 Claude Code 会话的 Bash 工具里跑。告诉用户：

```
cd 项目目录
lucy-code
```

可选参数：`--resume 会话号` 接着上次、`--model sonnet` 换模型、`--no-aec` 关回声消除、`--open-mic` 免唤醒。

## 排查

- **日志**：`~/.local/share/lucy-code/logs/bridge-日期.log`（只有事件和数字，没有用户原话），`stderr.log` 有报错堆栈。
- **听不见**：系统设置 → 隐私与安全性 → 麦克风，给运行 lucy-code 的终端 App 授权。日志里没有 `heard` 行说明没收到声音。
- **老是自己打断自己**（外放回声）：调大 `src/bridge.py` 顶部 `CFG["barge_rms"]`（默认 450），或建议戴耳机。日志 `speech_cancel why=barge` 对应的 `rms` 能看出量级。
- **一句话被切成两段**：调大 `CFG["end_silence_s"]`（默认 0.8 秒）或 `partial_wait_s`。
- **露西的声音没出来、一直是系统声音**：第一次加载模型约 1 分钟；日志里 `voice_ready` 出现之后才换成露西。
- **唤醒词**：在 `voice-assets/models/kws/keywords.txt`，格式是拼音音素加 `@原词`。

改完参数要用户退出（按两次 q）重开才生效。改代码后跑 `tests/test_speechtext.py` 和 `tests/smoke.py`（用安装目录里的 Python，Windows 上加 `-X utf8`）确认通过。

## 注意

- 背后是 `claude -p` 会话，用量计入用户的 Claude 额度，别替用户长时间挂着跑测试。
- 删除、推送、安装、停进程等操作在 Lucy Code 里需要用户语音批准，这是设计，不要建议绕过。
