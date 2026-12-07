# Lucy Code Windows 安装脚本：下载 Python、依赖和语音模型，装好 lucy-code 命令。
# 只支持 64 位 Windows 10/11（x64）。所有下载都来自官方发布地址，下载后逐个核对 SHA-256。
#
# 用法（在仓库目录的 PowerShell 里）：
#   powershell -ExecutionPolicy Bypass -File .\install.ps1                 自动判断：有 6 GB 以上显存的 NVIDIA 显卡才装露西的声音
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -LucyVoice      强制装露西的声音（约 7.5 GB）
#   powershell -ExecutionPolicy Bypass -File .\install.ps1 -NoLucyVoice    不装露西的声音，一直用 Windows 自带的中文语音
#   -Dest 目录：换安装位置（默认 %LOCALAPPDATA%\lucy-code）
param(
    [string]$Dest = "",
    [switch]$LucyVoice,
    [switch]$NoLucyVoice,
    [switch]$NoPath,
    [switch]$NoClaudeCheck,     # 只给自动测试用：没装 Claude Code 也继续
    [switch]$NoVoiceModels      # 只给自动测试用：露西的声音只装 Python 依赖，不下约 5 GB 的模型
)
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false

function Say($m) { Write-Host "▶ $m" -ForegroundColor Magenta }
function Die($m) { Write-Host "✗ $m" -ForegroundColor Red; exit 1 }

$Src = Split-Path -Parent $MyInvocation.MyCommand.Path
$DefaultDest = $Dest -eq ""
if ($DefaultDest) { $Dest = Join-Path $env:LOCALAPPDATA 'lucy-code' }
$A = Join-Path $Dest 'voice-assets'
$DL = Join-Path $Dest '.downloads'
$BinDir = Join-Path $env:USERPROFILE '.local\bin'

if (-not [Environment]::Is64BitOperatingSystem) { Die '只支持 64 位 Windows' }
if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64') {
    Write-Host '（提示：这不是 x64 处理器，会按 x64 程序运行，速度可能慢）' -ForegroundColor Yellow
}
if (-not (Get-Command curl.exe -ErrorAction SilentlyContinue)) { Die '缺少 curl.exe：需要 Windows 10 1803 以后的版本' }
if (-not (Get-Command tar.exe -ErrorAction SilentlyContinue)) { Die '缺少 tar.exe：需要 Windows 10 1803 以后的版本' }
$claude = Get-Command claude -ErrorAction SilentlyContinue
if (-not $NoClaudeCheck -and -not $claude -and -not (Test-Path (Join-Path $BinDir 'claude.exe'))) { Die '没找到 claude 命令：先装好 Claude Code 并登录（https://claude.com/claude-code）' }

function Fetch($url, $out, $sum) {
    if ((Test-Path $out) -and $sum -and ((Get-FileHash -Algorithm SHA256 $out).Hash.ToLower() -eq $sum)) { return }
    & curl.exe -fL --retry 3 -C - -o $out $url
    if ($LASTEXITCODE -ne 0) {
        Remove-Item -Force -ErrorAction SilentlyContinue $out
        & curl.exe -fL --retry 3 -o $out $url
        if ($LASTEXITCODE -ne 0) { Die "下载失败：$url" }
    }
    if ($sum -and ((Get-FileHash -Algorithm SHA256 $out).Hash.ToLower() -ne $sum)) { Die "校验不对：$out" }
}

function SumOf($rel) {
    $line = Get-Content (Join-Path $Src 'assets\MODELS-win.sha256') | Where-Object { $_ -match ("  " + [regex]::Escape($rel) + '$') } | Select-Object -First 1
    if ($line) { return $line.Split(' ')[0] } else { return $null }
}

