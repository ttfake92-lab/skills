#!/usr/bin/env python3
"""联系表：把一条渲染出来的片子每隔 N 秒抽一帧，拼成大图，一眼看全片（ffmpeg）。

  python3 tools/sheet.py renders/draft-v1.mp4 --every 4 --out review/sheet-v1
输出 review/sheet-v1-1.jpg、-2.jpg …（每张 5×4 格），并打印每格对应的时间。
"""
import argparse
import subprocess


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("video")
    ap.add_argument("--every", type=float, default=4)
    ap.add_argument("--out", default="review/sheet")
    ap.add_argument("--cols", type=int, default=5)
    ap.add_argument("--rows", type=int, default=4)
    a = ap.parse_args()
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", a.video],
                               capture_output=True, text=True).stdout.strip() or 0)
    per = a.cols * a.rows
    n = int(dur // a.every) + 1
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", a.video, "-vf",
                    f"fps=1/{a.every},scale=384:-2,tile={a.cols}x{a.rows}:padding=4:color=black", "-q:v", "4",
                    f"{a.out}-%d.jpg"], check=True)
    for p in range((n + per - 1) // per):
        times = [f"{(p * per + k) * a.every:.0f}s" for k in range(per) if p * per + k < n]
        print(f"{a.out}-{p + 1}.jpg：{' '.join(times)}（从左到右、从上到下）")


if __name__ == "__main__":
    main()
