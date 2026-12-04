#!/usr/bin/env python3
"""Breeze 旁白配音 + 旁白时间轴（Python 3 标准库 + ffmpeg）。

  python3 tts.py balance                                   # 余额
  python3 tts.py voices --search 男声                       # 列声线（id  名字  描述）
  python3 tts.py audition --voices voc_a,voc_b,voc_c --text "脚本里的一句" --out review/voices
                                                           # 每个候选一条试听，给用户用耳朵选
  python3 tts.py run --lines audio/vo-lines.json --out audio/vo [--voice voc_x] [--style "沉稳克制的纪录片旁白"]
                                                           # 逐句合成（已存在的跳过，--force 重做，--only VO03,VO07 只做几句）
  python3 tts.py timing --lines audio/vo-lines.json --vo audio/vo-t --out design/vo.js [--start 0.5] [--gap 0.6]
                                                           # 按每句实际时长排时间轴 → design/vo.js + audio/vo-timing.json

vo-lines.json：{"lines": [{"id": "VO01", "text": "……"}, …]}
  每句可选："t": 12.0（固定起点，用来给画面让位）· "gap": 1.2（这句之前多留的空白）· "style": "…"（单句表演指令）

Key：BREEZE_API_KEY / BREEZE_VOICE_ID（scripts/setup.py 配置；见 keys.py）。Key 从不打印。
计费：汉字 2 单位、其它字符 1 单位，10 单位 = 1 credit；run 之前先打印估算。
"""
import argparse
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keys  # noqa: E402

BASE = "https://api.breeze.blue/v1"
UA = "yyl-terrain-doc/1.0"        # Breeze 的边缘防护会拦 Python-urllib 默认 UA（403 空响应）


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """带 Key 的请求不跟随跳转（Key 会跟着去别的地址）。"""
    def redirect_request(self, *args, **kwargs):
        return None


def need_key():
    k = keys.get("BREEZE_API_KEY")
    if not k:
        sys.exit("缺少 BREEZE_API_KEY：先运行  python3 scripts/setup.py")
    return k


def call(method, path, query=None, body=None, timeout=120):
    key = need_key()
    q = ("?" + urllib.parse.urlencode({k: v for k, v in query.items() if v})) if query else ""
    headers = {"xi-api-key": key, "User-Agent": UA}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{BASE}{path}{q}", data=data, headers=headers, method=method)
    for attempt in range(4):
        try:
            with urllib.request.build_opener(NoRedirect).open(req, timeout=timeout) as r:
                return r.read(), r.headers.get("Content-Type", "")
        except urllib.error.HTTPError as e:
            detail = e.read().decode("utf-8", "replace")[:600].replace(key, "<key>")
            if e.code == 429 and attempt < 3:
                time.sleep(20)
                continue
            if e.code in (401, 403):
                sys.exit(f"Breeze 拒绝了请求（HTTP {e.code}）：Key 无效或过期？重新运行 scripts/setup.py。{detail}")
            raise RuntimeError(f"Breeze HTTP {e.code}: {detail}") from None
        except urllib.error.URLError as e:
            if attempt < 3:
                time.sleep(5)
                continue
            raise RuntimeError(f"连不上 Breeze：{e.reason}") from None


def get_json(path, query=None):
    raw, _ = call("GET", path, query, timeout=30)
    return json.loads(raw)


def units(text):
    return sum(2 if (0x4E00 <= ord(c) <= 0x9FFF or 0x3400 <= ord(c) <= 0x4DBF or 0x3040 <= ord(c) <= 0x30FF
                     or 0xAC00 <= ord(c) <= 0xD7AF) else 1 for c in text)


def to_wav(data, dst):
    p = subprocess.run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", "pipe:0", "-ac", "1", "-ar", "48000",
                        "-c:a", "pcm_s24le", dst], input=data, stderr=subprocess.PIPE)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg 解不开返回的音频：" + p.stderr.decode()[-200:])
    return duration(dst)


def duration(path):
    d = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                       stdout=subprocess.PIPE, text=True).stdout.strip()
    return float(d or 0)


def synth(text, voice, dst, style=None, speed=1.0):
    body = {"text": text, "model_id": keys.get("BREEZE_MODEL", "breeze-tts-2"), "voice_settings": {"speed": speed}}
    if style:
        body["instructions"] = style
    raw, ctype = call("POST", f"/text-to-speech/{urllib.parse.quote(voice)}", {"output_format": "wav"}, body)
    if "json" in ctype:
        raise RuntimeError("Breeze 没有返回音频：" + raw.decode("utf-8", "replace")[:300])
    return to_wav(raw, dst)


def load_lines(path):
    data = json.load(open(path, encoding="utf-8"))
    lines = data["lines"] if isinstance(data, dict) else data
    for l in lines:
        if "-" in l["text"] or "—" in l["text"]:
            print(f"提醒：{l['id']} 含连字符/破折号，TTS 容易读错或停顿怪，建议改成逗号。")
    return lines


