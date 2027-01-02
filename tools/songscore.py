"""A song as musicians write it down: the notes of a track with their lengths, and how to spell and to finger them.

Nothing here draws; tools/songsheet.py does.  Nothing here is stored either: it is all worked out from the patterns, where a note
is a row and lasts until the next one or an `off`.  What a tracker does not know has to be guessed -- the key, the clef, the
string -- and the sheet lets one overrule the guess.
"""
import bisect
import functools
import itertools

import numpy as np

from c64song import (ABSOLUTE, FIRST, INSTRUMENTS, LAST, NOTE_NAMES, OFF, ON, PROGRAMS, TABLE, Arpeggio, FormatError,
                     Program, clone)

WPROG = 8                                   # the effect that gives a note another wave program
WHOLE = 64                                  # everything is counted in 64th notes


class Note:
    """Rows, the pitch that sounds (0 is C-0), and what it is played with."""

    def __init__(self, start, pitch, instrument, slur=False, drum=False, chord=None, program=0):
        self.start, self.length, self.pitch = start, 0, pitch
        self.instrument, self.slur, self.drum, self.chord = instrument, slur, drum, chord
        self.program = program              # the wave program that plays it instead of the instrument's, or 0


def is_drum(song, number):
    """An instrument that ends on a pitch of its own, whatever note it gets."""
    i = song.instruments[number - 1] if 0 < number <= len(song.instruments) else None
    if not i or not i.wave:
        return False
    notes = [s[-1] for s in song.programs["wave"][i.wave - 1].steps if s[0] in ("wave", "wait") and s[-1] is not None]
    return bool(notes) and notes[-1] >= ABSOLUTE


# What a set of pitches above the root is called, as the end of a chord symbol.
_CHORDS = {frozenset(k): v for k, v in {
    (0, 4, 7): "", (0, 3, 7): "m", (0, 5, 7): "sus4", (0, 2, 7): "sus2", (0, 3, 6): "dim", (0, 4, 8): "+", (0, 7): "5",
    (0, 4, 7, 10): "7", (0, 4, 7, 11): "maj7", (0, 3, 7, 10): "m7", (0, 3, 7, 11): "m(maj7)", (0, 3, 6, 10): "m7b5",
    (0, 3, 6, 9): "dim7", (0, 4, 8, 11): "+maj7", (0, 4, 8, 10): "+7", (0, 4, 6): "b5", (0, 4, 6, 10): "7b5",
    (0, 4, 10): "7", (0, 3, 10): "m7",      # a guitar's C7 has no fifth
    (0, 4, 7, 9): "6", (0, 3, 7, 9): "m6"}.items()}


def arpeggio_of(song, number, program=0):
    """The arpeggio an instrument plays over and over, or None.  program: the wave program that a `wprog` gives it instead."""
    i = song.instruments[number - 1] if 0 < number <= len(song.instruments) else None
    return program_arpeggio(song, program or i.wave) if i else None


def program_arpeggio(song, number):
    if not 0 < number <= len(song.programs["wave"]):
        return None
    prog = song.programs["wave"][number - 1]
    arp = Arpeggio.read(prog.steps, prog.loop) if prog.steps else None
    return arp if arp and arp.repeat and len({p % 12 for p in arp.pitches}) > 1 else None


def chord_of(song, number, program=0):
    """What an instrument's arpeggio makes of a note, as the end of a chord symbol, or None."""
    arp = arpeggio_of(song, number, program)
    if arp is None or arp.frames > 3:       # slower ones are heard as a melody
        return None
    return _CHORDS.get(frozenset(p % 12 for p in arp.pitches))


# --- chords from the scale ---------------------------------------------------------------------------------------

def _third_steps(pitches):
    """{semitones: steps of a seven note scale} for the tones of a chord: a third is two steps, large or small."""
    have = {p % 12 for p in pitches}
    fifth = 7 in have
    return {0: 0, 1: 1, 2: 1, 3: 2, 4: 2, 5: 3, 6: 3 if fifth else 4, 7: 4, 8: 5 if fifth else 4,
            9: 6 if {3, 6} <= have and not fifth and not have & {10, 11} else 5, 10: 6, 11: 6}


