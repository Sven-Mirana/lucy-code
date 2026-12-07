"""Lucy Code：文字处理（唤醒、填充词、批准口令、念给人听的摘要、数字读法）。只用标准库，便于单测。

唤醒、填充词、半句、数字读法沿用露西语音服务的写法；批准口令、打断、摘要是语音桥新加的。
"""
import difflib
import re

# ---------------- 唤醒 ----------------
_LUCY = r"(?:[露路鹿卢陆鲁璐潞禄录芦][西希溪熙茜夕兮息析悉晞]|lucy)"
_GREET = r"(?:你好|您好|嗨|哈喽|hello|hi)"
WAKE_RE = re.compile(_GREET + r"[，,、。.!！\s]*" + _LUCY, re.I)
# 关键词模型命中时，还要转写里句首有“问候+露西”才算（听写偶尔丢“你”，写成“好露西……”）
KWS_TEXT_RE = re.compile(r"^[\s，,、。.!！?？]*(?:" + _GREET + r"|好)[，,、。.!！\s]*" + _LUCY, re.I)
# 句首直接叫名字：“露西，帮我……”。语音桥里也算叫她（这里是写代码的专用窗口）
LEAD_WAKE_RE = re.compile(r"^[\s，,、。.!！?？]*(?:(?:" + _GREET + r"|好)[，,、。.!！\s]*)?" + _LUCY, re.I)


def woke_by_text(text, kws_hit=False):
    """这句话叫了她：句中“你好露西”，或句首“露西……”，或关键词模型命中且句首像“（你）好露西”。"""
    t = text or ""
    return bool(WAKE_RE.search(t) or LEAD_WAKE_RE.search(t) or (kws_hit and KWS_TEXT_RE.search(t)))


def strip_wake(text):
    m = WAKE_RE.search(text) or LEAD_WAKE_RE.search(text)
    if not m:
        return text.strip()
    rest = (text[: m.start()] + text[m.end():]).strip()
    rest = rest.lstrip(" ，,、。.!！?？")
    return "" if not re.sub(r"[\W_]+", "", rest) else rest


# ---------------- 填充词、半句 ----------------
_FILL = r"(?:嗯+|呃+|额+|啊+|唉|哎|诶|欸|那个|就是说)"
FILLER_LEAD_RE = re.compile(r"^(?:[\s，,、。.…~～]*" + _FILL + r"[\s，,、。.…~～]+)+")
FILLER_MID_RE = re.compile(r"(?<=[，,、；;])\s*" + _FILL + r"[\s，,、…~～]+")
FILLER_ONLY_RE = re.compile(r"^[\s，,、。.!！?？…~～]*(?:(?:嗯+|呃+|额+|啊+|唉|哎|诶|欸|那个+|这个+|就是说?|然后)[\s，,、。.!！?？…~～]*)+$")
QUESTION_RE = re.compile(r"[？?]\s*$|(?:吗|呢|么|吧|没有|没)[。！!…~～\s]*$|什么|怎么|怎样|如何|为什么|为何|几点|几号|几个|几天|几时|几次|多少|多久|多长|多大|哪|谁|是否|有没有|是不是|能不能|可不可以|会不会|要不要|对不对|行不行|好不好")
INCOMPLETE_RE = re.compile(r"(?:然后|还有|而且|并且|但是|不过|可是|因为|所以|就是|那个|这个|嗯+|呃+|和|跟|或者|比如|如果|要是|我想|我要|帮我|给我|麻烦你?|请你?|把)$|[，,、]$")
ACK_RE = re.compile(r"^(?:(?:好的?|好吧|好了|行|行吧|可以|知道了|明白了?|了解|收到|谢谢你?|多谢|没事了?|没问题|不用了?|算了|嗯+|对|对的|是的?)[。！!，,…~～\s]*){1,3}$")


def clean_spoken(t):
    """去掉口头填充词和三连以上的口吃重复；整句只有填充词时返回空。"""
    if FILLER_ONLY_RE.match(t or ""):
        return ""
    t = FILLER_LEAD_RE.sub("", t or "")
    t = FILLER_MID_RE.sub("", t)
    t = re.sub(r"([一-鿿])\1{2,}", r"\1", t)
    return t.strip()


def incomplete(t):
    """话像没说完（以“然后、因为、我想、帮我、把……”或逗号结尾）：再等一小会儿，接上下一段一起交。"""
    s = re.sub(r"[。.…~～\s]+$", "", t or "")
    if not s or QUESTION_RE.search(s) or ACK_RE.search(s):
        return False
    return bool(INCOMPLETE_RE.search(s))


def merge_prev(prev, cur):
    prev = re.sub(r"[。.…~～\s]+$", "", (prev or "").strip())[:600]
    if not prev:
        return cur
    if not cur:
        return prev
    return prev + ("" if prev[-1] in "，,、" else "，") + cur


