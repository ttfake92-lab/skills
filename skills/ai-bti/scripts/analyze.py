#!/usr/bin/env python3
"""Turn out/sessions.json into out/stats.json: hard numbers, behavior, projects, AI-BTI.

Every number here is computed, never guessed. The LLM writes jokes from this file; it must
not invent figures that are not in it.

Usage: python3 analyze.py [--out DIR] [--plan-usd 200] [--year 2026]
       python3 analyze.py --weird-only [--year 2026]
"""
import argparse
import json
import math
import os
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone

from surprises import mine as mine_surprises, weird_requests
import habits

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "references")
HOME = os.path.expanduser("~")

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit", "write", "edit", "apply_patch", "str_replace", "create_file"}
LOCAL_TZ = datetime.now().astimezone().tzinfo


def load(name):
    return json.load(open(os.path.join(REF, name)))


def ts(s):
    return datetime.fromisoformat(s).astimezone(LOCAL_TZ) if s else None


def tokens_of(u):
    return {k: int(u.get(k, 0)) for k in ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h", "thinking")}


def total_tokens(t):
    return t["input"] + t["output"] + t["cache_read"] + t["cache_write_5m"] + t["cache_write_1h"]


# ---------- redaction: nothing private leaves this script in quotes ----------

REDACT = [
    (re.compile(r"(sk|pk|ghp|gho|xox[abp])[-_][A-Za-z0-9_-]{12,}"), "[密钥]"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+"), "[邮箱]"),
    (re.compile(r"https?://[^\s，。)）]+"), lambda m: "[" + re.sub(r"^https?://([^/]+).*", r"\1", m.group(0)) + "]"),
    (re.compile(r"(/Users|/home)/[^/\s]+"), "~"),
    (re.compile(r"\b\d{1,3}(\.\d{1,3}){3}\b"), "[IP]"),
    (re.compile(r"[A-Za-z0-9+/=_-]{32,}"), "[长串]"),
]


def redact(text, limit=80):
    t = " ".join(text.split())
    for rx, rep in REDACT:
        t = rx.sub(rep, t)
    return t if len(t) <= limit else t[: limit - 1] + "…"


# ---------- cost & energy ----------

def price_for(model, pricing):
    m = pricing["models"]
    if model in m:
        return m[model], True
    for k in m:
        if model and model.startswith(k):
            return m[k], True
    return None, False


def cost_usd(model, t, pricing):
    p, ok = price_for(model, pricing)
    if not ok:
        return None
    mul = pricing["cache_write_multiplier"]
    return (t["input"] * p["input"] + t["output"] * p["output"] + t["cache_read"] * p["cache_read"]
            + t["cache_write_5m"] * p["input"] * mul["5m"] + t["cache_write_1h"] * p["input"] * mul["1h"]) / 1e6


def energy_wh(t, energy):
    k = energy["wh_per_1k_tokens"]
    res = {}
    for band in ("low", "high"):
        res[band] = (t["output"] * k["output"][band] + t["input"] * k["input"][band]
                     + (t["cache_write_5m"] + t["cache_write_1h"]) * k["cache_write"][band]
                     + t["cache_read"] * k["cache_read"][band]) / 1000
    return res


VENDORS = [("claude", "Anthropic"), ("gpt", "OpenAI"), ("o3", "OpenAI"), ("o4", "OpenAI"), ("gemini", "Google"),
           ("kimi", "月之暗面"), ("deepseek", "DeepSeek")]


def vendor_of(model_rows):
    """the company whose priced models cost the most, for the "they owe you an award" line"""
    by = Counter()
    for r in model_rows:
        if r["cost_usd"]:
            v = next((n for k, n in VENDORS if (r["model"] or "").lower().startswith(k)), None)
            if v:
                by[v] += r["cost_usd"]
    return by.most_common(1)[0][0] if by else None


def nag_top(sessions, phrases, redact):
    """the instruction you repeated most inside one project: a nagging phrase, or an exact short prompt"""
    best = None
    by_proj = defaultdict(list)
    for s in sessions:
        if not s["project"].startswith("（"):
            by_proj[s["project"]] += s["prompts"]
    for proj, ps in by_proj.items():
        c = Counter()
        for p in ps:
            t = p["text"].strip().lower()
            if len(t) > 40:
                continue
            for w in phrases:
                if w in t:
                    c[w] += 1
            n = re.sub(r"[\s。！!？?，,~～…\.]+$", "", t)
            if 0 < len(n) <= 12:
                c["=" + n] += 1
        for k, n in c.items():
            if n >= 2 and (not best or n > best["count"]):
                w = k[1:] if k.startswith("=") else k
                hits = sorted(p["dt"] for p in ps if len(p["text"].strip()) <= 40 and w in p["text"].lower())
                best = {"project": proj, "phrase": w, "count": n, "exact": k.startswith("="),
                        "last_time": hits[-1].strftime("%m-%d %H:%M") if hits else None,
                        "times": [d.strftime("%m-%d %H:%M") for d in hits]}
    return best


# ---------- git ----------

def git(repo, *args):
    try:
        return subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True, timeout=20).stdout
    except Exception:
        return ""


SEEN_COMMITS = set()  # repos cloned from each other share history; count each commit once


def git_facts(repo, since, until):
    if not repo or not os.path.isdir(os.path.join(repo, ".git")):
        return None
    dup = False
    log = git(repo, "log", "--all", f"--since={since.isoformat()}", f"--until={until.isoformat()}",
              "--format=%H%x09%aI%x09%s", "--shortstat")
    commits, adds, dels = [], 0, 0
    for line in log.splitlines():
        if "\t" in line:
            h, when, subj = line.split("\t", 2)
            dup = h in SEEN_COMMITS
            SEEN_COMMITS.add(h)
            if not dup:
                commits.append({"hash": h, "when": when, "subject": subj})
        elif "changed" in line and not dup:
            a = re.search(r"(\d+) insertion", line)
            d = re.search(r"(\d+) deletion", line)
            adds += int(a.group(1)) if a else 0
            dels += int(d.group(1)) if d else 0
    keep = {c["hash"] for c in commits}
    ai_coauthored = 0
    for block in git(repo, "log", "--all", f"--since={since.isoformat()}", "--format=%H%x01%B%x00").split("\x00"):
        if "\x01" in block:
            h, body = block.strip().split("\x01", 1)
            if h in keep and re.search(r"Co-Authored-By:.*(Claude|anthropic|codex|kimi|deepseek|gemini)", body, re.I):
                ai_coauthored += 1
    last = git(repo, "log", "-1", "--format=%aI").strip()
    first = git(repo, "log", "--reverse", "--format=%aI").split("\n")[0].strip()
    files = set(os.listdir(repo))
    deploy_markers = sorted(files & {"Dockerfile", "docker-compose.yml", "vercel.json", "netlify.toml", "fly.toml",
                                     "wrangler.toml", "deploy", "Procfile", "render.yaml", "app.json"})
    if os.path.isdir(os.path.join(repo, ".github/workflows")):
        deploy_markers.append(".github/workflows")
    remote = git(repo, "remote", "get-url", "origin").strip()
    return {
        "commits": len(commits), "lines_added": adds, "lines_removed": dels,
        "ai_coauthored_commits": ai_coauthored,
        "first_commit": first or None, "last_commit": last or None,
        "has_readme": any(f.lower().startswith("readme") for f in files),
        "deploy_markers": deploy_markers, "has_remote": bool(remote),
        "commit_days": len({c["when"][:10] for c in commits}),
    }


# ---------- main analysis ----------

def _count_profanity_text(text, words, has_paste=False):
    """Count real profanity hits in natural user text (skipping fenced code blocks when pasted)."""
    if not text or not words:
        return 0
    t = re.sub(r"```.*?```", " ", text, flags=re.S)[:200] if has_paste else text
    total = 0
    for w in words:
        if w.isascii() and w.isalpha():
            total += len(re.findall(rf"\b{re.escape(w)}\b", t, re.I))
        else:
            total += habits.count_hits(t, [w])
    return total


def _compile_secret_patterns(patterns_cfg):
    return [(item["label"], re.compile(item["pattern"])) for item in (patterns_cfg or [])]


def _scan_secrets(text, compiled_patterns):
    """Count secret/credential matches without ever retaining matched plaintext."""
    if not text or not compiled_patterns:
        return 0, set()
    hits = 0
    labels = set()
    for label, rx in compiled_patterns:
        cnt = sum(1 for _ in rx.finditer(text))
        if cnt:
            hits += cnt
            labels.add(label)
    return hits, labels


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "..", "out"))
    ap.add_argument("--plan-usd", type=float, default=None, help="monthly subscription the user pays (e.g. 200)")
    ap.add_argument("--year", type=int, default=datetime.now().year)
    ap.add_argument("--weird-only", action="store_true", help="shortlist odd requests directly from local chats without saving transcripts")
    ap.add_argument("--energy", default=os.path.join(REF, "energy.json"), help="energy coefficients (wh per 1k tokens)")
    ap.add_argument("--mail", default=None, help="optional mail.json produced by collect_mail.py (defaults to <out>/mail.json)")
    args = ap.parse_args()

    axes_cfg, weird_cfg = load("axes.json"), load("weird.json")
    compiled_secrets = _compile_secret_patterns(axes_cfg.get("secret_patterns", []))
    if args.weird_only:
        from collect import read_sessions
        sessions, _, _ = read_sessions(prompts_only=True)
        candidates = weird_requests(sessions, args.year, redact, weird_cfg, compiled_secrets)
        print(json.dumps(candidates, ensure_ascii=False))
        return

    raw = json.load(open(os.path.join(args.out, "sessions.json")))
    mail_path = args.mail or os.path.join(args.out, "mail.json")
    mail_data = json.load(open(mail_path)) if os.path.exists(mail_path) else None
    pricing = load("pricing.json")
    energy = json.load(open(args.energy))
    year_start = datetime(args.year, 1, 1, tzinfo=LOCAL_TZ)
    year_end = datetime(args.year + 1, 1, 1, tzinfo=LOCAL_TZ)

    sessions = []
    for s in raw["sessions"]:
        s["start_dt"], s["end_dt"] = ts(s["start"]), ts(s["end"])
        if not s["end_dt"] or s["end_dt"] < year_start or s["start_dt"] >= year_end:
            continue
        for p in s["prompts"]:
            p["dt"] = ts(p["ts"]) or s["start_dt"]
        s["human"] = bool(s["prompts"])
        s["automated"] = not s["human"] and not s.get("text_unavailable") and not s.get("subagent")
        repo = s.get("repo") or s.get("cwd") or "?"
        r = repo.rstrip("/")
        if r == HOME:
            s["project"] = "（家目录闲聊）"
        elif os.path.isdir(r) and not os.path.isdir(os.path.join(r, ".git")) and sum(
                os.path.isdir(os.path.join(r, d, ".git")) for d in os.listdir(r) if not d.startswith(".")) >= 2:
            s["project"] = "（项目总目录闲聊）"  # a folder that holds several repos is not itself a project
        else:
            s["project"] = os.path.basename(r) or repo
        sessions.append(s)
    if not sessions:
        raise SystemExit("no sessions in range")

    first_dt = min(s["start_dt"] for s in sessions)
    last_dt = max(s["end_dt"] for s in sessions)
    span_days = max(1, (last_dt.date() - first_dt.date()).days + 1)
    prompts = [p for s in sessions for p in s["prompts"]]
    active_days = sorted({p["dt"].date() for p in prompts} | {s["start_dt"].date() for s in sessions})

    # ----- tokens, cost, energy -----
    by_model, by_source = defaultdict(Counter), defaultdict(Counter)
    for s in sessions:
        for model, u in s["usage"].items():
            t = tokens_of(u)
            by_model[model].update(t)
            by_source[s["source"]].update(t)
    tot = Counter()
    for t in by_model.values():
        tot.update(t)
    tot = {k: tot.get(k, 0) for k in ("input", "output", "cache_read", "cache_write_5m", "cache_write_1h", "thinking")}
    all_tokens = total_tokens(tot)

    priced, unpriced_tokens, model_rows = 0.0, 0, []
    for model, t in sorted(by_model.items(), key=lambda kv: -total_tokens(kv[1])):
        t = tokens_of(t)
        c = cost_usd(model, t, pricing)
        if c is None:
            unpriced_tokens += total_tokens(t)
        else:
            priced += c
        model_rows.append({"model": model, "tokens": total_tokens(t), "output": t["output"],
                           "cost_usd": round(c, 2) if c is not None else None})

    def sess_cost(s):
        return sum(cost_usd(m, tokens_of(u), pricing) or 0 for m, u in s["usage"].items())

    def sess_tokens(s):
        return sum(total_tokens(tokens_of(u)) for u in s["usage"].values())

    e = energy_wh(tot, energy)
    eq = energy["equivalents_wh"]
    mid_wh = math.sqrt(e["low"] * e["high"])  # geometric middle of the band
    annual_factor = 365 / span_days

    monthly_cost = priced / span_days * 30
    hard = {
        "tokens_total": all_tokens,
        "tokens": tot,
        "cache_read_share": round(tot["cache_read"] / all_tokens, 4) if all_tokens else 0,
        "output_share": round(tot["output"] / all_tokens, 4) if all_tokens else 0,
        "by_source": {k: total_tokens(tokens_of(v)) for k, v in by_source.items()},
        "by_model": model_rows,
        "api_equivalent_usd": round(priced, 2),
        "api_equivalent_usd_per_month": round(monthly_cost, 2),
        "unpriced_tokens": unpriced_tokens,
        "plan_usd_per_month": args.plan_usd,
        "plan_multiple": round(monthly_cost / args.plan_usd, 1) if args.plan_usd else None,
        "energy_kwh_estimate": {"low": round(e["low"] / 1000, 2), "high": round(e["high"] / 1000, 2),
                                "mid": round(mid_wh / 1000, 2)},
        "energy_equivalents_mid": {k: round(mid_wh / v, 1) for k, v in eq.items()},
        "energy_equivalents": {k: {"low": round(e["low"] / v, 1), "mid": round(mid_wh / v, 1), "high": round(e["high"] / v, 1),
                                   "label": energy.get("equivalents_label", {}).get(k, [k, ""])[0],
                                   "unit": energy.get("equivalents_label", {}).get(k, [k, ""])[1]} for k, v in eq.items()},
        "energy_sources": energy.get("sources", []),
        "energy_source_short": energy.get("source_short", ""),
        "vendor": vendor_of(model_rows),
        "co2_kg_mid": round(mid_wh / 1000 * energy["grid_kg_co2_per_kwh"], 2),
        "_energy_note": energy["_note"],
    }

    # ----- behavior -----
    hours = Counter(p["dt"].hour for p in prompts)
    night = [p for p in prompts if p["dt"].hour < 5]
    late = [p for p in prompts if p["dt"].hour >= 22]
    latest = max(prompts, key=lambda p: ((p["dt"].hour - 5) % 24, p["dt"].minute)) if prompts else None

    def norm(t):
        return re.sub(r"[\s。！!？?，,~～…\.]+$", "", t.strip().lower())

    short = Counter(norm(p["text"]) for p in prompts if len(p["text"]) <= 12)
    rage_words, polite_words = axes_cfg["rage_words"], axes_cfg["polite_words"]
    profanity_words = axes_cfg.get("profanity_words", [])

    def count_words(text, words):
        return habits.count_hits(text, words)   # negation-aware: "没有问题" is not rage

    rage_hits = Counter()
    profanity_total = 0
    profanity_prompts = 0
    secret_leak_prompts = 0
    secret_leak_hits = 0
    secret_leak_labels = set()
    for p in prompts:
        rage_hits.update(habits._has(p["text"], rage_words))
        pc = _count_profanity_text(p["text"], profanity_words, has_paste=bool(p.get("pastes")))
        if pc:
            profanity_total += pc
            profanity_prompts += 1
        sh, slabels = _scan_secrets(p["text"], compiled_secrets)
        if sh:
            secret_leak_prompts += 1
            secret_leak_hits += sh
            secret_leak_labels.update(slabels)
    rage = sum(count_words(p["text"], rage_words) for p in prompts)
    polite = sum(count_words(p["text"], polite_words) for p in prompts)
    user_you_right = sum(1 for p in prompts if re.search(r"(你说得对|你说的对|有道理)", p["text"]))
    interrupts = sum(len(s["interrupts"]) for s in sessions)
    rejects = sum(len(s["rejects"]) for s in sessions)

    by_day = defaultdict(lambda: {"prompts": 0, "rage": 0, "interrupts": 0, "tokens": 0})
    for s in sessions:
        by_day[s["start_dt"].date().isoformat()]["tokens"] += sess_tokens(s)
        for i in s["interrupts"]:
            if i:
                by_day[ts(i).date().isoformat()]["interrupts"] += 1
    for p in prompts:
        d = by_day[p["dt"].date().isoformat()]
        d["prompts"] += 1
        d["rage"] += count_words(p["text"], rage_words)
    meltdown_day = max(by_day.items(), key=lambda kv: (kv[1]["rage"] * 3 + kv[1]["interrupts"] * 2, kv[1]["prompts"]))
    md_prompts = [p for p in prompts if p["dt"].date().isoformat() == meltdown_day[0]]
    md_quote = max(md_prompts, key=lambda p: (count_words(p["text"], rage_words), -len(p["text"])), default=None)
    def around_rage(t):  # the angry bit, not the whole paragraph
        t = " ".join(t.split())
        i = min([t.lower().find(w.lower()) for w in rage_words if w.lower() in t.lower()] or [0])
        a = max(0, i - 14)
        return ("…" if a else "") + t[a:a + 30] + ("…" if a + 30 < len(t) else "")
    meltdown_extra = {"quote": redact(around_rage(md_quote["text"]), 40) if md_quote and count_words(md_quote["text"], rage_words) else None,
                      "quote_time": md_quote["dt"].strftime("%H:%M") if md_quote else None,
                      "rage_words": sorted({w for p in md_prompts for w in rage_words if w.lower() in p["text"].lower()}),
                      "score": meltdown_day[1]["rage"] * 3 + meltdown_day[1]["interrupts"] * 2}
    busiest_day = max(by_day.items(), key=lambda kv: kv[1]["tokens"])

    human = [s for s in sessions if s["human"]]
    auto = [s for s in sessions if s["automated"]]
    longest = max(human, key=lambda s: (s["end_dt"] - s["start_dt"]), default=None)
    priciest = max(sessions, key=sess_cost)
    chattiest = max(human, key=lambda s: len(s["prompts"]), default=None)
    prompt_chars = [len(p["text"]) for p in prompts]

    def sess_brief(s):
        if not s:
            return None
        return {"title": redact(s.get("title") or "", 40), "project": s["project"], "source": s["source"],
                "start": s["start_dt"].isoformat(timespec="minutes"),
                "span_hours": round((s["end_dt"] - s["start_dt"]).total_seconds() / 3600, 1),
                "prompts": len(s["prompts"]), "tokens": sess_tokens(s), "cost_usd": round(sess_cost(s), 2)}

    behavior = {
        "prompts": len(prompts),
        "sessions_human": len(human),
        "sessions_automated": len(auto),
        "automated_tokens": sum(sess_tokens(s) for s in auto),
        "automated_cost_usd": round(sum(sess_cost(s) for s in auto), 2),
        "automated_titles": Counter(redact(s.get("title") or "?", 30) for s in auto).most_common(5),
        "avg_prompt_chars": round(sum(prompt_chars) / len(prompt_chars), 1) if prompt_chars else 0,
        "longest_prompt_chars": max(prompt_chars) if prompt_chars else 0,
        "ai_messages": sum(s["ai_messages"] for s in sessions),
        "ai_per_prompt": round(sum(s["ai_messages"] for s in human) / max(1, len(prompts)), 1),
        "hour_histogram": [hours.get(h, 0) for h in range(24)],
        "night_prompts_00_05": len(night),
        "late_prompts_22_24": len(late),
        "night_share": round(len(night) / max(1, len(prompts)), 3),
        "latest_prompt": {"time": latest["dt"].strftime("%m-%d %H:%M"), "text": redact(latest["text"], 60)} if latest else None,
        "top_short_prompts": short.most_common(8),
        "rage_words_total": rage, "polite_words_total": polite,
        "profanity_words_total": profanity_total, "profanity_prompts": profanity_prompts,
        "secret_leak_prompts": secret_leak_prompts, "secret_leak_hits": secret_leak_hits,
        "secret_leak_labels": sorted(secret_leak_labels),
        "rage_top": rage_hits.most_common(6),
        "user_says_you_right": user_you_right,
        "ai_says_you_right": sum(s["ai_you_right"] for s in sessions),
        "ai_apologies": sum(s["ai_apologies"] for s in sessions),
        "interrupts": interrupts, "tool_rejects": rejects,
        "bash_cmds": sum(s["bash_cmds"] for s in sessions),
        "env_cmds": sum(s["env_cmds"] for s in sessions),
        "tool_calls": sum(sum(s["tools"].values()) for s in sessions),
        "top_tools": Counter({k: v for s in sessions for k, v in s["tools"].items()}).most_common(8),
        "longest_session": sess_brief(longest),
        "priciest_session": sess_brief(priciest),
        "chattiest_session": sess_brief(chattiest),
        "meltdown_day": {"date": meltdown_day[0], **meltdown_day[1], **meltdown_extra},
        "night_sessions_00_05": sum(1 for s in human if any(p["dt"].hour < 5 for p in s["prompts"])),
        "night_session_share": round(sum(1 for s in human if any(p["dt"].hour < 5 for p in s["prompts"])) / max(1, len(human)), 3),
        "nag": nag_top(sessions, axes_cfg.get("nag_phrases", []), redact),
        "busiest_day": {"date": busiest_day[0], **busiest_day[1]},
        "pr_links": len({u for s in sessions for u in s["pr_links"]}),
        "pastes": sum(p.get("pastes", 0) for p in prompts),
        "prompts_with_paste": sum(1 for p in prompts if p.get("pastes")),
    }

    # ----- projects -----
    proj = defaultdict(lambda: {"sessions": 0, "prompts": 0, "tokens": 0, "cost_usd": 0.0, "sources": Counter(),
                                "first": None, "last": None, "repo": None, "titles": [], "last_words": None, "last_dt": None})
    for s in sessions:
        p = proj[s["project"]]
        p["sessions"] += 1
        p["prompts"] += len(s["prompts"])
        p["tokens"] += sess_tokens(s)
        p["cost_usd"] += sess_cost(s)
        p["sources"][s["source"]] += 1
        p["repo"] = p["repo"] or s.get("repo")
        p["first"] = min(filter(None, [p["first"], s["start_dt"]]))
        p["last"] = max(filter(None, [p["last"], s["end_dt"]]))
        for q in s["prompts"]:
            if not p["last_dt"] or q["dt"] > p["last_dt"]:
                p["last_dt"], p["last_words"] = q["dt"], redact(q["text"], 40)
        if s.get("title") and len(p["titles"]) < 12:
            p["titles"].append(redact(s["title"], 30))
    projects = []
    now = datetime.now(LOCAL_TZ)
    for name, p in sorted(proj.items(), key=lambda kv: -kv[1]["tokens"]):
        g = git_facts(p["repo"], year_start, year_end) if not name.startswith("（") else None
        last_touch = max(filter(None, [p["last"], ts(g["last_commit"]) if g and g["last_commit"] else None]))
        idle = (now - last_touch).days
        if g and g["deploy_markers"] and g["commits"] >= 20:
            status = "上线运营"
        elif g and g["commits"] >= 5 and idle <= 30:
            status = "在建"
        elif idle > 60:
            status = "烂尾"
        elif not g or g["commits"] == 0:
            status = "只聊没写"
        else:
            status = "毛坯"
        projects.append({
            "name": name, "sessions": p["sessions"], "prompts": p["prompts"], "tokens": p["tokens"],
            "cost_usd": round(p["cost_usd"], 2), "sources": dict(p["sources"]),
            "first": p["first"].date().isoformat(), "last": last_touch.date().isoformat(), "idle_days": idle,
            "git": g, "status": status, "session_titles": p["titles"], "last_words": p["last_words"],
            "git_idle_days": (now - ts(g["last_commit"])).days if g and g.get("last_commit") else None,
            "verdict_stamp": None,  # filled by the LLM using references/rubric.md + user's revenue answer
        })
    real = [p for p in projects if not p["name"].startswith("（")]
    weeks = max(1, span_days / 7)
    behavior["projects_opened"] = len(real)
    behavior["projects_alive"] = sum(1 for p in real if p["status"] in ("上线运营", "在建"))
    behavior["dig_fill_ratio"] = round(len(real) / max(1, behavior["projects_alive"]), 1)
    behavior["projects_shipped"] = sum(1 for p in real if p["status"] == "上线运营")
    behavior["new_projects_per_week"] = round(len(real) / weeks, 1)
    behavior["shipped_per_week"] = round(behavior["projects_shipped"] / weeks, 1)
    # 中途放弃：聊了不少（>= 3 次对话或 >= 15 句），git 超过 60 天没动（没有 git 就看最后一次对话）
    behavior["abandoned"] = [{"name": p["name"], "prompts": p["prompts"], "sessions": p["sessions"],
                              "idle_days": p["git_idle_days"] if p["git_idle_days"] is not None else p["idle_days"],
                              "last_words": p["last_words"]}
                             for p in real if (p["sessions"] >= 3 or p["prompts"] >= 15)
                             and (p["git_idle_days"] if p["git_idle_days"] is not None else p["idle_days"]) > 60]
    behavior["coldest"] = sorted([{"name": p["name"], "prompts": p["prompts"], "idle_days": p["idle_days"],
                                   "last_words": p["last_words"]} for p in real if p["idle_days"] > 0],
                                 key=lambda r: -r["idle_days"])[:4]

    # ----- AI-BTI -----
    def productive(s):
        if any(s["tools"].get(t, 0) for t in WRITE_TOOLS) or s["git_commits_by_ai"]:
            return True
        g = next((p["git"] for p in projects if p["name"] == s["project"]), None)
        return False if not g else False

    human_prod = sum(1 for s in human if productive(s))
    landing = 100 * (1 - human_prod / max(1, len(human)))

    rage_eff = rage + profanity_total * 2.0 + interrupts + rejects * 0.5
    temper = 100 * (rage_eff + 1) / (rage_eff + polite + 2)

    night_w = (len(night) + 0.5 * len(late)) / max(1, len(prompts))
    clock = min(100, night_w / 0.25 * 100)

    human_prompts_by_proj = Counter()
    for s in human:
        human_prompts_by_proj[s["project"]] += len(s["prompts"])
    top_share = human_prompts_by_proj.most_common(1)[0][1] / max(1, len(prompts)) if prompts else 1
    new_per_week = len(real) / weeks
    env_share = behavior["env_cmds"] / max(1, behavior["bash_cmds"])
    focus = 100 * (0.6 * (1 - top_share) + 0.3 * min(1, new_per_week / 3) + 0.1 * min(1, env_share / 0.2))

    images_pasted = sum(s.get("images", 0) for s in sessions)
    short_cnt = sum(1 for p in prompts if len(norm(p["text"])) <= 12)
    long_thought_cnt = sum(1 for p in prompts if not p.get("pastes") and len(p["text"].strip()) >= 80)
    short_share = short_cnt / max(1, len(prompts))
    paste_or_img_share = (behavior["prompts_with_paste"] + min(len(prompts), images_pasted)) / max(1, len(prompts))
    tools_per_prompt = behavior["tool_calls"] / max(1, len(prompts))
    delegate_ratio = min(1.0, tools_per_prompt / 8.0)
    long_thought_share = long_thought_cnt / max(1, len(prompts))
    agency = min(100, max(0, round(100 * (
        0.38 * min(1.0, short_share / 0.45)
        + 0.27 * min(1.0, paste_or_img_share / 0.35)
        + 0.20 * delegate_ratio
        + 0.15 * (1.0 - min(1.0, long_thought_share / 0.35))
    ))))

    scores = {"landing": landing, "temper": temper, "clock": clock, "focus": focus, "agency": agency}
    evidence = {
        "landing": {"human_sessions": len(human), "sessions_that_changed_files": human_prod,
                    "commits": sum((p["git"] or {}).get("commits", 0) for p in real),
                    "lines_added": sum((p["git"] or {}).get("lines_added", 0) for p in real),
                    "ai_coauthored_commits": sum((p["git"] or {}).get("ai_coauthored_commits", 0) for p in real)},
        "temper": {"rage_words": rage, "profanity_words": profanity_total, "polite_words": polite,
                   "interrupts": interrupts, "tool_rejects": rejects,
                   "ai_apologies": behavior["ai_apologies"], "rage_top": behavior["rage_top"]},
        "clock": {"night_00_05": len(night), "late_22_24": len(late), "prompts": len(prompts),
                  "latest": behavior["latest_prompt"]},
        "focus": {"projects": len(real), "top_project": human_prompts_by_proj.most_common(1),
                  "top_project_share": round(top_share, 3), "new_projects_per_week": round(new_per_week, 1),
                  "env_cmd_share": round(env_share, 3)},
        "agency": {"short_prompts": short_cnt, "prompts": len(prompts), "short_share": round(short_share, 3),
                   "paste_prompts": behavior["prompts_with_paste"], "images_pasted": images_pasted,
                   "tools_per_prompt": round(tools_per_prompt, 1)},
    }
    letters, axes_out = "", []
    for ax in axes_cfg["axes"]:
        sc = round(scores[ax["key"]])
        pole = ax["poles"][1] if sc >= ax["cut"] else ax["poles"][0]
        letters += pole["letter"]
        axes_out.append({"key": ax["key"], "name": ax["name"], "letter": pole["letter"], "title": pole["title"],
                         "score_toward_second_pole": sc, "poles": ax["poles"],
                         "borderline": abs(sc - ax["cut"]) <= 8, "evidence": evidence[ax["key"]]})

    # ----- 名场面 candidates (user must approve before any of these is rendered) -----
    def spice(p):
        t = p["text"]
        return (count_words(t, rage_words) * 3 + (2 if p["dt"].hour < 5 else 0)
                + (2 if re.search(r"[?？!！]{2,}", t) else 0) + (1 if len(t) <= 8 else 0))

    moments = sorted(prompts, key=spice, reverse=True)[:12]
    moments = [{"time": m["dt"].strftime("%m-%d %H:%M"), "text": redact(m["text"], 70), "spice": spice(m)}
               for m in moments if spice(m) > 0]

    if mail_data:
        mb = dict(mail_data.get("billing") or {})
        net_usd = mb.get("net_spent_usd") or 0
        if net_usd > 0 and priced > 0:
            mb["roi_multiple"] = round(priced / net_usd, 1)
        if net_usd > 0 and len(real) > 0:
            mb["cost_per_project_usd"] = round(net_usd / len(real), 2)
        total_lines_added = evidence["landing"]["lines_added"]
        if net_usd > 0 and total_lines_added >= 100:
            mb["cost_per_1k_lines_usd"] = round(net_usd / (total_lines_added / 1000), 2)
        stats_mail_billing = mb
        if not hard.get("plan_usd_per_month") and mb.get("monthly_avg_usd"):
            hard["plan_usd_per_month"] = mb["monthly_avg_usd"]
            hard["plan_source"] = "mail"
            hard["plan_multiple"] = round(monthly_cost / mb["monthly_avg_usd"], 1)
    else:
        stats_mail_billing = None

    # ----- merge mail + local Claude ban / switch / rate-limit signals -----
    local_sig = raw.get("claude_local_signals") or {}
    mail_bans = mail_data.get("claude_bans") if mail_data else None
    has_claude_use = bool(raw.get("sources", {}).get("claude-code")) or any(
        v.get("id") == "anthropic" for v in (stats_mail_billing or {}).get("by_vendor", [])
    )
    claude_ban = _merge_claude_ban(mail_bans, local_sig, stats_mail_billing, has_claude_use)

    trauma_index = min(100, round(
        min(45, (rage + interrupts * 1.5) / max(1, len(prompts)) * 450)
        + min(30, len(night) / max(1, len(prompts)) * 120)
        + min(25, hard["cache_read_share"] * 25)
    ))

    surprises_out = mine_surprises(sessions, prompts, projects, redact, polite_words, now)
    candidates = weird_requests(sessions, args.year, redact, weird_cfg, compiled_secrets)
    if candidates and candidates[0]["score"] >= weird_cfg["auto_score"]:
        surprises_out["weird"] = candidates[0]
    model_roasts = load("model_roasts.json")
    favorites = _build_favorites(hard, surprises_out, model_roasts)

    stats = {
        "generated_at": now.isoformat(timespec="seconds"),
        "timezone": str(LOCAL_TZ),
        "coverage": {
            "first": first_dt.isoformat(timespec="minutes"), "last": last_dt.isoformat(timespec="minutes"),
            "span_days": span_days, "active_days": len(active_days),
            "partial_year": span_days < 300, "annualize_factor": round(annual_factor, 1),
            "sources": raw["sources"], "unreadable_sources": raw["unreadable_sources"],
        },
        "hard": hard,
        "behavior": behavior,
        "projects": projects,
        "persona": {"type": letters, "axes": axes_out, "trauma_index": trauma_index},
        "moment_candidates": moments,
        "weird_candidates": candidates,
        "surprises": surprises_out,
        "favorites": favorites,
        "habits": habits.mine(sessions, redact, load("habits.json"), axes_cfg),
        "mail_scanned": bool(mail_data),
        "claude_ban": claude_ban,
        "mail_billing": stats_mail_billing,
        "mail_vendors_tried": mail_data.get("vendors_tried", []) if mail_data else [],
        "annualized": {
            "tokens": round(all_tokens * annual_factor),
            "api_equivalent_usd": round(priced * annual_factor),
            "energy_kwh_mid": round(mid_wh / 1000 * annual_factor, 1),
            "projects_opened": round(len(real) * annual_factor),
            "prompts": round(len(prompts) * annual_factor),
        } if span_days < 300 else None,
    }
    stats["persona"]["favorite_agent"] = (favorites.get("favorite_agent") or {}).get("name")
    stats["persona"]["favorite_model"] = (favorites.get("favorite_model") or {}).get("model")
    stats["persona"]["badges"] = habits.compute_badges(stats)
    personas_cfg = load("personas.json")
    chosen, is_hidden, overridden_from, regular_match, hidden_hits = _resolve_persona(scores, stats, personas_cfg)
    stats["persona"].update({
        "type": chosen["code"],
        "axes_letters": letters,
        "id": chosen["id"],
        "code": chosen["code"],
        "pillars": chosen["pillars"],
        "name": chosen["name"],
        "quote": chosen["quote"],
        "verdict": chosen["verdict"],
        "ai_review": chosen["ai_review"],
        "partner": chosen["partner"],
        "image": chosen["image"],
        "reason": chosen["reason"],
        "is_hidden": is_hidden,
        "overridden_from": overridden_from,
        "regular_persona": regular_match,
        "hidden_personas": hidden_hits,
        "hidden_persona": hidden_hits[0] if hidden_hits else None,
    })
    stats["world_rank"] = habits.world_rank(stats, load("benchmarks.json"))
    stats["highlights"] = habits.rank(stats)
    path = os.path.join(args.out, "stats.json")
    json.dump(stats, open(path, "w"), ensure_ascii=False, indent=1, default=str)
    print(f"wrote {path}  AI-BTI={chosen['code']} ({chosen['name']})  " + "  ".join(f"{a['name']}:{a['score_toward_second_pole']}" for a in axes_out))
    print("top surprises: " + "  ".join(f"{h['kind']}:{h['score']}" for h in stats["highlights"][:10]))


