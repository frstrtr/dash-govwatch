#!/usr/bin/env python3
"""chiptune.py - write looping 8-bit tunes for the stream (stdlib only).

  python3 chiptune.py ~/.config/govstream/music/          every tune, one .wav each
  python3 chiptune.py ember-wings.wav ember-wings         one tune
  python3 chiptune.py theme.wav                           the govwatch theme
  python3 chiptune.py --list

Pulse waves, arpeggios, square and triangle basses and noise drums: the sound of the home
computers and consoles of the 1980s. The tunes are composed for this project (MIT, like the
rest of the repo), except the march: The Liberty Bell by John Philip Sousa, 1893, is in the
public domain, and the 8-bit arrangement is ours. Every tune loops without a gap.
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
# comp: "arp" = held 50 Hz arpeggio, "broken" = plucked chord tones, "pah" = off-beat stabs.
# drums: one bar of steps for kick, snare and hat.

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
QUALITY = {"": (0, 4, 7), "m": (0, 3, 7), "7": (0, 4, 7, 10), "5": (0, 7, 12)}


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
    bar = song["bar"]
    step = SR * 60 // song["bpm"] // song["beat"]
    parts = [(p, k) for p in song["parts"] for k in range(p.get("repeat", 1))]
    sizes = [len(p["chords"].split("|")) * bar for p, _ in parts]
    mix = [0.0] * (sum(sizes) * step)
    rng = random.Random(song["bpm"])
    snares = [noise(int(SR * 0.10), 0.20, rng, False) for _ in range(4)]
    hats = [noise(int(SR * 0.025), 0.09, rng, True) for _ in range(4)]
    t0 = 0
    for (p, again), size in zip(parts, sizes):
        chords = parse_chords(p["chords"], bar)
        at = lambda t: chords[t * 2 // bar]             # chord at a step of this part
        tr = song.get("transpose", 0)

        def play(t, length, freqs, *how):
            add(mix, (t0 + t) * step, tone(length, freqs, *how))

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
        for t, ln, n in bass:
            play(t, ln * step - 300, (hz(n),), song["bass_vol"], song["bass_duty"], 4.0 if song["bass_duty"] else 1.5)
        # chords
        comp = p.get("comp", song["comp"])
        for t in range(0, size, bar // 2):
            ch = at(t)
            if not ch:
                continue
            if comp == "arp":
                play(t, bar // 2 * step, tuple(hz(n + 12) for n in ch[:3]), 0.07, 0.125)
            elif comp == "broken":
                for k in range(0, bar // 2):
                    play(t + k, step - 60, (hz(ch[(0, 1, 2, 1)[k % 4] % len(ch)] + 12),), 0.08, 0.125, 9.0)
            elif comp == "pah":
                play(t + 2, step - 300, tuple(hz(n + 12) for n in ch[-3:]), 0.11, 0.125, 5.0)
        # lead, with an echo and a second voice on the later passes
        full = again or p.get("up")
        vol = song.get("lead_vol", 0.13)
        for t, ln, n in parse_notes(p["lead"], bar):
            if n is None:
                continue
            n += tr + p.get("up", 0)
            length = ln * step - 300
            play(t, length, (hz(n),), vol, song["duty"], 1.5, 0.006)
            if full and bar == 16:
                play(t + 3, length, (hz(n),), vol * 0.3, song["duty"], 1.5, 0.006)
            if full and p.get("harmony") and at(t):
                below = max(c + 12 * o for c in at(t) for o in range(-2, 4) if c + 12 * o <= n - 3)
                play(t, length, (hz(below),), vol * 0.5, 0.5, 1.5)
        # drums
        for line, hits in zip(p["drums"], ([kick()], snares, hats)):
            for t in range(size):
                if line[t % bar] == "x":
                    add(mix, (t0 + t) * step, hits[t % len(hits)])
        if p.get("squelch"):                            # a raspberry on the very last beat
            n = int(step * 1.6)
            add(mix, (t0 + size - 2) * step, [0.5 * a * (1 if (i * (95 - 45 * i / n) / SR) % 1 < 0.3 else -0.6)
                                              for i, a in enumerate(tone(n, (63.0, 41.0), 0.5, 0.5, 2.0))])
        t0 += size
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
