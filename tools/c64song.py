#!/usr/bin/env python3
"""Songs and sound effects in the editor's own format, and the export that turns them into what src/player.acme plays.

This is the model behind tools/lauschangriff.py and has no GUI in it.

A song is `assets/songs/<name>.song`, JSON, and everything in it that is more than a number is written the way the editor
shows it: notes by name, waveforms in words, effects as `vib 3:64`, numbers decimal.
It has instruments, patterns, tunes and three lists of programs, and is GoatTracker 2's model of a song with three
differences:

  * A program -- what a waveform and pitch, a pulse width or a filter does over time -- is a thing of its own with a name,
    not a place in a table, and jumps only inside itself.  Instruments and patterns refer to it by its number.
  * Effects have their parameter, not an index into a table of speeds.
  * A tune has six tracks, three per SID.  For one SID there are its `mono` voices: each either plays one of the
    six tracks or has an order list of its own, out of the same patterns.  So one song makes both versions.

The export, `snd/<name>.acme`, has both: with SIDS = 1 the engine gets the mono voices and only what they use.
What has to stay in reach of the main loop is the macro +song_near, which src/player.acme places; the rest is
+song_data, which can go anywhere, under the I/O area too.

Sound effects are not part of a song, because they have to be there whatever plays: `assets/sounds.effects`, exported as
`snd/effects.acme`.
Which song the game has is `snd/music.acme`, two lines that name it and the tune it starts with.
An effect is a few steps, each a waveform, a note that can slide, a pulse width and how long; it takes over a voice
and hands it back.  It names a voice for each of the two versions.

`assets/presets.song` is a song without patterns: the instruments the editor offers as presets, named `Group: name`.

  tools/c64song.py import snd/transylvanian.sng --name transylvanian   # a GoatTracker 2 song becomes a song
  tools/c64song.py export transylvanian [--use [TUNE]]                 # the song -> snd/transylvanian.acme; use it in the game
  tools/c64song.py export-effects                                      # the effects -> snd/effects.acme
  tools/c64song.py sng transylvanian -o t.sng [--sids 1|2]             # ... back to GoatTracker; 2: the second SID's voices
  tools/c64song.py sid transylvanian -o t.sid [--sids 1|2]             # a file for SID players
  tools/c64song.py wav transylvanian -o t.wav [--sids 1|2]             # ... or for everything else
  tools/c64song.py check                                               # all songs, and that snd/ holds their exports
"""
import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from c64area import ROOT, FormatError, list_names

SONG_DIR = os.path.join(ROOT, "assets", "songs")
PRESETS_PATH = os.path.join(ROOT, "assets", "presets.song")
EFFECTS_PATH = os.path.join(ROOT, "assets", "sounds.effects")
SND_DIR = os.path.join(ROOT, "snd")
MEMORY_MAP = os.path.join(ROOT, "src", "lib", "mem.acme")

FORMAT = 1
INSTRUMENTS = 63                            # a pattern's byte for one is below $40
PROGRAMS = 127
PATTERNS = 207                              # $d0 on means something else in an order list; the last is the silence
ROWS = 128
TUNES = 32
TABLE = 255                                 # rows in one of the player's tables
TRACKS, VOICES = 6, 3
TRANSPOSE = (-16, 14)
KINDS = ("wave", "pulse", "filter")

