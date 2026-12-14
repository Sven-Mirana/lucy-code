"""整链模拟测试（不出声、不用麦克风）：
用系统“婷婷”合成你说的话（16 kHz）→ 按真实速度喂进语音桥的耳朵 → 真的 Claude Code 会话（默认 haiku，省钱）→ 露西的回答“放”进假扬声器（只计时）。
用法：<voice-assets 的 python> -I -B tests/sim.py 临时项目目录 [模型]
"""
import os
import subprocess
import sys
import threading
import time
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))
import bridge as B  # noqa: E402

PROJ = os.path.abspath(sys.argv[1])
MODEL = sys.argv[2] if len(sys.argv) > 2 else "haiku"
os.makedirs(PROJ, exist_ok=True)


class FakeAudio:
    def __init__(self, on_audio, on_event):
        self.on_audio, self.on_event = on_audio, on_event
        self.info = {"aec": True}
        self.timers = {}
        self.played = []
        self.lock = threading.Lock()

    def start(self):
        return True

    def play(self, cid, pcm):
        dur = len(pcm) / 96000.0

        def done():
            with self.lock:
                self.timers.pop(cid, None)
            self.played.append((cid, round(dur, 2)))
            self.on_event({"ev": "played", "id": cid})
        t = threading.Timer(dur, done)
        with self.lock:
            self.timers[cid] = t
        t.start()

    def stop(self):
        with self.lock:
            for t in self.timers.values():
                t.cancel()
            self.timers.clear()

    def close(self):
        self.stop()


def speech(text):
    path = os.path.join(B.RUNDIR, "sim-%d.wav" % abs(hash(text)))
    if not os.path.exists(path):
        subprocess.run(["/usr/bin/say", "-v", "Tingting", "-r", "190", "--file-format=WAVE", "--data-format=LEI16@16000", "-o", path, text], check=True)
    with wave.open(path, "rb") as w:
        return w.readframes(w.getnframes())


def feed(br, pcm, pace=1.0):
    """按真实速度喂，对着时刻表喂：每块固定 sleep 会越喂越慢（Mac 上一句 4.8 秒的话慢约 0.9 秒），
    耳朵按到达时刻推算开口时刻，就会比真的晚。真麦克风的声音是按时到的。"""
    step = 1024
    t0 = time.time()
    for k, i in enumerate(range(0, len(pcm), step)):
        br.ears.feed(pcm[i:i + step])
        d = t0 + (k + 1) * step / 32000.0 / pace - time.time()
        if d > 0:
            time.sleep(d)


def silence(br, s):
    feed(br, b"\0\0" * int(16000 * s))


def say(br, text):
    print("\n>>> 你说：%s" % text, flush=True)
    silence(br, 0.3)
    feed(br, speech(text))
    silence(br, 1.3)


def wait_line(ui, pat, timeout, start=0):
    end = time.time() + timeout
    while time.time() < end:
        for i, l in enumerate(ui.lines[start:]):
            if pat in l:
                return start + i
        time.sleep(0.2)
    return None


def wait_quiet(br, timeout=30):
    end = time.time() + timeout
    while time.time() < end and br.mouth.speaking():
        time.sleep(0.1)


class EchoUI(B.UI):
    def p(self, tag, text, color=None):
        super().p(tag, text, color)