def norm(t):
    """比较用：去标点、空白，转小写。"""
    return re.sub(r"[\W_]+", "", (t or "").lower())


# ---------------- 打断、停 ----------------
# 只让她别念了（Claude 照常干活）
HUSH_RE = re.compile(r"^(?:好了|行了|够了|知道了)?(?:别说了|别念了|不用念了|不用说了|安静|安静点|闭嘴|好了好了|行了行了|够了够了|知道了知道了)(?:吧|了)?$")
# 让 Claude 停下手里的活（同时也别念了）
STOP_RE = re.compile(r"^(?:先|快|赶紧|马上)?(?:停|停下|停下来|停一下|停一停|停止|暂停|住手|别做了|别弄了|别干了|别改了|中断|打断|等一下|等等|等会儿|等一等|慢着)(?:吧|了|啊|一下)?$")
# 句首是纠正、叫停的，Claude 在干活时先打断再交这句话
CORRECTION_LEAD_RE = re.compile(r"^(?:先别|别|不要|不对|错了|不是|算了|取消|停|等一下|等等|慢着|打住)")


# 识别常把口令里的字听成同音字：“别念了”→“憋念了”，“停一下”→“听一下”。只在判断口令时纠正，交给 Claude 的原话不改
_CMD_FIX = [(re.compile(r"^[憋鳖瘪蹩](?=[念说做弄干改动删执])"), "别"),
            (re.compile(r"^[听挺亭婷庭廷](?=$|一下|下来|下|止|吧|了|一停)"), "停")]


def cmd_norm(text):
    t = norm(text)
    for rx, rep in _CMD_FIX:
        t = rx.sub(rep, t)
    return t


def is_hush(text):
    return bool(HUSH_RE.match(cmd_norm(text)))


def is_stop(text):
    return bool(STOP_RE.match(cmd_norm(text)))


def is_correction(text):
    return bool(CORRECTION_LEAD_RE.match(cmd_norm(text)))


# ---------------- 批准口令 ----------------
_NEG = r"(?:不|别|没|甭|拒绝|取消|算了|停|等等|等一下|先别|暂缓)"
# 批准要说到“执行/批准/同意/允许”这类实词；只说“好、行、可以”不算（听岔了的“好”不能放行删除）
ALLOW_RE = re.compile(r"^(?:嗯|好|好的|对|行|可以|那就|那)?(?:可以|同意|批准|确认|允许|准了|就)?(?:执行|批准|同意|允许|准了|照办|照做)(?:吧|了|的|啊|呀)?$")
DENY_RE = re.compile(r"^(?:不行|不可以|不要|不用|不同意|不批准|不执行|不准|拒绝|别|先别|别执行|别做|不做|算了|取消|停|等等|等一下|暂缓|不)(?:了|吧|啊|执行|做)?$")


def approval_answer(text):
    """要批准时听到的一句话 → ("allow"|"deny"|"feedback"|"unclear", 说明)。
    allow：明确说了“可以执行/批准/同意/执行吧”，且没有否定词；
    deny：明确拒绝；feedback：不是批准、又是一句完整的话（如“先备份再删”），当作拒绝并把原话转给 Claude；
    unclear：太短听不出（“可以”“好”“嗯”），再问一次。"""
    t = cmd_norm(clean_spoken(strip_wake(text or "")))
    if not t:
        return "unclear", ""
    if ALLOW_RE.match(t) and not re.search(_NEG, t):
        return "allow", ""
    if DENY_RE.match(t):
        return "deny", ""
    if re.search(_NEG, t) or len(t) >= 5:
        return "feedback", ""
    return "unclear", ""


def echo_like(heard, spoken, threshold=0.6):
    """听到的这句和露西刚念的话很像：多半是回声，不当成人说的。"""
    a, b = norm(heard), norm(spoken)
    if not a or not b:
        return False
    if a in b:
        return len(a) >= 2
    return difflib.SequenceMatcher(None, a, b).ratio() >= threshold or \
        difflib.SequenceMatcher(None, a, b).find_longest_match(0, len(a), 0, len(b)).size >= max(4, int(len(a) * 0.7))


# ---------------- 念给人听 ----------------
DIG = "零一二三四五六七八九"
FULLWIDTH = str.maketrans("０１２３４５６７８９％．", "0123456789%.")


