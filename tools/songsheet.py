"""The sheets of tools/lauschangriff.py: the tune as a score or as tablature, drawn from what tools/songscore.py works out.

Sheet lays a tune out on paper of some width and draws it, on the screen or into a PDF; rows are evenly spaced, which makes any
place on the paper a row of the tune.  SheetView is the widget around it.  It has no cursor of its own but moves the
pattern view's, and what is typed goes the same way as there.
"""
import bisect
import math
import time

from PySide6.QtCore import QMarginsF, QPointF, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPageLayout, QPageSize, QPainter, QPainterPath, QPdfWriter, QPen, QPixmap
from PySide6.QtWidgets import QAbstractScrollArea, QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout, QWidget

import songscore as score
from c64song import FIRST, LAST, note_name

PAPER, INK, GREY = QColor(250, 248, 242), QColor(25, 25, 28), QColor(150, 148, 142)
PLAY, CURSOR, EDIT = QColor(90, 190, 110, 90), QColor(80, 120, 200, 60), QColor(210, 90, 90, 60)
CHORD = QColor(130, 70, 40)
S = 7.0                                     # the distance of two staff lines at normal size; everything is in these


def spline(points, closed=False):
    """A smooth path through the points."""
    p = QPainterPath(QPointF(*points[0]))
    n = len(points)
    for i in range(n if closed else n - 1):
        a, b, c, d = (points[(i + k) % n] if closed else points[min(max(i + k, 0), n - 1)] for k in (-1, 0, 1, 2))
        p.cubicTo(b[0] + (c[0] - a[0]) / 6, b[1] + (c[1] - a[1]) / 6, c[0] - (d[0] - b[0]) / 6, c[1] - (d[1] - b[1]) / 6, *c)
    return p


# y goes down, one is the distance of two lines, 0 the line the clef is about
TREBLE = spline([(.05, .55), (-.4, .25), (-.3, -.35), (.25, -.6), (.85, -.2), (.8, .6), (.15, 1.02), (-.75, .8), (-1.2, -.1),
                 (-.85, -1.15), (-.1, -2.0), (.5, -2.9), (.55, -3.9), (.25, -4.5), (-.12, -4.0), (-.18, -2.9), (.05, -1.0),
                 (.35, 1.2), (.4, 2.1), (.0, 2.65), (-.5, 2.35)])
BASS = spline([(-.75, .1), (-.6, -.6), (.05, -1.0), (.75, -.55), (.85, .35), (.35, 1.4), (-.85, 2.4)])


