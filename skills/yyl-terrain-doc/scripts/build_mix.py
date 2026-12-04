#!/usr/bin/env python3
"""整片混音：处理过的旁白 + 画面事件音效 + 代码生成的天气底噪 + 实景同期声 + 配乐（旁白时自动压低）→ -14 LUFS。
在片子文件夹里运行：python3 tools/build_mix.py      （读 design/sound.json 和 audio/vo-timing.json）

输出：audio/master-<version>.wav，另写 review/sound-audit.md（每个音效点对应的画面事件，便于对表）。
旁白用 audio/vo-t/（voice_treat.py 处理过的）；没有就退回 audio/vo/。
"""
import json
import os
import struct
import subprocess
import sys

TOOLS = os.path.dirname(os.path.abspath(__file__))


def sh(*a):
    p = subprocess.run(list(a), capture_output=True, text=True)
    if p.returncode != 0:
        sys.exit(f"失败：{' '.join(map(str, a))[:160]}\n{(p.stdout + p.stderr)[-1200:]}")


def onset(path):
    """音效文件里真正开始响的位置（去掉文件头的静音，让声音准时落在画面事件上）。"""
    raw = subprocess.run(['ffmpeg', '-v', 'error', '-i', path, '-ac', '1', '-ar', '48000', '-f', 's16le', '-'],
                         capture_output=True).stdout
    n = len(raw) // 2
    if not n:
        return 0.0
    vals = struct.unpack(f'<{n}h', raw)
    pk = max(1, max(abs(v) for v in vals))
    for i, v in enumerate(vals):
        if abs(v) > pk * 0.35:
            return max(0.0, i / 48000 - 0.01)
    return 0.0


def soft(path):
    """音效统一柔化（压一点 3.5 kHz 刺耳段、切掉 9 kHz 以上），纪录片不要尖锐的音效。"""
    os.makedirs('audio/sfx-soft', exist_ok=True)
    out = 'audio/sfx-soft/' + os.path.splitext(os.path.basename(path))[0] + '.wav'
    if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(path):
        sh('ffmpeg', '-y', '-i', path, '-af', 'equalizer=f=3500:t=q:w=1.2:g=-5,lowpass=f=9000', '-ar', '48000', out)
    return out