def write_file(path, text):
    """Write a text file all or not at all: whatever happens meanwhile, the old one or the new one is there."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(path + ".tmp", path)


# --- notes -------------------------------------------------------------------------------------------------------

NOTE_NAMES = ("C-", "C#", "D-", "D#", "E-", "F-", "F#", "G-", "G#", "A-", "A#", "B-")
NOTES = 96
NONE, FIRST, LAST, OFF, ON = 0, 1, 93, 97, 98           # a cell's note: 1 is C-0, 93 G#7; OFF closes the gate
ABSOLUTE = 1000                             # a wave step's note: this + number, or relative


def note_name(n):
    """0 is C-0."""
    return NOTE_NAMES[n % 12] + str(n // 12)


def parse_note(text):
    m = re.fullmatch(r"([A-Ga-g])([-#]?)([0-7])", text)
    if not m or (m[1].upper() + (m[2] or "-")) not in NOTE_NAMES:
        raise FormatError(f"{text!r} is not a note, like C-4 or F#3")
    return NOTE_NAMES.index(m[1].upper() + (m[2] or "-")) + 12 * int(m[3])


# --- numbers in words --------------------------------------------------------------------------------------------

WAVEFORM_BITS = (("tri", 0x10), ("saw", 0x20), ("pulse", 0x40), ("noise", 0x80),
                 ("gate", 0x01), ("sync", 0x02), ("ring", 0x04), ("test", 0x08))
BANDS = (("low", 1), ("band", 2), ("high", 4))
SEMITONE = 0x8000                           # a speed: this + n is a semitone / 2^n, else frequency units per frame


def number(text, lo, hi, what):
    try:
        n = int(text)
    except ValueError:
        raise FormatError(f"{what}: {text!r} is not a number") from None
    if not lo <= n <= hi:
        raise FormatError(f"{what}: {n} is not {lo} to {hi}")
    return n


def waveform_text(w):
    return "+".join(name for name, bit in WAVEFORM_BITS if w & bit) or "none"


def parse_waveform(text):
    bits = dict(WAVEFORM_BITS, none=0)
    out = 0
    for part in text.lower().split("+"):
        if part not in bits:
            raise FormatError(f"{part!r} is not one of {', '.join(bits)}")
        out |= bits[part]
    if out >= 0xe0:
        raise FormatError("the player cannot set noise, pulse and saw at once")
    return out


def voices_text(v):
    return "+".join(str(i + 1) for i in range(3) if v >> i & 1) or "-"


def parse_voices(text):
    if text == "-":
        return 0
    return sum({1 << number(p, 1, 3, "voice") - 1 for p in text.split("+")})


def speed_text(s):
    return f"st/{1 << (s & 15)}" if s >= SEMITONE else str(s)


def parse_speed(text, hi=SEMITONE - 1):
    m = re.fullmatch(r"st(?:/(\d+))?", text)
    if m:
        d = int(m[1] or 1)
        if d & (d - 1) or not 1 <= d <= 1 << 15:
            raise FormatError(f"{text}: a semitone can be divided by 1, 2, 4, 8 ...")
        return SEMITONE + d.bit_length() - 1
    return number(text, 0, hi, "speed")


def vibrato_text(v):
    return f"{v >> 8 & 127}:{speed_text(SEMITONE | v & 255) if v >= SEMITONE else v & 255}"


def parse_vibrato(text):
    a, sep, b = text.partition(":")
    if not sep:
        raise FormatError("a vibrato is how long it goes one way, and how far: 3:64 or 3:st/16")
    depth = parse_speed(b, 255)
    return (number(a, 0, 127, "vibrato") << 8 | depth & 255) | (depth & SEMITONE)


def pair(text, hi, what):
    a, sep, b = text.partition(":")
    if not sep:
        raise FormatError(f"{what} takes two numbers, like 9:6")
    return number(a, 0, hi, what), number(b, 0, hi, what)


# --- effects of a pattern row, and the wave program's `do` -------------------------------------------------------

FX = {"up": 1, "down": 2, "glide": 3, "tie": 3, "vib": 4, "ad": 5, "sr": 6, "wave": 7, "wprog": 8, "pprog": 9,
      "fprog": 10, "route": 11, "cutoff": 12, "vol": 13, "swing": 14, "tempo": 15, "mytempo": 15}
FX_HELP = (
    ("up 64", "slide the pitch up, each frame by that much; st/16 is a 16th of a semitone"),
    ("down 64", "slide the pitch down"),
    ("glide 64", "slide to this row's note, which is not struck again"),
    ("tie", "go to this row's note at once without striking it"),
    ("vib 3:64", "vibrato: frames one way, and how far each frame; 3:st/16 is the same for all notes"),
    ("ad 0:9", "attack and decay, 0-15 each"),
    ("sr 8:7", "sustain and release"),
    ("wave pulse+gate", "waveform: tri saw pulse noise, gate sync ring test"),
    ("wprog 3", "start a wave program; 0 stops"),
    ("pprog 2", "start a pulse program; 0 stops"),
    ("fprog 1", "start a filter program; 0 stops"),
    ("route 15:1+3", "filter resonance, and the voices that go through the filter; route off"),
    ("cutoff 90", "filter cutoff, 0-255"),
    ("vol 12", "master volume, 0-15"),
    ("swing 9:6", "two tempos in turn, for all tracks"),
    ("tempo 6", "frames a row, for all tracks"),
    ("mytempo 6", "frames a row, for this track"),
)
PROGRAM_FX = {8: "wave", 9: "pulse", 10: "filter"}
SPEED_FX = (1, 2, 3, 4, 14)                 # whose parameter goes through the player's table of speeds


def fx_text(fx, p):
    """The effect as the editor shows it; 0 is none."""
    if fx == 0:
        return ""
    if fx in (1, 2):
        return f"{'up' if fx == 1 else 'down'} {speed_text(p)}"
    if fx == 3:
        return f"glide {speed_text(p)}" if p else "tie"
    if fx == 4:
        return f"vib {vibrato_text(p)}"
    if fx in (5, 6):
        return f"{'ad' if fx == 5 else 'sr'} {p >> 4}:{p & 15}"
    if fx == 7:
        return f"wave {waveform_text(p)}"
    if fx in PROGRAM_FX:
        return f"{'wpf'[fx - 8]}prog {p}"
    if fx == 11:
        return f"route {p >> 4}:{voices_text(p & 7)}" if p else "route off"
    if fx == 14:
        return f"swing {p >> 8}:{p & 255}"
    if fx == 15:
        return f"{'my' if p & 128 else ''}tempo {p & 127}"
    return f"{'cutoff' if fx == 12 else 'vol'} {p}"


def parse_fx(text):
    words = text.split()
    if not words:
        return 0, 0
    name, args = words[0].lower(), words[1:]
    if name not in FX:
        raise FormatError(f"{name!r} is not an effect: {', '.join(FX)}")
    fx = FX[name]
    if name == "tie" and not args:
        return 3, 0
    if len(args) != 1:
        raise FormatError(f"{name} takes one parameter, like {next(ex for ex, _ in FX_HELP if ex.split()[0] == name)!r}")
    arg = args[0]
    if fx in (1, 2, 3):
        p = parse_speed(arg)
    elif fx == 4:
        p = parse_vibrato(arg)
    elif fx in (5, 6):
        a, b = pair(arg, 15, name)
        p = a << 4 | b
    elif fx == 7:
        p = parse_waveform(arg)
    elif fx in PROGRAM_FX:
        p = number(arg, 0, PROGRAMS, name)
    elif fx == 11:
        if arg == "off":
            return 11, 0
        res, sep, voices = arg.partition(":")
        if not sep:
            raise FormatError("route takes the resonance and the voices, like 15:1+3")
        p = number(res, 0, 15, "resonance") << 4 | parse_voices(voices)
    elif fx == 12:
        p = number(arg, 0, 255, name)
    elif fx == 13:
        p = number(arg, 0, 15, name)
    elif fx == 14:
        a, b = pair(arg, 127, name)
        if min(a, b) < 2:
            raise FormatError("a tempo is at least 2 frames")
        p = a << 8 | b
    else:
        p = number(arg, 3, 127, name) | (128 if name == "mytempo" else 0)
    return fx, p


# --- programs ----------------------------------------------------------------------------------------------------
#
# Steps are tuples:
#   wave      ("wave", waveform or None, note)   ("wait", frames, note)   ("do", fx, parameter)
#   pulse     ("set", width)                     ("slide", frames, speed)
#   filter    ("mode", bands, resonance, voices) ("cutoff", value)        ("slide", frames, speed)
# A wave step's note is None for no change, a distance to the pattern's note, or ABSOLUTE + a note.

STEP_HELP = {
    "wave": (("pulse+gate +0", "a waveform, and the pitch: +0 the note itself, +7 or -12 semitones from it"),
             ("noise+gate A-6", "... or always the same note"),
             ("= +4", "leave the waveform, change the pitch: arpeggios"),
             ("tri+gate =", "change the waveform, leave the pitch to slides and vibrato"),
             ("wait 3 +7", "let 3 frames pass, then the pitch"),
             ("do cutoff 60", "an effect, as in a pattern")),
    "pulse": (("set 2048", "pulse width, 0-4095; 2048 is a square"),
              ("slide 32 +64", "for 32 frames change it by 64 each"),
              ("to 3072 by 16", "turns into the slide that gets there")),
    "filter": (("low 15 1+2", "pass band: low band high, or several with +; resonance; voices that are filtered"),
               ("cutoff 64", "0-255"),
               ("slide 127 +1", "for 127 frames change it by 1 each"),
               ("to 200 by 2", "turns into the slide that gets there")),
}


def wave_note_text(n):
    return "=" if n is None else note_name(n - ABSOLUTE) if n >= ABSOLUTE else f"{n:+d}"


def parse_wave_note(text):
    if text == "=":
        return None
    if re.fullmatch(r"[+-]\d+", text):
        return number(text, -32, 95, "pitch")
    n = parse_note(text)
    if n == 0:
        raise FormatError("a wave program cannot set C-0")
    return n + ABSOLUTE


def step_text(kind, step):
    op, *args = step
    if op == "wave":
        return f"{'=' if args[0] is None else waveform_text(args[0])} {wave_note_text(args[1])}"
    if op == "wait":
        return f"wait {args[0]} {wave_note_text(args[1])}"
    if op == "do":
        return "do " + fx_text(*args)
    if op == "slide":
        return f"slide {args[0]} {args[1]:+d}"
    if op == "mode":
        return f"{'+'.join(n for n, b in BANDS if args[0] & b) or 'none'} {args[1]} {voices_text(args[2])}"
    return f"{op} {args[0]}"


def parse_step(kind, text, value=0):
    """A step from its text.  `value` is the pulse width or cutoff before it, for `to`."""
    w = text.split()
    if not w:
        raise FormatError("empty step")
    try:
        if kind == "wave":
            if w[0] == "do":
                fx, p = parse_fx(" ".join(w[1:]))
                if fx in (0, 8, 14, 15):        # 15 would be $ff, a jump
                    raise FormatError("a wave program cannot do that")
                return ("do", fx, p)
            if w[0] == "wait":
                _, frames, note = w if len(w) == 3 else (*w, "=")
                return ("wait", number(frames, 1, 999, "frames"), parse_wave_note(note))
            wave, note = w if len(w) == 2 else (*w, "+0")
            return ("wave", None if wave == "=" else parse_waveform(wave), parse_wave_note(note))
        lo, hi = (0, 4095) if kind == "pulse" else (0, 255)
        if w[0] == "slide":
            _, frames, speed = w
            return ("slide", number(frames, 1, 9999, "frames"), number(speed, -128, 127, "speed"))
        if w[0] == "to":
            _, target, _, speed = w
            way = number(target, lo, hi, "target") - value
            speed = number(speed.lstrip("+-"), 1, 127, "speed")
            return ("slide", max(1, round(abs(way) / speed)), speed if way >= 0 else -speed)
        if kind == "pulse" and w[0] == "set" or kind == "filter" and w[0] == "cutoff":
            _, v = w
            return (w[0], number(v, lo, hi, w[0]))
        if kind == "filter":
            bands, res, voices = w
            names = dict(BANDS, none=0)
            if set(bands.split("+")) <= set(names):
                return ("mode", sum(names[b] for b in set(bands.split("+"))), number(res, 0, 15, "resonance"),
                        parse_voices(voices))
    except ValueError:
        pass
    raise FormatError(f"{text!r} is not a step like {' or '.join(repr(t) for t, _ in STEP_HELP[kind])}")


class Program:
    def __init__(self, kind, name="", steps=(), loop=None):
        self.kind, self.name, self.steps, self.loop = kind, name, list(steps), loop

    def __eq__(self, other):
        return (self.kind, self.name, self.steps, self.loop) == (other.kind, other.name, other.steps, other.loop)

    def value_before(self, step):
        """The pulse width or cutoff when `step` starts, the first time round."""
        v = 0
        for op, *args in self.steps[:step]:
            if op in ("set", "cutoff"):
                v = args[0]
            elif op == "slide":
                v = v + args[0] * args[1] & (4095 if self.kind == "pulse" else 255)
        return v

    def curve(self, frames):
        """The pulse width or cutoff over time, for drawing."""
        out, v, i, guard = [], 0, 0, 0
        while len(out) < frames:
            if i >= len(self.steps):
                if self.loop is None or guard > len(self.steps):
                    out += [v] * (frames - len(out))
                    break
                i, guard = self.loop, guard + 1
                continue
            op, *args = self.steps[i]
            if op == "slide":
                for _ in range(args[0]):
                    v = v + args[1] & (4095 if self.kind == "pulse" else 255)
                    out.append(v)
                guard = 0
            elif op in ("set", "cutoff"):
                v = args[0]
                out.append(v)
            i += 1
        return out[:frames]

    def rows(self, speed_index, program_ptr):
        """The player's rows [left, right] and where each step starts.  The jump at the end is still a step's number."""
        rows, starts = [], []
        for op, *args in self.steps:
            starts.append(len(rows))
            if op == "slide":
                left, speed = args
                while left > 0:
                    rows.append([min(left, 127), speed & 255])
                    left -= 127
            elif op == "set":
                rows.append([0x80 | args[0] >> 8, args[0] & 255])
            elif op == "cutoff":
                rows.append([0, args[0]])
            elif op == "mode":
                rows.append([0x80 | args[0] << 3, args[1] << 4 | args[2]])
            elif op == "do":
                rows.append([0xf0 | args[0], player_param(*args, speed_index, program_ptr)])
            else:
                v, note = args
                enc = 0 if note is None else note - ABSOLUTE if note >= ABSOLUTE else 0x80 | note & 0x7f
                if op == "wave":
                    rows.append([0 if v is None else v + 0x10, enc])
                else:                       # a row waits at most 15 frames and then takes one itself
                    v += 1
                    while v > 16:
                        rows.append([15, 0])
                        v -= 16
                    rows.append([v - 1, enc])
        return rows, starts


def player_param(fx, p, speed_index, program_ptr):
    """An effect's parameter as the player wants it."""
    if fx in SPEED_FX:
        return speed_index(p)
    if fx in PROGRAM_FX:
        return program_ptr(PROGRAM_FX[fx], p)
    if fx == 15 and p & 127 >= 3:
        return p - 1
    return p


def program_text(prog):
    """A program as lines of text, the way it is edited: a step a line, and `loop:` before the one it goes back to."""
    out = []
    for n, step in enumerate(prog.steps):
        if n == prog.loop:
            out.append("loop:")
        out.append(step_text(prog.kind, step))
    return "\n".join(out)


def parse_program(kind, text):
    """(steps, loop) from the lines.  A FormatError's `line` says where it is wrong."""
    prog = Program(kind)
    for n, line in enumerate(text.splitlines()):
        line = line.split(";")[0].strip()
        if not line:
            continue
        try:
            if line.lower() == "loop:":
                if prog.loop is not None:
                    raise FormatError("there can be only one loop:")
                prog.loop = len(prog.steps)
            else:
                prog.steps.append(parse_step(kind, line, prog.value_before(len(prog.steps))))
        except FormatError as e:
            e.line = n
            raise
    if prog.loop == len(prog.steps):
        prog.loop = None
    return prog.steps, prog.loop


# --- rows that come and go ---------------------------------------------------------------------------------------

def shift_scales(scales, at, removed, added):
    """Tune.scales after rows were taken out from row `at` on and others put in there."""
    before = [c for c in scales if c[0] < at]
    inside = [c for c in scales if at <= c[0] < at + removed]
    after = [(row + added - removed, *rest) for row, *rest in scales if row >= at + removed]
    if inside and not any(row == at + added for row, *_ in after):      # the scale that held there goes on behind it
        after.insert(0, (at + added, *inside[-1][1:]))
    return before + after


