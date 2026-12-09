#!/usr/bin/env python3
"""Read-only mail scanner for AI subscriptions, ROI, and Claude ban history.

Supports local Gmail CLI (`gmail readonly read`) or an explicit JSON file (`--mail-json`)
for offline testing / other mail exports. Everything stays on this machine.

Output: <out>/mail.json
"""
import argparse
import html
import json
import os
import re
import shutil
import subprocess
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

HERE = os.path.dirname(os.path.abspath(__file__))
REF = os.path.join(HERE, "..", "references")
LOCAL_TZ = datetime.now().astimezone().tzinfo

MSG_SPLIT_RE = re.compile(r"(?:^|\n)--- Message \d+ ---\r?\n")
PAGE_TOKEN_RE = re.compile(r"--page-token\s+[\"']?([^\s\"']+)[\"']?")
STYLE_SCRIPT_RE = re.compile(r"<(style|script|head)\b[^>]*>.*?</\1>", re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")


def load_rules(path=None):
    with open(path or os.path.join(REF, "mail_rules.json"), encoding="utf-8") as fh:
        return json.load(fh)


def strip_html(raw):
    if not raw:
        return ""
    text = raw
    if "<" in text and ">" in text:
        text = STYLE_SCRIPT_RE.sub(" ", text)
        text = re.sub(r"<(br|p|div|tr|li|h[1-6])\b[^>]*>", "\n", text, flags=re.I)
        text = TAG_RE.sub(" ", text)
    text = html.unescape(text)
    lines = [" ".join(ln.split()) for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln)


def parse_mail_date(raw):
    if not raw:
        return None
    raw = raw.strip()
    try:
        dt = parsedate_to_datetime(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(LOCAL_TZ)
    except Exception:
        pass
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=LOCAL_TZ)
        return dt.astimezone(LOCAL_TZ)
    except Exception:
        return None


def parse_gmail_read_output(stdout):
    """Parse `gmail readonly read` text output into normalized message dicts."""
    if not stdout:
        return [], None
    page_token = None
    m_tok = PAGE_TOKEN_RE.search(stdout)
    if m_tok:
        page_token = m_tok.group(1)

    chunks = MSG_SPLIT_RE.split(stdout)
    messages = []
    for chunk in chunks[1:]:
        parts = re.split(r"\r?\n---\r?\n", chunk, maxsplit=1)
        if len(parts) < 2:
            continue
        hdr_text, body_raw = parts[0], parts[1]
        hdrs = {}
        for line in hdr_text.splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                hdrs[k.strip().lower()] = v.strip()
        # Drop trailing pagination hint line if present
        body_raw = re.sub(r"\n?Use --page-token\s+.*$", "", body_raw, flags=re.S | re.I)
        body_clean = strip_html(body_raw)
        messages.append({
            "id": hdrs.get("id") or f"{hdrs.get('date', '')}|{hdrs.get('from', '')}|{hdrs.get('subject', '')}",
            "date": hdrs.get("date", ""),
            "from": hdrs.get("from", ""),
            "subject": hdrs.get("subject", ""),
            "body": body_clean,
        })
    return messages, page_token


def run_gmail_query(query, max_results=50, max_pages=2):
    all_msgs = []
    token = None
    for _ in range(max_pages):
        cmd = ["gmail", "readonly", "read", "--max", str(max_results)]
        if token:
            cmd.extend(["--page-token", token])
        cmd.extend(["--", query])
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=45)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or r.stdout or "gmail cli failed").strip())
        msgs, next_tok = parse_gmail_read_output(r.stdout)
        all_msgs.extend(msgs)
        if not next_tok or not msgs:
            break
        token = next_tok
    return all_msgs


def fetch_from_gmail(rules, days=365, max_per_query=50):
    after_dt = datetime.now(LOCAL_TZ) - timedelta(days=days)
    after_q = f"after:{after_dt.strftime('%Y/%m/%d')}"
    seen = set()
    collected = []
    errors = []
    for qname, tmpl in rules.get("gmail_queries", {}).items():
        q = tmpl.replace("{after}", after_q).strip()
        try:
            msgs = run_gmail_query(q, max_results=max_per_query)
            for m in msgs:
                key = (m.get("date", ""), m.get("from", "").lower(), m.get("subject", ""))
                if key in seen:
                    continue
                seen.add(key)
                m["_query"] = qname
                collected.append(m)
        except Exception as exc:
            errors.append(f"{qname}: {exc}")
    return collected, errors


