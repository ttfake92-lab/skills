#!/usr/bin/env python3
"""Scan local AI-agent transcripts and write one normalized sessions file.

Everything stays on this machine. Output: <out>/sessions.json

Usage: python3 collect.py [--out DIR] [--since YYYY-MM-DD]
"""
import argparse
import glob
import hashlib
import json
import os
import re
import subprocess
from collections import Counter
from datetime import datetime, timezone

HOME = os.path.expanduser("~")

# ---------- text classifiers shared by every adapter ----------

INTERRUPT_RE = re.compile(r"^\[Request interrupted by user")
REJECT_RE = re.compile(r"(doesn't want to proceed|tool use was rejected|user rejected|User declined)", re.I)
APOLOGY_RE = re.compile(r"(抱歉|对不起|我的错|是我疏忽|I apologi[sz]e|my mistake|sorry)", re.I)
YOU_RIGHT_RE = re.compile(r"(你说得对|你说的对|您说得对|you'?re (absolutely )?right)", re.I)
ENV_CMD_RE = re.compile(
    r"^\s*(sudo\s+)?(brew|pip3?|uv\s+(pip|sync|add)|npm\s+(i|install|ci)|pnpm\s+(i|install|add)|yarn\s+(add|install)?|"
    r"conda|pyenv|nvm|apt(-get)?|docker(\s+compose)?\s+(build|pull)|poetry\s+(install|add)|cargo\s+install|xcode-select|"
    r"export\s+PATH|chmod|which|python3?\s+-m\s+venv)\b"
)


PASTE_RE = re.compile(r"<pasted_content[^>]*>.*?</pasted_content[^>]*>", re.S)
REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
NOISE_PROMPT_RES = [
    re.compile(r"^I hit my usage limit while you were working", re.I),
    re.compile(r"Please continue from where you left off", re.I),
    re.compile(r"^(?:You've hit|Hit)\s+(?:your\s+)?(?:session|usage|rate)\s+limit", re.I),
    re.compile(r"^# AGENTS\.md instructions for\b", re.I),
    re.compile(r"^<(?:INSTRUCTIONS|environment_context|turn_aborted|system-reminder|local-command)", re.I),
    re.compile(r"^\[Automatically resumed", re.I),
]
CLAUDE_BAN_ERR_RE = re.compile(
    r"account has been disabled|organization has been disabled|account_disabled|"
    r"account.{0,20}(?:suspended|banned|revoked|terminated)|permission_error",
    re.I,
)
CLAUDE_AUTH_ERR_RE = re.compile(r"authentication_failed|OAuth access token has expired|Please run /login", re.I)
CLAUDE_RATE_ERR_RE = re.compile(r"rate_limit|hit your session limit|429", re.I)
PROMPT_BAN_MENTION_RE = re.compile(
    r"(?:claude|anthropic).{0,16}(?:被封|封号|封了|封禁|号挂了|号死了|换号)|"
    r"(?:又被封|号又封|号被封|换了个?\s*claude|备用号)",
    re.I,
)


def clean_prompt(text):
    """Return (the user's own words, number of pasted blocks)."""
    pastes = len(PASTE_RE.findall(text))
    t = PASTE_RE.sub(" [粘贴] ", REMINDER_RE.sub(" ", text))
    return " ".join(t.split()), pastes


def is_noise_prompt(text):
    t = text.strip()
    if ((not t) or t.startswith("<") or t.startswith(">>> ") or t.startswith("[Image") or t.startswith("Base directory for this skill")
            or t.startswith("This session is being continued from a previous conversation")
            or t.startswith("Caveat: The messages below")):
        return True
    return any(rx.search(t) for rx in NOISE_PROMPT_RES)


TURN_IDLE_S = 1800