def cut_track(song, track, row):
    """The entry of an order list that starts at a row; the pattern there is cut in two for it.  None past the track's end."""
    at = 0
    for n, (number, transpose) in enumerate(track.order):
        size = len(song.patterns[number].rows)
        if row == at:
            return n
        if row < at + size:
            first = len(song.patterns)
            rows, name = song.patterns[number].rows, song.patterns[number].name
            song.patterns += [Pattern(rows[:row - at], name), Pattern(rows[row - at:], name)]
            track.order[n:n + 1] = [(first, transpose), (first + 1, transpose)]
            if track.loop is not None and track.loop > n:
                track.loop += 1
            return n + 1
        at += size
    return len(track.order) if row == at else None


def _every_track(tune):
    return [t for t in [*tune.tracks, *(m for m in tune.mono if isinstance(m, Track))] if t.order]


def insert_rows(song, tune, row, rows):
    """Put empty rows before a row, in every track that gets that far."""
    empty = []
    while rows > 0:
        song.patterns.append(Pattern([REST_ROW] * min(rows, 64)))
        empty.append((len(song.patterns) - 1, 0))
        rows -= 64
    for t in _every_track(tune):
        at = cut_track(song, t, row)
        if at is not None:
            _put(t, at, empty)
    tune.scales = shift_scales(tune.scales, row, 0, sum(len(song.patterns[p].rows) for p, _ in empty))


def remove_rows(song, tune, first, end):
    """Take rows out of every track."""
    for t in _every_track(tune):
        a, b = cut_track(song, t, first), cut_track(song, t, end)
        if a is not None:
            b = len(t.order) if b is None else b
            if t.loop is not None and t.loop > a:
                t.loop = max(a, t.loop - (b - a))
            del t.order[a:b]
            if t.loop is not None:
                t.loop = min(t.loop, max(0, len(t.order) - 1))
    tune.scales = shift_scales(tune.scales, first, end - first, 0)


def repeat_rows(song, tune, first, end):
    """Play rows a second time right behind themselves, in every track, in the same scales."""
    for t in _every_track(tune):
        a, b = cut_track(song, t, first), cut_track(song, t, end)
        if a is not None and b is not None:
            _put(t, b, t.order[a:b])
    size = end - first
    old = tune.scales
    now = next((c for c in reversed(old) if c[0] <= first), None)
    inside = [(c[0] + size, *c[1:]) for c in old if first < c[0] < end]
    tune.scales = [c for c in old if c[0] < end] + ([(end, *(now[1:] if now else (0, "")))] if inside else []) + inside \
        + [(c[0] + size, *c[1:]) for c in old if c[0] >= end]


def _put(track, at, entries):
    """Insert into an order list; the track goes on looping to the same place."""
    if track.loop is not None and at <= track.loop:
        track.loop += len(entries)
    track.order[at:at] = entries


# --- arpeggios ---------------------------------------------------------------------------------------------------

CHORDS = (("Major", (0, 4, 7)), ("Minor", (0, 3, 7)), ("Fourth", (0, 5, 7)), ("Diminished", (0, 3, 6)),
          ("Augmented", (0, 4, 8)), ("Seventh", (0, 4, 7, 10)), ("Major 7", (0, 4, 7, 11)), ("Minor 7", (0, 3, 7, 10)),
          ("Fifth", (0, 7, 12)), ("Octave", (0, 12)))
ARPEGGIO_STEPS = 32

# The chords every guitarist knows, as frets from the lowest string up in standard tuning.
GUITAR = (28, 33, 38, 43, 47, 52)      # E-2 A-2 D-3 G-3 B-3 E-4, 0 is C-0
GUITAR_CHORDS = (("E", "022100"), ("A", "x02220"), ("D", "xx0232"), ("C", "x32010"), ("G", "320003"),
                 ("Em", "022000"), ("Am", "x02210"), ("Dm", "xx0231"),
                 ("E7", "020100"), ("A7", "x02020"), ("D7", "xx0212"), ("C7", "x32310"), ("G7", "320001"))
STRUM_STEPS = 12
UPSTROKE = 4                                # strings: the hand hardly reaches the low ones on its way back


def guitar_chord(frets):
    """(strings, ringing): semitones above the lowest string that is played, for a Strum and the Arpeggio behind it.

    What rings is every tone of the chord once, from the middle of the strings: few enough to blur into a chord.
    """
    played = [open_ + int(f) for open_, f in zip(GUITAR, frets) if f != "x"]
    strings = [p - played[0] for p in played]
    near = {}
    for p in strings:
        if p % 12 not in near or abs(p - 15) < abs(near[p % 12] - 15):
            near[p % 12] = p
    return strings, sorted(near.values())


class Strum:
    """A hand going over the strings once, before the arpeggio that lets them ring: the last steps of its head.

    frames: how long until the next string.  pick: the steps before, for the noise of it.
    """
    NOISE = (("wave", 0x81, ABSOLUTE + 84),)

    def __init__(self, pitches, frames=1, pick=()):
        self.pitches, self.frames, self.pick = list(pitches), frames, list(pick)

    def __eq__(self, other):
        return isinstance(other, Strum) and self.__dict__ == other.__dict__

    def steps(self, wave):
        first, *rest = self.pitches
        n = self.frames
        # the last string has to last as long as the others
        end = [] if n == 1 else [("wave", None, None)] if n == 2 else [("wait", n - 2, None)]
        return [*self.pick, ("wave", wave, first), *(("wave", None, p) if n == 1 else ("wait", n - 1, p) for p in rest), *end]

    @classmethod
    def read(cls, head, wave):
        """The strum that a head ends with, or None.  Less than two strings are none."""
        for at in range(len(head) - 1):
            body = [("wave", None, s[2]) if n and s[:2] == ("wave", wave) else s for n, s in enumerate(head[at:])]
            pitches = [s[-1] for s in body if s[-1] is not None]
            if body[0][:2] != ("wave", wave) or len(pitches) < 2 or max(pitches) >= ABSOLUTE:
                continue
            strum = cls(pitches, body[1][1] + 1 if body[1][0] == "wait" else 1, head[:at])
            if strum.steps(wave)[at:] == body:
                return strum
        return None


class Arpeggio:
    """What the arpeggio editor edits: pitches relative to the note, each for `frames` frames, over and over or once.

    head: the wave program's steps before it, such as the noise a note starts with.  wave: its waveform.
    """

    def __init__(self, pitches=(0,), frames=1, repeat=True, wave=0x41, head=()):
        self.pitches, self.frames, self.repeat = list(pitches), frames, repeat
        self.wave, self.head = wave, list(head)

    def __eq__(self, other):
        return isinstance(other, Arpeggio) and self.__dict__ == other.__dict__

    def steps(self):
        """(steps, loop) of the wave program.

        The first pitch comes with the waveform, and the loop starts behind it and ends with it.  That way a step is one
        row of the player's table, whatever its speed.
        """
        def step(pitch):
            return ("wave", None, pitch) if self.frames == 1 else ("wait", self.frames - 1, pitch)
        first, *rest = self.pitches
        steps = [*self.head, ("wave", self.wave, first)]
        if not rest:
            return steps, None
        loop = len(steps) if self.repeat else None
        return steps + [step(p) for p in rest + [first] * self.repeat], loop

    def strum(self):
        return Strum.read(self.head, self.wave)

    def upstroke(self):
        """The same chord as the hand comes back: only the high strings, from the highest down, without the pick."""
        strum = self.strum()
        high = sorted(strum.pitches, reverse=True)[:UPSTROKE]
        return Arpeggio(self.pitches, self.frames, self.repeat, self.wave, Strum(high, strum.frames).steps(self.wave))

    @classmethod
    def read(cls, steps, loop):
        """The arpeggio a wave program ends with, or None if it ends with something else."""
        def pitch(step):
            return step[-1] if step[0] in ("wave", "wait") and step[-1] is not None and step[-1] < ABSOLUTE else None

        def even(body, wave):
            """Frames a step, if all of these take the same and only change the pitch."""
            if any(pitch(s) is None for s in body):
                return None
            if all(s[0] == "wave" and s[1] in (None, wave) for s in body):
                return 1
            if all(s[0] == "wait" and s[1] == body[0][1] for s in body):
                return body[0][1] + 1
            return None

        if loop is None:                    # from the last waveform on
            at = next((n for n in range(len(steps) - 1, -1, -1) if steps[n][0] == "wave" and steps[n][1] is not None), None)
            if at is None or pitch(steps[at]) is None:
                return None
            body = steps[at + 1:]
            frames = even(body, None) if body else 1
            return frames and cls([pitch(s) for s in steps[at:]], frames, bool(not body), steps[at][1], steps[:at])

        head, body = steps[:loop], steps[loop:]
        if head and head[-1][0] == "wave" and head[-1][1] is not None and pitch(head[-1]) is not None \
                and pitch(head[-1]) == pitch(body[-1]):
            frames = even(body, head[-1][1])
            if frames:
                return cls([pitch(s) for s in [head[-1], *body[:-1]]], frames, True, head[-1][1], head[:-1])
        if body[0][0] != "wave" or body[0][1] is None or pitch(body[0]) is None:
            return None
        wave = body[0][1]
        if even(body, wave) == 1:           # the loop has the first pitch too
            return cls([pitch(s) for s in body], 1, True, wave, head)
        waits = body[1::2]                  # a pitch and a wait in turn
        if len(body) % 2 == 0 and even(body[::2], wave) == 1 and all(s == ("wait", waits[0][1], None) for s in waits):
            return cls([pitch(s) for s in body[::2]], waits[0][1] + 2, True, wave, head)
        return None


# --- the song ----------------------------------------------------------------------------------------------------

def clone(o):
    """A copy of a song, or anything in one, for undo; rows and steps are tuples and are shared."""
    if isinstance(o, list):
        return [clone(x) for x in o]
    if isinstance(o, dict):
        return {k: clone(v) for k, v in o.items()}
    if hasattr(o, "__dict__"):
        new = object.__new__(type(o))
        new.__dict__ = {k: clone(v) for k, v in o.__dict__.items()}
        return new
    return o


RESTARTS = ("hard", "soft", "legato")
FIRST_WAVES = {"keep": 0, "close": 0xfe, "open": 0xff}


