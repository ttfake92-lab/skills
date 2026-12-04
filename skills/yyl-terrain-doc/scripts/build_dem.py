#!/usr/bin/env python3
"""下载真实地形（AWS Terrain Tiles / Mapzen terrarium，免费、无需 Key）并拼成引擎用的高程图。
Python 3 标准库 + ffmpeg（用来解 PNG），不需要 numpy / PIL。

  python3 build_dem.py --bbox 97,24,117,40 --zoom 7 --name dem          # 大范围底图（全片的「世界」）
  python3 build_dem.py --bbox 103,31.5,112,35 --zoom 9 --name dem9      # 主角区域的细部（可选，镜头贴近时更清楚）
  python3 build_dem.py --place 秦岭                                      # 只打印建议的 bbox（常见地名表），不下载

--bbox 是 西经,南纬,东经,北纬（十进制度）。会自动扩到整块瓦片的边界。
输出（在当前目录，也就是片子的 film/ 里运行）：
  assets/<name>.f32   float32 小端，行优先，第 0 行在北
  assets/<name>.json  {w, h, lon0, lon1, ytile0, ytile1（z7 像素单位的墨卡托 y）, lat0, lat1, emin, emax, zoom}
瓦片缓存在 research/dem/tiles/，重复运行不会重复下载。
缩放级别参考：z6 ≈ 2.4 km/像素（大半个中国）· z7 ≈ 1.2 km（一个大区）· z8 ≈ 600 m · z9 ≈ 300 m（一条山脉）
数据来源署名：Mapzen / AWS Terrain Tiles（SRTM、GMTED、ETOPO1 等），片尾写上。
"""
import argparse
import json
import math
import os

import subprocess
import sys
import urllib.request
from array import array
from concurrent.futures import ThreadPoolExecutor

URL = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png"
CACHE = "research/dem/tiles"
PLACES = {  # 西,南,东,北 —— 只是起点，按片子的故事再调
    "秦岭": (97, 24, 117, 40), "四川盆地": (100, 26, 112, 34), "青藏高原": (73, 25, 105, 41),
    "长江三峡": (107, 29, 113, 32.5), "黄河几字弯": (104, 34, 113, 41.5), "河西走廊": (92, 36, 106, 42),
    "华北平原": (110, 32, 122, 41), "太行山": (110, 34, 116, 41), "云贵高原": (98, 22, 110, 29),
    "台湾海峡": (115, 21, 124, 27), "朝鲜半岛": (123, 33, 131, 43.5), "阿尔卑斯": (4, 43, 17, 49),
}


def tile_x(lon, z):
    return int(math.floor((lon + 180) / 360 * 2 ** z))


def tile_y(lat, z):
    r = math.radians(lat)
    return int(math.floor((1 - math.asinh(math.tan(r)) / math.pi) / 2 * 2 ** z))


def lon_of(px, z):
    return px / (2 ** z * 256) * 360 - 180


def lat_of(py, z):
    return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py / (2 ** z * 256)))))


def fetch(z, x, y):
    path = f"{CACHE}/{z}_{x}_{y}.png"
    if not os.path.exists(path) or os.path.getsize(path) < 100:
        req = urllib.request.Request(URL.format(z=z, x=x, y=y), headers={"User-Agent": "yyl-terrain-doc/1.0"})
        with urllib.request.urlopen(req, timeout=60) as r:
            data = r.read()
        with open(path + ".part", "wb") as f:
            f.write(data)
        os.replace(path + ".part", path)
    return path


