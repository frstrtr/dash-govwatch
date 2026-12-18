#!/usr/bin/env python3
"""chiptune.py - write an original looping chiptune for the stream (stdlib only).

  python3 chiptune.py ~/.config/govstream/music/govwatch-theme.wav

Pulse-wave arpeggios, a pumping square bass, a lead with vibrato and an echo
in the second half, and noise drums: the old demo-scene sound, composed for
this project (MIT, like the rest of the repo). 16 bars at 150 bpm, about 26 s,
and it loops without a gap.
"""
import math
import os
import random
import struct
import sys
import wave

SR = 44100
BPM = 150
STEP = SR * 60 // BPM // 4          # one 16th note
BAR = STEP * 16
FRAME = SR // 50                    # arpeggio speed: one chord tone per 50 Hz frame

# A minor: Am F C G | Am F G E, twice; the second pass lifts the lead an octave and adds an echo
CHORDS = {"Am": (57, 60, 64), "F": (53, 57, 60), "C": (60, 64, 67), "G": (55, 59, 62), "E": (52, 56, 59)}
PROG = ["Am", "F", "C", "G", "Am", "F", "G", "E"] * 2
# lead, eighth notes per bar: MIDI note, "h" = hold, None = rest
MELODY = [
    [69, "h", 72, "h", 76, 74, 72, "h"],
    [72, "h", 69, "h", 65, "h", 69, 72],
    [76, "h", 79, "h", 76, 74, 72, "h"],
    [74, "h", 71, "h", 67, "h", None, None],
    [69, 72, 76, 81, 79, 76, 72, "h"],
    [77, "h", 76, "h", 72, "h", 69, "h"],
    [74, 76, 79, "h", 74, "h", 71, "h"],
    [76, "h", "h", "h", 68, "h", 71, "h"],
]
N = BAR * len(PROG)


def hz(n):
    return 440.0 * 2 ** ((n - 69) / 12.0)


def pulse(buf, start, length, freq, vol, duty, decay=0.0, vib=0.0, freqs=None):
    ph = 0.0
    rel = min(length, 220)
    for i in range(length):
        f = freqs(i) if freqs else freq
        if vib and i > SR // 12:
            f *= 1 + vib * math.sin(2 * math.pi * 5.5 * i / SR)
        ph = (ph + f / SR) % 1.0
        env = math.exp(-decay * i / SR) if decay else 1.0
        if i > length - rel:
            env *= (length - i) / rel
        buf[(start + i) % N] += vol * env * (1.0 if ph < duty else -1.0)


def kick(buf, start):
    ph = 0.0
    for i in range(int(SR * 0.12)):
        ph += (45 + 110 * math.exp(-i / (SR * 0.02))) / SR
        buf[(start + i) % N] += 0.55 * math.exp(-i / (SR * 0.05)) * math.sin(2 * math.pi * ph)


def noise(buf, start, length, vol, rng, hp):
    last = 0.0
    for i in range(length):
        x = rng.uniform(-1, 1)
        y = x - last if hp else x
        last = x
        buf[(start + i) % N] += vol * math.exp(-i / (length * 0.3)) * y


def render():
    rng = random.Random(1979)
    mix = [0.0] * N
    lead = [0.0] * N
    for b, name in enumerate(PROG):
        ch = CHORDS[name]
        t0 = b * BAR
        tones = [hz(n + 12) for n in ch]
        pulse(mix, t0, BAR, 0, 0.11, 0.125, freqs=lambda i, t=tones: t[(i // FRAME) % 3])
        root = ch[0] - 24 if ch[0] >= 55 else ch[0] - 12
        for k in range(8):                       # bass: root / octave on eighths
            pulse(mix, t0 + k * 2 * STEP, 2 * STEP - 400, hz(root + (12 if k % 2 else 0)), 0.16, 0.5, decay=6)
        for s in range(16):                      # drums
            if s in (0, 8) or (s == 10 and b % 2):
                kick(mix, t0 + s * STEP)
            if s in (4, 12):
                noise(mix, t0 + s * STEP, int(SR * 0.11), 0.22, rng, False)
            if s % 2 == 1:
                noise(mix, t0 + s * STEP, int(SR * 0.025), 0.10, rng, True)
        bars = MELODY[b % 8]
        up = 12 if b >= 8 else 0
        k = 0
        while k < 8:
            n = bars[k]
            ln = 1
            while k + ln < 8 and bars[k + ln] == "h":
                ln += 1
            if isinstance(n, int):
                pulse(lead, t0 + k * 2 * STEP, ln * 2 * STEP - 300, hz(n + up), 0.13, 0.25, decay=1.5, vib=0.006)
            k += ln
    half = N // 2
    for i in range(N):                           # echo on the second pass, 3 sixteenths late
        e = lead[(i - 3 * STEP) % N] if i >= half or i < 3 * STEP else 0.0
        mix[i] += lead[i] + 0.35 * e
    return mix


def main():
    out = os.path.expanduser(sys.argv[1] if len(sys.argv) > 1 else "govwatch-theme.wav")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    mix = render()
    data = b"".join(struct.pack("<hh", v, v) for v in (int(28000 * math.tanh(x)) for x in mix))
    with wave.open(out, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data)
    print("%s  %.1f s, loops without a gap" % (out, N / float(SR)))


if __name__ == "__main__":
    main()
