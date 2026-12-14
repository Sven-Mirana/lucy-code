#!/usr/bin/env python3
"""Lucy Code：用露西的耳朵和嘴，跟一个 Claude Code 会话说话、让它改工程代码。

  耳朵：本机麦克风（Mac 用 lucy-audio 小程序开系统回声消除；Windows 用 audio_sd.py 的 WebRTC 回声消除）
        → Silero 断句 → 关键词模型 + SenseVoice 识别。全部在本机。
  嘴：露西的声音（VoxCPM2，种子22参考音；Mac 用 MLX，Windows 用 PyTorch＋NVIDIA 显卡）；
      声音还没备好、或者 Windows 没有合适的显卡时，用系统自带的中文声音顶着。
  脑子：一个 `claude -p` 流式会话（就是平常的 Claude Code，读同样的 CLAUDE.md、记忆和设置），
        自动模式；删文件、推代码、装东西、停进程这类操作一律转给你批准（说“可以执行”或按 y）。

用法：lucy-code [项目目录] [--resume 会话号] [--model 模型] [--open-mic] [--no-aec]
"""
import argparse
import collections
import json
import os
import queue
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import speechtext as st  # noqa: E402

ASSETS = os.path.join(ROOT, "voice-assets")
HELPER = os.path.join(ROOT, "bin", "lucy-audio")
IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
SYS_VOICE = "婷婷" if IS_MAC else "系统声音"     # 露西的声音没好时顶替的声音，屏幕上这么叫
LOGDIR = os.path.join(ROOT, "logs")
RUNDIR = os.path.join(ROOT, "run")
ORIG_ENV = dict(os.environ)          # 给 claude 子进程用的环境（加模型离线变量之前的）

CFG = dict(
    awake_s=30.0,          # 叫过她、或她说完一句以后，多少秒内开口接着说不用再叫“露西”（按开口的时刻算：话长、说到窗口外才说完也算）
    end_silence_s=0.8,     # 停顿多久算一句说完
    partial_wait_s=1.6,    # 话像没说完（“然后……”“帮我……”）时，多等多久接下一段
    vad_threshold=0.5,
    min_speech_s=0.15,     # 多短的声音也算一句（单字“停”约 0.3 秒；0.25 会把紧跟在长句后的“停”吞掉）
    barge_ms=300,          # 她在说话时，你连续说多久算打断
    barge_rms=450,         # 打断要的最小音量（int16 RMS）；回声消除后的残余回声应低于这个，按实测再调
    progress_gap_s=8.0,    # 进度播报最少间隔
    answer_chars=120,      # 回答念多少字（其余看屏幕）
    perm_remind_s=90.0,    # 等批准多久提醒一次
    tts_steps=10, tts_cfg=2.0,
    tts_min_vram_gb=6,     # Windows：显存少于这个就不加载露西的声音（VoxCPM2 官方说约 8 GB；6 GB 卡可以试，把这个改小）
)

VOICE_PROMPT = """【Lucy Code】这个会话是用户通过 Lucy Code 用嘴跟你说话：
- 用户的话是本机语音识别转成的文字，可能有同音错字、漏字、标点不对，按上下文理解；专有名词、文件名、命令拿不准时，先用一句话问清楚再动手。
- 你的回答显示在用户的终端上，第一段会被露西的声音念出来。所以每次回答的第一段用一两句口语把结论说完，不放路径、代码、命令、哈希、网址；细节、清单、代码放在后面给用户看。
- 干活时，开始一个较长的步骤之前，先写一句话说你要做什么（例如“我先跑一遍测试”），这句会被念出来当进度；不用每个小动作都说。
- 调用 Bash（或 PowerShell）时，description 用简短中文写，要用户批准时会被念出来。
- 需要用户拍板时，直接在回答里用一句话问，等用户用语音回答；不要用 AskUserQuestion。
- 删除文件、推送代码、安装软件、停进程、改系统设置会弹出要用户批准，照常走，不要换写法绕过。"""

# 这些操作不管自动模式怎么判，一律转给你批准（叠加在你自己的设置之上，只对语音桥会话生效）
ASK_RULES = [
    "Bash(rm *)", "Bash(rmdir *)", "Bash(trash *)", "Bash(srm *)", "Bash(unlink *)", "Bash(shred *)", "Bash(truncate *)",
    "Bash(git push *)", "Bash(git reset --hard *)", "Bash(git clean *)", "Bash(git branch -D *)", "Bash(git checkout -- *)",
    "Bash(git restore *)", "Bash(git stash drop *)", "Bash(git rebase *)", "Bash(git filter-branch *)",
    "Bash(kill *)", "Bash(pkill *)", "Bash(killall *)", "Bash(launchctl *)", "Bash(sudo *)", "Bash(shutdown *)", "Bash(reboot *)",
    "Bash(diskutil *)", "Bash(dd *)", "Bash(crontab *)",
    "Bash(brew *)", "Bash(pip install *)", "Bash(pip3 install *)", "Bash(python3 -m pip install *)", "Bash(uv pip install *)", "Bash(uv add *)",
    "Bash(npm install *)", "Bash(npm i *)", "Bash(npm uninstall *)", "Bash(npx *)", "Bash(bunx *)", "Bash(bun add *)", "Bash(pnpm add *)",
    "Bash(yarn add *)", "Bash(cargo install *)", "Bash(gem install *)", "Bash(go install *)",
    "Bash(chmod -R *)", "Bash(chown *)", "Bash(defaults write *)", "Bash(defaults delete *)", "Bash(osascript *)",
    "Bash(docker rm *)", "Bash(docker rmi *)", "Bash(docker system prune *)", "Bash(colima *)",
]
# Windows 上 Claude Code 还有 PowerShell 工具，Git Bash 里也能调到 Windows 自己的命令：同类操作一样要批准
if IS_WIN:
    ASK_RULES += [
        "Bash(del *)", "Bash(erase *)", "Bash(rd *)", "Bash(taskkill *)", "Bash(reg *)", "Bash(winget *)", "Bash(choco *)",
        "Bash(scoop *)", "Bash(sc *)", "Bash(sc.exe *)", "Bash(cmd *)", "Bash(cmd.exe *)", "Bash(powershell *)", "Bash(powershell.exe *)",
        "Bash(pwsh *)", "Bash(wsl *)", "Bash(diskpart *)", "Bash(format *)", "Bash(icacls *)", "Bash(takeown *)", "Bash(setx *)",
        "Bash(py -m pip install *)", "Bash(python -m pip install *)", "Bash(pip.exe install *)",
    ]
    for c in ["Remove-Item", "rm", "del", "erase", "rd", "rmdir", "ri", "Clear-Content", "Clear-RecycleBin",
              "Stop-Process", "kill", "spps", "taskkill", "Stop-Service", "Restart-Service", "Set-Service", "Remove-Service",
              "Stop-Computer", "Restart-Computer", "shutdown",
              "Set-ItemProperty", "sp", "Remove-ItemProperty", "New-ItemProperty", "reg", "Set-ExecutionPolicy",
              "Set-Acl", "icacls", "takeown", "setx", "[Environment]::SetEnvironmentVariable",
              "Install-Module", "Install-Package", "Uninstall-Package", "winget", "choco", "scoop",
              "pip install", "pip3 install", "python -m pip install", "py -m pip install", "uv pip install", "uv add",
              "npm install", "npm i", "npm uninstall", "npx", "bunx", "bun add", "pnpm add", "yarn add", "cargo install", "go install",
              "git push", "git reset --hard", "git clean", "git branch -D", "git checkout --", "git restore", "git stash drop",
              "git rebase", "git filter-branch",
              "Format-Volume", "Clear-Disk", "Initialize-Disk", "diskpart", "Remove-Partition",
              "docker rm", "docker rmi", "docker system prune", "wsl", "Start-Process", "saps", "start", "Invoke-Expression", "iex",
              "cmd", "cmd.exe", "powershell", "powershell.exe", "pwsh", "bash", "sudo"]:
        ASK_RULES.append("PowerShell(%s *)" % c)


# ---------------------------------------------------------------- 记录（只记事件、耗时、计数，不记你说的话）
os.makedirs(LOGDIR, exist_ok=True)
os.makedirs(RUNDIR, exist_ok=True)
LOGFILE = os.path.join(LOGDIR, "bridge-%s.log" % time.strftime("%Y%m%d"))
_loglock = threading.Lock()


