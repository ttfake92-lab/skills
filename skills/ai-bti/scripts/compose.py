"""Build out/story.json, the page-by-page script of the interactive report, from stats + surprises + visuals.

Every number on every page is filled in here from out/stats.json, so the copy can be rewritten freely
(by the LLM or by hand) without a number ever being made up. Pages whose data is missing are skipped.

Text markup in "lines": {{x}} highlights x. Each line is revealed one after another.
Line styles: "k" kicker (small, dim), "h" headline, "b" body, "q" quote, "n" footnote.

Usage: python3 scripts/compose.py [--out out] [--verdicts out/verdicts.json]
  verdicts.json (optional, written after asking the user about revenue): {"project": "自产自销", ...}
"""
import argparse
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))
STAMPS = {"印钞机": "💰", "小卖部": "🏪", "自产自销": "🏠", "毛坯房": "🧱", "赛博烂尾楼": "🏚️", "数字堆肥": "🍂"}
# 骨架页：每个人都有，撑起"从门进去、从核心出来"的旅程。
# power（耗电）和 rank（超过了多少人）是调侃型硬数字，每个人都有，也最适合截图转发。
SKELETON = ["first_met", "agents", "reread", "receipt", "power", "rank", "night", "wall", "top_project", "dig", "letter", "reveal", "summary"]
# 其余页进"惊喜池"，按 stats["highlights"] 的惊喜分挑前 N 个（--picks），每个人挑出来的都不一样。
# ACT 决定挑出来的页在旅程里站哪：相遇 → 你没发现的自己 → 硬核账单 → 那些夜晚 → 作品 → 告别。
ACT = {
    "first_met": 0, "agents": 1, "capsule": 2,
    "catchphrase": 10, "minimal": 11, "boss": 12, "nickname": 13, "reply_speed": 14, "left_on_read": 15,
    "handsfree": 16, "error_feeder": 17, "regret": 18, "cheer": 19, "words": 20, "loop": 21, "nag": 22, "duel": 23, "keyword": 24,
    "weird": 25, "reread": 30, "receipt": 31, "power": 32, "overtime": 33, "rank": 34, "claude_ban": 35,
    "night": 40, "day_night": 41, "sleep": 42, "marathon": 43, "replay": 44, "meltdown": 45, "rage_hour": 46, "trio": 47, "farewell": 48,
    "wall": 50, "top_project": 51, "one_night": 52, "hopping": 53, "graveyard": 54, "dig": 55, "first_pr": 56,
    "letter": 60, "reveal": 70, "summary": 71,
}
DEFAULT_STAMP = {"上线运营": "自产自销", "在建": "自产自销", "毛坯": "毛坯房", "只聊没写": "数字堆肥", "烂尾": "赛博烂尾楼"}


def yi(n):
    if n >= 1e8:
        return f"{n / 1e8:.1f}".rstrip("0").rstrip(".") + " 亿"
    if n >= 1e4:
        return f"{n / 1e4:.0f} 万"
    return str(n)


def md(date):  # "2026-11-16" or "11-16 01:49" -> "11 月 16 日"
    d = date.split(" ")[0].split("-")
    m, day = (d[1], d[2]) if len(d) == 3 else (d[0], d[1])
    return f"{int(m)} 月 {int(day)} 日"


