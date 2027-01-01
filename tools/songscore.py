"""A song as musicians write it down: the notes of a track with their lengths, and how to spell and to finger them.

Nothing here draws; tools/songsheet.py does.  Nothing here is stored either: it is all worked out from the patterns, where a note
is a row and lasts until the next one or an `off`.  What a tracker does not know has to be guessed -- the key, the clef, the
string -- and the sheet lets one overrule the guess.
"""
from c64song import ABSOLUTE, CHORDS, FIRST, LAST, OFF, ON, Arpeggio

WHOLE = 64                                  # everything is counted in 64th notes


class Note:
    """Rows, the pitch that sounds (0 is C-0), and what it is played with."""

    def __init__(self, start, pitch, instrument, slur=False, drum=False, chord=None):
        self.start, self.length, self.pitch = start, 0, pitch
        self.instrument, self.slur, self.drum, self.chord = instrument, slur, drum, chord


def is_drum(song, number):
    """An instrument that ends on a pitch of its own, whatever note it gets."""
    i = song.instruments[number - 1] if 0 < number <= len(song.instruments) else None
    if not i or not i.wave:
        return False
    notes = [s[-1] for s in song.programs["wave"][i.wave - 1].steps if s[0] in ("wave", "wait") and s[-1] is not None]
    return bool(notes) and notes[-1] >= ABSOLUTE


_SYMBOLS = {"Major": "", "Minor": "m", "Fourth": "sus4", "Diminished": "dim", "Augmented": "+", "Seventh": "7",
            "Major 7": "maj7", "Minor 7": "m7", "Fifth": "5"}


def chord_of(song, number):
    """What an instrument's arpeggio makes of a note, as the end of a chord symbol, or None."""
    i = song.instruments[number - 1] if 0 < number <= len(song.instruments) else None
    if not i or not i.wave:
        return None
    prog = song.programs["wave"][i.wave - 1]
    arp = Arpeggio.read(prog.steps, prog.loop) if prog.steps else None
    if not arp or not arp.repeat or arp.frames > 3:     # slower ones are heard as a melody
        return None
    have = {p % 12 for p in arp.pitches}
    return next((_SYMBOLS[n] for n, p in CHORDS if n in _SYMBOLS and {x % 12 for x in p} == have), None)


def track_notes(song, track, beat):
    """([Note], rows): a track once through.  Drums fade, so they get a beat at most."""
    drums = {n: is_drum(song, n) for n in range(len(song.instruments) + 1)}
    chords = {n: chord_of(song, n) for n in range(len(song.instruments) + 1)}
    out, now, instr, row = [], None, 1, 0

    def end():
        if now:
            now.length = row - now.start
            if now.drum:
                now.length = min(now.length, beat)
    for number, transpose in track.order:
        for note, i, fx, _ in song.patterns[number].rows:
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
                    now = Note(row, pitch, instr, slur, drum, None if drum else chords.get(instr))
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


def spell(pitch, key):
    """(place, accidental): steps of the scale above C-0, and -2..2 for flats and sharps."""
    f = _fifth(pitch, key)
    letter, acc = _LETTERS[(f + 1) % 7], (f + 1) // 7
    natural = (0, 2, 4, 5, 7, 9, 11)[letter]
    return (pitch - acc - natural) // 12 * 7 + letter, acc


def signature(key, letter):
    """The accidental a key has on a letter."""
    n = _LETTERS.index(letter)
    return 1 if n < key else -1 if 6 - n < -key else 0


def name(pitch, key):
    place, acc = spell(pitch, key)
    return "CDEFGAB"[place % 7] + ("b" * -acc if acc < 0 else "#" * acc)


def find_key(notes):
    """The signature that leaves the fewest accidentals, -6 to 6.  The long notes count more."""
    weight = [0] * 12
    for n in notes:
        if not n.drum:
            weight[n.pitch % 12] += min(n.length, 8)
    scale = (0, 2, 4, 5, 7, 9, 11)
    return max(KEYS, key=lambda k: (sum(weight[(7 * k + s) % 12] for s in scale), -abs(k), k))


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

TUNINGS = {"Guitar": (28, 33, 38, 43, 47, 52), "Drop D": (26, 33, 38, 43, 47, 52), "Bass": (16, 21, 26, 31)}
FRETS = 22


def find_tuning(notes):
    low = [n for n in notes if not n.drum and n.pitch < TUNINGS["Guitar"][0]]
    return "Bass" if 2 * len(low) > sum(not n.drum for n in notes) else "Guitar"


def finger(notes, tuning, wanted=None):
    """[(string, fret, octaves)] for each note, None for a drum.  String 0 is the lowest.

    The hand moves as little as it can.  wanted: {row: string} where somebody has chosen.  What the instrument does not have
    is moved by octaves, which the last number says: +1 sounds an octave above what is written.
    """
    strings = TUNINGS[tuning]
    lowest, highest = strings[0], strings[-1] + FRETS
    layers = []
    for n in notes:
        if n.drum:
            layers.append(None)
            continue
        octaves = 0
        while n.pitch - 12 * octaves > highest:
            octaves += 1
        while n.pitch - 12 * octaves < lowest:
            octaves -= 1
        p = n.pitch - 12 * octaves
        places = [(s, p - open_, octaves) for s, open_ in enumerate(strings) if 0 <= p - open_ <= FRETS]
        layers.append([q for q in places if q[0] == (wanted or {}).get(n.start)] or places)

    # the cheapest way through: (cost, fret the hand is at, way back) for each place of the last note
    last, out = [(0, None, None, None)], []
    for n, places in zip(notes, layers):
        if places is None:
            continue
        new = []
        for place in places:
            string, fret, _ = place

            def cost(before):
                total, hand, was, _ = before
                move = abs(fret - hand) if fret and hand is not None else 0
                return total + fret * .12 + max(0, move - 2) + .2 * move + (.25 * abs(string - was[0]) if was else 0)
            before = min(last, key=cost)
            new.append((cost(before), fret if fret else before[1], place, before))
        last = new
    way = min(last, key=lambda x: x[0])
    while way[2] is not None:
        out.append(way[2])
        way = way[3]
    out.reverse()
    found = iter(out)
    return [None if places is None else next(found) for places in layers]