class Instrument:
    """ad, sr: as the SID has them.  wave, pulse, filter: program numbers, 0 for none."""

    def __init__(self, name=""):
        self.name = name
        self.ad, self.sr = 0x09, 0x00
        self.wave = self.pulse = self.filter = 0
        self.vibrato, self.vibrato_delay = 0, 0     # 0: none
        self.gate_timer = 2                 # ticks before the next note that this one's gate closes
        self.restart = "hard"               # soft: no hard restart; legato: not even the gate closes
        self.first_wave = 0x09              # for the one frame before the wave program starts

    FIELDS = ("name", "ad", "sr", "wave", "pulse", "filter", "vibrato", "vibrato_delay", "gate_timer", "restart",
              "first_wave")

    def __eq__(self, other):
        return all(getattr(self, f) == getattr(other, f) for f in self.FIELDS)


REST_ROW = (NONE, 0, 0, 0)                  # note, instrument, effect, parameter


class Pattern:
    def __init__(self, rows=None, name=""):
        self.rows, self.name = list(rows or [REST_ROW] * 32), name


class Track:
    """An order list: (pattern, transposition) per entry, and the entry it goes back to, None to stop."""

    def __init__(self, order=(), loop=0, tab=("", "", 0)):
        self.order, self.loop = list(order), loop
        self.tab = tab                      # how the tablature shows it: tuning, fingering, position; see songscore.py


class Tune:
    def __init__(self, name="main", tempo=6):
        self.name, self.tempo = name, tempo
        self.tracks = [Track() for _ in range(TRACKS)]
        self.mono = [0, 1, 2]               # a track's number, or a Track
        self.scales = []                    # for editing: (row it starts at, root, name out of songscore.SCALES or "")

    def voices(self, sids):
        """The tracks that play: all six, or the three for a single SID."""
        return self.tracks if sids == 2 else [self.tracks[m] if isinstance(m, int) else m for m in self.mono]


def _row_text(row):
    note, instr, fx, p = row
    name = {NONE: "...", OFF: "off", ON: "on"}.get(note) or note_name(note - 1)
    return f"{name} {instr or '.'} {fx_text(fx, p)}".rstrip(" .")


def _parse_row(text):
    w = text.split(None, 2) + ["", "", ""]
    note = {"": NONE, "...": NONE, "off": OFF, "on": ON}.get(w[0])
    if note is None:
        note = parse_note(w[0]) + 1
        if note > LAST:
            raise FormatError(f"{w[0]} is above G#7, the highest note of a pattern")
    return (note, 0 if w[1] in ("", ".") else number(w[1], 1, INSTRUMENTS, "instrument"), *parse_fx(w[2]))


def _track_json(t):
    out = {"order": " ".join(f"{p}{tr:+d}" if tr else str(p) for p, tr in t.order), "loop": t.loop}
    if t.tab != ("", "", 0):
        out["tab"] = dict(zip(("tuning", "fingering", "position"), t.tab))
    return out


def _parse_track(d):
    order = []
    for word in d["order"].split():
        m = re.fullmatch(r"(\d+)([+-]\d+)?", word)
        if not m:
            raise FormatError(f"{word!r} is not a pattern with a transposition, like 7 or 7+12")
        order.append((int(m[1]), number(m[2] or "0", *TRANSPOSE, "transposition")))
    loop = d["loop"]
    if loop is not None and (type(loop) is not int or not 0 <= loop < max(1, len(order))):
        raise FormatError(f"a track of {len(order)} entries cannot loop to {loop!r}")
    tab = d.get("tab", {})
    return Track(order, loop, (str(tab.get("tuning", "")), str(tab.get("fingering", "")),
                               number(tab.get("position", 0), 0, 9, "position")))


class Song:
    def __init__(self, name):
        self.name = name                    # of the file
        self.title = self.author = self.released = ""
        self.sids = 1                       # what it is written for; 2 has all six tracks
        self.chip = 6581
        self.instruments = []               # number - 1
        self.programs = {k: [] for k in KINDS}      # number - 1
        self.patterns = []
        self.tunes = [Tune()]

    @property
    def path(self):
        return os.path.join(SONG_DIR, self.name + ".song")

    @classmethod
    def blank(cls, name, sids=2):
        """Something to start from: one instrument, and a pattern for every track."""
        s = cls(name)
        s.sids = sids
        s.programs["wave"].append(Program("wave", "pulse", [("wave", 0x41, 0)]))
        s.programs["pulse"].append(Program("pulse", "slow sweep",
                                           [("set", 1024), ("slide", 128, 16), ("slide", 128, -16)], 1))
        i = Instrument("lead")
        i.ad, i.sr, i.wave, i.pulse = 0x09, 0xa9, 1, 1
        s.instruments.append(i)
        for t in s.tunes[0].tracks[:3 * sids]:
            t.order.append((len(s.patterns), 0))
            s.patterns.append(Pattern())
        return s

    # --- files ---------------------------------------------------------------------------------------------

    def dumps(self):
        def program(p):
            return {"name": p.name, "steps": [step_text(p.kind, s) for s in p.steps], "loop": p.loop}

        def instrument(i):
            return {"name": i.name, "ad": f"{i.ad >> 4}:{i.ad & 15}", "sr": f"{i.sr >> 4}:{i.sr & 15}",
                    "wave": i.wave, "pulse": i.pulse, "filter": i.filter,
                    "vibrato": vibrato_text(i.vibrato) if i.vibrato else "", "vibrato_delay": i.vibrato_delay,
                    "gate_timer": i.gate_timer, "restart": i.restart,
                    "first_wave": {v: k for k, v in FIRST_WAVES.items()}.get(i.first_wave)
                    or waveform_text(i.first_wave)}
        doc = {"format": FORMAT, "title": self.title, "author": self.author, "released": self.released,
               "sids": self.sids, "chip": self.chip,
               "instruments": [instrument(i) for i in self.instruments],
               **{k + "_programs": [program(p) for p in self.programs[k]] for k in KINDS},
               "tunes": [{"name": t.name, "tempo": t.tempo,
                          **({"scales": [f"{row} {NOTE_NAMES[root].rstrip('-')} {name}".strip() for row, root, name in t.scales]}
                             if t.scales else {}),
                          "tracks": [_track_json(x) for x in t.tracks],
                          "mono": [m + 1 if isinstance(m, int) else _track_json(m) for m in t.mono]}
                         for t in self.tunes],
               "patterns": [{"name": p.name, "rows": [_row_text(r) for r in p.rows]} for p in self.patterns]}
        return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"

    def save(self):
        write_file(self.path, self.dumps())

    @classmethod
    def load(cls, name):
        s = cls(name)
        with open(s.path, encoding="utf-8") as f:
            return cls.loads(name, f.read())

    @classmethod
    def loads(cls, name, text):
        s = cls(name)
        where = "the file"
        try:
            d = json.loads(text)
            if d["format"] != FORMAT:
                raise FormatError(f"format {d['format']}, this tool reads {FORMAT}")
            s.title, s.author, s.released = d["title"], d["author"], d["released"]
            s.sids, s.chip = d["sids"], d["chip"]
            if s.sids not in (1, 2) or s.chip not in (6581, 8580):
                raise FormatError("sids must be 1 or 2, chip 6581 or 8580")
            for k in KINDS:
                for n, p in enumerate(d[k + "_programs"], 1):
                    where = f"{k} program {n}"
                    prog = Program(k, p["name"], [parse_step(k, t) for t in p["steps"]], p["loop"])
                    if prog.loop is not None and (type(prog.loop) is not int or not 0 <= prog.loop < len(prog.steps)):
                        raise FormatError(f"cannot loop to step {prog.loop!r}")
                    s.programs[k].append(prog)
            for n, i in enumerate(d["instruments"], 1):
                where = f"instrument {n}"
                o = Instrument(i["name"])
                for f in ("ad", "sr"):
                    a, b = pair(i[f], 15, f)
                    setattr(o, f, a << 4 | b)
                for k in KINDS:
                    setattr(o, k, number(i[k], 0, len(s.programs[k]), k + " program"))
                o.vibrato = parse_vibrato(i["vibrato"]) if i["vibrato"] else 0
                o.vibrato_delay = number(i["vibrato_delay"], 0, 254, "vibrato_delay")
                o.gate_timer = number(i["gate_timer"], 1, 63, "gate_timer")
                o.restart = i["restart"]
                if o.restart not in RESTARTS:
                    raise FormatError(f"restart is {o.restart!r}, not one of {', '.join(RESTARTS)}")
                fw = i["first_wave"]
                o.first_wave = FIRST_WAVES[fw] if fw in FIRST_WAVES else parse_waveform(fw)
                s.instruments.append(o)
            for n, p in enumerate(d["patterns"]):
                where = f"pattern {n}"
                rows = []
                for r, t in enumerate(p["rows"]):
                    where = f"pattern {n}, row {r}"
                    rows.append(_parse_row(t))
                s.patterns.append(Pattern(rows, p["name"]))
            s.tunes = []
            for n, t in enumerate(d["tunes"]):
                where = f"tune {n}"
                tune = Tune(t["name"], number(t["tempo"], 3, 127, "tempo"))
                tune.tracks = [_parse_track(x) for x in t["tracks"]]
                tune.mono = [number(m, 1, TRACKS, "track") - 1 if isinstance(m, int) else _parse_track(m)
                             for m in t["mono"]]
                for text in t.get("scales", []):
                    row, root, *name = text.split(None, 2)
                    tune.scales.append((number(row, 0, 1 << 20, "row"), parse_note(root + "0"), name[0] if name else ""))
                tune.scales.sort()
                if len(tune.tracks) != TRACKS or len(tune.mono) != VOICES:
                    raise FormatError(f"a tune has {TRACKS} tracks and {VOICES} mono voices")
                s.tunes.append(tune)
        except FormatError as e:
            raise FormatError(f"{s.path}: {where}: {e}") from None
        except (KeyError, TypeError, AttributeError, ValueError) as e:
            raise FormatError(f"{s.path}: {where} is malformed: {type(e).__name__} {e}") from None
        errors = [t for bad, t in s.problems() if bad]
        if errors:
            raise FormatError(f"{s.path}: {errors[0]}")
        return s

    # --- queries -------------------------------------------------------------------------------------------

    def problems(self):
        """[(True for an error, text)]: what keeps the song from being exported, and what is probably a mistake."""
        out = []

        def error(t): out.append((True, t))
        def warn(t): out.append((False, t))
        if not self.tunes or len(self.tunes) > TUNES:
            error(f"a song has 1 to {TUNES} tunes")
        for n, have, most in (("instruments", self.instruments, INSTRUMENTS), ("patterns", self.patterns, PATTERNS),
                              *((k + " programs", self.programs[k], PROGRAMS) for k in KINDS)):
            if len(have) > most:
                error(f"{len(have)} {n}, there can be {most}")
        for n, p in enumerate(self.patterns):
            if not 1 <= len(p.rows) <= ROWS:
                error(f"pattern {n} has {len(p.rows)} rows, not 1 to {ROWS}")
            for r, (note, instr, fx, param) in enumerate(p.rows):
                if instr > len(self.instruments):
                    error(f"pattern {n}, row {r}: there is no instrument {instr}")
                if fx in PROGRAM_FX and param > len(self.programs[PROGRAM_FX[fx]]):
                    error(f"pattern {n}, row {r}: there is no {PROGRAM_FX[fx]} program {param}")
        for k in KINDS:
            for n, p in enumerate(self.programs[k], 1):
                for st in p.steps:
                    if st[0] == "do" and st[1] in PROGRAM_FX and st[2] > len(self.programs[PROGRAM_FX[st[1]]]):
                        error(f"wave program {n}: there is no {PROGRAM_FX[st[1]]} program {st[2]}")
        for t in self.tunes:
            for sids in (1, 2):
                for v, track in enumerate(t.voices(sids), 1):
                    high = low = None
                    for p, tr in track.order:
                        if not 0 <= p < len(self.patterns):
                            error(f"tune {t.name!r} plays pattern {p}, which there is not")
                            continue
                        notes = [r[0] - 1 + tr for r in self.patterns[p].rows if FIRST <= r[0] <= LAST]
                        if notes and max(notes) >= NOTES:
                            high = p
                        if notes and min(notes) < 0:
                            low = p
                    for p, what in ((high, "above B-7"), (low, "below C-0")):
                        if p is not None and sids == 2:
                            warn(f"tune {t.name!r}, track {v}: pattern {p} is transposed {what}")

            # what a voice says for all of them must not be lost with it
            mono = {p for track in t.voices(1) for p, _ in track.order if p < len(self.patterns)}
            for p in sorted({p for track in t.tracks for p, _ in track.order if p < len(self.patterns)} - mono):
                lost = {"tempo" if r[2] == 15 else "swing" if r[2] == 14 else "vol" for r in self.patterns[p].rows
                        if r[2] in (13, 14) or r[2] == 15 and r[3] < 128}
                if lost:
                    warn(f"tune {t.name!r}: the version for one SID does not play pattern {p} and misses its "
                         f"{' and '.join(sorted(lost))}")
        return list(dict.fromkeys(out))

    def pattern_uses(self, number):
        """How often a pattern is in the order lists."""
        return sum(p == number for t in self.tunes for track in [*t.tracks, *(m for m in t.mono if isinstance(m, Track))]
                   for p, _ in track.order)

    def program_users(self, kind, number):
        """Names of the instruments and patterns that use a program."""
        fx = {v: k for k, v in PROGRAM_FX.items()}[kind]
        return ([i.name or f"instrument {n}" for n, i in enumerate(self.instruments, 1) if getattr(i, kind) == number]
                + [f"pattern {n}" for n, p in enumerate(self.patterns) if any(r[2:] == (fx, number) for r in p.rows)]
                + [f"wave program {n}" for n, p in enumerate(self.programs["wave"], 1) if ("do", fx, number) in p.steps])


