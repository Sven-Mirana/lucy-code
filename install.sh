#!/bin/bash
# Lucy Code 安装脚本（Mac；Windows 用 install.ps1）：下载 Python、依赖和四个语音模型（约 3 GB），编译录音放音小程序，装好 lucy-code 命令。
# 只支持 Apple Silicon 的 Mac。所有下载都来自官方发布地址，下载后逐个核对 SHA-256。
#
# 用法：./install.sh [安装目录]      默认装到 ~/.local/share/lucy-code，命令放在 ~/.local/bin/lucy-code
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
DEST="${1:-$HOME/.local/share/lucy-code}"
BIN_DIR="${LUCY_BIN_DIR:-$HOME/.local/bin}"
A="$DEST/voice-assets"
DL="$DEST/.downloads"

say() { printf '\033[1;35m▶ %s\033[0m\n' "$*"; }
die() { printf '\033[1;31m✗ %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = Darwin ] || die "只支持 macOS"
[ "$(uname -m)" = arm64 ] || die "只支持 Apple Silicon（M 系列芯片）"
command -v swiftc >/dev/null || die "缺少 swiftc：先运行 xcode-select --install 装命令行工具"
command -v claude >/dev/null || [ -x "$HOME/.local/bin/claude" ] || die "没找到 claude 命令：先装好 Claude Code 并登录"

fetch() {  # fetch 地址 保存到 [sha256]
  local url="$1" out="$2" sum="${3:-}"
  if [ -f "$out" ] && [ -n "$sum" ] && echo "$sum  $out" | shasum -a 256 -c - >/dev/null 2>&1; then return; fi
  curl -fL --retry 3 -C - -o "$out" "$url" || curl -fL --retry 3 -o "$out" "$url"
  if [ -n "$sum" ]; then echo "$sum  $out" | shasum -a 256 -c - >/dev/null || die "校验不对：$out"; fi
}

mkdir -p "$DEST" "$A/models/asr" "$A/models/kws" "$A/models/tts" "$DL" "$DEST/bin" "$BIN_DIR"

say "复制程序文件"
rm -rf "$DEST/src" "$DEST/tests"
cp -R "$SRC/src" "$SRC/tests" "$DEST/"
cp "$SRC/assets/reference.wav" "$A/reference.wav"
cp "$SRC/assets/keywords.txt" "$A/models/kws/keywords.txt"

say "1/6 Python 3.12（python-build-standalone）"
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20250529/cpython-3.12.10%2B20250529-aarch64-apple-darwin-install_only_stripped.tar.gz"
PY_SUM="2579c9ffcbb0a745f1de3d645612c7466269eb9a23316a54ece49d50c1c9122f"
if [ ! -x "$A/python/bin/python3" ]; then
  fetch "$PY_URL" "$DL/python.tar.gz" "$PY_SUM"
  tar xzf "$DL/python.tar.gz" -C "$A"
fi
PY="$A/python/bin/python3"

say "2/6 Python 依赖（固定版本，逐个核对 SHA-256，只装现成的二进制包）"
"$PY" -m pip install --disable-pip-version-check -q --only-binary :all: --require-hashes -r "$SRC/requirements.txt"

say "3/6 识别模型 SenseVoice（k2-fsa/sherpa-onnx 转换版）"
ASR="sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09"
fetch "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$ASR.tar.bz2" "$DL/asr.tar.bz2" \
  "7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63"
tar xjf "$DL/asr.tar.bz2" -C "$DL" "$ASR/model.int8.onnx" "$ASR/tokens.txt" "$ASR/README.md" 2>/dev/null || tar xjf "$DL/asr.tar.bz2" -C "$DL"
cp "$DL/$ASR/model.int8.onnx" "$DL/$ASR/tokens.txt" "$A/models/asr/"
[ -f "$DL/$ASR/README.md" ] && cp "$DL/$ASR/README.md" "$A/models/asr/"

say "4/6 唤醒词模型（k2-fsa/sherpa-onnx）"
KWS="sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20"
fetch "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/$KWS.tar.bz2" "$DL/kws.tar.bz2" \
  "68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6"
tar xjf "$DL/kws.tar.bz2" -C "$DL"
for f in decoder-epoch-13-avg-2-chunk-16-left-64.onnx encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx \
         joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx tokens.txt en.phone; do
  cp "$DL/$KWS/$f" "$A/models/kws/"
done

say "5/6 断句模型 Silero VAD"
fetch "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx" "$A/models/silero_vad.onnx" \
  "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"

say "6/6 合成模型 VoxCPM2 4bit（mlx-community，约 2.3 GB）"
HF="https://huggingface.co/mlx-community/VoxCPM2-4bit/resolve/dc9e5c187858da5f4a13dc4c247e297339216381"
for f in config.json model.safetensors special_tokens_map.json tokenizer.json tokenizer_config.json README.md; do
  sum="$(grep "  models/tts/$f\$" "$SRC/assets/MODELS.sha256" | cut -d' ' -f1 || true)"
  fetch "$HF/$f" "$A/models/tts/$f" "$sum"
done

say "核对全部模型文件"
( cd "$A" && shasum -a 256 -c "$SRC/assets/MODELS.sha256" >/dev/null ) || die "有模型文件校验不对，删掉 $A/models 重跑"

say "编译录音放音小程序"
swiftc -O -o "$DEST/bin/lucy-audio" "$DEST/src/lucy-audio.swift"
codesign -s - -f "$DEST/bin/lucy-audio" 2>/dev/null || true

say "安装 lucy-code 命令"
cat > "$BIN_DIR/lucy-code" <<EOF
#!/bin/bash
# Lucy Code：用嘴跟 Claude Code 说话改代码。用法：lucy-code [项目目录] [--resume 会话号] [--model 模型]
exec "$PY" -I -B "$DEST/src/bridge.py" "\$@"
EOF
chmod +x "$BIN_DIR/lucy-code"

say "自检"
HF_HUB_OFFLINE=1 "$PY" -I -B -c 'import mlx.core, mlx_audio, sherpa_onnx, soundfile, soxr' || die "依赖导入失败"
"$PY" -I -B "$DEST/tests/test_speechtext.py" | tail -1

rm -rf "$DL"
printf '\n\033[1;32m✓ 装好了。\033[0m 在项目目录里运行：lucy-code .\n'
case ":$PATH:" in *":$BIN_DIR:"*) ;; *) echo "（提示：把 $BIN_DIR 加进 PATH）";; esac
echo "第一次运行会弹出麦克风授权；露西的声音第一次加载约 1 分钟，期间先用系统声音顶着。"