def main():
    ui = EchoUI()
    br = B.Bridge(PROJ, ui, audio_factory=lambda a, e: FakeAudio(a, e), model=MODEL)
    assert br.start()
    threading.Thread(target=br.run, daemon=True).start()
    results = {}
    silence(br, 1.0)

    # 1 叫名字
    n0 = len(ui.lines)
    say(br, "你好露西")
    results["1 叫名字有应答"] = wait_line(ui, "我在。", 25, n0) is not None
    wait_quiet(br)

    # 2 让它建文件（自动模式，不用批准）
    n0 = len(ui.lines)
    say(br, "帮我在这个目录新建一个文本文件，文件名用中文，叫你好，内容写一句你好")
    ok = wait_line(ui, "完成", 120, n0) is not None
    results["2 新建文件：会话完成"] = ok
    results["2 新建文件：文件在"] = os.path.exists(os.path.join(PROJ, "你好.txt"))
    wait_line(ui, "🔊", 30, n0)
    wait_quiet(br, 60)

    # 3 删文件：要批准；她问完以后说“可以执行”
    n0 = len(ui.lines)
    say(br, "露西，把刚才建的那个文本文件删掉")
    ask = wait_line(ui, "要你批准", 90, n0)
    results["3 删除：转给你批准"] = ask is not None
    if ask is not None:
        time.sleep(1.0)
        wait_quiet(br, 40)
        say(br, "可以执行")
        results["3 删除：批准生效"] = wait_line(ui, "已批准", 30, ask) is not None
        results["3 删除：会话完成"] = wait_line(ui, "完成", 90, ask) is not None
        results["3 删除：文件没了"] = not os.path.exists(os.path.join(PROJ, "你好.txt"))
    wait_quiet(br, 60)

    # 4 再删一次（建一个新文件再删），这次说“不行，先备份”——不批准并转话
    open(os.path.join(PROJ, "旧草稿.txt"), "w").write("old draft")
    n0 = len(ui.lines)
    say(br, "露西，把名字叫旧草稿的那个文本文件删掉")
    ask = wait_line(ui, "要你批准", 90, n0)
    results["4 第二次删除：转给你批准"] = ask is not None
    if ask is not None:
        time.sleep(1.0)
        wait_quiet(br, 40)
        say(br, "不行，先复制一份备份再说")
        results["4 不批准并转话"] = wait_line(ui, "没批准", 30, ask) is not None
        wait_line(ui, "完成", 120, ask)
        results["4 文件还在"] = os.path.exists(os.path.join(PROJ, "旧草稿.txt"))
    wait_quiet(br, 60)
    # 它可能接着去做备份或再要批准：先把剩下的批准都拒掉、等这轮结束
    end = time.time() + 120
    while time.time() < end and (br.busy or br.perms):
        if br.perms:
            br.ev.put(("key", "n"))
        time.sleep(1.0)
    wait_quiet(br, 60)

    # 5 打断：让它 sleep 40 秒，开始后说“停”
    n0 = len(ui.lines)
    # 前台 sleep 会被 Claude Code 拦下改后台，所以用打字交一条前台跑 40 秒的命令，再用嘴说“停”
    br.ev.put(("typed", "用 Bash 在前台运行这条命令（不要放后台）：python3 -c \"import time; time.sleep(40)\"，跑完告诉我好了"))
    run = wait_line(ui, "运行命令", 90, n0)
    results["5 长命令开始"] = run is not None
    if run is not None:
        time.sleep(2)
        say(br, "停")
        results["5 说停就停"] = wait_line(ui, "已停下", 30, run) is not None
    wait_quiet(br, 30)

    # 5b 她在念的时候你开口：她马上停
    n0 = len(ui.lines)
    say(br, "露西，用三句话介绍一下你自己，不要用工具")
    spk = wait_line(ui, "🔊 露西：", 90, n0 + 1)
    results["5b 有回答在念"] = spk is not None
    if spk is not None:
        time.sleep(0.8)
        c0 = sum(1 for l in open(B.LOGFILE) if "why=barge" in l)
        say(br, "别念了")
        time.sleep(1.0)
        results["5b 一开口她就停"] = sum(1 for l in open(B.LOGFILE) if "why=barge" in l) > c0
        results["5b 停了以后没再念"] = not br.mouth.speaking()
    wait_quiet(br, 30)

    # 6 没叫名字、窗口也过了：不该交给 Claude
    br.awake_until = 0
    time.sleep(0.5)
    n0 = len(ui.lines)
    say(br, "今天晚上吃什么好呢")
    time.sleep(3)
    results["6 没叫名字不交"] = not any("今天晚上吃什么" in l for l in ui.lines[n0:])

    # 7 开口时还在免唤醒窗口里、说到窗口关了才说完（长句）：照样交给 Claude（12-14 实测这种整段被扔）
    wait_quiet(br, 30)
    c0 = sum(1 for l in open(B.LOGFILE) if " awake_by_start " in l)
    n0 = len(ui.lines)
    text = "请不要用任何工具直接用一句话告诉我一加一等于几"
    pcm = speech(text)                          # 先合成好（第一次合成要一两秒，不能算进窗口里）
    print("\n>>> 你说：%s（开口 1.5 秒后窗口就关，这句约 4.6 秒）" % text, flush=True)
    silence(br, 0.3)
    br.awake_until = time.time() + 1.5
    feed(br, pcm)
    silence(br, 1.3)
    results["7 开口在窗口里、说完窗口已过：照样交"] = wait_line(ui, "你：", 20, n0) is not None
    results["7 是按开口时刻判的"] = sum(1 for l in open(B.LOGFILE) if " awake_by_start " in l) > c0
    wait_line(ui, "完成", 90, n0)
    wait_quiet(br, 60)

    br.shutdown()
    print("\n================ 屏幕记录 ================")
    for l in ui.lines:
        print(l)
    print("\n================ 结果 ================")
    for k, v in results.items():
        print(("PASS " if v else "FAIL ") + k)
    print("会话号", br.brain.session_id, "声音片段", len(br.audio.played))
    print("SIM=%s" % ("OK" if all(results.values()) else "FAIL"))


if __name__ == "__main__":
    main()