def load_presets():
    with open(PRESETS_PATH, encoding="utf-8") as f:
        return Song.loads("presets", f.read())


def save_preset(song, number, group, name):
    """Keep instrument `number` of a song as a preset.  One of the same name is replaced.  Its filter is set up for voice 1."""
    presets = load_presets()
    full = f"{group}: {name}"
    presets.instruments = [i for i in presets.instruments if i.name != full]
    take_instrument(presets, song, number - 1, voice=0)
    new = presets.instruments.pop()
    new.name = full
    # behind the others of its group
    at = max((n + 1 for n, i in enumerate(presets.instruments) if i.name.startswith(group + ": ")),
             default=len(presets.instruments))
    presets.instruments.insert(at, new)
    write_presets(presets)


def remove_preset(full):
    presets = load_presets()
    presets.instruments = [i for i in presets.instruments if i.name != full]
    write_presets(presets)


def write_presets(presets):
    """Save them without the programs that no preset uses any more."""
    old, presets.programs = presets.programs, {k: [] for k in KINDS}
    source = clone(presets)
    source.programs, presets.instruments = old, []
    for n, i in enumerate(source.instruments):
        take_instrument(presets, source, n)
    if len(presets.instruments) > INSTRUMENTS:
        raise FormatError(f"there is room for {INSTRUMENTS} presets: remove one first")
    text = presets.dumps()
    Song.loads("presets", text)             # never write what cannot be read
    write_file(PRESETS_PATH, text)


def take_instrument(song, other, n, voice=None):
    """Copy instrument n (from 0) of another song, with its programs, to the end of this song's.

    voice: 0-2, route its filter programs to that voice; the name loses its group.  For presets, which can be for any.
    """
    i = clone(other.instruments[n])
    maps = {k: {0: 0} for k in KINDS}

    def program(kind, number):
        if number not in maps[kind]:
            p = clone(other.programs[kind][number - 1])
            song.programs[kind].append(p)
            maps[kind][number] = len(song.programs[kind])
            p.steps = [("do", s[1], program(PROGRAM_FX[s[1]], s[2])) if s[0] == "do" and s[1] in PROGRAM_FX else
                       (*s[:3], 1 << voice) if s[0] == "mode" and voice is not None else s for s in p.steps]
        return maps[kind][number]
    for k in KINDS:
        setattr(i, k, program(k, getattr(i, k)))
    if voice is not None:
        i.name = i.name.split(": ", 1)[-1]
    song.instruments.append(i)


# --- what the player reads ---------------------------------------------------------------------------------------

SILENCE = bytes([0x40, 0xbe, 0xe1, 0x00])   # no effect, gate closed, 31 rests