def log(event, **kw):
    line = time.strftime("%Y-%m-%dT%H:%M:%S") + " " + event + "".join(" %s=%s" % (k, v) for k, v in kw.items())
    with _loglock:
        try:
            with open(LOGFILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            pass


# ---------------------------------------------------------------- 屏幕
C = dict(you="\033[36m", lucy="\033[35m", tool="\033[2m", warn="\033[33m", err="\033[31m", ok="\033[32m", dim="\033[2m", bold="\033[1m", end="\033[0m")


class UI:
    def __init__(self, out=None):
        self.out = out or sys.stdout
        self.lock = threading.RLock()
        self.typing = False
        self.held = []
        self.lines = []          # 测试时读

    def p(self, tag, text, color=None):
        stamp = time.strftime("%H:%M:%S")
        body = str(text)
        plain = "%s %s %s" % (stamp, tag, body)
        self.lines.append(plain)
        col = C.get(color or "", "")
        rendered = "%s%s %s %s%s" % (col, C["dim"] + stamp + C["end"] + col, tag, body, C["end"] if col else "")
        with self.lock:
            if self.typing:
                self.held.append(rendered)
                return
            try:
                self.out.write("\r\033[K" + rendered + "\n")
                self.out.flush()
            except (OSError, ValueError):
                pass

    def flush_held(self):
        with self.lock:
            for r in self.held:
                self.out.write(r + "\n")
            self.held.clear()
            self.out.flush()


# ---------------------------------------------------------------- 录音放音（lucy-audio 子进程）
class AudioIO:
    def __init__(self, on_audio, on_event, aec=True):
        self.on_audio, self.on_event, self.aec_wanted = on_audio, on_event, aec
        self.p = None
        self.wlock = threading.Lock()
        self.ready = threading.Event()
        self.info = {}
        self.fatal = None

    def start(self, timeout=12.0):
        for aec in ([True, False] if self.aec_wanted else [False]):
            self.ready.clear()
            self.fatal = None
            args = [HELPER] + ([] if aec else ["--no-aec"])
            self.p = subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
            threading.Thread(target=self._reader, args=(self.p,), daemon=True).start()
            end = time.time() + timeout
            while time.time() < end and not self.ready.is_set() and self.p.poll() is None:
                time.sleep(0.05)
            if self.ready.is_set():
                return True
            if self.p.poll() == 2:               # 麦克风没授权
                return False
            try:
                self.p.kill()
            except OSError:
                pass
        return False

    def _reader(self, p):
        rd = p.stdout.read
        while True:
            h = rd(5)
            if not h or len(h) < 5:
                break
            n = struct.unpack("<I", h[1:5])[0]
            body = b""
            while len(body) < n:
                c = rd(n - len(body))
                if not c:
                    return
                body += c
            if h[0:1] == b"A":
                self.on_audio(body)
            else:
                try:
                    ev = json.loads(body)
                except ValueError:
                    continue
                if ev.get("ev") == "ready":
                    self.info = ev
                    self.ready.set()
                if ev.get("ev") == "error" and ev.get("fatal"):
                    self.fatal = ev.get("msg")
                self.on_event(ev)
        if p is self.p:
            self.on_event({"ev": "exit"})

    def _send(self, t, body=b""):
        with self.wlock:
            try:
                self.p.stdin.write(t + struct.pack("<I", len(body)) + body)
                self.p.stdin.flush()
            except (OSError, ValueError, AttributeError):
                pass

    def play(self, cid, pcm48):
        self._send(b"P", struct.pack("<II", cid, 48000) + pcm48)

    def stop(self):
        self._send(b"S")

    def close(self):
        self._send(b"Q")
        try:
            self.p.wait(timeout=3)
        except Exception:  # noqa: BLE001
            try:
                self.p.kill()
            except OSError:
                pass


def make_audio(on_audio, on_event, aec=True):
    """Mac 用 lucy-audio 小程序（系统回声消除）；Windows 用 audio_sd（PortAudio + WebRTC 回声消除）。LUCY_AUDIO=sd 可在 Mac 上试后者。"""
    if IS_WIN or os.environ.get("LUCY_AUDIO") == "sd" or not os.path.isfile(HELPER):
        from audio_sd import AudioSD
        return AudioSD(on_audio, on_event, aec=aec)
    return AudioIO(on_audio, on_event, aec=aec)


# ---------------------------------------------------------------- 耳朵
class Ears:
    """连续收音：Silero 断句；她在说话时你一开口就打断；一句说完交给识别（关键词模型 + SenseVoice）。"""

    def __init__(self, on_utterance, on_barge, speaking_fn):
        import numpy as np
        import sherpa_onnx
        self.np, self.so = np, sherpa_onnx
        a = os.path.join(ASSETS, "models/asr")
        self.asr = sherpa_onnx.OfflineRecognizer.from_sense_voice(model=os.path.join(a, "model.int8.onnx"), tokens=os.path.join(a, "tokens.txt"),
                                                                  num_threads=2, use_itn=True)
        k = os.path.join(ASSETS, "models/kws")
        self.kws = sherpa_onnx.KeywordSpotter(
            tokens=os.path.join(k, "tokens.txt"), encoder=os.path.join(k, "encoder-epoch-13-avg-2-chunk-16-left-64.int8.onnx"),
            decoder=os.path.join(k, "decoder-epoch-13-avg-2-chunk-16-left-64.onnx"), joiner=os.path.join(k, "joiner-epoch-13-avg-2-chunk-16-left-64.int8.onnx"),
            num_threads=1, keywords_file=os.path.join(k, "keywords.txt"), keywords_score=1.0, keywords_threshold=0.25, provider="cpu")
        cfg = sherpa_onnx.VadModelConfig()
        cfg.silero_vad.model = os.path.join(ASSETS, "models/silero_vad.onnx")
        cfg.silero_vad.threshold = CFG["vad_threshold"]
        cfg.silero_vad.min_silence_duration = CFG["end_silence_s"]
        cfg.silero_vad.min_speech_duration = CFG["min_speech_s"]
        cfg.silero_vad.max_speech_duration = 25.0
        cfg.sample_rate = 16000
        self.vad = sherpa_onnx.VoiceActivityDetector(cfg, buffer_size_in_seconds=40)
        self.on_utterance, self.on_barge, self.speaking = on_utterance, on_barge, speaking_fn
        self.q = queue.Queue()
        self.muted = False
        self.fed = 0                 # 已送进断句的样本数
        self.t_last = time.time()    # 最后一块送进去的时刻
        self.buf = np.zeros(0, dtype=np.float32)
        self.recent = collections.deque(maxlen=12)   # 最近 12 个 512 样本窗的 RMS（约 0.4 秒）
        self.hist = collections.deque(maxlen=940)    # 最近约 30 秒原始声音（起点样本号, 512 样本窗）：识别时片段前后各多带一点
        self.barged_this_seg = False
        threading.Thread(target=self._loop, daemon=True).start()

    def feed(self, pcm):
        self.q.put((time.time(), pcm))

    def _loop(self):
        np = self.np
        while True:
            t, pcm = self.q.get()
            if pcm is None:
                break
            if self.muted:
                continue
            x = np.frombuffer(pcm, dtype=np.int16).astype(np.float32) / 32768.0
            self.buf = np.concatenate([self.buf, x])
            while len(self.buf) >= 512:
                w, self.buf = self.buf[:512], self.buf[512:]
                self.vad.accept_waveform(w)
                self.hist.append((self.fed, w))
                self.fed += 512
                self.t_last = t
                self.recent.append(float(np.sqrt(np.mean(np.square(w)))) * 32768.0)
                if self.vad.is_speech_detected():
                    if not self.barged_this_seg and self.speaking():
                        need = max(1, int(CFG["barge_ms"] / 32))
                        tail = list(self.recent)[-need:]
                        loud = sum(1 for r in tail if r >= CFG["barge_rms"] * 0.5)
                        if len(tail) >= need and loud >= 0.6 * need and sum(tail) / len(tail) >= CFG["barge_rms"]:
                            self.barged_this_seg = True
                            self.on_barge()
                else:
                    self.barged_this_seg = False
                while not self.vad.empty():
                    seg = self.vad.front
                    samples = np.array(seg.samples, dtype=np.float32)
                    start = seg.start
                    self.vad.pop()
                    t_end = self.t_last - (self.fed - (start + len(samples))) / 16000.0
                    t_start = t_end - len(samples) / 16000.0
                    try:
                        self._recognize(self._padded(start, len(samples), samples), t_start, t_end,
                                        rms=float(np.sqrt(np.mean(np.square(samples)))) * 32768.0 if len(samples) else 0.0)
                    except Exception as e:  # noqa: BLE001
                        log("asr_failed", err=type(e).__name__)

    def _padded(self, start, n, samples, pad_s=0.25):
        """断句切出的片段常把字头字尾切掉一点（单字“停”只剩 0.28 秒时识别会是空的）：从原始声音里前后各多取 0.25 秒。
        hist 只留最近约 30 秒：更长的一句，开头已经不在里面了，这时直接用断句给的整段，不然开头会被截掉。"""
        np = self.np
        pad = int(pad_s * 16000)
        a, b = start - pad, min(start + n + pad, self.fed)
        parts = [(i, w) for (i, w) in self.hist if i + len(w) > a and i < b]
        if not parts or parts[0][0] > max(a, 0):
            return samples
        first = parts[0][0]
        x = np.concatenate([w for _, w in parts])
        off = max(a, first) - first
        return x[off: off + (b - max(a, first))]

    def _recognize(self, x, t_start, t_end, rms=None):
        np = self.np
        if len(x) < int(0.2 * 16000):
            log("too_short", audio_s=round(len(x) / 16000, 2))
            return
        t0 = time.perf_counter()
        s = self.kws.create_stream()
        s.accept_waveform(16000, x)
        s.accept_waveform(16000, np.zeros(8000, dtype=np.float32))
        s.input_finished()
        kws_hit = False
        while self.kws.is_ready(s):
            self.kws.decode_stream(s)
            if self.kws.get_result(s):
                kws_hit = True
                self.kws.reset_stream(s)
        st_ = self.asr.create_stream()
        st_.accept_waveform(16000, x)
        self.asr.decode_stream(st_)
        text = st_.result.text.strip()
        if rms is None:
            rms = float(np.sqrt(np.mean(np.square(x)))) * 32768.0
        log("heard", audio_s=round(len(x) / 16000, 2), ms=int((time.perf_counter() - t0) * 1000), kws=int(kws_hit), chars=len(text), rms=int(rms))
        self.on_utterance({"text": text, "kws": kws_hit, "t_start": t_start, "t_end": t_end, "rms": rms})


# ---------------------------------------------------------------- 嘴
def first_chunk_short(sents, limit=16):
    """第一句太长就在第一个逗号处切开：先合成短的一截，早点出声。"""
    if sents and len(sents[0]) > limit:
        k = min([i for i in (sents[0].find("，"), sents[0].find(",")) if i >= 4] or [-1])
        if 0 < k < len(sents[0]) - 4:
            return [sents[0][:k + 1], sents[0][k + 1:]] + sents[1:]
    return sents


class Job:
    _n = 0

    def __init__(self, kind, text, sents=None, pcm=None):
        Job._n += 1
        self.id, self.kind, self.text = Job._n, kind, text
        self.sents = sents if sents is not None else ([] if pcm is not None else first_chunk_short([c for c in map(st.tts_clean, st.split_sentences(text)) if c]))
        self.pcm = pcm               # 现成的声音（提示音、缓存好的短句）
        self.pending = set()
        self.sent_all = False
        self.cancelled = False
        self.done = False
        self.started = None
        self.ended = None


# ---------------------------------------------------------------- 露西的声音：两种跑法
class MlxVoice:
    """Mac（Apple Silicon）：mlx-community 的 VoxCPM2 4 位版。"""
    name = "mlx"

    def __init__(self, path):
        from mlx_audio.tts.utils import load
        self.m = load(path)

    def synth(self, text, ref, max_tokens):
        res = None
        for r in self.m.generate(text, ref_audio=ref, max_tokens=max_tokens, inference_timesteps=CFG["tts_steps"], cfg_value=CFG["tts_cfg"]):
            res = r
        return res.audio, int(res.sample_rate)


class TorchVoice:
    """Windows（NVIDIA 显卡）：OpenBMB 官方的 VoxCPM2（PyTorch）。"""
    name = "torch"

    def __init__(self, path, device):
        import torch
        from voxcpm import VoxCPM
        self.torch = torch
        self.device = device
        self.m = VoxCPM.from_pretrained(path, load_denoiser=False, optimize=False, device=device)

    def synth(self, text, ref, max_tokens):
        with self.torch.inference_mode():
            wav = self.m.generate(text=text, reference_wav_path=ref, cfg_value=CFG["tts_cfg"], inference_timesteps=CFG["tts_steps"],
                                  max_len=max_tokens, retry_badcase=False)
        return wav, int(self.m.tts_model.sample_rate)


class NoVoice(Exception):
    """露西的声音这台机器跑不了（不是出错）：说明原因，一直用系统声音。"""


def _voice_err(e):
    return str(e) if isinstance(e, NoVoice) else type(e).__name__


def load_voice_engine(ui):
    """按平台挑露西声音的跑法。LUCY_TTS=mlx/torch/system 可以强制（测试用）；LUCY_TTS_DEVICE=cuda/mps/cpu 指定设备。"""
    want = os.environ.get("LUCY_TTS", "").lower()
    mlx_dir, torch_dir = os.path.join(ASSETS, "models/tts"), os.path.join(ASSETS, "models/tts-torch")
    if want == "system":
        raise NoVoice("按设置不用露西的声音")
    if want == "mlx" or (not want and IS_MAC and os.path.isfile(os.path.join(mlx_dir, "model.safetensors"))):
        return MlxVoice(mlx_dir)
    if not os.path.isfile(os.path.join(torch_dir, "model.safetensors")):
        raise NoVoice("没装露西的声音模型（安装时没检测到合适的 NVIDIA 显卡）")
    import torch
    dev = os.environ.get("LUCY_TTS_DEVICE", "").lower()
    if not dev:
        if torch.cuda.is_available():
            dev = "cuda"
        elif getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available() and want == "torch":
            dev = "mps"
        else:
            raise NoVoice("没检测到可用的 NVIDIA 显卡（露西的声音要显卡才跑得动）")
    if dev == "cuda":
        props = torch.cuda.get_device_properties(0)
        gb = props.total_memory / 1024 ** 3
        log("voice_gpu", name=props.name.replace(" ", "_"), gb=round(gb, 1))
        if gb < CFG["tts_min_vram_gb"]:
            raise NoVoice("显卡 %s 只有 %.0f GB 显存，露西的声音要约 %d GB" % (props.name, gb, CFG["tts_min_vram_gb"]))
    return TorchVoice(torch_dir, dev)


class Sapi:
    """Windows 自带的语音（System.Speech）：开一个常驻 PowerShell，一句一句转成 48k 单声道 wav。"""
    SCRIPT = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$v = $s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.Name -like 'zh-*' } | Select-Object -First 1
