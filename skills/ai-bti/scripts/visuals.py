"""Pick a few images per project so the report can *show* what the user built, not just count it.

Local only. Copies are shrunk to <=720px and stripped of metadata (EXIF, GPS) into out/visuals/.
Nothing is uploaded. The report page lets the user hide any image before exporting.

Sources, best first:
  1. rendered outputs in the repo: final / output / preview / poster / cover / screenshot / demo (images, or a frame from a video)
  2. images tracked in git (docs screenshots, public assets)
  3. screenshots the user pasted into Claude Code chats (only with --chat-images, opt-in)

Usage: python3 scripts/visuals.py [--out out] [--per-project 6] [--chat-images]
"""
import argparse
import base64
import glob
import json
import os
import re
import subprocess
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
IMG = (".png", ".jpg", ".jpeg", ".webp", ".gif")
VID = (".mp4", ".mov", ".webm", ".m4v")
SKIP_DIRS = {"node_modules", ".git", ".venv", "venv", "__pycache__", ".next", ".cache", "worktrees", "site-packages", "Pods", "DerivedData"}
GOOD = re.compile(r"(^|[/_.-])(final|output|outputs|export|preview|poster|cover|screenshot|screenshots|screen|demo|gallery|hero|banner|og|showcase|thumbnail|result|render)([/_.-]|$)", re.I)
PRIVATE = re.compile(r"(wechat|weixin|微信|qr|qrcode|二维码|group|群|invoice|receipt|发票|passport|id[-_]?card|身份证|license|证件|contract|合同|bank|银行|statement|payslip|工资)", re.I)
BAD = re.compile(r"(frames?|seq|mask|cand|\.thumbs|textures?|sprites?|icons?|fonts?|avatar|references?|prep|raw|tmp_|segments?|parts?|chunks?|cache|fixtures?|test-?data|__)(/|$)", re.I)


def ffprobe_duration(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=20)
        return float(r.stdout.strip())
    except Exception:
        return 0.0


def shrink(src, dst, at=None):
    """Write a <=720px JPEG with no metadata. For videos, grab the frame at `at` seconds."""
    cmd = ["ffmpeg", "-y", "-loglevel", "error"] + (["-ss", f"{at:.2f}"] if at is not None else []) + ["-i", src,
           "-frames:v", "1", "-map_metadata", "-1", "-vf", "scale='min(720,iw)':'min(1280,ih)':force_original_aspect_ratio=decrease",
           "-q:v", "4", dst]
    r = subprocess.run(cmd, capture_output=True, timeout=60)
    return r.returncode == 0 and os.path.exists(dst)


def size_of(path):
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                            "-of", "csv=p=0", path], capture_output=True, text=True, timeout=20)
        w, h = r.stdout.strip().split(",")[:2]
        return int(w), int(h)
    except Exception:
        return 0, 0


def walk(repo, max_depth=7):
    base = repo.rstrip("/").count("/")
    for root, dirs, files in os.walk(repo):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
        if root.count("/") - base >= max_depth:
            dirs[:] = []
        for f in files:
            yield os.path.join(root, f)


def score(rel, size, tracked, is_video):
    s = 0
    if GOOD.search(rel):
        s += 6
    if re.search(r"(^|/)final\.", rel, re.I):
        s += 4
    if BAD.search(rel):
        s -= 8
    if re.search(r"(^|/)(docs?|public|static|assets|screenshots?|output)/", rel, re.I):
        s += 2
    if tracked:
        s += 2
    if is_video:
        s += 2
    s += min(3, size / 400_000)
    return s


def candidates(repo):
    tracked = set(subprocess.run(["git", "-C", repo, "ls-files"], capture_output=True, text=True).stdout.splitlines()) \
        if os.path.isdir(os.path.join(repo, ".git")) else set()
    out = []
    for path in walk(repo):
        low = path.lower()
        is_img, is_vid = low.endswith(IMG), low.endswith(VID)
        if not (is_img or is_vid):
            continue
        try:
            size = os.path.getsize(path)
        except OSError:
            continue
        if (is_img and size < 30_000) or (is_vid and size < 300_000):
            continue
        rel = os.path.relpath(path, repo)
        if PRIVATE.search(rel):
            continue  # QR codes, chats, documents: never show these
        sc = score(rel, size, rel in tracked, is_vid)
        if sc > 0:
            out.append((sc, path, rel, is_vid))
    out.sort(key=lambda x: -x[0])
    return out


