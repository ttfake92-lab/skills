#!/usr/bin/env python3
"""yyl-terrain-doc 配置向导：填 Key、测连通、选旁白声线（Python 3 标准库）。

在你自己的终端里运行（输入 Key 时不回显）：
  python3 scripts/setup.py                 # 全部走一遍：Breeze（必填）→ TikHub（必填）→ Pexels（可选）
  python3 scripts/setup.py --breeze        # 只配 Breeze
  python3 scripts/setup.py --tikhub        # 只配 TikHub
  python3 scripts/setup.py --pexels        # 只配 Pexels（免费可商用实拍，推荐）
  python3 scripts/setup.py --voice voc_xxx # 设默认旁白声线
  python3 scripts/setup.py --check         # 只测连通，不改配置
  python3 scripts/setup.py --import-env ~/some/project/.env
                                           # 从已有 .env 里拷贝认得的 Key（不打印值）

Key 存在 ~/.config/yyl-terrain-doc/.env（权限 600），不进 Skill 目录、不进项目文件。
"""
import argparse
import getpass
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import keys  # noqa: E402

GUIDE = {
    "BREEZE_API_KEY": "Breeze 配音 Key：登录 https://breeze.blue → 控制台 → API Keys → 新建，复制粘贴到这里",
    "TIKHUB_API_KEY": "TikHub Token：登录 https://user.tikhub.io → API Token → 复制（新账号有少量免费额度）",
    "PEXELS_API_KEY": "Pexels Key（免费）：https://www.pexels.com/api/ → 申请，复制 Your API Key",
}


def ask(name):
    print("\n" + GUIDE[name])
    cur = keys.get(name)
    hint = f"（当前{keys.mask(cur)}，直接回车保留）" if cur else "（直接回车跳过）"
    v = getpass.getpass(f"{name}{hint}: ").strip()
    if v:
        keys.save({name: v})
        print(f"  已保存到 {keys.CONFIG_FILE}")
    return bool(v or cur)


def run(args):
    p = subprocess.run([sys.executable, *args], cwd=str(HERE), capture_output=True, text=True, timeout=90)
    return p.returncode, (p.stdout + p.stderr).strip()


def check_breeze():
    if not keys.get("BREEZE_API_KEY"):
        return False, "未设置"
    code, out = run(["tts.py", "balance"])
    return code == 0, out.splitlines()[-1] if out else "无输出"


def check_tikhub():
    if not keys.get("TIKHUB_API_KEY"):
        return False, "未设置"
    code, out = run(["tikhub.py", "account"])
    if code != 0:
        return False, out[-300:]
    try:
        info = json.loads(out)
        bal = info.get("balance") or info.get("free_credit") or info.get("user_data", {}).get("balance")
        return True, f"连通（余额 {bal}）" if bal is not None else "连通"
    except ValueError:
        return True, "连通"


def check_pexels():
    if not keys.get("PEXELS_API_KEY"):
        return None, "未设置（可选）"
    tmp = Path(os.environ.get("TMPDIR", "/tmp")) / "yyl-terrain-doc-pexels-check.json"
    code, out = run(["stock_media.py", "search", "--type", "video", "--provider", "pexels", "--query", "mountain",
                     "--per-page", "1", "--json-out", str(tmp)])
    return code == 0, "连通" if code == 0 else out[-300:]


def check_all():
    ok = True
    for name, fn, required in [("Breeze 配音", check_breeze, True), ("TikHub 素材", check_tikhub, True),
                               ("Pexels 实拍", check_pexels, False)]:
        good, msg = fn()
        mark = "✅" if good else ("➖" if good is None else "❌")
        print(f"{mark} {name}：{msg}")
        if required and not good:
            ok = False
    voice = keys.get("BREEZE_VOICE_ID")
    print(f"{'✅' if voice else '❌'} 旁白声线：{voice or '未选（python3 scripts/tts.py voices --search 男声 → audition 试听 → setup.py --voice <id>）'}")
    return ok and bool(voice)


def pick_voice():
    print("\n选旁白声线。先看看有哪些（可以输入关键词，如 纪录片 / 低沉 / 女声；回车看全部）：")
    kw = input("关键词: ").strip()
    code, out = run(["tts.py", "voices", "--search", kw, "--limit", "20"])
    print(out)
    v = input("\n输入要用的 voice id（回车跳过，以后用 --voice 再设）: ").strip()
    if v:
        keys.save({"BREEZE_VOICE_ID": v})
        print(f"  默认声线 = {v}")


def import_env(path):
    data = keys._parse(path)
    names = [n for n, _, _ in keys.KNOWN]
    found = {k: v for k, v in data.items() if k in names and v}
    if not found:
        print(f"{path} 里没有认得的 Key（{', '.join(names)}）")
        return
    keys.save(found)
    print(f"从 {path} 拷贝了：{', '.join(found)}（值不显示）→ {keys.CONFIG_FILE}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--breeze", action="store_true")
    ap.add_argument("--tikhub", action="store_true")
    ap.add_argument("--pexels", action="store_true")
    ap.add_argument("--voice")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--import-env", action="append", default=[])
    a = ap.parse_args()

    if a.import_env:
        for p in a.import_env:
            import_env(os.path.expanduser(p))
    if a.voice:
        keys.save({"BREEZE_VOICE_ID": a.voice})
        print(f"默认声线 = {a.voice}")
    if a.check or a.import_env or a.voice:
        return 0 if check_all() else 1

    if not sys.stdin.isatty():
        sys.exit("请在你自己的终端里运行 setup.py（需要输入 Key）。AI 助手可以用 --check / --import-env / --voice。")
    every = not (a.breeze or a.tikhub or a.pexels)
    print(f"yyl-terrain-doc 配置向导。Key 只存在本机：{keys.CONFIG_FILE}")
    if every or a.breeze:
        ask("BREEZE_API_KEY")
        good, msg = check_breeze()
        print(f"  {'✅' if good else '❌'} {msg}")
        if good and (every or not keys.get("BREEZE_VOICE_ID")):
            pick_voice()
    if every or a.tikhub:
        ask("TIKHUB_API_KEY")
        good, msg = check_tikhub()
        print(f"  {'✅' if good else '❌'} {msg}")
    if every or a.pexels:
        ask("PEXELS_API_KEY")
        good, msg = check_pexels()
        if good is not None:
            print(f"  {'✅' if good else '❌'} {msg}")
    print("\n—— 体检 ——")
    return 0 if check_all() else 1


if __name__ == "__main__":
    sys.exit(main())
