#!/usr/bin/env python3
"""体检：这台电脑能不能做 yyl-terrain-doc 的片子。  python3 scripts/doctor.py"""
import os
import platform
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import keys  # noqa: E402

CHROMES = ["/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "/Applications/Chromium.app/Contents/MacOS/Chromium",
           "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
           r"C:\Program Files\Google\Chrome\Application\chrome.exe",
           r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"]


def ver(cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=20).stdout.strip().splitlines()[0]
    except Exception:  # noqa: BLE001
        return ""


def main():
    ok = True
    rows = []
    rows.append(("Python 3.9+", sys.version_info >= (3, 9), platform.python_version()))
    nv = ver(["node", "-v"])
    rows.append(("Node.js 22+", nv.startswith("v") and int(nv[1:].split(".")[0]) >= 22, nv or "没装（https://nodejs.org）"))
    rows.append(("ffmpeg / ffprobe", bool(shutil.which("ffmpeg") and shutil.which("ffprobe")),
                 shutil.which("ffmpeg") or "没装（mac: brew install ffmpeg）"))
    chrome = os.environ.get("CHROME_PATH") or next((c for c in CHROMES if os.path.exists(c)), None) or \
        shutil.which("google-chrome") or shutil.which("chromium") or shutil.which("chromium-browser")
    rows.append(("Chrome / Chromium / Edge", bool(chrome), chrome or "没找到（装 Chrome，或设 CHROME_PATH）"))
    k = keys.load_all()
    rows.append(("BREEZE_API_KEY", bool(k.get("BREEZE_API_KEY")), keys.mask(k.get("BREEZE_API_KEY", ""))))
    rows.append(("BREEZE_VOICE_ID", bool(k.get("BREEZE_VOICE_ID")), k.get("BREEZE_VOICE_ID") or "未选"))
    rows.append(("TIKHUB_API_KEY", bool(k.get("TIKHUB_API_KEY")), keys.mask(k.get("TIKHUB_API_KEY", ""))))
    rows.append(("PEXELS_API_KEY（可选）", None if not k.get("PEXELS_API_KEY") else True, keys.mask(k.get("PEXELS_API_KEY", ""))))
    for name, good, msg in rows:
        print(f"{'✅' if good else ('➖' if good is None else '❌')} {name:<26} {msg}")
        if good is False:
            ok = False
    if not ok:
        print("\n缺的先补上。Key 用：python3 scripts/setup.py（在自己的终端里运行）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
