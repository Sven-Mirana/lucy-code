"""免唤醒窗口与长句的回归测试（不出声、不用麦克风、不连 Claude）。
用法：<voice-assets 的 python> -I -B tests/test_window.py

背景（2026-12-14 实测）：一段话在“30 秒内不用再叫露西”的窗口里开口、说到窗口关了才说完（约 30 秒）。
以前要等识别完才看窗口，那时窗口已经关了，整段被当成不是对她说的扔掉，后面接着说的几段也跟着被扔。
现在按这句话开口的时刻判窗口。另外，一句话长过约 30 秒时，识别前补前后余量会把开头截掉，也一并测。

  1. 判窗口（假的嘴和 Claude，直接喂识别结果）：开口在窗口里、说完窗口已过的要交；接着说的也交；
     开口时她在说话或在等批准、说到一半这状态没了的也交；
     窗口关了以后才开口、又没叫名字的照旧不交；叫了名字随时交
  2. 补余量：短句前后各补 0.25 秒；长过留存原始声音（约 30 秒）的一句不截开头
  3. 真耳朵（装了识别模型才测）：按真实速度喂一句没叫名字的话，开口 0.4 秒后窗口就关，
     识别完时窗口早关了，照样要交给 Claude
"""
import io
import os
import re
import sys
import tempfile
import time
import wave
from collections import deque

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
import bridge as B  # noqa: E402

TMP = tempfile.mkdtemp(prefix="lucy-window-test-")
B.LOGFILE = os.path.join(TMP, "bridge-test.log")      # 测试的记录不写进平常用的记录文件
B.Mouth._loader = lambda self: None                     # 不加载露西的声音

fails = 0


def check(name, ok, detail=""):
    global fails
    fails += not ok
    print("%s %s%s" % ("PASS" if ok else "FAIL", name, "（%s）" % detail if detail else ""), flush=True)


class FakeAudio:
    def __init__(self, on_audio, on_event):
        self.info = {"aec": True}

    def start(self):
        return True

    def play(self, cid, pcm):
        pass

    def stop(self):
        pass

    def close(self):
        pass


def make_bridge():
    """语音桥的对话部分：嘴不出声（所以她一直不算在说话），Claude 换成记下交过去的话。"""
    br = B.Bridge(TMP, B.UI(out=io.StringIO()), audio_factory=FakeAudio)
    sent = []
    br.brain.alive = lambda: True
    br.brain.send_user = lambda text: sent.append(text) or True
    br.brain.interrupt = lambda: True
    br.mouth.say = lambda text, kind: None
    br.mouth.earcon = lambda name: None
    return br, sent


def heard(text, t_start, t_end, kws=False):
    return {"text": text, "kws": kws, "t_start": t_start, "t_end": t_end, "rms": 2200.0}