def cmd_balance(a):
    b = get_json("/balance")
    print(f"Breeze 余额：{b.get('balance')} credits")


def cmd_voices(a):
    data = get_json("/voices", {"search": a.search})
    items = data.get("voices", data if isinstance(data, list) else [])
    for v in items[: a.limit]:
        print(f"{v.get('voice_id') or v.get('id')}  {v.get('name', '')}  {(v.get('description') or '')[:80]}")
    if not items:
        print("没有找到。换个关键词，比如：男声 / 女声 / 纪录片 / 低沉 / 旁白")


def cmd_audition(a):
    os.makedirs(a.out, exist_ok=True)
    for i, voice in enumerate([v.strip() for v in a.voices.split(",") if v.strip()], 1):
        dst = os.path.join(a.out, f"{i:02d}-{voice}.wav")
        d = synth(a.text, voice, dst, a.style, a.speed)
        print(f"{dst}  {d:.1f}s")
    print("把这些文件发给用户试听，让用户选一个；选定后 setup.py --voice <id> 或 run --voice <id>。")


def cmd_run(a):
    voice = a.voice or keys.get("BREEZE_VOICE_ID")
    if not voice:
        sys.exit("还没选声线：先 tts.py voices / audition 试听，再 run --voice <id>（或 setup.py 里设默认）")
    lines = load_lines(a.lines)
    only = {x.strip() for x in a.only.split(",")} if a.only else None
    todo = [l for l in lines if (not only or l["id"] in only)
            and (a.force or not os.path.exists(os.path.join(a.out, f"{l['id']}.wav")))]
    est = sum(units(l["text"]) for l in todo) / 10
    print(f"Breeze：要合成 {len(todo)} 句，约 {est:.1f} credits（声线 {voice}）")
    if a.dry_run or not todo:
        return
    os.makedirs(a.out, exist_ok=True)
    for l in todo:
        dst = os.path.join(a.out, f"{l['id']}.wav")
        d = synth(l["text"], l.get("voice", voice), dst, l.get("style", a.style), l.get("speed", a.speed))
        print(f"{l['id']}  {d:5.2f}s  {l['text'][:28]}")


def cmd_timing(a):
    lines = load_lines(a.lines)
    t, out, timing = a.start, [], []
    for l in lines:
        f = os.path.join(a.vo, f"{l['id']}.wav")
        if not os.path.exists(f):
            sys.exit(f"缺 {f}：先 run（再 voice_treat.py 处理到 {a.vo}）")
        d = round(duration(f), 2)
        if "t" in l:
            if l["t"] < t - 0.01:
                print(f"提醒：{l['id']} 固定起点 {l['t']} 早于上一句结束 {t:.2f}，会重叠。")
            t = l["t"]
        else:
            t += l.get("gap", 0)
        out.append({"id": l["id"], "t": round(t, 2), "d": d, "text": l["text"]})
        timing.append([l["id"], round(t, 2), d])
        t += d + a.gap
    total = round(t - a.gap + a.tail, 2)
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as f:
        f.write("// 由 scripts/tts.py timing 生成。改旁白后重跑，别手改。\n")
        f.write(f"export const VO_END = {total};\n")
        f.write("export const VO = " + json.dumps(out, ensure_ascii=False) + ";\n")
    tj = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(a.out))), "audio", "vo-timing.json")
    with open(tj, "w", encoding="utf-8") as f:
        json.dump(timing, f, ensure_ascii=False)
    print(f"{len(out)} 句，旁白到 {total}s 结束 → {a.out}、{tj}")
    for o in out:
        print(f"  {o['id']}  {o['t']:7.2f} → {o['t'] + o['d']:7.2f}  {o['text'][:24]}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("balance")
    p = sub.add_parser("voices"); p.add_argument("--search", default=""); p.add_argument("--limit", type=int, default=40)
    p = sub.add_parser("audition"); p.add_argument("--voices", required=True); p.add_argument("--text", required=True)
    p.add_argument("--out", default="review/voices"); p.add_argument("--style"); p.add_argument("--speed", type=float, default=1.0)
    p = sub.add_parser("run"); p.add_argument("--lines", default="audio/vo-lines.json"); p.add_argument("--out", default="audio/vo")
    p.add_argument("--voice"); p.add_argument("--style"); p.add_argument("--speed", type=float, default=1.0)
    p.add_argument("--only"); p.add_argument("--force", action="store_true"); p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("timing"); p.add_argument("--lines", default="audio/vo-lines.json"); p.add_argument("--vo", default="audio/vo-t")
    p.add_argument("--out", default="design/vo.js"); p.add_argument("--start", type=float, default=0.5)
    p.add_argument("--gap", type=float, default=0.6); p.add_argument("--tail", type=float, default=4.0)
    a = ap.parse_args()
    {"balance": cmd_balance, "voices": cmd_voices, "audition": cmd_audition, "run": cmd_run, "timing": cmd_timing}[a.cmd](a)


if __name__ == "__main__":
    main()