if ($v) { $s.SelectVoice($v.VoiceInfo.Name); $name = $v.VoiceInfo.Name } else { $name = '' }
$s.Rate = 1
$fmt = New-Object System.Speech.AudioFormat.SpeechAudioFormatInfo 48000, ([System.Speech.AudioFormat.AudioBitsPerSample]::Sixteen), ([System.Speech.AudioFormat.AudioChannel]::Mono)
$u = New-Object System.Text.UTF8Encoding $false
[Console]::Out.WriteLine('READY ' + [Convert]::ToBase64String($u.GetBytes($name)))
while ($true) {
  $line = [Console]::In.ReadLine()
  if ($line -eq $null) { break }
  try {
    $parts = $line.Split(' ')
    $path = $u.GetString([Convert]::FromBase64String($parts[0]))
    $text = $u.GetString([Convert]::FromBase64String($parts[1]))
    $s.SetOutputToWaveFile($path, $fmt)
    $s.Speak($text)
    $s.SetOutputToNull()
    [Console]::Out.WriteLine('OK')
  } catch {
    $s.SetOutputToNull()
    [Console]::Out.WriteLine('ERR')
  }
}
"""

    def __init__(self):
        import base64
        self.b64 = lambda t: base64.b64encode(t.encode("utf-8")).decode("ascii")
        self.lock = threading.Lock()
        self.p = None
        self.voice = ""

    def _start(self):
        import base64
        enc = base64.b64encode(self.SCRIPT.encode("utf-16-le")).decode("ascii")
        self.p = subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-EncodedCommand", enc],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding="ascii",
                                  errors="replace", bufsize=1, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        line = self.p.stdout.readline().strip()
        if not line.startswith("READY"):
            raise RuntimeError("Windows 语音起不来")
        self.voice = base64.b64decode(line[6:] or "").decode("utf-8", "replace")
        if not self.voice:
            log("sapi_no_zh_voice")

    def ensure(self):
        with self.lock:
            if self.p is None or self.p.poll() is not None:
                self._start()
        return self.voice

    def to_wav(self, text, path):
        with self.lock:
            if self.p is None or self.p.poll() is not None:
                self._start()
            self.p.stdin.write("%s %s\n" % (self.b64(path), self.b64(text or "。")))
            self.p.stdin.flush()
            r = self.p.stdout.readline().strip()
            if r != "OK":
                raise RuntimeError("Windows 语音合成失败")


_sapi = None


def sapi():
    global _sapi
    if _sapi is None:
        _sapi = Sapi()
    return _sapi


class Mouth:
    PHRASES = ["我在。", "好，停了。", "好。", "请再说一遍。", "请说“可以执行”，或者“不行”。", "还在等你批准。", "出错了，详情在屏幕上。"]

    def __init__(self, audio, ui, on_done):
        self.audio, self.ui, self.on_done = audio, ui, on_done
        self.lock = threading.RLock()
        self.cv = threading.Condition(self.lock)
        self.queue = []
        self.cur = None
        self.chunks = {}             # 片段号 → Job
        self.next_cid = 1
        self.gen = 0
        self.model = None
        self.voice = SYS_VOICE + "（露西的声音准备中）"
        self.cache = {}
        self.muted = False
        self.spoken = collections.deque(maxlen=20)    # (开始, 结束或 None, 念的字) —— 判断回声、判断你是不是在她说话时开口
        self.last_end = 0.0
        self.earcons = self._make_earcons()
        self.synth_lock = threading.Lock()
        threading.Thread(target=self._loader, daemon=True).start()
        threading.Thread(target=self._worker, daemon=True).start()

    # -- 声音
    def _make_earcons(self):
        import numpy as np
        sr = 48000

        def tone(freqs, dur, vol):
            t = np.arange(int(sr * dur)) / sr
            env = np.minimum(1, t / 0.01) * np.exp(-t * 9)
            y = sum(np.sin(2 * np.pi * f * t) for f in freqs) / len(freqs) * env * vol
            return y

        sent = np.concatenate([tone([880], 0.09, 0.18), tone([1320], 0.12, 0.15)])
        ask = np.concatenate([tone([660, 990], 0.14, 0.22), np.zeros(int(sr * 0.05)), tone([660, 990], 0.14, 0.22)])
        return {k: (np.clip(v, -1, 1) * 32767).astype("<i2").tobytes() for k, v in (("sent", sent), ("ask", ask))}

    def _loader(self):
        try:
            os.environ.setdefault("HF_HUB_OFFLINE", "1")
            os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")
            os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
            os.environ.setdefault("TRANSFORMERS_VERBOSITY", "error")
            os.environ.setdefault("HF_HOME", os.path.join(RUNDIR, "hf"))
            self.ref = os.path.join(ASSETS, "reference.wav")
            t0 = time.perf_counter()
            model = load_voice_engine(self.ui)
            if model is None:
                return
            load_s = time.perf_counter() - t0
            t1 = time.perf_counter()
            pcm = self._synth_lucy("我在。", model)
            warm_s = time.perf_counter() - t1
            with self.lock:
                self.model = model
                self.cache["我在。"] = pcm
            self.voice = "露西"
            log("voice_ready", load_s=round(load_s, 1), warm_s=round(warm_s, 1))
            self.ui.p("🔊", "露西的声音备好了（加载 %.0f 秒、预热 %.0f 秒）" % (load_s, warm_s), "dim")
            for ph in self.PHRASES:
                if ph not in self.cache:
                    self.cache[ph] = self._synth_lucy(ph, model)
        except Exception as e:  # noqa: BLE001
            log("voice_failed", err=type(e).__name__)
            self.ui.p("⚠️", "露西的声音没加载成功（%s），这次一直用%s" % (_voice_err(e), SYS_VOICE), "warn")

    def _synth_lucy(self, text, model=None):
        with self.synth_lock:
            return self._synth_lucy_locked(text, model)

    def _synth_lucy_locked(self, text, model=None):
        import numpy as np
        model = model or self.model
        spoken = st.to_spoken(text)
        n = max(1, len(st.norm(spoken)))
        audio, sr = model.synth(spoken, self.ref, int(n * 3 + 10))
        audio = np.asarray(audio, dtype=np.float32).reshape(-1)
        lim = int((n * 0.45 + 0.8) * sr)
        if len(audio) > lim:
            audio = audio[:lim]
            f = min(len(audio), int(0.05 * sr))
            audio[-f:] *= np.linspace(1, 0, f, dtype=np.float32)
        if sr != 48000:
            import soxr
            audio = soxr.resample(audio, sr, 48000).astype(np.float32)
        return (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()

    def _synth_say(self, text):
        fd, path = tempfile.mkstemp(suffix=".wav", dir=RUNDIR)
        os.close(fd)
        try:
            if IS_WIN:
                sapi().to_wav(st.to_spoken(text), path)
            else:
                subprocess.run(["/usr/bin/say", "-v", "Tingting", "-r", "210", "--file-format=WAVE", "--data-format=LEI16@48000", "-o", path, st.to_spoken(text)],
                               timeout=30, check=True, capture_output=True)
            with wave.open(path, "rb") as w:
                pcm, sr, ch = w.readframes(w.getnframes()), w.getframerate(), w.getnchannels()
            if sr != 48000 or ch != 1:
                import numpy as np
                import soxr
                x = np.frombuffer(pcm, dtype="<i2").reshape(-1, ch)[:, 0].astype(np.float32) / 32768.0
                pcm = (np.clip(soxr.resample(x, sr, 48000), -1, 1) * 32767).astype("<i2").tobytes()
            return pcm
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def synth(self, text):
        with self.lock:
            hit = self.cache.get(text)
        if hit is not None:
            return hit
        if self.model is not None:
            return self._synth_lucy(text)
        return self._synth_say(text)

    # -- 排队
    def say(self, text, kind):
        """kind：ack 应答（立刻，盖掉别的）/ progress 进度（可丢）/ answer 回答 / ask 要批准 / info 系统消息。"""
        if self.muted and kind != "ask":
            return None
        if not text:
            return None
        job = Job(kind, text)
        with self.cv:
            if kind == "ack":
                self._cancel_locked("ack")
            elif kind in ("answer", "ask", "info"):
                self._drop_kind_locked("progress")
            elif kind == "progress":
                self.queue = [j for j in self.queue if j.kind != "progress"]      # 进度只留最新一句
                if self.cur is not None and self.cur.kind not in ("progress", "earcon"):
                    return None                                                 # 正在念回答/问批准：进度不插队
            self.queue.append(job)
            self.cv.notify_all()
        return job

    def earcon(self, name):
        job = Job("earcon", name, pcm=self.earcons[name])
        with self.cv:
            self.queue.insert(0, job)
            self.cv.notify_all()
        return job

    def cancel(self, why=""):
        with self.cv:
            self._cancel_locked(why)

    def _cancel_locked(self, why):
        busy = self.cur is not None or self.queue
        self.gen += 1
        for j in ([self.cur] if self.cur else []) + self.queue:
            j.cancelled = True
        self.queue = []
        if self.cur is not None:
            self._finish_locked(self.cur)
        self.cur = None
        self.chunks.clear()
        self.audio.stop()
        if busy:
            log("speech_cancel", why=why)
        self.cv.notify_all()

    def _drop_kind_locked(self, kind):
        self.queue = [j for j in self.queue if j.kind != kind]
        if self.cur is not None and self.cur.kind == kind:
            self.gen += 1
            self.cur.cancelled = True
            self._finish_locked(self.cur)
            self.cur = None
            self.chunks.clear()
            self.audio.stop()
            log("speech_cancel", why="superseded")
            self.cv.notify_all()

    def speaking(self):
        with self.lock:
            return self.cur is not None or bool(self.queue)

    def spoke_during(self, t0, t1):
        """t0–t1 之间她在出声没有（加 0.3 秒余量），以及那段时间念的字。"""
        texts, hit = [], False
        with self.lock:
            for (a, b, txt) in self.spoken:
                b = b if b is not None else time.time() + 5
                if a - 0.3 <= t1 and t0 <= b + 0.3:
                    hit = True
                    texts.append(txt)
        return hit, "".join(texts)

    # -- 念
    def _worker(self):
        while True:
            with self.cv:
                while not self.queue:
                    self.cv.wait()
                job = self.queue.pop(0)
                self.cur = job
                gen = self.gen
            job.started = time.time()
            if job.kind != "earcon":
                self.ui.p("🔊", "%s：%s" % ("露西" if self.model else SYS_VOICE, job.text), "lucy")
            items = [job.pcm] if job.pcm is not None else job.sents
            for item in items:
                if job.cancelled or gen != self.gen:
                    break
                t0 = time.perf_counter()
                try:
                    pcm = item if isinstance(item, (bytes, bytearray)) else self.synth(item)
                except Exception as e:  # noqa: BLE001
                    log("synth_failed", err=type(e).__name__)
                    continue
                with self.cv:
                    if job.cancelled or gen != self.gen:
                        break
                    cid = self.next_cid
                    self.next_cid += 1
                    job.pending.add(cid)
                    self.chunks[cid] = job
                    txt = item if isinstance(item, str) else ""
                    self.spoken.append([time.time(), None, txt])
                    self.audio.play(cid, pcm)
                if isinstance(item, str):
                    log("synth", ms=int((time.perf_counter() - t0) * 1000), chars=len(item), audio_s=round(len(pcm) / 96000, 2), voice=("lucy" if self.model else "say"))
            with self.cv:
                job.sent_all = True
                if not job.pending and not job.done:
                    self._finish_locked(job)
                # 等这一条念完（或被取消）再念下一条
                while not job.done and not job.cancelled and gen == self.gen:
                    self.cv.wait(timeout=0.5)
                if self.cur is job:
                    self.cur = None

    def on_played(self, cid):
        with self.cv:
            job = self.chunks.pop(cid, None)
            if job is None:
                return
            job.pending.discard(cid)
            for rec in self.spoken:
                if rec[1] is None:
                    rec[1] = time.time()
                    break
            if job.sent_all and not job.pending and not job.done:
                self._finish_locked(job)
            self.cv.notify_all()

    def _finish_locked(self, job):
        if job.done:
            return
        job.done = True
        job.ended = time.time()
        for rec in self.spoken:
            if rec[1] is None:
                rec[1] = job.ended
        self.last_end = job.ended
        try:
            self.on_done(job)
        except Exception:  # noqa: BLE001
            pass


# ---------------------------------------------------------------- Claude Code 会话
class Brain:
    def __init__(self, cwd, on_event, resume=None, model=None, name=None):
        self.cwd, self.on_event, self.resume, self.model = cwd, on_event, resume, model
        self.name = name or ("Lucy Code·" + os.path.basename(os.path.abspath(cwd)))
        self.p = None
        self.wlock = threading.Lock()
        self.session_id = resume
        self.n = 0

    def start(self):
        exe = find_claude()
        # 批准规则和语音规则写成文件再传：Windows 上命令行里带换行和引号容易被拆坏
        tag = "%d-%d" % (os.getpid(), int(time.time()))
        settings_f = os.path.join(RUNDIR, "settings-%s.json" % tag)
        prompt_f = os.path.join(RUNDIR, "voice-prompt-%s.txt" % tag)
        with open(settings_f, "w", encoding="utf-8") as f:
            json.dump({"permissions": {"ask": ASK_RULES}}, f, ensure_ascii=False)
        with open(prompt_f, "w", encoding="utf-8") as f:
            f.write(VOICE_PROMPT)
        self.tmpfiles = [settings_f, prompt_f]
        cmd = [exe, "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
               "--permission-prompt-tool", "stdio", "--permission-mode", "auto",
               "--settings", settings_f, "--append-system-prompt-file", prompt_f,
               "--disallowedTools", "AskUserQuestion", "ScheduleWakeup", "-n", self.name]
        if self.session_id:
            cmd += ["--resume", self.session_id]
        if self.model:
            cmd += ["--model", self.model]
        env = dict(ORIG_ENV)
        # Windows：单开一个进程组，按 Ctrl+C 时不会把 Claude 一起打死（照常走退出流程）
        extra = {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP} if IS_WIN else {"start_new_session": True}
        self.p = subprocess.Popen(cmd, cwd=self.cwd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  env=env, text=True, encoding="utf-8", errors="replace", bufsize=1, **extra)
        threading.Thread(target=self._reader, args=(self.p,), daemon=True).start()
        threading.Thread(target=self._stderr, args=(self.p,), daemon=True).start()
        self._send({"type": "control_request", "request_id": "init", "request": {"subtype": "initialize", "hooks": None}})

    def _reader(self, p):
        for line in p.stdout:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if d.get("type") == "system" and d.get("subtype") == "init":
                self.session_id = d.get("session_id") or self.session_id
            self.on_event(d)
        self.on_event({"type": "_exit", "rc": p.wait()})

    def _stderr(self, p):
        for line in p.stderr:
            log("claude_stderr", chars=len(line))
            with open(os.path.join(LOGDIR, "claude-stderr.log"), "a", encoding="utf-8") as f:
                f.write(line)

    def _send(self, obj):
        with self.wlock:
            try:
                self.p.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
                self.p.stdin.flush()
                return True
            except (OSError, ValueError, AttributeError):
                return False

    def send_user(self, text):
        return self._send({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": text}]}})

    def interrupt(self):
        self.n += 1
        return self._send({"type": "control_request", "request_id": "int-%d" % self.n, "request": {"subtype": "interrupt"}})

    def answer_permission(self, request_id, allow, message="", updated_input=None):
        resp = {"behavior": "allow", "updatedInput": updated_input or {}} if allow else {"behavior": "deny", "message": message or "用户没有批准"}
        return self._send({"type": "control_response", "response": {"subtype": "success", "request_id": request_id, "response": resp}})

    def alive(self):
        return self.p is not None and self.p.poll() is None

    def close(self):
        try:
            self.p.stdin.close()
        except (OSError, AttributeError):
            pass
        try:
            self.p.wait(timeout=8)
        except Exception:  # noqa: BLE001
            try:
                self.p.terminate()
            except OSError:
                pass
        for f in getattr(self, "tmpfiles", []):
            try:
                os.unlink(f)
            except OSError:
                pass


def find_claude():
    """找 claude 命令。Windows 上 npm 装的是 claude.cmd 外壳：能找到里面真正的 claude.exe 就直接用它。"""
    exe = shutil.which("claude", path=ORIG_ENV.get("PATH"))
    if IS_WIN:
        cands = []
        if exe and exe.lower().endswith((".cmd", ".bat", ".ps1")):
            d = os.path.dirname(exe)
            cands.append(os.path.join(d, "node_modules", "@anthropic-ai", "claude-code", "bin", "claude.exe"))
        cands.append(os.path.expanduser(r"~\.local\bin\claude.exe"))
        if not exe or exe.lower().endswith((".cmd", ".bat", ".ps1")):
            for c in cands:
                if os.path.isfile(c):
                    return c
        return exe or cands[-1]
    return exe or os.path.expanduser("~/.local/bin/claude")


# ---------------------------------------------------------------- 对话（只在主线程里改状态）
class Bridge:
    def __init__(self, cwd, ui, audio_factory=None, resume=None, model=None, open_mic=False, aec=True, keyboard=True):
        self.cwd, self.ui, self.open_mic, self.keyboard = cwd, ui, open_mic, keyboard
        self.ev = queue.Queue()
        self.awake_until = 0.0
        self.busy = False
        self.perms = collections.deque()
        self.pending_text = None
        self.last_progress = 0.0
        self.partial = None            # (文字, 截止时刻)
        self.after_interrupt = None    # 打断以后要交的话
        self.stopping = False
        self.restarts = 0
        self.quit_armed = 0.0
        self.turn_t0 = None
        self.audio = (audio_factory or (lambda on_a, on_e: make_audio(on_a, on_e, aec)))(self._on_audio, self._on_audio_event)
        self.mouth = Mouth(self.audio, ui, lambda job: self.ev.put(("spoken", job)))
        self.ears = None
        self.brain = Brain(cwd, lambda d: self.ev.put(("claude", d)), resume=resume, model=model)
        # 接着别的会话时，那个会话的系统提示是当初录下的（不含语音规则）：第一句话前面附上一次
        self.voice_note_pending = bool(resume)

    # -- 线程回调（不直接改状态，投进主循环）
    def _on_audio(self, pcm):
        if self.ears is not None:
            self.ears.feed(pcm)

    def _on_audio_event(self, ev):
        e = ev.get("ev")
        if e == "played":
            self.mouth.on_played(ev.get("id"))
        elif e in ("error", "route", "exit", "mic"):
            self.ev.put(("audio", ev))

    def _on_barge(self):
        self.mouth.cancel("barge")          # 直接停，越快越好
        self.ev.put(("barge", None))

    # -- 启动
    def start(self):
        ui = self.ui
        ui.p("🎙", "打开麦克风……", "dim")
        if not self.audio.start():
            why = getattr(self.audio, "fatal", None) or ("麦克风打不开：Windows 设置 → 隐私和安全性 → 麦克风，打开“允许桌面应用访问麦克风”" if IS_WIN
                                                          else "麦克风没授权或打不开：系统设置 → 隐私与安全性 → 麦克风，打开这个终端程序")
            ui.p("❌", why, "err")
            return False
        info = getattr(self.audio, "info", {}) or {}
        ui.p("🎙", "麦克风好了（%s）" % ("开着回声消除，可以不戴耳机" if info.get("aec") else "没有回声消除：建议戴耳机；她说话时要打断请按 s"), "dim")
        if info.get("mic"):
            ui.p("🎙", "录音：%s · 放音：%s（%s，延迟约 %s 毫秒）" % (info.get("mic"), info.get("speaker"), info.get("api"), info.get("delay_ms")), "dim")
        if IS_WIN:
            def check_sapi():
                try:
                    if not sapi().ensure():
                        ui.p("⚠️", "这台 Windows 没有中文系统语音：露西的声音没好之前念中文会不对。设置 → 时间和语言 → 语音 → 添加语音，装“中文(简体)”", "warn")
                except Exception as e:  # noqa: BLE001
                    log("sapi_failed", err=type(e).__name__)
            threading.Thread(target=check_sapi, daemon=True).start()
        self.ears = Ears(lambda u: self.ev.put(("heard", u)), self._on_barge,
                         lambda: self.mouth.speaking() and bool((getattr(self.audio, "info", {}) or {}).get("aec", True)))
        ui.p("👂", "识别模型好了", "dim")
        self.brain.start()
        ui.p("🤝", "Claude Code 会话已启动（你第一次说话时连上）", "dim")

        def greet():                      # 露西的声音一般几秒内就好（第一次冷启动约 1 分钟）：等一会儿，用她的声音打招呼
            end = time.time() + 8
            while time.time() < end and self.mouth.model is None:
                time.sleep(0.2)
            if self.awake_until == 0.0 and not self.busy:      # 你已经先开口了就不打招呼
                self.mouth.say("开好了，叫我露西就行。", "info")
        threading.Thread(target=greet, daemon=True).start()
        return True

    # -- 主循环
    def run(self):
        while not self.stopping:
            try:
                kind, obj = self.ev.get(timeout=0.1)
            except queue.Empty:
                kind, obj = None, None
            try:
                if kind == "heard":
                    self.on_heard(obj)
                elif kind == "claude":
                    self.on_claude(obj)
                elif kind == "spoken":
                    self.on_spoken(obj)
                elif kind == "barge":
                    self.wake()                       # 你开口打断她，就是在跟她说话：接下来这句不用再叫名字
                    self.ui.p("✋", "（你开口了，她先停下）", "dim")
                elif kind == "key":
                    self.on_key(obj)
                elif kind == "typed":
                    self.on_text(obj, typed=True)
                elif kind == "audio":
                    self.on_audio_event(obj)
                self.on_tick()
            except Exception as e:  # noqa: BLE001
                log("loop_error", err=type(e).__name__)
                self.ui.p("❌", "语音桥内部出错：%s: %s（照常继续）" % (type(e).__name__, e), "err")

    def awake(self, since=None):
        """她在不在听。since＝这句话开口的时刻：开口时她在听（30 秒窗口里、她在说话、在等你批准）就算，
        话长、说到窗口关了才说完也算。说话、等批准的那段时间由 on_tick 记进 awake_until；
        awake_until 只往后延，所以按开口时刻判只会比按现在判多收，不会少收。"""
        t = time.time() if since is None else min(since, time.time())
        return self.open_mic or t < self.awake_until or bool(self.perms) or self.mouth.speaking()

    def wake(self):
        self.awake_until = max(self.awake_until, time.time() + CFG["awake_s"])

    # -- 听到一句
    def on_heard(self, u):
        raw = u["text"]
        if not raw:
            return
        woke = st.woke_by_text(raw, u["kws"])
        overlapped, said = self.mouth.spoke_during(u["t_start"], u["t_end"])
        if overlapped and not woke:
            aec = bool((getattr(self.audio, "info", {}) or {}).get("aec"))
            if not aec or st.echo_like(raw, said) or u.get("rms", 1e9) < CFG["barge_rms"] * 0.6:
                log("echo_dropped", chars=len(raw), rms=int(u.get("rms", 0)), aec=int(aec))
                return
        if not woke and not self.awake():
            if not self.awake(since=u["t_start"]):
                log("not_for_me", chars=len(raw), late_s=round(u["t_start"] - self.awake_until, 1) if self.awake_until else "never")
                return
            # 开口时她还在听、识别完窗口已经关了（话长）：照样收。以前在这里整段被当成不是对她说的
            log("awake_by_start", over_s=round(time.time() - self.awake_until, 1), audio_s=round(u["t_end"] - u["t_start"], 1))
        text = st.clean_spoken(st.strip_wake(raw) if woke else raw)
        if self.partial and time.time() <= self.partial[1] + 0.5:
            text = st.merge_prev(self.partial[0], text)
        self.partial = None
        if not text:
            if woke:
                self.wake()
                self.mouth.say("我在。", "ack")
            return
        self.wake()
        if self.perms:
            return self.on_approval_speech(text, u)
        if st.incomplete(text):
            self.partial = (text, time.time() + CFG["partial_wait_s"])
            self.ui.p("…", "%s（接着说）" % text, "you")
            return
        self.on_text(text, typed=False)

    def on_text(self, text, typed):
        text = text.strip()
        if not text:
            return
        if self.perms and typed:
            return self.on_approval_speech(text, {"t_start": time.time() + 99})
        self.ui.p("🗣" if not typed else "⌨️", "你：" + text, "you")
        if st.is_hush(text):
            self.mouth.cancel("hush")
            return
        if st.is_stop(text):
            self.mouth.cancel("stop")
            if self.busy:
                self.brain.interrupt()
                self.ui.p("✋", "让 Claude 停下", "warn")
                self.mouth.say("好，停了。", "ack")
            return
        if self.busy and st.is_correction(text):
            self.after_interrupt = text
            self.brain.interrupt()
            self.mouth.cancel("correction")
            self.ui.p("✋", "先让它停下，再把你这句交过去", "warn")
            return
        self.send(text)

    def send(self, text):
        if not self.brain.alive():
            self.ui.p("❌", "Claude 会话没在运行", "err")
            return
        out = text
        if self.voice_note_pending:
            self.voice_note_pending = False
            out = "（语音桥附注：从这一句起，用户改用 Lucy Code 跟你说话。请照下面的规则回答。）\n" + VOICE_PROMPT + "\n\n" + text
        self.brain.send_user(out)
        self.wake()
        if self.busy:
            self.ui.p("↪", "（插话：它做完手上这一步就会看到）", "dim")
        else:
            self.turn_t0 = time.time()
        self.busy = True
        self.mouth.earcon("sent")
        log("sent", chars=len(text), busy=int(self.busy))

    # -- 批准
    def on_approval_speech(self, text, u):
        perm = self.perms[0]
        ans, _ = st.approval_answer(text)
        self.ui.p("🗣", "你：" + text, "you")
        if ans in ("allow", "unclear") and u["t_start"] < perm.get("ask_end", 1e18) + 0.2:
            # 批准必须在她问完以后才开口说（防止把她自己的声音听成批准）；拒绝不受这个限制
            self.ui.p("…", "（她还没问完你就开口了，批准要等她问完再说一遍）", "warn")
            perm["ask_end"] = 1e18
            j = self.mouth.say("请再说一遍。", "ask")
            perm["ask_job"] = j.id if j else None
            if not j:
                perm["ask_end"] = time.time()
            return
        if ans == "allow":
            self.resolve_perm(True, "")
        elif ans == "deny":
            self.resolve_perm(False, "用户用语音拒绝了这一步。")
        elif ans == "feedback":
            self.resolve_perm(False, "用户没有批准这一步，用户说：“%s”。按用户的意思调整后再继续。" % text)
        else:
            perm["ask_end"] = 1e18
            j = self.mouth.say("请说“可以执行”，或者“不行”。", "ask")
            perm["ask_job"] = j.id if j else None
            if not j:
                perm["ask_end"] = time.time()

    def ask_perm(self, perm):
        tool, inp = perm["tool"], perm["input"]
        self.ui.p("⚠️", "要你批准：" + st.tool_line(tool, inp), "warn")
        if perm.get("reason"):
            self.ui.p("  ", "（%s）" % perm["reason"], "warn")
        self.ui.p("  ", "说“可以执行”或按 y 批准；说“不行”或按 n 拒绝；说别的话＝不批准，并把你的话转给 Claude", "warn")
        j = self.mouth.say("要你批准：%s。批准吗？" % st.ask_phrase(tool, inp), "ask")
        self.mouth.earcon("ask")
        perm["ask_job"] = j.id if j else None
        perm["ask_end"] = 1e18 if j else time.time()
        perm["asked"] = time.time()
        perm["reminded"] = False

    def resolve_perm(self, allow, message):
        perm = self.perms.popleft()
        self.brain.answer_permission(perm["id"], allow, message, perm["input"])
        self.ui.p("✅" if allow else "🚫", ("已批准：" if allow else "没批准：") + st.tool_line(perm["tool"], perm["input"]), "ok" if allow else "warn")
        log("perm", allow=int(allow), tool=perm["tool"])
        self.mouth.cancel("perm_answered")
        if allow:
            self.mouth.earcon("sent")
        self.wake()
        if self.perms:
            self.ask_perm(self.perms[0])

    # -- 她说完一句
    def on_spoken(self, job):
        if job.kind in ("ack", "answer", "ask", "progress", "info") and not job.cancelled:
            self.wake()
        for perm in self.perms:
            if perm.get("ask_job") == job.id:
                perm["ask_end"] = job.ended or time.time()

    # -- Claude 那边
    def on_claude(self, d):
        t = d.get("type")
        if t == "system":
            sub = d.get("subtype")
            if sub == "init":
                self.ui.p("🤝", "接上 Claude Code 了：%s · %s · 会话 %s" % (d.get("model"), d.get("cwd"), d.get("session_id")), "ok")
            elif sub == "compact_boundary":
                self.ui.p("ℹ️", "（上下文自动压缩了一次）", "dim")
            return
        if t in ("assistant", "user") and d.get("parent_tool_use_id"):
            return
        if t == "assistant":
            msg = d.get("message") or {}
            for b in msg.get("content") or []:
                bt = b.get("type")
                if bt == "text" and (b.get("text") or "").strip():
                    self.ui.p("🤖", b["text"].strip())
                    self.pending_text = b["text"]
                elif bt == "tool_use":
                    self.ui.p("🔧", st.tool_line(b.get("name") or "", b.get("input")), "tool")
                    if self.pending_text:
                        self.progress(self.pending_text)
                    self.pending_text = None
            return
        if t == "user":
            content = (d.get("message") or {}).get("content")
            if isinstance(content, list):
                for b in content:
                    if isinstance(b, dict) and b.get("type") == "tool_result" and b.get("is_error"):
                        c = b.get("content")
                        c = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                        self.ui.p("  ↳", "没成：" + c[:200].replace("\n", " "), "dim")
            return
        if t == "control_request":
            r = d.get("request") or {}
            if r.get("subtype") == "can_use_tool":
                perm = {"id": d.get("request_id"), "tool": r.get("tool_name") or "", "input": r.get("input") or {},
                        "reason": r.get("decision_reason") if r.get("decision_reason_type") != "rule" else "这一类操作在“一律要你批准”的名单里"}
                self.perms.append(perm)
                if len(self.perms) == 1:
                    self.ask_perm(perm)
            return
        if t == "control_cancel_request":
            rid = d.get("request_id")
            if self.perms and any(p["id"] == rid for p in self.perms):
                head = self.perms[0]["id"] == rid
                self.perms = collections.deque(p for p in self.perms if p["id"] != rid)
                self.ui.p("  ", "（这个批准请求 Claude 那边撤回了）", "dim")
                if head:
                    self.mouth.cancel("perm_withdrawn")
                    if self.perms:
                        self.ask_perm(self.perms[0])
            return
        if t == "result":
            self.pending_text = None
            if not d.get("queued_turn_count"):
                self.busy = False
            if self.perms:
                self.perms.clear()
                self.mouth.cancel("perm_moot")
                self.ui.p("  ", "（这一轮结束了，没答的批准请求作废）", "dim")
            dur = d.get("duration_ms")
            sub = d.get("subtype")
            if sub == "success" and not d.get("is_error"):
                final = d.get("result") or ""
                s = st.speakable(final, CFG["answer_chars"])
                self.ui.p("──", "完成（%s）" % ("%.0f 秒" % (dur / 1000) if dur else ""), "dim")
                if s:
                    self.mouth.say(s, "answer")
            elif sub == "error_during_execution":
                errs = [e for e in (d.get("errors") or []) if e and not str(e).startswith("[ede_diagnostic]")]
                self.ui.p("✋", "已停下" + ("：" + "；".join(map(str, errs))[:200] if errs else ""), "warn")
                if self.after_interrupt:
                    text, self.after_interrupt = self.after_interrupt, None
                    self.send(text)
            else:
                why = (d.get("result") or "") or ", ".join(d.get("errors") or []) or sub
                self.ui.p("❌", "Claude 出错：%s" % str(why)[:300], "err")
                self.mouth.say("出错了，详情在屏幕上。", "info")
            log("turn_end", sub=sub, ms=dur or 0)
            return
        if t == "_exit":
            self.busy = False
            self.perms.clear()
            if self.stopping:
                return
            self.ui.p("❌", "Claude 会话退出了（返回码 %s）" % d.get("rc"), "err")
            if self.restarts < 2 and self.brain.session_id:
                self.restarts += 1
                self.ui.p("🔁", "接着这个会话重新连上……", "warn")
                self.brain = Brain(self.cwd, lambda e: self.ev.put(("claude", e)), resume=self.brain.session_id, model=self.brain.model)
                self.brain.start()
            else:
                self.mouth.say("Claude 那边断了，详情在屏幕上。", "info")

    def progress(self, text):
        s = st.first_sentence(text, 60)
        now = time.time()
        if not s or now - self.last_progress < CFG["progress_gap_s"]:
            return
        self.last_progress = now
        self.mouth.say(s, "progress")

    # -- 定时
    def on_tick(self):
        now = time.time()
        if self.perms or self.mouth.speaking():
            # 她在说话、在等你批准时也算在听：记成时刻。这时开口的话，说到一半这状态没了（撤回批准、按 s 让她闭嘴）也照样收
            self.awake_until = max(self.awake_until, now)
        if self.partial and now > self.partial[1]:
            text, self.partial = self.partial[0], None
            if self.perms:
                return
            self.on_text(text, typed=False)
        if self.perms:
            p = self.perms[0]
            if not p.get("reminded") and now - p.get("asked", now) > CFG["perm_remind_s"]:
                p["reminded"] = True
                j = self.mouth.say("还在等你批准。", "ask")
                self.mouth.earcon("ask")
                p["ask_job"], p["ask_end"] = (j.id if j else None), (1e18 if j else now)

    def on_audio_event(self, ev):
        e = ev.get("ev")
        if e == "error":
            self.ui.p("⚠️", "声音：%s" % ev.get("msg"), "warn")
        elif e == "route":
            self.ui.p("🎧", "换了声音设备，录音已重新接上（回声消除：%s）" % ("开" if ev.get("aec") else "关"), "dim")
        elif e == "exit" and not self.stopping:
            self.ui.p("❌", "录音放音小程序退出了，语音桥听不到也说不出了；请按 q 退出后重开", "err")

    # -- 键盘
    def on_key(self, k):
        if k == " ":
            self.wake()
            self.ui.p("👂", "在听（%d 秒内不用叫露西）" % CFG["awake_s"], "dim")
        elif k in ("y", "Y") and self.perms:
            self.resolve_perm(True, "")
        elif k in ("n", "N") and self.perms:
            self.resolve_perm(False, "用户按键拒绝了这一步。")
        elif k in ("s", "\x1b"):
            self.mouth.cancel("key")
        elif k == "i":
            if self.busy:
                self.brain.interrupt()
                self.ui.p("✋", "让 Claude 停下", "warn")
        elif k == "m":
            self.ears.muted = not self.ears.muted
            self.ui.p("🎙", "麦克风已静音（按 m 恢复）" if self.ears.muted else "麦克风恢复了", "warn" if self.ears.muted else "ok")
        elif k == "v":
            self.mouth.muted = not self.mouth.muted
            if self.mouth.muted:
                self.mouth.cancel("mute")
            self.ui.p("🔇" if self.mouth.muted else "🔊", "露西不出声了（批准还会问；按 v 恢复）" if self.mouth.muted else "露西恢复出声", "dim")
        elif k == "o":
            self.open_mic = not self.open_mic
            self.ui.p("👂", "免唤醒：开（听到的每句话都交给 Claude，旁边有人说话时别开）" if self.open_mic else "免唤醒：关（要先叫“露西”）", "warn")
        elif k == "q":
            if time.time() - self.quit_armed < 3:
                self.stopping = True
            else:
                self.quit_armed = time.time()
                self.ui.p("❓", "再按一次 q 退出", "warn")
        elif k in ("h", "?"):
            self.help()

    def help(self):
        for line in HELP.strip().splitlines():
            self.ui.p("  ", line, "dim")

    def shutdown(self):
        self.stopping = True
        if self.busy:
            self.brain.interrupt()
            time.sleep(0.5)
        self.mouth.cancel("quit")
        self.brain.close()
        self.audio.close()


HELP = """
叫“露西”或“你好露西”开始说；她说完 30 秒内接着说不用再叫。也可以按空格代替叫名字。
说“停”让 Claude 停下；说“别念了”只让她闭嘴；以“先别、不对、算了”开头的话会先让 Claude 停下再交过去。
要你批准时：说“可以执行”或按 y；说“不行”或按 n；说别的话＝不批准，并把你的话转给 Claude。
按键：空格 在听 · t 打字 · s 别念了 · i 让 Claude 停下 · m 麦克风静音 · v 露西静音 · o 免唤醒开关 · h 帮助 · q 两次退出
"""


# ---------------------------------------------------------------- 终端按键
def keyboard_loop(bridge, ui):
    import select
    import termios
    import tty
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    tty.setcbreak(fd)
    try:
        while not bridge.stopping:
            r, _, _ = select.select([fd], [], [], 0.2)
            if not r:
                continue
            ch = os.read(fd, 1).decode("utf-8", "ignore")
            if ch == "\x1b":
                r2, _, _ = select.select([fd], [], [], 0.03)
                if r2:
                    os.read(fd, 16)            # 方向键之类，丢掉
                    continue
            if ch == "t":
                termios.tcsetattr(fd, termios.TCSADRAIN, old)
                with ui.lock:
                    ui.typing = True
                    sys.stdout.write("\r\033[K" + C["you"] + "⌨️  打字（回车交给 Claude，空行取消）：" + C["end"])
                    sys.stdout.flush()
                try:
                    line = sys.stdin.readline()
                finally:
                    ui.typing = False
                    ui.flush_held()
                    tty.setcbreak(fd)
                if line.strip():
                    bridge.ev.put(("typed", line.strip()))
                continue
            if ch:
                bridge.ev.put(("key", ch))
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def keyboard_loop_win(bridge, ui):
    import msvcrt
    while not bridge.stopping:
        if not msvcrt.kbhit():
            time.sleep(0.05)
            continue
        ch = msvcrt.getwch()
        if ch in ("\x00", "\xe0"):          # 方向键、功能键：后面还跟一个字，丢掉
            msvcrt.getwch()
            continue
        if ch == "t":
            with ui.lock:
                ui.typing = True
                sys.stdout.write("\r\033[K" + C["you"] + "⌨️  打字（回车交给 Claude，空行取消）：" + C["end"])
                sys.stdout.flush()
            try:
                line = sys.stdin.readline()
            finally:
                ui.typing = False
                ui.flush_held()
            if line.strip():
                bridge.ev.put(("typed", line.strip()))
            continue
        if ch:
            bridge.ev.put(("key", ch))


def win_console_setup():
    """让 Windows 控制台认颜色控制符、按 UTF-8 输出。"""
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.GetStdHandle(-11)
        mode = ctypes.c_uint32()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)        # ENABLE_VIRTUAL_TERMINAL_PROCESSING
    except Exception:  # noqa: BLE001
        pass
    for f in (sys.stdout, sys.stderr):
        try:
            f.reconfigure(encoding="utf-8", errors="replace")
        except Exception:  # noqa: BLE001
            pass


def mac_muted():
    if not IS_MAC:
        return False
    try:
        out = subprocess.run(["/usr/bin/osascript", "-e", "output muted of (get volume settings)"], capture_output=True, text=True, timeout=5).stdout.strip()
        return out == "true"
    except Exception:  # noqa: BLE001
        return False


def main():
    ap = argparse.ArgumentParser(description="Lucy Code：用嘴跟 Claude Code 一起改工程代码")
    ap.add_argument("project", nargs="?", default=os.getcwd(), help="项目目录（默认当前目录）")
    ap.add_argument("--resume", help="接着某个会话（会话号）")
    ap.add_argument("--model", help="模型（默认跟你的设置一样）")
    ap.add_argument("--open-mic", action="store_true", help="免唤醒：听到的每句话都交给 Claude（旁边有人说话时别用）")
    ap.add_argument("--no-aec", action="store_true", help="不开回声消除（戴耳机时可以用）")
    a = ap.parse_args()
    cwd = os.path.abspath(os.path.expanduser(a.project))
    if not os.path.isdir(cwd):
        print("项目目录不存在：%s" % cwd)
        return 2
    os.makedirs(RUNDIR, exist_ok=True)
    # 库自己往标准错误打的字（模型加载提示等）进记录文件，不弄乱屏幕
    if IS_WIN:
        win_console_setup()
    errlog = open(os.path.join(LOGDIR, "stderr.log"), "a", encoding="utf-8")
    saved_err = os.dup(2)
    os.dup2(errlog.fileno(), 2)
    ui = UI()
    sys.stdout.write("\033]0;Lucy Code · %s\007" % os.path.basename(cwd))
    ui.p("🌸", C["bold"] + "Lucy Code" + C["end"] + " · 项目：" + cwd)
    if mac_muted():
        ui.p("⚠️", "这台 Mac 现在是静音的：你听不到露西说话（屏幕上照样有字）。要听就把音量打开。", "warn")
    import signal

    def _term(signum, frame):            # 关终端窗口、kill：照样走正常退出（停 Claude、关录音、打出会话号）
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, _term)
    for name in ("SIGHUP", "SIGBREAK"):            # SIGHUP：Mac 关终端窗口；SIGBREAK：Windows 关控制台窗口、Ctrl+Break
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), _term)
    bridge = Bridge(cwd, ui, resume=a.resume, model=a.model, open_mic=a.open_mic, aec=not a.no_aec)
    if not bridge.start():
        os.dup2(saved_err, 2)
        return 1
    bridge.help()
    saved_tty = None
    if sys.stdin.isatty():
        if IS_WIN:
            threading.Thread(target=keyboard_loop_win, args=(bridge, ui), daemon=True).start()
        else:
            import termios
            saved_tty = termios.tcgetattr(sys.stdin.fileno())
            threading.Thread(target=keyboard_loop, args=(bridge, ui), daemon=True).start()
    try:
        bridge.run()
    except KeyboardInterrupt:
        pass
    finally:
        ui.p("👋", "正在退出……", "dim")
        bridge.shutdown()
        if saved_tty is not None:
            import termios
            termios.tcsetattr(sys.stdin.fileno(), termios.TCSADRAIN, saved_tty)
        sid = bridge.brain.session_id
        if sid:
            ui.p("📌", "这次的会话号：%s（在这个目录里用 claude --resume %s 可以打字接着看；先退出语音桥再开）" % (sid, sid))
            ui.p("📌", "下次语音接着聊：lucy-code --resume %s" % sid)
        os.dup2(saved_err, 2)
    return 0


if __name__ == "__main__":
    sys.exit(main())