def fit_chord(pitches, pitch, scale):
    """The same chord, built on a note of a scale out of the scale's notes, or None where the note is not in it."""
    if pitch not in scale:
        return None
    if len(scale.steps) != 7:               # nothing to count thirds in: the nearest notes
        return [scale.nearest(pitch + p) - pitch for p in pitches]
    n, steps = scale.index(pitch)[0], _third_steps(pitches)
    return [scale.at(n + 7 * (p // 12) + steps[p % 12]) - pitch for p in pitches]


_ENDINGS = ("major", "minor", "maj", *sorted({v for v in _CHORDS.values() if v}, key=len, reverse=True))


def _tones(arp):
    """Everything an arpeggio plays, the strings of its strum included."""
    strum = arp.strum()
    return arp.pitches + (strum.pitches if strum else [])


def _fit(arp, pitch, scale):
    """The arpeggio with its chord fitted to the scale on that note, or None if it fits already or the note does not.

    The steps before it change in the same way: a strum goes through the chord there.
    """
    tones = _tones(arp)
    want = fit_chord(tones, pitch, scale) if scale else None
    if want is None or want == tones:
        return None
    to = {p % 12: w - p for p, w in zip(tones, want)}
    head = [(*s[:-1], s[-1] + to.get(s[-1] % 12, 0)) if s[0] in ("wave", "wait") and s[-1] is not None and s[-1] < ABSOLUTE else s
            for s in arp.head]
    return Arpeggio(want[:len(arp.pitches)], arp.frames, True, arp.wave, head)


def _chord_name(name, arp):
    """What to call something after its chord has changed; an upstroke stays one."""
    up = " up" if name.endswith(" up") else ""
    name = name.removesuffix(up)
    for end in _ENDINGS:
        if name.endswith(" " + end):
            name = name[:-len(end) - 1]
            break
    kind = _CHORDS.get(frozenset(p % 12 for p in arp.pitches), " ".join(map(str, arp.pitches[:4])))
    return f"{name} {kind or 'major'}{up}"


def _new_program(song, name, arp):
    new = Program("wave", name, *arp.steps())
    rows = sum(len(p.rows(lambda s: 0, lambda *_: 0)[0]) + 1 for p in [*song.programs["wave"], new] if p.steps)
    if len(song.programs["wave"]) >= PROGRAMS or rows > TABLE:
        raise FormatError("there is no room for another chord: the wave programs take all 255 rows")
    song.programs["wave"].append(new)
    return len(song.programs["wave"])


def add_program(song, name, arp):
    """The number of a wave program that plays this arpeggio; made if there is none."""
    for n, p in enumerate(song.programs["wave"], 1):
        if p.steps and Arpeggio.read(p.steps, p.loop) == arp:
            return n
    return _new_program(song, name, arp)


def chord_program(song, number, pitch, scale):
    """Like chord_instrument for a wave program that a pattern starts with `wprog`, such as an upstroke."""
    arp = program_arpeggio(song, number)
    want = _fit(arp, pitch, scale) if arp else None
    return add_program(song, _chord_name(song.programs["wave"][number - 1].name, want), want) if want else number


def chord_instrument(song, number, pitch, scale):
    """The number of an instrument like this one whose arpeggio fits the scale on that note; made if there is none.

    The same number if it fits already or has no arpeggio.
    """
    arp = arpeggio_of(song, number)
    want = _fit(arp, pitch, scale) if arp else None
    if want is None:
        return number
    me = song.instruments[number - 1]

    def same(i):
        return all(getattr(i, f) == getattr(me, f) for f in i.FIELDS if f not in ("name", "wave"))
    for n, i in enumerate(song.instruments, 1):
        if same(i) and arpeggio_of(song, n) == want:
            return n
    if len(song.instruments) >= INSTRUMENTS:
        raise FormatError("there is no room for another instrument")
    new = clone(me)
    new.name = _chord_name(me.name, want)
    # a program of its own, even if there is one like it: that one may be edited for something else
    new.wave = _new_program(song, new.name, want)
    song.instruments.append(new)
    return len(song.instruments)


def chord_fits(song, number, pitch, scale, program=0):
    arp = arpeggio_of(song, number, program)
    return arp is None or all(pitch + p in scale for p in _tones(arp))


def fit_chords(song, tune, tracks, first, end, scales):
    """Give the notes of some rows the instruments whose arpeggios fit their scale.  Returns how many changed.

    The programs that a `wprog` starts there are fitted too, with a note or while one goes on.
    Rows of patterns are shared, so a pattern that plays in several scales gets what the last of them wants.
    """
    count = 0
    for t in tracks:
        row, instr, pitch = 0, 1, None
        for number, transpose in t.order:
            rows = song.patterns[number].rows
            heard = None                    # what the next note without an instrument would have had
            for k, (note, i, *fx) in enumerate(rows):
                instr, was = i or instr, rows[k]
                played = FIRST <= note <= LAST
                pitch = note - FIRST + transpose if played else pitch
                scale = scales.at(row) if first <= row < end else None
                if scale and fx[0] == WPROG and pitch is not None:
                    new = chord_program(song, fx[1], pitch, scale)
                    if new != fx[1]:
                        fx[1] = new
                        rows[k] = (note, i, *fx)
                if scale and played:
                    new = chord_instrument(song, instr, pitch, scale)
                    if new != (i or heard or instr):
                        rows[k] = (note, new, *fx)
                    heard = new
                elif i:
                    heard = i
                count += rows[k] != was
                row += 1
    return count


def track_notes(song, track, beat):
    """([Note], rows): a track once through.  Drums fade, so they get a beat at most."""
    drums = {n: is_drum(song, n) for n in range(len(song.instruments) + 1)}
    chord = functools.cache(lambda instr, program: chord_of(song, instr, program))
    out, now, instr, row = [], None, 1, 0

    def end():
        if now:
            now.length = row - now.start
            if now.drum:
                now.length = min(now.length, beat)
    for number, transpose in track.order:
        for note, i, fx, param in song.patterns[number].rows:
            instr = i or instr
            pitch = note - FIRST + transpose if FIRST <= note <= LAST else None
            if note == ON and now is None and out:      # the gate opens again on the old note
                pitch = out[-1].pitch
            if pitch is not None or note == OFF:
                end()
                slur = fx == 3 and now is not None
                now = None
                if pitch is not None:
                    drum = drums.get(instr, False)
                    program = param if fx == WPROG else 0
                    now = Note(row, pitch, instr, slur, drum, None if drum else chord(instr, program), program)
                    out.append(now)
            row += 1
    end()
    return out, row


# --- rhythm ------------------------------------------------------------------------------------------------------

class Meter:
    """What a row is worth, given how many make a beat.  A bar has four beats.

    2, 4, 8 and 16 rows are a quarter note; 3, 6 and 12 a dotted one, in 12/8.  Anything else is counted in sixteenths.
    """

    def __init__(self, beat):
        self.beat, self.bar = beat, 4 * beat                    # in rows
        self.compound = beat in (3, 6, 12)
        self.simple = beat in (2, 4, 8, 16)
        self.row = 24 // beat if self.compound else 16 // beat if self.simple else 4        # in 64ths
        self.beat64, self.bar64 = beat * self.row, self.bar * self.row
        self.signature = (12, 8) if self.compound else (4, 4) if self.simple else (self.bar, 16)

    def _fits(self, at, value, dotted, rest):
        """Whether a note value may start at this 64th of the bar without hiding where the beats are."""
        if at + value > self.bar64:
            return False
        if self.compound:
            if dotted:
                return at % value == 0
            return at % self.beat64 + value <= self.beat64 and at % self.beat64 % value == 0
        if not self.simple:
            inside = at % self.beat64
            return inside % (value * 2 // 3 if dotted else value) == 0 and inside + value <= self.beat64
        if dotted:
            unit = value // 3 * 4           # a dotted quarter fills a half with an eighth, before or behind it
            return at % unit == 0 or not rest and (at + value) % unit == 0
        return at % value == 0 or not rest and at % (2 * value) * 2 == value

    def split(self, start, length, rest=False):
        """[(row, value, dotted)] of the notes to tie, or the rests, that fill these rows; the value without its dot."""
        out, at, left = [], start * self.row, length * self.row
        while left > 0:
            for value, dotted in ((64, False), (48, True), (32, False), (24, True), (16, False), (12, True), (8, False),
                                  (6, True), (4, False), (3, True), (2, False), (1, False)):
                if value <= left and value % self.row == 0 and (value == 1 or self._fits(at % self.bar64, value, dotted, rest)):
                    break
            else:
                value, dotted = self.row, False
            out.append((at // self.row, value * 2 // 3 if dotted else value, dotted))
            at += value
            left -= value
        return out


# --- pitch -------------------------------------------------------------------------------------------------------

# Names by fifths: F C G D A E B, then the same with sharps to the right and flats to the left.
_LETTERS = (3, 0, 4, 1, 5, 2, 6)            # C is 0
KEYS = {n: name for n, name in zip(range(-6, 7), ("Gb", "Db", "Ab", "Eb", "Bb", "F", "C", "G", "D", "A", "E", "B", "F#"))}


def _fifth(pitch, key):
    """Where a pitch is on the line of fifths, 0 is C, as near to the key as it gets."""
    f = pitch * 7 % 12                      # semitones to fifths
    while f > key + 8:
        f -= 12
    while f < key - 3:
        f += 12
    return f


def spell(pitch, key, scale=None):
    """(place, accidental): steps of the scale above C-0, and -2..2 for flats and sharps."""
    f = scale.fifths.get(pitch % 12) if scale else None
    if f is None:
        f = _fifth(pitch, key)
    letter, acc = _LETTERS[(f + 1) % 7], (f + 1) // 7
    natural = (0, 2, 4, 5, 7, 9, 11)[letter]
    return (pitch - acc - natural) // 12 * 7 + letter, acc


def signature(key, letter):
    """The accidental a key has on a letter."""
    n = _LETTERS.index(letter)
    return 1 if n < key else -1 if 6 - n < -key else 0


def name(pitch, key, scale=None):
    place, acc = spell(pitch, key, scale)
    return "CDEFGAB"[place % 7] + ("b" * -acc if acc < 0 else "#" * acc)


def _modes(names, steps):
    """The scales that start on each note of one."""
    return {n: tuple(sorted((x - steps[k]) % 12 for x in steps)) for k, n in enumerate(names)}


# {group: {name: semitones above the root}}
SCALES = {
    "Major and its modes": _modes(
        ("Major (Ionian)", "Dorian", "Phrygian", "Lydian", "Mixolydian", "Minor (Aeolian)", "Locrian"), (0, 2, 4, 5, 7, 9, 11)),
    "Pentatonic and blues": {
        "Minor pentatonic": (0, 3, 5, 7, 10), "Major pentatonic": (0, 2, 4, 7, 9), "Blues": (0, 3, 5, 6, 7, 10),
        "Major blues": (0, 2, 3, 4, 7, 9)},
    "Arpeggios": {
        "Major chord": (0, 4, 7), "Minor chord": (0, 3, 7), "Diminished chord": (0, 3, 6), "Augmented chord": (0, 4, 8),
        "Major 7": (0, 4, 7, 11), "Dominant 7": (0, 4, 7, 10), "Minor 7": (0, 3, 7, 10), "Minor major 7": (0, 3, 7, 11),
        "Half diminished 7": (0, 3, 6, 10), "Diminished 7": (0, 3, 6, 9)},
    "Harmonic minor and its modes": _modes(
        ("Harmonic minor", "Locrian ♮6", "Ionian #5", "Dorian #4 (Romanian)", "Phrygian dominant (Spanish gypsy)", "Lydian #2",
         "Ultralocrian"), (0, 2, 3, 5, 7, 8, 11)),
    "Melodic minor and its modes": _modes(
        ("Melodic minor", "Dorian b2", "Lydian augmented", "Lydian dominant", "Mixolydian b6 (Hindu)", "Locrian ♮2",
         "Altered (superlocrian)"), (0, 2, 3, 5, 7, 9, 11)),
    "Harmonic major and its modes": _modes(
        ("Harmonic major", "Dorian b5", "Phrygian b4", "Lydian b3", "Mixolydian b2", "Lydian augmented #2", "Locrian bb7"),
        (0, 2, 4, 5, 7, 8, 11)),
    "Symmetric": {
        "Whole tone": (0, 2, 4, 6, 8, 10), "Diminished, whole-half": (0, 2, 3, 5, 6, 8, 9, 11),
        "Diminished, half-whole": (0, 1, 3, 4, 6, 7, 9, 10), "Augmented": (0, 3, 4, 7, 8, 11), "Tritone": (0, 1, 4, 6, 7, 10)},
    "From elsewhere": {
        "Byzantine (double harmonic)": (0, 1, 4, 5, 7, 8, 11), "Gypsy minor (Hungarian minor)": (0, 2, 3, 6, 7, 8, 11),
        "Hungarian major": (0, 3, 4, 6, 7, 9, 10), "Neapolitan minor": (0, 1, 3, 5, 7, 8, 11),
        "Neapolitan major": (0, 1, 3, 5, 7, 9, 11), "Persian": (0, 1, 4, 5, 6, 8, 11), "Enigmatic": (0, 1, 4, 6, 8, 10, 11),
        "Hirajoshi": (0, 2, 3, 7, 8), "Kumoi": (0, 2, 3, 7, 9), "In-sen": (0, 1, 5, 7, 10), "Iwato": (0, 1, 5, 6, 10),
        "Egyptian": (0, 2, 5, 7, 10), "Prometheus": (0, 2, 4, 6, 9, 10), "Bebop dominant": (0, 2, 4, 5, 7, 9, 10, 11)}}
_STEPS = {name: steps for group in SCALES.values() for name, steps in group.items()}
ROOTS = ("C", "C#", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")
_MAJOR = _STEPS["Major (Ionian)"]


class Scale:
    """A root, 0-11, and a name out of SCALES."""

    def __init__(self, name, root):
        self.name, self.root = name, root % 12
        self.steps = _STEPS[name]
        self.notes = frozenset((self.root + s) % 12 for s in self.steps)

    def __eq__(self, other):
        return isinstance(other, Scale) and (self.name, self.root) == (other.name, other.root)

    def __hash__(self):
        return hash((self.name, self.root))

    def __str__(self):
        return f"{self.root_name()} {self.name}"

    def root_name(self):
        return name(self.root, self.key)

    def __contains__(self, pitch):
        return pitch % 12 in self.notes

    @functools.cached_property
    def key(self):
        """The signature to write it in: that of the major scale with most of its notes, of the root's own if that is open."""
        own = next(k for k in sorted(KEYS, key=lambda k: (abs(k), -k))
                   if (7 * k + (9 if 3 in self.steps and 4 not in self.steps else 0)) % 12 == self.root)
        return max(KEYS, key=lambda k: (sum((7 * k + s) % 12 in self.notes for s in _MAJOR), k == own, -abs(k), k))

    @functools.cached_property
    def fifths(self):
        """{pitch class: place on the line of fifths} for a scale of seven notes, which has every letter once."""
        if len(self.steps) != 7:
            return {}
        letter = "CDEFGAB".index(name(self.root, self.key)[0])
        out = {}
        for k, s in enumerate(self.steps):
            at = _LETTERS.index((letter + k) % 7) - 1           # the letter's natural; seven fifths on is a sharp
            pc = (self.root + s) % 12
            out[pc] = next(f for n in (0, 1, -1, 2, -2, 3, -3) if (f := at + 7 * n) * 7 % 12 == pc)
        return out if all(abs((f + 1) // 7) <= 2 for f in out.values()) else {}

    def accidental(self, letter):
        """What a note of that letter has in this scale: none if there is a choice, the key's if the scale has no such note."""
        place = "CDEFGAB".index(letter)
        found = [acc for p in range(12, 24) if p in self for at, acc in [spell(p, self.key, self)] if at % 7 == place]
        return min(found, key=abs) if found else signature(self.key, place)

    def at(self, n):
        """The n-th note, counted from the root in octave 0."""
        octave, step = divmod(n, len(self.steps))
        return 12 * octave + self.root + self.steps[step]

    def index(self, pitch):
        """(n, semitones above it) of the scale's note at or below a pitch."""
        octave, rest = divmod(pitch - self.root, 12)
        step = max(k for k, s in enumerate(self.steps) if s <= rest)
        return octave * len(self.steps) + step, rest - self.steps[step]

    def move(self, pitch, by):
        """A number of steps up or down; from a note outside the first one is to the neighbour."""
        n, over = self.index(pitch)
        return self.at(n + by + (1 if over and by < 0 else 0))

    def nearest(self, pitch):
        """The note itself, or the nearest one; the lower of two."""
        n, over = self.index(pitch)
        above = self.at(n + 1) - pitch
        return pitch if not over else self.at(n + 1) if above < over else self.at(n)

    def translate(self, pitch, to):
        """The same step of another scale, or the nearest note where it has another number of them."""
        shift = (to.root - self.root + 5) % 12 - 5
        n, over = self.index(pitch)
        if over or len(self.steps) != len(to.steps):
            return to.nearest(pitch + shift)
        octave, step = divmod(n, len(self.steps))
        return 12 * octave + self.root + shift + to.steps[step]

    def mode(self, n):
        """What the scale is called that starts on its n-th note, or None if it has no name here."""
        steps = tuple(sorted((s - self.steps[n]) % 12 for s in self.steps))
        return next((m.split(" (")[0] if "(" in m else m for m, x in _STEPS.items() if x == steps), None)


def find_scale(notes):
    """Major or minor, with the fewest notes outside.  The long notes count more, and the first and the last for the root."""
    weight = [0] * 12
    notes = [n for n in notes if not n.drum]
    for n in notes:
        weight[n.pitch % 12] += min(n.length, 8)
    key = max(KEYS, key=lambda k: (sum(weight[(7 * k + s) % 12] for s in _MAJOR), -abs(k), k))
    major, minor = 7 * key % 12, (7 * key + 9) % 12
    ends = [notes[0].pitch % 12, notes[-1].pitch % 12] if notes else []
    bonus = sum(weight) / 20

    def pull(root):
        return weight[root] + weight[(root + 7) % 12] / 2 + bonus * ends.count(root)
    return Scale("Minor (Aeolian)", minor) if pull(minor) > pull(major) else Scale("Major (Ionian)", major)


class Scales:
    """The scales of a tune: each from a row to the next one's.  Made from Tune.scales, which it only reads."""

    def __init__(self, changes=()):
        self.rows, self.scales = [], []
        for row, root, name in changes:
            self.rows.append(row)
            self.scales.append(Scale(name, root) if name in _STEPS else None)

    def index(self, row):
        """The section a row is in, -1 before the first."""
        return bisect.bisect_right(self.rows, row) - 1

    def at(self, row):
        """The scale of a row, or None."""
        n = self.index(row)
        return self.scales[n] if n >= 0 else None

    def section(self, row):
        """(first row, row after the last or None)."""
        n = self.index(row)
        return self.rows[n] if n >= 0 else 0, self.rows[n + 1] if n + 1 < len(self.rows) else None

    def guessed(self, notes):
        """The same with a guess wherever nothing was chosen, from the notes there."""
        out = Scales()
        rows = self.rows if self.rows and self.rows[0] == 0 else [0, *self.rows]
        for n, row in enumerate(rows):
            end = rows[n + 1] if n + 1 < len(rows) else float("inf")
            out.rows.append(row)
            out.scales.append(self.at(row) or find_scale([x for x in notes if row <= x.start < end]))
        return out


def set_scale(changes, first, end, root, name):
    """Tune.scales with a scale for the rows from `first` to before `end`, None for the rest of the tune."""
    def at(row):
        return next(((o, n) for r, o, n in reversed(changes) if r <= row), (0, ""))
    out = [c for c in changes if c[0] < first]
    if at(first - 1) != (root, name) or first == 0:
        out.append((first, root, name))
    if end is not None:
        if at(end) != (root, name):
            out.append((end, *at(end)))
        out += [c for c in changes if c[0] > end]
    while out and not out[0][2]:
        out.pop(0)
    return out


def translate(song, tune, tracks, first, end, old, new):
    """Move the notes of some rows to the same steps of another scale; old(row) is the scale they are in.  Returns how many.

    A pattern that plays elsewhere too is copied first, so that it stays as it is there.
    """
    drums = {n for n in range(len(song.instruments) + 1) if is_drum(song, n)}
    every = [t for u in song.tunes for t in [*u.tracks, *(m for m in u.mono if not isinstance(m, int))]]
    uses = {}                               # pattern -> the ways it is played
    for t in every:
        inside = any(t is x for x in tracks)
        at = 0
        for n, (number, transpose) in enumerate(t.order):
            size = len(song.patterns[number].rows)
            lo, hi = max(0, first - at), min(size, end - at)
            way = (at + lo if len({old(at + lo), old(at + hi - 1)}) > 1 else 0, old(at + lo), lo, hi, transpose) \
                if inside and lo < hi else None
            uses.setdefault(number, {}).setdefault(way, []).append((t, n, at))
            at += size
    count = 0
    for number, ways in uses.items():
        for way, places in ways.items():
            if way is None:
                continue
            *_, lo, hi, transpose = way
            target = number
            if len(ways) > 1:
                target = len(song.patterns)
                copy = type(song.patterns[number])(song.patterns[number].rows, song.patterns[number].name)
                song.patterns.append(copy)
                for t, n, _ in places:
                    t.order[n] = target, transpose
            t, n, at = places[0]
            rows, instr = song.patterns[target].rows, _instrument_before(song, t, n)
            for k, (note, i, *fx) in enumerate(rows):
                instr = i or instr
                if lo <= k < hi and FIRST <= note <= LAST and instr not in drums:
                    to = old(at + k).translate(note - FIRST + transpose, new) - transpose + FIRST
                    rows[k] = (min(max(to, FIRST), LAST), i, *fx)
                    count += 1
    return count


def _instrument_before(song, track, entry):
    """What instrument a track has when an entry of its order list starts."""
    for number, _ in reversed(track.order[:entry]):
        for _, i, *_ in reversed(song.patterns[number].rows):
            if i:
                return i
    return 1


# The place on the bottom line, and octaves that the clef's little 8 stands for.
CLEFS = {"treble": 30, "bass": 18, "treble 8va": 37, "bass 8vb": 11, "drums": 30}


def find_clef(notes, usual=None):
    """The clef that needs the fewest ledger lines.  usual: the track's, which a part of it leaves only for a reason."""
    places = [spell(n.pitch, 0)[0] for n in notes if not n.drum]
    if not places:
        return usual or ("drums" if notes else "treble")
    return min(("treble", "bass", "treble 8va", "bass 8vb"),
               key=lambda c: sum(max(0, abs(p - CLEFS[c] - 4) - 4) for p in places) / len(places)
               + .8 * ("8" in c) + .8 * (usual not in (None, c)))


# --- guitar ------------------------------------------------------------------------------------------------------

def _open(text):
    """Strings from the lowest to the highest."""
    return tuple(NOTE_NAMES.index((n[:-1] + "-")[:2]) + 12 * int(n[-1]) for n in text.split())


GUITARS = {"Standard": _open("E2 A2 D3 G3 B3 E4"), "Half step down": _open("D#2 G#2 C#3 F#3 A#3 D#4"),
           "Whole step down": _open("D2 G2 C3 F3 A3 D4"), "Drop D": _open("D2 A2 D3 G3 B3 E4"),
           "Drop C": _open("C2 G2 C3 F3 A3 D4"), "DADGAD": _open("D2 A2 D3 G3 A3 D4"),
           "Open G": _open("D2 G2 D3 G3 B3 D4"), "Open D": _open("D2 A2 D3 F#3 A3 D4"),
           "Open E": _open("E2 B2 E3 G#3 B3 E4"), "Open A": _open("E2 A2 E3 A3 C#4 E4")}
BASSES = {"Bass": _open("E1 A1 D2 G2"), "Bass drop D": _open("D1 A1 D2 G2"), "Bass half step down": _open("D#1 G#1 C#2 F#2"),
          "Bass, 5 strings": _open("B0 E1 A1 D2 G2")}
TUNINGS = {**GUITARS, **BASSES}
GUESS, BEST = "", "best"                    # what a track can have instead of a tuning
FRETS = 22

FREE, BOXES, THREES = "", "boxes", "threes"             # how a track is fingered


def per_string(scale):
    """Notes a string for the patterns across the neck: as many as a hand reaches."""
    return 1 if len(scale.steps) == 3 else 2 if len(scale.steps) <= 5 else 3


class Position:
    """A place for the hand: which frets of each string belong to it.

    number: counted from the one with the root on the lowest string; the same one comes again an octave up the neck.
    """

    def __init__(self, number, strings, frets, strict, scale, fret):
        self.number, self.strings, self.frets, self.strict, self.scale = number, strings, frets, strict, scale
        self.fret = fret                    # where the first finger is, which is what a position is called after

    def has(self, string, fret):
        """Notes outside the scale belong to a pattern too, next to or between its own."""
        own = self.frets[string]
        if fret in own:
            return True
        foreign = self.strings[string] + fret not in self.scale
        return self.strict and foreign and min(own) - 1 <= fret <= max(own) + 1

    def away(self, string, fret):
        own = self.frets[string]
        return max(min(own) - fret, fret - max(own), 0)


def positions(style, strings, scale):
    """Every position of a style on these strings, from the nut up."""
    out = []
    if style == BOXES:
        # known by the notes of a pentatonic scale on the lowest string, the scale's own if it is one.  A box is one fret below the
        # first finger and three above, so that no note is missing between two strings
        anchors = (scale.steps if len(scale.steps) == 5 else
                   _STEPS["Minor pentatonic" if 3 in scale.steps and 4 not in scale.steps else "Major pentatonic"])
        for number, s in enumerate(anchors, 1):
            for base in range((scale.root + s - strings[0]) % 12, FRETS - 3, 12):
                low = max(0, base - 1)
                frets = []
                for n, open_ in enumerate(strings):
                    gap = strings[n + 1] - open_ if n + 1 < len(strings) else 5
                    frets.append(tuple(range(low, min(FRETS, low + max(4, gap - 1)) + 1)))
                out.append(Position(number, strings, frets, False, scale, base))
    else:
        count = per_string(scale)
        for number, s in enumerate(scale.steps, 1):
            for base in range((scale.root + s - strings[0]) % 12, FRETS - 4, 12):
                pitch, frets = strings[0] + base, []
                for n, open_ in enumerate(strings):
                    if n and strings[n] - strings[n - 1] not in (4, 5):     # the pattern would run away from the hand
                        pitch = open_ + max(0, min(frets[-1]) - 1)
                    own = []
                    while len(own) < count:
                        if pitch in scale:
                            own.append(pitch - open_)
                        pitch += 1
                    frets.append(tuple(own))
                if 0 <= min(map(min, frets)) and max(map(max, frets)) <= FRETS:
                    out.append(Position(number, strings, frets, True, scale, min(map(min, frets))))
    return sorted(out, key=lambda p: (p.fret, p.number))


def find_tuning(notes, wish=GUESS):
    """The name of a tuning for a track: the one wished for, the usual one, or the one that is easiest to play."""
    if wish in TUNINGS:
        return wish
    low = [n for n in notes if not n.drum and n.pitch < GUITARS["Standard"][0]]
    bass = 2 * len(low) > sum(not n.drum for n in notes)
    if wish != BEST or not notes:
        return "Bass" if bass else "Standard"

    def effort(name):
        """Of playing it, with open strings where they fit, and a little for tuning the thing."""
        strings, usual = TUNINGS[name], (BASSES["Bass"] if bass else GUITARS["Standard"])
        cost, places = _free(_key(notes), strings, ())
        moved = sum(1 for p in places if p and p[2])
        turned = sum(1 for a, b in zip(strings, usual) if a != b) + 4 * (len(strings) != len(usual))
        return (cost + 3 * moved) / len(notes) + .02 * turned
    return min(BASSES if bass else GUITARS, key=effort)


def _key(notes):
    return tuple((n.start, n.length, n.pitch, n.drum) for n in notes)


def _places(pitch, strings, string):
    """[(string, fret, octaves)] where a pitch is.  What the instrument does not have is moved by octaves."""
    octaves = 0
    while pitch > strings[-1] + FRETS:
        pitch, octaves = pitch - 12, octaves + 1
    while pitch < min(strings):
        pitch, octaves = pitch + 12, octaves - 1
    places = [(s, pitch - open_, octaves) for s, open_ in enumerate(strings) if 0 <= pitch - open_ <= FRETS]
    return [p for p in places if p[0] == string] or places


@functools.lru_cache(maxsize=256)
def _free(notes, strings, wanted):
    """(effort, places): the hand moves as little as it can."""
    wanted = dict(wanted)
    last, out, n = [(0, None, None, None)], [], 0
    for start, _, pitch, drum in notes:
        if drum:
            continue
        n += 1
        new = []
        for place in _places(pitch, strings, wanted.get(start)):
            string, fret, _ = place

            def cost(before):
                total, hand, was, _ = before
                move = abs(fret - hand) if fret and hand is not None else 0
                return total + fret * .12 + max(0, move - 2) + .2 * move + (.25 * abs(string - was[0]) if was else 0)
            before = min(last, key=cost)
            new.append((cost(before), fret if fret else before[1], place, before))
        last = new
    way = min(last, key=lambda x: x[0])
    effort = way[0]
    while way[2] is not None:
        out.append(way[2])
        way = way[3]
    found = iter(reversed(out))
    return effort, tuple(None if drum else next(found) for *_, drum in notes)


@functools.lru_cache(maxsize=64)
def _positions(style, strings, scale):
    return positions(style, strings, scale)


@functools.lru_cache(maxsize=256)
def _in_positions(notes, strings, wanted, style, number, scale, beat, hand):
    """(places, index of the position for each note): stay in a position as long as it has the notes.  hand: the fret it is at."""
    wanted, every = dict(wanted), _positions(style, strings, scale)
    frets = np.array([p.fret for p in every], float)
    shift = np.where(frets[:, None] == frets[None, :], .5, 4 + .35 * abs(frets[:, None] - frets[None, :]))
    np.fill_diagonal(shift, 0)
    at = np.arange(len(every))
    height = .02 * frets + .08 * np.maximum(0, frets - 10)     # a note: high up the neck is for what needs it
    best = .35 * abs(frets - hand) if hand is not None else np.zeros(len(every))
    ways, chosen, end = [], [], 0
    for start, length, pitch, drum in notes:
        if drum:
            continue
        places = _places(pitch, strings, wanted.get(start))
        cost, where = np.empty(len(every)), []
        for n, pos in enumerate(every):
            inside = [p for p in places if pos.has(p[0], p[1])]
            place = (min(inside, key=lambda p: p[1]) if inside else
                     min(places, key=lambda p: pos.away(p[0], p[1])))
            where.append(place)
            # a stretch for a note or two is easier than moving there and back
            cost[n] = (0 if inside else 5 + 4 * pos.away(place[0], place[1])) + (3 if number and pos.number != number else 0)
        step = best[:, None] + shift * (.6 if start - end >= beat else 1)   # a rest is the time to move
        way = step.argmin(axis=0)
        best = step[way, at] + cost + height
        ways.append(way)
        chosen.append(where)
        end = start + length
    out, n = [], int(best.argmin())
    for way, where in zip(reversed(ways), reversed(chosen)):
        out.append((where[n], n))
        n = int(way[n])
    found = iter(reversed(out))
    both = [(None, None) if drum else next(found) for *_, drum in notes]
    return tuple(p for p, _ in both), tuple(n for _, n in both)


def finger(notes, strings, wanted=None, style=FREE, number=0, scales=None, beat=4):
    """([(string, fret, octaves)] for each note, [Position]), None for a drum; no positions in free style.

    String 0 is the lowest.  octaves: +1 sounds an octave above what is written.  wanted: {row: string} where somebody has
    chosen.  number: the position to stay in where it has the notes, 0 to use all.  scales: a Scales without gaps.
    """
    wanted = tuple(sorted((wanted or {}).items()))
    if not style or scales is None:
        return list(_free(_key(notes), strings, wanted)[1]), [None] * len(notes)
    places, hands, hand = [], [], None
    for _, part in itertools.groupby(notes, key=lambda n: scales.index(n.start)):       # in another scale: other positions
        part = list(part)
        scale = scales.at(part[0].start)
        every = _positions(style, strings, scale)
        if every:
            got, at = _in_positions(_key(part), strings, wanted, style, number, scale, beat, hand)
            hands += [None if n is None else every[n] for n in at]
        else:
            got = _free(_key(part), strings, wanted)[1]
            hands += [None] * len(part)
        places += got
        hand = next((h.fret for h in reversed(hands) if h), None)
    return places, hands


def roman(n):
    """A position is written in Roman numerals."""
    out = ""
    for value, text in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= value:
            out, n = out + text, n - value
    return out or "0"