class Encoded:
    """A song for one or two SIDs in the player's format, before it has addresses.

    `tables` are byte columns by their label in src/player.acme; an order list or a pattern is only its bytes.
    offsets[p][r] is where row r of pattern p starts, 0 past the last.  positions[tune][voice][entry] is the player's
    (order position, repeats) while it plays that entry.  pointers[kind][program][step] is the row of a program's step.
    """

    def __init__(self, song, sids, live=False):
        """live: number everything as the song does and pack no rests, so that edits can go to a player that runs."""
        self.sids, self.live = sids, live
        self.tables = {}
        self.patterns, self.offsets, self.orders = [], [], []
        self.tune_orders, self.positions = [], []
        self.pointers = {k: {} for k in KINDS}
        errors = [t for bad, t in song.problems() if bad]
        if errors:
            raise FormatError(errors[0])
        self._collect(song)
        self._programs(song)
        self._instruments(song)
        self._patterns(song)
        self._orders(song)
        speeds = [(s >> 8 if s < SEMITONE or s >> 8 > 0x80 else 0x80, s & 255) for s in self.speeds]
        if len(speeds) > TABLE + 1:
            raise FormatError(f"{len(speeds)} different speeds, there can be {TABLE}")
        self.tables["speed_left"] = bytes(a for a, _ in speeds)
        self.tables["speed_right"] = bytes(b for _, b in speeds)

    def _speed(self, s):
        if s not in self.speeds:
            self.speeds[s] = len(self.speeds)
        return self.speeds[s]

    def _collect(self, song):
        """What is used: in live mode everything.  Maps from the song's numbers to the player's."""
        self.speeds = {0: 0}
        if self.live:
            self.pattern_map = {n: n for n in range(len(song.patterns))}
            self.instr_map = {n: n for n in range(1, len(song.instruments) + 1)}
            self.used = {k: list(range(1, len(song.programs[k]) + 1)) for k in KINDS}
            return
        patterns = sorted({p for t in song.tunes for track in t.voices(self.sids) for p, _ in track.order})
        # the player starts with its instrument 1, so the song's stays that
        instr = sorted({1} | {r[1] for p in patterns for r in song.patterns[p].rows if r[1]})
        used = {k: set() for k in KINDS}
        for p in patterns:
            for _, _, fx, param in song.patterns[p].rows:
                if fx in PROGRAM_FX:
                    used[PROGRAM_FX[fx]].add(param)
        for i in instr:
            if i <= len(song.instruments):
                for k in KINDS:
                    used[k].add(getattr(song.instruments[i - 1], k))
        for n in used["wave"] - {0}:
            for op, *args in song.programs["wave"][n - 1].steps:
                if op == "do" and args[0] in PROGRAM_FX:
                    used[PROGRAM_FX[args[0]]].add(args[1])
        self.pattern_map = {p: n for n, p in enumerate(patterns)}
        self.instr_map = {i: n for n, i in enumerate(instr, 1)}
        self.used = {k: sorted(used[k] - {0}) for k in KINDS}

    def _program(self, kind, number):
        steps = self.pointers[kind].get(number)
        return steps[0] if steps else 0

    def _programs(self, song):
        names = {"wave": ("wave_left", "wave_right"), "pulse": ("pulse_left", "pulse_right"),
                 "filter": ("filter_left", "filter_right")}
        for kind in ("filter", "pulse", "wave"):        # wave programs refer to the others
            table, seen = [], {}
            for number in self.used[kind]:
                prog = song.programs[kind][number - 1]
                rows, starts = prog.rows(self._speed, self._program)
                if not rows:
                    continue
                key = (tuple(map(tuple, rows)), prog.loop if prog.loop is None else starts[prog.loop])
                if key not in seen or self.live:
                    seen[key] = len(table) + 1
                    table += rows + [[0xff, 0 if prog.loop is None else len(table) + 1 + starts[prog.loop]]]
                self.pointers[kind][number] = [seen[key] + s for s in starts]
            if len(table) > TABLE:
                raise FormatError(f"the {kind} programs take {len(table)} rows together, there can be {TABLE}")
            for name, col in zip(names[kind], (0, 1)):
                self.tables[name] = bytes(r[col] for r in table)

    def _instruments(self, song):
        instr = [song.instruments[i - 1] if i <= len(song.instruments) else Instrument()
                 for i in self.instr_map] or [Instrument()]
        self.tables.update(
            ins_ad=bytes(i.ad for i in instr), ins_sr=bytes(i.sr for i in instr),
            **{"ins_" + k: bytes(self._program(k, getattr(i, k)) for i in instr) for k in KINDS},
            ins_vibrato=bytes(self._speed(i.vibrato) for i in instr),
            ins_vibrato_delay=bytes(i.vibrato_delay for i in instr),
            ins_gate=bytes(i.gate_timer | {"hard": 0, "soft": 0x80, "legato": 0x40}[i.restart] for i in instr),
            ins_first_wave=bytes(i.first_wave for i in instr))

    def _patterns(self, song):
        for number in self.pattern_map:
            rows = []
            instr, last = 0, None
            for note, i, fx, p in song.patterns[number].rows:
                b = bytearray()
                if i and i != instr:
                    b.append(self.instr_map[i])
                    instr = i
                byte = {NONE: 0xbd, OFF: 0xbe, ON: 0xbf}.get(note, 0x60 + note - 1)
                if (fx, p) != last:         # the player repeats an effect until there is another, or none
                    last = fx, p
                    b.append((0x50 if note == NONE else 0x40) + fx)
                    if fx:
                        b.append(player_param(fx, p, self._speed, self._program))
                    if note != NONE:
                        b.append(byte)
                else:
                    b.append(byte)
                rows.append(bytes(b))
            out, offsets, r = bytearray(), [], 0
            while r < len(rows):
                n = 1
                # never the first row: the player takes position 0 for the start of the next pattern
                while not self.live and r and rows[r] == b"\xbd" and r + n < len(rows) and rows[r + n] == b"\xbd" \
                        and n < 64:
                    n += 1
                offsets += [len(out)] * n
                out += bytes([0x100 - n]) if n > 1 else rows[r]
                r += n
            if len(out) > 256:
                raise FormatError(f"pattern {number} takes {len(out)} bytes, there can be 256: split it in two")
            if len(out) < 256:
                out.append(0)
            self.patterns.append(bytes(out))
            self.offsets.append(offsets + [0])
        self.silence = len(self.patterns)
        self.patterns.append(SILENCE)
        self.offsets.append([0] * 33)
        self.tune_tempo = bytes(t.tempo - 1 for t in song.tunes)

    def _orders(self, song):
        for t in song.tunes:
            ids, positions = [], []
            for v, track in enumerate(t.voices(self.sids), 1):
                data, where = self._order(track)
                if len(data) > 256:
                    raise FormatError(f"track {v} of tune {t.name!r} takes {len(data)} bytes, there can be 256")
                if data not in self.orders:
                    self.orders.append(data)
                ids.append(self.orders.index(data))
                positions.append(where)
            self.tune_orders.append(ids)
            self.positions.append(positions)

    def _order(self, track):
        if not track.order:
            return bytes([self.silence, 0xff, 0]), []
        out, where = bytearray(), []
        now = 0                             # the player's transposition
        loop_at = None
        i = 0
        while i < len(track.order):
            p, tr = track.order[i]
            if i == track.loop:
                loop_at = len(out)
            if tr != now or i == track.loop and track.order[-1][1] != tr:
                out.append(0xf0 + tr)
                now = tr
            out.append(self.pattern_map[p])
            where.append((len(out), 0))
            n = 1                           # equal entries become repeats, but the loop needs its own entry to go to
            while i + n < len(track.order) and track.order[i + n] == (p, tr) and i + n != track.loop and n < 16:
                n += 1
            if n > 1:
                at = len(out)
                out.append(0xd0 + n - 1)
                where += [(at, k) for k in range(1, n - 1)] + [(at + 1, 0)]
            i += n
        if track.loop is None:
            loop_at = len(out)
            out.append(self.silence)
        return bytes(out) + bytes([0xff, loop_at]), where

    # --- as source ---------------------------------------------------------------------------------------------

    def near(self):
        """[(label, [items])], a source line each; an item is a number, or the text of an expression."""
        ids = [i for t in self.tune_orders for i in t]
        return [("tune_tempo", list(self.tune_tempo)),
                ("tune_orders_lo", [f"<song_order_{i}" for i in ids]),
                ("tune_orders_hi", [f">song_order_{i}" for i in ids])]

    def data(self):
        out = [(k, list(v)) for k, v in self.tables.items()]
        n = len(self.patterns)
        out += [("pattern_lo", [f"<song_pattern_{i}" for i in range(n)]),
                ("pattern_hi", [f">song_pattern_{i}" for i in range(n)])]
        out += [(f"song_order_{i}", list(o)) for i, o in enumerate(self.orders)]
        return out + [(f"song_pattern_{i}", list(p)) for i, p in enumerate(self.patterns)]

    def size(self):
        return sum(len(items) for _, items in self.near() + self.data())

    def data_size(self):
        """Without what stays with the player."""
        return sum(len(items) for _, items in self.data())


def _constant(name):
    return re.sub(r"[^A-Z0-9]", "_", name.upper())


def _unique(names, what):
    consts = [_constant(n) for n in names]
    for c in consts:
        if consts.count(c) > 1:
            raise FormatError(f"two {what} are called {c} in the source, rename one")
    return consts


def _acme(blocks):
    lines = []
    for label, items in blocks:
        lines.append(label)
        for i in range(0, len(items), 24):
            lines.append("    !by " + ", ".join(x if isinstance(x, str) else f"${x:02x}" for x in items[i:i + 24]))
    return "\n".join(lines) + "\n"


def song_acme(song):
    """The text of snd/<name>.acme."""
    out = [f"; Generated from assets/songs/{song.name}.song: edit the song in tools/lauschangriff.py and export it.\n"]
    for n, c in enumerate(_unique([t.name for t in song.tunes], "tunes")):
        out.append(f"TUNE_{c} = {n}\n")
    for sids in (1, 2):
        e = Encoded(song, sids)
        out.append(f"\n{'!if SIDS = 1 {' if sids == 1 else '} else {'}\n"
                   f"; {len(e.patterns) - 1} patterns, {e.size()} bytes\n"
                   f"!macro song_near {{\n{_acme(e.near())}}}\n\n!macro song_data {{\n{_acme(e.data())}}}\n")
    return "".join(out) + "}\n"


# --- sound effects -----------------------------------------------------------------------------------------------

class Effect:
    """steps: (frames, waveform, note, slide a frame, pulse width)."""

    def __init__(self, name):
        self.name, self.priority = name, 5
        self.voice, self.mono = 3, 3        # 1-6 with two SIDs, 1-3 with one
        self.ad, self.sr = 0x00, 0xa4
        self.steps = [(6, 0x41, 48, 0, 2048)]

    FIELDS = ("name", "priority", "voice", "mono", "ad", "sr", "steps")

    def __eq__(self, other):
        return all(getattr(self, f) == getattr(other, f) for f in self.FIELDS)

    def encode(self):
        out = bytearray([self.ad, self.sr])
        for frames, wave, note, slide, pulse in self.steps:
            out += bytes([frames, wave, pulse >> 8 | pulse & 0xf0, slide & 255, slide >> 8 & 255, note])
        return bytes(out) + b"\0"


SFX_STEPS = 42                              # what a byte can index
EFFECT_HELP = (("3 noise+gate C-6 +1400", "frames, waveform, note, and how much its frequency changes each frame"),
               ("9 pulse+gate C-6 -900 1024", "... and the pulse width, which is 2048 without one"))


def effect_step_text(step):
    frames, wave, note, slide, pulse = step
    return f"{frames} {waveform_text(wave)} {note_name(note)} {slide:+d}" + (f" {pulse}" if wave & 0x40 else "")


def parse_effect_step(text):
    w = text.split()
    if not 3 <= len(w) <= 5:
        raise FormatError(f"{text!r} is not a step like {EFFECT_HELP[0][0]!r}")
    frames, wave, note, slide, pulse = w + ["0", "2048"][len(w) - 3:] if len(w) < 5 else w
    return (number(frames, 1, 255, "frames"), parse_waveform(wave), parse_note(note),
            number(slide, -32768, 32767, "slide"), number(pulse, 0, 4095, "pulse width"))