class Sheet:
    """A tune laid out for a width.  voices: which tracks get a staff."""

    def __init__(self, song, tracks, names, beat, width, tab=False, voices=None, scales=None, wanted=None, size=1.0):
        self.s, self.tab, self.width = S * size, tab, width
        self.meter = score.Meter(beat)
        self.voices = [v for v in range(len(tracks)) if voices is None or v in voices]
        self.names = names
        self.notes, self.ends = {}, {}
        for v in self.voices:
            self.notes[v], self.ends[v] = score.track_notes(song, tracks[v], beat)
        self.rows = max(self.ends.values(), default=0)
        every = [n for v in self.voices for n in self.notes[v]]
        self.chosen = scales or score.Scales()
        self.scales = self.chosen.guessed(every)        # a Scales that has one for every row
        self.instruments = [i.name.lower() for i in song.instruments]
        self.usual = {v: score.find_clef(self.notes[v]) for v in self.voices}       # clefs
        # the tuning's name, its strings, and for each note where it is played and the position it belongs to
        self.tunings, self.strings, self.fingers, self.hands = {}, {}, {}, {}
        for v in self.voices if tab else ():
            tuning, style, number = tracks[v].tab
            self.tunings[v] = score.find_tuning(self.notes[v], tuning)
            self.strings[v] = score.TUNINGS[self.tunings[v]]
            self.fingers[v], self.hands[v] = score.finger(self.notes[v], self.strings[v], (wanted or {}).get(v),
                                                          style if style in (score.BOXES, score.THREES) else score.FREE,
                                                          number, self.scales, beat)
        self.starts = {v: [n.start for n in self.notes[v]] for v in self.voices}

        # how wide a row wants to be: room for a note head each, or half of that if the next ones are never that near
        near = min((b.start - a.start for v in self.voices for a, b in zip(self.notes[v], self.notes[v][1:])), default=1)
        wanted_w = self.s * (2.3 if near <= 1 else 1.5)
        self.left = self.s * (12 + (0 if tab else 1.1 * max(abs(x.key) for x in self.scales.scales)))
        bar = self.meter.bar
        self.pad = self.s * 1.5             # before the first note of every bar
        self.bars = max(1, int((width - self.left - self.s * 2) / (wanted_w * bar + self.pad)))
        self.row_w = ((width - self.left - self.s * 2) / self.bars - self.pad) / bar
        self.per = self.bars * bar          # rows a system
        self.count = max(1, -(-self.rows // self.per))
        # a key that changes within a system needs room for its signature: {system: [(row in it, width, scale before)]}
        self.changes = {}
        for n, row in enumerate(self.scales.rows):
            if row % self.per and row < self.rows:
                before, now = self.scales.scales[n - 1], self.scales.scales[n]
                signs = 0 if tab or before.key == now.key else abs(now.key) or abs(before.key)
                self.changes.setdefault(row // self.per, []).append((row % self.per, self.s * (1.05 * signs + .8) if signs else 0, before))
        self.row_ws = [self.row_w - sum(w for _, w, _ in self.changes.get(k, ())) / self.per for k in range(self.count)]
        self.clefs = {(v, k): score.find_clef(self.notes[v][slice(*self.within(v, k))], self.usual[v])
                      for v in self.voices for k in range(self.count)}
        self.places = {v: [self.place(v, n) for n in self.notes[v]] for v in self.voices}
        self.make_systems()
        self.pieces = {}                    # (system, voice) -> what to draw, made when it is first seen

    # --- layout --------------------------------------------------------------------------------------------

    def lines(self, v):
        return len(self.strings[v]) if self.tab else 5

    def line_gap(self):
        return self.s * (1.5 if self.tab else 1)

    def place(self, v, note):
        """Steps above the bottom line; a drum's depends on what its instrument is called."""
        if not note.drum:
            return self.spell(note)[0] - score.CLEFS[self.clefs[v, note.start // self.per]]
        name = self.instruments[note.instrument - 1] if note.instrument <= len(self.instruments) else ""
        for words, place in ((("kick", "bass", "bd"), 1), (("hat", "cymbal", "crash", "shaker", "ride"), 9),
                             (("tom",), 7), (("snare", "clap", "rim", "sd"), 5)):
            if any(w in name for w in words):
                return place
        return 4

    def make_systems(self):
        """For each system its y and height, and each staff's top line."""
        self.systems, y = [], self.s * 2
        for k in range(self.count):
            tops, at = {}, y
            for v in self.voices:
                high = low = 0
                if not self.tab:
                    a, b = self.within(v, k)
                    here = self.places[v][a:b]
                    high, low = max([0, *(p - 8 for p in here)]), max([0, *(-p for p in here)])
                at += self.s * (4 + high / 2 + (2.4 if v == self.voices[0] and self.chosen.rows else 0))
                tops[v] = at
                at += (self.lines(v) - 1) * self.line_gap() + self.s * (2.5 + low / 2)
            self.systems.append((y, at - y, tops))
            y = at + self.s * 3
        self.height = y

    def within(self, v, k):
        """The notes of a voice that start in system k, as a range."""
        return bisect.bisect_left(self.starts[v], k * self.per), bisect.bisect_left(self.starts[v], (k + 1) * self.per)

    def x(self, row):
        """Of a row in its system."""
        k, row = divmod(row, self.per)
        k = min(k, self.count - 1)
        return (self.left + row * self.row_ws[k] + row // self.meter.bar * self.pad
                + sum(w for at, w, _ in self.changes.get(k, ()) if at <= row))

    def bar_x(self, k, n):
        """Of the line before bar n of system k."""
        row = n * self.meter.bar
        return (self.left + row * self.row_ws[k] + n * self.pad + sum(w for at, w, _ in self.changes.get(k, ()) if at < row)
                - self.pad * .95 - self.s * .2)

    def end_x(self, row, k):
        """Where something that ends with a row ends, which may be the system's end."""
        return self.x(row - 1) + self.row_ws[k] if row > k * self.per else self.left

    def spell(self, note):
        """(place, accidental) of a note in the scale it starts in."""
        scale = self.scales.at(note.start)
        return score.spell(note.pitch, scale.key, scale)

    def system_of(self, row):
        return min(row // self.per, self.count - 1)

    def hit(self, x, y):
        """(voice, row, steps above the bottom line or string) of a place on the paper, or None."""
        for k, (top, height, tops) in enumerate(self.systems):
            if y < top + height + self.s * 1.5:
                break
        gap = self.line_gap()

        def middle(v):
            return tops[v] + (self.lines(v) - 1) * gap / 2
        if not tops:
            return None
        v = min(tops, key=lambda v: abs(y - middle(v)))
        starts = [self.x(k * self.per + n) for n in range(self.per)]
        row = k * self.per + max(0, bisect.bisect_right(starts, x + self.row_ws[k] * .2) - 1)
        bottom = tops[v] + (self.lines(v) - 1) * gap
        step = round((bottom - y) / gap) if self.tab else round((bottom - y) / gap * 2)
        return v, row, step

    def note_at(self, v, row):
        """(index, note) that starts on a row, or None."""
        n = bisect.bisect_left(self.starts.get(v, []), row)
        return (n, self.notes[v][n]) if n < len(self.starts.get(v, [])) and self.starts[v][n] == row else None

    # --- a staff's contents --------------------------------------------------------------------------------

    def segments(self, k, v):
        """The notes and rests of one staff in one system: (row, value, dotted, index or None for a rest, tied to the next)."""
        if (k, v) in self.pieces:
            return self.pieces[k, v]
        first, last, out = k * self.per, min((k + 1) * self.per, self.ends[v]), []
        notes = self.notes[v]
        n = max(0, bisect.bisect_right(self.starts[v], first) - 1)
        at = first
        while at < last:
            while n < len(notes) and notes[n].start + notes[n].length <= at:
                n += 1
            if n < len(notes) and notes[n].start <= at:
                end, index = notes[n].start + notes[n].length, n
            else:
                end, index = notes[n].start if n < len(notes) else last, None
            until = min(end, last)
            # a rest of whole bars is counted in bars, or a track that waits would be a row of crumbs
            parts = self.meter.split(at, until - at, index is None)
            for m, (row, value, dotted) in enumerate(parts):
                more = m < len(parts) - 1 or until < end
                out.append((row, value, dotted, index, index is not None and more))
            at = until
        self.pieces[k, v] = out
        return out

    # --- drawing -------------------------------------------------------------------------------------------

    def font(self, size, bold=False, italic=False, family="serif"):
        f = QFont(family)
        f.setPixelSize(max(1, round(size * self.s)))
        f.setBold(bold)
        f.setItalic(italic)
        return f

    def draw(self, p, k):
        """System k, where it is on the endless paper."""
        s = self.s
        top, height, tops = self.systems[k]
        p.setRenderHint(QPainter.Antialiasing)
        rows = min(self.per, self.rows - k * self.per) if self.rows else self.per
        rows = -(-rows // self.meter.bar) * self.meter.bar
        right = self.bar_x(k, rows // self.meter.bar)
        for v in self.voices:
            y, gap, n = tops[v], self.line_gap(), self.lines(v)
            bottom = y + (n - 1) * gap
            p.setPen(QPen(INK if not self.tab else GREY, s * .11))
            for i in range(n):
                p.drawLine(QPointF(s * 4.6, y + i * gap), QPointF(right, y + i * gap))
            p.setPen(QPen(INK, s * .16))
            for bar in range(1, rows // self.meter.bar + 1):
                p.drawLine(QPointF(self.bar_x(k, bar), y), QPointF(self.bar_x(k, bar), bottom))
            p.setPen(INK)
            p.setFont(self.font(1.35))
            p.drawText(QRectF(0, y, s * 4.1, bottom - y), Qt.AlignRight | Qt.AlignVCenter, self.names[v])
            if self.tab:
                self.draw_tab(p, k, v, y)
            else:
                self.draw_score(p, k, v, y)
        if tops:
            ys = list(tops.values())
            last = ys[-1] + (self.lines(self.voices[-1]) - 1) * self.line_gap()
            p.setPen(QPen(INK, s * .16))
            p.drawLine(QPointF(s * 4.6, ys[0]), QPointF(s * 4.6, last))
            p.setPen(GREY)
            p.setFont(self.font(1.2))
            p.drawText(QPointF(s * 4.6, ys[0] - s * 1.9), str(k * self.bars + 1))
            for n, row in enumerate(self.scales.rows if self.chosen.rows else ()):
                if row // self.per == k and row < max(1, self.rows):
                    p.setPen(CHORD)
                    p.setFont(self.font(1.45, italic=True))
                    p.drawText(QPointF(self.x(row) - s * .6, self.systems[k][0] + s * 1.2), str(self.scales.scales[n]))
            if k == self.count - 1:
                p.setPen(QPen(INK, s * .45, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(QPointF(right, ys[0]), QPointF(right, last))

    def draw_chord(self, p, v, index, x, y, before):
        """The chord symbol over a note whose instrument plays one, where it changes."""
        note = self.notes[v][index]
        if note.chord is None:
            return None
        text = score.name(note.pitch, self.scales.at(note.start).key, self.scales.at(note.start)) + note.chord
        if text != before:
            p.setPen(CHORD)
            p.setFont(self.font(1.7, bold=True, family="sans-serif"))
            p.drawText(QPointF(x - self.s * .5, y), text)
        return text

    def draw_tab(self, p, k, v, y):
        s, gap, n = self.s, self.line_gap(), self.lines(v)
        p.setPen(INK)
        p.setFont(self.font(1.5, bold=True, family="sans-serif"))
        for i, open_ in enumerate(reversed(self.strings[v])):
            p.drawText(QRectF(s * 5, y + i * gap - s, s * 3, s * 2), Qt.AlignCenter, score.name(open_, -3))
        if k == 0 and self.tunings[v] not in ("Standard", "Bass"):
            p.setPen(GREY)
            p.setFont(self.font(1.3, italic=True))
            p.drawText(QPointF(s * 5, y + (n - 1) * gap + s * 2.2), self.tunings[v])
        # beats as ticks under the staff, since numbers have no lengths
        p.setPen(QPen(GREY, s * .1))
        for row in range(0, self.per, self.meter.beat):
            x = self.x(k * self.per + row)
            p.drawLine(QPointF(x, y + (n - 1) * gap + s * .5), QPointF(x, y + (n - 1) * gap + s * .9))
        a, b = self.within(v, k)
        chord = hand = None
        f = self.font(1.55, bold=True, family="sans-serif")
        for i in range(a, b):
            note, place = self.notes[v][i], self.fingers[v][i]
            x = self.x(note.start)
            string, text = (n // 2, "×") if place is None else (place[0], str(place[1]))
            cy = y + (n - 1 - string) * gap
            end = min(note.start + note.length, (k + 1) * self.per)
            tail = self.end_x(end, k) - s * .9
            w = s * (.95 * len(text) + .35)
            if place is not None and tail > x + w:          # how long it lasts
                p.setPen(QPen(QColor(200, 190, 170), s * .5, Qt.SolidLine, Qt.FlatCap))
                p.drawLine(QPointF(x + w * .5, cy), QPointF(tail, cy))
            p.fillRect(QRectF(x - w / 2, cy - s * .7, w, s * 1.4), PAPER)
            p.setPen(INK)
            p.setFont(f)
            p.drawText(QRectF(x - s * 2, cy - s, s * 4, s * 2), Qt.AlignCenter, text)
            if place and place[2]:
                p.setFont(self.font(1.0))
                p.drawText(QPointF(x + w / 2, cy - s * .4), f"{place[2]:+d}")
            if note.slur and i:
                self.slur(p, max(x - s * 4, self.x(self.notes[v][i - 1].start)) if self.notes[v][i - 1].start >= k * self.per else x - s * 2, x, cy - s * .9, -1)
            chord = self.draw_chord(p, v, i, x, y - s * 1.2, chord)
            if self.hands[v][i] is not None and self.hands[v][i] is not hand:       # the hand moves: where to
                hand = self.hands[v][i]
                p.setPen(CHORD)
                p.setFont(self.font(1.3, italic=True))
                p.drawText(QPointF(x - s * .5, y - s * 2.8), score.roman(hand.fret))

    def draw_score(self, p, k, v, y):
        s = self.s
        bottom = y + 4 * s
        clef = self.clefs[v, k]
        self.draw_clef(p, clef, y)
        base = score.CLEFS[clef]
        if clef != "drums":
            self.signature(p, self.scales.at(k * self.per).key, None, clef, s * 8.3, bottom)
            for row, width, before in self.changes.get(k, ()):
                if width:
                    self.signature(p, self.scales.at(k * self.per + row).key, before.key, clef,
                                   self.x(k * self.per + row) - width - s * .3, bottom)
        if k == 0:
            p.setPen(INK)
            p.setFont(self.font(2.5 if max(self.meter.signature) < 10 else 2.0, bold=True))
            x = self.left - s * 3.5
            for i, number in enumerate(self.meter.signature):
                p.drawText(QRectF(x, y + i * 2 * s - s * .5, s * 2.6, s * 3), Qt.AlignCenter, str(number))

        notes, places = self.notes[v], self.places[v]
        segs = self.segments(k, v)
        beat, group, accidentals, bar, chord, part = self.meter.beat, [], {}, None, None, None

        def flush():
            if group:
                self.beam(p, group, bottom)
                group.clear()
        for n, (row, value, dotted, index, tied) in enumerate(segs):
            x = self.x(row)
            if (row // self.meter.bar, self.scales.index(row)) != (bar, part):
                bar, part, accidentals = row // self.meter.bar, self.scales.index(row), {}
            if index is None:
                flush()
                whole = value * (1.5 if dotted else 1) >= self.meter.bar64
                self.rest(p, (self.bar_x(k, row % self.per // self.meter.bar) + self.bar_x(k, row % self.per // self.meter.bar + 1)) / 2 if whole else x, y, value, dotted)
                continue
            note, place = notes[index], places[index]
            if note.start < k * self.per and not note.drum:
                place = self.spell(note)[0] - base
            cy = bottom - place * s / 2
            p.setPen(QPen(INK, s * .13))
            for step in [*range(10, place + 1, 2), *range(-2, place - 1, -2)]:
                p.drawLine(QPointF(x - s * .95, bottom - step * s / 2), QPointF(x + s * .95, bottom - step * s / 2))
            if row == note.start:
                if not note.drum:
                    step, acc = self.spell(note)
                    if accidentals.get(step, score.signature(self.scales.at(row).key, step % 7)) != acc:
                        self.accidental(p, x - s * 1.35, cy, acc)
                        accidentals[step] = acc
                chord = self.draw_chord(p, v, index, x, y - s * 2.6, chord)
                if note.slur and index and notes[index - 1].start >= k * self.per:
                    before = bottom - places[index - 1] * s / 2
                    self.slur(p, self.x(notes[index - 1].start), x, max(cy, before) + s * .9, 1)
            self.head(p, x, cy, value, note.drum)
            if dotted:
                p.setBrush(INK)
                p.setPen(Qt.NoPen)
                p.drawEllipse(QPointF(x + s * 1.15, cy - (s / 2 if place % 2 == 0 else 0)), s * .2, s * .2)
            if tied:
                end = self.x(segs[n + 1][0]) if n + 1 < len(segs) else self.bar_x(k, self.bars) + s * .5
                self.slur(p, x + s * .5, end - s * .5, cy + s * .6, 1)
            if value >= 16 or group and (row // beat != group[-1][0] // beat or abs(place - group[-1][2]) > 10):
                flush()
            if value < 64:
                group.append((row, x, place, value))
                if value >= 16:
                    flush()
        flush()

    # --- symbols -------------------------------------------------------------------------------------------

    def draw_clef(self, p, clef, y):
        s = self.s
        p.save()
        p.setPen(Qt.NoPen)
        p.setBrush(INK)
        if clef == "drums":
            for x in (6.0, 6.9):
                p.drawRect(QRectF(s * x, y + s, s * .45, s * 2))
        else:
            treble = clef.startswith("treble")
            p.translate(s * 6.5, y + s * (3 if treble else 1))
            p.scale(s, s)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(INK, .22 if treble else .3, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            p.drawPath(TREBLE if treble else BASS)
            p.setPen(Qt.NoPen)
            p.setBrush(INK)
            if treble:
                p.drawEllipse(QPointF(-.4, 2.2), .3, .3)
            else:
                p.drawEllipse(QPointF(-.55, .05), .33, .33)
                p.drawEllipse(QPointF(1.35, -.5), .17, .17)
                p.drawEllipse(QPointF(1.35, .5), .17, .17)
            if "8" in clef:
                f = QFont("serif")
                f.setPixelSize(100)
                f.setItalic(True)
                p.scale(.016, .016)
                p.setFont(f)
                p.setPen(INK)
                p.drawText(QPointF(-20, -290) if treble else QPointF(-20, 290), "8")
        p.restore()

    def signature(self, p, key, before, clef, x, bottom):
        """Sharps and flats, in their own order and at the height nearest to where the treble clef has them.

        Without any they are what takes back those of the key before.
        """
        show, sign = (key, 1 if key > 0 else -1) if key or before is None else (before, 0)
        letters = (3, 0, 4, 1, 5, 2, 6) if show > 0 else (6, 2, 5, 1, 4, 0, 3)
        heights = (8, 5, 9, 6, 3, 7, 4) if show > 0 else (4, 7, 3, 6, 2, 5, 1)
        for i in range(abs(show)):
            want = heights[i] - (2 if "bass" in clef else 0)
            place = next(q for q in range(want - 3, want + 4) if (q + score.CLEFS[clef]) % 7 == letters[i])
            self.accidental(p, x + self.s * 1.05 * i, bottom - place * self.s / 2, sign)

    def head(self, p, x, y, value, drum):
        s = self.s
        p.save()
        p.translate(x, y)
        if drum:
            p.setPen(QPen(INK, s * .2))
            r = s * .45
            p.drawLine(QPointF(-r, -r), QPointF(r, r))
            p.drawLine(QPointF(-r, r), QPointF(r, -r))
        else:
            p.rotate(-22 if value < 64 else 0)
            p.setPen(QPen(INK, s * .2) if value >= 32 else Qt.NoPen)
            p.setBrush(Qt.NoBrush if value >= 32 else INK)
            p.drawEllipse(QPointF(0, 0), s * (.62 if value < 64 else .75), s * (.45 if value < 32 else .38))
        p.restore()

    def beam(self, p, group, bottom):
        """Stems for notes that belong together, and what joins them: nothing, a flag or beams."""
        s = self.s
        up = sum(place - 4 for _, _, place, _ in group) < 0
        ys = [bottom - place * s / 2 for _, _, place, _ in group]
        levels = [{32: 0, 16: 0, 8: 1, 4: 2, 2: 3, 1: 4}[value] for *_, value in group]
        reach = s * (3.3 + .5 * max(0, max(levels) - 2))
        end = min(ys) - reach if up else max(ys) + reach
        middle = bottom - 2 * s             # a stem reaches the middle line at least
        end = min(end, middle) if up else max(end, middle)
        xs = [x + s * (.55 if up else -.55) for _, x, _, _ in group]
        p.setPen(QPen(INK, s * .15))
        for x, y in zip(xs, ys):
            p.drawLine(QPointF(x, y), QPointF(x, end))
        d = 1 if up else -1
        if len(group) == 1:
            for i in range(levels[0]):
                y = end + d * i * s * .85
                flag = QPainterPath(QPointF(xs[0], y))
                flag.cubicTo(xs[0] + s * .1, y + d * s * .9, xs[0] + s * 1.25, y + d * s * 1.1, xs[0] + s * .75, y + d * s * 2.3)
                flag.cubicTo(xs[0] + s * .95, y + d * s * 1.4, xs[0] + s * .3, y + d * s * 1.1, xs[0], y + d * s * .75)
                p.fillPath(flag, INK)
            return
        for level in range(1, max(levels) + 1):
            y = end + d * (level - 1) * s * .75
            i = 0
            while i < len(group):
                j = i
                while j + 1 < len(group) and levels[j] >= level and levels[j + 1] >= level:
                    j += 1
                if levels[i] >= level:
                    a, b = xs[i], xs[j]
                    if i == j:              # alone at this level: a stub towards its neighbour
                        a, b = (a, a + s * .9) if i == 0 else (a - s * .9, a)
                    p.fillRect(QRectF(a - s * .07, y if up else y - s * .45, b - a + s * .14, s * .45), INK)
                i = j + 1

    def rest(self, p, x, y, value, dotted):
        s = self.s
        p.setPen(Qt.NoPen)
        p.setBrush(INK)
        if value == 64:
            p.drawRect(QRectF(x - s * .6, y + s, s * 1.3, s * .5))
        elif value == 32:
            p.drawRect(QRectF(x - s * .6, y + s * 1.5, s * 1.3, s * .5))
        elif value == 16:
            p.save()
            p.translate(x, y + s * 2)
            p.scale(s, s)
            z = QPainterPath(QPointF(-.3, -1.4))
            z.lineTo(.35, -.55)
            z.quadTo(-.1, -.1, .45, .6)
            z.quadTo(-.35, .35, .1, 1.4)
            z.quadTo(-.9, .7, .05, .4)
            z.lineTo(-.4, -.3)
            z.quadTo(.1, -.75, -.3, -1.4)
            p.drawPath(z)
            p.restore()
        else:
            n = {8: 1, 4: 2, 2: 3, 1: 4}[value]
            top, low = y + s * (1.5 if n < 3 else .5), y + s * (2.5 + .5 * n)
            p.setPen(QPen(INK, s * .15))
            lean = s * .28
            p.drawLine(QPointF(x + s * .5, top), QPointF(x + s * .5 - lean * (low - top) / s, low))
            for i in range(n):
                cy = top + i * s
                cx = x + s * .5 - lean * i
                p.setPen(QPen(INK, s * .15))
                p.setBrush(Qt.NoBrush)
                curve = QPainterPath(QPointF(cx - s * .75, cy + s * .05))
                curve.quadTo(cx - s * .4, cy + s * .6, cx, cy)
                p.drawPath(curve)
                p.setPen(Qt.NoPen)
                p.setBrush(INK)
                p.drawEllipse(QPointF(cx - s * .7, cy), s * .24, s * .24)
        if dotted:
            p.setPen(Qt.NoPen)
            p.setBrush(INK)
            p.drawEllipse(QPointF(x + s * 1.15, y + s * 1.5), s * .2, s * .2)

    def accidental(self, p, x, y, acc):
        s = self.s
        p.save()
        p.translate(x, y)
        p.scale(s, s)
        thin, thick = QPen(INK, .13), QPen(INK, .3, Qt.SolidLine, Qt.FlatCap)
        for i in range(max(1, abs(acc))):
            dx = -.75 * i
            p.setBrush(Qt.NoBrush)
            p.setPen(thin)
            if acc > 0:
                p.drawLine(QPointF(dx - .18, -1.2), QPointF(dx - .18, 1.3))
                p.drawLine(QPointF(dx + .18, -1.3), QPointF(dx + .18, 1.2))
                p.setPen(thick)
                for h in (-.42, .42):
                    p.drawLine(QPointF(dx - .45, h + .13), QPointF(dx + .45, h - .13))
            elif acc < 0:
                p.drawLine(QPointF(dx - .3, -1.7), QPointF(dx - .3, .6))
                bowl = QPainterPath(QPointF(dx - .3, .6))
                bowl.cubicTo(dx + .75, -.05, dx + .35, -.75, dx - .3, -.2)
                p.setPen(QPen(INK, .2))
                p.drawPath(bowl)
            else:
                p.drawLine(QPointF(-.25, -1.3), QPointF(-.25, .6))
                p.drawLine(QPointF(.25, -.6), QPointF(.25, 1.3))
                p.setPen(thick)
                for h in (-.45, .45):
                    p.drawLine(QPointF(-.25, h + .08), QPointF(.25, h - .08))
        p.restore()

    def slur(self, p, a, b, y, d):
        """A tie or a slur from a to b; d is 1 to hang below the notes."""
        if b <= a:
            return
        s, bend = self.s, min(self.s * 1.3, (b - a) * .3) * d
        path = QPainterPath(QPointF(a, y))
        path.quadTo((a + b) / 2, y + bend * 1.4, b, y)
        path.quadTo((a + b) / 2, y + bend * 1.4 - d * s * .3, a, y)
        p.fillPath(path, INK)


def write_pdf(path, title, subtitle, make):
    """Print a sheet on A4.  make(width, scale) lays it out."""
    pdf = QPdfWriter(path)
    pdf.setTitle(title)
    pdf.setResolution(300)
    pdf.setPageSize(QPageSize(QPageSize.A4))
    pdf.setPageMargins(QMarginsF(12, 12, 12, 12), QPageLayout.Millimeter)
    p = QPainter(pdf)
    if not p.isActive():
        raise OSError(f"cannot write {path}")
    w, h = pdf.width(), pdf.height()
    sheet = make(w, 2.9)                    # 1.7 mm between two lines
    f = QFont("serif")
    f.setPixelSize(80)
    p.setFont(f)
    p.drawText(QRectF(0, 0, w, 110), Qt.AlignCenter, title)
    f.setPixelSize(40)
    p.setFont(f)
    p.drawText(QRectF(0, 110, w, 60), Qt.AlignRight, subtitle)
    y = 200.0
    for k, (top, height, _) in enumerate(sheet.systems):
        if y + height > h and y > 210:
            pdf.newPage()
            y = 0.0
        p.save()
        p.translate(0, y - top)
        sheet.draw(p, k)
        p.restore()
        y += height + sheet.s * 3
    p.end()


# -------------------------------------------------------------------------------------------------------------
# the widget
# -------------------------------------------------------------------------------------------------------------

class Paper(QAbstractScrollArea):
    """The sheet itself, with the cursor and the playing position on it."""

    def __init__(self, view):
        super().__init__()
        self.view, self.win = view, view.win
        self.string = 0                     # the cursor's, in a tablature
        self.typed = (None, 0, 0.0)         # where a fret's first digit went, the digit and when
        self.setFocusPolicy(Qt.StrongFocus)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOn)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.viewport().setAttribute(Qt.WA_OpaquePaintEvent)
        self.images = {}                    # system -> picture, until the sheet changes

    def resizeEvent(self, _):
        self.view.rebuild()

    def scrollContentsBy(self, *_):
        self.viewport().update()

    def new_sheet(self, sheet):
        self.sheet, self.images = sheet, {}
        bar = self.verticalScrollBar()
        bar.setRange(0, max(0, int(sheet.height - self.viewport().height())))
        bar.setPageStep(self.viewport().height())
        bar.setSingleStep(30)
        self.viewport().update()

    def show_row(self, row):
        top, height, _ = self.sheet.systems[self.sheet.system_of(row)]
        bar, h = self.verticalScrollBar(), self.viewport().height()
        if top < bar.value() or top + height > bar.value() + h:
            bar.setValue(int(top - self.sheet.s if height + 40 > h else top - h * .15))

    def image(self, k):
        """A system as a picture: while the song plays only the markers move."""
        if k not in self.images:
            top, height, _ = self.sheet.systems[k]
            ratio = self.devicePixelRatioF()
            margin = self.sheet.s * 3
            img = QPixmap(math.ceil(self.viewport().width() * ratio), math.ceil((height + margin) * ratio))
            img.setDevicePixelRatio(ratio)
            img.fill(PAPER)
            p = QPainter(img)
            p.translate(0, -top + margin / 2)
            self.sheet.draw(p, k)
            p.end()
            if len(self.images) > 12:
                self.images.clear()
            self.images[k] = img
        return self.images[k]

    def paintEvent(self, _):
        sheet, win = self.sheet, self.win
        p = QPainter(self.viewport())
        p.fillRect(self.viewport().rect(), PAPER)
        scroll, h = self.verticalScrollBar().value(), self.viewport().height()
        pat = win.patterns
        for k, (top, height, tops) in enumerate(sheet.systems):
            if top + height + sheet.s * 2 < scroll or top - sheet.s * 2 > scroll + h:
                continue
            p.drawPixmap(QPointF(0, top - scroll - sheet.s * 1.5), self.image(k))
            for v, y in tops.items():
                y -= scroll
                tall = (sheet.lines(v) - 1) * sheet.line_gap()
                where = win.play_rows[v] if win.play_rows else None
                if where is not None and where // sheet.per == k:
                    p.fillRect(QRectF(sheet.x(where) - sheet.s * .9, y - sheet.s, sheet.s * 1.8, tall + 2 * sheet.s), PLAY)
                if v == pat.voice and pat.row // sheet.per == k:
                    c = QRectF(sheet.x(pat.row) - sheet.s, y - sheet.s * 1.5, sheet.s * 2, tall + 3 * sheet.s)
                    p.fillRect(c, EDIT if win.editing() else CURSOR)
                    if sheet.tab:
                        cy = y + tall - min(self.string, sheet.lines(v) - 1) * sheet.line_gap()
                        c = QRectF(c.x(), cy - sheet.s * .8, c.width(), sheet.s * 1.6)
                    if self.hasFocus():
                        p.setPen(QPen((EDIT if win.editing() else CURSOR).darker(130), 1.5))
                        p.drawRect(c)

    # --- mouse ---------------------------------------------------------------------------------------------

    def hit(self, e):
        return self.sheet.hit(e.position().x(), e.position().y() + self.verticalScrollBar().value())

    def mousePressEvent(self, e):
        self.setFocus()
        hit = self.hit(e)
        if hit and e.button() == Qt.LeftButton:
            v, row, step = hit
            note = self.sheet.note_at(v, row) or self.sheet.note_at(v, row - 1)
            # a click is meant for the note it is on, and notes are wider than a row
            if note and abs(self.sheet.x(note[1].start) - e.position().x()) < self.sheet.s:
                row = note[1].start
            self.string = min(max(step, 0), self.sheet.lines(v) - 1) if self.sheet.tab else 0
            self.win.patterns.move_to(v, row, 0)

    def mouseDoubleClickEvent(self, e):
        """Write a note where the staff is hit, in the key."""
        hit = self.hit(e)
        sheet = self.sheet
        clef = hit and sheet.clefs[hit[0], sheet.system_of(hit[1])]
        if not hit or sheet.tab or not self.win.editing() or clef == "drums":
            return
        self.win.patterns.move_to(hit[0], hit[1], 0)
        place = hit[2] + score.CLEFS[clef]
        scale = sheet.scales.at(hit[1])
        pitch = place // 7 * 12 + (0, 2, 4, 5, 7, 9, 11)[place % 7] + score.signature(scale.key, place % 7)
        # the scale may want another accidental on that line than the signature has
        pitch = next((p for p in (pitch, pitch + 1, pitch - 1, pitch + 2, pitch - 2)
                      if p in scale and score.spell(p, scale.key, scale)[0] == place), pitch)
        self.write(pitch)

    def wheelEvent(self, e):
        if e.modifiers() & Qt.ControlModifier:
            self.view.zoom(1.1 if e.angleDelta().y() > 0 else 1 / 1.1)
        else:
            super().wheelEvent(e)

    # --- keys ----------------------------------------------------------------------------------------------

    def write(self, pitch):
        """Put a note that sounds like this at the cursor."""
        win, pat = self.win, self.win.patterns
        at = win.locate(pat.voice, pat.row)
        if not at or not win.editing():
            return
        note = pitch - win.tracks()[pat.voice].order[at[0]][1] + FIRST
        if not FIRST <= note <= LAST:
            win.status(f"a pattern cannot have {note_name(pitch) if 0 <= pitch < 96 else 'that note'} here")
            return
        win.audio.note(pat.voice, win.write_note(note), min(pitch + FIRST, LAST))
        self.view.quiet()

    def event(self, e):
        if e.type() == e.Type.ShortcutOverride and self.win.patterns.flat(e):
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        win, pat, key = self.win, self.win.patterns, e.key()
        plain = not e.modifiers() & ~Qt.KeypadModifier
        if pat.flat(e):
            pat.note_key(e)
        elif plain and key in (Qt.Key_Left, Qt.Key_Right):
            pat.move_to(pat.voice, pat.row + (1 if key == Qt.Key_Right else -1), 0)
        elif plain and key in (Qt.Key_PageUp, Qt.Key_PageDown):
            pat.move_to(pat.voice, pat.row + self.sheet.per * (1 if key == Qt.Key_PageDown else -1), 0)
        elif plain and key in (Qt.Key_Home, Qt.Key_End):
            row = pat.row // self.sheet.per * self.sheet.per
            pat.move_to(pat.voice, row if key == Qt.Key_Home else row + self.sheet.per - 1, 0)
        elif plain and key in (Qt.Key_Up, Qt.Key_Down):
            self.up_down(1 if key == Qt.Key_Up else -1)
        elif plain and key == Qt.Key_Delete:
            pat.col, pat.anchor = 0, None
            win.clear_cells()
        elif plain and key == Qt.Key_Insert:
            win.insert_row()
        elif plain and key == Qt.Key_Backspace:
            win.delete_row()
        elif plain and self.sheet.tab and Qt.Key_0 <= key <= Qt.Key_9 and not pat.by_interval():
            self.fret(key - Qt.Key_0)
        elif not e.modifiers() & (Qt.ControlModifier | Qt.AltModifier | Qt.MetaModifier) and e.text():
            pat.note_key(e)
        else:
            super().keyPressEvent(e)

    def keyReleaseEvent(self, e):
        self.win.patterns.keyReleaseEvent(e)

    def up_down(self, d):
        """To the next string, and from the last one to the next staff."""
        pat, sheet = self.win.patterns, self.sheet
        if sheet.tab and 0 <= self.string + d < sheet.lines(pat.voice):
            self.string += d
            self.viewport().update()
            return
        voices = sheet.voices
        at = voices.index(pat.voice) - d if pat.voice in voices else 0
        if 0 <= at < len(voices):
            pat.move_to(voices[at], pat.row, 0)
            self.string = 0 if d > 0 else sheet.lines(voices[at]) - 1
            if d > 0 and sheet.tab:
                self.string = 0
            self.viewport().update()

    def fret(self, digit):
        """A digit on a string.  A second one soon after it makes a number of two."""
        pat, sheet = self.win.patterns, self.sheet
        if pat.voice not in sheet.voices or not self.win.editing():
            return
        here = pat.voice, pat.row, self.string
        where, before, when = self.typed
        fret = before * 10 + digit if where == here and before and time.monotonic() - when < 1.2 else digit
        if fret > score.FRETS:
            fret = digit
        self.typed = here, fret, time.monotonic()
        self.press_fret(self.string, fret)

    def press_fret(self, string, fret):
        """Write the note of a place on the neck."""
        pat, sheet = self.win.patterns, self.sheet
        if not self.win.editing():
            return
        self.string = string
        # which string is not in the song, so the sheet remembers it for as long as the editor is open
        self.view.wanted.setdefault(pat.voice, {})[pat.row] = self.string
        self.write(sheet.strings[pat.voice][self.string] + fret)

    def focusInEvent(self, _):
        self.viewport().update()

    def focusOutEvent(self, e):
        self.win.patterns.focusOutEvent(e)
        self.viewport().update()


class Fretboard(QWidget):
    """The neck under the cursor's track: the scale, the position the hand is in, and the note.  A click writes one."""
    DARK, WOOD = QColor(60, 42, 32), QColor(92, 66, 48)

    def __init__(self, view):
        super().__init__()
        self.view = view
        self.setFixedHeight(132)
        self.setToolTip("Bright: the notes of the position.  Small: the rest of the scale.  Square: the root.\n"
                        "Click to write the note at the cursor.")

    def geometry_(self):
        """(x of the nut, width of a fret, y of the highest string, distance of the strings)."""
        sheet, v = self.view.paper.sheet, self.view.win.patterns.voice
        n = len(sheet.strings.get(v, score.GUITARS["Standard"]))
        return 42.0, (self.width() - 52) / (score.FRETS + 1), 12.0, (self.height() - 36) / (n - 1)

    def spot(self, string, fret):
        """Where a finger goes; fret 0 is left of the nut."""
        nut, w, top, gap = self.geometry_()
        n = len(self.view.paper.sheet.strings[self.view.win.patterns.voice])
        return QPointF(nut + (fret - .5) * w if fret else nut - 11, top + (n - 1 - string) * gap)

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), self.DARK)
        win, sheet = self.view.win, self.view.paper.sheet
        v = win.patterns.voice
        if v not in sheet.strings:
            return
        strings = sheet.strings[v]
        nut, w, top, gap = self.geometry_()
        bottom = top + (len(strings) - 1) * gap
        p.fillRect(QRectF(nut, top - 6, w * score.FRETS, bottom - top + 12), self.WOOD)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(150, 125, 100))
        for fret in (3, 5, 7, 9, 12, 15, 17, 19, 21):
            for dy in ((-gap, gap) if fret == 12 else (0,)):
                p.drawEllipse(QPointF(nut + (fret - .5) * w, (top + bottom) / 2 + dy), 4, 4)
        f = QFont("sans-serif")
        f.setPixelSize(10)
        p.setFont(f)
        for fret in range(score.FRETS + 1):
            p.setPen(QPen(QColor(200, 195, 185), 4 if fret == 0 else 1.5))
            p.drawLine(QPointF(nut + fret * w, top - 6), QPointF(nut + fret * w, bottom + 6))
            if fret:
                p.setPen(QColor(190, 180, 170))
                p.drawText(QRectF(nut + (fret - 1) * w, bottom + 8, w, 14), Qt.AlignCenter, str(fret))
        for s, open_ in enumerate(strings):
            y = self.spot(s, 1).y()
            p.setPen(QPen(QColor(215, 210, 200), 1 + .25 * (len(strings) - s)))
            p.drawLine(QPointF(nut, y), QPointF(nut + w * score.FRETS, y))
            p.setPen(QColor(215, 210, 200))
            p.drawText(QRectF(2, y - 8, 18, 16), Qt.AlignCenter, score.name(open_, -3))

        # the note that sounds or is under the cursor, and the position it is played in
        row = win.play_rows[v] if win.play_rows and win.play_rows[v] is not None else win.patterns.row
        n = bisect.bisect_right(sheet.starts[v], row) - 1
        sounds = n >= 0 and row < sheet.notes[v][n].start + sheet.notes[v][n].length
        scale = sheet.scales.at(row)
        hand = sheet.hands[v][n] if n >= 0 else None
        if hand is None or hand.scale != scale:         # nothing has been played in this scale yet
            hand = next((h for h in sheet.hands[v][max(0, n):] if h and h.scale == scale), None)
        for s, open_ in enumerate(strings):
            for fret in range(score.FRETS + 1):
                if open_ + fret not in scale:
                    continue
                own = hand is not None and hand.has(s, fret)
                r = 6 if own else 3
                p.setPen(Qt.NoPen)
                p.setBrush(QColor(245, 190, 90) if own else QColor(190, 175, 155))
                at = self.spot(s, fret)
                if (open_ + fret) % 12 == scale.root:
                    p.drawRect(QRectF(at.x() - r, at.y() - r, 2 * r, 2 * r))
                else:
                    p.drawEllipse(at, r, r)
        if sounds and sheet.fingers[v][n]:
            string, fret, _ = sheet.fingers[v][n]
            p.setBrush(QColor(110, 210, 130))
            p.setPen(QPen(QColor(20, 50, 25), 1))
            at = self.spot(string, fret)
            p.drawEllipse(at, 8.5, 8.5)
            p.drawText(QRectF(at.x() - 10, at.y() - 8, 20, 16), Qt.AlignCenter,
                       score.name(sheet.notes[v][n].pitch, scale.key, scale))

    def mousePressEvent(self, e):
        sheet, win = self.view.paper.sheet, self.view.win
        v = win.patterns.voice
        if v not in sheet.strings or e.button() != Qt.LeftButton:
            return
        nut, w, top, gap = self.geometry_()
        n = len(sheet.strings[v])
        string = n - 1 - min(max(round((e.position().y() - top) / gap), 0), n - 1)
        fret = 0 if e.position().x() < nut else min(int((e.position().x() - nut) // w) + 1, score.FRETS)
        self.view.paper.press_fret(string, fret)
        self.view.paper.setFocus()


class SheetView(QWidget):
    """A sheet with what there is to choose about it."""

    def __init__(self, win, tab):
        super().__init__()
        self.win, self.tab, self.scale = win, tab, 1.0
        self.wanted = {}                    # tablature: voice -> {row: string} where somebody has chosen
        self.stale = True
        row = QHBoxLayout()
        row.setContentsMargins(6, 3, 6, 0)

        def choose(label, items, slot):
            c = QComboBox()
            c.addItems(items)
            c.setFocusPolicy(Qt.NoFocus)
            c.currentIndexChanged.connect(slot)
            row.addWidget(QLabel(label))
            row.addWidget(c)
            return c
        self.tracks = choose("Tracks", ["all with notes", "the cursor's"], lambda _: self.rebuild())
        if tab:
            self.tuning = choose("  Tuning", ["guess", "easiest for the notes", *score.TUNINGS], lambda _: self.set_tab())
            self.tuning.insertSeparator(2 + len(score.GUITARS))
            self.style_ = choose("  Play", ["freely", "in boxes", "across the neck"], lambda _: self.set_tab(number=0))
            self.style_.setToolTip("Freely: wherever the hand moves least.\nIn boxes: the five positions of the pentatonic scale, a "
                                   "finger a fret.\nAcross the neck: the same number of notes on every string, 3 for most scales, 2 for pentatonic ones.")
            self.place = choose("", ["any position"], lambda _: self.set_tab())
            self.place.setMinimumContentsLength(18)
            for c in (self.tuning, self.style_, self.place):
                c.setSizeAdjustPolicy(QComboBox.AdjustToContents)
            self.neck = QCheckBox("Neck")
            self.neck.setChecked(True)
            self.neck.setFocusPolicy(Qt.NoFocus)
            row.addWidget(self.neck)
        row.addStretch(1)
        self.info = QLabel()
        row.addWidget(self.info)
        pdf = QPushButton("Save as PDF ...")
        pdf.setFocusPolicy(Qt.NoFocus)
        pdf.clicked.connect(self.save_pdf)
        row.addWidget(pdf)
        self.paper = Paper(self)
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        box.setSpacing(3)
        box.addLayout(row)
        box.addWidget(self.paper, 1)
        if tab:
            self.board = Fretboard(self)
            self.neck.toggled.connect(self.board.setVisible)
            box.addWidget(self.board)
        self.setFocusProxy(self.paper)
        self.paper.new_sheet(self.make(600, 1.0))
        self.voice = None

    def voices(self):
        win = self.win
        if self.tracks.currentIndex() == 1:
            return [win.patterns.voice]
        used = [v for v, t in enumerate(win.tracks())
                if any(FIRST <= r[0] <= LAST for p in {p for p, _ in t.order} for r in win.song.patterns[p].rows)]
        # the cursor needs a staff to be on
        return sorted({*used, win.patterns.voice})

    def make(self, width, scale):
        win = self.win
        names = [str(v + 1) for v in range(len(win.tracks()))]
        return Sheet(win.song, win.tracks(), names, win.beat.value(), width, self.tab, self.voices(), win.scales, self.wanted, scale)

    def rebuild(self):
        """The song, the size or a choice is another one; a sheet nobody sees waits."""
        self.stale = True
        if not self.isVisible():
            return
        self.stale = False
        self.voice = self.win.patterns.voice
        sheet = self.make(max(300, self.paper.viewport().width() - 8), self.scale)
        self.paper.new_sheet(sheet)
        m = sheet.meter.signature
        self.meter_text = "" if self.tab else f"   {m[0]}/{m[1]}, {self.win.beat.value()} rows a beat"
        self.show_scale()
        if self.tab:
            self.show_tab()

    def show_scale(self):
        row = self.win.patterns.row
        self.info.setText(("" if self.win.scale(row) else "guess: ") + str(self.paper.sheet.scales.at(row)) + self.meter_text)

    # --- tablature: how the cursor's track is played, which is saved with it ---------------------------------

    def show_tab(self):
        """What the cursor's track has."""
        sheet, v = self.paper.sheet, self.win.patterns.voice
        if v not in sheet.strings:
            return
        self.paper.string = min(self.paper.string, len(sheet.strings[v]) - 1)   # another instrument may have fewer
        scale = sheet.scales.at(self.win.patterns.row)
        tuning, style, number = self.win.tracks()[v].tab
        styles = [score.FREE, score.BOXES, score.THREES]
        style = style if style in styles else score.FREE
        for c in (self.tuning, self.style_, self.place):
            c.blockSignals(True)
        self.tuning.setItemText(0, f"guess: {score.find_tuning(sheet.notes[v])}")
        best = self.tuning.findText(tuning) if tuning in score.TUNINGS else 1 if tuning == score.BEST else 0
        self.tuning.setItemText(1, "easiest for the notes" + (f": {sheet.tunings[v]}" if best == 1 else ""))
        self.tuning.setCurrentIndex(best)
        count = score.per_string(scale)
        self.style_.setItemText(2, f"{count} note{'s' * (count > 1)} a string")
        self.style_.setCurrentIndex(styles.index(style))
        self.place.clear()
        self.place.addItem("any position")
        if style:
            lowest = {}
            for p in score.positions(style, sheet.strings[v], scale):
                lowest.setdefault(p.number, p.fret)
            for n in range(1, 6 if style == score.BOXES else len(scale.steps) + 1):
                fret = f"fret {lowest[n]}" if n in lowest else "off the neck"
                self.place.addItem(f"box {n}, {fret}" if style == score.BOXES else
                                   f"{n} {scale.mode(n - 1) or 'from ' + score.name(scale.at(n - 1), scale.key, scale)}, {fret}")
        self.place.setCurrentIndex(min(number, self.place.count() - 1))
        self.place.setEnabled(bool(style))
        for c in (self.tuning, self.style_, self.place):
            c.setToolTip(c.toolTip().split("\n\n")[0] + f"\n\nFor track {v + 1}, the cursor's")
            c.blockSignals(False)
        self.board.update()

    def set_tab(self, number=None):
        win, v = self.win, self.win.patterns.voice
        n = self.tuning.currentIndex()
        tab = ({0: score.GUESS, 1: score.BEST}.get(n, self.tuning.currentText()),
               (score.FREE, score.BOXES, score.THREES)[self.style_.currentIndex()],
               self.place.currentIndex() if number is None else number)

        def change(song):
            song.tunes[win.tune].voices(win.sids)[v].tab = tab
        win.edit("tablature", change)

    def showEvent(self, e):
        super().showEvent(e)
        self.rebuild()
        self.paper.show_row(self.win.patterns.row)

    def zoom(self, by):
        self.scale = min(2.5, max(.6, self.scale * by))
        self.rebuild()

    def cursor_moved(self):
        if not self.isVisible():
            return
        if self.win.patterns.voice != self.voice and (self.tracks.currentIndex() == 1
                                                      or self.win.patterns.voice not in self.paper.sheet.voices):
            self.rebuild()
        self.voice = self.win.patterns.voice
        if self.win.patterns.row < max(1, self.win.total_rows()):
            self.paper.show_row(self.win.patterns.row)
        note = self.paper.sheet.note_at(self.voice, self.win.patterns.row)
        if self.tab and note:
            finger = self.paper.sheet.fingers[self.voice][note[0]]
            if finger and not self.paper.hasFocus():
                self.paper.string = finger[0]
        self.paper.viewport().update()
        self.show_scale()
        if self.tab:
            self.show_tab()

    def quiet(self):
        """Let go of a note that no key holds."""
        voice = self.win.patterns.voice
        QTimer.singleShot(400, lambda: self.win.release_note(voice))

    def save_pdf(self):
        win = self.win
        path, _ = QFileDialog.getSaveFileName(self, "Save as PDF", f"{win.song.name}{'-tab' if self.tab else ''}.pdf", "*.pdf")
        if not path:
            return
        try:
            write_pdf(path, win.song.title or win.song.name, win.song.author, self.make)
            win.status(f"wrote {path}")
        except OSError as e:
            QMessageBox.warning(self, "Save as PDF", str(e))
