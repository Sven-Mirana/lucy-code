"""冒烟测试（不出声、不用麦克风、不连 Claude）：Mac 和 Windows 都能跑，装完以后跑一遍。

  1. 程序文件都能导入
  2. 耳朵：把一段“露西，帮我跑一遍测试”按真实速度喂进去，要认出唤醒词和文字
  3. 回声消除：模拟扬声器回声，处理后回声要压低 20 分贝以上、你的说话声不能被吃掉
  4. Windows：找得到 claude、系统语音能合成（没有中文语音只提醒，不算失败）
  5. 有露西的声音模型时（--voice）：合成一句，再用识别模型回听

用法：<voice-assets 的 python> -I -B tests/smoke.py [--voice]
"""
import os
import sys
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
import bridge as B  # noqa: E402

fails = []


def check(name, ok, detail=""):
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, ("（%s）" % detail) if detail else ""), flush=True)
    if not ok:
        fails.append(name)


def ears_test():
    import numpy as np
    heard = []
    ears = B.Ears(heard.append, lambda: None, lambda: False)
    with wave.open(os.path.join(HERE, "fixtures", "wake-16k.wav"), "rb") as w:
        pcm = w.readframes(w.getnframes())
    sil = b"\0\0" * 16000
    data = sil + pcm + sil * 2
    for i in range(0, len(data), 1024):
        ears.feed(data[i:i + 1024])
        time.sleep(1024 / 32000.0 / 4)          # 4 倍速
    end = time.time() + 20
    while time.time() < end and not heard:
        time.sleep(0.1)
    u = heard[0] if heard else {}
    check("耳朵：听到一句", bool(heard))
    check("耳朵：算作叫了露西", B.st.woke_by_text(u.get("text") or "", bool(u.get("kws"))))
    check("耳朵：认出文字", "测试" in (u.get("text") or ""), u.get("text", ""))
    del np


def aec_test():
    import numpy as np
    from livekit import rtc
    rng = np.random.default_rng(0)
    n = 48000 * 8
    t = np.arange(n) / 48000
    far = (np.sin(2 * np.pi * 300 * t) * np.sin(2 * np.pi * 0.7 * t) * 6000 + rng.normal(0, 1500, n)).astype(np.int16)
    d = int(0.06 * 48000)
    mic = np.concatenate([np.zeros(d), far[:-d] * 0.4]) + rng.normal(0, 20, n)
    near = np.zeros(n)
    near[-48000 * 2:] = np.sin(2 * np.pi * 180 * t[:48000 * 2]) * 3000
    mic = np.clip(mic + near, -32768, 32767).astype(np.int16)
    apm = rtc.AudioProcessingModule(echo_cancellation=True, noise_suppression=True, high_pass_filter=True)
    out = []
    for i in range(0, n - 480 + 1, 480):
        apm.process_reverse_stream(rtc.AudioFrame(far[i:i + 480].tobytes(), 48000, 1, 480))
        f = rtc.AudioFrame(mic[i:i + 480].tobytes(), 48000, 1, 480)
        apm.set_stream_delay_ms(60)
        apm.process_stream(f)
        out.append(np.frombuffer(bytes(f.data), dtype=np.int16))
    out = np.concatenate(out).astype(float)

    def rms(a):
        return float(np.sqrt(np.mean(a.astype(float) ** 2)))
    a, b = 48000 * 3, 48000 * 6
    erle = 20 * np.log10(rms(mic[a:b]) / max(rms(out[a:b]), 1.0))
    check("回声消除：回声压低 20 dB 以上", erle >= 20, "%.1f dB" % erle)
    keep = rms(out[-48000 * 2 + 4800:]) / rms(mic[-48000 * 2 + 4800:])
    check("回声消除：你的说话声还在", keep > 0.5, "保留 %.0f%%" % (keep * 100))


def audio_open_test():
    """有声卡就真开 2 秒（只放静音）；CI 机器没有声卡，打不开只提醒。"""
    from audio_sd import AudioSD
    got = [0]
    a = AudioSD(lambda b: got.__setitem__(0, got[0] + len(b)), lambda e: None)
    if not a.start():
        print("NOTE 声卡打不开（%s）；没有麦克风的机器上正常" % a.fatal)
        return
    time.sleep(2)
    a.close()
    check("录音放音：能开、能收到声音数据", got[0] > 16000, "%s，%d 字节" % (a.info.get("api"), got[0]))


def win_test():
    exe = B.find_claude()
    print("NOTE claude：%s" % exe)
    try:
        v = B.sapi().ensure()
        path = os.path.join(B.RUNDIR, "smoke-sapi.wav")
        B.sapi().to_wav("你好" if v else "hello", path)
        with wave.open(path, "rb") as w:
            n, sr = w.getnframes(), w.getframerate()
        os.unlink(path)
        check("Windows 系统语音能合成", n > 0 and sr == 48000, "声音：%s" % (v or "没有中文语音，只有英文"))
        if not v:
            print("NOTE 这台 Windows 没有中文系统语音：设置 → 时间和语言 → 语音 → 添加语音 → 中文(简体)")
    except Exception as e:  # noqa: BLE001
        check("Windows 系统语音能合成", False, "%s: %s" % (type(e).__name__, e))


def voice_test():
    import numpy as np
    import soxr
    os.environ.setdefault("HF_HUB_OFFLINE", "1")
    t0 = time.perf_counter()
    try:
        eng = B.load_voice_engine(None)
    except B.NoVoice as e:
        print("NOTE 露西的声音：%s" % e)
        return
    load_s = time.perf_counter() - t0
    m = B.Mouth.__new__(B.Mouth)
    m.synth_lock, m.model, m.ref = threading.Lock(), eng, os.path.join(B.ASSETS, "reference.wav")
    t1 = time.perf_counter()
    m._synth_lucy("我在。")
    t2 = time.perf_counter()
    pcm = m._synth_lucy("好，我先跑一遍测试。")
    t3 = time.perf_counter()
    x = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
    y = soxr.resample(x, 48000, 16000)
    a = os.path.join(B.ASSETS, "models/asr")
    import sherpa_onnx
    r = sherpa_onnx.OfflineRecognizer.from_sense_voice(model=os.path.join(a, "model.int8.onnx"), tokens=os.path.join(a, "tokens.txt"), use_itn=True)
    s = r.create_stream()
    s.accept_waveform(16000, y)
    r.decode_stream(s)
    check("露西的声音（%s）：合成后回听认得出" % eng.name, "测试" in s.result.text,
          "加载 %.0f 秒、预热 %.0f 秒、一句 %.1f 秒出 %.1f 秒声音；回听：%s" % (load_s, t2 - t1, t3 - t2, len(x) / 48000, s.result.text))


def main():
    print("平台：%s，Python %s" % (sys.platform, sys.version.split()[0]))
    check("程序文件能导入", True)
    ears_test()
    try:
        import livekit.rtc  # noqa: F401
        import sounddevice  # noqa: F401
    except ImportError:
        print("NOTE 没装 livekit/sounddevice：这台机器用 lucy-audio 小程序录音放音（Mac），跳过 WebRTC 回声消除和声卡测试")
    else:
        aec_test()
        audio_open_test()
    if B.IS_WIN:
        win_test()
    if "--voice" in sys.argv:
        voice_test()
    print("SMOKE=%s fails=%d" % ("OK" if not fails else "FAIL", len(fails)))
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