def _has_any(text, phrases):
    tl = text.lower()
    return any(p.lower() in tl for p in phrases)


def _extract_amount(text, subject, fx_to_usd):
    """Extract the most likely paid/refunded amount from receipt/invoice text."""
    combined = f"{subject}\n{text}"
    # Avoid matching promotional copy like "$20/month" when an explicit total exists
    anchor_rx = re.compile(
        r"(?:amount\s*paid|total\s*paid|amount\s*charged|amount\s*refunded|refund\s*amount|"
        r"total\s*amount|total|charged|paid|subtotal|实付|合计|总计|金额|退款)"
        r"[^0-9$\u00a5\u20ac\u00a3]{0,20}"
        r"(?:(US\$|USD|CNY|RMB|EUR|GBP|HKD|JPY|SGD|\$|¥|￥|€|£)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
        r"|([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(USD|CNY|RMB|EUR|GBP|HKD|JPY|SGD))",
        re.I,
    )
    generic_rx = re.compile(
        r"(?:(US\$|USD|CNY|RMB|EUR|GBP|HKD|JPY|SGD|\$|¥|￥|€|£)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
        r"|([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(USD|CNY|RMB|EUR|GBP|HKD|JPY|SGD))",
        re.I,
    )
    sym_map = {"$": "USD", "US$": "USD", "¥": "CNY", "￥": "CNY", "€": "EUR", "£": "GBP"}

    def to_usd(cur, val_str):
        try:
            amt = float(val_str.replace(",", ""))
        except ValueError:
            return None
        cur_u = cur.upper()
        cur_u = sym_map.get(cur_u, sym_map.get(cur, cur_u))
        rate = fx_to_usd.get(cur_u)
        if not rate:
            return None
        usd = amt * rate
        if 0.5 <= usd <= 3000:
            return round(usd, 2), cur_u, round(amt, 2)
        return None

    for rx in (anchor_rx, generic_rx):
        candidates = []
        for m in rx.finditer(combined):
            cur = m.group(1) or m.group(4)
            val = m.group(2) or m.group(3)
            # Skip obvious rate descriptions like "$5 / 1M tokens"
            tail = combined[m.end():m.end() + 18].lower()
            if rx is generic_rx and re.match(r"\s*/\s*(1m|million|1k|token|page|min)", tail):
                continue
            parsed = to_usd(cur, val)
            if parsed:
                candidates.append(parsed)
        if candidates:
            return candidates[0]
    return None


def _match_vendor(sender, subject, body, rules):
    sender_l = (sender or "").lower()
    head_l = f"{subject}\n{body[:1200]}".lower()
    for v in rules.get("vendors", []):
        if any(dom in sender_l for dom in v.get("domains", [])):
            # For shared domains like google.com or github.com, require product keyword match too
            if any(dom in ("google.com", "github.com", "capcut.com") for dom in v.get("domains", [])) and \
               "payments.google.com" not in sender_l:
                if not any(kw in head_l for kw in v.get("keywords", [])):
                    continue
            return v
    for v in rules.get("vendors", []):
        if any(kw in head_l for kw in v.get("keywords", [])):
            return v
    return None