class Effects:
    """All of the game's sound effects.  The player's number for one is its place by priority, the lowest is 1."""
    path = EFFECTS_PATH

    def __init__(self):
        self.effects = []

    def dumps(self):
        doc = {"format": FORMAT, "effects": [
            {"name": e.name, "priority": e.priority, "voice": e.voice, "mono_voice": e.mono,
             "ad": f"{e.ad >> 4}:{e.ad & 15}", "sr": f"{e.sr >> 4}:{e.sr & 15}",
             "steps": [effect_step_text(s) for s in e.steps]}
            for e in self.effects]}
        return json.dumps(doc, indent=1, ensure_ascii=False) + "\n"

    def save(self):
        write_file(self.path, self.dumps())

    @classmethod
    def load(cls):
        if not os.path.exists(cls.path):
            return cls()
        with open(cls.path, encoding="utf-8") as f:
            return cls.loads(f.read())

    @classmethod
    def loads(cls, text):
        self = cls()
        where = "the file"
        try:
            d = json.loads(text)
            if d["format"] != FORMAT:
                raise FormatError(f"format {d['format']}, this tool reads {FORMAT}")
            for x in d["effects"]:
                where = f"effect {x['name']!r}"
                e = Effect(x["name"])
                e.priority = number(x["priority"], 1, 9, "priority")
                e.voice, e.mono = number(x["voice"], 1, 6, "voice"), number(x["mono_voice"], 1, 3, "mono_voice")
                for f in ("ad", "sr"):
                    a, b = pair(x[f], 15, f)
                    setattr(e, f, a << 4 | b)
                e.steps = []
                e.steps = [parse_effect_step(text) for text in x["steps"]]
                self.effects.append(e)
            self.encode(1)
        except FormatError as e:
            raise FormatError(f"{cls.path}: {where}: {e}") from None
        except (KeyError, TypeError, ValueError) as e:
            raise FormatError(f"{cls.path}: {where} is malformed: {type(e).__name__} {e}") from None
        return self

    def ordered(self):
        return sorted(self.effects, key=lambda e: e.priority)

    def number(self, effect):
        return next(n for n, e in enumerate(self.ordered(), 1) if e is effect)

    def encode(self, sids):
        """The channel of each effect, and its data."""
        for e in self.effects:
            if not 1 <= len(e.steps) <= SFX_STEPS:
                raise FormatError(f"effect {e.name!r} has {len(e.steps)} steps, not 1 to {SFX_STEPS}")
        voices = [e.voice if sids == 2 else e.mono for e in self.ordered()]
        return bytes((v - 1) // 3 * 25 + (v - 1) % 3 * 7 for v in voices), [e.encode() for e in self.ordered()]

    def data_size(self):
        return sum(len(d) + 2 for d in self.encode(1)[1])

    def acme(self):
        """The text of snd/effects.acme."""
        out = ["; Generated from assets/sounds.effects: edit them in tools/lauschangriff.py and export.\n"
               "; For PLAYER+6.  The higher number wins when two effects want the same voice.\n"]
        for n, c in enumerate(_unique([e.name for e in self.ordered()], "effects"), 1):
            out.append(f"SFX_{c} = {n}\n")
        out.append("\n!macro effects_near {\neffect_channel\n")
        for sids in (1, 2):
            channels, data = self.encode(sids)
            out.append("!if SIDS = 1 {\n" if sids == 1 else "} else {\n")
            if channels:
                out.append("    !by " + ", ".join(map(str, channels)) + "\n")
        ids = range(len(data))
        out.append("}\n}\n\n!macro effects_data {\n")
        out.append(_acme([("effect_lo", [f"<effect_{i}" for i in ids]), ("effect_hi", [f">effect_{i}" for i in ids])]
                         + [(f"effect_{i}", list(d)) for i, d in enumerate(data)]))
        return "".join(out) + "}\n"


# --- GoatTracker 2 -----------------------------------------------------------------------------------------------

class _Reader:
    def __init__(self, data):
        self.data, self.at = data, 0

    def take(self, n):
        if self.at + n > len(self.data):
            raise FormatError("the file ends in the middle")
        self.at += n
        return self.data[self.at - n:self.at]

    def byte(self):
        return self.take(1)[0]

    def text(self, n):
        return self.take(n).split(b"\0")[0].decode("latin-1").strip()


class _Goat:
    """Turns GoatTracker's tables into programs, one for each place something points to."""

    def __init__(self, song, tables, version):
        self.song, self.tables, self.version = song, tables, version
        self.found = {k: {} for k in KINDS}

    def speed(self, at):
        if self.version < 3:                # no table yet, but the speed itself
            return at << 2
        left, right = self.tables[3]
        return left[at - 1] << 8 | right[at - 1] if 0 < at <= len(left) else 0

    def param(self, fx, p):
        """(effect, parameter) in this song's terms."""
        if fx in (1, 2, 3):
            s = self.speed(p)
            return fx, s if s < SEMITONE else SEMITONE | min(s & 255, 15)
        if fx == 4:
            return fx, self.vibrato(p)
        if fx in PROGRAM_FX:
            return fx, self.program(PROGRAM_FX[fx], p, f"{PROGRAM_FX[fx]} {p}")
        if fx == 7 and p >= 0xe0:
            return fx, p & 0x0f
        if fx == 11:
            return fx, p & 0xf7
        if fx == 13 and p > 15:
            return 0, 0                     # a timing mark
        if fx == 14:
            return fx, (p >> 4) << 8 | p & 15 if self.version < 3 else self.speed(p) or 9 << 8 | 6
        if fx == 15 and p & 127 < 3:
            return 14, self.swing           # tempo 0 and 1 are the two swing tempos
        return fx, p

    swing = 9 << 8 | 6

    def vibrato(self, p):
        if self.version < 3:
            return (p >> 4 & 7) << 8 | (p & 15) << 4 | p >> 4 & 8
        s = self.speed(p)
        return s if s < SEMITONE else s & 0xff00 | min(s & 255, 15)

    def program(self, kind, at, name):
        """The number of the program that starts at `at`."""
        if at == 0:
            return 0
        if at in self.found[kind]:
            return self.found[kind][at]
        left, right = self.tables[KINDS.index(kind)]
        steps, seen, loop = [], {}, None
        progs = self.song.programs[kind]
        prog = Program(kind, name)
        progs.append(prog)
        self.found[kind][at] = len(progs)
        number = len(progs)
        jumps = 0
        while 0 < at <= len(left) and jumps < 2:        # a jump to a jump does not work in GoatTracker either
            if left[at - 1] == 0xff:
                at, jumps = right[at - 1], jumps + 1
                continue
            jumps = 0
            if at in seen:
                loop = seen[at]
                break
            seen[at] = len(steps)
            steps.append(self.step(kind, left[at - 1], right[at - 1]))
            at += 1
        prog.steps, prog.loop = steps, loop
        return number

    def step(self, kind, l, r):
        signed = r - 256 if r > 127 else r
        if kind == "wave":
            if l >= 0xf0:
                return ("do", *self.param(l & 15, r))
            note = (None if r == 0x80 else min(r - 0x80, NOTES - 1) + ABSOLUTE if r > 0x80
                    else r - 128 if r >= 0x60 else r)
            if 1 <= l <= 15:
                return ("wait", l, note)
            return ("wave", None if l == 0 else l & 15 if l >= 0xe0 else l, note)
        if kind == "pulse":
            if l >= 0x80:
                return ("set", (l & 15) << 8 | r)
            if self.version < 4:
                signed = max(-128, min(127, signed * 2))
            return ("slide", l or 256, signed)          # the player counts 0 down through 255
        if l >= 0x80:
            return ("mode", l >> 4 & 7, r >> 4, r & 7)
        return ("slide", l, signed) if l else ("cutoff", r)

    def instrument(self, r):
        """One instrument record of a .sng or .ins file."""
        ad, sr, wave, pulse, filt, vib, delay, gate, first = r.take(9)
        if self.version < 3:
            vib, delay = delay, vib
        i = Instrument(r.text(16))
        i.ad, i.sr = ad, sr
        if self.version < 5:
            if first >= 0x80:
                gate, first = gate | 0x80, first & 0x7f
            if not first:
                gate |= 0x40
        for kind, at in zip(KINDS, (wave, pulse, filt)):
            setattr(i, kind, self.program(kind, at, i.name or f"{kind} {at}"))
        if vib and delay:
            i.vibrato, i.vibrato_delay = self.vibrato(vib), delay - 1
        i.gate_timer = max(1, gate & 0x3f)
        i.restart = "legato" if gate & 0x40 else "soft" if gate & 0x80 else "hard"
        i.first_wave = first if first < 0xe0 or first >= 0xfe else first & 15
        return i


def _goat_tables(r, version):
    tables = []
    for _ in range(4 if version >= 3 else 3):
        n = r.byte()
        tables.append((r.take(n), r.take(n)))
    return tables


def _goat_version(ident, magic):
    if ident[:3] != magic or ident[3:] not in (b"2", b"3", b"4", b"5"):
        raise FormatError(f"not a file of GoatTracker 2 ({ident!r}); load it there and save it again")
    return int(ident[3:])


def import_sng(data, name):
    """A Song out of a GoatTracker 2 .sng file."""
    r = _Reader(data)
    version = _goat_version(r.take(4), b"GTS")
    s = Song(name)
    s.title, s.author, s.released = r.text(32), r.text(32), r.text(32)
    orders = [[r.take(r.byte() + 1) for _ in range(3)] for _ in range(r.byte())]
    records = r.byte()
    at = r.at                               # the instruments point into tables that come after them
    r.take(25 * records)
    tables = _goat_tables(r, version)
    goat = _Goat(s, tables, version)
    tempo = 6
    ins = _Reader(data)
    ins.at = at
    for n in range(1, records + 1):
        i = goat.instrument(ins)
        if n == 63 and i.ad >= 2 and not i.wave:
            tempo = max(3, i.ad)            # GoatTracker's way to set the tempo a song starts with
        else:
            s.instruments.append(i)
    for _ in range(r.byte()):
        rows = []
        raw = r.take(4 * r.byte())
        for k in range(0, len(raw), 4):
            note, instr, fx, p = raw[k:k + 4]
            if note == 0xff:
                break
            fx, p = goat.param(fx, p) if fx else (0, 0)
            if fx == 14:
                goat.swing = p
            rows.append(({0xbd: NONE, 0xbe: OFF, 0xbf: ON}.get(note, note - 0x60 + FIRST),
                         instr if instr <= len(s.instruments) else 0, fx, p))
        s.patterns.append(Pattern(rows))
    s.tunes = []
    for n, tune_orders in enumerate(orders):
        tune = Tune("main" if len(orders) == 1 else f"tune {n}", tempo)
        for v, order in enumerate(tune_orders):
            entries, starts, transpose, repeat = [], {}, 0, 0
            for k, b in enumerate(order[:-2] if order[-2:-1] == b"\xff" else order[:-1]):
                starts[k] = len(entries)
                if b >= 0xe0:
                    transpose = b - 0xf0
                elif b >= 0xd0:
                    repeat = b - 0xd0
                else:
                    entries += [(b, transpose)] * (repeat + 1)
                    repeat = 0
            tune.tracks[v] = Track(entries, min(starts.get(order[-1], 0), max(0, len(entries) - 1)))
        s.tunes.append(tune)
    while s.patterns and not s.pattern_uses(len(s.patterns) - 1) and len(s.patterns) > 1 \
            and all(x == REST_ROW for x in s.patterns[-1].rows):
        s.patterns.pop()
    errors = [t for bad, t in s.problems() if bad]
    if errors:
        raise FormatError(errors[0])
    return s


def import_ins(data, song):
    """Add a GoatTracker 2 .ins file's instrument to a song."""
    r = _Reader(data)
    version = _goat_version(r.take(4), b"GTI")
    record = bytearray(r.take(25))
    tables = _goat_tables(r, version)
    # each table is the piece that the instrument needs, with the places it had in the song it is from
    for k, (left, right) in enumerate(tables):
        at = 2 + k if k < 3 else 5
        if not left:
            record[at] = 0
            continue
        if k < 3:
            first = record[at]
            right = bytes(b - first + 1 & 255 if a == 0xff and b else b for a, b in zip(left, right))
        tables[k] = left, right
        record[at] = 1
    song.instruments.append(_Goat(song, tables, version).instrument(_Reader(bytes(record))))
    return len(song.instruments)


def export_sng(song, sids=1, second=False):
    """A .sng file: the version for one SID, or with two SIDs the voices of one of them."""
    e = Encoded(song, sids, live=True)

    def voices(tune):
        return tune.voices(sids)[3:] if second else tune.voices(sids)[:3]

    def text(t, n=32):
        return t.encode("latin-1", "replace")[:n - 1].ljust(n, b"\0")
    out = bytearray(b"GTS5" + text(song.title or song.name) + text(song.author) + text(song.released))
    silence = len(song.patterns)
    out.append(len(song.tunes))
    for t in song.tunes:
        for v, track in enumerate(voices(t), 1):
            order, now, loop_at = bytearray(), 0, 0
            entries = track.order + [(silence, 0)] if track.loop is None or not track.order else track.order
            loop = len(entries) - 1 if track.loop is None or not track.order else track.loop
            i = 0
            while i < len(entries):
                p, tr = entries[i]
                if i == loop:
                    loop_at = len(order)
                if tr != now or i == loop:
                    order.append(0xf0 + tr)
                    now = tr
                n = 1
                while i + n < len(entries) and entries[i + n] == (p, tr) and i + n != loop and n < 16:
                    n += 1
                if n > 1:
                    order.append(0xd0 + n - 1)
                order.append(p)
                i += n
            if len(order) > 254:
                raise FormatError(f"track {v} of tune {t.name!r} is too long for GoatTracker")
            out += bytes([len(order) + 1]) + order + bytes([0xff, loop_at])
    if len(song.instruments) > 62:
        raise FormatError("GoatTracker has room for 62 instruments and the tempo")
    tempo = song.tunes[0].tempo
    instr = list(song.instruments)
    out.append(63 if tempo != 6 else len(instr))
    T = e.tables
    for n, i in enumerate(instr):
        vib = T["ins_vibrato"][n]
        out += bytes([i.ad, i.sr, T["ins_wave"][n], T["ins_pulse"][n], T["ins_filter"][n], vib,
                      i.vibrato_delay + 1 if vib else 0, T["ins_gate"][n], i.first_wave]) + text(i.name, 16)
    if tempo != 6:
        empty = bytes([0, 0, 0, 0, 0, 0, 0, 2, 9]) + bytes(16)
        out += empty * (62 - len(instr)) + bytes([tempo, 0, 0, 0, 0, 0, 0, 2, 9]) + bytes(16)

    def fix_command(fx, p):                 # the player's tempo is one less
        return p + 1 if fx == 15 and p & 127 >= 2 else p

    wave = []
    for l, r in zip(T["wave_left"], T["wave_right"]):
        if l >= 0xf0:
            wave.append((l, r if l == 0xff else fix_command(l & 15, r)))
        else:
            w = l if l < 0x10 else l - 0x10 if l >= 0x20 else 0xe0 | l - 0x10
            wave.append((w, r ^ 0x80))
    filt = []
    for l, r in zip(T["filter_left"], T["filter_right"]):
        filt.append((0x80 | (l & 0x38) << 1 if 0x80 <= l < 0xff else l, r))
    for rows in (wave, list(zip(T["pulse_left"], T["pulse_right"])), filt,
                 list(zip(T["speed_left"], T["speed_right"]))[1:]):
        out += bytes([len(rows)]) + bytes(l for l, _ in rows) + bytes(r for _, r in rows)
    out.append(len(song.patterns) + 1)
    for p in [*song.patterns, Pattern([(OFF, 0, 0, 0)] + [REST_ROW] * 31)]:
        out.append(len(p.rows) + 1)
        for note, i, fx, param in p.rows:
            byte = {NONE: 0xbd, OFF: 0xbe, ON: 0xbf}.get(note, 0x60 + note - 1)
            out += bytes([byte, i, fx, fix_command(fx, player_param(fx, param, e._speed, e._program))])
        out += bytes([0xff, 0, 0, 0])
    return bytes(out)


# --- command line ------------------------------------------------------------------------------------------------

def songs():
    return list_names(SONG_DIR, ".song")


def export(song, out=None):
    """Write snd/<name>.acme and return its path."""
    if song.name in RESERVED:
        raise FormatError(f"a song cannot be called {song.name!r}, snd/{song.name}.acme is something else")
    path = os.path.join(out or SND_DIR, song.name + ".acme")
    text = song_acme(song)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


RESERVED = ("effects", "music")             # names in snd/ that are taken


def use_song(song, tune=0, out=None):
    """Make this the game's song, starting with that tune: write snd/music.acme and return its path."""
    path = os.path.join(out or SND_DIR, "music.acme")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"; The game's song, chosen when a song is exported from tools/lauschangriff.py.\n"
                f"!source \"snd/{song.name}.acme\"\n"
                f"TUNE_START = TUNE_{_constant(song.tunes[tune].name)}\n")
    return path


