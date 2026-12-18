#!/usr/bin/env python3
"""chiptune.py - write looping 8-bit tunes for the stream (stdlib only).

  python3 chiptune.py ~/.config/govstream/music/          every tune, one .wav each
  python3 chiptune.py ember-wings.wav ember-wings         one tune
  python3 chiptune.py theme.wav                           the govwatch theme
  python3 chiptune.py --list

Pulse waves, arpeggios, square and triangle basses and noise drums: the sound of the home
computers and consoles of the 1980s. The tunes are composed for this project (MIT, like the
rest of the repo), except five classics in the public domain, in arrangements of ours: The Liberty
Bell by John Philip Sousa (1893), In the Hall of the Mountain King by Edvard Grieg (1875), the
Toccata and Fugue in D minor, BWV 565, by Johann Sebastian Bach, the Gnossienne No. 1 by Erik Satie
(1890) and The Four Seasons by Antonio Vivaldi (1725). The "machine" versions, the toccata and the
Gnossienne growl: overdriven bass, crushed drums. Every tune loops without a gap.
"""
import functools
import math
import operator
import os
import random
import re
import sys
import wave
from array import array

SR = 44100
FRAME = SR // 50                    # arpeggio speed: one chord tone per 50 Hz frame
LOUDNESS = 0.215                    # every tune is brought to the loudness of the theme


# ---- sound ------------------------------------------------------------------------------

def hz(n):
    return 440.0 * 2 ** ((n - 69) / 12.0)


def add(buf, start, samples):
    """Mix samples into the loop; what runs over the end continues at the start."""
    n, pos, i = len(buf), start % len(buf), 0
    while i < len(samples):
        part = samples[i:i + n - pos]
        buf[pos:pos + len(part)] = map(operator.add, buf[pos:pos + len(part)], part)
        i += len(part)
        pos = 0


