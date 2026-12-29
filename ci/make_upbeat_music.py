"""Generate original, cheerful chill background tracks (no third-party audio).

Plucky major-key arpeggios + warm pads + soft kick/shaker, ~100 BPM. Writes mp3 via ffmpeg.
Usage: python ci/make_upbeat_music.py OUT_DIR
"""
import subprocess
import sys
from pathlib import Path

import numpy as np

SR = 44100


def midi(n):
    return 440.0 * 2 ** ((n - 69) / 12)


def pluck(f, dur, amp):
    t = np.arange(int(SR * dur)) / SR
    env = np.exp(-t * 5.5) * np.minimum(1, t / 0.004)
    w = np.sin(2 * np.pi * f * t) + 0.35 * np.sin(2 * np.pi * 2 * f * t) + 0.12 * np.sin(2 * np.pi * 3 * f * t)
    return amp * env * w


def pad(fs, dur, amp):
    t = np.arange(int(SR * dur)) / SR
    env = np.minimum(1, t / 0.6) * np.minimum(1, (dur - t) / 0.8).clip(0)
    w = sum(np.sin(2 * np.pi * f * t) + 0.5 * np.sin(2 * np.pi * f * 1.003 * t) for f in fs)
    return amp * env * w / len(fs)


def kick(amp):
    t = np.arange(int(SR * 0.25)) / SR
    f = 110 * np.exp(-t * 18) + 45
    return amp * np.exp(-t * 14) * np.sin(2 * np.pi * np.cumsum(f) / SR)


def shaker(amp, rng):
    n = int(SR * 0.06)
    return amp * rng.standard_normal(n) * np.exp(-np.arange(n) / SR * 70)


def track(prog, bpm, bars_per_chord, loops, seed):
    rng = np.random.default_rng(seed)
    beat = 60 / bpm
    chord_dur = beat * 4 * bars_per_chord
    total = chord_dur * len(prog) * loops + 2
    out = np.zeros(int(SR * total) + SR)

    def add(sig, at):
        i = int(at * SR)
        out[i:i + len(sig)] += sig[: len(out) - i]

    t0 = 0.0
    for _ in range(loops):
        for root, quality in prog:
            third = 4 if quality == "maj" else 3
            notes = [root, root + third, root + 7, root + 12]
            add(pad([midi(n) for n in notes[:3]], chord_dur + 0.5, 0.10), t0)
            add(pluck(midi(root - 12), beat * 2, 0.22), t0)                # bass
            add(pluck(midi(root - 12), beat * 2, 0.16), t0 + beat * 2)
            pattern = [0, 1, 2, 3, 2, 1, 2, 3]
            steps = int(chord_dur / (beat / 2))
            for s in range(steps):
                n = notes[pattern[s % 8]] + 12
                add(pluck(midi(n), beat * 1.2, 0.09 if s % 2 else 0.12), t0 + s * beat / 2)
            for b in range(int(chord_dur / beat)):
                add(kick(0.35), t0 + b * beat)
                add(shaker(0.025, rng), t0 + b * beat + beat / 2)
            t0 += chord_dur
    out /= np.max(np.abs(out)) + 1e-9
    return (out * 0.8 * 32767).astype(np.int16)


TRACKS = {
    "chill_upbeat_sunny.mp3": ([(60, "maj"), (67, "maj"), (69, "min"), (65, "maj")], 100, 1, 12, 1),
    "chill_upbeat_breeze.mp3": ([(67, "maj"), (62, "maj"), (64, "min"), (60, "maj")], 96, 1, 12, 2),
}


def main():
    out_dir = Path(sys.argv[1] if len(sys.argv) > 1 else ".")
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, (prog, bpm, bars, loops, seed) in TRACKS.items():
        pcm = track(prog, bpm, bars, loops, seed)
        wav = out_dir / (name + ".raw")
        wav.write_bytes(pcm.tobytes())
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "s16le", "-ar", str(SR), "-ac", "1", "-i", str(wav),
                        "-af", "aecho=0.8:0.6:90:0.18,lowpass=f=6000,afade=t=in:d=1.5,areverse,afade=t=in:d=3,areverse,"
                        "loudnorm=I=-20:TP=-2,aformat=channel_layouts=stereo",
                        "-b:a", "160k", str(out_dir / name)], check=True)
        wav.unlink()
        print("ok", name)


if __name__ == "__main__":
    main()