def last_log(event):
    try:
        with open(B.LOGFILE, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    hits = [ln for ln in lines if len(ln.split(" ")) > 1 and ln.split(" ")[1] == event]
    return hits[-1] if hits else None


def field(line, key):
    m = re.search(r"\b%s=(\S+)" % key, line or "")
    return m.group(1) if m else None


def window_tests():
    br, sent = make_bridge()
    # 照 12-14 08:22 那次：打断她以后窗口开 30 秒，接着说了约 29 秒，识别完时窗口已经关了 0.7 秒
    now = time.time()
    br.awake_until = now - 0.7
    br.on_heard(heard("把第二节改短一点，再把结尾那句换成更口语的说法。", now - 29.9, now - 0.8))
    check("长句：开口在窗口里、说完窗口已过，照样交给 Claude", len(sent) == 1, sent[-1] if sent else "没交")
    line = last_log("awake_by_start")
    check("长句：记录里写明是按开口时刻算在窗口里", line is not None, line or "没有这条记录")
    # 紧接着的一段（开口＝上一段说完）：上一段交了，窗口从交的时候起再开 30 秒，这段也交
    now = time.time()
    n = len(sent)
    br.on_heard(heard("然后标题也想三个备选。", now - 25.0, now - 0.8))
    check("长句后面接着说的一段也交", len(sent) == n + 1 and sent[-1].startswith("然后标题"), sent[-1] if len(sent) > n else "没交")
    # 窗口在这句话说到一半时关的（开口在窗口里、说完已在窗口外）：要按开口、不能按说完的时刻判
    now = time.time()
    br.awake_until = now - 20.0
    n = len(sent)
    br.on_heard(heard("还有第三节那个例子换成执行案件里的。", now - 29.9, now - 0.8))
    check("窗口在说到一半时关的：按开口时刻判，交", len(sent) == n + 1, sent[-1] if len(sent) > n else "没交")

    # 开口时她在等你批准（30 秒早过了），说到一半 Claude 撤回了这个批准请求（撤回不会顺延窗口）：照样收
    now = time.time()
    br.awake_until = now - 60.0
    br.perms.append({"id": "t-perm", "tool": "Bash", "input": {}})
    br.on_tick()                                  # 主循环每 0.1 秒走一次
    br.perms.clear()
    n = len(sent)
    br.on_heard(heard("那就先把那个文件夹备份一份，再删。", now - 4.0, now - 0.2))
    check("开口时在等批准、说到一半批准请求撤回了：照样交", len(sent) == n + 1, sent[-1] if len(sent) > n else "没交")
    # 开口时她在说话，说到一半按 s 让她闭嘴（按键不会顺延窗口）：照样收
    now = time.time()
    br.awake_until = now - 60.0
    br.mouth.speaking = lambda: True
    br.on_tick()
    br.mouth.speaking = lambda: False
    n = len(sent)
    br.on_heard(heard("我是说第二个文件，不是第一个。", now - 3.0, now - 0.2))
    check("开口时她在说话、说到一半被按键停了：照样交", len(sent) == n + 1, sent[-1] if len(sent) > n else "没交")
    del br.mouth.speaking

    # 窗口关了 5 秒以后才开口、又没叫名字：照旧不交（这条设计没变）
    now = time.time()
    br.awake_until = now - 5.0
    n = len(sent)
    br.on_heard(heard("今天晚上吃什么好呢", now - 3.0, now - 0.8))
    check("窗口关了以后才开口、没叫名字：不交", len(sent) == n, sent[-1] if len(sent) > n else "")
    line = last_log("not_for_me")
    late = field(line, "late_s")
    check("不交时记下开口比窗口关晚了几秒", late is not None and 1.5 <= float(late) <= 2.5, line or "没有这条记录")
    # 叫了名字：窗口关着也交
    br.on_heard(heard("露西，帮我看看测试结果。", now - 3.0, now - 0.8))
    check("叫了名字：窗口关着也交", len(sent) == n + 1 and sent[-1].startswith("帮我看看测试结果"), sent[-1] if len(sent) > n else "没交")

    # awake() 不带参数还是按现在算；带开口时刻时按开口时刻算
    now = time.time()
    br.awake_until = now + 5
    check("窗口开着：awake()", br.awake())
    br.awake_until = now - 1
    check("窗口关了：awake() 为假", not br.awake())
    check("开口时窗口还开着：awake(since=开口时刻)", br.awake(since=now - 3))
    check("开口时窗口已经关了：awake(since=开口时刻) 为假", not br.awake(since=now - 0.5))


def padded_tests():
    import numpy as np
    e = B.Ears.__new__(B.Ears)                  # 不加载模型，只测补余量
    e.np = np
    e.hist = deque(maxlen=940)                  # 和 Ears 里一样：约 30 秒原始声音
    e.fed = 0
    total = 40 * 16000
    audio = np.arange(total, dtype=np.float32)  # 每个样本的值就是它的序号，方便核对取到的是哪一段
    for i in range(0, total, 512):
        e.hist.append((e.fed, audio[i:i + 512]))
        e.fed += 512
    start, n = 39 * 16000, int(0.3 * 16000)
    x = e._padded(start, n, audio[start:start + n])
    check("补余量：短句前后各补 0.25 秒", len(x) == n + 8000 and x[0] == start - 4000 and x[-1] == start + n + 4000 - 1,
          "取到 %.2f 秒" % (len(x) / 16000))
    start, n = 3 * 16000, 35 * 16000
    x = e._padded(start, n, audio[start:start + n])
    check("补余量：35 秒的一句不截开头", len(x) >= n and x[0] <= start and x[-1] >= start + n - 1,
          "取到 %.2f 秒，从第 %.2f 秒起" % (len(x) / 16000, (x[0] / 16000) if len(x) else -1))


def real_ears_test():
    if not os.path.isfile(os.path.join(B.ASSETS, "models", "asr", "model.int8.onnx")):
        print("NOTE 没有识别模型（没装 voice-assets）：跳过真耳朵那几项", flush=True)
        return
    import numpy as np
    with wave.open(os.path.join(HERE, "fixtures", "wake-16k.wav"), "rb") as w:
        x = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2")
    # 夹具是露西念的“露西，帮我跑一遍测试”：去掉“露西，”，只留“帮我跑一遍测试”（不叫名字）
    fr = 320
    rms = np.array([np.sqrt(np.mean(x[i:i + fr].astype(np.float64) ** 2)) for i in range(0, len(x) - fr + 1, fr)])
    loud = rms > 200
    k = int(np.argmax(loud))                    # 第一段声音（“露西”）
    while k < len(loud) and loud[k]:
        k += 1
    q0 = k
    while k < len(loud) and not loud[k]:        # 后面那段停顿
        k += 1
    if k - q0 < 10 or k >= len(loud):
        check("真耳朵：夹具里“露西”后面有停顿", False, "停顿 %d 帧" % (k - q0))
        return
    y = x[(k - 5) * fr:]                        # 从停顿末尾前 0.1 秒切开
    yl = loud[k - 5:]
    onset_s = int(np.argmax(yl)) * fr / 16000.0
    offset_s = (len(yl) - int(np.argmax(yl[::-1]))) * fr / 16000.0

    br, sent = make_bridge()
    got = []
    ears = B.Ears(got.append, lambda: None, lambda: False)
    sil = np.zeros(16000, dtype="<i2")
    data = np.concatenate([sil, y, sil, sil[:8000]]).tobytes()
    step = 1024                                 # 512 个样本（32 毫秒）一块，按真实速度喂，不累积误差
    t0 = time.time() + 0.1
    on_t, off_t = t0 + 1.0 + onset_s, t0 + 1.0 + offset_s
    br.awake_until = on_t + 0.4                 # 开口 0.4 秒后窗口就关了
    for i in range(0, len(data), step):
        d = t0 + (i + step) / 32000.0 - time.time()
        if d > 0:
            time.sleep(d)
        ears.feed(data[i:i + step])
    end = time.time() + 20
    while time.time() < end and not got:
        time.sleep(0.05)
    t_rec = time.time()
    if not got:
        check("真耳朵：听到一句", False)
        return
    v = got[0]
    check("真耳朵：这句没叫名字（不靠唤醒过关）", not B.st.woke_by_text(v["text"], v["kws"]), v["text"])
    check("真耳朵：开口时刻按录音的时间算（差 0.5 秒以内）", abs(v["t_start"] - on_t) < 0.5, "差 %+.2f 秒" % (v["t_start"] - on_t))
    check("真耳朵：说完时刻按录音的时间算（差 0.8 秒以内；断句会带上轻声的字尾）", abs(v["t_end"] - off_t) < 0.8, "差 %+.2f 秒" % (v["t_end"] - off_t))
    check("真耳朵：识别完时窗口早关了（按识别完的时刻判就会扔）", t_rec > br.awake_until + 0.5,
          "识别完比窗口关晚 %.1f 秒" % (t_rec - br.awake_until))
    br.on_heard(v)
    check("真耳朵：开口在窗口里、说完窗口已过，交给 Claude", len(sent) == 1, sent[-1] if sent else "没交")


def main():
    for fn in (window_tests, padded_tests, real_ears_test):
        try:
            fn()
        except Exception as e:  # noqa: BLE001
            check("%s 跑完" % fn.__name__, False, "%s: %s" % (type(e).__name__, e))
    print("WINDOW=%s fails=%d" % ("OK" if not fails else "FAIL", fails), flush=True)
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
