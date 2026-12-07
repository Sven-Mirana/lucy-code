"""speechtext 单测：python3 tests/test_speechtext.py"""
import os
import sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
import speechtext as st  # noqa: E402

fails = 0


def check(name, got, want):
    global fails
    ok = got == want
    fails += not ok
    print(("PASS " if ok else "FAIL ") + name + ("" if ok else "  got=%r want=%r" % (got, want)))


# 批准：只有明确的“执行/批准/同意”才放行；否定词、反问、听不清都不放行
for t, want in [("可以执行", "allow"), ("可以执行。", "allow"), ("嗯，可以执行吧", "allow"), ("执行", "allow"), ("批准", "allow"), ("同意", "allow"),
                ("好的，执行吧", "allow"), ("露西，可以执行", "allow"), ("确认执行", "allow"),
                ("可以", "unclear"), ("好", "unclear"), ("行", "unclear"), ("嗯", "unclear"), ("", "unclear"),
                ("不行", "deny"), ("不", "deny"), ("别", "deny"), ("取消", "deny"), ("不执行", "deny"), ("算了", "deny"),
                ("先别删，先备份一下", "feedback"), ("可以执行吗", "feedback"), ("执行不了吧", "feedback"), ("不同意执行", "deny")]:
    check("批准 %r" % t, st.approval_answer(t)[0], want)
# 唤醒
for t, want in [("你好露西，帮我看看测试", True), ("露西，帮我看看", True), ("路西帮我跑一下", True), ("帮我看看露西的日志", False), ("今天天气不错", False)]:
    check("唤醒 %r" % t, st.woke_by_text(t), want)
check("去唤醒词", st.strip_wake("你好露西，帮我看看测试"), "帮我看看测试")
check("只叫名字", st.strip_wake("你好露西。"), "")
# 停、别念了、纠正
for t, want in [("停", "stop"), ("停一下。", "stop"), ("先停下来", "stop"), ("别做了", "stop"), ("等一下", "stop"),
                ("别念了", "hush"), ("好了好了", "hush"), ("安静", "hush"),
                ("先别改那个文件", "corr"), ("不对，应该改另一个", "corr"), ("帮我看看日志", "")]:
    got = "stop" if st.is_stop(t) else "hush" if st.is_hush(t) else "corr" if st.is_correction(t) else ""
    check("口令 %r" % t, got, want)
for t, want in [("听一下", "stop"), ("听", "stop"), ("憋念了", "hush"), ("憋做了", "stop"), ("听歌", "")]:
    got = "stop" if st.is_stop(t) else "hush" if st.is_hush(t) else ""
    check("同音口令 %r" % t, got, want)
check("同音拒绝", st.approval_answer("憋执行")[0], "deny")
# 回声
check("回声：她刚念的半句", st.echo_like("删除旧日志", "要你批准，删除旧日志。批准吗？"), True)
check("回声：不相干的话", st.echo_like("帮我看看测试结果", "要你批准，删除旧日志。批准吗？"), False)
# 念给人听：去掉路径、代码、哈希，数字读法
md = "改好了，安装器那段的两个问题都修了，测试 150 项全过。\n\n细节：\n- `src/pkg_b3.py` 第 `123` 行\n- sha `1b46256a251f`\n\n```\ncode\n```"
check("摘要", st.speakable(md), "改好了，安装器那段的两个问题都修了，测试 150 项全过。")
check("摘要只念文件名", st.speakable("我先跑一遍 `bin/acceptance.sh` 看看。"), "我先跑一遍 acceptance.sh 看看。")
check("数字读法", st.to_spoken("测试 150 项，耗时 12.50 秒"), "测试 一百五十 项，耗时 十二点五 秒")
check("批准问句不含口令", "执行" in st.ask_phrase("Bash", {"command": "rm -rf build", "description": "删除 build 目录"}), False)
check("英文说明换成中文动词", st.ask_phrase("Bash", {"command": "git push origin main", "description": "Push to remote"}), "运行一条命令，git 操作")
check("半句", st.incomplete("帮我把"), True)
check("整句", st.incomplete("帮我跑一下测试"), False)
print("SPEECHTEXT=%s fails=%d" % ("OK" if not fails else "FAIL", fails))
sys.exit(1 if fails else 0)
