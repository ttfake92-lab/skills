#!/usr/bin/env python3
"""Key store shared by every script in this Skill (Python 3 standard library only).

Where a key is looked up, first hit wins:
  1. the process environment (export BREEZE_API_KEY=...)
  2. a .env in the current working directory (a project of your own)
  3. ~/.config/yyl-terrain-doc/.env   (written by scripts/setup.py, chmod 600)

  python3 scripts/keys.py list      # which keys are set (never prints a value)
  python3 scripts/keys.py path      # where the config file lives

Keys never go into the Skill folder, film files, prompts or logs.
"""
import os
import sys
from pathlib import Path

CONFIG_DIR = Path(os.environ.get("YYL_TERRAIN_DOC_HOME", Path.home() / ".config" / "yyl-terrain-doc"))
CONFIG_FILE = CONFIG_DIR / ".env"

KNOWN = [
    ("BREEZE_API_KEY", "必填", "Breeze 配音（https://breeze.blue 控制台 → API Keys）"),
    ("BREEZE_VOICE_ID", "必填", "Breeze 旁白声线，setup.py 里试听后选定"),
    ("BREEZE_MODEL", "可选", "默认 breeze-tts-2"),
    ("TIKHUB_API_KEY", "必填", "TikHub 素材搜索（https://user.tikhub.io → API Token）"),
    ("PEXELS_API_KEY", "可选", "Pexels 免费可商用实拍（https://www.pexels.com/api/）"),
    ("PIXABAY_API_KEY", "可选", "Pixabay 免费素材"),
    ("UNSPLASH_ACCESS_KEY", "可选", "Unsplash 免费图片"),
]


def _parse(path):
    out = {}
    try:
        text = Path(path).read_text(encoding="utf-8")
    except OSError:
        return out
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        if line.startswith("export "):
            line = line[7:]
        k, v = line.split("=", 1)
        v = v.strip()
        if v[:1] in "\"'" and v[-1:] == v[:1]:
            v = v[1:-1]
        elif " #" in v:
            v = v.split(" #", 1)[0].strip()
        out[k.strip()] = v
    return out


def load_all():
    """Merged view: config file < ./.env < environment."""
    merged = {}
    merged.update(_parse(CONFIG_FILE))
    merged.update(_parse(Path.cwd() / ".env"))
    merged.update({k: v for k, v in os.environ.items() if k in {n for n, _, _ in KNOWN} or k.endswith("_API_KEY")})
    return merged


def get(name, default=None):
    v = load_all().get(name, "")
    return v.strip() if v and v.strip() else default


def export_to_environ():
    """Put the stored keys into os.environ (without overriding what is already set) for scripts that read os.getenv."""
    for k, v in load_all().items():
        if v and k not in os.environ:
            os.environ[k] = v


def save(updates):
    """Write/replace KEY=VALUE lines in the config file; keeps other lines; file mode 600."""
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    lines = CONFIG_FILE.read_text(encoding="utf-8").splitlines() if CONFIG_FILE.exists() else [
        "# yyl-terrain-doc 的 Key（scripts/setup.py 写入）。不要提交、不要分享这个文件。"]
    done = set()
    for i, raw in enumerate(lines):
        k = raw.split("=", 1)[0].strip()
        if k in updates:
            lines[i] = f"{k}={updates[k]}"
            done.add(k)
    for k, v in updates.items():
        if k not in done:
            lines.append(f"{k}={v}")
    CONFIG_FILE.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(CONFIG_FILE, 0o600)


def mask(v):
    return "未设置" if not v else ("已设置" if len(v) < 10 else f"已设置（…{v[-4:]}）")


def main(argv):
    cmd = argv[1] if len(argv) > 1 else "list"
    if cmd == "path":
        print(CONFIG_FILE)
        return 0
    if cmd == "list":
        allk = load_all()
        print(f"配置文件：{CONFIG_FILE}{'' if CONFIG_FILE.exists() else '（还没有，先跑 scripts/setup.py）'}")
        for name, need, what in KNOWN:
            print(f"  {name:<20} {need}  {mask(allk.get(name, '')):<14} {what}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