def close_turn(sess):
    """Attach to the latest prompt how long the AI kept working on it and how many tools it ran."""
    if not sess["prompts"]:
        return
    p = sess["prompts"][-1]
    if "work_s" in p:
        return
    end = sess.get("_turn_end")
    if end and p["ts"] and end > p["ts"]:
        p["work_s"] = int((end - p["ts"]).total_seconds())
    p["tools"] = sess.get("_turn_tools", 0)


def ai_event(sess, ts, text=None, tools=0):
    """The AI did something (spoke or ran a tool). Drives turn length and reply-speed stats."""
    if text:
        sess["_ai_text"] = text
    end = sess.get("_turn_end")
    if sess.get("_turn_open") and ts is not None and end is not None:
        if (ts - end).total_seconds() > TURN_IDLE_S:
            sess["_turn_open"] = False   # a long silence means this is not the same turn any more
        else:
            sess["_turn_end"] = max(end, ts)
            sess["_turn_tools"] = sess.get("_turn_tools", 0) + tools
    if ts is not None and (sess.get("_ai_last") is None or ts > sess["_ai_last"]):
        sess["_ai_last"] = ts


def add_prompt(sess, ts, text, images=0):
    if is_noise_prompt(text):
        return False
    words, pastes = clean_prompt(text)
    if not words:
        return False
    close_turn(sess)
    p = {"ts": ts, "text": words, "pastes": pastes}
    if images:
        p["images"] = images
    prev = sess["prompts"][-1]["ts"] if sess["prompts"] else None
    last_ai = sess.get("_ai_last")
    if ts and last_ai and last_ai <= ts and (prev is None or last_ai > prev):
        p["wait_s"] = int((ts - last_ai).total_seconds())   # how long the AI's answer sat before you replied
        if p["wait_s"] >= 6 * 3600 and sess.get("_ai_text"):
            p["prev_ai"] = " ".join(sess["_ai_text"].split())[-120:]   # what it said before you went quiet
    sess["prompts"].append(p)
    sess["_turn_tools"], sess["_turn_end"], sess["_turn_open"] = 0, ts, ts is not None
    return True


def parse_ts(s):
    """ISO string or epoch (s/ms) -> aware datetime. Placeholder dates (0001-01-01, epoch 0) count as unknown."""
    if s is None:
        return None
    try:
        if isinstance(s, (int, float)):
            dt = datetime.fromtimestamp(s / 1000 if s > 1e11 else s, tz=timezone.utc)
        else:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    except (ValueError, OverflowError, OSError):
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt if dt.year >= 2015 else None


_repo_cache = {}


def repo_root(cwd):
    """Map a working directory (including removed worktrees) to its main repo path."""
    if not cwd:
        return None
    if cwd in _repo_cache:
        return _repo_cache[cwd]
    root = re.sub(r"/\.claude/worktrees/[^/]+.*$", "", cwd)
    root = re.sub(r"/\.worktrees?/[^/]+.*$", "", root)
    if os.path.isdir(root):
        try:
            common = subprocess.run(
                ["git", "-C", root, "rev-parse", "--path-format=absolute", "--git-common-dir"],
                capture_output=True, text=True, timeout=5,
            ).stdout.strip()
            if common.endswith("/.git"):
                root = common[: -len("/.git")]
        except Exception:
            pass
    _repo_cache[cwd] = root
    return root


def new_session(source, sid):
    return {
        "source": source, "id": sid, "title": None, "cwd": None, "repo": None,
        "start": None, "end": None,
        "prompts": [],            # [{ts, text}]  user's own words
        "interrupts": [],         # [ts]
        "rejects": [],            # [ts]
        "ai_apologies": 0, "ai_you_right": 0, "ai_messages": 0,
        "tools": Counter(), "env_cmds": 0, "bash_cmds": 0, "git_commits_by_ai": 0,
        "lines_added": 0, "lines_removed": 0,
        "usage": {},              # model -> {input, output, cache_read, cache_write_5m, cache_write_1h, thinking}
        "pr_links": set(),
        "images": 0, "ai_chars": 0,
    }