def used_song(out=None):
    """(name, constant of the tune it starts with) of the game's song, or (None, None)."""
    try:
        with open(os.path.join(out or SND_DIR, "music.acme"), encoding="utf-8") as f:
            m = re.search(r'!source "snd/(.+)\.acme"\nTUNE_START = TUNE_(\w+)', f.read())
    except OSError:
        m = None
    return (m[1], m[2]) if m else (None, None)


def room():
    """Bytes the engine has for a song and the sound effects, from its memory map."""
    with open(MEMORY_MAP, encoding="utf-8") as f:
        text = f.read()
    at, end = (int(re.search(rf"^{name}\s*=\s*\$([0-9a-fA-F]+)", text, re.M)[1], 16) for name in ("SONG_DATA", "SONG_DATA_END"))
    return end - at


def export_effects(effects, out=None):
    path = os.path.join(out or SND_DIR, "effects.acme")
    text = effects.acme()
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return path


def check():
    """Every song, and that snd/ has the export of those that are in it."""
    bad = False

    def compare(path, text):
        nonlocal bad
        rel = os.path.relpath(path, ROOT)
        if not os.path.exists(path):
            return
        with open(path, encoding="utf-8") as f:
            if f.read() != text:
                print(f"{rel} is not the export of its source")
                bad = True
            else:
                print(f"{rel}: up to date")
    for name in songs():
        s = Song.load(name)
        print(f"{name}: {len(s.patterns)} patterns, {len(s.instruments)} instruments, "
              + ", ".join(f"{Encoded(s, n).size()} bytes for {n} SID{'s' * (n - 1)}" for n in (1, 2)))
        for _, text in s.problems():
            print(f"  warning: {text}")
        compare(os.path.join(SND_DIR, name + ".acme"), song_acme(s))
    print(f"{len(load_presets().instruments)} presets")
    name, tune = used_song()
    if name not in songs() or tune not in [_constant(t.name) for t in Song.load(name).tunes]:
        print(f"snd/music.acme wants tune {tune} of {name}, which there is not")
        bad = True
    else:
        print(f"the game plays {name}, {tune}")
    fx = Effects.load()
    print(f"{len(fx.effects)} sound effects")
    compare(os.path.join(SND_DIR, "effects.acme"), fx.acme())
    return not bad


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("import", help="a GoatTracker 2 .sng becomes a song")
    c.add_argument("file")
    c.add_argument("--name", required=True)
    c = sub.add_parser("export", help="a song -> snd/")
    c.add_argument("name")
    c.add_argument("-o", "--out", help="another directory than snd/")
    c.add_argument("--use", nargs="?", const="", metavar="TUNE", help="make it the game's song, starting with that tune")
    sub.add_parser("export-effects", help="the sound effects -> snd/")
    for cmd, text in (("sng", "a song as a GoatTracker 2 file"), ("sid", "a song as a PSID file"),
                      ("wav", "a song as sound")):
        c = sub.add_parser(cmd, help=text)
        c.add_argument("name")
        c.add_argument("-o", "--out", required=True)
        c.add_argument("--sids", type=int, choices=(1, 2), help="default: what the song is written for")
        if cmd == "wav":
            c.add_argument("--tune", type=int, default=0)
            c.add_argument("--seconds", type=float, default=180)
    sub.add_parser("check", help="all songs, and that snd/ holds their exports")
    a = p.parse_args()
    try:
        if a.cmd == "import":
            with open(a.file, "rb") as f:
                s = import_sng(f.read(), a.name)
            if os.path.exists(s.path):
                raise FormatError(f"{s.path} already exists")
            s.save()
            print(s.path)
        elif a.cmd == "export":
            s = Song.load(a.name)
            names = [t.name for t in s.tunes]
            if a.use and a.use not in names:
                raise FormatError(f"{a.name} has no tune {a.use!r}, but {', '.join(names)}")
            print(export(s, a.out))
            if a.use is not None:
                print(use_song(s, names.index(a.use) if a.use else 0, a.out))
        elif a.cmd == "export-effects":
            print(export_effects(Effects.load()))
        elif a.cmd == "check":
            return 0 if check() else 1
        else:
            s = Song.load(a.name)
            sids = a.sids or s.sids
            if a.cmd == "sng":
                data = export_sng(s, sids, second=sids == 2)
            else:
                import songplay             # needs acme, and for a .wav a C++ compiler
                data = (songplay.psid(s, sids) if a.cmd == "sid"
                        else songplay.wav(s, sids, a.tune, a.seconds))
            with open(a.out, "wb") as f:
                f.write(data)
            print(a.out)
    except (FormatError, OSError) as e:
        sys.exit(f"c64song: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