def int2cn(n):
    if n == 0:
        return "零"

    def four(x):
        res, zero = "", False
        for uv, u in ((1000, "千"), (100, "百"), (10, "十"), (1, "")):
            d = x // uv % 10
            if d == 0:
                if res:
                    zero = True
            else:
                if zero:
                    res += "零"
                    zero = False
                res += DIG[d] + u
        return res
    groups = []
    while n > 0:
        groups.append(n % 10000)
        n //= 10000
    names = ["", "万", "亿", "万亿"]
    res, need_zero = "", False
    for i in range(len(groups) - 1, -1, -1):
        g = groups[i]
        if g == 0:
            need_zero = bool(res)
            continue
        if res and (need_zero or g < 1000):
            res += "零"
        res += four(g) + names[i]
        need_zero = False
    if res.startswith("一十"):
        res = res[1:]
    return re.sub(r"^二(?=[千万亿])", "两", res)


def num_cn(s):
    if "." in s:
        a, b = s.split(".", 1)
        b = b.rstrip("0")
        return int2cn(int(a)) + ("点" + "".join(DIG[int(c)] for c in b) if b else "")
    return int2cn(int(s))


def to_spoken(t):
    t = t.translate(FULLWIDTH)
    t = re.sub(r"(?<=\d),(?=\d{3}(\D|$))", "", t)
    t = re.sub(r"(\d{4})年", lambda m: "".join(DIG[int(c)] for c in m.group(1)) + "年", t)
    t = re.sub(r"(\d{1,2})[:：](\d{2})", lambda m: int2cn(int(m.group(1))) + "点" + (int2cn(int(m.group(2))) + "分" if int(m.group(2)) else "整"), t)
    t = re.sub(r"(\d+(?:\.\d+)?)%", lambda m: "百分之" + num_cn(m.group(1)), t)
    t = re.sub(r"\d{7,}(?![\d.]*\s*(元|块|万|亿|千|百|份|个|人|天|岁|股|平方|米|%))", lambda m: "".join(DIG[int(c)] for c in m.group(0)), t)
    t = re.sub(r"\d+\.\d+", lambda m: num_cn(m.group(0)), t)
    t = re.sub(r"\d+", lambda m: int2cn(int(m.group(0))) if len(m.group(0)) < 16 else "".join(DIG[int(c)] for c in m.group(0)), t)
    return t


_ELLIPSIS_RE = re.compile(r"(?:…|⋯|\.{2,}|。{2,}|·{3,})+")


def tts_clean(s):
    """送去合成前：省略号句中换成逗号、句末换成句号；只剩标点没有字的碎句返回空（合成模型念这种会出杂音）。"""
    s = _ELLIPSIS_RE.sub("，", s or "").strip()
    s = re.sub(r"[，,、\s]+$", "。", s)
    s = re.sub(r"^[，,、。\s]+", "", s)
    return s if norm(s) else ""


def split_sentences(t, maxlen=40):
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?；;…\n])", t) if p.strip()]
    out = []
    for p in parts:
        while len(p) > maxlen:
            k = max(p.rfind("，", 0, maxlen), p.rfind(",", 0, maxlen))
            if k < 8:
                k = maxlen - 1
            out.append(p[: k + 1])
            p = p[k + 1:].strip()
        if p:
            out.append(p)
    return out


_PATH_RE = re.compile(r"(?:~|/Users|/private|/opt|/tmp|/var|/etc|\.{1,2})/\S+|\b[A-Za-z0-9_.-]+/[A-Za-z0-9_./-]+")
_HASH_RE = re.compile(r"\b[0-9a-f]{10,}\b")


def speakable(md, max_chars=120, max_sents=3):
    """从 Claude 的回答（Markdown）里取一段念得出来的：去掉代码块、表格、链接地址、路径、网址、哈希和 Markdown 符号，
    取第一段（不够 20 字再接第二段），按句子截到 max_chars 以内、最多 max_sents 句。"""
    t = re.sub(r"```.*?```", "\n", md or "", flags=re.S)
    keep = []
    for line in t.splitlines():
        s = line.strip()
        if s.startswith("|") or re.match(r"^[-=*_]{3,}$", s):
            keep.append("")
            continue
        keep.append(s)
    t = "\n".join(keep)
    t = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", t)
    t = re.sub(r"`([^`]*)`", lambda m: _inline_code(m.group(1)), t)
    t = re.sub(r"https?://\S+", "", t)
    t = _PATH_RE.sub("", t)
    t = _HASH_RE.sub("", t)
    t = re.sub(r"^\s*(#{1,6}\s*|[-*+•·]\s+|\d{1,3}[.)、]\s*|>\s*)", "", t, flags=re.M)
    t = t.replace("**", "").replace("__", "").replace("*", "").replace("`", "")
    t = re.sub(r"[（(]\s*[)）]", "", t)
    paras = [re.sub(r"\s+", " ", p).strip(" ，,：:") for p in re.split(r"\n\s*\n", t)]
    paras = [p for p in paras if len(norm(p)) >= 2]
    out = ""
    for p in paras:
        out = (out + " " + p).strip() if out else p
        if len(norm(out)) >= 20:
            break
    sents = split_sentences(out, maxlen=60)
    said, n = [], 0
    for s in sents:
        if said and (n + len(s) > max_chars or len(said) >= max_sents):
            break
        said.append(s)
        n += len(s)
    res = "".join(said).strip()
    if len(res) > max_chars + 20:
        cut = res[:max_chars]
        k = max(cut.rfind(c) for c in "。！？!?；;，,")
        res = (cut[:k] if k >= 20 else cut).rstrip("，,、；; ") + "。"
    return res