# ---- 要不要装露西的声音
$gpuName = ''; $gpuMB = 0
$smi = Get-Command nvidia-smi -ErrorAction SilentlyContinue
if ($smi) {
    try {
        $q = (& nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits | Select-Object -First 1)
        $parts = $q.Split(',')
        $gpuName = $parts[0].Trim(); $gpuMB = [int]$parts[1].Trim()
    } catch { }
}
if ($NoLucyVoice) { $wantVoice = $false }
elseif ($LucyVoice) { $wantVoice = $true }
else { $wantVoice = $gpuMB -ge 6000 }
$wantModels = $wantVoice -and -not $NoVoiceModels
if ($gpuName) { Say "显卡：$gpuName（$([math]::Round($gpuMB / 1024)) GB 显存）" } else { Say '没检测到 NVIDIA 显卡' }
if ($wantModels) { Say '会装露西的声音（VoxCPM2 + PyTorch CUDA 版，约 7.5 GB）' }
elseif ($wantVoice) { Say '只装露西声音的 Python 依赖（PyTorch CUDA 版，约 3 GB），不下模型（-NoVoiceModels，自动测试用）' }
else { Say '不装露西的声音，一直用 Windows 自带的中文语音（要露西的声音：有 NVIDIA 显卡时加 -LucyVoice 重装）' }

New-Item -ItemType Directory -Force -Path $Dest, $A, "$A\models\asr", "$A\models\kws", $DL, $BinDir | Out-Null

Say '复制程序文件'
foreach ($d in 'src', 'tests') { if (Test-Path "$Dest\$d") { Remove-Item -Recurse -Force "$Dest\$d" } }
Copy-Item -Recurse "$Src\src" "$Dest\src"
Copy-Item -Recurse "$Src\tests" "$Dest\tests"
Copy-Item "$Src\assets\reference.wav" "$A\reference.wav"
Copy-Item "$Src\assets\keywords.txt" "$A\models\kws\keywords.txt"

Say '1/6 Python 3.12（python-build-standalone）'
$PyUrl = 'https://github.com/astral-sh/python-build-standalone/releases/download/20250529/cpython-3.12.10%2B20250529-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
$PySum = 'ca22a9a9e64ecab6d0b5de7cdf8b679ccaa41e9def6aaa2b4aaa6bb23ec7aaba'
$Py = Join-Path $A 'python\python.exe'
if (-not (Test-Path $Py)) {
    Fetch $PyUrl "$DL\python.tar.gz" $PySum
    & tar.exe -xzf "$DL\python.tar.gz" -C $A
    if ($LASTEXITCODE -ne 0) { Die '解压 Python 失败' }
}

Say '2/6 Python 依赖（固定版本，逐个核对 SHA-256，只装现成的二进制包）'
& $Py -m pip install --disable-pip-version-check -q --only-binary :all: --require-hashes -r "$Src\requirements-win.txt"
if ($LASTEXITCODE -ne 0) { Die '装依赖失败' }

