"""Synthesize the default AI-BTI background music: a slow, cute music-box lullaby.

Original, procedurally generated (no samples, no third-party audio), so it is free to ship and share.
Writes render/assets/bgm-sunny-porch.m4a (needs numpy and ffmpeg):

    uv run -q --no-project --with numpy python scripts/make_bgm.py [--seconds 110] [--seed 7]
"""
import argparse
import os
import subprocess
import tempfile
import wave

import numpy as np

SR = 44100
BPM = 72
BEAT = 60 / BPM

# F major, gentle I - V/3 - vi7 - IVmaj7 | IV - V - iii7 - vi7 | ii7 - V7sus - Imaj7 - IVmaj7 ...
NOTE = {n: i for i, n in enumerate(["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"])}


def midi(name, octave):
    return 12 * (octave + 1) + NOTE[name]


def hz(m):
    return 440.0 * 2 ** ((m - 69) / 12)


CHORDS = [  # (bass, chord tones as midi)
    ("F", [65, 69, 72, 76]), ("C", [64, 67, 72, 76]), ("D", [62, 65, 69, 72]), ("A#", [62, 65, 69, 70]),
    ("A#", [65, 70, 74, 77]), ("C", [67, 70, 72, 76]), ("A", [64, 67, 69, 72]), ("D", [65, 69, 72, 74]),
    ("G", [65, 67, 70, 74]), ("C", [65, 67, 70, 72]), ("F", [64, 65, 69, 72]), ("A#", [65, 69, 70, 74]),
    ("D", [62, 65, 69, 72]), ("A#", [62, 65, 70, 74]), ("C", [64, 67, 70, 72]), ("F", [65, 69, 72, 77]),
]
PENTA = [65, 67, 69, 72, 74, 77, 79, 81, 84]  # F major pentatonic, upper register


def env(n, attack, decay_tau, release=0.0):
    t = np.arange(n) / SR
    e = np.minimum(1, t / max(attack, 1e-4)) * np.exp(-t / decay_tau)
    if release:
        r = int(release * SR)
        e[-r:] *= np.linspace(1, 0, r)
    return e


def music_box(f, dur, vel):
    n = int(dur * SR)
    t = np.arange(n) / SR
    tone = np.sin(2 * np.pi * f * t) + .28 * np.sin(2 * np.pi * f * 3.01 * t) * np.exp(-t / .18) \
        + .12 * np.sin(2 * np.pi * f * 5.4 * t) * np.exp(-t / .07)
    return vel * tone * env(n, .004, .75, .05)


def pad(freqs, dur):
    n = int(dur * SR)
    t = np.arange(n) / SR
    out = np.zeros(n)
    for f in freqs:
        for det in (-.0018, .0018):
            out += np.sin(2 * np.pi * f * (1 + det) * t) + .18 * np.sin(2 * np.pi * 2 * f * (1 + det) * t)
    a = np.minimum(1, t / .9) * np.minimum(1, (dur - t) / .9)
    return out * a / (len(freqs) * 2)


def bass(f, dur, vel):
    n = int(dur * SR)
    t = np.arange(n) / SR
    return vel * (np.sin(2 * np.pi * f * t) + .15 * np.sin(4 * np.pi * f * t)) * env(n, .02, .9, .1)


def add(buf, start, sig, pan=0.0):
    i = int(start * SR)
    j = min(len(buf), i + len(sig))
    if j <= i:
        return
    l, r = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
    buf[i:j, 0] += sig[: j - i] * l
    buf[i:j, 1] += sig[: j - i] * r


def reverb(x, rng, seconds=2.8, wet=.32):
    n = int(seconds * SR)
    t = np.arange(n) / SR
    out = np.empty_like(x)
    size = 1 << int(np.ceil(np.log2(len(x) + n)))
    for ch in range(2):
        ir = rng.standard_normal(n) * np.exp(-t / .9)
        ir[: int(.02 * SR)] = 0
        ir /= np.sqrt((ir ** 2).sum())
        y = np.fft.irfft(np.fft.rfft(x[:, ch], size) * np.fft.rfft(ir, size), size)[: len(x)]
        out[:, ch] = (1 - wet) * x[:, ch] + wet * y
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=110)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--out", default=os.path.join(os.path.dirname(__file__), "..", "render", "assets", "bgm-sunny-porch.m4a"))
    a = ap.parse_args()
    rng = np.random.default_rng(a.seed)
    bar = 4 * BEAT
    nbars = int(np.ceil(a.seconds / bar)) + 1
    buf = np.zeros((int((nbars * bar + 4) * SR), 2))
    last = 72
    for b in range(nbars):
        root, tones = CHORDS[b % len(CHORDS)]
        t0 = b * bar
        add(buf, t0, .22 * pad([hz(m - 12) for m in tones], bar + .6))
        for beat in (0, 2):
            add(buf, t0 + beat * BEAT, bass(hz(midi(root, 2)), BEAT * 2, .32 if beat == 0 else .2))
        # music-box arpeggio on eighth notes, upward then back
        arp = [tones[0], tones[1], tones[2], tones[3], tones[2] + 12, tones[3], tones[2], tones[1]]
        for k, m in enumerate(arp):
            jitter = rng.normal(0, .008)
            add(buf, t0 + k * BEAT / 2 + jitter, music_box(hz(m), 1.6, .10 + .03 * rng.random()), pan=-.35)
        # sparse melody from bar 2 on: a few long notes, stepwise, resting often
        if b >= 2 and b < nbars - 1:
            for k in range(4):
                if rng.random() < (.55 if k % 2 else .25):
                    continue
                choices = [p for p in PENTA if abs(p - last) <= 5] or PENTA
                pref = [p for p in choices if p % 12 in {x % 12 for x in tones}]
                m = int(rng.choice(pref or choices))
                last = m
                add(buf, t0 + k * BEAT + rng.normal(0, .01), music_box(hz(m + 12), 2.2, .16), pan=.3)
    buf = buf[: int((a.seconds + 3) * SR)]
    buf = reverb(buf, rng)
    fade = int(3 * SR)
    buf[-fade:] *= np.linspace(1, 0, fade)[:, None]
    buf /= np.abs(buf).max() / .7
    pcm = (buf * 32767).astype("<i2")
    os.makedirs(os.path.dirname(os.path.abspath(a.out)), exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        wav = os.path.join(td, "bgm.wav")
        with wave.open(wav, "wb") as w:
            w.setnchannels(2)
            w.setsampwidth(2)
            w.setframerate(SR)
            w.writeframes(pcm.tobytes())
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", wav, "-af", "loudnorm=I=-20:TP=-2:LRA=7",
                        "-ar", str(SR), "-c:a", "aac", "-b:a", "160k", os.path.abspath(a.out)], check=True)
    print(os.path.abspath(a.out))


if __name__ == "__main__":
    main()