def _inline_code(c):
    """行内代码：带目录的路径只念文件名；像代码的（括号、等号、$）和哈希不念；其余照念。"""
    c = c.strip()
    if not c or re.search(r"[(){}=<>$;|&]", c) or re.fullmatch(r"[0-9a-f]{10,}", c) or " " in c and len(c) > 24:
        return ""
    if "/" in c or "\\" in c:
        b = re.split(r"[/\\]", c.rstrip("/\\"))[-1]
        return b if re.fullmatch(r"[\w.-]{1,40}", b) else ""
    return c


def first_sentence(md, max_chars=60):
    s = speakable(md, max_chars=max_chars, max_sents=1)
    return s


# ---------------- 工具调用，一句话说清 ----------------
def _base(p):
    p = str(p or "").rstrip("/")
    return p.rsplit("/", 1)[-1] if p else ""


def tool_line(name, inp):
    """屏幕上显示的一行（不念）。"""
    inp = inp or {}
    if name == "Bash":
        d = inp.get("description") or ""
        c = (inp.get("command") or "").strip().replace("\n", " ⏎ ")
        return "运行命令：" + (d + " · " if d else "") + (c[:160] + ("…" if len(c) > 160 else ""))
    if name in ("Edit", "MultiEdit"):
        return "改文件：" + str(inp.get("file_path") or "")
    if name == "Write":
        return "写文件：" + str(inp.get("file_path") or "")
    if name == "Read":
        return "读文件：" + str(inp.get("file_path") or "")
    if name in ("Grep", "Glob"):
        return "查找：" + str(inp.get("pattern") or "") + ("（" + str(inp.get("path")) + "）" if inp.get("path") else "")
    if name == "WebFetch":
        return "看网页：" + str(inp.get("url") or "")
    if name == "WebSearch":
        return "网上搜：" + str(inp.get("query") or "")
    if name in ("Task", "Agent"):
        return "派子任务：" + str(inp.get("description") or "")
    if name == "TodoWrite":
        return "更新待办"
    if name.startswith("mcp__"):
        parts = name.split("__")
        return "调用工具：" + (parts[1] if len(parts) > 1 else "") + " · " + (parts[2] if len(parts) > 2 else "")
    return "用工具：" + name


def ask_phrase(name, inp):
    """要批准时念的一句（不含“可以执行”这类口令，免得回声被当成批准）。"""
    inp = inp or {}
    if name == "Bash":
        d = (inp.get("description") or "").strip()
        if d and re.search(r"[一-鿿]", d):
            return d
        c = (inp.get("command") or "").strip()
        verb = c.split()[0] if c else ""
        return "运行一条命令" + ("，" + _verb_cn(verb) if _verb_cn(verb) else "")
    if name in ("Edit", "MultiEdit"):
        return "改文件 " + _speak_name(inp.get("file_path"))
    if name == "Write":
        return "写文件 " + _speak_name(inp.get("file_path"))
    if name == "WebFetch":
        m = re.match(r"https?://([^/]+)", str(inp.get("url") or ""))
        return "访问网页" + ("，" + m.group(1) if m else "")
    if name.startswith("mcp__"):
        parts = name.split("__")
        return "调用 " + (parts[1] if len(parts) > 1 else "") + " 的工具"
    return "使用工具 " + name


def _speak_name(p):
    b = _base(p)
    b = re.sub(r"\.(py|sh|js|ts|json|md|swift|txt|html|css)$", lambda m: " 点 " + m.group(1), b)
    return b[:40]


def _verb_cn(v):
    return {"rm": "删除文件", "rmdir": "删除目录", "mv": "移动文件", "git": "git 操作", "kill": "停进程", "pkill": "停进程", "killall": "停进程",
            "launchctl": "改后台服务", "sudo": "用管理员权限", "brew": "装软件", "pip": "装 Python 包", "pip3": "装 Python 包", "npm": "装 npm 包",
            "npx": "运行 npm 包", "chmod": "改权限", "chown": "改归属", "defaults": "改系统设置", "osascript": "运行系统脚本", "curl": "联网下载"}.get(v, "")