def main():
    cfg = json.load(open('design/sound.json', encoding='utf-8'))
    D, ver = float(cfg['duration']), cfg.get('version', 'v1')
    sh('ffmpeg', '-y', '-f', 'lavfi', '-i', 'anoisesrc=color=brown:amplitude=0.6:duration=40:seed=7', '-af',
       'lowpass=f=500,highpass=f=60,tremolo=f=0.18:d=0.6,volume=1.6', '-ar', '48000', '-ac', '2', 'audio/bed-wind.wav')
    sh('ffmpeg', '-y', '-f', 'lavfi', '-i', 'anoisesrc=color=pink:amplitude=0.5:duration=14:seed=11', '-af',
       'highpass=f=900,lowpass=f=7000,volume=0.9', '-ar', '48000', '-ac', '2', 'audio/bed-rain.wav')
    layers, missing = [], []
    timing = json.load(open('audio/vo-timing.json')) if os.path.exists('audio/vo-timing.json') else []
    for vid, t, d in timing:
        f = f'audio/vo-t/{vid}.wav' if os.path.exists(f'audio/vo-t/{vid}.wav') else f'audio/vo/{vid}.wav'
        if os.path.exists(f):
            layers.append({'file': f, 'at': t, 'gain_db': 0, 'bus': 'dialogue'})
        else:
            missing.append(f)
    for t, path, gdb, ev in cfg.get('cues', []):
        if not os.path.exists(path):
            missing.append(path)
            continue
        f = soft(path)
        layers.append({'file': f, 'at': t, 'trim': [onset(f), 30.0], 'gain_db': gdb, 'bus': 'sfx'})
    for a, b, kind, gdb in cfg.get('beds', []):
        layers.append({'file': f'audio/bed-{kind}.wav', 'at': a, 'loop': True, 'length': b - a, 'fade_in': 1.0,
                       'fade_out': 1.2, 'gain_db': gdb, 'bus': 'ambience'})
    for k, a, b, *g in cfg.get('inserts', []):
        f = f'audio/ins/{k}.wav'
        if os.path.exists(f):
            layers.append({'file': f, 'at': a, 'trim': [0.2, 0.2 + (b - a)], 'fade_in': 0.15, 'fade_out': 0.3,
                           'gain_db': g[0] if g else -15, 'bus': 'ambience'})
    if missing:
        print('跳过缺失文件：\n  ' + '\n  '.join(missing))
    if not layers:
        sys.exit('没有可混的层：先做旁白（tts.py run + timing）或放音效')
    # 先写对表（mix.py 要求：每个画面事件对应什么声音，最后一行是统计）
    os.makedirs('review', exist_ok=True)
    cues, beds = sorted(cfg.get('cues', [])), cfg.get('beds', [])
    with open('review/sound-audit.md', 'w', encoding='utf-8') as f:
        f.write('# 声音对表\n\n时间 · 画面事件 · 音效 · 增益\n\n')
        for t, path, gdb, ev in cues:
            miss = '' if os.path.exists(path) else '（缺文件，本版静音）'
            f.write(f'- {t:.1f} · {ev} · {os.path.basename(path)} · sfx {gdb} dB{miss}\n')
        for a, b, kind, gdb in beds:
            f.write(f'- {a:.1f}–{b:.1f} · 天气底噪 {kind} · ambience {gdb} dB\n')
        n, k = len(cues) + len(beds), sum(1 for c in cues if not os.path.exists(c[1]))
        f.write(f'\nevents {n} · sounded {n - k} · silent by choice {k}\n')
    json.dump({'duration': D, 'out': f'audio/fxvo-{ver}.wav', 'layers': layers}, open('audio/mix.json', 'w'), indent=1)
    vo = [l for l in layers if l['bus'] == 'dialogue']
    sh(sys.executable, f'{TOOLS}/mix.py', 'audio/mix.json')
    mixed = f'audio/fxvo-{ver}.wav'
    m = cfg.get('music') or {}
    if m.get('file') and os.path.exists(m['file']):
        st, fo = m.get('start', 0), m.get('fade_out', 3.2)
        sh('ffmpeg', '-y', '-ss', str(st), '-i', m['file'], '-af',
           f"atrim=0:{D},afade=t=in:d={m.get('fade_in', .8)},afade=t=out:st={max(0, D - fo)}:d={fo},volume={m.get('gain_db', -9)}dB",
           '-ar', '48000', '-ac', '2', f'audio/music-cut-{ver}.wav')
        music = f'audio/music-cut-{ver}.wav'
        if vo and m.get('duck', True):
            json.dump({'duration': D, 'out': f'audio/vo-stem-{ver}.wav', 'layers': vo}, open('audio/mix-vo.json', 'w'), indent=1)
            sh(sys.executable, f'{TOOLS}/mix.py', 'audio/mix-vo.json')
            sh('ffmpeg', '-y', '-i', music, '-i', f'audio/vo-stem-{ver}.wav', '-filter_complex',
               '[1:a]aformat=channel_layouts=stereo,volume=2[k];[0:a][k]sidechaincompress=threshold=0.03:ratio=6:attack=40:release=450:makeup=1[m]',
               '-map', '[m]', f'audio/music-duck-{ver}.wav')
            music = f'audio/music-duck-{ver}.wav'
        sh('ffmpeg', '-y', '-i', mixed, '-i', music, '-filter_complex', '[0:a][1:a]amix=inputs=2:normalize=0,alimiter=limit=0.89[o]',
           '-map', '[o]', '-ar', '48000', f'audio/mix-{ver}.wav')
        mixed = f'audio/mix-{ver}.wav'
    elif m.get('file'):
        print(f"配乐文件不存在：{m['file']}（本版不带配乐）")
    sh(sys.executable, f'{TOOLS}/master_audio.py', mixed, f'audio/master-{ver}.wav', '--limit')
    print(f'audio/master-{ver}.wav（-14 LUFS）· 对表 review/sound-audit.md')


if __name__ == '__main__':
    main()
