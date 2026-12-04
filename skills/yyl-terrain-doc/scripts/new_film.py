#!/usr/bin/env python3
"""开一条新片子：把起步引擎、设计模板和工具装进一个文件夹（Python 3 标准库）。

  python3 <skill>/scripts/new_film.py <片子文件夹> --title "如果没有秦岭"
  python3 <skill>/scripts/new_film.py films/长江三峡 --title "如果没有三峡" --fonts-from ~/fonts

装好后的结构：
  engine/film.html      通用地形引擎（一般不改）
  design/region.js      这条片子的地理（原点、高程图、抹平区、山脊、重点区域、势力范围）
  design/film.js        这条片子的全部镜头与实景插入（唯一事实源）
  design/vo.js          旁白时间轴（tts.py timing 生成）
  design/sound.json     音效点、天气底噪、配乐（build_mix.py 读）
  audio/vo-lines.json   旁白分句
  tools/                本 Skill 的全部脚本（capture.mjs、tts.py、build_dem.py、footage.py、build_mix.py …）
  assets/fonts|sound|inserts   字体、音效、实景镜头拆好的帧
  STATE.md  ROADMAP.md  LICENSES.csv  notes/  review/  renders/  research/
字体（Noto Serif SC / Noto Sans SC / Ma Shan Zheng，SIL OFL）默认从 Google Fonts 下载约 50 MB；
--fonts-from 从本地文件夹拷，--no-fonts 跳过（引擎会退回系统宋体/黑体/楷体）。
"""
import argparse
import os
import shutil
import sys
import urllib.parse
import urllib.request
from pathlib import Path

SKILL = Path(__file__).resolve().parent.parent
FONTS = {
    "NotoSerifSC[wght].ttf": "https://github.com/google/fonts/raw/main/ofl/notoserifsc/NotoSerifSC%5Bwght%5D.ttf",
    "NotoSansSC[wght].ttf": "https://github.com/google/fonts/raw/main/ofl/notosanssc/NotoSansSC%5Bwght%5D.ttf",
    "MaShanZheng-Regular.ttf": "https://github.com/google/fonts/raw/main/ofl/mashanzheng/MaShanZheng-Regular.ttf",
}
STATE = """# STATE — {title}

Mode: terrain-doc
Format: 16:9 · 1920×1080 · 30 fps · 字幕烧入
Voice: Breeze · voice `<voice_id>`（用户试听选定）
Music: `<audio/music/文件名>`（来源与许可写进 LICENSES.csv）
Region: `<bbox>` · dems: dem(z7) + dem9(z9)
Look: A 写实沙盘 / B 青绿绢本 / C 兵棋标注（用户选定：<填>）
AI shots: <none / 平台 + 模型 + 条数，用户同意后才跑>

## 进度
- [ ] 脚本读完，拆旁白 audio/vo-lines.json
- [ ] 三张视觉方案样帧 → 用户选
- [ ] ROADMAP.md 路线图 → 用户确认
- [ ] 旁白：试听选声线 → run → voice_treat → timing
- [ ] 镜头 design/film.js 全部写完
- [ ] 实景镜头（Pexels / 用户素材 / AI）拆帧
- [ ] 音效、配乐、混音
- [ ] 半尺寸草稿 → 联系表 → 冷启动理解测试 → 给用户
- [ ] 修改轮（意见原文存 notes/round-N.md）
- [ ] 全尺寸定稿 + 片尾署名

## 版本
| 版本 | 内容 | 路径 |
|---|---|---|
"""


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--title", default="未命名")
    ap.add_argument("--fonts-from")
    ap.add_argument("--no-fonts", action="store_true")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的 engine/ 与 tools/（不动 design/）")
    a = ap.parse_args()
    d = Path(a.dir).expanduser().resolve()
    if (d / "design" / "film.js").exists() and not a.force:
        sys.exit(f"{d} 已经是一条片子。只想更新引擎和工具：加 --force（design/ 不会被覆盖）")
    for sub in ["engine", "design", "audio/vo", "audio/vo-t", "audio/music", "audio/ins", "tools", "assets/fonts",
                "assets/sound", "assets/inserts", "notes", "review", "renders", "research"]:
        (d / sub).mkdir(parents=True, exist_ok=True)
    shutil.copy2(SKILL / "starter/engine/film.html", d / "engine/film.html")
    for f in (SKILL / "starter/design").iterdir():
        if not (d / "design" / f.name).exists():
            shutil.copy2(f, d / "design" / f.name)
    if not (d / "audio/vo-lines.json").exists():
        shutil.copy2(SKILL / "starter/audio/vo-lines.json", d / "audio/vo-lines.json")
    for f in (SKILL / "scripts").iterdir():
        if f.is_file() and f.suffix in (".py", ".mjs") and f.name not in ("new_film.py", "setup.py"):
            shutil.copy2(f, d / "tools" / f.name)
    if not (d / "STATE.md").exists():
        (d / "STATE.md").write_text(STATE.format(title=a.title), encoding="utf-8")
    if not (d / "ROADMAP.md").exists():
        (d / "ROADMAP.md").write_text(f"# ROADMAP — {a.title}\n\n| # | 时间 | 旁白 | 画面（地形镜头 / 实景） | 镜头运动 | 叠加层 | 音效 |\n|---|---|---|---|---|---|---|\n", encoding="utf-8")
    if not (d / "LICENSES.csv").exists():
        (d / "LICENSES.csv").write_text("file,type,source_url,author,licence,notes\n"
                                       "assets/dem*.f32,terrain,https://registry.opendata.aws/terrain-tiles/,Mapzen / AWS,"
                                       "open data (attribution),SRTM GMTED ETOPO1\n", encoding="utf-8")
    fonts = d / "assets/fonts"
    if not a.no_fonts:
        for name, url in FONTS.items():
            dst = fonts / name
            if dst.exists():
                continue
            src = Path(a.fonts_from).expanduser() / name if a.fonts_from else None
            if src and src.exists():
                shutil.copy2(src, dst)
                continue
            try:
                print(f"下载字体 {name} …")
                req = urllib.request.Request(url, headers={"User-Agent": "yyl-terrain-doc/1.0"})
                with urllib.request.urlopen(req, timeout=180) as r, open(dst, "wb") as f:
                    shutil.copyfileobj(r, f)
            except Exception as e:  # noqa: BLE001
                print(f"  字体下载失败（{e}），引擎会用系统字体；以后可手动放进 {fonts}")
    print(f"片子已建好：{d}\n下一步：cd 进去，python3 tools/build_dem.py --bbox 西,南,东,北 --zoom 7 --name dem")


if __name__ == "__main__":
    main()