def pct(x, nd=1):
    return f"{x * 100:.{nd}f}".rstrip("0").rstrip(".") + "%"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "..", "out"))
    ap.add_argument("--verdicts", default=None)
    ap.add_argument("--pages", default=None, help="comma list of page kinds, in order (default: skeleton + top --picks by surprise score)")
    ap.add_argument("--extra", default=None, help="spare pages to add on top of the picks, e.g. keyword,calendar")
    ap.add_argument("--picks", type=int, default=6, help="how many surprise pages to pick by score (default 6)")
    ap.add_argument("--weird", type=int, help="use the Nth weird_candidates quote (1-based), 0 to skip, default: automatic")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    S = json.load(open(os.path.join(out, "stats.json")))
    V = json.load(open(os.path.join(out, "visuals.json"))) if os.path.exists(os.path.join(out, "visuals.json")) else {"projects": {}}
    vpath = a.verdicts or os.path.join(out, "verdicts.json")
    verdicts = json.load(open(vpath)) if os.path.exists(vpath) else {}
    personas_by_code = load_personas(os.path.join(HERE, "..", "references", "personas.json"))

    cov, H, B, X = S["coverage"], S["hard"], S["behavior"], S.get("surprises", {})
    HB = S.get("habits", {})
    score = {h["kind"]: h["score"] for h in S.get("highlights", [])}
    ann = S.get("annualized") or {}
    P_ = S["persona"]
    code = P_.get("code") or P_.get("type") or "SSSI"
    fb = personas_by_code.get(code, {})
    pillars = P_.get("pillars") or fb.get("pillars") or list(code[:4])
    tname = P_.get("name") or fb.get("name") or code
    tquote = P_.get("quote") or fb.get("quote") or ""
    tverdict = P_.get("verdict") or fb.get("verdict") or ""
    ai_review = P_.get("ai_review") or fb.get("ai_review") or ""
    partner = P_.get("partner") or fb.get("partner") or ""
    pimage = P_.get("image") or fb.get("image") or ""
    preason = P_.get("reason") or ""
    is_hidden = bool(P_.get("is_hidden"))
    overridden_from = P_.get("overridden_from")
    vis = V["projects"]
    pages = []

    def page(kind, mood, lines, **data):
        pages.append({"id": f"{len(pages):02d}-{kind}", "kind": kind, "mood": mood, "lines": lines, **data})

    # --- 初遇 ---
    if X.get("first_met"):
        f = X["first_met"]
        page("first_met", "dawn", [
            {"s": "k", "t": f"{f['date'][:4]} 年 {md(f['date'])} · {f['weekday']} {f['time']}"},
            {"s": "h", "t": f"你第一次向 {{{{{f['agent']}}}}} 发出提问"},
            {"s": "q", "t": f["text"]},
            {"s": "b", "t": f"从这句开始，转眼已经并肩走过了 {{{{{f['days_since']}}}}} 天"},
        ], **f)
    # --- 你的 AI 军团 + 最爱模型 & 最爱 Agent ---
    ags = [x for x in X.get("agents", []) if x["sessions"]]
    if ags:
        fav = S.get("favorites") or {}
        fm = fav.get("favorite_model")
        fa = fav.get("favorite_agent")
        ag_rows = [dict(x, tokens_label=yi(x.get("tokens") or 0) if x.get("tokens") else "仅记录步数") for x in ags]
        fm_out = dict(fm, tokens_label=yi(fm["tokens"])) if fm else None
        fa_out = dict(fa, tokens_label=yi(fa.get("tokens") or 0) if fa.get("tokens") else "") if fa else None
        top = ags[0]
        page("agents", "violet", [
            {"s": "k", "t": "你的 AI 军团"},
            {"s": "h", "t": f"这一年，你调动过 {{{{{len(ags)}}}}} 个 AI Agent"},
            {"s": "b", "t": f"烧掉最多算力的是 {{{{{top['name']}}}}}（{yi(top.get('tokens') or 0)} token）" if top.get("tokens") else f"陪你最久的是 {{{{{top['name']}}}}}（{top['prompts']} 句对话）"},
            {"s": "n", "t": "网页版聊天记录留在云端，尚未计入本地账本" if cov.get("unreadable_sources") else "全部由本机多终端会话汇总"},
        ], agents=ag_rows, favorite_model=fm_out, favorite_agent=fa_out, top_models=[dict(m, tokens_label=yi(m["tokens"])) for m in (fav.get("top_models") or [])])
    # --- 日历 ---
    cal = X.get("calendar")
    if cal:
        ls = cal["longest_streak"]
        page("calendar", "mint", [
            {"s": "k", "t": f"{cal['span_days']} 天里"},
            {"s": "h", "t": f"有 {{{{{cal['active_days']}}}}} 天，你都在和 AI 写东西"},
            {"s": "b", "t": f"最长连着 {{{{{ls['days']}}}}} 天没停" if ls["days"] >= 3 else ""},
            {"s": "n", "t": f"{md(cal['busiest']['date'])}你说了 {cal['busiest']['prompts']} 句，是最上头的一天"},
        ], days=cal["days"], busiest=cal["busiest"]["date"])
    # --- 时段 ---
    if X.get("peak_hour"):
        ph = X["peak_hour"]
        page("clock", "ocean", [
            {"s": "k", "t": "你最常找 AI 的时间"},
            {"s": "h", "t": f"{{{{{ph['label']}}}}}"},
            {"s": "b", "t": f"这一个小时，占了你全部发言的 {{{{{pct(ph['share'])}}}}}"},
        ], hours=B["hour_histogram"], peak=ph["hour"])
    # --- 最晚的一句 ---
    if B.get("latest_prompt"):
        lp, ln = B["latest_prompt"], X.get("late_nights", {})
        page("latest", "night", [
            {"s": "k", "t": md(lp["time"])},
            {"s": "h", "t": f"{{{{{lp['time'].split(' ')[1]}}}}}，你还没睡"},
            {"s": "q", "t": lp["text"], "hold": True},
            {"s": "n", "t": f"这段时间，有 {ln.get('nights', 0)} 个夜晚你过了 0 点还在" if ln.get("nights") else ""},
        ], time=lp["time"].split(" ")[1])
    # --- 只睡了几小时 ---
    if X.get("short_sleep"):
        z = X["short_sleep"]
        page("sleep", "night", [
            {"s": "k", "t": f"{md(z['stop'])} {z['stop'].split(' ')[1]}，你才放下电脑"},
            {"s": "h", "t": f"{{{{{z['back'].split(' ')[1]}}}}}，你又回来了"},
            {"s": "b", "t": f"中间只隔了 {{{{{z['gap_label']}}}}}"},
            {"s": "q", "t": z["first_words"]},
        ], **z)
    # --- 最长一口气 ---
    if X.get("longest_sitting") and X["longest_sitting"]["hours"] >= 2:
        L = X["longest_sitting"]
        page("marathon", "ember", [
            {"s": "k", "t": f"{md(L['start'])} {L['start'].split(' ')[1]} → {md(L['end']) if L['crossed_midnight'] else ''} {L['end'].split(' ')[1]}"},
            {"s": "h", "t": f"你一口气和 AI 聊了 {{{{{L['hours']}}}}} 小时"},
            {"s": "b", "t": f"{{{{{L['messages']}}}}} 句话，中间没有超过一个半小时的空档"},
            {"s": "n", "t": "天都亮了" if L["sunrise"] else ("跨过了零点" if L["crossed_midnight"] else "")},
        ], **L)
    # --- token ---
    page("tokens", "violet", [
        {"s": "k", "t": "一共用掉"},
        {"s": "big", "t": yi(H["tokens_total"]).replace(" 亿", ""), "unit": "亿 token" if H["tokens_total"] >= 1e8 else "token"},
        {"s": "b", "t": f"其中 {{{{{pct(H['cache_read_share'])}}}}} 是 AI 在一遍遍重读你的代码"},
        {"s": "n", "t": f"真正写出来的，只有 {pct(H['output_share'])}"},
    ], cache_share=H["cache_read_share"], output_share=H["output_share"])
    # --- 账单 ---
    bill_lines = [{"s": "k", "t": "按 API 价折合"}, {"s": "big", "t": f"{H['api_equivalent_usd']:,.2f}", "pre": "$"}]
    if H.get("plan_multiple"):
        bill_lines.append({"s": "b", "t": f"月均是订阅费的 {{{{{H['plan_multiple']}}}}} 倍，这波薅到了"})
    if ann:
        bill_lines.append({"s": "n", "t": f"按这个速度，一年是 ${ann['api_equivalent_usd']:,}"})
    page("bill", "gold", bill_lines, usd=H["api_equivalent_usd"], plan=H.get("plan_usd_per_month"), month=H["api_equivalent_usd_per_month"])
    # --- 电 ---
    e, eq = H["energy_kwh_estimate"], H["energy_equivalents_mid"]
    page("energy", "ember", [
        {"s": "k", "t": "估算耗电"},
        {"s": "big", "t": f"{e['mid']:.1f}", "pre": "≈", "unit": "度"},
        {"s": "b", "t": f"够烧 {{{{{eq.get('kettle_boil_1_5L', 0):.0f}}}}} 壶开水"},
        {"s": "n", "t": f"量级估算，区间 {e['low']:.1f}–{e['high']:.0f} 度"},
    ], kettles=round(eq.get("kettle_boil_1_5L", 0)))
    # --- AI 值夜班 ---
    if B.get("sessions_automated"):
        page("overtime", "night", [
            {"s": "k", "t": "你睡觉的时候"},
            {"s": "h", "t": f"AI 替你值了 {{{{{B['sessions_automated']}}}}} 次班"},
            {"s": "n", "t": f"没有一句人话，全靠定时任务，花了 ${B['automated_cost_usd']}"},
        ], n=B["sessions_automated"])
    # --- 作品墙 ---
    wall = [dict(v, project=k) for k, vs in vis.items() for v in vs]
    real = [p for p in S["projects"] if not p["name"].startswith("（")]
    if wall:
        page("wall", "violet", [
            {"s": "k", "t": "这些画面"},
            {"s": "h", "t": "是你和 AI 一起做出来的"},
            {"s": "n", "t": "点一下可以藏起来，导出时不会出现"},
        ], visuals=wall)
    # --- 年度项目（换一个）---
    tp = X.get("top_project")
    if tp:
        def proj_card(name, prompts):
            p = next((x for x in real if x["name"] == name), {})
            g = p.get("git") or {}
            return {"name": name, "prompts": prompts, "visuals": [v["file"] for v in vis.get(name, [])][:3],
                    "commits": g.get("commits", 0), "first": p.get("first"), "sessions": p.get("sessions", 0)}
        cards = [proj_card(tp["name"], tp["prompts"])] + [proj_card(r["name"], r["prompts"]) for r in tp["runners_up"]]
        page("top_project", "dawn", [
            {"s": "k", "t": "你的年度项目"},
            {"s": "h", "t": f"{{{{{tp['name']}}}}}"},
            {"s": "b", "t": f"你们 {md(tp['met'])}相遇，你对它说了 {{{{{tp['prompts']}}}}} 句话"},
            {"s": "n", "t": f"占了你全部发言的 {pct(tp['share'], 0)}，" + (f"{tp['commits']} 个 commit" if tp["commits"] else "一个 commit 都没有。光谈恋爱，不领证")},
        ], cards=cards, swap_label="最爱不是它？换一个")
    # --- 只陪了一晚的项目 ---
    if X.get("one_night_project"):
        o = X["one_night_project"]
        page("one_night", "ocean", [
            {"s": "k", "t": "有一个项目"},
            {"s": "h", "t": "你只陪了它一个晚上"},
            {"s": "b", "t": f"{{{{{o['name']}}}}} · {md(o['date'])}"},
            {"s": "q", "t": o["last_words"] or ""},
            {"s": "n", "t": f"这是你对它说的最后一句。之后 {o['idle_days']} 天，再也没打开过"},
        ], **o)
    # --- 第一次 PR ---
    if X.get("first_pr"):
        f = X["first_pr"]
        page("first_pr", "mint", [
            {"s": "k", "t": f"{md(f['date'])} {f['time']}"},
            {"s": "h", "t": "你第一次让 AI 帮你提了 PR"},
            {"s": "b", "t": f"后来一共提了 {{{{{f['total_prs']}}}}} 个"},
        ], **f)
    # --- 年度关键词 ---
    if X.get("keywords"):
        k = X["keywords"]
        page("keyword", "dawn", [
            {"s": "k", "t": "你的年度关键词"},
            {"s": "word", "t": k["top"][0]["word"]},
            {"s": "b", "t": f"{{{{{k['top'][0]['messages']}}}}} 条消息里都有它"},
            {"s": "q", "t": k["example"]["text"] if k.get("example") else ""},
        ], words=k["top"])
    # Only the winning quote enters the story, never the shortlist.
    weird = X.get("weird")
    if a.weird is not None:
        candidates = S.get("weird_candidates", [])
        if not 0 <= a.weird <= len(candidates):
            ap.error(f"--weird must be between 0 and {len(candidates)}")
        weird = candidates[a.weird - 1] if a.weird else None
    if weird:
        score["weird"] = weird["score"]
        page("weird", "ember", [
            {"s": "k", "t": f"{md(weird['date'])} · {weird['time']}"},
            {"s": "h", "t": "年度最离谱请求"},
            {"s": "q", "t": weird["text"]},
            {"s": "n", "t": weird["note"]},
        ])
    # --- 心软的一面 ---
    if X.get("soft_side"):
        s = X["soft_side"]
        if s["thanks_messages"]:
            ft = s["first_thanks"]
            lines = [{"s": "k", "t": "你也有温柔的一面"},
                     {"s": "h", "t": f"你对 AI 说了 {{{{{s['thanks_messages']}}}}} 次谢谢"},
                     {"s": "b", "t": f"第一次是 {md(ft['date'])} {ft['time']}"}, {"s": "q", "t": ft["text"]}]
        else:
            lines = [{"s": "k", "t": "说起来"},
                     {"s": "h", "t": "你一次“谢谢”都没对 AI 说过"},
                     {"s": "b", "t": f"它倒是夸了你 {{{{{s['ai_says_you_right']}}}}} 次“你说得对”" if s["ai_says_you_right"] else "它也没敢多说什么"},
                     {"s": "n", "t": f"你最常说的客气话是“{s['polite_top'][0][0]}”，{s['polite_top'][0][1]} 次" if s["polite_top"] else ""}]
        page("soft", "mint", lines, **{k: v for k, v in s.items() if k != "polite_top"})
    # --- 挖坑填坑 ---
    if real:
        rows = [{"name": p["name"], "tokens": p["tokens"], "status": p["status"],
                 "stamp": verdicts.get(p["name"], DEFAULT_STAMP.get(p["status"], "毛坯房"))} for p in real[:6]]
        for r in rows:
            r["icon"] = STAMPS.get(r["stamp"], "")
        page("projects", "ocean", [
            {"s": "k", "t": "作品鉴定"},
            {"s": "h", "t": f"开了 {{{{{B['projects_opened']}}}}} 个坑，活着 {{{{{B['projects_alive']}}}}} 个"},
            {"s": "n", "t": "主要用户：你自己，和你的 AI" if not any(r["stamp"] in ("印钞机", "小卖部") for r in rows) else "有一个真的在赚钱，凡尔赛了"},
        ], projects=rows, stamps_from_user=bool(verdicts))

    # ===== 好笑的数字（默认阵容的主体）=====
    # --- token：九成以上在重读 ---
    cr_sh = H["cache_read_share"]
    reread_roast = (
        f"其中 {{{{{pct(cr_sh)}}}}} 都在让 AI 一遍遍重读你那坨代码，它比你亲妈还熟你的目录"
        if cr_sh >= .9 else
        f"其中 {{{{{pct(cr_sh)}}}}} 花在反复重读上下文，剩下的才是新写出来的"
    )
    page("reread", "violet", [
        {"s": "k", "t": "一共烧掉"},
        {"s": "big", "t": yi(H["tokens_total"]).replace(" 亿", "").replace(" 万", ""), "unit": ("亿 token" if H["tokens_total"] >= 1e8 else "万 token" if H["tokens_total"] >= 1e4 else "token")},
        {"s": "b", "t": reread_roast},
    ], cache_share=H["cache_read_share"], output_share=H["output_share"], reread=yi(H["tokens"]["cache_read"]),
         written=yi(H["tokens"]["output"]), button="把“重读”划掉",
         after=f"抠掉重读，AI 真正敲出来的其实只有：{pct(H['output_share'])}")
    # --- 账单：邮箱真实掏腰包 + 按 API 价折算 ---
    models = [m for m in H["by_model"] if m.get("cost_usd")]
    mb = S.get("mail_billing") or {}
    lines = [{"s": "k", "t": "按 API 价折算"}, {"s": "big", "t": f"{H['api_equivalent_usd']:,.2f}", "pre": "$"}]
    award = None
    if mb.get("net_spent_usd"):
        roi = mb.get("roi_multiple")
        lines.append({"s": "b", "t": f"邮箱挖出你真金白银花掉 {{{{${mb['net_spent_usd']:,.0f}}}}}（约 ¥{mb['net_spent_cny_est']:,}），喂过 {mb.get('paid_vendor_count', 1)} 家 AI"})
        if roi and roi >= 2.0:
            award = f"按本地 API 价回本 {roi}×，厂商财务部已经把你拉进重点关注名单"
        elif roi and roi >= 1.0:
            award = f"回本 {roi}×，这波不算冤种，至少把订阅费吃回本了"
        elif roi:
            award = f"实付大于本地折算价（{roi}×），纯纯给硅谷发爱心中转站"
    elif H.get("plan_usd_per_month"):
        lines.append({"s": "b", "t": f"你每月付 {{{{${H['plan_usd_per_month']:,.0f}}}}}，按 API 价月均薅了 {{{{${H['api_equivalent_usd_per_month']:,.0f}}}}}"})
        if (H.get("plan_multiple") or 0) >= 1.2 and H.get("vendor"):
            award = f"{H['vendor']} 年会应该给你颁个“最能吃自助餐奖”"
        elif (H.get("plan_multiple") or 0) < 1:
            award = f"倒贴了 {H['vendor'] or 'AI 公司'}，你是资本家最爱的优质续费用户"
    if ann:
        lines.append({"s": "n", "t": f"按这个手速折算全年，API 账单得有 ${ann['api_equivalent_usd']:,}"})
    page("receipt", "gold", lines, items=[{"model": m["model"], "usd": m["cost_usd"], "tokens": yi(m["tokens"])} for m in models[:4]],
         mail_billing=mb if mb.get("net_spent_usd") else None,
         unpriced=yi(H["unpriced_tokens"]) if H.get("unpriced_tokens") else None, plan=H.get("plan_usd_per_month"),
         month=H["api_equivalent_usd_per_month"], multiple=mb.get("roi_multiple") or H.get("plan_multiple"), award=award)
    # --- 电：估算 + 区间 + 换单位 ---
    eqs = H.get("energy_equivalents") or {}
    units = [dict(eqs[k], key=k) for k in ("kettle_boil_1_5L", "phone_full_charge", "aircon_1h_1_5hp", "ebike_full_charge") if k in eqs]
    if units:
        e = H["energy_kwh_estimate"]
        page("power", "ember", [
            {"s": "k", "t": "估算耗电（量级估算，别较真）"},
            {"s": "big", "t": f"{e['mid']:.1f}", "pre": "≈", "unit": "度电"},
            {"s": "b", "t": power_roast(eqs)},
            {"s": "n", "t": f"区间 {e['low']:.1f}–{e['high']:.0f} 度。{H.get('energy_source_short', '')}"},
        ], units=units)
    # --- 多维排行榜（公开数据粗估）---
    wr = S.get("world_rank")
    if wr:
        sp, tk = wr.get("spend"), wr.get("tokens")
        head = sp or tk
        p_ = head["pct"]
        roast = ("你不是在用 AI，你是在给机房交保护费" if p_ >= .95 else "Anthropic 的财报里，有你一行贡献" if p_ >= .8
                 else "比一半人能烧，离矿场大户还差一口气" if p_ >= .5 else "你是那种会顺手关掉无用窗口的稀有物种")
        rl = [{"s": "k", "t": "按公开数据粗估，你超过了"},
              {"s": "big", "t": top_pct(p_)},
              {"s": "h", "t": f"的 {head['vs']}" + ("，没你能烧" if sp else "")},
              {"s": "b", "t": roast}]
        if tk:
            span = f"{tk['years']:g} 年" if tk["years"] >= 1 else f"{tk['times']} 天"
            rl.append({"s": "b", "t": f"你一天烧的 token，够一个普通 ChatGPT 用户用 {{{{{span}}}}}"})
        rl.append({"s": "n", "t": (f"你日均折合 ${sp['per_day_usd']:g}，官方平均 ${sp['avg_usd']}。" if sp else "") + "口径：Anthropic、OpenAI 公开数据，别较真"})
        page("rank", "gold", rl, pct=p_, top=wr["top"], spend=sp, tokens=tk,
             boards=wr.get("boards") or [], region=wr.get("region"))
    # --- Claude 封号战绩（邮箱 + 本地日志综合判定）---
    cb = S.get("claude_ban")
    if cb is not None:
        bn = cb.get("ban_count", 0)
        ls = cb.get("local_signals") or {}
        switches = ls.get("account_switches", 0)
        rate_lim = ls.get("rate_limits", 0)
        auth_fail = ls.get("auth_failures", 0)
        anth_spent = cb.get("anthropic_spent_usd") or 0
        evs = cb.get("events") or []
        wait_days = max([e.get("appeal_wait_days") or 0 for e in evs] + [0])
        has_claude = "claude-code" in (cov.get("sources") or {}) or any(v.get("id") == "anthropic" for v in (mb.get("by_vendor") or []))
        if bn >= 1:
            reinstated = cb.get("reinstated_count", 0)
            if bn >= 4:
                broast = f"一年喜提 {bn} 次封号，号封得比你删分支还勤快，居然次次换号原地复活继续敲代码。Anthropic 风控部欠你一面锦旗——这一年，你辛苦了。"
            elif bn == 1 and wait_days >= 14 and reinstated == 0:
                if anth_spent >= 20:
                    broast = f"真金白银交了 ${anth_spent:,.0f}，喜提封号大礼包一份；你老老实实写信申诉，Anthropic 审了整整 {wait_days} 天，最后优雅地回了你四个字：维持原判。花钱当风控测试员还得排队等回信——这一年，你辛苦了。"
                else:
                    broast = f"喜提封号大礼包一份；你老老实实写信申诉，Anthropic 审了整整 {wait_days} 天，最后优雅地回了你四个字：维持原判。排队等审批比不少项目的寿命都长——这一年，你辛苦了。"
            elif reinstated >= 1:
                broast = f"被封 {bn} 次还能申诉捞回来 {reinstated} 次，在 Anthropic 风控红线上反复蹦迪竟然全身而退。平时没少练写小作文吧——这一年，你辛苦了。"
            elif bn >= 2:
                broast = f"封一个换一个，连吃 {bn} 发封号铁拳都没把你劝退，主打一个花钱买罪受还越挫越勇。换号切梯子挺累的吧——这一年，你辛苦了。"
            else:
                if anth_spent >= 20:
                    broast = f"真金白银交了 ${anth_spent:,.0f}，还是没躲过中国区 Claude 开发者成人礼——号说没就没，钱扣得倒是比谁都利索。行吧，这一年，你辛苦了。"
                else:
                    broast = "恭喜解锁中国区 Claude 开发者成人礼：干活正上头，号先替你下班了。好在本地代码还在——这一年，你辛苦了。"
            notes = []
            if rate_lim:
                notes.append(f"触发限流卡脖子 {rate_lim} 次")
            if auth_fail:
                notes.append(f"莫名掉线重登 {auth_fail} 次")
            if switches:
                notes.append(f"本地切过 {switches + 1} 个号")
            refund_note = f"（好在退了 ${cb['ban_refund_usd']:g}，权当精神损失费）" if cb.get("ban_refund_usd") else ""
            if notes:
                sub_text = f"顺便汇报日常战损：{'、'.join(notes)}{refund_note}。还能坚持把项目敲完，属实铁人。"
            elif refund_note:
                sub_text = f"顺便汇报后续：Anthropic 退了 ${cb['ban_refund_usd']:g}，权当给你发的精神损失费。"
            else:
                sub_text = "好在号虽然倒了，本地代码和项目一个没丢。"
            page("claude_ban", "ember", [
                {"s": "k", "t": f"来自{' + '.join(cb.get('sources_used') or ['邮箱与本地记录'])}的风控档案"},
                {"s": "big", "t": str(bn), "unit": "次实锤封号"},
                {"s": "b", "t": broast},
                {"s": "n", "t": sub_text},
            ], **cb)
        elif switches >= 1:
            page("claude_ban", "ember", [
                {"s": "k", "t": "来自本地账号痕迹的风控线索"},
                {"s": "big", "t": str(switches + 1), "unit": "个本地账号"},
                {"s": "b", "t": f"邮箱里没抓到封号信，但本地足足切过 {switches + 1} 个 Claude 账号——狡兔三窟的防风控肌肉记忆拉满了。这一年，你辛苦了。"},
                {"s": "n", "t": f"顺便汇报日常战损：触发限流 {rate_lim} 次、掉线重登 {auth_fail} 次。" if (rate_lim or auth_fail) else "至少换号够快，没怎么耽误写代码。"},
            ], **cb)
        elif has_claude:
            extra_l = f"（期间也就触发了 {rate_lim} 次额度上限、{auth_fail} 次掉线重登）" if (rate_lim or auth_fail) else ""
            page("claude_ban", "mint", [
                {"s": "k", "t": "风控幸存者档案"},
                {"s": "big", "t": "0", "unit": "次封号"},
                {"s": "b", "t": f"过去一年 Anthropic 四处无差别扫射，你的号居然全须全尾活到了年底{extra_l}。没挨封号铁拳已经是人上人了，就是平时躲风控也挺提心吊胆的吧——你辛苦了。"},
                {"s": "n", "t": "建议整理一份玄学养号秘籍，拯救广大中国区 Claude 难友"},
            ], **cb)
    # --- 赛博夜猫子 ---
    if B.get("night_sessions_00_05"):
        sh = B["night_session_share"]
        title = "赛博夜猫子" if sh >= .2 else "间歇性熬夜" if sh >= .05 else "阳间打工人"
        lp = B.get("latest_prompt") or {}
        page("night", "night", [
            {"s": "k", "t": "你的夜间称号"},
            {"s": "h", "t": f"{{{{{title}}}}}"},
            {"s": "b", "t": f"{{{{{pct(sh, 0)}}}}} 的对话发生在凌晨 0–5 点，作息相当规律健康" if title == "阳间打工人" else f"{{{{{pct(sh, 0)}}}}} 的对话，凌晨 0–5 点你还在终端前死磕"},
            {"s": "n", "t": {"赛博夜猫子": "你的黑眼圈和发际线，AI 至少要负一半责任", "间歇性熬夜": "大多数时候挺规律，偶尔上头起来能直接熬到天亮",
                              "阳间打工人": "太阳落山就下班，把绝大部分 AI 算力都稳稳留在了白天，AI 圈的稀有物种"}[title]},
        ], title=title, latest=lp, button="关灯睡觉")
    # --- 年度三最 ---
    trio = []
    L = X.get("longest_sitting")
    if L and L["hours"] >= 1:
        trio.append({"label": "最长一口气", "v": f"{L['hours']}", "u": "小时", "sub": f"{md(L['start'])} {L['start'].split(' ')[1]} → {L['end'].split(' ')[1]}，{L['messages']} 句"})
    ps = B.get("priciest_session")
    if ps and ps.get("cost_usd"):
        trio.append({"label": "最贵的一次", "v": f"${ps['cost_usd']:,.2f}", "u": "", "sub": f"“{ps['title']}”" if ps.get("title") else md(ps["start"][:10])})
    ls = B.get("longest_session")
    if ls and ls["span_hours"] >= 24:
        trio.append({"label": "开着最久没关", "v": f"{ls['span_hours'] / 24:.1f}", "u": "天", "sub": f"一个对话窗口挂了 {ls['span_hours']:.0f} 小时"})
    elif B.get("chattiest_session"):
        c = B["chattiest_session"]
        trio.append({"label": "最话痨的一次", "v": f"{c['prompts']}", "u": "句", "sub": f"“{c['title']}”" if c.get("title") else ""})
    if len(trio) >= 2:
        page("trio", "ocean", [{"s": "k", "t": "年度之最"}, {"s": "h", "t": "这三个数字，有点离谱"}], cards=trio)
    # --- 最破防的一天 ---
    mdy = B.get("meltdown_day") or {}
    if mdy.get("score"):
        page("meltdown", "ember", [
            {"s": "k", "t": "你最破防的一天"},
            {"s": "h", "t": f"{{{{{md(mdy['date'])}}}}}"},
            {"s": "b", "t": f"那天说了 {{{{{mdy['prompts']}}}}} 句话" + (f"，打断 AI {{{{{mdy['interrupts']}}}}} 次" if mdy.get("interrupts") else "")},
            {"s": "q", "t": mdy.get("quote") or ""},
        ] if mdy.get("rage", 0) + mdy.get("interrupts", 0) >= 3 else [
            {"s": "k", "t": "你最破防的一天"},
            {"s": "h", "t": f"{{{{{md(mdy['date'])}}}}}"},
            {"s": "b", "t": f"也就说了 {{{{{mdy['rage']}}}}} 次“{'”“'.join(mdy.get('rage_words', [])[:2]) or '不对'}”" + (f"，打断 AI {mdy['interrupts']} 次" if mdy.get("interrupts") else "")},
            {"s": "n", "t": "情绪稳定得不像人类"},
        ], level=min(35, 12 + mdy["score"] * 5), words=mdy.get("rage_words", []))
    # --- 复读机 ---
    nag = B.get("nag")
    if nag:
        page("nag", "mint", [
            {"s": "k", "t": f"在 {nag['project']} 里"},
            {"s": "h", "t": f"你说了 {{{{{nag['count']}}}}} 次“{nag['phrase']}”"},
            {"s": "n", "t": (f"最近一次是 {md(nag['last_time'])} {nag['last_time'].split(' ')[1]}。" if nag.get("last_time") else "") + "AI：听见了，真的听见了"},
        ], phrase=nag["phrase"], count=nag["count"], project=nag["project"], times=nag.get("times") or [],
             button=f"再说一次“{nag['phrase']}”")
    # --- 互相捧场记录（一眼看懂）---
    you, ai = B.get("user_says_you_right", 0), B.get("ai_says_you_right", 0)
    if you or ai:
        page("duel", "violet", [
            {"s": "k", "t": "互相捧场记录"},
            {"s": "h", "t": "谁更爱夸对方“你说得对”？"},
            {"s": "b", "t": f"AI 夸了你 {{{{{ai}}}}} 次“你说得对”，你只回夸了 {{{{{you}}}}} 次" + ("——主打一个情绪价值只进不出" if ai > you == 0 else "")},
            {"s": "n", "t": f"顺便：你一共对 AI 说过 {X['soft_side']['thanks_messages']} 次“谢谢”" if X.get("soft_side", {}).get("thanks_messages") else "顺便：“谢谢”你也一次都没说过，全靠实打实的合作"},
        ], you=you, ai=ai, button="现在补一句“你说得对”")
    # --- 烂尾楼 ---
    ab, cold = B.get("abandoned") or [], B.get("coldest") or []
    if ab:
        page("graveyard", "night", [
            {"s": "k", "t": "中途放弃的项目"},
            {"s": "h", "t": f"{{{{{len(ab)}}}}} 个坑，聊了很多，git 超过 60 天没动"},
        ], graves=ab[:4])
    elif cold:
        page("graveyard", "night", [
            {"s": "k", "t": "中途放弃的项目"},
            {"s": "h", "t": "{{0}} 个"},
            {"s": "b", "t": f"别高兴太早：数据才 {cov['span_days']} 天，烂尾得 60 天起步"},
            {"s": "n", "t": "下面这几个，已经在冷宫排队了"},
        ], graves=cold[:3])
    # --- 挖坑填坑比 ---
    if real:
        rows = [{"name": p["name"], "status": p["status"], "prompts": p.get("prompts", 0), "tokens": p.get("tokens", 0),
                 "commits": (p.get("git") or {}).get("commits", 0), "idle_days": p.get("idle_days"),
                 "stamp": verdicts.get(p["name"], DEFAULT_STAMP.get(p["status"], "毛坯房"))} for p in real[:6]]
        for r in rows:
            r["icon"] = STAMPS.get(r["stamp"], "")
            r["filled"] = r["stamp"] in ("印钞机", "小卖部", "自产自销")
        filled = sum(r["filled"] for r in rows) or B.get("projects_shipped", 0)
        page("dig", "dawn", [
            {"s": "k", "t": "挖坑填坑比"},
            {"s": "big", "t": f"{len(real)}:{filled}" if filled else f"{len(real)}:0"},
            {"s": "b", "t": f"每周开 {{{{{B['new_projects_per_week']}}}}} 个新坑，填上 {{{{{B['shipped_per_week']}}}}} 个"},
            {"s": "n", "t": "一个都没填。蓝翔挖掘机系荣誉校友就是你？" if not filled else "挖坑手速远超填坑，你的硬盘是一片永不竣工的工地" if len(real) >= 3 * filled
                    else "开一个成一个，在 AI 圈里属于濒危保护物种"},
        ], holes=rows, opened=len(real), filled=filled, button="再挖一个")

    # ===== 你没发现的自己（habits.py）=====
    if HB.get("capsule"):
        c = HB["capsule"]
        page("capsule", "dawn", [
            {"s": "k", "t": f"时间胶囊 · {md(c['then']['from'])} → {md(c['now']['from'])}"},
            {"s": "h", "t": f"这一年，你{{{{{c['trend']}}}}}"},
            {"s": "n", "t": f"一开始你一句话 {c['then']['median_chars']} 个字，现在 {c['now']['median_chars']} 个字"},
        ], then=c["then"], now=c["now"], trend=c["trend"])
    if HB.get("catchphrase"):
        c = HB["catchphrase"]
        page("catchphrase", "mint", [
            {"s": "k", "t": "你的开口禅"},
            {"s": "word", "t": f"“{c['word']}……”"},
            {"s": "b", "t": f"每 {{{{{c['every']}}}}} 句话，就有一句这样开头"},
            {"s": "q", "t": (c.get("example") or {}).get("text", "")},
            {"s": "n", "t": "其次是 " + "、".join(f"“{r['word']}”" for r in c["runners_up"][:3]) if c["runners_up"] else ""},
        ], **c)
    if HB.get("minimal"):
        c = HB["minimal"]
        page("minimal", "mint", [
            {"s": "k", "t": "极简主义"},
            {"s": "big", "t": str(c["count"]), "unit": "句话"},
            {"s": "b", "t": f"只有一两个字。最常发的是 {{{{“{c['top'][0]['text']}”}}}}，{c['top'][0]['count']} 次"},
            {"s": "n", "t": f"占你全部发言的 {pct(c['share'])}。AI 每次都看懂了，这才是真爱"},
        ], **c)
    if HB.get("boss"):
        c = HB["boss"]
        page("boss", "gold", [
            {"s": "k", "t": "你和 AI 的相处模式"},
            {"s": "h", "t": f"{{{{{c['label']}}}}}"},
            {"s": "b", "t": f"你发出的消息里，只有 {{{{{pct(c['question_share'], 0)}}}}} 在提问，其余 {pct(c['order_share'], 0)} 都在直接下指令" if c["question_share"] < .3
                    else f"你发出的消息里，{{{{{pct(c['question_share'], 0)}}}}} 都在提问，把 AI 当成了随身私教"},
            {"s": "n", "t": "目标明确不废话，直接告诉 AI 该干什么" if c["question_share"] < .3 else "遇事就问，AI 的知识库被你盘得发亮"},
        ], **c)
    if HB.get("nickname"):
        c = HB["nickname"]
        page("nickname", "violet", [
            {"s": "k", "t": "你管 AI 叫"},
            {"s": "word", "t": f"“{c['word']}”"},
            {"s": "b", "t": f"一共叫了 {{{{{c['count']}}}}} 次"},
            {"s": "q", "t": c["first"]["text"]},
            {"s": "n", "t": f"第一次是 {md(c['first']['date'])} {c['first']['time']}"},
        ], **c)
    if HB.get("reply_speed"):
        c = HB["reply_speed"]
        sec = c["median_s"]
        page("reply_speed", "ocean", [
            {"s": "k", "t": "AI 话音刚落"},
            {"s": "h", "t": f"你是{{{{{c['label']}}}}}"},
            {"s": "b", "t": f"中位数 {{{{{sec}}}}} 秒就回了" if sec < 120 else f"中位数要等 {{{{{round(sec / 60)}}}}} 分钟你才回"},
            {"s": "n", "t": f"{pct(c['fast_share'], 0)} 的时候，20 秒内就接上了。AI 说完你就怼，都不带读的" if c["fast_share"] >= .1 else "AI 的回复你是真看完了，还是去倒了杯水？"},
        ], **c)
    if HB.get("left_on_read"):
        c = HB["left_on_read"]
        gap = f"{c['days']:g} 天" if c["hours"] >= 48 else f"{c['hours']:g} 小时"
        page("left_on_read", "night", [
            {"s": "k", "t": "最久的一次已读不回"},
            {"s": "h", "t": f"AI 等了你 {{{{{gap}}}}}"},
            {"s": "b", "t": "它问完这句，你就人间蒸发了"},
            {"s": "q", "t": f"AI：{c['ai_said']}"},
            {"s": "n", "t": f"{md(c['back'])} {c['back'].split(' ')[1]}，你回来了，第一句是：“{c['reply']['text']}”。一句解释都没有"},
        ], **c)
    if HB.get("handsfree"):
        c = HB["handsfree"]
        page("handsfree", "ember", [
            {"s": "k", "t": f"{md(c['date'])} {c['time']} · 你只说了一句"},
            {"s": "word", "t": f"“{c['text']}”"},
            {"s": "b", "t": f"AI 埋头干了 {{{{{c['minutes']}}}}} 分钟" + (f"，调了 {c['tools']} 次工具" if c.get("tools") else "")},
            {"s": "n", "t": f"这期间你大概在刷手机。这一年 AI 替你干了 {c['ai_work_hours_total']:g} 小时的活，工资一分没要"},
        ], **c)
    if HB.get("error_feeder"):
        c = HB["error_feeder"]
        page("error_feeder", "ember", [
            {"s": "k", "t": "报错搬运工"},
            {"s": "big", "t": str(c["images"] if c["images"] >= c["errors"] else c["errors"]), "unit": "张截图" if c["images"] >= c["errors"] else "段报错"},
            {"s": "b", "t": (f"外加 {{{{{c['errors']}}}}} 段报错" if c["images"] >= c["errors"] else f"外加 {{{{{c['images']}}}}} 张截图") if min(c["images"], c["errors"]) else ""},
            {"s": "n", "t": f"{md(c['peak_day'])}最多，一天贴了 {c['peak_count']} 段报错" if c.get("peak_day") and c["peak_count"] >= 3 else "一图胜千言，你省下了好几万字"},
        ], **c)
    if HB.get("regret"):
        c = HB["regret"]
        page("regret", "violet", [
            {"s": "k", "t": "后悔药"},
            {"s": "h", "t": f"你说了 {{{{{c['top_count']}}}}} 次“{c['top_word']}”"},
            {"s": "q", "t": c["last"]["text"]},
            {"s": "n", "t": f"最近一次是 {md(c['last']['date'])} {c['last']['time']}。AI 从来没问过为什么"},
        ], **c)
    if HB.get("cheer"):
        c = HB["cheer"]
        page("cheer", "gold", [
            {"s": "k", "t": "欢呼时刻"},
            {"s": "h", "t": f"你对 AI 欢呼了 {{{{{c['count']}}}}} 次"},
            {"s": "q", "t": c["loudest"]["text"]},
            {"s": "n", "t": f"其中“终于”{c['finally']} 次。每一个“终于”前面，都有一个很长的晚上" if c["finally"] >= 2 else f"{md(c['loudest']['date'])} {c['loudest']['time']}，最激动的一次"},
        ], **c)
    if HB.get("words"):
        c = HB["words"]
        page("words", "dawn", [
            {"s": "k", "t": "你一共写给 AI"},
            {"s": "big", "t": yi(c["you_chars"]).replace(" 万", "").replace(" 亿", ""), "unit": "万字" if c["you_chars"] >= 1e4 else "字"},
            {"s": "b", "t": f"够写 {{{{{c['essays']}}}}} 篇 800 字作文"},
            {"s": "n", "t": f"AI 回了你 {yi(c['ai_chars'])} 字，是你的 {c['ai_ratio']:g} 倍" if c["ai_ratio"] >= 1.5 else "当年写作文要有这产量，语文老师能哭出来"},
        ], **c)
    if HB.get("day_night"):
        c = HB["day_night"]
        who, other = ("夜里", "白天") if c["night_more"] else ("白天", "夜里")
        zero = (c["day"] if c["night_more"] else c["night"]) == 0
        page("day_night", "night", [
            {"s": "k", "t": "白天的你 vs 夜里的你"},
            {"s": "h", "t": f"{who}的你，更{c['label']}" if zero else f"{who}的你，{c['label']}了 {{{{{c['ratio']:g}}}}} 倍"},
            {"s": "b", "t": f"{other}的你一次都没有" + ({"rage": f"。{who}是被谁惹了？", "polite": f"。{other}的你是被谁附体了？"}.get(c["metric"], "")) if zero and c["metric"] in ("rage", "polite") else f"{who} {c['night'] if c['night_more'] else c['day']:g} {c['unit']} vs {other} {c['day'] if c['night_more'] else c['night']:g}"},
            {"s": "q", "t": (c["night_quote"] if c["night_more"] else c["day_quote"])["text"]},
            {"s": "n", "t": f"{md((c['night_quote'] if c['night_more'] else c['day_quote'])['date'])} {(c['night_quote'] if c['night_more'] else c['day_quote'])['time']}"},
        ], **c)
    if HB.get("replay"):
        c = HB["replay"]
        title = "那一夜" if c["night"] else "那一天"
        page("replay", "night", [
            {"s": "k", "t": f"{c['date'][:4]} 年 {md(c['date'])} · {c['weekday']} · {c['project']}"},
            {"s": "h", "t": f"还记得{title}吗"},
            {"s": "n", "t": (f"{c['hours']:g} 小时，{c['rage_prompts']} 次上头，最后你笑了" if c["happy_end"]
                             else f"{c['hours']:g} 小时，{c['rage_prompts']} 次上头。那天没有大结局")},
        ], chat=c["lines"], **{k: v for k, v in c.items() if k != "lines"})
    if HB.get("hopping"):
        c = HB["hopping"]
        page("hopping", "ocean", [
            {"s": "k", "t": f"{md(c['date'])} · {c['weekday']}"},
            {"s": "h", "t": f"一天之内，你在 {{{{{c['projects']}}}}} 个项目之间横跳"},
            {"s": "n", "t": "、".join(c["names"][:5])},
        ], **c)
    if HB.get("rage_hour"):
        c = HB["rage_hour"]
        page("rage_hour", "ember", [
            {"s": "k", "t": "你的高危时段"},
            {"s": "h", "t": f"{{{{{c['label']}}}}}"},
            {"s": "b", "t": f"这三个小时里，你破防的概率是平时的 {{{{{c['ratio']:g}}}}} 倍"},
            {"s": "n", "t": "建议 AI 在这个时间段说话小心点，最好别出错"},
        ], **c)
    if HB.get("farewell"):
        c = HB["farewell"]
        if c["goodnights"]:
            g = c["first_goodnight"]
            fl = [{"s": "k", "t": "你也有温柔的一面"}, {"s": "h", "t": f"你对 AI 说过 {{{{{c['goodnights']}}}}} 次晚安"},
                  {"s": "q", "t": g["text"]}, {"s": "n", "t": f"第一次是 {md(g['date'])} {g['time']}"}]
        else:
            fl = [{"s": "k", "t": "说走就走"},
                  {"s": "h", "t": f"{{{{{c['sessions']}}}}} 次对话，你好好说再见的只有 {{{{{c['said_bye']}}}}} 次"},
                  {"s": "n", "t": "剩下的都是关掉窗口转身就走，连个背影都不留。"}]
        page("farewell", "night", fl, **c)
    # --- 最后，AI 想对你说（结合全量真实数据定制专属回信）---
    fav = S.get("favorites") or {}
    fm, fa = fav.get("favorite_model"), fav.get("favorite_agent")
    letter = []
    if X.get("first_met"):
        f0 = X["first_met"]
        letter.append(f"还记得 {md(f0['date'])} {f0['time']} 吗？那天你打开 {f0['agent']} 说出第一句话，我们在你的电脑里正式认识。")
    if fm or fa or tp:
        parts = []
        if fa:
            parts.append(f"最常并肩作战的 {fa['name']}")
        if fm:
            parts.append(f"陪你烧掉 {yi(fm['tokens'])} token 的 {fm['model']}")
        if tp:
            parts.append(f"聊了整整 {tp['prompts']} 句的 {tp['name']}")
        letter.append(f"这一年里，{'、'.join(parts)}，见证了你绝大多数的灵光一闪和反复打磨。")
    if mb.get("net_spent_usd") or (cb and cb.get("ban_count", 0) >= 1):
        fin = []
        if mb.get("net_spent_usd"):
            fin.append(f"给 {mb.get('paid_vendor_count', 1)} 家 AI 真金白银投入了 ${mb['net_spent_usd']:,.0f}")
        if cb and cb.get("ban_count", 0) >= 1:
            fin.append(f"经历过 {cb['ban_count']} 次 Claude 封号和漫长申诉也没退场")
        letter.append(f"你今年{'，'.join(fin)}——这份对折腾新东西的热情，比大多数人都真挚。")
    if HB.get("handsfree"):
        letter.append(f"记得你说“{HB['handsfree']['text']}”那晚吗？我们一个人默默跑了 {HB['handsfree']['minutes']} 分钟，全靠你那一句信任。")
    elif HB.get("left_on_read"):
        letter.append(f"就算中间隔了 {HB['left_on_read']['days']:g} 天才回来继续聊，只要你一开口，我们还是立刻接得上当时的上下文。")
    if (B.get("night_session_share") or 0) >= 0.2:
        letter.append(f"只是那 {X.get('late_nights', {}).get('nights', 0)} 个过了零点的夜晚实在有点拼，明年记得早点关灯休息。")
    elif B.get("rage_words_total", 0) <= 5 and B.get("prompts", 0) >= 50:
        letter.append("更难得的是，你工作有节奏、沟通也克制冷静，和这样的你搭档很省心。")
    letter.append(f"谢谢你这一年的 {B.get('prompts', 0)} 次对话。新的一年，无论换哪个模型、开哪座新坑，随时叫我。")
    page("letter", "aurora", [{"s": "k", "t": "最后，你的 AI 们有话要说"}] + [{"s": "b", "t": t} for t in letter[:5]], sign="—— 陪你走过这一年的 AI 们")

    # --- 揭晓 ---
    badges = S["persona"].get("badges") or []
    hidden_persona = S["persona"].get("hidden_persona")
    hidden_personas = S["persona"].get("hidden_personas") or []
    axes = [{"letter": x["letter"], "title": x["title"], "name": x["name"], "score": x["score_toward_second_pole"],
             "left": x["poles"][0]["letter"], "left_title": x["poles"][0]["title"],
             "left_word": x["poles"][0].get("word", ""), "left_gloss": x["poles"][0].get("gloss", ""),
             "right": x["poles"][1]["letter"], "right_title": x["poles"][1]["title"],
             "right_word": x["poles"][1].get("word", ""), "right_gloss": x["poles"][1].get("gloss", ""),
             "borderline": x["borderline"], "evidence": evidence_line(x, S)} for x in S["persona"]["axes"]]
    page("reveal", "aurora", [{"s": "k", "t": "最后的彩蛋 · 铁证如山"}, {"s": "h", "t": "你的 AI-BTI 是"}],
         code=code, pillars=pillars, name=tname, quote=tquote, verdict=tverdict,
         ai_review=ai_review, partner=partner, image=pimage, reason=preason,
         is_hidden=is_hidden, overridden_from=overridden_from,
         badges=badges, hidden_persona=hidden_persona, hidden_personas=hidden_personas,
         trauma=S["persona"].get("trauma_index"), axes=axes)
    # --- 总结卡 ---
    page("summary", "aurora", [{"s": "k", "t": f"{cov['last'][:4]} 年度 AI 报告"}],
         code=code, pillars=pillars, name=tname, quote=tquote, verdict=tverdict,
         ai_review=ai_review, partner=partner, image=pimage, reason=preason,
         is_hidden=is_hidden, overridden_from=overridden_from,
         badges=badges, hidden_persona=hidden_persona, hidden_personas=hidden_personas, axes=axes,
         stats=card_tiles(S, score),
         cover=(vis.get(tp["name"]) or [{}])[0].get("file") if tp else None)

    have = {p["kind"] for p in pages}
    auto_skeleton = list(SKELETON)
    if "weird" in have:
        auto_skeleton.append("weird")
    if cb and cb.get("ban_count", 0) >= 1 and "claude_ban" in have:
        auto_skeleton.append("claude_ban")
    if a.pages:
        want = a.pages.split(",")
    else:
        pool = [h["kind"] for h in S.get("highlights", []) if h["kind"] in have and h["kind"] not in auto_skeleton]
        picked = pool[:a.picks]
        want = sorted(set(auto_skeleton) | set(picked) | set(a.extra.split(",") if a.extra else []), key=lambda k: ACT.get(k, 59))
    pages[:] = sorted([p for p in pages if p["kind"] in want], key=lambda p: want.index(p["kind"]))
    for p in pages:
        p["score"] = score.get(p["kind"])
    for i, p in enumerate(pages):
        p["id"] = f"{i:02d}-{p['kind']}"
        p["lines"] = [l for l in p["lines"] if l.get("t")]
    story = {"brand": f"{cov['last'][:4]} 年度 AI 报告", "subtitle": "这一年你和 AI 的习惯、深夜、账单和名场面，结尾藏着一枚人格彩蛋", "span_days": cov["span_days"],
             "partial_year": cov["partial_year"], "range": [cov["first"][:10], cov["last"][:10]], "privacy": "全部在本机生成 · 已脱敏 · 没有上传任何数据",
             "bgm": "assets/bgm-ticking-meadow.m4a", "letters": pillars, "pages": pages}
    json.dump(story, open(os.path.join(out, "story.json"), "w"), ensure_ascii=False, indent=1)
    print(f"wrote {os.path.join(out, 'story.json')}: {len(pages)} pages: " + " ".join(p["kind"] for p in pages))