@functools.lru_cache(maxsize=4096)
def tone(length, freqs, vol, duty, decay=0.0, vib=0.0):
    """One note. Several freqs = a 50 Hz arpeggio; duty 0 = triangle wave."""
    out, ph, rel = [], 0.0, min(length, 220)
    for i in range(length):
        f = freqs[(i // FRAME) % len(freqs)]
        if vib and i > SR // 12:
            f *= 1 + vib * math.sin(2 * math.pi * 5.5 * i / SR)
        ph = (ph + f / SR) % 1.0
        env = math.exp(-decay * i / SR) if decay else 1.0
        if i > length - rel:
            env *= (length - i) / rel
        out.append(vol * env * ((1.0 if ph < duty else -1.0) if duty else 4 * abs(ph - 0.5) - 1))
    return out


@functools.lru_cache(maxsize=None)
def kick():
    out, ph = [], 0.0
    for i in range(int(SR * 0.12)):
        ph += (45 + 110 * math.exp(-i / (SR * 0.02))) / SR
        out.append(0.55 * math.exp(-i / (SR * 0.05)) * math.sin(2 * math.pi * ph))
    return out


def noise(length, vol, rng, hp):
    out, last = [], 0.0
    for i in range(length):
        x = rng.uniform(-1, 1)
        out.append(vol * math.exp(-i / (length * 0.3)) * (x - last if hp else x))
        last = x
    return out


# the machine voices: a growling bass, crushed noise and struck metal

@functools.lru_cache(maxsize=4096)
def growl(length, f, vol, bright):
    """Two detuned saws and a square an octave below, through a closing low-pass filter and an overdrive."""
    out, a, b, c, low, rel = [], 0.0, 0.0, 0.0, 0.0, min(length, 300)
    for i in range(length):
        a = (a + f * 1.004 / SR) % 1.0
        b = (b + f * 0.996 / SR) % 1.0
        c = (c + f * 0.5 / SR) % 1.0
        x = (2 * a - 1) + (2 * b - 1) + (0.7 if c < 0.5 else -0.7)
        low += (0.04 + bright * math.exp(-i / (SR * 0.09))) * (x - low)
        out.append(vol * math.tanh(2.2 * low) * ((length - i) / rel if i > length - rel else min(1.0, i / 60.0)))
    return out


def crushed(length, vol, rng, hold):
    """Noise that keeps each value for `hold` samples, like a cheap sampler."""
    out, x = [], 0.0
    for i in range(length):
        if i % hold == 0:
            x = rng.uniform(-1, 1)
        out.append(vol * math.exp(-i / (length * 0.35)) * x)
    return out


def metal(length, vol):
    """Two square waves with no common pitch, multiplied: a struck pipe."""
    return [vol * math.exp(-i / (length * 0.22)) * (1 if i * 411.0 / SR % 1 < 0.5 else -1) * (1 if i * 587.3 / SR % 1 < 0.5 else -1)
            for i in range(length)]


def kit(name, rng):
    """The sounds for the drum lines of a part: kick, snare, hat and, in the machine kit, metal."""
    if name == "machine":
        return ([[0.75 * math.tanh(4 * x) for x in kick()]], [crushed(int(SR * 0.22), 0.34, rng, 7) for _ in range(4)],
                [crushed(int(SR * 0.03), 0.10, rng, 2) for _ in range(4)], [metal(int(SR * 0.30), 0.13)])
    snares = [noise(int(SR * 0.10), 0.20, rng, False) for _ in range(4)]
    return [kick()], snares, [noise(int(SR * 0.025), 0.09, rng, True) for _ in range(4)]


# ---- the govwatch theme -----------------------------------------------------------------

# A minor: Am F C G | Am F G E, twice; the second pass lifts the lead an octave and adds an echo
THEME_CHORDS = {"Am": (57, 60, 64), "F": (53, 57, 60), "C": (60, 64, 67), "G": (55, 59, 62), "E": (52, 56, 59)}
THEME_PROG = ["Am", "F", "C", "G", "Am", "F", "G", "E"] * 2
# lead, eighth notes per bar: MIDI note, "h" = hold, None = rest
THEME_LEAD = [
    [69, "h", 72, "h", 76, 74, 72, "h"],
    [72, "h", 69, "h", 65, "h", 69, 72],
    [76, "h", 79, "h", 76, 74, 72, "h"],
    [74, "h", 71, "h", 67, "h", None, None],
    [69, 72, 76, 81, 79, 76, 72, "h"],
    [77, "h", 76, "h", 72, "h", 69, "h"],
    [74, 76, 79, "h", 74, "h", 71, "h"],
    [76, "h", "h", "h", 68, "h", 71, "h"],
]


def render_theme():
    step = SR * 60 // 150 // 4      # 16th notes at 150 bpm
    bar = step * 16
    n = bar * len(THEME_PROG)
    rng = random.Random(1979)
    mix, lead = [0.0] * n, [0.0] * n
    for b, name in enumerate(THEME_PROG):
        ch = THEME_CHORDS[name]
        t0 = b * bar
        add(mix, t0, tone(bar, tuple(hz(x + 12) for x in ch), 0.11, 0.125))
        root = ch[0] - 24 if ch[0] >= 55 else ch[0] - 12
        for k in range(8):                       # bass: root / octave on eighths
            add(mix, t0 + k * 2 * step, tone(2 * step - 400, (hz(root + (12 if k % 2 else 0)),), 0.16, 0.5, 6))
        for s in range(16):                      # drums
            if s in (0, 8) or (s == 10 and b % 2):
                add(mix, t0 + s * step, kick())
            if s in (4, 12):
                add(mix, t0 + s * step, noise(int(SR * 0.11), 0.22, rng, False))
            if s % 2 == 1:
                add(mix, t0 + s * step, noise(int(SR * 0.025), 0.10, rng, True))
        notes, k = THEME_LEAD[b % 8], 0
        while k < 8:
            ln = 1
            while k + ln < 8 and notes[k + ln] == "h":
                ln += 1
            if isinstance(notes[k], int):
                add(lead, t0 + k * 2 * step, tone(ln * 2 * step - 300, (hz(notes[k] + (12 if b >= 8 else 0)),), 0.13, 0.25, 1.5, 0.006))
            k += ln
    for i in range(n):                           # echo on the second pass, 3 sixteenths late
        e = lead[(i - 3 * step) % n] if i >= n // 2 or i < 3 * step else 0.0
        mix[i] += lead[i] + 0.35 * e
    return mix


# ---- the other tunes, written as text ---------------------------------------------------
#
# Notes: name, octave, "." and the length in steps ("Bb4.2"), "r" = rest, "|" = bar line.
# Chords: one per bar, "/" splits a bar in two halves.
# bass: a text like the lead, or one bar of (interval above the root, length) pairs.
# comp: "arp" = held 50 Hz arpeggio, "broken" = plucked chord tones, "pah" = off-beat stabs,
#       "organ" = held chord, "drone" = the root as a low growl.
# drums: one bar for kick, snare and hat; a line shorter than the bar has longer steps.
# A part may have its own bpm, beat, bar, comp and lead_vol; gate < 1 makes the short notes staccato.

MARCH_A = """
B4.2 B4.1 B4.1 A#4.1 B4.1 | G5.2 D5.1 D5.2 B4.1 | C5.2 C5.1 C5.2 D5.1 | E5.5 D5.1 |
A4.2 A4.1 A4.1 G#4.1 A4.1 | F#5.2 E5.1 E5.2 C5.1 | B4.2 B4.1 B4.2 C5.1 | D5.5 D5.1 |
B4.2 B4.1 B4.1 A#4.1 B4.1 | B5.2 G5.1 G5.2 D5.1 | C#5.2 A5.1 A5.2 A5.1 | A5.5 G5.1 |
F#5.2 r.1 A5.1 G#5.1 A5.1 | E5.2 A5.1 A5.1 G#5.1 A5.1 | D5.2 C#5.1 D5.2 C#5.1 | D5.2 r.1 r.2 D4.1 |"""
MARCH_B = """
B4.1 A#4.1 B4.1 E5.2 D5.1 | B4.3 G4.3 | E4.3 A4.3 | G4.5 G4.1 |
A4.1 B4.1 C5.1 F#5.2 E5.1 | D5.3 G5.3 | F#5.3 E5.3 | D5.5 D5.1 |
E5.2 E5.1 E5.1 D#5.1 E5.1 | F#5.3 F#5.3 | G5.2 G5.1 A5.1 G5.1 A5.1 | B5.5 B5.1 |
A5.2 G5.1 E5.2 C5.1 | B4.3 G4.3 | A4.3 F#4.3 | G4.5 %s |"""
MARCH_BASS_B = """
F3.2 r.1 C3.2 r.1 | F3.2 r.1 A3.2 r.1 | Bb3.2 r.1 C4.2 r.1 | F3.2 r.1 C3.2 r.1 |
E3.2 r.1 C3.2 r.1 | F3.2 r.1 D3.2 r.1 | G3.2 r.1 G3.2 r.1 | C3.2 r.1 C4.2 r.1 |
Bb3.3 Bb3.3 | A3.3 A3.3 | D3.3 Bb3.3 | A3.3 A3.3 | Bb3.3 Bb2.3 | C3.3 C3.3 | E3.3 C3.3 | F3.2 C3.1 F3.2 r.1 |"""
MARCH_CHORDS_B = "F | F | Bb/C7 | F | C7 | F/Dm | C/G7 | C7 | Bb | A5 | Dm/Gm | A5 | Gm | F | C7 | F"

def octave(text, n):
    """The same notes n octaves higher."""
    return re.sub(r"([A-G][#b]?)(\d)\.", lambda m: "%s%d." % (m.group(1), int(m.group(2)) + n), text)


KING_A = """
B3.2 C#4.2 D4.2 E4.2 F#4.2 D4.2 F#4.4 | E#4.2 C#4.2 E#4.4 E4.2 C4.2 E4.4 |
B3.2 C#4.2 D4.2 E4.2 F#4.2 D4.2 F#4.2 B4.2 | A4.2 F#4.2 D4.2 F#4.2 A4.8"""
KING_B = """
F#4.2 G#4.2 A#4.2 B4.2 C#5.2 A#4.2 C#5.4 | D5.2 A#4.2 D5.4 C#5.2 A#4.2 C#5.4 |
F#4.2 G#4.2 A#4.2 B4.2 C#5.2 A#4.2 C#5.4 | D5.2 A#4.2 D5.4 C#5.8"""
KING_BASS_A = "B1.4 F#2.4 B1.4 F#2.4 | B1.4 F#2.4 B1.4 F#2.4 | B1.4 F#2.4 B1.4 F#2.4 | D2.4 A2.4 D2.4 A2.4"
KING_BASS_B = "F#2.4 C#3.4 F#2.4 C#3.4 | D2.4 A#2.4 F#2.4 C#3.4 | F#2.4 C#3.4 F#2.4 C#3.4 | D2.4 A#2.4 F#2.4 C#3.4"
KING_RUN_A = "B1.2 A2.2 G2.2 F#2.2 B1.2 A2.2 G2.2 F#2.2 |" * 3 + "D2.2 C#3.2 B2.2 A2.2 D2.2 C#3.2 B2.2 A2.2"
KING_RUN_B = "F#2.2 E3.2 D3.2 C#3.2 F#2.2 E3.2 D3.2 C#3.2 | D2.2 C#3.2 D3.2 E3.2 F#2.2 E3.2 D3.2 C#3.2 |" * 2
KING_CHORDS_A, KING_CHORDS_B = "Bm | B5 | Bm | D", "F# | D+/F# | F# | D+/F#"


def king(a, bpm, up, drums, run=False, **more):
    """Eight bars of the theme, in B minor or in F sharp; every round is faster than the one before."""
    lead, chords = (KING_A, KING_CHORDS_A) if a else (KING_B, KING_CHORDS_B)
    bass = (KING_RUN_A if a else KING_RUN_B.rstrip("| ")) if run else (KING_BASS_A if a else KING_BASS_B)
    return dict(chords=chords, lead=lead, bass=bass, bpm=bpm, up=up, drums=drums, repeat=2, **more)


def half_time(text):
    """The same notes twice as long: every half bar becomes a bar (16 steps a bar)."""
    out, cur, t = [], [], 0
    for tok in text.replace("|", " ").split():
        note, ln = tok.split(".")
        cur.append("%s.%d" % (note, 2 * int(ln)))
        t += int(ln)
        if t % 8 == 0:
            out.append(" ".join(cur))
            cur = []
    return " | ".join(out)


# the machine version: bass patterns in steps, (interval above the root, length)
PUMP = ((0, 3), (0, 3), (0, 2), (None, 2), (0, 2), (0, 1), (0, 1), (12, 2))
DRIVE = ((0, 1), (0, 1), (12, 1), (0, 1), (0, 1), (0, 1), (12, 1), (0, 1), (0, 1), (0, 1), (12, 1), (0, 1), (6, 1), (0, 1), (12, 1), (1, 1))


def machine(a, drums, bass=PUMP, **more):
    return dict(dict(chords=KING_CHORDS_A if a else KING_CHORDS_B, lead=KING_A if a else KING_B, bass=bass, drums=drums,
                     repeat=2, comp="drone"), **more)


# the four themes of the Gnossienne: melody and chords
SATIE = {
    1: ("""r.4 C5.2 Eb5.2 D5.4 C5.4 | C5.1 B4.7 C5.1 B4.7 | r.4 C5.2 Eb5.2 D5.4 C5.4 | E5.1 F5.7 E5.1 F5.7 |
        r.4 C5.2 Eb5.2 D5.4 C5.4 | C5.1 B4.7 Ab4.1 G4.7 | F4.1 G4.3 F4.1 G4.9 r.2 | Ab4.1 G4.3 G4.1 F4.11 | r.16""",
        "Fm | Fm | Fm | Fm | Fm | Fm | Cm | Fm | Fm"),
    2: ("Ab4.1 Bb4.7 Ab4.1 G4.7 | Ab4.1 Bb4.7 Ab4.1 G4.7 | Ab4.1 G4.3 G4.1 F4.11 | r.16", "Bbm | Bbm | Fm | Fm"),
    3: ("""r.2 C5.2 D5.2 E5.2 F5.2 G5.2 B5.2 G5.2 | F5.4 G5.1 F5.11 | G5.1 F5.7 F5.1 E5.7 | Db5.1 C5.7 C5.1 B4.7 |
        Ab4.1 G4.3 G4.1 F4.11 | r.16""", "Fm | Fm | Fm | Fm | Fm | Fm"),
    4: ("r.4 C5.2 Eb5.2 D5.4 C5.4 | C5.1 B4.15 | r.4 C5.2 Eb5.2 D5.4 C5.4 | E5.1 F5.15", "Fm | Fm | Fm | Fm"),
}
HUSH = ("................", "................", "................", "............x...")
STEPS = ("x.........x.....", "................", "....x.......x...", "......x.........")
MARCH = ("x.....x...x.....", "....x.......x...", "x.x.x.x.x.x.x.xx", "..............x.")
GRIND = ("x..x..x...x..x..", "....x.......x..x", "x.xxx.xxx.xxx.xx", "..x.......x...x.")


def satie(theme, drums, **more):
    lead, chords = SATIE[theme]
    return dict(dict(lead=lead, chords=chords, drums=drums, bass=((0, 5), (None, 1), (0, 2), (None, 2), (0, 4), (0, 2))), **more)


def run(notes, ln=1):
    """A run of equally long notes: run("C5 D5") = "C5.1 D5.1"."""
    return " ".join("%s.%d" % (n, ln) for n in notes.split())


def bars(*texts):
    return " | ".join(texts)


# The Four Seasons: the opening of each concerto, and the slow movement of Winter
SPRING_1 = "G#5.2 G#5.2 G#5.2 F#5.1 E5.1 B5.6 B5.1 A5.1 |" * 2 + "G#5.2 A5.1 B5.1 A5.2 G#5.2 F#5.2 D#5.2 B4.2 E5.2"
SPRING_2 = "B5.2 A5.1 G#5.1 A5.2 B5.2 C#6.2 B5.4 E5.2"
SPRING_BASS = run("E2 E3 " * 4, 2)
AUTUMN_1 = "A5.2 A5.2 A5.2 Bb5.2 A5.4 A5.2 Bb5.2 |" * 2 + "A5.2 G5.1 A5.1 Bb5.2 A5.2 G5.4 r.4"
AUTUMN_2 = run("A5 A5 A5 Bb5 " * 2, 2)
WIND = {n: run(" ".join([n + "5", n + "6", n + "6"] + rest) + " ") for n, rest in (
    ("C", ["G5", "G5", "Eb5", "Eb5", "C5"]), ("Eb", ["C6", "C6", "G5", "G5", "Eb5"]), ("G", ["Eb6", "Eb6", "C6", "C6", "G5"]))}
STAMP = "%s.2 %s.1 %s.1 %s.1 %s.1 %s.1 %s.1 %s.2 %s.2 %s.2 %s.2"

VIVALDI = {
    "spring": dict(
        lead=SPRING_1, chords="E | E | E/B", bass=bars(SPRING_BASS, SPRING_BASS, run("E2 E3 A2 A#2 B2 B2 B1 B2", 2))),
    "spring 2": dict(
        lead=bars(SPRING_2, SPRING_2, "C#6.2 B5.4 A5.2 G#5.2 F#5.1 E5.1 F#5.4"),
        chords="E | E | E/B", bass=bars(SPRING_BASS, SPRING_BASS, "E3.4 E3.2 B2.2 E3.2 E2.2 B2.2 B1.2")),
    "spring 3": dict(
        lead=bars("E5.4 r.2 E5.2 B5.2 A5.1 G#5.1 A5.2 B5.2", "C#6.2 B5.4 E5.2 B5.2 A5.1 G#5.1 A5.2 B5.2",
                  "C#6.2 B5.4 E5.2 C#6.2 B5.4 A5.2", "G#5.2 F#5.1 E5.1 F#5.4 E5.4 r.4"),
        chords="E | E | E | B7/E", bass=bars("E2.4 r.2 E3.2 E3.4 E3.4", SPRING_BASS, SPRING_BASS, "E3.2 E2.2 B2.2 B1.2 E2.4 r.4")),
    # the storm: everybody in unison, then the runs
    "summer": dict(
        bar=12, chords=bars(*["r"] * 8),
        lead=bars(*[run(top + (" " + low) * 11) if k < 3 else run(top + (" " + low) * 7) + " %s.2 r.2" % low
                    for low, tops in (("G3", "G4 F4 Eb4 D4"), ("D4", "D5 C5 Bb4 A4")) for k, top in enumerate(tops.split())])),
    "summer 2": dict(
        bar=12, chords="r | Gm | Gm | Cm | Cm | Eb | Eb | Gm | Gm | Gm | Gm",
        lead=bars("r.1 " + run("D5 C5 Bb4 A4 G4 F#4 E4 D4 C4 Bb3 A3"), run("G3 " * 12), run("G3 G5 F5 Eb5 D5 C5 Bb4 A4 G4 F4 Eb4 D4"),
                  run("C4 " * 12), run("C4 Bb5 A5 G5 F5 Eb5 D5 C5 Bb4 A4 G4 F4"), run("Eb4 " * 12),
                  run("Eb4 D6 C6 Bb5 A5 G5 F#5 E5 D5 C5 Bb4 A4"), run("G4 " * 12),
                  run("G4 D6 C6 Bb5 A5 G5 F#5 E5 D5 C5 Bb4 A4"), run("G4 " * 12), run("D5 G4 G4 G4 " * 3)),
        bass=bars("r.12", *[run((n + " ") * 6, 2) for n in "G2 G2 C3 C3 Eb3 Eb3 G2 G2 G2 G2".split()])),
    "summer 3": dict(
        bar=12, chords="D | D7 | Gm | D | D | D7 | Gm | D",
        lead=bars("D4.1 " + run("A4 Bb4 C5 D5 E5 F#5 G5") + " A5.2 r.2", *[
            "r.1 " + run(up) + " %s.2 r.2" % top for up, top in (
                ("A4 Bb4 C5 D5 E5 F#5 G5", "A5"), ("Bb4 C5 D5 Eb5 F#5 G5 A5", "Bb5"), ("D5 E5 F#5 G5 A5 Bb5 C6", "D6"),
                ("D5 E5 F#5 G5 A5 Bb5 C6", "D6"), ("A4 Bb4 C5 D5 E5 F#5 G5", "A5"), ("Bb4 C5 D5 Eb5 F#5 G5 A5", "Bb5"),
                ("D5 E5 F#5 G5 A5 Bb5 C6", "D6"))]),
        bass=bars(*[run(("D3 %s " % n) * 6) for n in "D4 C4 Bb3 A3 D4 C4 Bb3 A3".split()])),
    "summer 4": dict(
        bar=12, chords="Gm | Gm | Gm | G | Cm | A7 | Dm | Dm | A | Dm | Dm | Dm",
        lead=bars(run("Bb5 G5 D5 Bb4 " * 3), run("D5 Bb4 G4 D4 " * 3), run("G4 D4 Bb3 G3 " * 3), run("G4 B4 " * 6), run("G4 C5 " * 6),
                  run("G4 C#5 " * 6), run("A4 D5 " * 6), run("A4 D5 " * 6), run("A4 C#5 " * 6),
                  run("D5 D4 E4 F4 G4 A4 B4 C#5 D5 A4 B4 C#5"), run("D5 E5 F5 G5 A5 D5 E5 F5 G5 A5 B5 C#6"), "D6.4 r.8"),
        bass=bars(*[run("G2 " * 6, 2)] * 3 + [run(("%s2 %s3 " % (n, n)) * 6) for n in "G C A D A A".split()] + ["D3.4 r.8", "r.12", "D3.4 r.8"])),
    "autumn": dict(
        lead=AUTUMN_1, chords="F | F | F/C", bass="F3.2 F3.2 F3.2 C3.2 F3.4 F3.2 C3.2 |" * 2 + "F3.2 F3.2 Bb2.2 B2.2 C3.4 r.4"),
    "autumn 2": dict(
        lead=bars("A5.2 A5.2 A5.2 C6.2 D5.4 D5.2 D5.2", "G5.2 G5.2 G5.2 Bb5.2 C5.4 C5.2 F5.2", AUTUMN_2,
                  "A5.2 A5.2 A5.2 Bb5.2 A5.2 G5.1 A5.1 Bb5.2 G5.2", "A5.4 r.4 " + octave(run("A5 A5 A5 Bb5", 2), -1), octave(AUTUMN_2, -1),
                  "A4.2 G4.1 A4.1 Bb4.2 G4.2 F4.4 r.4"),
        chords="F/Gm | C7/F | F | F | F | F | F",
        bass=bars("F3.2 A3.2 A3.2 F3.2 G3.4 G3.2 G3.2", "G3.2 C3.2 C3.2 C3.2 F3.4 F3.2 F3.2", run("F3 F3 F3 C3 " * 2, 2),
                  run("F3 F3 F3 C3 F3 F3 Bb2 C3", 2), "F2.4 r.4 " + run("F3 F3 F3 C3", 2), run("F3 F3 F3 C3 " * 2, 2), "F3.2 F3.2 Bb2.2 C3.2 F2.4 r.4")),
    # frost: one voice after another, then the wind, then stamping feet
    "winter": dict(
        bar=32, beat=8, chords="r | r | r | Go | Eo | Fm | Bbm", lead=bars("r.32", *[run((n + " ") * 8, 4) for n in "G4 Db5 Bb5 Bb5 Ab5 Db5".split()]),
        bass=bars(*[run((n + " ") * 8, 4) for n in "F2 F2 F2 F2 E2 F2 F2".split()])),
    "winter 2": dict(
        bar=32, beat=8, chords="F7 | G7 | Ao | G", lead=bars(*[run((n + " ") * 8, 4) for n in "Eb5 D5 Eb5 D5".split()]),
        bass=bars(*[run((n + " ") * 8, 4) for n in "F2 F2 F#2 G2".split()])),
    "wind": dict(
        bar=32, beat=8, chords="Cm | Cm", lead=bars((WIND["C"] + " ") * 2 + run("C5 C6 Bb5 Ab5 G5 F5 Eb5 D5 " * 2), run("C5 G4 C5 Eb5 " * 4) + " C4.16"),
        bass="C2.32 | C2.16 " + run("C3 C3 C3 C3", 4)),
    "wind 2": dict(
        bar=32, beat=8, chords="Cm | Cm | Cm/G | Cm",
        lead=bars((WIND["Eb"] + " ") * 2 + run("Eb5 Eb6 D6 C6 B5 A5 G5 F5 " * 2), run("Eb5 C5 Eb5 G5 " * 4) + " Eb4.16",
                  (WIND["G"] + " ") * 2 + run("G5 G6 F6 Eb6 D6 C6 B5 A5 " * 2), run("G5 Eb5 G5 C6 " * 4) + " C5.16"),
        bass="C2.32 | C2.16 " + run("C3 C3 C3 C3", 4) + " | C2.16 G2.16 | C2.16 " + run("C3 C3 Bb2 Bb2", 4)),
    "winter 3": dict(
        bar=32, beat=8, chords="Fm/Gb | F7/Bbm | Db7/C",
        lead=bars("F5.2 " + run("F4 " * 15, 2), run("F4 " * 16, 2), run("F4 " * 8, 2) + " E4.2 " + run("G5 " * 6) + " " + run("G5 " * 4, 2)),
        bass=bars(run("F2 " * 8, 4), run("Eb2 " * 4 + "Db2 " * 4, 4), run("Db2 " * 4, 4) + " C2.8 r.8")),
    "winter 4": dict(
        bar=32, beat=8, chords="Fm/Bbm | Eb7/Ab | Db/Go | C7/Fm",
        lead=bars(*[run((a + " ") * 4, 2) + " " + b for a, b in (
            ("Ab5 C5", "Db5.2 " + run("Db5 " * 6) + " " + run("Db5 " * 4, 2)), ("G5 Db5", "C5.2 " + run("C5 " * 6) + " " + run("C5 " * 4, 2)),
            ("F5 C5", "Bb4.2 " + run("Bb4 " * 6) + " " + run("Bb4 " * 4, 2)), ("E5 Bb4", "F5.8 r.8"))]),
        bass=bars(*[run(("%s3 %s2 " % (a, a)) * 4, 2) + " " + b for a, b in (
            ("F", "Bb2.8 r.8"), ("Eb", "Ab2.8 r.8"), ("Db", "G2.8 r.8"), ("C", "F3.4 F3.4 E3.4 E3.4"))])),
    # rain outside the window
    "largo": dict(
        chords="Eb/Bb | Bb7/Eb | Bb/Cm | Bb/Ab | Bb | Bb | Eb",
        lead="""Eb5.2 Bb5.1 Ab5.1 G5.2 F5.1 Eb5.1 F5.2 Bb4.2 r.2 Bb4.2 | Ab5.1 G5.1 F5.1 Eb5.1 D5.2 Ab5.2 Ab5.2 G5.2 r.2 G5.2 |
        F5.2 G5.1 Ab5.1 Bb5.2 C6.1 D6.1 Eb5.2 F5.1 G5.1 Ab5.2 Bb5.1 C6.1 | D5.2 Eb5.1 F5.1 G5.2 Ab5.1 Bb5.1 C5.2 D5.1 Eb5.1 F5.2 G5.1 Eb5.1 |
        F5.1 D5.1 C5.1 Bb4.1 G5.1 Ab5.1 Bb5.1 G5.1 F5.2 Bb4.2 r.2 D5.1 Eb5.1 | F5.1 D5.1 C5.1 Bb4.1 G5.1 Ab5.1 Bb5.1 G5.1 F5.2 Bb4.2 r.2 F5.1 Bb5.1 |
        G5.2 F5.1 Eb5.1 D5.3 Eb5.1 Eb5.8""",
        bass=bars(run("Eb3 " * 4 + "Bb2 " * 4, 2), run("Bb2 " * 4 + "Eb3 " * 4, 2), run("D3 " * 4 + "C3 " * 4, 2), run("Bb2 " * 4 + "Ab2 Ab2 A2 A2", 2),
                  run("Bb2 " * 8, 2), run("Bb2 " * 8, 2), run("Eb2 Eb2 Bb2 Bb2", 2) + " Eb2.8")),
}
VIVALDI["summer"]["bass"] = octave(VIVALDI["summer"]["lead"], -1)


def vivaldi(name, bpm, drums, **more):
    return dict(VIVALDI[name], bpm=bpm, drums=drums, **more)


DANCE = ("x.......x.......", "....x.......x...", "..x...x...x...x.")
STORM = ("x.....x.....", "............", "x.x.x.x.x.x.")
STORM_2 = ("x.....x.....", "....x.....x.", "x.x.x.x.x.x.")
PISTONS = ("x..x..x..x..", "......x.....", "x.xx.xx.xx.x", "..........x.")
FROST = ("x.......", "........", "..x...x.", "........")

FUGUE_BASS = """
r.96 | r.96 | r.48 F3.12 F#3.12 G3.12 C3.12 | Bb2.12 A2.12 Bb2.12 C3.12 D3.12 F#2.12 G2.12 A2.12 |
Bb2.12 A2.12 Bb2.12 F#2.12 G2.6 G3.6 G2.6 G3.6 D3.6 G3.6 D3.6 G3.6 |
C3.6 Eb3.6 C3.6 Eb3.6 C3.6 Eb3.6 C3.6 Eb3.6 C3.6 F3.6 C3.6 F3.6 C3.6 F3.6 C3.6 F3.6 |
Bb2.6 D3.6 Bb2.6 D3.6 Bb2.6 D3.6 Bb2.6 D3.6 Bb2.6 Eb3.6 Bb2.6 Eb3.6 Bb2.6 Eb3.6 Bb2.6 Eb3.6 |
A2.6 C#3.6 A2.6 C#3.6 A2.6 C#3.6 A2.6 C#3.6 F2.6 D3.6 F2.6 D3.6 F2.6 D3.6 F2.6 D3.6 |
E2.6 Bb2.6 E2.6 Bb2.6 E2.6 Bb2.6 E2.6 Bb2.6 D2.6 A2.6 D2.6 A2.6 D2.6 A2.6 D2.6 A2.6 |
E2.6 G2.6 E2.6 G2.6 E2.6 G2.6 E2.6 G2.6 F2.12 E2.12 D2.12 G2.12 |
F2.12 E2.12 F2.12 C#2.12 D2.12 C#2.12 D2.12 E2.12 | F2.12 E2.12 F2.12 C#2.12 D2.24 F2.24 |
G2.24 r.24 C2.24 E2.24 | F2.24 r.24 Bb1.24 D2.24 | E2.24 r.24 A1.24 C#2.24 |
D2.24 r.12 F2.12 Bb2.12 Bb2.12 A2.12 A2.12 | G2.24 r.12 A2.12 Bb2.12 Bb2.12 A2.12 A2.12 | G#2.24 r.24 A2.48"""
FUGUE = """
r.54 A4.6 G4.6 A4.6 F4.6 A4.6 E4.6 A4.6 |
D4.6 A4.6 C#4.6 A4.6 D4.6 A4.6 E4.6 A4.6 F4.6 A4.6 A3.6 A4.6 B3.6 A4.6 C#4.6 A4.6 |
D4.6 A4.6 C#4.6 A4.6 D4.6 A4.6 E4.6 A4.6 F4.6 D5.6 C5.6 D5.6 Bb4.6 D5.6 A4.6 D5.6 |
G4.6 D5.6 F#4.6 D5.6 G4.6 D5.6 A4.6 D5.6 Bb4.6 D5.6 D4.6 D5.6 E4.6 D5.6 F#4.6 D5.6 |
G4.6 D5.6 F#4.6 D5.6 G4.6 D5.6 A4.6 D5.6 Bb4.12 D5.12 Bb4.12 D5.12 |
Eb5.12 G4.12 Eb5.12 G4.12 C5.12 A4.12 C5.12 A4.12 | D5.12 F4.12 D5.12 F4.12 Bb4.12 G4.12 Bb4.12 G4.12 |
C#5.12 E4.12 C#5.12 E4.12 A4.12 F4.12 A4.12 F4.12 | G4.12 C#4.12 G4.12 C#4.12 F4.12 D4.12 F4.12 D4.12 |
E4.12 Bb3.12 E4.12 Bb3.12 r.6 A5.6 G5.6 A5.6 F5.6 A5.6 E5.6 A5.6 |
D5.6 A5.6 C#5.6 A5.6 D5.6 A5.6 E5.6 A5.6 F5.6 A5.6 A4.6 A5.6 B4.6 A5.6 C#5.6 A5.6 |
D5.6 A5.6 C#5.6 A5.6 D5.6 A5.6 E5.6 A5.6 F5.6 A5.6 E5.6 A5.6 D5.6 A5.6 C5.6 A5.6 |
Bb4.6 A5.6 C5.6 A5.6 D5.6 G5.6 Bb4.6 G5.6 E5.6 G5.6 D5.6 G5.6 C5.6 G5.6 Bb4.6 G5.6 |
A4.6 G5.6 Bb4.6 G5.6 C5.6 F5.6 A4.6 F5.6 D5.6 F5.6 C5.6 F5.6 Bb4.6 F5.6 A4.6 F5.6 |
G4.6 F5.6 A4.6 F5.6 Bb4.6 E5.6 G4.6 E5.6 C#5.6 E5.6 Bb4.6 E5.6 A4.6 E5.6 G4.6 E5.6 |
F4.6 E5.6 G4.6 E5.6 A4.6 D5.6 F4.6 D5.6 E4.6 E5.6 E4.6 E5.6 F4.6 D5.6 F4.6 D5.6 |
Bb4.6 C#5.6 Bb4.6 C#5.6 A4.6 D5.6 F4.6 D5.6 E4.6 E5.6 E4.6 E5.6 F4.6 D5.6 F4.6 D5.6 |
r.6 D5.6 C#5.6 D5.6 B4.6 D5.6 C#5.6 B4.6 C#5.48"""


def turn(a, b, c, d, e):
    """Half a bar of the prestissimo: the figure a b c three times, then two sixteenths."""
    return "{0}.4 {1}.4 {2}.4 {0}.4 {1}.4 {2}.4 {0}.4 {1}.4 {2}.4 {3}.6 {4}.6".format(a, b, c, d, e)


TOCCATA_RISE = (turn("D4", "E4", "C#4", "D4", "E4") + " " + turn("F4", "G4", "E4", "F4", "G4") + " | "
                "A4.4 Bb4.4 G4.4 A4.4 Bb4.4 G4.4 A4.4 Bb4.4 G4.4 A4.40 r.14 ")
TOCCATA_FALL = " ".join("{0}.4 {1}.4 {2}.4 {0}.4 {1}.4 {2}.4{3}".format(*x) for x in (
    ("G5", "Bb5", "E5", ""), ("F5", "A5", "D5", ""), ("E5", "G5", "C5", ""), ("D5", "F5", "Bb4", " |"),
    ("C5", "E5", "A4", ""), ("Bb4", "D5", "G4", ""), ("A4", "C5", "F4", ""), ("G4", "Bb4", "E4", " |"),
    ("F4", "A4", "D4", ""), ("E4", "G4", "C#4", "")))
TOCCATA_RUN = """
F5.6 G5.6 A5.6 F5.6 G5.6 A5.6 Bb5.6 G5.6 A5.6 F5.6 G5.6 E5.6 F5.6 D5.6 E5.6 C#5.6 |
D5.6 A4.6 Bb4.6 G4.6 A4.6 F4.6 G4.6 E4.6 F4.6 D4.6 G4.6 E4.6 F4.6 D4.6 E4.6 C#4.6 |
D4.6 A3.6 Bb3.6 G3.6 A3.6 F3.6 G3.6 E3.6 F3.6 D3.6 G3.6 E3.6 F3.6 D3.6 E3.6 C#3.6"""
TOCCATA_OPEN = """
A5.3 G5.3 A5.30 r.6 G5.3 F5.3 E5.3 D5.3 C#5.6 D5.24 r.12 |
A4.3 G4.3 A4.30 r.6 E4.6 F4.6 C#4.6 D4.24 r.12 |
A3.3 G3.3 A3.30 r.6 G3.3 F3.3 E3.3 D3.3 C#3.6 D3.24 r.12"""
NO_DRUMS = ("....", "....", "....")

SONGS = {
    "liberty-bell": dict(
        about="The Liberty Bell, march by John Philip Sousa (1893, public domain)",
        bpm=120, beat=3, bar=6, transpose=-2, comp="pah", duty=0.25, bass_vol=0.17, bass_duty=0.5,
        parts=[
            dict(chords="r | r | r | r", lead="""G5.2 F#5.1 E5.2 Eb5.1 | D5.2 C#5.1 C5.2 B4.1 |
                 A4.1 B4.1 C5.1 B4.2 A4.1 | D5.2 r.1 r.2 D5.1 |""",
                 bass="""F3.2 E3.1 D3.2 Db3.1 | C3.2 B2.1 Bb2.2 A2.1 | G2.1 A2.1 Bb2.1 A2.2 G2.1 | C3.2 r.4 |""",
                 drums=("x.....", "...x.x", "......")),
            dict(chords="F | F | C7 | C7 | C7 | C7 | F | F | F | F | G7 | G7 | C | G7 | C/G7 | C7", lead=MARCH_A,
                 bass="""F3.1 r.2 C3.1 r.2 | F3.1 r.2 C3.1 r.2 | E3.2 F3.1 G3.2 F3.1 | E3.2 D3.1 C3.2 D3.1 |
                 E3.1 r.2 C3.1 r.2 | G3.1 r.2 C3.1 r.2 | F3.2 G3.1 A3.2 G3.1 | F3.2 E3.1 D3.2 C3.1 |
                 F3.1 r.2 C3.1 r.2 | F3.1 r.2 C3.1 r.2 | D3.2 E3.1 F3.2 E3.1 | D3.2 C3.1 B2.2 A2.1 |
                 C3.2 r.1 G3.2 r.1 | G3.2 r.1 G3.2 r.1 | C3.2 G3.1 C3.2 G3.1 | C3.2 r.1 C3.3 |""",
                 drums=("x.....", "..x..x", "......")),
            dict(chords=MARCH_CHORDS_B, lead=MARCH_B % "D4.1", bass=MARCH_BASS_B, drums=("x..x..", "..x..x", "......")),
            dict(chords=MARCH_CHORDS_B, lead=MARCH_B % "r.1", bass=MARCH_BASS_B, up=12, harmony=True,
                 drums=("x..x..", "..x.xx", ".x..x."), squelch=True),
        ]),
    "mountain-king": dict(
        about="In the Hall of the Mountain King by Edvard Grieg (1875, public domain): slow, then ever faster",
        bpm=126, beat=4, bar=16, comp="pah", pah=(4, 2), duty=0.25, lead_vol=0.15, bass_vol=0.20, bass_duty=0.5,
        gate=0.6, echo=False,
        parts=[
            king(True, 126, 0, NO_DRUMS, comp=""),
            king(False, 144, 0, ("....", "....", "..x...x...x...x.")),
            king(True, 168, 12, ("x.......x.......", "....x.......x...", "..x...x...x...x.")),
            king(False, 192, 12, ("x...x...x...x...", "....x.......x...", "..x...x...x...x."), run=True, harmony=True),
            king(True, 216, 12, ("x...x...x...x...", "..x...x...x...x.", "x.x.x.x.x.x.x.x."), run=True, harmony=True),
            dict(chords="Bm | F#/Bm", bpm=224, up=12, harmony=True, bass="B1.4 F#2.4 B1.4 F#2.4 | F#2.4 F#2.4 B1.8",
                 lead="B3.2 C#4.2 D4.2 E4.2 F#4.2 D4.2 F#4.2 B4.2 | A#4.2 F#4.2 A#4.2 C#5.2 B4.8",
                 drums=("x...x...x...x...", "..x...x...x...x.", "x.x.x.x.x.x.x.x.")),
            dict(chords="Bm/r | Bm/r", bpm=224, up=12, harmony=True, bass="r.4 B1.4 r.8 | r.4 B1.4 r.8",
                 lead="r.1 G#4.1 A4.1 A#4.1 B4.4 r.8 | r.1 G#4.1 A4.1 A#4.1 B4.4 r.8",
                 drums=("....x...........", "....x...........", "....x...........")),
        ]),
    "mountain-king-machine": dict(
        about="the same piece as a machine: growling bass, crushed drums, a slow build, twice as long",
        bpm=136, beat=4, bar=16, comp="drone", duty=0.125, lead_vol=0.12, bass_vol=0.20, bass_duty=0.5, growl=0.35,
        kit="machine", detune=0.007, gate=0.75, echo=False, drive=1.6,
        parts=[
            dict(chords="Bm | Bm | Bm | Bm", lead="r.16 | r.16 | r.16 | r.8 F4.2 E4.2 C4.2 A#3.2", bass=((None, 16),),
                 drums=("................", "................", "x...x...x...x.x.", "............x...")),
            machine(True, ("................", "................", "x...x...x...x.x.", "............x..."), bass=((None, 16),), lead_vol=0.07),
            machine(False, ("x.......x.......", "................", "x.x.x.x.x.x.x.xx", "............x...")),
            machine(True, ("x...x...x...x...", "............x...", "x.x.x.x.x.x.x.xx", "......x.........")),
            machine(False, ("x...x...x...x...", "....x.......x...", "x.xxx.xxx.xxx.xx", "......x.......x.")),
            dict(chords="Bm | Bm | B5 | B5 | Bm | Bm | D | D", lead=half_time(KING_A), up=12, bass=((None, 16),),
                 drums=("x...............", "................", "........x.......", "....x.....x.....")),
            machine(True, ("x...x...x...x...", "....x.......x...", "x.xxx.xxx.xxx.xx", "......x...x....."), bass=DRIVE, up=12, harmony=True),
            machine(False, ("x...x...x...x.x.", "....x.......x..x", "xxxxxxxxxxxxxxxx", "..x...x...x...x."), bass=DRIVE, up=12, harmony=True),
            machine(True, ("x..xx..xx..xx.x.", "....x..x....x.xx", "xxxxxxxxxxxxxxxx", "x.....x...x....."), bass=DRIVE, up=12, harmony=True,
                    lead_vol=0.16),
            dict(chords="Bm/r | Bm/r | Bm/r | Bm", up=12, harmony=True, bass=((0, 2), (None, 14)),
                 lead="B4.2 r.14 | B4.2 r.14 | B4.2 r.2 B4.2 r.2 B4.2 r.6 | B3.16",
                 drums=("x...............", "x...............", "................", "x.......x.......")),
        ]),
    "toccata": dict(
        about="Toccata and Fugue in D minor, BWV 565, by Johann Sebastian Bach (public domain), as a machine",
        bpm=92, beat=24, bar=96, comp="organ", duty=0.5, lead_vol=0.13, bass_vol=0.17, bass_duty=0.25, growl=0.30,
        kit="machine", detune=0.006, drive=1.5,
        parts=[
            dict(chords="r | r | r | C#o | C#o/D",
                 drums=("x...............", "................", "................", "x.......x......."),
                 lead=TOCCATA_OPEN + " | C#4.6 E4.6 G4.6 Bb4.6 C#5.6 E5.66 | E5.24 D5.48 r.18 C#4.6",
                 bass=octave(TOCCATA_OPEN, -1) + " | D2.96 | D2.96"),
            dict(chords="r | r | r | r | r | r | r/C#o | Dm/r",
                 drums=("x...x...x...x...", "....x.......x...", "..x...x...x...x.", "..............x."),
                 lead=TOCCATA_RISE + "C#5.6 | " + octave(TOCCATA_RISE, 1) + "A5.6 | " + TOCCATA_FALL + " G4.48 | "
                      "F4.36 r.6 A4.6 D5.6 E5.6 F5.6 D5.6 E5.6 F5.6 G5.6 E5.6",
                 bass=octave(TOCCATA_RISE, -1) + "C#4.6 | " + TOCCATA_RISE + "A4.6 | " + octave(TOCCATA_FALL, -1)
                      + " D2.48 | D2.36 r.60"),
            dict(chords="Dm | Dm | Dm", comp="", lead=TOCCATA_RUN, bass=" | ".join(["A2.12 " * 8] * 2) + " | " + "A2.12 " * 8,
                 drums=("x...x...x...x...", "....x.......x.xx", "x.x.x.x.x.x.x.x.", "......x.........")),
            dict(chords="Dm/r | Dm | Dm/Gm | Gm | Gm | Cm/F | Bb/Eb | A7/Dm | C#o/Dm | C#o/r | Dm | Dm | Gm/C7 | F/Bb | "
                        "Em/A7 | Dm/Bb | Gm/Bb | r/A", comp="drone",
                 lead="D3.48 r.6" + FUGUE.strip()[len("r.54"):], bass=FUGUE_BASS,
                 drums=("x..x..x...x..x..", "....x.......x...", "x.xxx.xxx.xxx.xx", "......x.......x.")),
        ]),
    "gnossienne": dict(
        about="Gnossienne No. 1 by Erik Satie (1890, public domain), as a slow machine",
        bpm=92, beat=4, bar=16, comp="pah", pah=(4, 4), duty=0.25, lead_vol=0.14, bass_vol=0.19, bass_duty=0.5, growl=0.22,
        kit="machine", detune=0.006, echo=False, drive=1.5,
        parts=[
            dict(chords="Fm | Fm", lead="r.16 | r.16", bass=((0, 16),), drums=HUSH),
            satie(1, HUSH, bass=((0, 16),)),
            satie(2, STEPS, bass=((0, 16),), repeat=2),
            satie(1, MARCH),
            satie(2, MARCH, repeat=2),
            satie(3, GRIND, up=12, harmony=True),
            satie(2, GRIND, harmony=True),
            satie(4, STEPS, bass=((0, 16),)),
            satie(3, GRIND, up=12, harmony=True, repeat=2),
            satie(2, MARCH, harmony=True),
            dict(chords="Fm | Fm", lead="r.16 | r.16", bass=((0, 16),), drums=STEPS),
        ]),
    "four-seasons": dict(
        about="The Four Seasons by Antonio Vivaldi (1725, public domain): the opening of each concerto and the Largo of Winter",
        bpm=112, beat=4, bar=16, comp="arp", duty=0.25, lead_vol=0.14, bass_vol=0.15, bass_duty=0.25,
        parts=[
            vivaldi("spring", 112, DANCE, comp="pah"),
            vivaldi("spring", 112, NO_DRUMS, comp="pah", lead_vol=0.09),
            vivaldi("spring 2", 112, DANCE, comp="pah", harmony=True, full=True),
            vivaldi("spring 3", 112, DANCE, comp="pah"),
            vivaldi("summer", 156, NO_DRUMS),
            vivaldi("summer 2", 156, STORM),
            vivaldi("summer 3", 156, STORM_2),
            vivaldi("summer 4", 156, STORM_2),
            vivaldi("autumn", 112, ("x...x...x...x...", "..x...x...x...x.", "................"), comp="pah"),
            vivaldi("autumn", 112, NO_DRUMS, comp="pah", up=-12, lead_vol=0.11),
            vivaldi("autumn 2", 112, ("x...x...x...x...", "..x...x...x...x.", "x.x.x.x.x.x.x.x."), comp="pah"),
            vivaldi("winter 2", 88, NO_DRUMS),
            vivaldi("wind", 88, ("x.......", "........", "xxxxxxxx")),
            vivaldi("winter 3", 88, ("x...x...x...x...", "................", "x.x.x.x.x.x.x.x.")),
            vivaldi("winter 4", 88, ("x...x...x...x...", "..x...x...x...x.", "x.x.x.x.x.x.x.x.")),
            vivaldi("winter 4", 88, ("x...x...x...x...", "..x...x...x...x.", "xxxxxxxxxxxxxxxx"), harmony=True, full=True),
            vivaldi("largo", 60, ("................", "................", "x.x.x.x.x.x.x.x."), comp="broken"),
        ]),
    "four-seasons-machine": dict(
        about="The Four Seasons by Antonio Vivaldi (1725, public domain), as a machine",
        bpm=96, beat=4, bar=16, comp="drone", duty=0.25, lead_vol=0.14, bass_vol=0.18, bass_duty=0.5, growl=0.28,
        kit="machine", detune=0.006, drive=1.5,
        parts=[
            vivaldi("spring", 92, STEPS),
            vivaldi("spring", 92, MARCH, harmony=True, full=True),
            vivaldi("spring 2", 92, GRIND, harmony=True, full=True),
            vivaldi("spring 3", 92, GRIND, harmony=True, full=True),
            vivaldi("summer", 152, ("x...........", "............", "............", "x...........")),
            vivaldi("summer 2", 152, PISTONS),
            vivaldi("summer 3", 152, PISTONS),
            vivaldi("summer 4", 152, PISTONS),
            vivaldi("autumn", 100, GRIND, harmony=True, full=True),
            vivaldi("autumn", 100, STEPS, up=-12),
            vivaldi("autumn 2", 100, GRIND, harmony=True, full=True),
            vivaldi("winter", 96, FROST),
            vivaldi("winter 2", 96, ("x...x...x...x...", "................", "x.x.x.x.x.x.x.x.", "....x.......x...")),
            vivaldi("wind", 96, STEPS),
            vivaldi("wind 2", 96, MARCH),
            vivaldi("winter 3", 96, MARCH),
            vivaldi("winter 4", 96, GRIND, harmony=True, full=True, repeat=2),
            vivaldi("largo", 64, STEPS, comp="broken"),
        ]),
    "silent-corridor": dict(
        about="a night patrol: low pulse, long shadows",
        bpm=126, beat=4, bar=16, comp="arp", duty=0.5, bass_vol=0.19, bass_duty=0.25,
        parts=[
            dict(chords="Em | Em | Em | Em", lead="r.16 | r.16 | r.16 | r.8 E5.2 r.2 Bb4.2 r.2 |", comp="",
                 bass=((0, 3), (None, 1), (0, 2), (3, 2), (None, 2), (0, 2), (6, 2), (5, 2)),
                 drums=("x.......x.......", "............x...", "..x...x...x...x.")),
            dict(chords="Em | Em | Em | Em | Am | Am | Em | Em | C | C | B7 | B7", repeat=2, harmony=True,
                 lead="""B4.6 r.2 G4.4 F#4.4 | E4.12 r.4 | B4.6 r.2 D5.4 C#5.4 | B4.12 r.4 |
                 C5.6 r.2 E5.4 D5.4 | C5.4 B4.4 A4.8 | B4.4 G4.4 E4.4 G4.4 | F#4.12 r.4 |
                 G4.6 r.2 C5.4 E5.4 | D5.4 C5.4 G4.8 | F#4.4 A4.4 B4.4 D#5.4 | F#5.8 D#5.4 B4.4 |""",
                 bass=((0, 3), (None, 1), (0, 2), (0, 2), (None, 2), (0, 2), (7, 2), (12, 2)),
                 drums=("x.....x.x.......", "....x.......x.xx", "x.x.x.x.x.x.x.x.")),
        ]),
    "moonlit-rampart": dict(
        about="a gothic chase along the castle wall",
        bpm=140, beat=4, bar=16, comp="broken", duty=0.25, bass_vol=0.17, bass_duty=0.5,
        parts=[dict(
            chords="Gm | Gm | Eb | F | Gm | Gm | Cm | D | Eb | F | Bb | Gm | Cm | Cm | D | D7", repeat=2, harmony=True,
            lead="""G4.2 Bb4.2 D5.3 r.1 D5.2 C5.2 Bb4.2 A4.2 | Bb4.2 G4.2 D4.4 r.2 D4.2 G4.2 A4.2 |
            Bb4.4 G4.2 Bb4.2 Eb5.4 D5.4 | C5.4 A4.2 C5.2 F5.6 r.2 |
            G5.3 F#5.1 G5.2 D5.2 Bb4.2 D5.2 G5.2 A5.2 | Bb5.4 A5.2 G5.2 D5.6 r.2 |
            Eb5.3 D5.1 C5.2 G4.2 C5.2 D5.2 Eb5.2 G5.2 | F#5.6 E5.2 D5.4 r.4 |
            G5.2 Eb5.2 Bb4.2 Eb5.2 G5.4 F5.2 Eb5.2 | A5.2 F5.2 C5.2 F5.2 A5.4 G5.2 F5.2 |
            Bb5.2 F5.2 D5.2 F5.2 Bb5.4 A5.2 G5.2 | D5.6 r.2 G5.2 A5.2 Bb5.2 A5.2 |
            G5.4 Eb5.4 C5.4 Eb5.4 | D5.2 Eb5.2 F5.2 G5.2 Ab5.4 G5.4 |
            F#5.4 A5.4 D5.4 F#5.4 | A5.2 G5.2 F#5.2 E5.2 D5.2 C5.2 Bb4.2 A4.2 |""",
            bass=((0, 2), (0, 1), (0, 1), (12, 2), (0, 2), (0, 2), (12, 2), (7, 2), (12, 2)),
            drums=("x.....x.x.x.....", "....x.......x...", "..x...x...x...x."))]),
    "ember-wings": dict(
        about="a firebird over old temples: Japanese scale, then the climb",
        bpm=132, beat=4, bar=16, comp="broken", duty=0.125, lead_vol=0.16, bass_vol=0.30, bass_duty=0,
        parts=[
            dict(chords="Am | Am | F | E5 | Am | F | Dm | E5", repeat=2,
                 lead="""E5.6 F5.2 E5.4 C5.4 | B4.4 C5.2 B4.2 A4.6 r.2 | C5.4 E5.4 F5.4 A5.4 | B5.6 A5.2 F5.4 E5.4 |
                 E5.2 F5.2 A5.4 B5.2 A5.2 F5.2 E5.2 | C5.6 r.2 F5.4 E5.4 | A5.4 F5.4 E5.2 F5.2 A5.4 | B5.8 E5.4 r.4 |""",
                 bass=((0, 4), (None, 2), (0, 2), (7, 4), (12, 4)),
                 drums=("x.....x...x.....", "............x...", "x...x...x...x...")),
            dict(chords="F | G | Am | Am | F | G | E | E7", repeat=2, harmony=True,
                 lead="""A5.3 r.1 A5.2 G5.2 F5.2 G5.2 A5.2 C6.2 | B5.3 r.1 B5.2 A5.2 G5.2 A5.2 B5.2 D6.2 |
                 C6.6 B5.2 A5.4 E5.4 | A5.2 B5.2 C6.4 E6.6 r.2 | C6.3 r.1 C6.2 A5.2 F5.4 A5.4 |
                 B5.3 r.1 B5.2 G5.2 D5.4 G5.4 | G#5.4 B5.4 E6.6 D6.2 | B5.4 G#5.4 E5.4 r.4 |""",
                 bass=((0, 2), (0, 2), (12, 2), (0, 2), (0, 2), (12, 2), (7, 2), (12, 2)),
                 drums=("x...x...x...x...", "....x.......x..x", "..x...x...x...x.")),
        ]),
    "zero-sector": dict(
        about="full speed through the last sector",
        bpm=168, beat=4, bar=16, comp="arp", duty=0.25, bass_vol=0.16, bass_duty=0.25,
        parts=[dict(
            chords="Em | D | C | D | Em | G | A | B | C | D | Em | Em | C | D | E | E", repeat=2, harmony=True,
            lead="""E5.3 G5.3 B5.4 A5.2 G5.2 F#5.2 | A5.3 F#5.3 D5.4 E5.2 F#5.2 A5.2 |
            G5.3 E5.3 C5.4 D5.2 E5.2 G5.2 | F#5.6 r.2 A5.4 F#5.4 |
            E5.3 G5.3 B5.4 D6.2 C6.2 B5.2 | D6.6 B5.2 G5.4 B5.4 |
            C#6.3 A5.3 E5.4 A5.2 B5.2 C#6.2 | D#6.8 B5.4 r.4 |
            E6.3 D6.1 C6.2 G5.2 C6.2 D6.2 E6.4 | F#6.3 E6.1 D6.2 A5.2 D6.2 E6.2 F#6.4 |
            G6.4 F#6.2 E6.2 B5.4 E6.4 | G6.2 F#6.2 E6.2 D6.2 B5.6 r.2 |
            C6.3 B5.1 A5.2 G5.2 E5.2 G5.2 C6.4 | D6.3 C6.1 B5.2 A5.2 F#5.2 A5.2 D6.4 |
            E6.3 G#5.3 B5.4 E6.2 F#6.2 G#6.2 | E6.8 r.4 B5.2 D6.2 |""",
            bass=((0, 2), (0, 1), (0, 1), (0, 2), (12, 1), (0, 1), (0, 2), (0, 1), (0, 1), (7, 2), (12, 2)),
            drums=("x...x...x...x.x.", "....x.......x...", "..x...x...x...x."))]),
}

PITCH = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
QUALITY = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "5": (0, 7, 12), "o": (0, 3, 6, 9), "+": (0, 4, 8)}


def pitch_class(name):
    return (PITCH[name[0]] + name.count("#") - name[1:].count("b")) % 12


def parse_notes(text, bar):
    """'Bb4.2 r.2 | ...' -> [(start, length, MIDI note or None)]; every bar must be full."""
    out, t = [], 0
    for measure in text.split("|"):
        t0 = t
        for tok in measure.split():
            m = re.fullmatch(r"(r|([A-G][#b]?)(\d))\.(\d+)", tok)
            if not m:
                raise ValueError("bad note %r" % tok)
            note = None
            if m.group(2):
                note = 12 * (int(m.group(3)) + 1) + PITCH[tok[0]] + tok.count("#") - tok[1:].count("b")
            out.append((t, int(m.group(4)), note))
            t += int(m.group(4))
        if t - t0 not in (0, bar):
            raise ValueError("bar of %d steps instead of %d: %s" % (t - t0, bar, measure.strip()))
    return out


def parse_chords(text, bar):
    """'F | Bb/C7' -> one tuple of MIDI chord tones (root first) per half bar; () = no chord."""
    out = []
    for measure in text.split("|"):
        halves = measure.strip().split("/")
        for name in halves * (2 // len(halves)):
            if name == "r":
                out.append(())
                continue
            root, quality = re.fullmatch(r"([A-G][#b]?)(.*)", name).groups()
            base = 55 + (pitch_class(root) - 7) % 12     # root between G3 and F#4
            out.append(tuple(base + i for i in QUALITY[quality]))
    return out


def render_song(song):
    parts = []                                          # (part, pass number, first sample, samples per step, steps)
    total = 0
    for p in song["parts"]:
        step = SR * 60 // p.get("bpm", song["bpm"]) // p.get("beat", song["beat"])
        for k in range(p.get("repeat", 1)):
            size = len(p["chords"].split("|")) * p.get("bar", song["bar"])
            parts.append((p, k, total, step, size))
            total += size * step
    mix = [0.0] * total
    rng = random.Random(song["bpm"])
    sounds = kit(song.get("kit"), rng)
    tr = song.get("transpose", 0)
    for p, again, start, step, size in parts:
        bar = p.get("bar", song["bar"])
        chords = parse_chords(p["chords"], bar)
        at = lambda t: chords[t * 2 // bar]             # chord at a step of this part

        def play(t, length, freqs, *how):
            add(mix, start + t * step, tone(length, freqs, *how))

        # bass
        if isinstance(p["bass"], str):
            bass = [(t, ln, n) for t, ln, n in parse_notes(p["bass"], bar) if n is not None]
        else:
            bass, t = [], 0
            while t < size:
                for iv, ln in p["bass"]:
                    if iv is not None:
                        bass.append((t, ln, 33 + (at(t)[0] - 9) % 12 + iv))     # root between A1 and G#2
                    t += ln
        fade = song.get("bass_decay", 4.0 if song["bass_duty"] else 1.5)
        for t, ln, n in bass:
            if song.get("growl"):
                add(mix, start + t * step, growl(ln * step - 200, hz(n), song["bass_vol"], song["growl"]))
            else:
                play(t, ln * step - 300, (hz(n),), song["bass_vol"], song["bass_duty"], fade)
        # chords
        comp = p.get("comp", song["comp"])
        late, short = song.get("pah", (2, 1))
        for t in range(0, size, bar // 2):
            ch = at(t)
            if not ch:
                continue
            if comp == "arp":
                play(t, bar // 2 * step, tuple(hz(n + 12) for n in ch[:3]), 0.07, 0.125)
            elif comp == "organ":
                for n in ch:
                    play(t, bar // 2 * step - 300, (hz(n),), 0.06, 0.5, 0.8)
            elif comp == "drone":
                add(mix, start + t * step, growl(bar // 2 * step, hz(33 + (ch[0] - 9) % 12), 0.09, 0.02))
            elif comp == "broken":
                for k in range(0, bar // 2):
                    play(t + k, step - 60, (hz(ch[(0, 1, 2, 1)[k % 4] % len(ch)] + 12),), 0.08, 0.125, 9.0)
            elif comp == "pah":
                play(t + late, short * step - 300, tuple(hz(n + 12) for n in ch[-3:]), 0.11, 0.125, 5.0)
        # lead, with an echo and a second voice on the later passes
        full = again or p.get("up") or p.get("full")
        vol = p.get("lead_vol", song.get("lead_vol", 0.13))
        for t, ln, n in parse_notes(p["lead"], bar):
            if n is None:
                continue
            n += tr + p.get("up", 0)
            length = ln * step - 300
            if ln < bar // 2:
                length = int(length * song.get("gate", 1))
            play(t, length, (hz(n),), vol, song["duty"], 1.5, 0.006)
            if song.get("detune"):                      # a second voice a little off, and one an octave below
                play(t, length, (hz(n) * (1 + song["detune"]),), vol * 0.7, 0.5, 1.5)
                play(t, length, (hz(n - 12) * (1 - song["detune"]),), vol * 0.6, 0.25, 1.5)
            if full and bar == 16 and song.get("echo", True):
                play(t + 3, length, (hz(n),), vol * 0.3, song["duty"], 1.5, 0.006)
            if full and p.get("harmony") and at(t):
                below = max(c + 12 * o for c in at(t) for o in range(-2, 4) if c + 12 * o <= n - 3)
                play(t, length, (hz(below),), vol * 0.5, 0.5, 1.5)
        # drums
        for line, hits in zip(p["drums"], sounds):
            wide = bar // len(line)                     # steps per character
            for t in range(0, size, wide):
                if line[t // wide % len(line)] == "x":
                    add(mix, start + t * step, hits[t % len(hits)])
        if p.get("squelch"):                            # a raspberry on the very last beat
            n = int(step * 1.6)
            add(mix, start + (size - 2) * step, [0.5 * a * (1 if (i * (95 - 45 * i / n) / SR) % 1 < 0.3 else -0.6)
                                                 for i, a in enumerate(tone(n, (63.0, 41.0), 0.5, 0.5, 2.0))])
    if song.get("drive"):
        mix = [math.tanh(song["drive"] * x) for x in mix]
    level = math.sqrt(sum(x * x for x in mix) / len(mix))
    return [x * LOUDNESS / level for x in mix]


# ---- files ------------------------------------------------------------------------------

def tunes():
    out = {"govwatch-theme": "the govwatch theme"}
    out.update((k, SONGS[k]["about"]) for k in SONGS)
    return out


def write(path, name):
    mix = render_song(SONGS[name]) if name in SONGS else render_theme()
    data = array("h", (v for x in mix for v in (int(28000 * math.tanh(x)),) * 2))
    if sys.byteorder == "big":
        data.byteswap()
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(data.tobytes())
    print("%s  %.1f s, loops without a gap" % (path, len(mix) / float(SR)), flush=True)


def main():
    args = sys.argv[1:]
    if args in (["--list"], ["-l"]):
        for name, about in tunes().items():
            print("%-16s %s" % (name, about))
        return
    if not args or args[0].startswith("-") or len(args) > 2:
        sys.exit(__doc__.strip())
    out = os.path.expanduser(args[0])
    if len(args) == 1 and (os.path.isdir(out) or out.endswith(os.sep)):
        for name in tunes():
            write(os.path.join(out, name + ".wav"), name)
        return
    name = args[1] if len(args) > 1 else "govwatch-theme"
    if name not in tunes():
        sys.exit("no tune %r; there are: %s" % (name, ", ".join(tunes())))
    write(out, name)


if __name__ == "__main__":
    main()