def _merge_claude_ban(mail_bans, local_sig, mail_billing, has_claude_use):
    """Combine email ban records with local Claude error/account/prompt clues without double counting."""
    local_events = list(local_sig.get("api_ban_errors") or []) + list(local_sig.get("prompt_ban_mentions") or [])
    switches = local_sig.get("account_switches", 0)
    auth_fails = local_sig.get("auth_failures", 0)
    rate_limits = local_sig.get("rate_limits", 0)
    has_local_evidence = bool(local_events or switches >= 1 or local_sig.get("spares_count", 0) >= 1 or local_sig.get("log_ban_hits", 0) >= 1)

    if mail_bans is None and not has_local_evidence and not (has_claude_use and (auth_fails >= 2 or rate_limits >= 2)):
        return None

    events = [dict(e, source="mail") for e in ((mail_bans or {}).get("events") or [])]

    def _near_existing(date_s):
        try:
            d0 = datetime.fromisoformat(date_s).date()
        except Exception:
            return False
        for ex in events:
            try:
                d1 = datetime.fromisoformat(ex["date"]).date()
                if abs((d0 - d1).days) <= 14:
                    return True
            except Exception:
                continue
        return False

    for le in local_events:
        if not _near_existing(le.get("date", "")):
            events.append({
                "date": le.get("date", "未知日期"),
                "has_appeal": False,
                "reinstated": False,
                "denied": False,
                "refund_usd": 0.0,
                "appeal_wait_days": None,
                "status": "本地信号",
                "summary": le.get("summary", "本地检测到封号或换号线索"),
                "source": le.get("source", "local"),
            })
    events.sort(key=lambda e: e.get("date", ""))

    # Account switches from local oauthAccount / debug logs if higher than known ban_count
    ban_count = len(events)
    if switches >= 1 and ban_count == 0:
        # Distinct local accounts logged in implies at least account switching (e.g. spare account)
        pass

    anth_spent = 0.0
    for v in (mail_billing or {}).get("by_vendor", []):
        if v.get("id") == "anthropic":
            anth_spent = float(v.get("net_usd") or 0)

    sources_used = []
    if mail_bans is not None:
        sources_used.append("邮箱")
    if has_claude_use or local_sig:
        sources_used.append("本地日志与对话")

    return {
        "ban_count": ban_count,
        "appeal_count": (mail_bans or {}).get("appeal_count", 0),
        "reinstated_count": (mail_bans or {}).get("reinstated_count", 0),
        "upheld_count": (mail_bans or {}).get("upheld_count", 0),
        "ban_refund_usd": (mail_bans or {}).get("ban_refund_usd", 0.0),
        "first_seen": (mail_bans or {}).get("first_seen"),
        "avg_survival_days": (mail_bans or {}).get("avg_survival_days"),
        "anthropic_spent_usd": round(anth_spent, 2),
        "events": events,
        "local_signals": {
            "distinct_accounts": local_sig.get("distinct_accounts", 0),
            "account_switches": switches,
            "spares_count": local_sig.get("spares_count", 0),
            "auth_failures": auth_fails,
            "rate_limits": rate_limits,
            "local_events": len(local_events),
        },
        "sources_used": sources_used,
    }


