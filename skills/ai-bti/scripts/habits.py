"""Mine the habits the user never noticed, and rank every surprise so the report picks the best ones.

Two kinds of surprise make people screenshot:
  * 原来我是这样的 — a habit they never saw in themselves (口头禅, 秒回, 说"算了"的次数, 白天和夜里像两个人)
  * 对，就是那天晚上 — a scene they can step back into (那一夜的完整对话, 一句"继续"让 AI 干了 47 分钟)

Every finding carries a `score` (0-100, how likely it makes someone go "哈？这是我？") and, when it can,
a date, a time and the user's own (redacted) words. rank() turns all findings, old and new, into one
ordered list stats["highlights"] that compose.py uses to choose pages.

mine(...) returns a dict; analyze.py stores it under stats["habits"]. Every value is computed, never guessed.
Word lists live in references/habits.json.
"""
import math
import re
import statistics
from collections import Counter, defaultdict

WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
TALK_MAX = 80
_END = re.compile(r"[\s。！!？?，,~～…\.]+$")


def _norm(t):
    return _END.sub("", t.strip().lower())


NEGATORS = "没无别"


def _has(text, words):
    """words found in text; a hit right after 没/无/别 does not count ("没有问题" is not "有问题")"""
    tl, out = text.lower(), []
    for w in words:
        wl, i = w.lower(), tl.find(w.lower())
        while i >= 0:
            if i == 0 or tl[i - 1] not in NEGATORS:
                out.append(w)
                break
            i = tl.find(wl, i + 1)
    return out


def count_hits(text, words):
    """every occurrence of every word, skipping negated ones (same counting as before, minus 没有问题)"""
    tl, n = text.lower(), 0
    for w in words:
        wl, i = w.lower(), tl.find(w.lower())
        while i >= 0:
            n += i == 0 or tl[i - 1] not in NEGATORS
            i = tl.find(wl, i + len(wl))
    return n


def _standalone(words):
    alt = "|".join(sorted((re.escape(w) for w in words), key=len, reverse=True))
    return re.compile(rf"(?:^|[\s，,。.!！?？~～、:：])({alt})(?=$|[\s，,。.!！?？~～、:：])", re.I)


def _clip(x, lo=0, hi=100):
    return max(lo, min(hi, round(x)))


