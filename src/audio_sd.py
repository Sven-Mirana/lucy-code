"""录音放音（Windows 用；Mac 也能跑，供测试）：PortAudio（sounddevice）+ WebRTC 回声消除（livekit 的 AudioProcessingModule）。

跟 Mac 上的 lucy-audio 小程序对外一样：start() / play(编号, 48k 单声道 int16) / stop() / close()，
录到的声音按 16 kHz 单声道 int16 交给 on_audio，事件（ready / played / stopped / error / exit）交给 on_event。

录音和放音开在同一个全双工流里：每 10 毫秒的回调里，先把这 10 毫秒要放出去的声音交给回声消除当“参考”，
再把麦克风收到的 10 毫秒交给它处理，扬声器里露西自己的声音就从麦克风信号里减掉了。
"""
import collections
import queue
import sys
import threading
import time

SR = 48000
BLOCK = 480                       # 10 毫秒：WebRTC 音频处理要求每块正好 10 毫秒
IS_WIN = sys.platform == "win32"


class AudioSD:
    def __init__(self, on_audio, on_event, aec=True):
        self.on_audio, self.on_event, self.aec_wanted = on_audio, on_event, aec
        self.info = {}
        self.fatal = None
        self.stream = None
        self.apm = None
        self.plock = threading.Lock()
        self.playq = collections.deque()       # [编号, int16 数组, 已放到第几个样本]
        self.gen = 0
        self.inq = queue.Queue()               # 回调线程 → 整理线程：处理过的 48k 录音
        self.doneq = queue.Queue()             # (放完的时刻, 编号, 代数)
        self.closed = False
        self.zero_blocks = 0
        self.seen_blocks = 0
        self.warned_silent = False
        self.out_latency = 0.05

    # ---------------------------------------------------------------- 打开
    def start(self, timeout=12.0):
        try:
            import numpy as np
            import sounddevice as sd
            import soxr
        except Exception as e:  # noqa: BLE001
            self.fatal = "录音放音的库没装好（%s: %s）" % (type(e).__name__, e)
            return False
        self.np, self.sd = np, sd
        self.rs = soxr.ResampleStream(SR, 16000, 1, dtype="int16")
        aec = False
        if self.aec_wanted:
            try:
                from livekit import rtc
                self.rtc = rtc
                self.apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=True, high_pass_filter=True, auto_gain_control=False)
                aec = True
            except Exception as e:  # noqa: BLE001
                self.on_event({"ev": "error", "msg": "回声消除打不开（%s），改用普通录音" % type(e).__name__})
        errs = []
        for extra in self._stream_variants():
            try:
                self.stream = sd.Stream(samplerate=SR, blocksize=BLOCK, channels=1, dtype="int16", latency="low",
                                        callback=self._cb, finished_callback=self._finished, **extra)
                self.stream.start()
                break
            except Exception as e:  # noqa: BLE001
                errs.append("%s: %s" % (type(e).__name__, e))
                self.stream = None
        if self.stream is None:
            self.fatal = "录音放音起不来：" + "；".join(errs[-2:]) if errs else "没有可用的麦克风或扬声器"
            return False
        lat = self.stream.latency
        self.out_latency = float(lat[1])
        self.delay_ms = int(round((float(lat[0]) + float(lat[1])) * 1000))
        threading.Thread(target=self._pump, daemon=True).start()
        threading.Thread(target=self._played_loop, daemon=True).start()
        try:
            dev_in, dev_out = self.stream.device
            name_in = sd.query_devices(dev_in)["name"]
            name_out = sd.query_devices(dev_out)["name"]
            api = sd.query_hostapis(sd.query_devices(dev_in)["hostapi"])["name"]
        except Exception:  # noqa: BLE001
            name_in = name_out = api = "?"
        self.info = {"ev": "ready", "aec": aec, "in_sr": SR, "in_ch": 1, "out_sr": SR, "delay_ms": self.delay_ms,
                     "api": api, "mic": name_in, "speaker": name_out}
        self.on_event(self.info)
        return True

    def _stream_variants(self):
        """Windows：先试 WASAPI（延迟低，回声消除准），让系统自动转采样率；不行再用默认的（MME）。"""
        sd = self.sd
        if IS_WIN:
            try:
                wasapi = next(i for i, h in enumerate(sd.query_hostapis()) if "WASAPI" in h["name"])
                h = sd.query_hostapis(wasapi)
                if h["default_input_device"] >= 0 and h["default_output_device"] >= 0:
                    kw = {}
                    try:
                        kw["extra_settings"] = sd.WasapiSettings(auto_convert=True)
                    except TypeError:
                        pass
                    yield dict(device=(h["default_input_device"], h["default_output_device"]), **kw)
            except StopIteration:
                pass
        yield {}

    # ---------------------------------------------------------------- 声音回调（PortAudio 的线程，不能慢）
    def _cb(self, indata, outdata, frames, tinfo, status):
        np = self.np
        out = outdata[:, 0]
        out[:] = 0
        filled = 0
        now = time.monotonic()
        with self.plock:
            while filled < frames and self.playq:
                item = self.playq[0]
                cid, arr, pos = item
                n = min(frames - filled, len(arr) - pos)
                out[filled:filled + n] = arr[pos:pos + n]
                filled += n
                item[2] = pos + n
                if item[2] >= len(arr):
                    self.playq.popleft()
                    self.doneq.put((now + (filled / SR) + self.out_latency, cid, self.gen))
        mic = indata[:, 0].copy()
        if self.apm is not None and frames == BLOCK:
            try:
                rev = self.rtc.AudioFrame(out.tobytes(), SR, 1, BLOCK)
                self.apm.process_reverse_stream(rev)
                fr = self.rtc.AudioFrame(mic.tobytes(), SR, 1, BLOCK)
                self.apm.set_stream_delay_ms(self.delay_ms)
                self.apm.process_stream(fr)
                mic = np.frombuffer(bytes(fr.data), dtype=np.int16)
            except Exception:  # noqa: BLE001
                pass
        self.inq.put(mic)

    def _finished(self):
        if not self.closed:
            self.on_event({"ev": "exit"})

    # ---------------------------------------------------------------- 整理线程
    def _pump(self):
        np = self.np
        while True:
            x = self.inq.get()
            if x is None:
                break
            self.seen_blocks += 1
            if not x.any():
                self.zero_blocks += 1
            if not self.warned_silent and self.seen_blocks == 300 and self.zero_blocks == 300:    # 头 3 秒一点声音都没有
                self.warned_silent = True
                self.on_event({"ev": "error", "msg": self._silent_hint()})
            y = self.rs.resample_chunk(x)
            if len(y):
                self.on_audio(np.ascontiguousarray(y, dtype=np.int16).tobytes())

    def _silent_hint(self):
        if IS_WIN:
            return "麦克风收到的全是静音：打开 Windows 设置 → 隐私和安全性 → 麦克风，打开“允许桌面应用访问麦克风”，再检查默认录音设备"
        return "麦克风收到的全是静音：检查系统的麦克风权限和默认输入设备"

    def _played_loop(self):
        pending = []
        while not self.closed:
            try:
                pending.append(self.doneq.get(timeout=0.02))
            except queue.Empty:
                pass
            now = time.monotonic()
            keep = []
            for (t, cid, gen) in pending:
                if gen != self.gen:
                    continue
                if t <= now:
                    self.on_event({"ev": "played", "id": cid})
                else:
                    keep.append((t, cid, gen))
            pending = keep

    # ---------------------------------------------------------------- 对外
    def play(self, cid, pcm48):
        arr = self.np.frombuffer(pcm48, dtype="<i2").astype(self.np.int16)
        if not len(arr):
            self.on_event({"ev": "played", "id": cid})
            return
        with self.plock:
            self.playq.append([cid, arr, 0])

    def stop(self):
        with self.plock:
            self.gen += 1
            self.playq.clear()
        self.on_event({"ev": "stopped"})

    def close(self):
        self.closed = True
        try:
            if self.stream is not None:
                self.stream.stop()
                self.stream.close()
        except Exception:  # noqa: BLE001
            pass
        self.inq.put(None)
