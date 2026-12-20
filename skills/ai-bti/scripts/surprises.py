"""Mine the "原来我还有这一面" moments from parsed sessions.

Each finding is a small fact with a date, a time and (redacted) words, the kind of detail that makes
someone stop and screenshot: the first sentence you ever typed to an AI, the night you slept six hours,
the phrase you sent five times in a row, the project you only spent one night with.

mine(...) returns a dict; analyze.py stores it under stats["surprises"]. Every value is computed.
"""
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta

AGENT_NAMES = {"claude-code": "Claude Code", "codex": "Codex", "gemini-cli": "Gemini CLI", "kimi-code": "Kimi Code",
               "deepseek-harness": "DeepSeek", "antigravity": "Antigravity"}
WEEKDAYS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
HOLIDAYS = {"01-01": "元旦", "02-14": "情人节", "03-08": "妇女节", "05-01": "劳动节", "05-20": "520", "06-01": "儿童节",
            "08-08": "七夕附近", "09-10": "教师节", "10-01": "国庆", "10-24": "程序员节", "11-11": "双十一",
            "12-24": "平安夜", "12-25": "圣诞节", "12-31": "跨年夜"}
STOP = set("这个 那个 一个 我们 你们 他们 什么 怎么 就是 还是 然后 因为 所以 如果 但是 可以 现在 已经 没有 不是 这样 那样 自己 一下 需要 应该 看看 一些 时候 进行 里面 这些 那些 的话 是否 或者 以及 而且 不要 可能 其实 直接 帮我 给我 我的 你的 一样 比如 这里 那里 只是 还有 之后 之前 问题 的时候 一个是 我想 我觉得 觉得 不能 能够 是不是 有没有 要求 内容 部分 方式 情况 继续".split())


def _norm(t):
    return re.sub(r"[\s。！!？?，,~～…\.]+$", "", t.strip().lower())


def weird_requests(sessions, year, redact, cfg, secret_patterns):
    """Rank short requests. Leave room for the agent to spot jokes outside the rule list."""
    request, exclude, cues = (re.compile(cfg[k], re.I) for k in ("request", "exclude", "cues"))
    unique = {}
    for s in sessions:
        if s.get("subagent") or s.get("automated"):
            continue
        for p in s["prompts"]:
            # Sessions can cross New Year. A missing timestamp falls back to session start elsewhere.
            if not p.get("ts") or p.get("pastes"):
                continue
            ts = p["ts"]
            dt = (datetime.fromisoformat(ts) if isinstance(ts, str) else ts).astimezone()
            text = p["text"].strip()
            if dt.year != year or not cfg["min_chars"] <= len(text) <= cfg["max_chars"] or exclude.search(text):
                continue
            if not request.search(text) or redact(text, cfg["max_chars"]) != text:
                continue
            if any(rx.search(text) for _, rx in secret_patterns):
                continue
            key = _norm(text)
            if key not in unique or dt < unique[key][0]:
                unique[key] = (dt, text)

    # Rare word pairs help surface one-off requests, but rarity alone never triggers a page.
    def terms(text):
        return set(re.findall(r"(?=([一-鿿]{2}|\b[a-z]{3,}\b))", text))

    freq = Counter(term for key in unique for term in terms(key))
    ranked = []
    for key, (dt, text) in unique.items():
        words = terms(key)
        rarity = sum(1 / freq[w] for w in words) / max(1, len(words))
        rule = max((r for r in cfg["rules"] if all(re.search(rx, key, re.I) for rx in r["all"])),
                   key=lambda r: r["score"], default=None)
        score = rule["score"] if rule else round(30 * rarity) + (40 if cues.search(key) else 0)
        ranked.append({"date": dt.strftime("%Y-%m-%d"), "time": dt.strftime("%H:%M"),
                       "text": text, "score": score,
                       "note": rule["note"] if rule else "当时敲下这句话，你自己笑了吗？"})
    ranked.sort(key=lambda q: (-q["score"], q["date"], q["time"], q["text"]))
    return ranked[:cfg["max_candidates"]]


