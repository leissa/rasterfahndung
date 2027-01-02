#!/usr/bin/env python3
"""Does tools/lauschangriff.py work?  `make check-editor`; needs PySide6, but neither a display nor a sound card.

First what has no window: scales, spelling, rhythm, fingering, chords, and the rows that come and go.  Then the window, driven with
keys and mouse: every view, the dialogs, backups.  Last the same window with random input, a process for each seed,
while a song plays: nothing may raise, and undoing everything has to give back what was there.

Everything is written to a temporary directory; the songs, presets and exports of the tree are only read.

  tools/editortest.py [--seeds 8]       # all of it
  tools/editortest.py --seed 3          # only the random run with this seed
"""
import argparse
import os
import random
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor

os.environ["QT_QPA_PLATFORM"] = "offscreen"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import c64song
import songscore as score
from c64song import ABSOLUTE, FIRST, LAST, OFF, REST_ROW, Arpeggio, Song, Strum, Track, clone

SONG = "transylvanian"


def equal(got, want, what=""):
    if got != want:
        raise AssertionError(f"{what}: {got!r}, not {want!r}")


def notes(song, track):
    return [(n.start, n.pitch) for n in score.track_notes(song, track, 4)[0]]


def row_text(row):
    return c64song._row_text(row)


# --- without a window --------------------------------------------------------------------------------------------

def check_text():
    """What the editor shows can be read again."""
    for example, _ in c64song.FX_HELP:
        equal(c64song.parse_fx(c64song.fx_text(*c64song.parse_fx(example))), c64song.parse_fx(example), example)
    for song in (Song.load(SONG), c64song.load_presets()):
        equal(Song.loads("x", song.dumps()).dumps(), song.dumps(), "a song changes when it is saved")
        for kind in c64song.KINDS:
            for p in song.programs[kind]:
                equal(c64song.parse_program(kind, c64song.program_text(p)), (p.steps, p.loop), p.name)
    equal(c64song.parse_program("pulse", "set 1024\nloop:\nto 3072 by 16\nto 1024 by 16"),
          ([("set", 1024), ("slide", 128, 16), ("slide", 128, -16)], 1))


def check_arpeggios():
    rnd = random.Random(1)
    for _ in range(300):
        a = Arpeggio([rnd.randint(-12, 24) for _ in range(rnd.randint(2, 9))], rnd.randint(1, 40), rnd.random() < .7, 0x41,
                     [("wave", 0x81, ABSOLUTE + 80)] * rnd.randint(0, 2))
        equal(Arpeggio.read(*a.steps()), a, "an arpeggio is read as another one")
        s = Strum([rnd.randint(-12, 24) for _ in range(rnd.randint(2, 9))], rnd.randint(1, 8), a.head)
        b = Arpeggio(a.pitches, a.frames, a.repeat, a.wave, s.steps(a.wave))
        equal((a.strum(), Arpeggio.read(*b.steps()), b.strum()), (None, b, s), "a strum is read as another one")
        steps, loop = c64song.parse_program("wave", c64song.program_text(c64song.Program("wave", "", *b.steps())))
        equal(Arpeggio.read(steps, loop), b, "a strum as text")
        up = b.upstroke().strum()
        equal((up.pitches, up.pick, up.frames), (sorted(s.pitches)[::-1][:4], [], s.frames), "an upstroke")
    for name, frets in c64song.GUITAR_CHORDS:
        strings, ring = c64song.guitar_chord(frets)
        assert {p % 12 for p in strings} == {p % 12 for p in ring} and len(ring) <= 4, name
        equal(score._CHORDS[frozenset(p % 12 for p in ring)], name[1:], name)