def touch(sess, ts):
    if ts is None:
        return
    if sess["start"] is None or ts < sess["start"]:
        sess["start"] = ts
    if sess["end"] is None or ts > sess["end"]:
        sess["end"] = ts


def add_usage(sess, model, inp=0, out=0, cr=0, cw5=0, cw1h=0, think=0):
    u = sess["usage"].setdefault(model or "unknown", Counter())
    u["input"] += inp or 0
    u["output"] += out or 0
    u["cache_read"] += cr or 0
    u["cache_write_5m"] += cw5 or 0
    u["cache_write_1h"] += cw1h or 0
    u["thinking"] += think or 0


def scan_ai_text(sess, text):
    sess["ai_chars"] += len(text or "")
    if APOLOGY_RE.search(text):
        sess["ai_apologies"] += 1
    if YOU_RIGHT_RE.search(text):
        sess["ai_you_right"] += 1


def scan_bash(sess, cmd):
    sess["bash_cmds"] += 1
    if ENV_CMD_RE.search(cmd or ""):
        sess["env_cmds"] += 1
    if re.search(r"\bgit\s+commit\b", cmd or ""):
        sess["git_commits_by_ai"] += 1


# ---------- adapter: Claude Code (CLI + desktop Code tab) ----------

def collect_claude_code():
    files = glob.glob(os.path.join(HOME, ".claude/projects/*/*.jsonl"))
    files += glob.glob(os.path.join(HOME, ".claude/projects/*/*/subagents/*.jsonl"))
    sessions = {}
    api_ban_days = {}
    auth_fail_days = set()
    rate_limit_keys = set()
    for path in files:
        is_sub = "/subagents/" in path
        seen_msg = set()
        with open(path, errors="ignore") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                sid = d.get("sessionId")
                if not sid:
                    continue
                sess = sessions.setdefault(sid, new_session("claude-code", sid))
                t = d.get("type")
                ts = parse_ts(d.get("timestamp"))
                if d.get("isApiErrorMessage") or d.get("error"):
                    err_blob = f"{d.get('error', '')} {(d.get('message') or {}).get('content', '')}"
                    day_s = ts.date().isoformat() if ts else "未知日期"
                    if CLAUDE_BAN_ERR_RE.search(err_blob):
                        api_ban_days.setdefault(day_s, {"date": day_s, "source": "local_api_error",
                                                        "summary": "Claude Code 本地触发账号停用/403 报错"})
                    elif CLAUDE_AUTH_ERR_RE.search(err_blob):
                        auth_fail_days.add(day_s)
                    elif CLAUDE_RATE_ERR_RE.search(err_blob):
                        rate_limit_keys.add((day_s, sid))
                if d.get("cwd") and not sess["cwd"]:
                    sess["cwd"] = d["cwd"]
                if t in ("custom-title", "ai-title"):
                    sess["title"] = d.get("customTitle") or d.get("aiTitle") or sess["title"]
                elif t == "pr-link":
                    sess["pr_links"].add(d.get("prUrl") or d.get("prNumber"))
                elif t == "user" and not is_sub:
                    touch(sess, ts)
                    content = d.get("message", {}).get("content")
                    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content or [])
                    n_img = sum(1 for b in blocks if isinstance(b, dict) and b.get("type") == "image")
                    sess["images"] += n_img
                    for b in blocks:
                        if b.get("type") == "text":
                            txt = b.get("text", "")
                            if INTERRUPT_RE.match(txt.strip()):
                                sess["interrupts"].append(ts)
                            elif not d.get("isMeta"):
                                if add_prompt(sess, ts, txt, n_img):
                                    n_img = 0
                        elif b.get("type") == "tool_result":
                            c = b.get("content")
                            ctext = c if isinstance(c, str) else " ".join(
                                x.get("text", "") for x in (c or []) if isinstance(x, dict))
                            if REJECT_RE.search(ctext[:400]):
                                sess["rejects"].append(ts)
                            elif INTERRUPT_RE.match(ctext.strip()):
                                sess["interrupts"].append(ts)
                elif t == "assistant":
                    touch(sess, ts)
                    msg = d.get("message", {})
                    mid = msg.get("id")
                    for b in msg.get("content") or []:
                        if b.get("type") == "text":
                            scan_ai_text(sess, b.get("text", ""))
                            if not is_sub:
                                ai_event(sess, ts, b.get("text", ""))
                        elif b.get("type") == "tool_use":
                            if not is_sub:
                                ai_event(sess, ts, tools=1)
                            name = b.get("name", "?")
                            sess["tools"][name] += 1
                            if name == "Bash":
                                scan_bash(sess, (b.get("input") or {}).get("command", ""))
                    if mid and mid not in seen_msg:  # streamed blocks repeat the same message id
                        seen_msg.add(mid)
                        sess["ai_messages"] += 1
                        u = msg.get("usage") or {}
                        cc = u.get("cache_creation") or {}
                        cw1h = cc.get("ephemeral_1h_input_tokens", 0)
                        cw5 = cc.get("ephemeral_5m_input_tokens", u.get("cache_creation_input_tokens", 0) - cw1h)
                        add_usage(sess, msg.get("model"), u.get("input_tokens"), u.get("output_tokens"),
                                  u.get("cache_read_input_tokens"), cw5, cw1h,
                                  (u.get("output_tokens_details") or {}).get("thinking_tokens"))
                elif t == "cost-state":
                    sess["lines_added"] = max(sess["lines_added"], d.get("totalLinesAdded", 0))
                    sess["lines_removed"] = max(sess["lines_removed"], d.get("totalLinesRemoved", 0))
    return list(sessions.values()), {
        "api_ban_errors": sorted(api_ban_days.values(), key=lambda x: x["date"]),
        "auth_failures": len(auth_fail_days),
        "rate_limits": len(rate_limit_keys),
    }