def chat_images(project_sessions):
    """Yield (session_id, idx, bytes, media_type) for images the user pasted into Claude Code chats."""
    for sid, path in project_sessions:
        k = 0
        for line in open(path, errors="ignore"):
            if '"image"' not in line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("type") != "user":
                continue
            content = d.get("message", {}).get("content")
            for b in content if isinstance(content, list) else []:
                if isinstance(b, dict) and b.get("type") == "image" and b.get("source", {}).get("type") == "base64":
                    k += 1
                    yield sid, k, base64.b64decode(b["source"]["data"]), b["source"].get("media_type", "image/png")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(HERE, "..", "out"))
    ap.add_argument("--per-project", type=int, default=6)
    ap.add_argument("--chat-images", action="store_true", help="also use screenshots pasted into Claude Code chats (opt-in)")
    a = ap.parse_args()
    out = os.path.abspath(a.out)
    sessions = json.load(open(os.path.join(out, "sessions.json")))["sessions"]
    stats = json.load(open(os.path.join(out, "stats.json")))
    names = [p["name"] for p in stats["projects"] if not p["name"].startswith("（")]

    repo_of, cc_files = {}, defaultdict(list)
    for s in sessions:
        repo = (s.get("repo") or s.get("cwd") or "").rstrip("/")
        if not repo or repo == HOME:
            continue
        name = os.path.basename(repo)
        repo_of.setdefault(name, repo)
        if s["source"] == "claude-code":
            for f in glob.glob(os.path.join(HOME, ".claude/projects/*", s["id"] + ".jsonl")):
                cc_files[name].append((s["id"], f))

    vis_dir = os.path.join(out, "visuals")
    os.makedirs(vis_dir, exist_ok=True)
    manifest = {"note": "Local copies, <=720px, metadata stripped. Hide any of them in the report before exporting.", "projects": {}}
    seen = set()  # same file copied into two repos shows once
    for idx, name in enumerate(names):
        repo = repo_of.get(name)
        items, used_dirs = [], set()
        if repo and os.path.isdir(repo) and not os.path.isdir(os.path.join(repo, ".git")) and any(
                os.path.isdir(os.path.join(repo, d, ".git")) for d in os.listdir(repo) if not d.startswith(".")):
            repo = None  # a folder of projects (e.g. ~/projects), not a project
        slug = f"p{idx:02d}"
        if repo and os.path.isdir(repo):
            for sc, path, rel, is_vid in candidates(repo):
                d = os.path.dirname(rel)
                fp = (os.path.getsize(path), hash(open(path, "rb").read(1 << 20)))
                if d in used_dirs or fp in seen:
                    continue
                dst = os.path.join(vis_dir, f"{slug}-{len(items) + 1:02d}.jpg")
                at = None
                if is_vid:
                    dur = ffprobe_duration(path)
                    if dur <= 0:
                        continue
                    at = dur * .35
                if not shrink(path, dst, at):
                    continue
                w, h = size_of(dst)
                used_dirs.add(d)
                seen.add(fp)
                items.append({"id": os.path.basename(dst)[:-4], "file": f"visuals/{os.path.basename(dst)}", "w": w, "h": h,
                              "kind": "video_frame" if is_vid else "image",
                              "origin": re.sub(r"[A-Za-z0-9_-]{24,}", "…", rel)[-60:]})
                if len(items) >= a.per_project:
                    break
        if a.chat_images and len(items) < a.per_project:
            for sid, k, data, mt in chat_images(cc_files.get(name, [])):
                ext = ".png" if "png" in mt else ".jpg"
                tmp = os.path.join(vis_dir, f".tmp{ext}")
                open(tmp, "wb").write(data)
                dst = os.path.join(vis_dir, f"{slug}-{len(items) + 1:02d}.jpg")
                ok = shrink(tmp, dst)
                os.remove(tmp)
                if ok:
                    w, h = size_of(dst)
                    items.append({"id": os.path.basename(dst)[:-4], "file": f"visuals/{os.path.basename(dst)}", "w": w, "h": h,
                                  "kind": "chat_screenshot", "origin": "你贴给 AI 的截图"})
                if len(items) >= a.per_project:
                    break
        manifest["projects"][name] = items
        print(f"{name}: {len(items)} visuals")
    json.dump(manifest, open(os.path.join(out, "visuals.json"), "w"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