def decode(path):
    raw = subprocess.run(["ffmpeg", "-v", "error", "-i", path, "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    if len(raw) != 256 * 256 * 3:
        raise RuntimeError(f"瓦片尺寸不对：{path}")
    out = array("f", bytes(256 * 256 * 4))
    for i in range(256 * 256):
        r, g, b = raw[3 * i], raw[3 * i + 1], raw[3 * i + 2]
        out[i] = r * 256 + g + b / 256 - 32768
    return out


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--bbox", help="西,南,东,北")
    ap.add_argument("--place", help="常见地名，打印建议 bbox")
    ap.add_argument("--zoom", type=int, default=7)
    ap.add_argument("--name", default="dem")
    ap.add_argument("--size", type=int, default=1024, help="输出长边像素（网格顶点数，1024 足够；细部可 768）")
    a = ap.parse_args()
    if a.place:
        b = PLACES.get(a.place)
        print(f"{a.place}: --bbox {','.join(map(str, b))}" if b else f"表里没有「{a.place}」，自己定 bbox。已有：{'、'.join(PLACES)}")
        return
    if not a.bbox:
        ap.error("需要 --bbox 西,南,东,北")
    w_, s_, e_, n_ = map(float, a.bbox.split(","))
    z = a.zoom
    x0, x1, y0, y1 = tile_x(w_, z), tile_x(e_ - 1e-9, z), tile_y(n_, z), tile_y(s_ + 1e-9, z)
    nx, ny = x1 - x0 + 1, y1 - y0 + 1
    if nx * ny > 400:
        sys.exit(f"{nx}×{ny}={nx * ny} 块瓦片太多：降低 --zoom 或缩小 --bbox")
    os.makedirs(CACHE, exist_ok=True)
    os.makedirs("assets", exist_ok=True)
    jobs = [(x, y) for y in range(y0, y1 + 1) for x in range(x0, x1 + 1)]
    print(f"z{z} 瓦片 x{x0}-{x1} y{y0}-{y1}，共 {len(jobs)} 块（缓存 {CACHE}）")
    with ThreadPoolExecutor(8) as ex:
        paths = dict(zip(jobs, ex.map(lambda j: fetch(z, *j), jobs)))
    tiles = {j: decode(p) for j, p in paths.items()}
    SW, SH = nx * 256, ny * 256
    scale = a.size / max(SW, SH)
    W, H = max(2, round(SW * scale)), max(2, round(SH * scale))

    def src(px, py):
        px = min(SW - 1, max(0, px)); py = min(SH - 1, max(0, py))
        t = tiles[(x0 + px // 256, y0 + py // 256)]
        return t[(py % 256) * 256 + px % 256]

    out = array("f", bytes(W * H * 4))
    emin, emax = 1e9, -1e9
    for j in range(H):
        sy = (j + .5) / H * SH - .5
        iy = int(math.floor(sy)); fy = sy - iy
        for i in range(W):
            sx = (i + .5) / W * SW - .5
            ix = int(math.floor(sx)); fx = sx - ix
            v = (src(ix, iy) * (1 - fx) + src(ix + 1, iy) * fx) * (1 - fy) + \
                (src(ix, iy + 1) * (1 - fx) + src(ix + 1, iy + 1) * fx) * fy
            v = max(v, -50.0)
            out[j * W + i] = v
            emin = min(emin, v); emax = max(emax, v)
    if sys.byteorder != "little":
        out.byteswap()
    with open(f"assets/{a.name}.f32", "wb") as f:
        out.tofile(f)
    k = 2 ** (7 - z)  # 引擎统一用 z7 像素单位的墨卡托 y
    meta = dict(w=W, h=H, zoom=z, lon0=lon_of(x0 * 256, z), lon1=lon_of((x1 + 1) * 256, z),
                ytile0=y0 * 256 * k, ytile1=(y1 + 1) * 256 * k, lat0=lat_of(y0 * 256, z), lat1=lat_of((y1 + 1) * 256, z),
                emin=round(emin, 1), emax=round(emax, 1),
                source="Mapzen / AWS Terrain Tiles (terrarium): SRTM, GMTED, ETOPO1 and others")
    json.dump(meta, open(f"assets/{a.name}.json", "w"), indent=1, ensure_ascii=False)
    print(f"assets/{a.name}.f32  {W}×{H}  经度 {meta['lon0']:.2f}–{meta['lon1']:.2f}  纬度 {meta['lat1']:.2f}–{meta['lat0']:.2f}"
          f"  海拔 {emin:.0f}–{emax:.0f} m")


if __name__ == "__main__":
    main()
