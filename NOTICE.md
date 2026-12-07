# 第三方组件与许可证

Lucy Code 本身的代码以 GPL-3.0 发布。仓库里不附带模型权重和 Python 运行库，`install.sh`（Mac）和 `install.ps1`（Windows）会从下列官方地址下载，并核对 SHA-256（见 `assets/MODELS.sha256`、`assets/MODELS-win.sha256`）。各组件的许可证以其作者发布的为准。

## 模型

| 用途 | 组件 | 来源 | 许可证 |
| --- | --- | --- | --- |
| 语音合成 | VoxCPM2（OpenBMB），mlx-community 4 位 MLX 转换版，提交 `dc9e5c1` | https://huggingface.co/mlx-community/VoxCPM2-4bit | Apache-2.0 |
| 语音合成（Windows） | VoxCPM2（OpenBMB）官方 PyTorch 权重，提交 `7936080`；推理库 voxcpm 2.0.3 | https://huggingface.co/openbmb/VoxCPM2 · https://github.com/OpenBMB/VoxCPM | Apache-2.0 |
| 语音识别 | SenseVoiceSmall（阿里巴巴 FunAudioLLM）粤语增强版 WSYue-ASR（ASLP-lab），k2-fsa/sherpa-onnx int8 转换版 2025-09-09 | https://github.com/k2-fsa/sherpa-onnx/releases/tag/asr-models | FunASR 模型开源协议 v1.1（须注明来源和作者，保留模型名称）；WSYue-ASR 模型卡标示 Apache-2.0 |
| 唤醒词 | sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20（k2-fsa） | https://github.com/k2-fsa/sherpa-onnx/releases/tag/kws-models | sherpa-onnx 仓库为 Apache-2.0；该模型的权重未单列许可证 |
| 断句 | Silero VAD（Silero Team） | https://github.com/snakers4/silero-vad | MIT |

本项目使用 SenseVoiceSmall，模型来源：FunAudioLLM/SenseVoiceSmall（阿里巴巴通义实验室），https://huggingface.co/FunAudioLLM/SenseVoiceSmall ；粤语增强：ASLP-lab/WSYue-ASR，https://huggingface.co/ASLP-lab/WSYue-ASR 。

## 声音

`assets/reference.wav` 是本项目用 VoxCPM2 生成的合成参考音（“梦幻气声·种子 22”），不是任何真人录音，随本项目以 GPL-3.0 发布。

## 运行环境

- CPython 3.12.10：astral-sh/python-build-standalone 20250529 发行版，PSF 许可证。
- Python 依赖：版本固定在 `requirements.txt`，包括 MLX、mlx-audio、sherpa-onnx、ONNX Runtime、NumPy、SciPy、transformers、tokenizers 等。各包的许可证随包安装在 `site-packages` 的 `*.dist-info` 里。
- 录音放音小程序 `src/lucy-audio.swift` 使用 Apple 的 AVFoundation 框架，安装时在本机编译。
- Windows：CPython 3.12.10 x86_64-pc-windows-msvc（同一发行版）；Python 依赖固定在 `requirements-win.txt`、`requirements-win-voice.txt`、`requirements-win-voxcpm.txt`，包括 sounddevice（PortAudio，MIT）、livekit（WebRTC 音频处理，Apache-2.0）、PyTorch CUDA 12.8 版（BSD 风格许可，附带 NVIDIA CUDA 运行库，受 NVIDIA 许可约束）等。
- `tests/fixtures/wake-16k.wav` 是本项目用露西的合成声音生成的测试音，随本项目以 GPL-3.0 发布。

## 与 Anthropic 的关系

Lucy Code 是独立的第三方项目，不是 Anthropic 的官方产品。它调用你本机已安装、已登录的 Claude Code，用量按你的 Claude 套餐或 API 条款计算。“Claude”和“Claude Code”是 Anthropic 的商标。
