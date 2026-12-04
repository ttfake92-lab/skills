#!/usr/bin/env python3
"""把一条实景视频（AI 生成 / Pexels / 用户素材）变成引擎能用的插入镜头（ffmpeg）。

  python3 tools/footage.py <clip.mp4> --id I01                  # → assets/inserts/I01/0001.jpg… + audio/ins/I01.wav
  python3 tools/footage.py <clip.mp4> --id S1 --start 2 --seconds 6
然后在 design/film.js 的 inserts 里加一行：{ id: 'I01', t0, t1, nf: <打印出来的帧数>, ov: u => tag('地名', '一句说明', u) }
画面统一裁成 1920×1080、30 fps；同期声单独抽出来，build_mix.py 按 sound.json 的 inserts 低音量混在底下。
"""
import argparse
import os
import shutil
import subprocess
import sys


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("clip")
    ap.add_argument("--id", required=True)
    ap.add_argument("--start", type=float, default=0)
    ap.add_argument("--seconds", type=float)
    ap.add_argument("--w", type=int, default=1920)
    ap.add_argument("--h", type=int, default=1080)
    a = ap.parse_args()
    if not os.path.exists(a.clip):
        sys.exit(f"找不到 {a.clip}")
    out = f"assets/inserts/{a.id}"
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out, exist_ok=True)
    os.makedirs("audio/ins", exist_ok=True)
    cut = ["-ss", str(a.start)] + (["-t", str(a.seconds)] if a.seconds else [])
    subprocess.run(["ffmpeg", "-v", "error", "-y", *cut, "-i", a.clip, "-vf",
                    f"fps=30,scale={a.w}:{a.h}:force_original_aspect_ratio=increase,crop={a.w}:{a.h}",
                    "-q:v", "3", f"{out}/%04d.jpg"], check=True)
    p = subprocess.run(["ffmpeg", "-v", "error", "-y", *cut, "-i", a.clip, "-vn", "-ac", "2", "-ar", "48000",
                        f"audio/ins/{a.id}.wav"], capture_output=True)
    nf = len([f for f in os.listdir(out) if f.endswith(".jpg")])
    print(f"{a.id}: {nf} 帧（{nf / 30:.2f}s）→ {out}/  同期声：{'audio/ins/' + a.id + '.wav' if p.returncode == 0 else '无'}")
    print(f"film.js：{{ id: '{a.id}', t0: <起>, t1: <止，≤ 起+{nf / 30:.1f}>, nf: {nf}, ov: u => tag('地名', '说明', u) }}")


if __name__ == "__main__":
    main()