def analyze_messages(messages, rules, since_dt=None):
    ban_cfg = rules["claude_ban"]
    bill_cfg = rules["billing_signals"]
    fx = rules["fx_to_usd"]
    usd_to_cny = rules.get("usd_to_cny", 7.25)
    dedup_days = rules.get("ban_dedup_days", 14)

    parsed_msgs = []
    for m in messages:
        dt = parse_mail_date(m.get("date"))
        if since_dt and dt and dt < since_dt:
            continue
        body = strip_html(m.get("body", ""))
        parsed_msgs.append({
            "id": m.get("id", ""),
            "dt": dt,
            "date": dt.date().isoformat() if dt else None,
            "from": m.get("from", ""),
            "subject": m.get("subject", ""),
            "body": body,
        })
    parsed_msgs.sort(key=lambda x: x["dt"] or datetime.min.replace(tzinfo=LOCAL_TZ))

    # ----- 1. Claude ban & survival detection -----
    ban_signals = []
    anthropic_first_seen = None
    for m in parsed_msgs:
        sender_l = m["from"].lower()
        subj_l = m["subject"].lower()
        text_l = f"{subj_l}\n{m['body'].lower()}"
        is_anthropic = _has_any(sender_l, ban_cfg["sender_keywords"]) or _has_any(text_l, ban_cfg["brand_keywords"])
        if not is_anthropic:
            continue
        if m["date"] and (anthropic_first_seen is None or m["date"] < anthropic_first_seen):
            anthropic_first_seen = m["date"]

        if _has_any(subj_l, ban_cfg["false_positive_phrases"]):
            continue

        is_denied = _has_any(text_l, ban_cfg["appeal_denied_phrases"])
        is_reinstated = _has_any(text_l, ban_cfg["appeal_reinstated_phrases"])
        is_appeal_recv = _has_any(text_l, ban_cfg["appeal_received_phrases"])
        is_ban = _has_any(text_l, ban_cfg["ban_phrases"]) and not (is_denied or is_reinstated or is_appeal_recv)
        is_refund = _has_any(text_l, ban_cfg["refund_phrases"]) and _has_any(sender_l + " " + text_l, ["anthropic", "claude"])

        if not (is_ban or is_denied or is_reinstated or is_appeal_recv or is_refund):
            continue

        amt_info = _extract_amount(m["body"], m["subject"], fx) if is_refund else None
        ban_signals.append({
            "dt": m["dt"],
            "date": m["date"] or "未知日期",
            "is_ban": is_ban,
            "is_denied": is_denied,
            "is_reinstated": is_reinstated,
            "is_appeal_recv": is_appeal_recv,
            "is_refund": is_refund,
            "refund_usd": amt_info[0] if amt_info else 0.0,
            "subj": m["subject"][:60],
        })

    # Merge signals belonging to the same ban incident within `ban_dedup_days`
    ban_events = []
    for sig in ban_signals:
        cur = ban_events[-1] if ban_events else None
        same_window = False
        if cur and sig["dt"] and cur["_last_dt"]:
            gap_days = (sig["dt"] - cur["_last_dt"]).total_seconds() / 86400
            if sig["is_ban"] and cur["reinstated"]:
                same_window = False
            elif sig["is_ban"] and cur["_has_ban_notice"] and gap_days <= 3:
                same_window = True
            elif not sig["is_ban"] and gap_days <= 60 and not cur["reinstated"]:
                # Appeals/refunds for an open ban often arrive weeks later (e.g. 24 days)
                same_window = True
            elif gap_days <= dedup_days and not cur["_has_ban_notice"]:
                same_window = True

        if not same_window:
            # Do not create a standalone ban event from an orphan small refund without ban/appeal context
            if not (sig["is_ban"] or sig["is_denied"] or sig["is_reinstated"] or sig["is_appeal_recv"]):
                continue
            ev = {
                "date": sig["date"],
                "_first_dt": sig["dt"],
                "_last_dt": sig["dt"],
                "_has_ban_notice": sig["is_ban"],
                "has_appeal": sig["is_appeal_recv"] or sig["is_denied"] or sig["is_reinstated"],
                "reinstated": sig["is_reinstated"],
                "denied": sig["is_denied"],
                "refund_usd": round(sig["refund_usd"], 2),
                "appeal_wait_days": None,
                "status": "申诉复活" if sig["is_reinstated"] else "申诉驳回" if sig["is_denied"] else "封禁中",
                "summary": "收到账号停用/封禁通知" if sig["is_ban"] else "触发风控申诉记录",
            }
            ban_events.append(ev)
        else:
            cur["_last_dt"] = sig["dt"] or cur["_last_dt"]
            if sig["is_ban"]:
                cur["_has_ban_notice"] = True
                cur["summary"] = "收到账号停用/封禁通知"
            if sig["is_appeal_recv"] or sig["is_denied"] or sig["is_reinstated"]:
                cur["has_appeal"] = True
            if sig["is_reinstated"]:
                cur["reinstated"] = True
                cur["denied"] = False
                cur["status"] = "申诉复活"
                if cur.get("_first_dt") and sig["dt"]:
                    cur["appeal_wait_days"] = max(1, (sig["dt"].date() - cur["_first_dt"].date()).days)
            elif sig["is_denied"] and not cur["reinstated"]:
                cur["denied"] = True
                cur["status"] = "申诉驳回"
                if cur.get("_first_dt") and sig["dt"]:
                    cur["appeal_wait_days"] = max(1, (sig["dt"].date() - cur["_first_dt"].date()).days)
            if sig["is_refund"] and sig["refund_usd"] > 0:
                cur["refund_usd"] = round(cur["refund_usd"] + sig["refund_usd"], 2)

    for ev in ban_events:
        if ev["refund_usd"] > 0 and ev["status"] == "封禁中":
            ev["status"] = "封号并退款"
        if ev["denied"] and ev["refund_usd"] > 0:
            ev["summary"] = f"申诉驳回，退回 ${ev['refund_usd']:g}"
        elif ev["reinstated"]:
            ev["summary"] = "申诉通过，账号一度复活"
        elif ev["denied"]:
            ev["summary"] = "申诉未通过，维持封禁"
        elif ev["refund_usd"] > 0:
            ev["summary"] = f"账号停用并触发退款 ${ev['refund_usd']:g}"
        ev.pop("_first_dt", None)
        ev.pop("_last_dt", None)
        ev.pop("_has_ban_notice", None)

    ban_count = len(ban_events)
    appeal_count = sum(1 for e in ban_events if e["has_appeal"])
    reinstated_count = sum(1 for e in ban_events if e["reinstated"])
    upheld_count = sum(1 for e in ban_events if e["denied"])
    ban_refund_usd = round(sum(e["refund_usd"] for e in ban_events), 2)

    avg_survival_days = None
    if ban_count >= 1 and anthropic_first_seen:
        try:
            d_first = datetime.fromisoformat(anthropic_first_seen).date()
            d_last_ban = datetime.fromisoformat(ban_events[-1]["date"]).date()
            span = max(1, (d_last_ban - d_first).days)
            avg_survival_days = round(span / ban_count)
        except Exception:
            pass

    claude_bans = {
        "ban_count": ban_count,
        "appeal_count": appeal_count,
        "reinstated_count": reinstated_count,
        "upheld_count": upheld_count,
        "ban_refund_usd": ban_refund_usd,
        "first_seen": anthropic_first_seen,
        "avg_survival_days": avg_survival_days,
        "events": ban_events,
    }

    # ----- 2. AI subscriptions & billing -----
    vendors_tried = set()
    vendor_acc = defaultdict(lambda: {"name": "", "category": "ai", "spent_usd": 0.0, "refund_usd": 0.0, "charges": 0, "refunds": 0, "dates": []})
    tx_seen = set()
    bill_dates = []

    for m in parsed_msgs:
        sender_l = m["from"].lower()
        if any(dom in sender_l for dom in bill_cfg.get("ignore_sender_domains", [])):
            continue
        v = _match_vendor(m["from"], m["subject"], m["body"], rules)
        if not v:
            continue
        subj_l = m["subject"].lower()
        combined_l = f"{subj_l}\n{m['body'].lower()}"
        if _has_any(combined_l, bill_cfg["welcome_phrases"]) or _has_any(subj_l, bill_cfg.get("subject_charge_phrases", [])):
            vendors_tried.add(v["name"])

        if _has_any(combined_l, bill_cfg["ignore_phrases"]):
            continue

        is_refund = _has_any(subj_l, bill_cfg["refund_phrases"]) or (
            _has_any(subj_l, bill_cfg.get("subject_charge_phrases", [])) and _has_any(combined_l, bill_cfg["refund_phrases"])
        )
        is_charge = _has_any(subj_l, bill_cfg.get("subject_charge_phrases", [])) or (
            ("invoice+" in sender_l or "billing@" in sender_l or "receipt" in sender_l) and _has_any(combined_l, bill_cfg["charge_phrases"])
        )
        if not (is_refund or is_charge):
            continue

        amt_info = _extract_amount(m["body"], m["subject"], fx)
        if not amt_info:
            continue
        usd, _, _ = amt_info
        kind = "refund" if is_refund and not ("receipt" in m["subject"].lower() and "refund" not in m["subject"].lower()) else "charge"
        dedup_key = (v["id"], m["date"] or "", kind, round(usd, 2))
        if dedup_key in tx_seen:
            continue
        tx_seen.add(dedup_key)

        acc = vendor_acc[v["id"]]
        acc["name"] = v["name"]
        acc["category"] = v.get("category", "ai")
        if kind == "refund":
            acc["refund_usd"] += usd
            acc["refunds"] += 1
        else:
            acc["spent_usd"] += usd
            acc["charges"] += 1
        if m["date"]:
            acc["dates"].append(m["date"])
            bill_dates.append(m["date"])
        vendors_tried.add(v["name"])

    by_vendor = []
    for vid, acc in vendor_acc.items():
        net = round(max(0.0, acc["spent_usd"] - acc["refund_usd"]), 2)
        ds = sorted(acc["dates"])
        by_vendor.append({
            "id": vid,
            "name": acc["name"],
            "category": acc["category"],
            "spent_usd": round(acc["spent_usd"], 2),
            "refund_usd": round(acc["refund_usd"], 2),
            "net_usd": net,
            "charges": acc["charges"],
            "refunds": acc["refunds"],
            "first_date": ds[0] if ds else None,
            "last_date": ds[-1] if ds else None,
        })
    by_vendor.sort(key=lambda x: (-x["net_usd"], -x["spent_usd"]))

    total_spent = round(sum(x["spent_usd"] for x in by_vendor), 2)
    total_refunded = round(sum(x["refund_usd"] for x in by_vendor), 2)
    net_spent = round(max(0.0, total_spent - total_refunded), 2)

    if bill_dates:
        d0 = datetime.fromisoformat(min(bill_dates)).date()
        d1 = datetime.fromisoformat(max(bill_dates)).date()
        span_months = max(1.0, min(12.0, ((d1 - d0).days + 30) / 30.0))
        active_months = len({d[:7] for d in bill_dates})
    else:
        span_months = 1.0
        active_months = 0

    billing = {
        "total_spent_usd": total_spent,
        "total_refunded_usd": total_refunded,
        "net_spent_usd": net_spent,
        "net_spent_cny_est": round(net_spent * usd_to_cny),
        "monthly_avg_usd": round(net_spent / span_months, 2) if net_spent > 0 else 0.0,
        "active_months": active_months,
        "paid_vendor_count": sum(1 for x in by_vendor if x["charges"] > 0),
        "by_vendor": by_vendor,
    }

    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "messages_scanned": len(parsed_msgs),
        "vendors_tried": sorted(vendors_tried),
        "claude_bans": claude_bans,
        "billing": billing,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "..", "out"))
    ap.add_argument("--source", choices=("auto", "gmail", "json"), default="auto")
    ap.add_argument("--mail-json", default=None, help="path to JSON list of raw messages [{date,from,subject,body}]")
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--max", type=int, default=50)
    ap.add_argument("--rules", default=None)
    args = ap.parse_args()

    rules = load_rules(args.rules)
    since_dt = datetime.now(LOCAL_TZ) - timedelta(days=args.days)
    errors = []

    if args.source == "json" or (args.source == "auto" and args.mail_json):
        if not args.mail_json:
            raise SystemExit("--mail-json is required when --source json")
        with open(args.mail_json, encoding="utf-8") as fh:
            raw_msgs = json.load(fh)
        source_used = "json"
    elif args.source == "gmail":
        if not shutil.which("gmail"):
            raise SystemExit("未检测到 gmail CLI，请先安装并授权 gmail 只读插件，或导出邮件列表后使用 --mail-json <path>。")
        raw_msgs, errors = fetch_from_gmail(rules, days=args.days, max_per_query=args.max)
        source_used = "gmail"
    elif args.source == "auto":
        if not shutil.which("gmail"):
            print("未检测到 gmail CLI，已跳过邮箱自动扫描（可继续使用本机多源分析，或导出邮件列表后用 --mail-json 传入）。")
            return
        raw_msgs, errors = fetch_from_gmail(rules, days=args.days, max_per_query=args.max)
        source_used = "gmail"
    else:
        raw_msgs, source_used = [], "none"

    result = analyze_messages(raw_msgs, rules, since_dt=since_dt if source_used == "gmail" else None)
    result["source"] = source_used
    if errors:
        result["warnings"] = errors

    os.makedirs(args.out, exist_ok=True)
    out_path = os.path.join(args.out, "mail.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)

    cb = result["claude_bans"]
    bl = result["billing"]
    print(
        f"wrote {out_path}: scanned={result['messages_scanned']} "
        f"claude_bans={cb['ban_count']} (reinstated={cb['reinstated_count']}, refund=${cb['ban_refund_usd']}) "
        f"net_spent=${bl['net_spent_usd']} vendors={len(result['vendors_tried'])}"
    )


if __name__ == "__main__":
    main()