class _Ctx:
    def __init__(self, sessions, redact, cfg, axes):
        self.cfg, self.redact = cfg, redact
        self.rage, self.polite = axes["rage_words"], axes["polite_words"]
        self.P = sorted(((p, s) for s in sessions if s["prompts"] for p in s["prompts"]), key=lambda ps: ps[0]["dt"])
        self.human = [s for s in sessions if s["prompts"]]
        # tone words only count in things you *said*: short, no pasted block. Long prompts are often scripts or
        # stories whose characters shout "崩溃" or call each other "宝贝".
        self.T = [(p, s) for p, s in self.P if self.talk(p)]

    @staticmethod
    def talk(p):
        return len(p["text"]) <= TALK_MAX and "[粘贴]" not in p["text"]

    def when(self, p):
        return {"date": p["dt"].strftime("%Y-%m-%d"), "time": p["dt"].strftime("%H:%M"), "weekday": WEEKDAYS[p["dt"].weekday()]}

    def quote(self, p, s=None, n=36, around=None):
        t = " ".join(p["text"].split())
        if around:  # keep the interesting bit, not the whole paragraph
            tl = t.lower()
            hits = [tl.find(w.lower()) for w in around if w.lower() in tl]
            if hits and len(t) > n:
                a = max(0, min(hits) - n // 3)
                t = ("…" if a else "") + t[a:]
        q = {**self.when(p), "text": self.redact(t, n)}
        if s is not None:
            q["project"] = s["project"]
        return q


def _typical(X, target, prefer=None):
    """the prompt that best stands for a period: plain words, near the median length"""
    cand = [(p, s) for p, s in X if "[粘贴]" not in p["text"] and 4 <= len(p["text"]) <= 60] or X
    return min(cand, key=lambda ps: (0 if prefer and _has(ps[0]["text"], prefer) else 1, abs(len(ps[0]["text"]) - target)))


# ---------------------------------------------------------------- miners

def capsule(c):
    """时间胶囊：最早那批话 vs 最近那批话 —— 你变了"""
    P = c.P
    if len(P) < 60 or (P[-1][0]["dt"] - P[0][0]["dt"]).days < 14:
        return None
    k = max(20, len(P) // 10)
    A, B = P[:k], P[-k:]

    def prof(X):
        lens = [len(p["text"]) for p, _ in X]
        T = [p for p, _ in X if c.talk(p)] or [X[0][0]]
        return {"median_chars": round(statistics.median(lens)),
                "polite_per_100": round(100 * sum(1 for p in T if _has(p["text"], c.polite)) / len(T)),
                "rage_per_100": round(100 * sum(1 for p in T if _has(p["text"], c.rage)) / len(T))}
    a, b = prof(A), prof(B)
    ratio = (a["median_chars"] + 1) / (b["median_chars"] + 1)
    dp, dr = b["polite_per_100"] - a["polite_per_100"], b["rage_per_100"] - a["rage_per_100"]
    if ratio >= 1.6:
        trend = "话越来越短"
    elif ratio <= 1 / 1.6:
        trend = "话越来越长"
    elif dp <= -10:
        trend = "越来越不客气"
    elif dr >= 10:
        trend = "脾气越来越大"
    elif dp >= 10:
        trend = "越来越客气"
    else:
        trend = "初心未改"
    prefer_a = c.polite if dp < 0 else None
    qa, qb = _typical(A, a["median_chars"], prefer_a), _typical(B, b["median_chars"])
    score = 30 + 28 * abs(math.log2(ratio)) + 0.8 * abs(dp) + 0.6 * abs(dr)
    return {"score": _clip(score if trend != "初心未改" else 25, hi=95), "trend": trend,
            "then": {**a, "from": A[0][0]["dt"].strftime("%Y-%m-%d"), "quote": c.quote(*qa, n=40)},
            "now": {**b, "from": B[0][0]["dt"].strftime("%Y-%m-%d"), "quote": c.quote(*qb, n=40)},
            "length_ratio": round(ratio, 1)}


def catchphrase(c):
    """口头禅：你最常用来开口的两个字"""
    op = Counter()
    for p, _ in c.P:
        t = p["text"].replace("[粘贴]", "").strip()
        if len(t) < 4:
            continue
        m = re.match(r"[一-鿿]{2}", t) or re.match(r"[A-Za-z]{2,}", t)
        if m:
            op[m.group(0).lower()] += 1
    total = sum(op.values())
    if not total:
        return None
    word, n = op.most_common(1)[0]
    share = n / total
    if n < 8 or share < .06:
        return None
    ex = next((ps for ps in reversed(c.P) if ps[0]["text"].strip().lower().startswith(word)), None)
    every = max(2, round(1 / share))
    return {"score": _clip(28 + share * 260, hi=88), "word": word, "count": n, "share": round(share, 3),
            "every": every, "runners_up": [{"word": w, "count": k} for w, k in op.most_common(4)[1:]],
            "example": c.quote(*ex, n=30) if ex else None}


def minimal(c):
    """极简主义：只有一两个字的指令"""
    S = [(p, s) for p, s in c.P if 0 < len(_norm(p["text"])) <= 2]
    if len(S) < 5:
        return None
    top = Counter(_norm(p["text"]) for p, _ in S).most_common(3)
    share = len(S) / len(c.P)
    return {"score": _clip(28 + share * 180 + min(20, len(S) / 6), hi=85), "count": len(S), "share": round(share, 3),
            "top": [{"text": w, "count": n} for w, n in top], "last": c.quote(*S[-1])}


def regret(c):
    """后悔药：改回去 / 撤销 / 算了"""
    R = [(p, s) for p, s in c.T if _has(p["text"], c.cfg["regret"])]
    G = [(p, s) for p, s in c.T if _has(p["text"], c.cfg["give_up"])]
    if len(R) + len(G) < 3:
        return None
    words = Counter(w for p, _ in R + G for w in _has(p["text"], c.cfg["regret"] + c.cfg["give_up"]))
    last = max(R + G, key=lambda ps: ps[0]["dt"])
    return {"score": _clip(28 + 3 * (len(R) + len(G)), hi=82), "regret": len(R), "give_up": len(G),
            "top_word": words.most_common(1)[0][0], "top_count": words.most_common(1)[0][1],
            "first": c.quote(*(R + G)[0], around=c.cfg["regret"] + c.cfg["give_up"]),
            "last": c.quote(*last, around=c.cfg["regret"] + c.cfg["give_up"])}


def cheer(c):
    """欢呼时刻：终于 / 成功了 / 牛"""
    H = [(p, s) for p, s in c.T if _has(p["text"], c.cfg["cheer"])]
    if len(H) < 3:
        return None
    fin = [(p, s) for p, s in c.T if _has(p["text"], c.cfg["finally"])]
    loud = max(H, key=lambda ps: (len(re.findall(r"[!！]", ps[0]["text"])) + len(_has(ps[0]["text"], c.cfg["cheer"])), ps[0]["dt"]))
    return {"score": _clip(30 + 2 * len(H) + (10 if len(fin) >= 3 else 0), hi=80), "count": len(H), "finally": len(fin),
            "loudest": c.quote(*loud, around=c.cfg["cheer"]),
            "first_finally": c.quote(*fin[0], around=c.cfg["finally"]) if fin else None}


def day_night(c):
    """白天的你和夜里的你：哪一项差得最多"""
    N = [(p, s) for p, s in c.P if p["dt"].hour >= 22 or p["dt"].hour < 5]
    D = [(p, s) for p, s in c.P if 9 <= p["dt"].hour < 19]
    if len(N) < 25 or len(D) < 25:
        return None

    def m(X):
        T = [p for p, _ in X if c.talk(p)] or [X[0][0]]
        return {"chars": statistics.median(len(p["text"]) for p, _ in X),
                "rage": 100 * sum(1 for p in T if _has(p["text"], c.rage)) / len(T),
                "polite": 100 * sum(1 for p in T if _has(p["text"], c.polite)) / len(T),
                "question": 100 * sum(1 for p, _ in X if _is_question(p["text"], c.cfg)) / len(X)}
    mn, md = m(N), m(D)
    labels = {"chars": ("话多", "字"), "rage": ("暴躁", "次/百句"), "polite": ("客气", "次/百句"), "question": ("爱提问", "%")}
    best = max(labels, key=lambda k: abs(math.log2((mn[k] + 2) / (md[k] + 2))))
    r = (mn[best] + 2) / (md[best] + 2)
    if 1 / 1.5 < r < 1.5:
        return None
    words = c.rage if best == "rage" else c.polite if best == "polite" else None

    def pick(X, more):  # a line that shows the difference: has the word (or not), or is long (or short)
        X = [ps for ps in X if c.talk(ps[0]) and len(ps[0]["text"]) >= 2] or X
        if words:
            return max(X, key=lambda ps: (bool(_has(ps[0]["text"], words)) == more, ps[0]["dt"]))
        return max(X, key=lambda ps: (len(ps[0]["text"]) if more else -len(ps[0]["text"]), ps[0]["dt"]))
    return {"score": _clip(30 + 26 * abs(math.log2(r)), hi=90), "metric": best, "label": labels[best][0], "unit": labels[best][1],
            "night": round(mn[best], 1), "day": round(md[best], 1), "ratio": round(r if r >= 1 else 1 / r, 1),
            "night_more": r > 1, "night_prompts": len(N), "day_prompts": len(D),
            "night_quote": c.quote(*pick(N, r > 1), n=30, around=words), "day_quote": c.quote(*pick(D, r < 1), n=30, around=words)}


def replay(c):
    """那一夜：一次从上头到"终于"的完整对话，按真实时间回放"""
    def runs(s):  # one sitting = messages with no gap over 90 minutes
        ps, cur = sorted(s["prompts"], key=lambda p: p["dt"]), []
        for p in ps:
            if cur and (p["dt"] - cur[-1]["dt"]).total_seconds() > 5400:
                yield cur
                cur = []
            cur.append(p)
        if cur:
            yield cur

    best = None
    for s in c.human:
      for ps in runs(s):
        if len(ps) < 5:
            continue
        rage = [i for i, p in enumerate(ps) if c.talk(p) and _has(p["text"], c.rage)]
        if not rage:
            continue
        cheers = [i for i, p in enumerate(ps) if i > rage[0] and c.talk(p) and _has(p["text"], c.cfg["cheer"])]
        hrs = (ps[-1]["dt"] - ps[0]["dt"]).total_seconds() / 3600
        night = any(p["dt"].hour >= 23 or p["dt"].hour < 5 for p in ps)
        score = 32 + 7 * min(6, len(rage)) + (20 if cheers else 0) + (10 if night else 0) + min(10, hrs * 2)
        if not best or score > best[0]:
            best = (score, s, ps, rage, cheers, night, hrs)
    if not best:
        return None
    score, s, ps, rage, cheers, night, hrs = best
    loud = sorted(sorted(rage, key=lambda i: -len(_has(ps[i]["text"], c.rage)))[:3])
    end = cheers[-1] if cheers else len(ps) - 1
    start = next((i for i, p in enumerate(ps) if c.talk(p) and len(re.findall(r"[一-鿿]", p["text"])) >= 4
                  and not p["text"].lstrip().startswith(("@", "/", "~"))), 0)
    idx = sorted({start, *loud, end})
    if len(idx) > 6:
        idx = idx[:5] + [end]
    d0 = ps[0]["dt"].date()
    lines = []
    for i in idx:
        p = ps[i]
        role = "cheer" if i == end and cheers else "rage" if i in rage else "start" if i == start else "end"
        lines.append({"time": p["dt"].strftime("%H:%M"), "day": (p["dt"].date() - d0).days, "role": role,
                      "text": c.quote(p, n=26, around=c.rage if role == "rage" else c.cfg["cheer"] if role == "cheer" else None)["text"]})
    return {"score": _clip(score, hi=96), "project": s["project"], "date": ps[0]["dt"].strftime("%Y-%m-%d"),
            "weekday": WEEKDAYS[ps[0]["dt"].weekday()], "start": ps[0]["dt"].strftime("%H:%M"), "end": ps[end]["dt"].strftime("%H:%M"),
            "hours": round(hrs, 1), "prompts": len(ps), "rage_prompts": len(rage), "happy_end": bool(cheers),
            "night": night, "lines": lines}


def handsfree(c):
    """甩手掌柜：最短的一句话，换来 AI 最长的一段埋头干活"""
    W = [(p, s) for p, s in c.P if p.get("work_s")]
    if not W:
        return None
    total_h = sum(p["work_s"] for p, _ in W) / 3600
    S = [(p, s) for p, s in W if len(_norm(p["text"])) <= 15 and p["work_s"] >= 600]
    if not S:
        return None
    p, s = max(S, key=lambda ps: ps[0]["work_s"] / (len(ps[0]["text"]) + 4))
    mins = round(p["work_s"] / 60)
    return {"score": _clip(34 + min(45, mins / 2) + (10 if len(_norm(p["text"])) <= 4 else 0), hi=92),
            **c.quote(p, s, n=20), "chars": len(_norm(p["text"])), "minutes": mins, "tools": p.get("tools", 0),
            "ai_work_hours_total": round(total_h, 1)}


def reply_speed(c):
    """秒回：AI 一说完，你多快接上"""
    W = [p["wait_s"] for p, _ in c.P if 2 <= p.get("wait_s", -1) <= 1800]
    if len(W) < 30:
        return None
    med = statistics.median(W)
    fast = sum(1 for w in W if w <= 20) / len(W)
    label = "秒回选手" if med <= 30 else "耐心读完型" if med >= 180 else "正常人类"
    return {"score": _clip(28 + (38 if med <= 20 else 26 if med <= 40 else 18 if med >= 300 else 8) + fast * 20, hi=82),
            "median_s": round(med), "fast_share": round(fast, 3), "label": label, "replies": len(W)}


def _tail_sentence(text, limit=44):
    """Pick the last 1-2 complete sentences within limit so quotes never start mid-character."""
    t = " ".join((text or "").split())
    if len(t) <= limit:
        return t
    parts = [p.strip() for p in re.split(r"(?<=[。！？!?\.])\s*|[\n\r]+", t) if p.strip()]
    acc = ""
    for seg in reversed(parts):
        cand = (seg + " " + acc).strip() if acc else seg
        if len(cand) <= limit:
            acc = cand
        elif not acc:
            # Cut cleanly at the nearest space/punctuation rather than mid-word if possible
            sub = seg[-(limit - 1):]
            sp = re.search(r"[\s，,、；;：:]", sub[:12])
            if sp:
                sub = sub[sp.end():]
            return "…" + sub.strip()
        else:
            break
    return acc or ("…" + t[-(limit - 1):])


def left_on_read(c):
    """已读不回：AI 说完话，你隔了最久才回来"""
    L = [(p, s) for p, s in c.P if p.get("wait_s", 0) >= 12 * 3600 and p.get("prev_ai")]
    if not L:
        return None
    p, s = max(L, key=lambda ps: ps[0]["wait_s"])
    h = p["wait_s"] / 3600
    ai = _tail_sentence(c.redact(p["prev_ai"], 200), 44)
    return {"score": _clip(40 + min(45, h / 3), hi=88), "hours": round(h, 1), "days": round(h / 24, 1),
            "ai_said": ai, "reply": c.quote(p, s, n=26), "back": p["dt"].strftime("%m-%d %H:%M")}


def nickname(c):
    """你怎么称呼 AI"""
    rx = _standalone(c.cfg["nickname_standalone"])
    hits = [(p, s, m.group(1)) for p, s in c.T for m in [rx.search(p["text"])] if m]
    if len(hits) < 3:
        return None
    cnt = Counter(h[2].lower() for h in hits)
    top, n = cnt.most_common(1)[0]
    first = next(h for h in hits if h[2].lower() == top)
    return {"score": _clip(45 + 4 * len(hits), hi=85), "word": top, "count": n, "total": len(hits),
            "others": [{"word": w, "count": k} for w, k in cnt.most_common(4)[1:]], "first": c.quote(first[0], first[1], around=[top])}


def farewell(c):
    """不告而别：有多少次对话你好好说了再见；以及你对 AI 说过的晚安"""
    S = [s for s in c.human if len(s["prompts"]) >= 3]
    if len(S) < 10:
        return None
    bye = sum(1 for s in S if _has(max(s["prompts"], key=lambda p: p["dt"])["text"], c.cfg["farewell"]))
    gn = [(p, s) for p, s in c.T if _has(p["text"], c.cfg["goodnight"])]
    ratio = bye / len(S)
    score = 55 + min(30, 8 * len(gn)) if gn else 50 if ratio < .05 else 28
    return {"score": _clip(score), "sessions": len(S), "said_bye": bye, "ghost": len(S) - bye, "bye_share": round(ratio, 3),
            "goodnights": len(gn), "first_goodnight": c.quote(*gn[0], around=c.cfg["goodnight"]) if gn else None}


def error_feeder(c, sessions):
    """报错搬运工：你给 AI 喂过多少段报错、多少张截图"""
    E = [(p, s) for p, s in c.P if _has(p["text"], c.cfg["error_markers"]) or (p.get("pastes") and re.search(r"error|报错|失败", p["text"], re.I))]
    imgs = sum(s.get("images", 0) for s in sessions)
    if len(E) < 5 and imgs < 10:
        return None
    by_day = Counter(p["dt"].date() for p, _ in E)
    peak = by_day.most_common(1)[0] if by_day else (None, 0)
    return {"score": _clip(28 + min(40, len(E) / 3) + min(15, imgs / 8), hi=80), "errors": len(E), "images": imgs,
            "peak_day": peak[0].isoformat() if peak[0] else None, "peak_count": peak[1]}


def _is_question(t, cfg):
    t = t.strip().lower()
    return t.endswith(tuple(cfg["question_ends"])) or t.startswith(tuple(cfg["question_starts"]))


def boss(c):
    """老板还是学生：你的话里有多少是问句"""
    if len(c.P) < 50:
        return None
    q = sum(1 for p, _ in c.P if _is_question(p["text"], c.cfg)) / len(c.P)
    label = "派活型老板" if q < .15 else "十万个为什么" if q > .45 else "边问边干"
    return {"score": _clip(22 + abs(q - .3) * 160, hi=78), "question_share": round(q, 3), "order_share": round(1 - q, 3), "label": label}


def hopping(c):
    """横跳：一天之内在多少个项目之间来回切"""
    day = defaultdict(set)
    for p, s in c.P:
        if not s["project"].startswith("（"):
            day[p["dt"].date()].add(s["project"])
    if not day:
        return None
    d, ps = max(day.items(), key=lambda kv: (len(kv[1]), kv[0]))
    if len(ps) < 4:
        return None
    return {"score": _clip(25 + 10 * (len(ps) - 3), hi=80), "date": d.isoformat(), "weekday": WEEKDAYS[d.weekday()],
            "projects": len(ps), "names": sorted(ps)[:8]}


def words(c, sessions):
    """你一共写给 AI 多少字，AI 回了你多少字"""
    mine = sum(len(p["text"].replace("[粘贴]", "")) for p, _ in c.P)
    ai = sum(s.get("ai_chars", 0) for s in sessions)
    if mine < 2000:
        return None
    essays = mine / c.cfg["essay_chars"]
    ratio = ai / mine if mine else 0
    return {"score": _clip(28 + min(30, essays / 15) + (12 if ratio >= 10 else 0), hi=75), "you_chars": mine, "ai_chars": ai,
            "essays": round(essays), "ai_ratio": round(ratio, 1)}


def rage_hour(c):
    """高危时段：一周里你最容易破防的那三个小时"""
    if len(c.T) < 60:
        return None
    base = sum(1 for p, _ in c.T if _has(p["text"], c.rage)) / len(c.T)
    if base <= 0:
        return None
    B = defaultdict(lambda: [0, 0])
    for p, _ in c.T:
        k = (p["dt"].weekday(), p["dt"].hour // 3)
        B[k][0] += 1
        B[k][1] += bool(_has(p["text"], c.rage))
    cand = [(k, n, r) for k, (n, r) in B.items() if n >= 15 and r >= 3]
    if not cand:
        return None
    (wd, h3), n, r = max(cand, key=lambda x: x[2] / x[1])
    ratio = (r / n) / base
    if ratio < 1.8:
        return None
    return {"score": _clip(30 + 14 * ratio, hi=85), "weekday": WEEKDAYS[wd], "from": h3 * 3, "to": h3 * 3 + 3,
            "label": f"{WEEKDAYS[wd]} {h3 * 3:02d}–{h3 * 3 + 3:02d} 点", "ratio": round(ratio, 1), "prompts": n, "rage_prompts": r}


MINERS = [capsule, catchphrase, minimal, regret, cheer, day_night, replay, handsfree, reply_speed, left_on_read,
          nickname, farewell, boss, hopping, rage_hour]


def mine(sessions, redact, cfg, axes):
    c = _Ctx(sessions, redact, cfg, axes)
    if not c.P:
        return {}
    out = {}
    for fn in MINERS:
        r = fn(c)
        if r:
            out[fn.__name__] = r
    for fn in (error_feeder, words):
        r = fn(c, sessions)
        if r:
            out[fn.__name__] = r
    return out


# ---------------------------------------------------------------- vs the world

def _phi(z):
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


def _pick_tier(tiers, pct, default_tier="AI 玩家", default_roast=""):
    for t in tiers or []:
        if pct >= t.get("min", 0):
            return t.get("tier", default_tier), t.get("roast", default_roast)
    return default_tier, default_roast


def _fmt_pct_txt(p):
    v = p * 100
    if v >= 99.9:
        return "99.9%"
    if v >= 99:
        return f"{v:.1f}%"
    return f"{max(1, round(v))}%"


def _resolve_region(tz_name, bench):
    regions = bench.get("regions") or {}
    tz = str(tz_name or "")
    if tz in regions:
        return regions[tz]
    for k, val in regions.items():
        if k.endswith("/") and tz.startswith(k):
            return val
    # Fallback heuristic for macOS short timezone names like CST / HKT / JST
    if tz in ("CST", "HKT", "SGT"):
        return regions.get("Asia/Shanghai") or regions.get("default", {"name": "东八区", "group": "东八区 AI 卷王", "tag": "东八区"})
    if tz in ("JST", "KST"):
        return regions.get("Asia/Tokyo") or regions.get("default", {"name": "东九区", "group": "东亚熬夜战线", "tag": "东九区"})
    return regions.get("default", {"name": "本时区", "group": "同区 AI 玩家", "tag": "本时区"})


def world_rank(stats, bench):
    """"超过了 X% 的人": multi-dimensional rough rankings against public yardsticks (references/benchmarks.json).
    Rough on purpose: fun > accuracy, but every benchmark has a source and the page always says 粗估."""
    H, cov, B = stats["hard"], stats["coverage"], stats["behavior"]
    days, span = max(1, cov.get("active_days") or 1), max(1, cov.get("span_days") or 1)
    out = {}
    cc = bench.get("claude_code_daily_usd")
    usd = H.get("api_equivalent_usd") or 0
    if cc and usd > 0:
        per_day = usd / days
        z = (math.log(per_day) - math.log(cc["fit"]["median"])) / cc["fit"]["sigma"]
        out["spend"] = {"pct": round(_phi(z), 4), "per_day_usd": round(per_day, 2), "vs": cc["label"],
                        "avg_usd": cc["published"]["mean_usd"], "source": cc["source_short"]}
    gp = bench.get("chatgpt_daily_tokens")
    tok = H.get("tokens_total") or 0
    if gp and tok > 0:
        per_day = tok / span
        mean, sg = gp["fit"]["mean"], gp["fit"]["sigma"]
        z = (math.log(per_day) - (math.log(mean) - sg * sg / 2)) / sg
        days_of_normal = per_day / mean
        out["tokens"] = {"pct": round(_phi(z), 6), "per_day": round(per_day), "vs": gp["label"], "times": round(days_of_normal),
                         "years": round(days_of_normal / 365, 1), "source": gp["source_short"]}
    if not out:
        return None
    head = out.get("spend") or out["tokens"]
    out["pct"] = head["pct"]
    out["top"] = round(1 - head["pct"], 4)

    tiers_cfg = bench.get("tiers") or {}
    boards = []

    # 1. 算力 / Token 榜
    sp, tk = out.get("spend"), out.get("tokens")
    p_tok = head["pct"]
    t_name, t_roast = _pick_tier(tiers_cfg.get("tokens"), p_tok)
    sub_tok = ""
    if tk:
        span_txt = f"{tk['years']:g} 年" if tk["years"] >= 1 else f"{tk['times']} 天"
        sub_tok = f"你一天烧的 token，够普通 ChatGPT 用户用 {span_txt}"
    boards.append({
        "key": "tokens",
        "tab": "算力榜",
        "pct": p_tok,
        "tier": t_name,
        "headline": f"超过了 {_fmt_pct_txt(p_tok)} 的 {head['vs']}",
        "roast": t_roast,
        "sub": sub_tok,
        "footnote": (f"你日均折合 ${sp['per_day_usd']:g}，官方均值 ${sp['avg_usd']}。" if sp else "") + "按公开数据粗估，别较真",
    })

    # 2. 地区 / 时区卷度榜
    reg = _resolve_region(stats.get("timezone"), bench)
    out["region"] = reg
    night_sh = max(0.004, B.get("night_session_share") or 0)
    nw = bench.get("night_owl_share")
    if nw:
        z_n = (math.log(night_sh) - math.log(nw["fit"]["median"])) / nw["fit"]["sigma"]
        p_night = round(_phi(z_n), 4)
    else:
        p_night = min(0.95, night_sh * 2.5)
    p_reg = round(max(0.05, min(0.999, 0.65 * p_tok + 0.35 * p_night)), 4)
    r_name, r_roast = _pick_tier(tiers_cfg.get("region"), p_reg)
    boards.append({
        "key": "region",
        "tab": f"{reg['tag']}榜",
        "pct": p_reg,
        "tier": r_name,
        "headline": f"超过了 {_fmt_pct_txt(p_reg)} 的{reg['group']}",
        "roast": r_roast,
        "sub": f"日均 {B['prompts'] // days} 句指令，凌晨会话占 {round((B.get('night_session_share') or 0) * 100)}%",
        "footnote": f"按本机时区（{reg['name']}）+ 公开活跃度分布粗估",
    })

    # 3. 熬夜榜
    if nw:
        n_name, n_roast = _pick_tier(tiers_cfg.get("night"), p_night)
        night_cnt = B.get("night_sessions_00_05") or 0
        boards.append({
            "key": "night",
            "tab": "熬夜榜",
            "pct": p_night,
            "tier": n_name,
            "headline": f"熬夜度超过 {_fmt_pct_txt(p_night)} 的 {nw['label']}",
            "roast": n_roast,
            "sub": f"凌晨 0–5 点开过 {night_cnt} 次对话，占 {round((B.get('night_session_share') or 0) * 100)}%" if night_cnt else "凌晨 0–5 点居然 0 次开工，阳间稀有物种",
            "footnote": nw.get("source_short", "基于常规开发者作息分布粗估"),
        })

    # 4. 氪金 / 回本榜（有邮箱真实账单或手动月费时生成）
    mb = stats.get("mail_billing") or {}
    ms = bench.get("monthly_ai_spend_usd")
    monthly_out = mb.get("monthly_avg_usd") or H.get("plan_usd_per_month") or 0
    if ms and monthly_out > 0:
        z_s = (math.log(monthly_out) - math.log(ms["fit"]["median"])) / ms["fit"]["sigma"]
        p_sp = round(_phi(z_s), 4)
        s_name, s_roast = _pick_tier(tiers_cfg.get("spend"), p_sp)
        mult = H.get("plan_multiple")
        if mb.get("net_spent_usd"):
            sub_s = f"邮箱实付净支出 ${mb['net_spent_usd']:,.0f}（约 ¥{mb.get('net_spent_cny_est', 0):,}），覆盖 {mb.get('paid_vendor_count', 1)} 家厂商"
        elif mult:
            sub_s = f"月均订阅 ${monthly_out:g}，按 API 价算回本 {mult}×"
        else:
            sub_s = f"月均投入约 ${monthly_out:g}"
        boards.append({
            "key": "spend",
            "tab": "氪金榜",
            "pct": p_sp,
            "tier": s_name,
            "headline": f"投入超过 {_fmt_pct_txt(p_sp)} 的 {ms['label']}",
            "roast": s_roast,
            "sub": sub_s,
            "footnote": ms.get("source_short", "以主流 $20/月订阅作中位基准粗估"),
        })

    out["boards"] = boards
    return out


def compute_badges(stats):
    """Pick 2-3 punchy, data-backed achievement badges for reveal & share card."""
    H, B, HB = stats["hard"], stats["behavior"], stats.get("habits", {})
    cb = stats.get("claude_ban") or {}
    mb = stats.get("mail_billing") or {}
    badges = []

    ban_n = cb.get("ban_count", 0)
    if ban_n >= 3:
        badges.append({"tag": f"Anthropic 风控 VIP ×{ban_n}", "tone": "red", "reason": f"一年被 Claude 封过 {ban_n} 次还越战越勇", "score": 98})
    elif ban_n >= 1:
        badges.append({"tag": f"Claude 封号幸存者 ×{ban_n}", "tone": "red", "reason": f"经历 {ban_n} 次风控洗礼，账号虽死习惯还在", "score": 92})
    elif stats.get("mail_scanned") and ("claude-code" in (stats.get("coverage", {}).get("sources") or {}) or any(v.get("id") == "anthropic" for v in mb.get("by_vendor", []))):
        badges.append({"tag": "Anthropic 漏网之鱼", "tone": "lime", "reason": "重度用 Claude 却 0 次被封，堪称玄学", "score": 76})

    if mb.get("paid_vendor_count", 0) >= 4:
        badges.append({"tag": "AI 全家桶赞助商", "tone": "hot", "reason": f"真金白银订阅过 {mb['paid_vendor_count']} 家 AI 厂商", "score": 88})
    if mb.get("roi_multiple") and mb["roi_multiple"] >= 2.5:
        badges.append({"tag": f"回本 {mb['roi_multiple']}× 宗师", "tone": "lime", "reason": "包月费用被你用出了包场的架势", "score": 85})
    elif H.get("plan_multiple") and H["plan_multiple"] < 0.8 and H.get("plan_usd_per_month"):
        badges.append({"tag": "AI 赛博慈善家", "tone": "cold", "reason": "钱没少交，用量没跑满，纯纯的真爱", "score": 80})

    if (B.get("night_session_share") or 0) >= 0.2:
        badges.append({"tag": "凌晨守夜人", "tone": "hot", "reason": f"{round(B['night_session_share'] * 100)}% 的对话发生在 0–5 点", "score": 84})
    if HB.get("minimal") and HB["minimal"].get("share", 0) >= 0.12:
        badges.append({"tag": "一字指令暴君", "tone": "lime", "reason": f"发过 {HB['minimal']['count']} 次一两个字的极简指令", "score": 82})
    if HB.get("left_on_read") and HB["left_on_read"].get("days", 0) >= 3:
        badges.append({"tag": "已读不回宗师", "tone": "cold", "reason": f"把 AI 晾在对话框 {HB['left_on_read']['days']:g} 天才回", "score": 81})
    if HB.get("handsfree") and HB["handsfree"].get("minutes", 0) >= 30:
        badges.append({"tag": "赛博甩手掌柜", "tone": "lime", "reason": f"一句短话让 AI 干了 {HB['handsfree']['minutes']} 分钟", "score": 79})
    if B.get("projects_opened", 0) >= 5 and B.get("projects_shipped", 0) == 0:
        badges.append({"tag": "赛博蓝翔挖掘机", "tone": "cold", "reason": f"开了 {B['projects_opened']} 个坑，主打一个重在参与", "score": 75})
    if (B.get("rage_words_total", 0) + B.get("interrupts", 0)) >= 20:
        badges.append({"tag": "AI 工伤制造机", "tone": "red", "reason": f"全年暴躁输出 {B['rage_words_total']} 次、打断 {B['interrupts']} 次", "score": 77})
    if stats.get("surprises", {}).get("soft_side", {}).get("thanks_messages", 0) == 0 and B.get("prompts", 0) >= 50:
        badges.append({"tag": "零声谢谢冷酷甲方", "tone": "hot", "reason": "一次谢谢都没说过，绝不给模型多余情绪价值", "score": 74})
    if HB.get("farewell") and HB["farewell"].get("goodnights", 0) >= 2:
        badges.append({"tag": "赛博温柔人", "tone": "lime", "reason": f"对 AI 说过 {HB['farewell']['goodnights']} 次晚安", "score": 72})

    badges.sort(key=lambda x: -x["score"])
    return [{"tag": b["tag"], "tone": b["tone"], "reason": b["reason"]} for b in badges[:3]]


# ---------------------------------------------------------------- ranking

def rank(stats):
    """One ordered list of every page that *could* go in the report, best surprise first.

    Habit pages carry their own score. Older moment pages get one here, from the same idea:
    specific (date, time, own words) and self-revealing beats big-but-generic.
    """
    H, X, B = stats.get("habits", {}), stats.get("surprises", {}), stats["behavior"]
    sc = {k: v["score"] for k, v in H.items()}
    cb = stats.get("claude_ban")
    if cb is not None:
        ls = cb.get("local_signals") or {}
        if cb.get("ban_count", 0) >= 1 or ls.get("account_switches", 0) >= 1:
            sc["claude_ban"] = _clip(86 + 4 * max(1, cb.get("ban_count", 0)), hi=98)
        elif "claude-code" in (stats.get("coverage", {}).get("sources") or {}) or \
             any(v.get("id") == "anthropic" for v in (stats.get("mail_billing") or {}).get("by_vendor", [])):
            sc["claude_ban"] = 68
    if X.get("weird"):
        sc["weird"] = X["weird"]["score"]
    if X.get("short_sleep"):
        sc["sleep"] = _clip(80 - 4 * X["short_sleep"]["gap_hours"])
    if X.get("loop") and X["loop"]["count"] >= 3:
        sc["loop"] = _clip(38 + 6 * X["loop"]["count"], hi=85)
    if X.get("one_night_project"):
        sc["one_night"] = 58
    L = X.get("longest_sitting")
    if L and L["hours"] >= 3:
        sc["marathon"] = _clip(36 + 3 * L["hours"] + (12 if L["sunrise"] else 0), hi=85) - (12 if "replay" in H else 0)
    if X.get("keywords"):
        sc["keyword"] = 42
    if X.get("first_pr"):
        sc["first_pr"] = 30
    if len([a for a in X.get("agents", []) if a["sessions"]]) >= 3:
        sc["agents"] = min(55, 30 + 5 * len(X["agents"]))
    if B.get("nag"):
        sc["nag"] = _clip(36 + 3 * B["nag"]["count"], hi=85)
    you, ai = B.get("user_says_you_right", 0), B.get("ai_says_you_right", 0)
    if you or ai:
        sc["duel"] = 62 if ai >= 3 and you == 0 else 40
    m = B.get("meltdown_day") or {}
    if m.get("score"):
        sc["meltdown"] = _clip(36 + 3 * m["score"], hi=80) - (30 if "replay" in H else 0)
    sc["trio"] = 40
    sc["graveyard"] = 55 if B.get("abandoned") else 30
    sc["power"] = 30
    if B.get("sessions_automated"):
        sc["overtime"] = 35
    return [{"kind": k, "score": v} for k, v in sorted(sc.items(), key=lambda kv: -kv[1])]