def _match_model_roast(model_name, roasts):
    ml = (model_name or "").lower()
    for rule in roasts.get("models", []):
        if any(p.lower() in ml for p in rule.get("patterns", [])):
            return rule.get("roast", roasts.get("model_default", ""))
    return roasts.get("model_default", "")


def _build_favorites(hard, surprises_out, roasts):
    all_tok = max(1, hard.get("tokens_total") or 0)
    models = [m for m in hard.get("by_model", []) if m.get("model") and m["model"] != "unknown" and "auto-review" not in m["model"].lower()]
    top_models = [{
        "model": m["model"],
        "tokens": m["tokens"],
        "share": round(m["tokens"] / all_tok, 4),
        "cost_usd": m.get("cost_usd"),
    } for m in models[:4]]
    fav_model = None
    if top_models:
        m0 = top_models[0]
        fav_model = {**m0, "roast": _match_model_roast(m0["model"], roasts)}

    ags = [a for a in surprises_out.get("agents", []) if a.get("sessions")]
    fav_agent = None
    if ags:
        # Prefer the agent with the most prompts among active interactive ones (or highest tokens)
        top_ag = max(ags, key=lambda a: (1 if a.get("prompts", 0) > 0 else 0, a.get("tokens", 0), a.get("prompts", 0)))
        ag_roasts = roasts.get("agents", {})
        fav_agent = {
            **top_ag,
            "roast": ag_roasts.get(top_ag.get("source"), ag_roasts.get("default", "")),
        }

    return {"favorite_model": fav_model, "favorite_agent": fav_agent, "top_models": top_models}