# ---------- adapter: Codex CLI / Codex app (rollout jsonl) ----------

def collect_codex():
    files = glob.glob(os.path.join(HOME, ".codex/sessions/**/rollout-*.jsonl"), recursive=True)
    files += glob.glob(os.path.join(HOME, ".codex/archived_sessions/**/*.jsonl"), recursive=True)
    out = []
    for path in files:
        sess = new_session("codex", os.path.basename(path))
        last_total = None
        model = "codex"
        with open(path, errors="ignore") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                ts = parse_ts(d.get("timestamp"))
                p = d.get("payload") or {}
                typ = d.get("type")
                if typ == "session_meta":
                    sess["cwd"] = p.get("cwd") or sess["cwd"]
                    src = p.get("source")
                    # sub-agents (guardian review, spawned workers) put machine text in the user role: not your words
                    if (isinstance(src, dict) and "subagent" in src) or p.get("parent_thread_id") \
                            or p.get("thread_source") not in (None, "user"):
                        sess["subagent"] = True
                elif typ == "turn_context":
                    model = p.get("model") or model
                elif typ == "response_item" and p.get("type") == "message":
                    touch(sess, ts)
                    texts = [c.get("text", "") for c in p.get("content") or [] if isinstance(c, dict)]
                    if p.get("role") == "user" and not sess.get("subagent"):
                        n_img = sum(1 for c in p.get("content") or [] if isinstance(c, dict) and c.get("type") == "input_image")
                        sess["images"] += n_img
                        for txt in texts:
                            if add_prompt(sess, ts, txt, n_img):
                                n_img = 0
                    elif p.get("role") == "assistant":
                        sess["ai_messages"] += 1
                        for txt in texts:
                            scan_ai_text(sess, txt)
                            ai_event(sess, ts, txt)
                elif typ == "response_item" and p.get("type") in ("function_call", "local_shell_call"):
                    name = p.get("name") or "shell"
                    sess["tools"][name] += 1
                    ai_event(sess, ts, tools=1)
                    args = p.get("arguments") or ""
                    if "shell" in name or "exec" in name:
                        scan_bash(sess, args if isinstance(args, str) else json.dumps(args))
                elif typ == "event_msg" and p.get("type") == "token_count":
                    last_total = ((p.get("info") or {}).get("total_token_usage")) or last_total
                elif typ == "event_msg" and p.get("type") == "turn_aborted":
                    sess["interrupts"].append(ts)
        if last_total:
            cached = last_total.get("cached_input_tokens", 0)
            add_usage(sess, model, last_total.get("input_tokens", 0) - cached, last_total.get("output_tokens", 0),
                      cached, 0, 0, last_total.get("reasoning_output_tokens", 0))
        if sess["prompts"] or sess["ai_messages"]:
            out.append(sess)
    return out