def mine(sessions, prompts, projects, redact, polite_words, now):
    out = {}
    # every prompt with its session, in time order
    P = sorted(((p, s) for s in sessions for p in s["prompts"]), key=lambda ps: ps[0]["dt"])
    if not P:
        return out

    # 1. 初遇：the very first sentence typed to any AI in this window
    p0, s0 = P[0]
    out["first_met"] = {"date": p0["dt"].strftime("%Y-%m-%d"), "time": p0["dt"].strftime("%H:%M"),
                        "weekday": WEEKDAYS[p0["dt"].weekday()], "agent": AGENT_NAMES.get(s0["source"], s0["source"]),
                        "project": s0["project"], "text": redact(p0["text"], 40),
                        "days_since": (now.date() - p0["dt"].date()).days}

    # 2. 你的 AI 们：who you talked to, tokens consumed, and when you first met each
    ag = defaultdict(lambda: {"sessions": 0, "prompts": 0, "tokens": 0, "first": None})
    for s in sessions:
        a = ag[s["source"]]
        a["sessions"] += 1
        a["prompts"] += len(s["prompts"])
        for u in (s.get("usage") or {}).values():
            a["tokens"] += sum(int(u.get(k, 0)) for k in ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h"))
        a["first"] = min(filter(None, [a["first"], s["start_dt"]]))
    tot_ag_tok = sum(v["tokens"] for v in ag.values())
    out["agents"] = sorted([{
        "source": k,
        "name": AGENT_NAMES.get(k, k),
        "sessions": v["sessions"],
        "prompts": v["prompts"],
        "tokens": v["tokens"],
        "token_share": round(v["tokens"] / tot_ag_tok, 4) if tot_ag_tok else 0.0,
        "first": v["first"].strftime("%Y-%m-%d"),
    } for k, v in ag.items()], key=lambda a: (-a["tokens"], -a["prompts"], -a["sessions"]))

    # 3. 日历：prompts per day, longest streak
    per_day = Counter(p["dt"].date() for p, _ in P)
    d0, d1 = min(per_day), max(per_day)
    days = [(d0 + timedelta(i)) for i in range((d1 - d0).days + 1)]
    best = cur = (None, 0)
    for d in days:
        cur = (cur[0] if cur[1] else d, cur[1] + 1) if per_day.get(d) else (None, 0)
        if cur[1] > best[1]:
            best = cur
    out["calendar"] = {"days": [{"date": d.isoformat(), "prompts": per_day.get(d, 0)} for d in days],
                       "active_days": len(per_day), "span_days": len(days),
                       "longest_streak": {"days": best[1], "start": best[0].isoformat() if best[0] else None,
                                          "end": (best[0] + timedelta(best[1] - 1)).isoformat() if best[0] else None},
                       "busiest": {"date": max(per_day, key=per_day.get).isoformat(), "prompts": max(per_day.values())}}

    # 4. 星期和时段
    wd = Counter(p["dt"].weekday() for p, _ in P)
    wd_list = [wd.get(i, 0) for i in range(7)]
    out["weekday"] = {"counts": wd_list, "favorite": WEEKDAYS[wd_list.index(max(wd_list))],
                      "least": WEEKDAYS[wd_list.index(min(wd_list))], "weekend_prompts": wd_list[5] + wd_list[6],
                      "weekend_share": round((wd_list[5] + wd_list[6]) / len(P), 3)}
    hrs = Counter(p["dt"].hour for p, _ in P)
    ph = max(range(24), key=lambda h: hrs.get(h, 0))
    out["peak_hour"] = {"hour": ph, "label": f"{ph:02d}:00–{(ph + 1) % 24:02d}:00", "prompts": hrs.get(ph, 0),
                        "share": round(hrs.get(ph, 0) / len(P), 3)}

    # 5. 深夜：distinct nights you were up past midnight (a 01:00 prompt belongs to the night before)
    nights = {(p["dt"] - timedelta(hours=5)).date() for p, _ in P if p["dt"].hour < 5}
    out["late_nights"] = {"nights": len(nights), "prompts_00_05": sum(1 for p, _ in P if p["dt"].hour < 5)}

    # 6. 只睡了几个小时：the shortest gap between a late stop and the next morning's first message
    short_sleep = None
    for (a, sa), (b, sb) in zip(P, P[1:]):
        gap = (b["dt"] - a["dt"]).total_seconds() / 3600
        late = a["dt"].hour >= 23 or a["dt"].hour < 5
        if late and 3 <= gap <= 8 and 5 <= b["dt"].hour <= 13:
            if not short_sleep or gap < short_sleep["gap_hours"]:
                short_sleep = {"stop": a["dt"].strftime("%m-%d %H:%M"), "back": b["dt"].strftime("%m-%d %H:%M"),
                               "gap_hours": round(gap, 2), "gap_label": f"{int(gap)} 小时 {int(gap * 60 % 60)} 分",
                               "last_words": redact(a["text"], 36), "first_words": redact(b["text"], 36)}
    out["short_sleep"] = short_sleep

    # 7. 最长的一次：one session from start to finish
    human = [s for s in sessions if s["prompts"]]
    best_run = None
    for i in range(len(P)):  # stretches of your own messages with no gap over 90 minutes
        j = i
        while j + 1 < len(P) and (P[j + 1][0]["dt"] - P[j][0]["dt"]).total_seconds() <= 5400:
            j += 1
        if j > i and (i == 0 or (P[i][0]["dt"] - P[i - 1][0]["dt"]).total_seconds() > 5400):
            dur = (P[j][0]["dt"] - P[i][0]["dt"]).total_seconds() / 3600
            if not best_run or dur > best_run[2]:
                best_run = (i, j, dur)
    if best_run:
        i, j, dur = best_run
        a, b = P[i][0]["dt"], P[j][0]["dt"]
        out["longest_sitting"] = {"start": a.strftime("%m-%d %H:%M"), "end": b.strftime("%m-%d %H:%M"), "hours": round(dur, 1),
                                  "messages": j - i + 1, "projects": sorted({P[k][1]["project"] for k in range(i, j + 1)}),
                                  "crossed_midnight": a.date() != b.date(), "sunrise": a.date() != b.date() and b.hour >= 5}

    # 8. 单曲循环：the same short message sent again and again
    loop = None
    for s in human:
        run, prev = 1, None
        for p in s["prompts"]:
            t = _norm(p["text"])
            run = run + 1 if t and t == prev and len(t) <= 20 else 1
            prev = t
            if run >= 2 and (not loop or run > loop["count"]):
                loop = {"text": redact(p["text"], 20), "count": run, "kind": "连续", "date": p["dt"].strftime("%m-%d"),
                        "time": p["dt"].strftime("%H:%M"), "project": s["project"]}
    by_day_phrase = Counter((p["dt"].date(), _norm(p["text"])) for p, _ in P if len(_norm(p["text"])) <= 12 and _norm(p["text"]))
    if by_day_phrase:
        (d, t), c = by_day_phrase.most_common(1)[0]
        if c >= 3 and (not loop or c > loop["count"] + 1):
            loop = {"text": t, "count": c, "kind": "同一天", "date": d.strftime("%m-%d"), "time": None, "project": None}
    out["loop"] = loop

    # 9. 心软的一面：thanks, apologies, "你说得对"
    pol = Counter()
    first_thanks = None
    thanks_rx = re.compile(r"(谢谢|感谢|多谢|辛苦了|辛苦啦|thanks|thank you|thx|麻烦你了)", re.I)
    thanks_n = 0
    for p, s in P:
        for w in polite_words:
            if w.lower() in p["text"].lower():
                pol[w] += 1
        if thanks_rx.search(p["text"]):
            thanks_n += 1
            if not first_thanks:
                first_thanks = {"date": p["dt"].strftime("%m-%d"), "time": p["dt"].strftime("%H:%M"), "text": redact(p["text"], 36)}
    out["soft_side"] = {"thanks_messages": thanks_n, "polite_total": sum(pol.values()), "polite_top": pol.most_common(4), "first_thanks": first_thanks,
                        "ai_apologies": sum(s["ai_apologies"] for s in sessions),
                        "ai_says_you_right": sum(s["ai_you_right"] for s in sessions),
                        "you_say_you_right": sum(1 for p, _ in P if re.search(r"(你说得对|你说的对|有道理)", p["text"]))}

    # 10. 猜一猜：your most-sent short message, with three wrong answers
    shorts = Counter(_norm(p["text"]) for p, _ in P if 0 < len(_norm(p["text"])) <= 8)
    if shorts:
        word, n = shorts.most_common(1)[0]
        if n >= 3:
            opts = sorted({n, max(1, round(n * .4)), n * 2 + 1, n * 3 + 2})
            out["quiz"] = {"kind": "phrase", "word": word, "answer": n, "options": opts[:4]}

    # 11. 年度关键词：CJK 2-4 grams, counted once per message, minus filler words
    grams = Counter()
    for p, _ in P:
        txt = re.sub(r"\[粘贴\]", "", p["text"])
        seen = set()
        for run in re.findall(r"[一-鿿]{2,}", txt):
            for n in (2, 3, 4):
                for i in range(len(run) - n + 1):
                    g = run[i:i + n]
                    if g not in STOP and not any(st in g for st in ("这个", "那个", "一下", "我们", "你们", "什么", "可以", "就是")):
                        seen.add(g)
        grams.update(seen)
    ranked, picked = sorted(grams.items(), key=lambda kv: -(kv[1] * (1 + .25 * (len(kv[0]) - 2)))), []
    for g, c in ranked:
        if c < 3:
            break
        if any(g in q or q in g for q, _ in picked):
            continue
        picked.append((g, c))
        if len(picked) == 6:
            break
    if picked:
        kw = picked[0][0]
        ex = next((p for p, _ in reversed(P) if kw in p["text"]), None)
        out["keywords"] = {"top": [{"word": g, "messages": c} for g, c in picked],
                           "example": {"date": ex["dt"].strftime("%m-%d %H:%M"), "text": redact(ex["text"], 44)} if ex else None}

    # 12. 一夜情项目：all its talk fits in one day, and you never came back
    real = [p for p in projects if not p["name"].startswith("（") and p["prompts"] > 0]
    once = [p for p in real if p["first"] == p["last"] and p["idle_days"] >= 2]
    if once:
        o = min(once, key=lambda p: p["first"])
        last = next((pp for pp, ss in reversed(P) if ss["project"] == o["name"]), None)
        out["one_night_project"] = {"name": o["name"], "date": o["first"], "prompts": o["prompts"], "idle_days": o["idle_days"],
                                    "last_words": redact(last["text"], 36) if last else None}

    # 13. 第一次让 AI 提 PR
    pr_sessions = sorted((s for s in sessions if s["pr_links"]), key=lambda s: s["start_dt"])
    if pr_sessions:
        f = pr_sessions[0]
        out["first_pr"] = {"date": f["start_dt"].strftime("%m-%d"), "time": f["start_dt"].strftime("%H:%M"), "project": f["project"],
                           "total_prs": len({u for s in sessions for u in s["pr_links"]})}

    # 14. 节日也在：fixed-date holidays and weekends
    hol = Counter()
    for p, _ in P:
        k = p["dt"].strftime("%m-%d")
        if k in HOLIDAYS:
            hol[(k, HOLIDAYS[k])] += 1
    out["holidays"] = [{"date": k, "name": n, "prompts": c} for (k, n), c in sorted(hol.items())]

    # 15. 年度项目：the one you talked to most, and how long you've known it
    by_proj = Counter(s["project"] for p, s in P if not s["project"].startswith("（"))
    if by_proj:
        name, n = by_proj.most_common(1)[0]
        pj = next(p for p in projects if p["name"] == name)
        firstp = next(pp for pp, ss in P if ss["project"] == name)
        g = pj.get("git") or {}
        out["top_project"] = {"name": name, "prompts": n, "share": round(n / len(P), 3), "sessions": pj["sessions"],
                              "met": firstp["dt"].strftime("%Y-%m-%d"), "days_known": (now.date() - firstp["dt"].date()).days,
                              "commits": g.get("commits", 0), "ai_commits": g.get("ai_coauthored_commits", 0),
                              "first_words": redact(firstp["text"], 36),
                              "runners_up": [{"name": k, "prompts": v} for k, v in by_proj.most_common(4)[1:]]}

    # 15b. fallback quiz: how many of your commits did the AI write?
    if "quiz" not in out and out.get("top_project", {}).get("commits", 0) >= 10:
        tp = out["top_project"]
        n, c = tp["ai_commits"], tp["commits"]
        opts = sorted({n, round(c * .1), round(c * .4), c})
        out["quiz"] = {"kind": "ai_commits", "project": tp["name"], "commits": c, "answer": n, "options": opts[:4]}

    # 16. 写给 AI 的最长一段话
    lp, ls = max(P, key=lambda ps: len(ps[0]["text"]))
    out["longest_message"] = {"chars": len(lp["text"]), "date": lp["dt"].strftime("%m-%d %H:%M"), "project": ls["project"],
                              "opening": redact(lp["text"], 28)}
    return out