def _regular_reason(pid, scores, stats):
    """Build one concrete data-backed sentence explaining why a regular persona matched."""
    B = stats.get("behavior") or {}
    HB = stats.get("habits") or {}
    X = stats.get("surprises") or {}
    cov = stats.get("coverage") or {}
    prompts_total = max(1, B.get("prompts", 0))
    if pid == "stfu":
        return f"打断 AI {B.get('interrupts', 0)} 次，拒绝工具 {B.get('tool_rejects', 0)} 次"
    if pid == "pua-r":
        return f"发出 {B.get('rage_words_total', 0)} 次质疑挑刺，训得 AI 道歉 {B.get('ai_apologies', 0)} 次"
    if pid == "mad-x":
        md = B.get("meltdown_day") or {}
        return f"最破防那天情绪分飙到 {md.get('score', 0)}，凌晨 0–5 点发了 {B.get('night_prompts_00_05', 0)} 句"
    if pid == "npc-0":
        hf = HB.get("handsfree") or {}
        if hf.get("minutes"):
            return f"一句“{hf.get('text', '')[:8]}”让 AI 连干 {hf['minutes']} 分钟"
        return f"极简短指令与挂机甩手度高达 {round(scores.get('agency', 0))}%"
    if pid == "niu-m":
        return f"甩手度仅 {round(scores.get('agency', 0))}%，大量亲自写长文替 AI 擦屁股"
    if pid == "copy":
        paste_pct = round(B.get("prompts_with_paste", 0) / prompts_total * 100)
        return f"{paste_pct}% 的对话在直接粘贴搬运代码，专攻实用缝合"
    if pid == "simp":
        return f"全年对矩阵乘法说了 {B.get('polite_words_total', 0)} 次客气话"
    if pid == "mama":
        ch = (HB.get("cheer") or {}).get("count", 0)
        return f"温和夸赞 {B.get('polite_words_total', 0)} 次、欢呼 {ch} 次，还真把代码跑通了"
    if pid == "ntr-r":
        ags = [a for a in (X.get("agents") or []) if a.get("sessions", 0) >= 1]
        return f"同时周旋于 {len(ags)} 个 AI Agent 之间反复横向比稿"
    if pid == "ppt-r":
        return f"嘴炮度 {round(scores.get('landing', 0))}%，聊出宏伟蓝图但仓库几乎零落地"
    if pid == "dig-r":
        return f"累计开了 {B.get('projects_opened', 0)} 个坑，挖坑填坑比高达 {B.get('dig_fill_ratio', 1):g}:1"
    if pid == "coma":
        span = max(1, cov.get("span_days", 1))
        return f"{span} 天跨度里仅活跃 {cov.get('active_days', 0)} 天，遇错就先躺平"
    if pid == "gods":
        return f"熬夜指数 {round(scores.get('clock', 0))}%，凌晨 0–5 点贡献了 {B.get('night_prompts_00_05', 0)} 句"
    if pid == "time":
        return f"熬夜指数仅 {round(scores.get('clock', 0))}%，暴躁词仅 {B.get('rage_words_total', 0)} 次，作息极度阳间"
    if pid == "sssi":
        build_pct = round(100 - scores.get("landing", 0))
        focus_pct = round(100 - scores.get("focus", 0))
        return f"对话实干率 {build_pct}%，主力项目专注度 {focus_pct}%，情绪零破防"
    return ""