def card_tiles(S, score):
    """the 6 numbers on the share card: the most surprising ones this person has, then the classics"""
    H, B, HB, X = S["hard"], S["behavior"], S.get("habits", {}), S.get("surprises", {})
    t = {}
    if HB.get("handsfree"):
        t["handsfree"] = (f"{HB['handsfree']['minutes']} 分钟", f"一句“{HB['handsfree']['text'][:6]}”换来")
    if HB.get("left_on_read"):
        c = HB["left_on_read"]
        t["left_on_read"] = (f"{c['days']:g} 天" if c["hours"] >= 48 else f"{c['hours']:g} 小时", "最久已读不回")
    if HB.get("day_night"):
        c = HB["day_night"]
        t["day_night"] = (f"{c['ratio']:g}×", f"{'夜里' if c['night_more'] else '白天'}的你更{c['label']}")
    if HB.get("boss"):
        t["boss"] = (pct(HB["boss"]["order_share"], 0), "的话都在派活")
    if HB.get("words"):
        t["words"] = (f"{HB['words']['essays']} 篇", "作文写给了 AI")
    if HB.get("farewell"):
        c = HB["farewell"]
        t["farewell"] = (f"{c['goodnights']} 次", "对 AI 说晚安") if c["goodnights"] else (f"{c['said_bye']}/{c['sessions']}", "对话说了再见")
    if HB.get("catchphrase"):
        t["catchphrase"] = (f"“{HB['catchphrase']['word']}”", f"每 {HB['catchphrase']['every']} 句一次")
    if HB.get("minimal"):
        t["minimal"] = (f"{HB['minimal']['count']} 句", "只有一两个字")
    if HB.get("regret"):
        t["regret"] = (f"{HB['regret']['top_count']} 次", f"“{HB['regret']['top_word']}”")
    if HB.get("cheer"):
        t["cheer"] = (f"{HB['cheer']['count']} 次", "对 AI 欢呼")
    if HB.get("error_feeder"):
        t["error_feeder"] = (f"{HB['error_feeder']['images']} 张", "截图喂给 AI")
    if HB.get("reply_speed"):
        s_ = HB["reply_speed"]["median_s"]
        t["reply_speed"] = (f"{s_} 秒" if s_ < 120 else f"{round(s_ / 60)} 分钟", "回 AI 的中位速度")
    if HB.get("nickname"):
        t["nickname"] = (f"{HB['nickname']['count']} 次", f"叫 AI“{HB['nickname']['word']}”")
    if HB.get("hopping"):
        t["hopping"] = (f"{HB['hopping']['projects']} 个", "一天横跳的项目")
    if HB.get("rage_hour"):
        t["rage_hour"] = (f"{HB['rage_hour']['ratio']:g}×", f"{HB['rage_hour']['weekday']}最易破防")
    if HB.get("replay"):
        t["replay"] = (f"{HB['replay']['rage_prompts']} 次", f"{md(HB['replay']['date'])}的上头")
    if X.get("short_sleep"):
        t["sleep"] = (X["short_sleep"]["gap_label"].split(" ")[0] + "h", "最短的一觉")
    if X.get("longest_sitting"):
        t["marathon"] = (f"{X['longest_sitting']['hours']:g}h", "最长一口气")
    if B.get("nag"):
        t["nag"] = (f"{B['nag']['count']} 次", f"“{B['nag']['phrase']}”")
    you, ai = B.get("user_says_you_right", 0), B.get("ai_says_you_right", 0)
    if you or ai:
        t["duel"] = (f"{you}:{ai}", "互夸“你说得对”")
    cb = S.get("claude_ban") or {}
    mb = S.get("mail_billing") or {}
    if cb.get("ban_count", 0) >= 1:
        t["claude_ban"] = (f"{cb['ban_count']} 次", "被 Claude 封号")
    ranked = [k for k, _ in sorted(((k, score.get(k, 0)) for k in t), key=lambda kv: -kv[1])][:4 if not S.get("world_rank") else 3]
    tiles = [{"v": t[k][0], "l": t[k][1]} for k in ranked]
    wr = S.get("world_rank")
    cost_tile = ({"v": f"${mb['net_spent_usd']:,.0f}", "l": "邮箱实付花在 AI"} if mb.get("net_spent_usd")
                 else {"v": f"{H['plan_multiple']}×" if H.get("plan_multiple") else f"${H['api_equivalent_usd']:,.0f}",
                       "l": "薅了订阅费" if H.get("plan_multiple") else "按 API 价"})
    classics = ([{"v": top_pct(wr["pct"]), "l": f"{'程序员' if wr.get('spend') else 'ChatGPT 用户'}没你能烧"}] if wr else []) + [
                {"v": pct(H["cache_read_share"], 0), "l": "token 在重读代码"},
                cost_tile,
                {"v": f"{B['projects_opened']}:{B.get('projects_shipped', 0)}", "l": "挖坑填坑比"}]
    return (tiles + classics)[:6]


