#!/bin/bash
# 维护用（在 Mac 上跑，需要 uv）：给 requirements*.txt 里已经固定的版本补上 SHA-256。
# 安装脚本用 pip --require-hashes 逐个核对这些哈希。改了任何版本号以后都要跑一次：
#   tools/hash-requirements.sh
# 只补哈希、不改版本。补之前先按 Mac、Windows 各解一遍依赖，清单缺包或版本对不上就报错退出。
set -euo pipefail
cd "$(dirname "$0")/.."
command -v uv >/dev/null || { echo "需要 uv：https://docs.astral.sh/uv/" >&2; exit 1; }
export UV_NO_CONFIG=1 MACOSX_DEPLOYMENT_TARGET=14.0   # mlx 只有 macOS 14 起的包
PT=https://download.pytorch.org/whl/cu128
COMMON=(--python-version 3.12 --only-binary :all: --no-header --no-annotate --quiet)
MAC=(--python-platform aarch64-apple-darwin "${COMMON[@]}")
WIN=(--python-platform x86_64-pc-windows-msvc "${COMMON[@]}")
# 这几个文件只能用 ASCII：Windows 上 pip 按系统编码（西文 cp1252、中文 GBK）读它们，有中文就装不上
HDR="# Pinned versions with SHA-256 hashes, checked by the installers via pip --require-hashes. After changing any version, run tools/hash-requirements.sh"
FILES="requirements.txt requirements-win.txt requirements-win-voice.txt requirements-win-voxcpm.txt"
T="$(mktemp -d)"; trap 'rm -rf "$T"' EXIT

pins() { grep -E '^[A-Za-z0-9]' "$1" | sed -E 's/[[:space:]].*$//'; }   # 只取 name==version
same() {  # 清单 解析结果 说明
  if ! diff <(sort "$1") <(pins "$2" | sort) >"$T/diff"; then
    echo "✗ $3：清单和依赖解析结果不一致（< 清单，> 解析结果）" >&2; cat "$T/diff" >&2; exit 1
  fi
}
for f in $FILES; do pins "$f" > "$T/$f"; done
grep -vE '^torch(audio)?==' "$T/requirements-win-voice.txt" > "$T/voice-pypi.txt" || true
grep -E '^torch(audio)?==' "$T/requirements-win-voice.txt" > "$T/voice-pt.txt" || true

# 1. 清单要自成一套：按目标平台重新解一遍依赖，结果必须和清单一字不差。
#    Windows 声音那套是叠在基础那套上装的，pip 同时看 PyPI 和 PyTorch 源，这里用同样的规则（unsafe-best-match）模拟。
uv pip compile "$T/requirements.txt" "${MAC[@]}" -o "$T/chk-mac.txt"
same "$T/requirements.txt" "$T/chk-mac.txt" "Mac"
uv pip compile "$T/requirements-win.txt" "${WIN[@]}" -o "$T/chk-win.txt"
same "$T/requirements-win.txt" "$T/chk-win.txt" "Windows 基础"
sort -u "$T/requirements-win.txt" "$T/requirements-win-voice.txt" > "$T/win-all.txt"
uv pip compile "$T/win-all.txt" "${WIN[@]}" --index-strategy unsafe-best-match --extra-index-url "$PT" -o "$T/chk-voice.txt"
same "$T/win-all.txt" "$T/chk-voice.txt" "Windows 基础＋露西的声音"

# 2. 补哈希：--no-deps 只算清单里这些版本的哈希（每个版本所有平台的文件都算上）。PyTorch 源只用来取 torch、torchaudio。
h() { uv pip compile "$1" --no-deps --generate-hashes "${@:2}" -o "$T/out.txt"; cat "$T/out.txt"; }
{ echo "$HDR"; h "$T/requirements.txt" "${MAC[@]}"; } > requirements.txt
{ echo "$HDR"; h "$T/requirements-win.txt" "${WIN[@]}"; } > requirements-win.txt
{ echo "$HDR"
  echo "# Installed after requirements-win.txt. torch and torchaudio come from the official PyTorch index $PT"
  h "$T/voice-pypi.txt" "${WIN[@]}"
  h "$T/voice-pt.txt" "${WIN[@]}" --index-url "$PT"; } > requirements-win-voice.txt
{ echo "$HDR"
  echo "# Installed on its own with --no-deps: its declared deps pull in large packages not needed for inference (gradio, modelscope, funasr, ...); the ones it uses are in requirements-win-voice.txt"
  h "$T/requirements-win-voxcpm.txt" "${WIN[@]}"; } > requirements-win-voxcpm.txt

# 3. 版本号一个都不能变，文件里只能有 ASCII
for f in $FILES; do same "$T/$f" "$f" "$f 补完哈希后"; done
for f in $FILES; do
  if LC_ALL=C grep -q $'[\x80-\xff]' "$f"; then echo "✗ $f 里有非 ASCII 字符，Windows 上 pip 读不了" >&2; exit 1; fi
done
for f in $FILES; do printf '  %-30s %3d 个包  %5d 个哈希\n' "$f" "$(pins "$f" | wc -l)" "$(grep -c -- '--hash=sha256:' "$f")"; done
echo "✓ 哈希已更新，版本号没变"