def check_scales():
    for name in score._STEPS:
        for root in range(12):
            s = score.Scale(name, root)
            for p in range(96):
                n, over = s.index(p)
                assert s.at(n) + over == p and (over == 0) == (p in s), (s, p)
                assert s.nearest(p) in s and s.move(p, -1) < p < s.move(p, 1), (s, p)
                place, acc = score.spell(p, s.key, s)
                equal(place // 7 * 12 + (0, 2, 4, 5, 7, 9, 11)[place % 7] + acc, p, f"{s} spells it wrong")
                if p in s:
                    for chord in ((0, 4, 7), (0, 3, 7, 10, 12), (-12, 0, 3, 6, 9)):
                        assert all(p + x in s for x in score.fit_chord(chord, p, s)), (s, p, chord)
            for strings in (score.TUNINGS["Standard"], score.TUNINGS["DADGAD"], score.TUNINGS["Bass"]):
                for style in (score.BOXES, score.THREES):
                    assert score.positions(style, strings, s), (s, strings, style)
    c = score.Scale("Major (Ionian)", 0)
    equal([score._CHORDS[frozenset(x % 12 for x in score.fit_chord((0, 4, 7), c.at(28 + n), c))] for n in range(7)],
          ["", "m", "m", "", "", "m", "dim"], "the chords of C major")
    equal([score.name(x, k.key, k) for k in [score.Scale("Harmonic major", 0)] for x in k.steps],
          ["C", "D", "E", "F", "G", "Ab", "B"])
    equal([p.fret for p in score.positions(score.BOXES, score.TUNINGS["Standard"], score.Scale("Minor pentatonic", 9))][:6],
          [0, 3, 5, 8, 10, 12], "the boxes of A minor")
    equal(score.set_scale([(0, 9, "Blues")], 8, 16, 2, "Dorian"), [(0, 9, "Blues"), (8, 2, "Dorian"), (16, 9, "Blues")])


def check_rhythm():
    for beat in range(2, 17):
        m = score.Meter(beat)
        for start in range(2 * m.bar):
            for length in range(1, m.bar + 5):
                for rest in (False, True):
                    at = start * m.row
                    for row, value, dotted in m.split(start, length, rest):
                        equal(row * m.row, at, "a gap")
                        whole = value * 3 // 2 if dotted else value
                        assert at // m.bar64 == (at + whole - 1) // m.bar64, (beat, start, length, "over a barline")
                        at += whole
                    equal(at, (start + length) * m.row, f"beat {beat}, {length} rows from {start}")


def check_fingering():
    song = Song.load(SONG)
    scales = score.Scales([(0, 9, "Minor (Aeolian)"), (200, 2, "Harmonic major")])
    for v in (0, 2):
        ns = score.track_notes(song, song.tunes[0].tracks[v], 4)[0]
        for tuning in ("Standard", "Drop C", "Bass"):
            strings = score.TUNINGS[tuning]
            for style in (score.FREE, score.BOXES, score.THREES):
                for number in (0, 2):
                    places, hands = score.finger(ns, strings, None, style, number, scales)
                    equal(len(places), len(ns))
                    for n, place in zip(ns, places):
                        if place:
                            equal(strings[place[0]] + place[1] + 12 * place[2], n.pitch, f"{tuning} {style}: another note")


def check_rows():
    """Rows that are put in, taken out and repeated in all tracks, and the scales that go along."""
    song = Song.load(SONG)
    tune = song.tunes[0]
    tune.scales = [(0, 9, "Blues"), (64, 0, "Dorian"), (100, 2, "Lydian")]
    first = list(tune.scales)

    def rows():
        return [[(r, tr) for p, tr in t.order for r in song.patterns[p].rows] for t in tune.tracks[:3]]
    old = rows()
    c64song.insert_rows(song, tune, 70, 10)
    for a, b in zip(rows(), old):
        assert a[:70] == b[:70] and a[80:] == b[70:] and all(r == REST_ROW for r, _ in a[70:80])
    equal(tune.scales, [(0, 9, "Blues"), (64, 0, "Dorian"), (110, 2, "Lydian")])
    c64song.remove_rows(song, tune, 70, 80)
    equal(rows(), old, "putting in and taking out")
    equal(tune.scales, first)
    c64song.repeat_rows(song, tune, 48, 112)
    for a, b in zip(rows(), old):
        assert a[:112] == b[:112] and a[112:176] == b[48:112] and a[176:] == b[112:]
    equal([c[0] for c in tune.scales], [0, 64, 100, 112, 128, 164])


def check_chords():
    presets, song = c64song.load_presets(), Song.blank("x", 1)
    c64song.take_instrument(song, presets, [i.name for i in presets.instruments].index("Keys: Chord major"), 0)
    c = score.Scale("Major (Ionian)", 0)
    song.patterns[0].rows = [(FIRST + c.at(28 + n), 2 if n == 0 else 0, 0, 0) for n in range(7)]
    tune = song.tunes[0]
    tune.scales = [(0, 0, c.name)]
    scales = score.Scales(tune.scales)
    score.fit_chords(song, tune, tune.tracks[:3], 0, 99, scales)
    equal([score.name(n.pitch, 0) + n.chord for n in score.track_notes(song, tune.tracks[0], 4)[0]],
          ["C", "Dm", "Em", "F", "G", "Am", "Bdim"])
    equal(len(song.instruments), 4, "instruments")
    # a strum goes through the chord before it repeats it, and has to be the same chord there
    c64song.take_instrument(song, presets, [i.name for i in presets.instruments].index("Guitars: Strum major"), 0)
    minor = song.instruments[score.chord_instrument(song, 5, c.at(29), c) - 1]
    equal(c64song.program_text(song.programs["wave"][minor.wave - 1]).split("\n")[:7],
          ["noise+gate C-7", "pulse+gate +0", "= +7", "= +12", "= +15", "= +19", "= +24"])
    equal(score.chord_instrument(song, len(song.instruments), c.at(28), c), 5, "and back to the one it came from")
    # upstrokes are programs, and follow as well: with the note, and while it goes on
    wave = song.programs["wave"]
    up = score.add_program(song, "Strum major up", Arpeggio.read(wave[song.instruments[4].wave - 1].steps,
                                                                 wave[song.instruments[4].wave - 1].loop).upstroke())
    before = list(song.patterns[0].rows)
    song.patterns[0].rows = [(FIRST + c.at(28), 5, 0, 0), (0, 0, 8, up), (FIRST + c.at(29), 5, 8, up), (0, 0, 8, up)]
    assert score.fit_chords(song, tune, tune.tracks[:3], 0, 99, scales) == 2
    minor_up = len(wave)
    equal([r[2:] for r in song.patterns[0].rows], [(0, 0), (8, up), (8, minor_up), (8, minor_up)], "upstrokes")
    equal((wave[minor_up - 1].name, score.program_arpeggio(song, minor_up).strum().pitches), ("Strum m up", [24, 19, 15, 12]))
    equal([n.chord for n in score.track_notes(song, tune.tracks[0], 4)[0]], ["", "m"])
    equal(score.fit_chords(song, tune, tune.tracks[:3], 0, 99, scales), 0, "fitting upstrokes twice changes")
    song.patterns[0].rows = before
    # a full table is said, and nothing is left half made
    wave.append(c64song.Program("wave", "long", [("wave", None, 0)] * (250 - sum(len(p.steps) + 1 for p in wave))))
    have = len(wave), len(song.instruments)
    for make in (score.chord_instrument, score.chord_program):
        try:
            make(song, 5 if make is score.chord_instrument else up, 2, score.Scale("Whole tone", 0))
        except c64song.FormatError:
            pass
        else:
            raise AssertionError("no room, and a chord is made")
    equal((len(wave), len(song.instruments)), have)
    wave.pop()
    song.instruments, song.programs = song.instruments[:4], {k: list(v) for k, v in song.programs.items()}
    equal(score.fit_chords(song, tune, tune.tracks[:3], 0, 99, scales), 0, "fitting twice changes")


def check_translate():
    """Moving rows to another scale leaves everything else, patterns that play there too included."""
    song, new = Song.load(SONG), score.Scale("Harmonic major", 2)
    tune = song.tunes[0]
    tracks = tune.tracks[:3]
    old = score.Scales([(0, 9, "Minor (Aeolian)")])
    before = [notes(song, t) for t in tracks]
    score.translate(song, tune, tracks, 40, 96, old.at, new)
    for a, b in zip(before, (notes(song, t) for t in tracks)):
        for (row, was), (_, now) in zip(a, b):
            assert now in new if 40 <= row < 96 else now == was, (row, was, now)


def check_presets():
    with open(c64song.PRESETS_PATH, encoding="utf-8") as f:
        before = f.read()
    song = Song.load(SONG)
    c64song.save_preset(song, 3, "Mine", "Heavy")
    c64song.save_preset(song, 1, "Bass", "Harpsi")
    have = [i.name for i in c64song.load_presets().instruments]
    assert have[-1] == "Mine: Heavy" and have[have.index("Bass: Harpsi") - 1].startswith("Bass: "), have
    c64song.save_preset(song, 2, "Mine", "Heavy")
    equal(len(c64song.load_presets().instruments), len(have), "a preset of the same name is replaced")
    c64song.remove_preset("Mine: Heavy")
    c64song.remove_preset("Bass: Harpsi")
    with open(c64song.PRESETS_PATH, encoding="utf-8") as f:
        equal(f.read(), before, "presets after adding and removing")


# --- with a window -----------------------------------------------------------------------------------------------

class Window:
    """The editor on a song, and the keys and clicks it gets."""

    def __init__(self, name):
        import lauschangriff
        from PySide6.QtTest import QTest
        self.L, self.test = lauschangriff, QTest
        self.w = lauschangriff.Main(lauschangriff.Project(name))
        self.w.audio.volume = 0
        self.w.show()
        self.w.activateWindow()
        self.wait(50)

    def wait(self, ms):
        self.test.qWait(ms)

    def key(self, widget, *keys, mod=None):
        from PySide6.QtCore import Qt
        for k in keys:
            self.test.keyClick(widget, getattr(Qt, "Key_" + k), mod or Qt.NoModifier)

    def rows(self, v=0, entry=0):
        return self.w.song.patterns[self.w.tracks()[v].order[entry][0]].rows

    def texts(self, n, v=0):
        return [row_text(r) for r in self.rows(v)[:n]]

    def scale(self, root, name):
        self.w.root.setCurrentIndex(score.ROOTS.index(root))
        self.w.scale_box.setCurrentText(name)
        self.w.set_scale()

    def close(self):
        self.w.undo.setClean()
        self.w.close()


def gui_rows(ui):
    from PySide6.QtCore import Qt
    w, p = ui.w, ui.w.patterns
    ui.key(p, "Z", "S", "Q", "A")
    equal(ui.texts(4), ["C-3 1", "C#3 1", "C-4 1", "off"])
    ui.key(p, "Up", "Right", "Right", "V")
    assert p.fx_edit.isVisible()
    ui.key(p.fx_edit, "Tab")
    ui.test.keyClicks(p.fx_edit, "5:st/8")
    ui.key(p.fx_edit, "Return")
    equal(ui.texts(4)[3], "off . vib 5:st/8")
    w.undo.undo()
    equal(ui.texts(4)[3], "off")
    p.move_to(0, 0, 0)
    ui.key(p, "Down", "Down", mod=Qt.ShiftModifier)
    w.transpose(12)
    w.copy()
    p.move_to(3, 4, 0)
    w.paste()
    equal(ui.texts(7, 3)[4:], ["C-4 1", "C#4 1", "C-5 1"])
    ui.key(p, "Insert")
    equal((ui.texts(5, 3)[4], len(ui.rows(3))), ("", 32))
    w.arrange.select(0, 0)
    w.new_pattern()
    w.repeat_entries()
    equal([len(w.tracks()[0].order), w.tracks()[0].order[1]], [3, w.tracks()[0].order[2]])
    w.set_version(1)
    w.arrange.select(2, 0)
    w.set_mono(2, None)
    w.new_pattern()
    assert isinstance(w.song.tunes[0].mono[2], Track)
    equal(len(w.song.tunes[0].tracks[2].order), 1, "the version for one SID changes the other")
    w.set_version(2)


def gui_names(ui):
    """Notes by name, and the octave keys."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    w, p = ui.w, ui.w.patterns

    def press(scan, key, text):             # as a real keyboard does, which has scan codes
        for kind in (QEvent.KeyPress, QEvent.KeyRelease):
            ui.L.QApplication.sendEvent(p, QKeyEvent(kind, key, Qt.NoModifier, scan + 8, 0, 0, text))
    # a German keyboard: Y is where Z is elsewhere, and Ue and + are right of P
    press(44, Qt.Key_Y, "y")
    press(21, Qt.Key_Z, "z")
    press(27, Qt.Key_Plus, "+")
    press(44, Qt.Key_Y, "y")
    press(26, Qt.Key_Udiaeresis, "ü")
    press(44, Qt.Key_Y, "y")
    equal(ui.texts(5), ["C-3 1", "A-4 1", "C-4 1", "C-3 1", ""])
    ui.key(p, "F9")
    equal(w.typing.currentText(), "Names")
    p.move_to(0, 0, 0)
    press(30, Qt.Key_A, "a")
    ui.key(p, "H", "5", "C")
    ui.key(p, "F", mod=Qt.ShiftModifier)
    ui.key(p, "BracketLeft", "O", "N", "E", "Z")
    equal(ui.texts(9), ["A-3 1", "B-3 1", "C-5 1", "F#5 1", "off", "on", "E-4 1", "", ""])
    ui.key(p, "Minus", mod=Qt.KeypadModifier)
    equal(w.octave.value(), 3)
    w.in_scale.setChecked(True)
    for root, name, notes in (("D", "Major (Ionian)", ["F#3", "C#3", "B-3"]), ("F", "Major (Ionian)", ["F-3", "C-3", "A#3"]),
                              ("E", "Blues", ["F#3", "C-3", "B-3"])):
        ui.scale(root, name)
        p.move_to(0, 0, 0)
        ui.key(p, "F", "C", "B")
        equal(ui.texts(3), [n + " 1" for n in notes], f"{root} {name}")
    w.views.setCurrentIndex(1)
    p.move_to(0, 0, 0)
    ui.key(w.sheets[0].paper, "4", "G")
    equal(ui.texts(1), ["G-4 1"], "in the score")


def gui_help(ui):
    """Every shortcut of the menus is in the list, which is the README's."""
    from PySide6.QtGui import QAction
    ui.key(ui.w.patterns, "F12")
    assert ui.w.help.isVisible() and "play from the start" in ui.w.help.text.toPlainText()
    rows, _ = ui.L.shortcuts()
    assert all(len(r) == 3 for r in rows), rows
    listed = "".join("".join(r) for r in rows)
    between = {f"Alt+{n}" for n in range(2, 6)} | {"Ctrl+Shift+Up", "Ctrl+Shift+Down"}      # not spelled out
    have = {a.shortcut().toString() for a in ui.w.findChildren(QAction)} - {""}
    equal({k for k in have - between if f"`{k}`" not in listed}, set(), "not in the README")
    ui.w.help.close()


def gui_intervals(ui):
    """Flats with Alt, which the menus and the mutes want too, and notes by interval."""
    from PySide6.QtCore import Qt
    w, p = ui.w, ui.w.patterns
    flat, sharp = Qt.AltModifier, Qt.ShiftModifier
    w.typing.setCurrentIndex(ui.L.NAMES)
    ui.key(p, "A", "E", "F", "H", "C", mod=flat)
    equal(ui.texts(5), ["G#3 1", "D#3 1", "E-3 1", "A#3 1", "B-2 1"])
    assert ui.L.QApplication.activePopupWidget() is None
    p.move_to(0, 0, 0)
    ui.key(p, "A")
    ui.key(p, "F9")
    equal(w.typing.currentText(), "Intervals")
    ui.key(p, "5", "T", "8", "I", "1", "Q", "A", "0", "P")
    equal(ui.texts(10), ["A-3 1", "E-4 1", "A-3 1", "A-4 1", "A-3 1", "A-3 1", "A-3 1", "off", "C#5 1", "A-3 1"])
    ui.key(p, "3", mod=flat)
    ui.key(p, "E", "4", mod=sharp)
    equal(ui.texts(13)[10:], ["C-4 1", "A-3 1", "D#4 1"])
    equal(w.muted, set(), "Alt+3 is a third")
    w.in_scale.setChecked(True)
    ui.scale("A", "Minor (Aeolian)")
    p.move_to(0, 1, 0)
    ui.key(p, "3", "3", "7", "T")
    equal(ui.texts(5), ["A-3 1", "C-4 1", "E-4 1", "D-5 1", "G-4 1"])
    p.move_to(1, 0, 0)
    ui.key(p, "1", "5")
    equal(ui.texts(2, 1), ["A-3 1", "E-4 1"], "from the root")
    w.in_scale.setChecked(False)
    w.edit_box.setChecked(False)
    p.move_to(0, 1, 0)
    ui.key(p, "5", "5")
    equal((p.tried[2], ui.texts(2)[1]), (45 + 14, "C-4 1"), "without Edit they go on from what was heard")
    w.edit_box.setChecked(True)
    w.views.setCurrentIndex(2)
    p.move_to(0, 1, 0)
    ui.key(w.sheets[1].paper, "5")
    ui.key(w.sheets[1].paper, "3", mod=flat)
    equal(ui.texts(3), ["A-3 1", "E-4 1", "G-4 1"], "in the tablature")
    ui.key(p, "3", mod=flat)
    p.move_to(0, 0, 1)
    ui.key(p, "3", mod=flat)
    equal(w.muted, {2}, "outside the notes Alt+3 mutes")


def gui_scales(ui):
    w, p = ui.w, ui.w.patterns
    ui.key(p, "F10", "F11")
    equal((w.in_scale.isChecked(), w.chords.isChecked()), (False, False), "there is no scale")
    ui.scale("A", "Minor pentatonic")
    ui.key(p, "F10", "F11")
    equal((w.in_scale.isChecked(), w.chords.isChecked()), (True, True))
    ui.key(p, "F11")
    ui.key(p, "Z", "X", "C", "V", "B", "Q", "S")
    equal(ui.texts(7), ["A-3 1", "C-4 1", "D-4 1", "E-4 1", "G-4 1", "A-4 1", "A#3 1"])
    equal(w.foreign, {(0, 6)})
    p.move_to(0, 6, 0)
    w.fit_to_scale()
    equal((ui.texts(7)[6], w.foreign), ("A-3 1", set()))
    p.move_to(0, 0, 0)
    w.transpose(1)
    equal(ui.texts(1), ["C-4 1"], "a step up")
    p.move_to(0, 8, 0)
    p.move_to(0, 15, 0, select=True)
    ui.scale("C", "Byzantine (double harmonic)")
    equal([c[0] for c in w.song.tunes[0].scales], [0, 8, 16], "only the selection")
    p.move_to(0, 24, 0)
    w.new_section()
    ui.scale("E", "Blues")
    equal(w.song.tunes[0].scales[-1], (24, 4, "Blues"))
    # a pattern in front, in the track that leads, takes them along
    for v in (0, 1):
        w.arrange.select(v, 0)
        w.new_pattern()
    equal([c[0] for c in w.song.tunes[0].scales], [0, 8, 16, 24], "behind them nothing moves")
    w.arrange.select(0, 0)
    w.move_entries(1)
    w.arrange.select(0, 0)
    w.repeat_entries()
    w.undo.undo()
    w.arrange.select(0, 0)
    w.all_tracks("insert")
    equal([c[0] for c in w.song.tunes[0].scales], [32, 40, 48, 56])
    w.arrange.select(1, 0)
    w.remove_entries()
    equal([c[0] for c in w.song.tunes[0].scales], [32, 40, 48, 56], "another track does not lead")
    w.arrange.select(0, 0)
    w.remove_entries()
    equal([c[0] for c in w.song.tunes[0].scales], [0, 8, 16, 24])


def gui_chords(ui):
    w, p = ui.w, ui.w.patterns
    presets = c64song.load_presets()
    n = [i.name for i in presets.instruments].index("Guitars: Strum major")
    w.add_instrument("preset", lambda s: c64song.take_instrument(s, presets, n, 0))
    ui.scale("C", "Major (Ionian)")
    w.in_scale.setChecked(True)
    ui.key(p, "Z", "X", "C")
    equal(w.odd_chords, {(0, 1), (0, 2)}, "chords that do not fit")
    p.move_to(0, 0, 0)
    w.chords.setChecked(True)
    ui.key(p, "Z", "X", "C", "N", "M")
    equal(ui.texts(5), ["C-3 2", "D-3 3", "E-3 3", "A-3 3", "B-3 4"])
    equal(([i.name for i in w.song.instruments[1:]], w.odd_chords, w.current),
          (["Strum major", "Strum m", "Strum dim"], set(), 2))
    p.move_to(0, 0, 0)
    w.transpose(1)
    equal(ui.texts(1), ["D-3 3"], "moved by a step")
    w.translate(0, None, score.Scale("Minor (Aeolian)", 0))
    equal(w.odd_chords, set(), "after moving to another scale")


def gui_sheets(ui):
    from PySide6.QtCore import QPoint, Qt
    w = ui.w
    w.views.setCurrentIndex(2)
    ui.wait(20)
    view = w.sheets[1]
    tab = view.paper
    tab.string = 2
    ui.key(tab, "7", "Right", "Right", "Down", "1", "2")
    equal(ui.texts(3), ["A-3 1", "", "A-3 1"])
    equal([x[:2] for x in tab.sheet.fingers[0]], [(2, 7), (1, 12)], "the chosen strings")
    tab.string = 5
    view.tuning.setCurrentIndex(view.tuning.findText("Bass"))
    equal((tab.string, w.tracks()[0].tab[0]), (3, "Bass"), "a bass has no fifth string")
    view.tuning.setCurrentIndex(0)
    view.style_.setCurrentIndex(1)
    spot = view.board.spot(3, 5)
    w.patterns.move_to(0, 5, 0)
    ui.test.mouseClick(view.board, Qt.LeftButton, Qt.NoModifier, spot.toPoint())
    equal(ui.texts(6)[5], "C-4 1", "a click on the neck")
    w.views.setCurrentIndex(1)
    ui.wait(20)
    paper = w.sheets[0].paper
    sheet = paper.sheet
    top = sheet.systems[0][2][0]
    for row in range(32):
        equal(sheet.hit(sheet.x(row), top)[1], row, "a click finds another row")
    ui.test.mouseDClick(paper.viewport(), Qt.LeftButton, Qt.NoModifier, QPoint(int(sheet.x(8)), int(top + 2 * sheet.s)))
    equal(row_text(ui.rows()[8])[-2:], " 1", "a double click writes no note")
    import songsheet
    for s in w.sheets:
        path = os.path.join(c64song.SND_DIR, "sheet.pdf")
        songsheet.write_pdf(path, "title", "author", s.make)
        assert os.path.getsize(path) > 2000


def gui_arpeggio(ui):
    w = ui.w
    w.show_arpeggio()
    d = w.arpeggio
    d.length.setValue(4)
    d.speed.setValue(2)
    d.change(pitches=[0, 4, 7], repeat=True)
    d.turn(lambda p: p + p[-2:0:-1])
    equal(d.arp.pitches, [0, 4, 7, 4])
    prog = w.song.programs["wave"][w.instrument().wave - 1]
    equal(c64song.program_text(prog), "pulse+gate +0\nloop:\nwait 1 +4\nwait 1 +7\nwait 1 +4\nwait 1 +0")
    d.listen.setChecked(True)
    ui.wait(100)
    d.change(pitches=[0, 12])
    ui.wait(50)
    # a strum
    d.strummed.setChecked(True)
    equal(d.arp.strum().pitches, [0, 12])
    strings, ring = c64song.guitar_chord("320003")
    d.guitar_chord(strings, ring)
    d.pick.activated.emit(1)
    d.string_speed.setValue(2)
    d.string_count.setValue(5)
    text = lambda: c64song.program_text(w.song.programs["wave"][w.instrument().wave - 1])
    equal(text(), "noise+gate C-7\npulse+gate +0\nwait 1 +4\nwait 1 +7\nwait 1 +12\nwait 1 +16\n= =\n"
                  "pulse+gate +7\nloop:\n= +12\n= +16\n= +7")
    d.keep_upstroke()
    d.keep_upstroke()
    equal(c64song.program_text(w.song.programs["wave"][-1]).split("\n")[:5],
          ["pulse+gate +16", "wait 1 +12", "wait 1 +7", "wait 1 +4", "= ="])
    equal(len(w.song.programs["wave"]), w.instrument().wave + 1, "one upstroke")
    d.pick.activated.emit(2)
    d.reverse.click()
    d.guitar_chord(*c64song.guitar_chord("xx0231"))
    equal(text().split("\n")[:3], ["saw+gate +15", "pulse+gate +15", "wait 1 +12"], "turned, it stays so")
    d.strummed.setChecked(False)
    equal(text(), "saw+gate +15\npulse+gate +7\nloop:\n= +12\n= +15\n= +7")
    d.close()
    equal(w.audio.error, None)


def gui_presets(ui):
    w = ui.w
    w.show_presets()
    d = w.presets
    said, w.status = [], lambda text: said.append(text)
    for group in range(d.tree.topLevelItemCount()):
        for n in range(d.tree.topLevelItem(group).childCount()):
            d.quiet.stop()
            d.tree.setCurrentItem(d.tree.topLevelItem(group).child(n))
    del w.status
    equal(said, [], "a preset cannot be heard")
    d.tree.setCurrentItem(d.tree.topLevelItem(1).child(0))
    d.add()
    equal(len(w.song.instruments), 2)
    d.keep_as("Mine", "My own")
    equal(c64song.load_presets().instruments[-1].name, "Mine: My own")
    c64song.remove_preset("Mine: My own")
    d.close()


def gui_files(ui):
    w = ui.w
    ui.key(w.patterns, "Z")
    w.save()
    equal(Song.load(w.song.name).dumps(), w.song.dumps())
    w.export()
    w.exporter.export()
    equal(c64song.used_song()[0], w.song.name)
    w.exporter.close()


def gui_backup(ui):
    import songbackup
    w = ui.w
    w.save()
    ui.key(w.patterns, "Z", "X")
    w.keep_backup()
    lost = w.song.dumps()
    equal(songbackup.names(), [w.song.name])
    # as if the editor had died here: another one finds it
    other = Window(w.song.name)
    assert other.w.song.dumps() != lost
    other.w.restore_backup(*songbackup.read(w.song.name))
    equal(other.w.song.dumps(), lost, "the backup is something else")
    assert not other.w.undo.isClean(), "restored counts as saved"
    other.w.keep_backup()
    assert w.song.name + "-older" in songbackup.names(), "the old backup was overwritten"
    other.w.save()
    equal(songbackup.names(), [w.song.name + "-older"], "saving leaves the backup")
    songbackup.remove(w.song.name + "-older")
    other.close()


# --- at random ---------------------------------------------------------------------------------------------------

def gui_random(seed):
    from PySide6.QtCore import Qt
    rnd = random.Random(seed)
    ui = Window("random")
    w, p, a = ui.w, ui.w.patterns, ui.w.arrange
    for v in range(6):
        for row in range(0, 32, 3):
            p.move_to(v, row, 0)
            w.write_note(FIRST + rnd.randint(20, 60))
    presets = c64song.load_presets()
    for n in rnd.sample(range(len(presets.instruments)), 4):
        w.add_instrument("preset", lambda s, n=n: c64song.take_instrument(s, presets, n, 0))
    w.undo.clear()
    start = w.song.dumps()
    w.play()
    w.follow.setChecked(False)
    names = list(score._STEPS)

    def typed():
        p.move_to(rnd.randrange(6), rnd.randrange(40), rnd.randrange(2) if rnd.random() < .2 else 0)
        ui.key(w.views.currentWidget() if w.views.currentIndex() == 0 else w.sheets[w.views.currentIndex() - 1].paper,
               *rnd.choices(["Z", "X", "Q", "S", "5", "1", "A", "F", "Delete", "Insert", "Backspace", "Left", "Right", "Up", "Down",
                             "PageDown", "Home", "End"], k=4))

    def arranged():
        v = rnd.randrange(6)
        a.select(v, rnd.randrange(4))
        a.select(v, rnd.randrange(4), True)
        what = rnd.choice([w.new_pattern, w.repeat_entries, w.remove_entries, w.unique_entries, lambda: w.move_entries(1),
                           lambda: w.change_pattern(1), lambda: w.set_loop(None),
                           *[lambda s=s: w.all_tracks(s) for s in ("insert", "remove", "repeat")]])
        if a.selected() or what == w.new_pattern:
            what()

    def scaled():
        p.move_to(rnd.randrange(6), rnd.randrange(40), 0)
        if rnd.random() < .5:
            p.move_to(rnd.randrange(6), rnd.randrange(40), 0, select=True)
        rnd.choice([lambda: ui.scale(rnd.choice(score.ROOTS), rnd.choice(names)), w.new_section, w.join_section, w.fit_to_scale,
                    w.fit_chords, lambda: w.translate(*w.scale_rows(), score.Scale(rnd.choice(names), rnd.randrange(12)))])()
        w.in_scale.setChecked(rnd.random() < .6)
        w.chords.setChecked(rnd.random() < .6)

    def chosen():
        w.choose_instrument(rnd.randint(1, len(w.song.instruments)))
        view = w.sheets[1]
        if w.views.currentIndex() == 2:
            box = rnd.choice([view.tuning, view.style_, view.place])
            box.setCurrentIndex(rnd.randrange(box.count()))

    def looked():
        w.views.setCurrentIndex(rnd.randrange(3))
        rnd.choice([lambda: w.set_version(rnd.randint(1, 2)), lambda: w.beat.setValue(rnd.randint(2, 12)),
                    lambda: w.play(here=True, loop=rnd.random() < .5), lambda: w.toggle_mute(rnd.randrange(6)),
                    lambda: w.keep_backup()])()

    def edited():
        number = p.row and w.pattern_number(p.voice, p.row)
        rnd.choice([lambda: w.transpose(rnd.choice([1, -1, 12, -12])), w.split_pattern, w.copy, w.paste, w.apply_instrument,
                    lambda: number is not None and w.set_length(number, rnd.randint(1, 48))])()

    steps = [typed] * 6 + [arranged, scaled, scaled, chosen, looked, edited, edited]
    for n in range(220):
        what = rnd.choice(steps)
        what()
        if n % 7 == 0 and w.undo.canUndo():
            w.undo.undo()
        ui.wait(2)
        assert w.audio.error is None, (n, what.__name__, w.audio.error)
    song = Song.loads("random", w.song.dumps())
    equal(song.dumps(), w.song.dumps(), "saved and read again")
    done = w.undo.index()
    while w.undo.canUndo():
        w.undo.undo()
    equal(w.song.dumps(), start, "undoing everything")
    for _ in range(done):
        w.undo.redo()
    equal(w.song.dumps(), song.dumps(), "doing it all again")
    ui.close()


# -----------------------------------------------------------------------------------------------------------------

def sandbox(tmp):
    """Everything that is written goes to a temporary directory from now on."""
    import shutil
    source, presets = c64song.Song.load(SONG), c64song.PRESETS_PATH
    c64song.SONG_DIR = c64song.SND_DIR = tmp
    c64song.PRESETS_PATH = os.path.join(tmp, "presets.song")
    c64song.Effects.path = c64song.EFFECTS_PATH = os.path.join(tmp, "sounds.effects")
    shutil.copy(presets, c64song.PRESETS_PATH)
    source.save()
    try:
        import songaudio
        import songbackup
    except ImportError as e:
        # also what a library missing on the system looks like, so say which
        print(f"no PySide6: {e}", flush=True)
        return False
    songbackup.DIR = os.path.join(tmp, "backup")
    songaudio.Audio.CARD = False
    return True


def run(function, *args):
    """Run a check; exceptions in Qt's callbacks count too."""
    caught = []
    sys.excepthook = lambda *e: (caught.append(e), sys.__excepthook__(*e))
    try:
        function(*args)
    except Exception as e:
        sys.__excepthook__(type(e), e, e.__traceback__)
        return False
    return not caught


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--seeds", type=int, default=8, help="how many random runs")
    p.add_argument("--seed", type=int, help="only this random run")
    a = p.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        qt = sandbox(tmp)
        good = True
        if a.seed is None:
            for f in (check_text, check_arpeggios, check_scales, check_rhythm, check_fingering, check_rows, check_chords,
                      check_translate, check_presets):
                ok = run(f)
                good &= ok
                print(f"{'ok  ' if ok else 'FAIL'} {f.__name__[6:]}", flush=True)
        if not qt:
            # a check that is skipped without a word is no check, least of all where nobody looks
            print("the window is not tested without PySide6, see above")
            return 1 if os.environ.get("CI") or not good else 0
        import sidemu
        from PySide6.QtWidgets import QApplication
        sidemu.build()
        app = QApplication([])              # noqa: F841  has to live as long as the windows
        if a.seed is not None:
            good = run(gui_random, a.seed)
        else:
            for n, f in enumerate((gui_rows, gui_names, gui_intervals, gui_help,
                                   gui_scales, gui_chords, gui_sheets, gui_arpeggio, gui_presets, gui_files, gui_backup)):
                ui = Window(f"test{n}")
                ok = run(f, ui)
                good &= ok
                print(f"{'ok  ' if ok else 'FAIL'} window: {f.__name__[4:]}", flush=True)
                ui.close()

            def seed(n):
                return n, subprocess.run([sys.executable, __file__, "--seed", str(n)], capture_output=True, text=True, timeout=300)
            with ThreadPoolExecutor(min(8, os.cpu_count() or 2)) as pool:
                for n, r in pool.map(seed, range(1, a.seeds + 1)):
                    good &= r.returncode == 0
                    if r.returncode:
                        print(f"FAIL window: random input, --seed {n}\n{r.stderr[-3000:]}")
            print(f"{a.seeds} runs with random input")
        sys.stdout.flush()
        sys.stderr.flush()
    # Qt's teardown depends on the order in which Python lets go of things, and is not what is tested here
    os._exit(0 if good else 1)


if __name__ == "__main__":
    sys.exit(main())