# ---------- adapter: Gemini CLI (~/.gemini/tmp/*/chats) ----------

def collect_gemini_cli():
    out = []
    for path in glob.glob(os.path.join(HOME, ".gemini/tmp/*/chats/*.json")):
        try:
            d = json.load(open(path))
        except Exception:
            continue
        sess = new_session("gemini-cli", d.get("sessionId", os.path.basename(path)))
        for m in d.get("messages", []):
            ts = parse_ts(m.get("timestamp"))
            touch(sess, ts)
            txt = m.get("content") if isinstance(m.get("content"), str) else ""
            if m.get("type") == "user":
                add_prompt(sess, ts, txt)
            elif m.get("type") == "gemini":
                sess["ai_messages"] += 1
                scan_ai_text(sess, txt)
                ai_event(sess, ts, txt, tools=len(m.get("toolCalls") or []))
                tk = m.get("tokens") or {}
                add_usage(sess, m.get("model", "gemini"), tk.get("input", 0) - tk.get("cached", 0),
                          tk.get("output", 0), tk.get("cached", 0), 0, 0, tk.get("thoughts", 0))
        if sess["prompts"]:
            out.append(sess)
    return out


# ---------- adapter: Kimi Code (CLI + desktop, ~/.kimi-code/sessions/*/*/agents/*/wire.jsonl) ----------

def collect_kimi_code():
    base = os.path.join(HOME, ".kimi-code")
    workdirs = {}
    try:
        for line in open(os.path.join(base, "session_index.jsonl")):
            d = json.loads(line)
            workdirs[d.get("sessionId")] = d.get("workDir")
    except (OSError, ValueError):
        pass
    sessions = {}
    for path in glob.glob(os.path.join(base, "sessions/*/*/agents/*/wire.jsonl")):
        parts = path.split(os.sep)
        sid, agent = parts[-4], parts[-2]
        sess = sessions.setdefault(sid, new_session("kimi-code", sid))
        sess["cwd"] = sess["cwd"] or workdirs.get(sid)
        with open(path, errors="ignore") as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue
                t = d.get("type")
                ts = parse_ts(d.get("time") or d.get("created_at"))
                touch(sess, ts)
                if t == "turn.prompt" and agent == "main" and (d.get("origin") or {}).get("kind") == "user":
                    txt = " ".join(p.get("text", "") for p in d.get("input") or [] if p.get("type") == "text")
                    add_prompt(sess, ts, txt)
                    if sess["prompts"]:
                        sess["title"] = sess["title"] or sess["prompts"][0]["text"][:24]
                elif t == "usage.record":
                    u = d.get("usage") or {}
                    add_usage(sess, d.get("model"), u.get("inputOther"), u.get("output"),
                              u.get("inputCacheRead"), u.get("inputCacheCreation"), 0, 0)
                elif t == "turn.ended" and d.get("reason") in ("cancelled", "canceled", "interrupted", "aborted"):
                    sess["interrupts"].append(ts)
                elif t == "context.append_loop_event":
                    e = d.get("event") or {}
                    main_agent = agent == "main"
                    if e.get("type") == "content.part" and (e.get("part") or {}).get("type") == "text":
                        scan_ai_text(sess, e["part"].get("text", ""))
                        if main_agent:
                            ai_event(sess, ts, e["part"].get("text", ""))
                    elif e.get("type") == "step.end":
                        sess["ai_messages"] += 1
                        if main_agent:
                            ai_event(sess, ts)
                    elif e.get("type") == "tool.call":
                        name = e.get("name", "?")
                        sess["tools"][name] += 1
                        if main_agent:
                            ai_event(sess, ts, tools=1)
                        if name.lower() in ("bash", "shell"):
                            scan_bash(sess, (e.get("args") or {}).get("command", ""))
                    elif e.get("type") == "tool.result" and REJECT_RE.search(json.dumps(e.get("result"))[:400]):
                        sess["rejects"].append(ts)
    return [s for s in sessions.values() if s["prompts"] or s["ai_messages"]]


