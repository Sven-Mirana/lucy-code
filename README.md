# Lucy Code

**用嘴跟 Claude Code 说话、一起改代码。** 叫一声“露西”，说出你要改什么；Claude Code 照常干活，露西把结论和进度念给你听。删文件、推代码、装软件这类操作，要你开口批准才会执行。

语音识别和合成都在你的 Mac 上本地完成，发给 Anthropic 的只有识别出来的文字，跟你打字一样。

> English: Lucy Code is a local, hands-free voice front-end for [Claude Code](https://claude.com/claude-code) on Apple Silicon Macs. Wake word, on-device ASR (SenseVoice), on-device TTS (VoxCPM2 via MLX), echo cancellation for barge-in, and spoken approval for risky actions (rm, git push, installs…). Chinese-first UI.

## 需要什么

- Apple Silicon（M 系列）的 Mac。语音模型用 MLX 运行，建议用较新的 macOS
- 已安装并登录 [Claude Code](https://claude.com/claude-code)（命令行里能运行 `claude`）
- Xcode 命令行工具（`xcode-select --install`），用来编译录音放音小程序
- 约 4 GB 磁盘空间（模型约 3 GB）

**费用提醒**：Lucy Code 背后是一个 `claude -p` 会话，用量照常计入你的 Claude 套餐或 API 额度。

## 安装

```bash
git clone https://github.com/Sven-Mirana/lucy-code.git
cd lucy-code
./install.sh
```

安装脚本会从官方发布地址下载 Python、依赖和四个模型，逐个核对 SHA-256，然后把 `lucy-code` 命令装到 `~/.local/bin`。程序装在 `~/.local/share/lucy-code`，换位置就写 `./install.sh 目录`。

### 可选：Claude Code 插件

装上插件后，在 Claude Code 里说“帮我装 Lucy Code”“露西老打断自己怎么办”，它会照着本项目的说明帮你安装、调参和排查：

```
/plugin install lucy-code --marketplace Sven-Mirana/lucy-code
```

插件只是助手，语音程序本身仍然要用上面的 `install.sh` 安装、在终端里运行 `lucy-code`。

## 开始用

```bash
cd 你的项目
lucy-code
```

第一次运行时 macOS 会请你授权麦克风。露西的声音第一次加载大约要 1 分钟，这段时间先用系统自带的声音说话。开好以后她会说“开好了，叫我露西就行”。

接着上次的会话：`lucy-code --resume 会话号`（退出时屏幕上会显示会话号）。换模型：`lucy-code --model sonnet`。

## 怎么说

- **叫她**：句首说“露西，……”或“你好露西，……”。她说完一句以后 30 秒内接着说，不用再叫名字。按**空格**也等于叫她。
- **一句说完**：停顿约 0.8 秒算说完。话像没说完（比如以“然后”“帮我”结尾）时，她会多等 1.6 秒，和下一段拼起来一起交给 Claude。
- **插话**：Claude 干活时直接说，它做完手上这一步就会看到。
- **让 Claude 停**：说“停”“停一下”“别做了”。
- **让露西别念**：说“别念了”“安静”。她不出声，Claude 照常干活。
- **纠正**：以“先别”“不对”“算了”“不要”开头的话，会先让 Claude 停下，再把这句交过去。
- **打断她**：她说话时你一开口，她马上停（靠回声消除，外放也行）。

她只念每次回答的第一段（约 120 字以内）和干活中途的进度，其余内容看屏幕。代码、路径、命令、哈希都不念。

## 要你批准的操作

会话用的是 Claude Code 的自动模式。另外，下面这些操作一律转给你批准：删文件、`git push` / `reset --hard` / `clean` / `rebase` 等、停进程、`sudo`、装软件（brew、pip、npm、npx 等）、改系统设置、`chown`、`chmod -R`、删 docker 容器和镜像。完整名单在 `src/bridge.py` 的 `ASK_RULES`，只对 Lucy Code 的会话生效，不改你自己的设置。

她会先“叮叮”一声，再说“要你批准：……。批准吗？”。屏幕上显示完整命令。

- **批准**：说“可以执行”“执行吧”“批准”“同意”，或者按 **y**。只说“好”“行”不算，她会再问一遍。
- **不批准**：说“不行”，或者按 **n**。
- **说别的**（比如“先备份再删”）：算不批准，你的原话会转给 Claude。
- 她没问完之前你说的话不算批准，防止把她自己的声音当成批准。

## 按键

空格 叫她 · t 打字 · s 别念了 · i 让 Claude 停 · m 麦克风静音 · v 露西静音 · o 免唤醒开关 · h 帮助 · q 按两次退出

## 已知限制

- 说“停”能让 Claude 停下，但已经在跑的命令不会被杀掉，会转到后台跑完。
- 字母和英文文件名识别得不准。说中文、说“刚才那个文件”更稳；要精确就按 t 打字。
- 叫过她以后 30 秒内，旁边的人说话也会被交给 Claude。旁边有人说话时按 m 静音麦克风。
- 同一个项目别在另一个终端里同时开 Claude 改，两边会互相覆盖。
- 外放时如果她老是自己打断自己，把 `src/bridge.py` 里 `CFG` 的 `barge_rms` 调大，或者戴耳机。

## 调参数

`src/bridge.py` 顶部的 `CFG`：免唤醒时长、停顿多久算说完、打断需要多大音量、进度多久念一次、回答念多少字。唤醒词在安装目录下的 `voice-assets/models/kws/keywords.txt`。

## 隐私

- 声音只在本机处理，不上传。
- 日志在安装目录的 `logs/`，只记事件、耗时、字数和音量，不记你说的话。

## 测试

```bash
PY=~/.local/share/lucy-code/voice-assets/python/bin/python3
$PY -I tests/test_speechtext.py                 # 文字处理单测
$PY -I tests/sim.py /tmp/lucy-sim/proj haiku    # 整链模拟：用系统声音“说话”，接真实 Claude 会话（会产生少量用量）
```

## 卸载

删掉 `~/.local/share/lucy-code` 和 `~/.local/bin/lucy-code`。

## 许可证

本项目代码以 [GPL-3.0](LICENSE) 发布。模型和依赖各有许可证，见 [NOTICE.md](NOTICE.md)。露西的声音是用 VoxCPM2 生成的合成音色，不是任何真人的声音。