Say '3/6 识别模型 SenseVoice（k2-fsa/sherpa-onnx 转换版）'
$Asr = 'sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09'
Fetch "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/$Asr.tar.bz2" "$DL\asr.tar.bz2" '7305f7905bfcf77fa0b39388a313f3da35c68d971661a65475b56fb2162c8e63'
& tar.exe -xjf "$DL\asr.tar.bz2" -C $DL
if ($LASTEXITCODE -ne 0) { Die '解压识别模型失败' }
Copy-Item "$DL\$Asr\model.int8.onnx", "$DL\$Asr\tokens.txt" "$A\models\asr\"
if (Test-Path "$DL\$Asr\README.md") { Copy-Item "$DL\$Asr\README.md" "$A\models\asr\" }

Say '4/6 唤醒词模型（k2-fsa/sherpa-onnx）'
$Kws = 'sherpa-onnx-kws-zipformer-zh-en-3M-2025-12-20'
Fetch "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/$Kws.tar.bz2" "$DL\kws.tar.bz2" '68447f4fbc67e70eee3a93961f36e81e98f47aef73ce7e7ca00885c6cd3616a6'
& tar.exe -xjf "$DL\kws.tar.bz2" -C $DL
if ($LASTEXITCODE -ne 0) { Die '解压唤醒词模型失败' }
foreach ($f in 'decoder-epoch-13-avg-2-chunk-16-left-64.onnx', 'encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx',
               'joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx', 'tokens.txt', 'en.phone') {
    Copy-Item "$DL\$Kws\$f" "$A\models\kws\"
}

Say '5/6 断句模型 Silero VAD'
Fetch 'https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx' "$A\models\silero_vad.onnx" '9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6'

if ($wantVoice) {
    Say '6/6 露西的声音：PyTorch CUDA 12.8 版（约 3 GB）和 VoxCPM2（OpenBMB 官方，约 5 GB）'
    & $Py -m pip install --disable-pip-version-check -q --only-binary :all: --require-hashes --extra-index-url https://download.pytorch.org/whl/cu128 -r "$Src\requirements-win-voice.txt"
    if ($LASTEXITCODE -ne 0) { Die '装 PyTorch 失败' }
    & $Py -m pip install --disable-pip-version-check -q --no-deps --only-binary :all: --require-hashes -r "$Src\requirements-win-voxcpm.txt"
    if ($LASTEXITCODE -ne 0) { Die '装 voxcpm 失败' }
    if ($wantModels) {
        $T = "$A\models\tts-torch"
        New-Item -ItemType Directory -Force -Path $T | Out-Null
        $HF = 'https://huggingface.co/openbmb/VoxCPM2/resolve/7936080b41163874f38610f46f438e2c0757f9fd'
        foreach ($f in 'config.json', 'special_tokens_map.json', 'tokenization_voxcpm2.py', 'tokenizer.json', 'tokenizer_config.json', 'audiovae.pth', 'model.safetensors') {
            Fetch "$HF/$f" "$T\$f" (SumOf "models/tts-torch/$f")
        }
    } else { Say '跳过露西声音的模型（-NoVoiceModels）' }
} else {
    Say '6/6 跳过露西的声音'
    if (Test-Path "$A\models\tts-torch") { Remove-Item -Recurse -Force "$A\models\tts-torch" }
}

Say '核对全部模型文件'
foreach ($line in Get-Content "$Src\assets\MODELS-win.sha256") {
    $sum, $rel = $line -split '  ', 2
    if ($rel -like 'models/tts-torch/*' -and -not $wantModels) { continue }
    $p = Join-Path $A ($rel -replace '/', '\')
    if (-not (Test-Path $p)) { Die "缺文件：$p" }
    if ((Get-FileHash -Algorithm SHA256 $p).Hash.ToLower() -ne $sum) { Die "校验不对：$p（删掉 $A\models 重跑）" }
}

Say '安装 lucy-code 命令'
if ($DefaultDest) { $PyRef = '%LOCALAPPDATA%\lucy-code\voice-assets\python\python.exe'; $BrRef = '%LOCALAPPDATA%\lucy-code\src\bridge.py' }
else { $PyRef = $Py; $BrRef = "$Dest\src\bridge.py" }
$cmd = "@echo off`r`nrem Lucy Code: talk to Claude Code. Usage: lucy-code [project dir] [--resume id] [--model name]`r`n`"$PyRef`" -I -B -X utf8 `"$BrRef`" %*`r`n"
[IO.File]::WriteAllText((Join-Path $BinDir 'lucy-code.cmd'), $cmd, [Text.Encoding]::Default)

if (-not $NoPath) {
    $userPath = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (-not (($userPath -split ';') -contains $BinDir)) {
        [Environment]::SetEnvironmentVariable('Path', ($userPath.TrimEnd(';') + ';' + $BinDir).TrimStart(';'), 'User')
        Write-Host "（已把 $BinDir 加进你的用户 PATH；新开的终端窗口才认得 lucy-code）" -ForegroundColor Yellow
    }
}

Say '自检'
$voiceArg = @()
if ($wantModels) { $voiceArg = @('--voice') }
& $Py -I -B -X utf8 "$Dest\tests\test_speechtext.py" | Select-Object -Last 1
& $Py -I -B -X utf8 "$Dest\tests\smoke.py" @voiceArg
if ($LASTEXITCODE -ne 0) { Write-Host '自检有没通过的项目，见上面的 FAIL 行' -ForegroundColor Yellow }

Remove-Item -Recurse -Force -ErrorAction SilentlyContinue $DL
Write-Host ''
Write-Host '✓ 装好了。' -ForegroundColor Green -NoNewline
Write-Host ' 新开一个终端窗口（建议用 Windows Terminal），进项目目录运行：lucy-code'
Write-Host '第一次运行如果听不见：Windows 设置 → 隐私和安全性 → 麦克风，打开“允许桌面应用访问麦克风”。'
if ($wantModels) { Write-Host '露西的声音第一次加载要一点时间，期间先用 Windows 自带的语音说话。' }