def _resolve_persona(scores, stats, personas_cfg):
    """Match the best regular 5-axis persona, then evaluate 8 hidden override branches in priority order."""
    all_personas = (personas_cfg or {}).get("personas", [])
    regular_pool = [p for p in all_personas if p.get("tier") == "regular"]
    hidden_pool = sorted([p for p in all_personas if p.get("tier") == "hidden"], key=lambda p: p.get("priority", 99))
    by_id = {p["id"]: p for p in all_personas}

    H = stats.get("hard") or {}
    B = stats.get("behavior") or {}
    HB = stats.get("habits") or {}
    X = stats.get("surprises") or {}
    cov = stats.get("coverage") or {}
    cb = stats.get("claude_ban") or {}
    mb = stats.get("mail_billing") or {}
    prompts_total = max(1, B.get("prompts", 0))
    paste_share = B.get("prompts_with_paste", 0) / prompts_total
    active_agents = len([a for a in (X.get("agents") or []) if a.get("sessions", 0) >= 3])
    total_agents = len([a for a in (X.get("agents") or []) if a.get("sessions", 0) >= 1])
    active_ratio = (cov.get("active_days") or 0) / max(1, cov.get("span_days") or 1)
    md_score = (B.get("meltdown_day") or {}).get("score") or 0
    hf_min = (HB.get("handsfree") or {}).get("minutes") or 0
    boss_share = (HB.get("boss") or {}).get("order_share") or 0
    cheer_cnt = (HB.get("cheer") or {}).get("count") or 0
    int_rate = B.get("interrupts", 0) / prompts_total

    def bonus_for(pid):
        if pid == "stfu" and (B.get("interrupts", 0) >= 10 or int_rate >= 0.08):
            return -22
        if pid == "pua-r" and B.get("rage_words_total", 0) >= 15 and B.get("ai_apologies", 0) >= 3 and B.get("profanity_words_total", 0) < 6:
            return -16
        if pid == "mad-x" and md_score >= 15 and scores.get("clock", 0) >= 60:
            return -20
        if pid == "npc-0" and (hf_min >= 35 or boss_share >= 0.65):
            return -20
        if pid == "niu-m" and scores.get("agency", 50) <= 28 and scores.get("landing", 50) <= 35:
            return -18
        if pid == "copy" and 0.15 <= paste_share < 0.35:
            return -18
        if pid == "simp" and B.get("polite_words_total", 0) >= 30 and scores.get("landing", 50) >= 50:
            return -18
        if pid == "mama" and (B.get("polite_words_total", 0) >= 25 or cheer_cnt >= 3) and scores.get("landing", 50) < 50 and scores.get("temper", 50) <= 28:
            return -20
        if pid == "ntr-r":
            if active_agents >= 3:
                return -26
            if total_agents < 2:
                return 35
        if pid == "ppt-r" and scores.get("landing", 0) >= 75 and scores.get("focus", 50) <= 40:
            return -18
        if pid == "dig-r" and B.get("projects_opened", 0) >= 6 and B.get("dig_fill_ratio", 1) >= 3:
            return -20
        if pid == "coma" and active_ratio < 0.25 and scores.get("landing", 0) >= 60:
            return -18
        if pid == "gods" and scores.get("clock", 0) >= 75 and scores.get("temper", 50) < 65:
            return -18
        if pid == "time" and scores.get("clock", 50) <= 15 and B.get("rage_words_total", 0) <= 5:
            return -20
        if pid == "sssi" and scores.get("landing", 50) <= 25 and scores.get("focus", 50) <= 30 and scores.get("clock", 50) <= 35 and scores.get("temper", 50) <= 45:
            return -22
        return 0

    def rank_regular(p):
        tgt = p.get("target") or {}
        dist = math.sqrt(sum((scores.get(k, 50) - tgt.get(k, 50)) ** 2 for k in ("landing", "temper", "clock", "focus", "agency")))
        return dist + bonus_for(p["id"])

    best_reg = min(regular_pool, key=rank_regular)
    regular_match = {
        "id": best_reg["id"],
        "code": best_reg["code"],
        "pillars": best_reg["pillars"],
        "name": best_reg["name"],
        "quote": best_reg["quote"],
        "verdict": best_reg["verdict"],
        "ai_review": best_reg.get("ai_review", ""),
        "partner": best_reg.get("partner", ""),
        "image": best_reg["image"],
        "reason": _regular_reason(best_reg["id"], scores, stats),
    }

    # Evaluate 8 hidden override branches in priority order
    hidden_hits = []

    def add_hidden(pid, reason):
        p = by_id.get(pid)
        if p:
            hidden_hits.append({
                "id": p["id"],
                "code": p["code"],
                "pillars": p["pillars"],
                "name": p["name"],
                "quote": p["quote"],
                "verdict": p["verdict"],
                "ai_review": p.get("ai_review", ""),
                "partner": p.get("partner", ""),
                "image": p["image"],
                "reason": reason,
            })

    # 1. ATM-S: Claude confirmed ban >= 1
    if cb.get("ban_count", 0) >= 1:
        add_hidden("atm-s", f"被 Claude 实锤封号 {cb['ban_count']} 次")

    # 2. NUDE: secret/credential plaintext pasted >= 3 prompts
    sec_prompts = B.get("secret_leak_prompts", 0)
    sec_labels = B.get("secret_leak_labels") or ["敏感凭证"]
    if sec_prompts >= 3:
        add_hidden("nude", f"在 {sec_prompts} 条对话里直接裸贴了 {'/'.join(sec_labels[:2])}（已本机打码）")

    # 3. CNMD: real profanity >= 6 or (>= 3 and >= 4% of prompts)
    prof_total = B.get("profanity_words_total", 0)
    if prof_total >= 6 or (prof_total >= 3 and prof_total / prompts_total >= 0.04):
        add_hidden("cnmd", f"全年对 AI 直接口吐芬芳 {prof_total} 次")

    # 4. PAY-R: real mail spend >= $500 or paid vendors >= 5
    net_usd = mb.get("net_spent_usd") or 0
    paid_v = mb.get("paid_vendor_count") or 0
    if net_usd >= 500 or paid_v >= 5:
        if net_usd > 0 and paid_v > 0:
            add_hidden("pay-r", f"真金白银花掉 ${net_usd:,.0f}，喂过 {paid_v} 家 AI 厂商")
        else:
            add_hidden("pay-r", f"付费订阅覆盖 {paid_v} 家 AI 厂商")

    # 5. SCUM: left AI on read >= 14 days & (opened >= 4 or >= 21 days)
    lor = HB.get("left_on_read") or {}
    lor_days = lor.get("days") or 0
    if lor_days >= 14 and (B.get("projects_opened", 0) >= 4 or lor_days >= 21):
        add_hidden("scum", f"把追问你的 AI 晾在原地 {lor_days:g} 天，转头开了 {B.get('projects_opened', 0)} 个坑")

    # 6. 0-THX: 0 thanks & AI said "you're right" >= 5 & prompts >= 25
    soft = X.get("soft_side") or {}
    thanks = soft.get("thanks_messages", 0)
    ai_yr = B.get("ai_says_you_right", 0)
    if thanks == 0 and ai_yr >= 5 and B.get("prompts", 0) >= 25:
        add_hidden("0-thx", f"AI 舔了你 {ai_yr} 次“你说得对”，你全年说了 0 次谢谢")

    # 7. BABY: error_feeder >= 15 images or paste ratio >= 35% (>= 15 prompts)
    ef = HB.get("error_feeder") or {}
    if (ef.get("images") or 0) >= 15:
        add_hidden("baby", f"直接扔给 AI {ef['images']} 张报错/截图")
    elif paste_share >= 0.35 and B.get("prompts_with_paste", 0) >= 15:
        add_hidden("baby", f"{round(paste_share * 100)}% 的发言都在直接粘贴报错")

    # 8. LOOP: cache_read >= 95% and (nag >= 8 or loop >= 4)
    nag_cnt = (B.get("nag") or {}).get("count") or 0
    loop_cnt = (X.get("loop") or {}).get("count") or 0
    if (H.get("cache_read_share") or 0) >= 0.95 and (nag_cnt >= 8 or loop_cnt >= 4):
        add_hidden("loop", f"{round(H['cache_read_share'] * 100)}% 算力在重读代码，重复催促 {max(nag_cnt, loop_cnt)} 次")

    # Keep priority ordering consistent even if built from helper
    prio = {p["id"]: i for i, p in enumerate(hidden_pool)}
    hidden_hits.sort(key=lambda h: prio.get(h["id"], 99))

    if hidden_hits:
        chosen = hidden_hits[0]
        is_hidden = True
        overridden_from = {"id": regular_match["id"], "code": regular_match["code"], "name": regular_match["name"]}
    else:
        chosen = regular_match
        is_hidden = False
        overridden_from = None

    return chosen, is_hidden, overridden_from, regular_match, hidden_hits


if __name__ == "__main__":
    main()