# ---------- adapter: DeepSeek Harness desktop (zstd-compressed jsonl) ----------

def _zstd_read(path):
    data = open(path, "rb").read()
    try:
        from compression import zstd  # Python 3.14+
        return zstd.decompress(data)
    except ImportError:
        pass
    try:
        import zstandard
        return zstandard.ZstdDecompressor().stream_reader(data).read()
    except ImportError:
        pass
    try:
        return subprocess.run(["zstd", "-dc", path], capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None


def collect_deepseek_harness():
    base = os.path.join(HOME, "Library/Application Support/dsh-desktop/harness/sessions")
    out = []
    for path in glob.glob(os.path.join(base, "*/*/session.v4.jsonl.zstd")):
        raw = _zstd_read(path)
        if raw is None:
            SKIPPED["deepseek-harness"] = "needs Python 3.14, the zstandard package, or the zstd CLI"
            break
        sess = new_session("deepseek-harness", os.path.basename(os.path.dirname(path)))
        for line in raw.decode("utf-8", "ignore").splitlines():
            try:
                d = json.loads(line)
            except ValueError:
                continue
            t, data = d.get("type"), d.get("data") or {}
            ts = parse_ts(d.get("time") or d.get("createdAt"))
            if t == "session":
                sess["cwd"] = d.get("cwd")
                touch(sess, ts)
            elif t == "session/title":
                sess["title"] = data.get("title") or sess["title"]
            elif t == "user/message" and (data.get("source") or {}).get("kind") == "user":
                touch(sess, ts)
                txt = " ".join(b.get("text", "") for b in data.get("content") or [] if b.get("type") == "text")
                add_prompt(sess, ts, txt)
            elif t == "assistant/message":
                touch(sess, ts)
                msg = data.get("message") or {}
                sess["ai_messages"] += 1
                for b in msg.get("content") or []:
                    if b.get("type") == "text":
                        scan_ai_text(sess, b.get("text", ""))
                        ai_event(sess, ts, b.get("text", ""))
                ai_event(sess, ts)
                u = data.get("usage") or {}
                add_usage(sess, (msg.get("source") or {}).get("model", "deepseek"), u.get("inputTokens"),
                          u.get("outputTokens"), u.get("cacheReadTokens"), u.get("cacheWriteTokens"), 0, 0)
            elif t == "tool/call":
                name = data.get("name", "?")
                sess["tools"][name] += 1
                ai_event(sess, ts, tools=1)
                if name == "bash":
                    try:
                        scan_bash(sess, json.loads(data.get("arguments") or "{}").get("command", ""))
                    except ValueError:
                        pass
            elif t == "approval/decided" and str(data.get("outcome", "")).startswith(("denied", "rejected")):
                sess["rejects"].append(ts)
            elif t == "turn/end":
                r = (data.get("reason") or {})
                if r.get("kind") == "aborted" and (r.get("reason") or {}).get("kind") != "disposed":
                    sess["interrupts"].append(ts)
        if sess["prompts"] or sess["ai_messages"]:
            out.append(sess)
    return out


# ---------- adapter: Antigravity (summaries only; step bodies are protobuf) ----------

def collect_antigravity():
    import sqlite3
    out, seen = [], set()
    for db in glob.glob(os.path.join(HOME, ".gemini/antigravity*/conversation_summaries.db")):
        try:
            con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
            rows = con.execute("select conversation_id, title, step_count, last_modified_time, workspace_uris, "
                               "last_user_input_time from conversation_summaries").fetchall()
        except sqlite3.Error:
            continue
        for cid, title, steps, modified, uris, last_input in rows:
            if cid in seen:
                continue
            seen.add(cid)
            sess = new_session("antigravity", cid)
            sess["title"] = title
            try:
                sess["cwd"] = (json.loads(uris or "[]") or [None])[0]
                sess["cwd"] = sess["cwd"] and sess["cwd"].replace("file://", "")
            except ValueError:
                pass
            touch(sess, parse_ts(modified.replace(" ", "T") if isinstance(modified, str) else modified))
            touch(sess, parse_ts(last_input) if last_input else None)
            sess["ai_messages"] = steps or 0
            sess["text_unavailable"] = True
            out.append(sess)
    return out


ADAPTERS = {
    "claude-code": collect_claude_code,
    "codex": collect_codex,
    "gemini-cli": collect_gemini_cli,
    "kimi-code": collect_kimi_code,
    "deepseek-harness": collect_deepseek_harness,
    "antigravity": collect_antigravity,
}
SKIPPED = {}

# Sources we know exist but cannot read yet; reported so the skill can say so honestly.
KNOWN_UNREADABLE = {
    "cursor": "~/Library/Application Support/Cursor/User/workspaceStorage/*/state.vscdb",
    "chatgpt-app": "history lives in the cloud; needs the user's data export zip",
    "gemini-app": "history lives in the cloud; needs Google Takeout",
    "claude-app-chat": "history lives in the cloud; needs the user's data export zip",
}


def detect_unreadable():
    found = dict((k, {"where": v}) for k, v in SKIPPED.items())
    checks = {
        "cursor": glob.glob(os.path.join(HOME, "Library/Application Support/Cursor/User/workspaceStorage/*/state.vscdb")),
        "chatgpt-app": glob.glob("/Applications/ChatGPT.app"),
        "gemini-app": glob.glob("/Applications/Gemini.app"),
        "claude-app-chat": glob.glob("/Applications/Claude.app"),
    }
    for k, hits in checks.items():
        if hits:
            found[k] = {"items": len(hits), "where": KNOWN_UNREADABLE[k]}
    return found


def _hash8(val):
    return hashlib.sha256(str(val).encode("utf-8")).hexdigest()[:8]


def collect_claude_local_signals(sessions, cc_signals):
    """Collect privacy-safe local clues of Claude bans, account switches, auth drops, and rate limits."""
    acct_hashes = set()
    cfg_files = [os.path.join(HOME, ".claude.json"), os.path.join(HOME, ".claude.json.backup")]
    cfg_files += glob.glob(os.path.join(HOME, ".claude/backups/.claude.json*"))
    for fp in cfg_files:
        try:
            d = json.load(open(fp, errors="ignore"))
            oa = d.get("oauthAccount") or {}
            if oa.get("accountUuid"):
                acct_hashes.add(_hash8(oa["accountUuid"]))
        except Exception:
            pass

    for fp in glob.glob(os.path.join(HOME, ".claude/debug/*"))[:200] + glob.glob(os.path.join(HOME, ".claude/telemetry/*"))[:200]:
        try:
            txt = open(fp, errors="ignore").read(200000)
            for m in re.finditer(r"\"?(?:account_?uuid|accountUuid)\"?\s*[:=]\s*\"?([0-9a-f-]{8,})\"?", txt, re.I):
                acct_hashes.add(_hash8(m.group(1)))
        except Exception:
            pass

    spares_dir = os.path.join(HOME, ".claude/spares")
    spares_count = sum(1 for n in os.listdir(spares_dir) if not n.startswith(".")) if os.path.isdir(spares_dir) else 0

    log_ban_hits = 0
    for fp in glob.glob(os.path.join(HOME, "Library/Logs/Claude/*.log")):
        try:
            txt = open(fp, errors="ignore").read(500000)
            log_ban_hits += len(re.findall(r"account.{0,20}(?:disabled|suspended|banned)|organization.{0,20}disabled", txt, re.I))
        except Exception:
            pass

    # User explicitly mentioning Claude ban / switching accounts in prompts (deduped by 14-day window)
    mention_events = []
    all_p = sorted(((p, s) for s in sessions for p in s.get("prompts", []) if p.get("ts")), key=lambda ps: ps[0]["ts"])
    last_dt = None
    for p, _ in all_p:
        txt = p["text"]
        if len(txt) > 120 or "[粘贴]" in txt:
            continue
        if PROMPT_BAN_MENTION_RE.search(txt):
            dt = p["ts"]
            if last_dt is None or (dt - last_dt).days >= 14:
                last_dt = dt
                mention_events.append({
                    "date": dt.date().isoformat(),
                    "source": "local_prompt",
                    "summary": "对话里提到 Claude 封号或切备用号",
                })

    return {
        "api_ban_errors": cc_signals.get("api_ban_errors", []),
        "auth_failures": cc_signals.get("auth_failures", 0),
        "rate_limits": cc_signals.get("rate_limits", 0),
        "distinct_accounts": len(acct_hashes),
        "account_switches": max(0, len(acct_hashes) - 1),
        "spares_count": spares_count,
        "log_ban_hits": log_ban_hits,
        "prompt_ban_mentions": mention_events,
    }


def read_sessions(since=None, prompts_only=False):
    """Read transcripts without collecting separate account or project data or writing any files."""
    sessions, per_source = [], {}
    cc_signals = {}
    for name, fn in ADAPTERS.items():
        if prompts_only and name == "antigravity":  # no user messages in this adapter
            continue
        if name == "claude-code":
            got, cc_signals = fn()
        else:
            got = fn()
        got = [s for s in got if s["end"] and (since is None or s["end"] >= since)]
        per_source[name] = len(got)
        sessions.extend(got)
    return sessions, per_source, cc_signals


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "out"))
    ap.add_argument("--since", help="only keep sessions that end on/after this date (YYYY-MM-DD)")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    since = datetime.fromisoformat(args.since).replace(tzinfo=timezone.utc) if args.since else None
    sessions, per_source, cc_signals = read_sessions(since)
    claude_local_signals = collect_claude_local_signals(sessions, cc_signals)

    for s in sessions:
        close_turn(s)
        for k in [k for k in s if k.startswith("_")]:
            del s[k]
        s["repo"] = repo_root(s["cwd"])
        s["tools"] = dict(s["tools"])
        s["pr_links"] = sorted(str(x) for x in s["pr_links"])
        s["usage"] = {k: dict(v) for k, v in s["usage"].items()}

    def enc(o):
        if isinstance(o, datetime):
            return o.isoformat()
        raise TypeError(o)

    path = os.path.join(args.out, "sessions.json")
    with open(path, "w") as fh:
        json.dump({"generated_at": datetime.now(timezone.utc), "sources": per_source,
                   "unreadable_sources": detect_unreadable(),
                   "claude_local_signals": claude_local_signals,
                   "sessions": sessions},
                  fh, ensure_ascii=False, default=enc)
    print(f"wrote {path}: {per_source}, unreadable: {list(detect_unreadable())}")


if __name__ == "__main__":
    main()