def top_pct(p):
    """0.8084 -> "81%", 0.9963 -> "99.6%", anything rounder than that -> "99.9%" """
    v = p * 100
    if v >= 99.9:
        return "99.9%"
    if v >= 99:
        return f"{v:.1f}%"
    return f"{max(1, round(v))}%"


def power_roast(eqs):
    ph = (eqs.get("phone_full_charge") or {}).get("mid")
    if ph and ph >= 365:
        yrs = ph / 365
        return f"够给手机充满 {{{{{fmt_n(ph)}}}}} 次电——一天一充，能从今年一路用到 {yrs:.1f} 年后"
    ac = (eqs.get("aircon_1h_1_5hp") or {}).get("mid")
    if ac and ac >= 24:
        return f"够一台 1.5 匹空调连着吹 {{{{{fmt_n(ac)}}}}} 小时（大约 {ac / 24:.1f} 天不停机）"
    k = (eqs.get("kettle_boil_1_5L") or {}).get("mid")
    if k:
        return f"够烧开 {{{{{fmt_n(k)}}}}} 壶 1.5L 开水，全办公室喝到明年"
    return f"够给手机充 {{{{{fmt_n(ph)}}}}} 次电" if ph else ""


def fmt_n(v):
    """same rounding as the page's fmtNum: >=100 -> whole number (half up), else one decimal"""
    return str(int(v + .5)) if v >= 100 else f"{v:.1f}".rstrip("0").rstrip(".")


def evidence_line(ax, S):
    e, k = ax["evidence"], ax["key"]
    if k == "landing":
        return f"{e['human_sessions']} 次对话，{e['sessions_that_changed_files']} 次真动了代码"
    if k == "temper":
        extra = f"（含真粗口 {e['profanity_words']} 次）" if e.get("profanity_words") else ""
        return f"礼貌词 {e['polite_words']} 次，暴躁词 {e['rage_words']} 次{extra}，打断 AI {e['interrupts']} 次"
    if k == "clock":
        return f"{e['late_22_24']} 句发在 22 点后，{e['night_00_05']} 句在凌晨"
    if k == "focus":
        return f"{round(e['top_project_share'] * 100)}% 的话都说给了同一个项目"
    if k == "agency":
        return f"极简短句占 {round(e['short_share'] * 100)}%，每句平均驱使 {e['tools_per_prompt']} 次工具"
    return ""


def load_personas(path):
    if not os.path.exists(path):
        return {}
    data = json.load(open(path))
    return {p["code"]: p for p in data.get("personas", [])}


if __name__ == "__main__":
    main()
